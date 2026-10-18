"""Small project-tree operations; geometry remains in native adapters."""

import copy
from typing import Any

from design_engine.project_contracts import ObjectMetadata


def nodes(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in [*document.get("groups", []), *document["objects"]]}


def validate_structure(document: dict[str, Any]) -> None:
    all_nodes = nodes(document)
    if len(document.get("groups", [])) > 64:
        raise ValueError("Project supports at most 64 assembly groups")
    if not set(document.get("assembly", {}).get("reference_artifacts", {})) <= set(all_nodes):
        raise ValueError("Cannot remove a part referenced by mechanical assembly frames")
    if len(all_nodes) != len(document.get("groups", [])) + len(document["objects"]):
        raise ValueError("Project node IDs must be unique")
    groups = {item["id"] for item in document.get("groups", [])}
    objects = {item["id"]: item for item in document["objects"]}
    for item in all_nodes.values():
        visited = {item["id"]}
        parent = item.get("parent_id")
        while parent is not None:
            if parent not in groups or parent in visited:
                raise ValueError("Containment requires existing groups and no cycles")
            visited.add(parent)
            parent = all_nodes[parent].get("parent_id")
        definition_id = item.get("definition_id")
        if definition_id is not None:
            definition = objects.get(definition_id)
            if definition is None or definition.get("definition_id") is not None:
                raise ValueError(
                    "Instances require an existing part definition; no instance chains"
                )
            if definition_id == item["id"]:
                raise ValueError("A part cannot instance itself")


def metadata(item: dict[str, Any], values: ObjectMetadata) -> None:
    supplied = values.model_fields_set
    if "name" in supplied and values.name is not None:
        item["label"] = values.name.strip()
    if "parent_id" in supplied:
        item["parent_id"] = values.parent_id
    if "color" in supplied:
        if values.color is None:
            item.pop("appearance", None)
        else:
            item["appearance"] = {"color": values.color.lower()}


def effective_appearance(item: dict[str, Any], document: dict[str, Any]) -> dict[str, Any] | None:
    definition = nodes(document).get(str(item.get("definition_id", "")), {})
    result = item.get("appearance", definition.get("appearance"))
    parent = item.get("parent_id")
    all_nodes = nodes(document)
    while result is None and parent:
        ancestor = all_nodes[parent]
        result = ancestor.get("appearance")
        parent = ancestor.get("parent_id")
    return copy.deepcopy(result) if isinstance(result, dict) else None


def model_tree(document: dict[str, Any]) -> list[dict[str, Any]]:
    all_nodes = nodes(document)
    result = []
    for item in all_nodes.values():
        path = [item.get("label", item["id"])]
        parent = item.get("parent_id")
        while parent:
            ancestor = all_nodes[parent]
            path.insert(0, ancestor.get("label", parent))
            parent = ancestor.get("parent_id")
        result.append(
            {
                "id": item["id"],
                "name": item.get("label", item["id"]),
                "parent_id": item.get("parent_id"),
                "path": path,
                "kind": "assembly"
                if item.get("kind") == "assembly"
                else "instance"
                if item.get("definition_id")
                else "part",
                "definition_id": item.get("definition_id"),
                "representation": item.get("representation"),
                "appearance": effective_appearance(item, document),
            }
        )
    return result
