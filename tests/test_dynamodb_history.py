import unittest
from datetime import datetime

from dynamodb_history import make_player_id, make_record_key
from lambda_collector import event_record_key


class DynamoDBKeysTests(unittest.TestCase):
    def test_history_key_preserves_utc_order_and_legacy_row_ties(self):
        stamp = datetime.fromisoformat("2026-12-04T00:30:04.1+09:00")
        first = make_record_key(stamp, f"sqlite-{2:019d}")
        second = make_record_key(stamp, f"sqlite-{11:019d}")
        later = make_record_key(datetime.fromisoformat("2026-12-03T15:30:05Z"), "schedule-fake")

        self.assertEqual(first, "HISTORY#2026-12-03T15:30:04.100000Z#sqlite-0000000000000000002")
        self.assertEqual(sorted([later, second, first]), [first, second, later])

    def test_schedule_key_is_stable_across_attempts_and_timezone_formats(self):
        event = {
            "schedule_arn": "test-schedule",
            "scheduled_time": "2026-12-03T15:30:00Z",
            "attempt_number": "1",
        }
        retry = dict(event, scheduled_time="2026-12-04T00:30:00+09:00", attempt_number="2")
        self.assertEqual(event_record_key(event), event_record_key(retry))
        self.assertNotEqual(event_record_key(event), event_record_key(dict(event, schedule_arn="another")))
        self.assertNotEqual(
            event_record_key(event),
            event_record_key(dict(event, scheduled_time="2026-12-03T18:30:00Z")),
        )

    def test_profile_key_separates_platforms_and_preserves_player_name(self):
        self.assertEqual(make_player_id("ps4", "Test#Player"), "PS4#Test#Player")
        self.assertNotEqual(make_player_id("PS4", "Test#Player"), make_player_id("PC", "Test#Player"))

    def test_rejects_timezone_naive_key(self):
        with self.assertRaisesRegex(ValueError, "タイムゾーン"):
            make_record_key(datetime(2026, 12, 3, 15, 30), "sqlite-test")
