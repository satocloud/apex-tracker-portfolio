import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import database


class DailyStatsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "test.db"
        with patch.object(database, "DB_PATH", path):
            database.initialize_database()
        self.connection = sqlite3.connect(path)
        self.addCleanup(self.connection.close)
        self.connection.row_factory = sqlite3.Row

    def insert(self, recorded_at, rp, player="Player", platform="PS4"):
        self.connection.execute(
            """INSERT INTO rank_history (recorded_at, player_name, platform, rank_label, rp)
               VALUES (?, ?, ?, 'Gold', ?)""",
            (recorded_at, player, platform, rp),
        )

    def stats(self):
        # UTCでは大晦日、日本時間では1月1日の朝6時。
        now = datetime(2026, 12, 31, 21, tzinfo=timezone.utc)
        return database.read_daily_stats(
            self.connection, "Player", "PS4", database.jst_day_bounds(now)
        )

    def test_single_today_uses_last_previous_record_for_same_profile(self):
        self.insert("2026-12-31T20:00:00+09:00", 5100)
        self.insert("2026-12-31T20:00:00+09:00", 5000)
        self.insert("2026-12-31T19:00:00+09:00", 5500)
        self.insert("2026-12-31T23:59:59+09:00", 7000, player="Other")
        self.insert("2026-12-31T23:59:59+09:00", 8000, platform="PC")
        self.insert("2027-01-01T00:00:00+09:00", 4950)
        self.insert("2027-01-02T00:00:00+09:00", 6000)
        self.assertEqual(self.stats(), {
            "record_count": 1, "first_rp": 4950, "last_rp": 4950,
            "max_rp": 4950, "min_rp": 4950, "rp_change": -50,
        })

    def test_zero_rp_at_previous_midnight_counts_as_a_baseline(self):
        self.insert("2026-12-31T00:00:00+09:00", 0)
        self.insert("2027-01-01T05:00:00+09:00", 0)
        self.assertEqual(self.stats()["rp_change"], 0)

    def test_gap_falls_back_to_today_once_two_records_exist(self):
        self.insert("2026-12-30T23:59:59+09:00", 7000)
        self.insert("2027-01-01T05:00:00+09:00", 5200)
        self.assertIsNone(self.stats()["rp_change"])
        self.insert("2027-01-01T03:00:00+09:00", 5100)
        self.assertEqual(self.stats()["rp_change"], 100)

    def test_previous_day_alone_leaves_today_empty(self):
        self.insert("2026-12-31T23:59:59+09:00", 4200)
        self.assertEqual(self.stats(), {
            "record_count": 0, "first_rp": None, "last_rp": None,
            "max_rp": None, "min_rp": None, "rp_change": None,
        })
