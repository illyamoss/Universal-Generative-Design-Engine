"""Small durable SQLite records for Celery analysis jobs on the existing host."""

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

LEASE_SECONDS = 240
MAX_ATTEMPTS = 3


class JobStoreError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class JobBusy(Exception):
    def __init__(self, delay: float) -> None:
        self.delay = delay
        super().__init__("Another live attempt owns this job")


class JobStore:
    def __init__(self, database: Path) -> None:
        self.database = database

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def decode(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["id"],
            "workspace_id": row["workspace_id"],
            "source_revision": row["source_revision"],
            "state": row["state"],
            "attempts": row["attempts"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "result": json.loads(row["result"]) if row["result"] else None,
            "lease_expired": row["state"] == "running"
            and time.time() - row["updated_at"] >= LEASE_SECONDS,
        }

    def get(self, workspace: str, identity: str) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM analysis_jobs WHERE workspace_id=? AND id=?", (workspace, identity)
            ).fetchone()
        if row is None:
            raise JobStoreError("not_found", "Analysis job does not exist in this workspace")
        return self.decode(row)

    def create(self, request: dict[str, Any], digest: str) -> tuple[dict[str, Any], bool]:
        workspace = request["workspace_id"]
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM analysis_jobs WHERE workspace_id=? AND idempotency_key=?",
                (workspace, request["idempotency_key"]),
            ).fetchone()
            if row:
                if row["payload_hash"] != digest:
                    raise JobStoreError(
                        "idempotency_conflict", "Job submission key already has a different request"
                    )
                return self.decode(row), False
            identity = "job_" + uuid.uuid4().hex
            now = time.time()
            connection.execute(
                "INSERT INTO analysis_jobs (id,workspace_id,source_revision,idempotency_key,payload_hash,request,state,attempts,created_at,updated_at) VALUES (?,?,?,?,?,?,'queued',0,?,?)",
                (
                    identity,
                    workspace,
                    request["source_revision"],
                    request["idempotency_key"],
                    digest,
                    json.dumps(request),
                    now,
                    now,
                ),
            )
        return self.get(workspace, identity), True

    def claim(self, workspace: str, identity: str) -> tuple[str, dict[str, Any]] | None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM analysis_jobs WHERE workspace_id=? AND id=?", (workspace, identity)
            ).fetchone()
            if row is None:
                raise JobStoreError("not_found", "Analysis job does not exist")
            if row["state"] not in {"queued", "running"}:
                return None
            if row["state"] == "running" and time.time() - row["updated_at"] < LEASE_SECONDS:
                raise JobBusy(LEASE_SECONDS - (time.time() - row["updated_at"]))
            if row["attempts"] >= MAX_ATTEMPTS:
                connection.execute(
                    "UPDATE analysis_jobs SET state='failed',updated_at=?,result=? WHERE id=?",
                    (
                        time.time(),
                        json.dumps(
                            {
                                "status": "failed",
                                "error": {
                                    "code": "retry_limit",
                                    "message": "Analysis exhausted its bounded attempts",
                                },
                            }
                        ),
                        identity,
                    ),
                )
                return None
            token = uuid.uuid4().hex
            connection.execute(
                "UPDATE analysis_jobs SET state='running',token=?,attempts=attempts+1,updated_at=? WHERE id=?",
                (token, time.time(), identity),
            )
            return token, json.loads(row["request"])

    def stopped(self, workspace: str, identity: str, token: str) -> bool:
        with self.connect() as connection:
            # Live solver polling renews ownership during a multi-mesh study. A dead
            # worker cannot renew; cancellation and superseded tokens never renew.
            now = time.time()
            connection.execute(
                "UPDATE analysis_jobs SET updated_at=? WHERE workspace_id=? AND id=? "
                "AND state='running' AND token=? AND updated_at<?",
                (now, workspace, identity, token, now - 15),
            )
            row = connection.execute(
                "SELECT state,token FROM analysis_jobs WHERE workspace_id=? AND id=?",
                (workspace, identity),
            ).fetchone()
        return row is None or row["state"] != "running" or row["token"] != token

    def finish(
        self, workspace: str, identity: str, result: dict[str, Any], token: str | None = None
    ) -> None:
        state = "succeeded" if result["status"] == "succeeded" else "failed"
        with self.connect() as connection:
            connection.execute(
                "UPDATE analysis_jobs SET state=?,result=?,updated_at=? WHERE workspace_id=? AND id=? AND state=? AND token IS ?",
                (
                    state,
                    json.dumps(result),
                    time.time(),
                    workspace,
                    identity,
                    "running" if token else "queued",
                    token,
                ),
            )

    def cancel(self, workspace: str, identity: str) -> dict[str, Any]:
        self.get(workspace, identity)
        with self.connect() as connection:
            connection.execute(
                "UPDATE analysis_jobs SET state='cancelled',updated_at=? WHERE workspace_id=? AND id=? AND state IN ('queued','running')",
                (time.time(), workspace, identity),
            )
        return self.get(workspace, identity)

    def retry(self, workspace: str, identity: str) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT state,attempts,updated_at FROM analysis_jobs WHERE workspace_id=? AND id=?",
                (workspace, identity),
            ).fetchone()
            if row is None:
                raise JobStoreError("not_found", "Analysis job does not exist")
            expired = row["state"] == "running" and time.time() - row["updated_at"] >= LEASE_SECONDS
            if (row["state"] != "failed" and not expired) or row["attempts"] >= MAX_ATTEMPTS:
                raise JobStoreError(
                    "job_conflict",
                    "Only a failed or expired job below its retry budget can be retried",
                )
            connection.execute(
                "UPDATE analysis_jobs SET state='queued',token=NULL,result=NULL,updated_at=? WHERE id=?",
                (time.time(), identity),
            )
        return self.get(workspace, identity)
