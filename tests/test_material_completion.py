"""Native qualification of general materials, friction, damping and transient thermal coupling."""

import math
import zipfile

import numpy as np
import pytest
from test_analysis import qualified_analysis, request, structural  # noqa: F401
from test_cad_import import native_python  # noqa: F401
from test_engineering_materials import analyze, explicit, material, setup
from test_inspection import box
from test_mesh_fields import execute, start


def isotropic(e=1e6, density=1000):
    data = material(e=e, transverse=e, density=density)
    data.update(kind="isotropic", shear_moduli_pa=[e / 2] * 3)
    return data


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_general_anisotropic_stiffness(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    data = {
        "kind": "anisotropic",
        "stiffness_pa": np.diag([100e9, 10e9, 10e9, 5e9, 7e9, 9e9]).tolist(),
    }
    explicit(args, data)
    evidence, _ = analyze(engine, workspace, revision, args)
    assert evidence["fields"]["STRESS"]["maximum"][0] == pytest.approx(100e6, rel=1e-4)
    assert evidence["conservation"]["status"] == "pass"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("kind", ["neo_hooke", "mooney_rivlin"])
def test_hyperelastic_constrained_finite_extension(tmp_path, kind):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(
        args,
        {
            "kind": kind,
            "c10_pa": 1e6,
            "c01_pa": 0 if kind == "neo_hooke" else 0.5e6,
            "d1_inverse_pa": 1e-7,
        },
    )
    args["nonlinear"] = {"large_deformation": True}
    args["displacements"][1]["values_mm"] = [20, 0, 0]
    for axis in ("y", "z"):
        for coordinate in (0, 10):
            name = f"{axis}{coordinate}"
            args["regions"].append({"name": name, "axis": axis, "coordinate_mm": coordinate})
            values = [None, None, None]
            values["xyz".index(axis)] = 0
            args["displacements"].append({"region": name, "values_mm": values})
    evidence, _ = analyze(engine, workspace, revision, args)
    lam = 1.2
    expected = 4 / 3 * 1e6 * lam ** (-5 / 3) * (lam * lam - 1) + 2 / 1e-7 * (lam - 1)
    if kind == "mooney_rivlin":
        expected += 4 / 3 * 0.5e6 * lam ** (-7 / 3) * (lam * lam - 1)
    assert evidence["fields"]["STRESS"]["maximum"][0] == pytest.approx(expected, rel=2e-4)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_rayleigh_damping_before_wave_arrival(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic())
    args["size_mm"] = 5
    args["output_every_n_increments"] = 4
    args["displacements"] = args["displacements"][:1]
    args["dynamics"] = {
        "time_step_s": 0.000025,
        "time_steps": 80,
        "initial_velocity_m_s": [1, 0, 0],
        "rayleigh_alpha_per_s": 1000,
        "hht_alpha": 0,
    }
    evidence, _ = analyze(engine, workspace, revision, args)
    assert evidence["fields"]["DISP"]["maximum"][0] == pytest.approx(
        (1 - math.exp(-2)) / 1000, rel=0.02
    )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_transient_pressure_amplitude_wave(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic())
    args["displacements"] = args["displacements"][:1]
    args["dynamics"] = {"time_step_s": 0.00005, "time_steps": 40, "hht_alpha": 0}
    args["pressures"] = [{"region": "right", "pressure_pa": -1e4}]
    args["load_amplitude"] = {"points": [[0, 1], [0.002, 1]]}
    evidence, package = analyze(engine, workspace, revision, args)
    import pyvista as pv

    with zipfile.ZipFile(package) as z:
        path = tmp_path / "wave.vtu"
        path.write_bytes(z.read("results.vtu"))
    mesh = pv.read(path)
    end = np.isclose(mesh.points[:, 0], 0.1)
    expected = 1e4 / (1000 * math.sqrt(1e6 / 1000)) * 0.002
    assert mesh["DISP"][end, 0].mean() == pytest.approx(expected, rel=0.04)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_transient_heat_capacity_and_expansion(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic(e=200e9))
    args["displacements"] = args["displacements"][:1]
    args["thermal"] = {
        "conductivity_w_mk": 20,
        "expansion_per_k": 1e-5,
        "reference_temperature_k": 300,
        "temperatures": [{"region": "left", "value_k": 300}, {"region": "right", "value_k": 400}],
        "transient": {"time_step_s": 1.0, "time_steps": 20, "specific_heat_j_kgk": 1000},
    }
    evidence, package = analyze(engine, workspace, revision, args)
    assert len(evidence["increments"]) == 20
    import pyvista as pv

    with zipfile.ZipFile(package) as z:
        path = tmp_path / "thermal.vtu"
        path.write_bytes(z.read("results.vtu"))
    mesh = pv.read(path)
    integrated = mesh.integrate_data()
    mean_t = float(integrated["NDTEMP"][0]) / float(integrated["Volume"][0])
    assert 300 < mean_t < 350
    end = np.isclose(mesh.points[:, 0], 0.1)
    assert mesh["DISP"][end, 0].mean() == pytest.approx(0.1 * 1e-5 * (mean_t - 300), rel=0.03)
    assert evidence["solution_adequacy"] == "not_evaluated"


def contact_setup(tmp_path, friction=0):
    engine, workspace, revision = start(tmp_path)
    primary = box(engine, workspace, revision, "primary", [10, 10, 10])
    args = structural(primary["outputs"]["primary"]["object_id"], 2.5)
    made = box(engine, workspace, primary["result_revision"], "other", [10, 10, 10])
    identity = made["outputs"]["other"]["object_id"]
    moved = execute(
        engine,
        workspace,
        made["result_revision"],
        "move",
        {
            "id": "move",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": identity,
                "translation": {"value": [10.01, 0, 0], "unit": "mm"},
            },
        },
    )
    args.update(
        contact_object_ids=[identity],
        contact_materials=[isotropic(e=100e9)],
        nonlinear={"initial_increment": 0.05, "maximum_increment": 0.05},
    )
    args["regions"] = [
        {"name": "left", "axis": "x", "coordinate_mm": 0},
        {"name": "master", "axis": "x", "coordinate_mm": 10},
        {"name": "slave", "axis": "x", "coordinate_mm": 10.01, "body_index": 1},
        {"name": "right", "axis": "x", "coordinate_mm": 20.01, "body_index": 1},
    ]
    args["displacements"][1]["values_mm"] = [-0.02, 0.1 if friction else 0, 0]
    if friction:
        args["displacements"] = [
            args["displacements"][0],
            {
                "region": "right",
                "values_mm": [-0.02, None, 0],
                "amplitude": {"points": [[0, 0], [0.4, 1], [1, 1]]},
            },
            {
                "region": "right",
                "values_mm": [None, 0.1, None],
                "amplitude": {"points": [[0, 0], [0.4, 0], [1, 1]]},
            },
        ]
    args["contacts"] = [
        {
            "slave_region": "slave",
            "master_region": "master",
            "stiffness_pa_m": 1e15,
            "friction_coefficient": friction,
            "tangential_stiffness_pa_m": 1e13 if friction else None,
        }
    ]
    return engine, workspace, moved["result_revision"], args


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("friction", [0, 0.2])
def test_dissimilar_material_contact_and_coulomb_sliding(tmp_path, friction):
    engine, workspace, revision, args = contact_setup(tmp_path, friction)
    evidence, _ = analyze(engine, workspace, revision, args)
    force = evidence["region_nodal_load_sums"]["left"]["FORC"]
    assert force[0] == pytest.approx(1e-5 / (0.01 / 200e9 + 0.01 / 100e9) * 1e-4, rel=0.06)
    if friction:
        assert abs(force[1] / force[0]) == pytest.approx(friction, rel=0.08)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_laminate_primary_body_contacts_dissimilar_source(tmp_path):
    engine, workspace, revision, args = contact_setup(tmp_path)
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    args["laminate"] = {
        "bottom_z_mm": 0,
        "plies": [{"thickness_mm": 2.5, "material": material()} for _ in range(4)],
    }
    args["regions"][0]["expected_faces"] = 4
    args["regions"][1]["expected_faces"] = 4
    evidence, _ = analyze(engine, workspace, revision, args)
    assert evidence["region_nodal_load_sums"]["left"]["FORC"][0] == pytest.approx(5000, rel=0.02)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_explicit_dynamic_wave(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic())
    args["displacements"] = args["displacements"][:1]
    args["output_every_n_increments"] = 10
    args["nonlinear"] = {"large_deformation": True}
    args["dynamics"] = {
        "integration": "explicit",
        "time_step_s": 0.00001,
        "time_steps": 200,
        "initial_velocity_m_s": [1, 0, 0],
    }
    evidence, _ = analyze(engine, workspace, revision, args)
    assert evidence["fields"]["DISP"]["maximum"][0] == pytest.approx(0.002, rel=0.04)
    assert evidence["time_steps_completed"] == 200


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_contact_thermal_conductance(tmp_path):
    engine, workspace, revision, args = contact_setup(tmp_path)
    args["contacts"][0]["conductance_w_m2k"] = 1e4
    args["thermal"] = {
        "conductivity_w_mk": 20,
        "expansion_per_k": 0,
        "reference_temperature_k": 300,
        "temperatures": [{"region": "left", "value_k": 300}, {"region": "right", "value_k": 400}],
    }
    evidence, _ = analyze(engine, workspace, revision, args)
    # Two 10mm conductors plus one interface resistance; contact remains compressed.
    expected = 100 / (2 * 0.01 / (20 * 1e-4) + 1 / (1e4 * 1e-4))
    assert abs(evidence["region_nodal_load_sums"]["left"]["RFL"][0]) == pytest.approx(
        expected, rel=0.03
    )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_transient_history_and_time_step_study(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic())
    args["displacements"] = args["displacements"][:1]
    args["dynamics"] = {
        "time_step_s": 0.0001,
        "time_steps": 10,
        "initial_velocity_m_s": [1, 0, 0],
        "hht_alpha": 0,
    }
    args["retain_increment_fields"] = True
    args["verification"] = {
        "time_step_refinement_factors": [1, 2, 4],
        "quantities": [
            {
                "name": "tip_peak",
                "field": "DISP",
                "component": 0,
                "unit": "m",
                "time_reduction": "maximum",
                "relative_tolerance": 0.02,
            }
        ],
    }
    evidence, package = analyze(engine, workspace, revision, args)
    temporal = evidence["temporal_refinement"]
    assert temporal["same_physical_duration"] and temporal["same_mesh"]
    assert all(c["quantities"]["tip_peak"]["status"] == "pass" for c in temporal["comparisons"])
    assert evidence["quantities"]["tip_peak"]["value"] == pytest.approx(0.001, rel=0.04)
    assert evidence["solution_adequacy"] == "not_evaluated"
    with zipfile.ZipFile(package) as z:
        assert any(name.endswith(".vtu") and "/increments/" in name for name in z.namelist())


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_temperature_amplitude_reaches_declared_kelvin_history(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic(e=200e9))
    args["displacements"] = args["displacements"][:1]
    args["retain_increment_fields"] = True
    args["thermal"] = {
        "conductivity_w_mk": 20,
        "expansion_per_k": 1e-5,
        "reference_temperature_k": 300,
        "temperatures": [
            {"region": "left", "value_k": 300},
            {"region": "right", "value_k": 400, "amplitude": {"points": [[0, 0.75], [2, 1]]}},
        ],
        "transient": {"time_step_s": 1, "time_steps": 2, "specific_heat_j_kgk": 1000},
    }
    evidence, package = analyze(engine, workspace, revision, args)
    import pyvista as pv

    with zipfile.ZipFile(package) as z:
        for frame, temperature in zip(evidence["increment_field_history"], [350, 400], strict=True):
            path = tmp_path / "temperature-frame.vtu"
            path.write_bytes(z.read(frame["artifact"]))
            mesh = pv.read(path)
            end = np.isclose(mesh.points[:, 0], 0.1)
            assert mesh["NDTEMP"][end].mean() == pytest.approx(temperature, abs=0.01)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_explicit_mass_scaling_rejects_and_corrected_retry_preserves_revision(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, isotropic())
    args["displacements"] = args["displacements"][:1]
    args["nonlinear"] = {"large_deformation": True}
    args["dynamics"] = {
        "integration": "explicit",
        "time_step_s": 0.001,
        "time_steps": 2,
        "initial_velocity_m_s": [1, 0, 0],
    }
    result = engine.analyze(request(workspace, revision, "analysis.structural", args))
    assert result["status"] == "failed", result
    assert "mass" in str(result).lower() or "scaled" in str(result).lower()
    assert engine.workspace(workspace)["main_revision"] == revision
    args["dynamics"].update(time_step_s=0.00001, time_steps=200)
    args["output_every_n_increments"] = 10
    evidence, _ = analyze(engine, workspace, revision, args)
    assert evidence["time_steps_completed"] == 200


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_anisotropic_normal_coupling_coefficients(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    stiffness = np.diag([100e9, 10e9, 10e9, 5e9, 7e9, 9e9])
    stiffness[0, 1] = stiffness[1, 0] = 2e9
    stiffness[0, 2] = stiffness[2, 0] = 1e9
    stiffness[1, 2] = stiffness[2, 1] = 0.5e9
    explicit(args, {"kind": "anisotropic", "stiffness_pa": stiffness.tolist()})
    args["displacements"][1]["values_mm"] = [0.1, 0, 0]
    for axis in ("y", "z"):
        for coordinate in (0, 10):
            name = f"{axis}{coordinate}"
            args["regions"].append({"name": name, "axis": axis, "coordinate_mm": coordinate})
            args["displacements"].append({"region": name, "values_mm": [None, 0, 0]})
    evidence, _ = analyze(engine, workspace, revision, args)
    # Constrained epsilon_x=.001, epsilon_y=epsilon_z=0: sigma=C*epsilon.
    for component, expected in enumerate([100e6, 2e6, 1e6]):
        assert evidence["fields"]["STRESS"]["maximum"][component] == pytest.approx(
            expected, rel=1e-4
        )
