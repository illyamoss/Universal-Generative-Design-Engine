"""PyVista/VTK section and offscreen image worker, using canonical mm triangles."""

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np


def main() -> None:
    import pyvista as pv
    import vtk  # type: ignore[import-untyped]  # VTK bindings have no typed package marker.

    request = json.load(sys.stdin)
    arguments = request["arguments"]
    meshes = []
    triangles = 0
    for item in request["sources"]:
        mesh = pv.read(item["path"]).triangulate()
        triangles += mesh.n_cells
        if triangles > 2_000_000 or not np.isfinite(mesh.points).all():
            raise ValueError("Inspection scene exceeds triangle budget or has invalid coordinates")
        meshes.append((item["object_id"], mesh))
    if request["name"] == "inspection.result_snapshot":
        grid = pv.read(request["result_path"])
        if grid.n_cells > 100000 or grid.n_points > 250000 or not np.isfinite(grid.points).all():
            raise ValueError("Analysis field exceeds its qualified mesh budget")
        grid.points = (
            grid.points * 1000
        )  # Coordinates only; solver-returned field values retain SI units.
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
