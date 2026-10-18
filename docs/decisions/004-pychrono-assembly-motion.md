# 004 — Project Chrono for assembly motion

**Decision:** Use PyChrono 10.0.0 in its own Python 3.12.15 conda-forge environment for
closed-loop rigid-body constraints and dynamics. Keep OpenCASCADE authoritative for CAD
mass properties, part transforms and exact B-Rep collision queries at each declared motion
sample.

**Reason:** The prescribed CAD assembly tree provides deterministic initial poses but does
not solve closed-loop mechanisms or dynamics. Project Chrono supplies established
multibody constraints, speed motors, integration and sparse direct solvers; it also
provides an official four-bar linkage example. This delegates the missing algorithm to a
maintained library and keeps native objects inside isolated worker processes.

**Scope:** The current path supports rigid CAD parts, uniform per-part density, gravity,
constant revolute/slider speed drives, fixed/revolute/slider/spherical joints and exact B-Rep
clearance/intersection checks at the reported motion samples. Collision queries do not
feed contact forces back into the simulation. No continuous-collision, inter-sample
collision-freedom or flexible-body guarantee is made. Constraint residuals are included in
the returned evidence and must satisfy declared numerical tolerances for an accepted run.

**Qualification:** The real-library four-bar integration fixture runs in CI with pinned
OpenCASCADE and PyChrono environments. PyChrono is not added to the application environment
or lockfile; it remains an isolated native worker dependency. Chrono's official four-bar
tutorial identifies its example code as BSD-3-Clause licensed, compatible with this
integration: [Chrono four-bar tutorial](https://api.chrono.projectchrono.org/tutorial_demo_fourbar.html).
