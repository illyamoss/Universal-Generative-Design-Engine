"""Real-library acceptance for managed STEP assemblies and component reuse."""

import base64
import math
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest
import trimesh
from test_mesh_fields import execute, start

from design_engine.application import EngineError
from design_engine.contracts import ExecuteRequest


@pytest.fixture
def native_python() -> Path:
    repository = Path(__file__).resolve().parents[1]
    python = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
        )
    )
    if not python.is_file():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("Required OpenCASCADE worker is missing")
        pytest.skip("OpenCASCADE worker is not installed")
    return python


def fixture_step(
    python: Path, directory: Path, unit: str = "MM", variant: str = "default"
) -> bytes:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "assembly.step"
    subprocess.run(
        [
            str(python),
            str(Path(__file__).parent / "fixtures/create_step_assembly.py"),
            str(path),
            unit,
            variant,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return path.read_bytes()


def import_operation(data: bytes, **arguments: object) -> dict:
    return {
        "id": "import",
        "name": "geometry.cad_import",
        "version": 1,
        "arguments": {
            "data_base64": base64.b64encode(data).decode(),
            "source_up_axis": "Z",
            **arguments,
        },
    }


@pytest.mark.parametrize("unit", ["MM", "M", "INCH"])
def test_step_assembly_units_hierarchy_placements_and_provenance(
    tmp_path: Path, native_python: Path, unit: str
) -> None:
    data = fixture_step(native_python, tmp_path / "fixture", unit)
    engine, workspace, revision = start(tmp_path / "engine")
    operation = import_operation(data)
    result = execute(engine, workspace, revision, "upload", operation)
    assert execute(engine, workspace, revision, "upload", operation) == result
    output = result["outputs"]["import"]
    measurement = output["measurements"]
    assert measurement["solid_count"] == 2
    assert measurement["volume_mm3"] == pytest.approx(160, abs=1e-6)
    assert np.array(measurement["bounds_mm"]) == pytest.approx(
        np.array([[16, 0, 0], [50, 13, 2]]), abs=1e-6
    )
    metadata = measurement["step_import"]
    assert metadata["source_length_units"] == [
        {"MM": "millimetre", "M": "metre", "INCH": "INCH"}[unit]
    ]
    assert metadata["normalized_unit"] == "mm"
    nodes = metadata["hierarchy"]
    assert len(nodes) == 4
    assert [n["definition_name"] for n in nodes] == [
        "Fixture assembly",
        "Subassembly",
        "Block é",
        "Block é",
    ]
    assert [n["name"] for n in nodes] == [
        "Fixture assembly",
        "Rotated group",
        "Inset block",
        "Right block",
    ]
    assert nodes[2]["definition_id"] == nodes[3]["definition_id"]
    assert np.array(nodes[2]["world_transform_mm"])[:3, 3] == pytest.approx([20, 3, 0], abs=1e-8)
    assert engine.artifact(workspace, output["source_artifact_id"]).read_bytes() == data
    assert engine.artifact_media_type(workspace, output["native_artifact_id"]) == "model/step"
    document = engine.revision(workspace, result["result_revision"])["document"]
    assert "data_base64" not in document["operations"][0]["arguments"]
    assert document["objects"][0]["representation"] == "opencascade_brep"
    preview = trimesh.load(engine.artifact(workspace, output["artifact_id"]), force="scene")
    assert preview.bounds == pytest.approx(
        np.array([[0.016, 0, 0], [0.050, 0.013, 0.002]]), abs=1e-7
    )
    assert engine.revision(workspace, revision)["document"]["objects"] == []


def test_component_reimport_and_downstream_cad_edit(tmp_path: Path, native_python: Path) -> None:
    data = fixture_step(native_python, tmp_path / "fixture")
    engine, workspace, revision = start(tmp_path / "engine")
    whole = execute(engine, workspace, revision, "whole", import_operation(data))
    imported = execute(
        engine,
        workspace,
        whole["result_revision"],
        "component",
        {
            "id": "component",
            "name": "geometry.cad_import",
            "version": 1,
            "arguments": {
                "source_artifact_id": whole["outputs"]["import"]["source_artifact_id"],
                "source_up_axis": "Y",
                "component_path": [0, 0, 0],
            },
        },
    )
    output = imported["outputs"]["component"]
    assert output["measurements"]["volume_mm3"] == pytest.approx(80, abs=1e-6)
    assert np.array(output["measurements"]["bounds_mm"]) == pytest.approx(
        np.array([[16, -2, 3], [20, 0, 13]]), abs=1e-6
    )
    translated = execute(
        engine,
        workspace,
        imported["result_revision"],
        "move",
        {
            "id": "move",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": output["object_id"],
                "translation": {"value": [1, 2, 3], "unit": "mm"},
            },
        },
    )
    assert translated["outputs"]["move"]["measurements"]["bounds_mm"][0] == pytest.approx(
        [17, 0, 6], abs=1e-6
    )


def test_multiple_free_step_roots_are_all_imported(tmp_path: Path, native_python: Path) -> None:
    data = fixture_step(native_python, tmp_path / "fixture", variant="multiple_roots")
    engine, workspace, revision = start(tmp_path / "engine")
    result = execute(engine, workspace, revision, "roots", import_operation(data))
    measurements = result["outputs"]["import"]["measurements"]
    assert measurements["step_import"]["root_count"] == 2
    assert measurements["solid_count"] == 3
    assert measurements["volume_mm3"] == pytest.approx(161, abs=1e-6)
    assert np.array(measurements["bounds_mm"]) == pytest.approx(
        np.array([[0, 0, 0], [50, 13, 2]]), abs=1e-6
    )


@pytest.mark.parametrize(
    "failure", ["base64", "malformed", "missing_component", "external", "surface", "oversize"]
)
def test_rejected_step_never_changes_revision_or_artifacts(
    tmp_path: Path, native_python: Path, failure: str
) -> None:
    data = fixture_step(native_python, tmp_path / "fixture", variant=failure)
    operation = import_operation(data)
    if failure == "base64":
        operation["arguments"]["data_base64"] = "bad?"
    elif failure == "malformed":
        operation = import_operation(b"not a STEP file")
    elif failure == "missing_component":
        operation["arguments"]["component_path"] = [0, 99]
    engine, workspace, revision = start(tmp_path / "engine")
    with pytest.raises(
        EngineError, match="base64|parsed|component_path|External STEP|solids|10000"
    ) as error:
        execute(engine, workspace, revision, "bad", operation)
    assert error.value.code == "invalid_input"
    assert engine.workspace(workspace)["main_revision"] == revision
    assert list((tmp_path / "engine/artifacts").iterdir()) == []


def test_import_composes_with_native_boolean_in_one_atomic_batch(
    tmp_path: Path, native_python: Path
) -> None:
    data = fixture_step(native_python, tmp_path / "fixture")
    engine, workspace, revision = start(tmp_path / "engine")
    request = ExecuteRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "expected_revision": revision,
            "target_pointer": "main",
            "idempotency_key": "drill-import",
            "operations": [
                import_operation(data, component_path=[0, 1]),
                {
                    "id": "cutter",
                    "name": "geometry.cad_cylinder",
                    "version": 1,
                    "arguments": {"radius": 1, "height": 4, "unit": "mm"},
                },
                {
                    "id": "position",
                    "name": "geometry.cad_translate",
                    "version": 1,
                    "arguments": {
                        "object_id": {"result": "cutter", "output": "object"},
                        "translation": {"value": [45, 2, -1], "unit": "mm"},
                    },
                },
                {
                    "id": "drill",
                    "name": "geometry.cad_boolean",
                    "version": 1,
                    "arguments": {
                        "target_id": {"result": "import", "output": "object"},
                        "tool_id": {"result": "position", "output": "object"},
                        "mode": "difference",
                    },
                },
            ],
        }
    )
    result = engine.execute(request)
    assert engine.execute(request) == result
    assert result["outputs"]["drill"]["measurements"]["volume_mm3"] == pytest.approx(
        80 - 2 * math.pi, abs=1e-6
    )
    snapshot = engine.revision(workspace, result["result_revision"])
    assert snapshot["parent_id"] == revision
    assert len(snapshot["document"]["objects"]) == 1
    assert "data_base64" not in snapshot["document"]["operations"][0]["arguments"]


def test_import_parameter_rebuild_uses_managed_original_source(
    tmp_path: Path, native_python: Path
) -> None:
    data = fixture_step(native_python, tmp_path / "fixture")
    engine, workspace, revision = start(tmp_path / "engine")
    parameter = execute(
        engine,
        workspace,
        revision,
        "parameter",
        {
            "id": "parameter",
            "name": "document.set_parameter",
            "version": 1,
            "arguments": {"name": "component", "definition": {"value": 0, "unit": "1"}},
        },
    )
    imported = execute(
        engine,
        workspace,
        parameter["result_revision"],
        "import",
        import_operation(data, component_path=[0, {"parameter": "component"}]),
    )
    updated = execute(
        engine,
        workspace,
        imported["result_revision"],
        "change",
        {
            "id": "change",
            "name": "document.set_parameter",
            "version": 1,
            "arguments": {"name": "component", "definition": {"value": 1, "unit": "1"}},
        },
    )
    obj = engine.revision(workspace, updated["result_revision"])["document"]["objects"][0]
    assert obj["id"] == imported["outputs"]["import"]["object_id"]
    assert obj["measurements"]["bounds_mm"][0] == pytest.approx([40, 0, 0], abs=1e-6)
    assert engine.artifact(workspace, obj["source_artifact_id"]).read_bytes() == data


def test_import_worker_failure_retry_and_workspace_isolation(
    tmp_path: Path, native_python: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = fixture_step(native_python, tmp_path / "fixture")
    engine, workspace, revision = start(tmp_path / "engine")
    operation = import_operation(data)
    with monkeypatch.context() as unavailable:
        unavailable.setenv("UGDE_OCC_PYTHON", str(tmp_path / "missing-worker"))
        with pytest.raises(EngineError) as error:
            execute(engine, workspace, revision, "retry", operation)
        assert error.value.code == "backend_failure"
    assert engine.workspace(workspace)["main_revision"] == revision
    assert list((tmp_path / "engine/artifacts").iterdir()) == []
    result = execute(engine, workspace, revision, "retry", operation)
    other = engine.create_workspace("other")
    with pytest.raises(EngineError) as error:
        execute(
            engine,
            other["workspace_id"],
            other["result_revision"],
            "cross-workspace",
            {
                "id": "import",
                "name": "geometry.cad_import",
                "version": 1,
                "arguments": {
                    "source_artifact_id": result["outputs"]["import"]["source_artifact_id"],
                    "source_up_axis": "Z",
                },
            },
        )
    assert error.value.code == "not_found"
