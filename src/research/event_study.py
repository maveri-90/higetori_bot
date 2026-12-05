"""イベントスタディ: 「ある状況のあと、価格がどう動いたか」を測る。

売買ルール（損切り・利確など）を決める前に、状況そのものに優位性があるかを確かめるためのツール。
- イベントは重複して数えないよう、発生後 cooldown 時間は次のイベントを数えない
- 比較対象（ベースライン）は「全ての時間足から同じ期間持った場合」の値動き
- 最終確認用に封印する期間（holdout）以降のデータは使わない
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

HORIZONS_H = [4, 24, 72, 168, 720]   # 4時間後, 1日後, 3日後, 1週間後, 30日後


@dataclass
class StudyConfig:
    cooldown_h: int = 72          # 同じ下落を何度も数えないための間隔
    confirm_window_h: int = 72    # 急落後、下げ止まりサインを待つ最大時間
    mae_h: int = 72               # 最大逆行幅（買った後どこまで下がったか）を測る期間


# ---------------------------------------------------------------- 準備

def _ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def _atr(df, n=14):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 - 100 / (1 + up / dn.replace(0, np.nan))).fillna(100)


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """指標と将来リターンを計算する。将来リターンは「その足の終値で買った場合」。"""
    out = df.copy()
    c = out["close"]
    out["ret24"] = c / c.shift(24) - 1
    out["ema20"] = _ema(c, 20)
    out["atr"] = _atr(out)
    out["z"] = (c - out["ema20"]) / out["atr"]          # EMA20 から ATR 何本分離れているか
    out["rsi14"] = _rsi(c, 14)
    out["hh6"] = out["high"].rolling(6).max().shift(1)   # 直前6本の高値
    daily = c.resample("1D").last()
    sma200 = daily.rolling(200).mean().shift(1)
    out["uptrend"] = c >= sma200.reindex(out.index.floor("D")).to_numpy()
    for h in HORIZONS_H:
        out[f"fwd{h}"] = c.shift(-h) / c - 1
    # 最大逆行幅: 買ってから mae_h 時間の間に、安値で最大何%下がったか
    fut_low = out["low"][::-1].rolling(StudyConfig.mae_h, min_periods=1).min()[::-1].shift(-1)
    out["mae"] = fut_low / c - 1
    return out


# ---------------------------------------------------------------- イベント検出

def _first_hits(mask: pd.Series, cooldown_h: int) -> list[int]:
    """条件が成立した足のうち、直前のイベントから cooldown_h 以上離れたものだけ返す（位置）。"""
    idx = np.flatnonzero(mask.to_numpy())
    out, last = [], -10**9
    for i in idx:
        if i - last >= cooldown_h:
            out.append(i)
            last = i
    return out


def drop_events(d: pd.DataFrame, pct: float, cfg: StudyConfig) -> list[int]:
    return _first_hits(d["ret24"] <= -pct, cfg.cooldown_h)


def stretch_events(d: pd.DataFrame, k: float, cfg: StudyConfig) -> list[int]:
    return _first_hits(d["z"] <= -k, cfg.cooldown_h)


CONFIRMS = {
    "直前6本の高値を上抜け": lambda d: d["close"] > d["hh6"],
    "EMA20を回復": lambda d: d["close"] > d["ema20"],
    "RSI14が30を上抜け": lambda d: (d["rsi14"] > 30) & (d["rsi14"].shift(1) <= 30),
}


def confirmed_events(d: pd.DataFrame, base: list[int], confirm: str, cfg: StudyConfig) -> tuple[list[int], int]:
    """急落イベントの後、confirm_window_h 以内に下げ止まりサインが出た足（＝買う足）を返す。
    サインが出なかったイベント数も返す（＝見送ったケース）。"""
    sig = CONFIRMS[confirm](d).to_numpy()
    out, missed = [], 0
    for i in base:
        hit = np.flatnonzero(sig[i + 1: i + 1 + cfg.confirm_window_h])
        if len(hit):
            out.append(i + 1 + int(hit[0]))
        else:
            missed += 1
    return out, missed


# ---------------------------------------------------------------- 集計

def summarize(d: pd.DataFrame, pos: list[int], label: str, baseline: dict) -> dict:
    ev = d.iloc[pos]
    row = {"条件": label, "件数": len(ev)}
    for h in HORIZONS_H:
        r = ev[f"fwd{h}"].dropna()
        if len(r) < 2:
            row[f"{h}h平均"] = np.nan
            row[f"{h}h超過"] = np.nan
            row[f"{h}h勝率"] = np.nan
            row[f"{h}h_t"] = np.nan
            continue
        excess = r - baseline[h]
        row[f"{h}h平均"] = r.mean()
        row[f"{h}h超過"] = excess.mean()
        row[f"{h}h勝率"] = (r > 0).mean()
        # 超過リターンの t 値（|t| が 2 未満なら偶然と区別しにくい目安）
        row[f"{h}h_t"] = excess.mean() / (excess.std(ddof=1) / np.sqrt(len(r))) if excess.std() > 0 else np.nan
    row["最大逆行(中央値)"] = ev["mae"].median()
    row["最大逆行(下位10%)"] = ev["mae"].quantile(0.1)
    return row


def baseline_of(d: pd.DataFrame) -> dict:
    return {h: d[f"fwd{h}"].mean() for h in HORIZONS_H}


def run_study(df: pd.DataFrame, holdout_from: str | None = "2025-01-01",
              cfg: StudyConfig | None = None) -> dict[str, pd.DataFrame]:
    cfg = cfg or StudyConfig()
    d = prepare(df)
    if holdout_from:
        d = d[d.index < pd.Timestamp(holdout_from, tz="UTC")]
    # 封印期間に入り込む将来リターンは使わない
    for h in HORIZONS_H:
        d.loc[d.index[-h:], f"fwd{h}"] = np.nan
    d = d.iloc[24 * 210:]  # 日足SMA200 などのウォームアップ期間を除く
    base = baseline_of(d)
    res: dict[str, pd.DataFrame] = {}

    rows = [summarize(d, list(range(len(d))), "（基準）全ての時間足", base)]
    for pct in [0.05, 0.08, 0.10, 0.15, 0.20]:
        rows.append(summarize(d, drop_events(d, pct, cfg), f"24h で -{pct:.0%} 以上", base))
    res["A_急落の深さ"] = pd.DataFrame(rows)

    rows = [summarize(d, list(range(len(d))), "（基準）全ての時間足", base)]
    for k in [2, 3, 4, 5, 6]:
        rows.append(summarize(d, stretch_events(d, k, cfg), f"EMA20 - ATR×{k} 以下", base))
    res["B_EMAからの乖離"] = pd.DataFrame(rows)

    rows = []
    for pct in [0.05, 0.10]:
        ev = drop_events(d, pct, cfg)
        rows.append(summarize(d, ev, f"-{pct:.0%}急落 → すぐ買う", base))
        for name in CONFIRMS:
            pos, missed = confirmed_events(d, ev, name, cfg)
            r = summarize(d, pos, f"-{pct:.0%}急落 → {name}で買う", base)
            r["見送り"] = missed
            rows.append(r)
    res["C_下げ止まり確認"] = pd.DataFrame(rows)

    rows = []
    for pct in [0.05, 0.10]:
        ev = drop_events(d, pct, cfg)
        up = [i for i in ev if d["uptrend"].iat[i]]
        dn = [i for i in ev if not d["uptrend"].iat[i]]
        rows.append(summarize(d, up, f"-{pct:.0%}急落（日足SMA200より上）", base))
        rows.append(summarize(d, dn, f"-{pct:.0%}急落（日足SMA200より下）", base))
    res["D_相場の状態別"] = pd.DataFrame(rows)

    # 時期による安定性（前半・後半で同じ傾向か）
    mid = d.index[0] + (d.index[-1] - d.index[0]) / 2
    rows = []
    for name, part in [("前半", d[d.index < mid]), ("後半", d[d.index >= mid])]:
        b = baseline_of(part)
        for pct in [0.05, 0.10]:
            rows.append(summarize(part, drop_events(part, pct, cfg),
                                  f"{name} {part.index[0]:%Y-%m}〜{part.index[-1]:%Y-%m}: -{pct:.0%}急落", b))
    res["E_時期別"] = pd.DataFrame(rows)
    res["_meta"] = pd.DataFrame([{
        "分析期間": f"{d.index[0]:%Y-%m-%d} 〜 {d.index[-1]:%Y-%m-%d}",
        "封印開始": holdout_from or "なし",
        "本数": len(d),
    }])
    return res


def format_table(t: pd.DataFrame, horizons=(24, 72, 168, 720)) -> str:
    cols = ["条件", "件数"] + (["見送り"] if "見送り" in t else [])
    view = t[cols].copy()
    label = {4: "4h", 24: "1日", 72: "3日", 168: "1週", 720: "30日"}
    for h in horizons:
        view[f"{label[h]}超過"] = t[f"{h}h超過"].map(lambda v: f"{v*100:+.1f}%" if pd.notna(v) else "-")
        view[f"{label[h]}勝率"] = t[f"{h}h勝率"].map(lambda v: f"{v*100:.0f}%" if pd.notna(v) else "-")
        view[f"{label[h]}t"] = t[f"{h}h_t"].map(lambda v: f"{v:+.1f}" if pd.notna(v) else "-")
    view["逆行中央"] = t["最大逆行(中央値)"].map(lambda v: f"{v*100:.1f}%")
    view["逆行下位10%"] = t["最大逆行(下位10%)"].map(lambda v: f"{v*100:.1f}%")
    if "見送り" in view:
        view["見送り"] = view["見送り"].map(lambda v: "-" if pd.isna(v) else int(v))
    return view.to_string(index=False)
