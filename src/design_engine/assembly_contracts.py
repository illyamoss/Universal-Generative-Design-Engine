"""Bounded prescribed CAD assembly trees, with explicit attachment frames and units."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

Finite = Annotated[float, Field(allow_inf_nan=False)]
Vector = tuple[Finite, Finite, Finite]
Position = Finite | Vector


class RigidFrame(StrictModel):
    origin: Vector = (0, 0, 0)
    axis: Vector = (0, 0, 1)
    angle_deg: Finite = 0
    unit: Literal["mm"] = "mm"

    @model_validator(mode="after")
    def valid_frame(self) -> Self:
        if (
            math.hypot(*self.axis) < 1e-12
            or max(abs(x) for x in self.origin) > 10000
            or abs(self.angle_deg) > 360
        ):
            raise ValueError(
                "Frames require a nonzero axis, origin within ±10000 mm and angle within ±360 degrees"
            )
        return self


class AttachmentFrame(RigidFrame):
    name: str = Field(min_length=1, max_length=80)


class AssemblyPart(StrictModel):
    object_id: str = Field(min_length=1)
    frames: list[AttachmentFrame] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique_frames(self) -> Self:
        if len({frame.name for frame in self.frames}) != len(self.frames):
            raise ValueError("Attachment frame names must be unique within each part")
        return self


class JointPosition(StrictModel):
    value: Position
    unit: Literal["mm", "deg", "1"]


class AssemblyJoint(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    parent_id: str
    child_id: str
    parent_frame: str
    child_frame: str
    kind: Literal["fixed", "revolute", "slider", "ball"]
    unit: Literal["mm", "deg", "1"]
    position: Position = 0
    lower: Position | None = None
    upper: Position | None = None

    @model_validator(mode="after")
    def valid_joint(self) -> Self:
        if self.parent_id == self.child_id:
            raise ValueError("Joint parts must be distinct")
        if self.kind == "fixed":
            if (
                self.unit != "1"
                or self.position != 0
                or self.lower is not None
                or self.upper is not None
            ):
                raise ValueError("Fixed joints require dimensionless zero motion and no limits")
            return self
        expected_unit = "mm" if self.kind == "slider" else "deg"
        if self.unit != expected_unit or self.lower is None or self.upper is None:
            raise ValueError("Moving joints require explicit limits and compatible units")
        vectors = [isinstance(x, tuple) for x in (self.position, self.lower, self.upper)]
        if vectors != [self.kind == "ball"] * 3:
            raise ValueError(
                "Ball joints require three angles/limits; other joints require scalars"
            )
        positions = self.position if isinstance(self.position, tuple) else (self.position,)
        lower = self.lower if isinstance(self.lower, tuple) else (self.lower,)
        upper = self.upper if isinstance(self.upper, tuple) else (self.upper,)
        bound = 10000 if self.kind == "slider" else 360
        if any(
            not -bound <= lo <= value <= hi <= bound
            for lo, value, hi in zip(lower, positions, upper, strict=True)
        ):
            raise ValueError("Joint position violates limits or supported coordinate range")
        return self


class AssemblyClosureJoint(StrictModel):
    """A native kinematic constraint that closes a prescribed assembly tree."""

    id: str = Field(min_length=1, max_length=80)
    parent_id: str
    child_id: str
    parent_frame: str
    child_frame: str
    kind: Literal["fixed", "revolute", "slider", "ball"]

    @model_validator(mode="after")
    def distinct_parts(self) -> Self:
        if self.parent_id == self.child_id:
            raise ValueError("Closure joint parts must be distinct")
        return self


class DefineAssemblyArguments(StrictModel):
    root_id: str
    root_pose: RigidFrame = Field(default_factory=RigidFrame)
    parts: list[AssemblyPart] = Field(min_length=2, max_length=16)
    joints: list[AssemblyJoint] = Field(min_length=1, max_length=15)
    closure_joints: list[AssemblyClosureJoint] = Field(default_factory=list, max_length=64)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def rooted_tree(self) -> Self:
        parts = {part.object_id: {frame.name for frame in part.frames} for part in self.parts}
        if len(parts) != len(self.parts) or self.root_id not in parts:
            raise ValueError("Parts must be distinct and contain root_id")
        joint_ids = [joint.id for joint in self.joints] + [
            joint.id for joint in self.closure_joints
        ]
        if len(set(joint_ids)) != len(joint_ids):
            raise ValueError("Joint IDs must be unique")
        children: set[str] = set()
        for joint in self.joints:
            if (
                joint.parent_id not in parts
                or joint.child_id not in parts
                or joint.parent_frame not in parts[joint.parent_id]
                or joint.child_frame not in parts[joint.child_id]
            ):
                raise ValueError("Joint parts and named attachment frames must exist")
            if joint.child_id == self.root_id or joint.child_id in children:
                raise ValueError("Each child requires one parent and root cannot be a child")
            children.add(joint.child_id)
        for closure_joint in self.closure_joints:
            if (
                closure_joint.parent_id not in parts
                or closure_joint.child_id not in parts
                or closure_joint.parent_frame not in parts[closure_joint.parent_id]
                or closure_joint.child_frame not in parts[closure_joint.child_id]
            ):
                raise ValueError("Closure joint parts and named attachment frames must exist")
        visited = {self.root_id}
        while True:
            expanded = visited | {
                joint.child_id for joint in self.joints if joint.parent_id in visited
            }
            if expanded == visited:
                break
            visited = expanded
        if visited != set(parts) or len(self.joints) != len(parts) - 1:
            raise ValueError(
                "Assembly must be a connected tree; cycles and disconnected parts are unsupported"
            )
        return self


class ConfigureAssemblyArguments(StrictModel):
    positions: dict[str, JointPosition] = Field(default_factory=dict, max_length=15)
    root_pose: RigidFrame | None = None
    unit: Literal["mm"]


class AssemblyDrive(StrictModel):
    joint_id: str = Field(min_length=1, max_length=80)
    speed: Finite = Field(ge=-1000, le=1000)
    unit: Literal["rad/s", "m/s"]


class AssemblyMotionArguments(StrictModel):
    duration_s: Finite = Field(default=1, gt=0, le=10)
    time_step_s: Finite = Field(default=0.001, gt=0, le=0.01)
    sample_interval_s: Finite = Field(default=0.01, gt=0, le=10)
    gravity_m_s2: Vector = (0, 0, -9.80665)
    density_kg_m3: dict[str, Finite] = Field(min_length=2, max_length=16)
    drives: list[AssemblyDrive] = Field(default_factory=list, max_length=15)
    minimum_clearance_mm: Finite = Field(default=0, ge=0, le=1000)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def bounded_integer_sampling(self) -> Self:
        step_count = self.duration_s / self.time_step_s
        sample_stride = self.sample_interval_s / self.time_step_s
        sample_count = self.duration_s / self.sample_interval_s
        if (
            not math.isclose(step_count, round(step_count), rel_tol=1e-9, abs_tol=1e-9)
            or not math.isclose(sample_stride, round(sample_stride), rel_tol=1e-9, abs_tol=1e-9)
            or not math.isclose(sample_count, round(sample_count), rel_tol=1e-9, abs_tol=1e-9)
        ):
            raise ValueError(
                "Duration and sample interval must be integer multiples of the time step"
            )
        if round(step_count) > 20000 or round(sample_count) + 1 > 256:
            raise ValueError("Motion is limited to 20000 solver steps and 256 collision samples")
        if any(not 0 < density <= 1_000_000 for density in self.density_kg_m3.values()):
            raise ValueError("Part densities must be between 0 and 1,000,000 kg/m³")
        if len({drive.joint_id for drive in self.drives}) != len(self.drives):
            raise ValueError("A joint can have at most one drive")
        return self
