#!/usr/bin/env python3
"""研究ログ #7 H-A: 初期の採掘報酬（〜2010年末）がまとまって使われた日のあと、価格は下がるか。

  python research/onchain_event_study.py --spends <early_coinbase_spends.csv> --period insample
  python research/onchain_event_study.py --spends <...> --period final      # 1回だけ

合図（事前登録どおり。変更しない）:
  E1: JST の1日に4件目の使用が入ったブロックの時刻（7日以内の再発は数えない）
  E2: 直近7日間（168時間）の合計が10件に達したブロックの時刻（同上）
  測定: 合図の時刻の次の1時間足の始値 → h 時間後の1時間足の始値。平常時（同じ期間の全時間）の平均を引いた超過リターン
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PERIODS = {"insample": ("2017-07-01", "2024-01-01"), "final": ("2024-01-01", "2026-12-05")}
HORIZONS = {"1日": 24, "3日": 72, "7日": 168}
COOLDOWN = pd.Timedelta(days=7)


def spend_times(path: str) -> pd.Series:
    df = pd.read_csv(path)
    t = pd.to_datetime(df["spend_time"].dropna().astype(int), unit="s", utc=True).dt.tz_convert("Asia/Tokyo")
    return t.sort_values().reset_index(drop=True)


def _cool(times: list) -> list:
    out = []
    for t in times:
        if not out or t - out[-1] > COOLDOWN:
            out.append(t)
    return out


def e1_events(t: pd.Series, k: int = 4) -> list:
    hits = []
    for _, g in t.groupby(t.dt.date):
        if len(g) >= k:
            hits.append(g.iloc[k - 1])
    return _cool(hits)


def e2_events(t: pd.Series, k: int = 10, window=pd.Timedelta(days=7)) -> list:
    v = t.to_numpy()
    hits = []
    j = 0
    for i in range(len(v)):
        while v[i] - v[j] > window:
            j += 1
        if i - j + 1 >= k:
            hits.append(t.iloc[i])
    return _cool(hits)


def load_price(path: str) -> pd.DataFrame:
    p = pd.read_csv(path)
    p.index = pd.to_datetime(p["timestamp"], unit="ms", utc=True).dt.tz_convert("Asia/Tokyo")
    return p


def study(events: list, price: pd.DataFrame, start: str, end: str) -> dict:
    tz = "Asia/Tokyo"
    s, e = pd.Timestamp(start, tz=tz), pd.Timestamp(end, tz=tz)
    o = price["open"]
    part = o[(o.index >= s) & (o.index < e)]
    res = {}
    for name, h in HORIZONS.items():
        fwd = (o.shift(-h) / o - 1)  # その足の始値 → h 時間後の始値（1時間足が抜けている所は時刻でずれる程度）
        base = fwd[(fwd.index >= s) & (fwd.index < e)].mean()
        rows = []
        for ev in events:
            if not (s <= ev < e):
                continue
            nxt = o.index[o.index > ev]
            if len(nxt) == 0:
                continue
            r = fwd.loc[nxt[0]]
            if np.isnan(r) or nxt[0] - ev > pd.Timedelta(hours=6):
                continue
            rows.append((ev, nxt[0], r))
        x = np.array([r for *_, r in rows]) - base
        n = len(x)
        t = x.mean() / (x.std(ddof=1) / np.sqrt(n)) if n >= 2 and x.std(ddof=1) > 0 else np.nan
        res[name] = {"n": n, "mean": x.mean() if n else np.nan, "t": t, "base": base,
                     "win": float((x + base > 0).mean()) if n else np.nan, "rows": rows}
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spends", required=True)
    ap.add_argument("--price", default=str(ROOT / "data/bitbank_BTCJPY_1h.csv"))
    ap.add_argument("--period", choices=list(PERIODS), required=True)
    a = ap.parse_args()
    t = spend_times(a.spends)
    price = load_price(a.price)
    s, e = PERIODS[a.period]
    print(f"期間: {s} 〜 {e}（{a.period}）  価格 {price.index[0]:%Y-%m-%d} 〜 {price.index[-1]:%Y-%m-%d}")
    for label, evs in (("E1（1日4件以上）", e1_events(t)), ("E2（7日10件以上）", e2_events(t))):
        r = study(evs, price, s, e)
        print(f"\n{label}")
        for name, v in r.items():
            print(f"  {name}: 件数 {v['n']:3d}  超過リターン平均 {v['mean']:+.2%}  t値 {v['t']:+.2f}"
                  f"  （平常時 {v['base']:+.2%}、上昇した割合 {v['win']:.0%}）")
        print("  合図の日時（3日の超過）: " + ", ".join(
            f"{ev:%Y-%m-%d %H:%M}({ret - r['3日']['base']:+.1%})" for ev, _, ret in r["3日"]["rows"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
