# 32 — Engineering material and load completion

Supersedes the restricted capability statements in [31](31-engineering-materials-and-loads.md).
The existing `analysis.structural` operation, immutable revisions, jobs and artifact contract
remain authoritative. Gmsh meshes; CalculiX integrates materials, contact and equations of
motion. No constitutive, contact, heat-transfer or time-integration algorithm is implemented
by the engine.

## Public additions

| Area | Contract and behavior |
| --- | --- |
| General anisotropy | `material.kind="anisotropic"`, symmetric positive-definite `stiffness_pa` (6×6 engineering-strain Voigt order xx, yy, zz, xy, xz, yz), material orientation and optional density. Native 21-coefficient anisotropic elasticity. |
| Finite-strain nonlinear materials | `neo_hooke` and `mooney_rivlin`, positive `c10_pa`, nonnegative `c01_pa` (zero for Neo-Hooke), positive `d1_inverse_pa`; require `nonlinear.large_deformation`. Existing isotropic plastic hardening remains supported. |
| Progressive carbon-composite damage | `hashin_3d` embeds oriented orthotropic `elastic`, nine `strengths_pa` (Xt, Xc, Yt, Yc, Zt, Zc, S12, S13, S23), six `fracture_energies_j_m2` (fiber tension/compression, matrix tension/compression, interlaminar tension/compression), optional `viscosity_s`, `maximum_damage`, two `interaction_coefficients` and six dimensionless `residual_stress_fractions` in [0,1). Requires an explicit nonlinear step. All constitutive behavior comes from the pinned published library below. |
| Dissimilar contact | `contact_materials` supplies one explicit material per additional contact body; otherwise the primary material is shared. A laminate primary requires explicit materials for other contact bodies. Primary plies remain conforming and bonded. |
| Friction and thermal contact | Each contact declares normal `stiffness_pa_m`, optional `friction_coefficient` and required positive `tangential_stiffness_pa_m` when friction is nonzero. Optional `conductance_w_m2k` requires thermal coupling. Native surface-to-surface penalty/Coulomb/gap-conductance laws. Native stiffness softening and random contact removal are disabled; a changed penalty stiffness rejects the result. |
| Dynamics | `dynamics.integration` is `implicit` (default, C3D10) or `explicit` (native linear C3D4, requires large deformation). Native Rayleigh `rayleigh_alpha_per_s` and `rayleigh_beta_s`, and implicit `hht_alpha` in [-1/3,0]. Explicit permits mass-proportional damping only and rejects native mass scaling. Every material requires density. |
| Transient thermal coupling | `thermal.transient` supplies `time_step_s`, `time_steps`, `specific_heat_j_kgk`; every material requires density. Native coupled transient conduction and quasistatic thermal deformation. Conductivity and expansion retain their explicitly isotropic meaning. Simultaneous inertial dynamics plus thermal coupling remains rejected. |
| Load histories | Piecewise-linear `load_amplitude.points` and `displacement_amplitude.points`, plus individual displacement/temperature `amplitude.points`. Ordered times start at zero and cover the whole step. Factors multiply declared loads, displacements or absolute Kelvin values; temperature factors must stay positive. Native amplitude evaluation supplies interpolation. |
| Static physical time | `nonlinear.duration_s` defaults to 1. Initial/minimum/maximum increment fractions multiply this duration; material viscosity and histories use seconds. |
| Result histories | `output_every_n_increments` is explicit (default 1); `retain_increment_fields` packages native retained frames as VTU. Quantity `time_reduction` selects final/minimum/maximum over retained frames only. Mechanical and coupled-thermal schedules support existing three-level time-step refinement. Sampling never implies an unsampled peak guarantee. |

All inputs enforce finite values, units, representation/revision compatibility and material
stability. Unknown material constants are never guessed. Explicit time-step stability remains
the caller's responsibility; native mass scaling causes failure with retained diagnostics,
not silent acceptance. Implicit completion uses all native STA increments. Explicit CalculiX
omits STA records: completion instead checks its selected fixed step and every expected
retained FRD time through the declared duration, labeling their actual source.

## Published composite backend and architecture decision

Optional image `ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0-hashin1` recompiles the same
CalculiX 2.21 with the published [Hashin 3D UMAT](https://github.com/marioruiarruda/Hashin_3D_UMAT)
at commit `a374298d4cc44f2c49b9e2c21a09c05f8721e488`, licensed BSD-3-Clause; source,
license, upstream instructions and origin hashes are retained under
`worker-envs/analysis/composite/hashin`. Reference: [Arruda et al.](https://doi.org/10.3390/app13021155).
The existing base image serves requests without this material. `UGDE_COMPOSITE_IMAGE`
can select an explicitly provisioned equivalent runtime; no automatic download occurs.

The only new Fortran is an ABI bridge: CalculiX's Abaqus interface leaves CELENT
uninitialized, so the bridge reads element lengths derived from Gmsh native element volumes
and matched to solver element identities. It delegates unchanged to the published UMAT;
it contains no damage equations. Compiler packages and native source archives are pinned.
Runtime evidence records executable, bridge and library identities. Native integration-point
state variables are retained, and six named damage fields are exposed without clipping.
Nodal extrapolation is not an integration-point strength certificate.

Measured ply strengths, fracture energies, regularization and mesh resolution are required
engineering choices. Continuum interlaminar damage is not a discrete cohesive crack model;
fatigue and arbitrary crack propagation are not implied. Bonded planar global-Z plies remain
the laminate geometry route. These are declared model boundaries, not hidden substitutions.

## Acceptance and evidence

Required native CI includes the baseline 18 material/load cases plus
`tests/test_material_completion.py` and `tests/test_composite_damage.py`:

- General anisotropic axial stiffness and Neo-Hooke/Mooney–Rivlin constrained finite extension
  match independent analytic stresses.
- Rayleigh-damped initial-velocity response and pressure-driven wave displacement match
  analytic pre-reflection references at declared space/time resolution.
- Dissimilar-body normal force and Coulomb sliding force match independent series-compliance
  and friction references; laminate-primary contact retains primary ply and auxiliary sections.
- Transient heat-capacity response gives expansion consistent with volume-mean temperature;
  contact conductance matches the series thermal-resistance reference.
- Explicit native integration preserves the requested fixed schedule without mass scaling.
- Retained time fields and three-step temporal comparisons preserve actual native times,
  mesh/source identity and evidence directories.
- Published composite elasticity, all six fiber/matrix/interlaminar tension/compression
  damage modes, stress reduction and damage retained after unloading run in the real compiled
  UMAT. Declared viscosity is part of each qualification input, never an automatic fallback.
- Temperature histories preserve native boundary Kelvin values; unstable explicit steps
  retain failure diagnostics and a corrected request succeeds without changing the revision.

Keep the existing failed-job diagnostics, revision preservation and corrected-retry behavior.
Nonlinear/contact/transient global solution adequacy remains `not_evaluated` where an
applicable energy/momentum or stored-heat certificate has not been evaluated. Native
convergence, temporal comparison and material-model availability are separate claims;
solver completion alone never certifies an arbitrary real design.

## Local validation record — 2026-10-18

- Built the pinned composite image and executed the actual compiled CalculiX/UMAT.
- 41 distinct native material/load cases passed across the baseline, completion and composite
  suites, including all six composite damage modes and failed-request/corrected-retry checks.
- 89 contract/verification tests passed.
- 56 existing analysis, optimization and queued-job regression tests passed in 416.30 s.
  The long `smooth_inlet_branch` CFD qualification was explicitly deselected; fluid-model
  behavior was unchanged. Unrelated viewer, CAD and field suites were not rerun.
- Repository Python formatting, lint and strict mypy (38 source files) passed. Structural
  discovery exposes the new schemas and qualification metadata. Required native CI now
  includes the new image build and qualification suites; remote CI has not been observed.
- Vendored upstream material files retain their exact original bytes, including upstream
  formatting; source SHA-256 matches the pinned origin. Project whitespace checks apply to
  the surrounding integration code rather than rewriting the published source.
