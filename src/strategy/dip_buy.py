"""押し目買い戦略のコア（インジケーター計算 + 売買エンジン）。

バックテスト（backtest.py）とペーパートレード（paper_bot.py）の両方が
同じ Engine を使うので、検証したロジックがそのままボットで動きます。

時間軸: 1時間足。タイムスタンプはすべて UTC のミリ秒。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, asdict, fields

import numpy as np
import pandas as pd

HOUR_MS = 3_600_000
DAY_MS = 86_400_000
JST_OFFSET_MS = 9 * HOUR_MS


@dataclass
class Params:
    # --- エントリー条件 ---
    ema_len: int = 20            # 平均回帰の基準線 (EMA)
    atr_len: int = 14
    entry_atr_k: float = 2.5     # 終値が EMA - k*ATR より下 = 売られすぎ
    rsi_len: int = 2
    rsi_th: float = 10.0         # RSI(2) が この値未満から上向いたら「勢いが鈍った」
    vol_len: int = 20
    vol_mult: float = 3.0        # 出来高が平均の何倍で「投げ売り」とみなすか
    wick_ratio: float = 2.0      # 陽線の下ヒゲ >= 実体 * ratio
    crash_24h: float = -0.15     # 24時間で これ以上下げている最中は新規エントリー停止
    sma_days: int = 200          # 日足SMA。下回っている間はポジション縮小
    # --- 分割指値（シグナル足の終値から ATR 何本分下に置くか / 資金配分） ---
    ladder_atr: tuple = (0.5, 1.5, 3.0)
    ladder_w: tuple = (0.25, 0.35, 0.40)
    order_expiry_h: int = 12     # 指値の有効時間
    # --- 手仕舞い ---
    stop_atr: float = 1.5        # 最下段の指値から さらに ATR*k 下で損切り
    tp1_frac: float = 0.5        # EMA 到達で何割利確するか
    tp1_min_gain: float = 0.003  # EMA が平均単価+この率より上の時だけ TP1 を使う
    tp2_gain: float = 0.03       # 平均単価 + この率で残りを利確
    time_stop_h: int = 48        # 最初の約定から この時間で強制手仕舞い
    # --- 資金管理 ---
    risk_per_trade: float = 0.015   # 損切り時の損失 = 資産のこの割合まで
    max_pos_frac: float = 1.0       # 1トレードで使う資金の上限（現物なので最大 1.0）
    bear_pos_mult: float = 0.5      # 日足SMA200 割れの時の上限倍率
    daily_loss_halt: float = -0.04  # 日次損失がこれに達したら当日の新規停止（JST基準）
    weekly_loss_halt: float = -0.08 # 週次損失がこれに達したら当週の新規停止
    # --- コスト / 取引所仕様（config.json のプロファイルで上書き） ---
    maker_fee: float = -0.0002   # マイナス = リベート
    taker_fee: float = 0.0012
    slippage: float = 0.0005     # 成行・逆指値の不利約定
    min_qty: float = 0.0001      # 最小注文数量 (BTC)
    qty_step: float = 0.0001     # 数量の刻み

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        names = {f.name for f in fields(cls)}
        d = {k: v for k, v in d.items() if not k.startswith("_")}  # "_" 始まりはコメント扱い
        unknown = set(d) - names
        if unknown:
            raise ValueError(f"未知のパラメータ: {sorted(unknown)}")
        d = {k: tuple(v) if isinstance(v, list) else v for k, v in d.items()}
        return cls(**d)


def load_params(config_path: str | None, profile: str | None, overrides: dict | None = None) -> Params:
    d: dict = {}
    if config_path:
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
        d.update(cfg.get("strategy", {}))
        if profile:
            if profile not in cfg.get("profiles", {}):
                raise ValueError(f"profile '{profile}' が config にありません")
            d.update(cfg["profiles"][profile])
    if overrides:
        d.update(overrides)
    return Params.from_dict(d)


# ---------------------------------------------------------------- インジケーター

def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _atr(df: pd.DataFrame, n: int) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _rsi(s: pd.Series, n: int) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    r = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    return r.where(dn != 0, 100.0)


def compute_indicators(df: pd.DataFrame, p: Params, daily_close: pd.Series | None = None) -> pd.DataFrame:
    """df: UTC DatetimeIndex の1時間足 (open, high, low, close, volume)。
    各行の値はその足の「確定後」に分かる値だけで計算する（先読みなし）。"""
    out = df.copy()
    c = out["close"]
    out["ema"] = _ema(c, p.ema_len)
    out["atr"] = _atr(out, p.atr_len)
    out["rsi"] = _rsi(c, p.rsi_len)

    # 日足 SMA は「前日までの日足」で計算し、当日の各時間足に割り当てる（JST の日付で区切る）
    if daily_close is None:
        jst = c.copy()
        jst.index = jst.index + pd.Timedelta(hours=9)
        daily_close = jst.resample("1D").last().dropna()
    sma = daily_close.rolling(p.sma_days).mean().shift(1)
    day_key = (out.index + pd.Timedelta(hours=9)).floor("D")
    out["sma_d"] = sma.reindex(day_key).to_numpy()
    out["bear"] = ~(c >= out["sma_d"])  # データ不足 (NaN) のときも保守的に bear 扱い

    stretched = c < out["ema"] - p.entry_atr_k * out["atr"]
    rsi_prev = out["rsi"].shift(1)
    rsi_turn = (rsi_prev < p.rsi_th) & (out["rsi"] > rsi_prev)
    body = (c - out["open"]).abs()
    lower_wick = out[["open", "close"]].min(axis=1) - out["low"]
    hammer = (c > out["open"]) & (lower_wick >= p.wick_ratio * body) & (lower_wick >= 0.5 * out["atr"])
    vol_spike = out["volume"] > p.vol_mult * out["volume"].rolling(p.vol_len).mean().shift(1)
    crashing = c / c.shift(24) - 1 < p.crash_24h

    warm = np.arange(len(out)) >= max(p.ema_len, p.atr_len, p.vol_len) * 3
    out["sig_confirm"] = rsi_turn | hammer | vol_spike
    out["signal"] = stretched & out["sig_confirm"] & ~crashing & warm & out["atr"].gt(0)
    return out


# ---------------------------------------------------------------- 売買エンジン

def _floor_step(q: float, step: float) -> float:
    return math.floor(q / step + 1e-9) * step


class Engine:
    """1時間足を1本ずつ受け取り、約定・手仕舞い・新規発注を進める。

    約定判定は保守的に:
      * 指値買いは 安値 <= 指値 で約定（窓を開けて下に始まれば始値で約定）
      * 同じ足で指値約定と損切り水準の両方に触れたら、損切りが起きたとみなす
      * 約定した足では利確を判定しない（足の中の値動きの順番が分からないため）
    """

    STATE_KEYS = ["cash", "btc", "orders", "expire_ts", "stop", "tp1_done", "first_fill_ts",
                  "trade", "prev_ema", "last_eq", "day_key", "day_start_eq", "week_key",
                  "week_start_eq", "halt_day", "halt_week", "unfilled_signals"]

    def __init__(self, p: Params, cash: float):
        self.p = p
        self.cash = float(cash)
        self.btc = 0.0
        self.orders: list[dict] = []
        self.expire_ts: int | None = None
        self.stop: float | None = None
        self.tp1_done = False
        self.first_fill_ts: int | None = None
        self.trade: dict | None = None
        self.prev_ema: float | None = None
        self.last_eq = float(cash)
        self.day_key = self.week_key = None
        self.day_start_eq = self.week_start_eq = float(cash)
        self.halt_day = self.halt_week = False
        self.unfilled_signals = 0
        self.trades: list[dict] = []
        self.events: list[dict] = []

    # ---- 永続化（ペーパーボット用）
    def to_state(self) -> dict:
        return {k: getattr(self, k) for k in self.STATE_KEYS}

    def load_state(self, st: dict) -> None:
        for k in self.STATE_KEYS:
            if k in st:
                setattr(self, k, st[k])

    # ---- 内部ヘルパー
    def _event(self, ts, kind, price=None, qty=None, note=""):
        self.events.append({"ts": ts, "type": kind, "price": price, "qty": qty, "note": note})

    def _buy(self, ts, px, qty):
        fee = px * qty * self.p.maker_fee
        self.cash -= px * qty + fee
        self.btc += qty
        self.trade["cost"] += px * qty + fee
        self.trade["qty_in"] += qty
        if self.first_fill_ts is None:
            self.first_fill_ts = ts
            self.trade["entry_ts"] = ts
        self._event(ts, "BUY", px, qty, "ladder fill")

    def _sell(self, ts, px, qty, fee_rate, reason):
        qty = min(qty, self.btc)
        self.cash += px * qty * (1 - fee_rate)
        self.btc -= qty
        if self.btc < self.p.qty_step / 2:
            self.btc = 0.0
        self.trade["proceeds"] += px * qty * (1 - fee_rate)
        self.trade["exits"].append(reason)
        self._event(ts, "SELL", px, qty, reason)
        if self.btc == 0.0:
            self.orders = []  # 全決済したら残りの指値は取消
            self._close_trade(ts)

    def _close_trade(self, ts):
        t = self.trade
        pnl = t["proceeds"] - t["cost"]
        self.trades.append({
            "signal_ts": t["signal_ts"], "entry_ts": t["entry_ts"], "exit_ts": ts,
            "avg_price": t["cost"] / t["qty_in"], "qty": t["qty_in"], "cost": t["cost"],
            "pnl": pnl, "pnl_pct": pnl / t["cost"], "exits": "+".join(t["exits"]),
            "hours": (ts - t["entry_ts"]) / HOUR_MS,
        })
        self.trade = None
        self.stop = None
        self.first_fill_ts = None
        self.tp1_done = False

    def _avg(self):
        return self.trade["cost"] / self.trade["qty_in"]

    # ---- メイン: 1本の足を処理
    def step(self, ts: int, o: float, h: float, l: float, c: float,
             ema: float, atr: float, signal: bool, bear: bool) -> None:
        p = self.p

        # 日次・週次の損失ストッパー（JST 基準）
        dk = (ts + JST_OFFSET_MS) // DAY_MS
        wk = (dk + 3) // 7  # 月曜始まり
        if dk != self.day_key:
            self.day_key, self.day_start_eq, self.halt_day = dk, self.last_eq, False
        if wk != self.week_key:
            self.week_key, self.week_start_eq, self.halt_week = wk, self.last_eq, False

        # 1) 指値の約定
        filled_now = False
        if self.orders:
            for od in self.orders:
                if l <= od["price"]:
                    self._buy(ts, min(o, od["price"]), od["qty"])
                    od["filled"] = True
                    filled_now = True
            self.orders = [od for od in self.orders if not od.get("filled")]

        # 2) 手仕舞い
        if self.btc > 0:
            if l <= self.stop:
                self._sell(ts, min(o, self.stop) * (1 - p.slippage), self.btc, p.taker_fee, "stop")
            elif not filled_now:
                avg = self._avg()
                lvl1 = self.prev_ema
                if (not self.tp1_done and lvl1 is not None and lvl1 >= avg * (1 + p.tp1_min_gain) and h >= lvl1):
                    q = _floor_step(self.btc * p.tp1_frac, p.qty_step)
                    if self.btc - q < p.min_qty:
                        q = self.btc
                    if q >= p.min_qty or q == self.btc:
                        self.orders = []  # 利確が始まったら買い増しはやめる
                        self.tp1_done = True
                        self._sell(ts, max(o, lvl1), q, p.maker_fee, "tp1")
                if self.btc > 0:
                    lvl2 = avg * (1 + p.tp2_gain)
                    if h >= lvl2:
                        self._sell(ts, max(o, lvl2), self.btc, p.maker_fee, "tp2")
                if self.btc > 0 and ts - self.first_fill_ts >= p.time_stop_h * HOUR_MS:
                    self._sell(ts, c * (1 - p.slippage), self.btc, p.taker_fee, "time")

        # 3) 指値の期限切れ
        if self.orders and ts >= self.expire_ts:
            self.orders = []
            self._event(ts, "CANCEL", note="ladder expired")
        if self.trade is not None and not self.orders and self.btc == 0 and self.trade["qty_in"] == 0:
            self.trade = None
            self.stop = None
            self.unfilled_signals += 1

        # 4) 評価額と損失ストッパー
        eq = self.cash + self.btc * c
        self.last_eq = eq
        if eq / self.day_start_eq - 1 <= p.daily_loss_halt and not self.halt_day:
            self.halt_day = True
            self._event(ts, "HALT", note="daily loss limit")
        if eq / self.week_start_eq - 1 <= p.weekly_loss_halt and not self.halt_week:
            self.halt_week = True
            self._event(ts, "HALT", note="weekly loss limit")

        # 5) 新規シグナル → 分割指値を置く（次の足から有効）
        if (signal and self.trade is None and not self.halt_day and not self.halt_week
                and atr == atr and atr > 0):
            self._place_ladder(ts, c, atr, bear, eq)

        self.prev_ema = ema

    def _place_ladder(self, ts, c, atr, bear, eq):
        p = self.p
        levels = [c - k * atr for k in p.ladder_atr]
        stop = levels[-1] - p.stop_atr * atr
        if stop <= 0:
            return
        # 全段約定して損切りになった場合の損失率（手数料・スリッページ込み）
        exit_px = stop * (1 - p.slippage) * (1 - p.taker_fee)
        loss_frac = sum(w * (1 - exit_px / (L * (1 + p.maker_fee))) for w, L in zip(p.ladder_w, levels))
        notional = eq * p.risk_per_trade / loss_frac
        cap = eq * p.max_pos_frac * (p.bear_pos_mult if bear else 1.0)
        notional = min(notional, cap, self.cash / (1 + max(p.maker_fee, 0)))
        orders = []
        for w, L in zip(p.ladder_w, levels):
            q = _floor_step(w * notional / L, p.qty_step)
            if q >= p.min_qty:
                orders.append({"price": L, "qty": q})
        if not orders:
            self._event(ts, "SKIP", note="注文数量が最小単位未満")
            return
        self.orders = orders
        self.expire_ts = ts + p.order_expiry_h * HOUR_MS
        self.stop = stop
        self.tp1_done = False
        self.first_fill_ts = None
        self.trade = {"signal_ts": ts, "entry_ts": None, "cost": 0.0, "qty_in": 0.0, "proceeds": 0.0, "exits": []}
        self._event(ts, "LADDER", c, sum(od["qty"] for od in orders),
                    "levels=" + ",".join(f"{od['price']:.0f}" for od in orders) + f" stop={stop:.0f}" + (" bear" if bear else ""))

    def close_all(self, ts, c, reason="end"):
        """検証期間の終わりなどで、全ポジションを成行で閉じる。"""
        self.orders = []
        if self.btc > 0:
            self._sell(ts, c * (1 - self.p.slippage), self.btc, self.p.taker_fee, reason)
        elif self.trade is not None:
            self.trade = None
            self.stop = None
        self.last_eq = self.cash
