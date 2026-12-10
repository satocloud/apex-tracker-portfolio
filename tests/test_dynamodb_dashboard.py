"""DynamoDBの模擬応答で、Webダッシュボードの読取と集計を検証する。"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from dashboard_data import get_dashboard
from dynamodb_dashboard import get_dynamodb_dashboard
from dynamodb_history import FAILURE_PREFIX, HISTORY_PREFIX, make_player_id, make_record_key


NOW = datetime.fromisoformat("2026-12-31T15:05:00Z")
PLAYER = "test-player"
PLATFORM = "PS4"
PLAYER_ID = make_player_id(PLATFORM, PLAYER)


def history(recorded_at, rp, identifier, *, scheduled_at=None, rank="Gold 1", image=None):
    key = make_record_key(datetime.fromisoformat(scheduled_at or recorded_at), identifier)
    item = {
        "player_id": PLAYER_ID,
        "record_key": key,
        "recorded_at": recorded_at,
        "player_name": PLAYER,
        "platform": PLATFORM,
        "rank_label": rank,
        "rp": Decimal(rp),
    }
    if image is not None:
        item["rank_img"] = image
    return item


def failure(success_key, attempted_at):
    return {
        "player_id": PLAYER_ID,
        "record_key": FAILURE_PREFIX + success_key.removeprefix(HISTORY_PREFIX),
        "history_key": success_key,
        "attempted_at": attempted_at,
        "error_type": "apex_api",
    }


class DynamoDBDashboardTests(unittest.TestCase):
    def setUp(self):
        # テーブルに公開するメソッドをQueryだけに限定する。
        self.table = Mock(spec=["query"])

    def snapshot(self, *items, now=NOW, days=1):
        self.table.query.return_value = {"Items": list(items)}
        return get_dynamodb_dashboard(self.table, PLAYER, PLATFORM, now=now, days=days)

    def test_query_paginates_one_profile_even_across_empty_page(self):
        previous = history("2026-12-31T14:59:00Z", 1000, "sqlite-0000000000000000001")
        latest = history("2026-12-31T15:01:00Z", 1010, "schedule-latest")
        first_key = {name: previous[name] for name in ("player_id", "record_key")}
        second_key = dict(first_key, record_key=latest["record_key"])
        self.table.query.side_effect = [
            {"Items": [previous], "LastEvaluatedKey": first_key},
            {"LastEvaluatedKey": second_key},
            {"Items": [latest]},
        ]

        data = get_dynamodb_dashboard(self.table, PLAYER, PLATFORM, now=NOW)

        self.assertEqual([row["rp"] for row in data["history"]], [1010, 1000])
        self.assertEqual(data["daily"]["rp_change"], 10)
        calls = [call.kwargs for call in self.table.query.call_args_list]
        self.assertEqual(len(calls), 3)
        self.assertEqual([call.get("ExclusiveStartKey") for call in calls], [None, first_key, second_key])
        for call in calls:
            self.assertEqual(call["KeyConditionExpression"], "player_id = :player_id")
            self.assertEqual(call["ExpressionAttributeValues"], {":player_id": PLAYER_ID})

    def test_daily_uses_actual_time_across_jst_midnight_and_previous_day_baseline(self):
        latest = history("2026-12-31T15:03:00Z", 1100, "schedule-delayed", scheduled_at="2026-12-30T12:00:00Z")
        previous = history("2026-12-31T14:59:59Z", 1000, "sqlite-0000000000000000009")
        first = history("2026-12-31T15:00:00Z", 1050, "schedule-midnight")
        previous_first = history("2026-12-31T06:00:00Z", 900, "sqlite-0000000000000000008")

        data = self.snapshot(latest, previous_first, first, previous)

        self.assertEqual(data["generated_at"], "2027-01-01T00:05:00+09:00")
        self.assertEqual(
            data["daily"],
            dict(record_count=2, first_rp=1050, last_rp=1100, min_rp=1050, max_rp=1100, rp_change=100),
        )
        self.assertEqual(data["current"]["recorded_at"], "2027-01-01T00:03:00+09:00")
        self.assertEqual([point["rp"] for point in data["points"]], [1050, 1100])
        self.assertEqual([row["rp"] for row in data["history"]], [1100, 1050, 1000, 900])

    def test_chart_1_7_30_day_windows_use_actual_timestamps(self):
        items = [
            history("2026-12-02T14:59:59Z", 1, "before-day30"),
            history("2026-12-02T15:00:00Z", 2, "day30"),
            history("2026-12-25T14:59:59Z", 3, "before-day7"),
            history("2026-12-25T15:00:00Z", 4, "day7", scheduled_at="2026-12-22T15:00:00Z"),
            history("2026-12-31T14:59:59Z", 5, "yesterday"),
            history("2026-12-31T15:00:00Z", 6, "today"),
            history("2027-01-01T15:00:00Z", 7, "tomorrow"),
        ]
        for days, expected in ((1, [6]), (7, [4, 5, 6]), (30, [2, 3, 4, 5, 6])):
            with self.subTest(days=days):
                data = self.snapshot(*reversed(items), days=days)
                self.assertEqual([point["rp"] for point in data["points"]], expected)
                self.assertEqual(data["daily"]["rp_change"], 1)

    def test_tied_actual_times_are_ordered_by_record_key(self):
        time = "2026-12-31T15:00:00.123456Z"
        first = history(time, 10, "sqlite-0000000000000000002")
        second = history(time, 20, "sqlite-0000000000000000011")

        data = self.snapshot(second, first)

        self.assertEqual([point["rp"] for point in data["points"]], [10, 20])
        self.assertEqual(data["daily"]["rp_change"], 10)
        self.assertEqual([row["delta"] for row in data["history"]], [10, None])
        self.assertEqual(data["current"]["recorded_at"], "2027-01-01T00:00:00.123456+09:00")

    def test_history_limits_and_rank_only_changes_consider_full_history(self):
        start = datetime.fromisoformat("2026-12-31T14:00:00Z")
        items = [
            history((start + timedelta(minutes=index)).isoformat(), 100 + min(index, 25), f"schedule-{index}")
            for index in range(51)
        ]
        items.append(history("2026-12-31T14:51:00Z", 125, "schedule-promotion", rank="Platinum 4"))

        data = self.snapshot(*reversed(items))

        self.assertEqual(len(data["history"]), 20)
        self.assertEqual(len(data["change_history"]), 20)
        self.assertEqual([row["delta"] for row in data["history"]], [0] * 20)
        self.assertEqual([row["delta"] for row in data["change_history"]], [0] + [1] * 19)
        self.assertEqual(data["change_history"][0]["rank_label"], "Platinum 4")

    def test_empty_and_single_zero_rp_keep_response_shape(self):
        empty = self.snapshot()
        self.assertEqual(empty["status"]["state"], "empty")
        self.assertIsNone(empty["current"])
        self.assertEqual(empty["daily"]["record_count"], 0)
        self.assertIsNone(empty["daily"]["rp_change"])
        self.assertEqual([empty[key] for key in ("history", "change_history", "points")], [[], [], []])

        data = self.snapshot(history("2026-12-31T15:00:00Z", 0, "schedule-one"))
        self.assertEqual(data["intervals"], {"collector": 10800})
        self.assertEqual(data["status"]["state"], "fresh")
        self.assertIs(type(data["current"]["rp"]), int)
        self.assertEqual(data["current"]["rp"], 0)
        self.assertIsNone(data["current"]["rank_img"])
        self.assertEqual(data["daily"]["first_rp"], 0)
        self.assertIsNone(data["daily"]["rp_change"])
        self.assertIsNone(data["history"][0]["delta"])
        self.assertEqual(data["change_history"], [])

    def test_resolved_failure_is_ignored_even_if_its_attempt_was_later(self):
        latest = history("2026-12-31T15:00:00Z", 100, "schedule-retried")
        recovered = failure(latest["record_key"], "2026-12-31T15:04:50Z")
        unresolved_key = history("2026-12-31T13:00:00Z", 200, "schedule-failed")["record_key"]
        unresolved = failure(unresolved_key, "2026-12-31T15:02:00Z")
        oldest_key = history("2026-12-31T14:00:00Z", 200, "schedule-older")["record_key"]
        older = failure(oldest_key, "2026-12-31T15:01:00Z")

        error = self.snapshot(older, recovered, latest, unresolved)
        self.assertEqual(error["status"]["state"], "error")
        self.assertEqual(error["status"]["attempted_at"], "2027-01-01T00:02:00+09:00")
        self.assertEqual(error["current"]["rp"], 100)
        self.assertEqual(len(error["history"]), 1)

        newer = history("2026-12-31T15:03:00Z", 110, "schedule-newer", scheduled_at="2026-12-30T12:00:00Z")
        data = self.snapshot(older, recovered, latest, unresolved, newer)
        self.assertEqual(data["status"]["state"], "fresh")
        self.assertEqual(data["current"]["rp"], 110)

    def test_failure_without_success_keeps_records_empty(self):
        missing = history("2026-12-31T15:00:00Z", 0, "schedule-failed")
        data = self.snapshot(failure(missing["record_key"], "2026-12-31T15:03:00Z"))

        self.assertEqual(data["status"]["state"], "error")
        self.assertIsNone(data["current"])
        self.assertEqual(data["history"], [])

    def test_three_hour_interval_is_used_for_delayed_status(self):
        recorded = history("2026-12-31T09:05:00Z", 5000, "schedule-boundary")
        self.assertEqual(self.snapshot(recorded)["status"]["state"], "fresh")
        stale = self.snapshot(recorded, now=NOW + timedelta(seconds=1))
        self.assertEqual(stale["status"]["state"], "stale")
        self.assertEqual(stale["status"]["message"], "360分以上、取得の更新がありません")

    def test_complete_payload_matches_local_sqlite_for_equivalent_records(self):
        image = "https://api.apexlegendsstatus.com/assets/ranks/gold1.png"
        previous = history("2026-12-31T14:59:00Z", 1000, "sqlite-0000000000000000001")
        latest = history("2026-12-31T15:01:00Z", 1100, "schedule-saved", image=image)
        remote = self.snapshot(previous, latest, days=7)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.db"
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.executescript("""
                    CREATE TABLE rank_history (id INTEGER PRIMARY KEY, recorded_at TEXT,
                        player_name TEXT, platform TEXT, rank_label TEXT, rp INTEGER);
                    CREATE TABLE collector_state (player_name TEXT, platform TEXT, attempted_at TEXT,
                        outcome TEXT, record_id INTEGER, rank_img TEXT);
                """)
                connection.executemany(
                    "INSERT INTO rank_history VALUES (?, ?, ?, ?, 'Gold 1', ?)",
                    ((1, "2026-12-31T23:59:00+09:00", PLAYER, PLATFORM, 1000),
                     (2, "2027-01-01T00:01:00+09:00", PLAYER, PLATFORM, 1100)),
                )
                connection.execute(
                    "INSERT INTO collector_state VALUES (?, ?, ?, 'success', 2, ?)",
                    (PLAYER, PLATFORM, "2027-01-01T00:01:00+09:00", image),
                )
            with patch.dict("os.environ", {"APEX_POLL_INTERVAL_SECONDS": "10800"}):
                local = get_dashboard(PLAYER, PLATFORM, db_path=path, now=NOW, days=7)

        self.assertEqual(remote, local)
