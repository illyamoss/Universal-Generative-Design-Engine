"""Native SI meshing/analysis worker; numerical algorithms stay in Gmsh and CalculiX."""

import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import gmsh
import meshio
import numpy as np


def mesh_geometry(arguments, fluid=False):
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        gmsh.model.add("engineering")
        gmsh.model.occ.importShapes("source.step")
        gmsh.model.occ.synchronize()
        volumes = gmsh.model.getEntities(3)
        if len(volumes) != 1:
            raise ValueError("Analysis requires exactly one connected CAD volume")
        gmsh.model.occ.dilate(volumes, 0, 0, 0, 0.001, 0.001, 0.001)
        gmsh.model.occ.synchronize()
        gmsh.model.addPhysicalGroup(3, [volumes[0][1]], name="FLUID" if fluid else "BODY")
        boundary = gmsh.model.getBoundary(volumes, oriented=False)
        regions = {}
        selected_faces = set()
        for region in arguments["regions"]:
            axis = "xyz".index(region["axis"])
            coordinate = region["coordinate_mm"] * 0.001
            tolerance = region["tolerance_mm"] * 0.001
            faces = []
            for dimension, tag in boundary:
                box = gmsh.model.getBoundingBox(dimension, tag)
                if (
                    abs(box[axis] - coordinate) <= tolerance
                    and abs(box[axis + 3] - coordinate) <= tolerance
                ):
                    faces.append(tag)
            if len(faces) != region["expected_faces"]:
                raise ValueError(
                    f"Boundary {region['name']} matched {len(faces)} faces; expected {region['expected_faces']}"
                )
            if selected_faces.intersection(faces):
                raise ValueError("Named boundary regions must not overlap")
            gmsh.model.addPhysicalGroup(2, faces, name=region["name"])
            selected_faces.update(faces)
            regions[region["name"]] = {
                "face_tags": faces,
                "definition": region,
                "face_count": len(faces),
            }
        if fluid:
            walls = [
                tag for dimension, tag in boundary if dimension == 2 and tag not in selected_faces
            ]
            if not walls:
                raise ValueError("Fluid volume requires at least one wall boundary face")
            gmsh.model.addPhysicalGroup(2, walls, name="wall")
            regions["wall"] = {"face_tags": walls, "face_count": len(walls)}
        size = arguments["size_mm"] * 0.001
        gmsh.option.setNumber("Mesh.MeshSizeMin", size)
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.ElementOrder", 1 if fluid else 2)
        gmsh.option.setNumber("Mesh.Algorithm3D", 1)
        gmsh.option.setNumber("Mesh.SaveGroupsOfNodes", 1)
        gmsh.model.mesh.generate(3)
        types, elements, _ = gmsh.model.mesh.getElements(3)
        expected_element = 4 if fluid else 11
        if list(types) != [expected_element]:
            raise ValueError(
                "Only linear tetrahedra are qualified for SU2 flow"
                if fluid
                else "Only quadratic tetrahedra are qualified"
            )
        count = len(elements[0])
        nodes, _, _ = gmsh.model.mesh.getNodes()
        if count > 100000 or len(nodes) > 250000:
            raise ValueError("Analysis mesh exceeds element/node budget")
        quality = gmsh.model.mesh.getElementQualities(elements[0], "minSICN")
        determinant = gmsh.model.mesh.getElementQualities(elements[0], "minDetJac")
        if (
            not np.isfinite(quality).all()
            or not np.isfinite(determinant).all()
            or min(determinant) <= 0
            or min(quality) < arguments["minimum_quality"]
        ):
            raise ValueError("Mesh fails the requested signed-quality/Jacobian threshold")
        gmsh.write("mesh.msh")
        if fluid:
            gmsh.option.setNumber("Mesh.Format", 42)
            gmsh.write("mesh.su2")
        else:
            # Native INP writer: volume elements only, while retaining boundary node sets.
            gmsh.option.setNumber("Mesh.SaveGroupsOfElements", -1000)
            gmsh.write("mesh_raw.inp")
        metadata = {
            "node_count": len(nodes),
            "element_count": count,
            "element_type": "tetra4" if fluid else "tetra10",
            "minimum_quality": float(min(quality)),
            "minimum_jacobian_m3": float(min(determinant)),
            "unit": "m",
            "up_axis": "Z",
            "regions": regions,
        }
    finally:
        gmsh.finalize()
    if fluid:
        raw = meshio.read("mesh.msh")
        cells = [cell for cell in raw.cells if cell.type == "tetra"]
        if sum(len(cell.data) for cell in cells) != count:
            raise ValueError("Library mesh conversion changed the fluid volume element count")
        mesh = meshio.Mesh(raw.points, cells)
        meshio.write("mesh.vtu", mesh)
        for region in metadata["regions"].values():
            region.pop("face_tags")
        Path("regions.json").write_text(json.dumps(metadata, indent=2))
        return mesh, metadata
    raw = meshio.read("mesh_raw.inp")
    cells = [cell for cell in raw.cells if cell.type == "tetra10"]
    if sum(len(cell.data) for cell in cells) != count:
        raise ValueError("Library mesh conversion changed the volume element count")
    points = raw.points
    sets = {name: np.asarray(raw.point_sets[name], dtype=int) for name in regions}
    if any(len(ids) == 0 for ids in sets.values()):
        raise ValueError("Library mesh conversion lost a boundary node set")
    sets["ALLNODES"] = np.arange(len(points))
    mesh = meshio.Mesh(
        points,
        cells,
        point_sets=sets,
        cell_sets={"BODY": [np.arange(len(cell.data)) for cell in cells]},
    )
    meshio.write("mesh.inp", mesh, file_format="abaqus", float_fmt=".12e")
    field_mesh = meshio.Mesh(points, cells)
    for name, ids in sets.items():
        if name != "ALLNODES":
            mask = np.zeros(len(points), dtype=np.int32)
            mask[ids] = 1
            field_mesh.point_data["region_" + name] = mask
            metadata["regions"][name]["node_ids"] = (ids + 1).tolist()
    meshio.write("mesh.vtu", field_mesh)
    Path("regions.json").write_text(json.dumps(metadata, indent=2))
    for region in metadata["regions"].values():
        region["node_count"] = len(region.pop("node_ids"))
    return mesh, metadata


def prescribe(prescriptions, node, dof, value):
    key = (int(node), dof)
    if key in prescriptions and not math.isclose(
        prescriptions[key], value, rel_tol=0, abs_tol=1e-12
    ):
        raise ValueError("Conflicting prescriptions on a shared boundary node")
    prescriptions[key] = value


def solve(mesh, arguments, structural):
    # meshio aliases tetra10 to Abaqus C3D10MH; CalculiX qualifies the standard C3D10.
    deck = Path("mesh.inp").read_text().replace("TYPE=C3D10MH", "TYPE=C3D10")
    if not structural:
        deck = deck.replace("TYPE=C3D10", "TYPE=DC3D10")
    deck += "\n*MATERIAL,NAME=MATERIAL\n"
    if structural:
        deck += f"*ELASTIC\n{arguments['youngs_modulus_pa']},{arguments['poisson_ratio']}\n"
    else:
        deck += f"*CONDUCTIVITY\n{arguments['conductivity_w_mk']}\n"
    deck += "*SOLID SECTION,ELSET=BODY,MATERIAL=MATERIAL\n"
    prescriptions = {}
    if structural:
        for boundary in arguments["displacements"]:
            for node in mesh.point_sets[boundary["region"]] + 1:
                for dof, value in enumerate(boundary["values_mm"], 1):
                    if value is not None:
                        prescribe(prescriptions, node, dof, value * 0.001)
    else:
        for boundary in arguments["temperatures"]:
            for node in mesh.point_sets[boundary["region"]] + 1:
                prescribe(prescriptions, node, 11, boundary["value_k"])
    deck += "*STEP\n*STATIC\n" if structural else "*STEP\n*HEAT TRANSFER,STEADY STATE\n"
    deck += "*BOUNDARY\n"
    for (node, dof), value in sorted(prescriptions.items()):
        deck += f"{node},{dof},{dof},{value:.16g}\n"
    loads = {}
    for load in arguments["forces" if structural else "heat_loads"]:
        selected = mesh.point_sets[load["region"]] + 1
        components = load["total_n"] if structural else [load["total_w"]]
        for node in selected:
            for component, value in enumerate(components, 1):
                dof = component if structural else 11
                key = (int(node), dof)
                loads[key] = loads.get(key, 0) + value / len(selected)
    if loads:
        deck += "*CLOAD\n" if structural else "*CFLUX\n"
        for (node, dof), value in sorted(loads.items()):
            deck += f"{node},{dof},{value:.16g}\n"
    deck += (
        "*NODE FILE\nU,RF\n*EL FILE\nS,E\n" if structural else "*NODE FILE\nNT,RFL\n*EL FILE\nHFL\n"
    )
    deck += (
        "*NODE PRINT,NSET=ALLNODES\nU,RF\n" if structural else "*NODE PRINT,NSET=ALLNODES\nNT,RFL\n"
    )
    deck += "*EL PRINT,ELSET=BODY\nS,E\n" if structural else "*EL PRINT,ELSET=BODY\nHFL\n"
    deck += "*END STEP\n"
    Path("analysis.inp").write_text(deck)
    try:
        process = subprocess.run(
            ["ccx", "-i", "analysis"], text=True, capture_output=True, timeout=150, check=False
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        stdout = stdout.decode(errors="replace") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr
        Path("solver.log").write_text(stdout + "\n" + stderr + "\nSolver exceeded 150 seconds")
        raise

    log = process.stdout + "\n" + process.stderr
    Path("solver.log").write_text(log)
    if process.returncode != 0 or "Job finished" not in log or "*ERROR" in log.upper():
        raise ValueError("CalculiX did not complete a valid solution; inspect solver.log")
    return prescriptions, loads


def solve_fluid(arguments):
    velocity = np.asarray(arguments["inlet_velocity_m_s"], dtype=float)
    speed = float(np.linalg.norm(velocity))
    direction = velocity / speed
    config = f"""SOLVER= INC_NAVIER_STOKES
MATH_PROBLEM= DIRECT
RESTART_SOL= NO
INC_DENSITY_INIT= {arguments["density_kg_m3"]:.16g}
INC_VELOCITY_INIT= ( {velocity[0]:.16g}, {velocity[1]:.16g}, {velocity[2]:.16g} )
INC_NONDIM= DIMENSIONAL
INC_INLET_TYPE= VELOCITY_INLET
INC_OUTLET_TYPE= PRESSURE_OUTLET
VISCOSITY_MODEL= CONSTANT_VISCOSITY
MU_CONSTANT= {arguments["dynamic_viscosity_pa_s"]:.16g}
MARKER_HEATFLUX= ( wall, 0.0 )
MARKER_INLET= ( inlet, 0.0, {speed:.16g}, {direction[0]:.16g}, {direction[1]:.16g}, {direction[2]:.16g} )
MARKER_OUTLET= ( outlet, {arguments["outlet_pressure_pa"]:.16g} )
MARKER_PLOTTING= ( wall, inlet, outlet )
MARKER_MONITORING= ( wall )
NUM_METHOD_GRAD= GREEN_GAUSS
CONV_NUM_METHOD_FLOW= FDS
CFL_NUMBER= 50.0
ITER= {arguments["maximum_iterations"]}
CONV_FIELD= RMS_PRESSURE
CONV_RESIDUAL_MINVAL= -8
CONV_STARTITER= 10
HISTORY_OUTPUT= ( ITER, RMS_PRESSURE )
MUSCL_FLOW= YES
SLOPE_LIMITER_FLOW= NONE
MESH_FILENAME= mesh.su2
MESH_FORMAT= SU2
TABULAR_FORMAT= CSV
CONV_FILENAME= history
SOLUTION_FILENAME= flow
VOLUME_FILENAME= flow
OUTPUT_FILES= ( PARAVIEW_ASCII, CSV )
"""
    Path("analysis.cfg").write_text(config)
    try:
        process = subprocess.run(
            ["SU2_CFD", "analysis.cfg"],
            text=True,
            capture_output=True,
            timeout=150,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        stdout = stdout.decode(errors="replace") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr
        Path("solver.log").write_text(stdout + "\n" + stderr + "\nSU2 exceeded 150 seconds")
        raise
    log = process.stdout + "\n" + process.stderr
    Path("solver.log").write_text(log)
    if process.returncode != 0:
        raise ValueError("SU2 did not complete a valid solution; inspect solver.log")
    history_path = Path("history.csv")
    flow_path = Path("flow.vtk")
    if not history_path.is_file() or not flow_path.is_file():
        raise ValueError("SU2 completed without its required history and volume fields")
    with history_path.open(newline="") as stream:
        history = list(csv.DictReader(stream))
    residual_key = None
    if history:
        residual_key = next(
            (
                name
                for name in history[-1]
                if name.strip().strip('"').casefold() in {"rms_pressure", "rms[p]"}
            ),
            None,
        )
    if residual_key is None:
        raise ValueError("SU2 history is missing the configured pressure residual")
    residual = float(history[-1][residual_key])
    if not math.isfinite(residual):
        raise ValueError("SU2 returned a nonfinite pressure residual")
    output = meshio.read(flow_path)
    if not {"Pressure", "Velocity"} <= output.point_data.keys():
        raise ValueError("SU2 volume solution is missing pressure or velocity")
    if len(output.points) == 0 or not np.isfinite(output.points).all():
        raise ValueError("SU2 volume solution contains invalid mesh coordinates")
    fields = {}
    for name, unit in (("Pressure", "Pa"), ("Velocity", "m/s")):
        array = np.asarray(output.point_data[name])
        if not np.isfinite(array).all():
            raise ValueError(f"SU2 field {name} contains nonfinite values")
        fields[name] = {
            "unit": unit,
            "components": array.shape[1] if array.ndim > 1 else 1,
            "minimum": np.min(array, axis=0).tolist(),
            "maximum": np.max(array, axis=0).tolist(),
        }
    meshio.write("results.vtu", output)
    return {
        "solver_completion": "completed",
        "convergence": "converged" if residual <= -8 else "not_converged",
        "iterations": len(history),
        "final_log10_pressure_residual": residual,
        "fields": fields,
        "field_recovery": "SU2 finite-volume solution at mesh points",
    }


def read_frd(path, count):
    """Decode ASCII FRD records; recovery/averaging is performed by CalculiX itself."""
    fields = {}
    component_names = {}
    names = []
    name = None
    rows = {}
    for line in path.read_text().splitlines():
        code = line[:3]
        if code == " -4":
            name = line.split()[1]
            rows = {}
            names = []
        elif code == " -5" and name:
            names.append(line.split()[1])
        elif code == " -1" and name:
            identity = int(line[3:13])
            rows[identity] = [
                float(line[start : start + 12])
                for start in range(13, len(line), 12)
                if line[start : start + 12].strip()
            ]
        elif code == " -2" and name:
            raise ValueError("Unexpected FRD continuation in qualified field format")
        elif code == " -3" and name:
            if set(rows) != set(range(1, count + 1)):
                raise ValueError("FRD field node coverage differs from the solver mesh")
            data = np.array([rows[index] for index in range(1, count + 1)])
            if not np.isfinite(data).all():
                raise ValueError("Solver returned nonfinite field values")
            if len(names) < data.shape[1]:
                raise ValueError("FRD field is missing component descriptors")
            fields[name] = data
            component_names[name] = names[: data.shape[1]]
            name = None
    return fields, component_names


def main():
    request = json.loads(Path("request.json").read_text())
    operation_name = request["name"]
    fluid = operation_name == "analysis.fluid_internal"
    versions = (gmsh.__version__, meshio.__version__, np.__version__)
    version = subprocess.run(["ccx", "-v"], text=True, capture_output=True, timeout=10, check=False)
    if (
        versions != ("4.15.2", "5.3.5", "2.2.6")
        or "Version 2.21" not in version.stdout
        or sys.version_info[:2] != (3, 12)
    ):
        raise ValueError("Analysis runtime differs from the qualified library versions")

    stage = "meshing"
    try:
        mesh, metadata = mesh_geometry(request["arguments"], fluid=fluid)
        result = {
            "backend": "gmsh/su2" if fluid else "gmsh/calculix",
            "gmsh_version": gmsh.__version__,
            "mesh": metadata,
            "execution": "succeeded",
            "mesh_quality": "pass",
            "mesh_adequacy": "not_evaluated",
            "requirement_satisfaction": "not_evaluated",
        }
        if fluid:
            stage = "solving"
            version_file = Path("/opt/su2/version.txt").read_text().splitlines()
            if version_file != [
                "SU2 8.5.0",
                "Source commit: 12eb826f049ef7f67df974dfcb44cf36ee07c0f8",
            ]:
                raise ValueError("SU2 runtime differs from the pinned qualified source version")
            result["su2_version"] = version_file[0].removeprefix("SU2 ")
            result.update(solve_fluid(request["arguments"]))
        elif operation_name != "mesh.generate":
            result["calculix_version"] = "2.21"
            stage = "solving"
            structural = operation_name == "analysis.structural"
            prescriptions, loads = solve(mesh, request["arguments"], structural)
            stage = "parsing"
            fields, component_names = read_frd(Path("analysis.frd"), len(mesh.points))
            required = {"DISP", "STRESS", "FORC"} if structural else {"NDTEMP", "FLUX"}
            if not required <= fields.keys():
                raise ValueError(
                    f"Missing required solver fields: {sorted(required - fields.keys())}"
                )
            units = {
                "DISP": "m",
                "STRESS": "Pa",
                "TOSTRAIN": "1",
                "FORC": "N",
                "NDTEMP": "K",
                "FLUX": "W/m2",
                "RFL": "W",
                "ERROR": "%",
            }
            output = meshio.Mesh(mesh.points, mesh.cells, point_data=fields)
            meshio.write("results.vtu", output)
            summary = {
                name: {
                    "unit": units[name],
                    "components": data.shape[1],
                    "component_names": component_names[name],
                    "minimum": data.min(axis=0).tolist(),
                    "maximum": data.max(axis=0).tolist(),
                }
                for name, data in fields.items()
            }
            # Nodal sums are bookkeeping of solver-returned forces, not a new FE calculation.
            regions = {}
            for region in request["arguments"]["regions"]:
                name = region["name"]
                ids = mesh.point_sets[name]
                regions[name] = {
                    field: data[ids].sum(axis=0).tolist()
                    for field, data in fields.items()
                    if field in {"FORC", "RFL"}
                }
            result.update(
                solver_completion="completed",
                fields=summary,
                region_nodal_load_sums=regions,
                nodal_load_convention="equal shares of declared total; not surface traction",
                field_recovery="CalculiX nodal extrapolation/averaging; native integration-point results retained in analysis.dat",
            )
        else:
            result["solver_completion"] = "not_run"
        manifest = {
            "python": sys.version,
            "gmsh": gmsh.__version__,
            "meshio": meshio.__version__,
            "numpy": np.__version__,
            "source_sha256": hashlib.sha256(Path("source.step").read_bytes()).hexdigest(),
        }
        if fluid:
            manifest["su2"] = "8.5.0"
            manifest["su2_version_sha256"] = hashlib.sha256(
                Path("/opt/su2/version.txt").read_bytes()
            ).hexdigest()
        else:
            manifest["calculix"] = "2.21"
            manifest["solver_version_output"] = version.stdout.strip()
        manifest["worker_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        os_packages = Path("/opt/os-packages.txt").read_text()
        Path("os-packages.txt").write_text(os_packages)
        manifest["os_packages_sha256"] = hashlib.sha256(os_packages.encode()).hexdigest()
        Path("runtime.json").write_text(json.dumps(manifest, indent=2))
        Path("report.json").write_text(json.dumps(result, indent=2))
        print(json.dumps({"status": "succeeded", **result}))
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        Path("failure.json").write_text(json.dumps({"stage": stage, "message": str(exc)}))
        print(json.dumps({"status": "failed", "stage": stage, "message": str(exc)}))
        sys.exit(1)


if __name__ == "__main__":
    main()
