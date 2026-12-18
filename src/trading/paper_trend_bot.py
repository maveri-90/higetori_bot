"""日足トレンドフォロー（案A）のペーパートレードボット（仮想資金・APIキー不要）。

毎日 JST 0時に日足が確定したあと、前日までの日足で目標保有比率を決め、当日の始値（JST 0時台の
1時間足の始値）で売買したことにする。バックテストと同じ rebalance() を使うので、売買の計算は共通。

- 複数の候補を並行して運用し、それぞれの状態を JSON に保存する（停止・再起動しても続きから）
- 緊急停止: halt ファイル（既定 trading_data/HALT）があると、全て売って以後は買わない
- 1時間足はキャッシュに保存し、毎回は不足分だけ取得する
"""
from __future__ import annotations

import csv
import json
import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import pandas as pd

from src.strategy.trend_follow import TrendParams, rebalance, target_weights, to_daily
from src.trading.manual_signal import (WICK_EXIT_COST, WICK_SIZE, currency_mark, decide_manual, decide_wick,
                                       headline, load_onchain_action, wick_fill, wick_headline)
from src.trading.manual_signal import money as fmt_money
from src.utils.market_data import fetch_ohlcv_range, index_ms, load_csv, to_frame

HOUR_MS = 3_600_000
JST = timezone(timedelta(hours=9))
HISTORY_DAYS = 180   # SMA50・高値55日・ボラ30日の計算に十分な日数（120日で全履歴と一致することを確認済み）

# 研究ログ #6 で最終確認に合格した2候補（保有上限30%）
DEFAULT_CANDIDATES = {
    "donchian55_20": TrendParams(rule="donchian", entry_n=55, exit_n=20, vol_target=0.5, max_weight=0.3),
    "sma50": TrendParams(rule="sma", sma_n=50, vol_target=0.5, max_weight=0.3),
}


def _jst_now(now_ms: int) -> datetime:
    return datetime.fromtimestamp(now_ms / 1000, tz=JST)


class PaperTrendBot:
    def __init__(self, candidates: dict[str, TrendParams], exchange: str, symbol: str, cash: float,
                 state_dir: str, halt_file: str | None = None,
                 now_fn: Callable[[], int] | None = None,
                 fetch_fn: Callable[[int], pd.DataFrame] | None = None,
                 manual_candidate: str | None = "donchian55_20", onchain_action: str | None = None):
        self.candidates = candidates
        self.exchange, self.symbol, self.cash = exchange, symbol, float(cash)
        self.cur = currency_mark(symbol)  # 表示用の通貨記号（BTC/JPY → ¥、BTC/USD → $）
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        tag = f"{exchange}_{symbol.replace('/', '')}"
        self.state_path = os.path.join(state_dir, f"trend_{tag}.json")
        self.cache_path = os.path.join(state_dir, f"trend_{tag}_1h_cache.csv")
        self.daily_log = os.path.join(state_dir, f"trend_{tag}_daily.csv")
        self.trade_log = os.path.join(state_dir, f"trend_{tag}_trades.csv")
        self.halt_file = halt_file or os.path.join(state_dir, "HALT")
        self.now_fn = now_fn or (lambda: int(time.time() * 1000))
        self.fetch_fn = fetch_fn or (lambda since: fetch_ohlcv_range(exchange, symbol, "1h", since))
        self._stop = False
        # 手動売買の指示（メール用）。候補1の合図 + onchain-watch の合図で「買う／買い見送り／売る」を決める
        self.manual_candidate = manual_candidate if manual_candidate in candidates else None
        self.onchain_action = onchain_action
        self.manual_path = os.path.join(state_dir, "manual_signal.json")
        self.manual_log = os.path.join(state_dir, "manual_trades.csv")
        self.state: dict = {}
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.state = json.load(f)
        for name in candidates:
            self.state.setdefault(name, {"money": self.cash, "btc": 0.0, "last_date": None, "started": None})
        if self.manual_candidate:
            self.state.setdefault("manual", {"money": self.cash, "btc": 0.0, "in_pos": False, "last_date": None,
                                             "started": None, "skip_until": ""})
            self.state.setdefault("wick", {"level": None, "equity": self.cash, "fills": 0, "last_date": None})

    # ---- データ
    def _hourly(self) -> pd.DataFrame:
        """キャッシュを読み、足りない分だけ取得して返す（確定済みの足のみ）。"""
        now = self.now_fn()
        cache = load_csv(self.cache_path) if os.path.exists(self.cache_path) else None
        since = now - HISTORY_DAYS * 24 * HOUR_MS
        if cache is not None and len(cache):
            since = max(since, int(index_ms(cache.index)[-1]) - 2 * HOUR_MS)  # 直近2本は取り直す
        new = to_frame(self.fetch_fn(since))
        h = new if cache is None else pd.concat([cache[~cache.index.isin(new.index)], new]).sort_index()
        h = h[index_ms(h.index) >= now - HISTORY_DAYS * 24 * HOUR_MS]
        h = h[index_ms(h.index) + HOUR_MS <= now]  # 未確定の足を除く
        out = h.copy()
        out.insert(0, "timestamp", index_ms(out.index))
        out.to_csv(self.cache_path, index=False)
        return h

    # ---- 1日1回の処理
    def tick(self) -> None:
        now = self.now_fn()
        today = _jst_now(now).date()
        keys = list(self.candidates) + (["manual", "wick"] if self.manual_candidate else [])
        if all(self.state[n]["last_date"] == str(today) for n in keys):
            print(f"[{_jst_now(now):%Y-%m-%d %H:%M}] 本日分は処理済み")
            sys.stdout.flush()
            return
        try:
            h = self._hourly()
        except Exception as e:
            print(f"⚠️ データ取得に失敗（次回再試行）: {e}")
            sys.stdout.flush()
            return
        d = to_daily(h)
        today_ts = pd.Timestamp(today)
        if today_ts not in d.index:
            print(f"⚠️ 本日 {today} の最初の1時間足（JST 0時台）がまだ確定していません。1時過ぎに再実行してください")
            sys.stdout.flush()
            return
        done = d[d.index < today_ts]
        yesterday = today_ts - pd.Timedelta(days=1)
        hours_y = int(((h.index.tz_convert("Asia/Tokyo").tz_localize(None).floor("D")) == yesterday).sum())
        if done.empty or done.index[-1] != yesterday or hours_y < 24:
            print(f"⚠️ 前日 {yesterday.date()} の1時間足が揃っていません（{hours_y}/24本）。判定を見送ります")
            sys.stdout.flush()
            return
        open_px = float(d.loc[today_ts, "open"])
        halted = os.path.exists(self.halt_file)
        if halted:
            print(f"⛔ 緊急停止ファイル {self.halt_file} があります → 全て売却し、新規の買いは行いません")
        print(f"[{_jst_now(now):%Y-%m-%d %H:%M}] 前日終値 {fmt_money(done['close'].iloc[-1], self.cur)}  本日始値 {fmt_money(open_px, self.cur)}")
        for name, p in self.candidates.items():
            st = self.state[name]
            if st["last_date"] == str(today):
                continue
            if st["last_date"] and pd.Timestamp(st["last_date"]) < yesterday:
                print(f"  ⚠️ {name}: {st['last_date']} の翌日から {yesterday.date()} までの処理が抜けています（停止中の分は売買しません）")
            tgt = 0.0 if halted else float(target_weights(done, p).iloc[-1])
            money, btc, tr = rebalance(st["money"], st["btc"], open_px, tgt, p)
            st.update({"money": money, "btc": btc, "last_date": str(today)})
            st["started"] = st["started"] or str(today)
            eq = money + btc * open_px
            w = btc * open_px / eq if eq > 0 else 0.0
            if tr:
                print(f"  🔔 {name}: {'買い' if tr['side'] == 'buy' else '売り'} {tr['qty']:.6f} BTC @{fmt_money(tr['price'], self.cur)}")
                self._append(self.trade_log, ["date", "candidate", "side", "price", "qty", "target"],
                             [str(today), name, tr["side"], round(tr["price"]), tr["qty"], round(tgt, 4)])
            print(f"  {name:<14} 目標 {tgt:.0%} / 保有 {w:.0%}  評価額 {fmt_money(eq, self.cur)}（開始 {st['started']} から {eq / self.cash - 1:+.2%}）")
            self._append(self.daily_log, ["date", "candidate", "open", "target", "weight", "equity", "halted"],
                         [str(today), name, round(open_px), round(tgt, 4), round(w, 4), round(eq), halted])
        if self.manual_candidate and self.state["manual"]["last_date"] != str(today):
            self._manual(done, open_px, halted, today, _jst_now(now))
        if self.manual_candidate and self.state["wick"]["last_date"] != str(today):
            self._wick(h, done, halted, today, _jst_now(now))
        self._save()
        sys.stdout.flush()

    def _manual(self, done, open_px, halted, today, now_jst) -> None:
        """手動売買の指示を決め、同じ指示どおりに仮想資金でも売買して記録する。"""
        st = self.state["manual"]
        w = target_weights(done, self.candidates[self.manual_candidate])
        trend_w = float(w.iloc[-1])
        prev_w = float(w.iloc[-2]) if len(w) > 1 else None
        onchain = load_onchain_action(self.onchain_action, now_jst)
        eq = st["money"] + st["btc"] * open_px
        sig = decide_manual(st["in_pos"], trend_w, prev_w, onchain, halted, eq, st.get("skip_until", ""))
        p = self.candidates[self.manual_candidate]
        if sig["kind"] in ("buy", "sell"):
            tgt = sig.get("weight", 0.0)
            money, btc, tr = rebalance(st["money"], st["btc"], open_px, tgt, p)
            st.update({"money": money, "btc": btc, "in_pos": sig["kind"] == "buy"})
            if tr:
                self._append(self.manual_log, ["date", "side", "price", "qty", "reason"],
                             [str(today), tr["side"], round(tr["price"]), tr["qty"], sig["reason"]])
        if sig["kind"] == "skip":
            st["skip_until"] = sig["until"]
        st["last_date"] = str(today)
        st["started"] = st["started"] or str(today)
        eq = st["money"] + st["btc"] * open_px
        head = headline(sig, open_px, self.cash, self.cur)
        print()
        print(head)
        print(f"  理由: {sig['reason']}")
        cp = self.candidates[self.manual_candidate]
        last_close = float(done["close"].iloc[-1])
        if st["in_pos"]:
            lvl = float(done["low"].iloc[-cp.exit_n:].min())
            guide = f"売りの目安: 日足の終値（JST 0時区切り）が {fmt_money(lvl, self.cur)} を割ったら（前日終値から {lvl / last_close - 1:+.1%}）"
        else:
            lvl = float(done["high"].iloc[-cp.entry_n:].max())
            guide = f"買いの目安: 日足の終値（JST 0時区切り）が {fmt_money(lvl, self.cur)} を超えたら（前日終値から {lvl / last_close - 1:+.1%}）"
        print(f"  {guide}")
        print(f"  監視の合図: {onchain['active']}" + (f"（{onchain['until_jst']} JST まで）" if onchain["until_jst"] else ""))
        print(f"  手動ルールの仮想成績: 評価額 {fmt_money(eq, self.cur)}（{eq / self.cash - 1:+.2%}）、"
              f"{'保有中' if st['in_pos'] else '保有なし'}")
        print(f"MANUAL={sig['kind']}")
        with open(self.manual_path, "w", encoding="utf-8") as f:
            json.dump({"date": str(today), "kind": sig["kind"], "headline": head, "reason": sig["reason"],
                       "guide": guide, "onchain": onchain, "trend_weight": round(trend_w, 4), "in_pos": st["in_pos"],
                       "equity": round(eq)}, f, ensure_ascii=False, indent=1)

    def _wick(self, h, done, halted, today, now_jst) -> None:
        """深い指値（研究ログ #8）: 前日に置いていた指値が約定したかを確かめ、今日の指値を決める。"""
        st = self.state["wick"]
        yesterday = done.index[-1]
        prev_close = float(done["close"].iloc[-1])
        filled = None
        if st["level"]:
            hj = h.copy()
            hj.index = hj.index.tz_convert("Asia/Tokyo").tz_localize(None)
            filled = wick_fill(hj[hj.index.floor("D") == yesterday], st["level"])
        if filled:
            px, at = filled
            ret = prev_close * (1 - WICK_EXIT_COST) / px - 1
            st["equity"] *= 1 + WICK_SIZE * ret
            st["fills"] += 1
            st["level"] = None  # 約定した指値は使い終わり
            self._append(os.path.join(self.state_dir, "wick_trades.csv"), ["date", "fill_time", "fill", "exit", "ret"],
                         [str(yesterday.date()), f"{at:%H:%M}", round(px), round(prev_close), round(ret, 4)])
        onchain = load_onchain_action(self.onchain_action, now_jst)
        sig = decide_wick(st["level"], prev_close, onchain["active"], halted, self.cur)
        if sig["kind"] == "place":
            st["level"] = sig["level"]
        elif sig["kind"] == "cancel":
            st["level"] = None
        st["last_date"] = str(today)
        kind = "filled" if filled else sig["kind"]
        print()
        if filled:
            print(f"指値: 昨日 {filled[1]:%H:%M} ごろ {fmt_money(filled[0], self.cur)} で約定したはず — まだ売っていなければ今すぐ成行で売る"
                  f"（ルールでは昨日の終値 {fmt_money(prev_close, self.cur)} で売却、{ret:+.2%}）")
        print(wick_headline(sig, self.cash, self.cur))
        print(f"  理由: {sig['reason']}")
        print(f"  ひげ取りの仮想成績: 評価額 {fmt_money(st['equity'], self.cur)}（約定 {st['fills']}回）、"
              f"今の指値 {fmt_money(st['level'], self.cur) if st['level'] else 'なし'}")
        print(f"WICK={kind}")

    @staticmethod
    def _append(path, header, row):
        new = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(header)
            w.writerow(row)

    def _save(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)

    # ---- 常駐ループ
    def run(self, once: bool = False, run_at_minute: int = 70) -> None:
        """once=False のときは毎日 JST 0時 + run_at_minute 分に実行する（既定 1:10）。"""
        def _handler(signum, frame):
            self._stop = True
            print("\n✋ 停止要求を受け付けました（状態は保存済み）")
            sys.stdout.flush()

        signal.signal(signal.SIGINT, _handler)
        signal.signal(signal.SIGTERM, _handler)
        self.tick()
        while not once and not self._stop:
            now = _jst_now(self.now_fn())
            nxt = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=run_at_minute)
            if nxt <= now:
                nxt += timedelta(days=1)
            print(f"⏳ 次回 {nxt:%Y-%m-%d %H:%M} (JST)")
            sys.stdout.flush()
            while datetime.now(tz=JST) < nxt and not self._stop:
                time.sleep(5)
            if not self._stop:
                self.tick()
