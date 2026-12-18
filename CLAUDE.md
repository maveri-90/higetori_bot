# Claude 開発履歴

## プロジェクト概要
- **プロジェクト名**: ひげとりbot
- **目的**: Binanceでのひげ（ウィック）検知による自動取引システム
- **開発開始日**: 2025-09-13
- **言語**: Python 3.8+

## 実装した機能

### 2025-09-13 - 初期プロジェクト構築

#### 1. プロジェクト構造
```
ひげとりbot/
├── src/
│   ├── core/               # ひげ分析エンジン
│   ├── exchange/           # 取引所API・WebSocket
│   ├── strategy/           # 取引戦略（今後実装）
│   └── utils/              # ユーティリティ（今後実装）
├── tests/                  # テストコード
├── docs/                   # ドキュメント
├── config/                 # 設定ファイル
├── logs/                   # ログファイル
├── main.py                 # メイン実行ファイル
└── setup_test.py           # セットアップテストスクリプト
```

#### 2. コア機能実装

**src/core/candle_analyzer.py**
- `CandleData`: ろうそく足データクラス
- `WickAnalysis`: ヒゲ分析結果クラス
- `CandleAnalyzer`: ひげ検知メインクラス
  - ヒゲ/実体比率計算
  - 有意性判定（デフォルト閾値: 2.0）
  - シグナル強度計算（0-100スコア）
- `TrendAnalyzer`: トレンド分析クラス
- `WickSignalGenerator`: 取引シグナル生成クラス

**主要アルゴリズム**:
- 上ヒゲ検出 → 売りシグナル
- 下ヒゲ検出 → 買いシグナル
- 両方向ヒゲ → 様子見

#### 3. WebSocket実装

**src/exchange/binance_websocket.py**
- `BinanceWebSocket`: Binance WebSocket接続クラス
- `WickDetectionTester`: リアルタイムひげ検知テスト
- 単一シンボル/複数シンボル対応
- 非同期処理でリアルタイム監視

#### 4. セキュリティ設定

**.gitignore**
- 機密情報ファイル除外
- Python標準除外項目
- 取引データ除外

**.env.example**
- APIキー設定テンプレート
- 取引パラメータ設定
- セキュリティに配慮した構成

#### 5. テスト・実行環境

**main.py**
- コマンドライン実行インターフェース
- テストモード（単一/複数銘柄）
- 本格運用モード（未実装）

**setup_test.py**
- 環境確認スクリプト
- 依存関係チェック
- WebSocket接続テスト
- ひげ分析ロジックテスト

### 2026-12-05 - 押し目買い戦略（1時間足）の追加

#### 背景
BTC の急落局面向けに、ひげ検知（1分足）とは別の短期戦略として押し目買いを検討。
取引所は未決定のため、ccxt で bitbank / GMOコイン / Binance を切り替えられる構成にした。

#### 追加ファイル
- `src/strategy/dip_buy.py`: `Params`（全パラメータ）、`compute_indicators`（EMA/ATR/RSI(2)/日足SMA/シグナル）、`Engine`（約定・損切り・利確・時間切れ・損失ストッパー）
- `src/backtest/runner.py`: バックテスト、評価指標、暴落局面別の評価、ウォークフォワード検証
- `src/backtest/cli.py`: `main.py fetch / backtest / paper` の実装
- `src/trading/paper_dip_bot.py`: ペーパートレード（毎時、状態を JSON 保存して再開可能）
- `src/utils/market_data.py`: ccxt でのデータ取得、CSV 読み込み、動作確認用の合成データ
- `config/dip_buy.json`: 戦略パラメータと取引所別の手数料プロファイル
- `tests/test_dip_buy.py`: 単体テスト12件（約定・損切り額・利確・期限切れ・先読みなし・状態の復元など）
- `docs/dip_buy_strategy.md`: ルールと検証手順

#### 技術的な判断
- バックテストとペーパートレードで同じ `Engine` を使い、検証結果とボットの動作がずれないようにした
- 約定判定は保守的（同じ足で約定と損切りに触れたら損切り、約定した足では利確しない）
- 分割指値の基準を「EMA − ATR×k」から「シグナル足の終値 − ATR×k」に変更（シグナル時点で1段目を下回っているため）
- `main.py` の WebSocket 系 import を遅延読み込みに変更（押し目買いのコマンドで websockets を不要にするため）
- pandas 2 以降は DatetimeIndex の内部単位がナノ秒とは限らないため、ミリ秒変換は `as_unit("ms")` を使う

#### 未対応
- 実データでのバックテスト（開発環境から取引所APIに接続できなかったため、合成データでのみ動作確認）
- 本番発注（docs の TODO 参照）

### 2026-12-05 - 実データでの検証とイベントスタディ

- bitbank BTC/JPY 1時間足（2018〜2026）でバックテスト。初期パラメータは全期間 -44%（詳細は `docs/research_log.md`）
- `src/research/event_study.py` と `main.py study` を追加: 急落・EMA乖離・下げ止まり確認・相場状態別に、その後の超過リターンと t 値を集計
- 過剰最適化を避けるため、2025-01-01 以降のデータは最終確認用に封印（`--holdout-from` で変更可）
- `src/utils/market_data.py`: ccxt にプロキシ設定を渡す処理、bitbank 日足の取得不具合の回避
- `src/strategy/momentum_short.py` と `main.py short` を追加: 仮説H1（EMA乖離後の短期ショート）を16通りで検証 → 棄却（`docs/research_log.md` #3）
- `src/trading/paper_trend_bot.py` と `main.py paper-trend` を追加: 最終確認に合格した2候補（保有上限30%）を並行してペーパートレード。売買計算はバックテストと共通の `rebalance()`、緊急停止は `trading_data/HALT`
- `src/strategy/trend_follow.py` と `main.py trend` を追加: 案A（日足トレンドフォロー）を10通りで検証し、過去にない暴落を人工的に入れるストレステストも実施（#4）
- `src/trading/manual_signal.py` を追加: 普段は取引しない人向けの手動売買の指示（買う／買い見送り／売る）。候補1（高値55日/安値20日）の合図に onchain-watch の `state/action.json`（期限内の caution / stop）を重ね、ペーパートレードの実行時に `trading_data/manual_signal.json` と `MANUAL=` 行を出す。同じ指示どおりの仮想売買も `manual` として記録
- 深い指値のひげ取り（研究ログ #8 で合格）: 前日終値 -15% に資金10%の買い指値、約定したらその日の終値で売る。`manual_signal.decide_wick` で「置く／置き直す（3%以上ずれたら）／取り消す（監視の stop・HALT）」を決め、ペーパートレードで `WICK=` 行と `trading_data/wick_trades.csv` を出す

### 2026-12-18 - 手動売買の指示をドル建て（BTC/USD）に変更

- `scripts/cloud_paper_run.sh` の既定を Bitstamp の BTC/USD・仮想資金 $1,000・記録先 `trading_data_usd/` に変更（`MARKET=jpy` で従来の bitbank BTC/JPY）。緊急停止は引き続き `trading_data/HALT`
- `manual_signal.currency_mark` / `money` を追加し、指示・ログの価格表示を通貨ペアに合わせて ¥ / $ で出すようにした
- `research/holdout_check.py`・`research/wick_limit.py` にデータの CSV パスを引数で渡せるようにした
- #4・#6・#8 を BTC/USD で再実行し、結論が変わらないことを確認（研究ログ #9）。Binance（本家）はクラウドから HTTP 451 で接続不可
- ペーパートレード内の変数 `money`（現金）と表示用関数が衝突するため、`paper_trend_bot.py` では `fmt_money` として import している

## 技術仕様

### 依存関係
- **WebSocket**: websockets 12.0
- **データ処理**: pandas 2.1.4, numpy 1.26.2
- **非同期**: asyncio, aiohttp 3.9.1
- **環境管理**: python-dotenv 1.0.0
- **ログ**: loguru 0.7.2

### 推奨設定
- **監視時間足**: 1分足
- **ヒゲ閾値**: 実体の2倍以上
- **リスク管理**: 1取引1%、損切り1%、利確2%
- **初期資金**: 10,000 USDT（仮想）

## 実装済み機能詳細

### ひげ検知アルゴリズム
1. **ヒゲ長計算**: 上ヒゲ = high - max(open, close)
2. **比率計算**: ヒゲ長 / 実体長（実体ゼロ時は価格幅の10%を基準）
3. **パターン識別**: 上ヒゲ/下ヒゲ/両方向/無効
4. **シグナル強度**: ヒゲ比率(40) + 実体サイズ(30) + 出来高(30) = 100点満点

### WebSocket機能
- Binance公式WebSocket API使用
- Klineデータリアルタイム受信
- 複数銘柄同時監視対応
- 自動再接続（未実装）
- エラーハンドリング

## 今後の実装予定

### Phase 2: ペーパートレーディング
- 仮想取引実行
- ポジション管理
- 損益計算
- 取引履歴記録

### Phase 3: リスク管理
- 資金管理システム
- 最大ドローダウン制限
- 連続損失制限
- 緊急停止機能

### Phase 4: 本格運用
- Binance API取引実行
- 注文管理
- ポジション監視
- 自動損切り・利確

### Phase 5: 拡張機能
- バックテスト機能
- 複数戦略対応
- Webダッシュボード
- 他取引所対応

## 注意事項・制限

### 現在の制限
- テストモードのみ（実取引なし）
- 単一戦略のみ
- リアルタイムのみ（履歴分析なし）
- 簡易的なトレンド判定

### 既知の問題
- 極端な市場状況での誤検知可能性
- 低流動性ペアでの不正確な分析
- ネットワーク障害時の再接続未実装

## セキュリティ対策

### 実装済み
- APIキーの.env分離
- 機密情報のGit除外
- テンプレートファイルによる安全な設定

### 今後実装予定
- APIキー暗号化
- 接続ログ監視
- 異常検知システム

## パフォーマンス

### 現在の性能
- WebSocket遅延: 通常 <50ms
- データ処理: ほぼリアルタイム
- メモリ使用量: 軽量

### 最適化予定
- バッファリング改善
- 並列処理強化
- メモリ使用量削減

---

**重要**: この開発ログは技術的な記録であり、投資アドバイスではありません。実際の取引前に十分なテストと検証を行ってください。