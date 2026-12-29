"""SQLite access: one connection per request, explicit write transactions."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def connect(path):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn:
        conn.close()


@contextmanager
def transaction():
    """BEGIN IMMEDIATE takes the write lock *before* we read, so checks such as
    'is there a free seat?' cannot race with another request."""
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def migrate(path):
    """Apply unapplied migrations/*.sql files in name order, each atomically."""
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
        for file in sorted(MIGRATIONS.glob("*.sql")):
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM schema_migrations WHERE name=?", (file.name,)).fetchone():
                conn.execute("ROLLBACK")
                continue
            # Our migrations contain no triggers, so splitting on ';' is safe.
            for statement in file.read_text().split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations VALUES (?)", (file.name,))
            conn.execute("COMMIT")
    finally:
        conn.close()
