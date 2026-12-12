from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generic, Iterable, Iterator, Mapping, TypeVar

from vibeflow.core.descriptors.models import BaseLibDescriptor, DataSchemaDescriptor, NodeDescriptor, PluginDescriptor
from vibeflow.core.flow_kinds import FlowKindDescriptor
from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor


DescriptorT = TypeVar(
    "DescriptorT",
    NodeDescriptor,
    BaseLibDescriptor,
    DataSchemaDescriptor,

    PluginDescriptor,
)


@dataclass
class DescriptorCatalogError(ValueError):
    code: str
    message: str
    descriptor_id: str = ""
    source: str = ""
    previous_source: str = ""
    details: object = field(default_factory=dict)

    def __str__(self) -> str:
        locations = [
            value for value in (self.previous_source, self.source) if value
        ]
        suffix = f" ({' vs '.join(locations)})" if locations else ""
        return f"{self.code}: {self.message}{suffix}"


class _DescriptorCatalog(Generic[DescriptorT]):
    descriptor_label = "descriptor"
    descriptor_type: type[object] = object

    def __init__(self, descriptors: Iterable[DescriptorT] = ()) -> None:
        self._descriptors: dict[str, DescriptorT] = {}
        self._sources: dict[str, str] = {}
        self._frozen = False
        self._locations = {}
        self.source_roots: tuple[str, ...] = ()
        for descriptor in descriptors:
            self.register(descriptor)

    def register(
        self,
        descriptor: DescriptorT,
        *,
        source: str | None = None,
        source_location=None,
    ) -> None:
        if self._frozen:
            raise DescriptorCatalogError("DESCRIPTOR.FROZEN", "contributed catalogs are read-only")
        if not isinstance(descriptor, self.descriptor_type):
            raise DescriptorCatalogError(
                code="DESCRIPTOR.TYPE",
                message=(
                    f"{self.descriptor_label} catalog requires "
                    f"{self.descriptor_type.__name__}, got "
                    f"{type(descriptor).__name__}"
                ),
                source=str(source) if source is not None else "",
            )
        descriptor_id = self._descriptor_id(descriptor)
        source_text = str(source) if source is not None else ""
        previous = self._descriptors.get(descriptor_id)
        if previous is not None:
            prefix = "RULE.RESOURCE" if self.descriptor_label in {"rule", "ruleset"} else "DESCRIPTOR"
            code = (
                prefix + ".DUPLICATE"
                if previous == descriptor
                else prefix + ".CONFLICT"
            )
            description = (
                f"duplicate {self.descriptor_label} id '{descriptor_id}'"
                if code.endswith(".DUPLICATE")
                else f"conflicting {self.descriptor_label} id '{descriptor_id}'"
            )
            raise DescriptorCatalogError(
                code=code,
                message=description,
                descriptor_id=descriptor_id,
                source=source_text,
                previous_source=self._sources.get(descriptor_id, ""),
            )
        self._descriptors[descriptor_id] = descriptor
        self._sources[descriptor_id] = source_text
        self._locations[descriptor_id] = dict(source_location or {"path": source_text})

    def freeze(self) -> None:
        self._frozen = True

    def bind(self, bind_descriptor) -> None:
        """Resolve declaration references before freezing the selected catalog."""
        if self._frozen:
            raise DescriptorCatalogError("DESCRIPTOR.FROZEN", "contributed catalogs are read-only")
        for identifier, descriptor in self._descriptors.items():
            try:
                self._descriptors[identifier] = bind_descriptor(descriptor)
            except ValueError as exc:
                raise DescriptorCatalogError(
                    getattr(exc, "code", "DESCRIPTOR.INVALID"), str(exc), identifier, self.source_for(identifier),
                    details={"location": self.location_for(identifier), "field": getattr(exc, "field", "")},
                ) from exc

    def get(self, descriptor_id: str) -> DescriptorT | None:
        return self._descriptors.get(str(descriptor_id).strip())

    def require(self, descriptor_id: str) -> DescriptorT:
        normalized = str(descriptor_id).strip()
        descriptor = self.get(normalized)
        if descriptor is None:
            raise DescriptorCatalogError(
                code="DESCRIPTOR.UNKNOWN",
                message=f"unknown {self.descriptor_label} id '{normalized}'",
                descriptor_id=normalized,
            )
        return descriptor

    def available(self) -> tuple[str, ...]:
        return tuple(sorted(self._descriptors))

    def descriptors(self) -> tuple[DescriptorT, ...]:
        return tuple(
            self._descriptors[key] for key in self.available()
        )

    def location_for(self, descriptor_id):
        return dict(self._locations.get(str(descriptor_id).strip(), {}))

    def source_for(self, descriptor_id: str) -> str:
        return self._sources.get(str(descriptor_id).strip(), "")

    def __len__(self) -> int:
        return len(self._descriptors)

    def __iter__(self) -> Iterator[DescriptorT]:
        return iter(self.descriptors())

    def to_dict(self) -> dict[str, object]:
        return {
            descriptor_id: self._descriptors[descriptor_id].to_dict()
            for descriptor_id in self.available()
        }

    @staticmethod
    def _descriptor_id(descriptor: DescriptorT) -> str:
        return str(getattr(descriptor, "id")).strip()


class NodeCatalog(_DescriptorCatalog[NodeDescriptor]):
    descriptor_label = "node"
    descriptor_type = NodeDescriptor


class NodeTypeCatalog(_DescriptorCatalog):
    from vibeflow.core.descriptors.node_types import NodeTypeDescriptor
    descriptor_label = "node_type"
    descriptor_type = NodeTypeDescriptor


class FlowKindCatalog(_DescriptorCatalog):
    descriptor_label = "flow_kind"
    descriptor_type = FlowKindDescriptor


class EdgeTypeCatalog(_DescriptorCatalog):
    descriptor_label = "edge_type"
    descriptor_type = EdgeTypeDescriptor


class BaseLibCatalog(_DescriptorCatalog[BaseLibDescriptor]):
    descriptor_label = "base_lib"
    descriptor_type = BaseLibDescriptor


class SchemaRegistry(_DescriptorCatalog[DataSchemaDescriptor]):
    descriptor_label = "data schema"
    descriptor_type = DataSchemaDescriptor







class PluginCatalog(_DescriptorCatalog[PluginDescriptor]):
    descriptor_label = "plugin"
    descriptor_type = PluginDescriptor


class RuleCatalog(_DescriptorCatalog):
    descriptor_label = "rule"

    def __init__(self, descriptors=()) -> None:
        from vibeflow.core.rules.models import RuleDescriptor
        self.descriptor_type = RuleDescriptor
        super().__init__(descriptors)


class RulesetCatalog(_DescriptorCatalog):
    descriptor_label = "ruleset"

    def __init__(self, descriptors=()) -> None:
        from vibeflow.core.rules.models import RulesetDescriptor
        self.descriptor_type = RulesetDescriptor
        super().__init__(descriptors)


@dataclass(frozen=True)
class DescriptorCatalogs:
    nodes: NodeCatalog
    base_libs: BaseLibCatalog
    schemas: SchemaRegistry

    plugins: PluginCatalog = field(default_factory=PluginCatalog)
    node_types: NodeTypeCatalog = field(default_factory=NodeTypeCatalog)
    flow_kinds: FlowKindCatalog = field(default_factory=FlowKindCatalog)
    edge_types: EdgeTypeCatalog = field(default_factory=EdgeTypeCatalog)
    rules: RuleCatalog = field(default_factory=RuleCatalog)
    rulesets: RulesetCatalog = field(default_factory=RulesetCatalog)
    origins: object = field(default_factory=dict, repr=False, compare=False)
    native_bindings: Mapping[tuple[str, str, str], object] = field(default_factory=dict, repr=False, compare=False)
    plugin_settings: object = field(default_factory=dict, repr=False, compare=False)
    source_files: tuple[str, ...] = ()
    plugin_records: tuple = ()
    lifecycle_selections: tuple = ()
    source_load_states: object = field(default_factory=dict, repr=False, compare=False)
    source_roots: tuple[str, ...] = ()

    def native_binding(self, kind: str, resource_id: str) -> object | None:
        """Find a selected implementation through its declaration's owner."""
        from vibeflow.core.descriptors.contributions import RESOURCE_GROUPS

        group = RESOURCE_GROUPS.get(kind)
        if group is None:
            return None
        catalog = getattr(self, group)
        seen = set()
        while resource_id and resource_id not in seen:
            seen.add(resource_id)
            origin = self.origins.get((group, resource_id))
            if origin is not None:
                binding = self.native_bindings.get((origin.owner.plugin_id, kind, resource_id))
                if binding is not None:
                    return binding
            resource_id = getattr(catalog.get(resource_id), "handler", "")
        return None

    @classmethod
    def empty(cls) -> DescriptorCatalogs:
        return cls(
            nodes=NodeCatalog(),
            base_libs=BaseLibCatalog(),
            schemas=SchemaRegistry(),

            plugins=PluginCatalog(),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "nodes": self.nodes.to_dict(),
            "node_types": self.node_types.to_dict(),
            "flow_kinds": self.flow_kinds.to_dict(),
            "base_lib": self.base_libs.to_dict(),
            "data_schemas": self.schemas.to_dict(),

            "plugins": self.plugins.to_dict(),
            "rules": self.rules.to_dict(),
            "rulesets": self.rulesets.to_dict(),
        }

    @property
    def base_lib(self) -> BaseLibCatalog:
        return self.base_libs

    @property
    def data_schemas(self) -> SchemaRegistry:
        return self.schemas


DataSchemaRegistry = SchemaRegistry
