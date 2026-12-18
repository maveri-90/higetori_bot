#!/usr/bin/env python3
"""研究ログ #8: 深い指値のひげ取り（事前登録どおり。条件を変えない）。

  python research/wick_limit.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.strategy.trend_follow import to_daily  # noqa: E402
from src.utils.market_data import load_csv  # noqa: E402

THROUGH = 0.002            # 指値を 0.2% 以上下回ったら約定
EXIT_COST = 0.0012 + 0.002  # テイカー + 急落時のスリッページ
SPLIT = pd.Timestamp("2021-10-15")
PERIODS = {"評価 2018-07-30〜2024": ("2018-07-30", "2024-12-31"), "参考 2025〜2026-12-04": ("2025-01-01", "2026-12-04")}


def trades(h: pd.DataFrame, d: pd.DataFrame, x: float, exit_days: int, uptrend_only: bool) -> pd.DataFrame:
    hj = h.copy()
    hj.index = hj.index.tz_convert("Asia/Tokyo").tz_localize(None)
    day = hj.index.floor("D")
    sma = d["close"].rolling(200).mean()
    out = []
    dates = d.index
    for i in range(201, len(dates) - exit_days):
        today, prev = dates[i], dates[i - 1]
        if (today - prev).days != 1:
            continue
        if uptrend_only and not d.loc[prev, "close"] > sma.loc[prev]:
            continue
        lim = d.loc[prev, "close"] * (1 - x)
        if d.loc[today, "low"] > lim * (1 - THROUGH):
            continue
        bars = hj[day == today]
        hit = bars[bars["low"] <= lim * (1 - THROUGH)]
        if hit.empty:
            continue
        b = hit.iloc[0]
        px = min(lim, b["open"])
        exit_px = d.loc[dates[i + exit_days - 1], "close"] if exit_days else None
        ret = exit_px * (1 - EXIT_COST) / px - 1
        out.append({"date": today, "fill": px, "exit": exit_px, "ret": ret,
                    "uptrend": bool(d.loc[prev, "close"] > sma.loc[prev])})
    return pd.DataFrame(out)


def stats(r: pd.Series) -> str:
    n = len(r)
    if n == 0:
        return "約定 0回"
    t = r.mean() / (r.std(ddof=1) / np.sqrt(n)) if n > 1 and r.std(ddof=1) > 0 else float("nan")
    return (f"約定 {n:3d}回  平均 {r.mean():+.2%}  中央値 {r.median():+.2%}  t値 {t:+.2f}  "
            f"勝率 {(r > 0).mean():.0%}  最悪 {r.min():+.1%}")


def main():
    h = load_csv(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data/bitbank_BTCJPY_1h.csv"))
    d = to_daily(h)
    for x in (0.10, 0.15, 0.20):
        for exit_days, ylab in ((1, "Y1 その日の終値"), (2, "Y2 翌日の終値")):
            for up in (False, True):
                tag = "★本命 " if (x == 0.15 and exit_days == 1 and not up) else ""
                t = trades(h, d, x, exit_days, up)
                print(f"\n{tag}X={x:.0%} {ylab} {'上昇相場のみ' if up else '全期間'}")
                for pl, (s, e) in PERIODS.items():
                    sub = t[(t["date"] >= s) & (t["date"] <= e)] if len(t) else t
                    print(f"  {pl}: {stats(sub['ret']) if len(sub) else '約定 0回'}")
                    if pl.startswith("評価") and len(sub):
                        a, b = sub[sub["date"] < SPLIT], sub[sub["date"] >= SPLIT]
                        print(f"    前半: {stats(a['ret']) if len(a) else '約定 0回'}")
                        print(f"    後半: {stats(b['ret']) if len(b) else '約定 0回'}")
                        dn = sub[~sub["uptrend"]]
                        if not up and len(dn):
                            print(f"    うち下落相場: {stats(dn['ret'])}")
                if tag:
                    print("  約定日: " + ", ".join(f"{r.date:%Y-%m-%d}({r.ret:+.1%})" for r in t.itertuples()))


if __name__ == "__main__":
    main()
