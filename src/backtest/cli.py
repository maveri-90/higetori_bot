"""押し目買い戦略のコマンドライン（main.py から呼ばれる）。

  python main.py fetch     --exchange bitbank --symbol BTC/JPY --since 2018-01-01
  python main.py backtest  --data data/bitbank_BTCJPY_1h.csv [--periods] [--walk-forward]
  python main.py backtest  --synthetic            # 動作確認用の合成データ
  python main.py paper     --exchange bitbank --symbol BTC/JPY
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import pandas as pd

from src.strategy.dip_buy import load_params

DEFAULT_CONFIG = os.path.join("config", "dip_buy.json")
RESULT_DIR = "backtest_results"


def _common(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--profile", default="bitbank", help="config の profiles のキー（手数料・注文単位）")
    ap.add_argument("--cash", type=float, default=100_000, help="初期資金（円。USDT建てデータならUSDT）")
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE",
                    help="パラメータの一時上書き。例: --set entry_atr_k=3 time_stop_h=24")


def _params(a):
    over = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        over[k] = json.loads(v)
    return load_params(a.config, a.profile, over)


def cmd_fetch(argv):
    from src.utils.market_data import fetch_ohlcv_range

    ap = argparse.ArgumentParser(prog="main.py fetch")
    ap.add_argument("--exchange", default="bitbank")
    ap.add_argument("--symbol", default="BTC/JPY")
    ap.add_argument("--since", default="2018-01-01")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    since = int(pd.Timestamp(a.since, tz="UTC").timestamp() * 1000)
    try:
        df = fetch_ohlcv_range(a.exchange, a.symbol, "1h", since, verbose=True)
    except Exception as e:
        print(f"❌ データ取得に失敗しました: {e}")
        print("   ネットワーク接続・取引所名・通貨ペア（例: bitbank は BTC/JPY）を確認してください")
        sys.exit(1)
    out = a.out or os.path.join("data", f"{a.exchange}_{a.symbol.replace('/', '')}_1h.csv")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    df.to_csv(out, index=False)
    print(f"✅ {len(df)} 本を保存しました -> {out}")


def cmd_backtest(argv):
    from src.backtest.runner import fmt_metrics, run_backtest, run_periods, walk_forward
    from src.utils.market_data import load_csv, synthetic

    ap = argparse.ArgumentParser(prog="main.py backtest")
    _common(ap)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--data", help="1時間足 CSV（main.py fetch で作成）")
    src.add_argument("--synthetic", action="store_true", help="動作確認用の合成データを使う")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--periods", action="store_true", help="過去の暴落局面ごとに評価")
    ap.add_argument("--walk-forward", action="store_true", help="ウォークフォワード検証")
    ap.add_argument("--train-days", type=int, default=365)
    ap.add_argument("--test-days", type=int, default=90)
    a = ap.parse_args(argv)

    p = _params(a)
    if a.synthetic:
        df = synthetic()
        print("⚠️ 合成データ（ランダム生成）での実行です。動作確認用で、成績に意味はありません。")
    else:
        df = load_csv(a.data)
    gaps = int((df.index.to_series().diff() > pd.Timedelta(hours=1)).sum())
    print(f"📈 データ: {df.index[0]:%Y-%m-%d} 〜 {df.index[-1]:%Y-%m-%d}  {len(df)} 本  (欠損箇所 {gaps})")
    print(f"⚙️  profile={a.profile}  maker={p.maker_fee:+.4%}  taker={p.taker_fee:.4%}  初期資金 {a.cash:,.0f}")
    os.makedirs(RESULT_DIR, exist_ok=True)

    eng, eq, m = run_backtest(df, p, a.cash, a.start, a.end)
    print("\n=== 全期間 ===")
    print(fmt_metrics(m))
    if eng.trades:
        tr = pd.DataFrame(eng.trades)
        for c in ["signal_ts", "entry_ts", "exit_ts"]:
            tr[c] = pd.to_datetime(tr[c], unit="ms", utc=True).dt.tz_convert("Asia/Tokyo")
        tr.to_csv(os.path.join(RESULT_DIR, "trades.csv"), index=False)
    eq.to_csv(os.path.join(RESULT_DIR, "equity.csv"))

    if a.periods:
        res = run_periods(df, p, a.cash)
        if not res:
            print("\n（データに含まれる暴落局面がありません）")
        for name, pm in res:
            print(f"\n=== {name} ===")
            print(fmt_metrics(pm))

    if a.walk_forward:
        print(f"\n=== ウォークフォワード（学習{a.train_days}日 → 検証{a.test_days}日） ===")
        table, curve, _ = walk_forward(df, p, a.cash, train_days=a.train_days, test_days=a.test_days)
        ret = curve.iloc[-1] / a.cash - 1
        dd = float((curve / curve.cummax() - 1).min())
        print(f"\n  検証期間のみをつないだ成績: リターン {ret*100:+.2f}%  最大DD {dd*100:.2f}%")
        table.to_csv(os.path.join(RESULT_DIR, "walk_forward.csv"), index=False)
        curve.to_csv(os.path.join(RESULT_DIR, "walk_forward_equity.csv"))
    print(f"\n💾 結果を {RESULT_DIR}/ に保存しました")


def cmd_paper(argv):
    from src.trading.paper_dip_bot import PaperDipBot

    ap = argparse.ArgumentParser(prog="main.py paper")
    _common(ap)
    ap.add_argument("--exchange", default="bitbank")
    ap.add_argument("--symbol", default="BTC/JPY")
    ap.add_argument("--state-dir", default="trading_data")
    ap.add_argument("--once", action="store_true", help="1回だけ処理して終了（cron 等で使う場合）")
    a = ap.parse_args(argv)
    p = _params(a)
    print(f"📝 ペーパートレード: {a.exchange} {a.symbol}  profile={a.profile}（実際の注文は出しません）")
    sys.stdout.flush()
    PaperDipBot(p, a.exchange, a.symbol, a.cash, a.state_dir).run(once=a.once)


def cmd_study(argv):
    from src.research.event_study import format_table, run_study
    from src.utils.market_data import load_csv

    ap = argparse.ArgumentParser(prog="main.py study")
    ap.add_argument("--data", required=True, help="1時間足 CSV")
    ap.add_argument("--holdout-from", default="2025-01-01",
                    help="この日以降は最終確認用に封印して使わない（'none' で封印なし）")
    a = ap.parse_args(argv)
    holdout = None if a.holdout_from.lower() == "none" else a.holdout_from
    res = run_study(load_csv(a.data), holdout_from=holdout)
    meta = res.pop("_meta").iloc[0]
    print(f"📊 イベントスタディ  分析期間 {meta['分析期間']}（{meta['本数']}本）  封印: {meta['封印開始']} 以降")
    print("   超過 = その状況で買った場合の平均リターン − 普段（全ての時間足）の平均リターン")
    print("   t = 超過リターンの t 値（|t| < 2 は偶然と区別しにくい）  逆行 = 買ってから72時間以内の最大下落")
    out_dir = os.path.join(RESULT_DIR, "event_study")
    os.makedirs(out_dir, exist_ok=True)
    for name, t in res.items():
        print(f"\n=== {name} ===")
        print(format_table(t))
        t.to_csv(os.path.join(out_dir, f"{name}.csv"), index=False)
    print(f"\n💾 結果を {out_dir}/ に保存しました")


def cmd_short(argv):
    from src.backtest.runner import short_grid
    from src.strategy.momentum_short import ShortParams
    from src.utils.market_data import load_csv

    ap = argparse.ArgumentParser(prog="main.py short")
    ap.add_argument("--data", required=True, help="1時間足 CSV")
    ap.add_argument("--cash", type=float, default=100_000)
    ap.add_argument("--holdout-from", default="2025-01-01", help="この日以降は封印（'none' で封印なし）")
    ap.add_argument("--leverage", type=float, default=1.0)
    ap.add_argument("--taker-fee", type=float, default=ShortParams.taker_fee)
    ap.add_argument("--holding-fee", type=float, default=ShortParams.holding_fee_per_day, help="1日あたりの建玉保有コスト")
    a = ap.parse_args(argv)
    holdout = None if a.holdout_from.lower() == "none" else a.holdout_from
    base = ShortParams(leverage=a.leverage, taker_fee=a.taker_fee, holding_fee_per_day=a.holding_fee)
    t = short_grid(load_csv(a.data), a.cash, holdout, base)
    print(f"📉 H1 短期ショート  期間 {t.attrs['期間']}（封印: {holdout or 'なし'} 以降）  "
          f"前半/後半の境目 {t.attrs['中間']}  同期間のBTC {t.attrs['BTC']*100:+.0f}%")
    print(f"   コスト: テイカー {base.taker_fee:.2%} + スリッページ {base.slippage:.2%}（片道）、"
          f"保有 {base.holding_fee_per_day:.2%}/日、レバレッジ {base.leverage}倍")
    view = t.copy()
    for col in ["勝率", "手数料前/回", "手数料後/回", "リターン", "最大DD", "前半", "後半"]:
        view[col] = view[col].map(lambda v: f"{v*100:+.2f}%" if col.endswith("/回") else f"{v*100:+.1f}%")
    view["t"] = view["t"].map(lambda v: f"{v:+.1f}")
    view["PF"] = view["PF"].map(lambda v: f"{v:.2f}")
    print(view.to_string(index=False))
    os.makedirs(RESULT_DIR, exist_ok=True)
    t.to_csv(os.path.join(RESULT_DIR, "short_grid.csv"), index=False)


def cmd_trend(argv):
    from src.backtest.runner import trend_grid
    from src.utils.market_data import load_csv

    ap = argparse.ArgumentParser(prog="main.py trend")
    ap.add_argument("--data", required=True, help="1時間足 CSV（日足に変換して使う）")
    ap.add_argument("--cash", type=float, default=100_000)
    ap.add_argument("--holdout-from", default="2025-01-01", help="この日以降は封印（'none' で封印なし）")
    ap.add_argument("--no-stress", action="store_true", help="ストレステストを省略")
    a = ap.parse_args(argv)
    holdout = None if a.holdout_from.lower() == "none" else a.holdout_from
    t, st = trend_grid(load_csv(a.data), a.cash, holdout, stress=not a.no_stress)
    bh = t.attrs["BTC"]
    pc = lambda v: f"{v*100:+.0f}%"
    print(f"📈 案A 日足トレンドフォロー  期間 {t.attrs['期間']}（封印: {holdout or 'なし'} 以降）  前半/後半の境目 {t.attrs['中間']}")
    print(f"   BTC保有: 全期間 年率 {pc(bh['全期間']['年率'])} 最大DD {pc(bh['全期間']['最大DD'])} シャープ {bh['全期間']['シャープ']:.2f}"
          f" ／ 前半 年率 {pc(bh['前半']['年率'])} DD {pc(bh['前半']['最大DD'])} ／ 後半 年率 {pc(bh['後半']['年率'])} DD {pc(bh['後半']['最大DD'])}")
    view = t.copy()
    for col in ["リターン", "年率", "最大DD", "前半年率", "前半DD", "後半年率", "後半DD"]:
        view[col] = view[col].map(pc)
    view["シャープ"] = view["シャープ"].map(lambda v: f"{v:.2f}")
    print(view.to_string(index=False))
    os.makedirs(RESULT_DIR, exist_ok=True)
    t.to_csv(os.path.join(RESULT_DIR, "trend_grid.csv"), index=False)
    if len(st):
        print("\n=== ストレステスト（ショック開始日を毎月ずらし、開始から120日間の最大下落） ===")
        v = st.copy()
        for col in ["戦略 中央値", "戦略 最悪", "BTC 中央値", "保有中に起きた割合"]:
            v[col] = v[col].map(pc if col != "保有中に起きた割合" else (lambda x: f"{x*100:.0f}%"))
        print(v.to_string(index=False))
        st.to_csv(os.path.join(RESULT_DIR, "trend_stress.csv"), index=False)


def cmd_paper_trend(argv):
    from src.trading.paper_trend_bot import DEFAULT_CANDIDATES, PaperTrendBot

    ap = argparse.ArgumentParser(prog="main.py paper-trend")
    ap.add_argument("--exchange", default="bitbank")
    ap.add_argument("--symbol", default="BTC/JPY")
    ap.add_argument("--cash", type=float, default=100_000, help="候補ごとの仮想資金")
    ap.add_argument("--candidates", nargs="*", default=list(DEFAULT_CANDIDATES), choices=list(DEFAULT_CANDIDATES))
    ap.add_argument("--state-dir", default="trading_data")
    ap.add_argument("--halt-file", default=None, help="このファイルがあると全て売って停止（既定: <state-dir>/HALT）")
    ap.add_argument("--once", action="store_true", help="1回だけ処理して終了（cron 等から毎日実行する場合）")
    ap.add_argument("--manual", default="donchian55_20",
                    help="手動売買の指示（買う／買い見送り／売る）に使う候補（'none' で出さない）")
    ap.add_argument("--onchain-action", default=None,
                    help="onchain-watch の state/action.json（期限内の合図があれば買いを見送る）")
    a = ap.parse_args(argv)
    cands = {k: DEFAULT_CANDIDATES[k] for k in a.candidates}
    print(f"📝 日足トレンドフォロー ペーパートレード: {a.exchange} {a.symbol}  候補 {', '.join(cands)}（実際の注文は出しません）")
    for k, p in cands.items():
        print(f"   {k}: {p.label}")
    sys.stdout.flush()
    PaperTrendBot(cands, a.exchange, a.symbol, a.cash, a.state_dir, a.halt_file,
                  manual_candidate=None if a.manual == "none" else a.manual,
                  onchain_action=a.onchain_action).run(once=a.once)


COMMANDS = {"paper-trend": cmd_paper_trend, "trend": cmd_trend, "short": cmd_short, "fetch": cmd_fetch, "backtest": cmd_backtest, "paper": cmd_paper, "study": cmd_study}
