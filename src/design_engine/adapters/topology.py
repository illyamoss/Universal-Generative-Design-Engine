"""pyMOTO SIMP topology optimization over a voxelized CAD design domain."""

import json
import math
from importlib.metadata import version
from pathlib import Path
from threading import Lock
from typing import Any
from unittest.mock import patch

import numpy as np
import trimesh

from design_engine.analysis_contracts import (
    EngineeringMaterial,
    StructuralArguments,
)
from design_engine.optimization_contracts import TopologyArguments


class TopologyFailure(Exception):
    """The selected topology backend could not produce a valid result."""


class TopologyCancelled(Exception):
    """The owning topology job was cancelled."""


_PYMOTO_IMPORT_LOCK = Lock()


class TriangleMesh:
    """Small duck-typed mesh view expected by pyMOTO's voxelization adapter."""

    def __init__(self, mesh: trimesh.Trimesh) -> None:
        triangles = np.asarray(mesh.triangles, dtype=float)
        self.v0 = triangles[:, 0, :]
        self.v1 = triangles[:, 1, :]
        self.v2 = triangles[:, 2, :]
        self.min_ = np.asarray(mesh.bounds[0], dtype=float)
        self.max_ = np.asarray(mesh.bounds[1], dtype=float)
        self.name = "managed_cad_mesh"


def _isotropic_constants(arguments: StructuralArguments) -> tuple[float, float]:
    if arguments.youngs_modulus_pa is not None and arguments.poisson_ratio is not None:
        return arguments.youngs_modulus_pa, arguments.poisson_ratio
    material = arguments.material
    if isinstance(material, EngineeringMaterial) and material.kind == "isotropic":
        return material.youngs_moduli_pa[0], material.poisson_ratios[0]
    raise TopologyFailure(
        "pyMOTO SIMP currently requires one linear isotropic material with measured E and nu"
    )


def _plane_nodes_and_elements(
    *,
    region: Any,
    region_triangles: np.ndarray,
    active_nodes: np.ndarray,
    active_elements: np.ndarray,
    node_positions: np.ndarray,
    element_positions: np.ndarray,
    origin: np.ndarray,
    size: np.ndarray,
    spacing_m: float,
) -> tuple[np.ndarray, np.ndarray, float]:
    axis = {"x": 0, "y": 1, "z": 2}[region.axis]
    coordinate_m = region.coordinate_mm / 1000.0
    tolerance_m = max(region.tolerance_mm / 1000.0, 1e-9)
    on_plane = np.all(
        np.isclose(region_triangles[:, :, axis], coordinate_m, rtol=0, atol=tolerance_m),
        axis=1,
    )
    if not np.any(on_plane):
        raise TopologyFailure(
            f"Region {region.name!r} does not match a planar face in the tessellated CAD source"
        )

    grid_coordinates = origin[axis] + np.arange(int(size[axis]) + 1) * spacing_m
    distances = np.abs(grid_coordinates - coordinate_m)
    nearest = int(np.argmin(distances))
    snapped_coordinate = float(grid_coordinates[nearest])
    if distances[nearest] > spacing_m * 0.5 + tolerance_m:
        raise TopologyFailure(
            f"Region {region.name!r} is farther than half a voxel from a structural grid plane"
        )
    plane_nodes = active_nodes[
        np.isclose(node_positions[:, axis], snapped_coordinate, rtol=0, atol=spacing_m * 1e-7)
    ]
    plane_elements = active_elements[
        np.abs(element_positions[:, axis] - snapped_coordinate) <= spacing_m * 0.500001
    ]
    if len(plane_nodes) == 0 or len(plane_elements) == 0:
        raise TopologyFailure(f"Region {region.name!r} does not touch any active design voxels")
    return plane_nodes, plane_elements, snapped_coordinate


def run(
    source_stl: Path,
    structural: StructuralArguments,
    arguments: TopologyArguments,
    output_directory: Path,
    *,
    cancelled: Any = None,
) -> dict[str, Any]:
    """Run SIMP with pyMOTO and export its density field and isosurface."""
    try:
        import matplotlib

        use_matplotlib_backend = matplotlib.use

        def use_headless_backend(name: str, force: bool = True) -> None:
            # pyMOTO 2.0.1 forces TkAgg at import; no GUI is used by this worker.
            backend = "Agg" if name.casefold() == "tkagg" else name
            use_matplotlib_backend(backend, force=force)

        with _PYMOTO_IMPORT_LOCK, patch.object(matplotlib, "use", side_effect=use_headless_backend):
            import pymoto as pym  # type: ignore[import-untyped]
        import pyvista as pv
    except ImportError as exc:
        raise TopologyFailure("Install the optimization extra for pyMOTO and VTK support") from exc

    if (
        structural.object_id != arguments.object_id
        or structural.nonlinear is not None
        or structural.dynamics is not None
        or structural.thermal is not None
        or structural.laminate is not None
        or structural.pressures
        or structural.contact_object_ids
        or structural.contacts
        or structural.contact_materials
        or structural.load_amplitude is not None
        or structural.displacement_amplitude is not None
        or any(boundary.amplitude is not None for boundary in structural.displacements)
    ):
        raise TopologyFailure(
            "Topology optimization supports one-object, linear static, force-loaded, isotropic cases only"
        )
    if not structural.forces or any(
        any(value is not None and value != 0 for value in boundary.values_mm)
        for boundary in structural.displacements
    ):
        raise TopologyFailure(
            "Topology optimization requires at least one nodal force and zero prescribed supports"
        )
    youngs_modulus, poisson_ratio = _isotropic_constants(structural)

    mesh = trimesh.load(source_stl, force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0 or not mesh.is_watertight:
        raise TopologyFailure("The managed CAD tessellation must be a closed triangle mesh")
    # trimesh's pinned apply_scale method has no type annotation; it also transforms normals.
    mesh.apply_scale(0.001)  # type: ignore[no-untyped-call]  # Source STL coordinates are mm.
    triangle_mesh = TriangleMesh(mesh)
    spacing_m = arguments.voxel_size_mm / 1000.0
    estimated_size = np.ceil((triangle_mesh.max_ - triangle_mesh.min_) / spacing_m + 2).astype(
        np.int64
    )
    estimated_elements = int(np.prod(estimated_size))
    estimated_nodes = int(np.prod(estimated_size + 1))
    if (
        estimated_elements > structural.maximum_elements
        or estimated_nodes > structural.maximum_nodes
    ):
        raise TopologyFailure(
            "The estimated voxel domain exceeds the structural request's maximum element or node count"
        )
    try:
        domain = pym.VoxelDomain.create_for_mesh(triangle_mesh, h=spacing_m, Nmin=1, Npadding=1)
    except AssertionError as exc:
        # pyMOTO 2.0.1 compares reconstructed floating-point midpoints exactly. Keep its
        # structured domain and voxelization, but bypass that assertion for round-off only.
        size = np.ceil((triangle_mesh.max_ - triangle_mesh.min_) / spacing_m + 2).astype(np.int64)
        origin = (triangle_mesh.max_ + triangle_mesh.min_ - size * spacing_m) / 2
        if not np.all(triangle_mesh.min_ >= origin) or not np.all(
            triangle_mesh.max_ <= origin + size * spacing_m
        ):
            raise TopologyFailure(
                "pyMOTO could not fit the CAD mesh into its voxel domain"
            ) from exc
        domain = pym.VoxelDomain(
            int(size[0]),
            int(size[1]),
            int(size[2]),
            unitx=spacing_m,
            unity=spacing_m,
            unitz=spacing_m,
        )
        domain.origin = origin
    if domain.dim != 3:
        raise TopologyFailure("SIMP topology optimization requires a three-dimensional CAD solid")
    if domain.nel > structural.maximum_elements or domain.nnodes > structural.maximum_nodes:
        raise TopologyFailure(
            "The voxel domain exceeds the structural request's maximum element or node count"
        )
    active_elements = np.asarray(domain.voxelize(triangle_mesh), dtype=np.int64)
    if len(active_elements) == 0:
        raise TopologyFailure("CAD voxelization returned an empty design domain")
    active_mask = np.zeros(domain.nel, dtype=bool)
    active_mask[active_elements] = True
    active_nodes = np.unique(domain.conn[active_elements])
    node_positions = domain.get_node_position(active_nodes).T
    element_positions = domain.get_element_position(active_elements).T
    region_triangles = np.asarray(mesh.triangles, dtype=float)
    regions = {region.name.casefold(): region for region in structural.regions}
    prescribed_dofs: list[int] = []
    required_solid: set[int] = set()
    for boundary in structural.displacements:
        region = regions.get(boundary.region.casefold())
        if region is None:
            raise TopologyFailure(f"Support references unknown region {boundary.region!r}")
        nodes, elements, _ = _plane_nodes_and_elements(
            region=region,
            region_triangles=region_triangles,
            active_nodes=active_nodes,
            active_elements=active_elements,
            node_positions=node_positions,
            element_positions=element_positions,
            origin=domain.origin,
            size=domain.size,
            spacing_m=spacing_m,
        )
        components = [index for index, value in enumerate(boundary.values_mm) if value is not None]
        prescribed_dofs.extend(domain.get_dofnumber(nodes, np.asarray(components), ndof=3).ravel())
        required_solid.update(int(index) for index in elements)

    force_vector = np.zeros(domain.nnodes * 3, dtype=float)
    total_force = np.zeros(3, dtype=float)
    for force in structural.forces:
        region = regions.get(force.region.casefold())
        if region is None:
            raise TopologyFailure(f"Load references unknown region {force.region!r}")
        nodes, elements, _ = _plane_nodes_and_elements(
            region=region,
            region_triangles=region_triangles,
            active_nodes=active_nodes,
            active_elements=active_elements,
            node_positions=node_positions,
            element_positions=element_positions,
            origin=domain.origin,
            size=domain.size,
            spacing_m=spacing_m,
        )
        force_values = np.asarray(force.total_n, dtype=float)
        if not np.any(force_values):
            raise TopologyFailure(f"Load {force.region!r} has zero resultant force")
        for component, value in enumerate(force_values):
            force_vector[domain.get_dofnumber(nodes, component, ndof=3)] += value / len(nodes)
        total_force += force_values
        required_solid.update(int(index) for index in elements)
    if not np.any(total_force):
        raise TopologyFailure("Applied nodal forces cancel to a zero global resultant")

    fixed_dofs = np.unique(np.asarray(prescribed_dofs, dtype=np.int64))
    rigid_modes = domain.get_rigid_body_modes()
    if len(fixed_dofs) == 0 or np.linalg.matrix_rank(rigid_modes[fixed_dofs]) < 6:
        raise TopologyFailure("Zero prescribed supports do not restrain all six rigid body modes")
    required_elements = np.asarray(sorted(required_solid), dtype=np.int64)
    minimum_solid_fraction = len(required_elements) / len(active_elements)
    if minimum_solid_fraction >= arguments.volume_fraction:
        raise TopologyFailure(
            "The requested volume fraction is below the solid support/load region volume"
        )

    initial = np.zeros(domain.nel, dtype=float)
    free_elements = len(active_elements) - len(required_elements)
    initial[active_elements] = (
        arguments.volume_fraction * len(active_elements) - len(required_elements)
    ) / free_elements
    initial[required_elements] = 1.0
    density = pym.Signal("relative_density", state=initial, min=0.0, max=1.0)
    with pym.Network() as network:
        masked_input = pym.SetValue(np.flatnonzero(~active_mask), 0.0)(density)
        filtered = pym.DensityFilter(domain, radius=arguments.filter_radius_elements)(masked_input)
        filtered = pym.SetValue(np.flatnonzero(~active_mask), 0.0)(filtered)
        filtered = pym.SetValue(required_elements, 1.0)(filtered)
        elastic_scale = pym.MathExpression("0.001 + 0.999 * inp0**3")(filtered)
        stiffness = pym.AssembleStiffness(
            domain,
            e_modulus=youngs_modulus,
            poisson_ratio=poisson_ratio,
            bc=fixed_dofs,
        )(elastic_scale)
        displacement = pym.LinSolve(positive_definite=True)(stiffness, force_vector)
        compliance = pym.EinSum("i,i->")(displacement, force_vector)
        total_density = pym.EinSum("i->")(filtered)
        volume_constraint = pym.MathExpression(
            f"inp0 / {arguments.volume_fraction * len(active_elements):.17g} - 1"
        )(total_density)

    optimizer = pym.MMA(
        density,
        [compliance, volume_constraint],
        function=network,
        xmin=0.0,
        xmax=1.0,
        verbosity=0,
    )
    converged = False
    previous_objective: float | None = None
    iteration_count = 0
    for iteration in range(1, arguments.max_iterations + 1):
        iteration_count = iteration
        if cancelled is not None and cancelled():
            raise TopologyCancelled("Topology optimization job cancelled")
        previous_design = optimizer.x.copy()
        previous_objective = float(optimizer.calculate_g()[0])
        updated, _responses, _sensitivities = optimizer.step()
        updated = np.asarray(updated, dtype=float)
        updated[~active_mask] = 0.0
        updated[required_elements] = 1.0
        optimizer.x = updated
        optimizer.iter += 1
        current_responses = optimizer.calculate_g()
        change_x = float(np.linalg.norm(updated - previous_design) / math.sqrt(domain.nel))
        change_f = abs(float(current_responses[0]) - previous_objective) / max(
            abs(float(current_responses[0])), 1e-12
        )
        if change_x <= arguments.relative_tolerance and change_f <= arguments.relative_tolerance:
            converged = True
            break

    if cancelled is not None and cancelled():
        raise TopologyCancelled("Topology optimization job cancelled")
    network.response()
    densities = np.asarray(filtered.state, dtype=float).copy()
    densities[~active_mask] = 0.0
    densities[required_elements] = 1.0
    if not np.isfinite(densities).all() or np.any(densities < 0) or np.any(densities > 1):
        raise TopologyFailure("pyMOTO returned invalid element densities")
    achieved_volume_fraction = float(np.sum(densities[active_elements]) / len(active_elements))
    if achieved_volume_fraction > arguments.volume_fraction * 1.01:
        raise TopologyFailure(
            "pyMOTO exceeded the requested material volume fraction "
            f"by more than 1% ({achieved_volume_fraction:.4f} > "
            f"{arguments.volume_fraction:.4f})"
        )
    compliance_value = float(compliance.state)
    if not math.isfinite(compliance_value) or compliance_value <= 0:
        raise TopologyFailure("pyMOTO returned invalid structural compliance")

    output_directory.mkdir(parents=True, exist_ok=True)
    density_path = output_directory / "topology_density.vti"
    domain.write_to_vti({"relative_density": densities}, str(density_path), scale=1000.0)
    grid_size = tuple(int(value) for value in domain.size)
    image = pv.ImageData(
        dimensions=tuple(value + 1 for value in grid_size),
        spacing=(spacing_m * 1000,) * 3,
        origin=tuple(float(value * 1000) for value in domain.origin),
    )
    image.cell_data["relative_density"] = densities
    surface = image.cell_data_to_point_data().contour(
        [arguments.iso_density], scalars="relative_density"
    )
    if surface.n_cells == 0 or surface.n_points == 0:
        raise TopologyFailure("VTK could not extract a surface from the optimized density field")
    surface_path = output_directory / "topology_surface.stl"
    surface.save(surface_path, binary=True)

    metadata = {
        "backend": "pyMOTO",
        "backend_version": version("pymoto"),
        "algorithm": "SIMP compliance minimization with MMA and a density filter",
        "iterations": iteration_count,
        "converged": converged,
        "objective": "linear-elastic compliance",
        "compliance_j": compliance_value,
        "target_volume_fraction": arguments.volume_fraction,
        "achieved_volume_fraction": achieved_volume_fraction,
        "iso_density": arguments.iso_density,
        "voxel_size_mm": arguments.voxel_size_mm,
        "filter_radius_elements": arguments.filter_radius_elements,
        "grid_size": grid_size,
        "element_count": int(domain.nel),
        "active_design_elements": int(len(active_elements)),
        "node_count": int(domain.nnodes),
        "material": {"youngs_modulus_pa": youngs_modulus, "poisson_ratio": poisson_ratio},
        "structural_adequacy": "not_evaluated; reanalyze the exported shape with mesh refinement",
        "manufacturing_adequacy": "not_evaluated",
        "artifacts": {
            "density_field": density_path.name,
            "threshold_surface": surface_path.name,
        },
    }
    (output_directory / "topology_metrics.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    return metadata
