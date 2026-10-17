"""Real-library analysis qualification against independent engineering expectations."""

import hashlib
import json
import math
import os
import subprocess
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_cad_import import native_python  # noqa: F401
from test_inspection import box
from test_mesh_fields import execute, start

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
                "import gmsh, meshio, numpy; from pathlib import Path; assert (gmsh.__version__,meshio.__version__,numpy.__version__)==('4.15.2','5.3.5','2.2.6'); assert Path('/opt/su2/version.txt').read_text().splitlines()==['SU2 8.5.0','Source commit: 12eb826f049ef7f67df974dfcb44cf36ee07c0f8']; print('qualified-analysis-runtime')",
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
def test_branched_internal_flow_supports_multiple_ports(tmp_path):
    engine, workspace, revision = start(tmp_path)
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
    result = engine.analyze(
        request(workspace, fused["result_revision"], "analysis.fluid_internal", args, key="branch")
    )

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    output = result["outputs"]["result"]
    evidence = output["measurements"]
    assert evidence["solver_completion"] == "completed"
    assert evidence["convergence"] == "not_converged"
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
    configuration = engine.artifact(workspace, output["input_artifact_id"]).read_text()
    assert "outlet_main" in configuration and "outlet_branch" in configuration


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
