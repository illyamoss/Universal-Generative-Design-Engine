"""Additive, versioned SQLite migrations; existing revisions and assets are immutable."""

import sqlite3


def migrate(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > 3:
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

    if version <= 1:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS analysis_jobs (id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL,source_revision TEXT NOT NULL,idempotency_key TEXT NOT NULL,payload_hash TEXT NOT NULL,request TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','cancelled')),token TEXT,attempts INTEGER NOT NULL DEFAULT 0,created_at REAL NOT NULL,updated_at REAL NOT NULL,result TEXT,UNIQUE(workspace_id,idempotency_key))"
        )
        connection.execute("PRAGMA user_version=2")
        connection.commit()

    if version <= 2:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "ALTER TABLE workspaces ADD COLUMN name TEXT NOT NULL DEFAULT 'Untitled workspace'"
        )
        connection.execute("PRAGMA user_version=3")
        connection.commit()
