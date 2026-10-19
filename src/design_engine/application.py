"""Revision and artifact coordination for the first geometry slice."""

import base64
import binascii
import hashlib
import json
import math
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError

from design_engine import project
from design_engine.adapters import analysis as analysis_adapter
from design_engine.adapters import assembly as assembly_adapter
from design_engine.adapters import delivery as delivery_adapter
from design_engine.adapters import inspection as inspection_adapter
from design_engine.adapters import instances as instance_adapter
from design_engine.adapters import openvdb as openvdb_adapter
from design_engine.adapters import optimization as optimization_adapter
from design_engine.adapters import result_view
from design_engine.adapters import topology as topology_adapter
from design_engine.adapters.job_store import LEASE_SECONDS, JobStore
from design_engine.adapters.manifold import (
    BackendFailure,
    boolean_mesh,
    create_primitive,
    import_mesh,
    mesh_to_stl,
    validate_mesh,
)
from design_engine.adapters.opencascade import BackendFailure as OccBackendFailure
from design_engine.adapters.opencascade import (
    EmptyResult,
    InvalidGeometry,
    SelectionFailure,
    create_solid,
    stl_to_glb,
)
from design_engine.adapters.openvdb import BackendFailure as OpenVDBBackendFailure
from design_engine.adapters.parameter_expressions import evaluate
from design_engine.analysis_contracts import AnalysisRequest, FluidArguments, StructuralArguments
from design_engine.assembly_contracts import ConfigureAssemblyArguments, DefineAssemblyArguments
from design_engine.batches import BatchInputError, preflight, resolve_results
from design_engine.comparison import compare_documents
from design_engine.contracts import (
    MAX_WORKSPACE_OBJECTS,
    MAX_WORKSPACE_POINTERS,
    PARAMETRIC_REBUILD_TIMEOUT_SECONDS,
    BoxArguments,
    CadBooleanArguments,
    CadBoxArguments,
    CadCylinderArguments,
    CadExtrudeArguments,
    CadLoftArguments,
    CadRevolveArguments,
    CadRotateArguments,
    CadSphereArguments,
    CadTranslateArguments,
    CompareRevisionsRequest,
    CylinderArguments,
    ExecuteRequest,
    ForkArguments,
    PromoteArguments,
    SetParameterArguments,
    SetWidthArguments,
    SphereArguments,
)
from design_engine.delivery_contracts import DeliveryRequest
from design_engine.delivery_package import build_package, referenced_artifacts
from design_engine.import_contracts import CadImportArguments
from design_engine.inspection_contracts import InspectRequest
from design_engine.mesh_field_contracts import (
    CadToMeshArguments,
    CalibratedLatticeArguments,
    FieldBooleanArguments,
    FieldFromMeshArguments,
    FieldLatticeArguments,
    FieldOffsetArguments,
    FieldReinitializeArguments,
    FieldSphereArguments,
    FieldToMeshArguments,
    MeshBooleanArguments,
    MeshImportArguments,
    MeshToCadArguments,
)
from design_engine.migrations import migrate
from design_engine.optimization_contracts import (
    AdjointArguments,
    ContinuousVariable,
    MinimizeArguments,
    SweepArguments,
    SweepVariable,
    TopologyArguments,
)
from design_engine.parameter_bindings import resolve
from design_engine.project_contracts import (
    ObjectMetadata,
    RigidPlacement,
    SelectionGuard,
    ViewerSelection,
)
from design_engine.registry import ADVANCED_CAD_MODELS, CAD_CREATIONS, OPERATIONS


class EngineError(Exception):
    def __init__(self, code: str, message: str, operation_id: str | None = None) -> None:
        self.code = code
        self.operation_id = operation_id
        super().__init__(message)


class Engine:
    def __init__(self, root: Path, *, artifact_source: Engine | None = None) -> None:
        self._artifact_source = artifact_source
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "artifacts").mkdir(exist_ok=True)
        self.database = self.root / "engine.sqlite3"
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS workspaces (
                    id TEXT PRIMARY KEY, main_revision TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS revisions (
                    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
                    parent_id TEXT, document TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS executions (
                    workspace_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,
                    payload_hash TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
                    revision_id TEXT NOT NULL, mime_type TEXT NOT NULL,
                    relative_path TEXT NOT NULL, size_bytes INTEGER NOT NULL
                );
                """
            )
            migrate(connection)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _id(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex}"

    @staticmethod
    def _fingerprint(payload: dict[str, Any]) -> str:
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode()).hexdigest()

    @staticmethod
    def _prior(
        connection: sqlite3.Connection, workspace_id: str, key: str, digest: str
    ) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT payload_hash, result FROM executions WHERE workspace_id=? AND idempotency_key=?",
            (workspace_id, key),
        ).fetchone()
        if row is None:
            return None
        if row["payload_hash"] != digest:
            raise EngineError("idempotency_conflict", "Key was used with different content")
        result: dict[str, Any] = json.loads(row["result"])
        return result

    def create_workspace(self, key: str, name: str = "Untitled workspace") -> dict[str, Any]:
        normalized_name = " ".join(name.split())
        if not normalized_name or len(normalized_name) > 80:
            raise EngineError("invalid_input", "Workspace name must contain 1 to 80 characters")
        payload = {"action": "create_workspace"}
        if normalized_name != "Untitled workspace":
            payload["name"] = normalized_name
        digest = self._fingerprint(payload)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = self._prior(connection, "installation", key, digest)
            if previous is not None:
                return previous
            workspace_id, revision_id = self._id("ws"), self._id("rev")
            document = {
                "schema_version": 1,
                "conventions": {"length_unit": "mm"},
                "parameters": {},
                "objects": [],
                "operations": [],
            }
            result = {
                "workspace_id": workspace_id,
                "result_revision": revision_id,
                "status": "succeeded",
            }
            connection.execute(
                "INSERT INTO workspaces (id,main_revision,name) VALUES (?,?,?)",
                (workspace_id, revision_id, normalized_name),
            )
            connection.execute(
                "INSERT INTO revisions (id, workspace_id, parent_id, document, sequence) "
                "VALUES (?,?,?,?,?)",
                (revision_id, workspace_id, None, json.dumps(document), 1),
            )
            connection.execute(
                "INSERT INTO executions VALUES (?,?,?,?)",
                ("installation", key, digest, json.dumps(result)),
            )
            return result

    def workspace(self, workspace_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT main_revision,name FROM workspaces WHERE id=?", (workspace_id,)
            ).fetchone()
            if row is None:
                raise EngineError("not_found", "Workspace does not exist")
            pointers = {"main": row["main_revision"]}
            pointers.update(
                {
                    item["name"]: item["revision_id"]
                    for item in connection.execute(
                        "SELECT name, revision_id FROM revision_pointers WHERE workspace_id=? ORDER BY name",
                        (workspace_id,),
                    )
                }
            )
            return {
                "workspace_id": workspace_id,
                "name": row["name"],
                "main_revision": row["main_revision"],
                "pointers": pointers,
            }

    def workspaces(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return [
                {
                    "workspace_id": row["id"],
                    "name": row["name"],
                    "main_revision": row["main_revision"],
                }
                for row in connection.execute(
                    "SELECT id,name,main_revision FROM workspaces ORDER BY rowid DESC"
                )
            ]

    def rename_workspace(self, workspace_id: str, name: str) -> dict[str, Any]:
        normalized_name = " ".join(name.split())
        if not normalized_name or len(normalized_name) > 80:
            raise EngineError("invalid_input", "Workspace name must contain 1 to 80 characters")
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE workspaces SET name=? WHERE id=?", (normalized_name, workspace_id)
            )
            if cursor.rowcount == 0:
                raise EngineError("not_found", "Workspace does not exist")
        return self.workspace(workspace_id)

    def revision(self, workspace_id: str, revision_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT parent_id, document FROM revisions WHERE workspace_id=? AND id=?",
                (workspace_id, revision_id),
            ).fetchone()
            if row is None:
                raise EngineError("not_found", "Revision does not exist")
            return {
                "workspace_id": workspace_id,
                "revision_id": revision_id,
                "parent_id": row["parent_id"],
                "document": json.loads(row["document"]),
            }

    @staticmethod
    def _next_revision_sequence(connection: sqlite3.Connection, workspace_id: str) -> int:
        row = connection.execute(
            "SELECT coalesce(max(sequence), 0) + 1 AS sequence FROM revisions WHERE workspace_id=?",
            (workspace_id,),
        ).fetchone()
        return int(row["sequence"])

    def revision_history(self, workspace_id: str) -> dict[str, Any]:
        """List immutable revision identities and pointer heads for a workspace."""
        with self._connect() as connection:
            workspace = connection.execute(
                "SELECT main_revision FROM workspaces WHERE id=?", (workspace_id,)
            ).fetchone()
            if workspace is None:
                raise EngineError("not_found", "Workspace does not exist")
            pointers = {"main": str(workspace["main_revision"])}
            pointers.update(
                {
                    str(row["name"]): str(row["revision_id"])
                    for row in connection.execute(
                        "SELECT name, revision_id FROM revision_pointers "
                        "WHERE workspace_id=? ORDER BY name",
                        (workspace_id,),
                    )
                }
            )
            revisions = connection.execute(
                "SELECT sequence, id, parent_id FROM revisions "
                "WHERE workspace_id=? ORDER BY sequence",
                (workspace_id,),
            ).fetchall()
            return {
                "workspace_id": workspace_id,
                "pointers": pointers,
                "revisions": [
                    {
                        "revision_id": str(row["id"]),
                        "parent_id": row["parent_id"],
                        "sequence": int(row["sequence"]),
                    }
                    for row in revisions
                ],
            }

    def project_tree(
        self, workspace_id: str, revision_id: str, offset: int = 0, limit: int = 64
    ) -> dict[str, Any]:
        if offset < 0 or not 1 <= limit <= 128:
            raise EngineError("invalid_input", "Tree requires offset >= 0 and limit 1..128")
        document = self.revision(workspace_id, revision_id)["document"]
        tree = project.model_tree(document)
        return {
            "workspace_id": workspace_id,
            "revision_id": revision_id,
            "total": len(tree),
            "nodes": tree[offset : offset + limit],
            "next_offset": offset + limit if offset + limit < len(tree) else None,
        }

    def project_part(self, workspace_id: str, revision_id: str, object_id: str) -> dict[str, Any]:
        document = self.revision(workspace_id, revision_id)["document"]
        obj = project.nodes(document).get(object_id)
        if obj is None:
            raise EngineError("not_found", "Project node does not exist")
        definition_id = obj.get("definition_id", object_id)
        features = [
            item for item in document["operations"] if item.get("object_id") == definition_id
        ]
        parameter_names = {
            name for item in features for name in item.get("parameter_dependencies", [])
        }
        parameters = {
            name: value
            for name, value in document["parameters"].items()
            if name.startswith(f"{definition_id}.") or name in parameter_names
        }
        return {
            "workspace_id": workspace_id,
            "revision_id": revision_id,
            "object": obj,
            "features": features,
            "parameters": parameters,
            "editability": {
                "named_parameters": sorted(parameter_names),
                "direct_operations": ["document.set_width"]
                if obj.get("primitive") == "box"
                and obj.get("representation") == "manifold_mesh"
                and not obj.get("definition_id")
                else [],
                "linked_geometry_requires_detachment": bool(obj.get("definition_id")),
                "shared_definition": any(
                    item.get("definition_id") == object_id for item in document["objects"]
                ),
                "literal_feature_arguments": "Inspect feature arguments; bind named parameters when constructing editable dimensions",
            },
            "parameter_definitions": {
                name: value
                for name, value in document.get("parameter_definitions", {}).items()
                if name in parameter_names
            },
            "instances": [
                item["id"]
                for item in document["objects"]
                if item.get("definition_id") == definition_id
            ],
            "path": next(
                item["path"] for item in project.model_tree(document) if item["id"] == object_id
            ),
        }

    def viewer_contexts(self, workspace_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM viewer_contexts WHERE updated_at > ? ORDER BY updated_at DESC",
                (time.time() - 90,),
            ).fetchall()
        return [
            {
                "context_id": row["id"],
                "workspace_id": row["workspace_id"],
                "revision_id": row["revision_id"],
                "object_ids": json.loads(row["object_ids"]),
                "selection_token": row["token"],
                "updated_at": row["updated_at"],
            }
            for row in rows
            if workspace_id is None or row["workspace_id"] == workspace_id
        ]

    def heartbeat_viewer(self, context_id: str) -> dict[str, str]:
        with self._connect() as connection:
            if (
                connection.execute(
                    "UPDATE viewer_contexts SET updated_at=? WHERE id=?", (time.time(), context_id)
                ).rowcount
                != 1
            ):
                raise EngineError("not_found", "Viewer context does not exist")
        return {"context_id": context_id}

    def set_viewer_selection(
        self, selection: ViewerSelection, context_id: str | None = None
    ) -> dict[str, Any]:
        document = self.revision(selection.workspace_id, selection.revision_id)["document"]
        if not set(selection.object_ids) <= {item["id"] for item in document["objects"]}:
            raise EngineError(
                "not_found", "Selection must identify parts in the displayed revision"
            )
        token = self._id("focus")
        with self._connect() as connection:
            if (
                context_id is not None
                and connection.execute(
                    "SELECT 1 FROM viewer_contexts WHERE id=?", (context_id,)
                ).fetchone()
                is None
            ):
                raise EngineError("not_found", "Viewer context does not exist")
            context_id = context_id or self._id("view")
            values = (
                selection.workspace_id,
                selection.revision_id,
                json.dumps(selection.object_ids),
            )
            connection.execute(
                "INSERT INTO viewer_selections VALUES (?,?,?,?,?)", (token, *values, time.time())
            )
            connection.execute(
                "INSERT INTO viewer_contexts VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET workspace_id=excluded.workspace_id, revision_id=excluded.revision_id, object_ids=excluded.object_ids, token=excluded.token, updated_at=excluded.updated_at",
                (context_id, *values, token, time.time()),
            )
        return {"context_id": context_id, **selection.model_dump(), "selection_token": token}

    def _live_simulations(self, workspace_id: str, revision_id: str) -> list[dict[str, Any]]:
        values = []
        for path in (self.root / "simulation-live").glob("exec_*.json"):
            try:
                value = json.loads(path.read_text())
                if (
                    value["workspace_id"] != workspace_id
                    or value["source_revision"] != revision_id
                    or time.time() - value["created"] > 3600
                ):
                    continue
                os.kill(value["pid"], 0)
                if value.get("job"):
                    with self._connect() as connection:
                        job = connection.execute(
                            "SELECT state,token,updated_at FROM analysis_jobs WHERE id=? AND workspace_id=?",
                            (value["job"][0], workspace_id),
                        ).fetchone()
                    if (
                        job is None
                        or job["state"] != "running"
                        or job["token"] != value["job"][1]
                        or time.time() - job["updated_at"] >= LEASE_SECONDS
                    ):
                        continue
                previews = list(Path(value["directory"]).rglob("live.json"))
                latest = (
                    max(previews, key=lambda item: item.stat().st_mtime_ns) if previews else None
                )
                metadata = json.loads(latest.read_text()) if latest else {}
                values.append(
                    {
                        **value,
                        "preview": str(latest.with_suffix(".vtu")) if latest else None,
                        "metadata": metadata,
                    }
                )
            except OSError, ValueError, KeyError:
                continue
        return values

    def simulation_results(self, workspace_id: str, revision_id: str) -> dict[str, Any]:
        self.revision(workspace_id, revision_id)
        studies = []
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT result FROM executions WHERE workspace_id=? AND json_extract(result, '$.source_revision')=? ORDER BY rowid DESC LIMIT 100",
                (workspace_id, revision_id),
            ).fetchall()
            jobs = [
                dict(row)
                for row in connection.execute(
                    "SELECT id,state FROM analysis_jobs WHERE workspace_id=? AND source_revision=? ORDER BY created_at DESC LIMIT 20",
                    (workspace_id, revision_id),
                )
            ]
        for row in rows:
            result = json.loads(row["result"])
            if result.get("status") != "succeeded":
                continue
            for operation_id, output in result.get("outputs", {}).items():
                motion = output.get("measurements", {}).get("dynamics_backend") == "projectchrono"
                if (
                    not motion
                    and not output.get("result_artifact_id")
                    and not output.get("mesh_view_artifact_id")
                ):
                    continue
                studies.append(
                    {
                        "execution_id": result["execution_id"],
                        "operation_id": operation_id,
                        "kind": "motion" if motion else "field",
                        "object_id": output.get("object_id"),
                        "fields": output.get("measurements", {}).get("fields", {}),
                        "measurements": output.get("measurements", {}),
                        "frames": []
                        if motion
                        else [{"time": item["time"]} for item in result_view.frames(output)],
                    }
                )
        for live in self._live_simulations(workspace_id, revision_id):
            if any(study["execution_id"] == live["execution_id"] for study in studies):
                continue
            studies.insert(
                0,
                {
                    "execution_id": live["execution_id"],
                    "operation_id": live["operation_id"],
                    "kind": "field",
                    "object_id": live["object_id"],
                    "fields": live["metadata"].get("fields", {}),
                    "measurements": {
                        "provisional": True,
                        "preview_version": live["metadata"].get("version"),
                        "preview_available": bool(live["preview"]),
                        "time_unit": live["metadata"].get("time_unit", "s"),
                    },
                    "frames": [{"time": live["metadata"].get("time", 0)}],
                },
            )
        return {
            "workspace_id": workspace_id,
            "source_revision": revision_id,
            "studies": studies,
            "jobs": jobs,
        }

    def simulation_frame(
        self,
        workspace_id: str,
        revision_id: str,
        execution_id: str,
        operation_id: str,
        frame: int = 0,
    ) -> dict[str, Any]:
        self.revision(workspace_id, revision_id)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT result FROM executions WHERE workspace_id=? AND json_extract(result, '$.execution_id')=?",
                (workspace_id, execution_id),
            ).fetchone()
        if row is None:
            for live in self._live_simulations(workspace_id, revision_id):
                if (
                    live["execution_id"] == execution_id
                    and live["operation_id"] == operation_id
                    and live["preview"]
                ):
                    try:
                        value = result_view.surface(Path(live["preview"]))
                        return {
                            **value,
                            "workspace_id": workspace_id,
                            "source_revision": revision_id,
                            "time": live["metadata"].get("time", 0),
                            "provisional": True,
                        }
                    except (OSError, ValueError, inspection_adapter.InspectionFailure) as exc:
                        raise EngineError("backend_failure", "Native preview is not ready") from exc
            raise EngineError("not_found", "Simulation execution not found or no native frame yet")
        result = json.loads(row["result"])
        if result.get("source_revision") != revision_id or result.get("status") != "succeeded":
            raise EngineError(
                "dependency_error", "Simulation does not belong to this accepted source revision"
            )
        output = result.get("outputs", {}).get(operation_id, {})
        try:
            if output.get("measurements", {}).get("dynamics_backend") == "projectchrono":
                return result_view.motion(
                    self.artifact(workspace_id, output["artifact_id"]), workspace_id, revision_id
                )
            history = result_view.frames(output)
            if not 0 <= frame < len(history):
                raise EngineError("invalid_input", "Simulation frame index is out of range")
            member = history[frame]["member"]
            if member:
                value = result_view.archive_surface(
                    self.artifact(workspace_id, output["package_artifact_id"]), member
                )
            else:
                artifact = output.get("result_artifact_id") or output.get("mesh_view_artifact_id")
                if not artifact:
                    raise EngineError("not_found", "Execution has no simulation fields")
                value = result_view.surface(self.artifact(workspace_id, artifact))
            return {
                **value,
                "workspace_id": workspace_id,
                "source_revision": revision_id,
                "time": history[frame]["time"],
            }
        except (ValueError, OSError, KeyError, inspection_adapter.InspectionFailure) as exc:
            raise EngineError("backend_failure", str(exc)) from exc

    def project_context(self, workspace_id: str, context_id: str | None = None) -> dict[str, Any]:
        workspace = self.workspace(workspace_id)
        contexts = self.viewer_contexts(workspace_id)
        selection = None
        if context_id is not None:
            selection = next((item for item in contexts if item["context_id"] == context_id), None)
            if selection is None:
                raise EngineError(
                    "not_found", "Viewer context is missing or expired for this project"
                )
        revision_id = selection["revision_id"] if selection else workspace["main_revision"]
        tree = self.project_tree(workspace_id, revision_id)
        document = self.revision(workspace_id, revision_id)["document"]
        with self._connect() as connection:
            jobs = [
                dict(row)
                for row in connection.execute(
                    "SELECT id,source_revision,state FROM analysis_jobs WHERE workspace_id=? ORDER BY created_at DESC LIMIT 20",
                    (workspace_id,),
                )
            ]
        records: list[dict[str, Any]] = []
        with self._connect() as connection:
            executions = connection.execute(
                "SELECT result FROM executions WHERE workspace_id=? ORDER BY rowid DESC LIMIT 100",
                (workspace_id,),
            ).fetchall()
            for row in executions:
                result = json.loads(row["result"])
                if "result_revision" in result or not result.get("source_revision"):
                    continue
                for operation_id, outputs in result.get("outputs", {}).items():
                    for artifact_id in sorted(referenced_artifacts(outputs)):
                        artifact = connection.execute(
                            "SELECT revision_id,mime_type,size_bytes FROM artifacts WHERE workspace_id=? AND id=?",
                            (workspace_id, artifact_id),
                        ).fetchone()
                        if artifact is not None:
                            records.append(
                                {
                                    "artifact_id": artifact_id,
                                    "source_revision": artifact["revision_id"],
                                    "media_type": artifact["mime_type"],
                                    "size_bytes": artifact["size_bytes"],
                                    "label": operation_id,
                                }
                            )
                if len(records) >= 20:
                    break
        return {
            **workspace,
            "revision_id": revision_id,
            "model": tree,
            "viewers": contexts,
            "selection": selection,
            "recent_studies": jobs,
            "deliverables_and_evidence": records[:20],
            "parts_summary": [
                {
                    "definition_id": item["id"],
                    "name": item.get("label", item["id"]),
                    "quantity": 1
                    + sum(copy.get("definition_id") == item["id"] for copy in document["objects"]),
                }
                for item in document["objects"]
                if not item.get("definition_id")
            ],
            "focus_details": [
                self.project_part(workspace_id, revision_id, identity)
                for identity in selection["object_ids"]
            ]
            if selection
            else [],
        }

    def _validate_selection(self, request: ExecuteRequest, document: dict[str, Any]) -> None:
        if request.selection is None:
            return
        try:
            guard = SelectionGuard.model_validate(request.selection)
        except ValueError as exc:
            raise EngineError("invalid_input", str(exc)) from exc
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM viewer_selections WHERE token=?", (guard.token,)
            ).fetchone()
        if (
            row is None
            or row["workspace_id"] != request.workspace_id
            or row["revision_id"] != request.source_revision
        ):
            raise EngineError(
                "selection_conflict", "Selection token does not match source project/revision"
            )
        selected = set(json.loads(row["object_ids"]))
        if not selected:
            raise EngineError("selection_conflict", "No part is selected")
        if guard.scope == "definition":
            selected = {
                project.nodes(document)[identity].get("definition_id", identity)
                for identity in selected
            }
        for operation in request.operations:
            targets = {
                str(operation.arguments[key])
                for key in ("object_id", "target_id", "tool_id")
                if key in operation.arguments
            }
            targets.update(
                str(item) for item in cast(list[str], operation.arguments.get("object_ids", []))
            )
            if operation.name == "document.set_parameter":
                parameter = operation.arguments.get("name")
                targets.update(
                    item["object_id"]
                    for item in document["operations"]
                    if parameter in item.get("parameter_dependencies", [])
                )
            changes_shared_value = (
                operation.name.startswith("geometry.")
                or operation.name
                in {"document.set_width", "document.set_parameter", "appearance.set"}
                or (
                    operation.name == "document.configure_object" and "color" in operation.arguments
                )
            )
            shared_targets = {
                item.get("definition_id")
                for item in document["objects"]
                if item.get("definition_id")
            }
            if guard.scope == "instance" and changes_shared_value and targets & shared_targets:
                raise EngineError(
                    "selection_conflict", "Shared part edits require explicit definition scope"
                )
            if not targets or not targets <= selected:
                raise EngineError(
                    "selection_conflict",
                    "Explicit edit targets must match the frozen selection and scope",
                )

    def _project_operation(
        self,
        request: ExecuteRequest,
        digest: str,
        document: dict[str, Any],
        created_object_id: str | None,
    ) -> dict[str, Any]:
        operation = request.operations[0]
        try:
            resolved, dependencies = resolve(
                operation.arguments,
                {
                    name: document["parameters"][name]
                    for name in document.get("parameter_definitions", {})
                },
            )
            arguments = (
                OPERATIONS[(operation.name, 1)]
                .input_model.model_validate(resolved)
                .model_dump(mode="json")
            )
            updated = json.loads(json.dumps(document))
            all_nodes = project.nodes(updated)
            identity = arguments.get("object_id")
            obj = all_nodes.get(str(identity))
            if identity is not None and obj is None:
                raise ValueError("Project node does not exist")
            if operation.name == "document.create_group":
                identity = created_object_id or self._id("group")
                updated.setdefault("groups", []).append(
                    {
                        "id": identity,
                        "label": arguments["name"],
                        "kind": "assembly",
                        "parent_id": arguments["parent_id"],
                    }
                )
            elif operation.name == "document.create_instance":
                if obj is None or obj.get("definition_id") or obj.get("kind") == "assembly":
                    raise ValueError("Instances must reference a part definition")
                if obj["id"] in document.get("assembly", {}).get("reference_artifacts", {}):
                    raise ValueError(
                        "Joint-controlled parts cannot be shared definitions; import their native artifact as an independent definition first"
                    )
                instance = json.loads(json.dumps(obj))
                identity = created_object_id or self._id("obj")
                instance.update(
                    id=identity,
                    label=arguments["name"],
                    parent_id=arguments["parent_id"],
                    definition_id=arguments["object_id"],
                    placement=arguments["placement"],
                )
                instance.pop("appearance", None)
                updated["objects"].append(instance)
            elif operation.name == "appearance.set":
                for target in arguments["object_ids"]:
                    if target not in all_nodes:
                        raise ValueError("Appearance target does not exist")
                    project.metadata(all_nodes[target], ObjectMetadata(color=arguments["color"]))
            elif obj is not None:
                if operation.name == "document.configure_object":
                    project.metadata(
                        obj,
                        ObjectMetadata.model_validate(
                            {
                                key: value
                                for key, value in operation.arguments.items()
                                if key != "object_id"
                            }
                        ),
                    )
                elif operation.name == "document.place_instance":
                    if not obj.get("definition_id"):
                        raise ValueError("Placement requires an instance")
                    obj["placement"] = arguments["placement"]
                elif operation.name == "document.detach_instance":
                    if not obj.get("definition_id"):
                        raise ValueError("Only instances can detach")
                    inherited = project.effective_appearance(obj, updated)
                    if inherited is not None:
                        obj["appearance"] = inherited
                    for key in ("definition_id", "placement", "instance_fingerprint"):
                        obj.pop(key, None)
                elif operation.name == "document.delete_object":
                    if any(
                        item.get("parent_id") == identity or item.get("definition_id") == identity
                        for item in all_nodes.values()
                    ):
                        raise ValueError(
                            "Cannot delete a nonempty assembly or referenced definition"
                        )
                    if identity in updated.get("assembly", {}).get("reference_artifacts", {}):
                        raise ValueError(
                            "Part belongs to a mechanical assembly; redefine the assembly first"
                        )
                    updated["objects"] = [
                        item for item in updated["objects"] if item["id"] != identity
                    ]
                    updated["groups"] = [
                        item for item in updated.get("groups", []) if item["id"] != identity
                    ]
            updated["operations"].append(
                {
                    "id": operation.id,
                    "name": operation.name,
                    "version": 1,
                    "arguments": operation.arguments,
                    "parameter_dependencies": sorted(dependencies),
                    "object_id": identity,
                }
            )
            if dependencies and "rebuild_base_revision" not in updated:
                updated["rebuild_base_revision"] = request.source_revision
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "result_revision": self._id("rev"),
                "outputs": {
                    operation.id: {"object_id": identity}
                    if identity
                    else {"object_ids": arguments["object_ids"]}
                },
            }
            return self._commit(request, digest, updated, [], result)
        except ValueError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc

    def _update_instances(
        self,
        workspace_id: str,
        document: dict[str, Any],
        published: list[tuple[str, str, str, int]],
    ) -> None:
        objects = {item["id"]: item for item in document["objects"]}
        pending_paths = {identity: self.root / relative for identity, _, relative, _ in published}
        for instance in document["objects"]:
            if not instance.get("definition_id"):
                continue
            definition = objects[instance["definition_id"]]
            source_id = (
                definition.get("native_artifact_id")
                if definition["representation"] == "opencascade_brep"
                else definition.get("mesh_artifact_id")
            )
            if source_id is None:
                raise ValueError("Placed instances need a native CAD or mesh definition")
            fingerprint = self._fingerprint(
                {"source": source_id, "placement": instance["placement"]}
            )
            if instance.get("instance_fingerprint") == fingerprint:
                continue
            source = pending_paths.get(source_id) or self.artifact(workspace_id, source_id)
            with tempfile.TemporaryDirectory(prefix="ugde-instance-") as directory:
                artifacts, measurements = instance_adapter.place(
                    source,
                    definition["representation"],
                    RigidPlacement.model_validate(instance["placement"]),
                    Path(directory),
                )
                for path, media_type, field in artifacts:
                    data = path.read_bytes()
                    identity = self._id("art")
                    relative = f"artifacts/{hashlib.sha256(data).hexdigest()}{path.suffix}"
                    destination = self.root / relative
                    if not destination.exists():
                        temporary = destination.with_name(f".{uuid.uuid4().hex}.tmp")
                        temporary.write_bytes(data)
                        os.replace(temporary, destination)
                    published.append((identity, media_type, relative, len(data)))
                    instance[field] = identity
                instance.update(
                    measurements=measurements,
                    representation=definition["representation"],
                    instance_fingerprint=fingerprint,
                    size_mm=[
                        measurements["bounds_mm"][1][axis] - measurements["bounds_mm"][0][axis]
                        for axis in range(3)
                    ],
                )

    def execute(self, request: ExecuteRequest) -> dict[str, Any]:
        return self._execute(request)

    def inspect(self, request: InspectRequest) -> dict[str, Any]:
        """Derive immutable evidence for a pinned revision without moving any pointer."""
        operation = request.operation
        definition = OPERATIONS[(operation.name, operation.version)]
        try:
            arguments = definition.input_model.model_validate(operation.arguments).model_dump(
                mode="json"
            )
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments
        digest = self._fingerprint({"action": "inspection", **payload})
        key = "inspection:" + request.idempotency_key
        with self._connect() as connection:
            prior = self._prior(connection, request.workspace_id, key, digest)
            if prior is not None:
                return prior
        document = self.revision(request.workspace_id, request.source_revision)["document"]
        by_id = {item["id"]: item for item in document["objects"]}
        selected_ids = arguments.get(
            "object_ids", [arguments.get("target_id"), arguments.get("tool_id")]
        )
        if operation.name in {
            "inspection.assembly_interference",
            "inspection.assembly_motion",
        }:
            assembly = document.get("assembly")
            if assembly is None:
                raise EngineError("not_found", "Revision has no prescribed assembly")
            selected_ids = list(assembly["current_artifacts"])
            if any(
                identity not in by_id or by_id[identity].get("native_artifact_id") != artifact_id
                for identity, artifact_id in assembly["current_artifacts"].items()
            ):
                raise EngineError(
                    "dependency_error",
                    "Assembly geometry changed; redefine frames before assembly inspection",
                )
        if any(identity not in by_id for identity in selected_ids):
            raise EngineError("not_found", "Inspection objects must exist in the pinned revision")
        with tempfile.TemporaryDirectory(prefix="ugde-inspection-") as directory:
            temporary = Path(directory)
            sources: list[dict[str, Any]] = []
            conversions: list[dict[str, Any]] = []
            output_path = temporary / (
                "snapshot.png"
                if operation.name.endswith("snapshot")
                else "overlay.glb"
                if operation.name == "inspection.result_overlay"
                else "motion.json"
                if operation.name == "inspection.assembly_motion"
                else "section.vtp"
            )
            try:
                if operation.name in {
                    "inspection.result_snapshot",
                    "inspection.result_overlay",
                }:
                    with self._connect() as connection:
                        row = connection.execute(
                            "SELECT result FROM executions WHERE workspace_id=? AND json_extract(result, '$.execution_id')=?",
                            (request.workspace_id, arguments["analysis_execution_id"]),
                        ).fetchone()
                    if row is None:
                        raise EngineError(
                            "not_found", "Analysis execution does not exist in this workspace"
                        )
                    analysis = json.loads(row["result"])
                    if (
                        analysis["status"] != "succeeded"
                        or analysis["source_revision"] != request.source_revision
                    ):
                        raise EngineError(
                            "dependency_error",
                            "Result snapshot must use the analysis source revision",
                        )
                    candidates = [
                        value
                        for value in analysis["outputs"].values()
                        if value.get("result_artifact_id")
                        and value.get("object_id") == selected_ids[0]
                    ]
                    if len(candidates) != 1:
                        raise EngineError(
                            "dependency_error", "Execution has no matching solved object"
                        )
                    solved = candidates[0]
                    field = solved["measurements"].get("fields", {}).get(arguments["field"])
                    if field is None or arguments["component"] >= field["components"]:
                        raise EngineError(
                            "invalid_input", "Requested field/component is unavailable"
                        )
                    artifact_id = solved["result_artifact_id"]
                    evidence = inspection_adapter.run(
                        operation.name,
                        {
                            "name": operation.name,
                            "arguments": arguments,
                            "sources": [],
                            "result_path": str(self.artifact(request.workspace_id, artifact_id)),
                            "field_unit": field["unit"],
                            "component_name": field.get(
                                "component_names", [str(i) for i in range(field["components"])]
                            )[arguments["component"]],
                            "output_path": str(output_path),
                        },
                    )
                    conversions = [
                        {
                            "object_id": selected_ids[0],
                            "source_artifact_id": artifact_id,
                            "analysis_execution_id": analysis["execution_id"],
                            "representation": "solver_mesh_fields",
                            "coordinate_conversion": "SI m to engine mm; field values retain recorded SI units",
                        }
                    ]
                elif operation.name == "inspection.assembly_interference":
                    evidence = inspection_adapter.run(
                        operation.name,
                        {
                            "minimum_clearance": arguments["minimum_clearance"],
                            "parts": [
                                {
                                    "object_id": identity,
                                    "path": str(
                                        self.artifact(
                                            request.workspace_id,
                                            by_id[identity]["native_artifact_id"],
                                        )
                                    ),
                                }
                                for identity in selected_ids
                            ],
                        },
                    )
                    conversions = [
                        {
                            "object_id": identity,
                            "source_artifact_id": by_id[identity]["native_artifact_id"],
                            "representation": "opencascade_brep",
                        }
                        for identity in selected_ids
                    ]
                elif operation.name == "inspection.assembly_motion":
                    assembly = document.get("assembly")
                    if assembly is None:
                        raise EngineError("not_found", "Revision has no prescribed assembly")
                    assembly_definition = assembly["definition"]
                    identities = list(assembly["reference_artifacts"])
                    if set(arguments["density_kg_m3"]) != set(identities):
                        raise EngineError(
                            "invalid_input",
                            "Provide one positive density for every assembly part and no others",
                        )
                    all_joints = [
                        *assembly_definition["joints"],
                        *assembly_definition.get("closure_joints", []),
                    ]
                    joints_by_id = {joint["id"]: joint for joint in all_joints}
                    for drive in arguments["drives"]:
                        joint = joints_by_id.get(drive["joint_id"])
                        if joint is None:
                            raise EngineError("invalid_input", "Drive references an unknown joint")
                        expected_unit = {"revolute": "rad/s", "slider": "m/s"}.get(joint["kind"])
                        if drive["unit"] != expected_unit:
                            raise EngineError(
                                "invalid_input",
                                "Only revolute rad/s and slider m/s speed drives are supported",
                            )
                        if joint.get("lower") is not None and joint.get("upper") is not None:
                            start = joint["position"]
                            displacement = drive["speed"] * arguments["duration_s"]
                            final = (
                                start + math.degrees(displacement)
                                if joint["kind"] == "revolute"
                                else start + displacement * 1000
                            )
                            if not joint["lower"] <= final <= joint["upper"]:
                                raise EngineError(
                                    "invalid_input",
                                    f"Drive {drive['joint_id']} would exceed its declared joint limits",
                                )
                    mass_data = assembly_adapter.mass_properties(
                        [
                            {
                                "object_id": identity,
                                "path": str(
                                    self.artifact(
                                        request.workspace_id,
                                        assembly["reference_artifacts"][identity],
                                    )
                                ),
                                "density_kg_m3": arguments["density_kg_m3"][identity],
                            }
                            for identity in identities
                        ]
                    )
                    simulation = assembly_adapter.simulate(
                        {
                            "definition": assembly_definition,
                            "placement": assembly["placement"],
                            "parts": mass_data["parts"],
                            "gravity_m_s2": arguments["gravity_m_s2"],
                            "duration_s": arguments["duration_s"],
                            "time_step_s": arguments["time_step_s"],
                            "sample_interval_s": arguments["sample_interval_s"],
                            "drives": arguments["drives"],
                        }
                    )
                    collision = assembly_adapter.motion_interference(
                        {
                            "parts": [
                                {
                                    "object_id": identity,
                                    "path": str(
                                        self.artifact(
                                            request.workspace_id,
                                            assembly["reference_artifacts"][identity],
                                        )
                                    ),
                                }
                                for identity in identities
                            ],
                            "samples": simulation["samples"],
                            "minimum_clearance_mm": arguments["minimum_clearance_mm"],
                        }
                    )
                    source_artifacts = [
                        {
                            "object_id": identity,
                            "source_artifact_id": assembly["reference_artifacts"][identity],
                            "representation": "opencascade_brep",
                        }
                        for identity in identities
                    ]
                    trajectory = {
                        "schema_version": 1,
                        "workspace_id": request.workspace_id,
                        "source_revision": request.source_revision,
                        "root_id": assembly_definition["root_id"],
                        "source_artifacts": source_artifacts,
                        "simulation": simulation,
                        "collision_check": collision,
                    }
                    output_path.write_text(json.dumps(trajectory), encoding="utf-8")
                    conversions = source_artifacts
                    evidence = {
                        "status": "pass"
                        if simulation["constraint_status"] == "pass"
                        and collision["status"] == "pass"
                        else "fail",
                        "dynamics_backend": simulation["backend"],
                        "dynamics_version": simulation["version"],
                        "collision_backend": collision["backend"],
                        "collision_version": collision["version"],
                        "constraint_status": simulation["constraint_status"],
                        "maximum_constraint_translation_residual_m": simulation[
                            "maximum_constraint_translation_residual_m"
                        ],
                        "maximum_constraint_orientation_residual_rad": simulation[
                            "maximum_constraint_orientation_residual_rad"
                        ],
                        "constraint_translation_tolerance_m": simulation[
                            "constraint_translation_tolerance_m"
                        ],
                        "constraint_orientation_tolerance_rad": simulation[
                            "constraint_orientation_tolerance_rad"
                        ],
                        "collision_status": collision["status"],
                        "solver_steps": simulation["solver_steps"],
                        "sample_count": collision["sample_count"],
                        "sample_interval_s": simulation["sample_interval_s"],
                        "checked_pair_samples": collision["checked_pair_samples"],
                        "collision_checked_times_s": collision["checked_times_s"],
                        "collision_coverage": collision["coverage"],
                        "continuous_motion_evaluated": False,
                        "trajectory_artifact_media_type": "application/json",
                    }
                elif operation.name == "inspection.cad_clearance":
                    if any(
                        by_id[identity]["representation"] != "opencascade_brep"
                        for identity in selected_ids
                    ):
                        raise EngineError(
                            "unsupported_representation",
                            "Exact clearance requires two authoritative CAD solids",
                        )
                    evidence = inspection_adapter.run(
                        operation.name,
                        {
                            "target_path": str(
                                self.artifact(
                                    request.workspace_id,
                                    by_id[arguments["target_id"]]["native_artifact_id"],
                                )
                            ),
                            "tool_path": str(
                                self.artifact(
                                    request.workspace_id,
                                    by_id[arguments["tool_id"]]["native_artifact_id"],
                                )
                            ),
                        },
                    )
                    conversions = [
                        {
                            "object_id": identity,
                            "source_artifact_id": by_id[identity]["native_artifact_id"],
                            "representation": "opencascade_brep",
                        }
                        for identity in selected_ids
                    ]
                else:
                    sources, conversions = self._mesh_sources(
                        request.workspace_id, by_id, selected_ids, arguments, temporary
                    )
                    evidence = inspection_adapter.run(
                        operation.name,
                        {
                            "name": operation.name,
                            "arguments": arguments,
                            "sources": sources,
                            "output_path": str(output_path),
                        },
                    )
            except (
                OccBackendFailure,
                OpenVDBBackendFailure,
                inspection_adapter.InspectionFailure,
                OSError,
                ValueError,
            ) as exc:
                raise EngineError("backend_failure", str(exc), operation.id) from exc
            output = {"measurements": evidence, "arguments": arguments, "sources": conversions}
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {operation.id: output},
            }
            artifacts = (
                [
                    (
                        "artifact_id",
                        output_path,
                        "image/png"
                        if output_path.suffix == ".png"
                        else "model/gltf-binary"
                        if output_path.suffix == ".glb"
                        else "application/json"
                        if output_path.suffix == ".json"
                        else "application/vnd.vtk.vtp",
                    )
                ]
                if definition.effect == "derive"
                else []
            )
            return self._commit_evidence(
                request.workspace_id,
                request.source_revision,
                key,
                digest,
                operation.id,
                result,
                artifacts,
            )

    def deliver(self, request: DeliveryRequest) -> dict[str, Any]:
        """Check manufacturing policy or package geometry from an immutable revision."""
        operation = request.operation
        definition = OPERATIONS[(operation.name, operation.version)]
        try:
            arguments = definition.input_model.model_validate(operation.arguments).model_dump(
                mode="json"
            )
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments
        digest = self._fingerprint({"action": "delivery", **payload})
        key = "delivery:" + request.idempotency_key
        with self._connect() as connection:
            prior = self._prior(connection, request.workspace_id, key, digest)
            if prior is not None:
                return prior
        document = self.revision(request.workspace_id, request.source_revision)["document"]
        by_id = {item["id"]: item for item in document["objects"]}
        selected_ids = arguments["object_ids"]
        if any(identity not in by_id for identity in selected_ids):
            raise EngineError("not_found", "Delivery objects must exist in the pinned revision")
        format = arguments.get("format")
        if format == "step" and any(
            by_id[identity]["representation"] != "opencascade_brep" for identity in selected_ids
        ):
            raise EngineError(
                "unsupported_export",
                "STEP requires authoritative CAD; mesh/field reconstruction is not qualified",
            )
        with tempfile.TemporaryDirectory(prefix="ugde-delivery-") as directory:
            temporary = Path(directory)
            output_path = temporary / ("geometry." + str(format))
            sources: list[dict[str, Any]] = []
            conversions: list[dict[str, Any]] = []
            try:
                if format in {"step", "hybrid"}:
                    for identity in selected_ids:
                        obj = by_id[identity]
                        source_id = (
                            obj.get("native_artifact_id")
                            or obj.get("mesh_artifact_id")
                            or obj.get("field_artifact_id")
                        )
                        if source_id is None:
                            raise EngineError(
                                "unsupported_representation", "Missing authoritative geometry"
                            )
                        sources.append(
                            {
                                "object_id": identity,
                                "label": obj.get("label", identity),
                                "path": str(self.artifact(request.workspace_id, source_id)),
                            }
                        )
                        conversions.append(
                            {
                                "object_id": identity,
                                "source_artifact_id": source_id,
                                "representation": obj["representation"],
                            }
                        )
                else:
                    sources, conversions = self._mesh_sources(
                        request.workspace_id, by_id, selected_ids, arguments, temporary
                    )
                evidence = (
                    {
                        "format": "hybrid",
                        "unit": "mm",
                        "up_axis": "Z",
                        "backend": "native-artifact-package",
                        "warnings": [
                            "Separate authoritative representations; no fusion or reconstruction implied"
                        ],
                    }
                    if format == "hybrid"
                    else delivery_adapter.run(
                        {
                            "name": operation.name,
                            "arguments": arguments,
                            "sources": sources,
                            "output_path": str(output_path),
                        }
                    )
                )
                artifacts: list[tuple[str, Path, str]]
                if operation.name == "manufacturing.check":
                    output_path = temporary / "manufacturing.json"
                    output_path.write_text(
                        json.dumps(
                            {
                                "source_revision": request.source_revision,
                                "sources": conversions,
                                **evidence,
                            }
                        ),
                        encoding="utf-8",
                    )
                    artifacts = [("artifact_id", output_path, "application/json")]
                else:
                    # Preserve all referenced context explicitly: rebuilding selected parts can depend on consumed tools and prior imports.
                    dependencies = sorted(referenced_artifacts(document))
                    authority_ids = {item["source_artifact_id"] for item in conversions}
                    files = []
                    for identity in dependencies:
                        path = self.artifact(request.workspace_id, identity)
                        files.append(
                            (
                                f"sources/{identity}{path.suffix}",
                                path,
                                "selected_authority"
                                if identity in authority_ids
                                else "revision_dependency_or_context",
                            )
                        )
                    media_type = {
                        "stl": "model/stl",
                        "3mf": "model/3mf",
                        "glb": "model/gltf-binary",
                        "step": "model/step",
                        "hybrid": "application/zip",
                    }[str(format)]
                    if format != "hybrid":
                        files.append((output_path.name, output_path, "requested_output"))
                    manifest = {
                        "schema_version": 1,
                        "workspace_id": request.workspace_id,
                        "source_revision": request.source_revision,
                        "object_ids": selected_ids,
                        "sources": conversions,
                        "dependency_artifact_ids": dependencies,
                        "measurements": evidence,
                        "arguments": arguments,
                        "scope": "selected geometry plus all managed revision dependencies/context; not an automatic workspace restore",
                    }
                    manifest_path, package = build_package(temporary, manifest, document, files)
                    artifacts = [
                        ("artifact_id", package if format == "hybrid" else output_path, media_type),
                        ("manifest_artifact_id", manifest_path, "application/json"),
                        ("package_artifact_id", package, "application/zip"),
                    ]
            except (
                OccBackendFailure,
                OpenVDBBackendFailure,
                delivery_adapter.DeliveryFailure,
                OSError,
                ValueError,
            ) as exc:
                raise EngineError("backend_failure", str(exc), operation.id) from exc
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {
                    operation.id: {
                        "measurements": evidence,
                        "arguments": arguments,
                        "sources": conversions,
                    }
                },
            }
            return self._commit_evidence(
                request.workspace_id,
                request.source_revision,
                key,
                digest,
                operation.id,
                result,
                artifacts,
            )

    def _run_optimization(
        self,
        request: AnalysisRequest,
        arguments: SweepArguments | MinimizeArguments,
        *,
        cancelled: Any,
        job: tuple[str, str] | None,
    ) -> dict[str, Any]:
        """Evaluate parameterized design candidates in isolated revision copies."""
        operation = request.operation
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments.model_dump(mode="json")
        digest = self._fingerprint({"action": "optimization", **payload})
        key = "optimization:" + request.idempotency_key
        with self._connect() as connection:
            prior = self._prior(connection, request.workspace_id, key, digest)
            if prior is not None:
                return prior

        document = self.revision(request.workspace_id, request.source_revision)["document"]
        object_by_id = {item["id"]: item for item in document["objects"]}
        selected_object = object_by_id.get(arguments.object_id)
        if selected_object is None:
            raise EngineError("not_found", "Optimization object must exist in the pinned revision")
        if selected_object["representation"] != "opencascade_brep":
            raise EngineError(
                "unsupported_representation", "Optimization requires authoritative CAD geometry"
            )

        definitions = document.get("parameter_definitions", {})
        design_variables = cast(list[SweepVariable | ContinuousVariable], arguments.variables)
        for variable in design_variables:
            definition = definitions.get(variable.name)
            if definition is None:
                raise EngineError(
                    "invalid_input", f"Optimization parameter {variable.name!r} is not defined"
                )
            if definition.get("expression") is not None:
                raise EngineError(
                    "invalid_input",
                    f"Optimization parameter {variable.name!r} must be an independent value",
                )
            if definition.get("unit") != variable.unit:
                raise EngineError(
                    "invalid_input",
                    f"Optimization parameter {variable.name!r} must use {definition.get('unit')}",
                )

        analysis = arguments.analysis
        analysis_definition = OPERATIONS.get((analysis.name, 1))
        if analysis_definition is None:
            raise EngineError("unsupported_operation", "Analysis operation is unavailable")
        try:
            analysis_arguments = analysis_definition.input_model.model_validate(
                analysis.arguments
            ).model_dump(mode="json")
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        if analysis_arguments["object_id"] != arguments.object_id:
            raise EngineError("invalid_input", "Analysis and optimization object_id must match")
        verification = analysis_arguments.get("verification")
        if not verification or not verification.get("mesh_sizes_mm"):
            raise EngineError(
                "invalid_input", "Optimization requires an explicit mesh-refinement study"
            )
        if analysis.name == "analysis.fluid_internal" and analysis_arguments.get("transient"):
            if not verification.get("time_step_refinement_factors"):
                raise EngineError(
                    "invalid_input",
                    "Transient optimization requires spatial and time-step refinement",
                )
        declared_quantities = {item["name"] for item in verification["quantities"]}
        requested_quantities = {
            arguments.objective.quantity,
            *(item.quantity for item in arguments.constraints),
        }
        if not requested_quantities <= declared_quantities:
            missing = sorted(requested_quantities - declared_quantities)
            raise EngineError(
                "invalid_input", f"Optimization responses require verified quantities: {missing}"
            )
        quantity_units = {item["name"]: item["unit"] for item in verification["quantities"]}
        for constraint in arguments.constraints:
            expected_unit = quantity_units[constraint.quantity]
            if constraint.unit != expected_unit:
                raise EngineError(
                    "invalid_input",
                    f"Constraint {constraint.quantity!r} must use {expected_unit}",
                )

        output_directory = Path(tempfile.mkdtemp(prefix="ugde-optimization-"))
        output_artifacts: list[tuple[str, Path, str]] = []
        candidate_count = 0

        def evaluate_candidate(values: dict[str, float]) -> dict[str, Any]:
            nonlocal candidate_count
            if cancelled is not None and cancelled():
                raise optimization_adapter.OptimizationCancelled("Optimization job cancelled")
            candidate_count += 1
            index = candidate_count
            record: dict[str, Any] = {
                "candidate": index,
                "parameters": {
                    variable.name: {"value": values[variable.name], "unit": variable.unit}
                    for variable in arguments.variables
                },
                "status": "failed",
                "adequacy": "not_evaluated",
                "feasible": False,
                "quantities": {},
            }
            with tempfile.TemporaryDirectory(prefix="ugde-candidate-") as candidate_root:
                staged, _known_artifacts = self._staged_copy(Path(candidate_root) / "engine")
                main_revision = staged.workspace(request.workspace_id)["main_revision"]
                fork_request = ExecuteRequest.model_validate(
                    {
                        "workspace_id": request.workspace_id,
                        "source_revision": request.source_revision,
                        "target_pointer": "main",
                        "expected_revision": main_revision,
                        "idempotency_key": f"opt-fork-{index}",
                        "operations": [
                            {
                                "id": "create-candidate",
                                "name": "revision.fork",
                                "version": 1,
                                "arguments": {"pointer": "optimization_candidate"},
                            }
                        ],
                    }
                )
                staged.execute(fork_request)
                candidate_revision = request.source_revision
                set_operations = [
                    {
                        "id": f"set_{index}_{position}",
                        "name": "document.set_parameter",
                        "version": 1,
                        "arguments": {
                            "name": variable.name,
                            "definition": {"value": values[variable.name], "unit": variable.unit},
                        },
                    }
                    for position, variable in enumerate(design_variables)
                ]
                mutation = ExecuteRequest.model_validate(
                    {
                        "workspace_id": request.workspace_id,
                        "source_revision": candidate_revision,
                        "target_pointer": "optimization_candidate",
                        "expected_revision": candidate_revision,
                        "idempotency_key": f"opt-candidate-{index}",
                        "operations": set_operations,
                    }
                )
                changed = staged.execute(mutation)
                candidate_revision = changed["result_revision"]
                candidate_analysis = AnalysisRequest.model_validate(
                    {
                        "workspace_id": request.workspace_id,
                        "source_revision": candidate_revision,
                        "idempotency_key": f"opt-analysis-{index}",
                        "operation": {
                            "id": "candidate-analysis",
                            "name": analysis.name,
                            "version": 1,
                            "arguments": analysis_arguments,
                        },
                    }
                )
                result = staged.analyze(candidate_analysis, _cancelled=cancelled)
                if result.get("error", {}).get("code") == "job_cancelled":
                    raise optimization_adapter.OptimizationCancelled("Optimization job cancelled")
                record["analysis_status"] = result["status"]
                analysis_output = result.get("outputs", {}).get("candidate-analysis", {})
                measurements = analysis_output.get("measurements", {})
                record["analysis_execution_id"] = result.get("execution_id")
                record["adequacy"] = measurements.get("solution_adequacy", "not_evaluated")
                record["mesh_adequacy"] = measurements.get("mesh_adequacy", "not_evaluated")
                record["temporal_adequacy"] = measurements.get("temporal_adequacy", "not_evaluated")
                record["quantities"] = measurements.get("quantities", {})
                if result["status"] != "succeeded":
                    record["error"] = result.get("error", {}).get("message", "Analysis failed")
                else:
                    record["status"] = "succeeded"
                    checks = []
                    for constraint in arguments.constraints:
                        measurement = record["quantities"].get(constraint.quantity, {}).get("value")
                        passed = isinstance(measurement, (int, float))
                        if passed and constraint.minimum is not None:
                            passed = measurement >= constraint.minimum
                        if passed and constraint.maximum is not None:
                            passed = measurement <= constraint.maximum
                        checks.append(
                            {
                                "quantity": constraint.quantity,
                                "unit": constraint.unit,
                                "value": measurement,
                                "minimum": constraint.minimum,
                                "maximum": constraint.maximum,
                                "status": "pass" if passed else "fail",
                            }
                        )
                    record["constraints"] = checks
                    record["feasible"] = record["adequacy"] == "pass" and all(
                        item["status"] == "pass" for item in checks
                    )
                package_id = analysis_output.get("package_artifact_id") or analysis_output.get(
                    "diagnostic_artifact_id"
                )
                if package_id:
                    package_path = output_directory / f"candidate_{index:03d}_analysis.zip"
                    shutil.copyfile(staged.artifact(request.workspace_id, package_id), package_path)
                    output_artifacts.append(
                        (
                            f"candidate_{index:03d}_analysis_artifact_id",
                            package_path,
                            "application/zip",
                        )
                    )
            if cancelled is not None and cancelled():
                raise optimization_adapter.OptimizationCancelled("Optimization job cancelled")
            return record

        try:
            if operation.name == "optimization.sweep":
                assert isinstance(arguments, SweepArguments)
                mode = "sweep"
            else:
                assert isinstance(arguments, MinimizeArguments)
                mode = "minimize"
            candidates, driver = optimization_adapter._run_problem(
                arguments, design_variables, evaluate_candidate, mode=mode
            )
            successful = [item for item in candidates if item.get("feasible")]
            reverse = arguments.objective.direction == "maximize"
            successful.sort(
                key=lambda item: float(item["quantities"][arguments.objective.quantity]["value"]),
                reverse=reverse,
            )
            report: dict[str, Any] = {
                "status": "completed",
                "mode": mode,
                "driver": driver,
                "backend_versions": optimization_adapter.versions(),
                "source_revision": request.source_revision,
                "object_id": arguments.object_id,
                "objective": arguments.objective.model_dump(mode="json"),
                "constraints": [item.model_dump(mode="json") for item in arguments.constraints],
                "evaluations": candidates,
                "selected_candidate": None,
                "optimization_status": "no_feasible_candidate",
                "best_candidate_confirmed": False,
            }
            if successful:
                proposed = successful[0]
                confirmation = evaluate_candidate(
                    {
                        variable.name: proposed["parameters"][variable.name]["value"]
                        for variable in design_variables
                    }
                )
                quantity_spec = next(
                    item
                    for item in verification["quantities"]
                    if item["name"] == arguments.objective.quantity
                )
                coarse = float(proposed["quantities"][arguments.objective.quantity]["value"])
                fine = (
                    confirmation.get("quantities", {})
                    .get(arguments.objective.quantity, {})
                    .get("value")
                )
                stable = isinstance(fine, (int, float)) and abs(float(fine) - coarse) <= (
                    quantity_spec["absolute_tolerance"]
                    + quantity_spec["relative_tolerance"] * max(abs(float(fine)), abs(coarse))
                )
                report["confirmation"] = {**confirmation, "objective_stable": stable}
                if confirmation.get("feasible") and stable:
                    report["selected_candidate"] = confirmation["parameters"]
                    report["optimization_status"] = "best_candidate_confirmed"
                    report["best_candidate_confirmed"] = True
                else:
                    report["optimization_status"] = "candidate_confirmation_failed"
            report_path = output_directory / "optimization_report.json"
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            output_artifacts.append(("report_artifact_id", report_path, "application/json"))
            total_bytes = sum(path.stat().st_size for _, path, _ in output_artifacts)
            if total_bytes > 256 * 1024 * 1024:
                raise EngineError("resource_limit", "Optimization evidence exceeds 256 MiB")
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {
                    operation.id: {
                        "measurements": report,
                        "object_id": arguments.object_id,
                        "source_artifact_id": selected_object["native_artifact_id"],
                    }
                },
            }
            return self._commit_evidence(
                request.workspace_id,
                request.source_revision,
                key,
                digest,
                operation.id,
                result,
                output_artifacts,
                job=job,
            )
        finally:
            shutil.rmtree(output_directory, ignore_errors=True)

    def _run_adjoint_optimization(
        self,
        request: AnalysisRequest,
        arguments: AdjointArguments,
        *,
        cancelled: Any,
        job: tuple[str, str],
    ) -> dict[str, Any]:
        """Run SU2's native FFD discrete adjoint through the existing OpenMDAO driver."""
        operation = request.operation
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments.model_dump(mode="json")
        digest = self._fingerprint({"action": "optimization.adjoint", **payload})
        key = "optimization:" + request.idempotency_key
        with self._connect() as connection:
            prior = self._prior(connection, request.workspace_id, key, digest)
            if prior is not None:
                return prior

        document = self.revision(request.workspace_id, request.source_revision)["document"]
        object_by_id = {item["id"]: item for item in document["objects"]}
        selected_object = object_by_id.get(arguments.object_id)
        if selected_object is None:
            raise EngineError("not_found", "Optimization object must exist in the pinned revision")
        if selected_object["representation"] != "opencascade_brep":
            raise EngineError(
                "unsupported_representation", "SU2 FFD optimization requires source CAD geometry"
            )
        try:
            fluid_arguments = FluidArguments.model_validate(
                arguments.analysis.arguments
            ).model_dump(mode="json")
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        if fluid_arguments["object_id"] != arguments.object_id:
            raise EngineError("invalid_input", "Analysis and optimization object_id must match")
        if (
            fluid_arguments["transient"] is not None
            or fluid_arguments["turbulence_model"] != "none"
        ):
            raise EngineError(
                "unsupported_operation",
                "SU2 discrete adjoints are qualified here only for steady laminar internal flow",
                operation.id,
            )
        if any(region.get("velocity_profile") for region in fluid_arguments["regions"]):
            raise EngineError(
                "unsupported_operation",
                "Inlet-profile adjoint derivatives are not qualified",
                operation.id,
            )
        verification = fluid_arguments.get("verification")
        mesh_sizes = verification.get("mesh_sizes_mm") if verification else None
        if not mesh_sizes or len(mesh_sizes) < 3:
            raise EngineError(
                "invalid_input",
                "Adjoint optimization requires at least three decreasing mesh sizes",
            )
        requested_fluid_arguments = dict(fluid_arguments)
        fluid_arguments["size_mm"] = mesh_sizes[-1]

        output_directory = Path(tempfile.mkdtemp(prefix="ugde-adjoint-optimization-"))
        candidate_count = 0
        candidate_runs: dict[int, Path] = {}
        response_names = [
            arguments.objective.quantity,
            *(item.quantity for item in arguments.constraints),
        ]

        def check_cancelled() -> None:
            if cancelled is not None and cancelled():
                raise optimization_adapter.OptimizationCancelled("Optimization job cancelled")

        def call_worker(
            analysis_arguments: dict[str, Any],
            values: dict[str, float],
            *,
            compute_gradient: bool,
            label: str,
            export_editable_shape: bool = False,
        ) -> tuple[dict[str, Any], Path]:
            check_cancelled()
            run_directory = output_directory / label
            run_directory.mkdir()
            shutil.copyfile(
                self.artifact(request.workspace_id, selected_object["native_artifact_id"]),
                run_directory / "source.step",
            )
            worker_arguments = {
                "object_id": arguments.object_id,
                "analysis": analysis_arguments,
                "objective": arguments.objective.model_dump(mode="json"),
                "constraints": [item.model_dump(mode="json") for item in arguments.constraints],
                "max_evaluations": arguments.max_evaluations,
                "ffd_box": arguments.ffd_box.model_dump(mode="json"),
                "variables": [item.model_dump(mode="json") for item in arguments.variables],
                "values": values,
                "compute_gradient": compute_gradient,
                "export_editable_shape": export_editable_shape,
            }
            (run_directory / "request.json").write_text(
                json.dumps({"name": "optimization.adjoint", "arguments": worker_arguments}),
                encoding="utf-8",
            )
            try:
                report = analysis_adapter.run_adjoint(
                    run_directory, cancelled=cancelled, job_id=job[0]
                )
            except analysis_adapter.AnalysisCancelled as exc:
                raise optimization_adapter.OptimizationCancelled(str(exc)) from exc
            except analysis_adapter.AnalysisFailure as exc:
                report = {"execution": "failed", "error": str(exc), "stage": exc.stage}
            return report, run_directory

        def preserve_small_evidence(directory: Path) -> None:
            keep = {
                "adjoint.cfg",
                "adjoint.log",
                "analysis.cfg",
                "ffd_deform.cfg",
                "ffd_deform.log",
                "ffd_setup.cfg",
                "ffd_setup.log",
                "flow_restart.dat",
                "history.csv",
                "history_adjoint.csv",
                "of_grad",
                "projection.cfg",
                "projection.log",
                "report.json",
                "runtime.json",
                "solver.log",
                "solution_adj_cd.dat",
                "solution_flow.dat",
                "worker.log",
                "failure.json",
                "request.json",
                "source.step",
                "mesh.msh",
                "mesh.su2",
                "mesh_ffd.su2",
                "regions.json",
                "os-packages.txt",
                "optimized_surface.stl",
            }
            for path in directory.iterdir():
                if path.is_dir():
                    if path.name != "worker_source":
                        shutil.rmtree(path, ignore_errors=True)
                elif path.name not in keep and not path.name.startswith(
                    (
                        "adjoint_",
                        "projection_",
                        "history_adjoint_",
                        "solution_adj_",
                        "restart_adj_",
                        "of_grad",
                    )
                ):
                    path.unlink(missing_ok=True)

        def evaluate(values: dict[str, float]) -> dict[str, Any]:
            nonlocal candidate_count
            candidate_count += 1
            index = candidate_count
            parameters = {
                variable.name: {"value": values[variable.name], "unit": "m"}
                for variable in arguments.variables
            }
            try:
                report, run_directory = call_worker(
                    fluid_arguments,
                    values,
                    compute_gradient=True,
                    label=f"candidate_{index:03d}",
                )
                candidate_runs[index] = run_directory
                preserve_small_evidence(run_directory)
                flow = report.get("flow", {})
                quality = report.get("mesh_quality") == "pass"
                converged = flow.get("convergence") == "converged"
                conserved = flow.get("conservation", {}).get("status") == "pass"
                response_quantities = report.get("quantities", {})
                gradients = report.get("gradients", {})
                constraints_satisfied = True
                gradient_valid = (
                    all(
                        isinstance(gradients.get(quantity, {}).get(variable.name), (int, float))
                        and math.isfinite(gradients[quantity][variable.name])
                        for quantity in response_names
                        for variable in arguments.variables
                    )
                    and report.get("adjoint_convergence", {}).get("status") == "converged"
                )
                failures = []
                if report.get("execution") != "succeeded":
                    failures.append(report.get("error", "worker did not succeed"))
                if not quality:
                    failures.append("mesh quality did not pass")
                if not converged:
                    failures.append(
                        "flow did not meet its residual target "
                        f"(final={flow.get('final_log10_pressure_residual')}, "
                        f"target={flow.get('residual_target_log10')})"
                    )
                if not conserved:
                    balance = flow.get("conservation", {})
                    failures.append(
                        "mass conservation did not pass "
                        f"(relative imbalance={balance.get('relative_imbalance')}, "
                        f"tolerance={balance.get('relative_tolerance')})"
                    )
                if any(
                    not isinstance(response_quantities.get(quantity, {}).get("value"), (int, float))
                    or not math.isfinite(response_quantities[quantity]["value"])
                    for quantity in response_names
                ):
                    failures.append(
                        "one or more requested force or moment coefficients are missing or nonfinite"
                    )
                if not gradient_valid:
                    failures.append("converged finite adjoint gradients are missing")
                for constraint in arguments.constraints:
                    response = response_quantities.get(constraint.quantity, {}).get("value")
                    if not isinstance(response, (int, float)) or not math.isfinite(response):
                        continue
                    if constraint.minimum is not None and response < constraint.minimum:
                        constraints_satisfied = False
                        failures.append(
                            f"{constraint.quantity} is below its minimum {constraint.minimum}"
                        )
                    if constraint.maximum is not None and response > constraint.maximum:
                        constraints_satisfied = False
                        failures.append(
                            f"{constraint.quantity} is above its maximum {constraint.maximum}"
                        )
                status = (
                    "succeeded"
                    if report.get("execution") == "succeeded"
                    and quality
                    and converged
                    and conserved
                    and gradient_valid
                    and constraints_satisfied
                    and all(
                        isinstance(response_quantities.get(quantity, {}).get("value"), (int, float))
                        and math.isfinite(response_quantities[quantity]["value"])
                        for quantity in response_names
                    )
                    else "failed"
                )
                candidate = {
                    "candidate": index,
                    "parameters": parameters,
                    "status": status,
                    "adequacy": "pass" if status == "succeeded" else "not_evaluated",
                    "mesh_adequacy": "not_evaluated",
                    "feasible": status == "succeeded",
                    "constraints_satisfied": constraints_satisfied,
                    "quantities": response_quantities if status == "succeeded" else {},
                    "gradients": report.get("gradients", {}),
                    "gradient_source": report.get("gradient_source"),
                    "convergence": flow.get("convergence", "not_evaluated"),
                    "mesh_quality": report.get("mesh_quality", "not_evaluated"),
                    "conservation": flow.get("conservation", {}).get("status", "not_evaluated"),
                }
                if status != "succeeded":
                    candidate["error"] = "; ".join(failures) or "SU2 candidate is infeasible"
                return candidate
            except optimization_adapter.OptimizationCancelled:
                raise
            except Exception as exc:
                return {
                    "candidate": index,
                    "parameters": parameters,
                    "status": "failed",
                    "adequacy": "not_evaluated",
                    "mesh_adequacy": "not_evaluated",
                    "feasible": False,
                    "quantities": {},
                    "gradients": {},
                    "error": str(exc),
                }

        try:
            candidates, driver = optimization_adapter._run_problem(
                arguments, list(arguments.variables), evaluate, mode="adjoint"
            )
            successful = [item for item in candidates if item.get("feasible")]
            reverse = arguments.objective.direction == "maximize"
            successful.sort(
                key=lambda item: float(item["quantities"][arguments.objective.quantity]["value"]),
                reverse=reverse,
            )
            report: dict[str, Any] = {
                "status": "completed",
                "mode": "su2_discrete_adjoint_shape_optimization",
                "driver": driver,
                "backend_versions": {
                    **optimization_adapter.versions(),
                    "su2": "8.5.0",
                    "derivative": "SU2_CFD_AD+SU2_DOT_AD",
                },
                "source_revision": request.source_revision,
                "object_id": arguments.object_id,
                "source_artifact_id": selected_object["native_artifact_id"],
                "analysis": {
                    "name": "analysis.fluid_internal",
                    "arguments": requested_fluid_arguments,
                },
                "objective": arguments.objective.model_dump(mode="json"),
                "geometry_parameterization": {
                    "method": "SU2 free-form deformation control points in solver-mesh space",
                    "ffd_box": arguments.ffd_box.model_dump(mode="json"),
                    "variables": [item.model_dump(mode="json") for item in arguments.variables],
                    "source_cad_mutated": False,
                },
                "response_quantities": response_names,
                "derivative_qualification": (
                    "native_fixture_qualified_for_DRAG_only"
                    if set(response_names) == {"DRAG"}
                    else "additional_force_moment_responses_are_not_individually_gradient_qualified"
                ),
                "mesh_refinement": {"requested_sizes_mm": mesh_sizes, "levels": []},
                "evaluations": candidates,
                "selected_candidate": None,
                "optimization_status": "no_feasible_candidate",
                "best_candidate_confirmed": False,
            }
            if successful:
                proposed = successful[0]
                values = {
                    variable.name: float(proposed["parameters"][variable.name]["value"])
                    for variable in arguments.variables
                }
                refinement_levels = []
                final_run_directory: Path | None = None
                constraints_pass_all_meshes = True
                for index, size in enumerate(mesh_sizes):
                    level_arguments = dict(fluid_arguments)
                    level_arguments["size_mm"] = size
                    level, level_directory = call_worker(
                        level_arguments,
                        values,
                        compute_gradient=False,
                        label=f"confirmation_{index:03d}",
                        export_editable_shape=index == len(mesh_sizes) - 1,
                    )
                    flow = level.get("flow", {})
                    objective = level.get("objective", {})
                    objective_value = objective.get("value")
                    level_quantities = level.get("quantities", {})
                    quantities_valid = all(
                        isinstance(level_quantities.get(quantity, {}).get("value"), (int, float))
                        and math.isfinite(level_quantities[quantity]["value"])
                        for quantity in response_names
                    )
                    level_constraints_pass = quantities_valid and all(
                        (
                            constraint.minimum is None
                            or level_quantities[constraint.quantity]["value"] >= constraint.minimum
                        )
                        and (
                            constraint.maximum is None
                            or level_quantities[constraint.quantity]["value"] <= constraint.maximum
                        )
                        for constraint in arguments.constraints
                    )
                    constraints_pass_all_meshes &= level_constraints_pass
                    if (
                        level.get("execution") != "succeeded"
                        or level.get("mesh_quality") != "pass"
                        or flow.get("convergence") != "converged"
                        or flow.get("conservation", {}).get("status") != "pass"
                        or not isinstance(objective_value, (int, float))
                        or not math.isfinite(objective_value)
                        or not quantities_valid
                        or not level_constraints_pass
                    ):
                        refinement_levels.append(
                            {
                                "size_mm": size,
                                "status": "failed",
                                "error": level.get("error", "SU2 confirmation did not converge"),
                            }
                        )
                        preserve_small_evidence(level_directory)
                        continue
                    refinement_levels.append(
                        {
                            "size_mm": size,
                            "status": "succeeded",
                            "objective_quantity": arguments.objective.quantity,
                            "objective_value": float(objective_value),
                            "response_quantities": level_quantities,
                            "constraints_satisfied": level_constraints_pass,
                            "convergence": flow["convergence"],
                            "conservation": flow.get("conservation", {}),
                            "mesh_quality": level["mesh_quality"],
                            "node_count": level.get("mesh", {}).get("node_count"),
                            "element_count": level.get("mesh", {}).get("element_count"),
                            "evidence_directory": level_directory.name,
                        }
                    )
                    if index == len(mesh_sizes) - 1:
                        final_run_directory = level_directory
                report["mesh_refinement"]["levels"] = refinement_levels
                confirmed_values: list[float] = [
                    float(level["objective_value"])
                    for level in refinement_levels
                    if level.get("status") == "succeeded"
                ]
                if len(confirmed_values) == len(mesh_sizes):
                    values_by_quantity = {
                        quantity: [
                            float(level["response_quantities"][quantity]["value"])
                            for level in refinement_levels
                        ]
                        for quantity in response_names
                    }
                    changes_by_quantity = {
                        quantity: [
                            abs(fine - coarse) / max(abs(fine), abs(coarse), 1e-12)
                            for coarse, fine in zip(values, values[1:], strict=False)
                        ]
                        for quantity, values in values_by_quantity.items()
                    }
                    relative_changes = changes_by_quantity[arguments.objective.quantity]
                    proposed_value = float(
                        proposed["quantities"][arguments.objective.quantity]["value"]
                    )
                    confirmation_change = abs(confirmed_values[-1] - proposed_value) / max(
                        abs(confirmed_values[-1]), abs(proposed_value), 1e-12
                    )
                    mesh_adequacy = (
                        "pass"
                        if all(
                            change <= arguments.mesh_refinement_relative_tolerance
                            for changes in changes_by_quantity.values()
                            for change in changes
                        )
                        and constraints_pass_all_meshes
                        else "fail"
                    )
                    stable = confirmation_change <= arguments.mesh_refinement_relative_tolerance
                    report["mesh_refinement"].update(
                        relative_changes=relative_changes,
                        relative_changes_by_quantity=changes_by_quantity,
                        relative_tolerance=arguments.mesh_refinement_relative_tolerance,
                        adequacy=mesh_adequacy,
                    )
                    confirmation = {
                        **proposed,
                        "parameters": proposed["parameters"],
                        "objective_quantity": arguments.objective.quantity,
                        "objective_value_by_mesh": confirmed_values,
                        "objective_stable": stable,
                        "mesh_adequacy": mesh_adequacy,
                    }
                    if arguments.objective.quantity == "DRAG":
                        confirmation["drag_coefficient_by_mesh"] = confirmed_values
                    report["confirmation"] = confirmation
                    if mesh_adequacy == "pass" and stable and final_run_directory is not None:
                        report["selected_candidate"] = proposed["parameters"]
                        report["optimization_status"] = "best_candidate_confirmed"
                        report["best_candidate_confirmed"] = True
                        report["optimized_mesh_file"] = "mesh.su2"
                    else:
                        report["optimization_status"] = "candidate_confirmation_failed"
                    best_run = candidate_runs.get(proposed["candidate"])
                    if best_run is not None:
                        for source in best_run.iterdir():
                            if source.is_file() and source.name.startswith(
                                (
                                    "analysis.cfg",
                                    "adjoint_",
                                    "ffd_deform.",
                                    "ffd_setup.",
                                    "of_grad",
                                    "projection_",
                                    "runtime.json",
                                    "solver.log",
                                    "history_adjoint_",
                                    "solution_adj_",
                                )
                            ):
                                destination_name = (
                                    "selected_of_grad"
                                    if source.name == "of_grad_cd"
                                    else f"selected_{source.name}"
                                )
                                destination = output_directory / destination_name
                                shutil.copyfile(source, destination)
                                report.setdefault("gradient_evidence_files", []).append(
                                    destination.name
                                )
                    if final_run_directory is not None and report["best_candidate_confirmed"]:
                        for filename, output_name in (
                            ("mesh.su2", "optimized_fluid_mesh.su2"),
                            ("mesh_design.su2", "optimized_fluid_mesh_design.su2"),
                            ("results.vtu", "optimized_flow.vtu"),
                            ("solver.log", "confirmation_solver.log"),
                            ("analysis.cfg", "confirmation_analysis.cfg"),
                            ("ffd_setup.cfg", "confirmation_ffd_setup.cfg"),
                            ("ffd_deform.cfg", "confirmation_ffd_deform.cfg"),
                            ("ffd_setup.log", "confirmation_ffd_setup.log"),
                            ("ffd_deform.log", "confirmation_ffd_deform.log"),
                            ("optimized_surface.stl", "optimized_surface.stl"),
                            ("report.json", "confirmation_worker_report.json"),
                        ):
                            source = final_run_directory / filename
                            if source.is_file():
                                shutil.copyfile(source, output_directory / output_name)
                else:
                    report["optimization_status"] = "candidate_confirmation_failed"

            optimized_surface = output_directory / "optimized_surface.stl"
            if report.get("best_candidate_confirmed") and optimized_surface.is_file():
                try:
                    shape_step = output_directory / "optimized_shape.step"
                    shape_preview = output_directory / "optimized_shape_preview.stl"
                    shape_measurements = create_solid(
                        "cad_mesh_to_step",
                        {"source_stl_path": str(optimized_surface)},
                        shape_step,
                        shape_preview,
                    )
                    report["shape_transfer"] = {
                        "status": "succeeded",
                        "representation": "faceted_step_brep",
                        "source": "confirmed deformed SU2 fluid-domain boundary",
                        "solid_count": shape_measurements["solid_count"],
                        "volume_mm3": shape_measurements["volume_mm3"],
                        "bounds_mm": shape_measurements["bounds_mm"],
                        "editable_faces": "triangulated; no parametric feature history",
                        "file": "optimized_shape.step",
                    }
                except (OccBackendFailure, InvalidGeometry, EmptyResult) as exc:
                    report["shape_transfer"] = {
                        "status": "failed",
                        "representation": "faceted_step_brep",
                        "reason": str(exc),
                    }
            elif report.get("best_candidate_confirmed"):
                report["shape_transfer"] = {
                    "status": "failed",
                    "representation": "faceted_step_brep",
                    "reason": "The confirmed SU2 run produced no deformed surface mesh",
                }

            report_path = output_directory / "optimization_report.json"
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            files = [
                (path.relative_to(output_directory).as_posix(), path, "adjoint_input_or_evidence")
                for path in sorted(output_directory.rglob("*"))
                if path.is_file()
            ]
            try:
                _, package = build_package(
                    output_directory,
                    {"source_revision": request.source_revision, "measurements": report},
                    document,
                    files,
                )
            except ValueError as exc:
                raise EngineError("resource_limit", str(exc), operation.id) from exc
            output_artifacts: list[tuple[str, Path, str]] = [
                ("report_artifact_id", report_path, "application/json"),
                ("package_artifact_id", package, "application/zip"),
            ]
            artifact_files = {
                "optimized_fluid_mesh.su2": ("optimized_mesh_artifact_id", "application/x-su2"),
                "optimized_fluid_mesh_design.su2": (
                    "optimized_mesh_design_artifact_id",
                    "application/x-su2",
                ),
                "optimized_flow.vtu": ("optimized_flow_artifact_id", "application/vnd.vtk.vtu"),
                "optimized_surface.stl": (
                    "optimized_surface_artifact_id",
                    "model/stl",
                ),
                "optimized_shape.step": (
                    "optimized_shape_step_artifact_id",
                    "application/step",
                ),
                "optimized_shape_preview.stl": (
                    "optimized_shape_preview_artifact_id",
                    "model/stl",
                ),
                "confirmation_solver.log": ("confirmation_log_artifact_id", "text/plain"),
                "confirmation_analysis.cfg": ("confirmation_input_artifact_id", "text/plain"),
                "confirmation_ffd_setup.cfg": ("confirmation_ffd_setup_artifact_id", "text/plain"),
                "confirmation_ffd_deform.cfg": (
                    "confirmation_ffd_deform_artifact_id",
                    "text/plain",
                ),
                "confirmation_ffd_setup.log": (
                    "confirmation_ffd_setup_log_artifact_id",
                    "text/plain",
                ),
                "confirmation_ffd_deform.log": (
                    "confirmation_ffd_deform_log_artifact_id",
                    "text/plain",
                ),
                "confirmation_worker_report.json": (
                    "confirmation_worker_report_artifact_id",
                    "application/json",
                ),
                "selected_analysis.cfg": ("adjoint_flow_input_artifact_id", "text/plain"),
                "selected_adjoint.cfg": ("adjoint_input_artifact_id", "text/plain"),
                "selected_adjoint.log": ("adjoint_log_artifact_id", "text/plain"),
                "selected_ffd_setup.cfg": ("adjoint_ffd_setup_artifact_id", "text/plain"),
                "selected_ffd_deform.cfg": ("adjoint_ffd_deform_artifact_id", "text/plain"),
                "selected_ffd_setup.log": ("adjoint_ffd_setup_log_artifact_id", "text/plain"),
                "selected_ffd_deform.log": ("adjoint_ffd_deform_log_artifact_id", "text/plain"),
                "selected_of_grad": ("gradient_artifact_id", "text/plain"),
                "selected_projection.cfg": ("gradient_input_artifact_id", "text/plain"),
                "selected_projection.log": ("gradient_log_artifact_id", "text/plain"),
                "selected_runtime.json": ("adjoint_runtime_artifact_id", "application/json"),
                "selected_solver.log": ("adjoint_flow_log_artifact_id", "text/plain"),
            }
            for evidence_name in report.get("gradient_evidence_files", []):
                evidence_path = Path(evidence_name)
                if (output_directory / evidence_name).is_file():
                    media_type = {
                        ".cfg": "text/plain",
                        ".log": "text/plain",
                        ".json": "application/json",
                    }.get(evidence_path.suffix, "application/octet-stream")
                    artifact_files[evidence_name] = (
                        evidence_path.stem + "_artifact_id",
                        media_type,
                    )
            for filename, (label, media_type) in artifact_files.items():
                path = output_directory / filename
                if path.is_file():
                    output_artifacts.append((label, path, media_type))
            total_bytes = sum(path.stat().st_size for _, path, _ in output_artifacts)
            if total_bytes > 256 * 1024 * 1024:
                raise EngineError("resource_limit", "Adjoint evidence exceeds 256 MiB")
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {
                    operation.id: {
                        "measurements": report,
                        "object_id": arguments.object_id,
                        "source_artifact_id": selected_object["native_artifact_id"],
                    }
                },
            }
            return self._commit_evidence(
                request.workspace_id,
                request.source_revision,
                key,
                digest,
                operation.id,
                result,
                output_artifacts,
                job=job,
            )
        finally:
            shutil.rmtree(output_directory, ignore_errors=True)

    def _run_topology_optimization(
        self,
        request: AnalysisRequest,
        arguments: TopologyArguments,
        *,
        cancelled: Any,
        job: tuple[str, str],
    ) -> dict[str, Any]:
        """Run pyMOTO SIMP, then sew its threshold surface into a faceted STEP B-Rep."""
        operation = request.operation
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments.model_dump(mode="json")
        digest = self._fingerprint({"action": "optimization.topology", **payload})
        key = "optimization:" + request.idempotency_key
        with self._connect() as connection:
            prior = self._prior(connection, request.workspace_id, key, digest)
            if prior is not None:
                return prior

        document = self.revision(request.workspace_id, request.source_revision)["document"]
        selected_object = next(
            (item for item in document["objects"] if item["id"] == arguments.object_id), None
        )
        if selected_object is None:
            raise EngineError("not_found", "Topology object must exist in the pinned revision")
        if selected_object["representation"] != "opencascade_brep":
            raise EngineError(
                "unsupported_representation", "Topology optimization requires authoritative CAD"
            )
        try:
            analysis_arguments = StructuralArguments.model_validate(arguments.analysis.arguments)
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        if analysis_arguments.object_id != arguments.object_id:
            raise EngineError("invalid_input", "Analysis and optimization object_id must match")

        output_directory = Path(tempfile.mkdtemp(prefix="ugde-topology-optimization-"))
        try:
            if cancelled is not None and cancelled():
                raise EngineError(
                    "job_cancelled", "Topology optimization job cancelled", operation.id
                )
            source_step = output_directory / "source.step"
            source_stl = output_directory / "source_mesh.stl"
            shutil.copyfile(
                self.artifact(request.workspace_id, selected_object["native_artifact_id"]),
                source_step,
            )
            source_mesh_measurements = create_solid(
                "cad_tessellate",
                {
                    "source_step_path": str(source_step),
                    "linear_deflection": max(0.005, min(arguments.voxel_size_mm / 20, 0.05)),
                    "angular_deflection": 0.2,
                },
                output_directory / "tessellated_source.step",
                source_stl,
            )
            if source_mesh_measurements["solid_count"] != 1:
                raise EngineError(
                    "unsupported_representation",
                    "Topology optimization requires exactly one source CAD solid",
                    operation.id,
                )
            metrics = topology_adapter.run(
                source_stl,
                analysis_arguments,
                arguments,
                output_directory,
                cancelled=cancelled,
            )
            if cancelled is not None and cancelled():
                raise EngineError(
                    "job_cancelled", "Topology optimization job cancelled", operation.id
                )
            shape_step = output_directory / "optimized_topology.step"
            shape_preview = output_directory / "optimized_topology_preview.stl"
            shape_measurements = create_solid(
                "cad_mesh_to_step",
                {"source_stl_path": str(output_directory / "topology_surface.stl")},
                shape_step,
                shape_preview,
            )
            metrics["shape_transfer"] = {
                "status": "succeeded",
                "representation": "faceted_step_brep",
                "solid_count": shape_measurements["solid_count"],
                "volume_mm3": shape_measurements["volume_mm3"],
                "bounds_mm": shape_measurements["bounds_mm"],
                "editable_faces": "triangulated; no parametric feature history",
                "file": shape_step.name,
            }
            metrics["optimization_status"] = (
                "converged" if metrics["converged"] else "iteration_limit_reached"
            )
            report_path = output_directory / "optimization_report.json"
            report_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
            files = [
                (path.relative_to(output_directory).as_posix(), path, "topology_input_or_evidence")
                for path in sorted(output_directory.rglob("*"))
                if path.is_file()
            ]
            try:
                _, package = build_package(
                    output_directory,
                    {
                        "source_revision": request.source_revision,
                        "object_id": arguments.object_id,
                        "source_artifact_id": selected_object["native_artifact_id"],
                        "arguments": arguments.model_dump(mode="json"),
                        "measurements": metrics,
                        "scope": "voxel SIMP optimization evidence and faceted CAD transfer",
                    },
                    document,
                    files,
                )
            except ValueError as exc:
                raise EngineError("resource_limit", str(exc), operation.id) from exc
            except OSError as exc:
                raise EngineError(
                    "backend_failure",
                    "Could not package topology optimization evidence",
                    operation.id,
                ) from exc
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {
                    operation.id: {
                        "measurements": metrics,
                        "object_id": arguments.object_id,
                        "source_artifact_id": selected_object["native_artifact_id"],
                    }
                },
            }
            artifacts = [
                ("report_artifact_id", report_path, "application/json"),
                ("package_artifact_id", package, "application/zip"),
                (
                    "density_field_artifact_id",
                    output_directory / "topology_density.vti",
                    "application/vnd.vtk.vti",
                ),
                ("optimized_shape_step_artifact_id", shape_step, "application/step"),
                ("optimized_shape_preview_artifact_id", shape_preview, "model/stl"),
            ]
            if sum(path.stat().st_size for _, path, _ in artifacts) > 256 * 1024 * 1024:
                raise EngineError(
                    "resource_limit", "Topology evidence exceeds 256 MiB", operation.id
                )
            return self._commit_evidence(
                request.workspace_id,
                request.source_revision,
                key,
                digest,
                operation.id,
                result,
                artifacts,
                job=job,
            )
        except topology_adapter.TopologyCancelled as exc:
            raise EngineError("job_cancelled", str(exc), operation.id) from exc
        except topology_adapter.TopologyFailure as exc:
            raise EngineError("backend_failure", str(exc), operation.id) from exc
        except (OccBackendFailure, InvalidGeometry, EmptyResult) as exc:
            raise EngineError("backend_failure", str(exc), operation.id) from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise EngineError("backend_failure", str(exc), operation.id) from exc
        finally:
            shutil.rmtree(output_directory, ignore_errors=True)

    def analyze(
        self,
        request: AnalysisRequest,
        *,
        _job: tuple[str, str] | None = None,
        _cancelled: Any = None,
    ) -> dict[str, Any]:
        """Derive a bounded native mesh/solution and preserve exact inputs and diagnostics."""
        operation = request.operation
        definition = OPERATIONS[(operation.name, operation.version)]
        try:
            arguments = definition.input_model.model_validate(operation.arguments).model_dump(
                mode="json"
            )
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        payload = request.model_dump(mode="json")
        payload["operation"]["arguments"] = arguments
        cancelled = _cancelled
        if _job is not None:

            def cancellation_requested() -> bool:
                return JobStore(self.database).stopped(request.workspace_id, _job[0], _job[1])

            cancelled = cancellation_requested
        if operation.name == "optimization.topology":
            if _job is None:
                raise EngineError(
                    "invalid_input",
                    "Topology optimization must run through the queued job interface",
                )
            parsed_topology = cast(
                TopologyArguments, definition.input_model.model_validate(arguments)
            )
            analysis_definition = OPERATIONS[(parsed_topology.analysis.name, 1)]
            try:
                normalized_analysis = analysis_definition.input_model.model_validate(
                    parsed_topology.analysis.arguments
                ).model_dump(mode="json")
            except ValidationError as exc:
                raise EngineError("invalid_input", str(exc), operation.id) from exc
            parsed_topology = parsed_topology.model_copy(
                update={
                    "analysis": parsed_topology.analysis.model_copy(
                        update={"arguments": normalized_analysis}
                    )
                }
            )
            try:
                return self._run_topology_optimization(
                    request, parsed_topology, cancelled=cancelled, job=_job
                )
            except optimization_adapter.OptimizationCancelled as exc:
                raise EngineError("job_cancelled", str(exc), operation.id) from exc
        if operation.name == "optimization.adjoint":
            if _job is None:
                raise EngineError(
                    "invalid_input",
                    "Adjoint optimization must run through the queued job interface",
                )
            parsed_adjoint = cast(
                AdjointArguments, definition.input_model.model_validate(arguments)
            )
            try:
                return self._run_adjoint_optimization(
                    request, parsed_adjoint, cancelled=cancelled, job=_job
                )
            except optimization_adapter.OptimizationCancelled as exc:
                raise EngineError("job_cancelled", str(exc), operation.id) from exc
            except optimization_adapter.OptimizationFailure as exc:
                raise EngineError("backend_failure", str(exc), operation.id) from exc
        if operation.name in {"optimization.sweep", "optimization.minimize"}:
            if _job is None:
                raise EngineError(
                    "invalid_input", "Optimization must run through the queued job interface"
                )
            parsed_arguments = cast(
                SweepArguments | MinimizeArguments,
                definition.input_model.model_validate(arguments),
            )
            analysis_arguments = parsed_arguments.analysis.arguments
            analysis_def = OPERATIONS[(parsed_arguments.analysis.name, 1)]
            try:
                normalized_analysis = analysis_def.input_model.model_validate(
                    analysis_arguments
                ).model_dump(mode="json")
            except ValidationError as exc:
                raise EngineError("invalid_input", str(exc), operation.id) from exc
            parsed_arguments = parsed_arguments.model_copy(
                update={
                    "analysis": parsed_arguments.analysis.model_copy(
                        update={"arguments": normalized_analysis}
                    )
                }
            )
            try:
                return self._run_optimization(
                    request, parsed_arguments, cancelled=cancelled, job=_job
                )
            except optimization_adapter.OptimizationCancelled as exc:
                raise EngineError("job_cancelled", str(exc), operation.id) from exc
            except optimization_adapter.OptimizationFailure as exc:
                raise EngineError("backend_failure", str(exc), operation.id) from exc
        digest = self._fingerprint({"action": "analysis", **payload})
        key = "analysis:" + request.idempotency_key
        with self._connect() as connection:
            prior = self._prior(connection, request.workspace_id, key, digest)
            if prior is not None:
                return prior
        document = self.revision(request.workspace_id, request.source_revision)["document"]
        obj = next(
            (item for item in document["objects"] if item["id"] == arguments["object_id"]), None
        )
        if obj is None:
            raise EngineError("not_found", "Analysis object must exist in the pinned revision")
        source_representation = obj["representation"]
        source_artifact_id = (
            obj.get("native_artifact_id")
            if source_representation == "opencascade_brep"
            else obj.get("mesh_artifact_id")
            if source_representation == "manifold_mesh"
            else obj.get("field_artifact_id")
            if source_representation == "openvdb_level_set"
            else None
        )
        if source_artifact_id is None:
            raise EngineError(
                "unsupported_representation",
                "Analysis requires a managed CAD solid, closed mesh, or level-set field",
            )
        faceted_source = source_representation in {"manifold_mesh", "openvdb_level_set"} or bool(
            obj.get("measurements", {}).get("mesh_reconstruction")
        )
        if faceted_source and any(
            region.get("expected_faces", 1) != 0 for region in arguments["regions"]
        ):
            raise EngineError(
                "invalid_input",
                "Faceted mesh/field analysis requires expected_faces=0 to select every matching planar facet",
                operation.id,
            )
        if not faceted_source and any(
            region.get("expected_faces", 1) == 0 for region in arguments["regions"]
        ):
            raise EngineError(
                "invalid_input",
                "expected_faces=0 is reserved for reconstructed mesh/field facets",
                operation.id,
            )
        execution_id = self._id("exec")
        with (
            tempfile.TemporaryDirectory(prefix="ugde-analysis-") as directory,
            ExitStack() as cleanup,
        ):
            temporary = Path(directory)
            source_geometry = None
            try:
                if source_representation == "opencascade_brep":
                    shutil.copyfile(
                        self.artifact(request.workspace_id, source_artifact_id),
                        temporary / "source.step",
                    )
                    if faceted_source:
                        source_geometry = obj["measurements"]["mesh_reconstruction"]
                else:
                    _, source_geometry = self._reconstruct_managed_mesh(
                        request.workspace_id, obj, temporary
                    )
                    shutil.copyfile(temporary / "reconstructed.step", temporary / "source.step")
            except (
                BackendFailure,
                OccBackendFailure,
                InvalidGeometry,
                EmptyResult,
                OpenVDBBackendFailure,
                OSError,
                ValueError,
            ) as exc:
                raise EngineError(
                    "backend_failure", f"Could not prepare analysis geometry: {exc}", operation.id
                ) from exc
            for index, identity in enumerate(arguments.get("contact_object_ids", []), 1):
                contact_body = next(
                    (item for item in document["objects"] if item["id"] == identity), None
                )
                if contact_body is None:
                    raise EngineError("not_found", "Contact body must exist in the pinned revision")
                if contact_body["representation"] != "opencascade_brep":
                    raise EngineError(
                        "unsupported_representation", "Contact bodies require authoritative CAD"
                    )
                shutil.copyfile(
                    self.artifact(request.workspace_id, contact_body["native_artifact_id"]),
                    temporary / f"source_body_{index}.step",
                )
            (temporary / "request.json").write_text(
                json.dumps(
                    {
                        "name": operation.name,
                        "arguments": arguments,
                        "source_representation": source_representation,
                        "faceted_source": faceted_source,
                    }
                ),
                encoding="utf-8",
            )
            live_root = self.root / "simulation-live"
            live_root.mkdir(exist_ok=True)
            live_path = live_root / (execution_id + ".json")
            cleanup.callback(live_path.unlink, missing_ok=True)
            live_path.write_text(
                json.dumps(
                    {
                        "workspace_id": request.workspace_id,
                        "source_revision": request.source_revision,
                        "execution_id": execution_id,
                        "operation_id": operation.id,
                        "object_id": obj["id"],
                        "directory": str(temporary),
                        "pid": os.getpid(),
                        "created": time.time(),
                        "job": _job,
                    }
                )
            )
            error = None
            try:
                evidence = analysis_adapter.run(
                    temporary,
                    cancelled=cancelled,
                    job_id=_job[0] if _job else None,
                )
            except analysis_adapter.AnalysisCancelled as exc:
                raise EngineError("job_cancelled", str(exc), operation.id) from exc
            except analysis_adapter.AnalysisFailure as exc:
                error = {"code": "backend_failure", "stage": exc.stage, "message": str(exc)}
                evidence = {"execution": "failed", "stage": exc.stage}
            except (OSError, ValueError) as exc:
                error = {"code": "backend_failure", "stage": "publication", "message": str(exc)}
                evidence = {"execution": "failed", "stage": "publication"}
            if source_geometry is not None:
                evidence["source_geometry"] = source_geometry
            result: dict[str, Any] = {
                "status": "failed" if error else "succeeded",
                "execution_id": execution_id,
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {
                    operation.id: {
                        "measurements": evidence,
                        "arguments": arguments,
                        "object_id": obj["id"],
                        "source_artifact_id": source_artifact_id,
                        "source_representation": source_representation,
                    }
                },
            }
            if error:
                result["error"] = error
                (temporary / "failure.json").write_text(json.dumps(error), encoding="utf-8")
                files = [
                    (path.relative_to(temporary).as_posix(), path, "diagnostic")
                    for path in temporary.rglob("*")
                    if path.name
                    in {
                        "failure.json",
                        "solver.log",
                        "worker.log",
                        "analysis.sta",
                        "analysis.cfg",
                        "history.csv",
                        "request.json",
                    }
                    and path.is_file()
                ]
                manifest: dict[str, Any] = {
                    "source_revision": request.source_revision,
                    "execution_id": execution_id,
                    "status": "failed",
                    "scope": "diagnostics only; no accepted partial solution",
                }
                try:
                    _, package = build_package(temporary, manifest, document, files)
                except ValueError as exc:
                    raise EngineError("resource_limit", str(exc), operation.id) from exc
                except OSError as exc:
                    raise EngineError(
                        "backend_failure", "Could not package analysis diagnostics", operation.id
                    ) from exc
                return self._commit_evidence(
                    request.workspace_id,
                    request.source_revision,
                    "analysis-diagnostic:" + execution_id,
                    digest,
                    operation.id,
                    result,
                    [("diagnostic_artifact_id", package, "application/zip")],
                    job=_job,
                )
            selected = {
                "mesh_artifact_id": ("mesh.msh", "application/x-gmsh"),
                "mesh_view_artifact_id": ("mesh.vtu", "application/vnd.vtk.vtu"),
                "regions_artifact_id": ("regions.json", "application/json"),
                "report_artifact_id": ("report.json", "application/json"),
            }
            if operation.name != "mesh.generate":
                is_fluid = operation.name == "analysis.fluid_internal"
                selected.update(
                    {
                        "result_artifact_id": ("results.vtu", "application/vnd.vtk.vtu"),
                        "log_artifact_id": ("solver.log", "text/plain"),
                        "input_artifact_id": (
                            "analysis.cfg" if is_fluid else "analysis.inp",
                            "text/plain",
                        ),
                    }
                )
            if any(not (temporary / filename).is_file() for filename, _ in selected.values()):
                raise EngineError(
                    "backend_failure", "Analysis returned incomplete evidence artifacts"
                )
            files = [
                (path.relative_to(temporary).as_posix(), path, "analysis_input_or_evidence")
                for path in sorted(temporary.rglob("*"))
                if path.is_file()
                and path.name
                not in {"mesh_raw.inp", "live.vtu", "live.json", ".live.vtu", ".live.json"}
            ]
            manifest = {
                "schema_version": 1,
                "source_revision": request.source_revision,
                "execution_id": execution_id,
                "object_id": obj["id"],
                "source_artifact_id": source_artifact_id,
                "source_representation": source_representation,
                "arguments": arguments,
                "measurements": evidence,
                "scope": "single-object analysis reproduction inputs/results; not a workspace restore",
            }
            try:
                _, package = build_package(temporary, manifest, document, files)
            except ValueError as exc:
                raise EngineError("resource_limit", str(exc), operation.id) from exc
            except OSError as exc:
                raise EngineError(
                    "backend_failure", "Could not package analysis evidence", operation.id
                ) from exc
            artifacts = [
                (label, temporary / filename, media_type)
                for label, (filename, media_type) in selected.items()
            ]
            artifacts.append(("package_artifact_id", package, "application/zip"))
            return self._commit_evidence(
                request.workspace_id,
                request.source_revision,
                key,
                digest,
                operation.id,
                result,
                artifacts,
                job=_job,
            )

    def _mesh_sources(
        self,
        workspace_id: str,
        by_id: dict[str, Any],
        selected_ids: list[str],
        arguments: dict[str, Any],
        temporary: Path,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Prepare authoritative triangles once for inspection, manufacturing and export."""
        sources: list[dict[str, Any]] = []
        conversions: list[dict[str, Any]] = []
        for index, identity in enumerate(selected_ids):
            obj = by_id[identity]
            representation = obj["representation"]
            detail: dict[str, Any] = {
                "object_id": identity,
                "representation": representation,
            }
            if representation == "opencascade_brep":
                source_id = obj["native_artifact_id"]
                path = temporary / f"{index}.stl"
                create_solid(
                    "cad_tessellate",
                    {
                        "source_step_path": str(self.artifact(workspace_id, source_id)),
                        "linear_deflection": arguments["linear_deflection"],
                        "angular_deflection": arguments["angular_deflection"],
                    },
                    temporary / f"{index}.step",
                    path,
                )
                detail.update(
                    {
                        "linear_deflection_mm": arguments["linear_deflection"],
                        "angular_deflection_rad": arguments["angular_deflection"],
                    }
                )
            elif representation == "manifold_mesh":
                source_id = obj["mesh_artifact_id"]
                path = self.artifact(workspace_id, source_id)
            elif representation == "openvdb_level_set":
                source_id = obj["field_artifact_id"]
                path = temporary / f"{index}.obj"
                openvdb_adapter.run(
                    "field_to_mesh",
                    {"adaptivity": 0},
                    vdb_path=temporary / f"{index}.vdb",
                    mesh_path=path,
                    source_vdb_path=self.artifact(workspace_id, source_id),
                )
                detail["voxel_size_mm"] = obj["measurements"]["voxel_size_mm"]
            else:
                raise EngineError(
                    "unsupported_representation",
                    "Object has no qualified triangle conversion",
                )
            sources.append(
                {"object_id": identity, "path": str(path), "representation": representation}
            )
            conversions.append({**detail, "source_artifact_id": source_id})
        return sources, conversions

    def _commit_evidence(
        self,
        workspace_id: str,
        revision_id: str,
        key: str,
        digest: str,
        operation_id: str,
        result: dict[str, Any],
        artifacts: list[tuple[str, Path, str]],
        *,
        job: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        """Publish immutable evidence files/results together, without a design revision."""
        if any(not path.is_file() or path.stat().st_size == 0 for _, path, _ in artifacts):
            raise EngineError("backend_failure", "Derivation returned incomplete artifacts")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = self._prior(connection, workspace_id, key, digest)
            if prior is not None:
                return prior
            if job is not None:
                owned = connection.execute(
                    "SELECT state,token FROM analysis_jobs WHERE workspace_id=? AND id=?",
                    (workspace_id, job[0]),
                ).fetchone()
                if owned is None or owned["state"] != "running" or owned["token"] != job[1]:
                    raise EngineError(
                        "job_cancelled"
                        if owned and owned["state"] == "cancelled"
                        else "job_conflict",
                        "Analysis job no longer owns publication",
                    )
            for label, path, media_type in artifacts:
                data = path.read_bytes()
                artifact_id = self._id("art")
                relative = f"artifacts/{hashlib.sha256(data).hexdigest()}{path.suffix}"
                destination = self.root / relative
                if not destination.exists():
                    staged = self.root / "artifacts" / f".{uuid.uuid4().hex}.tmp"
                    staged.write_bytes(data)
                    os.replace(staged, destination)
                connection.execute(
                    "INSERT INTO artifacts VALUES (?,?,?,?,?,?)",
                    (artifact_id, workspace_id, revision_id, media_type, relative, len(data)),
                )
                result["outputs"][operation_id][label] = artifact_id
            connection.execute(
                "INSERT INTO executions VALUES (?,?,?,?)",
                (workspace_id, key, digest, json.dumps(result)),
            )
            if job is not None:
                connection.execute(
                    "UPDATE analysis_jobs SET state=?,result=?,updated_at=? WHERE id=? AND token=?",
                    (
                        "succeeded" if result["status"] == "succeeded" else "failed",
                        json.dumps(result),
                        time.time(),
                        job[0],
                        job[1],
                    ),
                )
        return result

    def _execute(
        self, request: ExecuteRequest, *, created_object_id: str | None = None
    ) -> dict[str, Any]:
        payload = request.model_dump(mode="json")
        if request.selection is None:
            payload.pop("selection", None)
        for serialized in payload["operations"]:
            if serialized.get("object") is None:
                serialized.pop("object", None)
        digest = self._fingerprint(payload)
        with self._connect() as connection:
            previous = self._prior(
                connection, request.workspace_id, request.idempotency_key, digest
            )
            if previous is not None:
                return previous
        if request.source_revision != request.expected_revision and not (
            len(request.operations) == 1 and request.operations[0].name == "revision.fork"
        ):
            raise EngineError("invalid_input", "Source and expected revision differ")
        source = self.revision(request.workspace_id, request.source_revision)
        with self._connect() as connection:
            if (
                self._pointer(connection, request.workspace_id, request.target_pointer)
                != request.expected_revision
            ):
                raise EngineError("revision_conflict", "Target pointer has changed")
        self._validate_selection(request, source["document"])
        if len(request.operations) > 1:
            return self._batch(request, digest, source["document"])
        operation = request.operations[0]
        if (operation.name, operation.version) not in OPERATIONS:
            raise EngineError("unsupported_operation", "Operation version is unavailable")
        if operation.object is not None:
            try:
                ObjectMetadata.model_validate(operation.object)
            except ValueError as exc:
                raise EngineError("invalid_input", str(exc), operation.id) from exc
        if operation.name in {"revision.fork", "revision.promote"}:
            return self._revision_action(request, digest)
        document: dict[str, Any] = source["document"]
        objects: list[dict[str, Any]] = document["objects"]
        if any(item["id"] == operation.id for item in document["operations"]):
            raise EngineError("invalid_input", "Operation ID already exists in source revision")
        if operation.name == "document.set_parameter":
            return self._set_parameter(request, digest, document)
        if OPERATIONS[(operation.name, operation.version)].backend == "document":
            return self._project_operation(request, digest, document, created_object_id)
        for field in ("object_id", "target_id", "tool_id"):
            target_id = operation.arguments.get(field)
            linked = next(
                (item for item in objects if item["id"] == target_id and item.get("definition_id")),
                None,
            )
            if linked:
                raise EngineError(
                    "dependency_error",
                    "Detach the instance before geometry edits, or explicitly edit its definition",
                )
        original_arguments = operation.arguments
        try:
            resolved, dependencies = resolve(
                original_arguments,
                {
                    name: document["parameters"][name]
                    for name in document.get("parameter_definitions", {})
                },
            )
        except ValueError as exc:
            raise EngineError("invalid_input", str(exc)) from exc
        operation = operation.model_copy(update={"arguments": resolved})
        if operation.name in {"assembly.define", "assembly.configure"}:
            return self._assembly_operation(
                request, digest, document, operation, original_arguments, dependencies
            )
        if operation.name in {
            "geometry.mesh_boolean",
            "geometry.mesh_import",
            "geometry.cad_import",
            "geometry.cad_to_mesh",
            "geometry.mesh_to_cad",
            "geometry.field_reinitialize",
            "geometry.field_offset",
            "geometry.field_lattice_calibrated",
            "geometry.field_sphere",
            "geometry.field_from_mesh",
            "geometry.field_boolean",
            "geometry.field_to_mesh",
            "geometry.field_lattice",
        }:
            return self._mesh_field_operation(
                request,
                digest,
                document,
                operation,
                original_arguments,
                dependencies,
                created_object_id,
            )
        creates_object = operation.name not in {
            "document.set_width",
            "geometry.cad_translate",
            "geometry.cad_rotate",
            "geometry.cad_boolean",
        }
        if operation.name in ADVANCED_CAD_MODELS:
            creates_object = operation.name in CAD_CREATIONS
        if creates_object and len(objects) >= MAX_WORKSPACE_OBJECTS:
            raise EngineError("invalid_input", "Workspace object limit is 64")
        primitive: str
        parameters: dict[str, Any]
        recorded_parameters: dict[str, Any]
        parameter_values: dict[str, float]
        cad_primitive: str | None = None
        target: dict[str, Any] | None = None
        consumed_id: str | None = None
        object_id: str
        try:
            if operation.name == "geometry.cad_boolean":
                boolean = CadBooleanArguments.model_validate(operation.arguments)
                target = next((item for item in objects if item["id"] == boolean.target_id), None)
                tool = next((item for item in objects if item["id"] == boolean.tool_id), None)
                if target is None or tool is None:
                    raise EngineError(
                        "not_found", "Boolean operands must exist in the source revision"
                    )
                if any(item["representation"] != "opencascade_brep" for item in (target, tool)):
                    raise EngineError(
                        "unsupported_operation", "CAD booleans require two OpenCASCADE objects"
                    )
                object_id, consumed_id = boolean.target_id, boolean.tool_id
                primitive = "cad_boolean"
                cad_primitive = primitive
                parameters = {
                    "target_step_path": str(
                        self.artifact(request.workspace_id, target["native_artifact_id"])
                    ),
                    "tool_step_path": str(
                        self.artifact(request.workspace_id, tool["native_artifact_id"])
                    ),
                    "mode": boolean.mode,
                }
                recorded_parameters = {
                    "mode": boolean.mode,
                    "target_id": boolean.target_id,
                    "tool_id": boolean.tool_id,
                    "target_native_artifact_id": target["native_artifact_id"],
                    "tool_native_artifact_id": tool["native_artifact_id"],
                }
                parameter_values = {}
            elif operation.name == "geometry.cad_rotate":
                rotation = CadRotateArguments.model_validate(operation.arguments)
                target = next((item for item in objects if item["id"] == rotation.object_id), None)
                if target is None:
                    raise EngineError("not_found", "Object does not exist in source revision")
                if target["representation"] != "opencascade_brep":
                    raise EngineError(
                        "unsupported_operation", "CAD rotation requires an OpenCASCADE object"
                    )
                primitive = target["primitive"]
                object_id = rotation.object_id
                cad_primitive = "cad_rotate"
                recorded_parameters = {
                    "axis": list(rotation.axis),
                    "pivot": rotation.pivot.model_dump(mode="json"),
                    "angle": rotation.angle.model_dump(mode="json"),
                }
                parameters = {
                    **recorded_parameters,
                    "source_step_path": str(
                        self.artifact(request.workspace_id, target["native_artifact_id"])
                    ),
                }
                parameter_values = {}
            elif operation.name == "geometry.cad_translate":
                placement = CadTranslateArguments.model_validate(operation.arguments)
                target = next((item for item in objects if item["id"] == placement.object_id), None)
                if target is None:
                    raise EngineError("not_found", "Object does not exist in source revision")
                if target["representation"] != "opencascade_brep":
                    raise EngineError(
                        "unsupported_operation", "CAD translation requires an OpenCASCADE object"
                    )
                primitive = target["primitive"]
                object_id = placement.object_id
                cad_primitive = "cad_translate"
                parameters = {
                    "source_step_path": str(
                        self.artifact(request.workspace_id, target["native_artifact_id"])
                    ),
                    "translation_mm": placement.translation.value,
                }
                recorded_parameters = {
                    "translation_mm": list(placement.translation.value),
                    "unit": "mm",
                }
                parameter_values = {}
            elif operation.name == "geometry.box":
                box_arguments = BoxArguments.model_validate(operation.arguments)
                primitive = "box"
                parameters = {"size_mm": box_arguments.size.value}
                recorded_parameters = {
                    "size_mm": list(box_arguments.size.value),
                    "unit": "mm",
                }
                parameter_values = {"width": box_arguments.size.value[0]}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.cad_box":
                cad_arguments = CadBoxArguments.model_validate(operation.arguments)
                primitive = "cad_box"
                cad_primitive = "cad_box"
                parameters = {"size_mm": cad_arguments.size.value}
                recorded_parameters = {
                    "size_mm": list(cad_arguments.size.value),
                    "unit": "mm",
                }
                parameter_values = {}
                object_id = created_object_id or self._id("obj")
            elif operation.name in ADVANCED_CAD_MODELS:
                feature = ADVANCED_CAD_MODELS[operation.name].model_validate(operation.arguments)
                recorded_parameters = feature.model_dump(mode="json", exclude={"backend"})
                parameters = dict(recorded_parameters)
                cad_primitive = operation.name.removeprefix("geometry.")
                primitive = cad_primitive
                parameter_values = {}
                if operation.name in CAD_CREATIONS:
                    object_id = created_object_id or self._id("obj")
                else:
                    object_id = str(recorded_parameters["object_id"])
                    target = next((item for item in objects if item["id"] == object_id), None)
                    if target is None:
                        raise EngineError("not_found", "Object does not exist in source revision")
                    if target["representation"] != "opencascade_brep":
                        raise EngineError(
                            "unsupported_operation", "CAD features require an OpenCASCADE object"
                        )
                    parameters["source_step_path"] = str(
                        self.artifact(request.workspace_id, target["native_artifact_id"])
                    )
                    recorded_parameters["source_native_artifact_id"] = target["native_artifact_id"]
            elif operation.name == "geometry.cad_loft":
                loft = CadLoftArguments.model_validate(operation.arguments)
                primitive = "cad_loft"
                cad_primitive = primitive
                sections = [section.model_dump(mode="json") for section in loft.sections]
                parameters = {"sections_mm": sections, "mode": loft.mode}
                recorded_parameters = {"sections": sections, "mode": loft.mode, "unit": "mm"}
                parameter_values = {}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.cad_revolve":
                revolution = CadRevolveArguments.model_validate(operation.arguments)
                primitive = "cad_revolve"
                cad_primitive = primitive
                parameters = {"profile_mm": revolution.profile, "angle_deg": revolution.angle.value}
                recorded_parameters = {
                    "profile": [list(vertex) for vertex in revolution.profile],
                    "angle": revolution.angle.model_dump(mode="json"),
                    "unit": "mm",
                }
                parameter_values = {}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.cad_extrude":
                extrusion = CadExtrudeArguments.model_validate(operation.arguments)
                primitive = "cad_extrude"
                cad_primitive = primitive
                parameters = {"profile_mm": extrusion.profile, "height_mm": extrusion.height}
                recorded_parameters = {
                    "profile": [list(vertex) for vertex in extrusion.profile],
                    "height": extrusion.height,
                    "unit": "mm",
                }
                parameter_values = {}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.cad_sphere":
                cad_sphere_arguments = CadSphereArguments.model_validate(operation.arguments)
                primitive = "cad_sphere"
                cad_primitive = primitive
                parameters = {"radius_mm": cad_sphere_arguments.radius}
                recorded_parameters = {"radius": cad_sphere_arguments.radius, "unit": "mm"}
                parameter_values = {}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.cad_cylinder":
                cad_cylinder_arguments = CadCylinderArguments.model_validate(operation.arguments)
                primitive = "cad_cylinder"
                cad_primitive = primitive
                parameters = {
                    "radius_mm": cad_cylinder_arguments.radius,
                    "height_mm": cad_cylinder_arguments.height,
                }
                recorded_parameters = {
                    "radius": cad_cylinder_arguments.radius,
                    "height": cad_cylinder_arguments.height,
                    "unit": "mm",
                }
                parameter_values = {}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.sphere":
                sphere_arguments = SphereArguments.model_validate(operation.arguments)
                primitive = "sphere"
                parameters = {"radius_mm": sphere_arguments.radius}
                recorded_parameters = {"radius": sphere_arguments.radius, "unit": "mm"}
                parameter_values = {"radius": sphere_arguments.radius}
                object_id = created_object_id or self._id("obj")
            elif operation.name == "geometry.cylinder":
                cylinder_arguments = CylinderArguments.model_validate(operation.arguments)
                primitive = "cylinder"
                parameters = {
                    "radius_mm": cylinder_arguments.radius,
                    "height_mm": cylinder_arguments.height,
                }
                recorded_parameters = {
                    "radius": cylinder_arguments.radius,
                    "height": cylinder_arguments.height,
                    "unit": "mm",
                }
                parameter_values = {
                    "radius": cylinder_arguments.radius,
                    "height": cylinder_arguments.height,
                }
                object_id = created_object_id or self._id("obj")
            else:
                change = SetWidthArguments.model_validate(operation.arguments)
                target = next((item for item in objects if item["id"] == change.object_id), None)
                if target is None:
                    raise EngineError("not_found", "Object does not exist in source revision")
                if target.get("primitive") != "box":
                    raise EngineError(
                        "unsupported_operation", "document.set_width only supports boxes"
                    )
                object_id = change.object_id
                old_size: list[float] = target["size_mm"]
                primitive = "box"
                size = (change.width, old_size[1], old_size[2])
                parameters = {"size_mm": size}
                recorded_parameters = {"size_mm": list(size), "unit": "mm"}
                parameter_values = {"width": change.width}
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc)) from exc
        with tempfile.TemporaryDirectory(prefix="ugde-") as temporary:
            preview = Path(temporary) / "preview.glb"
            mesh = Path(temporary) / "authoritative.obj"
            artifact_payloads: list[tuple[str, str, bytes]] = []
            try:
                if cad_primitive is None:
                    measurements = create_primitive(primitive, parameters, preview, mesh)
                    artifact_payloads.append(("model/obj", ".obj", mesh.read_bytes()))
                else:
                    step = Path(temporary) / "source.step"
                    stl = Path(temporary) / "preview-source.stl"
                    measurements = create_solid(cad_primitive, parameters, step, stl)
                    stl_to_glb(stl, preview)
                    artifact_payloads.append(("model/step", ".step", step.read_bytes()))
            except SelectionFailure as exc:
                raise EngineError(exc.code, str(exc)) from exc
            except EmptyResult as exc:
                raise EngineError("empty_result", str(exc)) from exc
            except InvalidGeometry as exc:
                raise EngineError("invalid_input", str(exc)) from exc
            except (
                BackendFailure,
                OccBackendFailure,
                subprocess.TimeoutExpired,
                OSError,
                ValueError,
            ) as exc:
                raise EngineError("backend_failure", str(exc)) from exc
            artifact_payloads.append(("model/gltf-binary", ".glb", preview.read_bytes()))
            published: list[tuple[str, str, str, int]] = []
            for media_type, extension, data in artifact_payloads:
                content_hash = hashlib.sha256(data).hexdigest()
                artifact_id = self._id("art")
                artifact_path = self.root / "artifacts" / f"{content_hash}{extension}"
                if not artifact_path.exists():
                    temporary_artifact = self.root / "artifacts" / f".{uuid.uuid4().hex}.tmp"
                    temporary_artifact.write_bytes(data)
                    os.replace(temporary_artifact, artifact_path)
                published.append(
                    (artifact_id, media_type, f"artifacts/{content_hash}{extension}", len(data))
                )
            native_artifact_id = published[0][0] if cad_primitive is not None else None
            artifact_id = published[-1][0]
            mesh_artifact_id = (
                published[0][0]
                if cad_primitive is None and artifact_payloads[0][1] == ".obj"
                else None
            )
            revision_id = self._id("rev")
            new_document = json.loads(json.dumps(document))
            for name, value in parameter_values.items():
                quantity = {"value": value, "unit": "mm"}
                new_document["parameters"][f"{object_id}.{name}"] = quantity
                if (not objects or objects[0]["id"] == object_id) and name not in document.get(
                    "parameter_definitions", {}
                ):
                    new_document["parameters"][name] = quantity
            bounds = measurements["bounds_mm"]
            size_mm = [bounds[1][axis] - bounds[0][axis] for axis in range(3)]
            updated_object = {
                **(target or {}),
                "id": object_id,
                "label": target["label"] if target else primitive.replace("_", " ").title(),
                "primitive": primitive,
                "representation": "opencascade_brep"
                if cad_primitive is not None
                else "manifold_mesh",
                "size_mm": size_mm,
                "preview_artifact_id": artifact_id,
                "measurements": measurements,
            }
            if native_artifact_id is not None:
                updated_object["native_artifact_id"] = native_artifact_id
            if mesh_artifact_id is not None:
                updated_object["mesh_artifact_id"] = mesh_artifact_id
            if target is None:
                new_document["objects"].append(updated_object)
            else:
                new_document["objects"] = [
                    updated_object if item["id"] == object_id else item
                    for item in new_document["objects"]
                    if item["id"] != consumed_id
                ]
            new_document["operations"].append(
                {
                    "id": operation.id,
                    "name": operation.name,
                    "version": 1,
                    "object_id": object_id,
                    "parameters": recorded_parameters,
                    "arguments": original_arguments,
                    "parameter_dependencies": sorted(dependencies),
                }
            )
            if dependencies and "rebuild_base_revision" not in new_document:
                new_document["rebuild_base_revision"] = request.source_revision
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "result_revision": revision_id,
                "outputs": {
                    operation.id: {
                        "object_id": object_id,
                        **({"removed_object_ids": [consumed_id]} if consumed_id else {}),
                        "artifact_id": artifact_id,
                        **(
                            {"native_artifact_id": native_artifact_id} if native_artifact_id else {}
                        ),
                        **({"mesh_artifact_id": mesh_artifact_id} if mesh_artifact_id else {}),
                        "measurements": measurements,
                    }
                },
            }
            return self._commit(request, digest, new_document, published, result)

    def _assembly_operation(
        self,
        request: ExecuteRequest,
        digest: str,
        document: dict[str, Any],
        operation: Any,
        original_arguments: dict[str, Any],
        dependencies: set[str],
    ) -> dict[str, Any]:
        """Place all prescribed parts atomically, always from immutable reference geometry."""
        objects = {item["id"]: item for item in document["objects"]}
        previous = document.get("assembly")
        try:
            if operation.name == "assembly.define":
                definition = DefineAssemblyArguments.model_validate(operation.arguments)
                references = {}
                for part in definition.parts:
                    obj = objects.get(part.object_id)
                    if obj is None:
                        raise EngineError(
                            "not_found", "Assembly parts must exist in the source revision"
                        )
                    if obj["representation"] != "opencascade_brep":
                        raise EngineError(
                            "unsupported_representation",
                            "Prescribed assemblies currently require CAD parts",
                        )
                    references[part.object_id] = obj["native_artifact_id"]
            else:
                configuration = ConfigureAssemblyArguments.model_validate(operation.arguments)
                if previous is None:
                    raise EngineError("not_found", "Define an assembly before configuring it")
                references = previous["reference_artifacts"]
                if any(
                    identity not in objects
                    or objects[identity].get("native_artifact_id") != artifact_id
                    for identity, artifact_id in previous["current_artifacts"].items()
                ):
                    raise EngineError(
                        "dependency_error",
                        "Assembly geometry changed; redefine attachment frames against current parts",
                    )
                values = json.loads(json.dumps(previous["definition"]))
                if configuration.root_pose is not None:
                    values["root_pose"] = configuration.root_pose.model_dump(mode="json")
                joints = {joint["id"]: joint for joint in values["joints"]}
                for name, position in configuration.positions.items():
                    if name not in joints or position.unit != joints[name]["unit"]:
                        raise EngineError(
                            "invalid_input",
                            "Configuration requires known joints and matching units",
                        )
                    joints[name]["position"] = position.value
                definition = DefineAssemblyArguments.model_validate(values)
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc), operation.id) from exc
        shared_definitions = {
            item.get("definition_id") for item in objects.values() if item.get("definition_id")
        }
        if any(
            objects[part.object_id].get("definition_id") or part.object_id in shared_definitions
            for part in definition.parts
        ):
            raise EngineError(
                "dependency_error",
                "Detach linked instances before assigning mechanical joints; joint poses and reusable definition placements must not be conflated",
            )
        normalized = definition.model_dump(mode="json")
        new_document = json.loads(json.dumps(document))
        updated_objects = {item["id"]: item for item in new_document["objects"]}
        published: list[tuple[str, str, str, int]] = []
        current_artifacts = {}
        with tempfile.TemporaryDirectory(prefix="ugde-assembly-") as directory:
            temporary = Path(directory)
            try:
                placement = assembly_adapter.poses(normalized)
                failed_closures = [
                    item["joint_id"]
                    for item in placement.get("closure_checks", [])
                    if item.get("status") != "pass"
                ]
                if failed_closures:
                    raise EngineError(
                        "invalid_input",
                        "Closed-loop attachment frames must coincide and satisfy their joint axes "
                        f"at the prescribed starting pose; failed: {failed_closures}",
                        operation.id,
                    )
                staged_parts = []
                for index, part in enumerate(definition.parts):
                    identity = part.object_id
                    step, stl, glb = (
                        temporary / f"{index}{extension}" for extension in (".step", ".stl", ".glb")
                    )
                    measurements = create_solid(
                        "cad_transform_matrix",
                        {
                            "source_step_path": str(
                                self.artifact(request.workspace_id, references[identity])
                            ),
                            "matrix": placement["poses"][identity],
                        },
                        step,
                        stl,
                    )
                    stl_to_glb(stl, glb)
                    staged_parts.append((identity, step, glb, measurements))
            except (OccBackendFailure, OSError, ValueError) as exc:
                raise EngineError("backend_failure", str(exc), operation.id) from exc
            # Native work for every part must succeed before any artifact becomes discoverable.
            for identity, step, glb, measurements in staged_parts:
                ids = {}
                for path, media_type in ((step, "model/step"), (glb, "model/gltf-binary")):
                    data = path.read_bytes()
                    artifact_id = self._id("art")
                    relative = f"artifacts/{hashlib.sha256(data).hexdigest()}{path.suffix}"
                    destination = self.root / relative
                    if not destination.exists():
                        staged = self.root / "artifacts" / f".{uuid.uuid4().hex}.tmp"
                        staged.write_bytes(data)
                        os.replace(staged, destination)
                    published.append((artifact_id, media_type, relative, len(data)))
                    ids[path.suffix] = artifact_id
                obj = updated_objects[identity]
                obj.update(
                    native_artifact_id=ids[".step"],
                    preview_artifact_id=ids[".glb"],
                    measurements=measurements,
                    size_mm=[
                        measurements["bounds_mm"][1][axis] - measurements["bounds_mm"][0][axis]
                        for axis in range(3)
                    ],
                )
                current_artifacts[identity] = ids[".step"]
        new_document["assembly"] = {
            "definition": normalized,
            "reference_artifacts": references,
            "current_artifacts": current_artifacts,
            "placement": placement,
        }
        new_document["operations"].append(
            {
                "id": operation.id,
                "name": operation.name,
                "version": 1,
                "object_id": definition.root_id,
                "parameters": operation.arguments,
                "arguments": original_arguments,
                "parameter_dependencies": sorted(dependencies),
            }
        )
        if dependencies and "rebuild_base_revision" not in new_document:
            new_document["rebuild_base_revision"] = request.source_revision
        result = {
            "status": "succeeded",
            "execution_id": self._id("exec"),
            "workspace_id": request.workspace_id,
            "source_revision": request.source_revision,
            "result_revision": self._id("rev"),
            "outputs": {
                operation.id: {
                    "object_id": definition.root_id,
                    "updated_object_ids": list(current_artifacts),
                    "placement": placement,
                    "parts": {
                        identity: {
                            "native_artifact_id": updated_objects[identity]["native_artifact_id"],
                            "artifact_id": updated_objects[identity]["preview_artifact_id"],
                            "measurements": updated_objects[identity]["measurements"],
                        }
                        for identity in current_artifacts
                    },
                }
            },
        }
        return self._commit(request, digest, new_document, published, result)

    def _reconstruct_managed_mesh(
        self,
        workspace_id: str,
        source: dict[str, Any],
        temporary: Path,
        *,
        maximum_relative_volume_error: float = 0.01,
        maximum_bounds_error_mm: float = 0.05,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Rebuild a closed mesh/field as an OCC faceted solid and quantify transfer loss."""
        representation = source.get("representation")
        source_artifact_id = source.get("mesh_artifact_id") or source.get("field_artifact_id")
        if representation not in {"manifold_mesh", "openvdb_level_set"} or not source_artifact_id:
            raise EngineError(
                "unsupported_representation",
                "Faceted reconstruction requires a managed mesh or field",
            )

        canonical_mesh = temporary / "reconstruction_source.obj"
        source_preview = temporary / "reconstruction_source.glb"
        field_conversion: dict[str, Any] | None = None
        if representation == "manifold_mesh":
            mesh_measurements = validate_mesh(
                self.artifact(workspace_id, source_artifact_id), source_preview, canonical_mesh
            )
        else:
            extracted = temporary / "reconstruction_field.obj"
            field_conversion = openvdb_adapter.run(
                "field_to_mesh",
                {"adaptivity": 0},
                vdb_path=temporary / "reconstruction_field.vdb",
                mesh_path=extracted,
                source_vdb_path=self.artifact(workspace_id, source_artifact_id),
            )
            mesh_measurements = validate_mesh(extracted, source_preview, canonical_mesh)

        stl_path = temporary / "reconstruction_source.stl"
        source_metrics = mesh_to_stl(canonical_mesh, stl_path)
        preview_stl = temporary / "reconstruction_preview.stl"
        cad_metrics = create_solid(
            "cad_mesh_to_step",
            {"source_stl_path": str(stl_path)},
            temporary / "reconstructed.step",
            preview_stl,
        )
        source_volume = float(source_metrics["volume_mm3"])
        cad_volume = float(cad_metrics["volume_mm3"])
        relative_volume_error = abs(cad_volume - source_volume) / source_volume
        source_bounds = source_metrics["bounds_mm"]
        cad_bounds = cad_metrics["bounds_mm"]
        bounds_error = max(
            abs(float(source_bounds[side][axis]) - float(cad_bounds[side][axis]))
            for side in range(2)
            for axis in range(3)
        )
        if (
            relative_volume_error > maximum_relative_volume_error
            or bounds_error > maximum_bounds_error_mm
        ):
            raise InvalidGeometry(
                "Faceted reconstruction exceeded its declared volume or bounds error limit"
            )
        evidence = {
            "status": "pass",
            "method": "OpenCASCADE STL sewing to closed faceted STEP B-Rep",
            "source_representation": representation,
            "source_artifact_id": source_artifact_id,
            "source_mesh": source_metrics,
            "mesh_validation": mesh_measurements,
            "field_to_mesh": field_conversion,
            "reconstructed_solid_count": cad_metrics["solid_count"],
            "reconstructed_volume_mm3": cad_volume,
            "source_volume_mm3": source_volume,
            "relative_volume_error": relative_volume_error,
            "maximum_relative_volume_error": maximum_relative_volume_error,
            "maximum_bounds_error_mm": bounds_error,
            "bounds_error_limit_mm": maximum_bounds_error_mm,
            "editable_faces": "triangulated; no analytic surface fitting or parametric history",
            "opencascade_version": cad_metrics["opencascade_version"],
        }
        return {**cad_metrics, "mesh_reconstruction": evidence}, evidence

    def _mesh_field_operation(
        self,
        request: ExecuteRequest,
        digest: str,
        document: dict[str, Any],
        operation: Any,
        original_arguments: dict[str, Any],
        dependencies: set[str],
        created_object_id: str | None,
    ) -> dict[str, Any]:
        """Execute native interchange/field operations and publish source plus preview atomically."""
        objects: list[dict[str, Any]] = document["objects"]
        name = operation.name
        arguments = operation.arguments
        target: dict[str, Any] | None = None
        consumed_id: str | None = None
        output_representation: str
        primitive = name.removeprefix("geometry.")
        recorded = dict(arguments)
        measurements: dict[str, Any]
        with tempfile.TemporaryDirectory(prefix="ugde-mesh-field-") as directory:
            temporary = Path(directory)
            mesh_path = temporary / "result.obj"
            preview_path = temporary / "preview.glb"
            vdb_path = temporary / "result.vdb"
            step_path = temporary / "result.step"
            source_upload: tuple[str, str, bytes] | None = None
            try:
                if name == "geometry.cad_import":
                    upload_cad = CadImportArguments.model_validate(arguments)
                    try:
                        data = (
                            base64.b64decode(upload_cad.data_base64, validate=True)
                            if upload_cad.data_base64 is not None
                            else self.artifact(
                                request.workspace_id, str(upload_cad.source_artifact_id)
                            ).read_bytes()
                        )
                    except (ValueError, binascii.Error) as exc:
                        raise EngineError(
                            "invalid_input", "STEP upload must be valid base64"
                        ) from exc
                    if not data or len(data) > 16 * 1024 * 1024:
                        raise EngineError(
                            "resource_limit", "STEP upload must be nonempty and at most sixteen MiB"
                        )
                    uploaded = temporary / "uploaded.step"
                    uploaded.write_bytes(data)
                    measurements = create_solid(
                        "cad_import",
                        {
                            "source_step_path": str(uploaded),
                            "source_up_axis": upload_cad.source_up_axis,
                            "component_path": upload_cad.component_path,
                        },
                        step_path,
                        temporary / "preview.stl",
                    )
                    stl_to_glb(temporary / "preview.stl", preview_path)
                    source_upload = ("model/step", ".step", data)
                    output_representation = "opencascade_brep"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        "source_up_axis": upload_cad.source_up_axis,
                        "component_path": upload_cad.component_path,
                        "source_sha256": hashlib.sha256(data).hexdigest(),
                    }
                elif name == "geometry.mesh_import":
                    upload = MeshImportArguments.model_validate(arguments)
                    try:
                        data = (
                            base64.b64decode(upload.data_base64, validate=True)
                            if upload.data_base64 is not None
                            else self.artifact(
                                request.workspace_id, str(upload.source_artifact_id)
                            ).read_bytes()
                        )
                    except (ValueError, binascii.Error) as exc:
                        raise EngineError(
                            "invalid_input", "Mesh upload must be valid base64"
                        ) from exc
                    if not data or len(data) > 16 * 1024 * 1024:
                        raise EngineError(
                            "resource_limit", "Mesh upload must be nonempty and at most sixteen MiB"
                        )
                    if upload.format == "glb" and upload.source_unit != "m":
                        raise EngineError(
                            "invalid_input", "glTF geometry uses meters; source_unit must be m"
                        )
                    uploaded = temporary / f"uploaded.{upload.format}"
                    uploaded.write_bytes(data)
                    measurements = import_mesh(
                        uploaded, upload.source_unit, preview_path, mesh_path, upload.source_up_axis
                    )
                    source_upload = ("application/octet-stream", f".{upload.format}", data)
                    output_representation = "manifold_mesh"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        "format": upload.format,
                        "source_unit": upload.source_unit,
                        "source_up_axis": upload.source_up_axis,
                        "source_sha256": hashlib.sha256(data).hexdigest(),
                    }
                elif name == "geometry.cad_to_mesh":
                    conversion = CadToMeshArguments.model_validate(arguments)
                    source = next((x for x in objects if x["id"] == conversion.object_id), None)
                    if source is None:
                        raise EngineError("not_found", "CAD source does not exist")
                    if source["representation"] != "opencascade_brep":
                        raise EngineError(
                            "unsupported_operation", "CAD tessellation requires a B-Rep"
                        )
                    stl = temporary / "tessellated.stl"
                    cad_measurements = create_solid(
                        "cad_tessellate",
                        {
                            "source_step_path": str(
                                self.artifact(request.workspace_id, source["native_artifact_id"])
                            ),
                            "linear_deflection": conversion.linear_deflection,
                            "angular_deflection": conversion.angular_deflection,
                        },
                        temporary / "roundtrip.step",
                        stl,
                    )
                    measurements = import_mesh(stl, "mm", preview_path, mesh_path)
                    measurements["cad_tessellation"] = cad_measurements["preview_meshing"]
                    output_representation = "manifold_mesh"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        **conversion.model_dump(mode="json"),
                        "source_native_artifact_id": source["native_artifact_id"],
                    }
                elif name == "geometry.mesh_to_cad":
                    mesh_conversion = MeshToCadArguments.model_validate(arguments)
                    source = next(
                        (x for x in objects if x["id"] == mesh_conversion.object_id), None
                    )
                    if source is None:
                        raise EngineError("not_found", "Mesh/field source does not exist")
                    measurements, reconstruction = self._reconstruct_managed_mesh(
                        request.workspace_id,
                        source,
                        temporary,
                        maximum_relative_volume_error=mesh_conversion.maximum_relative_volume_error,
                        maximum_bounds_error_mm=mesh_conversion.maximum_bounds_error_mm,
                    )
                    shutil.copyfile(temporary / "reconstructed.step", step_path)
                    stl_to_glb(temporary / "reconstruction_preview.stl", preview_path)
                    output_representation = "opencascade_brep"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        **mesh_conversion.model_dump(mode="json", exclude={"backend"}),
                        "source_representation": reconstruction["source_representation"],
                        "source_artifact_id": reconstruction["source_artifact_id"],
                        "reconstruction": reconstruction,
                    }
                elif name in {"geometry.field_reinitialize", "geometry.field_offset"}:
                    model = (
                        FieldReinitializeArguments
                        if name.endswith("reinitialize")
                        else FieldOffsetArguments
                    )
                    field_args = model.model_validate(arguments)
                    source = next((x for x in objects if x["id"] == field_args.object_id), None)
                    if source is None:
                        raise EngineError("not_found", "Field source does not exist")
                    if source["representation"] != "openvdb_level_set":
                        raise EngineError(
                            "unsupported_operation", "Operation requires an OpenVDB field"
                        )
                    measurements = openvdb_adapter.run(
                        primitive,
                        field_args.model_dump(mode="json"),
                        vdb_path=vdb_path,
                        mesh_path=mesh_path,
                        source_vdb_path=self.artifact(
                            request.workspace_id, source["field_artifact_id"]
                        ),
                    )
                    openvdb_adapter.mesh_to_preview(mesh_path, preview_path)
                    output_representation = "openvdb_level_set"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        **field_args.model_dump(mode="json"),
                        "source_field_artifact_id": source["field_artifact_id"],
                    }
                elif name == "geometry.mesh_boolean":
                    request_args = MeshBooleanArguments.model_validate(arguments)
                    target = next(
                        (item for item in objects if item["id"] == request_args.target_id), None
                    )
                    tool = next(
                        (item for item in objects if item["id"] == request_args.tool_id), None
                    )
                    if target is None or tool is None:
                        raise EngineError(
                            "not_found", "Boolean operands must exist in the source revision"
                        )
                    if any(item["representation"] != "manifold_mesh" for item in (target, tool)):
                        raise EngineError(
                            "unsupported_operation", "Manifold booleans require two manifold meshes"
                        )
                    if not target.get("mesh_artifact_id") or not tool.get("mesh_artifact_id"):
                        raise EngineError(
                            "unsupported_operation",
                            "Boolean operand lacks its authoritative mesh artifact",
                        )
                    measurements = boolean_mesh(
                        self.artifact(request.workspace_id, target["mesh_artifact_id"]),
                        self.artifact(request.workspace_id, tool["mesh_artifact_id"]),
                        request_args.mode,
                        preview_path,
                        mesh_path,
                    )
                    object_id, consumed_id = request_args.target_id, request_args.tool_id
                    output_representation = "manifold_mesh"
                    recorded = {
                        "target_id": request_args.target_id,
                        "tool_id": request_args.tool_id,
                        "mode": request_args.mode,
                        "target_mesh_artifact_id": target["mesh_artifact_id"],
                        "tool_mesh_artifact_id": tool["mesh_artifact_id"],
                    }
                elif name == "geometry.field_sphere":
                    sphere_args = FieldSphereArguments.model_validate(arguments)
                    parameters = {
                        "radius_mm": sphere_args.radius,
                        "center_mm": sphere_args.center,
                        "voxel_size_mm": sphere_args.voxel_size,
                        "half_width_voxels": sphere_args.half_width_voxels,
                    }
                    measurements = openvdb_adapter.run(
                        "field_sphere", parameters, vdb_path=vdb_path, mesh_path=mesh_path
                    )
                    openvdb_adapter.mesh_to_preview(mesh_path, preview_path)
                    output_representation = "openvdb_level_set"
                    object_id = created_object_id or self._id("obj")
                    recorded = sphere_args.model_dump(mode="json", exclude={"backend"})
                elif name in {"geometry.field_lattice", "geometry.field_lattice_calibrated"}:
                    if name == "geometry.field_lattice_calibrated":
                        physical_args = CalibratedLatticeArguments.model_validate(arguments)
                        clip_mesh = temporary / "clip-box.npz"
                        openvdb_adapter.create_clip_box_arrays(physical_args.size, clip_mesh)
                        measurements = openvdb_adapter.run(
                            "field_lattice_calibrated",
                            physical_args.model_dump(mode="json"),
                            vdb_path=vdb_path,
                            mesh_path=mesh_path,
                            clip_mesh_arrays_path=clip_mesh,
                        )
                        mesh_evidence = openvdb_adapter.mesh_to_preview(mesh_path, preview_path)
                        if not mesh_evidence["watertight"]:
                            raise EngineError(
                                "calibration_failed", "Lattice extraction is not closed"
                            )
                        achieved = mesh_evidence["volume_mm3"] / measurements["clip_volume_mm3"]
                        measurements["measured_relative_density"] = achieved
                        if (
                            physical_args.relative_density is not None
                            and abs(achieved - physical_args.relative_density)
                            > physical_args.density_tolerance
                        ):
                            raise EngineError(
                                "calibration_failed",
                                "Measured lattice density misses the requested tolerance; reduce voxel_size",
                            )
                        local_profile = measurements.get("local_density_profile", [])
                        if any(physical_args.relative_density_gradient) and (
                            len(local_profile) != 3
                            or any(
                                abs(
                                    sample["sampled_relative_density"]
                                    - sample["target_relative_density"]
                                )
                                > physical_args.density_tolerance
                                for sample in local_profile
                            )
                        ):
                            raise EngineError(
                                "calibration_failed",
                                "Measured local lattice density misses the requested gradient tolerance; reduce voxel_size",
                            )
                        measurements["density_tolerance"] = physical_args.density_tolerance
                        output_representation = "openvdb_level_set"
                        object_id = created_object_id or self._id("obj")
                        recorded = physical_args.model_dump(mode="json", exclude={"backend"})
                    else:
                        lattice_args = FieldLatticeArguments.model_validate(arguments)
                        clip_mesh = temporary / "clip-box.npz"
                        openvdb_adapter.create_clip_box_arrays(lattice_args.size, clip_mesh)
                        parameters = {
                            "family": lattice_args.family,
                            "size_mm": lattice_args.size,
                            "cell_size_mm": lattice_args.cell_size,
                            "voxel_size_mm": lattice_args.voxel_size,
                            "surface_threshold": lattice_args.surface_threshold,
                            "density_gradient": lattice_args.density_gradient,
                            "orientation_deg": lattice_args.orientation_deg,
                        }
                        measurements = openvdb_adapter.run(
                            "field_lattice",
                            parameters,
                            vdb_path=vdb_path,
                            mesh_path=mesh_path,
                            clip_mesh_arrays_path=clip_mesh,
                        )
                        openvdb_adapter.mesh_to_preview(mesh_path, preview_path)
                        output_representation = "openvdb_level_set"
                        object_id = created_object_id or self._id("obj")
                        recorded = lattice_args.model_dump(mode="json", exclude={"backend"})
                elif name == "geometry.field_from_mesh":
                    conversion_args = FieldFromMeshArguments.model_validate(arguments)
                    source = next(
                        (item for item in objects if item["id"] == conversion_args.object_id), None
                    )
                    if source is None:
                        raise EngineError("not_found", "Mesh source object does not exist")
                    if source["representation"] != "manifold_mesh" or not source.get(
                        "mesh_artifact_id"
                    ):
                        raise EngineError(
                            "unsupported_operation",
                            "Mesh-to-field conversion requires an authoritative manifold mesh",
                        )
                    arrays_path = temporary / "source-mesh.npz"
                    openvdb_adapter.mesh_arrays(
                        self.artifact(request.workspace_id, source["mesh_artifact_id"]),
                        arrays_path,
                        conversion_args.voxel_size,
                    )
                    parameters = {
                        "voxel_size_mm": conversion_args.voxel_size,
                        "half_width_voxels": conversion_args.half_width_voxels,
                    }
                    measurements = openvdb_adapter.run(
                        "field_from_mesh",
                        parameters,
                        vdb_path=vdb_path,
                        mesh_path=mesh_path,
                        mesh_arrays_path=arrays_path,
                    )
                    openvdb_adapter.mesh_to_preview(mesh_path, preview_path)
                    output_representation = "openvdb_level_set"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        **conversion_args.model_dump(mode="json", exclude={"backend"}),
                        "source_mesh_artifact_id": source["mesh_artifact_id"],
                    }
                elif name == "geometry.field_boolean":
                    boolean_args = FieldBooleanArguments.model_validate(arguments)
                    target = next(
                        (item for item in objects if item["id"] == boolean_args.target_id), None
                    )
                    tool = next(
                        (item for item in objects if item["id"] == boolean_args.tool_id), None
                    )
                    if target is None or tool is None:
                        raise EngineError(
                            "not_found", "Field operands must exist in the source revision"
                        )
                    if any(
                        item["representation"] != "openvdb_level_set" for item in (target, tool)
                    ):
                        raise EngineError(
                            "unsupported_operation", "OpenVDB booleans require two level-set fields"
                        )
                    if (
                        target["measurements"]["voxel_size_mm"]
                        != tool["measurements"]["voxel_size_mm"]
                    ):
                        raise EngineError(
                            "representation_mismatch",
                            "OpenVDB operands require matching voxel sizes",
                        )
                    if boolean_args.mode == "smooth_union":
                        sharpness = boolean_args.sharpness_per_mm
                        if sharpness is None:
                            raise EngineError(
                                "invalid_input", "smooth_union requires sharpness_per_mm"
                            )
                        required_band = 3 / sharpness
                        if (
                            min(
                                target["measurements"]["background_mm"],
                                tool["measurements"]["background_mm"],
                            )
                            < required_band
                        ):
                            raise EngineError(
                                "invalid_input",
                                "Smooth-union operands need a narrow band of at least 3/k mm; increase half_width_voxels or sharpness_per_mm",
                            )
                    if not target.get("field_artifact_id") or not tool.get("field_artifact_id"):
                        raise EngineError(
                            "unsupported_operation",
                            "Field operand lacks its authoritative VDB artifact",
                        )
                    voxel_size = target["measurements"]["voxel_size_mm"][0]
                    parameters = {
                        "mode": boolean_args.mode,
                        "sharpness_per_mm": boolean_args.sharpness_per_mm,
                        "voxel_size_mm": voxel_size,
                    }
                    measurements = openvdb_adapter.run(
                        "field_boolean",
                        parameters,
                        vdb_path=vdb_path,
                        mesh_path=mesh_path,
                        target_vdb_path=self.artifact(
                            request.workspace_id, target["field_artifact_id"]
                        ),
                        tool_vdb_path=self.artifact(
                            request.workspace_id, tool["field_artifact_id"]
                        ),
                    )
                    openvdb_adapter.mesh_to_preview(mesh_path, preview_path)
                    object_id, consumed_id = boolean_args.target_id, boolean_args.tool_id
                    output_representation = "openvdb_level_set"
                    recorded = {
                        **boolean_args.model_dump(mode="json", exclude={"backend"}),
                        "target_field_artifact_id": target["field_artifact_id"],
                        "tool_field_artifact_id": tool["field_artifact_id"],
                    }
                else:
                    mesh_args = FieldToMeshArguments.model_validate(arguments)
                    source = next(
                        (item for item in objects if item["id"] == mesh_args.object_id), None
                    )
                    if source is None:
                        raise EngineError("not_found", "Field source object does not exist")
                    if source["representation"] != "openvdb_level_set" or not source.get(
                        "field_artifact_id"
                    ):
                        raise EngineError(
                            "unsupported_operation",
                            "Field-to-mesh conversion requires an authoritative OpenVDB level set",
                        )
                    extracted = temporary / "extracted.obj"
                    measurements = openvdb_adapter.run(
                        "field_to_mesh",
                        {"adaptivity": mesh_args.adaptivity},
                        vdb_path=vdb_path,
                        mesh_path=extracted,
                        source_vdb_path=self.artifact(
                            request.workspace_id, source["field_artifact_id"]
                        ),
                    )
                    measurements = {
                        **measurements,
                        **validate_mesh(extracted, preview_path, mesh_path),
                        "conversion_backend": "openvdb",
                    }
                    output_representation = "manifold_mesh"
                    object_id = created_object_id or self._id("obj")
                    recorded = {
                        **mesh_args.model_dump(mode="json", exclude={"backend"}),
                        "source_field_artifact_id": source["field_artifact_id"],
                        "voxel_size_mm": source["measurements"]["voxel_size_mm"],
                    }
            except (ValidationError, InvalidGeometry) as exc:
                raise EngineError("invalid_input", str(exc), operation.id) from exc
            except (
                BackendFailure,
                OccBackendFailure,
                OpenVDBBackendFailure,
                OSError,
                ValueError,
            ) as exc:
                raise EngineError("backend_failure", str(exc), operation.id) from exc

            if target is None and len(objects) >= MAX_WORKSPACE_OBJECTS:
                raise EngineError("resource_limit", "Workspace object limit is 64")
            if output_representation == "opencascade_brep":
                payloads = [
                    ("model/step", ".step", step_path.read_bytes()),
                    ("model/gltf-binary", ".glb", preview_path.read_bytes()),
                ]
            elif output_representation == "openvdb_level_set":
                payloads = [
                    ("application/x-openvdb", ".vdb", vdb_path.read_bytes()),
                    ("model/gltf-binary", ".glb", preview_path.read_bytes()),
                ]
            else:
                payloads = [
                    ("model/obj", ".obj", mesh_path.read_bytes()),
                    ("model/gltf-binary", ".glb", preview_path.read_bytes()),
                ]
            if source_upload is not None:
                # The exact uploaded bytes remain managed independently of the canonical mesh.
                source_type, source_extension, source_data = source_upload
                payloads.append((source_type, ".source" + source_extension, source_data))
            published: list[tuple[str, str, str, int]] = []
            ids_by_extension: dict[str, str] = {}
            for media_type, extension, data in payloads:
                content_hash = hashlib.sha256(data).hexdigest()
                artifact_id = self._id("art")
                artifact_path = self.root / "artifacts" / f"{content_hash}{extension}"
                if not artifact_path.exists():
                    temporary_artifact = self.root / "artifacts" / f".{uuid.uuid4().hex}.tmp"
                    temporary_artifact.write_bytes(data)
                    os.replace(temporary_artifact, artifact_path)
                ids_by_extension[extension] = artifact_id
                published.append(
                    (artifact_id, media_type, f"artifacts/{content_hash}{extension}", len(data))
                )

            new_document = json.loads(json.dumps(document))
            bounds = measurements["bounds_mm"]
            size_mm = [bounds[1][axis] - bounds[0][axis] for axis in range(3)]
            updated = {
                **(target or {}),
                "id": object_id,
                "label": target["label"] if target else primitive.replace("_", " ").title(),
                "primitive": primitive,
                "representation": output_representation,
                "size_mm": size_mm,
                "preview_artifact_id": ids_by_extension[".glb"],
                "measurements": measurements,
            }
            if source_upload is not None:
                updated["source_artifact_id"] = ids_by_extension[".source" + source_upload[1]]
                recorded["source_artifact_id"] = updated["source_artifact_id"]
                original_arguments = {
                    **(
                        {"component_path": original_arguments.get("component_path")}
                        if name == "geometry.cad_import"
                        else {
                            "format": recorded["format"],
                            "source_unit": recorded["source_unit"],
                        }
                    ),
                    "source_up_axis": recorded["source_up_axis"],
                    "source_artifact_id": updated["source_artifact_id"],
                }
            if output_representation == "opencascade_brep":
                updated["native_artifact_id"] = ids_by_extension[".step"]
                updated["label"] = (
                    next(
                        (
                            node["name"]
                            for node in measurements["step_import"]["hierarchy"]
                            if node["path"] == recorded["component_path"] and node["name"]
                        ),
                        "Imported CAD",
                    )
                    if name == "geometry.cad_import"
                    else "Reconstructed Faceted CAD"
                )
            elif output_representation == "openvdb_level_set":
                updated["field_artifact_id"] = ids_by_extension[".vdb"]
                updated.pop("mesh_artifact_id", None)
            else:
                updated["mesh_artifact_id"] = ids_by_extension[".obj"]
                updated.pop("field_artifact_id", None)
            if target is None:
                new_document["objects"].append(updated)
            else:
                new_document["objects"] = [
                    updated if item["id"] == object_id else item
                    for item in new_document["objects"]
                    if item["id"] != consumed_id
                ]
            new_document["operations"].append(
                {
                    "id": operation.id,
                    "name": name,
                    "version": 1,
                    "object_id": object_id,
                    "parameters": recorded,
                    "arguments": original_arguments,
                    "parameter_dependencies": sorted(dependencies),
                }
            )
            if dependencies and "rebuild_base_revision" not in new_document:
                new_document["rebuild_base_revision"] = request.source_revision
            output: dict[str, Any] = {
                "object_id": object_id,
                **({"removed_object_ids": [consumed_id]} if consumed_id else {}),
                "artifact_id": ids_by_extension[".glb"],
                "measurements": measurements,
            }
            source_key, source_extension = {
                "opencascade_brep": ("native_artifact_id", ".step"),
                "openvdb_level_set": ("field_artifact_id", ".vdb"),
                "manifold_mesh": ("mesh_artifact_id", ".obj"),
            }[output_representation]
            output[source_key] = ids_by_extension[source_extension]
            if source_upload is not None:
                output["source_artifact_id"] = updated["source_artifact_id"]
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "result_revision": self._id("rev"),
                "outputs": {operation.id: output},
            }
            return self._commit(request, digest, new_document, published, result)

    def _set_parameter(
        self, request: ExecuteRequest, digest: str, document: dict[str, Any]
    ) -> dict[str, Any]:
        operation = request.operations[0]
        try:
            change = SetParameterArguments.model_validate(operation.arguments)
            definitions = {
                **document.get("parameter_definitions", {}),
                change.name: change.definition.model_dump(exclude_none=True),
            }
            resolved = evaluate(definitions)
        except ValueError as exc:
            raise EngineError("invalid_input", str(exc)) from exc
        new_document = json.loads(json.dumps(document))
        new_document["parameter_definitions"] = definitions
        new_document["parameters"].update(resolved)
        published: list[tuple[str, str, str, int]] = []
        rebuilt: list[str] = []
        base_id = document.get("rebuild_base_revision")
        if base_id is not None:
            base = self.revision(request.workspace_id, base_id)["document"]
            history = document["operations"][len(base["operations"]) :]
            modeling = [item for item in history if item["name"] != "document.set_parameter"]
            deadline = time.monotonic() + PARAMETRIC_REBUILD_TIMEOUT_SECONDS
            with tempfile.TemporaryDirectory(prefix="ugde-rebuild-") as temporary:
                staged, old_artifacts = self._staged_copy(Path(temporary))
                seed_id = self._id("rev")
                seed_document = json.loads(json.dumps(base))
                seed_document["parameter_definitions"] = definitions
                seed_document["parameters"].update(resolved)
                with staged._connect() as connection:
                    connection.execute(
                        "INSERT INTO revisions "
                        "(id, workspace_id, parent_id, document, sequence) VALUES (?,?,?,?,?)",
                        (
                            seed_id,
                            request.workspace_id,
                            request.source_revision,
                            json.dumps(seed_document),
                            staged._next_revision_sequence(connection, request.workspace_id),
                        ),
                    )
                    staged._move_pointer(
                        connection,
                        request.workspace_id,
                        request.target_pointer,
                        seed_id,
                        request.expected_revision,
                    )
                revision = seed_id
                for record in modeling:
                    if time.monotonic() >= deadline:
                        raise EngineError(
                            "resource_limit", "Parametric rebuild exceeded 300 seconds"
                        )
                    replay = ExecuteRequest.model_validate(
                        {
                            "workspace_id": request.workspace_id,
                            "source_revision": revision,
                            "expected_revision": revision,
                            "target_pointer": request.target_pointer,
                            "idempotency_key": self._id("rebuild"),
                            "operations": [
                                {
                                    "object": record.get("object_metadata"),
                                    "id": record["id"],
                                    "name": record["name"],
                                    "version": record["version"],
                                    "arguments": record["arguments"],
                                }
                            ],
                        }
                    )
                    result = staged._execute(replay, created_object_id=record["object_id"])
                    if time.monotonic() >= deadline:
                        raise EngineError(
                            "resource_limit", "Parametric rebuild exceeded 300 seconds"
                        )
                    revision = result["result_revision"]
                    rebuilt.append(record["id"])
                rebuilt_document = staged.revision(request.workspace_id, revision)["document"]
                updated_records = {item["id"]: item for item in rebuilt_document["operations"]}
                new_document["objects"] = rebuilt_document["objects"]
                new_document["groups"] = rebuilt_document.get("groups", [])
                new_document["parameters"] = rebuilt_document["parameters"]
                if "assembly" in rebuilt_document:
                    new_document["assembly"] = rebuilt_document["assembly"]
                else:
                    new_document.pop("assembly", None)
                new_document["operations"] = [
                    updated_records.get(item["id"], item) for item in document["operations"]
                ]
                published = self._import_artifacts(staged, request.workspace_id, old_artifacts)
        new_document["operations"].append(
            {
                "id": operation.id,
                "name": operation.name,
                "version": 1,
                "parameters": {"name": change.name, "definition": definitions[change.name]},
                "arguments": operation.arguments,
            }
        )
        result = {
            "status": "succeeded",
            "execution_id": self._id("exec"),
            "workspace_id": request.workspace_id,
            "source_revision": request.source_revision,
            "result_revision": self._id("rev"),
            "outputs": {
                operation.id: {
                    "parameters": resolved,
                    "rebuilt_operation_ids": rebuilt,
                    "object_ids": [item["id"] for item in new_document["objects"]],
                }
            },
        }
        return self._commit(request, digest, new_document, published, result)

    def _staged_copy(self, root: Path) -> tuple[Engine, set[str]]:
        staged = Engine(root, artifact_source=self)
        with self._connect() as source, staged._connect() as destination:
            source.backup(destination)
            known = {row["id"] for row in destination.execute("SELECT id FROM artifacts")}
        return staged, known

    def _import_artifacts(
        self, staged: Engine, workspace_id: str, known: set[str]
    ) -> list[tuple[str, str, str, int]]:
        # Intermediate assets remain reachable from operation outputs and Boolean history.
        with staged._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts WHERE workspace_id=?", (workspace_id,)
            ).fetchall()
        published = []
        for row in rows:
            if row["id"] in known:
                continue
            data = (staged.root / row["relative_path"]).read_bytes()
            path = self.root / row["relative_path"]
            if not path.exists():
                pending = path.parent / f".{uuid.uuid4().hex}.tmp"
                pending.write_bytes(data)
                os.replace(pending, path)
            published.append((row["id"], row["mime_type"], row["relative_path"], len(data)))
        return published

    def _batch(
        self, request: ExecuteRequest, digest: str, document: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            preflight(request.operations, document)
        except BatchInputError as exc:
            raise EngineError("invalid_input", str(exc), exc.operation_id) from exc
        with tempfile.TemporaryDirectory(prefix="ugde-batch-") as temporary:
            staged, known = self._staged_copy(Path(temporary))
            revision = request.source_revision
            outputs: dict[str, Any] = {}
            for operation in request.operations:
                try:
                    arguments = resolve_results(operation.arguments, outputs)
                    step = request.model_copy(
                        update={
                            "source_revision": revision,
                            "selection": None,
                            "expected_revision": revision,
                            "idempotency_key": self._id("batch"),
                            "operations": [
                                operation.model_copy(
                                    update={
                                        "arguments": arguments,
                                        "object": resolve_results(operation.object, outputs)
                                        if operation.object is not None
                                        else None,
                                    }
                                )
                            ],
                        }
                    )
                    result = staged._execute(step)
                    revision = result["result_revision"]
                    outputs[operation.id] = result["outputs"][operation.id]
                except (OSError, ValueError) as exc:
                    raise EngineError("backend_failure", str(exc), operation.id) from exc
                except EngineError as exc:
                    raise EngineError(exc.code, str(exc), operation.id) from exc
            new_document = staged.revision(request.workspace_id, revision)["document"]
            base_id = new_document.get("rebuild_base_revision")
            if base_id is not None:
                with self._connect() as connection:
                    public = connection.execute(
                        "SELECT 1 FROM revisions WHERE workspace_id=? AND id=?",
                        (request.workspace_id, base_id),
                    ).fetchone()
                if public is None:
                    base_id = request.source_revision
                    new_document["rebuild_base_revision"] = base_id
            published = self._import_artifacts(staged, request.workspace_id, known)
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "result_revision": self._id("rev"),
                "outputs": outputs,
            }
            return self._commit(request, digest, new_document, published, result)

    def _commit(
        self,
        request: ExecuteRequest,
        digest: str,
        new_document: dict[str, Any],
        published: list[tuple[str, str, str, int]],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        revision_id = result["result_revision"]
        try:
            if len(request.operations) == 1:
                operation = request.operations[0]
                if operation.object is not None:
                    values = ObjectMetadata.model_validate(operation.object)
                    identity = result.get("outputs", {}).get(operation.id, {}).get("object_id")
                    item = project.nodes(new_document).get(identity)
                    if item is None:
                        raise ValueError("Object metadata requires an existing object output")
                    project.metadata(item, values)
                    for record in new_document["operations"]:
                        if record["id"] == operation.id:
                            record["object_metadata"] = operation.object
            project.validate_structure(new_document)
            if len(new_document["objects"]) > MAX_WORKSPACE_OBJECTS:
                raise ValueError("Project exceeds its object limit")
            self._update_instances(request.workspace_id, new_document, published)
        except (ValueError, OSError, BackendFailure, OccBackendFailure) as exc:
            raise EngineError("dependency_error", str(exc)) from exc
        previous_nodes = project.nodes(
            self.revision(request.workspace_id, request.source_revision)["document"]
        )
        current_nodes = project.nodes(new_document)
        result["affected_objects"] = [
            {"id": identity, "name": item.get("label", identity)}
            for identity, item in current_nodes.items()
            if previous_nodes.get(identity) != item
        ]
        result["removed_object_ids"] = sorted(set(previous_nodes) - set(current_nodes))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = self._prior(
                connection, request.workspace_id, request.idempotency_key, digest
            )
            if previous is not None:
                return previous
            self._move_pointer(
                connection,
                request.workspace_id,
                request.target_pointer,
                revision_id,
                request.expected_revision,
            )
            connection.execute(
                "INSERT INTO revisions "
                "(id, workspace_id, parent_id, document, sequence) VALUES (?,?,?,?,?)",
                (
                    revision_id,
                    request.workspace_id,
                    request.source_revision,
                    json.dumps(new_document),
                    self._next_revision_sequence(connection, request.workspace_id),
                ),
            )
            for published_id, media_type, relative_path, size_bytes in published:
                connection.execute(
                    "INSERT OR IGNORE INTO artifacts VALUES (?,?,?,?,?,?)",
                    (
                        published_id,
                        request.workspace_id,
                        revision_id,
                        media_type,
                        relative_path,
                        size_bytes,
                    ),
                )
            connection.execute(
                "INSERT INTO executions VALUES (?,?,?,?)",
                (request.workspace_id, request.idempotency_key, digest, json.dumps(result)),
            )
        return result

    @staticmethod
    def _pointer(connection: sqlite3.Connection, workspace_id: str, name: str) -> str:
        if name == "main":
            row = connection.execute(
                "SELECT main_revision AS revision_id FROM workspaces WHERE id=?", (workspace_id,)
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT revision_id FROM revision_pointers WHERE workspace_id=? AND name=?",
                (workspace_id, name),
            ).fetchone()
        if row is None:
            raise EngineError("not_found", "Workspace or target pointer does not exist")
        return str(row["revision_id"])

    @staticmethod
    def _move_pointer(
        connection: sqlite3.Connection, workspace_id: str, name: str, revision: str, expected: str
    ) -> None:
        if name == "main":
            updated = connection.execute(
                "UPDATE workspaces SET main_revision=? WHERE id=? AND main_revision=?",
                (revision, workspace_id, expected),
            )
        else:
            updated = connection.execute(
                "UPDATE revision_pointers SET revision_id=? WHERE workspace_id=? AND name=? AND revision_id=?",
                (revision, workspace_id, name, expected),
            )
        if updated.rowcount != 1:
            raise EngineError("revision_conflict", "Target pointer changed during execution")

    def _revision_action(self, request: ExecuteRequest, digest: str) -> dict[str, Any]:
        operation = request.operations[0]
        try:
            if operation.name == "revision.fork":
                name = ForkArguments.model_validate(operation.arguments).pointer
                selected = request.source_revision
            else:
                name = request.target_pointer
                selected = PromoteArguments.model_validate(operation.arguments).revision_id
        except ValidationError as exc:
            raise EngineError("invalid_input", str(exc)) from exc
        self.revision(request.workspace_id, selected)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = self._prior(
                connection, request.workspace_id, request.idempotency_key, digest
            )
            if previous is not None:
                return previous
            if (
                self._pointer(connection, request.workspace_id, request.target_pointer)
                != request.expected_revision
            ):
                raise EngineError("revision_conflict", "Target pointer has changed")
            if operation.name == "revision.fork":
                if (
                    name == "main"
                    or connection.execute(
                        "SELECT 1 FROM revision_pointers WHERE workspace_id=? AND name=?",
                        (request.workspace_id, name),
                    ).fetchone()
                    is not None
                ):
                    raise EngineError("revision_conflict", "Pointer name already exists")
                count = connection.execute(
                    "SELECT count(*) FROM revision_pointers WHERE workspace_id=?",
                    (request.workspace_id,),
                ).fetchone()[0]
                if count >= MAX_WORKSPACE_POINTERS - 1:
                    raise EngineError("resource_limit", "Workspace pointer limit is 16")
                connection.execute(
                    "INSERT INTO revision_pointers VALUES (?,?,?)",
                    (request.workspace_id, name, selected),
                )
            else:
                self._move_pointer(
                    connection, request.workspace_id, name, selected, request.expected_revision
                )
            result = {
                "status": "succeeded",
                "execution_id": self._id("exec"),
                "workspace_id": request.workspace_id,
                "source_revision": request.source_revision,
                "outputs": {operation.id: {"pointer": name, "revision_id": selected}},
            }
            connection.execute(
                "INSERT INTO executions VALUES (?,?,?,?)",
                (request.workspace_id, request.idempotency_key, digest, json.dumps(result)),
            )
            return result

    def compare_revisions(self, request: CompareRevisionsRequest) -> dict[str, Any]:
        left = self.revision(request.workspace_id, request.left_revision)["document"]
        right = self.revision(request.workspace_id, request.right_revision)["document"]
        return compare_documents(request, left, right)

    def artifact(self, workspace_id: str, artifact_id: str) -> Path:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT relative_path FROM artifacts WHERE workspace_id=? AND id=?",
                (workspace_id, artifact_id),
            ).fetchone()
            if row is None:
                raise EngineError("not_found", "Artifact does not exist")
            relative_path: str = row["relative_path"]
            path = self.root / relative_path
            if not path.exists() and self._artifact_source is not None:
                return self._artifact_source.artifact(workspace_id, artifact_id)
            return path

    def artifact_media_type(self, workspace_id: str, artifact_id: str) -> str:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT mime_type FROM artifacts WHERE workspace_id=? AND id=?",
                (workspace_id, artifact_id),
            ).fetchone()
            if row is None:
                raise EngineError("not_found", "Artifact does not exist")
            return str(row["mime_type"])
