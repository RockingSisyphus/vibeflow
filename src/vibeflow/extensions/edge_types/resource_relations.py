"""Edge types for resource provenance and dependency views."""
from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor
from vibeflow.extensions.edge_presentation import edge_plugin


def _resource_type(role):
    return f"vibeflow.edge.resource.{role}"


def _relations(*, resources, files, sources):
    for key, resource in resources.items():
        for source in resource["sources"]:
            role = source["role"]
            yield _resource_type(role), {"from": key, "to": source["id"], "relation": role}

    by_path = {file["path"]: key for key, file in files.items()}
    for path, snapshot in sources.items():
        if path not in by_path:
            continue
        for imported in snapshot.get("imports", ()):
            target = imported.get("path", imported.get("resolved_path", ""))
            if target in by_path:
                yield _resource_type("import"), {"from": by_path[path], "to": by_path[target],
                    "relation": "import", "specifier": imported.get("specifier", ""),
                    "line": imported.get("line"), "type_only": imported.get("type_only", False)}

    for key, resource in resources.items():
        for target in resource.get("base_libs", ()):
            library = "base_lib:" + target
            if library in resources:
                yield _resource_type("base_lib"), {"from": key, "to": library, "relation": "base_lib"}
        for target in resource.get("dependencies", ()):
            dependency = resource["kind"] + ":" + target
            if dependency in resources:
                yield _resource_type("dependency"), {"from": key, "to": dependency, "relation": "dependency"}
        package = "plugin_declaration:" + resource["plugin_id"]
        if package in resources and key != package:
            yield _resource_type("contributes"), {"from": package, "to": key, "relation": "contributes"}


def contributions(_target):
    return edge_plugin("resource_relations", __file__, *(EdgeTypeDescriptor(
        _resource_type(role), role,
        presentation={"line": {"stroke": "#47453e", "width": 1.6, "arrow": "filled"}})
        for role in ("entry", "support", "import", "base_lib", "dependency", "contributes")),
        projectors={"implementation": _relations})
