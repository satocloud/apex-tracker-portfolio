import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.migrate_sqlite_to_dynamodb import read_snapshot


STAMP = "2026-12-04T00:00:00+09:00"
PLAYER = "Fixture Player"
RANK_IMAGE = "https://api.apexlegendsstatus.com/assets/ranks/gold1.png"


class SQLiteMigrationSourceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "migration snapshot #1.db"
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("""
                CREATE TABLE rank_history (
                    id INTEGER PRIMARY KEY,
                    recorded_at TEXT NOT NULL,
                    player_name TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    rank_label TEXT NOT NULL,
                    rp INTEGER NOT NULL
                )
            """)

    def insert(self, rows):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.executemany("INSERT INTO rank_history VALUES (?, ?, ?, ?, ?, ?)", rows)

    def test_converts_legacy_rows_without_changing_source(self):
        self.insert([(11, STAMP, PLAYER, "ps4", "Gold 1", 4720)])
        before = self.source.read_bytes()

        rows, invalid = read_snapshot(self.source)

        self.assertEqual(invalid, [])
        self.assertEqual(rows, [(11, {
            "player_id": "PS4#Fixture Player",
            "record_key": "HISTORY#2026-12-03T15:00:00.000000Z#sqlite-0000000000000000011",
            "recorded_at": "2026-12-03T15:00:00.000000Z",
            "player_name": PLAYER,
            "platform": "PS4",
            "rank_label": "Gold 1",
            "rp": 4720,
        })])
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])

    def test_jst_boundary_and_utc_seconds_are_preserved(self):
        self.insert([
            (1, "2026-12-03T23:59:59.999999+09:00", PLAYER, "PS4", "Rookie 4", 0),
            (2, STAMP, PLAYER, "PS4", "Rookie 4", 1),
            (3, "2026-12-04T00:00:00Z", PLAYER, "PS4", "Rookie 4", 2),
        ])

        rows, invalid = read_snapshot(self.source)

        self.assertEqual(invalid, [])
        items = dict(rows)
        self.assertEqual(items[1]["recorded_at"], "2026-12-03T14:59:59.999999Z")
        self.assertEqual(items[2]["recorded_at"], "2026-12-03T15:00:00.000000Z")
        self.assertEqual(items[3]["recorded_at"], "2026-12-04T00:00:00.000000Z")
        self.assertEqual(items[1]["rp"], 0)

    def test_same_timestamp_keys_are_deterministic_and_sorted_by_legacy_id(self):
        self.insert([
            (11, STAMP, PLAYER, "PS4", "Gold 1", 4720),
            (2, STAMP, PLAYER, "PS4", "Gold 1", 4600),
        ])

        rows, invalid = read_snapshot(self.source)

        self.assertEqual(invalid, [])
        self.assertEqual(read_snapshot(self.source), (rows, invalid))
        items = dict(rows)
        self.assertEqual(items[2]["recorded_at"], items[11]["recorded_at"])
        self.assertLess(items[2]["record_key"], items[11]["record_key"])

    def test_copies_only_safe_image_for_exact_history_row_and_profile(self):
        self.insert([
            (1, STAMP, PLAYER, "PS4", "Gold 1", 4720),
            (2, STAMP, PLAYER, "PS4", "Gold 1", 4600),
            (3, STAMP, "Other Profile", "PC", "Gold 1", 4500),
            (4, STAMP, "Third Profile", "PC", "Gold 1", 4400),
        ])
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("""
                CREATE TABLE collector_state (
                    player_name TEXT NOT NULL, platform TEXT NOT NULL,
                    attempted_at TEXT NOT NULL, outcome TEXT NOT NULL,
                    record_id INTEGER, rank_img TEXT,
                    PRIMARY KEY (player_name, platform)
                )
            """)
            db.executemany("INSERT INTO collector_state VALUES (?, ?, ?, ?, ?, ?)", [
                (PLAYER, "PS4", STAMP, "error", 2, RANK_IMAGE),
                ("Wrong Profile", "PC", STAMP, "success", 3, RANK_IMAGE),
                ("Third Profile", "PC", STAMP, "success", 4, RANK_IMAGE + "?private=fixture"),
            ])

        rows, invalid = read_snapshot(self.source)

        self.assertEqual(invalid, [])
        items = dict(rows)
        self.assertEqual(items[2]["rank_img"], RANK_IMAGE)
        for row_id in (1, 3, 4):
            self.assertNotIn("rank_img", items[row_id])

    def test_invalid_rows_are_reported_without_leaking_values(self):
        self.insert([
            (-1, STAMP, PLAYER, "PS4", "Gold 1", 4720),
            (1, "invalid-time-fixture", PLAYER, "PS4", "Gold 1", 4720),
            (2, "2026-12-04T00:00:00", PLAYER, "PS4", "Gold 1", 4720),
            (3, STAMP, PLAYER, "PS4", "Gold 1", -1),
            (4, STAMP, PLAYER, "PS4", "Gold 1", "invalid-rp-fixture"),
            (5, STAMP, "", "PS4", "Gold 1", 4720),
            (6, STAMP, PLAYER, "", "Gold 1", 4720),
            (7, STAMP, PLAYER, "PS4", " ", 4720),
            (8, STAMP, PLAYER, "PS4", "Gold 1", 4720),
        ])

        rows, invalid = read_snapshot(self.source)

        self.assertEqual([row_id for row_id, _ in rows], [8])
        self.assertEqual({row_id for row_id, _ in invalid}, {-1, 1, 2, 3, 4, 5, 6, 7})
        messages = " ".join(message for _, message in invalid)
        self.assertNotIn("invalid-time-fixture", messages)
        self.assertNotIn("invalid-rp-fixture", messages)

    def test_refuses_sqlite_sidecars_without_changing_them(self):
        before = self.source.read_bytes()
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = self.source.with_name(self.source.name + suffix)
                sidecar.write_bytes(b"fixture")
                with self.assertRaises(ValueError):
                    read_snapshot(self.source)
                self.assertEqual(sidecar.read_bytes(), b"fixture")
                sidecar.unlink()
        self.assertEqual(self.source.read_bytes(), before)

    def test_refuses_missing_rank_history_table(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("DROP TABLE rank_history")
        with self.assertRaisesRegex(ValueError, "rank_history"):
            read_snapshot(self.source)
