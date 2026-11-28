"""Fixed standard-plugin declarations and their native implementation bindings."""
from dataclasses import dataclass, replace
import inspect
from types import MappingProxyType

from vibeflow.core.descriptors.contributions import ContributionBuilder
from vibeflow.core.descriptors.models import RuleImplementationDescriptor, SourceLocator
from vibeflow.core.rules import RuleCall, RulesetDescriptor


_BUILTIN_PLUGIN_ID = "vibeflow.core"


def configured_rule_defaults(rule, configured, origin, *, factory):
    """Fill a native declaration's schema without replacing external defaults."""
    automatic = (origin is not None and origin.owner.plugin_id == _BUILTIN_PLUGIN_ID
        and origin.path == str(inspect.getsourcefile(factory))
        and origin.symbol == factory.__qualname__
        and origin.line == inspect.getsourcelines(factory)[1])
    return {name: value for name, value in configured.items()
            if name in rule.params_schema
            and (automatic or name not in rule.params_defaults)}


def _declaration_origin(factory):
    from vibeflow.core.descriptors.contributions import ResourceOrigin, ResourceOwner

    return ResourceOrigin(ResourceOwner("plugin", _BUILTIN_PLUGIN_ID),
        str(inspect.getsourcefile(factory)), inspect.getsourcelines(factory)[1],
        symbol=factory.__qualname__)


def plugin_declaration_ruleset():
    return RulesetDescriptor("vibeflow.plugin_declaration", calls=(
        RuleCall("imports", rule_id="vibeflow.import_side_effects"),
        RuleCall("maintainability", rule_id="vibeflow.maintainability"),
    ), entrypoints={"import": ("imports",), "static": ("maintainability",), "run": ("maintainability",)})


def make_standard_plugin(target_rulesets, target_handlers):
    """Build a Target catalog from the common Rule contracts and native adapters."""
    from vibeflow.core.descriptors.contributions import resource_kind
    from vibeflow.targets.shared.rule_support.graph import workflow_topic_resources, workflow_topic_handlers
    from vibeflow.targets.shared.rule_support.implementation import implementation_resources
    from vibeflow.targets.shared.rule_support.node import source_rule_resources
    from vibeflow.targets.shared.rule_support.source_quality import (
        source_quality_resources, source_quality_handlers, source_quality_ruleset,
    )
    from vibeflow.targets.shared.rule_support.workflow import (
        workflow_plan_resources, workflow_plan_handlers, workflow_ruleset,
    )

    rule_groups = [(factory, factory()) for factory in (
        source_rule_resources, implementation_resources, source_quality_resources,
        workflow_topic_resources, workflow_plan_resources,
    )]
    ruleset_groups = (
        (target_rulesets, target_rulesets()),
        (workflow_ruleset, (workflow_ruleset(),)),
        (plugin_declaration_ruleset, (plugin_declaration_ruleset(),)),
        (source_quality_ruleset, (source_quality_ruleset(),)),
    )
    origins = {}
    for factory, group in (*rule_groups, *ruleset_groups):
        origin = _declaration_origin(factory)
        origins.update({(resource_kind(item), item.id): origin for item in group})
    rules = tuple(item for _, group in rule_groups for item in group)
    rulesets = tuple(item for _, group in ruleset_groups for item in group)
    return make_builtin_plugin(rules, rulesets, {
        **source_quality_handlers(), **workflow_topic_handlers(),
        **workflow_plan_handlers(), **target_handlers,
    }, declaration_origins=origins)


@dataclass(frozen=True)
class BuiltinPlugin:
    id: str
    _contributions: object
    _bindings: object
    source: str
    session: object = None

    def contributions(self, config=None):
        return self._contributions._with_config(config)

    def bindings(self):
        return self._bindings

    def close(self):
        pass


def make_builtin_plugin(rules, rulesets, handlers, *, declaration_origins):
    """Pair fixed portable declarations with Target-owned native bindings."""
    from vibeflow.targets.shared.rule_support.governance import governance_resources, governance_handlers
    node_types = builtin_node_types() if rulesets else ()
    governance_rules, governance_sets = governance_resources(rules)
    rules, rulesets = (*rules, *governance_rules), (*rulesets, *governance_sets)
    handlers = {**handlers, **governance_handlers()}
    declaration_origins = dict(declaration_origins)
    origin = _declaration_origin(governance_resources)
    for kind, group in (("rule", governance_rules), ("ruleset", governance_sets)):
        declaration_origins.update({(kind, item.id): origin for item in group})
    source = str(inspect.getsourcefile(make_builtin_plugin))
    builder = ContributionBuilder(_BUILTIN_PLUGIN_ID, source=source)
    for node_type in node_types:
        builder.add(node_type)
    bindings = {}
    for descriptor in rules:
        check = handlers[descriptor.id]
        path = str(inspect.getsourcefile(check))
        symbol = check.__qualname__
        descriptor = replace(descriptor, handler="", implementations=(
            RuleImplementationDescriptor("python", SourceLocator("file", path, symbol)),))
        builder.add(descriptor, origin=declaration_origins[("rule", descriptor.id)])
        bindings[("rule", descriptor.id)] = check
    for descriptor in rulesets:
        builder.add(descriptor, origin=declaration_origins[("ruleset", descriptor.id)])
    return BuiltinPlugin(builder.id, builder.finish(), MappingProxyType(bindings), source)


def builtin_node_types():
    from vibeflow.core.constants import FlowKind
    from vibeflow.core.descriptors.node_types import NodeTypeDescriptor

    return tuple(NodeTypeDescriptor(f"vibeflow.type.{name}", display_name=label,
        flow_kind=kind, rulesets=(f"vibeflow.{ruleset}",), presentation=presentation)
        for name, label, kind, ruleset, presentation in (
            ("process", "Process", FlowKind.PROCESS, "process", {"shape": "rect", "parallel_shape": "dbl-circ"}),
            ("io", "IO", FlowKind.PROCESS, "io", {"shape": "lean-r"}),
            ("host_io", "Host IO", FlowKind.PROCESS, "python_io", {"shape": "lean-r"}),
            ("document", "Document", FlowKind.PROCESS, "document",
             {"shape": "doc", "fill": "#f0fdf4", "stroke": "#16a34a", "text": "#14532d"}),
            ("data_store", "Data Store", FlowKind.PROCESS, "data_store", {"shape": "cyl"}),
            ("preparation", "Preparation", FlowKind.PROCESS, "process", {"shape": "hex"}),
            ("terminal", "Terminal", FlowKind.TERMINAL, "process", {"shape": "stadium"}),
            ("decision", "Decision", FlowKind.DECISION, "process", {"shape": "diamond"}),
            ("workflow", "Workflow", FlowKind.WORKFLOW, "process", {"shape": "notch-rect"}),
            ("global_state", "Global State", FlowKind.GLOBAL_STATE, "global_state", {"shape": "cloud"}),
        ))


def project_plugin():
    """Project inventory governance has no dependency on either source Target."""
    return make_builtin_plugin((), (), {}, declaration_origins={})
