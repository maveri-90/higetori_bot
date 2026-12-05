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
                 fetch_fn: Callable[[int], pd.DataFrame] | None = None):
        self.candidates = candidates
        self.exchange, self.symbol, self.cash = exchange, symbol, float(cash)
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
        self.state: dict = {}
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.state = json.load(f)
        for name in candidates:
            self.state.setdefault(name, {"money": self.cash, "btc": 0.0, "last_date": None, "started": None})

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
        if all(self.state[n]["last_date"] == str(today) for n in self.candidates):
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
        print(f"[{_jst_now(now):%Y-%m-%d %H:%M}] 前日終値 ¥{done['close'].iloc[-1]:,.0f}  本日始値 ¥{open_px:,.0f}")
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
                print(f"  🔔 {name}: {'買い' if tr['side'] == 'buy' else '売り'} {tr['qty']:.6f} BTC @¥{tr['price']:,.0f}")
                self._append(self.trade_log, ["date", "candidate", "side", "price", "qty", "target"],
                             [str(today), name, tr["side"], round(tr["price"]), tr["qty"], round(tgt, 4)])
            print(f"  {name:<14} 目標 {tgt:.0%} / 保有 {w:.0%}  評価額 ¥{eq:,.0f}（開始 {st['started']} から {eq / self.cash - 1:+.2%}）")
            self._append(self.daily_log, ["date", "candidate", "open", "target", "weight", "equity", "halted"],
                         [str(today), name, round(open_px), round(tgt, 4), round(w, 4), round(eq), halted])
        self._save()
        sys.stdout.flush()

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
