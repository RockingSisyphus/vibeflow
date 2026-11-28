"""Assemble the JavaScript standard Rule Plugin."""
from vibeflow.targets.javascript.rules.node.handlers import javascript_source_bindings
from vibeflow.targets.javascript.rules.source_quality import javascript_project_bindings


def builtin_plugin():
    from vibeflow.targets.javascript.rulesets.standard import standard_rulesets
    from vibeflow.targets.shared.rule_support.plugin import make_standard_plugin

    return make_standard_plugin(standard_rulesets, {
        **javascript_source_bindings(), **javascript_project_bindings(),
    })
