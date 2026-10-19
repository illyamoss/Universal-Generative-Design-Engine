"""Native SI meshing/analysis worker; numerical algorithms stay in Gmsh and CalculiX."""

import csv
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gmsh
import meshio
import numpy as np


def run_with_preview(command, *, mesh=None, structural=True, arguments=None, **options):
    """Publish atomic, explicitly provisional native frames while the solver runs."""
    stopped = threading.Event()
    arguments = arguments or {}

    last_signature = None

    def publish():
        nonlocal last_signature
        try:
            if mesh is not None:
                source = Path("analysis.frd")
                signature = (str(source), source.stat().st_size, source.stat().st_mtime_ns)
                if signature == last_signature:
                    return
                frames = {}
                fields, _ = read_frd(Path("analysis.frd"), len(mesh.points), frames)
                required = {"DISP", "STRESS", "FORC"} if structural else {"NDTEMP", "FLUX"}
                if not required <= fields.keys() or not frames:
                    return
                native_time = max(frames)
                data = meshio.Mesh(mesh.points, mesh.cells, point_data=frames[native_time])
                if not required <= data.point_data.keys():
                    return
            else:
                paths = list(Path(".").glob("flow*.vtk"))
                if not paths:
                    return
                path = max(paths, key=lambda item: item.stat().st_mtime_ns)
                signature = (str(path), path.stat().st_size, path.stat().st_mtime_ns)
                if signature == last_signature:
                    return
                data = meshio.read(path)
                if not {"Pressure", "Velocity"} <= data.point_data.keys():
                    return
                transient = arguments.get("transient")
                native_time = (
                    (int(path.stem.rsplit("_", 1)[1]) + 1) * transient["time_step_s"]
                    if transient
                    else 0
                )
            if not np.isfinite(data.points).all() or any(
                not np.isfinite(values).all() for values in data.point_data.values()
            ):
                return
            meshio.write(".live.vtu", data)
            Path(".live.vtu").replace("live.vtu")
            units = {
                "DISP": "m",
                "STRESS": "Pa",
                "FORC": "N",
                "NDTEMP": "K",
                "FLUX": "W/m²",
                "Pressure": "Pa",
                "Velocity": "m/s",
            }
            metadata = {
                "time": native_time,
                "version": time.time_ns(),
                "time_unit": "s"
                if mesh is None
                or arguments.get("dynamics")
                or arguments.get("nonlinear")
                or (arguments.get("thermal") or {}).get("transient")
                else "load_factor",
                "fields": {
                    name: {"unit": units.get(name, "unit not recorded")} for name in data.point_data
                },
            }
            Path(".live.json").write_text(json.dumps(metadata))
            Path(".live.json").replace("live.json")
            last_signature = signature
        except (ValueError, OSError, KeyError, IndexError, SystemExit):
            # A native writer may still be completing a frame. Keep the previous
            # complete preview; none of these files become accepted evidence.
            return

    def monitor():
        while not stopped.wait(1):
            publish()

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        result = subprocess.run(command, **options)
        return result
    finally:
        stopped.set()
        thread.join(timeout=5)


def balance_evidence(values, unit, verification):
    values = np.asarray(values, dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("Nonfinite conservation data")
    net = np.atleast_1d(values.sum(axis=0))
    absolute = float(np.linalg.norm(net))
    scale = 0.5 * float(np.linalg.norm(np.abs(values).sum(axis=0)))
    if not math.isfinite(absolute) or not math.isfinite(scale):
        raise ValueError("Conservation totals exceed numeric range")
    relative = absolute / scale if scale else 0.0
    relative_tolerance = verification.get("balance_relative_tolerance", 0.01)
    absolute_tolerance = verification.get("balance_absolute_tolerances", {}).get(
        unit, {"N": 1e-10, "N·m": 1e-10, "W": 1e-10, "kg/s": 1e-12}[unit]
    )
    return {
        "status": "pass" if absolute <= absolute_tolerance + relative_tolerance * scale else "fail",
        "net": net.tolist(),
        "unit": unit,
        "absolute_imbalance": absolute,
        "relative_imbalance": relative,
        "scale": scale,
        "scale_definition": "half the norm of componentwise sums of absolute contributions",
        "relative_tolerance": relative_tolerance,
        "absolute_tolerance": absolute_tolerance,
    }


def quantity_value(fields, summaries, definition):
    field = definition["field"]
    if field not in fields or summaries[field]["unit"] != definition["unit"]:
        raise ValueError(
            f"Quantity {definition['name']} requires an available field and matching unit"
        )
    array = np.asarray(fields[field])
    array = array.reshape(len(array), -1)
    component = definition["component"]
    if component == "magnitude":
        if array.shape[1] not in {1, 3}:
            raise ValueError(
                "Magnitude requires a scalar/vector, not an unqualified tensor invariant"
            )
        values = np.linalg.norm(array, axis=1)
    elif component < array.shape[1]:
        values = array[:, component]
    else:
        raise ValueError(f"Quantity {definition['name']} component is out of range")
    value = float(values.min() if definition["reduction"] == "minimum" else values.max())
    if not math.isfinite(value):
        raise ValueError("Verification quantity must be finite")
    return value


def quantity_evidence(
    fields,
    summaries,
    verification,
    temporal_values=None,
    temporal_sample_count=1,
    time_step_s=None,
    final_time_step_index=None,
):
    quantities = {}
    checks = {}
    for definition in verification.get("quantities", []):
        time_reduction = definition.get("time_reduction", "final")
        if time_reduction == "final":
            value = quantity_value(fields, summaries, definition)
            value_index = temporal_sample_count - 1
        else:
            if temporal_values is None or definition["name"] not in temporal_values:
                raise ValueError(f"Temporal quantity {definition['name']} has no time samples")
            value, value_index = temporal_values[definition["name"]]
        evidence = {"value": value, "definition": definition}
        if time_step_s is not None:
            time_step_index = value_index + 1
            if time_reduction == "final" and final_time_step_index is not None:
                time_step_index = final_time_step_index
            evidence.update(
                time_reduction=time_reduction,
                time_sample_count=temporal_sample_count,
                time_step_index=time_step_index,
                physical_time_s=time_step_index * time_step_s,
            )
        quantities[definition["name"]] = evidence
        lower, upper = definition.get("minimum"), definition.get("maximum")
        if lower is not None or upper is not None:
            checks[definition["name"]] = {
                "status": "pass"
                if (lower is None or value >= lower) and (upper is None or value <= upper)
                else "fail",
                "value": value,
                "minimum": lower,
                "maximum": upper,
                "unit": definition["unit"],
            }
    status = (
        "fail"
        if any(check["status"] == "fail" for check in checks.values())
        else "pass"
        if checks
        else "not_evaluated"
    )
    return {
        "quantities": quantities,
        "requirement_checks": checks,
        "requirement_satisfaction": status,
        "requirement_scope": "Only the explicitly supplied quantity limits",
    }


def write_inlet_profiles(mesh, arguments):
    inlets = [region for region in arguments["regions"] if region["role"] == "inlet"]
    if not any(region.get("velocity_profile") for region in inlets):
        return None
    triangles = mesh.get_cells_type("triangle")
    physical = mesh.get_cell_data("gmsh:physical", "triangle")
    wall_nodes = np.unique(triangles[physical == mesh.field_data["wall"][0]])
    lines = [f"NMARK= {len(inlets)}"]
    evidence = {}
    coordinate_tolerance = 1e-8  # Dimensionless tolerance for CAD/frame roundoff.
    for region in inlets:
        nodes = np.unique(triangles[physical == mesh.field_data[region["name"]][0]])
        if len(nodes) == 0:
            raise ValueError("Inlet profile has no native boundary nodes")
        points = mesh.points[nodes]
        velocity = np.asarray(region["velocity_m_s"], dtype=float)
        magnitude = float(np.linalg.norm(velocity))
        if not math.isfinite(magnitude) or magnitude <= 0:
            raise ValueError("Inlet profile requires a finite nonzero speed")
        direction = velocity / magnitude
        scale = np.ones(len(nodes))
        profile = region.get("velocity_profile")
        if profile:
            relative = points * 1000 - np.asarray(profile["center_mm"])
            u = relative @ np.asarray(profile["axis_u"]) / profile["half_widths_mm"][0]
            v = relative @ np.asarray(profile["axis_v"]) / profile["half_widths_mm"][1]
            if np.any(np.abs(u) > 1 + coordinate_tolerance) or np.any(
                np.abs(v) > 1 + coordinate_tolerance
            ):
                raise ValueError("Inlet nodes lie outside the declared rectangular profile")
            scale = np.polynomial.polynomial.polyval2d(u, v, [[1, 0, -1], [0, 0, 0], [-1, 0, 1]])
            if not np.isfinite(scale).all() or np.any(scale < -coordinate_tolerance):
                raise ValueError("Inlet profile produced invalid velocity scales")
            if np.any(np.abs(scale[np.isin(nodes, wall_nodes)]) > coordinate_tolerance):
                raise ValueError(
                    "Inlet profile must be zero where the inlet meets the no-slip wall"
                )
            scale = np.maximum(scale, 0)
        lines.extend([f"MARKER_TAG= {region['name']}", f"NROW= {len(nodes)}", "NCOL= 8"])
        for point, factor in zip(points, scale, strict=True):
            values = [*point, 0.0, magnitude * factor, *direction]
            lines.append(" ".join(f"{value:.16g}" for value in values))
        evidence[region["name"]] = {
            "node_count": len(nodes),
            "peak_velocity_m_s": velocity.tolist(),
            "profile": profile,
        }
    Path("inlet.dat").write_text("\n".join(lines) + "\n")
    return {
        "artifact": "inlet.dat",
        "method": "SU2 native inlet-profile file; NumPy biquadratic boundary data",
        "inlets": evidence,
    }


def declared_materials(arguments):
    if arguments.get("laminate"):
        return [ply["material"] for ply in arguments["laminate"]["plies"]] + arguments.get(
            "contact_materials", []
        )
    return [arguments.get("material"), *arguments.get("contact_materials", [])]


def uses_hashin(arguments):
    return any(
        material and material["kind"] == "hashin_3d" for material in declared_materials(arguments)
    )


def mesh_geometry(arguments, fluid=False, faceted_source=False):
    explicit = (arguments.get("dynamics") or {}).get("integration") == "explicit"
    linear = fluid or explicit
    cell_type = "tetra" if linear else "tetra10"
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        gmsh.model.add("engineering")
        gmsh.model.occ.importShapes("source.step")
        gmsh.model.occ.synchronize()
        source_bodies = [gmsh.model.getEntities(3)]
        for index, _ in enumerate(arguments.get("contact_object_ids", []), 1):
            before = set(gmsh.model.getEntities(3))
            gmsh.model.occ.importShapes(f"source_body_{index}.step")
            gmsh.model.occ.synchronize()
            source_bodies.append(list(set(gmsh.model.getEntities(3)) - before))
        if not fluid and any(len(body) != 1 for body in source_bodies):
            raise ValueError("Each structural source object must contain exactly one solid")
        laminate = arguments.get("laminate")
        layer_tags = []
        if laminate:
            volume = source_bodies[0][0]
            bounds = gmsh.model.occ.getBoundingBox(*volume)
            bottom = laminate["bottom_z_mm"]
            top = bottom + sum(ply["thickness_mm"] for ply in laminate["plies"])
            if abs(bounds[2] - bottom) > 1e-5 or abs(bounds[5] - top) > 1e-5:
                raise ValueError("Laminate thickness must cover the complete source Z extent")
            planes = []
            z = bottom
            for ply in laminate["plies"][:-1]:
                z += ply["thickness_mm"]
                tag = gmsh.model.occ.addRectangle(
                    bounds[0], bounds[1], z, bounds[3] - bounds[0], bounds[4] - bounds[1]
                )
                planes.append((2, tag))
            if planes:
                gmsh.model.occ.fragment([volume], planes)
                gmsh.model.occ.synchronize()
                used = {
                    face
                    for body in gmsh.model.getEntities(3)
                    for face in gmsh.model.getBoundary([body], oriented=False)
                }
                orphan = [face for face in gmsh.model.getEntities(2) if face not in used]
                gmsh.model.occ.remove(orphan, recursive=True)
                gmsh.model.occ.synchronize()
            other_bodies = {entity for body in source_bodies[1:] for entity in body}
            source_bodies[0] = [
                entity for entity in gmsh.model.getEntities(3) if entity not in other_bodies
            ]
            z = bottom
            for ply in laminate["plies"]:
                tags = []
                for _, tag in source_bodies[0]:
                    box = gmsh.model.occ.getBoundingBox(3, tag)
                    if box[2] >= z - 1e-5 and box[5] <= z + ply["thickness_mm"] + 1e-5:
                        tags.append(tag)
                if not tags:
                    raise ValueError("Laminate ply has no conforming CAD volume")
                layer_tags.append(tags)
                z += ply["thickness_mm"]
            if sum(map(len, layer_tags)) != len(source_bodies[0]):
                raise ValueError("Laminate partition lost volume coverage")
        volumes = gmsh.model.getEntities(3)
        if not volumes or (
            not fluid and not laminate and not arguments.get("contacts") and len(volumes) != 1
        ):
            raise ValueError(
                "Structural and thermal analysis require one CAD volume; fluid analysis "
                "requires at least one"
            )
        gmsh.model.occ.dilate(volumes, 0, 0, 0, 0.001, 0.001, 0.001)
        gmsh.model.occ.synchronize()
        volume_tags = [tag for _, tag in volumes]
        gmsh.model.addPhysicalGroup(3, volume_tags, name="FLUID" if fluid else "BODY")
        if arguments.get("contact_materials"):
            for index, body in enumerate(source_bodies):
                gmsh.model.addPhysicalGroup(3, [tag for _, tag in body], name=f"SOLID{index}")
        for index, tags in enumerate(layer_tags):
            gmsh.model.addPhysicalGroup(3, tags, name=f"PLY{index}")
        body_faces = [
            set(gmsh.model.getBoundary(body, combined=True, oriented=False))
            for body in source_bodies
        ]
        boundary = gmsh.model.getBoundary(volumes, oriented=False)
        faces_by_volume = {
            tag: {
                face_tag
                for dimension, face_tag in gmsh.model.getBoundary([(3, tag)], oriented=False)
                if dimension == 2
            }
            for tag in volume_tags
        }
        regions = {}
        selected_faces = set()
        for region in arguments["regions"]:
            tolerance = region["tolerance_mm"] * 0.001
            faces = []
            for dimension, tag in boundary:
                if not fluid and (dimension, tag) not in body_faces[region.get("body_index", 0)]:
                    continue
                if region.get("center_mm") is not None:
                    center = np.asarray(gmsh.model.occ.getCenterOfMass(dimension, tag))
                    expected_center = np.asarray(region["center_mm"], dtype=float) * 0.001
                    if (
                        np.linalg.norm(center - expected_center)
                        > region["center_tolerance_mm"] * 0.001
                    ):
                        continue
                box = gmsh.model.getBoundingBox(dimension, tag)
                if region.get("axis") is not None:
                    axis = "xyz".index(region["axis"])
                    coordinate = region["coordinate_mm"] * 0.001
                    if (
                        abs(box[axis] - coordinate) <= tolerance
                        and abs(box[axis + 3] - coordinate) <= tolerance
                    ):
                        faces.append(tag)
                    continue
                target_normal = np.asarray(region["normal"], dtype=float)
                target_normal /= np.linalg.norm(target_normal)
                lower, upper = gmsh.model.getParametrizationBounds(dimension, tag)
                samples = [
                    [lower[0] + (upper[0] - lower[0]) * u, lower[1] + (upper[1] - lower[1]) * v]
                    for u in (0.25, 0.5, 0.75)
                    for v in (0.25, 0.5, 0.75)
                ]
                sample_points = [
                    np.asarray(gmsh.model.getValue(dimension, tag, uv), dtype=float)
                    for uv in samples
                ]
                sample_normals = []
                for uv in samples:
                    normal = np.asarray(gmsh.model.getNormal(tag, uv), dtype=float)
                    norm = float(np.linalg.norm(normal))
                    if norm == 0:
                        sample_normals = []
                        break
                    sample_normals.append(normal / norm)
                if not sample_normals or any(
                    abs(float(np.dot(normal, target_normal))) < 1 - 1e-8
                    for normal in sample_normals
                ):
                    continue
                center = np.asarray(gmsh.model.occ.getCenterOfMass(dimension, tag))
                point = np.asarray(region["point_mm"], dtype=float) * 0.001
                if abs(float(np.dot(center - point, target_normal))) <= tolerance and all(
                    abs(float(np.dot(sample - point, target_normal))) <= tolerance
                    for sample in sample_points
                ):
                    faces.append(tag)
            expected_faces = region["expected_faces"]
            if expected_faces == 0 and not faceted_source:
                raise ValueError(
                    f"Boundary {region['name']} can select all facets only for a reconstructed mesh/field"
                )
            if (expected_faces == 0 and not faces) or (
                expected_faces > 0 and len(faces) != expected_faces
            ):
                raise ValueError(
                    f"Boundary {region['name']} matched {len(faces)} faces; expected "
                    f"{'at least one' if expected_faces == 0 else expected_faces}"
                )
            if selected_faces.intersection(faces):
                raise ValueError("Named boundary regions must not overlap")
            gmsh.model.addPhysicalGroup(2, faces, name=region["name"])
            selected_faces.update(faces)
            regions[region["name"]] = {
                "face_tags": faces,
                "definition": region,
                "face_count": len(faces),
                "face_selection_mode": "all_matching_facets"
                if expected_faces == 0
                else "exact_face_count",
            }
        if fluid:
            for volume_faces in faces_by_volume.values():
                volume_roles = {
                    region["definition"]["role"]
                    for region in regions.values()
                    if volume_faces.intersection(region["face_tags"])
                }
                if not {"inlet", "outlet"} <= volume_roles:
                    raise ValueError(
                        "Each fluid volume requires at least one named inlet and outlet"
                    )
            walls = [
                tag for dimension, tag in boundary if dimension == 2 and tag not in selected_faces
            ]
            if not walls:
                raise ValueError("Fluid volume requires at least one wall boundary face")
            gmsh.model.addPhysicalGroup(2, walls, name="wall")
            regions["wall"] = {"face_tags": walls, "face_count": len(walls)}
        size = arguments["size_mm"] * 0.001
        wall_refinement = arguments.get("wall_refinement") if fluid else None
        if wall_refinement:
            distance = gmsh.model.mesh.field.add("Distance")
            gmsh.model.mesh.field.setNumbers(distance, "SurfacesList", walls)
            gmsh.model.mesh.field.setNumber(distance, "Sampling", wall_refinement["sampling"])
            threshold = gmsh.model.mesh.field.add("Threshold")
            gmsh.model.mesh.field.setNumber(threshold, "InField", distance)
            gmsh.model.mesh.field.setNumber(
                threshold, "SizeMin", size * wall_refinement["size_ratio"]
            )
            gmsh.model.mesh.field.setNumber(threshold, "SizeMax", size)
            gmsh.model.mesh.field.setNumber(threshold, "DistMin", 0)
            gmsh.model.mesh.field.setNumber(
                threshold, "DistMax", wall_refinement["transition_distance_mm"] * 0.001
            )
            gmsh.model.mesh.field.setAsBackgroundMesh(threshold)
            gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
            gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.option.setNumber(
            "Mesh.MeshSizeMin", size * wall_refinement["size_ratio"] if wall_refinement else size
        )
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.ElementOrder", 1 if linear else 2)
        gmsh.option.setNumber("Mesh.Algorithm3D", 1)
        gmsh.option.setNumber("Mesh.SaveGroupsOfNodes", 1)
        gmsh.model.mesh.generate(3)
        types, elements, _ = gmsh.model.mesh.getElements(3)
        expected_element = 4 if linear else 11
        if list(types) != [expected_element]:
            raise ValueError(
                "Only linear tetrahedra are qualified for SU2 flow"
                if fluid
                else "Only quadratic tetrahedra are qualified"
            )
        count = len(elements[0])
        volume_lengths = {}
        if uses_hashin(arguments):
            volumes_native = np.asarray(gmsh.model.mesh.getElementQualities(elements[0], "volume"))
            if not np.isfinite(volumes_native).all() or np.any(volumes_native <= 0):
                raise ValueError("Native material characteristic volumes must be positive")
            volume_lengths = {
                int(identity): float(length)
                for identity, length in zip(elements[0], np.cbrt(volumes_native), strict=True)
            }
        nodes, _, _ = gmsh.model.mesh.getNodes()
        if count > arguments.get("maximum_elements", 100000) or len(nodes) > arguments.get(
            "maximum_nodes", 250000
        ):
            raise ValueError("Analysis mesh exceeds element/node budget")
        quality = gmsh.model.mesh.getElementQualities(elements[0], "minSICN")
        determinant = gmsh.model.mesh.getElementQualities(elements[0], "minDetJac")
        if (
            not np.isfinite(quality).all()
            or not np.isfinite(determinant).all()
            or min(determinant) <= 0
            or min(quality) < arguments["minimum_quality"]
        ):
            raise ValueError(
                f"Mesh fails the requested signed-quality/Jacobian threshold: "
                f"minSICN={min(quality):.8g}, required={arguments['minimum_quality']:.8g}, "
                f"minDetJac={min(determinant):.8g}"
            )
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
            "budgets": {
                "maximum_elements": arguments.get("maximum_elements", 100000),
                "maximum_nodes": arguments.get("maximum_nodes", 250000),
            },
            "element_count": count,
            "element_type": "tetra4" if linear else "tetra10",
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
        metadata["inlet_profiles"] = write_inlet_profiles(raw, arguments)
        cells = [cell for cell in raw.cells if cell.type == "tetra"]
        if sum(len(cell.data) for cell in cells) != count:
            raise ValueError("Library mesh conversion changed the fluid volume element count")
        mesh = meshio.Mesh(raw.points, cells)
        meshio.write("mesh.vtu", mesh)
        for region in metadata["regions"].values():
            region.pop("face_tags")
        Path("regions.json").write_text(json.dumps(metadata, indent=2))
        return mesh, metadata
    if volume_lengths:
        identities = []
        reading = False
        for line in Path("mesh_raw.inp").read_text().splitlines():
            if line.startswith("*"):
                reading = (
                    line.upper().startswith("*ELEMENT")
                    and ("C3D4" if linear else "C3D10") in line.upper()
                )
            elif reading and line.strip():
                identities.append(int(line.split(",")[0]))
        if len(identities) != count or len(set(identities)) != count:
            raise ValueError("Native element-length identities differ from converted mesh")
        Path("characteristic_lengths.dat").write_text(
            str(count)
            + "\n"
            + "".join(f"{volume_lengths[identity]:.16g}\n" for identity in identities)
        )
    raw = meshio.read("mesh_raw.inp")
    cells = [cell for cell in raw.cells if cell.type == cell_type]
    if sum(len(cell.data) for cell in cells) != count:
        raise ValueError("Library mesh conversion changed the volume element count")
    points = raw.points
    sets = {name: np.asarray(raw.point_sets[name], dtype=int) for name in regions}
    if any(len(ids) == 0 for ids in sets.values()):
        raise ValueError("Library mesh conversion lost a boundary node set")
    sets["ALLNODES"] = np.arange(len(points))
    cell_sets = {"BODY": [np.arange(len(cell.data)) for cell in cells]}
    for index in range(len(layer_tags)):
        cell_sets[f"PLY{index}"] = [
            raw.cell_sets[f"PLY{index}"][i]
            for i, cell in enumerate(raw.cells)
            if cell.type == cell_type
        ]
    if arguments.get("contact_materials"):
        for index in range(len(source_bodies)):
            cell_sets[f"SOLID{index}"] = [
                raw.cell_sets[f"SOLID{index}"][i]
                for i, cell in enumerate(raw.cells)
                if cell.type == cell_type
            ]
    mesh = meshio.Mesh(points, cells, point_sets=sets, cell_sets=cell_sets)
    meshio.write("mesh.inp", mesh, file_format="abaqus", float_fmt=".12e")
    field_mesh = meshio.Mesh(points, cells)
    if layer_tags:
        labels = [np.full(len(cell.data), -1, dtype=int) for cell in cells]
        for index in range(len(layer_tags)):
            for block, ids in enumerate(cell_sets[f"PLY{index}"]):
                labels[block][ids] = index
        nonply = [np.zeros(len(cell.data), dtype=bool) for cell in cells]
        if arguments.get("contact_materials"):
            for body in range(1, len(source_bodies)):
                for block, ids in enumerate(cell_sets[f"SOLID{body}"]):
                    nonply[block][ids] = True
        if any(
            np.any((label < 0) & ~allowed) for label, allowed in zip(labels, nonply, strict=True)
        ):
            raise ValueError("Laminate mesh has unassigned elements")
        field_mesh.cell_data["ply_index"] = labels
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


def structural_faces(mesh, arguments):
    """Map meshio tetra node connectivity to documented CalculiX face labels."""
    needed = {p["region"] for p in arguments.get("pressures", [])}
    needed.update(
        c[key] for c in arguments.get("contacts", []) for key in ("slave_region", "master_region")
    )
    # Corner connectivity is common to meshio/CalculiX C3D10; verify all six face nodes.
    local_faces = ((0, 1, 2, 4, 5, 6), (0, 3, 1, 7, 8, 4), (1, 3, 2, 8, 9, 5), (2, 3, 0, 9, 7, 6))
    connectivity = np.concatenate([cell.data for cell in mesh.cells])
    if connectivity.shape[1] == 4:
        local_faces = tuple(face[:3] for face in local_faces)
    result = {}
    for name in needed:
        selected = np.zeros(len(mesh.points), dtype=bool)
        selected[mesh.point_sets[name]] = True
        entries = []
        for face, indices in enumerate(local_faces, 1):
            ids = np.flatnonzero(selected[connectivity[:, indices]].all(axis=1))
            entries.extend((int(element) + 1, face) for element in ids)
        if not entries:
            raise ValueError(f"Boundary {name} has no complete quadratic element faces")
        result[name] = entries
    return result


def solve(mesh, arguments, structural):
    # meshio aliases tetra10 to Abaqus C3D10MH; CalculiX qualifies the standard C3D10.
    deck = Path("mesh.inp").read_text().replace("TYPE=C3D10MH", "TYPE=C3D10")
    if not structural:
        deck = deck.replace("TYPE=C3D10", "TYPE=DC3D10")
    if structural:
        materials = declared_materials(arguments)
        for index, material in enumerate(materials):
            is_hashin = material and material["kind"] == "hashin_3d"
            material_name = (
                (
                    "ABAQUSNL"
                    if (arguments.get("nonlinear") or {}).get("large_deformation")
                    else "ABAQUS"
                )
                + f"HASHIN{index}"
                if is_hashin
                else f"MAT{index}"
            )
            deck += f"\n*MATERIAL,NAME={material_name}\n"
            if material is None:
                deck += f"*ELASTIC\n{arguments['youngs_modulus_pa']},{arguments['poisson_ratio']}\n"
            else:
                kind = material["kind"]
                if kind == "hashin_3d":
                    data = material["elastic"]
                    constants = [
                        *data["youngs_moduli_pa"],
                        *data["shear_moduli_pa"],
                        *data["poisson_ratios"],
                        *material["strengths_pa"],
                        *material["fracture_energies_j_m2"],
                        material["viscosity_s"],
                        material["maximum_damage"],
                        *material["interaction_coefficients"],
                        *material["residual_stress_fractions"],
                        0,
                    ]
                    if len(constants) != 35:
                        raise ValueError("Published Hashin material constant layout mismatch")
                    deck += (
                        "*USER MATERIAL,CONSTANTS=35\n"
                        + "".join(
                            ",".join(map(str, constants[start : start + 8])) + "\n"
                            for start in range(0, 35, 8)
                        )
                        + "*DEPVAR\n51\n"
                    )
                elif kind == "anisotropic":
                    matrix = material["stiffness_pa"]
                    constants = [matrix[row][col] for col in range(6) for row in range(col + 1)]
                    deck += "*ELASTIC,TYPE=ANISO\n" + "".join(
                        ",".join(map(str, constants[start : start + 8])) + "\n"
                        for start in range(0, 21, 8)
                    )
                elif kind in {"neo_hooke", "mooney_rivlin"}:
                    constants = [material["c10_pa"]]
                    if kind == "mooney_rivlin":
                        constants.append(material["c01_pa"])
                    constants.append(material["d1_inverse_pa"])
                    deck += (
                        "*HYPERELASTIC,"
                        + ("NEO HOOKE" if kind == "neo_hooke" else "MOONEY-RIVLIN")
                        + "\n"
                        + ",".join(map(str, constants))
                        + "\n"
                    )
                else:
                    e = material["youngs_moduli_pa"]
                    nu = material["poisson_ratios"]
                    g = material["shear_moduli_pa"]
                    if kind == "isotropic":
                        deck += f"*ELASTIC\n{e[0]},{nu[0]}\n"
                    else:
                        deck += (
                            "*ELASTIC,TYPE=ENGINEERING CONSTANTS\n"
                            + ",".join(map(str, [*e, *nu, *g[:2]]))
                            + f"\n{g[2]}\n"
                        )
                data = material["elastic"] if is_hashin else material
                if data.get("density_kg_m3"):
                    deck += f"*DENSITY\n{data['density_kg_m3']}\n"
                if material.get("plastic_curve"):
                    deck += "*PLASTIC\n" + "".join(
                        f"{row['yield_stress_pa']},{row['plastic_strain']}\n"
                        for row in material["plastic_curve"]
                    )
            thermal = arguments.get("thermal")
            if thermal:
                deck += f"*CONDUCTIVITY\n{thermal['conductivity_w_mk']}\n*EXPANSION,ZERO={thermal['reference_temperature_k']}\n{thermal['expansion_per_k']}\n"
                if thermal.get("transient"):
                    deck += f"*SPECIFIC HEAT\n{thermal['transient']['specific_heat_j_kgk']}\n"
            orientation = (
                (material["elastic"] if is_hashin else material)["orientation"]
                if material
                else {"axis_1": [1, 0, 0], "axis_2": [0, 1, 0]}
            )
            deck += (
                f"*ORIENTATION,NAME=ORI{index}\n"
                + ",".join(map(str, orientation["axis_1"] + orientation["axis_2"]))
                + "\n"
            )
            ply_count = len((arguments.get("laminate") or {}).get("plies", []))
            if ply_count and index < ply_count:
                elset = f"PLY{index}"
            elif ply_count:
                elset = f"SOLID{index - ply_count + 1}"
            else:
                elset = f"SOLID{index}" if arguments.get("contact_materials") else "BODY"
            deck += (
                f"*SOLID SECTION,ELSET={elset},MATERIAL={material_name},ORIENTATION=ORI{index}\n"
            )
    else:
        deck += f"\n*MATERIAL,NAME=MATERIAL\n*CONDUCTIVITY\n{arguments['conductivity_w_mk']}\n*SOLID SECTION,ELSET=BODY,MATERIAL=MATERIAL\n"
    faces = structural_faces(mesh, arguments) if structural else {}
    for region, entries in faces.items():
        deck += f"*SURFACE,NAME=SURF_{region},TYPE=ELEMENT\n" + "".join(
            f"{element},S{face}\n" for element, face in entries
        )
    for index, contact in enumerate(arguments.get("contacts", [])):
        deck += f"*SURFACE INTERACTION,NAME=INTER{index}\n*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR\n{contact['stiffness_pa_m']}\n"
        if contact.get("friction_coefficient", 0) > 0:
            deck += f"*FRICTION\n{contact['friction_coefficient']},{contact['tangential_stiffness_pa_m']}\n"
        if contact.get("conductance_w_m2k") is not None:
            deck += f"*GAP CONDUCTANCE\n{contact['conductance_w_m2k']}\n"
        formulation = "SURFACE TO SURFACE"
        deck += f"*CONTACT PAIR,INTERACTION=INTER{index},TYPE={formulation}\nSURF_{contact['slave_region']},SURF_{contact['master_region']}\n"
    thermal = arguments.get("thermal") if structural else None
    dynamics = arguments.get("dynamics") if structural else None
    if thermal:
        deck += (
            f"*INITIAL CONDITIONS,TYPE=TEMPERATURE\nALLNODES,{thermal['reference_temperature_k']}\n"
        )
    if dynamics:
        deck += f"*DAMPING,ALPHA={dynamics.get('rayleigh_alpha_per_s', 0)},BETA={dynamics.get('rayleigh_beta_s', 0)}\n"
        deck += "*INITIAL CONDITIONS,TYPE=VELOCITY\n"
        for component, value in enumerate(dynamics["initial_velocity_m_s"], 1):
            deck += f"ALLNODES,{component},{value}\n"
    amplitude = arguments.get("load_amplitude")
    if amplitude:
        deck += "*AMPLITUDE,NAME=FORCEAMP,TIME=TOTAL TIME\n" + "".join(
            f"{time},{factor}\n" for time, factor in amplitude["points"]
        )
    displacement_amplitude = arguments.get("displacement_amplitude")
    if displacement_amplitude:
        deck += "*AMPLITUDE,NAME=DISPAMP,TIME=TOTAL TIME\n" + "".join(
            f"{time},{factor}\n" for time, factor in displacement_amplitude["points"]
        )
    prescriptions = {}
    prescription_amplitudes = {}
    boundary_amplitudes = {}
    if structural:
        for boundary in arguments["displacements"]:
            points = (boundary.get("amplitude") or {}).get("points")
            key = json.dumps(points) if points else None
            if key is not None and key not in boundary_amplitudes:
                name = f"BNDAMP{len(boundary_amplitudes)}"
                boundary_amplitudes[key] = name
                deck += f"*AMPLITUDE,NAME={name},TIME=TOTAL TIME\n" + "".join(
                    f"{time},{factor}\n" for time, factor in points
                )
            amplitude_name = boundary_amplitudes.get(
                key, "DISPAMP" if displacement_amplitude else None
            )
            for node in mesh.point_sets[boundary["region"]] + 1:
                for dof, value in enumerate(boundary["values_mm"], 1):
                    if value is not None:
                        identity = (int(node), dof)
                        if (
                            value != 0
                            and identity in prescription_amplitudes
                            and prescription_amplitudes[identity] != amplitude_name
                        ):
                            raise ValueError("Conflicting displacement histories on a shared node")
                        prescribe(prescriptions, node, dof, value * 0.001)
                        prescription_amplitudes[identity] = amplitude_name if value != 0 else None
    temperature_boundaries = (
        (thermal["temperatures"] if thermal else []) if structural else arguments["temperatures"]
    )
    for boundary in temperature_boundaries:
        points = (boundary.get("amplitude") or {}).get("points")
        key = json.dumps(points) if points else None
        if key is not None and key not in boundary_amplitudes:
            name = f"TEMPAMP{len(boundary_amplitudes)}"
            boundary_amplitudes[key] = name
            deck += f"*AMPLITUDE,NAME={name},TIME=TOTAL TIME\n" + "".join(
                f"{time},{factor}\n" for time, factor in points
            )
        name = boundary_amplitudes.get(key)
        for node in mesh.point_sets[boundary["region"]] + 1:
            identity = (int(node), 11)
            if identity in prescription_amplitudes and prescription_amplitudes[identity] != name:
                raise ValueError("Conflicting temperature histories on a shared node")
            prescribe(prescriptions, node, 11, boundary["value_k"])
            prescription_amplitudes[identity] = name
    nonlinear = arguments.get("nonlinear") if structural else None
    thermal_transient = thermal.get("transient") if thermal else None
    schedule = dynamics or thermal_transient
    if structural:
        step = "*STEP" + (",NLGEOM" if nonlinear and nonlinear["large_deformation"] else "")
        if nonlinear:
            step += f",INC={nonlinear['maximum_increments']}"
        elif schedule:
            step += f",INC={schedule['time_steps']}"
        deck += step + "\n"
        if dynamics:
            mode = (
                ",EXPLICIT=2"
                if dynamics.get("integration") == "explicit"
                else f",ALPHA={dynamics.get('hht_alpha', -0.05)}"
            )
            deck += f"*DYNAMIC,DIRECT{mode}\n{dynamics['time_step_s']},{dynamics['time_step_s'] * dynamics['time_steps']}\n"
        elif thermal_transient:
            deck += f"*COUPLED TEMPERATURE-DISPLACEMENT,DIRECT\n{thermal_transient['time_step_s']},{thermal_transient['time_step_s'] * thermal_transient['time_steps']}\n"
        else:
            deck += "*COUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE\n" if thermal else "*STATIC\n"
            if nonlinear:
                duration = nonlinear.get("duration_s", 1)
                deck += f"{nonlinear['initial_increment'] * duration},{duration},{nonlinear['minimum_increment'] * duration},{nonlinear['maximum_increment'] * duration}\n"
    else:
        deck += "*STEP\n*HEAT TRANSFER,STEADY STATE\n"
    if arguments.get("contacts"):
        # Never let the native contact cutback strategy soften the requested physical law.
        deck += "*CONTROLS,PARAMETERS=CONTACT\n0.001,0,1,60\n"
    for (node, dof), value in sorted(prescriptions.items()):
        name = prescription_amplitudes.get((node, dof))
        deck += "*BOUNDARY" + (f",AMPLITUDE={name}" if name else "") + "\n"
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
        deck += (
            ("*CLOAD" + (",AMPLITUDE=FORCEAMP" if amplitude else "") + "\n")
            if structural
            else "*CFLUX\n"
        )
        for (node, dof), value in sorted(loads.items()):
            deck += f"{node},{dof},{value:.16g}\n"
    if thermal and thermal["heat_loads"]:
        deck += "*CFLUX" + (",AMPLITUDE=FORCEAMP" if amplitude else "") + "\n"
        for load in thermal["heat_loads"]:
            selected = mesh.point_sets[load["region"]] + 1
            deck += "".join(f"{node},11,{load['total_w'] / len(selected)}\n" for node in selected)
    if structural and arguments.get("pressures"):
        deck += "*DLOAD" + (",AMPLITUDE=FORCEAMP" if amplitude else "") + "\n"
        for load in arguments["pressures"]:
            deck += "".join(
                f"{element},P{face},{load['pressure_pa']}\n"
                for element, face in faces[load["region"]]
            )
    plastic = structural and any(m and m.get("plastic_curve") for m in materials)
    deck += (
        f"*NODE FILE,FREQUENCY={arguments.get('output_every_n_increments', 1)}\nU,RF"
        + (",NT,RFL" if thermal else "")
        + "\n*EL FILE\nS,E"
        + (",HFL" if thermal else "")
        + (",PEEQ" if plastic else "")
        + (",SDV" if uses_hashin(arguments) else "")
        + "\n"
        if structural
        else "*NODE FILE\nNT,RFL\n*EL FILE\nHFL\n"
    )
    deck += (
        "*NODE PRINT,NSET=ALLNODES\nU,RF\n" if structural else "*NODE PRINT,NSET=ALLNODES\nNT,RFL\n"
    )
    deck += (
        ("*EL PRINT,ELSET=BODY\nS,E" + (",SDV" if uses_hashin(arguments) else "") + "\n")
        if structural
        else "*EL PRINT,ELSET=BODY\nHFL\n"
    )
    deck += "*END STEP\n"
    Path("analysis.inp").write_text(deck)
    try:
        process = run_with_preview(
            ["ccx", "-i", "analysis"],
            mesh=mesh,
            structural=structural,
            arguments=arguments,
            text=True,
            capture_output=True,
            timeout=150,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        stdout = stdout.decode(errors="replace") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr
        Path("solver.log").write_text(stdout + "\n" + stderr + "\nSolver exceeded 150 seconds")
        raise

    log = process.stdout + "\n" + process.stderr
    Path("solver.log").write_text(log)
    if (
        dynamics
        and dynamics.get("integration") == "explicit"
        and re.search(r"In total\s+[1-9]\d* elements were scaled", log)
    ):
        raise ValueError(
            "Native explicit integration scaled element masses; reduce the declared time step"
        )
    if arguments.get("contacts") and any(
        int(factor) != 1
        for factor in re.findall(
            r"reducing the constant stiffnesses by a factor of\s+(\d+)", log.lower()
        )
    ):
        raise ValueError(
            "Native contact attempted to soften the declared stiffness; result rejected"
        )
    if process.returncode != 0 or "Job finished" not in log or "*ERROR" in log.upper():
        raise ValueError("CalculiX did not complete a valid solution; inspect solver.log")
    increments = []
    for line in Path("analysis.sta").read_text().splitlines():
        row = line.split()
        if len(row) == 7 and row[0].isdigit():
            increments.append(
                {
                    "increment": int(row[1]),
                    "time": float(row[4]),
                    "step_time": float(row[5]),
                    "increment_size": float(row[6]),
                }
            )
    if dynamics and dynamics.get("integration") == "explicit":
        # Native explicit CCX omits STA rows; validate its selected fixed step and retained FRD times.
        selected = re.search(r"SELECTED time increment[^:]*:\s*([0-9.Ee+-]+)", log)
        if selected is None or not math.isclose(
            float(selected[1]), dynamics["time_step_s"], rel_tol=1e-6
        ):
            raise ValueError("Explicit solver changed the requested fixed time step")
        times = sorted(
            {
                float(line.split()[2])
                for line in Path("analysis.frd").read_text().splitlines()
                if line.lstrip().startswith("100CL")
            }
        )
        frequency = arguments.get("output_every_n_increments", 1)
        expected_indices = list(range(frequency, dynamics["time_steps"] + 1, frequency))
        if not expected_indices or expected_indices[-1] != dynamics["time_steps"]:
            expected_indices.append(dynamics["time_steps"])
        if len(times) != len(expected_indices) or any(
            not math.isclose(time, index * dynamics["time_step_s"], rel_tol=1e-5)
            for time, index in zip(times, expected_indices, strict=True)
        ):
            raise ValueError("Explicit native output times differ from the requested schedule")
        increments = [
            {
                "increment": index,
                "time": time,
                "step_time": time,
                "increment_size": dynamics["time_step_s"],
                "source": "native retained FRD time; fixed step verified",
            }
            for time, index in zip(times, expected_indices, strict=True)
        ]
    expected_time = (
        schedule["time_step_s"] * schedule["time_steps"]
        if schedule
        else (nonlinear.get("duration_s", 1) if nonlinear else 1.0)
    )
    if not increments or not math.isclose(
        increments[-1]["time"], expected_time, rel_tol=1e-6, abs_tol=0
    ):
        raise ValueError("CalculiX did not complete the requested duration/load step")
    if (
        schedule
        and not (dynamics and dynamics.get("integration") == "explicit")
        and (
            len(increments) != schedule["time_steps"]
            or any(
                not math.isclose(row["time"], (index + 1) * schedule["time_step_s"], rel_tol=1e-6)
                for index, row in enumerate(increments)
            )
        )
    ):
        raise ValueError(
            "CalculiX dynamic increments differ from the requested fixed time schedule"
        )
    Path("increments.json").write_text(json.dumps(increments, indent=2))
    return prescriptions, loads


def solve_fluid(arguments, *, adjoint_ready=False, wall_coefficients=False):
    inlets = [region for region in arguments["regions"] if region["role"] == "inlet"]
    outlets = [region for region in arguments["regions"] if region["role"] == "outlet"]
    turbulence_model = arguments["turbulence_model"]
    inlet_markers = []
    turbulence_markers = []
    for inlet in inlets:
        velocity = np.asarray(inlet["velocity_m_s"], dtype=float)
        speed = float(np.linalg.norm(velocity))
        direction = velocity / speed
        inlet_markers.extend(
            [
                inlet["name"],
                "0.0",
                f"{speed:.16g}",
                *(f"{component:.16g}" for component in direction),
            ]
        )
        turbulence_markers.extend([inlet["name"]])
        if turbulence_model == "SA":
            turbulence_markers.append(f"{inlet['turbulent_to_laminar_viscosity_ratio']:.16g}")
        elif turbulence_model == "SST":
            turbulence_markers.extend(
                [
                    f"{inlet['turbulence_intensity']:.16g}",
                    f"{inlet['turbulent_to_laminar_viscosity_ratio']:.16g}",
                ]
            )
    outlet_markers = [
        item for outlet in outlets for item in (outlet["name"], f"{outlet['pressure_pa']:.16g}")
    ]
    transient = arguments.get("transient")
    solver = "INC_NAVIER_STOKES" if turbulence_model == "none" else "INC_RANS"
    initial_velocity = arguments.get("initial_velocity_m_s")
    if initial_velocity is None:
        initial_velocity = (
            [0.0, 0.0, 0.0]
            if transient and turbulence_model == "none"
            else inlets[0]["velocity_m_s"]
        )
    velocity_init = ", ".join(f"{component:.16g}" for component in initial_velocity)
    markers = (
        ["wall"]
        if turbulence_model != "none"
        else ["wall", *(region["name"] for region in inlets + outlets)]
    )
    residual_fields = ["RMS_PRESSURE", "RMS_VELOCITY-X", "RMS_VELOCITY-Y", "RMS_VELOCITY-Z"]
    residual_fields += {"SA": ["RMS_NU_TILDE"], "SST": ["RMS_TKE", "RMS_DISSIPATION"]}.get(
        turbulence_model, []
    )
    target = arguments.get("residual_target_log10", -8)
    time_observables = (arguments.get("verification") or {}).get("quantities", [])
    records_all_time_samples = bool(
        transient
        and (
            not time_observables
            or any(
                definition.get("time_reduction", "final") in {"minimum", "maximum"}
                for definition in time_observables
            )
        )
    )
    preview_frequency = min(50, arguments["maximum_iterations"])
    if turbulence_model != "none" and transient:
        volume_frequency = 1 if records_all_time_samples else min(50, transient["time_steps"])
        output_frequency = f"( {volume_frequency}, 1, 1 )"
        output_files = "( PARAVIEW_ASCII, SURFACE_PARAVIEW_ASCII, CSV )"
    elif turbulence_model != "none":
        output_frequency = f"( {preview_frequency}, {arguments['maximum_iterations']}, {arguments['maximum_iterations']} )"
        output_files = "( PARAVIEW_ASCII, SURFACE_PARAVIEW_ASCII, CSV )"
    else:
        output_frequency = str(
            (arguments["maximum_iterations"] if adjoint_ready else preview_frequency)
            if not transient
            else 1
            if records_all_time_samples
            else min(50, transient["time_steps"])
        )
        output_files = (
            "( RESTART, PARAVIEW_ASCII, CSV )" if adjoint_ready else "( PARAVIEW_ASCII, CSV )"
        )
    configuration = [
        f"SOLVER= {solver}",
        "MATH_PROBLEM= DIRECT",
        "RESTART_SOL= NO",
        f"INC_DENSITY_INIT= {arguments['density_kg_m3']:.16g}",
        f"INC_VELOCITY_INIT= ( {velocity_init} )",
        "INC_NONDIM= DIMENSIONAL",
        f"INC_INLET_TYPE= {' '.join(['VELOCITY_INLET'] * len(inlets))}",
        f"INC_OUTLET_TYPE= {' '.join(['PRESSURE_OUTLET'] * len(outlets))}",
        "VISCOSITY_MODEL= CONSTANT_VISCOSITY",
        f"MU_CONSTANT= {arguments['dynamic_viscosity_pa_s']:.16g}",
        f"REF_AREA= {arguments.get('reference_area_m2', 1.0):.16g}",
        f"REF_LENGTH= {arguments.get('moment_reference_length_m', 1.0):.16g}",
        *[
            f"REF_ORIGIN_MOMENT_{axis}= {value:.16g}"
            for axis, value in zip(
                ("X", "Y", "Z"),
                arguments.get("moment_reference_point_m", (0.0, 0.0, 0.0)),
                strict=True,
            )
        ],
        "MARKER_HEATFLUX= ( wall, 0.0 )",
        f"MARKER_INLET= ( {', '.join(inlet_markers)} )",
        f"MARKER_OUTLET= ( {', '.join(outlet_markers)} )",
        f"MARKER_PLOTTING= ( {', '.join(markers)} )",
        f"MARKER_MONITORING= ( {', '.join(['wall', *(region['name'] for region in outlets)])} )",
        f"NUM_METHOD_GRAD= {arguments.get('gradient_method', 'GREEN_GAUSS')}",
        "CONV_NUM_METHOD_FLOW= FDS",
        f"CFL_NUMBER= {arguments['cfl_number']:.16g}",
        f"CONV_FIELD= ( {', '.join(residual_fields)} )",
        f"CONV_RESIDUAL_MINVAL= {target:.16g}",
        "CONV_STARTITER= 10",
        "HISTORY_OUTPUT= ( TIME_ITER, INNER_ITER, RMS_RES, FLOW_COEFF_SURF, AERO_COEFF )"
        if transient and wall_coefficients
        else "HISTORY_OUTPUT= ( TIME_ITER, INNER_ITER, RMS_RES, FLOW_COEFF_SURF )"
        if transient
        else "HISTORY_OUTPUT= ( ITER, RMS_RES, FLOW_COEFF_SURF, AERO_COEFF )"
        if wall_coefficients
        else "HISTORY_OUTPUT= ( ITER, RMS_RES, FLOW_COEFF_SURF )",
        f"MARKER_ANALYZE= ( {', '.join(region['name'] for region in inlets + outlets)} )",
        "MARKER_ANALYZE_AVERAGE= AREA",
        f"MUSCL_FLOW= {'YES' if arguments.get('spatial_order', 2) == 2 else 'NO'}",
        f"SLOPE_LIMITER_FLOW= {arguments['slope_limiter']}",
        "MESH_FILENAME= mesh.su2",
        "MESH_FORMAT= SU2",
        "VOLUME_OUTPUT= SOLUTION, PRIMITIVE",
        "TABULAR_FORMAT= CSV",
        "CONV_FILENAME= history",
        "SOLUTION_FILENAME= flow",
        "VOLUME_FILENAME= flow",
        f"OUTPUT_WRT_FREQ= {output_frequency}",
        "WRT_VOLUME_OVERWRITE= YES",
        f"OUTPUT_FILES= {output_files}",
    ]
    if any(region.get("velocity_profile") for region in inlets):
        configuration.extend(["SPECIFIED_INLET_PROFILE= YES", "INLET_FILENAME= inlet.dat"])
    if adjoint_ready:
        configuration.append("RESTART_FILENAME= flow_restart")
    if turbulence_model != "none":
        configuration.extend(
            [
                f"KIND_TURB_MODEL= {turbulence_model}",
                "SST_OPTIONS= V2003m" if turbulence_model == "SST" else "SA_OPTIONS= NONE",
                f"MARKER_INLET_TURBULENT= ( {', '.join(turbulence_markers)} )",
            ]
        )
        wall_resolution = arguments.get("wall_resolution")
        if wall_resolution and wall_resolution["treatment"] == "standard_wall_function":
            configuration.extend(
                [
                    "MARKER_WALL_FUNCTIONS= ( wall, STANDARD_WALL_FUNCTION )",
                    "WALLMODEL_MINYPLUS= 5.0",
                    "WALLMODEL_MAXITER= 200",
                    "WALLMODEL_RELFAC= 0.5",
                ]
            )
    if transient:
        configuration.extend(
            [
                "TIME_DOMAIN= YES",
                "TIME_MARCHING= DUAL_TIME_STEPPING-1ST_ORDER",
                f"TIME_STEP= {transient['time_step_s']:.16g}",
                f"TIME_ITER= {transient['time_steps']}",
                f"INNER_ITER= {transient['inner_iterations']}",
            ]
        )
    else:
        configuration.extend(["TIME_DOMAIN= NO", f"ITER= {arguments['maximum_iterations']}"])
    config = "\n".join(configuration) + "\n"
    Path("analysis.cfg").write_text(config)
    try:
        process = run_with_preview(
            ["SU2_CFD", "analysis.cfg"],
            arguments=arguments,
            text=True,
            capture_output=True,
            timeout=arguments.get("solver_timeout_seconds", 150),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        stdout = stdout.decode(errors="replace") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr
        Path("solver.log").write_text(
            stdout
            + "\n"
            + stderr
            + f"\nSU2 exceeded {arguments.get('solver_timeout_seconds', 150)} seconds"
        )
        raise
    log = process.stdout + "\n" + process.stderr
    Path("solver.log").write_text(log)
    if process.returncode != 0:
        raise ValueError("SU2 did not complete a valid solution; inspect solver.log")
    history_path = Path("history.csv")
    if transient:
        written_flow_paths = sorted(
            Path(".").glob("flow_*.vtk"),
            key=lambda path: int(path.stem.removeprefix("flow_")),
        )
        if not written_flow_paths:
            raise ValueError("SU2 did not write its transient volume solution")
        flow_path = written_flow_paths[-1]
        if records_all_time_samples:
            if len(written_flow_paths) != transient["time_steps"]:
                raise ValueError(
                    "SU2 did not write one volume solution for every requested time step"
                )
            flow_paths = written_flow_paths
        else:
            flow_paths = [flow_path]
    else:
        flow_paths = []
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
    transient = arguments.get("transient")
    residual_columns = [name for name in history[-1] if name.strip().strip('"').startswith("rms[")]
    if len(residual_columns) != len(residual_fields):
        raise ValueError("SU2 did not report all configured equation residuals")
    step_rows = {}
    for row in history:
        step = next(
            (
                value
                for key, value in row.items()
                if key.strip().strip('"').casefold() == "time_iter"
            ),
            "steady",
        )
        step_rows[step] = row
    step_residuals = [
        {name.strip().strip('"'): float(row[name]) for name in residual_columns}
        for row in step_rows.values()
    ]
    if any(not math.isfinite(value) for row in step_residuals for value in row.values()):
        raise ValueError("SU2 returned nonfinite equation residuals")
    residual_converged = all(value <= target for row in step_residuals for value in row.values())
    verification = arguments.get("verification") or {}
    step_balances = []
    for row in step_rows.values():
        massflows = {}
        for region in inlets + outlets:
            key = next(
                (key for key in row if key.strip().strip('"') == f"Avg_Massflow({region['name']})"),
                None,
            )
            if key is None:
                raise ValueError(f"SU2 did not report mass flow on {region['name']}")
            massflows[region["name"]] = float(row[key])
        balance = balance_evidence(list(massflows.values()), "kg/s", verification)
        # SU2's native marker normal points inward; positive means inflow.
        directions = all(massflows[region["name"]] > 0 for region in inlets) and all(
            massflows[region["name"]] < 0 for region in outlets
        )
        balance.update(
            port_mass_flow_kg_s=massflows, port_directions="pass" if directions else "fail"
        )
        if not directions:
            balance["status"] = "fail"
        step_balances.append(balance)
    conservation = {
        **step_balances[-1],
        "method": "SU2 native marker mass-flow integration; positive into domain",
    }
    conservation["status"] = (
        "pass" if all(item["status"] == "pass" for item in step_balances) else "fail"
    )
    conservation["physical_step_balances"] = step_balances if transient else None
    time_steps_completed = None
    if transient:
        time_key = next(
            (name for name in history[-1] if name.strip().strip('"').casefold() == "time_iter"),
            None,
        )
        if time_key is None:
            raise ValueError("SU2 history is missing transient time iteration identity")
        indexes = {int(float(row[time_key])) for row in history if row.get(time_key, "").strip()}
        time_steps_completed = len(indexes)
        if (
            time_steps_completed != transient["time_steps"]
            or max(indexes, default=-1) - min(indexes, default=0) + 1 != transient["time_steps"]
        ):
            raise ValueError("SU2 stopped before completing all requested physical time steps")
    output = meshio.read(flow_path)
    if not {"Pressure", "Velocity"} <= output.point_data.keys():
        raise ValueError("SU2 volume solution is missing pressure or velocity")
    if len(output.points) == 0 or not np.isfinite(output.points).all():
        raise ValueError("SU2 volume solution contains invalid mesh coordinates")
    unit_by_field = {
        "pressure": "Pa",
        "velocity": "m/s",
        "nutilde": "m²/s",
        "tke": "m²/s²",
        "turbkinenergy": "m²/s²",
        "dissipation": "1/s",
        "omega": "1/s",
        "eddyviscosity": "Pa·s",
    }
    fields = {}
    available = {
        name.casefold().replace("_", "").replace(" ", ""): name for name in output.point_data
    }
    expected_turbulence = {
        "SA": {"nutilde"},
        "SST": {"turbkinenergy", "omega"},
    }.get(arguments["turbulence_model"], set())
    canonical_names = set(available)
    if not expected_turbulence <= canonical_names:
        raise ValueError(
            "SU2 volume solution is missing selected turbulence fields; "
            f"available: {sorted(output.point_data.keys())}"
        )
    for canonical, unit in unit_by_field.items():
        if canonical not in available:
            continue
        name = available[canonical]
        array = np.asarray(output.point_data[name])
        if not np.isfinite(array).all():
            raise ValueError(f"SU2 field {name} contains nonfinite values")
        fields[name] = {
            "unit": unit,
            "components": array.shape[1] if array.ndim > 1 else 1,
            "minimum": np.min(array, axis=0).tolist(),
            "maximum": np.max(array, axis=0).tolist(),
        }
    wall_resolution_evidence = None
    if turbulence_model != "none":
        surface_paths = sorted(
            Path(".").glob("surface*.vtk"),
            key=lambda path: [int(value) for value in re.findall(r"\d+", path.stem)],
        )
        if not surface_paths:
            raise ValueError("SU2 did not produce the requested wall surface fields")
        wall_samples = []
        for index, path in enumerate(surface_paths):
            surface = meshio.read(path)
            y_plus_name = next(
                (
                    name
                    for name in surface.point_data
                    if name.casefold().replace("_", "") == "yplus"
                ),
                None,
            )
            if y_plus_name is None:
                raise ValueError("SU2 wall surface is missing its native Y_Plus field")
            y_plus = np.asarray(surface.point_data[y_plus_name], dtype=float).reshape(-1)
            if not len(y_plus) or not np.isfinite(y_plus).all() or np.any(y_plus < 0):
                raise ValueError("SU2 wall surface returned invalid Y_Plus values")
            # SU2 writes zero at wall-wall intersection vertices, where no unique wall normal
            # exists. Keep their count visible, but evaluate the wall-function band on the
            # positive native samples rather than allowing those measure-zero edges to dominate
            # a low percentile on a coarse surface mesh.
            positive_y_plus = y_plus[y_plus > 0]
            if not len(positive_y_plus):
                raise ValueError("SU2 wall surface contains no positive Y_Plus samples")
            wall_samples.append(
                {
                    "time_step_index": index + 1 if transient else None,
                    "physical_time_s": (index + 1) * transient["time_step_s"]
                    if transient
                    else None,
                    "sample_count": int(len(y_plus)),
                    "zero_y_plus_count": int(len(y_plus) - len(positive_y_plus)),
                    "evaluated_sample_count": int(len(positive_y_plus)),
                    "y_plus": {
                        "minimum": float(np.min(y_plus)),
                        "positive_p05": float(np.quantile(positive_y_plus, 0.05)),
                        "positive_median": float(np.quantile(positive_y_plus, 0.5)),
                        "positive_p95": float(np.quantile(positive_y_plus, 0.95)),
                        "maximum": float(np.max(y_plus)),
                    },
                }
            )
        if transient and len(wall_samples) != transient["time_steps"]:
            raise ValueError("SU2 did not return wall-resolution evidence for every time step")
        criterion = arguments.get("wall_resolution")
        if criterion:
            passing = all(
                (
                    sample["y_plus"]["maximum"] <= criterion["maximum_y_plus"]
                    and (
                        criterion["minimum_y_plus"] is None
                        or sample["y_plus"]["positive_p05"] >= criterion["minimum_y_plus"]
                    )
                )
                for sample in wall_samples
            )
            wall_status = "pass" if passing else "fail"
        else:
            wall_status = "not_evaluated"
        wall_resolution_evidence = {
            "status": wall_status,
            "treatment": criterion["treatment"] if criterion else "not_declared",
            "method": "SU2 native Y_Plus field on no-slip wall surface",
            "criteria": criterion,
            "zero_value_handling": "zero-valued wall-wall intersection vertices are reported and excluded from band statistics",
            "minimum_threshold_statistic": "positive-sample p05",
            "maximum_threshold_statistic": "positive-sample maximum",
            "samples": wall_samples,
            "time_scope": "all completed physical steps" if transient else "steady solution",
        }
    temporal_values = {}
    if transient and any(
        definition.get("time_reduction", "final") in {"minimum", "maximum"}
        for definition in verification.get("quantities", [])
    ):
        tracked = [
            definition
            for definition in verification["quantities"]
            if definition.get("time_reduction", "final") in {"minimum", "maximum"}
        ]
        for definition in tracked:
            temporal_values[definition["name"]] = None
        for index, path in enumerate(flow_paths):
            snapshot = output if path == flow_path else meshio.read(path)
            for definition in tracked:
                value = quantity_value(snapshot.point_data, fields, definition)
                previous = temporal_values[definition["name"]]
                reduction = definition["time_reduction"]
                if previous is None or (
                    value < previous[0] if reduction == "minimum" else value > previous[0]
                ):
                    temporal_values[definition["name"]] = value, index
    meshio.write("results.vtu", output)
    return {
        "solver_completion": "completed",
        "convergence": (
            "time_domain_completed"
            if transient
            else "converged"
            if residual_converged
            else "not_converged"
        ),
        "iterations": len(history),
        "final_log10_pressure_residual": residual,
        "residual_convergence": "converged" if residual_converged else "not_converged",
        "residual_target_log10": target,
        "spatial_order": arguments.get("spatial_order", 2),
        "gradient_method": arguments.get("gradient_method", "GREEN_GAUSS"),
        "solver_timeout_seconds": arguments.get("solver_timeout_seconds", 150),
        "wall_refinement": arguments.get("wall_refinement"),
        "wall_resolution": wall_resolution_evidence,
        "step_final_log10_residuals": step_residuals,
        "conservation": conservation,
        "increment_field_history": [
            {
                "time": (int(path.stem.removeprefix("flow_")) + 1) * transient["time_step_s"],
                "artifact": str(path),
            }
            for path in written_flow_paths
        ]
        if transient
        else [],
        "flow_regime": "transient" if transient else "steady",
        "turbulence_model": arguments["turbulence_model"],
        "time_steps_completed": time_steps_completed,
        "physical_time_s": (
            transient["time_step_s"] * transient["time_steps"] if transient else None
        ),
        "fields": fields,
        "field_recovery": "SU2 finite-volume solution at mesh points",
        **quantity_evidence(
            output.point_data,
            fields,
            verification,
            temporal_values=temporal_values if transient else None,
            temporal_sample_count=len(flow_paths) if transient else 1,
            time_step_s=transient["time_step_s"] if transient else None,
            final_time_step_index=transient["time_steps"] if transient else None,
        ),
    }


def _run_su2(executable, configuration, log_name):
    try:
        process = subprocess.run(
            [executable, configuration],
            text=True,
            capture_output=True,
            timeout=150,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        stdout = stdout.decode(errors="replace") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr
        Path(log_name).write_text(stdout + "\n" + stderr + f"\n{executable} exceeded 150 seconds")
        raise
    log = process.stdout + "\n" + process.stderr
    Path(log_name).write_text(log)
    if process.returncode:
        raise ValueError(f"{executable} failed; inspect {log_name}")
    return log


def _ffd_variables_config(box, variables, values):
    kinds = ", ".join("FFD_CONTROL_POINT" for _ in variables)
    parameters = " ; ".join(
        "( {tag}, {i}, {j}, {k}, {dx:.16g}, {dy:.16g}, {dz:.16g} )".format(
            tag=box["tag"],
            i=variable["control_point"][0],
            j=variable["control_point"][1],
            k=variable["control_point"][2],
            dx=variable["direction"][0],
            dy=variable["direction"][1],
            dz=variable["direction"][2],
        )
        for variable in variables
    )
    displacements = ", ".join(f"{values[item['name']]:.16g}" for item in variables)
    return kinds, parameters, displacements


def _install_ffd_mesh(arguments, box, variables, values):
    markers = ["wall", *(region["name"] for region in arguments["regions"])]
    marker_list = ", ".join(markers)
    corners = ", ".join(f"{component:.16g}" for point in box["corners_m"] for component in point)
    degree = ", ".join(str(value) for value in box["degree"])
    setup = "\n".join(
        [
            "MESH_FILENAME= mesh.su2",
            "MESH_OUT_FILENAME= mesh_ffd.su2",
            "MESH_FORMAT= SU2",
            f"MARKER_CUSTOM= ( {marker_list} )",
            "DV_KIND= FFD_SETTING",
            "DV_MARKER= ( wall )",
            "DV_PARAM= ( 1.0 )",
            f"FFD_DEFINITION= ( {box['tag']}, {corners} )",
            f"FFD_DEGREE= ( {degree} )",
            "FFD_CONTINUITY= 1ST_DERIVATIVE",
            "FFD_ITERATIONS= 500",
            "FFD_TOLERANCE= 1E-8",
        ]
    )
    Path("ffd_setup.cfg").write_text(setup + "\n")
    _run_su2("SU2_DEF", "ffd_setup.cfg", "ffd_setup.log")
    kinds, parameters, displacements = _ffd_variables_config(box, variables, values)
    deformation = "\n".join(
        [
            "MESH_FILENAME= mesh_ffd.su2",
            "MESH_OUT_FILENAME= mesh_design.su2",
            "MESH_FORMAT= SU2",
            f"MARKER_CUSTOM= ( {marker_list} )",
            f"DV_KIND= {kinds}",
            "DV_MARKER= ( ( wall ) )",
            f"DV_PARAM= {parameters}",
            f"DV_VALUE= ( {displacements} )",
            "FFD_CONTINUITY= 1ST_DERIVATIVE",
        ]
    )
    Path("ffd_deform.cfg").write_text(deformation + "\n")
    _run_su2("SU2_DEF", "ffd_deform.cfg", "ffd_deform.log")
    if not Path("mesh_design.su2").is_file():
        raise ValueError("SU2_DEF returned no deformed mesh")
    Path("mesh.su2").write_bytes(Path("mesh_design.su2").read_bytes())
    base = meshio.read("mesh.msh")
    deformed = meshio.read("mesh.su2")
    base_tetra = next((cell.data for cell in base.cells if cell.type == "tetra"), None)
    deformed_tetra = next((cell.data for cell in deformed.cells if cell.type == "tetra"), None)
    if base_tetra is None or deformed_tetra is None or len(base_tetra) != len(deformed_tetra):
        raise ValueError("FFD deformation changed or removed the qualified tetrahedral mesh")
    if not np.array_equal(np.sort(base_tetra, axis=1), np.sort(deformed_tetra, axis=1)):
        raise ValueError("FFD deformation changed mesh connectivity")
    base_points = np.asarray(base.points, dtype=float)
    deformed_points = np.asarray(deformed.points, dtype=float)
    base_det = np.linalg.det(base_points[base_tetra[:, 1:]] - base_points[base_tetra[:, :1]])
    deformed_det = np.linalg.det(
        deformed_points[deformed_tetra[:, 1:]] - deformed_points[deformed_tetra[:, :1]]
    )
    if (
        not np.isfinite(deformed_det).all()
        or np.any(np.abs(deformed_det) <= np.finfo(float).tiny)
        or np.any(np.sign(base_det) != np.sign(deformed_det))
    ):
        raise ValueError("FFD deformation inverted or collapsed tetrahedral cells")
    gmsh.initialize()
    try:
        gmsh.model.add("deformed_quality")
        entity = gmsh.model.addDiscreteEntity(3)
        gmsh.model.mesh.addNodes(
            3, entity, np.arange(1, len(deformed_points) + 1), deformed_points.ravel()
        )
        tags = np.arange(1, len(base_tetra) + 1)
        gmsh.model.mesh.addElementsByType(entity, 4, tags, (base_tetra + 1).ravel())
        quality = gmsh.model.mesh.getElementQualities(tags, "minSICN")
        jacobian = gmsh.model.mesh.getElementQualities(tags, "minDetJac")
        if (
            not np.isfinite(quality).all()
            or not np.isfinite(jacobian).all()
            or min(jacobian) <= 0
            or min(quality) < arguments["minimum_quality"]
        ):
            raise ValueError("Deformed mesh fails the requested signed-quality/Jacobian threshold")
        return {
            "minimum_quality": float(min(quality)),
            "minimum_jacobian_m3": float(min(jacobian)),
        }
    finally:
        gmsh.finalize()


def _last_history_value(path, accepted_names):
    if not path.is_file():
        raise ValueError(f"SU2 did not produce {path.name}")
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError(f"SU2 history {path.name} is empty")
    row = rows[-1]
    values = {
        key.strip().strip('"').casefold(): float(value)
        for key, value in row.items()
        if value is not None and value.strip()
    }
    for expected in accepted_names:
        if expected in values:
            return values[expected]
    raise ValueError(f"SU2 history {path.name} is missing {sorted(accepted_names)}")


_SU2_ADJOINT_FUNCTIONS = {
    "DRAG": ({"cd", "drag"}, "cd"),
    "LIFT": ({"cl", "lift"}, "cl"),
    "SIDEFORCE": ({"csf", "sideforce"}, "csf"),
    "MOMENT_X": ({"cmx", "moment_x"}, "cmx"),
    "MOMENT_Y": ({"cmy", "moment_y"}, "cmy"),
    "MOMENT_Z": ({"cmz", "moment_z"}, "cmz"),
    "FORCE_X": ({"cfx", "force_x"}, "cfx"),
    "FORCE_Y": ({"cfy", "force_y"}, "cfy"),
    "FORCE_Z": ({"cfz", "force_z"}, "cfz"),
}


def _write_deformed_surface_stl(mesh_path):
    mesh = meshio.read(mesh_path)
    triangles = [cell.data for cell in mesh.cells if cell.type == "triangle"]
    if not triangles:
        raise ValueError("The deformed SU2 mesh contains no triangular boundary facets")
    points = np.asarray(mesh.points, dtype=float)
    faces = np.concatenate(triangles).astype(np.int64, copy=False)
    if (
        not np.isfinite(points).all()
        or len(faces) == 0
        or np.any(faces < 0)
        or np.any(faces >= len(points))
    ):
        raise ValueError("The deformed SU2 boundary mesh contains invalid triangle data")
    # SU2 coordinates are meters; STEP/OpenCASCADE's design coordinates are millimeters.
    meshio.write(
        "optimized_surface.stl",
        meshio.Mesh(points=points * 1000.0, cells=[("triangle", faces)]),
        file_format="stl",
    )
    if not Path("optimized_surface.stl").is_file():
        raise ValueError("Could not export the deformed solver boundary as STL")


def solve_fluid_adjoint(arguments, adjoint_arguments):
    values = adjoint_arguments["values"]
    variables = adjoint_arguments["variables"]
    box = adjoint_arguments["ffd_box"]
    objective = adjoint_arguments["objective"]["quantity"]
    constraints = adjoint_arguments.get("constraints", [])
    responses = list(dict.fromkeys([objective, *(item["quantity"] for item in constraints)]))
    unsupported = sorted(set(responses) - _SU2_ADJOINT_FUNCTIONS.keys())
    if unsupported:
        raise ValueError(f"Unsupported SU2 discrete-adjoint coefficients: {unsupported}")
    if set(values) != {variable["name"] for variable in variables}:
        raise ValueError("FFD displacement values do not match the declared variables")
    deformed_quality = _install_ffd_mesh(arguments, box, variables, values)
    compute_gradient = adjoint_arguments.get("compute_gradient", True)
    flow = solve_fluid(arguments, adjoint_ready=compute_gradient, wall_coefficients=True)
    if flow["convergence"] != "converged":
        raise ValueError("SU2 direct flow did not converge; no adjoint gradient is usable")
    coefficient_values = {
        quantity: _last_history_value(Path("history.csv"), _SU2_ADJOINT_FUNCTIONS[quantity][0])
        for quantity in responses
    }
    if not all(math.isfinite(value) for value in coefficient_values.values()):
        raise ValueError("SU2 returned a nonfinite force or moment coefficient")
    result = {
        "objective": {"quantity": objective, "value": coefficient_values[objective], "unit": "1"},
        "quantities": {
            quantity: {"value": value, "unit": "1"}
            for quantity, value in coefficient_values.items()
        },
        "flow": flow,
        "mesh_identity": hashlib.sha256(Path("mesh.su2").read_bytes()).hexdigest(),
        "mesh_quality": "pass",
        "deformed_mesh_quality": deformed_quality,
        "solver_completion": "completed",
        "convergence": "converged",
        "gradients": {},
    }
    if not compute_gradient:
        if adjoint_arguments.get("export_editable_shape"):
            _write_deformed_surface_stl(Path("mesh_design.su2"))
        return result

    direct_restart = Path("flow_restart.dat")
    if not direct_restart.is_file():
        candidates = sorted(Path(".").glob("flow_restart*.dat"))
        if not candidates:
            raise ValueError("SU2 direct run did not return the required flow restart")
        direct_restart = candidates[0]
    Path("solution_flow.dat").write_bytes(direct_restart.read_bytes())

    _, parameters, displacements = _ffd_variables_config(box, variables, values)
    kinds = ", ".join("FFD_CONTROL_POINT" for _ in variables)
    target = arguments.get("residual_target_log10", -8)
    all_gradients = {}
    convergence_by_function = {}
    for quantity in responses:
        suffix = _SU2_ADJOINT_FUNCTIONS[quantity][1]
        adjoint_config_name = f"adjoint_{suffix}.cfg"
        adjoint_log_name = f"adjoint_{suffix}.log"
        history_name = f"history_adjoint_{suffix}"
        for stale in Path(".").glob("restart_adj*"):
            stale.unlink(missing_ok=True)
        configuration = Path("analysis.cfg").read_text().splitlines()
        replaced = {
            "math_problem": "MATH_PROBLEM= DISCRETE_ADJOINT",
            "restart_sol": "RESTART_SOL= NO",
            "solution_filename": "SOLUTION_FILENAME= solution_flow",
            "restart_adj_filename": "RESTART_ADJ_FILENAME= restart_adj",
            "solution_adj_filename": "SOLUTION_ADJ_FILENAME= solution_adj",
            "volume_adj_filename": "VOLUME_ADJ_FILENAME= adjoint",
            "objective_function": f"OBJECTIVE_FUNCTION= {quantity}",
            "conv_filename": f"CONV_FILENAME= {history_name}",
            "conv_field": "CONV_FIELD= ( RMS_ADJ_PRESSURE, RMS_ADJ_VELOCITY-X, RMS_ADJ_VELOCITY-Y, RMS_ADJ_VELOCITY-Z )",
            "output_files": "OUTPUT_FILES= ( RESTART, PARAVIEW_ASCII, CSV )",
        }
        configuration = [
            line
            for line in configuration
            if line.split("=", 1)[0].strip().casefold() not in replaced
        ]
        configuration.extend(replaced.values())
        Path(adjoint_config_name).write_text("\n".join(configuration) + "\n")
        _run_su2("SU2_CFD_AD", adjoint_config_name, adjoint_log_name)
        adjoint_history = Path(history_name + ".csv")
        if not adjoint_history.is_file():
            raise ValueError(f"SU2_CFD_AD did not produce {quantity} convergence history")
        with adjoint_history.open(newline="") as stream:
            adjoint_rows = list(csv.DictReader(stream))
        if not adjoint_rows:
            raise ValueError(f"SU2_CFD_AD returned empty {quantity} convergence history")
        final_adjoint = adjoint_rows[-1]
        adjoint_residuals = {
            key.strip().strip('"'): float(value)
            for key, value in final_adjoint.items()
            if value is not None
            and value.strip()
            and "rms" in key.casefold()
            and any(component in key.casefold() for component in ("a_p", "a_u", "a_v", "a_w"))
        }
        if len(adjoint_residuals) != 4 or any(
            not math.isfinite(value) or value > target for value in adjoint_residuals.values()
        ):
            raise ValueError(
                f"SU2 discrete adjoint for {quantity} did not meet the requested residual target"
            )
        adjoint_restart = Path(f"restart_adj_{suffix}.dat")
        if not adjoint_restart.is_file():
            candidates = sorted(Path(".").glob(f"restart_adj*{suffix}*.dat"))
            if not candidates:
                raise ValueError(f"SU2 discrete-adjoint run returned no {quantity} restart")
            adjoint_restart = candidates[0]
        Path(f"solution_adj_{suffix}.dat").write_bytes(adjoint_restart.read_bytes())

        dot_replaced = {
            "math_problem": "MATH_PROBLEM= DISCRETE_ADJOINT",
            "objective_function": f"OBJECTIVE_FUNCTION= {quantity}",
            "solution_adj_filename": "SOLUTION_ADJ_FILENAME= solution_adj",
            "dv_kind": f"DV_KIND= {kinds}",
            "dv_marker": "DV_MARKER= ( ( wall ) )",
            "dv_param": f"DV_PARAM= {parameters}",
            "dv_value": f"DV_VALUE= ( {displacements} )",
        }
        dot_configuration = [
            line
            for line in Path("analysis.cfg").read_text().splitlines()
            if line.split("=", 1)[0].strip().casefold() not in dot_replaced
        ]
        dot_configuration.extend(dot_replaced.values())
        projection_config_name = f"projection_{suffix}.cfg"
        projection_log_name = f"projection_{suffix}.log"
        Path(projection_config_name).write_text("\n".join(dot_configuration) + "\n")
        dot_log = _run_su2("SU2_DOT_AD", projection_config_name, projection_log_name)
        gradient_file = Path("of_grad")
        if gradient_file.is_file():
            shutil.copyfile(gradient_file, f"of_grad_{suffix}")
        gradient_matches = re.findall(
            rf"Design variable\s+\([^)]*\)\s+number\s+(\d+)\.\s*{re.escape(quantity)} gradient\s*:\s*([-+0-9.eE]+)",
            dot_log,
            flags=re.IGNORECASE,
        )
        if len(gradient_matches) != len(variables):
            raise ValueError(f"SU2_DOT_AD did not return one {quantity} gradient per FFD variable")
        gradient_values = {int(index): float(value) for index, value in gradient_matches}
        if set(gradient_values) != set(range(len(variables))) or not all(
            math.isfinite(value) for value in gradient_values.values()
        ):
            raise ValueError(f"SU2_DOT_AD returned incomplete or nonfinite {quantity} gradients")
        all_gradients[quantity] = {
            variable["name"]: gradient_values[index] for index, variable in enumerate(variables)
        }
        convergence_by_function[quantity] = adjoint_residuals
    result["gradients"] = all_gradients
    result["gradient_source"] = "SU2_CFD_AD + SU2_DOT_AD discrete adjoint"
    result["adjoint_convergence"] = {
        "status": "converged",
        "residual_target_log10": target,
        "final_log10_residuals_by_quantity": convergence_by_function,
    }
    return result


def read_frd(path, count, frames=None):
    """Decode ASCII FRD records; recovery/averaging is performed by CalculiX itself."""
    fields = {}
    component_names = {}
    names = []
    name = None
    rows = {}
    frame_time = None
    for line in path.read_text().splitlines():
        if line.lstrip().startswith("100CL"):
            frame_time = float(line.split()[2])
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
            if not rows:
                raise ValueError("FRD continuation has no preceding node")
            rows[identity].extend(
                float(line[start : start + 12])
                for start in range(13, len(line), 12)
                if line[start : start + 12].strip()
            )
        elif code == " -3" and name:
            if set(rows) != set(range(1, count + 1)):
                raise ValueError("FRD field node coverage differs from the solver mesh")
            data = np.array([rows[index] for index in range(1, count + 1)])
            if not np.isfinite(data).all():
                raise ValueError("Solver returned nonfinite field values")
            if len(names) < data.shape[1]:
                raise ValueError("FRD field is missing component descriptors")
            fields[name] = data
            if frames is not None:
                if frame_time is None or not math.isfinite(frame_time):
                    raise ValueError("FRD field is missing a valid native time identity")
                frames.setdefault(frame_time, {})[name] = data
            component_names[name] = names[: data.shape[1]]
            name = None
    return fields, component_names


def main():
    request = json.loads(Path("request.json").read_text())
    operation_name = request["name"]
    adjoint = operation_name == "optimization.adjoint"
    fluid = operation_name == "analysis.fluid_internal" or adjoint
    arguments = request["arguments"]["analysis"] if adjoint else request["arguments"]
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
        mesh, metadata = mesh_geometry(
            arguments, fluid=fluid, faceted_source=request.get("faceted_source", False)
        )
        result = {
            "backend": "gmsh/su2" if fluid else "gmsh/calculix",
            "gmsh_version": gmsh.__version__,
            "mesh": metadata,
            "execution": "succeeded",
            "mesh_quality": "pass",
            "mesh_adequacy": "not_evaluated",
            "requirement_satisfaction": "not_evaluated",
        }
        mesh_path = Path("mesh.su2" if fluid else "mesh.msh")
        result["mesh_identity"] = hashlib.sha256(mesh_path.read_bytes()).hexdigest()
        if fluid:
            stage = "solving"
            version_file = Path("/opt/su2/version.txt").read_text().splitlines()
            if version_file != [
                "SU2 8.5.0",
                "Source commit: 12eb826f049ef7f67df974dfcb44cf36ee07c0f8",
                "Discrete adjoint: enabled",
            ]:
                raise ValueError("SU2 runtime differs from the pinned qualified source version")
            result["su2_version"] = version_file[0].removeprefix("SU2 ")
            if adjoint and not all(
                Path(f"/opt/su2/bin/{name}").is_file()
                for name in ("SU2_CFD_AD", "SU2_DOT_AD", "SU2_DEF")
            ):
                raise ValueError("SU2 worker image is missing discrete-adjoint executables")
            if adjoint:
                stage = "adjoint"
                result.update(solve_fluid_adjoint(arguments, request["arguments"]))
                result["mesh"].update(result["deformed_mesh_quality"])
            else:
                result.update(solve_fluid(arguments))
        elif operation_name != "mesh.generate":
            result["calculix_version"] = "2.21"
            if uses_hashin(arguments):
                origin = json.loads(Path("/opt/hashin/origin.json").read_text())
                if (
                    origin["commit"] != "a374298d4cc44f2c49b9e2c21a09c05f8721e488"
                    or origin["source_sha256"]
                    != "04d3373ba829b17d55d95d8c463db1f16fd24dc25e9a4759fd9dd944193617c4"
                    or hashlib.sha256(
                        Path("/opt/hashin/umat_hashin3D_f90.f90").read_bytes()
                    ).hexdigest()
                    != origin["source_sha256"]
                ):
                    raise ValueError("Composite material library differs from its pinned source")
                result["composite_material_library"] = origin
            stage = "solving"
            structural = operation_name == "analysis.structural"
            prescriptions, loads = solve(mesh, request["arguments"], structural)
            stage = "parsing"
            verification = arguments.get("verification") or {}
            capture = arguments.get("retain_increment_fields") or any(
                q.get("time_reduction", "final") != "final"
                for q in verification.get("quantities", [])
            )
            frames = {} if capture else None
            fields, component_names = read_frd(Path("analysis.frd"), len(mesh.points), frames)
            if uses_hashin(arguments):
                if "SDV" not in fields or fields["SDV"].shape[1] != 51:
                    raise ValueError("Published composite model did not return all state variables")
                names = [
                    "FIBER_TENSION",
                    "FIBER_COMPRESSION",
                    "MATRIX_TENSION",
                    "MATRIX_COMPRESSION",
                    "INTERLAMINAR_TENSION",
                    "INTERLAMINAR_COMPRESSION",
                ]
                state = fields.pop("SDV")
                component_names.pop("SDV")
                for column, name in enumerate(names):
                    fields["DAMAGE_" + name] = state[:, column : column + 1]
                    component_names["DAMAGE_" + name] = [name]
                for frame in (frames or {}).values():
                    if "SDV" not in frame or frame["SDV"].shape[1] != 51:
                        raise ValueError("Composite history has incomplete state variables")
                    state = frame.pop("SDV")
                    for column, name in enumerate(names):
                        frame["DAMAGE_" + name] = state[:, column : column + 1]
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
                "PE": "1",
                "PEEQ": "1",
            }
            for name in fields:
                if name.startswith("DAMAGE_"):
                    units[name] = "1"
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
                convergence="converged",
                convergence_method="CalculiX completed every requested step/increment without solver errors",
                mechanical_regime="transient"
                if arguments.get("dynamics") or (arguments.get("thermal") or {}).get("transient")
                else "static",
                constitutive_model="explicit ply materials"
                if arguments.get("laminate")
                else (arguments.get("material") or {}).get("kind", "isotropic"),
                nonlinear=arguments.get("nonlinear"),
                increments=json.loads(Path("increments.json").read_text()),
                time_unit="s"
                if arguments.get("nonlinear")
                or arguments.get("dynamics")
                or (arguments.get("thermal") or {}).get("transient")
                else "load_factor",
                laminate=arguments.get("laminate"),
                contact_model="native surface-to-surface normal penalty and declared Coulomb friction"
                if arguments.get("contacts")
                else None,
                thermal_coupling="transient coupled temperature-displacement"
                if (arguments.get("thermal") or {}).get("transient")
                else "steady coupled temperature-displacement"
                if arguments.get("thermal")
                else None,
                fields=summary,
                region_nodal_load_sums=regions,
                nodal_load_convention="equal shares of declared total; not surface traction",
                field_recovery="CalculiX nodal extrapolation/averaging; native integration-point results retained in analysis.dat",
            )
            balance_field = "FORC" if structural else "RFL"
            if balance_field not in fields:
                raise ValueError("CalculiX did not return the required conservation field")
            verification = request["arguments"].get("verification") or {}
            result["conservation"] = balance_evidence(
                fields[balance_field], units[balance_field], verification
            )
            result["conservation"]["method"] = (
                "Global sum of CalculiX nodal force/heat-flow outputs"
            )
            if structural:
                moment = balance_evidence(
                    np.cross(mesh.points, fields["FORC"]), "N·m", verification
                )
                result["conservation"]["moment_balance"] = moment
                if moment["status"] == "fail":
                    result["conservation"]["status"] = "fail"

            if structural and arguments.get("thermal"):
                if "RFL" not in fields or "NDTEMP" not in fields:
                    raise ValueError("Coupled solve missing native temperature/heat-flow fields")
                heat_balance = balance_evidence(fields["RFL"], "W", verification)
                result["conservation"]["heat_balance"] = heat_balance
                if arguments["thermal"].get("transient"):
                    heat_balance["status"] = "not_evaluated"
                    heat_balance["reason"] = (
                        "Transient heat balance requires native stored-energy evidence"
                    )
                if heat_balance["status"] == "fail":
                    result["conservation"]["status"] = "fail"
            if structural and (
                arguments.get("dynamics")
                or (arguments.get("thermal") or {}).get("transient")
                or arguments.get("contacts")
                or (arguments.get("nonlinear") or {}).get("large_deformation")
            ):
                result["conservation"]["status"] = "not_evaluated"
                result["conservation"]["reason"] = (
                    "Static reference-coordinate nodal sums do not certify inertia/contact/deformed-configuration equilibrium"
                )
            temporal_values = {}
            sample_times = sorted(frames or {})
            history = []
            for index, time in enumerate(sample_times):
                frame = frames[time]
                if not required <= frame.keys():
                    raise ValueError("Native field history has incomplete node/field coverage")
                if arguments.get("retain_increment_fields"):
                    Path("increments").mkdir(exist_ok=True)
                    artifact = f"increments/frame_{index:05}.vtu"
                    meshio.write(artifact, meshio.Mesh(mesh.points, mesh.cells, point_data=frame))
                    history.append({"time": time, "artifact": artifact})
                for definition in verification.get("quantities", []):
                    reduction = definition.get("time_reduction", "final")
                    if reduction == "final":
                        continue
                    value = quantity_value(frame, summary, definition)
                    previous = temporal_values.get(definition["name"])
                    if previous is None or (
                        value > previous[0] if reduction == "maximum" else value < previous[0]
                    ):
                        temporal_values[definition["name"]] = (value, index)
            result.update(
                quantity_evidence(
                    fields, summary, verification, temporal_values, len(sample_times) or 1
                )
            )
            if sample_times:
                for name, quantity in result["quantities"].items():
                    index = (
                        temporal_values[name][1]
                        if name in temporal_values
                        else len(sample_times) - 1
                    )
                    quantity.update(
                        native_time=sample_times[index],
                        time_unit=result["time_unit"],
                        retained_time_samples=len(sample_times),
                        time_scope="explicitly retained native increments",
                    )
            result["increment_field_history"] = history
            if result["mechanical_regime"] == "transient":
                result["physical_time_s"] = result["increments"][-1]["time"]
                result["time_steps_completed"] = (
                    arguments["dynamics"]["time_steps"]
                    if (arguments.get("dynamics") or {}).get("integration") == "explicit"
                    else len(result["increments"])
                )
                result["residual_convergence"] = "converged"

        else:
            result["solver_completion"] = "not_run"
        manifest = {
            "python": sys.version,
            "gmsh": gmsh.__version__,
            "meshio": meshio.__version__,
            "numpy": np.__version__,
            "source_sha256": hashlib.sha256(Path("source.step").read_bytes()).hexdigest(),
            "contact_source_sha256": {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(Path(".").glob("source_body_*.step"))
            },
        }
        if fluid:
            manifest["su2"] = "8.5.0"
            manifest["su2_discrete_adjoint"] = "enabled"
            manifest["su2_version_sha256"] = hashlib.sha256(
                Path("/opt/su2/version.txt").read_bytes()
            ).hexdigest()
        else:
            manifest["calculix"] = "2.21"
            executable = shutil.which("ccx")
            if executable is None:
                raise ValueError("CalculiX executable disappeared during analysis")
            manifest["calculix_executable_sha256"] = hashlib.sha256(
                Path(executable).read_bytes()
            ).hexdigest()
            manifest["solver_version_output"] = version.stdout.strip()
        if uses_hashin(arguments):
            manifest["hashin_bridge_sha256"] = hashlib.sha256(
                Path("/opt/hashin/umat_bridge.f90").read_bytes()
            ).hexdigest()
            manifest["hashin_origin_sha256"] = hashlib.sha256(
                Path("/opt/hashin/origin.json").read_bytes()
            ).hexdigest()
        manifest["worker_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        os_packages = Path("/opt/os-packages.txt").read_text()
        Path("os-packages.txt").write_text(os_packages)
        manifest["os_packages_sha256"] = hashlib.sha256(os_packages.encode()).hexdigest()
        Path("runtime.json").write_text(json.dumps(manifest, indent=2))
        result["runtime_identity"] = hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode()
        ).hexdigest()
        Path("report.json").write_text(json.dumps(result, indent=2))
        print(json.dumps({"status": "succeeded", **result}))
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        Path("failure.json").write_text(json.dumps({"stage": stage, "message": str(exc)}))
        print(json.dumps({"status": "failed", "stage": stage, "message": str(exc)}))
        sys.exit(1)


if __name__ == "__main__":
    main()
