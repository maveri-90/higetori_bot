#!/usr/bin/env python3
"""
ひげとりbot メイン実行ファイル

使用方法:
  python main.py test              # WebSocketテスト
  python main.py test-multi        # 複数銘柄テスト
  python main.py run               # 本格運用（実装予定）

押し目買い戦略（1時間足）:
  python main.py fetch    ...      # 価格データ取得
  python main.py backtest ...      # バックテスト
  python main.py paper    ...      # ペーパートレード
  python main.py study    ...      # イベントスタディ（状況ごとの値動きの分析）
  python main.py short    ...      # 仮説H1: 短期ショートの検証
  python main.py trend    ...      # 案A: 日足トレンドフォロー + ストレステスト
  python main.py paper-trend ...   # 案A のペーパートレード（毎日 JST 1:10 に判定）
  各コマンドの詳細は --help を参照
"""
import asyncio
import sys
import os
from pathlib import Path

# プロジェクトルートをパスに追加
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))


def print_banner():
    """ひげとりbot バナー表示"""
    banner = """
    ╔═══════════════════════════════════════╗
    ║           🤖 ひげとりbot              ║
    ║        Binance Wick Trading Bot       ║
    ╚═══════════════════════════════════════╝
    """
    print(banner)


def print_usage():
    """使用方法を表示"""
    usage = """
    📖 使用方法:

    python main.py test        # 単一銘柄（BTCUSDT）テスト
    python main.py test-multi  # 複数銘柄テスト
    python main.py run         # 本格運用（未実装）

    【押し目買い戦略（1時間足）】
    python main.py fetch --exchange bitbank --symbol BTC/JPY --since 2018-01-01
    python main.py backtest --data data/bitbank_BTCJPY_1h.csv --periods --walk-forward
    python main.py backtest --synthetic          # 動作確認（合成データ）
    python main.py paper --exchange bitbank --symbol BTC/JPY
    python main.py study --data data/bitbank_BTCJPY_1h.csv
    python main.py short --data data/bitbank_BTCJPY_1h.csv
    python main.py trend --data data/bitbank_BTCJPY_1h.csv
    python main.py paper-trend                    # 案A のペーパートレード（常駐）
    python main.py paper-trend --once             # 1回だけ実行（cron 用）

    ⚠️  注意事項:
    - テストモードではAPIキーは不要です
    - 実運用前に必ず十分なテストを行ってください
    - Ctrl+C で停止できます
    """
    print(usage)


async def main():
    """メイン関数"""
    print_banner()

    if len(sys.argv) < 2:
        print_usage()
        return

    command = sys.argv[1].lower()

    try:
        # WebSocket 系の依存は、ひげ検知テストを使うときだけ読み込む
        from src.exchange.binance_websocket import test_single_symbol, test_multiple_symbols

        if command == "test":
            print("🧪 単一銘柄テストモード開始")
            print("監視対象: BTCUSDT (1分足)")
            print("検知条件: ヒゲ/実体比率 >= 2.0")
            print("Ctrl+C で停止\n")

            await test_single_symbol()

        elif command == "test-multi":
            print("🧪 複数銘柄テストモード開始")
            print("検知条件: ヒゲ/実体比率 >= 2.0")
            print("Ctrl+C で停止\n")

            await test_multiple_symbols()

        elif command == "run":
            print("❌ 本格運用モードは未実装です")
            print("まずは test または test-multi でテストを行ってください")

        else:
            print(f"❌ 不明なコマンド: {command}")
            print_usage()

    except KeyboardInterrupt:
        print("\n\n✋ ユーザーによって停止されました")
        print("お疲れ様でした！")

    except Exception as e:
        print(f"\n❌ エラーが発生しました: {e}")
        print("詳細なログについては、ログファイルを確認してください")


def run_dip_command(command: str) -> None:
    """押し目買い戦略のコマンド（同期処理）を実行"""
    from src.backtest.cli import COMMANDS

    print_banner()
    try:
        COMMANDS[command](sys.argv[2:])
    except KeyboardInterrupt:
        print("\n\n✋ ユーザーによって停止されました")
    sys.stdout.flush()


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1].lower() in ("fetch", "backtest", "paper", "study", "short", "trend", "paper-trend"):
        run_dip_command(sys.argv[1].lower())
    else:
        # イベントループでメイン関数を実行
        asyncio.run(main())