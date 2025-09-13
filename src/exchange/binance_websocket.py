"""
Binance WebSocket接続とデータ取得
"""
import asyncio
import json
import sys
from typing import Dict, List, Callable, Optional
import websockets
from loguru import logger
from datetime import datetime

from src.core.candle_analyzer import CandleData, CandleAnalyzer, TrendAnalyzer, WickSignalGenerator


class BinanceWebSocket:
    """Binance WebSocket接続クラス"""

    def __init__(self):
        self.base_url = "wss://stream.binance.com:9443"
        self.connections = {}
        self.callback_handlers = {}
        self.running = False

    async def connect_kline_stream(self, symbol: str, interval: str = "1m",
                                 callback: Optional[Callable] = None):
        """
        Kline（ろうそく足）データストリームに接続

        Args:
            symbol: 通貨ペア（例: "btcusdt"）
            interval: 時間足（例: "1m", "5m", "1h"）
            callback: データ受信時のコールバック関数
        """
        stream_name = f"{symbol.lower()}@kline_{interval}"
        uri = f"{self.base_url}/ws/{stream_name}"

        logger.info(f"WebSocket接続開始: {uri}")

        try:
            async with websockets.connect(uri) as websocket:
                self.connections[symbol] = websocket

                if callback:
                    self.callback_handlers[symbol] = callback

                await self._listen_for_messages(websocket, symbol)

        except Exception as e:
            logger.error(f"WebSocket接続エラー ({symbol}): {e}")
            raise

    async def connect_all_symbols_stream(self, symbols: List[str], interval: str = "1m",
                                       callback: Optional[Callable] = None):
        """
        複数シンボルのKlineストリームに同時接続

        Args:
            symbols: 通貨ペアのリスト
            interval: 時間足
            callback: データ受信時のコールバック関数
        """
        # ストリーム名を作成
        streams = [f"{symbol.lower()}@kline_{interval}" for symbol in symbols]

        # 複数ストリーム用のURI
        uri = f"{self.base_url}/stream"

        # サブスクリプション用のメッセージ
        subscribe_message = {
            "method": "SUBSCRIBE",
            "params": streams,
            "id": 1
        }

        logger.info(f"複数シンボル WebSocket接続開始: {len(symbols)}銘柄")

        try:
            async with websockets.connect(uri) as websocket:
                # サブスクリプション送信
                await websocket.send(json.dumps(subscribe_message))

                if callback:
                    self.callback_handlers['all_symbols'] = callback

                await self._listen_for_multi_stream_messages(websocket)

        except Exception as e:
            logger.error(f"複数シンボル WebSocket接続エラー: {e}")
            raise

    async def _listen_for_messages(self, websocket, symbol: str):
        """単一シンボル用メッセージリスナー"""
        try:
            async for message in websocket:
                data = json.loads(message)

                if 'k' in data:  # Klineデータ
                    candle_data = self._parse_kline_data(data['k'])

                    # コールバック実行
                    if symbol in self.callback_handlers:
                        await self.callback_handlers[symbol](candle_data)

        except websockets.exceptions.ConnectionClosed:
            logger.warning(f"WebSocket接続が閉じられました: {symbol}")
        except Exception as e:
            logger.error(f"メッセージ受信エラー ({symbol}): {e}")

    async def _listen_for_multi_stream_messages(self, websocket):
        """複数シンボル用メッセージリスナー"""
        try:
            async for message in websocket:
                data = json.loads(message)

                # サブスクリプション確認メッセージをスキップ
                if 'result' in data:
                    continue

                if 'data' in data and 'k' in data['data']:
                    candle_data = self._parse_kline_data(data['data']['k'])

                    # コールバック実行
                    if 'all_symbols' in self.callback_handlers:
                        await self.callback_handlers['all_symbols'](candle_data)

        except websockets.exceptions.ConnectionClosed:
            logger.warning("複数シンボル WebSocket接続が閉じられました")
        except Exception as e:
            logger.error(f"複数シンボル メッセージ受信エラー: {e}")

    def _parse_kline_data(self, kline_data: Dict) -> CandleData:
        """KlineデータをCandleDataに変換"""
        return CandleData(
            open=float(kline_data['o']),
            high=float(kline_data['h']),
            low=float(kline_data['l']),
            close=float(kline_data['c']),
            volume=float(kline_data['v']),
            timestamp=int(kline_data['t']),
            symbol=kline_data['s']
        )


class WickDetectionTester:
    """ヒゲ検知テスト用クラス"""

    def __init__(self, wick_ratio_threshold: float = 2.0):
        self.candle_analyzer = CandleAnalyzer(wick_ratio_threshold)
        self.trend_analyzer = TrendAnalyzer()
        self.signal_generator = WickSignalGenerator(self.candle_analyzer, self.trend_analyzer)
        self.historical_data = {}  # symbol -> List[CandleData]
        self.max_history = 50

    async def on_candle_received(self, candle: CandleData):
        """
        Klineデータ受信時の処理

        Args:
            candle: 受信したろうそく足データ
        """
        symbol = candle.symbol

        # 履歴データを保存
        if symbol not in self.historical_data:
            self.historical_data[symbol] = []

        self.historical_data[symbol].insert(0, candle)

        # 履歴サイズ制限
        if len(self.historical_data[symbol]) > self.max_history:
            self.historical_data[symbol] = self.historical_data[symbol][:self.max_history]

        # ヒゲ分析実行
        await self._analyze_and_display(candle)

    async def _analyze_and_display(self, candle: CandleData):
        """ヒゲ分析と結果表示"""
        symbol = candle.symbol

        # 十分な履歴データがある場合のみ分析
        if len(self.historical_data[symbol]) < 5:
            return

        # シグナル生成
        signal = self.signal_generator.generate_signal(
            candle, self.historical_data[symbol]
        )

        # 有意なシグナルのみ表示
        if signal['signal_type'] != 'no_signal':
            await self._display_signal(signal)

    async def _display_signal(self, signal: Dict):
        """シグナル結果の表示"""
        timestamp = datetime.fromtimestamp(signal['timestamp'] / 1000)

        print(f"\n{'='*60}")
        print(f"🚨 ヒゲ検知シグナル発生!")
        print(f"シンボル: {signal['symbol']}")
        print(f"時刻: {timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"シグナルタイプ: {signal['signal_type']}")
        print(f"推奨アクション: {signal['action']}")
        print(f"信頼度: {signal['confidence']:.1f}%")
        print(f"エントリー価格: {signal['entry_price']:.6f}")

        if signal['stop_loss']:
            print(f"ストップロス: {signal['stop_loss']:.6f}")
        if signal['take_profit']:
            print(f"利確価格: {signal['take_profit']:.6f}")

        print(f"理由: {signal['reason']}")
        print(f"トレンド: {signal['trend'].value}")

        # ヒゲ詳細情報
        wick = signal['wick_analysis']
        print(f"\n📊 ヒゲ分析詳細:")
        print(f"  上ヒゲ比率: {wick.upper_wick_ratio:.2f}")
        print(f"  下ヒゲ比率: {wick.lower_wick_ratio:.2f}")
        print(f"  実体長: {wick.body_length:.6f}")
        print(f"  シグナル強度: {wick.signal_strength:.1f}/100")
        print(f"{'='*60}")

        # 出力フラッシュ
        sys.stdout.flush()


async def test_single_symbol():
    """単一シンボルのテスト"""
    print("🔍 単一シンボル（BTCUSDT）ヒゲ検知テスト開始...")

    ws = BinanceWebSocket()
    tester = WickDetectionTester()

    try:
        await ws.connect_kline_stream("BTCUSDT", "1m", tester.on_candle_received)
    except KeyboardInterrupt:
        print("\n✋ テスト停止")
    except Exception as e:
        print(f"❌ エラー: {e}")


async def test_multiple_symbols():
    """複数シンボルのテスト"""
    symbols = ["BTCUSDT", "ETHUSDT", "ADAUSDT", "DOTUSDT", "LINKUSDT"]

    print(f"🔍 複数シンボル（{len(symbols)}銘柄）ヒゲ検知テスト開始...")
    print(f"監視対象: {', '.join(symbols)}")

    ws = BinanceWebSocket()
    tester = WickDetectionTester()

    try:
        await ws.connect_all_symbols_stream(symbols, "1m", tester.on_candle_received)
    except KeyboardInterrupt:
        print("\n✋ テスト停止")
    except Exception as e:
        print(f"❌ エラー: {e}")


if __name__ == "__main__":
    import sys

    print("🤖 Binance ひげ検知テスト")
    print("Ctrl+C で停止")

    if len(sys.argv) > 1 and sys.argv[1] == "multi":
        asyncio.run(test_multiple_symbols())
    else:
        asyncio.run(test_single_symbol())