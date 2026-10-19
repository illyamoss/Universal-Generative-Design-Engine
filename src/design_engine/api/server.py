"""Local HTTP and MCP entry points for the first geometry slice."""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.utilities.types import Image
from mcp.types import CallToolResult, TextContent

from design_engine.adapters.job_store import JobStoreError
from design_engine.adapters.runtime import status as runtime_status
from design_engine.analysis_contracts import AnalysisRequest
from design_engine.application import Engine, EngineError
from design_engine.contracts import (
    CompareRevisionsRequest,
    CreateWorkspaceRequest,
    ExecuteRequest,
    RenameWorkspaceRequest,
)
from design_engine.delivery_contracts import DeliveryRequest
from design_engine.inspection_contracts import InspectRequest
from design_engine.jobs import AnalysisJobs
from design_engine.project_contracts import ViewerSelection
from design_engine.registry import OPERATIONS


def build_app(data_root: Path | None = None) -> FastAPI:
    engine = Engine(data_root or Path(os.environ.get("UGDE_DATA_DIR", ".data")))
    jobs = AnalysisJobs(engine, os.environ.get("UGDE_BROKER_URL", "redis://127.0.0.1:6379/0"))
    mcp = MCPServer(
        "Universal Generative Design Engine",
        version="0.1.0",
        instructions=(
            "Model through MCP only: no computer use, browser automation/screenshots, source/tests "
            "or local geometry scripts. Use engine_snapshot; on failure report it and use measurements. "
            "Opening the viewer URL once is allowed. Exempt explicit engine/UI development. "
            "New project: call engine_initialize_workspace first; immediately send its viewer_url "
            "as a clickable link before modeling/discovery. Never reuse the open workspace for a new project. "
            "Small edit: resolve current project context, part and parameter; atomic edit; relevant "
            "measurement; finish. New design: brief plan; coherent batches with named references; "
            "milestone checks and an overall snapshot. Extra views/corrections need a concrete issue. "
            "Avoid per-primitive calls when batching works. Physics/optimization only when requested "
            "or needed for promised conclusions; check runtime first. Reuse session schemas/context; "
            "refresh after reconnect, conflict, selection or schema changes. Resolve pronouns through "
            "explicit viewer context, never the first object. Freeze selection_token in "
            "engine_execute.selection; preserve expected revision and instance/definition scope. "
            "Name/group/color parts and preserve interfaces. Never weaken validity, revision or "
            "evidence checks. Finish when the requested outcome and proportional checks are met."
        ),
    )

    def capabilities() -> dict[str, Any]:
        available = {definition.name: definition.capability() for definition in OPERATIONS.values()}
        readiness = runtime_status()
        for name, capability in available.items():
            if name != "optimization.topology" and name.startswith(
                ("analysis.", "optimization.", "mesh.")
            ):
                capability["runtime_readiness"] = readiness
        return available

    @mcp.tool()
    def engine_get_runtime_status() -> dict[str, Any]:
        """Check actual solver-image, Docker, broker and analysis-queue worker readiness."""
        return runtime_status()

    @mcp.tool()
    def engine_get_capabilities() -> dict[str, Any]:
        """List operation contracts, qualification scope and current analysis-service readiness."""
        return capabilities()

    @mcp.tool()
    def engine_initialize_workspace(
        idempotency_key: str, name: str = "Untitled workspace"
    ) -> dict[str, Any]:
        """Start a new named project; send its viewer_url immediately before modeling."""
        workspace = engine.create_workspace(idempotency_key, name)
        viewer_base = os.environ.get(
            "UGDE_VIEWER_URL", f"http://127.0.0.1:{os.environ.get('UGDE_VIEWER_PORT', '5173')}"
        ).rstrip("/")
        return {**workspace, "viewer_url": f"{viewer_base}/#{workspace['workspace_id']}"}

    @mcp.tool()
    def engine_execute(request: ExecuteRequest) -> dict[str, Any]:
        """Apply a validated atomic mutation batch to an expected revision."""
        try:
            return engine.execute(request)
        except EngineError as exc:
            return {
                "status": "failed",
                "error": {
                    "code": exc.code,
                    "message": str(exc),
                    **({"operation_id": exc.operation_id} if exc.operation_id else {}),
                },
            }

    @mcp.tool()
    def engine_inspect(request: InspectRequest) -> dict[str, Any]:
        """Measure geometry or derive revision-pinned inspection and analysis evidence."""
        try:
            return engine.inspect(request)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_submit_analysis(request: AnalysisRequest) -> dict[str, Any]:
        """Queue a revision-pinned analysis and return its durable job identity."""
        try:
            return jobs.submit(request)
        except (EngineError, JobStoreError) as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_optimize(request: AnalysisRequest) -> dict[str, Any]:
        """Queue a qualified OpenMDAO parameter sweep or derivative-free study."""
        if not request.operation.name.startswith("optimization."):
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected optimization operation"},
            }
        try:
            return jobs.submit(request)
        except (EngineError, JobStoreError) as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_run_async_simulation(request: AnalysisRequest) -> dict[str, Any]:
        """Queue the qualified CalculiX analysis through the shared job service."""
        if request.operation.name == "mesh.generate":
            return {
                "status": "failed",
                "error": {
                    "code": "invalid_input",
                    "message": "Expected structural or thermal analysis",
                },
            }
        return engine_submit_analysis(request)

    @mcp.tool()
    def engine_job_status(workspace_id: str, job_id: str) -> dict[str, Any]:
        """Read durable analysis job state and accepted evidence."""
        try:
            return jobs.store.get(workspace_id, job_id)
        except JobStoreError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_get_job(workspace_id: str, job_id: str) -> dict[str, Any]:
        """Read the existing analysis job status handler."""
        return engine_job_status(workspace_id, job_id)

    @mcp.tool()
    def engine_cancel_job(workspace_id: str, job_id: str) -> dict[str, Any]:
        """Cancel queued/running analysis and prevent cancelled publication."""
        try:
            return jobs.store.cancel(workspace_id, job_id)
        except JobStoreError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_retry_job(workspace_id: str, job_id: str) -> dict[str, Any]:
        """Explicitly retry a failed analysis within its bounded attempt budget."""
        try:
            return jobs.retry(workspace_id, job_id)
        except JobStoreError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_analyze(request: AnalysisRequest) -> dict[str, Any]:
        """Generate a solver mesh or run qualified static/steady thermal analysis."""
        try:
            return engine.analyze(request)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_generate_mesh(request: AnalysisRequest) -> dict[str, Any]:
        """Delegate mesh.generate to the shared analysis service."""
        if request.operation.name != "mesh.generate":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected mesh.generate"},
            }
        return engine_analyze(request)

    @mcp.tool()
    def engine_run_analysis(request: AnalysisRequest) -> dict[str, Any]:
        """Delegate a qualified structural/thermal operation to the analysis service."""
        if request.operation.name == "mesh.generate":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected an analysis operation"},
            }
        return engine_analyze(request)

    @mcp.tool()
    def engine_deliver(request: DeliveryRequest) -> dict[str, Any]:
        """Check a manufacturing profile or export a revision-pinned engineering package."""
        try:
            return engine.deliver(request)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_validate_manufacturing(request: DeliveryRequest) -> dict[str, Any]:
        """Run manufacturing.check through the shared delivery service."""
        if request.operation.name != "manufacturing.check":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected manufacturing.check"},
            }
        return engine_deliver(request)

    @mcp.tool()
    def engine_export_geometry(request: DeliveryRequest) -> dict[str, Any]:
        """Run artifact.export through the shared delivery service."""
        if request.operation.name != "artifact.export":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected artifact.export"},
            }
        return engine_deliver(request)

    @mcp.tool()
    def engine_snapshot(request: InspectRequest) -> CallToolResult:
        """Return a revision-pinned inspection.snapshot as native MCP image content."""
        if request.operation.name not in {"inspection.snapshot", "inspection.result_snapshot"}:
            return CallToolResult(
                content=[
                    TextContent(
                        type="text",
                        text="Expected inspection.snapshot or inspection.result_snapshot",
                    )
                ],
                is_error=True,
            )
        result = engine_inspect(request)
        if result["status"] != "succeeded":
            return CallToolResult(
                content=[TextContent(type="text", text=str(result["error"]))], is_error=True
            )
        output = result["outputs"][request.operation.id]
        return CallToolResult(
            content=[
                Image(
                    path=engine.artifact(request.workspace_id, output["artifact_id"])
                ).to_image_content()
            ],
            structured_content=result,
        )

    @mcp.tool()
    def engine_render_snapshot(request: InspectRequest) -> CallToolResult:
        """Render inspection.snapshot through the shared image/evidence handler."""
        return engine_snapshot(request)

    @mcp.tool()
    def engine_create_assembly(request: ExecuteRequest) -> dict[str, Any]:
        """Define a prescribed CAD assembly through assembly.define."""
        if len(request.operations) != 1 or request.operations[0].name != "assembly.define":
            return {
                "status": "failed",
                "error": {
                    "code": "invalid_input",
                    "message": "Expected one assembly.define operation",
                },
            }
        return engine_execute(request)

    @mcp.tool()
    def engine_define_joint(request: ExecuteRequest) -> dict[str, Any]:
        """Define/redefine attachment frames and joints with a complete assembly.define."""
        return engine_create_assembly(request)

    @mcp.tool()
    def engine_check_interference(request: InspectRequest) -> dict[str, Any]:
        """Check all assembly part pairs at a pinned configuration; excludes continuous motion."""
        if request.operation.name != "inspection.assembly_interference":
            return {
                "status": "failed",
                "error": {
                    "code": "invalid_input",
                    "message": "Expected inspection.assembly_interference",
                },
            }
        return engine_inspect(request)

    @mcp.tool()
    def engine_simulate_assembly_motion(request: InspectRequest) -> dict[str, Any]:
        """Simulate a revision-pinned assembly trajectory and check exact clearance at its samples."""
        if request.operation.name != "inspection.assembly_motion":
            return {
                "status": "failed",
                "error": {
                    "code": "invalid_input",
                    "message": "Expected inspection.assembly_motion",
                },
            }
        return engine_inspect(request)

    @mcp.tool()
    def engine_fork_revision(request: ExecuteRequest) -> dict[str, Any]:
        """Create a named alternative through revision.fork."""
        if len(request.operations) != 1 or request.operations[0].name != "revision.fork":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected revision.fork"},
            }
        return engine_execute(request)

    @mcp.tool()
    def engine_promote_revision(request: ExecuteRequest) -> dict[str, Any]:
        """Select an existing revision through revision.promote."""
        if len(request.operations) != 1 or request.operations[0].name != "revision.promote":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected revision.promote"},
            }
        return engine_execute(request)

    @mcp.tool()
    def engine_compare_revisions(request: CompareRevisionsRequest) -> dict[str, Any]:
        """Compare recorded measurements from two immutable workspace revisions."""
        try:
            return engine.compare_revisions(request)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_generate_primitive(request: ExecuteRequest) -> dict[str, Any]:
        """Create a registered primitive through the shared operation path."""
        if len(request.operations) != 1 or request.operations[0].name not in {
            "geometry.box",
            "geometry.cad_box",
            "geometry.cad_sphere",
            "geometry.cad_cylinder",
            "geometry.sphere",
            "geometry.cylinder",
        }:
            return {
                "status": "failed",
                "error": {
                    "code": "invalid_input",
                    "message": (
                        "Expected geometry.box, a registered CAD primitive, "
                        "geometry.sphere, or geometry.cylinder"
                    ),
                },
            }
        return engine_execute(request)

    @mcp.tool()
    def engine_update_feature(request: ExecuteRequest) -> dict[str, Any]:
        """Update box width through the shared operation path."""
        if len(request.operations) != 1 or request.operations[0].name != "document.set_width":
            return {
                "status": "failed",
                "error": {"code": "invalid_input", "message": "Expected document.set_width"},
            }
        return engine_execute(request)

    def project_read(method: Callable[..., dict[str, Any]], *arguments: Any) -> dict[str, Any]:
        try:
            return method(*arguments)
        except EngineError as exc:
            return {"status": "failed", "error": {"code": exc.code, "message": str(exc)}}

    @mcp.tool()
    def engine_list_projects() -> list[dict[str, Any]]:
        """List named projects and their main revisions; IDs retain workspace compatibility."""
        return engine.workspaces()

    @mcp.tool()
    def engine_get_viewer_contexts(workspace_id: str | None = None) -> list[dict[str, Any]]:
        """List explicit viewer contexts and frozen selection tokens; choose rather than guess."""
        return engine.viewer_contexts(workspace_id)

    @mcp.tool()
    def engine_get_project_context(
        workspace_id: str, context_id: str | None = None
    ) -> dict[str, Any]:
        """Read project/tree summary, studies and optional selected parts for an explicit viewer."""
        return project_read(engine.project_context, workspace_id, context_id)

    @mcp.tool()
    def engine_get_revision_history(workspace_id: str) -> dict[str, Any]:
        """Read every retained revision and named branch head in a project."""
        return project_read(engine.revision_history, workspace_id)

    @mcp.tool()
    def engine_get_model_tree(
        workspace_id: str, revision_id: str, offset: int = 0, limit: int = 64
    ) -> dict[str, Any]:
        """Read paged revision-owned part/assembly paths, instance links and appearance."""
        return project_read(engine.project_tree, workspace_id, revision_id, offset, limit)

    @mcp.tool()
    def engine_get_part(workspace_id: str, revision_id: str, object_id: str) -> dict[str, Any]:
        """Read a named part's actual features, editable parameters, measurements and instance relationships."""
        return project_read(engine.project_part, workspace_id, revision_id, object_id)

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

    @app.get("/api/runtime")
    def get_runtime_status() -> dict[str, Any]:
        return runtime_status()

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

    @app.get("/api/workspaces")
    def list_workspaces() -> list[dict[str, Any]]:
        return engine.workspaces()

    @app.patch("/api/workspaces/{workspace_id}")
    def rename_workspace(workspace_id: str, request: RenameWorkspaceRequest) -> dict[str, Any]:
        try:
            return engine.rename_workspace(workspace_id, request.name)
        except EngineError as exc:
            status = 404 if exc.code == "not_found" else 422
            raise HTTPException(
                status_code=status, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.get("/api/workspaces/{workspace_id}/revisions/{revision_id}")
    def get_revision(workspace_id: str, revision_id: str) -> dict[str, Any]:
        try:
            return engine.revision(workspace_id, revision_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    def project_http(result: dict[str, Any]) -> dict[str, Any]:
        if result.get("status") == "failed":
            error = result["error"]
            raise HTTPException(
                status_code=404 if error["code"] == "not_found" else 422, detail=error
            )
        return result

    @app.get("/api/workspaces/{workspace_id}/revisions/{revision_id}/simulations")
    def get_simulations(workspace_id: str, revision_id: str) -> dict[str, Any]:
        try:
            return engine.simulation_results(workspace_id, revision_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.get(
        "/api/workspaces/{workspace_id}/revisions/{revision_id}/simulations/{execution_id}/{operation_id}"
    )
    def get_simulation_frame(
        workspace_id: str, revision_id: str, execution_id: str, operation_id: str, frame: int = 0
    ) -> dict[str, Any]:
        try:
            return engine.simulation_frame(
                workspace_id, revision_id, execution_id, operation_id, frame
            )
        except EngineError as exc:
            raise HTTPException(
                status_code=404 if exc.code == "not_found" else 422,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    @app.get("/api/workspaces/{workspace_id}/context")
    def get_project_context(workspace_id: str, context_id: str | None = None) -> dict[str, Any]:
        return project_http(engine_get_project_context(workspace_id, context_id))

    @app.get("/api/workspaces/{workspace_id}/revisions/{revision_id}/tree")
    def get_model_tree(
        workspace_id: str, revision_id: str, offset: int = 0, limit: int = 64
    ) -> dict[str, Any]:
        return project_http(engine_get_model_tree(workspace_id, revision_id, offset, limit))

    @app.get("/api/workspaces/{workspace_id}/revisions/{revision_id}/parts/{object_id}")
    def get_part(workspace_id: str, revision_id: str, object_id: str) -> dict[str, Any]:
        return project_http(engine_get_part(workspace_id, revision_id, object_id))

    @app.post("/api/viewer-contexts/{context_id}/heartbeat")
    def heartbeat_viewer(context_id: str) -> dict[str, str]:
        try:
            return engine.heartbeat_viewer(context_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/viewer-contexts")
    def create_viewer_context(selection: ViewerSelection) -> dict[str, Any]:
        return update_viewer_context_value(selection, None)

    @app.put("/api/viewer-contexts/{context_id}")
    def update_viewer_context(context_id: str, selection: ViewerSelection) -> dict[str, Any]:
        return update_viewer_context_value(selection, context_id)

    def update_viewer_context_value(
        selection: ViewerSelection, context_id: str | None
    ) -> dict[str, Any]:
        try:
            return engine.set_viewer_selection(selection, context_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=409, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.get("/api/workspaces/{workspace_id}/revisions")
    def get_revision_history(workspace_id: str) -> dict[str, Any]:
        try:
            return engine.revision_history(workspace_id)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.get("/api/workspaces/{workspace_id}/artifacts/{artifact_id}")
    def get_artifact(workspace_id: str, artifact_id: str) -> FileResponse:
        try:
            return FileResponse(
                engine.artifact(workspace_id, artifact_id),
                media_type=engine.artifact_media_type(workspace_id, artifact_id),
            )
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/workspaces")
    def create_workspace(request: CreateWorkspaceRequest) -> dict[str, Any]:
        try:
            return engine.create_workspace(request.idempotency_key, request.name)
        except EngineError as exc:
            raise HTTPException(
                status_code=422, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/workspaces/{workspace_id}/compare")
    def compare_revisions(workspace_id: str, request: CompareRevisionsRequest) -> dict[str, Any]:
        if workspace_id != request.workspace_id:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_input", "message": "Workspace identity differs"},
            )
        try:
            return engine.compare_revisions(request)
        except EngineError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/execute")
    def execute(request: ExecuteRequest) -> dict[str, Any]:
        try:
            return engine.execute(request)
        except EngineError as exc:
            code = 409 if exc.code.endswith("conflict") else 400
            raise HTTPException(
                status_code=code,
                detail={
                    "code": exc.code,
                    "message": str(exc),
                    **({"operation_id": exc.operation_id} if exc.operation_id else {}),
                },
            ) from exc

    @app.post("/api/inspect")
    def inspect(request: InspectRequest) -> dict[str, Any]:
        try:
            return engine.inspect(request)
        except EngineError as exc:
            raise HTTPException(
                status_code=409 if exc.code.endswith("conflict") else 400,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    @app.post("/api/deliver")
    def deliver(request: DeliveryRequest) -> dict[str, Any]:
        try:
            return engine.deliver(request)
        except EngineError as exc:
            raise HTTPException(
                status_code=409 if exc.code.endswith("conflict") else 400,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    @app.post("/api/analyze")
    def analyze(request: AnalysisRequest) -> dict[str, Any]:
        try:
            return engine.analyze(request)
        except EngineError as exc:
            raise HTTPException(
                status_code=409 if exc.code.endswith("conflict") else 400,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    @app.post("/api/jobs")
    def submit_analysis(request: AnalysisRequest) -> dict[str, Any]:
        try:
            return jobs.submit(request)
        except (EngineError, JobStoreError) as exc:
            raise HTTPException(
                status_code=409 if exc.code.endswith("conflict") else 400,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    @app.post("/api/optimize")
    def optimize(request: AnalysisRequest) -> dict[str, Any]:
        if not request.operation.name.startswith("optimization."):
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_input", "message": "Expected optimization operation"},
            )
        try:
            return jobs.submit(request)
        except (EngineError, JobStoreError) as exc:
            raise HTTPException(
                status_code=409 if exc.code.endswith("conflict") else 400,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str, workspace_id: str) -> dict[str, Any]:
        try:
            return jobs.store.get(workspace_id, job_id)
        except JobStoreError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, workspace_id: str) -> dict[str, Any]:
        try:
            return jobs.store.cancel(workspace_id, job_id)
        except JobStoreError as exc:
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: str, workspace_id: str) -> dict[str, Any]:
        try:
            return jobs.retry(workspace_id, job_id)
        except JobStoreError as exc:
            raise HTTPException(
                status_code=409 if exc.code.endswith("conflict") else 404,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    app.mount("/mcp", mcp_app)
    return app


app = build_app()
