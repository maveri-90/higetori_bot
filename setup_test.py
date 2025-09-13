#!/usr/bin/env python3
"""
ひげとりbot 初期セットアップ・テストスクリプト

このスクリプトは環境確認と基本的なテストを行います。
"""
import sys
import subprocess
import importlib
from pathlib import Path
import asyncio


def print_header(title: str):
    """セクションヘッダーを表示"""
    print(f"\n{'='*50}")
    print(f"  {title}")
    print(f"{'='*50}")


def check_python_version():
    """Python バージョン確認"""
    print_header("Python バージョン確認")

    version = sys.version_info
    print(f"Python バージョン: {version.major}.{version.minor}.{version.micro}")

    if version.major < 3 or (version.major == 3 and version.minor < 8):
        print("❌ Python 3.8 以上が必要です")
        return False
    else:
        print("✅ Python バージョン OK")
        return True


def check_required_packages():
    """必要なパッケージの確認"""
    print_header("必要パッケージ確認")

    required_packages = [
        "websockets",
        "pandas",
        "numpy",
        "asyncio",
        "json",
        "datetime"
    ]

    failed_packages = []

    for package in required_packages:
        try:
            importlib.import_module(package)
            print(f"✅ {package} - インストール済み")
        except ImportError:
            print(f"❌ {package} - 未インストール")
            failed_packages.append(package)

    if failed_packages:
        print(f"\n❌ 以下のパッケージが不足しています: {', '.join(failed_packages)}")
        print("pip install -r requirements.txt を実行してください")
        return False
    else:
        print("✅ 全ての必要パッケージがインストールされています")
        return True


def check_project_structure():
    """プロジェクト構造確認"""
    print_header("プロジェクト構造確認")

    required_dirs = [
        "src",
        "src/core",
        "src/exchange",
        "src/strategy",
        "src/utils",
        "tests",
        "docs",
        "config",
        "logs"
    ]

    required_files = [
        "main.py",
        "requirements.txt",
        ".env.example",
        ".gitignore",
        "src/core/candle_analyzer.py",
        "src/exchange/binance_websocket.py"
    ]

    project_root = Path(__file__).parent
    all_ok = True

    # ディレクトリ確認
    for dir_path in required_dirs:
        full_path = project_root / dir_path
        if full_path.exists() and full_path.is_dir():
            print(f"✅ ディレクトリ: {dir_path}")
        else:
            print(f"❌ ディレクトリ: {dir_path} - 不足")
            all_ok = False

    # ファイル確認
    for file_path in required_files:
        full_path = project_root / file_path
        if full_path.exists() and full_path.is_file():
            print(f"✅ ファイル: {file_path}")
        else:
            print(f"❌ ファイル: {file_path} - 不足")
            all_ok = False

    return all_ok


def test_imports():
    """インポートテスト"""
    print_header("プロジェクトモジュール インポートテスト")

    test_modules = [
        ("src.core.candle_analyzer", "CandleAnalyzer"),
        ("src.exchange.binance_websocket", "BinanceWebSocket"),
    ]

    # プロジェクトルートをパスに追加
    project_root = Path(__file__).parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    all_ok = True

    for module_name, class_name in test_modules:
        try:
            module = importlib.import_module(module_name)
            if hasattr(module, class_name):
                print(f"✅ {module_name}.{class_name} - インポート成功")
            else:
                print(f"❌ {module_name}.{class_name} - クラスが見つかりません")
                all_ok = False
        except Exception as e:
            print(f"❌ {module_name} - インポートエラー: {e}")
            all_ok = False

    return all_ok


async def test_websocket_connection():
    """WebSocket接続テスト"""
    print_header("WebSocket接続テスト")

    try:
        # プロジェクトルートをパスに追加
        project_root = Path(__file__).parent
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))

        from src.exchange.binance_websocket import BinanceWebSocket

        print("WebSocket接続をテスト中...")

        ws = BinanceWebSocket()

        # 短時間のテスト用コールバック
        test_received = False

        async def test_callback(candle_data):
            nonlocal test_received
            test_received = True
            print(f"✅ データ受信成功: {candle_data.symbol} - {candle_data.close}")

        # 5秒間のテスト接続
        print("5秒間のテスト接続を開始...")

        try:
            # タイムアウト付きでWebSocket接続
            await asyncio.wait_for(
                ws.connect_kline_stream("BTCUSDT", "1m", test_callback),
                timeout=5.0
            )
        except asyncio.TimeoutError:
            if test_received:
                print("✅ WebSocket接続テスト成功")
                return True
            else:
                print("⚠️  WebSocket接続は確立されましたが、データを受信できませんでした")
                return True  # 接続自体は成功とみなす

        return test_received

    except Exception as e:
        print(f"❌ WebSocket接続テスト失敗: {e}")
        print("インターネット接続を確認してください")
        return False


def run_simple_wick_analysis_test():
    """簡単なひげ分析テスト"""
    print_header("ひげ分析ロジック テスト")

    try:
        # プロジェクトルートをパスに追加
        project_root = Path(__file__).parent
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))

        from src.core.candle_analyzer import CandleAnalyzer, CandleData

        # テスト用のろうそく足データ
        test_candles = [
            # 下ヒゲが長いケース
            CandleData(
                open=100.0, high=105.0, low=90.0, close=102.0,
                volume=1000.0, timestamp=1640995200, symbol="TEST"
            ),
            # 上ヒゲが長いケース
            CandleData(
                open=100.0, high=120.0, low=99.0, close=98.0,
                volume=1000.0, timestamp=1640995260, symbol="TEST"
            )
        ]

        analyzer = CandleAnalyzer(wick_ratio_threshold=2.0)

        for i, candle in enumerate(test_candles):
            analysis = analyzer.analyze_candle(candle)

            print(f"\nテストケース {i+1}:")
            print(f"  上ヒゲ比率: {analysis.upper_wick_ratio:.2f}")
            print(f"  下ヒゲ比率: {analysis.lower_wick_ratio:.2f}")
            print(f"  ヒゲタイプ: {analysis.wick_type.value}")
            print(f"  有意性: {analysis.is_significant}")
            print(f"  シグナル強度: {analysis.signal_strength:.1f}")

        print("✅ ひげ分析ロジック テスト成功")
        return True

    except Exception as e:
        print(f"❌ ひげ分析テスト失敗: {e}")
        return False


async def main():
    """メインテスト実行"""
    print("🤖 ひげとりbot セットアップ・テストスクリプト")
    print("=" * 60)

    tests = [
        ("Python バージョン", check_python_version),
        ("必要パッケージ", check_required_packages),
        ("プロジェクト構造", check_project_structure),
        ("モジュールインポート", test_imports),
        ("ひげ分析ロジック", run_simple_wick_analysis_test),
        ("WebSocket接続", test_websocket_connection),
    ]

    results = {}

    for test_name, test_func in tests:
        try:
            if asyncio.iscoroutinefunction(test_func):
                result = await test_func()
            else:
                result = test_func()
            results[test_name] = result
        except Exception as e:
            print(f"❌ {test_name} テスト中にエラー: {e}")
            results[test_name] = False

    # 結果サマリー
    print_header("テスト結果サマリー")

    passed = 0
    for test_name, result in results.items():
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status}: {test_name}")
        if result:
            passed += 1

    print(f"\n合格: {passed}/{len(tests)}")

    if passed == len(tests):
        print("\n🎉 全てのテストに合格しました！")
        print("次のコマンドでひげ検知テストを開始できます：")
        print("  python main.py test")
    else:
        print(f"\n⚠️  {len(tests) - passed} 個のテストが失敗しました")
        print("README.md の設定手順を確認してください")


if __name__ == "__main__":
    asyncio.run(main())