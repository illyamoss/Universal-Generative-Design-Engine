# Prompting manual for the Universal Generative Design Engine

This is a future-state user guide: it assumes the [master specification](specifications/master-specification.md) has been fully implemented and qualified. It describes how to direct the engine, not which capabilities are available in the current build. The product is for industrial engineering. The full-screen viewer is a live preview; measurements, sections, simulations and acceptance evidence come from inspection and analysis artifacts.

For a reusable agent instruction set, see the [engineering design agent system prompt](engineer-system-prompt.md). It works against the actual deployment, discovers live capabilities, and includes design-quality standards, visual iteration, project-context rules, and an evaluation plan. This manual's future-state examples remain subject to the capabilities available in that session.

## The core idea

Prompt for a **design decision with evidence**, not merely a shape. A useful prompt says what the object must do, what it must connect to, what cannot change, what may vary, how success will be measured, and what files are needed. The engine can choose modeling operations and compatible representations after checking its capability registry. It must never invent dimensions, material properties, loads, manufacturing rules or solver support to make a result look complete.

A good request has five parts:

1. **Purpose:** What is being built, where it will be used, and what failure would matter?
2. **Geometry and interfaces:** Envelope, coordinate frame, imported references, preserved regions, mating faces/holes/ports, clearances and units.
3. **Engineering conditions:** Materials, loads, supports, temperatures, fluids, motion, operating ranges and applicable manufacturing process.
4. **Decision rule:** Hard constraints, objectives, priorities, acceptable tolerances and comparison budget. Keep preferences separate from pass/fail limits.
5. **Evidence and delivery:** Measurements, validity checks, analysis adequacy, candidate comparison, views, native files and export formats.

You do not need to name CAD features or solver commands unless the method itself is a requirement. If a critical input is missing, ask for it before claiming verification. For exploratory work, the engine may state bounded assumptions and proceed with a concept, clearly marking unverified requirements.

## Start with this prompt

Copy and fill the parts that matter. Delete irrelevant lines rather than leaving ambiguous placeholders.

```text
Design: [part, assembly or system] for [specific use].

Coordinate system and units: [e.g., mm, right-handed Z-up].
References: [workspace/revision or managed STEP/mesh assets, with known units].
Must preserve: [interfaces, keep-out regions, mounting pattern, overall envelope].
Geometry: [required shape/function and any feature dimensions or ranges].
Materials and conditions: [material specification, loads, supports, temperature,
fluid conditions or motion; say which are unknown].
Manufacturing: [process, build orientation, stock/tool limits, tolerances and finish].
Hard constraints: [measurable pass/fail limits, each with units].
Objective: [what to improve, and priority order if several objectives conflict].
Variables: [what the engine may change, with bounds; list fixed choices separately].
Verification: [measurements, interference, mesh/time-step studies, independent
checks, reference cases or required confidence level].
Deliverables: [STEP/STL/3MF/GLB/hybrid package, drawings or technical images,
analysis report, candidate comparison and preview views].

For a new project, first create a named workspace and send me its viewer_url immediately.
For an existing project, use an explicitly named workspace/alternative. Reuse known live
schemas; discover capabilities only when needed. Build the
simplest viable candidate, inspect it, then iterate within the stated budget.
Keep every result tied to its exact revision. Report passed, failed, not_evaluated
and unsupported requirements separately. Do not promote or label a design ready
for use unless every required check passes; show the evidence and remaining limits.
```

For a simple geometry request, a short prompt is enough: “Create a 120 × 80 × 8 mm mounting plate in mm/Z-up, with four 6.6 mm through-holes centered 10 mm from each corner. Measure overall bounds, hole spacing and volume. Export STEP and a preview.” Add material, loads and acceptance limits only when asking for engineering validation.

## Choose the right kind of request

| If you want to… | Ask the engine to… | Evidence to request |
| --- | --- | --- |
| Explore a concept | Create a parameterized candidate with declared assumptions | Bounds, key dimensions, feature list and preview |
| Match an existing part | Import the authoritative asset and design against named interfaces | Import units/transforms, mating dimensions and clearance |
| Validate a part | Analyze a pinned revision under specified operating conditions | Mesh quality, convergence, adequacy, constraints and source revision |
| Select a design | Sweep or optimize declared variables within bounds | Candidate table, rejected reasons and independent final reanalysis |
| Check an assembly | Configure joints and inspect named poses or a motion range | Interference/clearance per pose and sampling coverage |
| Prepare fabrication | Check a named process profile and export required formats | Coverage, tolerances, units, watertightness and package manifest |
| Present a result | Produce technical snapshots and open the live viewer | Camera, scale, revision and field/section metadata |

### Concept versus verified design

“Make it look plausible” is a concept request. “Safe under these loads” is a verification request and requires material data, boundary conditions, limits and adequate numerical evidence. A rendered image is never structural, fluid or manufacturing evidence. Ask the engine to state exactly which conditions were checked, and which were not.

## Give the engine useful freedom

Specify **interfaces and outcomes tightly**, and leave nonessential shape choices open. For example, constrain bolt locations and load path while allowing rib shape and wall thickness to vary. If you prescribe every curve, the engine has little room to improve the design. If you prescribe no interfaces or limits, it cannot know whether an elegant result is usable.

Separate requirements into:

- **Fixed:** dimensions, source geometry, datum frames and interfaces that cannot change.
- **Hard limits:** envelope, minimum clearance, maximum mass, maximum deflection or pressure drop. Include units and operating conditions.
- **Preferences:** lower mass, easier machining, smoother flow, fewer parts or visual clarity. State priority or tradeoff rule.
- **Variables:** dimensions, topology choices, materials or process settings the engine may explore, with bounds and discrete options.

Use named parameters for relationships: “Hole pitch equals housing width minus 20 mm” is more robust than a one-time coordinate. Define engineering tolerance explicitly: “6.6 ± 0.1 mm hole diameter” and “at least 0.5 mm radial clearance” mean different things.

## Worked prompts

### 1. Design a mating bracket from a supplied STEP assembly

```text
Import the supplied actuator STEP assembly as the authoritative reference. Preserve
its names, placements and declared millimeter units. Design a removable mounting
bracket that attaches to the actuator's four existing M6 mounting locations and fits
inside a 160 × 110 × 70 mm keep-in envelope. Do not modify the actuator.

The bracket supports a 350 N downward service load applied at the named output
mount, with the four mounting locations constrained as installed. Use the supplied
material card and its allowable stress; do not infer one from appearance. Require
at least 1.0 mm clearance to every non-mating actuator surface and deflection below
0.3 mm at the output mount. Minimize mass after all hard limits pass.

Inspect the imported units and interfaces first. Create a parameterized bracket,
check fit/interference, then run structural verification with mesh-refinement
evidence. Compare at least three candidates and report which are feasible. Reanalyze the chosen one
independently. Deliver native STEP, a clearance report, a technical section and a
revision-pinned analysis report. If the material card or load location is ambiguous,
identify that before claiming a pass.
```

Why it works: the imported component is authoritative, mating and non-mating regions are distinguished, and the objective cannot override the hard limits.

### 2. Explore an internal flow manifold

```text
Design a three-outlet liquid manifold within a 180 × 100 × 45 mm envelope. Use one
named circular inlet and three named outlet interfaces with the dimensions and poses
in the attached interface schedule. Preserve 5 mm minimum external wall thickness.
The working fluid and temperature-dependent properties are in the attached fluid
specification. Evaluate the full stated flow range, including the worst inlet rate.

The primary objective is to minimize the maximum inlet-to-outlet pressure drop;
secondary objective is to reduce outlet-flow imbalance. Keep every outlet above its
specified minimum flow and keep peak pressure below the supplied housing limit.
Allow passage curvature and branch areas to vary, but keep port interfaces fixed.

Compare a straight branch, a smooth branch and an optimized candidate. For each,
report named-port mass balance, residual convergence, mesh adequacy and pressure-drop
stability. Use a turbulence model only where its applicability and wall resolution
are supported. Reject any candidate whose numerical evidence fails, even if its
preview looks smoother. Deliver sections through all passages, a candidate table,
source revisions and a manufacturing geometry package.
```

Why it works: it requests flow evidence at named ports and explicitly prevents solver completion from being mistaken for adequacy.

Specify the inlet velocity profile and whether speeds are mean or peak. For a rectangular
port, the qualified `rectangular_biquadratic` profile has mean speed 4/9 of its peak and
vanishes at the no-slip walls. Its frame, mesh study, solver settings and numerical limits
must be explicit; see the [flow qualification contract](specifications/29-analysis-verification.md).
The engine preserves the supplied boundary conditions and reports inadequate cases.

### 3. Engineer a lightweight lattice component

```text
Create a 100 × 60 × 20 mm protective support with two preserved 8 mm mounting bores.
The outer interfaces must remain precision CAD. Use a clipped Gyroid or Schwarz
lattice inside the permitted core, with a solid skin around the bores and load path.
Use the supplied process profile, minimum printable feature size and material card.

Vary cell size and target physical density within the given ranges. Minimize mass
while meeting the specified stiffness, maximum stress and build-envelope limits.
Measure actual wall thickness and global density after field-to-mesh conversion;
do not treat field parameters as measured physical dimensions. Check connectivity,
closedness, conversion loss and process rules. Export a hybrid package retaining the
precision interfaces and native lattice source, plus 3MF for the qualified build
orientation. If a single precision STEP solid cannot be reconstructed with a
qualified path, report that explicitly instead of disguising a mesh as CAD.
```

Why it works: it respects distinct CAD and field representations and asks for measured lattice properties rather than parameter labels.

### 4. Check a moving assembly

```text
Use the pinned revisions of the base, slider and cover. Assemble them with the
named attachment frames. The slider moves from 0 to 75 mm along its declared axis;
the cover remains fixed. Check installation pose, both travel endpoints and the
full motion interval for a minimum 1.5 mm clearance outside the intended guide
contact. Show which checks are exact, sampled or continuous, and state the sampling
resolution or solver qualification for any motion-wide claim.

Preserve separate part identities. Report the nearest part pair and location at the
minimum clearance pose. Deliver a section through the guide and the assembly STEP
with names and transforms. Do not infer collision freedom between unchecked poses.
```

Why it works: it distinguishes a pose check from a claim about the whole travel path.

### 5. Optimize a part without hiding the tradeoffs

```text
Fork the current accepted revision. Optimize the bracket's rib thickness (2–7 mm),
web height (20–45 mm) and two discrete material choices from the supplied cards.
The fixed mounting pattern, load case and process profile must not change. Minimize
mass subject to maximum deflection 0.25 mm, minimum clearance 1 mm and the supplied
stress allowables. Budget at most 40 candidate evaluations.

Start with a parameter sweep to expose trends, then use a qualified derivative-free
driver because the material choice is discrete. Record every evaluated candidate,
constraint status and solver failure. Reanalyze the selected candidate independently
with final mesh settings. Compare it to the original revision. Present the winner
only if all mandatory checks pass; otherwise return the best informative candidates
without promotion. Do not silently substitute an adjoint method.
```

Why it works: it specifies variables, bounds, objective, constraints, budget and an appropriate method for a discrete choice.

### 6. Request a production handoff

```text
Prepare the accepted design revision for [named manufacturing process and facility].
Use the supplied material, machine envelope, orientation, tool and tolerance profile.
Run every qualified check required by that profile, including closure, minimum
features, access, clearances and export validity. List any checks that are
not_evaluated or outside the profile's coverage.

Deliver the authoritative native geometry, a process-ready interchange file, a
human-readable manifest of units and transforms, dependency/source files, numerical
inspection report, required sections and analysis evidence. Reopen exported files and
compare object count, bounds, volume and named interfaces against the accepted
revision within stated tolerances. Do not label the package production-ready if a
mandatory check is missing or fails.
```

## Iteration prompts

Use revision-aware requests rather than “make it better” without a target:

- “Fork revision **A** as `lighter-rib`. Change only rib thickness and web profile. Keep mount datums and bolt pattern fixed. Compare mass, peak stress, deflection and clearance against **A**.”
- “The latest candidate fails the 0.3 mm deflection limit. Show the controlling load case and the three most effective parameter changes within the current bounds; then test them without overwriting the accepted revision.”
- “A face selection became ambiguous after the fillet. Identify the candidate faces by semantic feature and measured location. Do not guess which one receives the load.”
- “The mesh study is `not_evaluated`. Run the declared refinement study, compare the selected quantity and conservation, and report whether the decision changes.”
- “Promote candidate **B** only if the required geometry, analysis and manufacturing checks pass. Keep **A** available for comparison.”

An edit invalidates dependent analysis and manufacturing evidence. Ask for fresh checks on the resulting revision; never carry over a pass from a different geometry, load, material or solver setup.

## Read the response critically

A professional result should identify:

- **What was built:** object/assembly identity, representation, units, key parameters and source revision.
- **What was measured:** dimensions, clearances, mass/volume and their methods/tolerances.
- **What was analyzed:** exact load case, boundaries, material, mesh/solver configuration, convergence, conservation and spatial/temporal adequacy where relevant.
- **What passed:** each hard requirement with a numerical value, threshold and evidence link.
- **What did not pass:** failures, unsupported combinations, missing inputs and `not_evaluated` checks, without converting them to success.
- **What was delivered:** file formats, units/frames, dependency manifest and export/reopen validation.

Treat `succeeded` as “the requested operation completed,” not “the design is approved.” A numerical pass is scoped to the stated model and conditions. The responsible engineer still judges whether those conditions represent the real use.

## Common prompting mistakes

| Weak prompt | Better prompt |
| --- | --- |
| “Make a strong lightweight bracket.” | “Minimize mass under these loads, supports, material allowables and deflection limit.” |
| “Make it fit.” | “Preserve these datums and bolt centers; require at least 1 mm clearance outside named contacts.” |
| “Run CFD and optimize.” | “State fluid properties, boundary conditions, operating range, output quantities, mesh/time-step evidence and objective.” |
| “Use the best material.” | “Compare these supplied material cards under cost, mass, temperature and strength constraints.” |
| “Give me a STEP file.” | “Export STEP for authoritative CAD; if any field/mesh region cannot be reconstructed, deliver a hybrid package and state the limitation.” |
| “Looks good, ship it.” | “List every mandatory check, its result, evidence revision and any remaining `not_evaluated` item.” |

The shortest reliable prompt is one that leaves the engine free to design the nonessential geometry while making the interfaces, operating conditions and acceptance decision explicit.


## Engineering materials and loads

Use `analysis.structural` with the explicit [material/load contract](specifications/32-engineering-materials-completion.md).
For a carbon-fiber part, provide measured E1/E2/E3, nu12/nu13/nu23, G12/G13/G23,
material axes and each ply's thickness/orientation. Never infer these from appearance or
from the word “carbon.” Planar solid laminates stack along global Z and must cover the
part's complete thickness. Declare boundary face counts after ply partitioning.
Use native `pressures` for actual surface pressure; `forces` denotes equally shared
nodal force totals. Request `nonlinear` explicitly for plasticity, large deformation or
contact. Declare contact body IDs, body-indexed regions and penalty stiffness. Dynamics
needs density and an explicit physical time schedule. `thermal` adds steady or transient conduction
and expansion using a reference temperature. Inspect archived native increments and
fields. Convergence alone does not establish composite strength, dynamic adequacy or
contact accuracy; ask for independent case-specific evidence before accepting a design.

### Engineering material and load requests

Discover `analysis.structural` before constructing its payload. Choose measured properties
and a named material law: isotropic/orthotropic/general anisotropic elasticity, isotropic
plasticity, Neo-Hooke/Mooney–Rivlin hyperelasticity, or published `hashin_3d` progressive
composite damage. Carbon damage needs actual directional strengths and fracture energies,
not just a stress limit. State material axes and ply order; do not invent carbon constants.
Planar solid plies are bonded. A reported continuum interlaminar damage field does not
establish discrete crack propagation or fatigue life.

For contact, identify both source bodies, face regions, per-body materials, normal penalty
stiffness and, for friction, coefficient plus tangential stiffness. Separate preload from
sliding with explicit boundary amplitudes. Request interface conductance for heat transfer.
For dynamics declare density, physical time step, duration, implicit/explicit integration
and damping. Explicit needs large deformation and a stable time step; mass scaling is
rejected. For transient thermal deformation declare density and heat capacity as well as
conductivity, expansion and reference temperature. Temperature amplitude factors multiply
absolute Kelvin, not temperature rise. This thermal route is mechanically quasistatic.

Use `nonlinear.duration_s` for static material viscosity and load histories. Amplitudes
start at zero time and cover the whole step; individual displacement boundaries can have
different histories. Declare `output_every_n_increments` and request
`retain_increment_fields` for inspectable history fields. Time extrema cover retained native
frames; refine sampling when peaks matter. Ask for mesh and time-step studies with explicit
quantities/tolerances. Report convergence, numerical comparisons, model assumptions and
solution adequacy separately. Never translate `not_evaluated` into an engineering pass.

Example request in ordinary language:

> Analyze this pinned four-ply carbon layup using the supplied measured orthotropic
> properties, fiber/matrix/interlaminar strengths and fracture energies with the published
> Hashin material. Record the chosen viscosity and test its sensitivity. Clamp the mounting
> face, ramp the specified pressure for one second and unload for another second. Retain
> increment fields, compare three declared meshes and report each damage mode, residual
> reaction and displacement. Preserve native integration-point states; explain convergence
> failures and unevaluated adequacy checks without changing the material or loads silently.


## Structured projects and selected-part editing

Use `engine_list_projects` and `engine_get_project_context` to orient before editing.
Create named groups before parts, or in an atomic batch using parent result references.
Give every object output `object: {"name": "Front-left arm", "parent_id": "group_...", "color": "#315d9c"}`.
Keep operation IDs/types distinct from part names. Use `document.configure_object` to rename
or reparent, `appearance.set` for display colors and `document.create_instance` for linked
copies with absolute rigid placements. Physical materials are specified independently.

When the user says “make it thinner,” first call `engine_get_viewer_contexts`, choose the
explicit intended viewer, then read `engine_get_project_context` with its context ID.
Read `engine_get_part` for parameters/features. Never assume the first part or infer an
editable thickness solely from bounds. Send `selection: {"token": "focus_...", "scope": "instance"}`
with explicit target IDs to freeze focus. Linked geometry must be detached before local
edits, or explicitly target its definition with `scope: "definition"` to update all linked
copies. Re-read context after a revision conflict. Report the part name and changed dimension.
Inspect resulting geometry independently and retain revision identity in evidence.
