"""
ろうそく足分析とひげ検知ロジック
"""
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from enum import Enum
import pandas as pd
import numpy as np


class WickType(Enum):
    """ヒゲの種類"""
    UPPER_WICK = "upper_wick"
    LOWER_WICK = "lower_wick"
    BOTH_WICKS = "both_wicks"
    NO_SIGNIFICANT_WICK = "no_significant_wick"


class TrendDirection(Enum):
    """トレンド方向"""
    BULLISH = "bullish"
    BEARISH = "bearish"
    SIDEWAYS = "sideways"


@dataclass
class CandleData:
    """ろうそく足データ"""
    open: float
    high: float
    low: float
    close: float
    volume: float
    timestamp: int
    symbol: str


@dataclass
class WickAnalysis:
    """ヒゲ分析結果"""
    upper_wick_length: float
    lower_wick_length: float
    body_length: float
    upper_wick_ratio: float
    lower_wick_ratio: float
    wick_type: WickType
    is_significant: bool
    signal_strength: float


class CandleAnalyzer:
    """ろうそく足とヒゲの分析クラス"""

    def __init__(self, wick_ratio_threshold: float = 2.0):
        self.wick_ratio_threshold = wick_ratio_threshold

    def analyze_candle(self, candle: CandleData) -> WickAnalysis:
        """
        ろうそく足のヒゲを分析

        Args:
            candle: ろうそく足データ

        Returns:
            WickAnalysis: ヒゲ分析結果
        """
        # 実体の長さ
        body_length = abs(candle.close - candle.open)

        # ヒゲの長さ計算
        if candle.close > candle.open:  # 陽線
            upper_wick_length = candle.high - candle.close
            lower_wick_length = candle.open - candle.low
        else:  # 陰線
            upper_wick_length = candle.high - candle.open
            lower_wick_length = candle.close - candle.low

        # ヒゲの比率計算（実体がゼロの場合は価格幅を使用）
        reference_length = max(body_length, (candle.high - candle.low) * 0.1)
        upper_wick_ratio = upper_wick_length / reference_length if reference_length > 0 else 0
        lower_wick_ratio = lower_wick_length / reference_length if reference_length > 0 else 0

        # ヒゲのタイプ判定
        wick_type = self._determine_wick_type(upper_wick_ratio, lower_wick_ratio)

        # 有意性判定
        is_significant = self._is_wick_significant(upper_wick_ratio, lower_wick_ratio)

        # シグナル強度計算
        signal_strength = self._calculate_signal_strength(
            upper_wick_ratio, lower_wick_ratio, body_length, candle.volume
        )

        return WickAnalysis(
            upper_wick_length=upper_wick_length,
            lower_wick_length=lower_wick_length,
            body_length=body_length,
            upper_wick_ratio=upper_wick_ratio,
            lower_wick_ratio=lower_wick_ratio,
            wick_type=wick_type,
            is_significant=is_significant,
            signal_strength=signal_strength
        )

    def _determine_wick_type(self, upper_ratio: float, lower_ratio: float) -> WickType:
        """ヒゲのタイプを判定"""
        threshold = self.wick_ratio_threshold

        if upper_ratio >= threshold and lower_ratio >= threshold:
            return WickType.BOTH_WICKS
        elif upper_ratio >= threshold:
            return WickType.UPPER_WICK
        elif lower_ratio >= threshold:
            return WickType.LOWER_WICK
        else:
            return WickType.NO_SIGNIFICANT_WICK

    def _is_wick_significant(self, upper_ratio: float, lower_ratio: float) -> bool:
        """ヒゲが取引シグナルとして有意かどうか判定"""
        return (upper_ratio >= self.wick_ratio_threshold or
                lower_ratio >= self.wick_ratio_threshold)

    def _calculate_signal_strength(self, upper_ratio: float, lower_ratio: float,
                                 body_length: float, volume: float) -> float:
        """
        シグナル強度を計算（0-100のスコア）

        考慮要素:
        - ヒゲの比率
        - 実体の大きさ
        - 出来高
        """
        # ヒゲ比率スコア（最大40点）
        max_ratio = max(upper_ratio, lower_ratio)
        ratio_score = min(40, (max_ratio / self.wick_ratio_threshold) * 20)

        # 実体サイズスコア（最大30点）- 小さい実体ほど高得点
        body_score = 30 if body_length < 0.001 else max(0, 30 - body_length * 10000)

        # 出来高スコア（最大30点）
        volume_score = min(30, volume / 1000000 * 10)

        total_score = ratio_score + body_score + volume_score
        return min(100, total_score)


class TrendAnalyzer:
    """トレンド分析クラス"""

    def __init__(self, lookback_periods: int = 20):
        self.lookback_periods = lookback_periods

    def analyze_trend(self, candles: List[CandleData]) -> TrendDirection:
        """
        直近のトレンド方向を分析

        Args:
            candles: ろうそく足データのリスト（新しい順）

        Returns:
            TrendDirection: トレンド方向
        """
        if len(candles) < self.lookback_periods:
            return TrendDirection.SIDEWAYS

        # 直近データを取得
        recent_candles = candles[:self.lookback_periods]
        closes = [c.close for c in recent_candles]

        # 移動平均による傾き計算
        short_ma = np.mean(closes[:5])
        long_ma = np.mean(closes[-10:])

        # 価格変化率
        price_change_ratio = (closes[0] - closes[-1]) / closes[-1]

        # トレンド判定
        if short_ma > long_ma and price_change_ratio > 0.02:
            return TrendDirection.BULLISH
        elif short_ma < long_ma and price_change_ratio < -0.02:
            return TrendDirection.BEARISH
        else:
            return TrendDirection.SIDEWAYS


class WickSignalGenerator:
    """ヒゲトレーディングシグナル生成クラス"""

    def __init__(self, candle_analyzer: CandleAnalyzer, trend_analyzer: TrendAnalyzer):
        self.candle_analyzer = candle_analyzer
        self.trend_analyzer = trend_analyzer

    def generate_signal(self, current_candle: CandleData,
                       historical_candles: List[CandleData]) -> Dict:
        """
        取引シグナルを生成

        Args:
            current_candle: 現在のろうそく足
            historical_candles: 過去のろうそく足データ

        Returns:
            Dict: 取引シグナル情報
        """
        # ヒゲ分析
        wick_analysis = self.candle_analyzer.analyze_candle(current_candle)

        # トレンド分析
        trend = self.trend_analyzer.analyze_trend(historical_candles)

        # シグナル生成
        signal = self._generate_trading_signal(wick_analysis, trend, current_candle)

        return {
            'symbol': current_candle.symbol,
            'timestamp': current_candle.timestamp,
            'signal_type': signal['type'],
            'action': signal['action'],
            'confidence': signal['confidence'],
            'entry_price': current_candle.close,
            'stop_loss': signal['stop_loss'],
            'take_profit': signal['take_profit'],
            'wick_analysis': wick_analysis,
            'trend': trend,
            'reason': signal['reason']
        }

    def _generate_trading_signal(self, wick_analysis: WickAnalysis,
                               trend: TrendDirection, candle: CandleData) -> Dict:
        """トレーディングシグナルを生成"""

        if not wick_analysis.is_significant:
            return {
                'type': 'no_signal',
                'action': 'hold',
                'confidence': 0,
                'stop_loss': None,
                'take_profit': None,
                'reason': 'ヒゲが取引基準を満たしていません'
            }

        signal_strength = wick_analysis.signal_strength
        entry_price = candle.close

        # 上ヒゲシグナル（売り）
        if wick_analysis.wick_type == WickType.UPPER_WICK:
            # トレンドと逆方向の場合、シグナル強度を上げる
            confidence = signal_strength
            if trend == TrendDirection.BEARISH:
                confidence *= 1.2

            stop_loss = candle.high * 1.005  # ヒゲの高値少し上
            take_profit = entry_price * 0.98  # 2%利確

            return {
                'type': 'upper_wick',
                'action': 'sell',
                'confidence': min(100, confidence),
                'stop_loss': stop_loss,
                'take_profit': take_profit,
                'reason': f'上ヒゲ検出 (比率: {wick_analysis.upper_wick_ratio:.2f})'
            }

        # 下ヒゲシグナル（買い）
        elif wick_analysis.wick_type == WickType.LOWER_WICK:
            confidence = signal_strength
            if trend == TrendDirection.BULLISH:
                confidence *= 1.2

            stop_loss = candle.low * 0.995  # ヒゲの安値少し下
            take_profit = entry_price * 1.02  # 2%利確

            return {
                'type': 'lower_wick',
                'action': 'buy',
                'confidence': min(100, confidence),
                'stop_loss': stop_loss,
                'take_profit': take_profit,
                'reason': f'下ヒゲ検出 (比率: {wick_analysis.lower_wick_ratio:.2f})'
            }

        # 両方向ヒゲ（様子見）
        else:
            return {
                'type': 'both_wicks',
                'action': 'hold',
                'confidence': 0,
                'stop_loss': None,
                'take_profit': None,
                'reason': '上下ヒゲ両方検出 - 方向性不明'
            }