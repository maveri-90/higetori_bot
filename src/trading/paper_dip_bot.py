"""押し目買い戦略のペーパートレードボット（仮想資金・APIキー不要）。

毎時、確定した1時間足を取引所の公開APIから取得し、バックテストと同じ Engine に流す。
状態は JSON に保存するので、停止・再起動しても続きから動く。

実際の発注（本番モード）はまだ実装していない。README の「本番運用までのTODO」を参照。
"""
from __future__ import annotations

import csv
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone

import pandas as pd

from src.strategy.dip_buy import HOUR_MS, Engine, Params, compute_indicators
from src.utils.market_data import fetch_ohlcv_range, index_ms, to_frame

LOOKBACK_H = 24 * 10    # インジケーター計算に使う1時間足の本数（EMA/ATR の安定に十分な長さ）


def _now_ms() -> int:
    return int(time.time() * 1000)


def _fmt(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


class PaperDipBot:
    def __init__(self, p: Params, exchange: str, symbol: str, cash: float, state_dir: str):
        self.p = p
        self.exchange = exchange
        self.symbol = symbol
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        tag = f"{exchange}_{symbol.replace('/', '')}"
        self.state_path = os.path.join(state_dir, f"paper_{tag}.json")
        self.log_path = os.path.join(state_dir, f"paper_{tag}_events.csv")
        self.trades_path = os.path.join(state_dir, f"paper_{tag}_trades.csv")
        self.engine = Engine(p, cash)
        self.last_ts: int | None = None
        self._stop = False
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                st = json.load(f)
            self.engine.load_state(st["engine"])
            self.last_ts = st["last_ts"]
            print(f"📂 状態を復元: 最終処理 {_fmt(self.last_ts)}  資産 ¥{self.engine.last_eq:,.0f}")
        else:
            print(f"🆕 新規開始: 仮想資金 ¥{cash:,.0f}")
        sys.stdout.flush()

    # ---- データ取得
    def _fetch(self) -> tuple[pd.DataFrame, pd.Series]:
        now = _now_ms()
        hourly = to_frame(fetch_ohlcv_range(self.exchange, self.symbol, "1h", now - LOOKBACK_H * HOUR_MS))
        # まだ確定していない最新の足を除く
        hourly = hourly[index_ms(hourly.index) + HOUR_MS <= now]
        daily = to_frame(fetch_ohlcv_range(self.exchange, self.symbol, "1d",
                                           now - (self.p.sma_days + 30) * 24 * HOUR_MS))
        # 日足は取引所の日付区切りのまま使う（バックテストは JST 区切り。差は小さいが README に記載）
        daily_close = daily["close"]
        daily_close.index = daily_close.index.floor("D")
        return hourly, daily_close

    # ---- 1回分の処理
    def tick(self) -> None:
        try:
            hourly, daily_close = self._fetch()
        except Exception as e:
            print(f"⚠️ データ取得に失敗（次回再試行）: {e}")
            sys.stdout.flush()
            return
        if hourly.empty:
            print("⚠️ 1時間足が取得できませんでした")
            return
        ind = compute_indicators(hourly, self.p, daily_close=daily_close)
        ts_all = index_ms(ind.index)
        if self.last_ts is None:
            # 初回は過去の足で売買せず、最新の確定足から開始
            self.last_ts = int(ts_all[-2]) if len(ts_all) > 1 else int(ts_all[-1]) - HOUR_MS
        new = ind[ts_all > self.last_ts]
        if len(new) and int(index_ms(new.index)[0]) - self.last_ts > HOUR_MS:
            print(f"⚠️ {(int(index_ms(new.index)[0]) - self.last_ts) // HOUR_MS - 1} 本の足が欠けています（停止中の分は処理されません）")
        n_ev = len(self.engine.events)
        for ts, r in zip(index_ms(new.index), new.itertuples()):
            self.engine.step(int(ts), r.open, r.high, r.low, r.close, r.ema, r.atr, bool(r.signal), bool(r.bear))
            self.last_ts = int(ts)
        self._report(ind, self.engine.events[n_ev:])
        self._save()

    def _report(self, ind: pd.DataFrame, events: list[dict]) -> None:
        e = self.engine
        last = ind.iloc[-1]
        for ev in events:
            px = f" @¥{ev['price']:,.0f}" if ev["price"] else ""
            qty = f" {ev['qty']:.4f}BTC" if ev["qty"] else ""
            print(f"  🔔 {_fmt(ev['ts'])} {ev['type']}{qty}{px} {ev['note']}")
        state = "保有中" if e.btc > 0 else ("指値待ち" if e.orders else "待機")
        halt = " ⛔停止中" if (e.halt_day or e.halt_week) else ""
        dist = (last.close - last.ema) / last.atr if last.atr else float("nan")
        print(f"[{_fmt(self.last_ts)}] 終値 ¥{last.close:,.0f}  EMA乖離 {dist:+.1f}ATR  "
              f"状態:{state}{halt}  資産 ¥{e.last_eq:,.0f}  BTC {e.btc:.4f}  取引数 {len(e.trades)}")
        sys.stdout.flush()
        if events:
            new_file = not os.path.exists(self.log_path)
            with open(self.log_path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new_file:
                    w.writerow(["time", "type", "price", "qty", "note"])
                for ev in events:
                    w.writerow([_fmt(ev["ts"]), ev["type"], ev["price"], ev["qty"], ev["note"]])
        if e.trades:
            pd.DataFrame(e.trades).to_csv(self.trades_path, index=False)

    def _save(self) -> None:
        # trades / events は CSV に出しているので、状態ファイルには残高と注文状態だけ保存
        st = {"last_ts": self.last_ts, "engine": self.engine.to_state(),
              "trades": self.engine.trades, "saved_at": _fmt(_now_ms())}
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)
        self.engine.events.clear()

    def load_trades(self) -> None:
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.engine.trades = json.load(f).get("trades", [])

    # ---- 常駐ループ
    def run(self, once: bool = False, delay_s: int = 30) -> None:
        self.load_trades()

        def _handler(signum, frame):
            self._stop = True
            print("\n✋ 停止要求を受け付けました（状態は保存済み）")
            sys.stdout.flush()

        signal.signal(signal.SIGINT, _handler)
        signal.signal(signal.SIGTERM, _handler)
        self.tick()
        while not once and not self._stop:
            # 次の時間足が確定してから delay_s 秒後に実行
            wait = (HOUR_MS - _now_ms() % HOUR_MS) / 1000 + delay_s
            print(f"⏳ 次回 {_fmt(_now_ms() + int(wait * 1000))}")
            sys.stdout.flush()
            end = time.time() + wait
            while time.time() < end and not self._stop:
                time.sleep(1)  # Ctrl+C にすぐ反応できるよう短く区切る
            if not self._stop:
                self.tick()
