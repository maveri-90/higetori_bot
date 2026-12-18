#!/usr/bin/env bash
# クラウドの定期タスクから呼ぶスクリプト。
# 日足トレンドフォローのペーパートレードを1回実行し、記録を専用ブランチ（既定: paper-trading-data）に保存する。
#
#   bash scripts/cloud_paper_run.sh
#
# 同じ日に何度実行しても売買は1回だけ（2回目以降は「処理済み」）。
# 終了コード: 0 = 本日分を処理済み / 1 = 本日分が未処理（データ取得失敗など）/ 2 = 記録の保存に失敗
set -uo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DATA_BRANCH="${DATA_BRANCH:-paper-trading-data}"
# 売買の指示を出す市場。既定はドル建て（Bitstamp の BTC/USD、仮想資金 $1,000）。
# 円建て（bitbank BTC/JPY）に戻すときは MARKET=jpy を付けて実行する。
MARKET="${MARKET:-usd}"
if [ "$MARKET" = "jpy" ]; then
  EXCHANGE="${EXCHANGE:-bitbank}"; SYMBOL="${SYMBOL:-BTC/JPY}"; CASH="${CASH:-100000}"; STATE_SUB="${STATE_SUB:-trading_data}"
else
  EXCHANGE="${EXCHANGE:-bitstamp}"; SYMBOL="${SYMBOL:-BTC/USD}"; CASH="${CASH:-1000}"; STATE_SUB="${STATE_SUB:-trading_data_usd}"
fi
STATE_FILE="trend_${EXCHANGE}_${SYMBOL//\//}.json"
WT="${REPO_DIR}/.paper_state"
TODAY="$(TZ=Asia/Tokyo date +%F)"
NOW="$(TZ=Asia/Tokyo date '+%F %H:%M')"

cd "$REPO_DIR" || exit 1
git config user.name >/dev/null || git config user.name "paper-trading-bot"
git config user.email >/dev/null || git config user.email "paper-trading-bot@users.noreply.github.com"

# --- 記録用ブランチを .paper_state に用意する
rm -rf "$WT"
git worktree prune
if git ls-remote --exit-code --heads origin "$DATA_BRANCH" >/dev/null 2>&1; then
  git fetch -q --depth=30 origin "+refs/heads/${DATA_BRANCH}:refs/remotes/origin/${DATA_BRANCH}" || exit 2
  git worktree add -q -B "$DATA_BRANCH" "$WT" "origin/${DATA_BRANCH}" || exit 2
else
  echo "記録用ブランチ ${DATA_BRANCH} がないため新規作成します"
  git worktree add -q --detach "$WT" || exit 2
  (cd "$WT" && git checkout -q --orphan "$DATA_BRANCH" && git rm -rfq . >/dev/null 2>&1; true)
  printf '*_1h_cache.csv\n*.tmp\n' > "$WT/.gitignore"
  printf '# ペーパートレードの記録\n\nscripts/cloud_paper_run.sh が毎日更新します。手で編集しないでください。\n' > "$WT/README.md"
fi

# --- onchain-watch の「やること」（公開リポジトリの記録用ブランチ）を取得する。失敗しても売買の合図は出す
ONCHAIN="$WT/onchain_action.json.tmp"
rm -f "$ONCHAIN"
if git fetch -q --depth=1 "${ONCHAIN_REPO:-https://github.com/maveri-90/onchain-watch}" watch-state 2>/dev/null; then
  git show FETCH_HEAD:state/action.json > "$ONCHAIN" 2>/dev/null || rm -f "$ONCHAIN"
fi
[ -f "$ONCHAIN" ] || echo "⚠️ onchain-watch の監視の状態を取得できませんでした（売買の合図だけで判定します）"

# --- ペーパートレードを実行（手動売買の指示「やること」も出す）
python3 main.py paper-trend --once --exchange "$EXCHANGE" --symbol "$SYMBOL" --cash "$CASH" \
  --state-dir "$WT/$STATE_SUB" --halt-file "$WT/trading_data/HALT" --onchain-action "$ONCHAIN" 2>&1 | grep -v "^ *[╔║╚]" | sed '/^\s*$/d'

# --- 本日分が処理されたか確認
STATUS="$(python3 - "$WT/$STATE_SUB/$STATE_FILE" "$TODAY" <<'EOF'
import json, sys
try:
    st = json.load(open(sys.argv[1], encoding="utf-8"))
    ok = all(v.get("last_date") == sys.argv[2] for v in st.values() if isinstance(v, dict))
except Exception:
    ok = False
print("ok" if ok else "ng")
EOF
)"
mkdir -p "$WT/trading_data"
[ -f "$WT/trading_data/run_log.csv" ] || echo "time_jst,status" > "$WT/trading_data/run_log.csv"
echo "${NOW},${STATUS}" >> "$WT/trading_data/run_log.csv"

# --- 記録をプッシュ（失敗時は最大4回まで間隔をあけて再試行）
cd "$WT" || exit 2
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "paper: ${NOW} JST (${STATUS})"
  pushed=0
  for i in 1 2 3 4; do
    if git push -q -u origin "$DATA_BRANCH" 2>/dev/null; then pushed=1; break; fi
    sleep $((2 ** i))
  done
  if [ "$pushed" -ne 1 ]; then
    echo "❌ 記録のプッシュに失敗しました"
    exit 2
  fi
fi
cd "$REPO_DIR" && git worktree remove --force "$WT" >/dev/null 2>&1

if [ "$STATUS" = "ok" ]; then
  echo "✅ ${TODAY} 分の処理と記録の保存が完了しました"
  exit 0
fi
echo "❌ ${TODAY} 分が未処理です（上のメッセージを確認してください）"
exit 1
