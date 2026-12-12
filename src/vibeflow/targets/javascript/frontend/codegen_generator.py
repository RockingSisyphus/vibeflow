from __future__ import annotations

from typing import Any, Mapping

from vibeflow.targets.javascript.frontend.codegen_common import Expression, StaticData, js
from vibeflow.core.workflows.entries import default_entry_name
from vibeflow.targets.javascript.frontend.emission_protocol import EmissionWorkflow


class StaticWorkflowEmitter:
    """Compile execution facts and static imports into module-local tables."""

    def __init__(
        self,
        *,
        workflow: EmissionWorkflow,
        payload: Mapping[str, Any],
        binding_expressions: Mapping[str, str],
        named_workflows=None,
        default_entry="",
    ) -> None:
        self.workflow = workflow
        self.payload = payload
        self.binding_expressions = binding_expressions
        self.named_workflows = named_workflows or {}
        self.default_entry = default_entry
        self.data = StaticData()
        self.blocks = []
        self.block_indices = {}
        self.calls = []

    def emit(self) -> str:
        root = self._register(self.workflow, self.payload, root=True)
        schemas = {key: self.data.share(value) for key, value in self.workflow.schemas.items()}
        asynchronous = self.workflow.entry_mode == "async"
        suffix = "Async" if asynchronous else "Sync"
        factory = f"createStaticWorkflow{suffix}"
        execute = f"executeStaticBlock{suffix}"
        entries = self.named_workflows or {"": self.workflow}
        declarations = []
        metadata_by_entry = [
            {**self._metadata(workflow), "workflow_id": workflow.workflow_id}
            for workflow in entries.values()
        ]
        self.data.count_uses((self.blocks, self.calls, schemas, metadata_by_entry))
        block_sources = self.data.write(self.blocks)
        call_sources = self.data.write(self.calls)
        schema_source = self.data.write(schemas)
        for index, metadata in enumerate(metadata_by_entry):
            metadata = self.data.write(metadata)
            declarations.append(
                f"const __vfEntryInvoke_{index} = {factory}({metadata}, __vfSchemaCatalog,"
                " __vfRuntimePluginDescriptors, __vfRuntimePluginFactories,"
                f" (inputs, root, path) => {execute}(__vfProgram, {root}, inputs, root, path, {index}));"
            )
        if self.named_workflows:
            pairs = ",".join(f"[{js(name)},__vfEntryInvoke_{index}]" for index, name in enumerate(entries))
            default = default_entry_name(entries, self.default_entry)
            declarations.extend([
                f"const __vfEntryInvocations = new Map([{pairs}]);",
                f"""function __vfInvokeWorkflow(inputs, options = {{}}) {{
  const invoke = __vfEntryInvocations.get(options.entry ?? {js(default)});
  if (!invoke) throw new Error('select a workflow entry: ' + [...__vfEntryInvocations.keys()].join(', '));
  return invoke(inputs, options);
}}""",
            ])
        else:
            declarations.append("""function __vfInvokeWorkflow(inputs, options = {}) {
  if (options.entry != null) throw new Error('unknown workflow entry: ' + options.entry);
  return __vfEntryInvoke_0(inputs, options);
}""")
        return "\n".join([
            self.data.declaration() if self.data.indices else "",
            f"const __vfSchemaCatalog = deepFreeze({schema_source});",
            f"const __vfProgram = {{blocks: {block_sources}, calls: {call_sources}}};",
            *declarations,
        ])

    def _ports(self, items):
        result = []
        for item in items:
            fields = item.to_dict()
            if "schema" in fields:
                fields["schema"] = self.data.share(fields["schema"])
            result.append(fields)
        return result

    def _metadata(self, workflow):
        return {
            "abi_version": workflow.abi_version,
            "node_order": [node.id for node in workflow.nodes],
            "inputs": self._ports(workflow.inputs),
            "outputs": self._ports(workflow.outputs),
            "max_steps": workflow.max_steps,
            "single_call": workflow.single_call,
            "multiple_inputs": workflow.link_inputs.multiple,
            **({"execution_lock": workflow.execution_lock.to_dict()} if workflow.execution_lock is not None else {}),
            "entry_mode": workflow.entry_mode,
        }

    def _register(self, workflow, payload, *, root=False):
        nodes = {node.id: node for node in workflow.nodes}
        indices = {name: index for index, name in enumerate(nodes)}
        outgoing = {name: [] for name in nodes}
        edges = {}
        runtime_ids = {}
        for route, recorded in zip(workflow.routes, payload["routes"], strict=True):
            runtime_ids[route] = recorded["runtime_id"]
            if route.schedule:
                pair = (route.source, route.target)
                edges.setdefault(pair, len(edges))
            outgoing[route.source].append(route)
        descriptors, params, children = [], [], {}
        for index, (node, raw) in enumerate(zip(nodes.values(), payload["nodes"], strict=True)):
            descriptors.append(self._node(
                node, raw, outgoing[node.id], nodes, indices, edges, runtime_ids, workflow.entry_mode,
            ))
            params.append(dict(node.params))
            if node.subplan is not None:
                children[str(index)] = self._register(node.subplan, raw["subplan"])

        variants = [
            self._entry(selected, indices, edges, named=root and bool(self.named_workflows))
            for selected in (self.named_workflows.values() if root and self.named_workflows else (workflow,))
        ]
        block = (None if root else self._metadata(workflow), descriptors, variants)
        # Descriptions contain static bindings. Workflow IDs, parameter templates and
        # child call references live in the separate call table.
        key = repr(block)
        if key not in self.block_indices:
            self.block_indices[key] = len(self.blocks)
            self.blocks.append(block)
        call = len(self.calls)
        self.calls.append((self.block_indices[key], workflow.workflow_id, self.data.share(params), children))
        return call

    def _node(self, node, raw, routes, nodes, indices, edges, runtime_ids, mode):
        from vibeflow.core.edge_facts import TARGET_INPUT

        outgoing = []
        for route in routes:
            plan = route.source_plan
            required = {port.type for port in nodes[route.target].requires}
            allowed = [port.key for port in node.provides if port.type in required and plan.transfers_output(port.key)]
            facts = {item.fact: item for item in plan.produces}
            outgoing.append((indices[route.target], edges.get((route.source, route.target)) if route.schedule else None,
                self.data.share(route.condition.to_dict()) if route.condition is not None else None,
                Expression(self.binding_expressions[runtime_ids[route]]), self.data.share({
                    "outputs": allowed, "config": plan.config.to_value(), "optionalTrigger": plan.optional_trigger,
                    "mustDeliver": TARGET_INPUT in facts and not facts[TARGET_INPUT].optional,
                    "events": [name.removeprefix("event.") for name in facts if name.startswith("event.")],
                })))
        target_count = len({route.target for route in routes if route.schedule})
        description = {
            "id": node.id,
            "definition_id": node.definition_id,
            "requires": self.data.share([item.to_dict() for item in node.requires]),
            "provides": self.data.share([item.to_dict() for item in node.provides]),
        }
        if node.execution_lock is not None:
            description["executionLock"] = self.data.share(node.execution_lock.to_dict())
        if node.flow_runtime is not None:
            description["flowScope"] = Expression(self.binding_expressions[raw["flow_runtime_id"]])
        if node.implementation is not None:
            description["source"] = self.data.share(node.implementation.to_dict())
        if node.completion == "suspend":
            description["completion"] = node.completion
        suffix = "Async" if mode == "async" else "Sync"
        if node.link_kind:
            binding = self.binding_expressions.get(str(raw.get("implementation_id")), "undefined")
            composite = None
            if node.composite_runtime is not None:
                composite = (Expression(self.binding_expressions[raw["composite_runtime_id"]]),
                             self.data.share(node.composite_options))
            operation = (Expression(f"executeStaticLink{suffix}"), (Expression(binding), composite))
        elif node.is_nodeset:
            operation = (Expression(f"executeStaticNodeset{suffix}"), self._nodeset_outputs(node))
        else:
            binding = self.binding_expressions.get(str(raw.get("implementation_id")), "undefined")
            operation = (Expression(f"executeStaticNode{suffix}"), Expression(binding))
        return (description, operation, outgoing,
                node.max_concurrency if target_count > 1 else None)

    def _nodeset_outputs(self, node):
        mappings = []
        for provider in node.provides:
            matches = [output for output in node.subplan.outputs if output.type == provider.type]
            if len(matches) != 1:
                return f"composite node {node.id!r} expected one body output contract of type {provider.type!r}, got {len(matches)}"
            mappings.append({"provider": provider.key, "alias": matches[0].alias})
        return self.data.share(mappings)

    def _entry(self, selected, indices, edges, *, named):
        checks = {}
        for node in selected.nodes:
            readiness = selected.readiness[node.id]
            seed = self.data.share([item.type for item in node.requires]) if readiness.seed_from_inputs else None
            checks[str(indices[node.id])] = (
                seed, readiness.policy, [edges[pair] for pair in readiness.tokens],
                self.data.share([item.type for item in node.requires if item.cardinality == "exactly_one"]),
            )
        return ([indices[name] for name in selected.entries], checks if named else list(checks.values()),
                [indices[name] for name in sorted(selected.exits)])
