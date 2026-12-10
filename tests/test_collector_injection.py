import unittest
from unittest.mock import Mock, patch

import main


class CollectorInjectionTests(unittest.TestCase):

    def test_custom_save(self):
        save = Mock()
        failure = Mock()

        with patch(
            "main.fetch_rank",
            return_value=("Platinum 1", 11603, None),
        ):
            result = main.collect_once(
                "test-key",
                "test-player",
                "PS4",
                save=save,
                record_failure=failure,
            )

        self.assertEqual(result, ("Platinum 1", 11603))

        save.assert_called_once_with(
            "test-player", "PS4",
            "Platinum 1", 11603, None,
        )

        failure.assert_not_called()

    def test_custom_failure(self):
        save = Mock()
        failure = Mock()

        with patch(
            "main.fetch_rank",
            side_effect=main.CollectionError("API error"),
        ):
            with self.assertRaises(main.CollectionError):
                main.collect_once(
                    "test-key",
                    "test-player",
                    "PS4",
                    save=save,
                    record_failure=failure,
                )

        save.assert_not_called()
        failure.assert_called_once_with("test-player", "PS4")