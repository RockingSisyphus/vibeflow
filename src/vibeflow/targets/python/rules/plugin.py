"""Native Python bindings contributed by the standard plugin."""

def python_rule_bindings():
    from vibeflow.targets.python.rules.node.effects import no_side_effects
    from vibeflow.targets.python.rules.node.import_side_effects import import_side_effects
    from vibeflow.targets.python.rules.node.maintainability import maintainability, source_implementation_handlers
    from vibeflow.targets.python.quality.analysis_metrics import PythonSourceAnalysis
    from vibeflow.targets.python.rules.node.node_interface import node_interface
    from vibeflow.targets.python.rules.node.async_lifecycle import async_lifecycle
    from vibeflow.targets.python.rules.node.node_architecture import node_architecture
    from vibeflow.targets.python.rules.node.input_writes import input_writes
    from vibeflow.targets.python.rules.graph.review import workflow_review
    analysis = PythonSourceAnalysis()
    from vibeflow.targets.python.quality.policy_parameters import source_policy_consumer
    source_implementations = {key:source_policy_consumer(value) for key,value in source_implementation_handlers(analysis).items()}
    return {
        **source_implementations,
        "vibeflow.workflow.review": workflow_review,
        "vibeflow.no_side_effects": source_policy_consumer(no_side_effects, sections=("imports",), effect_defaults=True),
        "vibeflow.import_side_effects": source_policy_consumer(import_side_effects, sections=("imports",)),
        "vibeflow.node_interface": node_interface,
        "vibeflow.async_lifecycle": async_lifecycle,
        "vibeflow.node_architecture": node_architecture,
        "vibeflow.input_writes": input_writes,
        "vibeflow.maintainability": source_policy_consumer(lambda context, inputs, params: maintainability(context, inputs, params, analysis=analysis)),
    }


def builtin_plugin():
    from vibeflow.targets.python.rulesets.standard import standard_rulesets
    from vibeflow.targets.shared.rule_support.plugin import make_standard_plugin

    return make_standard_plugin(standard_rulesets, python_rule_bindings())
