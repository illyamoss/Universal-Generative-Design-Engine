"""Additive, versioned SQLite migrations; existing revisions and assets are immutable."""

import sqlite3


def migrate(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > 1:
        raise RuntimeError("Database storage version is newer than this application supports")
    if version == 0:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS revision_pointers ("
            "workspace_id TEXT NOT NULL, name TEXT NOT NULL, revision_id TEXT NOT NULL, "
            "PRIMARY KEY (workspace_id, name))"
        )
        connection.execute("PRAGMA user_version=1")
        connection.commit()
