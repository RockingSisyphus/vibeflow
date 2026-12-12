"""python default Rule combinations and phase entrypoints."""
from vibeflow.core.rules import RuleCall, RulesetDescriptor


def standard_rulesets():
    scopes = {"process": "none", "io": "terminal", "python_io": "python_io", "document": "python_io",
              "data_store": "python_io", "global_state": "global_state", "base_lib": "none"}
    rulesets = []
    for name, scope in scopes.items():
        calls = (RuleCall("effects", rule_id="vibeflow.no_side_effects", params={"effect_scope": scope}),
                 RuleCall("interface", rule_id="vibeflow.node_interface"),
                 RuleCall("async", rule_id="vibeflow.async_lifecycle"),
                 RuleCall("maintainability", rule_id="vibeflow.maintainability"),
                 RuleCall("imports", rule_id="vibeflow.import_side_effects", params={"effect_scope": scope}))
        if name != "base_lib":
            calls += (RuleCall("architecture", rule_id="vibeflow.node_architecture"),
                      RuleCall("inputs", rule_id="vibeflow.input_writes"))
        review_calls = ("effects", "maintainability") if name == "base_lib" else ("effects", "architecture", "inputs", "interface", "async", "maintainability")
        calls += (RuleCall("launch", rule_id="vibeflow.direct_workflow_launch"),)
        review_calls += ("launch",)
        if name != "base_lib":
            calls += (RuleCall("delegate", rule_id="vibeflow.callback_delegation"),)
            review_calls += ("delegate",)
        rulesets.append(RulesetDescriptor("vibeflow." + name, calls=calls,
                        entrypoints={"static": review_calls, "run": review_calls, "import": ("imports",)}))
    for name, scope in ([("plugin", "none")]):
        rulesets.append(RulesetDescriptor("vibeflow." + name, calls=(
            RuleCall("imports", rule_id="vibeflow.import_side_effects"),
            RuleCall("effects", rule_id="vibeflow.no_side_effects", params={"effect_scope":scope}),
            RuleCall("interface", rule_id="vibeflow.node_interface"),
                 RuleCall("async", rule_id="vibeflow.async_lifecycle"),
            RuleCall("maintainability", rule_id="vibeflow.maintainability")),
            entrypoints={"import":("imports",), "static":("effects","interface","maintainability"), "run":("effects","interface","maintainability")}))
    return tuple(rulesets)
