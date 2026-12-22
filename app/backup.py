import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from app.config import get_settings


def _readonly_connection(path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(path.resolve()), safe='/')}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _check_integrity(connection: sqlite3.Connection) -> None:
    result = connection.execute("PRAGMA integrity_check").fetchone()
    if result is None or result[0] != "ok":
        raise sqlite3.DatabaseError("SQLite integrity check failed.")


def backup_database(destination: Path | None = None) -> Path:
    source = get_settings().database_path.expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Database does not exist: {source}")

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    destination = destination or source.with_name(f"{source.name}.{timestamp}.backup")
    destination = destination.expanduser()
    if destination.resolve() == source.resolve():
        raise ValueError("Backup destination must differ from the live database.")
    if destination.exists():
        raise FileExistsError(f"Backup destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        with closing(_readonly_connection(source)) as source_connection, closing(
            sqlite3.connect(temporary_path)
        ) as backup_connection:
            source_connection.backup(backup_connection)
            _check_integrity(backup_connection)
        os.chmod(temporary_path, 0o600)
        os.link(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)
    return destination


def restore_database(source: Path, *, confirm: bool = False) -> Path:
    if not confirm:
        raise ValueError(
            "Restoring replaces the live database; pass --confirm after stopping OWL BOT."
        )
    source = source.expanduser()
    target = get_settings().database_path.expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Backup does not exist: {source}")
    if source.resolve() == target.resolve():
        raise ValueError("Backup source must differ from the live database.")

    with closing(_readonly_connection(source)) as backup_connection:
        _check_integrity(backup_connection)

    safety_copy = (
        backup_database(
            target.with_name(
                f"{target.name}.before-restore-"
                f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"
            )
        )
        if target.exists()
        else None
    )
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".restore",
        dir=target.parent,
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        with closing(_readonly_connection(source)) as source_connection, closing(
            sqlite3.connect(temporary_path)
        ) as restored_connection:
            source_connection.backup(restored_connection)
            _check_integrity(restored_connection)
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, target)
    finally:
        temporary_path.unlink(missing_ok=True)
    if safety_copy is not None:
        print(f"Pre-restore backup: {safety_copy}")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up or restore the OWL BOT SQLite database.")
    commands = parser.add_subparsers(dest="action", required=True)
    backup_parser = commands.add_parser("backup")
    backup_parser.add_argument("--destination", type=Path)
    restore_parser = commands.add_parser("restore")
    restore_parser.add_argument("source", type=Path)
    restore_parser.add_argument(
        "--confirm",
        action="store_true",
        help="confirm OWL BOT is stopped and the live database can be replaced",
    )
    args = parser.parse_args()
    if args.action == "backup":
        print(f"Backup created: {backup_database(args.destination)}")
    else:
        print(f"Database restored to: {restore_database(args.source, confirm=args.confirm)}")


if __name__ == "__main__":
    main()
