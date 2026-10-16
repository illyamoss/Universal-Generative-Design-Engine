# 09 — OpenCASCADE worker qualification

Status: accepted qualification slice v1. `pythonocc-core` 8.0.1.2 with OpenCASCADE 8.0.1 and Python 3.14.8 passed the real B-Rep validity, analytic measurement and STEP round-trip probe in an isolated macOS ARM64 worker. No public CAD operation is registered yet.

## Goal

Qualify the pinned `pythonocc-core` and OpenCASCADE runtime with a small real B-Rep creation, validity, measurement and STEP round-trip check. The native kernel stays outside the application `.venv`.

## Scope

- Use the conda-forge `osx-arm64` build of `pythonocc-core` 8.0.1.2 with Python 3.14 and OpenCASCADE 8.0.1. Exclude VTK from this worker environment.
- Commit a human-readable environment definition and exact platform lock. Keep the installed environment under ignored `.data/`.
- Build a 20 × 10 × 5 mm box with OpenCASCADE's primitive builder, validate the B-Rep, measure volume and bounds, export STEP, import it again and repeat the checks.
- Report the measured native runtime versions and `osx-arm64` scope. Do not register or advertise geometry operations from this probe alone.

## Acceptance

1. The worker runs with its own Python and native dependencies; the application `.venv` remains unchanged.
2. OpenCASCADE reports a valid box with 1,000 mm³ volume and bounds `[0,0,0]` to `[20,10,5]` mm within 1e-6 mm³/mm.
3. A nonempty STEP file round-trips through the native reader and preserves those independent measurements within the same tolerance.
4. The committed manifest and platform lock reproduce the runtime; no environment files are committed.

The probe does not implement geometry, replace Manifold operations or qualify cross-platform deployment. CAD operations remain unverified until separately integrated through the registry and exercised through the application.
