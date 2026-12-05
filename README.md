# 🤖 ひげとりbot - Binance Wick Trading Bot

Binanceでのひげ（ウィック）を検知して取引機会を見つけるPython製取引botです。

## ⚠️ 重要な注意事項

- **テスト必須**: 実際の取引前に必ず十分なテストを行ってください
- **リスク管理**: 投資は自己責任で行い、失っても問題ない金額のみ使用してください
- **段階的運用**: ペーパートレーディング → 少額テスト → 本格運用の順で進めてください

## 🚀 クイックスタート

### 1. 環境構築

```bash
# 仮想環境作成
python -m venv venv
source venv/bin/activate  # Windows: venv\\Scripts\\activate

# 依存関係インストール
pip install -r requirements.txt
```

### 2. 環境変数設定（本格運用時のみ必要）

```bash
# .envファイルを作成（テストのみの場合は不要）
cp .env.example .env
# .envファイルを編集してAPIキーを設定
```

### 3. テスト実行

```bash
# 単一銘柄（BTCUSDT）テスト
python main.py test

# 複数銘柄テスト
python main.py test-multi
```

## 📊 ひげ検知戦略

### デフォルト設定

- **監視時間足**: 1分足
- **検知条件**: ヒゲの長さが実体の2倍以上
- **リスク管理**: 1取引あたり1%リスク
- **損切り**: 1%
- **利確**: 2%

### 検知パターン

1. **上ヒゲパターン** → 売りシグナル
   - 上昇後の上ヒゲで反転を狙う

2. **下ヒゲパターン** → 買いシグナル
   - 下落後の下ヒゲで反発を狙う

## 📉 押し目買い戦略（1時間足・短期）

暴落中の「売られすぎ → 戻り」を分割指値で拾う戦略です。ルールの詳細は [docs/dip_buy_strategy.md](docs/dip_buy_strategy.md) を参照してください。
設定は `config/dip_buy.json`（取引所ごとの手数料は `profiles`）。APIキーは不要です。

```bash
# 1. 1時間足データの取得（公開API）
python main.py fetch --exchange bitbank --symbol BTC/JPY --since 2018-01-01

# 2. バックテスト（全期間 + 過去の暴落局面 + ウォークフォワード）
python main.py backtest --data data/bitbank_BTCJPY_1h.csv --periods --walk-forward

# パラメータを一時的に変えて比較
python main.py backtest --data data/bitbank_BTCJPY_1h.csv --set entry_atr_k=3 time_stop_h=24

# 3. ペーパートレード（仮想資金10万円、毎時実行。Ctrl+C で停止、再起動で続きから）
python main.py paper --exchange bitbank --symbol BTC/JPY --cash 100000

# 4. イベントスタディ（状況ごとの値動きを分析。2025年以降は最終確認用に封印）
python main.py study --data data/bitbank_BTCJPY_1h.csv

# 単体テスト（ネットワーク不要）
python -m pytest tests/test_dip_buy.py -q
```

- 結果は `backtest_results/`（trades.csv, equity.csv, walk_forward.csv）、ペーパートレードの記録は `trading_data/` に保存されます
- 動作確認だけなら `python main.py backtest --synthetic`（ランダム生成データ。成績に意味はありません）
- 検証の記録は [docs/research_log.md](docs/research_log.md) にまとめています
- 実際の発注機能は未実装です（ドキュメントの「本番運用までの TODO」参照）

## 📈 日足トレンドフォロー（案A）のペーパートレード

検証（`docs/research_log.md` #4〜#6）で採用した戦略を、仮想資金で毎日運用します。手順は [docs/trend_paper_trading.md](docs/trend_paper_trading.md) を参照してください。

```bash
python main.py paper-trend          # 常駐（毎日 JST 1:10 に判定）
python main.py paper-trend --once   # 1回だけ実行（cron 用）
touch trading_data/HALT             # 緊急停止（全て売って以後は買わない）
```

## 🏗️ プロジェクト構造

```
ひげとりbot/
├── src/
│   ├── core/               # コア機能
│   │   └── candle_analyzer.py
│   ├── exchange/           # 取引所接続
│   │   └── binance_websocket.py
│   ├── strategy/           # 取引戦略
│   │   └── dip_buy.py      # 押し目買い（インジケーター・売買エンジン）
│   ├── backtest/           # バックテスト・ウォークフォワード・CLI
│   ├── trading/            # ペーパートレードボット
│   └── utils/              # ユーティリティ
│       └── market_data.py  # 価格データ取得・読み込み
├── tests/                  # テストコード
├── docs/                   # ドキュメント
├── config/                 # 設定ファイル（dip_buy.json）
├── logs/                   # ログファイル
├── main.py                 # メイン実行ファイル
└── requirements.txt        # 依存関係
```

## 🧪 テストモード

### 単一銘柄テスト
```bash
python main.py test
```
- BTCUSDT の1分足を監視
- ヒゲ検知時にコンソールに表示
- APIキー不要

### 複数銘柄テスト
```bash
python main.py test-multi
```
- 主要アルトコイン5銘柄を同時監視
- 検知時に銘柄名とシグナル詳細を表示

## ⚙️ 設定項目

### .env ファイル設定例

```env
# API設定（本格運用時のみ）
BINANCE_API_KEY=your_api_key_here
BINANCE_SECRET_KEY=your_secret_key_here

# 取引設定
INITIAL_BALANCE=10000
RISK_PER_TRADE=0.01
STOP_LOSS_PERCENT=0.01
TAKE_PROFIT_PERCENT=0.02

# ひげ検知設定
WICK_RATIO_THRESHOLD=2.0
TIMEFRAME=1m
MIN_VOLUME_USDT=100000
```

## 📈 使用例

### 検知シグナル例
```
🚨 ヒゲ検知シグナル発生!
シンボル: BTCUSDT
時刻: 2024-01-15 14:30:00
シグナルタイプ: lower_wick
推奨アクション: buy
信頼度: 75.3%
エントリー価格: 45123.45
ストップロス: 44672.22
利確価格: 46026.32
理由: 下ヒゲ検出 (比率: 2.34)
```

## 🔒 セキュリティ

- APIキーは `.env` ファイルのみに保存
- `.env` ファイルは Git 追跡対象外
- テストモードでは認証情報不要
- ログファイルに機密情報を記録しない

## 🛠️ 開発・カスタマイズ

### ひげ検知閾値の変更
```python
# src/core/candle_analyzer.py
analyzer = CandleAnalyzer(wick_ratio_threshold=3.0)  # より厳しい条件
```

### 監視銘柄の追加
```python
# src/exchange/binance_websocket.py の test_multiple_symbols() 関数
symbols = ["BTCUSDT", "ETHUSDT", "YOUR_SYMBOL"]
```

## 📋 TODO

- [ ] ペーパートレーディング機能
- [ ] バックテスト機能
- [ ] Webダッシュボード
- [ ] 取引実績レポート
- [ ] 複数取引所対応

## 🤝 貢献

バグ報告や機能提案は Issues でお知らせください。

## ⚖️ 免責事項

- 本ソフトウェアは教育目的で作成されています
- 投資判断は自己責任で行ってください
- 作者は一切の損失について責任を負いません
- 十分なテストなしに実資金を使用しないでください

## 📄 ライセンス

MIT License

---

**⚠️ 投資リスクについて**
仮想通貨取引は高いリスクを伴います。投資前に十分な知識を身につけ、失っても問題ない範囲での取引を心がけてください。