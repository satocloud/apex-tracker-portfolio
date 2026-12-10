"""一時SQLiteで、RP推移グラフの期間とAPIの互換性を検証する。"""

import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import database
import web
from dashboard_data import get_dashboard


# UTCでは大晦日だが、日本では元日になっている時刻。
NOW = datetime.fromisoformat("2026-12-31T15:05:00+00:00")
PLAYER = "test-player"
PLATFORM = "PS4"


class ChartRangesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "chart.db"
        with patch.object(database, "DB_PATH", self.db_path):
            database.initialize_database()

    def insert(self, records, *, player=PLAYER, platform=PLATFORM):
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.executemany(
                """INSERT INTO rank_history (recorded_at, player_name, platform, rank_label, rp)
                   VALUES (?, ?, ?, 'Gold 1', ?)""",
                ((stamp, player, platform, rp) for stamp, rp in records),
            )

    def snapshot(self, *, now=NOW, **params):
        return get_dashboard(PLAYER, PLATFORM, now=now, db_path=self.db_path, **params)

    def test_calendar_ranges_and_existing_values_across_new_year(self):
        day30 = ("2026-12-03T00:00:00+09:00", 900)
        before_day7 = ("2026-12-25T23:59:59+09:00", 950)
        day7 = ("2026-12-26T00:00:00+09:00", 1000)
        yesterday = ("2026-12-31T23:59:59+09:00", 1000)
        midnight = ("2027-01-01T00:00:00+09:00", 1000)
        same_time = (midnight[0], 1001)
        last = ("2027-01-01T00:03:00+09:00", 1001)
        self.insert([
            last, midnight, yesterday, before_day7, day30, day7, same_time,
            ("2026-12-02T23:59:59+09:00", 800),
            ("2027-01-02T00:00:00+09:00", 1030),
        ])
        self.insert([midnight], player="other-player")
        self.insert([midnight], platform="PC")

        default = self.snapshot()
        self.assertEqual(default["daily"]["record_count"], 3)
        self.assertEqual(default["daily"]["rp_change"], 1)
        self.assertEqual(default["points"], self.snapshot(days=1)["points"])

        today = [midnight, same_time, last]
        week = [day7, yesterday, *today]
        for days, expected in ((1, today), (7, week), (30, [day30, before_day7, *week])):
            with self.subTest(days=days):
                result = self.snapshot(days=days)
                self.assertEqual(result["points"], [
                    {"recorded_at": stamp, "rp": rp} for stamp, rp in expected
                ])
                for key in ("daily", "history", "change_history"):
                    self.assertEqual(result[key], default[key])

    def test_calendar_ranges_across_february_month_end(self):
        now = datetime.fromisoformat("2027-03-01T06:00:00+09:00")
        self.insert([
            ("2027-01-30T23:59:59+09:00", 100),
            ("2027-01-31T00:00:00+09:00", 200),
            ("2027-02-22T23:59:59+09:00", 300),
            ("2027-02-23T00:00:00+09:00", 400),
            ("2027-03-01T00:00:00+09:00", 500),
        ])
        for days, expected in ((1, [500]), (7, [400, 500]), (30, [200, 300, 400, 500])):
            with self.subTest(days=days):
                points = self.snapshot(now=now, days=days)["points"]
                self.assertEqual([point["rp"] for point in points], expected)

    def test_empty_and_one_record_with_zero_rp(self):
        for days in (1, 7, 30):
            self.assertEqual(self.snapshot(days=days)["points"], [])

        stamp = "2026-12-31T00:01:00+09:00"
        self.insert([(stamp, 0)])
        self.assertEqual(self.snapshot(days=1)["points"], [])
        for days in (7, 30):
            self.assertEqual(self.snapshot(days=days)["points"], [{"recorded_at": stamp, "rp": 0}])

    def test_thirty_days_preserves_every_five_minute_record(self):
        start = datetime.fromisoformat("2026-12-03T00:00:00+09:00")
        records = [
            ((start + timedelta(minutes=5 * index)).isoformat(timespec="seconds"), 5000)
            for index in range(30 * 24 * 12)
        ]
        self.insert(records)
        now = datetime.fromisoformat("2027-01-01T23:59:59+09:00")
        points = self.snapshot(now=now, days=30)["points"]
        self.assertEqual([(point["recorded_at"], point["rp"]) for point in points], records)

    async def request_dashboard(self, query):
        # ASGIを直接呼び出すので、HTTPのパラメーター検証にソケットや追加ライブラリは不要。
        messages = []

        async def send(message):
            messages.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        await web.app({
            "type": "http", "method": "GET", "path": "/api/dashboard",
            "query_string": query, "headers": [],
        }, receive, send)
        return messages[0]["status"], json.loads(messages[-1]["body"])

    def test_api_uses_requested_days_and_defaults_to_today(self):
        older = "2026-12-07T00:00:00+09:00"
        previous = "2026-12-31T08:00:00+09:00"
        today = "2027-01-01T00:03:00+09:00"
        self.insert([(older, 900), (previous, 1000), (today, 1100)])
        with (
            patch.object(database, "DB_PATH", self.db_path),
            patch("dashboard_data.datetime", wraps=datetime) as clock,
            patch.dict("os.environ", {"APEX_PLAYER_NAME": PLAYER, "APEX_PLATFORM": PLATFORM}),
        ):
            clock.now.return_value = NOW
            for query, expected in (
                (b"", [today]), (b"days=1", [today]),
                (b"days=7", [previous, today]), (b"days=30", [older, previous, today]),
            ):
                with self.subTest(query=query):
                    status, payload = asyncio.run(self.request_dashboard(query))
                    self.assertEqual(status, 200)
                    self.assertEqual([point["recorded_at"] for point in payload["points"]], expected)

    def test_api_rejects_unsupported_ranges_without_reading_database(self):
        with patch("web.get_dashboard") as read_dashboard:
            for query in (b"days=0", b"days=2", b"days=31", b"days=invalid"):
                with self.subTest(query=query):
                    status, _ = asyncio.run(self.request_dashboard(query))
                    self.assertEqual(status, 422)
            read_dashboard.assert_not_called()
