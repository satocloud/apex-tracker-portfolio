"""実DBや外部APIを使わず、従来のDB形式からダッシュボードを検証する。"""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import database
import main
import web
from dashboard_data import get_dashboard


NOW = datetime.fromisoformat("2026-12-01T10:00:00+09:00")
PLAYER = "O'Brien"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test.db"
        replacement = patch.object(database, "DB_PATH", self.db)
        replacement.start()
        self.addCleanup(replacement.stop)
        clock = patch("database.datetime", wraps=datetime)
        clock.start().now.return_value = NOW
        self.addCleanup(clock.stop)

    def legacy_table(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("""CREATE TABLE rank_history (
                id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, player_name TEXT NOT NULL,
                platform TEXT NOT NULL, rank_label TEXT NOT NULL, rp INTEGER NOT NULL)""")
            conn.commit()

    def insert(self, stamp, rp, player=PLAYER, platform="PS4"):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute(
                "INSERT INTO rank_history VALUES (NULL, ?, ?, ?, 'Platinum 1', ?)",
                (stamp, player, platform, rp),
            )
            conn.commit()

    def snapshot(self):
        return get_dashboard(PLAYER, "PS4", now=NOW, db_path=self.db)

    def test_three_hour_collection_stale_boundary(self):
        from datetime import timedelta

        self.legacy_table()
        self.insert(NOW.isoformat(), 5000)

        cases = (
            (10800, False),
            (21540, False),
            (21600, False),
            (21601, True),
            (25200, True),
        )

        with patch.dict("os.environ", {
            "APEX_POLL_INTERVAL_SECONDS": "10800"
        }):
            for seconds, stale in cases:
                with self.subTest(seconds=seconds):
                    data = get_dashboard(
                        PLAYER,
                        "PS4",
                        now=NOW + timedelta(seconds=seconds),
                        db_path=self.db,
                    )

                    self.assertEqual(
                        data["intervals"], {"collector": 10800}
                    )

                    expected = (
                        "360分以上、取得の更新がありません"
                        if stale else "データ取得正常"
                    )

                    self.assertEqual(
                        data["status"]["message"], expected
                    )
    def test_missing_db_is_empty_and_not_created(self):
        data = self.snapshot()
        self.assertEqual(data["status"]["state"], "empty")
        self.assertIsNone(data["current"])
        self.assertEqual(data["history"], [])
        self.assertFalse(self.db.exists())

    def test_legacy_db_one_record_and_zero_rp(self):
        self.legacy_table()
        self.insert(NOW.isoformat(), 0)
        original = self.db.read_bytes()
        data = self.snapshot()
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(data["current"]["rp"], 0)
        self.assertIsNone(data["current"]["rank_img"])
        self.assertIsNone(data["history"][0]["delta"])
        self.assertEqual(data["daily"]["first_rp"], 0)
        self.assertIsNone(data["daily"]["rp_change"])
        self.assertEqual(data["status"]["state"], "fresh")

    def test_midnight_ties_filters_and_previous_day_delta(self):
        self.legacy_table()
        self.insert("2026-11-30T23:59:59+09:00", 5000)
        self.insert("2026-12-01T00:00:00+09:00", 5100)
        self.insert("2026-12-01T00:00:00+09:00", 5200)
        self.insert(NOW.isoformat(), 4990)
        self.insert(NOW.isoformat(), 7777, platform="PC")
        self.insert(NOW.isoformat(), 8888, player="Another")
        data = self.snapshot()
        self.assertEqual([p["rp"] for p in data["points"]], [5100, 5200, 4990])
        self.assertEqual([p["delta"] for p in data["history"]], [-210, 100, 100, None])
        self.assertEqual(data["daily"], dict(record_count=3, first_rp=5100,
                         last_rp=4990, max_rp=5200, min_rp=4990, rp_change=-10))

    def test_no_today_keeps_previous_rank_and_marks_delayed(self):
        self.legacy_table()
        self.insert("2026-11-30T16:00:00+09:00", 1000)
        data = self.snapshot()
        self.assertEqual(data["current"]["rp"], 1000)
        self.assertEqual(data["daily"]["record_count"], 0)
        self.assertIsNone(data["daily"]["first_rp"])
        self.assertEqual(data["points"], [])
        self.assertEqual(data["status"]["state"], "stale")

    def test_cli_shows_zero_change_with_one_today_and_previous_day(self):
        self.legacy_table()
        self.insert("2026-11-30T23:59:59+09:00", 5000)
        self.insert(NOW.isoformat(), 5000)
        with patch("builtins.print") as output:
            main.print_report(PLAYER, "PS4", "Platinum 1", 5000)
        output.assert_any_call("本日のRP増減：+0 RP")

    def test_history_limit_keeps_previous_record_as_baseline(self):
        self.legacy_table()
        for rp in range(24):
            self.insert(NOW.isoformat(), rp)
        data = self.snapshot()
        self.assertGreater(len(data["history"]), 0)
        self.assertLess(len(data["history"]), 24)
        self.assertEqual(data["history"][-1]["delta"], 1)
        self.assertEqual(len(data["points"]), 24)

    def test_collector_preserves_master_without_division_and_image(self):
        database.initialize_database()
        image = "https://api.apexlegendsstatus.com/assets/ranks/master.png"
        with patch("main.requests.get") as request:
            request.return_value.status_code = 200
            request.return_value.json.return_value = {"global": {"rank": {
                "rankName": "Master", "rankScore": 16000, "rankDiv": 0, "rankImg": image,
            }}}
            main.collect_once("test-only", PLAYER, "PS4")
            self.assertEqual(request.call_count, 1)
            self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "test-only")
        data = self.snapshot()
        self.assertEqual(data["current"]["rank_label"], "Master")
        self.assertEqual(data["current"]["rank_img"], image)
        self.assertEqual(len(data["history"]), 1)

    def test_collector_error_preserves_previous_record_and_http_recovery(self):
        self.legacy_table()
        self.insert(NOW.isoformat(), 5090)
        database.initialize_database()
        with patch("main.requests.get") as request:
            request.return_value.status_code = 429
            with self.assertRaises(main.CollectionError):
                main.collect_once("test-only", PLAYER, "PS4")
            before = self.snapshot()
            self.assertEqual(before["status"]["state"], "error")
            self.assertEqual(before["current"]["rp"], 5090)
            self.assertEqual(len(before["history"]), 1)
            request.return_value.status_code = 200
            request.return_value.json.return_value = {"global": {"rank": {
                "rankName": "Platinum", "rankScore": 5100, "rankDiv": 1,
                "rankImg": "https://unrelated.invalid/icon.png",
            }}}
            main.collect_once("test-only", PLAYER, "PS4")
        after = self.snapshot()
        self.assertEqual(after["current"]["rank_label"], "Platinum 1")
        self.assertIsNone(after["current"]["rank_img"])
        self.assertEqual(after["history"][0]["delta"], 10)
        self.assertNotEqual(after["status"]["state"], "error")

    def test_web_db_error_is_generic_and_retryable(self):
        with patch("web.get_dashboard", side_effect=sqlite3.DatabaseError("private details")):
            result = web.dashboard()
        self.assertEqual(result.status_code, 503)
        self.assertNotIn("private details", json.loads(result.body)["detail"])
        self.assertEqual(result.headers["cache-control"], "no-store")
