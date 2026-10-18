"""Real upstream Hashin UMAT qualification; no damage laws implemented in project code."""

import os
import subprocess
import zipfile

import pytest
from test_analysis import qualified_analysis  # noqa: F401
from test_cad_import import native_python  # noqa: F401
from test_engineering_materials import analyze, explicit, material, setup


@pytest.fixture(scope="module")
def qualified_composite():
    image = os.environ.get(
        "UGDE_COMPOSITE_IMAGE", "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0-hashin1"
    )
    probe = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--platform",
            "linux/amd64",
            "--pull",
            "never",
            "--entrypoint",
            "/usr/local/bin/ccx",
            image,
            "-v",
        ],
        capture_output=True,
        timeout=30,
        check=False,
    )
    if probe.returncode not in {0, 201} or b"Version 2.21" not in probe.stdout:
        if os.environ.get("UGDE_REQUIRE_ANALYSIS") == "1":
            pytest.fail("Required pinned Hashin material image is missing")
        pytest.skip("Build the pinned Hashin material image")


def hashin():
    return {
        "kind": "hashin_3d",
        "elastic": material(),
        "strengths_pa": [100e6, 100e6, 50e6, 50e6, 20e6, 20e6, 50e6, 50e6, 50e6],
        "fracture_energies_j_m2": [10000] * 6,
        "maximum_damage": 0.99,
        "viscosity_s": 0.05,
    }


@pytest.mark.usefixtures("native_python", "qualified_analysis", "qualified_composite")
@pytest.mark.parametrize(
    "mode",
    [
        "elastic",
        "fiber",
        "fiber_compression",
        "matrix",
        "matrix_compression",
        "interlaminar",
        "interlaminar_compression",
        "unload",
    ],
)
def test_published_hashin_onset_evolution_and_irreversibility(tmp_path, mode):
    engine, workspace, revision, args = setup(tmp_path)
    explicit(args, hashin())
    args["nonlinear"] = {"initial_increment": 0.025, "maximum_increment": 0.025}
    args["output_every_n_increments"] = 4
    if mode.startswith("interlaminar"):
        args["regions"][0].update(axis="z", coordinate_mm=0)
        args["regions"][1].update(axis="z", coordinate_mm=10)
        args["displacements"][1]["values_mm"] = [
            None,
            None,
            -0.05 if "compression" in mode else 0.05,
        ]
    elif mode.startswith("matrix"):
        args["regions"][0].update(axis="y", coordinate_mm=0)
        args["regions"][1].update(axis="y", coordinate_mm=10)
        args["displacements"][1]["values_mm"] = [None, -0.1 if "compression" in mode else 0.1, None]
    else:
        args["displacements"][1]["values_mm"][0] = 0.05 if mode == "elastic" else 0.3
    if mode == "fiber_compression":
        args["displacements"][1]["values_mm"][0] = -0.3
    if mode == "unload":
        args["nonlinear"]["duration_s"] = 2
        args["displacement_amplitude"] = {"points": [[0, 0], [1, 1], [2, 0]]}
    evidence, package = analyze(engine, workspace, revision, args)
    assert (
        evidence["composite_material_library"]["commit"]
        == "a374298d4cc44f2c49b9e2c21a09c05f8721e488"
    )
    fiber = evidence["fields"]["DAMAGE_FIBER_TENSION"]["maximum"][0]
    if mode == "elastic":
        assert fiber == pytest.approx(0, abs=1e-10)
        assert evidence["fields"]["STRESS"]["maximum"][0] == pytest.approx(50e6, rel=0.001)
    elif mode not in {"fiber", "unload"}:
        family = (
            "INTERLAMINAR"
            if mode.startswith("interlaminar")
            else "MATRIX"
            if mode.startswith("matrix")
            else "FIBER"
        )
        sense = "COMPRESSION" if "compression" in mode else "TENSION"
        damage = evidence["fields"][f"DAMAGE_{family}_{sense}"]["maximum"][0]
        assert 0 < damage <= 0.99
    else:
        assert 0 < fiber <= 0.99
        if mode == "fiber":
            assert evidence["fields"]["STRESS"]["maximum"][0] < 300e6
        if mode == "unload":
            assert abs(evidence["region_nodal_load_sums"]["right"]["FORC"][0]) < 1
    with zipfile.ZipFile(package) as z:
        lengths = z.read("characteristic_lengths.dat").decode().splitlines()
        assert len(lengths) == int(lengths[0]) + 1
        assert all(float(value) > 0 for value in lengths[1:])
