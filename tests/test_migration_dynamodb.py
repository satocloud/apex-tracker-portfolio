import io
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from unittest.mock import Mock, patch

from scripts import migrate_sqlite_to_dynamodb as migration


def row(row_id, rp=42):
    return row_id, {
        "player_id": "PS4#Fixture",
        "record_key": f"HISTORY#2026-12-03T15:30:00.000000Z#sqlite-{row_id:019d}",
        "recorded_at": "2026-12-03T15:30:00.000000Z",
        "player_name": "Fixture",
        "platform": "PS4",
        "rank_label": "Gold 2",
        "rp": rp,
    }


class AWSFailure(Exception):
    def __init__(self, code):
        super().__init__("sensitive detail from mocked SDK")
        self.response = {"Error": {"Code": code}}


class DynamoDBMigrationTests(unittest.TestCase):
    def setUp(self):
        self.table = Mock()
        self.table.get_item.return_value = {}
        self.now = 0
        self.messages = []
        self.destination = migration.Destination(
            self.table, clock=lambda: self.now, sleep=self.advance, jitter=lambda: 0
        )

    def advance(self, seconds):
        self.now += seconds

    def process(self, rows, **kwargs):
        return migration.process_rows(rows, self.destination, report=self.messages.append, **kwargs)

    def test_write_keeps_existing_lambda_record_and_rerun_skips(self):
        first = row(8)
        lambda_item = dict(first[1], record_key="HISTORY#2026-12-03T15:30:00.000000Z#schedule-fake")
        items = {(lambda_item["player_id"], lambda_item["record_key"]): lambda_item}

        def get_item(*, Key, ConsistentRead):
            self.assertTrue(ConsistentRead)
            found = items.get((Key["player_id"], Key["record_key"]))
            return {"Item": found} if found is not None else {}

        def put_item(*, Item, ConditionExpression):
            self.assertEqual(ConditionExpression, "attribute_not_exists(player_id)")
            key = (Item["player_id"], Item["record_key"])
            self.assertNotIn(key, items)
            items[key] = dict(Item, rp=Decimal(Item["rp"]))

        self.table.get_item.side_effect = get_item
        self.table.put_item.side_effect = put_item

        self.assertEqual(self.process([first]).succeeded, 1)
        self.assertEqual(self.process([first]).skipped, 1)
        self.table.put_item.assert_called_once()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[(lambda_item["player_id"], lambda_item["record_key"])], lambda_item)

    def test_same_key_with_different_content_is_reported_as_conflict_without_write(self):
        self.table.get_item.return_value = {"Item": row(8, rp=100)[1]}
        summary = self.process([row(8)])

        self.assertEqual((summary.failed, summary.conflicts, summary.skipped), (1, 1, 0))
        self.table.put_item.assert_not_called()
        self.assertIn("行ID 8", self.messages[0])

    def test_condition_failure_is_checked_for_both_identical_data_and_conflict(self):
        for existing_rp, skipped, conflicts in ((42, 1, 0), (100, 0, 1)):
            with self.subTest(existing_rp=existing_rp):
                self.table.get_item.side_effect = [{}, {"Item": row(8, rp=existing_rp)[1]}]
                self.table.put_item.side_effect = AWSFailure("ConditionalCheckFailedException")
                summary = self.process([row(8)])
                self.assertEqual((summary.skipped, summary.conflicts, summary.failed), (skipped, conflicts, conflicts))
        self.assertEqual(self.table.put_item.call_count, 2)
        self.assertEqual(self.table.get_item.call_count, 4)

    def test_condition_failure_with_missing_item_on_reread_is_a_failure(self):
        self.table.put_item.side_effect = AWSFailure("ConditionalCheckFailedException")
        summary = self.process([row(8)])
        self.assertEqual((summary.failed, summary.skipped), (1, 0))
        self.table.put_item.assert_called_once()
        self.assertEqual(self.table.get_item.call_count, 2)

    def test_throttled_write_is_retried_and_all_attempts_are_paced(self):
        attempted_at = []

        def put_item(**_kwargs):
            attempted_at.append(self.now)
            if len(attempted_at) < 3:
                raise AWSFailure("ProvisionedThroughputExceededException")

        self.table.put_item.side_effect = put_item
        self.assertEqual(self.process([row(8), row(9)]).succeeded, 2)
        self.assertEqual(len(attempted_at), 4)
        self.assertAlmostEqual(attempted_at[1] - attempted_at[0], migration.WRITE_INTERVAL)
        self.assertGreaterEqual(attempted_at[2] - attempted_at[1], 2)
        self.assertAlmostEqual(attempted_at[3] - attempted_at[2], migration.WRITE_INTERVAL)

    def test_throttle_retries_are_bounded_and_write_errors_are_redacted(self):
        self.table.put_item.side_effect = AWSFailure("ThrottlingException")
        self.assertEqual(self.process([row(8)]).failed, 1)
        self.assertEqual(self.table.put_item.call_count, migration.MAX_ATTEMPTS)
        self.assertIn("再試行", self.messages[-1])

        self.table.put_item.reset_mock(side_effect=True)
        self.table.put_item.side_effect = AWSFailure("OtherFailure")
        self.assertEqual(self.process([row(8)]).failed, 1)
        self.table.put_item.assert_called_once()
        self.assertNotIn("sensitive detail", " ".join(self.messages))

    def test_permission_failure_stops_before_other_rows(self):
        self.table.get_item.side_effect = AWSFailure("AccessDeniedException")
        summary = self.process([row(8), row(9)])
        self.assertEqual(summary.failed, 1)
        self.table.get_item.assert_called_once()
        self.table.put_item.assert_not_called()

    def test_verify_uses_expected_keys_and_reports_missing_and_mismatched_rows(self):
        self.table.get_item.side_effect = [
            {"Item": dict(row(8)[1], rp=Decimal(42))}, {}, {"Item": row(10, rp=43)[1]},
        ]
        summary = self.process([row(8), row(9), row(10)], verify=True)

        self.assertEqual((summary.succeeded, summary.failed, summary.missing, summary.conflicts), (1, 2, 1, 1))
        self.assertTrue(all(call.kwargs["ConsistentRead"] for call in self.table.get_item.call_args_list))
        self.assertEqual(
            [call.kwargs["Key"]["record_key"] for call in self.table.get_item.call_args_list],
            [row(row_id)[1]["record_key"] for row_id in (8, 9, 10)],
        )
        self.table.put_item.assert_not_called()

    def test_verify_retries_throttled_read_without_writing(self):
        self.table.get_item.side_effect = [AWSFailure("ThrottlingException"), {"Item": row(8)[1]}]
        self.assertEqual(self.process([row(8)], verify=True).succeeded, 1)
        self.assertEqual(self.table.get_item.call_count, 2)
        self.table.put_item.assert_not_called()

    def test_dry_run_default_and_explicit_report_row_count(self):
        for options in ([], ["--dry-run"]):
            with (
                self.subTest(options=options),
                patch.object(migration, "read_snapshot", return_value=([row(8)], [])),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(migration.main(["backup.db", *options]), 0)
                self.assertIn("対象 1 件 / 成功 0 件 / スキップ 0 件 / 失敗 0 件", output.getvalue())

    def test_invalid_dry_run_reports_bad_source_rows(self):
        with (
            patch.object(migration, "read_snapshot", return_value=([row(8)], [(9, "不正な値")])),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(migration.main(["fixture.db"]), 1)
            self.assertIn("失敗 1 件 / 未処理 1 件", output.getvalue())

    def test_portfolio_cli_rejects_cloud_modes_before_reading_source(self):
        from contextlib import redirect_stderr

        for mode in ("--apply", "--verify"):
            with self.subTest(mode=mode), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                migration.main(["fixture.db", mode])
            self.assertEqual(error.exception.code, 2)
