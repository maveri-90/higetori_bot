# 日足トレンドフォロー（案A）ペーパートレード運用手順

研究ログ #6 で最終確認に合格した2候補を、仮想資金で並行運用します。実際の注文は出しません。APIキーも不要です。

| 名前 | ルール |
|---|---|
| `donchian55_20`（本命） | 終値が直近55日の高値を超えたら買い、直近20日の安値を割ったら売り。ボラ調整（年率50%）、保有上限30% |
| `sma50`（対照） | 終値が50日移動平均より上なら保有。ボラ調整（年率50%）、保有上限30% |

## 動き方
- 毎日 **JST 1:10** に実行（0時台の1時間足が確定するのを待つため）
- 前日までの確定した日足で目標保有比率を決め、当日の始値（JST 0時台の1時間足の始値）で売買したことにする
- 売買の計算はバックテストと同じ関数（`rebalance()`）を使う
- 同じ日に何度実行しても、売買は1日1回だけ
- 停止していた日の分は売買しない（再開時に警告を表示）

## 実行方法

```bash
pip install pandas numpy ccxt

# 常駐させる場合（Ctrl+C で停止。再起動すると続きから）
python main.py paper-trend

# 1回だけ実行する場合（cron などから毎日呼ぶ）
python main.py paper-trend --once
```

初回は180日分の1時間足を取得するため1〜2分かかります。2回目以降は `trading_data/` のキャッシュを使います。

### 毎日自動で実行する（PC で動かす場合）

macOS / Linux（`crontab -e` に追加。PC のタイムゾーンが日本時間の場合）:
```
10 1 * * * cd /path/to/higetori_bot && /usr/bin/python3 main.py paper-trend --once >> logs/paper_trend.log 2>&1
```

Windows: タスクスケジューラで「毎日 1:10」に `python main.py paper-trend --once` を、作業フォルダをリポジトリにして登録。

PC がスリープしていると実行されません。その日の分は、その日のうちに実行すれば当日の始値で処理されます。

## 記録されるファイル（`trading_data/`、Git には含まれない）
| ファイル | 内容 |
|---|---|
| `trend_bitbank_BTCJPY.json` | 各候補の現金・BTC数量・最終処理日（再開用） |
| `trend_bitbank_BTCJPY_daily.csv` | 毎日の目標保有比率・実際の保有比率・評価額 |
| `trend_bitbank_BTCJPY_trades.csv` | 売買の記録 |
| `trend_bitbank_BTCJPY_1h_cache.csv` | 1時間足のキャッシュ |

## 緊急停止
```bash
touch trading_data/HALT     # 次回の実行で全て売り、以後は買わない
rm trading_data/HALT        # 解除（翌日から通常の判定に戻る）
```
次のような「戻らない暴落」の兆候が出たら、ルールに関係なく停止します（研究ログ #5）:
- 公的機関や暗号の専門家が、楕円曲線暗号（secp256k1）の実用的な破綻を確認した
- サトシ時代の古いコイン（公開鍵が露出しているもの）が大量に動いた
- 取引所の長時間停止や出金停止

## 評価の目安
- 期間: 最低1週間（PROJECT_RULES）。日足の戦略なので、判断には1〜3か月を推奨
- 確認すること: 売買がバックテストのルールどおりに起きているか、記録が欠けていないか
- 成績の良し悪しは、数か月では偶然の影響が大きい。「ルールどおりに動くか」を先に確認する

## クラウドの定期タスクで動かす（採用中）

PC の状態に関係なく動かすため、Claude の定期タスクで毎日 **JST 10:17 と 18:17 の2回** 実行しています。
2回目は1回目が失敗したときの予備で、成功していれば「処理済み」で終わります。

- 実行内容: `bash scripts/cloud_paper_run.sh`
- 市場: **2026-12-18 からドル建て**（Bitstamp の BTC/USD、仮想資金 $1,000、記録は `trading_data_usd/`）。指示の価格・金額も $ で出る。
  円建て（bitbank BTC/JPY、`trading_data/`）に戻すときは `MARKET=jpy bash scripts/cloud_paper_run.sh`。検証結果は研究ログ #9
- 緊急停止ファイルは、どちらの市場でも `trading_data/HALT` を見る
  1. 記録用ブランチ `paper-trading-data` を取得（なければ作成）
  2. `python main.py paper-trend --once` を実行
  3. 本日分が処理されたかを確認し、`trading_data/run_log.csv` に結果を記録
  4. 記録をブランチにプッシュ
- 終了コード: 0 = 処理済み / 1 = 本日分が未処理 / 2 = 記録の保存に失敗
- 実行後はスマホに通知が届く。届かない、または「未処理」の日が続く場合は確認する
- 記録の確認: GitHub の `paper-trading-data` ブランチの `trading_data/` を見る
- 緊急停止: `paper-trading-data` ブランチの `trading_data/HALT` にファイルを追加してプッシュする（GitHub の画面からでも可）
