"""Numeric parameter references and matching public schema augmentation."""

from typing import Any


def resolve(value: Any, parameters: dict[str, Any], unit: str = "1") -> tuple[Any, set[str]]:
    """Resolve references before the operation's ordinary typed validation."""
    if isinstance(value, dict):
        if "parameter" in value:
            name = value["parameter"]
            if set(value) != {"parameter"} or not isinstance(name, str) or name not in parameters:
                raise ValueError("Parameter reference must identify a declared parameter")
            quantity = parameters[name]
            if quantity["unit"] != unit:
                raise ValueError(f"Parameter {name} requires unit {unit}")
            return quantity["value"], {name}
        local_unit = value.get("unit", unit)
        result = {}
        dependencies: set[str] = set()
        for key, item in value.items():
            field_unit = (
                "mm"
                if key == "translation_mm"
                else "1/mm"
                if key == "sharpness_per_mm"
                else "deg"
                if key in {"orientation_deg", "angle_deg"}
                else "1"
                if key
                in {
                    "count",
                    "expected_count",
                    "axis",
                    "quaternion_xyzw",
                    "normal",
                    "profile_x",
                    "surface_threshold",
                    "density_gradient",
                    "relative_density",
                    "density_tolerance",
                    "half_width_voxels",
                    "angular_deflection",
                }
                else local_unit
            )
            result[key], names = resolve(item, parameters, field_unit)
            dependencies.update(names)
        return result, dependencies
    if isinstance(value, (list, tuple)):
        items = [resolve(item, parameters, unit) for item in value]
        return [item for item, _ in items], set().union(*(names for _, names in items))
    return value, set()


def input_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Permit a parameter reference at each numeric position, including shared definitions."""

    def visit(value: Any) -> Any:
        if isinstance(value, list):
            return [visit(item) for item in value]
        if not isinstance(value, dict):
            return value
        if value.get("type") in ("number", "integer"):
            return {
                "anyOf": [
                    value,
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"parameter": {"type": "string", "minLength": 1}},
                        "required": ["parameter"],
                    },
                ],
            }
        result = {key: visit(item) for key, item in value.items()}
        if "properties" in result:
            for name in ("object_id", "target_id", "tool_id", "parent_id"):
                field = result["properties"].get(name)
                if field is not None and field.get("type") == "string":
                    result["properties"][name] = {
                        "anyOf": [
                            field,
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "result": {"type": "string", "minLength": 1, "maxLength": 80},
                                    "output": {"const": "object", "type": "string"},
                                },
                                "required": ["result", "output"],
                            },
                        ]
                    }
        return result

    result: dict[str, Any] = visit(schema)
    return result
