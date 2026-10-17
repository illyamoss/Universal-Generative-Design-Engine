"""Bounded arithmetic and dimensional checking delegated to Pint."""

import ast
import math
from graphlib import CycleError, TopologicalSorter
from typing import Any

from pint import UnitRegistry
from pint.errors import PintError

from design_engine.contracts import MAX_DESIGN_PARAMETERS, ParameterDefinition


def evaluate(definitions: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Resolve declared parameters; native quantities remain inside this adapter."""
    if len(definitions) > MAX_DESIGN_PARAMETERS:
        raise ValueError("At most 64 named parameters are supported")
    parsed = {
        name: ParameterDefinition.model_validate(value) for name, value in definitions.items()
    }
    dependencies: dict[str, set[str]] = {}
    expressions: dict[str, str] = {}
    aliases = {name: f"parameter{index}" for index, name in enumerate(parsed)}
    for name, definition in parsed.items():
        names: set[str] = set()
        if definition.expression is not None:
            try:
                tree = ast.parse(definition.expression, mode="eval")
            except (SyntaxError, ValueError) as exc:
                raise ValueError(f"Invalid expression for {name}") from exc
            nodes = list(ast.walk(tree))
            if len(nodes) > 128:
                raise ValueError("Expression exceeds 128 syntax nodes")
            for node in nodes:
                if isinstance(node, ast.Name):
                    names.add(node.id)
                    node.id = aliases.get(node.id, node.id)
                elif isinstance(node, ast.Constant):
                    if (
                        not isinstance(node.value, (float, int))
                        or isinstance(node.value, bool)
                        or not math.isfinite(node.value)
                        or abs(node.value) > 1e9
                    ):
                        raise ValueError("Expression constants must be finite numbers within 1e9")
                elif not isinstance(
                    node,
                    (
                        ast.Expression,
                        ast.BinOp,
                        ast.UnaryOp,
                        ast.Load,
                        ast.Add,
                        ast.Sub,
                        ast.Mult,
                        ast.Div,
                        ast.UAdd,
                        ast.USub,
                    ),
                ):
                    raise ValueError("Expressions allow only names, numbers and + - * / arithmetic")
            if names - parsed.keys():
                raise ValueError(f"Unknown parameter in expression for {name}")
            expressions[name] = ast.unparse(tree)
        dependencies[name] = names
    try:
        order = tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ValueError("Parameter dependencies contain a cycle") from exc
    # Distinct angle and length dimensions prevent scalar/angle substitution.
    registry = UnitRegistry(None)
    registry.define("mm = [length]")
    registry.define("per_mm = 1 / mm")
    registry.define("deg = [angle]")
    quantities: dict[str, Any] = {}  # Pint's dynamically constructed quantity class stays local.
    resolved: dict[str, dict[str, Any]] = {}
    for name in order:
        definition = parsed[name]
        unit = (
            ""
            if definition.unit == "1"
            else "per_mm"
            if definition.unit == "1/mm"
            else definition.unit
        )
        try:
            if definition.expression is None:
                assert definition.value is not None
                quantity = registry.Quantity(definition.value, unit)
            else:
                result = registry.parse_expression(expressions[name], **quantities)
                quantity = registry.Quantity(result).to(unit)
            value = float(quantity.magnitude)
            if not math.isfinite(value) or abs(value) > 1e9:
                raise ValueError("Resolved parameter magnitude must be finite and at most 1e9")
        except (PintError, ArithmeticError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid quantity for parameter {name}: {exc}") from exc
        quantities[aliases[name]] = quantity
        resolved[name] = {"value": value, "unit": definition.unit}
    return resolved
