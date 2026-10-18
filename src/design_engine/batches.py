"""Bounded sequential references and schema preflight, without executing native work."""

from typing import Any

from design_engine.adapters.parameter_expressions import evaluate
from design_engine.contracts import Operation, SetParameterArguments
from design_engine.parameter_bindings import resolve
from design_engine.project_contracts import ObjectMetadata
from design_engine.registry import OPERATIONS

OBJECT_REFERENCE_FIELDS = {"object_id", "target_id", "tool_id", "parent_id"}


class BatchInputError(ValueError):
    def __init__(self, message: str, operation_id: str) -> None:
        self.operation_id = operation_id
        super().__init__(message)


def resolve_results(value: Any, outputs: dict[str, Any], path: tuple[str, ...] = ()) -> Any:
    if isinstance(value, dict):
        if "result" in value or "output" in value:
            if (
                len(path) != 1
                or path[0] not in OBJECT_REFERENCE_FIELDS
                or set(value) != {"result", "output"}
                or value.get("output") != "object"
                or not isinstance(value.get("result"), str)
            ):
                raise ValueError(
                    "Result references require an object identifier field and output 'object'"
                )
            found = outputs.get(value["result"], {})
            if "object_id" not in found:
                raise ValueError(
                    "Result reference must identify an earlier operation with an object output"
                )
            return found["object_id"]
        return {key: resolve_results(item, outputs, (*path, key)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [
            resolve_results(item, outputs, (*path, str(index))) for index, item in enumerate(value)
        ]
    return value


def preflight(operations: list[Operation], document: dict[str, Any]) -> None:
    used = {item["id"] for item in document["operations"]}
    definitions = dict(document.get("parameter_definitions", {}))
    parameters = {name: document["parameters"][name] for name in definitions}
    outputs: dict[str, Any] = {}
    for operation in operations:
        try:
            if operation.id in used:
                raise ValueError("Operation IDs must be unique and absent from source history")
            used.add(operation.id)
            if operation.name.startswith("revision."):
                raise ValueError("Revision pointer actions cannot compose in a batch")
            definition = OPERATIONS[(operation.name, operation.version)]
            if definition.effect != "mutate":
                raise ValueError("Only mutation operations compose in a batch")
            arguments = resolve_results(operation.arguments, outputs)
            if operation.object is not None:
                ObjectMetadata.model_validate(resolve_results(operation.object, outputs))
            if operation.name == "document.set_parameter":
                change = SetParameterArguments.model_validate(arguments)
                definitions[change.name] = change.definition.model_dump(exclude_none=True)
                parameters = evaluate(definitions)
                outputs[operation.id] = {}
            else:
                resolved, _ = resolve(arguments, parameters)
                definition.input_model.model_validate(resolved)
                outputs[operation.id] = {"object_id": f"preflight_{operation.id}"}
        except (ValueError, KeyError) as exc:
            raise BatchInputError(str(exc), operation.id) from exc
