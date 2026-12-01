"""Read-only JavaScript emission views over the canonical workflow IR."""

from __future__ import annotations

from typing import Any, Mapping

from vibeflow.block_compiler.model import BlockPlan, NodeCallPlan, WorkflowPlan
from vibeflow.targets.javascript.frontend.bindings import JavascriptBindingPlan, JavascriptCallBinding
from vibeflow.targets.javascript.frontend.emission_protocol import (
    BoundImplementationView,
    BoundInputView,
    BoundOutputView,
    BoundProviderView,
    BoundRequirementView,
    BoundRouteView,
    EmissionNode,
    EmissionWorkflow,
    copy_json,
    module_specifier,
    restore_properties_order,
    schema_order_path_key,
)
from vibeflow.targets.javascript.frontend.errors import AotPlanError
from vibeflow.targets.javascript.frontend.plan_validation import validate_javascript_plan


class _BoundContext:
    def __init__(
        self,
        plan: WorkflowPlan,
        bindings: JavascriptBindingPlan,
    ) -> None:
        self.plan = plan
        self.bindings = bindings
        self.blocks = {block.id: block for block in plan.blocks}
        self.calls = {item.path: item for item in bindings.calls}
        self.orders = {
            (item.source, item.path): item
            for item in bindings.schema_member_orders
        }
        self.schemas = {
            str(key): self.ordered_schema(("schemas", str(key)), value)
            for key, value in bindings.schemas.to_value().items()
        }
        self._validate()

    def _validate(self) -> None:
        validate_javascript_plan(self.plan)
        if self.plan.workflow_id != self.bindings.workflow_id:
            raise AotPlanError(
                "JavaScript binding workflow_id does not match WorkflowPlan"
            )
        if len(self.blocks) != len(self.plan.blocks):
            raise AotPlanError("WorkflowPlan contains duplicate block ids")
        if self.plan.entry_block not in self.blocks:
            raise AotPlanError("WorkflowPlan entry block does not exist")
        expected: dict[tuple[str, ...], NodeCallPlan] = {}
        for block in self.plan.blocks:
            for node in block.nodes:
                path = (*block.path, node.id)
                if path in expected:
                    raise AotPlanError(
                        f"WorkflowPlan contains duplicate call path "
                        f"'{'.'.join(path)}'"
                    )
                expected[path] = node
                binding = self.calls.get(path)
                if binding is None:
                    raise AotPlanError(
                        f"JavaScript binding is missing call '{'.'.join(path)}'"
                    )
                self._validate_call(path, node, binding)
                if node.child_block and node.child_block not in self.blocks:
                    raise AotPlanError(
                        f"child block '{node.child_block}' does not exist"
                    )
        extra = sorted(set(self.calls) - set(expected))
        if extra:
            raise AotPlanError(
                "JavaScript bindings contain unknown calls: "
                f"{['.'.join(path) for path in extra]}"
            )

    def _validate_call(
        self,
        path: tuple[str, ...],
        node: NodeCallPlan,
        binding: JavascriptCallBinding,
    ) -> None:
        location = ".".join(path)
        if binding.definition_id != node.definition_id:
            raise AotPlanError(
                f"JavaScript binding type mismatch at '{location}'"
            )
        if binding.implementation != node.implementation:
            raise AotPlanError(
                f"JavaScript binding source mismatch at '{location}'"
            )
        if binding.params.to_value() != node.params.to_value():
            raise AotPlanError(
                f"JavaScript binding params mismatch at '{location}'"
            )
        if binding.completion != node.completion:
            raise AotPlanError(f"JavaScript binding completion mismatch at '{location}'")
        if self.plan.entry_mode != "sync":
            return
        from vibeflow.core.workflows.coordination import synchronous_violation
        problem = synchronous_violation(node.completion)
        if problem:
            raise AotPlanError(
                f"sync workflow contains {problem} at '{location}'",
                code="VF_ENTRY_MODE_SUSPEND_IN_SYNC",
            )

    def ordered_schema(
        self,
        source: tuple[str, ...],
        value: object,
    ) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise AotPlanError(
                f"JavaScript schema '{'.'.join(source)}' must be an object"
            )
        copied = copy_json(value)
        assert isinstance(copied, dict)
        records = [
            record
            for (record_source, _path), record in self.orders.items()
            if record_source == source
        ]
        for record in sorted(records, key=schema_order_path_key):
            restore_properties_order(copied, record)
        return copied


class BoundNodeView:
    def __init__(
        self,
        context: _BoundContext,
        block: BlockPlan,
        source: NodeCallPlan,
        binding: JavascriptCallBinding,
        subplan: "BoundWorkflowView | None",
    ) -> None:
        self._block = block
        self._source = source
        self._binding = binding
        self.subplan = subplan

        self.requires = tuple(
            BoundRequirementView(item) for item in source.requires
        )
        self.provides = tuple(
            BoundProviderView(item) for item in source.provides
        )
        self.workflow_operations = source.workflow_operations.to_value()
        from vibeflow.core.config.scope import attach_global_config
        scope = binding.global_config.to_value() if binding.global_config is not None else None
        self.params = attach_global_config(binding.params.to_value(), scope)
        self.params_schema = _ordered_contract_schemas(
            context, binding, "params_schema"
        )
        self.implementation = (
            None
            if source.is_nodeset and not source.link_kind
            else BoundImplementationView(binding)
        )

    @property
    def path(self) -> tuple[str, ...]:
        return (*self._block.path, self._source.id)
    @property
    def id(self) -> str:
        return self._source.id
    @property
    def definition_id(self) -> str:
        return self._source.definition_id
    @property
    def join_policy(self) -> str:
        return self._source.join_policy
    @property
    def max_concurrency(self) -> int:
        return self._source.max_concurrency
    @property
    def is_nodeset(self) -> bool:
        return self._source.is_nodeset
    @property
    def link_kind(self):
        return self._source.link_kind
    @property
    def composite_runtime(self):
        return self._source.composite_runtime

    @property
    def composite_options(self):
        return self._source.composite_options.to_value()
    @property
    def completion(self) -> str:
        return self._source.completion
    @property
    def executor(self) -> str:
        return self._binding.executor

    @property
    def execution_lock(self):
        return self._source.execution_lock

    @property
    def flow_runtime(self):
        return self._source.flow_runtime

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = dict(
            id=self.id,
            definition_id=self.definition_id,
            requires=[item.to_dict() for item in self.requires],
            provides=[item.to_dict() for item in self.provides],
            params=dict(self.params),
            join_policy=self.join_policy,
            max_concurrency=self.max_concurrency,
            flow_kind=self._source.flow_kind,
            is_nodeset=self.is_nodeset,

            completion=self.completion,
            executor=self.executor,
            workflow_operations=self.workflow_operations,
        )
        if self.execution_lock is not None:
            payload["execution_lock"] = self.execution_lock.to_dict()
        if self.flow_runtime is not None:
            payload["flow_runtime"] = self.flow_runtime.to_dict()
        if self.implementation is not None:
            payload["implementation"] = self.implementation.to_dict()
        if self.subplan is not None:
            payload["subplan"] = self.subplan.to_dict()
        return payload


class BoundWorkflowView:
    """Read-only target view over the canonical workflow IR."""

    def __init__(
        self,
        context: _BoundContext,
        block: BlockPlan,
        workflow_id: str,
        *,
        active: tuple[str, ...],
    ) -> None:
        if block.id in active:
            raise AotPlanError(
                f"recursive block reference cannot target JS: {block.id}"
            )
        self.single_call = block.single_call
        self.link_inputs = block.link_inputs
        self.plan = context.plan
        self.runtime_plugins = context.bindings.runtime_plugins
        self.abi_version = context.plan.abi_version
        self.workflow_id = workflow_id
        self.entry_mode = context.plan.entry_mode
        self.named_entry_contracts = context.plan.named_entries if block.id == context.plan.entry_block else ()
        self.default_entry = context.plan.default_entry
        self.max_steps = block.max_steps
        self.execution_lock = block.execution_lock
        self.schemas = context.schemas
        self.inputs = tuple(BoundInputView(item, self.schemas.get(item.type)) for item in block.inputs)
        self.outputs = tuple(BoundOutputView(item, self.schemas.get(item.type)) for item in block.outputs)
        self._block = block
        self.routes = tuple(BoundRouteView(item) for item in block.routes)
        self.kind = block.kind
        self.order = tuple(block.order)
        self.entries = tuple(block.entries)
        self.exits = frozenset(block.exits)
        child_active = (*active, block.id)
        nodes: list[BoundNodeView] = []
        for node in block.nodes:
            path = (*block.path, node.id)
            subplan = (
                BoundWorkflowView(
                    context,
                    context.blocks[node.child_block],
                    f"{workflow_id}.{node.id}",
                    active=child_active,
                )
                if node.child_block
                else None
            )
            nodes.append(
                BoundNodeView(
                    context,
                    block,
                    node,
                    context.calls[path],
                    subplan,
                )
            )
        self.nodes = tuple(nodes)

    @property
    def readiness(self):
        return self._block.readiness

    @classmethod
    def from_plan(
        cls,
        plan: WorkflowPlan,
        bindings: JavascriptBindingPlan,
    ) -> "BoundWorkflowView":
        if not isinstance(plan, WorkflowPlan):
            raise TypeError("plan must be a WorkflowPlan")
        if not isinstance(bindings, JavascriptBindingPlan):
            raise TypeError("bindings must be a JavascriptBindingPlan")
        context = _BoundContext(plan, bindings)
        return cls(
            context,
            context.blocks[plan.entry_block],
            plan.workflow_id,
            active=(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "abi_version": self.abi_version,
            "workflow_id": self.workflow_id,
            "inputs": [item.to_dict() for item in self.inputs],
            "outputs": [item.to_dict() for item in self.outputs],
            "nodes": [item.to_dict() for item in self.nodes],
            "routes": [item.to_dict() for item in self.routes],
            "order": list(self.order),
            "entries": list(self.entries),
            "exits": sorted(self.exits),
            "max_steps": self.max_steps,
            **({"execution_lock": self.execution_lock.to_dict()} if self.execution_lock is not None else {}),
            "schemas": {
                key: dict(value)
                for key, value in sorted(self.schemas.items())
            },
            "entry_mode": self.entry_mode,
        }


def bound_workflow_view(
    plan: WorkflowPlan,
    bindings: JavascriptBindingPlan,
) -> BoundWorkflowView:
    return BoundWorkflowView.from_plan(plan, bindings)


def emission_payload(workflow: EmissionWorkflow) -> dict[str, Any]:
    """Serialize the canonical bound view for emission and its content hash."""

    return workflow.to_dict()


def bound_entry_view(workflow, entry):
    """Project the checked view using the compiler's saved entry membership."""
    from copy import copy
    from vibeflow.block_compiler.entries import project_block_entry
    result = copy(workflow)
    result._block = project_block_entry(workflow._block, entry)
    active = set(result._block.order)
    result.nodes = tuple(node for node in workflow.nodes if node.id in active)
    result.routes = tuple(BoundRouteView(route) for route in result._block.routes)
    result.order, result.entries = result._block.order, result._block.entries
    result.exits = frozenset(result._block.exits)
    result.inputs = tuple(BoundInputView(item, workflow.schemas.get(item.type)) for item in result._block.inputs)
    result.outputs = tuple(BoundOutputView(item, workflow.schemas.get(item.type)) for item in result._block.outputs)
    return result




def _ordered_contract_schemas(
    context: _BoundContext,
    binding: JavascriptCallBinding,
    contract_name: str,
) -> Mapping[str, Mapping[str, Any]]:
    raw = getattr(binding, contract_name).to_value()
    return {
        str(key): context.ordered_schema(
            ("calls", *binding.path, contract_name, str(key)),
            value,
        )
        for key, value in raw.items()
    }


__all__ = [
    "BoundNodeView",
    "BoundWorkflowView",
    "EmissionNode",
    "EmissionWorkflow",
    "bound_workflow_view",
    "emission_payload",
    "module_specifier",
]
