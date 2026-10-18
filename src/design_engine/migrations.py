"""Additive, versioned SQLite migrations; existing revisions and assets are immutable."""

import sqlite3


def migrate(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > 5:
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
        workspace_columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(workspaces)")
        }
        if "name" not in workspace_columns:
            connection.execute(
                "ALTER TABLE workspaces ADD COLUMN name TEXT NOT NULL DEFAULT 'Untitled workspace'"
            )
        connection.execute("PRAGMA user_version=3")
        connection.commit()

    if version <= 3:
        connection.execute("BEGIN IMMEDIATE")
        columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(revisions)")}
        if "sequence" not in columns:
            connection.execute("ALTER TABLE revisions ADD COLUMN sequence INTEGER")
            next_sequence: dict[str, int] = {}
            rows = connection.execute(
                "SELECT id, workspace_id FROM revisions ORDER BY rowid"
            ).fetchall()
            for row in rows:
                workspace_id = str(row["workspace_id"])
                sequence = next_sequence.get(workspace_id, 0) + 1
                connection.execute(
                    "UPDATE revisions SET sequence=? WHERE id=?", (sequence, row["id"])
                )
                next_sequence[workspace_id] = sequence
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS revision_workspace_sequence "
            "ON revisions(workspace_id, sequence)"
        )
        connection.execute("PRAGMA user_version=4")
        connection.commit()

    if version <= 4:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS viewer_contexts (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, revision_id TEXT NOT NULL, object_ids TEXT NOT NULL, token TEXT NOT NULL, updated_at REAL NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS viewer_selections (token TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, revision_id TEXT NOT NULL, object_ids TEXT NOT NULL, created_at REAL NOT NULL)"
        )
        connection.execute("PRAGMA user_version=5")
        connection.commit()
