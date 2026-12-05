"""押し目買い戦略のバックテスト・評価指標・ウォークフォワード検証。"""
from __future__ import annotations

import itertools
from dataclasses import replace

import numpy as np
import pandas as pd

from src.strategy.dip_buy import Engine, Params, compute_indicators
from src.utils.market_data import index_ms

# 過去の主な下落局面（UTC）。検証データに含まれる範囲だけ評価する
CRASH_PERIODS = [
    ("2018年 弱気相場", "2018-01-01", "2018-12-31"),
    ("2020年3月 コロナショック", "2020-02-15", "2020-04-30"),
    ("2021年5月 急落", "2021-04-15", "2021-07-31"),
    ("2022年 LUNA・FTX", "2022-04-01", "2022-12-31"),
]


def simulate(ind: pd.DataFrame, p: Params, cash: float, start=None, end=None,
             close_at_end: bool = True) -> tuple[Engine, pd.Series]:
    """インジケーター計算済みの DataFrame を1本ずつエンジンに流す。
    インジケーターは全期間で計算しておき、評価だけを期間で切る（ウォームアップ不足を防ぐ）。"""
    sub = ind.loc[start:end]
    eng = Engine(p, cash)
    eq = np.empty(len(sub))
    ts_ms = index_ms(sub.index)
    cols = [sub[c].to_numpy() for c in ["open", "high", "low", "close", "ema", "atr", "signal", "bear"]]
    for i in range(len(sub)):
        o, h, l, c, ema, atr, sig, bear = (col[i] for col in cols)
        eng.step(int(ts_ms[i]), o, h, l, c, ema, atr, bool(sig), bool(bear))
        eq[i] = eng.last_eq
    if close_at_end and len(sub):
        eng.close_all(int(ts_ms[-1]), float(sub["close"].iloc[-1]))
        eq[-1] = eng.last_eq
    return eng, pd.Series(eq, index=sub.index, name="equity")


def max_drawdown(eq: pd.Series) -> float:
    if eq.empty:
        return 0.0
    return float((eq / eq.cummax() - 1).min())


def metrics(eng: Engine, eq: pd.Series, price: pd.Series, cash: float) -> dict:
    tr = pd.DataFrame(eng.trades)
    n = len(tr)
    wins = tr[tr.pnl > 0] if n else tr
    losses = tr[tr.pnl <= 0] if n else tr
    gross_loss = -losses.pnl.sum() if n else 0.0
    rets = eq.pct_change().dropna()
    sharpe = float(rets.mean() / rets.std() * np.sqrt(24 * 365)) if len(rets) > 1 and rets.std() > 0 else 0.0
    in_pos = 0.0
    if n:
        held = sum((t["exit_ts"] - t["entry_ts"]) for t in eng.trades)
        span = (eq.index[-1] - eq.index[0]).total_seconds() * 1000 or 1
        in_pos = held / span
    exits = tr.exits.str.split("+").explode().value_counts().to_dict() if n else {}
    return {
        "期間": f"{eq.index[0]:%Y-%m-%d} 〜 {eq.index[-1]:%Y-%m-%d}" if len(eq) else "-",
        "最終資産": round(float(eq.iloc[-1]) if len(eq) else cash),
        "リターン": float(eq.iloc[-1] / cash - 1) if len(eq) else 0.0,
        "最大DD": max_drawdown(eq),
        "BTCガチホのリターン": float(price.iloc[-1] / price.iloc[0] - 1) if len(price) else 0.0,
        "BTCガチホの最大DD": max_drawdown(price),
        "トレード数": n,
        "未約定シグナル": eng.unfilled_signals,
        "勝率": float(len(wins) / n) if n else 0.0,
        "平均損益率": float(tr.pnl_pct.mean()) if n else 0.0,
        "PF": float(wins.pnl.sum() / gross_loss) if gross_loss > 0 else float("inf") if n else 0.0,
        "シャープ": sharpe,
        "保有時間比率": in_pos,
        "平均保有時間h": float(tr.hours.mean()) if n else 0.0,
        "決済理由": exits,
    }


def fmt_metrics(m: dict) -> str:
    pct = {"リターン", "最大DD", "BTCガチホのリターン", "BTCガチホの最大DD", "勝率", "平均損益率", "保有時間比率"}
    lines = []
    for k, v in m.items():
        if k in pct:
            v = f"{v * 100:+.2f}%" if k != "勝率" and k != "保有時間比率" else f"{v * 100:.1f}%"
        elif isinstance(v, float):
            v = f"{v:.2f}"
        elif k == "最終資産":
            v = f"¥{v:,}"
        lines.append(f"  {k:<14}: {v}")
    return "\n".join(lines)


def run_backtest(df: pd.DataFrame, p: Params, cash: float, start=None, end=None):
    ind = compute_indicators(df, p)
    eng, eq = simulate(ind, p, cash, start, end)
    return eng, eq, metrics(eng, eq, ind.loc[start:end, "close"], cash)


def run_periods(df: pd.DataFrame, p: Params, cash: float) -> list[tuple[str, dict]]:
    ind = compute_indicators(df, p)
    out = []
    for name, s, e in CRASH_PERIODS:
        s_ts, e_ts = pd.Timestamp(s, tz="UTC"), pd.Timestamp(e, tz="UTC")
        # 期間の大半がデータに含まれる場合だけ評価
        if ind.index[0] > s_ts + (e_ts - s_ts) / 2 or ind.index[-1] < e_ts - (e_ts - s_ts) / 2:
            continue
        eng, eq = simulate(ind, p, cash, s, e)
        out.append((name, metrics(eng, eq, ind.loc[s:e, "close"], cash)))
    return out


DEFAULT_GRID = {
    "entry_atr_k": [2.0, 2.5, 3.0],
    "time_stop_h": [24, 48, 72],
    "tp2_gain": [0.02, 0.03, 0.05],
}


def _score(m: dict, min_trades: int) -> float:
    """学習期間の評価値: リターン / 最大DD（トレードが少なすぎる組み合わせは除外）。"""
    if m["トレード数"] < min_trades:
        return -np.inf
    return m["リターン"] / max(-m["最大DD"], 0.02)


def walk_forward(df: pd.DataFrame, base: Params, cash: float, grid: dict | None = None,
                 train_days: int = 365, test_days: int = 90, min_trades: int = 5, verbose: bool = True):
    """学習期間で最良のパラメータを選び、直後の検証期間（未知のデータ）で成績を測る、を繰り返す。
    検証期間の成績だけをつなげたものが、過剰最適化の影響を受けにくい成績の目安になる。"""
    grid = grid or DEFAULT_GRID
    keys = list(grid)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*grid.values())]
    # entry_atr_k はシグナルに影響するので、組み合わせごとにインジケーターを計算してキャッシュ
    ind_cache: dict = {}

    def ind_for(p: Params):
        key = (p.entry_atr_k, p.ema_len, p.atr_len)
        if key not in ind_cache:
            ind_cache[key] = compute_indicators(df, p)
        return ind_cache[key]

    start = df.index[0] + pd.Timedelta(days=60)  # インジケーターのウォームアップ
    equity = cash
    oos_curves, rows, all_trades = [], [], []
    t0 = start
    while t0 + pd.Timedelta(days=train_days + test_days) <= df.index[-1] + pd.Timedelta(hours=1):
        tr_s, tr_e = t0, t0 + pd.Timedelta(days=train_days) - pd.Timedelta(hours=1)
        te_s, te_e = tr_e + pd.Timedelta(hours=1), tr_e + pd.Timedelta(days=test_days)
        best, best_score = None, -np.inf
        for cmb in combos:
            p = replace(base, **cmb)
            ind = ind_for(p)
            eng, eq = simulate(ind, p, cash, tr_s, tr_e)
            sc = _score(metrics(eng, eq, ind.loc[tr_s:tr_e, "close"], cash), min_trades)
            if sc > best_score:
                best, best_score = cmb, sc
        if best is None:
            best = {k: getattr(base, k) for k in keys}  # 条件を満たす組み合わせがなければ既定値
        p = replace(base, **best)
        ind = ind_for(p)
        eng, eq = simulate(ind, p, equity, te_s, te_e)
        m = metrics(eng, eq, ind.loc[te_s:te_e, "close"], equity)
        rows.append({"検証開始": f"{te_s:%Y-%m-%d}", **best, "リターン": m["リターン"], "最大DD": m["最大DD"],
                     "トレード数": m["トレード数"], "BTC": m["BTCガチホのリターン"]})
        if verbose:
            r = rows[-1]
            print(f"  {r['検証開始']}  {best}  ret={r['リターン']*100:+.2f}%  dd={r['最大DD']*100:.2f}%  "
                  f"trades={r['トレード数']}  BTC={r['BTC']*100:+.1f}%", flush=True)
        equity = eng.last_eq
        oos_curves.append(eq)
        all_trades.extend(eng.trades)
        t0 += pd.Timedelta(days=test_days)
    if not oos_curves:
        raise ValueError(f"データが短すぎます（学習{train_days}日 + 検証{test_days}日 以上が必要）")
    curve = pd.concat(oos_curves)
    return pd.DataFrame(rows), curve, all_trades


# ---------------------------------------------------------------- H1: 短期ショート

SHORT_GRID = {
    "entry_k": [3.0, 4.0],
    "hold_h": [24, 72],
    "stop_atr": [None, 3.0],
    "bear_only": [False, True],
}


def short_grid(df: pd.DataFrame, cash: float, holdout_from: str | None = "2025-01-01",
               base=None, grid: dict | None = None) -> pd.DataFrame:
    """H1 の全組み合わせを、封印期間より前のデータで評価する。
    前半・後半に分けた成績も出し、時期による安定性を確認する。"""
    from src.strategy.dip_buy import Params
    from src.strategy.momentum_short import ShortParams, add_short_indicators, simulate_short

    base = base or ShortParams()
    grid = grid or SHORT_GRID
    ind = add_short_indicators(compute_indicators(df, Params()))
    if holdout_from:
        ind = ind[ind.index < pd.Timestamp(holdout_from, tz="UTC")]
    ind = ind.iloc[24 * 210:]  # ウォームアップ除外（イベントスタディと同じ期間）
    mid = ind.index[0] + (ind.index[-1] - ind.index[0]) / 2
    rows = []
    for vals in itertools.product(*grid.values()):
        p = replace(base, **dict(zip(grid.keys(), vals)))
        res, eq = simulate_short(ind, p, cash)
        m = metrics(res, eq, ind["close"], cash)
        tr = pd.DataFrame(res.trades)
        net = tr["pnl_pct"] if len(tr) else pd.Series(dtype=float)
        t = net.mean() / (net.std(ddof=1) / np.sqrt(len(net))) if len(net) > 1 and net.std() > 0 else np.nan
        halves = []
        for s, e in [(None, mid), (mid, None)]:
            r2, eq2 = simulate_short(ind, p, cash, s, e)
            halves.append((eq2.iloc[-1] / cash - 1, len(r2.trades)))
        rows.append({
            "乖離k": p.entry_k, "保有h": p.hold_h, "損切りATR": p.stop_atr or "-",
            "下落相場のみ": "○" if p.bear_only else "-",
            "回数": m["トレード数"], "勝率": m["勝率"],
            "手数料前/回": tr["gross_pct"].mean() if len(tr) else np.nan,
            "手数料後/回": net.mean() if len(tr) else np.nan, "t": t,
            "リターン": m["リターン"], "最大DD": m["最大DD"], "PF": m["PF"],
            "前半": halves[0][0], "前半回数": halves[0][1], "後半": halves[1][0], "後半回数": halves[1][1],
        })
    out = pd.DataFrame(rows)
    out.attrs["期間"] = f"{ind.index[0]:%Y-%m-%d} 〜 {ind.index[-1]:%Y-%m-%d}"
    out.attrs["中間"] = f"{mid:%Y-%m-%d}"
    out.attrs["BTC"] = ind["close"].iloc[-1] / ind["close"].iloc[0] - 1
    return out


# ---------------------------------------------------------------- 案A: 日足トレンドフォロー

def trend_grid_params():
    """事前に固定した 10 通り（docs/research_log.md #4）。"""
    from src.strategy.trend_follow import TrendParams

    rules = [TrendParams(rule="sma", sma_n=50), TrendParams(rule="sma", sma_n=100), TrendParams(rule="sma", sma_n=200),
             TrendParams(rule="donchian", entry_n=20, exit_n=10), TrendParams(rule="donchian", entry_n=55, exit_n=20)]
    return [replace(r, vol_target=v) for r in rules for v in (None, 0.5)]


def trend_grid(df_h: pd.DataFrame, cash: float, holdout_from: str | None = "2025-01-01",
               start: str = "2018-07-30", stress: bool = True):
    from src.strategy.trend_follow import SHOCKS, perf, simulate_trend, stress_test, to_daily

    d = to_daily(df_h)
    if holdout_from:
        d = d[d.index < pd.Timestamp(holdout_from)]
    s = pd.Timestamp(start)
    mid = s + (d.index[-1] - s) / 2
    hold = d.loc[s:, "close"]
    bh = {"全期間": perf(hold / hold.iloc[0] * cash, cash)}
    for name, a, b in [("前半", s, mid), ("後半", mid, None)]:
        h = d.loc[a:b, "close"]
        bh[name] = perf(h / h.iloc[0] * cash, cash)
    rows, stress_rows = [], []
    for p in trend_grid_params():
        eq, trades = simulate_trend(d, p, cash, s, None)
        m = perf(eq, cash)
        w = eq.copy()
        row = {"ルール": p.label, "リターン": m["リターン"], "年率": m["年率"], "最大DD": m["最大DD"],
               "シャープ": m["シャープ"], "売買回数": len(trades)}
        for name, a, b in [("前半", s, mid), ("後半", mid, None)]:
            e2, _ = simulate_trend(d, p, cash, a, b)
            m2 = perf(e2, cash)
            row[f"{name}年率"] = m2["年率"]
            row[f"{name}DD"] = m2["最大DD"]
        rows.append(row)
        if stress:
            for kind in SHOCKS:
                st = stress_test(d, p, kind)
                stress_rows.append({"ルール": p.label, "ショック": kind, "試行": len(st),
                                    "戦略 中央値": st["戦略の最大下落"].median(),
                                    "戦略 最悪": st["戦略の最大下落"].min(),
                                    "BTC 中央値": st["BTCの最大下落"].median(),
                                    "保有中に起きた割合": (st["保有比率"] > 0).mean()})
    out = pd.DataFrame(rows)
    out.attrs.update({"期間": f"{s:%Y-%m-%d} 〜 {d.index[-1]:%Y-%m-%d}", "中間": f"{mid:%Y-%m-%d}", "BTC": bh})
    return out, pd.DataFrame(stress_rows)
