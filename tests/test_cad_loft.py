"""Independent volumes, precise bounds and recovery for native ruled/smooth lofts."""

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

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError


def rectangle(width: float, depth: float, x: float = 0, y: float = 0) -> list[list[float]]:
    return [[x, y], [x + width, y], [x + width, y + depth], [x, y + depth]]


def section(z: float, profile: list[list[float]]) -> dict[str, Any]:
    return {"z": z, "profile": profile}


def arguments(sections: list[dict[str, Any]], mode: str = "ruled") -> dict[str, Any]:
    return {"sections": sections, "mode": mode, "unit": "mm"}


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize("mode", ["ruled", "smooth"])
@pytest.mark.parametrize(
    ("sections", "volume", "bounds"),
    [
        (
            [section(-2, rectangle(20, 10)), section(3, rectangle(20, 10))],
            1000,
            [[0, 0, -2], [20, 10, 3]],
        ),
        (
            [section(0, rectangle(20, 10)), section(5, rectangle(20, 10, 5, -4))],
            1000,
            [[0, -4, 0], [25, 10, 5]],
        ),
        (
            [section(0, rectangle(10, 10)), section(6, rectangle(20, 20))],
            1400,
            [[0, 0, 0], [20, 20, 6]],
        ),
        (
            [section(0, rectangle(10, 10)), section(6, rectangle(20, 30))],
            1900,
            [[0, 0, 0], [20, 30, 6]],
        ),
        (
            [section(0, [[0, 0], [10, 0], [0, 10]]), section(8, [[0, 0], [10, 0], [0, 10]])],
            400,
            [[0, 0, 0], [10, 10, 8]],
        ),
    ],
)
def test_loft_analytic_solids_and_interchange(
    tmp_path: Path,
    mode: str,
    sections: list[dict[str, Any]],
    volume: float,
    bounds: list[list[float]],
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    request = batch(
        wid, initial, "loft", [op("body", "geometry.cad_loft", **arguments(sections, mode))]
    )
    result = engine.execute(request)
    output = result["outputs"]["body"]
    measurements = output["measurements"]
    assert measurements["volume_mm3"] == pytest.approx(volume, abs=1e-6)
    assert measurements["solid_count"] == 1
    assert measurements["bounds_method"] == "opencascade_optimal"
    np.testing.assert_allclose(measurements["bounds_mm"], bounds, atol=1e-6)
    step = engine.artifact(wid, output["native_artifact_id"])
    data = step.read_bytes()
    assert data.startswith(b"ISO-10303-21;")
    mesh = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(volume * 1e-9, rel=3e-3)
    np.testing.assert_allclose(mesh.bounds, np.array(bounds) / 1000, atol=2e-5)
    doc = engine.revision(wid, result["result_revision"])["document"]
    assert doc["objects"][0]["primitive"] == "cad_loft"
    assert doc["operations"][-1]["parameters"]["mode"] == mode
    assert engine.revision(wid, initial)["document"]["objects"] == []
    assert Engine(tmp_path).execute(request) == result
    assert step.read_bytes() == data


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(("mode", "volume"), [("ruled", 7000 / 3), ("smooth", 8600 / 3)])
@pytest.mark.parametrize("orientation", ["normal", "reversed", "mixed", "cyclic"])
def test_multisection_native_modes_and_correspondence(
    tmp_path: Path, mode: str, volume: float, orientation: str
) -> None:
    sections = [
        section(0, rectangle(10, 10)),
        section(5, rectangle(20, 20)),
        section(10, rectangle(10, 10)),
    ]
    if orientation == "reversed":
        for item in sections:
            item["profile"].reverse()
    elif orientation == "mixed":
        sections[1]["profile"].reverse()
    elif orientation == "cyclic":
        for index, item in enumerate(sections):
            item["profile"] = item["profile"][index:] + item["profile"][:index]
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(wid, initial, "loft", [op("body", "geometry.cad_loft", **arguments(sections, mode))])
    )
    output = result["outputs"]["body"]
    # Ruled: sum two square-frustum volumes. Smooth: integrate (10 + 4z - .4z²)² from 0 to 10.
    assert output["measurements"]["volume_mm3"] == pytest.approx(volume, abs=1e-6)
    np.testing.assert_allclose(
        output["measurements"]["bounds_mm"], [[0, 0, 0], [20, 20, 10]], atol=1e-6
    )
    mesh = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(volume * 1e-9, rel=3e-3)
    # The smooth surface's control cage reaches 30 mm; that must not leak into physical bounds.
    assert mesh.bounds[1][0] == pytest.approx(0.02, abs=2e-5)


@pytest.mark.parametrize(
    "patch",
    [
        {"sections": [section(0, rectangle(10, 10))]},
        {"sections": [section(0, rectangle(10, 10)), section(0, rectangle(20, 20))]},
        {"sections": [section(5, rectangle(10, 10)), section(0, rectangle(20, 20))]},
        {"sections": [section(0, rectangle(10, 10)), section(0.0000001, rectangle(20, 20))]},
        {"sections": [section(0, rectangle(10, 10)), section(5, [[0, 0], [10, 0], [0, 10]])]},
        {
            "sections": [
                section(0, [[0, 0], [10, 0], [0, 0]]),
                section(5, [[0, 0], [10, 0], [0, 10]]),
            ]
        },
        {"sections": [section(0, rectangle(10, 10)), section(5001, rectangle(20, 20))]},
        {"sections": [section(0, rectangle(10, 10)), section(float("nan"), rectangle(20, 20))]},
        {"sections": [section(0, rectangle(5001, 10)), section(5, rectangle(20, 20))]},
        {"sections": [section(index, rectangle(10, 10)) for index in range(17)]},
        {"mode": "auto"},
        {"unit": "m"},
        {"backend": "manifold3d"},
    ],
)
def test_invalid_loft_contract_is_atomic(tmp_path: Path, patch: dict[str, Any]) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    args = arguments([section(0, rectangle(10, 10)), section(5, rectangle(20, 20))]) | patch
    with pytest.raises(EngineError) as failure:
        engine.execute(batch(wid, revision, "loft", [op("body", "geometry.cad_loft", **args)]))
    assert failure.value.code == "invalid_input"
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == revision
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    "profile",
    [
        [[0, 0], [1, 0], [2, 0], [3, 0]],
        [[0, 0], [10, 10], [10, 0], [0, 10]],
        [[0, 0], [0.0000001, 0], [10, 10], [0, 10]],
    ],
)
def test_native_bad_outline_can_retry(tmp_path: Path, profile: list[list[float]]) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    saved = counts(engine)
    request = batch(
        wid,
        initial,
        "loft",
        [
            op(
                "body",
                "geometry.cad_loft",
                **arguments([section(0, profile), section(5, rectangle(10, 10))]),
            )
        ],
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert failure.value.code == "invalid_input"
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())
    corrected = batch(
        wid,
        initial,
        "loft",
        [
            op(
                "body",
                "geometry.cad_loft",
                **arguments([section(0, rectangle(10, 10)), section(5, rectangle(10, 10))]),
            )
        ],
    )
    assert engine.execute(corrected)["status"] == "succeeded"


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize("mode", ["ruled", "smooth"])
def test_parameterized_loft_boolean_and_alternative_rebuild(tmp_path: Path, mode: str) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    source = engine.execute(
        batch(wid, initial, "source", [op("sibling", "geometry.sphere", radius=1, unit="mm")])
    )
    original = source["result_revision"]
    before = engine.revision(wid, original)["document"]
    asset = engine.artifact(wid, source["outputs"]["sibling"]["artifact_id"])
    data = asset.read_bytes()
    engine.execute(batch(wid, original, "fork", [op("fork", "revision.fork", pointer="candidate")]))
    width, height = {"parameter": "width"}, {"parameter": "height"}
    result = engine.execute(
        batch(
            wid,
            original,
            "design",
            [
                op(
                    "width",
                    "document.set_parameter",
                    name="width",
                    definition={"value": 20, "unit": "mm"},
                ),
                op(
                    "height",
                    "document.set_parameter",
                    name="height",
                    definition={"value": 12, "unit": "mm"},
                ),
                op(
                    "body",
                    "geometry.cad_loft",
                    sections=[
                        section(0, rectangle(10, 10)),
                        {"z": height, "profile": [[0, 0], [width, 0], [width, width], [0, width]]},
                    ],
                    mode=mode,
                    unit="mm",
                ),
                op("tool", "geometry.cad_cylinder", radius=2, height=30, unit="mm"),
                op(
                    "tool-place",
                    "geometry.cad_translate",
                    object_id=obj("tool"),
                    translation={"value": [5, 5, -2], "unit": "mm"},
                ),
                op(
                    "cut",
                    "geometry.cad_boolean",
                    target_id=obj("body"),
                    tool_id=obj("tool-place"),
                    mode="difference",
                ),
                op(
                    "place",
                    "geometry.cad_translate",
                    object_id=obj("cut"),
                    translation={"value": [30, -10, 5], "unit": "mm"},
                ),
            ],
            "candidate",
        )
    )
    revision = result["result_revision"]
    doc = engine.revision(wid, revision)["document"]
    body = doc["objects"][1]
    assert body["measurements"]["volume_mm3"] == pytest.approx(2800 - 48 * math.pi, abs=1e-6)
    np.testing.assert_allclose(
        body["measurements"]["bounds_mm"], [[30, -10, 5], [50, 10, 17]], atol=1e-6
    )
    assert doc["objects"][0] == before["objects"][0]
    assert doc["rebuild_base_revision"] == original
    updated = Engine(tmp_path).execute(
        batch(
            wid,
            revision,
            "resize",
            [
                op(
                    "width-again",
                    "document.set_parameter",
                    name="width",
                    definition={"value": 30, "unit": "mm"},
                ),
                op(
                    "height-again",
                    "document.set_parameter",
                    name="height",
                    definition={"value": 18, "unit": "mm"},
                ),
            ],
            "candidate",
        )
    )
    final = engine.revision(wid, updated["result_revision"])["document"]
    assert final["objects"][1]["id"] == body["id"]
    assert final["objects"][1]["measurements"]["volume_mm3"] == pytest.approx(
        7800 - 72 * math.pi, abs=1e-6
    )
    np.testing.assert_allclose(
        final["objects"][1]["measurements"]["bounds_mm"], [[30, -10, 5], [60, 20, 23]], atol=1e-6
    )
    mesh = trimesh.load(
        engine.artifact(wid, final["objects"][1]["preview_artifact_id"]), force="mesh"
    )
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx((7800 - 72 * math.pi) * 1e-9, rel=3e-3)
    assert engine.workspace(wid)["pointers"] == {
        "main": original,
        "candidate": updated["result_revision"],
    }
    assert engine.revision(wid, revision)["document"] == doc
    assert asset.read_bytes() == data


@pytest.mark.usefixtures("occ_worker")
def test_smooth_loft_keeps_precise_bounds_after_rigid_transforms(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "placed",
            [
                op(
                    "body",
                    "geometry.cad_loft",
                    **arguments(
                        [
                            section(0, rectangle(10, 10)),
                            section(5, rectangle(20, 20)),
                            section(10, rectangle(10, 10)),
                        ],
                        "smooth",
                    ),
                ),
                op(
                    "move",
                    "geometry.cad_translate",
                    object_id=obj("body"),
                    translation={"value": [30, 0, 0], "unit": "mm"},
                ),
                op(
                    "turn",
                    "geometry.cad_rotate",
                    object_id=obj("move"),
                    axis=[0, 0, 1],
                    pivot={"value": [0, 0, 0], "unit": "mm"},
                    angle={"value": 90, "unit": "deg"},
                ),
            ],
        )
    )
    output = result["outputs"]["turn"]
    assert output["measurements"]["volume_mm3"] == pytest.approx(8600 / 3, abs=1e-6)
    np.testing.assert_allclose(
        output["measurements"]["bounds_mm"], [[-20, 30, 0], [0, 50, 10]], atol=1e-6
    )
    mesh = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert mesh.is_watertight
    np.testing.assert_allclose(mesh.bounds, [[-0.02, 0.03, 0], [0, 0.05, 0.01]], atol=2e-5)


@pytest.mark.usefixtures("occ_worker")
def test_loft_worker_failure_retains_state_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    worker = tmp_path / "failed-loft"
    worker.write_text(
        f'#!{sys.executable}\nimport json,sys\nfrom pathlib import Path\nr=json.load(sys.stdin)\nPath(r["step_path"]).write_text("partial")\nsys.exit(9)\n'
    )
    worker.chmod(0o755)
    request = batch(
        wid,
        revision,
        "loft",
        [
            op(
                "body",
                "geometry.cad_loft",
                **arguments([section(0, rectangle(10, 10)), section(5, rectangle(10, 10))]),
            )
        ],
    )
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert "Traceback" not in str(failure.value)
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())
    assert engine.workspace(wid)["main_revision"] == revision
    result = engine.execute(request)
    assert result["outputs"]["body"]["measurements"]["volume_mm3"] == pytest.approx(500)
    assert Engine(tmp_path).execute(request) == result


@pytest.mark.usefixtures("occ_worker")
def test_mcp_loft_discovery_native_delivery_and_measurements(tmp_path: Path) -> None:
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
                    "clientInfo": {"name": "loft-tests", "version": "1"},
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
            payload = response.json()["result"]
            assert not payload.get("isError", False)
            return payload["structuredContent"]

        capability = call("engine_get_capabilities", {})["geometry.cad_loft"]
        assert capability["status"] == "verified" and capability["backend"] == "opencascade"
        assert set(capability["input_schema"]["required"]) == {"sections", "mode", "unit"}
        args = arguments(
            [
                section(0, rectangle(10, 10)),
                section(5, rectangle(20, 20)),
                section(10, rectangle(10, 10)),
            ],
            "smooth",
        )
        from jsonschema import validate

        validate(args, capability["input_schema"])
        ws = call("engine_initialize_workspace", {"idempotency_key": "start"})
        wid, revision = ws["workspace_id"], ws["result_revision"]
        request = batch(
            wid, revision, "loft", [op("body", "geometry.cad_loft", **args)]
        ).model_dump(mode="json")
        result = call("engine_execute", {"request": request})
        assert result["status"] == "succeeded", result
        output = result["outputs"]["body"]
        measured = call(
            "engine_measure_geometry",
            {
                "workspace_id": wid,
                "revision_id": result["result_revision"],
                "object_id": output["object_id"],
            },
        )["measurements"]
        assert measured["volume_mm3"] == pytest.approx(8600 / 3, abs=1e-6)
        np.testing.assert_allclose(measured["bounds_mm"], [[0, 0, 0], [20, 20, 10]], atol=1e-6)
        native = client.get(f"/api/workspaces/{wid}/artifacts/{output['native_artifact_id']}")
        assert native.status_code == 200 and native.headers["content-type"] == "model/step"
        assert native.content.startswith(b"ISO-10303-21;")
        assert (
            client.get(f"/api/workspaces/{wid}/artifacts/{output['artifact_id']}").status_code
            == 200
        )
        assert call("engine_execute", {"request": request}) == result
        bad = batch(
            wid,
            result["result_revision"],
            "invalid",
            [op("bad", "geometry.cad_loft", **(args | {"mode": "auto"}))],
        ).model_dump(mode="json")
        assert call("engine_execute", {"request": bad})["error"]["code"] == "invalid_input"
