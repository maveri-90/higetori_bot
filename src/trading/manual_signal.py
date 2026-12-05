"""手動売買の指示（メール用）: 「買う／買い見送り／売る」を1日1回決める。

普段は取引しない人が、メールが来たときだけ売買する前提のルール。
  - 売買の合図: 候補1（高値55日/安値20日 +ボラ調整、上限30%。研究ログ #6 で最終確認に合格）
      55日の高値を超えたら買い、20日の安値を割ったら全部売る。保有中は量を調整しない（手間を減らすため）
  - 止める合図: onchain-watch の「やること」（記録用ブランチ watch-state の state/action.json）
      caution（買うのを控える）/ stop（保有0%へ）が期限内なら、新しい買いを見送る。stop なら保有も売る
  - 緊急停止（trading_data/HALT）があれば売り、買わない

指示の種類（kind）:
  buy  : 買う（金額は「目標保有比率 × 評価額」）
  sell : 持っているものを全部売る
  skip : 買いの合図は出ているが、監視の合図で見送る（同じ見送りは期限ごとに1回だけ知らせる）
  none : やることなし（メールしない）
"""
from __future__ import annotations

import json
import os
from datetime import datetime


def load_onchain_action(path: str | None, now: datetime) -> dict:
    """onchain-watch の action.json を読み、期限内なら {"active", "until_jst", "reason"} を返す。
    読めないときは {"active": "unknown", ...}（売買の合図はそのまま出し、確認できなかったことを添える）。"""
    if not path:
        return {"active": "none", "until_jst": "", "reason": ""}
    if not os.path.exists(path):
        return {"active": "unknown", "until_jst": "", "reason": "監視の状態を確認できませんでした"}
    try:
        with open(path, encoding="utf-8") as f:
            a = json.load(f)
    except (OSError, ValueError):
        return {"active": "unknown", "until_jst": "", "reason": "監視の状態を読み取れませんでした"}
    if a.get("active") in ("caution", "stop") and a.get("until_jst", "") > now.strftime("%Y-%m-%d %H:%M"):
        return {"active": a["active"], "until_jst": a["until_jst"], "reason": a.get("reason", "")}
    return {"active": "none", "until_jst": "", "reason": ""}


def decide_manual(in_pos: bool, trend_w: float, prev_trend_w: float | None, onchain: dict, halted: bool,
                  equity: float, last_skip_until: str = "") -> dict:
    """1日1回の判定。trend_w は今日の目標保有比率（0 なら手放す）、prev_trend_w は前日の値。"""
    blocked = onchain["active"] in ("caution", "stop")
    if in_pos:
        if halted:
            return {"kind": "sell", "reason": "緊急停止ファイル（HALT）があるため"}
        if trend_w <= 0:
            return {"kind": "sell", "reason": "終値が直近20日の安値を割った（上昇トレンドの終わり）"}
        if onchain["active"] == "stop":
            return {"kind": "sell", "reason": f"監視の合図「保有0%へ」（{onchain['until_jst']} JST まで）: {onchain['reason']}"}
        return {"kind": "none", "reason": "保有を続ける"}
    if trend_w <= 0 or halted:
        return {"kind": "none", "reason": "下落・横ばいトレンドのため保有0%のまま"}
    if blocked:
        if last_skip_until == onchain["until_jst"]:
            return {"kind": "none", "reason": "買い見送り中（お知らせ済み）"}
        return {"kind": "skip", "until": onchain["until_jst"],
                "reason": f"買いの合図は出ているが、監視の合図が {onchain['until_jst']} JST まで有効: {onchain['reason']}"}
    fresh = prev_trend_w is not None and prev_trend_w <= 0
    why = ("終値が直近55日の高値を超えた（上昇トレンドの始まり）" if fresh
           else "上昇トレンドが続いていて、見送りの期限が切れた（または初回）")
    if onchain["active"] == "unknown":
        why += f"。※{onchain['reason']}"
    return {"kind": "buy", "weight": trend_w, "amount": trend_w * equity, "reason": why}


def headline(sig: dict, open_px: float, cash: float) -> str:
    k = sig["kind"]
    if k == "buy":
        return (f"やること: 買う — 約¥{sig['amount']:,.0f}（資金の {sig['weight']:.0%}、"
                f"今日の始値 ¥{open_px:,.0f} なら約 {sig['amount'] / open_px:.4f} BTC）")
    if k == "sell":
        return "やること: 売る — 持っている BTC を全部売る"
    if k == "skip":
        return f"やること: 買い見送り — {sig['until']} JST まで買わない（その後、合図が続いていれば改めて「買う」を送る）"
    return "やること: なし"
