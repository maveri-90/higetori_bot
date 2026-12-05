"""押し目買い戦略の単体テスト（ネットワーク不要）。

実行: python -m pytest tests/test_dip_buy.py -q
"""
import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.backtest.runner import run_backtest, walk_forward  # noqa: E402
from src.strategy.dip_buy import HOUR_MS, Engine, Params, compute_indicators  # noqa: E402
from src.trading.paper_dip_bot import PaperDipBot  # noqa: E402
from src.utils.market_data import synthetic  # noqa: E402

T0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS
P = Params()


def bar(e: Engine, i, o, h, l, c, ema=100.0, atr=2.0, signal=False, bear=False):
    e.step(T0 + i * HOUR_MS, o, h, l, c, ema, atr, signal, bear)


def start_ladder(p=P, cash=100_000.0, c=100.0, atr=2.0, bear=False):
    e = Engine(p, cash)
    bar(e, 0, c, c, c, c, ema=110.0, atr=atr, signal=True, bear=bear)
    assert e.trade is not None and len(e.orders) == 3
    return e


def test_ladder_levels_and_stop():
    e = start_ladder()
    prices = [od["price"] for od in e.orders]
    assert prices == pytest.approx([100 - 0.5 * 2, 100 - 1.5 * 2, 100 - 3 * 2])
    assert e.stop == pytest.approx(94 - 1.5 * 2)


def test_full_ladder_stop_loss_is_close_to_risk_budget():
    e = start_ladder()
    # 1本目で全段約定、2本目で損切り
    bar(e, 1, 99.5, 99.5, 93.5, 94.0)
    assert e.btc > 0 and not e.orders
    bar(e, 2, 93.0, 93.0, 90.0, 90.5)
    assert e.btc == 0 and len(e.trades) == 1
    loss = 100_000 - e.cash
    assert loss == pytest.approx(100_000 * P.risk_per_trade, rel=0.02)
    assert e.trades[0]["exits"] == "stop"


def test_fill_and_stop_in_same_bar_counts_as_stop():
    e = start_ladder()
    bar(e, 1, 99.5, 99.5, 90.0, 99.0)  # 足の中で全段約定 → 損切り水準にも到達
    assert e.btc == 0 and e.trades[0]["exits"] == "stop"


def test_take_profit_path():
    e = start_ladder()
    bar(e, 1, 99.5, 99.5, 98.5, 99.0, ema=105.0)       # 1段目だけ約定（約定した足では利確しない）
    assert e.btc > 0 and len(e.orders) == 2
    bar(e, 2, 99.0, 101.5, 98.8, 101.0, ema=104.0)     # EMA(105) にも 平均単価+3% にも届かない
    assert not e.tp1_done
    bar(e, 3, 103.0, 106.0, 102.5, 105.5, ema=104.0)   # 平均単価+3% (≈102) を超え、EMA(104) にも到達
    assert e.btc == 0 and e.trades[0]["pnl"] > 0
    assert e.trades[0]["exits"] == "tp1+tp2"
    assert not e.orders  # 利確後の買い増し指値は取り消し


def test_time_stop():
    p = replace(P, time_stop_h=3)
    e = start_ladder(p)
    bar(e, 1, 99.5, 99.5, 98.9, 99.0)
    for i in range(2, 5):
        bar(e, i, 99.0, 99.2, 98.6, 99.0)
    assert e.btc == 0 and e.trades[0]["exits"] == "time"


def test_unfilled_ladder_expires():
    e = start_ladder()
    for i in range(1, P.order_expiry_h + 1):
        bar(e, i, 100.0, 101.0, 99.5, 100.5)  # 1段目(99)に届かない
    assert e.trade is None and not e.orders and e.unfilled_signals == 1


def test_bear_market_halves_position():
    # リスク上限が効かない程度に損切り幅を広くし、資金上限だけで比較する
    p = replace(P, risk_per_trade=0.5)
    full = sum(od["qty"] for od in start_ladder(p).orders)
    half = sum(od["qty"] for od in start_ladder(p, bear=True).orders)
    assert half == pytest.approx(full / 2, rel=0.01)


def test_skip_when_below_min_qty():
    e = Engine(P, 500.0)  # BTC=1000万円に対して資金500円 → 0.0001BTC に届かない
    c = 10_000_000.0
    bar(e, 0, c, c, c, c, ema=c * 1.1, atr=c * 0.02, signal=True)
    assert e.trade is None and e.events[-1]["type"] == "SKIP"


def test_daily_loss_halt_blocks_new_entries():
    p = replace(P, daily_loss_halt=-0.01)
    e = start_ladder(p)
    bar(e, 1, 99.5, 99.5, 93.5, 94.0)
    bar(e, 2, 93.0, 93.0, 90.0, 90.5)  # -1.5% の損失 → 当日停止
    assert e.halt_day
    bar(e, 3, 90.0, 90.0, 90.0, 90.0, ema=110.0, signal=True)
    assert e.trade is None


def test_indicators_have_no_lookahead():
    df = synthetic(years=0.3, seed=1)
    full = compute_indicators(df, P)
    cut = compute_indicators(df.iloc[:1500], P)
    cols = ["ema", "atr", "rsi", "sma_d", "signal"]
    pd.testing.assert_frame_equal(full.iloc[:1500][cols], cut[cols])


def test_backtest_and_walk_forward_run():
    df = synthetic(years=1.2, seed=3)
    eng, eq, m = run_backtest(df, P, 100_000)
    assert len(eq) == len(df) and np.isfinite(eq).all()
    assert m["トレード数"] == len(eng.trades)
    grid = {"entry_atr_k": [2.0, 3.0], "time_stop_h": [48]}
    table, curve, _ = walk_forward(df, P, 100_000, grid=grid, train_days=180, test_days=60, verbose=False)
    assert len(table) >= 2 and curve.index.is_monotonic_increasing


def test_paper_bot_resumes_from_saved_state(tmp_path, monkeypatch):
    df = synthetic(years=0.5, seed=5)
    daily = df["close"].resample("1D").last()
    now = {"ms": int(df.index[3000].value // 10**6) + HOUR_MS}

    def fake_fetch(self):
        cut = df[df.index.as_unit("ms").asi8 + HOUR_MS <= now["ms"]]
        return cut.iloc[-240:], daily

    monkeypatch.setattr(PaperDipBot, "_fetch", fake_fetch)
    bot = PaperDipBot(P, "bitbank", "BTC/JPY", 100_000, str(tmp_path))
    bot.tick()
    first = bot.last_ts
    now["ms"] += 50 * HOUR_MS
    bot.tick()
    assert bot.last_ts == first + 50 * HOUR_MS

    # 再起動しても同じ状態から再開できる
    bot2 = PaperDipBot(P, "bitbank", "BTC/JPY", 100_000, str(tmp_path))
    assert bot2.last_ts == bot.last_ts
    assert bot2.engine.cash == pytest.approx(bot.engine.cash)
    assert bot2.engine.btc == pytest.approx(bot.engine.btc)


def test_event_study_respects_holdout_and_cooldown():
    from src.research.event_study import StudyConfig, drop_events, prepare, run_study

    df = synthetic(years=1.5, seed=11)
    holdout = "2023-03-01"
    res = run_study(df, holdout_from=holdout)
    assert set(res) >= {"A_急落の深さ", "B_EMAからの乖離", "C_下げ止まり確認", "_meta"}
    assert res["_meta"].iloc[0]["分析期間"].split(" 〜 ")[1] < holdout
    d = prepare(df)
    ev = drop_events(d, 0.03, StudyConfig(cooldown_h=72))
    assert all(b - a >= 72 for a, b in zip(ev, ev[1:]))
    # 将来リターンは「その足の終値で買って h 時間後の終値で売った」値
    i = 1000
    assert d["fwd24"].iat[i] == pytest.approx(d["close"].iat[i + 24] / d["close"].iat[i] - 1)


def test_short_sim_pnl_and_costs():
    from src.strategy.momentum_short import ShortParams, simulate_short

    idx = pd.date_range("2024-01-01", periods=6, freq="h", tz="UTC")
    close = [100.0, 90.0, 90.0, 85.0, 80.0, 80.0]
    ind = pd.DataFrame({"open": close, "high": [c + 1 for c in close], "low": [c - 1 for c in close],
                        "close": close, "ema": 100.0, "atr": 2.0,
                        "z": [0.0, -5.0, -5.0, -7.5, -10.0, -10.0], "bear": True}, index=idx)
    p = ShortParams(entry_k=3, hold_h=2, slippage=0.0, taker_fee=0.001, holding_fee_per_day=0.0)
    res, eq = simulate_short(ind, p, 1000.0)
    # 足1でシグナル → 足2の始値90で売り → 2時間後（足3の終値85）で買い戻し
    t = res.trades[0]
    assert t["avg_price"] == 90.0 and t["exits"] == "time"
    qty = 1000.0 / 90.0
    expected = qty * (90 - 85) - 1000.0 * 0.001 - 85 * qty * 0.001
    assert t["pnl"] == pytest.approx(expected)
    assert len(res.trades) == 1  # z は -3 を下回ったままなので、再エントリーしない


def test_trend_weights_no_lookahead_and_shock_keeps_past():
    from src.strategy.trend_follow import TrendParams, apply_shock, target_weights, to_daily

    d = to_daily(synthetic(years=2, seed=21))
    for p in [TrendParams(rule="sma", sma_n=50), TrendParams(rule="donchian", entry_n=20, exit_n=10, vol_target=0.5)]:
        full = target_weights(d, p)
        cut = target_weights(d.iloc[:400], p)
        pd.testing.assert_series_equal(full.iloc[:400], cut, check_names=False)
    shocked = apply_shock(d, 300, "1日で-30%")
    pd.testing.assert_frame_equal(shocked.iloc[:300], d.iloc[:300])
    assert shocked["open"].iat[300] == pytest.approx(d["open"].iat[300] * 0.7)


def test_trend_trades_next_open_with_costs():
    from src.strategy.trend_follow import TrendParams, simulate_trend

    idx = pd.date_range("2024-01-01", periods=5, freq="D")
    close = [100.0, 100.0, 120.0, 130.0, 90.0]
    d = pd.DataFrame({"open": [100.0, 100.0, 110.0, 125.0, 95.0], "high": 200.0, "low": 1.0,
                      "close": close, "volume": 1.0}, index=idx)
    p = TrendParams(rule="sma", sma_n=2, taker_fee=0.001, slippage=0.0)
    eq, trades = simulate_trend(d, p, 1000.0)
    # 3日目の終値(120) > SMA2(110) → 4日目の始値 125 で買い
    assert trades[0]["side"] == "buy" and trades[0]["price"] == 125.0
    qty = 1000.0 / (125.0 * 1.001)
    assert eq.iloc[3] == pytest.approx(qty * 130.0)


def test_trend_max_weight_caps_exposure():
    from src.strategy.trend_follow import TrendParams, target_weights, to_daily

    d = to_daily(synthetic(years=1, seed=4))
    w = target_weights(d, TrendParams(rule="sma", sma_n=20, max_weight=0.5))
    assert w.max() == pytest.approx(0.5) and w.min() >= 0


def _trend_bot(tmp_path, df_h, now):
    from src.trading.paper_trend_bot import DEFAULT_CANDIDATES, PaperTrendBot

    def fetch(since):
        x = df_h[(df_h.index.as_unit("ms").asi8 >= since) & (df_h.index.as_unit("ms").asi8 <= now["ms"])]
        out = x.reset_index(drop=True)
        out.insert(0, "timestamp", x.index.as_unit("ms").asi8)
        return out

    return PaperTrendBot(DEFAULT_CANDIDATES, "bitbank", "BTC/JPY", 100_000, str(tmp_path),
                         now_fn=lambda: now["ms"], fetch_fn=fetch)


def test_paper_trend_bot_matches_backtest_and_halts(tmp_path):
    from src.strategy.trend_follow import simulate_trend, to_daily
    from src.trading.paper_trend_bot import DEFAULT_CANDIDATES

    df_h = synthetic(years=1.2, seed=8)
    d = to_daily(df_h)
    # JST の日付の 1:10 に実行する、を 60 日分くり返す
    days = d.index[300:360]
    now = {"ms": 0}
    jst_ms = lambda day: int((pd.Timestamp(day) + pd.Timedelta(minutes=70) - pd.Timedelta(hours=9)).value // 10**6)
    for i, day in enumerate(days):
        now["ms"] = jst_ms(day)
        bot = _trend_bot(tmp_path, df_h, now)  # 毎回作り直して、状態の保存・復元も確かめる
        bot.tick()
        bot.tick()  # 同じ日に2回動いても売買は1回だけ
    # バックテストを同じ期間で実行した結果と一致する
    for name, p in DEFAULT_CANDIDATES.items():
        eq, _ = simulate_trend(d, p, 100_000, days[0], days[-1])
        st = bot.state[name]
        last_open = d.loc[days[-1], "open"]
        bt_open_value = eq.iloc[-1] - st["btc"] * (d.loc[days[-1], "close"] - last_open)
        assert st["money"] + st["btc"] * last_open == pytest.approx(bt_open_value, rel=1e-9)
    daily = pd.read_csv(tmp_path / "trend_bitbank_BTCJPY_daily.csv")
    assert len(daily) == 2 * len(days)

    # 緊急停止ファイルがあると、全て売って以後は買わない
    (tmp_path / "HALT").write_text("stop")
    for day in d.index[360:365]:
        now["ms"] = jst_ms(day)
        bot = _trend_bot(tmp_path, df_h, now)
        bot.tick()
    assert all(bot.state[n]["btc"] == 0 for n in DEFAULT_CANDIDATES)


def test_paper_trend_bot_manual_signal_follows_candidate1(tmp_path):
    """手動ルール: 監視の合図がなければ、候補1と同じ日に買い・売りし、保有中は量を調整しない。"""
    from src.strategy.trend_follow import target_weights, to_daily
    from src.trading.paper_trend_bot import DEFAULT_CANDIDATES

    df_h = synthetic(years=1.5, seed=8)
    d = to_daily(df_h)
    days = d.index[200:400]
    now = {"ms": 0}
    jst_ms = lambda day: int((pd.Timestamp(day) + pd.Timedelta(minutes=70) - pd.Timedelta(hours=9)).value // 10**6)
    kinds = []
    for day in days:
        now["ms"] = jst_ms(day)
        bot = _trend_bot(tmp_path, df_h, now)
        bot.tick()
        bot.tick()
        kinds.append(json.loads((tmp_path / "manual_signal.json").read_text(encoding="utf-8"))["kind"])
    w = target_weights(d, DEFAULT_CANDIDATES["donchian55_20"]).shift(1).loc[days]  # その日の始値で使う比率
    on = (w > 0).astype(int)
    expect_buy = int(((on.diff() == 1) | ((on == 1) & (on.index == days[0]))).sum())
    assert kinds.count("buy") == expect_buy and kinds.count("buy") > 0
    assert kinds.count("sell") in (expect_buy, expect_buy - 1)
    assert set(kinds) <= {"buy", "sell", "none"}
