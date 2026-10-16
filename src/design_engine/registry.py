"""The small, explicit registry of implemented operations."""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from design_engine.contracts import (
    MAX_BATCH_OPERATIONS,
    MAX_DESIGN_PARAMETERS,
    MAX_PARAMETRIC_OPERATIONS,
    MAX_WORKSPACE_OBJECTS,
    MAX_WORKSPACE_POINTERS,
    BoxArguments,
    CadBooleanArguments,
    CadBoxArguments,
    CadCylinderArguments,
    CadExtrudeArguments,
    CadLoftArguments,
    CadRevolveArguments,
    CadRotateArguments,
    CadSphereArguments,
    CadTranslateArguments,
    CompareRevisionsRequest,
    CylinderArguments,
    ForkArguments,
    PromoteArguments,
    SetParameterArguments,
    SetWidthArguments,
    SphereArguments,
)
from design_engine.parameter_bindings import input_schema


@dataclass(frozen=True)
class OperationDefinition:
    name: str
    version: int
    input_model: type[BaseModel]
    backend: str = "manifold3d"
    representation: str = "manifold_mesh"
    effect: Literal["read", "mutate"] = "mutate"

    def capability(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "effect": self.effect,
            "backend": self.backend,
            "representation": self.representation,
            "status": "verified",
            "limits": {
                "workspace_objects": MAX_WORKSPACE_OBJECTS,
                "batch_operations": MAX_BATCH_OPERATIONS,
                "workspace_pointers": MAX_WORKSPACE_POINTERS,
                "named_parameters": MAX_DESIGN_PARAMETERS,
                "parametric_modeling_operations": MAX_PARAMETRIC_OPERATIONS,
            },
            "input_schema": self.input_model.model_json_schema()
            if self.name == "document.set_parameter" or self.name.startswith("revision.")
            else input_schema(self.input_model.model_json_schema()),
        }


OPERATIONS = {
    ("geometry.cad_loft", 1): OperationDefinition(
        "geometry.cad_loft",
        1,
        CadLoftArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_revolve", 1): OperationDefinition(
        "geometry.cad_revolve",
        1,
        CadRevolveArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("revision.fork", 1): OperationDefinition(
        "revision.fork",
        1,
        ForkArguments,
        backend="application",
        representation="design_document",
    ),
    ("revision.promote", 1): OperationDefinition(
        "revision.promote",
        1,
        PromoteArguments,
        backend="application",
        representation="design_document",
    ),
    ("revision.compare", 1): OperationDefinition(
        "revision.compare",
        1,
        CompareRevisionsRequest,
        backend="application",
        representation="design_document",
        effect="read",
    ),
    ("document.set_parameter", 1): OperationDefinition(
        "document.set_parameter",
        1,
        SetParameterArguments,
        backend="application",
        representation="design_document",
    ),
    ("geometry.cad_rotate", 1): OperationDefinition(
        "geometry.cad_rotate",
        1,
        CadRotateArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_boolean", 1): OperationDefinition(
        "geometry.cad_boolean",
        1,
        CadBooleanArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_translate", 1): OperationDefinition(
        "geometry.cad_translate",
        1,
        CadTranslateArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_extrude", 1): OperationDefinition(
        "geometry.cad_extrude",
        1,
        CadExtrudeArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.box", 1): OperationDefinition("geometry.box", 1, BoxArguments),
    ("geometry.cad_box", 1): OperationDefinition(
        "geometry.cad_box",
        1,
        CadBoxArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_sphere", 1): OperationDefinition(
        "geometry.cad_sphere",
        1,
        CadSphereArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_cylinder", 1): OperationDefinition(
        "geometry.cad_cylinder",
        1,
        CadCylinderArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.sphere", 1): OperationDefinition("geometry.sphere", 1, SphereArguments),
    ("geometry.cylinder", 1): OperationDefinition("geometry.cylinder", 1, CylinderArguments),
    ("document.set_width", 1): OperationDefinition("document.set_width", 1, SetWidthArguments),
}
