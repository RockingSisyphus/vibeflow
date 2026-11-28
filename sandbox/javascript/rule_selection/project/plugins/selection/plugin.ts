import {FlowKind,defineNodeType,definePlugin,defineRuleset} from "@vibeflow/plugin";
import {analyze,graphCheck,localCheck} from "./rules.ts";
const r0 = defineRuleset({"id": "selection.default", "workflow_default": true, "graph_scope": "current_graph", "calls": [{"id": "analyze", "rule_id": "selection.analyze", "params": {"label": "selection.default"}}, {"id": "check", "rule_id": "selection.graph_check"}], "relations": [{"source": "check", "target": "analyze", "kind": "requires", "bindings": {"coverage": "coverage"}}], "entrypoints": {"static": ["check"]}});
const r1 = defineRuleset({"id": "selection.child", "graph_scope": "current_graph", "calls": [{"id": "analyze", "rule_id": "selection.analyze", "params": {"label": "selection.child"}}, {"id": "check", "rule_id": "selection.graph_check"}], "relations": [{"source": "check", "target": "analyze", "kind": "requires", "bindings": {"coverage": "coverage"}}], "entrypoints": {"static": ["check"]}});
const r2 = defineRuleset({"id": "selection.whole", "graph_scope": "effective_subtree", "calls": [{"id": "analyze", "rule_id": "selection.analyze", "params": {"label": "selection.whole"}}, {"id": "check", "rule_id": "selection.graph_check"}], "relations": [{"source": "check", "target": "analyze", "kind": "requires", "bindings": {"coverage": "coverage"}}], "entrypoints": {"static": ["check"]}});
const r3 = defineRuleset({id:"selection.local",calls:[{id:"check",rule_id:"selection.local_check"}],
  entrypoints:{static:["check"]}});
const boundaryChecks = defineRuleset({id:"selection.boundary_checks",calls:[{id:"check",rule_id:"selection.local_check"}],
  entrypoints:{import:["check"],static:["check"]}});
const boundary = defineNodeType({id:"selection.boundary",flow_kind:FlowKind.TERMINAL,
  rulesets:["selection.boundary_checks"],presentation:{shape:"hex"}});
export const plugin = definePlugin({id:"selection.plugin",resources:[analyze,graphCheck,localCheck,r0,r1,r2,r3,boundaryChecks,boundary]});
