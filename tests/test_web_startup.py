import os
import traceback
import unittest
from unittest.mock import patch

import web


class WebStartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.connect = self.enterContext(patch(
            "sqlite3.connect", side_effect=AssertionError("起動時のDB接続は不要です"),
        ))

    async def test_accepts_default_and_three_hour_interval(self):
        for env in ({}, {"APEX_POLL_INTERVAL_SECONDS": "10800"}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                async with web.app.router.lifespan_context(web.app):
                    self.connect.assert_not_called()

    async def test_rejects_invalid_interval_at_startup(self):
        for value in ("0", "-100", "abc", ""):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"APEX_POLL_INTERVAL_SECONDS": value}, clear=True),
            ):
                with self.assertRaisesRegex(ValueError, "APEX_POLL_INTERVAL_SECONDS") as error:
                    async with web.app.router.lifespan_context(web.app):
                        self.fail("不正な取得間隔で起動しました")
                if value == "abc":
                    logged_error = "".join(traceback.format_exception(error.exception))
                    self.assertNotIn(value, logged_error)
        self.connect.assert_not_called()
