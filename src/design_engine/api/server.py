"""Local HTTP and MCP entry points for the first geometry slice."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from mcp.server.mcpserver import MCPServer

from design_engine.application import Engine, EngineError
from design_engine.contracts import CreateWorkspaceRequest, ExecuteRequest
from design_engine.registry import OPERATIONS


def build_app(data_root: Path | None = None) -> FastAPI:
    engine = Engine(data_root or Path(os.environ.get("UGDE_DATA_DIR", ".data")))
    mcp = MCPServer("Universal Generative Design Engine", version="0.1.0")

    def capabilities() -> dict[str, Any]:
        available = {definition.name: definition.capability() for definition in OPERATIONS.values()}
        available["opencascade"] = {
            "status": "unverified",
            "reason": (
                "pythonocc-core worker environment is not qualified for the pinned Python runtime; "
                "this slice uses the qualified Manifold route"
            ),
        }
        available["pyvista.snapshot"] = {
            "status": "unverified",
            "reason": "Headless render not qualified",
        }
        return available

    @mcp.tool()
    def engine_get_capabilities() -> dict[str, Any]:
        """List the geometry operations currently available to this local server."""
        return capabilities()

    @mcp.tool()
    def engine_initialize_workspace(idempotency_key: str) -> dict[str, Any]:
        """Create an empty design workspace with a main revision."""
        return engine.create_workspace(idempotency_key)

    @mcp.tool()
    def engine_execute(request: ExecuteRequest) -> dict[str, Any]:
        """Apply one validated geometry mutation to an expected revision."""
        try:
            return engine.execute(request)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_generate_primitive(request: ExecuteRequest) -> dict[str, Any]:
        """Create a qualified Manifold primitive through the shared operation path."""
        if request.operations[0].name not in {
            "geometry.box",
            "geometry.sphere",
            "geometry.cylinder",
        }:
            return {
                "status": "failed",
                "error": {
                    "code": "invalid_input",
                    "message": "Expected geometry.box, geometry.sphere, or geometry.cylinder",
                },
            }
        return engine_execute(request)

    @mcp.tool()
    def engine_update_feature(request: ExecuteRequest) -> dict[str, Any]:
        """Update box width through the shared operation path."""
        if request.operations[0].name != "document.set_width":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected document.set_width"},
            }
        return engine_execute(request)

    @mcp.tool()
    def engine_get_workspace(workspace_id: str) -> dict[str, Any]:
        """Read the current main revision of a workspace."""
        try:
            return engine.workspace(workspace_id)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_get_revision(workspace_id: str, revision_id: str) -> dict[str, Any]:
        """Read the design document for an immutable revision."""
        try:
            return engine.revision(workspace_id, revision_id)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_measure_geometry(
        workspace_id: str, revision_id: str, object_id: str
    ) -> dict[str, Any]:
        """Read native geometry measurements stored for a revision's object."""
        try:
            objects = engine.revision(workspace_id, revision_id)["document"]["objects"]
            found = next((item for item in objects if item["id"] == object_id), None)
            if found is None:
                raise EngineError("not_found", "Object does not exist in revision")
            return {
                "revision_id": revision_id,
                "object_id": object_id,
                "measurements": found["measurements"],
            }
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    mcp_app = mcp.streamable_http_app(streamable_http_path="/", json_response=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            yield

    app = FastAPI(lifespan=lifespan)

    @app.get("/api/capabilities")
    def get_capabilities() -> dict[str, Any]:
        return capabilities()

    @app.get("/api/workspaces/{workspace_id}")
    def get_workspace(workspace_id: str) -> dict[str, Any]:
        try:
            return engine.workspace(workspace_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.get("/api/workspaces/{workspace_id}/revisions/{revision_id}")
    def get_revision(workspace_id: str, revision_id: str) -> dict[str, Any]:
        try:
            return engine.revision(workspace_id, revision_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.get("/api/workspaces/{workspace_id}/artifacts/{artifact_id}")
    def get_artifact(workspace_id: str, artifact_id: str) -> FileResponse:
        try:
            return FileResponse(
                engine.artifact(workspace_id, artifact_id), media_type="model/gltf-binary"
            )
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/workspaces")
    def create_workspace(request: CreateWorkspaceRequest) -> dict[str, Any]:
        return engine.create_workspace(request.idempotency_key)

    @app.post("/api/execute")
    def execute(request: ExecuteRequest) -> dict[str, Any]:
        try:
            return engine.execute(request)
        except EngineError as exc:
            code = 409 if exc.code.endswith("conflict") else 400
            raise HTTPException(
                status_code=code, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    app.mount("/mcp", mcp_app)
    return app


app = build_app()
