import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.backup import backup_database, restore_database


def create_database(path: Path, value: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE entries (value TEXT NOT NULL)")
        connection.execute("INSERT INTO entries VALUES (?)", (value,))


class DatabaseBackupTests(unittest.TestCase):
    def test_backup_copies_a_consistent_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "owl.sqlite3"
            destination = root / "backup.sqlite3"
            create_database(source, "preserved")

            with patch(
                "app.backup.get_settings",
                return_value=SimpleNamespace(database_path=source),
            ):
                created = backup_database(destination)

            with sqlite3.connect(created) as connection:
                row = connection.execute("SELECT value FROM entries").fetchone()
            self.assertEqual(row, ("preserved",))

    def test_restore_requires_confirmation_and_preserves_a_safety_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            live = root / "owl.sqlite3"
            backup = root / "backup.sqlite3"
            create_database(live, "old")
            create_database(backup, "new")

            with patch("app.backup.get_settings", return_value=SimpleNamespace(database_path=live)):
                with self.assertRaises(ValueError):
                    restore_database(backup)
                restored = restore_database(backup, confirm=True)

            with sqlite3.connect(restored) as connection:
                row = connection.execute("SELECT value FROM entries").fetchone()
            self.assertEqual(row, ("new",))
            self.assertEqual(len(list(root.glob("owl.sqlite3.before-restore-*"))), 1)


if __name__ == "__main__":
    unittest.main()
