import os
import unittest
from unittest.mock import patch

from database import get_collector_interval


class TestCollectorInterval(unittest.TestCase):

    def test_default_interval(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                get_collector_interval(), 300
            )

    def test_three_hour_interval(self):
        with patch.dict(os.environ, {
            "APEX_POLL_INTERVAL_SECONDS": "10800"
        }):
            self.assertEqual(
                get_collector_interval(), 10800
            )

    def test_invalid_interval(self):
        for value in ("0", "-100", "abc"):
            with self.subTest(value=value):
                with patch.dict(os.environ, {
                    "APEX_POLL_INTERVAL_SECONDS": value
                }):
                    with self.assertRaises(ValueError):
                        get_collector_interval()


if __name__ == "__main__":
    unittest.main()