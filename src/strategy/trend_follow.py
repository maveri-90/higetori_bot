"""案A: 日足のトレンドフォロー（現物ロングのみ、レバレッジなし）。

「元の価格に戻る」ことを前提にせず、上昇トレンドの間だけ持ち、崩れたら手放す。
ルール（日足、日付は JST 区切り）:
  - sma      : 終値 > SMA(n) なら保有、下回ったら手放す
  - donchian : 終値が直近 entry_n 日の高値を超えたら買い、直近 exit_n 日の安値を割ったら手放す
  - vol_target を指定すると、直近 vol_n 日の値動き（年率換算）が大きいほど保有比率を下げる
執行: 当日終値でシグナルを判定し、翌日の始値で成行（テイカー手数料 + スリッページ）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class TrendParams:
    rule: str = "sma"               # "sma" または "donchian"
    sma_n: int = 100
    entry_n: int = 20
    exit_n: int = 10
    vol_target: float | None = None  # 例: 0.5 = 年率50%
    vol_n: int = 30
    max_weight: float = 1.0         # 保有比率の上限。急落時の損失 ≒ 保有比率 × 下落率 を抑える（#5）
    rebalance_band: float = 0.2     # 保有比率のずれがこれ未満なら売買しない（手数料の節約）
    taker_fee: float = 0.0012
    slippage: float = 0.0005

    @property
    def label(self) -> str:
        base = f"SMA{self.sma_n}" if self.rule == "sma" else f"高値{self.entry_n}日/安値{self.exit_n}日"
        return (base + (f" +ボラ調整{self.vol_target:.0%}" if self.vol_target else "")
                + (f" 上限{self.max_weight:.0%}" if self.max_weight < 1 else ""))


def to_daily(df_h: pd.DataFrame) -> pd.DataFrame:
    """1時間足を JST の日足にまとめる（インデックスは JST の日付、tz なし）。"""
    h = df_h.copy()
    h.index = h.index.tz_convert("Asia/Tokyo").tz_localize(None)
    d = h.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return d.dropna()


def target_weights(d: pd.DataFrame, p: TrendParams) -> pd.Series:
    """各日の終値時点で決まる「目標保有比率」（0〜1）。翌日の始値で執行する。"""
    c = d["close"]
    if p.rule == "sma":
        sma = c.rolling(p.sma_n).mean()
        w = (c > sma).astype(float).where(sma.notna(), 0.0)
    elif p.rule == "donchian":
        hi = d["high"].rolling(p.entry_n).max().shift(1)
        lo = d["low"].rolling(p.exit_n).min().shift(1)
        state, vals = 0.0, []
        for ci, h_, l_ in zip(c.to_numpy(), hi.to_numpy(), lo.to_numpy()):
            if state == 0.0 and h_ == h_ and ci > h_:
                state = 1.0
            elif state == 1.0 and l_ == l_ and ci < l_:
                state = 0.0
            vals.append(state)
        w = pd.Series(vals, index=d.index)
    else:
        raise ValueError(f"未知のルール: {p.rule}")
    if p.vol_target:
        vol = np.log(c).diff().rolling(p.vol_n).std() * np.sqrt(365)
        w = w * (p.vol_target / vol).clip(upper=1.0).fillna(0.0)
    return w * p.max_weight


def rebalance(money: float, btc: float, open_px: float, tgt: float, p: TrendParams):
    """始値 open_px で、保有比率を目標 tgt に合わせる（バックテストとペーパートレードで共通）。
    戻り値: (現金, BTC数量, 売買記録 or None)"""
    value_open = money + btc * open_px
    cur_w = btc * open_px / value_open if value_open > 0 else 0.0
    need = abs(tgt - cur_w) >= p.rebalance_band or (tgt == 0 and btc > 0) or (tgt > 0 and btc == 0 and tgt >= 0.05)
    if not need or abs(tgt - cur_w) <= 1e-9:
        return money, btc, None
    delta_value = tgt * value_open - btc * open_px
    if delta_value > 0:   # 買い
        px = open_px * (1 + p.slippage)
        qty = delta_value / (px * (1 + p.taker_fee))
        money -= qty * px * (1 + p.taker_fee)
        btc += qty
    else:                 # 売り
        px = open_px * (1 - p.slippage)
        qty = min(btc, -delta_value / open_px)
        money += qty * px * (1 - p.taker_fee)
        btc -= qty
        if btc < 1e-12:
            btc = 0.0
    return money, btc, {"side": "buy" if delta_value > 0 else "sell", "price": px, "qty": qty, "weight": tgt}


def simulate_trend(d: pd.DataFrame, p: TrendParams, cash: float, start=None, end=None):
    """日足で売買をシミュレーションする。戻り値: (評価額の日次系列, 売買記録)。"""
    w_all = target_weights(d, p)
    sub = d.loc[start:end]
    w_prev = w_all.shift(1).loc[sub.index].fillna(0.0).to_numpy()  # 前日終値で決まった目標
    o, c = sub["open"].to_numpy(), sub["close"].to_numpy()
    btc, money = 0.0, float(cash)
    eq = np.empty(len(sub))
    trades = []
    for i in range(len(sub)):
        money, btc, tr = rebalance(money, btc, o[i], w_prev[i], p)
        if tr:
            trades.append({"date": sub.index[i], **tr})
        eq[i] = money + btc * c[i]
    return pd.Series(eq, index=sub.index, name="equity"), trades


def perf(eq: pd.Series, cash: float) -> dict:
    """日次の評価額から成績をまとめる。"""
    if len(eq) < 2:
        return {}
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    r = eq.pct_change().dropna()
    return {
        "リターン": eq.iloc[-1] / cash - 1,
        "年率": (eq.iloc[-1] / cash) ** (1 / years) - 1 if years > 0 else np.nan,
        "最大DD": float((eq / eq.cummax() - 1).min()),
        "シャープ": float(r.mean() / r.std() * np.sqrt(365)) if r.std() > 0 else 0.0,
    }


# ---------------------------------------------------------------- ストレステスト

def _shock_factor(n: int, kind: str) -> np.ndarray:
    """ショック開始日からの価格倍率（n 日分）。過去に例のない値動きを人工的に作る。"""
    f = np.ones(n)
    if kind == "1日で-30%":
        f[:] = 0.70
    elif kind == "30日で-70%":
        k = min(30, n)
        f[:k] = np.exp(np.linspace(np.log(0.97), np.log(0.30), k))
        f[k:] = 0.30
    elif kind == "急落→反発→確定で暴落":
        # 噂で -40%（5日）→ 否定報道で戻す（10日で 0.95）→ 本当に確定して 0.25 まで（20日）
        path = np.concatenate([
            np.exp(np.linspace(np.log(0.9), np.log(0.60), 5)),
            np.exp(np.linspace(np.log(0.65), np.log(0.95), 10)),
            np.exp(np.linspace(np.log(0.85), np.log(0.25), 20)),
        ])
        k = min(len(path), n)
        f[:k] = path[:k]
        f[k:] = 0.25
    else:
        raise ValueError(kind)
    return f


SHOCKS = ["1日で-30%", "30日で-70%", "急落→反発→確定で暴落"]


def apply_shock(d: pd.DataFrame, at: int, kind: str) -> pd.DataFrame:
    """at 日目（位置）からショックを入れた日足を返す。ショック前は元のまま。"""
    out = d.copy()
    n = len(d) - at
    f_close = np.concatenate([np.ones(at), _shock_factor(n, kind)])
    f_open = np.concatenate([[1.0], f_close[:-1]])
    if kind == "1日で-30%":
        f_open[at] = f_close[at]  # 窓を開けて下に始まる（逃げられない）
    out["open"] = d["open"] * f_open
    out["close"] = d["close"] * f_close
    out["high"] = np.maximum(d["high"] * np.maximum(f_open, f_close), out[["open", "close"]].max(axis=1))
    out["low"] = np.minimum(d["low"] * np.minimum(f_open, f_close), out[["open", "close"]].min(axis=1))
    return out


def stress_test(d: pd.DataFrame, p: TrendParams, kind: str, horizon: int = 120, step: int = 30,
                warmup: int = 260) -> pd.DataFrame:
    """毎月（step 日ごと）ショックの開始日をずらし、ショック開始から horizon 日間の
    「ショック直前からの最大下落」を、戦略と BTC 保有で比べる。"""
    rows = []
    for at in range(warmup, len(d) - horizon, step):
        shocked = apply_shock(d.iloc[: at + horizon], at, kind)
        eq, _ = simulate_trend(shocked, p, 100_000, shocked.index[at - warmup + 1], None)
        base = eq.loc[: shocked.index[at - 1]].iloc[-1]
        after = eq.loc[shocked.index[at]:]
        hold = shocked["close"].iloc[at:]
        hold_base = shocked["close"].iloc[at - 1]
        rows.append({
            "開始": shocked.index[at],
            "保有比率": target_weights(shocked, p).iloc[at - 1],
            "戦略の最大下落": after.min() / base - 1,
            "戦略の120日後": after.iloc[-1] / base - 1,
            "BTCの最大下落": hold.min() / hold_base - 1,
        })
    return pd.DataFrame(rows)
