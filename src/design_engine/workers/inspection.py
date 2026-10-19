"""PyVista/VTK inspection worker for sections, images and colored result surfaces."""

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np


def main() -> None:
    import pyvista as pv
    import vtk  # type: ignore[import-untyped]  # VTK bindings have no typed package marker.

    request = json.load(sys.stdin)
    if request["name"] == "viewer.result_surface":
        grid = pv.read(request["result_path"])
        if grid.n_cells > 100000 or grid.n_points > 250000 or not np.isfinite(grid.points).all():
            raise ValueError("Result exceeds the native mesh visualization budget")
        surface = grid.extract_surface().triangulate()
        fields = {}
        for name, values in surface.point_data.items():
            data = np.asarray(values)
            if (
                name.startswith("vtk")
                or data.dtype.kind not in "fiu"
                or not np.isfinite(data).all()
            ):
                continue
            fields[name] = {
                "components": 1 if data.ndim == 1 else data.shape[1],
                "values": data.reshape(-1).tolist(),
            }
        print(
            json.dumps(
                {
                    "backend": "pyvista",
                    "coordinate_unit": "m",
                    "positions": surface.points.reshape(-1).tolist(),
                    "triangles": surface.faces.reshape(-1, 4)[:, 1:].reshape(-1).tolist(),
                    "fields": fields,
                },
                allow_nan=False,
            )
        )
        return
    arguments = request["arguments"]
    meshes = []
    triangles = 0
    for item in request["sources"]:
        mesh = pv.read(item["path"]).triangulate()
        triangles += mesh.n_cells
        if triangles > 2_000_000 or not np.isfinite(mesh.points).all():
            raise ValueError("Inspection scene exceeds triangle budget or has invalid coordinates")
        meshes.append((item["object_id"], mesh))
    if request["name"] in {
        "inspection.result_snapshot",
        "inspection.result_overlay",
    }:
        grid = pv.read(request["result_path"])
        if grid.n_cells > 100000 or grid.n_points > 250000 or not np.isfinite(grid.points).all():
            raise ValueError("Analysis field exceeds its qualified mesh budget")
        if request["name"] == "inspection.result_snapshot":
            grid.points = grid.points * 1000  # Existing snapshot camera coordinates are mm.
        values = np.asarray(grid.point_data[arguments["field"]])
        if not np.isfinite(values).all():
            raise ValueError("Analysis field contains invalid values")
        meshes = [(arguments["object_ids"][0], grid)]
    metadata: dict[str, Any] = {
        "backend": "pyvista",
        "pyvista_version": pv.__version__,
        "vtk_version": vtk.vtkVersion.GetVTKVersion(),
        "triangle_count": triangles,
    }
    if request["name"] == "inspection.section":
        plane = arguments["plane"]
        sections = []
        measurements = []
        for object_id, mesh in meshes:
            section = mesh.slice(normal=plane["normal"], origin=plane["origin"])
            length = (
                float(section.compute_cell_sizes(length=True)["Length"].sum())
                if section.n_cells
                else 0.0
            )
            sections.append(section)
            measurements.append(
                {"object_id": object_id, "length_mm": length, "segments": section.n_cells}
            )
        combined = pv.merge(sections, merge_points=False)
        combined.save(request["output_path"])
        metadata.update({"objects": measurements, "empty": combined.n_cells == 0, "plane": plane})
    elif request["name"] == "inspection.result_overlay":
        grid = meshes[0][1]
        field_name = arguments["field"]
        component = arguments["component"]
        raw = np.asarray(grid.point_data[field_name])
        values = raw[:, component] if raw.ndim == 2 else raw
        if values.ndim != 1 or not np.isfinite(values).all():
            raise ValueError("Requested result component is invalid")
        surface = grid.extract_surface().triangulate()
        if surface.n_cells == 0 or surface.n_points == 0:
            raise ValueError("Analysis result has no visible boundary surface")
        surface_values = np.asarray(surface.point_data[field_name])
        surface_values = (
            surface_values[:, component] if surface_values.ndim == 2 else surface_values
        )
        low, high = float(surface_values.min()), float(surface_values.max())
        lookup = vtk.vtkLookupTable()
        lookup.SetNumberOfTableValues(256)
        lookup.SetHueRange(0.667, 0.0)
        lookup.SetSaturationRange(0.85, 0.9)
        lookup.SetValueRange(0.95, 0.95)
        lookup.SetTableRange(low, high if high > low else low + max(abs(low) * 0.01, 1e-12))
        lookup.Build()
        from vtk.util import numpy_support  # type: ignore[import-untyped]  # VTK ships no typing marker.

        scalars = numpy_support.numpy_to_vtk(np.ascontiguousarray(surface_values), deep=True)
        mapped = lookup.MapScalars(scalars, vtk.VTK_COLOR_MODE_MAP_SCALARS, 0)
        colors = numpy_support.vtk_to_numpy(mapped)
        import trimesh

        mesh = trimesh.Trimesh(
            vertices=np.asarray(surface.points),
            faces=np.asarray(surface.faces.reshape(-1, 4)[:, 1:]),
            vertex_colors=colors,
            process=False,
        )
        exported = mesh.export(file_type="glb")
        if not isinstance(exported, bytes):
            raise RuntimeError("Trimesh did not produce a binary field overlay")
        Path(request["output_path"]).write_bytes(exported)
        component_name = request.get("component_name", str(component))
        metadata.update(
            {
                "analysis_execution_id": arguments["analysis_execution_id"],
                "field": field_name,
                "component": component,
                "component_name": component_name,
                "field_unit": request["field_unit"],
                "visible_field_range": [low, high],
                "display_range": list(lookup.GetTableRange()),
                "coordinate_unit": "m",
                "surface_points": int(surface.n_points),
                "surface_triangles": int(surface.n_cells),
            }
        )
    else:
        plotter = pv.Plotter(off_screen=True, window_size=[arguments["width"], arguments["height"]])
        try:
            plotter.set_background(arguments["background"])
            visible = 0
            for _, mesh in meshes:
                if arguments.get("clip_plane"):
                    plane = arguments["clip_plane"]
                    mesh = mesh.clip(normal=plane["normal"], origin=plane["origin"], invert=False)
                if mesh.n_cells:
                    if request["name"] == "inspection.result_snapshot":
                        field_name = arguments["field"]
                        component = arguments["component"]
                        raw = np.asarray(mesh.point_data[field_name])
                        values = raw[:, component] if raw.ndim == 2 else raw
                        low, high = float(values.min()), float(values.max())
                        display_low, display_high = low, high
                        if low == high:
                            padding = max(abs(low) * 0.01, 1e-12)
                            display_low, display_high = low - padding, high + padding
                        plotter.add_mesh(
                            mesh,
                            scalars=field_name,
                            component=component,
                            clim=[display_low, display_high],
                            opacity=arguments["opacity"],
                            show_edges=arguments["show_edges"],
                            scalar_bar_args={
                                "title": f"{field_name}.{request.get('component_name', str(component))} ({request['field_unit']})",
                                "color": "white",
                            },
                        )
                        metadata.update(
                            {
                                "analysis_execution_id": arguments["analysis_execution_id"],
                                "field": field_name,
                                "component": component,
                                "component_name": request.get("component_name", str(component)),
                                "field_unit": request["field_unit"],
                                "visible_field_range": [low, high],
                                "display_range": [display_low, display_high],
                                "coordinate_unit": "mm",
                            }
                        )
                    else:
                        plotter.add_mesh(
                            mesh,
                            color=arguments["color"],
                            opacity=arguments["opacity"],
                            show_edges=arguments["show_edges"],
                        )
                    visible += 1
            plotter.camera_position = [
                arguments["position"],
                arguments["focal_point"],
                arguments["view_up"],
            ]
            plotter.camera.parallel_projection = True
            plotter.camera.parallel_scale = arguments["parallel_scale"]
            plotter.reset_camera_clipping_range()
            plotter.show(screenshot=request["output_path"], auto_close=False)
            window = plotter.render_window
            if window is None:
                raise RuntimeError("VTK closed its render window before producing evidence")
            metadata.update(
                {
                    "render_window": window.GetClassName(),
                    "visible_objects": visible,
                    "camera": {
                        key: arguments[key]
                        for key in (
                            "position",
                            "focal_point",
                            "view_up",
                            "parallel_scale",
                            "width",
                            "height",
                        )
                    },
                }
            )
        finally:
            plotter.close()
    if not Path(request["output_path"]).is_file():
        raise RuntimeError("Inspection worker produced no artifact")
    print(json.dumps(metadata))


if __name__ == "__main__":
    main()
