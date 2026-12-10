import os
import traceback
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import lambda_collector
import main


SCHEDULED_EVENT = {
    "schedule_arn": "arn:aws:scheduler:ap-northeast-1:000000000000:schedule/default/test",
    "scheduled_time": "2026-12-03T03:00:00Z",
}
PROFILE = {"APEX_PLAYER_NAME": "Player Test", "APEX_PLATFORM": "PS4"}
RANK_IMAGE = "https://api.apexlegendsstatus.com/assets/ranks/gold1.png"
TEST_SECRET = "fixture-value-from-parameter-store"


class ConditionalCheckFailed(Exception):
    pass


class PortfolioCollectorTests(unittest.TestCase):
    def test_handler_has_no_aws_connection(self):
        with (
            patch.dict(os.environ, PROFILE, clear=True),
            patch.object(lambda_collector, "fetch_rank") as fetch,
            self.assertRaisesRegex(RuntimeError, "公開版ではAWS接続を無効"),
        ):
            lambda_collector.lambda_handler(SCHEDULED_EVENT, None)
        fetch.assert_not_called()


class LambdaCollectorTests(unittest.TestCase):
    def setUp(self):
        self.sdk = Mock()
        self.table = self.sdk.resource.return_value.Table.return_value
        self.table.meta.client.exceptions.ConditionalCheckFailedException = ConditionalCheckFailed
        self.table.get_item.return_value = {}
        self.ssm = self.sdk.client.return_value
        self.ssm.get_parameter.return_value = {"Parameter": {"Value": TEST_SECRET}}
        self.enterContext(patch.object(lambda_collector, "_aws_sdk", return_value=self.sdk))
        self.enterContext(patch.dict(os.environ, PROFILE, clear=True))
        self.fetch = self.enterContext(patch.object(
            lambda_collector, "fetch_rank", return_value=("Gold 1", 4720, RANK_IMAGE),
        ))

    def test_fetches_decrypted_parameter_once_and_saves_history(self):
        started_at = datetime.now(timezone.utc)
        result = lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        self.assertEqual(result["status"], "saved")
        self.sdk.resource.assert_called_once_with("dynamodb", region_name="ap-northeast-1")
        self.sdk.resource.return_value.Table.assert_called_once_with("portfolio-demo-history")
        self.sdk.client.assert_called_once_with("ssm", region_name="ap-northeast-1")
        self.ssm.get_parameter.assert_called_once_with(Name="/portfolio-demo/example/api-key", WithDecryption=True)
        self.fetch.assert_called_once_with(TEST_SECRET, "Player Test", "PS4")
        self.table.put_item.assert_called_once()
        write = self.table.put_item.call_args.kwargs
        history = write["Item"]
        self.assertEqual(history["player_id"], "PS4#Player Test")
        self.assertRegex(history["record_key"], r"^HISTORY#2026-12-03T03:00:00\.000000Z#.+$")
        self.assertEqual(history["rank_label"], "Gold 1")
        self.assertIs(type(history["rp"]), int)
        self.assertEqual(history["rp"], 4720)
        self.assertEqual(history["rank_img"], RANK_IMAGE)
        self.assertGreaterEqual(datetime.fromisoformat(history["recorded_at"]), started_at)
        self.assertEqual(write["ConditionExpression"], "attribute_not_exists(player_id)")
        self.table.get_item.assert_called_once_with(
            Key={"player_id": history["player_id"], "record_key": history["record_key"]},
            ConsistentRead=True,
            ProjectionExpression="player_id",
        )
        self.assertNotIn(TEST_SECRET, repr((history, result)))

    def test_scheduler_retry_skips_parameter_lookup_and_fetch_for_a_saved_event(self):
        lambda_collector.lambda_handler({**SCHEDULED_EVENT, "attempt_number": "1"}, None)
        history = self.table.put_item.call_args.kwargs["Item"]

        def match_existing(*, Key, ConsistentRead, **_):
            self.assertEqual(Key, {field: history[field] for field in ("player_id", "record_key")})
            self.assertTrue(ConsistentRead)
            return {"Item": history}

        self.table.get_item.side_effect = match_existing
        result = lambda_collector.lambda_handler({**SCHEDULED_EVENT, "attempt_number": "2"}, None)

        self.assertEqual(result["status"], "duplicate")
        self.table.put_item.assert_called_once()
        self.ssm.get_parameter.assert_called_once()
        self.fetch.assert_called_once()

    def test_conditional_write_loses_race_without_a_second_write(self):
        self.table.put_item.side_effect = ConditionalCheckFailed
        result = lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        self.assertEqual(result["status"], "duplicate")
        self.table.put_item.assert_called_once()

    def test_eventbridge_ids_disambiguate_same_time_and_unsafe_image_is_omitted(self):
        self.fetch.return_value = ("Rookie 4", 0, f"https://example.invalid/assets/{TEST_SECRET}.png")
        time = SCHEDULED_EVENT["scheduled_time"]
        for event_id in ("event-a", "event-b"):
            result = lambda_collector.lambda_handler({"id": event_id, "time": time}, None)
            self.assertEqual(result["status"], "saved")

        first, second = [call.kwargs["Item"] for call in self.table.put_item.call_args_list]
        self.assertNotEqual(first["record_key"], second["record_key"])
        self.assertEqual(first["rp"], 0)
        self.assertNotIn("rank_img", first)
        self.assertNotIn(TEST_SECRET, repr((first, second)))

    def test_api_timeout_records_failure_separately_and_same_event_can_recover(self):
        self.fetch.side_effect = main.fetch_rank
        with (
            patch("main.requests.get", side_effect=main.requests.Timeout(TEST_SECRET)),
            self.assertRaises(main.CollectionError) as error,
        ):
            lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        failure = self.table.put_item.call_args.kwargs["Item"]
        self.assertTrue(failure["record_key"].startswith("FAILURE#"))
        self.assertEqual(failure["history_key"], self.table.get_item.call_args.kwargs["Key"]["record_key"])
        self.assertEqual(failure["error_type"], "apex_api")
        self.assertIn("attempted_at", failure)
        self.assertNotIn("rp", failure)
        self.assertNotIn(TEST_SECRET, "".join(traceback.format_exception(error.exception)) + repr(failure))

        self.fetch.side_effect = None
        result = lambda_collector.lambda_handler(SCHEDULED_EVENT, None)
        self.assertEqual(result["status"], "saved")
        self.assertEqual(self.table.put_item.call_args.kwargs["Item"]["record_key"], failure["history_key"])

    def test_malformed_apex_response_is_failure_not_history(self):
        self.fetch.side_effect = main.fetch_rank
        response = Mock(status_code=200)
        response.json.return_value = {"global": {"rank": {"rankName": "Gold", "rankScore": -10}}}
        with patch("main.requests.get", return_value=response), self.assertRaises(main.CollectionError):
            lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        self.table.put_item.assert_called_once()
        failure = self.table.put_item.call_args.kwargs["Item"]
        self.assertTrue(failure["record_key"].startswith("FAILURE#"))
        self.assertEqual(failure["error_type"], "apex_api")
        self.assertNotIn("rp", failure)

    def test_parameter_store_failure_is_sanitized_and_skips_apex_api(self):
        self.ssm.get_parameter.side_effect = RuntimeError(TEST_SECRET)
        with self.assertRaises((RuntimeError, main.CollectionError)) as error:
            lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        self.fetch.assert_not_called()
        self.table.put_item.assert_called_once()
        failure = self.table.put_item.call_args.kwargs["Item"]
        self.assertEqual(failure["error_type"], "parameter_store")
        self.assertNotIn(TEST_SECRET, "".join(traceback.format_exception(error.exception)) + repr(failure))

    def test_unexpected_dynamodb_write_error_is_not_treated_as_duplicate(self):
        self.table.put_item.side_effect = RuntimeError(TEST_SECRET)
        with self.assertRaises((RuntimeError, main.CollectionError)) as error:
            lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        self.table.put_item.assert_called_once()
        self.assertNotIn(TEST_SECRET, "".join(traceback.format_exception(error.exception)))

    def test_dynamodb_read_error_stops_before_parameter_lookup_or_apex_api(self):
        self.table.get_item.side_effect = RuntimeError(TEST_SECRET)
        with self.assertRaises((RuntimeError, main.CollectionError)) as error:
            lambda_collector.lambda_handler(SCHEDULED_EVENT, None)

        self.sdk.client.assert_not_called()
        self.fetch.assert_not_called()
        self.table.put_item.assert_not_called()
        self.assertNotIn(TEST_SECRET, "".join(traceback.format_exception(error.exception)))

    def test_invalid_events_are_rejected_before_contacting_services(self):
        for event in (None, {}, {**SCHEDULED_EVENT, "scheduled_time": "2026-12-03T03:00:00"}):
            with self.subTest(event=event), self.assertRaises((ValueError, RuntimeError, main.CollectionError)):
                lambda_collector.lambda_handler(event, None)

        self.sdk.resource.assert_not_called()
        self.sdk.client.assert_not_called()
        self.fetch.assert_not_called()
