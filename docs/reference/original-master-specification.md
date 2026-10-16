# MASTER TECHNICAL SPECIFICATION: Universal Generative Design Engine (MCP Core + Vision Loop + Orbital Viewer)

This document is the definitive, production-ready technical specification for the Universal Generative Design Engine. It unifies core volumetric mathematics, procedural precision tools, adjoint-based multi-physics solvers, mechanical assembly hierarchies, an **agentic multimodal vision feedback loop**, and an MCP-driven architecture backed by a headless Three.js WebGL2 orbital viewer.

---

## 1. System Topology & Core Component Stack

```
                     ┌────────────────────────────────────────────────────────┐
                     │            MULTIMODAL LLM AGENT / MCP CLIENT           │
                     │          (Sends Prompts ──> Receives Data & Images)    │
                     └───────────────┬────────────────────────┬───────────────┘
                                     │                        │
             JSON-RPC Tool Calls (MCP)│                        │ Base64 PNG Vision Snapshots
                                     ▼                        │ (Multimodal Feedback)
                     ┌────────────────────────────────────────┴───────────────┐
                     │          1. FastAPI & MCP Server Wrapper               │
                     │  • State & Assembly Tree Management                    │
                     │  • Celery / Redis Background Task Dispatcher           │
                     └──────┬────────────────┬──────────────┬─────────────────┘
                            │                │              │
         ┌──────────────────┘                │              └──────────────────┐
         ▼                                   ▼                                 ▼
┌─────────────────────────┐       ┌─────────────────────┐          ┌───────────────────────┐
│ 2. Volumetric Core      │       │ 3. Procedural &     │          │ 4. Simulation & MDO   │
│ • OpenVDB (Sparse SDF)  │       │    Assembly Engine  │          │ • OpenMDAO (Adjoint)  │
│ • Manifold C++ (Mesh)   │       │ • OpenCASCADE/Spline│          │ • CalculiX (FEA)      │
│ • Mathematical Booleans │       │ • Kinematic Joints  │          │ • SU2 (CFD)           │
└──────────┬──────────────┘       └──────────┬──────────┘          └──────────┬────────────┘
           │                                 │                                │
           └───────────────────┬─────────────┴────────────────────────────────┘
                               │
                               ▼
                     ┌──────────────────────────────────────────────┐
                     │          5. Manufacturing & Export           │
                     │ • Targeted NURBS & STEP Compiler             │
                     │ • DFMA / Overhang Filter Engine              │
                     └──────┬───────────────────────────────┬───────┘
                            │                               │
 Binary .GLB / Vertex Attributes│                               │ Offscreen PyVista Render
                            ▼                               ▼
     ┌──────────────────────────────┐       ┌───────────────────────────────┐
     │ 6. Three.js Client Viewer    │       │ 7. PyVista Headless Vision    │
     │  • WebGL2 Orbital Camera     │       │  • Server-side VTK Plotter    │
     │  • GPU Stress Heatmap Shader │       │  • Feeds PNG Back to LLM      │
     └──────────────────────────────┘       └───────────────────────────────┘

```

---

## 2. Core Technology Stack & Libraries

| Layer | Primary Technology | Purpose |
| --- | --- | --- |
| **Volumetric Kernel** | OpenVDB (`pyopenvdb`) | Infinite sparse voxel grids managing implicit mathematical signed distance fields. |
| **Topology Engine** | Manifold (`pymanifold`) | High-speed, guaranteed watertight mesh extraction and robust boolean shells. |
| **Parametric / Sweep Engine** | OpenCASCADE (`pythonocc-core`) | B-spline evaluation, sweeps, lofts, and precision boundary mapping. |
| **Simulation Backends** | CalculiX (FEA) / SU2 (CFD) | Structural stress, thermal expansion, and compressible/incompressible fluid solvers. |
| **Optimization Graph** | OpenMDAO (Python) | NASA-developed MDO framework for adjoint gradient evaluations across design spaces. |
| **Vision Feedback Loop** | PyVista / VTK (Python) | Headless offscreen server-side 3D rendering to stream PNG snapshots back to the LLM. |
| **Control Protocol** | Model Context Protocol (MCP) | JSON-RPC server exposing deterministic geometric, procedural, and simulation tools. |
| **Headless Viewport** | Three.js / WebGL2 | Standalone client rendering binary GLB streams with custom stress-mapping shaders and orbital camera controls. |

---

## 3. Comprehensive MCP Tool Schema (JSON-RPC Server API)

The engine runs as a stateless, deterministic MCP server. External LLM agents control the engine entirely via structured JSON-RPC tool calls.

### A. Spatial Foundations & Primitives

* `engine_initialize_workspace`: Sets up domain bounds and voxel resolution.
* `engine_generate_primitive`: Inserts mathematical implicit primitives (box, sphere, cylinder, torus, cone, gyroid lattice block).

### B. Precision Sweeps, Lofts, & Extrusions

* `engine_sweep_profile`: Sweeps a 2D closed profile along a 3D B-spline path with variable scale, twist, and rotation.
* `engine_loft_sections`: Blends multiple cross-sectional shapes across sequential coordinate planes.

### C. Arrays & High-Precision Patterns

* `engine_generate_array_linear`: Repeats geometry along a vector axis with exact spacing and count.
* `engine_generate_array_polar`: Rotates and repeats geometry radially around an axis (e.g., bolt circles, cooling fins).

### D. Booleans & Organic Blending

* `engine_execute_boolean`: Unions, differences, and intersections via mathematical array evaluations ($\min, \max$).
* `engine_execute_smooth_blend`: Applies exponential soft minimums with variable sharpness coefficients ($k$) to organically merge mechanical features without tearing.

### E. Micro-Features, Tolerances, & Shells

* `engine_apply_fillet_chamfer`: Programmatically rounds or bevels sharp edges with exact millimeter radii.
* `engine_insert_fastener_pocket`: Cuts exact ISO/ANSI-compliant counterbores, countersinks, and hex-nut traps (e.g., M4 socket head cap screw pocket with clearance tolerances).
* `engine_apply_shell_hollow`: Converts a solid volume into a thin-walled shell of specified thickness.
* `engine_apply_lattice`: Fills a designated volume with TPMS structures (Gyroid, Schwarz P, Diamond) with variable density gradients.

### F. Assemblies & Kinematic Hierarchies

* `engine_create_assembly`: Initializes a root assembly container to group multiple distinct component IDs.
* `engine_define_joint`: Establishes mechanical joints between parts (revolute/hinge, slider, ball joint, rigid fixed) with defined motion limits.
* `engine_check_interference`: Runs real-time collision and clearance detection across assembly components during simulated movement.

### G. Physics, Materials, & Optimization

* `engine_assign_material`: Injects isotropic matrices (metals/polymers) or anisotropic configurations (carbon fiber laminate stacking sequences).
* `engine_run_async_simulation`: Dispatches background FEA/CFD solver jobs (`CalculiX`/`SU2`).
* `engine_run_adjoint_optimization`: Evaluates gradient sensitivities (`OpenMDAO`) to strip dead weight and reinforce high-stress zones.

### H. Multimodal Vision Feedback

* `engine_render_snapshot`: Renders the current VDB/mesh state offscreen from specified camera angles (azimuth, elevation, distance), returning a base64-encoded PNG image directly to the LLM’s vision encoder for self-correction.

### I. Manufacturing & Export

* `engine_validate_manufacturing`: Runs automated DFMA checks (overhang angles $>45^\circ$, wall thickness limits, and CNC tool clearance radii).
* `engine_export_geometry`: Compiles state into binary `.GLB` (viewport/3D printing) or targeted `.STEP` files using OpenCASCADE mating face stitching.

---

## 4. Mathematical & Algorithmic Specifications

### A. Implicit Volumetric Space & Booleans

Every point in space satisfies $f(\mathbf{x}) = d$, where $d$ is the shortest Euclidean distance to the object boundary ($d < 0$ inside, $d > 0$ outside, $d = 0$ skin).

* **Union:** $\text{Union}(A, B) = \min(A, B)$
* **Intersection:** $\text{Intersection}(A, B) = \max(A, B)$
* **Difference:** $\text{Difference}(A, B) = \max(A, -B)$
* **Organic Soft Minimum (Blending):**

$$\min_{\text{soft}}(A,B) = -\frac{1}{k}\ln\left(e^{-kA} + e^{-kB}\right)$$



where $k$ is the user-controlled sharpness scaling coefficient.

### B. Adjoint Optimization Method (OpenMDAO + SU2/CalculiX)

Instead of finite differences (perturbing parameters individually), design gradients are computed in a single pass using adjoint sensitivities:


$$\frac{df}{dx} = \frac{\partial f}{\partial x} - \psi^T \frac{\partial R}{\partial x}$$


where $\psi$ is the adjoint vector solved via linear system $\left[\frac{\partial R}{\partial u}\right]^T \psi = \left[\frac{\partial f}{\partial u}\right]^T$.

### C. Targeted NURBS Stitching (Solving the Quilt Problem)

To prevent micro-patch fragmentation, OpenCASCADE B-Rep offset conversion (`BRepOffsetAPI`) is executed *exclusively* on user-designated functional interface boundaries (bearing journals, threaded holes, and flat mounting pads). Organic and generative structures remain high-performance voxel/polygon meshes exported via Manifold C++.

---

## 5. Multimodal Vision Loop Pipeline (PyVista Implementation)

```python
import pyvista as pv
import base64
import io
from PIL import Image

def execute_render_snapshot(mesh_file_path: str, azimuth: float = 45, elevation: float = 30) -> str:
    # Initialize headless offscreen VTK plotter
    plotter = pv.Plotter(off_screen=True, window_size=[1024, 1024])

    # Load binary geometry stream (.GLB / .STL)
    mesh = pv.read(mesh_file_path)

    # Apply clean PBR-style industrial shader appearance
    plotter.add_mesh(mesh, color="white", specular=0.6, ambient=0.2, smooth_shading=True)
    plotter.camera_position = 'iso'
    plotter.camera.azimuth = azimuth
    plotter.camera.elevation = elevation

    # Capture buffer to memory
    image_bytes = plotter.screenshot(return_img=True)
    plotter.close()

    # Convert array to base64 PNG string for MCP multimodal ingestion
    img = Image.fromarray(image_bytes)
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode("utf-8")

```

---

## 6. Headless Three.js Orbital Viewer & Data Pipeline

* **Zero UI Bloat:** The client interface consists solely of a full-screen WebGL2 / Three.js canvas featuring an active orbital camera controller (trackball/orbit controls enabling smooth rotation, pan, and zoom around the generated 3D design).
* **Binary Streaming Pipeline:** The Python backend compiles modified voxel structures into binary `.GLB` containers containing custom vertex attribute arrays (`aStressIntensity`).
* **GPU Shading:** Client shaders dynamically map stress values from cool blue (safe structural zones) to hot crimson (critical yield thresholds) directly on the client GPU, maintaining a seamless 60 FPS frame rate.

```glsl
// WebGL2 Vertex Shader - Real-Time Stress Mapping
#version 300 es
in vec3 position;
in float aStressIntensity; // Raw stress tensors from backend pipeline
uniform mat4 modelViewMatrix;
uniform mat4 projectionMatrix;
out float vStress;

void main() {
    vStress = aStressIntensity;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}

// WebGL2 Fragment Shader - Real-Time Stress Mapping
#version 300 es
precision highp float;
in float vStress;
out vec4 fragColor;

void main() {
    vec3 safeColor = vec3(0.0, 0.2, 0.8);    // Cool blue (0.0 stress)
    vec3 dangerColor = vec3(0.9, 0.0, 0.1); // Hot crimson (yield threshold)
    vec3 finalColor = mix(safeColor, dangerColor, clamp(vStress, 0.0, 1.0));
    fragColor = vec4(finalColor, 1.0);
}

```

---

## 7. Engineering Implementation Roadmap

1. **Phase 1 (Core VDB + Manifold Engine):** Set up Python bindings for OpenVDB and Manifold C++. Implement sparse voxel grids, implicit primitives, and un-crashable mathematical boolean arrays.
2. **Phase 2 (Procedural & Assembly Layers):** Integrate OpenCASCADE (`pythonocc-core`) for B-spline sweeps, lofts, polar/linear arrays, and kinematic assembly tree structures.
3. **Phase 3 (Vision Feedback Integration):** Wire up PyVista headless offscreen rendering to generate base64 snapshots for the MCP server response payload.
4. **Phase 4 (MCP JSON-RPC Server):** Wrap all geometric, procedural, simulation, and vision functions in a stateless FastAPI-backed MCP server.
5. **Phase 5 (Async Physics Integration):** Containerize CalculiX and SU2, connecting them to a Celery/Redis background task queue for non-blocking structural and fluid validation.
6. **Phase 6 (Headless Three.js Orbital Viewer):** Construct the minimal WebGL2 client capable of connecting to the MCP backend, streaming binary GLB assets, and rendering real-time stress shaders with full orbital camera controls.
