"""Real-library analysis qualification against independent engineering expectations."""

import hashlib
import json
import math
import os
import subprocess
import zipfile
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_cad_import import native_python  # noqa: F401
from test_inspection import box
from test_mesh_fields import execute, qualified_openvdb, start  # noqa: F401

from design_engine.analysis_contracts import AnalysisRequest, StructuralArguments
from design_engine.api.server import build_app
from design_engine.application import EngineError


@pytest.fixture(scope="session")
def qualified_analysis():
    try:
        process = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--platform",
                "linux/amd64",
                "--pull",
                "never",
                "--network",
                "none",
                "--entrypoint",
                "/usr/bin/timeout",
                os.environ.get(
                    "UGDE_ANALYSIS_IMAGE",
                    "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0",
                ),
                "10",
                "/opt/analysis/bin/python",
                "-c",
                "import gmsh, meshio, numpy; from pathlib import Path; assert (gmsh.__version__,meshio.__version__,numpy.__version__)==('4.15.2','5.3.5','2.2.6'); assert Path('/opt/su2/version.txt').read_text().splitlines()==['SU2 8.5.0','Source commit: 12eb826f049ef7f67df974dfcb44cf36ee07c0f8','Discrete adjoint: enabled']; assert all(Path('/opt/su2/bin/'+name).is_file() for name in ('SU2_CFD_AD','SU2_DOT_AD','SU2_DEF')); print('qualified-analysis-runtime')",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        available = process.returncode == 0 and b"qualified-analysis-runtime" in process.stdout
    except OSError, subprocess.TimeoutExpired:
        available = False
    if not available:
        if os.environ.get("UGDE_REQUIRE_ANALYSIS") == "1":
            pytest.fail("Required isolated analysis image is not available")
        pytest.skip("Build the qualified Gmsh/CalculiX/SU2 image to run native analysis tests")


def arguments(identity, size=5):
    return {
        "object_id": identity,
        "size_mm": size,
        "unit": "mm",
        "regions": [
            {"name": "left", "axis": "x", "coordinate_mm": 0},
            {"name": "right", "axis": "x", "coordinate_mm": 100},
        ],
    }


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_face_centroids_disambiguate_two_coplanar_outlets(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "blank", [100, 30, 10])
    body = made["outputs"]["blank"]["object_id"]
    cutter = box(engine, workspace, made["result_revision"], "slot", [80, 10, 10])
    cut_id = cutter["outputs"]["slot"]["object_id"]
    moved = execute(
        engine,
        workspace,
        cutter["result_revision"],
        "position",
        {
            "id": "position",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {"object_id": cut_id, "translation": {"value": [20, 10, 0], "unit": "mm"}},
        },
    )
    cut = execute(
        engine,
        workspace,
        moved["result_revision"],
        "cut",
        {
            "id": "cut",
            "name": "geometry.cad_boolean",
            "version": 1,
            "arguments": {"target_id": body, "tool_id": cut_id, "mode": "difference"},
        },
    )
    args = arguments(body)
    args["regions"] = [
        {"name": "inlet", "axis": "x", "coordinate_mm": 0, "center_mm": [0, 15, 5]},
        {"name": "lower", "axis": "x", "coordinate_mm": 100, "center_mm": [100, 5, 5]},
        {"name": "upper", "axis": "x", "coordinate_mm": 100, "center_mm": [100, 25, 5]},
    ]
    result = engine.analyze(request(workspace, cut["result_revision"], "mesh.generate", args))
    assert result["status"] == "succeeded", result
    evidence = result["outputs"]["result"]
    regions = json.loads(engine.artifact(workspace, evidence["regions_artifact_id"]).read_text())[
        "regions"
    ]
    assert regions["lower"]["face_count"] == regions["upper"]["face_count"] == 1
    assert set(regions["lower"]["node_ids"]).isdisjoint(regions["upper"]["node_ids"])


def structural(identity, size=5):
    return {
        **arguments(identity, size),
        "youngs_modulus_pa": 200e9,
        "poisson_ratio": 0,
        "displacements": [
            {"region": "left", "values_mm": [0, 0, 0]},
            {"region": "right", "values_mm": [0.1, None, None]},
        ],
    }


def thermal(identity, size=5):
    return {
        **arguments(identity, size),
        "conductivity_w_mk": 20,
        "temperatures": [{"region": "left", "value_k": 300}, {"region": "right", "value_k": 400}],
    }


def internal_fluid(identity, size=2.5):
    return {
        "object_id": identity,
        "size_mm": size,
        "unit": "mm",
        "minimum_quality": 0.01,
        "regions": [
            {"name": "inlet", "axis": "x", "coordinate_mm": 0},
            {"name": "outlet", "axis": "x", "coordinate_mm": 100},
        ],
        "density_kg_m3": 1,
        "dynamic_viscosity_pa_s": 0.0025,
        "inlet_velocity_m_s": [1, 0, 0],
        "outlet_pressure_pa": 0,
        "maximum_iterations": 1000,
    }


def request(workspace, revision, name, args, key="analysis"):
    return AnalysisRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "idempotency_key": key,
            "operation": {"id": "result", "name": name, "arguments": args},
        }
    )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("size", [5, 2.5])
def test_axial_bar_stress_strain_reactions_and_refinement(tmp_path, size):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    revision = made["result_revision"]
    req = request(workspace, revision, "analysis.structural", structural(identity, size))
    result = engine.analyze(req)
    assert result["status"] == "succeeded", result
    assert engine.analyze(req) == result
    assert engine.workspace(workspace)["main_revision"] == revision
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["solver_completion"] == "completed"
    assert evidence["fields"]["STRESS"]["component_names"] == [
        "SXX",
        "SYY",
        "SZZ",
        "SXY",
        "SYZ",
        "SZX",
    ]
    assert evidence["mesh_quality"] == "pass"
    assert evidence["mesh_adequacy"] == "not_evaluated"
    # sigma=E*delta/L=200 MPa; A=100 mm2, reaction=20 kN; FRD has six significant digits.
    assert evidence["fields"]["STRESS"]["minimum"][0] == pytest.approx(200e6, rel=3e-5)
    assert evidence["fields"]["STRESS"]["maximum"][0] == pytest.approx(200e6, rel=3e-5)
    assert evidence["fields"]["TOSTRAIN"]["maximum"][0] == pytest.approx(0.001, rel=3e-5)
    assert evidence["fields"]["DISP"]["maximum"][0] == pytest.approx(0.0001, rel=1e-6)
    assert evidence["region_nodal_load_sums"]["left"]["FORC"][0] == pytest.approx(-20000, rel=1e-5)
    assert evidence["region_nodal_load_sums"]["right"]["FORC"][0] == pytest.approx(20000, rel=1e-5)
    import pyvista as pv

    grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
    assert grid.bounds[1] == pytest.approx(0.1)
    studies = engine.simulation_results(workspace, revision)["studies"]
    assert studies[0]["fields"]["STRESS"]["unit"] == "Pa"
    viewed = engine.simulation_frame(workspace, revision, result["execution_id"], "result")
    assert viewed["coordinate_unit"] == "m"
    assert max(viewed["fields"]["DISP"]["values"]) == pytest.approx(0.0001, rel=1e-6)
    assert np.asarray(grid.point_data["DISP"])[:, 0] == pytest.approx(
        grid.points[:, 0] * 0.001, abs=2e-9
    )
    with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["source_revision"] == revision
        assert {
            "source.step",
            "analysis.inp",
            "analysis.frd",
            "analysis.dat",
            "runtime.json",
        } <= set(archive.namelist())
        for item in manifest["files"]:
            assert hashlib.sha256(archive.read(item["path"])).hexdigest() == item["sha256"]
        deck = archive.read("analysis.inp").decode()
        assert "TYPE=C3D10\n" in deck and "C3D10MH" not in deck


@pytest.mark.usefixtures("native_python", "qualified_analysis", "qualified_openvdb")
@pytest.mark.parametrize("source_representation", ["manifold_mesh", "openvdb_level_set"])
def test_structural_analysis_accepts_closed_mesh_and_field_sources(tmp_path, source_representation):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "solid", [10, 8, 6], cad=False)
    source_id = made["outputs"]["solid"]["object_id"]
    source_revision = made["result_revision"]
    bounds = made["outputs"]["solid"]["measurements"]["bounds_mm"]
    if source_representation == "openvdb_level_set":
        converted = execute(
            engine,
            workspace,
            source_revision,
            "field",
            {
                "id": "field",
                "name": "geometry.field_from_mesh",
                "version": 1,
                "arguments": {"object_id": source_id, "voxel_size": 0.25, "unit": "mm"},
            },
        )
        source_id = converted["outputs"]["field"]["object_id"]
        source_revision = converted["result_revision"]
        bounds = converted["outputs"]["field"]["measurements"]["bounds_mm"]

    args = {
        "object_id": source_id,
        "size_mm": 2,
        "unit": "mm",
        "regions": [
            {
                "name": "left",
                "axis": "x",
                "coordinate_mm": bounds[0][0],
                "expected_faces": 0,
                "tolerance_mm": 0.01,
            },
            {
                "name": "right",
                "axis": "x",
                "coordinate_mm": bounds[1][0],
                "expected_faces": 0,
                "tolerance_mm": 0.01,
            },
        ],
        "youngs_modulus_pa": 200e9,
        "poisson_ratio": 0,
        "displacements": [
            {"region": "left", "values_mm": [0, 0, 0]},
            {"region": "right", "values_mm": [0.001, None, None]},
        ],
    }
    result = engine.analyze(
        request(workspace, source_revision, "analysis.structural", args, "faceted-analysis")
    )
    assert result["status"] == "succeeded", result
    evidence = result["outputs"]["result"]["measurements"]
    assert evidence["mesh_quality"] == "pass"
    assert evidence["source_geometry"]["status"] == "pass"
    assert evidence["source_geometry"]["source_representation"] == source_representation
    assert evidence["mesh"]["regions"]["left"]["face_selection_mode"] == "all_matching_facets"
    assert engine.workspace(workspace)["main_revision"] == source_revision


@pytest.mark.usefixtures("native_python", "qualified_openvdb")
@pytest.mark.parametrize("source_representation", ["manifold_mesh", "openvdb_level_set"])
def test_analysis_prepares_faceted_sources_without_changing_design(
    tmp_path, monkeypatch, source_representation
):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "solid", [10, 8, 6], cad=False)
    source_id = made["outputs"]["solid"]["object_id"]
    source_revision = made["result_revision"]
    bounds = made["outputs"]["solid"]["measurements"]["bounds_mm"]
    if source_representation == "openvdb_level_set":
        field = execute(
            engine,
            workspace,
            source_revision,
            "field",
            {
                "id": "field",
                "name": "geometry.field_from_mesh",
                "version": 1,
                "arguments": {"object_id": source_id, "voxel_size": 0.25, "unit": "mm"},
            },
        )
        source_id = field["outputs"]["field"]["object_id"]
        source_revision = field["result_revision"]
        bounds = field["outputs"]["field"]["measurements"]["bounds_mm"]

    def fake_analysis(directory: Path, **_kwargs):
        request_data = json.loads((directory / "request.json").read_text())
        assert request_data["faceted_source"] is True
        assert request_data["source_representation"] == source_representation
        assert (directory / "source.step").read_text().startswith("ISO-10303-21;")
        for filename in (
            "mesh.msh",
            "mesh.vtu",
            "regions.json",
            "report.json",
            "results.vtu",
            "solver.log",
            "analysis.inp",
        ):
            (directory / filename).write_text("adapter routing fixture\n")
        return {"mesh_quality": "pass", "solver_completion": "completed"}

    monkeypatch.setattr("design_engine.application.analysis_adapter.run", fake_analysis)
    args = {
        "object_id": source_id,
        "size_mm": 2,
        "unit": "mm",
        "regions": [
            {
                "name": "left",
                "axis": "x",
                "coordinate_mm": bounds[0][0],
                "expected_faces": 0,
            },
            {
                "name": "right",
                "axis": "x",
                "coordinate_mm": bounds[1][0],
                "expected_faces": 0,
            },
        ],
        "youngs_modulus_pa": 200e9,
        "poisson_ratio": 0,
        "displacements": [
            {"region": "left", "values_mm": [0, 0, 0]},
            {"region": "right", "values_mm": [0.001, None, None]},
        ],
    }
    result = engine.analyze(
        request(workspace, source_revision, "analysis.structural", args, "faceted-preparation")
    )
    evidence = result["outputs"]["result"]["measurements"]
    assert result["status"] == "succeeded"
    assert evidence["source_geometry"]["status"] == "pass"
    assert evidence["source_geometry"]["source_representation"] == source_representation
    assert evidence["source_geometry"]["relative_volume_error"] <= 0.01
    assert engine.workspace(workspace)["main_revision"] == source_revision


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("size", [5, 2.5])
def test_steady_bar_temperature_fourier_flux_and_refinement(tmp_path, size):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.thermal", thermal(identity, size))
    )
    assert result["status"] == "succeeded", result
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    frame = engine.simulation_frame(
        workspace, made["result_revision"], result["execution_id"], "result"
    )
    assert frame["fields"]["NDTEMP"]["components"] == 1
    assert max(frame["fields"]["NDTEMP"]["values"]) == pytest.approx(400)

    assert evidence["fields"]["FLUX"]["minimum"][0] == pytest.approx(-20000, rel=3e-5)
    assert evidence["fields"]["FLUX"]["maximum"][0] == pytest.approx(-20000, rel=3e-5)
    assert evidence["region_nodal_load_sums"]["left"]["RFL"][0] == pytest.approx(-2, rel=1e-5)
    assert evidence["region_nodal_load_sums"]["right"]["RFL"][0] == pytest.approx(2, rel=1e-5)
    import pyvista as pv

    grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
    assert np.asarray(grid.point_data["NDTEMP"]).reshape(-1) == pytest.approx(
        300 + 1000 * grid.points[:, 0], abs=0.002
    )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_mesh_regions_protocol_and_historical_identity(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    revision = made["result_revision"]
    newer = box(engine, workspace, revision, "other", [1, 1, 1])
    req = request(workspace, revision, "mesh.generate", arguments(identity))
    with TestClient(build_app(tmp_path)) as client:
        response = client.post("/api/analyze", json=req.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "succeeded", result
    assert engine.workspace(workspace)["main_revision"] == newer["result_revision"]
    output = result["outputs"]["result"]
    assert output["measurements"]["solver_completion"] == "not_run"
    regions = json.loads(engine.artifact(workspace, output["regions_artifact_id"]).read_text())
    import pyvista as pv

    grid = pv.read(engine.artifact(workspace, output["mesh_view_artifact_id"]))
    for name, x in [("left", 0), ("right", 0.1)]:
        indices = np.asarray(regions["regions"][name]["node_ids"]) - 1
        assert len(indices) > 3
        assert grid.points[indices, 0] == pytest.approx(x, abs=1e-12)
    with pytest.raises(EngineError):
        engine.artifact("other", output["mesh_artifact_id"])


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("failure", ["missing", "ambiguous", "quality", "conflict"])
def test_native_failures_retain_diagnostics_and_allow_retry(tmp_path, failure):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    revision = made["result_revision"]
    args = structural(identity)
    if failure == "missing":
        args["regions"][0]["coordinate_mm"] = 50
    elif failure == "ambiguous":
        args["regions"][0]["expected_faces"] = 2
    elif failure == "quality":
        args["minimum_quality"] = 0.99
    else:
        args["displacements"].append({"region": "left", "values_mm": [1, None, None]})
    req = request(workspace, revision, "analysis.structural", args)
    failed = engine.analyze(req)
    assert failed["status"] == "failed", failed
    assert "result_artifact_id" not in failed["outputs"]["result"]
    diagnostic = engine.artifact(workspace, failed["outputs"]["result"]["diagnostic_artifact_id"])
    with zipfile.ZipFile(diagnostic) as archive:
        assert "failure.json" in archive.namelist()
    assert engine.workspace(workspace)["main_revision"] == revision
    req.operation.arguments = structural(identity)
    succeeded = engine.analyze(req)
    assert succeeded["status"] == "succeeded", succeeded


def test_contracts_reject_unqualified_supports_and_units():
    args = structural("part")
    args["displacements"] = [{"region": "left", "values_mm": [0, None, None]}]
    with pytest.raises(ValidationError, match="fully prescribed"):
        StructuralArguments.model_validate(args)
    args = structural("part")
    args["unit"] = "m"
    with pytest.raises(ValidationError):
        StructuralArguments.model_validate(args)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_internal_duct_flow_matches_square_duct_pressure_drop(tmp_path):
    import pyvista as pv

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    result = engine.analyze(
        request(
            workspace,
            made["result_revision"],
            "analysis.fluid_internal",
            internal_fluid(identity),
        )
    )
    assert result["status"] == "succeeded", result
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["backend"] == "gmsh/su2"
    assert evidence["solver_completion"] == "completed"
    assert evidence["convergence"] == "converged"
    assert evidence["mesh"]["element_type"] == "tetra4"
    assert {"inlet", "outlet", "wall"} <= evidence["mesh"]["regions"].keys()
    assert evidence["fields"]["Pressure"]["unit"] == "Pa"
    assert evidence["fields"]["Velocity"]["unit"] == "m/s"
    assert engine.artifact_media_type(workspace, output["input_artifact_id"]) == "text/plain"
    configuration = engine.artifact(workspace, output["input_artifact_id"]).read_text()
    assert "SOLVER= INC_NAVIER_STOKES" in configuration
    assert "MARKER_INLET= ( inlet" in configuration

    grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
    assert {"Pressure", "Velocity"} <= set(grid.point_data.keys())
    assert np.isfinite(grid.point_data["Pressure"]).all()
    assert np.isfinite(grid.point_data["Velocity"]).all()
    inlet = np.isclose(grid.points[:, 0], 0, atol=1e-10, rtol=0)
    outlet = np.isclose(grid.points[:, 0], 0.1, atol=1e-10, rtol=0)
    inlet_core = (
        inlet
        & (grid.points[:, 1] > 1e-10)
        & (grid.points[:, 1] < 0.01 - 1e-10)
        & (grid.points[:, 2] > 1e-10)
        & (grid.points[:, 2] < 0.01 - 1e-10)
    )
    pressure_drop = float(
        grid.point_data["Pressure"][inlet].mean() - grid.point_data["Pressure"][outlet].mean()
    )
    # Fully developed laminar square-duct reference: f_D Re = 56.91.
    expected_drop = 56.91 * 0.0025 * 1.0 * 0.1 / (2 * 0.01**2)
    assert pressure_drop == pytest.approx(expected_drop, rel=0.4)
    assert inlet_core.any()
    inlet_speed = float(grid.point_data["Velocity"][inlet_core, 0].mean())
    assert inlet_speed == pytest.approx(1, rel=0.35)
    assert np.all(grid.point_data["Velocity"][inlet_core, 0] > 0)

    from design_engine.inspection_contracts import InspectRequest

    snapshot = engine.inspect(
        InspectRequest.model_validate(
            {
                "workspace_id": workspace,
                "source_revision": made["result_revision"],
                "idempotency_key": "fluid-pressure-snapshot",
                "operation": {
                    "id": "pressure-image",
                    "name": "inspection.result_snapshot",
                    "arguments": {
                        "object_ids": [identity],
                        "unit": "mm",
                        "analysis_execution_id": result["execution_id"],
                        "field": "Pressure",
                        "component": 0,
                        "position": [160, 90, 90],
                        "focal_point": [50, 5, 5],
                        "parallel_scale": 60,
                        "width": 400,
                        "height": 240,
                    },
                },
            }
        )
    )
    assert snapshot["status"] == "succeeded", snapshot
    image_output = snapshot["outputs"]["pressure-image"]
    assert image_output["measurements"]["field_unit"] == "Pa"
    assert image_output["measurements"]["analysis_execution_id"] == result["execution_id"]
    assert (
        engine.artifact(workspace, image_output["artifact_id"]).read_bytes().startswith(b"\x89PNG")
    )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("model", ["SA", "SST"])
def test_internal_flow_turbulence_models(tmp_path, model):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    args = internal_fluid(identity, size=5)
    args["turbulence_model"] = model
    args["dynamic_viscosity_pa_s"] = 0.001
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.fluid_internal", args, key=model)
    )

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["solver_completion"] == "completed"
    assert evidence["turbulence_model"] == model
    configuration = engine.artifact(
        workspace, result["outputs"]["result"]["input_artifact_id"]
    ).read_text()
    assert "SOLVER= INC_RANS" in configuration
    assert f"KIND_TURB_MODEL= {model}" in configuration
    marker = (
        "MARKER_INLET_TURBULENT= ( inlet, 10 )"
        if model == "SA"
        else "MARKER_INLET_TURBULENT= ( inlet, 0.05, 10 )"
    )
    assert marker in configuration
    assert np.isfinite(evidence["fields"]["Velocity"]["maximum"]).all()
    import pyvista as pv

    fields = pv.read(engine.artifact(workspace, result["outputs"]["result"]["result_artifact_id"]))
    available = {name.casefold().replace("_", ""): name for name in fields.point_data}
    required = {"nutilde"} if model == "SA" else {"turbkinenergy", "omega"}
    assert required <= available.keys(), sorted(fields.point_data.keys())
    assert all(np.isfinite(fields.point_data[available[name]]).all() for name in required)
    reported = {
        name.casefold().replace("_", ""): descriptor
        for name, descriptor in evidence["fields"].items()
    }
    assert required <= reported.keys()
    expected_units = {
        "nutilde": "m²/s",
        "turbkinenergy": "m²/s²",
        "omega": "1/s",
    }
    assert all(reported[name]["unit"] == expected_units[name] for name in required)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_turbulent_mesh_study_rejects_imbalance_and_records_wall_resolution(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    args = internal_fluid(identity, size=2.5)
    args.update(
        density_kg_m3=1000,
        dynamic_viscosity_pa_s=0.001,
        maximum_elements=200000,
        turbulence_model="SST",
        cfl_number=50,
        slope_limiter="VENKATAKRISHNAN_WANG",
        residual_target_log10=-6,
        maximum_iterations=3000,
        solver_timeout_seconds=120,
        wall_resolution={
            "treatment": "standard_wall_function",
            "minimum_y_plus": 5,
            "maximum_y_plus": 350,
        },
        verification={
            "mesh_sizes_mm": [2.5, 2.25, 2.0],
            "quantities": [
                {
                    "name": "pressure_maximum",
                    "field": "Pressure",
                    "unit": "Pa",
                    "reduction": "maximum",
                    "relative_tolerance": 0.05,
                    "absolute_tolerance": 0.1,
                },
                {
                    "name": "speed_maximum",
                    "field": "Velocity",
                    "component": "magnitude",
                    "unit": "m/s",
                    "reduction": "maximum",
                    "relative_tolerance": 0.05,
                    "absolute_tolerance": 0.001,
                },
            ],
        },
    )
    result = engine.analyze(
        request(
            workspace,
            made["result_revision"],
            "analysis.fluid_internal",
            args,
            "sst-wall-mesh-qualification",
        )
    )
    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    evidence = result["outputs"]["result"]["measurements"]
    levels = evidence["refinement"]["levels"]
    assert evidence["mesh_adequacy"] == "fail", json.dumps(
        {
            "mesh_adequacy": evidence["mesh_adequacy"],
            "levels": [
                {
                    "elements": level["mesh"]["element_count"],
                    "residual": level["residual_convergence"],
                    "balance": level["conservation"]["relative_imbalance"],
                    "wall": level["wall_resolution"],
                    "quantities": level["quantities"],
                }
                for level in levels
            ],
            "comparisons": evidence["refinement"]["comparisons"],
        },
        indent=2,
    )
    assert evidence["solution_adequacy"] == "fail"
    assert all(level["wall_resolution"]["status"] == "pass" for level in levels)
    assert levels[0]["residual_convergence"] == "converged"
    assert levels[0]["conservation"]["status"] == "pass"
    assert any(level["conservation"]["status"] == "fail" for level in levels[1:])
    assert all(
        sample["evaluated_sample_count"] > 0
        and sample["zero_y_plus_count"] > 0
        and sample["y_plus"]["positive_p05"] >= 5
        and sample["y_plus"]["maximum"] <= 350
        for level in levels
        for sample in level["wall_resolution"]["samples"]
    )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("turbulence_model", ["none", "SST"])
def test_internal_flow_transient_time_domain(tmp_path, turbulence_model):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    args = internal_fluid(identity, size=5)
    args["transient"] = {"time_step_s": 0.001, "time_steps": 3, "inner_iterations": 20}
    args["turbulence_model"] = turbulence_model
    if turbulence_model != "none":
        args["dynamic_viscosity_pa_s"] = 0.001
    args.pop("inlet_velocity_m_s")
    args.pop("outlet_pressure_pa")
    args["regions"][0]["velocity_m_s"] = [1, 0, 0]
    result = engine.analyze(
        request(
            workspace,
            made["result_revision"],
            "analysis.fluid_internal",
            args,
            key="transient-" + turbulence_model,
        )
    )

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["solver_completion"] == "completed"
    assert evidence["flow_regime"] == "transient"
    assert evidence["turbulence_model"] == turbulence_model
    assert evidence["convergence"] == "time_domain_completed"
    assert evidence["time_steps_completed"] == 3
    history = engine.simulation_results(workspace, made["result_revision"])["studies"][0]["frames"]
    assert [frame["time"] for frame in history] == pytest.approx([0.001, 0.002, 0.003])
    first_frame = engine.simulation_frame(
        workspace, made["result_revision"], result["execution_id"], "result", 0
    )
    assert first_frame["time"] == pytest.approx(0.001)
    assert {"Pressure", "Velocity"} <= first_frame["fields"].keys()
    assert evidence["physical_time_s"] == pytest.approx(0.003)
    configuration = engine.artifact(
        workspace, result["outputs"]["result"]["input_artifact_id"]
    ).read_text()
    assert "TIME_DOMAIN= YES" in configuration
    assert "TIME_MARCHING= DUAL_TIME_STEPPING-1ST_ORDER" in configuration
    assert "TIME_ITER= 3" in configuration
    if turbulence_model != "none":
        assert "SOLVER= INC_RANS" in configuration
        assert "KIND_TURB_MODEL= SST" in configuration
    with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as package:
        names = set(package.namelist())
    assert {"flow_00000.vtk", "flow_00001.vtk", "flow_00002.vtk"} <= names


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_transient_time_step_refinement_rejects_unstable_unbalanced_solution(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    args = internal_fluid(identity, size=2.5)
    args["transient"] = {"time_step_s": 0.001, "time_steps": 3, "inner_iterations": 120}
    args["initial_velocity_m_s"] = [1, 0, 0]
    args["cfl_number"] = 5
    args["spatial_order"] = 1
    args["residual_target_log10"] = -5
    args["verification"] = {
        "time_step_refinement_factors": [1, 2, 4],
        "quantities": [
            {
                "name": "peak_pressure",
                "field": "Pressure",
                "unit": "Pa",
                "reduction": "maximum",
                "time_reduction": "maximum",
                "relative_tolerance": 0.02,
                "absolute_tolerance": 1e-5,
            }
        ],
    }
    args["regions"][0]["velocity_m_s"] = [1, 0, 0]
    args.pop("inlet_velocity_m_s")
    args.pop("outlet_pressure_pa")
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.fluid_internal", args, "time-refine")
    )
    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["temporal_adequacy"] == "fail"
    assert evidence["mesh_adequacy"] == "not_evaluated"
    assert evidence["solution_adequacy"] == "fail"
    assert evidence["temporal_refinement"]["same_mesh"] is True
    assert evidence["temporal_refinement"]["same_physical_duration"] is True
    assert any(
        item["status"] == "fail"
        for comparison in evidence["temporal_refinement"]["comparisons"]
        for item in comparison["quantities"].values()
    )
    assert any(
        level["conservation"]["status"] == "fail"
        for level in evidence["temporal_refinement"]["levels"]
    )
    assert [
        level["time_step_refinement_factor"] for level in evidence["temporal_refinement"]["levels"]
    ] == [
        1,
        2,
        4,
    ]
    quantity = evidence["quantities"]["peak_pressure"]
    assert quantity["time_reduction"] == "maximum"
    assert quantity["time_sample_count"] == 12
    assert quantity["physical_time_s"] == pytest.approx(quantity["time_step_index"] * 0.00025)
    with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as package:
        names = set(package.namelist())
        assert "temporal/level_000/request.json" in names
        assert "temporal/level_001/request.json" in names
        assert "temporal/level_002/request.json" in names


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_transient_laminar_startup_passes_time_step_stability(tmp_path):
    import pyvista as pv

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    args = internal_fluid(identity, size=1.7)
    args["transient"] = {"time_step_s": 0.01, "time_steps": 20, "inner_iterations": 400}
    args["initial_velocity_m_s"] = [0, 0, 0]
    args["cfl_number"] = 500
    args["regions"][0].update(
        velocity_m_s=[2.25, 0, 0],
        velocity_profile={
            "center_mm": [0, 5, 5],
            "axis_u": [0, 1, 0],
            "axis_v": [0, 0, 1],
            "half_widths_mm": [5, 5],
        },
    )
    args["verification"] = {
        "time_step_refinement_factors": [1, 2, 4],
        "quantities": [
            {
                "name": "final_pressure_maximum",
                "field": "Pressure",
                "unit": "Pa",
                "reduction": "maximum",
                "time_reduction": "final",
                "relative_tolerance": 0.05,
                "absolute_tolerance": 0.1,
            },
            {
                "name": "final_speed_maximum",
                "field": "Velocity",
                "component": "magnitude",
                "unit": "m/s",
                "reduction": "maximum",
                "time_reduction": "final",
                "relative_tolerance": 0.05,
                "absolute_tolerance": 0.001,
            },
        ],
    }
    args.pop("inlet_velocity_m_s")
    args.pop("outlet_pressure_pa")
    result = engine.analyze(
        request(
            workspace,
            made["result_revision"],
            "analysis.fluid_internal",
            args,
            "transient-laminar-stability",
        )
    )
    assert result["status"] == "succeeded", json.dumps(
        {"error": result.get("error"), "measurements": result.get("outputs", {}).get("result", {})},
        indent=2,
    )
    evidence = result["outputs"]["result"]["measurements"]
    assert evidence["temporal_adequacy"] == "pass", json.dumps(
        {
            "temporal_adequacy": evidence["temporal_adequacy"],
            "comparisons": evidence["temporal_refinement"]["comparisons"],
            "levels": [
                {
                    "factor": level["time_step_refinement_factor"],
                    "residual": level["residual_convergence"],
                    "imbalance": level["conservation"]["relative_imbalance"],
                    "failed_step_balances": sum(
                        step["status"] != "pass"
                        for step in level["conservation"]["physical_step_balances"]
                    ),
                    "quantities": {
                        name: quantity["value"] for name, quantity in level["quantities"].items()
                    },
                }
                for level in evidence["temporal_refinement"]["levels"]
            ],
        },
        indent=2,
    )
    assert evidence["solution_adequacy"] == "not_evaluated"
    assert evidence["temporal_refinement"]["same_mesh"] is True
    assert evidence["temporal_refinement"]["same_physical_duration"] is True
    assert all(
        level["residual_convergence"] == "converged" and level["conservation"]["status"] == "pass"
        for level in evidence["temporal_refinement"]["levels"]
    )
    assert [
        level["time_step_refinement_factor"] for level in evidence["temporal_refinement"]["levels"]
    ] == [1, 2, 4]
    assert evidence["temporal_refinement"]["levels"][-1]["time_steps"] == 80
    assert evidence["quantities"]["final_pressure_maximum"]["physical_time_s"] == pytest.approx(0.2)
    assert evidence["conservation"]["port_mass_flow_kg_s"]["inlet"] == pytest.approx(1e-4, rel=0.08)
    grid = pv.read(engine.artifact(workspace, result["outputs"]["result"]["result_artifact_id"]))
    inlet = np.isclose(grid.points[:, 0], 0, atol=1e-10, rtol=0)
    outlet = np.isclose(grid.points[:, 0], 0.1, atol=1e-10, rtol=0)
    pressure_drop = float(
        grid.point_data["Pressure"][inlet].mean() - grid.point_data["Pressure"][outlet].mean()
    )
    expected_pressure_drop = 56.91 * 0.0025 * 1 * 0.1 / (2 * 0.01**2)
    assert pressure_drop == pytest.approx(expected_pressure_drop, rel=0.15)
    with zipfile.ZipFile(
        engine.artifact(workspace, result["outputs"]["result"]["package_artifact_id"])
    ) as package:
        assert "inlet.dat" in package.namelist()
        assert "SPECIFIED_INLET_PROFILE= YES" in package.read("analysis.cfg").decode()
        for index, last_step in enumerate((19, 39, 79)):
            prefix = f"temporal/level_{index:03}/"
            volumes = [
                name
                for name in package.namelist()
                if name.startswith(prefix) and name.endswith(".vtk") and "/surface" not in name
            ]
            assert len(volumes) == 2
            assert prefix + f"flow_{last_step:05}.vtk" in volumes


def branched_flow(engine, workspace, revision):
    main = box(engine, workspace, revision, "main", [100, 10, 10])
    branch = box(engine, workspace, main["result_revision"], "branch", [10, 20, 10])
    branch_id = branch["outputs"]["branch"]["object_id"]
    placed = execute(
        engine,
        workspace,
        branch["result_revision"],
        "place-branch",
        {
            "id": "place-branch",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": branch_id,
                "translation": {"value": [45, 10, 0], "unit": "mm"},
            },
        },
    )
    branch_angle = math.radians(20)
    rotated = execute(
        engine,
        workspace,
        placed["result_revision"],
        "rotate-branch",
        {
            "id": "rotate-branch",
            "name": "geometry.cad_rotate",
            "version": 1,
            "arguments": {
                "object_id": placed["outputs"]["place-branch"]["object_id"],
                "axis": [0, 0, 1],
                "pivot": {"value": [50, 10, 5], "unit": "mm"},
                "angle": {"value": 20, "unit": "deg"},
            },
        },
    )
    fused = execute(
        engine,
        workspace,
        rotated["result_revision"],
        "fuse-branch",
        {
            "id": "fuse-branch",
            "name": "geometry.cad_boolean",
            "version": 1,
            "arguments": {
                "target_id": main["outputs"]["main"]["object_id"],
                "tool_id": rotated["outputs"]["rotate-branch"]["object_id"],
                "mode": "union",
            },
        },
    )
    identity = fused["outputs"]["fuse-branch"]["object_id"]
    args = internal_fluid(identity, size=5)
    args["cfl_number"] = 5
    args["slope_limiter"] = "VENKATAKRISHNAN"
    args.pop("inlet_velocity_m_s")
    args.pop("outlet_pressure_pa")
    args["regions"] = [
        {
            "name": "inlet",
            "role": "inlet",
            "axis": "x",
            "coordinate_mm": 0,
            "velocity_m_s": [1, 0, 0],
        },
        {
            "name": "outlet_main",
            "role": "outlet",
            "axis": "x",
            "coordinate_mm": 100,
            "pressure_pa": 0,
        },
        {
            "name": "outlet_branch",
            "role": "outlet",
            "normal": [-math.sin(branch_angle), math.cos(branch_angle), 0],
            "point_mm": [
                50 - math.sin(branch_angle) * 20,
                10 + math.cos(branch_angle) * 20,
                5,
            ],
            "pressure_pa": 0,
        },
    ]
    return fused, args


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_branched_internal_flow_supports_multiple_ports(tmp_path):
    engine, workspace, revision = start(tmp_path)
    fused, args = branched_flow(engine, workspace, revision)
    branch_angle = math.radians(20)
    baseline = engine.analyze(
        request(
            workspace,
            fused["result_revision"],
            "analysis.fluid_internal",
            args,
            key="branch-baseline",
        )
    )
    assert baseline["status"] == "succeeded", baseline
    baseline_evidence = baseline["outputs"]["result"]["measurements"]
    assert baseline_evidence["convergence"] == "not_converged"
    # Explicit first-order FDS is a requested scheme, never a silent fallback.
    args["spatial_order"] = 1
    args["maximum_iterations"] = 2500
    result = engine.analyze(
        request(workspace, fused["result_revision"], "analysis.fluid_internal", args, key="branch")
    )

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["solver_completion"] == "completed"
    assert evidence["convergence"] == "converged"
    assert evidence["final_log10_pressure_residual"] <= -8
    assert (
        evidence["final_log10_pressure_residual"]
        < baseline_evidence["final_log10_pressure_residual"]
    )
    assert all(value <= -8 for value in evidence["step_final_log10_residuals"][0].values())
    # This intentionally coarse branch is not physically adequate despite residual convergence.
    assert evidence["conservation"]["status"] == "fail"
    assert evidence["conservation"]["relative_imbalance"] > 0.01
    assert evidence["solution_adequacy"] == "fail"
    assert evidence["spatial_order"] == 1
    assert {"inlet", "outlet_main", "outlet_branch", "wall"} <= evidence["mesh"]["regions"].keys()
    assert evidence["fields"]["Velocity"]["unit"] == "m/s"
    import pyvista as pv

    grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
    branch_normal = np.array([-math.sin(branch_angle), math.cos(branch_angle), 0])
    branch_point = (
        np.array([50 - math.sin(branch_angle) * 20, 10 + math.cos(branch_angle) * 20, 5]) / 1000
    )
    branch_port = np.isclose(
        grid.points @ branch_normal, branch_point @ branch_normal, atol=1e-8, rtol=0
    )
    assert branch_port.any()
    # Positive normal velocity at the angled outlet confirms flow reaches its port.
    assert float((grid.point_data["Velocity"][branch_port] @ branch_normal).mean()) > 0
    assert np.linalg.norm(grid.point_data["Velocity"], axis=1).max() < 5
    # Independently integrate the exported nodal velocity with VTK on the three
    # known port surfaces. SU2's native marker convention is positive inward.
    surface = grid.extract_surface(algorithm="dataset_surface")
    centers = surface.cell_centers().points
    for name, normal, point in [
        ("inlet", np.array([-1, 0, 0]), np.array([0, 0, 0])),
        ("outlet_main", np.array([1, 0, 0]), np.array([0.1, 0, 0])),
        ("outlet_branch", branch_normal, branch_point),
    ]:
        selected = np.isclose(centers @ normal, point @ normal, atol=1e-8, rtol=0)
        assert selected.any()
        integrated = surface.extract_cells(selected).integrate_data()
        outward = float(integrated.point_data["Velocity"][0] @ normal)
        assert evidence["conservation"]["port_mass_flow_kg_s"][name] == pytest.approx(
            -outward, rel=2e-5
        )
    configuration = engine.artifact(workspace, output["input_artifact_id"]).read_text()
    assert "outlet_main" in configuration and "outlet_branch" in configuration
    assert "MUSCL_FLOW= NO" in configuration


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_internal_flow_accepts_multiple_fluid_volumes(tmp_path):
    engine, workspace, revision = start(tmp_path)
    first = box(engine, workspace, revision, "channel-a", [100, 10, 10])
    second = box(engine, workspace, first["result_revision"], "channel-b", [100, 10, 10])
    placed = execute(
        engine,
        workspace,
        second["result_revision"],
        "place-channel-b",
        {
            "id": "place-channel-b",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": second["outputs"]["channel-b"]["object_id"],
                "translation": {"value": [0, 20, 0], "unit": "mm"},
            },
        },
    )
    merged = execute(
        engine,
        workspace,
        placed["result_revision"],
        "merge-channels",
        {
            "id": "merge-channels",
            "name": "geometry.cad_boolean",
            "version": 1,
            "arguments": {
                "target_id": first["outputs"]["channel-a"]["object_id"],
                "tool_id": placed["outputs"]["place-channel-b"]["object_id"],
                "mode": "union",
            },
        },
    )
    identity = merged["outputs"]["merge-channels"]["object_id"]
    args = internal_fluid(identity, size=5)
    args["regions"] = [
        {
            "name": "inlet",
            "role": "inlet",
            "axis": "x",
            "coordinate_mm": 0,
            "expected_faces": 2,
            "velocity_m_s": [1, 0, 0],
        },
        {
            "name": "outlet",
            "role": "outlet",
            "axis": "x",
            "coordinate_mm": 100,
            "expected_faces": 2,
            "pressure_pa": 0,
        },
    ]
    args.pop("inlet_velocity_m_s")
    args.pop("outlet_pressure_pa")
    result = engine.analyze(
        request(
            workspace,
            merged["result_revision"],
            "analysis.fluid_internal",
            args,
            key="parallel-channels",
        )
    )

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["solver_completion"] == "completed"
    assert evidence["mesh"]["regions"]["inlet"]["face_count"] == 2
    assert evidence["mesh"]["regions"]["outlet"]["face_count"] == 2
    import pyvista as pv

    grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
    inlet_nodes = np.isclose(grid.points[:, 0], 0, atol=1e-8, rtol=0)
    assert inlet_nodes.sum() > 4
    assert float(grid.point_data["Velocity"][inlet_nodes, 0].mean()) > 0


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_cantilever_bending_refinement_and_total_nodal_load(tmp_path):
    import pyvista as pv

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "beam", [100, 10, 10])
    identity = made["outputs"]["beam"]["object_id"]
    displacements = []
    counts = []
    for size in (10, 5, 2.5):
        args = structural(identity, size)
        args["poisson_ratio"] = 0.3
        args["displacements"] = [{"region": "left", "values_mm": [0, 0, 0]}]
        args["forces"] = [{"region": "right", "total_n": [0, 0, -10]}]
        result = engine.analyze(
            request(workspace, made["result_revision"], "analysis.structural", args, key=str(size))
        )
        assert result["status"] == "succeeded", result
        output = result["outputs"]["result"]
        evidence = output["measurements"]
        assert evidence["region_nodal_load_sums"]["left"]["FORC"][2] == pytest.approx(10, rel=1e-5)
        grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
        tip = np.isclose(grid.points[:, 0], 0.1, atol=1e-12, rtol=0)
        displacements.append(float(-grid.point_data["DISP"][tip, 2].mean()))
        counts.append(evidence["mesh"]["element_count"])
    # Euler-Bernoulli tip displacement F L^3/(3 E I), I=b*h^3/12.
    # A 5% allowance covers 3D clamp/shear effects absent from the slender-beam reference.
    reference = 10 * 0.1**3 / (3 * 200e9 * (0.01 * 0.01**3 / 12))
    assert displacements[-1] == pytest.approx(reference, rel=0.05), displacements
    assert abs(displacements[-1] - displacements[-2]) / displacements[-1] < 0.02, displacements
    assert counts[0] < counts[1] < counts[2]


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("field_name", ["NDTEMP", "STRESS"])
def test_result_snapshot_has_units_and_rejects_stale_sources(tmp_path, field_name):
    from design_engine.inspection_contracts import InspectRequest

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    revision = made["result_revision"]
    mode, settings = (
        ("analysis.thermal", thermal(identity))
        if field_name == "NDTEMP"
        else ("analysis.structural", structural(identity))
    )
    solved = engine.analyze(request(workspace, revision, mode, settings))
    assert solved["status"] == "succeeded", solved
    query = InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "idempotency_key": "field-snapshot",
            "operation": {
                "id": "image",
                "name": "inspection.result_snapshot",
                "arguments": {
                    "object_ids": [identity],
                    "unit": "mm",
                    "analysis_execution_id": solved["execution_id"],
                    "field": field_name,
                    "component": 0,
                    "position": [160, 90, 90],
                    "focal_point": [50, 5, 5],
                    "parallel_scale": 60,
                    "width": 400,
                    "height": 240,
                },
            },
        }
    )
    snapshot = engine.inspect(query)
    assert snapshot["status"] == "succeeded"
    output = snapshot["outputs"]["image"]
    assert output["measurements"]["field_unit"] == ("K" if field_name == "NDTEMP" else "Pa")
    expected_range = [300, 400] if field_name == "NDTEMP" else [200e6, 200e6]
    assert output["measurements"]["visible_field_range"] == pytest.approx(expected_range, rel=3e-5)
    assert output["measurements"]["analysis_execution_id"] == solved["execution_id"]
    assert engine.artifact(workspace, output["artifact_id"]).read_bytes().startswith(b"\x89PNG")
    from PIL import Image

    with Image.open(engine.artifact(workspace, output["artifact_id"])) as image:
        pixels = np.asarray(image)
        # The dark technical view needs a readable light quantity/unit legend.
        assert int((pixels[170:230, :, :3].min(axis=2) > 180).sum()) > 20

    newer = box(engine, workspace, revision, "other", [1, 1, 1])
    query.source_revision = newer["result_revision"]
    query.idempotency_key = "stale"
    with pytest.raises(EngineError, match="source revision"):
        engine.inspect(query)
    query.source_revision = revision
    query.idempotency_key = "missing-field"
    query.operation.arguments["field"] = "STRESS" if field_name == "NDTEMP" else "FLUX"
    with pytest.raises(EngineError, match="unavailable"):
        engine.inspect(query)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_result_overlay_exports_colored_surface_in_viewer_units(tmp_path):
    import trimesh

    from design_engine.inspection_contracts import InspectRequest

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    revision = made["result_revision"]
    solved = engine.analyze(
        request(workspace, revision, "analysis.thermal", thermal(identity), key="thermal-overlay")
    )
    assert solved["status"] == "succeeded", solved
    query = InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "idempotency_key": "thermal-overlay-viewer",
            "operation": {
                "id": "overlay",
                "name": "inspection.result_overlay",
                "arguments": {
                    "object_ids": [identity],
                    "unit": "mm",
                    "analysis_execution_id": solved["execution_id"],
                    "field": "NDTEMP",
                    "component": 0,
                },
            },
        }
    )
    result = engine.inspect(query)
    assert result["status"] == "succeeded", result
    output = result["outputs"]["overlay"]
    measurements = output["measurements"]
    assert measurements["field_unit"] == "K"
    assert measurements["visible_field_range"] == pytest.approx([300, 400], rel=3e-5)
    assert measurements["coordinate_unit"] == "m"
    path = engine.artifact(workspace, output["artifact_id"])
    assert path.read_bytes().startswith(b"glTF")
    assert engine.artifact_media_type(workspace, output["artifact_id"]) == "model/gltf-binary"
    overlay = trimesh.load(path, force="mesh")
    assert np.allclose(overlay.bounds, [[0, 0, 0], [0.1, 0.01, 0.01]], atol=1e-8, rtol=0)
    assert len(np.unique(overlay.visual.vertex_colors, axis=0)) > 1
    changed = box(engine, workspace, revision, "newer-revision", [1, 1, 1])
    query.source_revision = changed["result_revision"]
    query.idempotency_key = "stale-thermal-overlay"
    with pytest.raises(EngineError, match="source revision"):
        engine.inspect(query)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_prescribed_nodal_heat_balances_the_fixed_temperature_boundary(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    args = thermal(identity)
    args["temperatures"] = [{"region": "left", "value_k": 300}]
    args["heat_loads"] = [{"region": "right", "total_w": 2}]
    result = engine.analyze(request(workspace, made["result_revision"], "analysis.thermal", args))
    assert result["status"] == "succeeded", result
    evidence = result["outputs"]["result"]["measurements"]
    assert evidence["region_nodal_load_sums"]["left"]["RFL"][0] == pytest.approx(-2, rel=1e-5)
    assert evidence["region_nodal_load_sums"]["right"]["RFL"][0] == pytest.approx(2, rel=1e-5)
    assert evidence["fields"]["NDTEMP"]["maximum"][0] > 300


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("mode", ["structural", "thermal"])
def test_production_refinement_preserves_evidence_and_checks_design_limits(tmp_path, mode):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    args = structural(identity) if mode == "structural" else thermal(identity)
    quantity = (
        {
            "name": "axial_stress",
            "field": "STRESS",
            "component": 0,
            "unit": "Pa",
            "minimum": 199e6,
            "maximum": 201e6,
        }
        if mode == "structural"
        else {
            "name": "hot_end",
            "field": "NDTEMP",
            "component": 0,
            "unit": "K",
            "minimum": 399.9,
            "maximum": 400.1,
        }
    )
    args["verification"] = {"mesh_sizes_mm": [5, 3.5, 2.5], "quantities": [quantity]}
    req = request(workspace, made["result_revision"], "analysis." + mode, args)
    with TestClient(build_app(tmp_path)) as client:
        response = client.post("/api/analyze", json=req.model_dump(mode="json"))
        assert response.status_code == 200
        result = response.json()
    assert result["status"] == "succeeded", result
    assert engine.analyze(req) == result
    assert engine.workspace(workspace)["main_revision"] == made["result_revision"]
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["mesh_adequacy"] == evidence["solution_adequacy"] == "pass", evidence
    assert evidence["requirement_satisfaction"] == "pass"
    assert evidence["conservation"]["status"] == "pass"
    assert len(evidence["refinement"]["levels"]) == 3
    counts = [level["mesh"]["element_count"] for level in evidence["refinement"]["levels"]]
    assert counts[0] < counts[1] < counts[2]
    expected = 200e6 if mode == "structural" else 400
    assert evidence["quantities"][quantity["name"]]["value"] == pytest.approx(expected, rel=3e-5)
    with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["source_revision"] == made["result_revision"]
        for index, size in enumerate([5, 3.5, 2.5]):
            prefix = f"refinement/level_{index:03}/"
            assert {
                prefix + name
                for name in [
                    "request.json",
                    "source.step",
                    "mesh.msh",
                    "results.vtu",
                    "solver.log",
                    "report.json",
                    "runtime.json",
                ]
            } <= set(archive.namelist())
            assert json.loads(archive.read(prefix + "request.json"))["arguments"]["size_mm"] == size
        for index in range(3):
            prefix = f"refinement/level_{index:03}/"
            runtime = json.loads(archive.read(prefix + "runtime.json"))
            assert (
                runtime["worker_sha256"]
                == hashlib.sha256(archive.read(prefix + "worker_source/worker.py")).hexdigest()
            )
        assert archive.read("results.vtu") == archive.read("refinement/level_002/results.vtu")
        for item in manifest["files"]:
            assert hashlib.sha256(archive.read(item["path"])).hexdigest() == item["sha256"]


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_single_run_reports_real_balance_and_failing_design_limit_without_approval(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    args = structural(made["outputs"]["bar"]["object_id"])
    args["verification"] = {
        "quantities": [{"name": "allowable", "field": "STRESS", "unit": "Pa", "maximum": 190e6}]
    }
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.structural", args)
    )
    assert result["status"] == "succeeded", result
    evidence = result["outputs"]["result"]["measurements"]
    assert evidence["conservation"]["status"] == "pass"
    assert evidence["requirement_satisfaction"] == "fail"
    assert evidence["mesh_adequacy"] == evidence["solution_adequacy"] == "not_evaluated"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_production_cantilever_refinement_matches_beam_reference(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "beam", [100, 10, 10])
    args = structural(made["outputs"]["beam"]["object_id"], 10)
    args.update(
        poisson_ratio=0.3,
        displacements=[{"region": "left", "values_mm": [0, 0, 0]}],
        forces=[{"region": "right", "total_n": [0, 0, -10]}],
    )
    args["verification"] = {
        "mesh_sizes_mm": [10, 5, 2.5, 1.25],
        "quantities": [
            {
                "name": "tip_z",
                "field": "DISP",
                "component": 2,
                "reduction": "minimum",
                "unit": "m",
                "relative_tolerance": 0.02,
            }
        ],
    }
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.structural", args)
    )
    assert result["status"] == "succeeded", result
    evidence = result["outputs"]["result"]["measurements"]
    assert evidence["mesh_adequacy"] == evidence["solution_adequacy"] == "pass", evidence
    reference = 10 * 0.1**3 / (3 * 200e9 * (0.01 * 0.01**3 / 12))
    assert -evidence["quantities"]["tip_z"]["value"] == pytest.approx(reference, rel=0.05)
    assert evidence["conservation"]["moment_balance"]["status"] == "pass"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_native_refinement_failure_publishes_diagnostics_without_partial_solution(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    args = structural(made["outputs"]["bar"]["object_id"])
    args["verification"] = {
        "mesh_sizes_mm": [5, 2.5, 0.5],
        "quantities": [{"name": "stress", "field": "STRESS", "unit": "Pa"}],
    }
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.structural", args)
    )
    assert result["status"] == "failed", result
    assert "Mesh refinement level 2" in result["error"]["message"]
    output = result["outputs"]["result"]
    assert "result_artifact_id" not in output
    assert engine.workspace(workspace)["main_revision"] == made["result_revision"]
    with zipfile.ZipFile(engine.artifact(workspace, output["diagnostic_artifact_id"])) as archive:
        assert "refinement/level_000/solver.log" in archive.namelist()
        assert not any(
            name.endswith(("results.vtu", "analysis.frd")) for name in archive.namelist()
        )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_fluid_refinement_retains_all_meshes_and_rejects_unstable_quantities(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    args = internal_fluid(made["outputs"]["duct"]["object_id"], 5)
    args.update(spatial_order=1, cfl_number=5, maximum_iterations=2500)
    args["verification"] = {
        "mesh_sizes_mm": [5, 4, 3],
        "quantities": [
            {"name": "pressure_peak", "field": "Pressure", "unit": "Pa", "relative_tolerance": 1e-6}
        ],
    }
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.fluid_internal", args)
    )
    assert result["status"] == "succeeded", result
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["mesh_adequacy"] == evidence["solution_adequacy"] == "fail", evidence
    assert len(evidence["refinement"]["levels"]) == 3
    assert evidence["quantities"]["pressure_peak"]["value"] > 0
    assert any(
        item["quantities"]["pressure_peak"]["status"] == "fail"
        for item in evidence["refinement"]["comparisons"]
    )
    with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as package:
        for index in range(3):
            prefix = f"refinement/level_{index:03}/"
            assert {
                prefix + name for name in ["analysis.cfg", "mesh.su2", "history.csv", "report.json"]
            } <= set(package.namelist())


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize(
    "quantity",
    [
        {"field": "STRESS", "unit": "MPa"},
        {"field": "DISP", "unit": "m", "component": 3},
        {"field": "STRESS", "unit": "Pa", "component": "magnitude"},
    ],
)
def test_invalid_verification_field_semantics_never_publish_solution(tmp_path, quantity):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    args = structural(made["outputs"]["bar"]["object_id"])
    args["verification"] = {"quantities": [{"name": "invalid", **quantity}]}
    result = engine.analyze(
        request(workspace, made["result_revision"], "analysis.structural", args)
    )
    assert result["status"] == "failed", result
    assert "result_artifact_id" not in result["outputs"]["result"]
    assert "diagnostic_artifact_id" in result["outputs"]["result"]
    assert engine.workspace(workspace)["main_revision"] == made["result_revision"]


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_wall_refinement_reduces_surface_edges_and_preserves_domain(tmp_path):
    import pyvista as pv

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    args = internal_fluid(made["outputs"]["duct"]["object_id"], size=5)
    args.update(spatial_order=1, cfl_number=5, maximum_iterations=2500)
    medians = []
    counts = []
    for method, refinement in [
        ("GREEN_GAUSS", None),
        ("WEIGHTED_LEAST_SQUARES", {"size_ratio": 0.5, "transition_distance_mm": 2}),
    ]:
        args.update(gradient_method=method, wall_refinement=refinement)
        result = engine.analyze(
            request(workspace, made["result_revision"], "analysis.fluid_internal", args, key=method)
        )
        assert result["status"] == "succeeded", result
        output = result["outputs"]["result"]
        evidence = output["measurements"]
        assert evidence["gradient_method"] == method
        expected_refinement = {**refinement, "sampling": 100} if refinement else None
        assert evidence["wall_refinement"] == expected_refinement
        assert evidence["mesh_adequacy"] == "not_evaluated"
        assert evidence["solution_adequacy"] != "pass"
        assert evidence["conservation"]["relative_tolerance"] == 0.01
        config = engine.artifact(workspace, output["input_artifact_id"]).read_text()
        assert f"NUM_METHOD_GRAD= {method}" in config
        grid = pv.read(engine.artifact(workspace, output["result_artifact_id"]))
        assert grid.volume == pytest.approx(0.1 * 0.01 * 0.01, rel=1e-6)
        assert np.asarray(grid.bounds) == pytest.approx([0, 0.1, 0, 0.01, 0, 0.01], abs=1e-9)
        edges = grid.extract_surface(algorithm="dataset_surface").extract_all_edges()
        medians.append(float(np.median(edges.compute_cell_sizes(length=True)["Length"])))
        counts.append(grid.n_cells)
    assert medians[1] < 0.75 * medians[0]
    assert counts[1] > counts[0]


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_smooth_inlet_branch_has_conservation_and_mesh_adequacy(tmp_path):
    import pyvista as pv

    engine, workspace, revision = start(tmp_path)
    fused, args = branched_flow(engine, workspace, revision)
    args["regions"][0].update(
        velocity_m_s=[2.25, 0, 0],
        velocity_profile={
            "center_mm": [0, 5, 5],
            "axis_u": [0, 1, 0],
            "axis_v": [0, 0, 1],
            "half_widths_mm": [5, 5],
        },
    )
    args.update(
        size_mm=0.75,
        spatial_order=2,
        slope_limiter="VENKATAKRISHNAN_WANG",
        initial_velocity_m_s=[1, 0, 0],
        cfl_number=500,
        maximum_iterations=2500,
        residual_target_log10=-12,
        maximum_elements=600000,
        solver_timeout_seconds=480,
        verification={
            "mesh_sizes_mm": [0.75, 0.65, 0.55],
            "quantities": [
                {"name": "pressure_peak", "field": "Pressure", "unit": "Pa"},
                {
                    "name": "velocity_peak",
                    "field": "Velocity",
                    "component": "magnitude",
                    "unit": "m/s",
                },
            ],
        },
    )
    result = engine.analyze(
        request(
            workspace,
            fused["result_revision"],
            "analysis.fluid_internal",
            args,
            key="conservative-branch",
        )
    )
    assert result["status"] == "succeeded", result
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    levels = evidence["refinement"]["levels"]
    assert len(levels) == 3
    assert evidence["conservation"]["status"] == "pass"
    assert evidence["mesh_adequacy"] == evidence["solution_adequacy"] == "pass", evidence
    angle = math.radians(20)
    branch_normal = np.array([-math.sin(angle), math.cos(angle), 0])
    branch_point = np.array([50 - math.sin(angle) * 20, 10 + math.cos(angle) * 20, 5]) / 1000
    with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as package:
        for index, level in enumerate(levels):
            assert level["convergence"] == "converged"
            conservation = level["conservation"]
            assert conservation["status"] == "pass"
            assert conservation["relative_tolerance"] == 0.01
            assert conservation["relative_imbalance"] < 0.01
            prefix = f"refinement/level_{index:03}/"
            config = package.read(prefix + "analysis.cfg").decode()
            assert "SLOPE_LIMITER_FLOW= VENKATAKRISHNAN_WANG" in config
            assert "SPECIFIED_INLET_PROFILE= YES" in config
            assert "CONV_RESIDUAL_MINVAL= -12" in config
            assert package.read(prefix + "inlet.dat").startswith(b"NMARK= 1")
            # Integral of 2.25*(1-u^2)*(1-v^2) over the 10mm square = 1e-4 m^3/s.
            assert conservation["port_mass_flow_kg_s"]["inlet"] == pytest.approx(1e-4, rel=0.01)
            assert "MUSCL_FLOW= YES" in config
            assert "OUTPUT_WRT_FREQ= 50" in config
            path = tmp_path / f"branch-level-{index}.vtu"
            path.write_bytes(package.read(prefix + "results.vtu"))
            grid = pv.read(path)
            surface = grid.extract_surface(algorithm="dataset_surface")
            centers = surface.cell_centers().points
            for name, normal, point in [
                ("inlet", np.array([-1, 0, 0]), np.zeros(3)),
                ("outlet_main", np.array([1, 0, 0]), np.array([0.1, 0, 0])),
                ("outlet_branch", branch_normal, branch_point),
            ]:
                selected = np.isclose(centers @ normal, point @ normal, atol=1e-8, rtol=0)
                assert selected.any()
                integrated = surface.extract_cells(selected).integrate_data()
                outward = float(integrated.point_data["Velocity"][0] @ normal)
                assert conservation["port_mass_flow_kg_s"][name] == pytest.approx(
                    -outward, rel=2e-5
                )
    assert engine.workspace(workspace)["main_revision"] == fused["result_revision"]


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("half_width", [5, 4, 6])
def test_native_inlet_profile_values_and_incompatible_wall_recovery(tmp_path, half_width):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    args = internal_fluid(made["outputs"]["duct"]["object_id"], size=5)
    args["regions"][0]["velocity_profile"] = {
        "center_mm": [0, 5, 5],
        "axis_u": [0, 1, 0],
        "axis_v": [0, 0, 1],
        "half_widths_mm": [half_width, 5],
    }
    args["inlet_velocity_m_s"] = [2.25, 0, 0]
    result = engine.analyze(
        request(
            workspace,
            made["result_revision"],
            "analysis.fluid_internal",
            args,
        )
    )
    output = result["outputs"]["result"]
    if half_width != 5:
        assert result["status"] == "failed", result
        assert result["error"]["stage"] == "meshing"
        assert "result_artifact_id" not in output
        assert "diagnostic_artifact_id" in output
    else:
        assert result["status"] == "succeeded", result
        assert output["measurements"]["mesh_adequacy"] == "not_evaluated"
        with zipfile.ZipFile(engine.artifact(workspace, output["package_artifact_id"])) as package:
            lines = package.read("inlet.dat").decode().splitlines()
            assert lines[:2] == ["NMARK= 1", "MARKER_TAG= inlet"]
            values = np.array([[float(value) for value in line.split()] for line in lines[4:]])
            assert len(values) == int(lines[2].split("=")[1])
            assert values.shape[1] == 8
            x, y, z = values[:, 0], values[:, 1], values[:, 2]
            assert np.all(x == 0)
            expected = 2.25 * (1 - ((y - 0.005) / 0.005) ** 2) * (1 - ((z - 0.005) / 0.005) ** 2)
            assert values[:, 4] == pytest.approx(expected, abs=1e-12)
            assert values[:, 5:] == pytest.approx(np.tile([1, 0, 0], (len(values), 1)))
    assert engine.workspace(workspace)["main_revision"] == made["result_revision"]


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_live_su2_preview_appears_before_solver_completion(tmp_path):
    import time
    from concurrent.futures import ThreadPoolExecutor

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    revision = made["result_revision"]
    args = internal_fluid(identity, size=5)
    args["transient"] = {"time_step_s": 0.001, "time_steps": 100, "inner_iterations": 20}
    args["solver_timeout_seconds"] = 60
    req = request(workspace, revision, "analysis.fluid_internal", args, key="live-flow")
    preview = None
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(engine.analyze, req)
        while not future.done():
            for study in engine.simulation_results(workspace, revision)["studies"]:
                if study["measurements"].get("preview_available"):
                    try:
                        preview = engine.simulation_frame(
                            workspace, revision, study["execution_id"], study["operation_id"]
                        )
                    except EngineError:
                        continue  # Publication may win the race with this read.
                    break
            if preview:
                break
            time.sleep(0.1)
        result = future.result(timeout=90)
    assert result["status"] == "succeeded", result
    assert preview is not None, "No complete native field was available while SU2 was running"
    assert preview["provisional"] is True
    assert {"Pressure", "Velocity"} <= preview["fields"].keys()
    assert engine._live_simulations(workspace, revision) == []
    assert all(
        not row["measurements"].get("provisional")
        for row in engine.simulation_results(workspace, revision)["studies"]
    )
