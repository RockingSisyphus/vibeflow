"""Resolve ownership and NodeType defaults before Target binding and compilation."""

from dataclasses import dataclass, replace
from pathlib import Path

from vibeflow.core.descriptors.contributions import ResourceDeclaration, ResourceOrigin, resource_kind
from vibeflow.core.descriptors.ownership import ResourceOwner
from vibeflow.targets.shared.project_target import PROJECT_TARGET_LABEL, PROJECT_TARGETS


@dataclass(frozen=True)
class ResourceScope:
    id: str
    path: Path
    project_target: str
    project_config: object
    toolchain_root: Path | None = None


def selected_plugin_scope(workspace, root, selection):
    scope = selection.get("scope", "root")
    if root.project_target == "project" and scope != "project":
        raise ValueError("project governance can only select project Plugins")
    if scope not in {"root", "project"}:
        raise ValueError("plugin scope must be root or project")
    path = workspace.root if scope == "project" else root.path
    source = selection.get("source", {})
    suffix = Path(source.get("ref", "")).suffix
    language = selection.get("language") or ("python" if suffix == ".py" or root.project_target == "project" and not suffix else
        "javascript" if suffix in {".ts", ".js", ".mjs", ".mts"} else root.project_target)
    if language not in PROJECT_TARGETS:
        raise ValueError(f"plugin declaration language must be {PROJECT_TARGET_LABEL}")
    return ResourceScope("project" if scope == "project" else root.id, path, language, root.project_config, root.path)


def visible_source_roots(workspace, root):
    return (root.path, workspace.root)


def standalone_resources(workspace, root, *, node_command="node", discovery_cache=None, syntax_cache=None, loading_context=None):
    bindings, inventory, states = {}, [], {}
    scopes = (("project", "project", workspace.root),) if root.path != workspace.root else ()
    for kind, identifier, directory in (*scopes, ("root", root.id, root.path)):
        owner = ResourceOwner(kind, identifier, root.id if kind == "root" else "", str(directory))
        key = (root.project_target, directory)
        cache = discovery_cache if discovery_cache is not None else {}
        if key not in cache:
            from vibeflow.tooling.application.project_targets import preparation_adapter
            resources = preparation_adapter(root.project_target).discover_resources(directory,
                root=root, workspace=workspace, node_command=node_command, syntax_cache=syntax_cache, loading_context=loading_context)
            cache[key] = resources
        resources = cache[key]
        states.update(resources.load_states)
        for resource in resources.resources:
            actual_owner = workspace.root_for_path(resource.path)
            if (kind == "project" and actual_owner is not None) or (kind == "root" and actual_owner != root):
                continue
            descriptor = resolve_descriptor_sources(resource.descriptor, directory)
            origin = ResourceOrigin(owner, resource.path, resource.line, symbol=resource.symbol)
            from vibeflow.tooling.application.project_targets import preparation_adapter
            descriptor = preparation_adapter(root.project_target).normalize_resource(ResourceDeclaration(descriptor,origin),
                resource.implementation, directory=directory, root=root, workspace=workspace)
            inventory.append(ResourceDeclaration(descriptor, origin))
            if resource.implementation is not None:
                bindings[(resource_kind(descriptor), descriptor.id)] = resource.implementation
    # Identity belongs to the complete visible declaration scope.
    from vibeflow.core.descriptors.contributions import compose_contributions
    compose_contributions((), resources=tuple(inventory))
    return tuple(inventory), bindings, states


def workflow_node_references(graph):
    """Collect definition IDs and statuses from every declared graph.

    NodesetType IDs stay in the candidate set so a business Node with the same
    ID reaches the compiler's existing conflict diagnostic.
    """
    pending, seen, references = [graph], set(), {}
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        for node in current.nodes:
            references.setdefault(node.definition_id, set()).add(node.status)
            if node.link is not None and node.link.kind == "node":
                references.setdefault(node.link.ref, set()).add(node.status)
        for definition in current.nodeset_types.values():
            references.setdefault(definition.type_key, set()).add(definition.status)
            pending.append(definition.graph)
    return {key: frozenset(statuses) for key, statuses in references.items()}


def resolve_descriptor_sources(descriptor, directory):
    """Resolve file locators against the declared resource owner, without IO."""
    from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor

    def locate(source):
        return replace(source, ref=str((Path(directory) / source.ref).resolve())) if source.kind == "file" else source

    if isinstance(descriptor, EdgeTypeDescriptor) and descriptor.runtime is not None:
        return replace(descriptor, runtime=locate(descriptor.runtime))
    implementations = getattr(descriptor, "implementations", None)
    if implementations is None:
        return descriptor
    values = tuple(replace(implementation, source=locate(implementation.source),
        **({"implementation_files":tuple(map(locate, implementation.implementation_files))}
           if hasattr(implementation, "implementation_files") else {})) for implementation in implementations)
    return replace(descriptor, implementations=values) if values != implementations else descriptor


def bind_plugin_owner(contribution, *, root_id, package_path):
    """Attach the actual selected package directory to every contribution."""
    owner = ResourceOwner("plugin", contribution.id, root_id, str(package_path))
    return replace(contribution, resources=tuple(replace(entry,
        origin=replace(entry.origin, owner=owner)) for entry in contribution.resources))
