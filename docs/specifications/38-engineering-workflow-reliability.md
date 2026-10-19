# Engineering workflow reliability

Contract additions · 2026-10-19. Refines specs 02, 16, 18, 21, 26, 27 and 28.
Established libraries retain geometry, dynamics and numerical responsibilities.

## Runtime readiness

`engine_get_runtime_status` and `GET /api/runtime` report Docker discovery, daemon
availability, cached base solver image identity, Redis ping and analysis-queue workers.
Capability discovery attaches `runtime_readiness` to operations using the analysis image.
Stopped services do not erase historical algorithm qualification; qualification does not
imply that a service is running. Topology does not inherit an unrelated Docker requirement.
The optional composite image still requires separate provisioning and qualification.

`UGDE_DOCKER` overrides discovery; otherwise PATH and standard macOS Docker installation
locations are checked. The adapter uses the resolved executable for running and cleaning
up its containers. No automatic package install, image download or substitute solver occurs.
The native runtime remains offline with existing resource limits and `--pull never`.

`./start.sh --analysis` checks the image, starts/prepares the pinned persistent local Redis
container and starts Celery with the API/viewer. `--workers` runs only the worker for an
existing server. A custom configured broker is checked, not created/replaced. Redis remains
running after launcher exit to preserve queue state; the launcher stops its own application
processes. Existing listeners are never terminated by startup.

## Assembly motion

Native motors now use child-relative-to-parent coordinates so positive speeds agree with
prescribed assembly coordinates. Finite joint stops use Chrono's BB variational-inequality
solver (2,000 iterations, tolerance 1e-12); bilateral-only systems retain SparseQR. Finite
revolute intervals are centered on the monotone quaternion half-angle branch through native
marker frames, preserving the initial physical coordinate.

Revolute intervals spanning at least 360 degrees permit every periodic orientation and do
not create angular stops. They do not model multi-turn hard stops. Prescribed drive travel
retains its admission bounds. Reports identify solver and limit convention. Existing
constraint acceptance tolerances remain unchanged. Qualification includes a full positive
revolution of an 80/25/70/60 mm four-bar, independent pivot/angle checks, and a finite-stop
case with a nonzero starting coordinate; tiny-angle motion alone is insufficient.

OpenCASCADE intersection volumes within [-1e-6, 0] mm³ normalize to zero under the existing
contact-volume tolerance. Larger negative or nonfinite results still fail. Native bounding
boxes reject pair/samples only when they prove both no clearance violation and no improvement
of the already measured trajectory minimum. Remaining pairs use exact distance and Boolean
intersection as needed. Coverage includes every pair/sample, with bounds rejections counted
separately. No inter-sample collision freedom or collision response is inferred.

## Parameter replay

There is no fixed modeling-operation count ceiling. Full suffix replay has a 300-second
elapsed budget, checked before and after each operation; native per-operation watchdogs
remain. Budget failure publishes no rebuilt outputs and preserves the accepted revision.
Stable IDs, source artifacts, groups, metadata and history remain intact. Creation of an
instance, detachment and downstream Boolean use replay in sequence, so the regenerated
subtraction copy follows its definition. No feature graph or new execution framework is added.

## CAD meshes and manufacturing

Only on derived CAD STL, Trimesh removes zero-height degenerate triangles and unused vertices
before manufacturing/export checks. Counts are recorded per object. No holes are filled,
seams bridged, surfaces smoothed or source B-Reps changed. Genuine boundaries still fail.

CNC screening evaluates centered end-contact and outward tangent flank-contact cylindrical
cutter placements along declared axes. Perpendicular surface normals are not automatically
inaccessible. Trimesh owns containment/ray queries. Both placements count against the existing
250,000-ray scene budget. This remains a discrete geometric screen, not CAM, stock removal,
holder/fixture validation or machine simulation.

Profiles permit up to 100,000 face-centroid samples (default 2,048), subject to CNC's separate
ray budget. Wall results identify minimum face/point and up to 1,000 undersize face indices.
All-centroid coverage remains discrete, not a continuous analytic minimum. Real undersize
and unsupported overhang still fail.

## Round passages and separate coplanar boundaries

`geometry.cad_sweep` accepts exactly one of polygon `profile` or positive `profile_radius`
in mm. The latter uses an OpenCASCADE analytic circle and existing native pipe-shell builder.
The path/frame, STEP validation, replay and preview contracts remain unchanged. A quarter-
torus reference independently checks volume/bounds. Existing polygons are not silently changed.

Analysis regions optionally add `center_mm` and `center_tolerance_mm` (default 0.01 mm) to
filter native Gmsh face centroids in addition to the existing plane filter. Plane tolerance
is separate. This distinguishes coplanar outlets without unstable face indices; expected
counts and overlap rejection remain enforced. The explicit center tolerance accounts for
native face-integration differences. Mesh failures retain measured minSICN, minimum Jacobian
and the required quality threshold. Thresholds and physical assumptions never change silently.
