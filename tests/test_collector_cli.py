import os
import unittest
from unittest.mock import call, patch

import main


class CollectorCLITests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "APEX_API_KEY": "test-only",
            "APEX_PLAYER_NAME": "test-player",
            "APEX_PLATFORM": "PS4",
            "APEX_POLL_INTERVAL_SECONDS": "10800",
        }, clear=True))
        self.enterContext(patch("main.load_dotenv"))
        self.enterContext(patch("main.initialize_database"))
        self.collect = self.enterContext(patch("main.collect_once", return_value=("Gold 1", 5000)))
        self.report = self.enterContext(patch("main.print_report"))
        self.clock = self.enterContext(patch("main.time.monotonic", return_value=100))
        self.sleep = self.enterContext(patch(
            "main.time.sleep",
            side_effect=AssertionError("単発収集では待機しません"),
        ))

    def test_one_shot_success_collects_once_without_waiting(self):
        with patch("sys.argv", ["main.py"]):
            main.main()

        self.collect.assert_called_once_with("test-only", "test-player", "PS4")
        self.report.assert_called_once_with("test-player", "PS4", "Gold 1", 5000)
        self.sleep.assert_not_called()

    def test_one_shot_collection_failure_exits_without_retrying(self):
        self.collect.side_effect = main.CollectionError("テスト用の取得エラー")
        with patch("sys.argv", ["main.py"]), self.assertRaises(SystemExit) as error:
            main.main()

        self.assertEqual(error.exception.code, "テスト用の取得エラー")
        self.collect.assert_called_once_with("test-only", "test-player", "PS4")
        self.report.assert_not_called()
        self.sleep.assert_not_called()

    def test_watch_retries_at_configured_interval(self):
        self.collect.side_effect = [main.CollectionError("テスト用の取得エラー"), ("Gold 1", 5000)]
        self.clock.side_effect = [100, 104, 200, 202]
        self.sleep.side_effect = [None, KeyboardInterrupt]
        with patch("sys.argv", ["main.py", "--watch"]), patch("builtins.print") as output:
            main.main()

        self.assertEqual(self.collect.call_count, 2)
        self.report.assert_called_once_with("test-player", "PS4", "Gold 1", 5000)
        output.assert_called_once_with("テスト用の取得エラー", flush=True)
        self.assertEqual(self.sleep.call_args_list, [call(10796), call(10798)])


class CollectorStartupTests(unittest.TestCase):
    def test_invalid_interval_exits_before_api_request_or_database_write(self):
        with (
            patch.dict(os.environ, {
                "APEX_API_KEY": "test-only",
                "APEX_PLAYER_NAME": "test-player",
                "APEX_PLATFORM": "PS4",
            }, clear=True),
            patch("main.load_dotenv"),
            patch("main.initialize_database") as initialize,
            patch("main.requests.get", side_effect=AssertionError("外部APIを呼び出しました")) as request,
            patch("main.save_rank") as save,
            patch("main.record_collection_failure") as record_failure,
        ):
            for args in ([], ["--watch"]):
                for value in ("0", "-100", "abc", ""):
                    with (
                        self.subTest(args=args, value=value),
                        patch("sys.argv", ["main.py", *args]),
                        patch.dict(os.environ, {"APEX_POLL_INTERVAL_SECONDS": value}),
                    ):
                        with self.assertRaises(SystemExit) as error:
                            main.main()
                        self.assertEqual(
                            error.exception.code,
                            "APEX_POLL_INTERVAL_SECONDS に秒単位の正の整数を指定してください。",
                        )

            initialize.assert_not_called()
            request.assert_not_called()
            save.assert_not_called()
            record_failure.assert_not_called()
