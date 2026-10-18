"""Native pyMOTO/VTK topology and OpenCASCADE transfer acceptance."""

import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_cad_import import native_python  # noqa: F401
from test_mesh_fields import execute, start

from design_engine.adapters.job_store import JobStore
from design_engine.analysis_contracts import AnalysisRequest
from design_engine.optimization_contracts import TopologyArguments
from design_engine.registry import OPERATIONS


def _job_request(workspace: str, revision: str, object_id: str) -> AnalysisRequest:
    structural = {
        "object_id": object_id,
        "size_mm": 2.5,
        "maximum_elements": 1000,
        "maximum_nodes": 10000,
        "unit": "mm",
        "regions": [
            {"name": "fixed", "axis": "x", "coordinate_mm": 0},
            {"name": "loaded", "axis": "x", "coordinate_mm": 30},
        ],
        "youngs_modulus_pa": 2e9,
        "poisson_ratio": 0.3,
        "displacements": [{"region": "fixed", "values_mm": [0, 0, 0]}],
        "forces": [{"region": "loaded", "total_n": [0, -10, 0]}],
    }
    return AnalysisRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "idempotency_key": "simp-topology-box",
            "operation": {
                "id": "topology",
                "name": "optimization.topology",
                "version": 1,
                "arguments": {
                    "object_id": object_id,
                    "analysis": {
                        "name": "analysis.structural",
                        "arguments": structural,
                    },
                    "voxel_size_mm": 5,
                    "volume_fraction": 0.5,
                    "max_iterations": 40,
                },
            },
        }
    )


def test_topology_contract_requires_a_structural_analysis() -> None:
    with pytest.raises(ValidationError, match="analysis.structural"):
        TopologyArguments.model_validate(
            {
                "object_id": "part",
                "analysis": {"name": "analysis.fluid_internal", "arguments": {}},
                "voxel_size_mm": 2,
            }
        )


@pytest.mark.usefixtures("native_python")
def test_pymoto_simp_produces_feasible_density_and_closed_cad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    matplotlib_config = tmp_path / "matplotlib"
    matplotlib_config.mkdir()
    monkeypatch.setenv("MPLCONFIGDIR", str(matplotlib_config))
    for module_name in ("pymoto", "pyvista"):
        if importlib.util.find_spec(module_name) is None:
            pytest.skip(f"Optional optimization dependency {module_name!r} is not installed")

    engine, workspace, revision = start(tmp_path)
    part = execute(
        engine,
        workspace,
        revision,
        "topology-source-box",
        {
            "id": "beam",
            "name": "geometry.cad_box",
            "version": 1,
            "arguments": {"size": {"value": [30, 15, 10], "unit": "mm"}},
        },
    )
    object_id = part["outputs"]["beam"]["object_id"]
    source_revision = part["result_revision"]
    request = _job_request(workspace, source_revision, object_id)
    payload = request.model_dump(mode="json")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    store = JobStore(engine.database)
    job, _created = store.create(payload, digest)
    claim = store.claim(workspace, job["job_id"])
    assert claim is not None

    result = engine.analyze(request, _job=(job["job_id"], claim[0]))

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["topology"]
    metrics = output["measurements"]
    assert metrics["backend"] == "pyMOTO"
    assert metrics["iterations"] <= 40
    assert metrics["compliance_j"] > 0
    assert metrics["achieved_volume_fraction"] <= 0.5 * 1.01
    assert metrics["shape_transfer"]["representation"] == "faceted_step_brep"
    assert metrics["structural_adequacy"].startswith("not_evaluated")
    assert engine.artifact(workspace, output["density_field_artifact_id"]).suffix == ".vti"
    step = engine.artifact(workspace, output["optimized_shape_step_artifact_id"])
    assert step.stat().st_size > 0
    preview = engine.artifact(workspace, output["optimized_shape_preview_artifact_id"])
    assert preview.stat().st_size > 0
    assert engine.workspace(workspace)["main_revision"] == source_revision
    archive_path = engine.artifact(workspace, output["package_artifact_id"])
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["source_revision"] == source_revision
        assert "topology_density.vti" in archive.namelist()
        assert "optimized_topology.step" in archive.namelist()
    assert OPERATIONS[("optimization.topology", 1)].capability()["status"] == "verified"
