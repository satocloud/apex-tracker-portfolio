"""Lambda Function URL の入出力をAWSに接続せずに検証する。"""

import json
import os
import unittest
from unittest.mock import Mock, patch

import lambda_web


PLAYER = "Web Fixture"
PLATFORM = "PS4"
ENV = {"APEX_PLAYER_NAME": PLAYER, "APEX_PLATFORM": PLATFORM}


def function_url_event(method="GET", path="/api/dashboard", **parameters):
    return {
        "version": "2.0",
        "rawPath": path,
        "requestContext": {"http": {"method": method, "path": path}},
        **parameters,
    }


class PortfolioWebTests(unittest.TestCase):
    def test_handler_returns_503_without_a_test_table(self):
        with patch.dict(os.environ, ENV, clear=True):
            response = lambda_web.lambda_handler(function_url_event(), None)
        self.assertEqual(response["statusCode"], 503)


class LambdaWebTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        self.get_table = self.enterContext(patch.object(lambda_web, "_history_table"))
        self.dashboard = self.enterContext(patch.object(lambda_web, "get_dynamodb_dashboard"))
        self.snapshot = {
            "player_name": PLAYER,
            "platform": PLATFORM,
            "current": {"rp": 0},
            "history": [],
            "points": [],
            "intervals": {"collector": 10800},
        }
        self.dashboard.return_value = self.snapshot

    def test_function_url_response_serves_dashboard_with_default_settings(self):
        response = lambda_web.lambda_handler(function_url_event(rawQueryString=""), None)

        self.assertEqual(response["statusCode"], 200)
        self.assertFalse(response["isBase64Encoded"])
        headers = {key.lower(): value for key, value in response["headers"].items()}
        self.assertTrue(headers["content-type"].startswith("application/json"))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertIsInstance(response["body"], str)
        self.assertEqual(json.loads(response["body"]), self.snapshot)
        self.get_table.assert_called_once_with()
        self.dashboard.assert_called_once_with(
            self.get_table.return_value, PLAYER, PLATFORM, days=1, collector_interval=10800,
        )

    def test_supported_chart_periods_and_configured_collection_interval(self):
        cases = [
            ({"rawQueryString": "days=1"}, 1),
            ({"rawQueryString": "days=7"}, 7),
            ({"rawQueryString": "days=30"}, 30),
            ({"queryStringParameters": {"days": "7"}}, 7),
            ({"rawQueryString": "?days=1&days=%33%30"}, 30),
        ]
        with patch.dict(os.environ, {"APEX_POLL_INTERVAL_SECONDS": "300"}):
            for parameters, days in cases:
                with self.subTest(parameters=parameters):
                    response = lambda_web.lambda_handler(function_url_event(**parameters), None)
                    self.assertEqual(response["statusCode"], 200)
                    self.dashboard.assert_called_with(
                        self.get_table.return_value, PLAYER, PLATFORM, days=days, collector_interval=300,
                    )

    def test_invalid_days_are_rejected_before_opening_dynamodb(self):
        for raw_query in ("days=", "days=0", "days=31", "days=7.0", "days=fixture-secret"):
            with self.subTest(raw_query=raw_query):
                response = lambda_web.lambda_handler(function_url_event(rawQueryString=raw_query), None)
                self.assertEqual(response["statusCode"], 422)
                self.assertNotIn("fixture-secret", response["body"])
        self.get_table.assert_not_called()
        self.dashboard.assert_not_called()

    def test_invalid_event_path_and_method_are_rejected_before_aws(self):
        cases = [
            (None, 400),
            ({"version": "1.0"}, 400),
            (function_url_event(path="/static/dashboard.js"), 404),
            (function_url_event(method="POST"), 405),
        ]
        for event, status in cases:
            with self.subTest(status=status):
                response = lambda_web.lambda_handler(event, None)
                self.assertEqual(response["statusCode"], status)
        self.get_table.assert_not_called()
        self.dashboard.assert_not_called()

    def test_invalid_profile_or_interval_is_rejected_before_aws(self):
        configurations = [
            {"APEX_PLATFORM": PLATFORM},
            {"APEX_PLAYER_NAME": PLAYER},
            {**ENV, "APEX_POLL_INTERVAL_SECONDS": "0"},
            {**ENV, "APEX_POLL_INTERVAL_SECONDS": "fixture-secret"},
        ]
        for configuration in configurations:
            with self.subTest(configuration=configuration), patch.dict(os.environ, configuration, clear=True):
                response = lambda_web.lambda_handler(function_url_event(), None)
                self.assertEqual(response["statusCode"], 503)
                self.assertNotIn("fixture-secret", response["body"])
        self.get_table.assert_not_called()
        self.dashboard.assert_not_called()

    def test_aws_and_aggregation_errors_have_safe_retryable_responses(self):
        for operation in (self.get_table, self.dashboard):
            with self.subTest(operation=operation):
                operation.side_effect = RuntimeError("fixture-secret from AWS")
                response = lambda_web.lambda_handler(function_url_event(), None)
                self.assertEqual(response["statusCode"], 503)
                headers = {key.lower(): value for key, value in response["headers"].items()}
                self.assertEqual(headers["cache-control"], "no-store")
                self.assertIn("detail", json.loads(response["body"]))
                self.assertNotIn("fixture-secret", response["body"])
                operation.side_effect = None


class LambdaWebIntegrationTests(unittest.TestCase):
    def test_query_failure_after_first_page_returns_no_partial_dashboard(self):
        table = Mock(spec=["query"])
        table.query.side_effect = [
            {"Items": [], "LastEvaluatedKey": {"player_id": "PS4#Web Fixture", "record_key": "fixture"}},
            RuntimeError("fixture-secret from a later page"),
        ]
        with patch.dict(os.environ, ENV, clear=True), patch.object(lambda_web, "_history_table", return_value=table):
            response = lambda_web.lambda_handler(function_url_event(), None)

        self.assertEqual(table.query.call_count, 2)
        self.assertEqual(response["statusCode"], 503)
        self.assertEqual(set(json.loads(response["body"])), {"detail"})
        self.assertNotIn("fixture-secret", response["body"])
