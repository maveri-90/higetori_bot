import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.trading.manual_signal import decide_manual, headline, load_onchain_action  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 6, 10, 17, tzinfo=JST)
NONE = {"active": "none", "until_jst": "", "reason": ""}
CAUTION = {"active": "caution", "until_jst": "2026-12-10 00:00", "reason": "移動先から取引所へ"}
STOP = {"active": "stop", "until_jst": "2026-12-10 00:00", "reason": "米国政府から取引所へ"}


def test_buy_on_fresh_breakout():
    s = decide_manual(False, 0.2, 0.0, NONE, False, 100_000)
    assert s["kind"] == "buy" and s["amount"] == 20_000 and "55日" in s["reason"]
    h = headline(s, 10_000_000, 100_000)
    assert h.startswith("やること: 買う — 約¥20,000（資金の 20%") and "0.0020 BTC" in h


def test_nothing_while_flat_in_downtrend():
    assert decide_manual(False, 0.0, 0.0, STOP, False, 100_000)["kind"] == "none"


def test_skip_once_then_buy_after_expiry():
    s = decide_manual(False, 0.2, 0.0, CAUTION, False, 100_000)
    assert s["kind"] == "skip" and s["until"] == "2026-12-10 00:00"
    # 同じ見送りは2回目以降は知らせない
    assert decide_manual(False, 0.2, 0.2, CAUTION, False, 100_000, "2026-12-10 00:00")["kind"] == "none"
    # 期限切れ後、トレンドが続いていれば買う
    s = decide_manual(False, 0.25, 0.2, NONE, False, 100_000, "2026-12-10 00:00")
    assert s["kind"] == "buy" and "見送りの期限" in s["reason"]


def test_sell_on_exit_stop_or_halt_and_hold_on_caution():
    assert decide_manual(True, 0.0, 0.2, NONE, False, 100_000)["kind"] == "sell"
    assert "保有0%" in decide_manual(True, 0.2, 0.2, STOP, False, 100_000)["reason"]
    assert decide_manual(True, 0.2, 0.2, NONE, True, 100_000)["kind"] == "sell"
    assert decide_manual(True, 0.2, 0.2, CAUTION, False, 100_000)["kind"] == "none"


def test_unknown_onchain_still_buys_with_note():
    s = decide_manual(False, 0.2, 0.0, {"active": "unknown", "until_jst": "", "reason": "確認できませんでした"},
                      False, 100_000)
    assert s["kind"] == "buy" and "確認できませんでした" in s["reason"]


def test_load_onchain_action(tmp_path):
    p = tmp_path / "a.json"
    assert load_onchain_action(str(p), NOW)["active"] == "unknown"
    p.write_text(json.dumps({"active": "stop", "until_jst": "2026-12-10 00:00", "reason": "x"}), encoding="utf-8")
    assert load_onchain_action(str(p), NOW)["active"] == "stop"
    assert load_onchain_action(str(p), NOW + timedelta(days=5))["active"] == "none"  # 期限切れ
    p.write_text("{", encoding="utf-8")
    assert load_onchain_action(str(p), NOW)["active"] == "unknown"
    assert load_onchain_action(None, NOW)["active"] == "none"


def test_decide_wick_place_move_cancel():
    from src.trading.manual_signal import decide_wick, wick_headline
    s = decide_wick(None, 10_000_000, "none", False)
    assert s["kind"] == "place" and s["level"] == 8_500_000
    assert "¥8,500,000" in wick_headline(s, 100_000) and "0.0012 BTC" in wick_headline(s, 100_000)
    assert decide_wick(8_500_000, 10_200_000, "none", False)["kind"] == "none"     # 2% のずれはそのまま
    assert decide_wick(8_500_000, 10_400_000, "none", False)["kind"] == "place"    # 4% ずれたら置き直す
    assert decide_wick(8_500_000, 10_000_000, "stop", False)["kind"] == "cancel"
    assert decide_wick(8_500_000, 10_000_000, "caution", False)["kind"] == "none"
    assert decide_wick(None, 10_000_000, "stop", False)["kind"] == "none"


def test_wick_fill():
    import pandas as pd
    from src.trading.manual_signal import wick_fill
    idx = pd.date_range("2026-12-01", periods=4, freq="h")
    bars = pd.DataFrame({"open": [100, 95, 84, 90], "low": [94, 84.9, 80, 88]}, index=idx)
    assert wick_fill(bars, 85) == (84, idx[2])  # 84.9 は 0.2% 未満の割り込みなので約定しない。次の足は始値 84 で約定
    assert wick_fill(bars, 70) is None


def test_currency_follows_symbol():
    from src.trading.manual_signal import currency_mark, decide_wick, money, wick_headline
    assert currency_mark("BTC/JPY") == "¥"
    assert currency_mark("BTC/USD") == "$" and currency_mark("BTC/USDT") == "$"
    assert money(45950.6, "$") == "$45,951"
    sig = decide_wick(None, 46000.0, "none", False, "$")
    assert "$39,100" in wick_headline(sig, 1000.0, "$") and "$100分" in wick_headline(sig, 1000.0, "$")
    moved = decide_wick(39100.0, 50000.0, "none", False, "$")
    assert moved["kind"] == "place" and "$39,100" in moved["reason"]
    buy = decide_manual(False, 0.25, 0.0, NONE, False, 1000.0)
    assert "約$250" in headline(buy, 46000.0, 1000.0, "$")
