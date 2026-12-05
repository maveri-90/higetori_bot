"""価格データの取得・読み込み・合成データ生成。"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

HOUR_MS = 3_600_000
TF_MS = {"1h": HOUR_MS, "1d": 24 * HOUR_MS}


def fetch_ohlcv_range(exchange_id: str, symbol: str, timeframe: str, since_ms: int,
                      until_ms: int | None = None, verbose: bool = False,
                      max_retries: int = 5) -> pd.DataFrame:
    """ccxt で OHLCV をページングしながら取得する（公開APIのみ、APIキー不要）。"""
    ex = make_exchange(exchange_id)
    until_ms = until_ms or int(time.time() * 1000)
    if exchange_id == "bitbank" and timeframe == "1d":
        return _bitbank_daily(ex, symbol, since_ms, until_ms)
    step = TF_MS[timeframe]
    rows: list = []
    since = since_ms
    empty_streak = 0
    errors = 0
    while since < until_ms:
        try:
            batch = ex.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            errors = 0
        except Exception as e:  # 一時的なエラーは数回までリトライし、続くなら中断
            errors += 1
            if errors > max_retries:
                raise RuntimeError(f"{exchange_id} からの取得に {max_retries} 回連続で失敗しました: {e}") from e
            if verbose:
                print(f"⚠️ 取得失敗 ({errors}/{max_retries})、{3 * errors}秒後に再試行: {type(e).__name__}", flush=True)
            time.sleep(3 * errors)
            continue
        batch = [b for b in batch if b[0] >= since]
        if not batch:
            # データの欠け（取引所の停止日など）を飛び越える
            empty_streak += 1
            if empty_streak > 400:
                break
            since += 24 * HOUR_MS if timeframe == "1h" else 365 * 24 * HOUR_MS
            continue
        empty_streak = 0
        rows.extend(batch)
        since = batch[-1][0] + step
        if verbose:
            print(f"  {pd.Timestamp(batch[-1][0], unit='ms', tz='UTC'):%Y-%m-%d %H:%M}  累計 {len(rows)} 本", flush=True)
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    return df.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)


def make_exchange(exchange_id: str):
    """ccxt の取引所オブジェクトを作る。
    ccxt は環境変数のプロキシ設定を読まないので、HTTPS_PROXY / 証明書バンドルがあれば明示的に渡す。"""
    import ccxt  # 遅延 import: バックテストだけなら ccxt は不要

    ex = getattr(ccxt, exchange_id)({"enableRateLimit": True})
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        ex.httpsProxy = proxy
    ca = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
    if ca:
        ex.verify = ca
    return ex


def _bitbank_daily(ex, symbol: str, since_ms: int, until_ms: int) -> pd.DataFrame:
    """bitbank の日足は「年」単位の API（/candlestick/1day/YYYY）。
    ccxt は日付（YYYYMMDD）で呼んでしまいエラーになるため、直接呼び出す。"""
    pair = symbol.replace("/", "_").lower()
    rows = []
    y0 = pd.Timestamp(since_ms, unit="ms", tz="UTC").year
    y1 = pd.Timestamp(until_ms, unit="ms", tz="UTC").year
    for y in range(y0, y1 + 1):
        res = ex.publicGetPairCandlestickCandletypeYyyymmdd({"pair": pair, "candletype": "1day", "yyyymmdd": str(y)})
        for o, h, l, c, v, ts in res["data"]["candlestick"][0]["ohlcv"]:
            if since_ms <= ts <= until_ms:
                rows.append([int(ts), float(o), float(h), float(l), float(c), float(v)])
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    return df.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)


def load_csv(path: str) -> pd.DataFrame:
    """timestamp(ms) または datetime 列を持つ CSV を読み、UTC DatetimeIndex にする。"""
    df = pd.read_csv(path)
    cols = {c.lower(): c for c in df.columns}
    if "timestamp" in cols:
        ts = df[cols["timestamp"]]
        idx = pd.to_datetime(ts, unit="ms", utc=True) if np.issubdtype(ts.dtype, np.number) else pd.to_datetime(ts, utc=True)
    elif "datetime" in cols:
        idx = pd.to_datetime(df[cols["datetime"]], utc=True)
    else:
        raise ValueError("CSV に timestamp か datetime 列が必要です")
    out = pd.DataFrame({k: df[cols[k]].astype(float).to_numpy() for k in ["open", "high", "low", "close", "volume"]},
                       index=pd.DatetimeIndex(idx, name="time"))
    out = out[~out.index.duplicated()].sort_index()
    return out


def to_frame(raw: pd.DataFrame) -> pd.DataFrame:
    out = raw.set_index(pd.to_datetime(raw["timestamp"], unit="ms", utc=True))[["open", "high", "low", "close", "volume"]]
    out.index.name = "time"
    return out.astype(float)


def synthetic(years: float = 3, seed: int = 7, start_price: float = 10_000_000) -> pd.DataFrame:
    """動作確認専用の合成データ（上昇・暴落・横ばいの相場が切り替わるランダムウォーク）。
    結果に投資判断上の意味はありません。"""
    rng = np.random.default_rng(seed)
    n = int(years * 365 * 24)
    regimes = {"bull": (0.00004, 0.006), "bear": (-0.00008, 0.009), "crash": (-0.0012, 0.02), "flat": (0.0, 0.004)}
    names = list(regimes)
    trans = {"bull": [0.997, 0.002, 0.0002, 0.0008], "bear": [0.001, 0.997, 0.0015, 0.0005],
             "crash": [0.01, 0.04, 0.95, 0.0], "flat": [0.002, 0.001, 0.0002, 0.9968]}
    r = "bull"
    rets = np.empty(n)
    for i in range(n):
        mu, sd = regimes[r]
        rets[i] = mu + sd * rng.standard_t(4) / np.sqrt(2)
        pr = np.array(trans[r]); r = names[rng.choice(4, p=pr / pr.sum())]
    close = start_price * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[start_price], close[:-1]])
    spread = np.abs(rng.normal(0, 0.004, n)) * close
    high = np.maximum(open_, close) + spread * rng.random(n)
    low = np.minimum(open_, close) - spread * rng.random(n)
    vol = rng.lognormal(3, 0.5, n) * (1 + 20 * np.abs(rets))
    idx = pd.date_range("2022-01-01", periods=n, freq="h", tz="UTC", name="time")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": vol}, index=idx)


def index_ms(idx: pd.DatetimeIndex) -> np.ndarray:
    """DatetimeIndex を UTC ミリ秒の整数配列にする（pandas の内部単位に依存しない）。"""
    return idx.as_unit("ms").asi8
