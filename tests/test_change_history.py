import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import database
from dashboard_data import get_dashboard


class ChangeHistoryTests(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "test.db"

        with patch.object(database, "DB_PATH", self.db_path):
            database.initialize_database()

        records = [
            ("00:00", "Bronze 1", 1000),
            ("01:00", "Bronze 1", 1100),
            ("02:00", "Silver 4", 1100),
            ("03:00", "Silver 4", 1050),
        ]

        for minute in range(25):
            records.append(
                (f"04:{minute:02d}", "Silver 4", 1050)
            )

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.executemany(
                """
                INSERT INTO rank_history
                    (recorded_at, player_name, platform,
                     rank_label, rp)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        f"2026-12-03T{time}:00+09:00",
                        "test-player",
                        "PS4",
                        rank,
                        rp,
                    )
                    for time, rank, rp in records
                ],
            )
            conn.commit()

    def test_change_history(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            history = database.read_change_history(
                conn, "test-player", "PS4"
            )

        self.assertEqual(len(history), 3)
        self.assertEqual(
            [row["delta"] for row in history],
            [-50, 0, 100],
        )

    def test_history_limit(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            history = database.read_change_history(
                conn, "test-player", "PS4", limit=2
            )

        self.assertEqual(len(history), 2)
        self.assertEqual(
            [row["delta"] for row in history],
            [-50, 0],
        )

    def test_dashboard_change_history(self):
        result = get_dashboard(
            "test-player",
            "PS4",
            now=datetime.fromisoformat(
                "2026-12-03T04:25:00+09:00"
            ),
            db_path=self.db_path,
        )

        self.assertEqual(len(result["history"]), 20)
        self.assertEqual(len(result["change_history"]), 3)
        self.assertEqual(result["current"]["rp"], 1050)
        self.assertEqual(result["daily"]["record_count"], 29)