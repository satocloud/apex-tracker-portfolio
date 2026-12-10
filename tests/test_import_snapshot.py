import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.import_snapshot import import_snapshot


class ImportSnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "source.db"
        self.destination = Path(folder.name) / "volume" / "apex_stats.db"
        self.destination.parent.mkdir()
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript("""
                CREATE TABLE rank_history (
                    id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, player_name TEXT NOT NULL,
                    platform TEXT NOT NULL, rank_label TEXT NOT NULL, rp INTEGER NOT NULL);
                INSERT INTO rank_history VALUES
                    (8, '2026-12-01T12:00:00+09:00', 'Test', 'PS4', 'Gold 3', 4200);
                CREATE TABLE additional_data (value TEXT);
                INSERT INTO additional_data VALUES ('keep');
            """)

    def test_import_preserves_original_and_other_tables(self):
        original = self.source.read_bytes()
        self.assertEqual(import_snapshot(self.source, self.destination), 1)
        self.assertEqual(self.source.read_bytes(), original)
        with closing(sqlite3.connect(self.destination)) as db:
            self.assertEqual(db.execute("SELECT id, rp FROM rank_history").fetchall(), [(8, 4200)])
            self.assertEqual(db.execute("SELECT * FROM additional_data").fetchall(), [("keep",)])

    def test_repeat_import_keeps_existing_db(self):
        import_snapshot(self.source, self.destination)
        before = self.destination.read_bytes()
        with self.assertRaises(FileExistsError):
            import_snapshot(self.source, self.destination)
        self.assertEqual(self.destination.read_bytes(), before)

    def test_refuses_existing_destination_sidecar(self):
        sidecar = Path(str(self.destination) + "-wal")
        sidecar.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            import_snapshot(self.source, self.destination)
        self.assertFalse(self.destination.exists())
        self.assertEqual(sidecar.read_bytes(), b"keep")

    def test_rejects_wrong_schema_without_leaving_a_db(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("ALTER TABLE rank_history RENAME TO different")
        with self.assertRaisesRegex(ValueError, "rank_history"):
            import_snapshot(self.source, self.destination)
        self.assertEqual(list(self.destination.parent.iterdir()), [])
