"""研究ログ #6: 封印データ（2025-01-01 以降）での最終確認。事前登録した2候補だけを評価する。

実行: python research/holdout_check.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.strategy.trend_follow import TrendParams, perf, simulate_trend, target_weights, to_daily  # noqa: E402
from src.utils.market_data import load_csv  # noqa: E402

START = "2025-01-01"
CASH = 100_000
CANDIDATES = {
    "候補1 高値55/安値20 +ボラ調整 上限30%": TrendParams(rule="donchian", entry_n=55, exit_n=20, vol_target=0.5, max_weight=0.3),
    "候補2 SMA50 +ボラ調整 上限30%": TrendParams(rule="sma", sma_n=50, vol_target=0.5, max_weight=0.3),
}


def main():
    d = to_daily(load_csv(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data" / "bitbank_BTCJPY_1h.csv")))
    # 最新日は未確定の足なので除く
    d = d.iloc[:-1] if d.index[-1].date() == pd.Timestamp.now(tz="Asia/Tokyo").date() else d
    hold = d.loc[START:, "close"]
    bh = hold / hold.iloc[0] * CASH
    mix = CASH * 0.7 + CASH * 0.3 * hold / hold.iloc[0]   # 参考: 常に BTC 30%（リバランスなし）
    rows = [{"戦略": "BTC 保有（基準）", **perf(bh, CASH), "最悪の1日": bh.pct_change().min(), "売買": 0, "平均保有比率": 1.0},
            {"戦略": "参考: 常に BTC 30%", **perf(mix, CASH), "最悪の1日": mix.pct_change().min(), "売買": 0, "平均保有比率": np.nan}]
    curves = {}
    for name, p in CANDIDATES.items():
        eq, trades = simulate_trend(d, p, CASH, START, None)
        w = target_weights(d, p).shift(1).loc[START:]
        rows.append({"戦略": name, **perf(eq, CASH), "最悪の1日": eq.pct_change().min(), "売買": len(trades),
                     "平均保有比率": w.mean()})
        curves[name] = (eq, trades, w)
    t = pd.DataFrame(rows)
    print(f"📋 封印データでの最終確認  期間 {hold.index[0]:%Y-%m-%d} 〜 {hold.index[-1]:%Y-%m-%d}")
    view = t.copy()
    for c in ["リターン", "年率", "最大DD", "最悪の1日", "平均保有比率"]:
        view[c] = view[c].map(lambda v: "-" if pd.isna(v) else f"{v*100:+.1f}%" if c != "平均保有比率" else f"{v*100:.0f}%")
    view["シャープ"] = view["シャープ"].map(lambda v: f"{v:.2f}")
    print(view.to_string(index=False))

    base = t.iloc[0]
    print("\n=== 合格判定（事前登録の基準） ===")
    for _, r in t.iloc[2:].iterrows():
        dd_ok = r["最大DD"] > base["最大DD"]
        sh_ok = r["シャープ"] >= base["シャープ"] - 0.1
        print(f"  {r['戦略']}: 最大DD {'○' if dd_ok else '×'}（{r['最大DD']*100:.1f}% vs {base['最大DD']*100:.1f}%）"
              f"  シャープ {'○' if sh_ok else '×'}（{r['シャープ']:.2f} vs {base['シャープ']:.2f}）"
              f"  → {'合格' if dd_ok and sh_ok else '不合格'}")

    print("\n=== 2026年11〜12月（今回の暴落）の動き ===")
    seg = d.loc["2026-11-01":, "close"]
    print(f"  BTC: {seg.iloc[0]:,.0f} → 高値 {seg.max():,.0f} → {seg.iloc[-1]:,.0f}（11/1比 {seg.iloc[-1]/seg.iloc[0]*100-100:+.1f}%）")
    for name, (eq, trades, w) in curves.items():
        e = eq.loc["2026-11-01":]
        last_sell = [tr for tr in trades if tr["side"] == "sell"]
        ls = last_sell[-1]["date"].date() if last_sell else "-"
        print(f"  {name}: 11/1比 {e.iloc[-1]/e.iloc[0]*100-100:+.1f}%  最後の売り {ls}  現在の保有比率 {w.iloc[-1]*100:.0f}%")
    print("\n=== 年ごとの成績 ===")
    yr = {"BTC 保有": bh}
    yr.update({k: v[0] for k, v in curves.items()})
    print(pd.DataFrame({k: v.resample("YE").last().pct_change().fillna(v.resample("YE").last() / CASH - 1)
                        for k, v in yr.items()}).map(lambda v: f"{v*100:+.1f}%").to_string())


if __name__ == "__main__":
    main()
