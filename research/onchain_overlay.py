#!/usr/bin/env python3
"""研究ログ #7 H-C: トレンドフォロー（#6 の2候補、上限30%）に E1 の合図を重ねて3つの型を比べる。

  型1 何もしない / 型2 合図から3日間 保有0% / 型3 合図から3日間 資金の30%をショート
同じ計算方法（始値→翌日始値、売買ごとに手数料0.12%+スリッページ0.05%、ショートは資金調達率 1日0.03%）で比べる。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research"))
from onchain_event_study import e1_events, spend_times  # noqa: E402
from src.strategy.trend_follow import target_weights, to_daily  # noqa: E402
from src.trading.paper_trend_bot import DEFAULT_CANDIDATES  # noqa: E402
from src.utils.market_data import load_csv  # noqa: E402

COST = 0.0012 + 0.0005
FUNDING = 0.0003
N_DAYS = 3
PERIODS = {"検証用 2018-07〜2023": ("2018-07-30", "2023-12-31"), "最終確認用 2024〜2026-12-04": ("2024-01-01", "2026-12-04")}


def overlay_days(events, index) -> pd.Series:
    flag = pd.Series(False, index=index)
    for ev in events:
        d0 = pd.Timestamp(ev.tz_localize(None).normalize()) + pd.Timedelta(days=1)  # 合図の翌日（JST 0時の始値）から
        flag.loc[d0:d0 + pd.Timedelta(days=N_DAYS - 1)] = True
    return flag


def run(d, w_trend, flag, variant, start, end):
    w = w_trend.shift(1).fillna(0.0)  # 前日終値で決まった目標を当日の始値で
    if variant == 2:
        w = w.where(~flag, 0.0)
    elif variant == 3:
        w = w.where(~flag, -0.3)
    sub = d.loc[start:end]
    w = w.loc[sub.index].to_numpy()
    o = sub["open"].to_numpy()
    nxt = np.append(o[1:], sub["close"].iloc[-1])
    eq, cur, out = 1.0, 0.0, []
    for i in range(len(sub)):
        if abs(w[i] - cur) > 1e-9:
            eq *= 1 - abs(w[i] - cur) * COST
            cur = w[i]
        eq *= 1 + cur * (nxt[i] / o[i] - 1) - (FUNDING if cur < 0 else 0.0) * abs(cur)
        out.append(eq)
    s = pd.Series(out, index=sub.index)
    r = s.pct_change().dropna()
    years = (s.index[-1] - s.index[0]).days / 365.25
    return {"年率": s.iloc[-1] ** (1 / years) - 1, "最大DD": float((s / s.cummax() - 1).min()),
            "シャープ": float(r.mean() / r.std() * np.sqrt(365)) if r.std() > 0 else 0.0}


def main():
    spends = sys.argv[1]
    d = to_daily(load_csv(str(ROOT / "data/bitbank_BTCJPY_1h.csv")))
    flag = overlay_days(e1_events(spend_times(spends)), d.index)
    for name, p in DEFAULT_CANDIDATES.items():
        w = target_weights(d, p)
        print(f"\n{name}")
        for pl, (s, e) in PERIODS.items():
            n_on = int(((w.shift(1) > 0) & flag).loc[s:e].sum())
            print(f"  {pl}（合図の期間 {int(flag.loc[s:e].sum())}日、うち保有中 {n_on}日）")
            for v, lab in ((1, "型1 何もしない"), (2, "型2 3日間 保有0%"), (3, "型3 3日間 30%ショート")):
                m = run(d, w, flag, v, s, e)
                print(f"    {lab:<16} 年率 {m['年率']:+.2%}  最大DD {m['最大DD']:.2%}  シャープ {m['シャープ']:.2f}")


if __name__ == "__main__":
    main()
