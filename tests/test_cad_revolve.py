"""Native revolutions have independently known analytic volumes and world bounds."""

import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from test_batches import batch, obj, op, workspace
from test_composition import occ_worker  # noqa: F401
from test_parameters import counts

from design_engine.adapters.opencascade import BackendFailure, stl_to_glb
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError

SLEEVE = [[2, -3], [10, -3], [10, 5], [2, 5]]


def arguments(profile: list[list[float]], angle: float = 360) -> dict[str, Any]:
    return {"profile": profile, "unit": "mm", "angle": {"value": angle, "unit": "deg"}}


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    ("profile", "angle", "volume", "bounds"),
    [
        ([[0, -3], [10, -3], [10, 5], [0, 5]], 360, 800 * math.pi, [[-10, -10, -3], [10, 10, 5]]),
        (SLEEVE, 360, 768 * math.pi, [[-10, -10, -3], [10, 10, 5]]),
        (SLEEVE[::-1], 360, 768 * math.pi, [[-10, -10, -3], [10, 10, 5]]),
        (SLEEVE, 180, 384 * math.pi, [[-10, 0, -3], [10, 10, 5]]),
        (SLEEVE, 90, 192 * math.pi, [[0, 0, -3], [10, 10, 5]]),
        (SLEEVE, 45, 96 * math.pi, [[math.sqrt(2), 0, -3], [10, 5 * math.sqrt(2), 5]]),
        ([[0, 0], [10, 0], [5, 6], [0, 6]], 360, 350 * math.pi, [[-10, -10, 0], [10, 10, 6]]),
        (
            [[2, 0], [10, 0], [10, 2], [6, 2], [6, 5], [2, 5]],
            360,
            288 * math.pi,
            [[-10, -10, 0], [10, 10, 5]],
        ),
        ([[0, 0], [10, 0], [0, 6]], 360, 200 * math.pi, [[-10, -10, 0], [10, 10, 6]]),
        ([[2, 0], [8, 0], [2, 6]], 360, 144 * math.pi, [[-8, -8, 0], [8, 8, 6]]),
    ],
)
def test_native_revolutions_match_geometry_and_interchange(
    tmp_path: Path,
    profile: list[list[float]],
    angle: float,
    volume: float,
    bounds: list[list[float]],
) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    request = batch(
        wid, revision, "revolve", [op("shape", "geometry.cad_revolve", **arguments(profile, angle))]
    )
    result = engine.execute(request)
    output = result["outputs"]["shape"]
    measurements = output["measurements"]
    assert measurements["backend"] == "opencascade"
    assert measurements["solid_count"] == 1
    assert measurements["volume_mm3"] == pytest.approx(volume, abs=1e-6)
    np.testing.assert_allclose(measurements["bounds_mm"], bounds, atol=1e-6)
    native = engine.artifact(wid, output["native_artifact_id"])
    data = native.read_bytes()
    assert data.startswith(b"ISO-10303-21;")
    mesh = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert mesh.is_watertight
    # The 0.01 mm / 0.1 rad preview remains approximate; native volume is checked separately.
    assert mesh.volume == pytest.approx(volume * 1e-9, rel=3e-3)
    np.testing.assert_allclose(mesh.bounds, np.array(bounds) / 1000, atol=2e-5)
    doc = engine.revision(wid, result["result_revision"])["document"]
    assert doc["objects"][0]["primitive"] == "cad_revolve"
    assert doc["objects"][0]["representation"] == "opencascade_brep"
    assert doc["operations"][-1]["parameters"]["angle"] == {"value": angle, "unit": "deg"}
    assert Engine(tmp_path).execute(request) == result
    assert native.read_bytes() == data


@pytest.mark.parametrize(
    "patch",
    [
        {"profile": [[-1, 0], [10, 0], [10, 5]]},
        {"profile": [[0, 0], [0, 2], [0, 5]]},
        {"profile": [[1, 0], [10, 0], [10, 5], [1, 0]]},
        {"profile": [[1, 0], [10, 0]]},
        {"profile": [[1, 0], [5001, 0], [1, 5]]},
        {"profile": [[1, 0], [10, 0], [1, 5001]]},
        {"profile": [[1, 0], [float("inf"), 0], [1, 5]]},
        {"unit": "m"},
        {"backend": "manifold3d"},
        {"angle": {"value": 0, "unit": "deg"}},
        {"angle": {"value": -90, "unit": "deg"}},
        {"angle": {"value": 361, "unit": "deg"}},
        {"angle": {"value": float("nan"), "unit": "deg"}},
        {"angle": {"value": 1, "unit": "rad"}},
    ],
)
def test_invalid_contract_does_not_publish(tmp_path: Path, patch: dict[str, Any]) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                revision,
                "invalid",
                [op("shape", "geometry.cad_revolve", **(arguments(SLEEVE) | patch))],
            )
        )
    assert failure.value.code == "invalid_input"
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == revision
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    "profile",
    [
        [[1, 0], [2, 0], [3, 0]],
        [[1, 0], [10, 5], [10, 0], [1, 5]],
        [[1, 0], [1.0000001, 0], [10, 5], [1, 5]],
    ],
)
def test_native_invalid_outline_is_atomic_and_correctable(
    tmp_path: Path, profile: list[list[float]]
) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid, revision, "shape", [op("shape", "geometry.cad_revolve", **arguments(profile))]
            )
        )
    assert failure.value.code == "invalid_input"
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())
    assert (
        engine.execute(
            batch(
                wid, revision, "shape", [op("shape", "geometry.cad_revolve", **arguments(SLEEVE))]
            )
        )["status"]
        == "succeeded"
    )


@pytest.mark.usefixtures("occ_worker")
def test_revolution_parameters_boolean_placement_and_alternative_rebuild(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    source = engine.execute(
        batch(wid, initial, "sibling", [op("sibling", "geometry.sphere", radius=1, unit="mm")])
    )
    original = source["result_revision"]
    before = engine.revision(wid, original)["document"]
    source_path = engine.artifact(wid, source["outputs"]["sibling"]["artifact_id"])
    source_bytes = source_path.read_bytes()
    engine.execute(batch(wid, original, "fork", [op("fork", "revision.fork", pointer="wide")]))
    steps = [
        op(
            "radius",
            "document.set_parameter",
            name="radius",
            definition={"value": 10, "unit": "mm"},
        ),
        op("turn", "document.set_parameter", name="turn", definition={"value": 180, "unit": "deg"}),
        op(
            "body",
            "geometry.cad_revolve",
            profile=[[2, 0], [{"parameter": "radius"}, 0], [{"parameter": "radius"}, 8], [2, 8]],
            unit="mm",
            angle={"value": {"parameter": "turn"}, "unit": "deg"},
        ),
        op("tool", "geometry.cad_cylinder", radius=2, height=12, unit="mm"),
        op(
            "tool-place",
            "geometry.cad_translate",
            object_id=obj("tool"),
            translation={"value": [6, 0, -2], "unit": "mm"},
        ),
        op(
            "cut",
            "geometry.cad_boolean",
            target_id=obj("body"),
            tool_id=obj("tool-place"),
            mode="difference",
        ),
        op(
            "located",
            "geometry.cad_translate",
            object_id=obj("cut"),
            translation={"value": [30, -10, 5], "unit": "mm"},
        ),
    ]
    result = engine.execute(batch(wid, original, "design", steps, "wide"))
    revision = result["result_revision"]
    doc = engine.revision(wid, revision)["document"]
    body = doc["objects"][1]
    assert body["measurements"]["volume_mm3"] == pytest.approx(368 * math.pi, abs=1e-6)
    np.testing.assert_allclose(
        body["measurements"]["bounds_mm"], [[20, -10, 5], [40, 0, 13]], atol=1e-6
    )
    assert doc["rebuild_base_revision"] == original
    assert doc["objects"][0] == before["objects"][0]
    assert engine.workspace(wid)["main_revision"] == original
    updated = Engine(tmp_path).execute(
        batch(
            wid,
            revision,
            "resize",
            [
                op(
                    "radius-again",
                    "document.set_parameter",
                    name="radius",
                    definition={"value": 14, "unit": "mm"},
                ),
                op(
                    "turn-again",
                    "document.set_parameter",
                    name="turn",
                    definition={"value": 360, "unit": "deg"},
                ),
            ],
            "wide",
        )
    )
    after = engine.revision(wid, updated["result_revision"])["document"]
    assert after["objects"][1]["id"] == body["id"]
    assert after["objects"][1]["measurements"]["volume_mm3"] == pytest.approx(
        1504 * math.pi, abs=1e-6
    )
    np.testing.assert_allclose(
        after["objects"][1]["measurements"]["bounds_mm"], [[16, -24, 5], [44, 4, 13]], atol=1e-6
    )
    preview = trimesh.load(
        engine.artifact(wid, after["objects"][1]["preview_artifact_id"]), force="mesh"
    )
    assert preview.is_watertight
    assert preview.volume == pytest.approx(1504 * math.pi * 1e-9, rel=3e-3)
    assert engine.workspace(wid)["pointers"] == {
        "main": original,
        "wide": updated["result_revision"],
    }
    assert source_path.read_bytes() == source_bytes
    assert engine.revision(wid, revision)["document"] == doc


@pytest.mark.usefixtures("occ_worker")
def test_worker_partial_output_is_cleaned_and_retry_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    worker = tmp_path / "failed-revolve"
    worker.write_text(
        f'#!{sys.executable}\nimport json,sys\nfrom pathlib import Path\nr=json.load(sys.stdin)\nPath(r["step_path"]).write_text("partial")\nsys.exit(9)\n'
    )
    worker.chmod(0o755)
    request = batch(
        wid, revision, "revolve", [op("shape", "geometry.cad_revolve", **arguments(SLEEVE))]
    )
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert "Traceback" not in str(failure.value)
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == revision
    assert not list((tmp_path / "artifacts").iterdir())
    result = engine.execute(request)
    assert result["outputs"]["shape"]["measurements"]["volume_mm3"] == pytest.approx(
        768 * math.pi, abs=1e-6
    )


@pytest.mark.usefixtures("occ_worker")
def test_mcp_revolution_discovery_execution_and_native_delivery(tmp_path: Path) -> None:
    with TestClient(build_app(tmp_path), base_url="http://127.0.0.1:8000") as client:
        headers = {"Accept": "application/json, text/event-stream"}
        initialized = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": LATEST_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "revolution-tests", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        assert (
            client.post(
                "/mcp/",
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            ).status_code
            == 202
        )

        def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
            response = client.post(
                "/mcp/",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": name,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )
            assert response.status_code == 200
            result = response.json()["result"]
            assert not result.get("isError", False)
            return result["structuredContent"]

        capability = call("engine_get_capabilities", {})["geometry.cad_revolve"]
        assert capability["backend"] == "opencascade" and capability["status"] == "verified"
        assert set(capability["input_schema"]["required"]) == {"profile", "unit", "angle"}
        from jsonschema import validate

        validate(arguments(SLEEVE, 45), capability["input_schema"])
        ws = call("engine_initialize_workspace", {"idempotency_key": "start"})
        wid, revision = ws["workspace_id"], ws["result_revision"]
        request = batch(
            wid, revision, "shape", [op("shape", "geometry.cad_revolve", **arguments(SLEEVE, 45))]
        ).model_dump(mode="json")
        result = call("engine_execute", {"request": request})
        assert result["status"] == "succeeded", result
        output = result["outputs"]["shape"]
        inspected = call(
            "engine_measure_geometry",
            {
                "workspace_id": wid,
                "revision_id": result["result_revision"],
                "object_id": output["object_id"],
            },
        )
        assert inspected["measurements"]["volume_mm3"] == pytest.approx(96 * math.pi, abs=1e-6)
        assert inspected["measurements"]["preview_meshing"] == {
            "linear_deflection_mm": 0.01,
            "angular_deflection_rad": 0.1,
        }
        native = client.get(f"/api/workspaces/{wid}/artifacts/{output['native_artifact_id']}")
        assert native.status_code == 200 and native.headers["content-type"] == "model/step"
        assert native.content.startswith(b"ISO-10303-21;")
        preview = client.get(f"/api/workspaces/{wid}/artifacts/{output['artifact_id']}")
        assert preview.status_code == 200 and preview.headers["content-type"] == "model/gltf-binary"
        assert call("engine_execute", {"request": request}) == result
        invalid = batch(
            wid,
            result["result_revision"],
            "bad",
            [op("bad", "geometry.cad_revolve", **arguments(SLEEVE, 0))],
        ).model_dump(mode="json")
        assert call("engine_execute", {"request": invalid})["error"]["code"] == "invalid_input"


@pytest.mark.parametrize(
    "vertices",
    ["vertex 0 0 0\nvertex 1 0 0\nvertex 2 0 0", "vertex 0 0 0\nvertex 0 0 0\nvertex 0 0 0"],
)
def test_degenerate_stl_cannot_be_published_as_an_empty_glb(tmp_path: Path, vertices: str) -> None:
    stl, output = tmp_path / "invalid.stl", tmp_path / "preview.glb"
    stl.write_text(
        f"solid invalid\nfacet normal 0 0 1\nouter loop\n{vertices}\nendloop\nendfacet\nendsolid invalid\n"
    )
    with pytest.raises(BackendFailure, match="nondegenerate triangles"):
        stl_to_glb(stl, output)
    assert not output.exists()
