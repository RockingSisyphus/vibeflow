"""Portable declarations for plugin-owned edge types."""
from dataclasses import dataclass, field, replace
from collections.abc import Mapping

from vibeflow.core.conditions import Condition
from vibeflow.core.config.schema import validate_config

from vibeflow.core.descriptors.json_values import DescriptorModelError, freeze_mapping, thaw_json
from vibeflow.core.descriptors.values import required_string
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.core.edge_facts import EdgeFact, edge_facts


@dataclass(frozen=True)
class EdgeTypeDescriptor:
    id: str
    display_name: str = ""
    description: str = ""
    produces: tuple[EdgeFact, ...] = ()
    runtime: SourceLocator | None = None
    presentation: Mapping = field(default_factory=dict, hash=False)

    config_schema: Mapping = field(default_factory=dict, hash=False)
    config_defaults: Mapping = field(default_factory=dict, hash=False)

    def __post_init__(self):
        object.__setattr__(self, "id", required_string(self.id, field="edge_type.id"))
        object.__setattr__(self, "produces", edge_facts(self.produces))
        if self.runtime is not None and (not isinstance(self.runtime, SourceLocator) or not self.runtime.export):
            raise DescriptorModelError("edge_type.runtime must name an exported edge handler")
        if self.produces and self.runtime is None:
            raise DescriptorModelError("edge_type.produces requires a runtime handler")
        for name in ("presentation", "config_schema", "config_defaults"):
            object.__setattr__(self, name, freeze_mapping(getattr(self, name), field_name=f"edge_type.{name}"))

    def to_dict(self):
        return {"kind": "edge_type", "id": self.id, "display_name": self.display_name,
                "description": self.description, "produces": [item.to_dict() for item in self.produces],
                "runtime": self.runtime.to_dict() if self.runtime is not None else None,
                "presentation": thaw_json(self.presentation), "config_schema": thaw_json(self.config_schema),
                "config_defaults": thaw_json(self.config_defaults)}


@dataclass(frozen=True)
class EdgeBinding:
    config: Mapping = field(hash=False)
    produces: tuple[EdgeFact, ...]
    condition: Condition | None = None
    condition_text: str = ""

    def __post_init__(self):
        object.__setattr__(self, "config", freeze_mapping(self.config, field_name="edge.config"))
        object.__setattr__(self, "produces", edge_facts(self.produces))
        if isinstance(self.condition, Mapping):
            object.__setattr__(self, "condition", Condition(**self.condition))
        if self.condition is not None and not isinstance(self.condition, Condition):
            raise ValueError("condition must be a portable comparison")
        if not isinstance(self.condition_text, str):
            raise ValueError("condition_text must be a string")

    def to_dict(self):
        return {"config": thaw_json(self.config), "produces": [item.to_dict() for item in self.produces],
                "condition": self.condition.to_dict() if self.condition is not None else None,
                "condition_text": self.condition_text}


def _bind_parameters(edge, descriptor, bind, *, path, source_path):
    from vibeflow.core.flow import GraphConfigError

    def fail(suffix, message):
        field = f"{path}.config{suffix}"
        raise GraphConfigError(f"{field} {message}", "CONFIG.EDGE_TYPE.CONFIG", field=field, source_path=source_path)

    config = freeze_mapping({**descriptor.config_defaults, **edge.declared_config}, field_name="edge.config")
    validate_config(config, descriptor.config_schema, fail=fail)
    options = {"config": config, "produces": descriptor.produces}
    try:
        if bind is not None:
            result = bind(config)
            if not isinstance(result, Mapping):
                raise ValueError("edge binding must return an object")
            options.update(result)
        return EdgeBinding(**options)
    except (TypeError, ValueError) as error:
        fail("", str(error))


def bind_edge_types(graph, catalogs):
    """Resolve workflow and imported Nodeset edges in the same selected scope."""
    from vibeflow.core.flow import GraphConfigError

    definitions = {}

    def bind(body, prefix):
        edges = []
        for index, edge in enumerate(body.edges):
            descriptor = catalogs.edge_types.get(edge.edge_type)
            path = f"{prefix}.edges[{index}]"
            if descriptor is None:
                raise GraphConfigError(f"{path}.edge_type references undeclared EdgeType '{edge.edge_type}'",
                                       "CONFIG.EDGE_TYPE.UNKNOWN", field=f"{path}.edge_type", source_path=body.source_path)
            if descriptor.runtime is None:
                raise GraphConfigError(f"{path}.edge_type requires an EdgeType with a runtime handler",
                                       "CONFIG.EDGE_TYPE.EXECUTION_REQUIRED", field=f"{path}.edge_type", source_path=body.source_path)
            native = catalogs.native_binding("edge_type", descriptor.id) or {}
            binding = _bind_parameters(edge, descriptor, native.get("bind"), path=path,
                                       source_path=body.source_path)
            edges.append(replace(edge, resolved_type=descriptor, binding=binding))
        return replace(body, edges=tuple(edges), nodeset_types=definitions)

    for key, definition in graph.nodeset_types.items():
        definitions[key] = replace(definition, graph=bind(definition.graph, f"nodeset_types.{key}.pipeline"))
    return bind(graph, "pipeline")
