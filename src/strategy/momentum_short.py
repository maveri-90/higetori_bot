"""仮説 H1: 「EMA20 から大きく下に離れたら、1〜3日は下落が続く」を狙う短期ショート。

docs/research_log.md の #2（イベントスタディ）の結果1 から立てた仮説。
ルール（1時間足）:
  - 入口: 終値が EMA20 − ATR×k を初めて下回った足の確定で判定し、次の足の始値で成行ショート
  - 出口: hold_h 時間経過で成行決済。stop_atr を指定した場合は、入口価格 + ATR×stop_atr で損切り
  - bear_only: 日足SMA200 より下（下落相場）のときだけ入る
  - コスト: テイカー手数料 + スリッページを往復、建玉の保有コストを時間割りで計上
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from src.utils.market_data import index_ms

HOUR_MS = 3_600_000


@dataclass
class ShortParams:
    entry_k: float = 3.0
    hold_h: int = 24
    stop_atr: float | None = None
    bear_only: bool = False
    leverage: float = 1.0           # 建玉 = 資産 × leverage（国内の暗号資産信用取引は最大2倍）
    taker_fee: float = 0.0012       # 要確認: 信用取引の手数料は現物と異なる場合がある
    slippage: float = 0.0005
    holding_fee_per_day: float = 0.0004  # 建玉の保有コスト（1日あたり、建玉金額に対して）。要確認


class ShortResult:
    """runner.metrics() にそのまま渡せる形の結果。"""

    def __init__(self):
        self.trades: list[dict] = []
        self.unfilled_signals = 0


def add_short_indicators(ind: pd.DataFrame) -> pd.DataFrame:
    """compute_indicators() 済みの DataFrame（ema, atr, bear 列）に z を足す。"""
    out = ind.copy()
    out["z"] = (out["close"] - out["ema"]) / out["atr"]
    return out


def simulate_short(ind: pd.DataFrame, p: ShortParams, cash: float, start=None, end=None):
    sub = ind.loc[start:end]
    o, h, c = (sub[k].to_numpy() for k in ["open", "high", "close"])
    z, atr, bear = sub["z"].to_numpy(), sub["atr"].to_numpy(), sub["bear"].to_numpy()
    ts = index_ms(sub.index)
    n = len(sub)
    res = ShortResult()
    eq = np.empty(n)
    equity = float(cash)
    pos = None   # dict(entry, qty, notional, i0, stop, fee_in)
    pending = False

    for i in range(n):
        # 1) 前の足で出たシグナルを、この足の始値で約定
        if pending and pos is None:
            px = o[i] * (1 - p.slippage)               # 売りなので不利な方向 = 安く約定
            notional = equity * p.leverage
            qty = notional / px
            stop = px + p.stop_atr * atr[i - 1] if p.stop_atr else None
            pos = {"entry": px, "qty": qty, "notional": notional, "i0": i, "stop": stop,
                   "fee_in": notional * p.taker_fee}
        pending = False

        # 2) 決済判定
        if pos is not None:
            exit_px, reason = None, None
            if pos["stop"] is not None and h[i] >= pos["stop"]:
                exit_px, reason = max(o[i], pos["stop"]) * (1 + p.slippage), "stop"
            elif i - pos["i0"] + 1 >= p.hold_h:
                exit_px, reason = c[i] * (1 + p.slippage), "time"
            if exit_px is not None:
                hours = i - pos["i0"] + 1
                fee_out = exit_px * pos["qty"] * p.taker_fee
                holding = pos["notional"] * p.holding_fee_per_day * hours / 24
                gross = pos["qty"] * (pos["entry"] - exit_px)
                pnl = gross - pos["fee_in"] - fee_out - holding
                equity += pnl
                res.trades.append({
                    "signal_ts": int(ts[pos["i0"] - 1]), "entry_ts": int(ts[pos["i0"]]), "exit_ts": int(ts[i]),
                    "avg_price": pos["entry"], "qty": pos["qty"], "cost": pos["notional"],
                    "pnl": pnl, "pnl_pct": pnl / pos["notional"], "exits": reason, "hours": float(hours),
                    "gross_pct": gross / pos["notional"],
                })
                pos = None

        # 3) 評価額（含み損益込み）
        eq[i] = equity + (pos["qty"] * (pos["entry"] - c[i]) if pos else 0.0)

        # 4) 新規シグナル: z が -k を「下に抜けた」足だけ（同じ下落で何度も入らない）
        if pos is None and i > 0 and i + 1 < n and z[i] <= -p.entry_k and z[i - 1] > -p.entry_k:
            if not p.bear_only or bear[i]:
                pending = True

    # 期間の終わりで決済
    if pos is not None and n:
        exit_px = c[-1] * (1 + p.slippage)
        hours = n - pos["i0"]
        pnl = pos["qty"] * (pos["entry"] - exit_px) - pos["fee_in"] - exit_px * pos["qty"] * p.taker_fee \
            - pos["notional"] * p.holding_fee_per_day * hours / 24
        equity += pnl
        res.trades.append({"signal_ts": int(ts[pos["i0"] - 1]), "entry_ts": int(ts[pos["i0"]]),
                           "exit_ts": int(ts[-1]), "avg_price": pos["entry"], "qty": pos["qty"],
                           "cost": pos["notional"], "pnl": pnl, "pnl_pct": pnl / pos["notional"],
                           "exits": "end", "hours": float(hours),
                           "gross_pct": pos["qty"] * (pos["entry"] - exit_px) / pos["notional"]})
        eq[-1] = equity
    return res, pd.Series(eq, index=sub.index, name="equity")
