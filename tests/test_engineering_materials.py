"""Native CalculiX material/load qualification against independent physical expectations."""

import zipfile

import pytest
from test_analysis import qualified_analysis, request, structural  # noqa: F401
from test_cad_import import native_python  # noqa: F401
from test_inspection import box
from test_mesh_fields import execute, start


def material(e=100e9, transverse=10e9, rotated=False, density=None):
    return {
        "kind": "orthotropic",
        "youngs_moduli_pa": [e, transverse, transverse],
        "poisson_ratios": [0, 0, 0],
        "shear_moduli_pa": [5e9, 5e9, 5e9],
        "orientation": {
            "axis_1": [0, 1, 0] if rotated else [1, 0, 0],
            "axis_2": [-1, 0, 0] if rotated else [0, 1, 0],
        },
        "density_kg_m3": density,
    }


def setup(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    args = structural(made["outputs"]["bar"]["object_id"], 5)
    return engine, workspace, made["result_revision"], args


def explicit(args, data):
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    args["material"] = data
    return args


def analyze(engine, workspace, revision, args):
    result = engine.analyze(request(workspace, revision, "analysis.structural", args))
    assert result["status"] == "succeeded", result
    assert engine.workspace(workspace)["main_revision"] == revision
    out = result["outputs"]["result"]
    return out["measurements"], engine.artifact(workspace, out["package_artifact_id"])


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("rotated", [False, True])
def test_orthotropic_orientation_axial_stiffness(tmp_path, rotated):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, material(rotated=rotated))
    evidence, _ = analyze(engine, workspace, revision, args)
    expected = 10e6 if rotated else 100e6
    assert evidence["fields"]["STRESS"]["maximum"][0] == pytest.approx(expected, rel=1e-4)
    assert evidence["region_nodal_load_sums"]["right"]["FORC"][0] == pytest.approx(
        expected * 1e-4, rel=1e-4
    )
    assert evidence["conservation"]["status"] == "pass"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_bonded_cross_ply_laminate_axial_reaction(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    args["laminate"] = {
        "bottom_z_mm": 0,
        "plies": [
            {"thickness_mm": 5, "material": material()},
            {"thickness_mm": 5, "material": material(rotated=True)},
        ],
    }
    for region in args["regions"]:
        region["expected_faces"] = 2
    # Both perfectly bonded plies share epsilon_x=.001; EA=sum(E_i*A_i).
    evidence, package = analyze(engine, workspace, revision, args)
    assert evidence["region_nodal_load_sums"]["right"]["FORC"][0] == pytest.approx(5500, rel=1e-4)
    assert evidence["conservation"]["status"] == "pass"
    with zipfile.ZipFile(package) as z:
        deck = z.read("analysis.inp").decode()
        assert "ELSET=PLY0,MATERIAL=MAT0" in deck
        assert "ELSET=PLY1,MATERIAL=MAT1" in deck


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_native_pressure_integrates_face_area_and_direction(tmp_path, axis):
    engine, workspace, revision, args = setup(tmp_path)
    args["regions"] = [
        {"name": "left", "axis": axis, "coordinate_mm": 0},
        {"name": "right", "axis": axis, "coordinate_mm": 100 if axis == "x" else 10},
    ]
    args["displacements"] = [{"region": "left", "values_mm": [0, 0, 0]}]
    args["pressures"] = [{"region": "right", "pressure_pa": 1e6}]
    evidence, _ = analyze(engine, workspace, revision, args)
    component = "xyz".index(axis)
    length = 0.1 if axis == "x" else 0.01
    area = 1e-4 if axis == "x" else 1e-3
    assert evidence["fields"]["DISP"]["minimum"][component] == pytest.approx(
        -1e6 * length / 200e9, rel=1e-4
    )
    assert evidence["region_nodal_load_sums"]["left"]["FORC"][component] == pytest.approx(
        1e6 * area, rel=1e-4
    )
    assert evidence["conservation"]["status"] == "pass"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_native_isotropic_plastic_yield(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    data = material(e=200e9, transverse=200e9)
    data.update(
        kind="isotropic",
        shear_moduli_pa=[100e9] * 3,
        plastic_curve=[
            {"yield_stress_pa": 200e6, "plastic_strain": 0},
            {"yield_stress_pa": 400e6, "plastic_strain": 0.01},
        ],
    )
    explicit(args, data)
    args["displacements"][1]["values_mm"][0] = 0.5
    args["nonlinear"] = {}
    evidence, package = analyze(engine, workspace, revision, args)
    # eps=sigma/E+(sigma-sigma_y)/H, H=20 GPa.
    expected = (0.005 + 200e6 / 20e9) / (1 / 200e9 + 1 / 20e9)
    import pyvista as pv

    with zipfile.ZipFile(package) as z:
        path = tmp_path / "plastic.vtu"
        path.write_bytes(z.read("results.vtu"))
    mesh = pv.read(path)
    # Compare away from the fully clamped end, which restrains plastic lateral contraction.
    middle = (mesh.points[:, 0] > 0.04) & (mesh.points[:, 0] < 0.06)
    assert middle.any()
    assert mesh.point_data["STRESS"][middle, 0].mean() == pytest.approx(expected, rel=0.02)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("strain", [0.001, 0.2])
def test_native_large_deformation_st_venant_kirchhoff_extension(tmp_path, strain):
    engine, workspace, revision, args = setup(tmp_path)
    args["nonlinear"] = {"large_deformation": True}
    args["displacements"][1]["values_mm"][0] = 100 * strain
    evidence, package = analyze(engine, workspace, revision, args)
    assert evidence["fields"]["STRESS"]["maximum"][0] == pytest.approx(
        200e9 * 0.5 * ((1 + strain) ** 2 - 1) * (1 + strain), rel=1e-4
    )
    assert evidence["conservation"]["status"] == "not_evaluated"
    with zipfile.ZipFile(package) as z:
        assert "*STEP,NLGEOM" in z.read("analysis.inp").decode()


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("blocked", [False, True])
def test_native_temperature_gradient_expansion_and_blocked_stress(tmp_path, blocked):
    engine, workspace, revision, args = setup(tmp_path)
    args["displacements"] = args["displacements"][:1] if not blocked else args["displacements"]
    if blocked:
        args["displacements"][1]["values_mm"] = [0, 0, 0]
    args["thermal"] = {
        "conductivity_w_mk": 20,
        "expansion_per_k": 1e-5,
        "reference_temperature_k": 300,
        "temperatures": [{"region": "left", "value_k": 300}, {"region": "right", "value_k": 400}],
    }
    evidence, package = analyze(engine, workspace, revision, args)
    assert evidence["fields"]["NDTEMP"]["maximum"][0] == pytest.approx(400)
    if blocked:
        import pyvista as pv

        with zipfile.ZipFile(package) as z:
            path = tmp_path / "thermal.vtu"
            path.write_bytes(z.read("results.vtu"))
        mesh = pv.read(path)
        middle = (mesh.points[:, 0] > 0.04) & (mesh.points[:, 0] < 0.06)
        # Saint-Venant region excludes local restraint of transverse thermal expansion.
        assert mesh.point_data["STRESS"][middle, 0].mean() == pytest.approx(-100e6, rel=0.001)
    else:
        assert evidence["fields"]["DISP"]["maximum"][0] == pytest.approx(50e-6, rel=0.01)
    assert evidence["conservation"]["heat_balance"]["status"] == "pass"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_native_implicit_dynamics_initial_velocity_wave(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    data = material(e=1e6, transverse=1e6, density=1000)
    data.update(kind="isotropic", shear_moduli_pa=[0.5e6] * 3)
    explicit(args, data)
    args["displacements"] = args["displacements"][:1]
    args["dynamics"] = {"time_step_s": 0.0001, "time_steps": 20, "initial_velocity_m_s": [1, 0, 0]}
    evidence, package = analyze(engine, workspace, revision, args)
    studies = engine.simulation_results(workspace, revision)["studies"]
    assert len(studies[0]["frames"]) == 20
    first = engine.simulation_frame(
        workspace, revision, studies[0]["execution_id"], studies[0]["operation_id"], 0
    )
    last = engine.simulation_frame(
        workspace, revision, studies[0]["execution_id"], studies[0]["operation_id"], 19
    )
    assert first["time"] == pytest.approx(0.0001)
    assert last["time"] == pytest.approx(0.002)
    assert max(first["fields"]["DISP"]["values"]) < max(last["fields"]["DISP"]["values"])
    # c=sqrt(E/rho)=31.62 m/s; clamp wave has not reached free end at t=.002s.
    assert evidence["fields"]["DISP"]["maximum"][0] == pytest.approx(0.002, rel=0.04)
    assert evidence["solution_adequacy"] == "not_evaluated"
    with zipfile.ZipFile(package) as z:
        sta = z.read("analysis.sta").decode().splitlines()
        assert (
            len([line for line in sta if len(line.split()) >= 7 and line.split()[0].isdigit()])
            == 20
        )


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("close", [True, False])
def test_native_two_body_contact_closes_gap_and_separates(tmp_path, close):
    engine, workspace, revision, args = setup(tmp_path)
    other = box(engine, workspace, revision, "other", [100, 10, 10])
    identity = other["outputs"]["other"]["object_id"]
    moved = execute(
        engine,
        workspace,
        other["result_revision"],
        "move",
        {
            "id": "move",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": identity,
                "translation": {"value": [100.1, 0, 0], "unit": "mm"},
            },
        },
    )
    revision = moved["result_revision"]
    args["contact_object_ids"] = [identity]
    args["regions"] = [
        {"name": "left", "axis": "x", "coordinate_mm": 0},
        {"name": "master", "axis": "x", "coordinate_mm": 100},
        {"name": "slave", "axis": "x", "coordinate_mm": 100.1, "body_index": 1},
        {"name": "right", "axis": "x", "coordinate_mm": 200.1, "body_index": 1},
    ]
    args["displacements"][1]["values_mm"] = [-0.2 if close else 0.2, 0, 0]
    args["contacts"] = [
        {"slave_region": "slave", "master_region": "master", "stiffness_pa_m": 1e16}
    ]
    args["nonlinear"] = {}
    evidence, _ = analyze(engine, workspace, revision, args)
    if close:
        assert evidence["region_nodal_load_sums"]["left"]["FORC"][0] == pytest.approx(
            10000, rel=0.05
        )
        assert evidence["fields"]["STRESS"]["minimum"][0] == pytest.approx(-100e6, rel=0.05)
    else:
        assert abs(evidence["region_nodal_load_sums"]["left"]["FORC"][0]) < 1e-3
        assert abs(evidence["fields"]["STRESS"]["minimum"][0]) < 1e3
    assert evidence["solution_adequacy"] == "not_evaluated"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_orthotropic_pressure_mesh_study_passes_adequacy(tmp_path):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, material())
    args["displacements"] = args["displacements"][:1]
    args["pressures"] = [{"region": "right", "pressure_pa": 1e6}]
    args["verification"] = {
        "mesh_sizes_mm": [5, 3.5, 2.5],
        "quantities": [
            {"name": "tip", "field": "DISP", "component": 0, "reduction": "minimum", "unit": "m"}
        ],
    }
    evidence, _ = analyze(engine, workspace, revision, args)
    assert evidence["quantities"]["tip"]["value"] == pytest.approx(-1e-6, rel=1e-4)
    assert evidence["mesh_adequacy"] == evidence["solution_adequacy"] == "pass"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
@pytest.mark.parametrize("failure", ["thickness", "increments"])
def test_material_meshing_and_nonlinear_failure_preserve_revision(tmp_path, failure):
    engine, workspace, revision, args = setup(tmp_path)
    if failure == "thickness":
        args.pop("youngs_modulus_pa")
        args.pop("poisson_ratio")
        args["laminate"] = {
            "bottom_z_mm": 0,
            "plies": [{"thickness_mm": 9, "material": material()}],
        }
    else:
        args["nonlinear"] = {"large_deformation": True, "maximum_increments": 1}
    result = engine.analyze(request(workspace, revision, "analysis.structural", args))
    assert result["status"] == "failed", result
    assert result["error"]["stage"] == ("meshing" if failure == "thickness" else "solving")
    assert "result_artifact_id" not in result["outputs"]["result"]
    assert "diagnostic_artifact_id" in result["outputs"]["result"]
    assert engine.workspace(workspace)["main_revision"] == revision
    corrected = structural(args["object_id"])
    retried = engine.analyze(
        request(workspace, revision, "analysis.structural", corrected, key="corrected")
    )
    assert retried["status"] == "succeeded"


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_thin_eight_ply_laminate_preserves_stacking_and_stiffness(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "coupon", [20, 5, 1])
    args = structural(made["outputs"]["coupon"]["object_id"], 0.75)
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    args["regions"][1]["coordinate_mm"] = 20
    for region in args["regions"]:
        region["expected_faces"] = 8
    args["displacements"][1]["values_mm"][0] = 0.02
    args["laminate"] = {
        "bottom_z_mm": 0,
        "plies": [
            {"thickness_mm": 0.125, "material": material(rotated=bool(i % 2))} for i in range(8)
        ],
    }
    evidence, _ = analyze(engine, workspace, made["result_revision"], args)
    # Synthetic orthotropic constants keep the axial reference exact at realistic ply thickness.
    assert evidence["region_nodal_load_sums"]["right"]["FORC"][0] == pytest.approx(275, rel=1e-4)
    assert evidence["conservation"]["status"] == "pass"
    assert len(evidence["laminate"]["plies"]) == 8
