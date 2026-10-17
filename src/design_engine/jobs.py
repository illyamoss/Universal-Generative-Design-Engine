"""Analysis job application service, backed by ordinary Celery tasks and SQLite state."""

import hashlib
import json
from typing import Any

from pydantic import ValidationError

from design_engine.adapters import queue
from design_engine.adapters.job_store import JobStore
from design_engine.analysis_contracts import AnalysisRequest
from design_engine.application import Engine, EngineError
from design_engine.registry import OPERATIONS


class AnalysisJobs:
    def __init__(self, engine: Engine, broker_url: str) -> None:
        self.engine = engine
        self.store = JobStore(engine.database)
        self.broker_url = broker_url

    def submit(self, request: AnalysisRequest) -> dict[str, Any]:
        definition = OPERATIONS[(request.operation.name, request.operation.version)]
        capability = definition.capability()
        if capability.get("status") != "verified":
            raise EngineError(
                "unsupported_operation",
                capability.get("reason", "Requested operation is not qualified"),
                request.operation.id,
            )
        try:
            arguments = definition.input_model.model_validate(
                request.operation.arguments
            ).model_dump(mode="json")
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc)) from exc
        if request.operation.name.startswith("optimization."):
            analysis = arguments["analysis"]
            analysis_definition = OPERATIONS.get((analysis["name"], 1))
            if analysis_definition is None:
                raise EngineError("unsupported_operation", "Analysis operation is unavailable")
            try:
                analysis["arguments"] = analysis_definition.input_model.model_validate(
                    analysis["arguments"]
                ).model_dump(mode="json")
            except ValidationError as exc:
                raise EngineError("invalid_input", str(exc), request.operation.id) from exc
        document = self.engine.revision(request.workspace_id, request.source_revision)["document"]
        obj = next(
            (item for item in document["objects"] if item["id"] == arguments["object_id"]), None
        )
        if obj is None:
            raise EngineError("not_found", "Analysis object does not exist in the source revision")
        if obj["representation"] != "opencascade_brep":
            raise EngineError(
                "unsupported_representation", "Queued analysis requires authoritative CAD geometry"
            )
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        job, created = self.store.create(payload, digest)
        return self.dispatch(job) if created or job["state"] == "queued" else job

    def dispatch(self, job: dict[str, Any]) -> dict[str, Any]:
        try:
            queue.publish(self.broker_url, job["workspace_id"], job["job_id"])
        except (queue.QueueFailure, OSError, ConnectionError, TimeoutError) as exc:
            self.store.finish(
                job["workspace_id"],
                job["job_id"],
                {
                    "status": "failed",
                    "error": {
                        "code": "broker_failure",
                        "message": str(exc)
                        if isinstance(exc, queue.QueueFailure)
                        else type(exc).__name__,
                    },
                },
            )
        return self.store.get(job["workspace_id"], job["job_id"])

    def retry(self, workspace: str, identity: str) -> dict[str, Any]:
        return self.dispatch(self.store.retry(workspace, identity))

    def run(self, workspace: str, identity: str) -> dict[str, Any]:
        claimed = self.store.claim(workspace, identity)
        if claimed is None:
            return self.store.get(workspace, identity)
        token, payload = claimed
        try:
            result = self.engine.analyze(
                AnalysisRequest.model_validate(payload), _job=(identity, token)
            )
        except EngineError as exc:
            if exc.code in {"job_cancelled", "job_conflict"}:
                return self.store.get(workspace, identity)
            result = {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}
        self.store.finish(workspace, identity, result, token)
        return self.store.get(workspace, identity)
