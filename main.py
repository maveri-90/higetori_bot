#!/usr/bin/env python3
"""
ひげとりbot メイン実行ファイル

使用方法:
  python main.py test              # WebSocketテスト
  python main.py test-multi        # 複数銘柄テスト
  python main.py run               # 本格運用（実装予定）
"""
import asyncio
import sys
import os
from pathlib import Path

# プロジェクトルートをパスに追加
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from src.exchange.binance_websocket import test_single_symbol, test_multiple_symbols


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


if __name__ == "__main__":
    # イベントループでメイン関数を実行
    asyncio.run(main())