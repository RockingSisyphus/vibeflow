"""Load prepared Python workflows without source checks or graph compilation."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from functools import partial
import json
from pathlib import Path
from threading import RLock

from vibeflow.block_compiler import workflow_plan_from_dict, WORKFLOW_ABI_VERSION, map_plan_sources
from vibeflow.core.descriptors.decode import decode_resource
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.core.descriptors.node_types import resolve_flow_kind, resolve_node_type
from vibeflow.core.findings import HealthFinding, HealthReport
from vibeflow.core.workflows.entries import WorkflowEntryError
from vibeflow.targets.python.project.registry import NodeRegistry, load_node_implementation
from vibeflow.targets.python.project.plugins import LifecycleBinding, instantiate_lifecycle
from vibeflow.targets.python.runtime.block_observation import graph_trace_failures
from vibeflow.targets.python.runtime.preparation import PreparedPythonWorkflow, bind_python_workflow, select_python_entry
from vibeflow.targets.python.runtime.run_resources import RuntimeResources
from vibeflow.targets.python.sdk.loading import load_plugin, source_paths
from vibeflow.targets.python.sdk.source_namespace import source_namespace
from vibeflow.tooling.application.python.bundle_manifest import PYTHON_AOT_FORMAT
from vibeflow.tooling.application.python.bundle_snapshot import decode_native_graph
from vibeflow.tooling.application.python.delegate_contract import apply_delegate_cli_findings


class PythonBundle:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.metadata = json.loads((self.path / 'vibeflow-build.json').read_text(encoding='utf-8'))
        if self.metadata.get('project_target') != 'python':
            raise ValueError('bundle is not a Python workflow')
        if self.metadata.get('format') != PYTHON_AOT_FORMAT or self.metadata.get('abi_version') != WORKFLOW_ABI_VERSION:
            raise ValueError('unsupported Python AOT format or workflow ABI; rebuild the bundle')
        self.data = json.loads((self.path / self.metadata['target_metadata']['bindings']).read_text(encoding='utf-8'))
        relocate = lambda value: str(self.path / value[len('@bundle/'):]) if isinstance(value,str) and value.startswith('@bundle/') else value
        self.workflow = map_plan_sources(workflow_plan_from_dict(self.data['workflow']),
            lambda source:replace(source,ref=relocate(source.ref)))
        flow_kinds = {key: decode_resource(value) for key, value in self.data['flow_kinds'].items()}
        self._node_types = {key: resolve_flow_kind(decode_resource(value), flow_kinds)
                            for key, value in self.data['node_types'].items()}
        self.prepared = PreparedPythonWorkflow(self.workflow,
            decode_native_graph(self.data['native_config'], relocate=relocate, node_types=self._node_types),
            self.data['globals'])
        self._root_block_trace_available = not graph_trace_failures(self.workflow)[self.workflow.entry_block]
        self.roots = tuple(self.path / value for value in self.data['source_roots'])
        # Fixed, relocated declarations belong to the bundle, not each Runtime.
        self._node_records = tuple(self._prepare_node(record) for record in self.data['nodes'])
        self._lifecycle_bindings = tuple(self._lifecycle_binding(record) for record in self.data['plugins'])
        self._plugin_bindings = {}
        self._bindings_lock = RLock()
        self._source_namespaces = {}
        for root, visible in self.data["source_import_roots"].items():
            source_namespace(self.path / root, namespaces=self._source_namespaces,
                source_roots=tuple(self.path / value for value in visible))

    @property
    def workflow_descriptor(self):
        return deepcopy(self.data['workflow_descriptor'])

    def _prepare_node(self, record):
        binding = record['binding']
        binding = dict(binding, path=self.path / binding['path'], load_root=self.path / binding['load_root'],
                       members=tuple(binding['export'].split('.')))
        descriptor = resolve_node_type(self._descriptor(record['descriptor']), self._node_types)
        return descriptor, binding, self._path(record['source']), record['source_line']

    def _plugin_source(self, record):
        source = dict(record['source'])
        if source['kind'] == 'file':
            source['ref'] = self._path(source['ref'])
        return self.path / record['root'], SourceLocator(**source)

    def _bindings(self, source):
        with self._bindings_lock:
            if source not in self._plugin_bindings:
                root, locator = source
                definition = load_plugin(locator, root=root, source_roots=self.roots, namespaces=self._source_namespaces)
                self._plugin_bindings[source] = definition.bindings()
            return self._plugin_bindings[source]

    def _registry(self):
        registry = NodeRegistry()
        for descriptor, binding, source, line in self._node_records:
            def resolve(binding=binding, key=descriptor.id):
                def load():
                    with source_paths((binding['load_root'], *self.roots)):
                        root = binding['load_root']
                        value = source_namespace(root, namespaces=self._source_namespaces,
                            source_roots=self.roots).load(binding['path'])
                        for part in binding['members']:
                            value = getattr(value, part)
                        return value
                return load_node_implementation(registry, key, binding['path'], binding['export'], load)
            registry.register(descriptor,loader=resolve,source=source,source_line=line)
        return registry

    def _lifecycle_binding(self, record):
        descriptor = self._descriptor(record['descriptor'])
        source = self._plugin_source(record['plugin'])
        return LifecycleBinding(descriptor, partial(self._resolve_runtime_factory, descriptor, source, record),
                                record['config'])

    def _resolve_runtime_factory(self, descriptor, source, record):
        factory = self._bindings(source).get(('plugin', descriptor.id))
        if factory is not None:
            return factory
        locator = descriptor.implementations[0].source
        module = source_namespace(source[0], namespaces=self._source_namespaces, source_roots=self.roots)
        factory = module.load(self.path / record['factory_path'])
        for part in locator.export.split('.'):
            factory = getattr(factory, part)
        return factory

    def create_runtime(self, *, runtime_options=None, workflow_session=None, run_dir=None,
                       node_config_overrides=None, global_config=None, delegate_cli=False, entry=None, workflow_instance_id=None):
        prepared = select_python_entry(self.prepared, entry)
        return self._create_runtime(prepared, options=self.effective_options(runtime_options),
            workflow_session=workflow_session, run_dir=run_dir, node_config_overrides=node_config_overrides,
            global_config=global_config, delegate_cli=delegate_cli, workflow_instance_id=workflow_instance_id)

    def _create_runtime(self, prepared, *, options, workflow_session=None, run_dir=None,
                        node_config_overrides=None, global_config=None, delegate_cli=False, workflow_instance_id=None):
        from vibeflow.targets.python.runtime.engine import PipelineRuntime
        from vibeflow.targets.python.runtime.helpers import require_executable_planned_calls
        from vibeflow.tooling.application.python.execution import _checked_runtime_binding
        from vibeflow.tooling.application.python.project.lifecycle import checked_runtime_plugins

        if self.data["runtime_options"]["allow_planned_stub"] and not options.allow_planned_stub:
            require_executable_planned_calls(prepared.workflow, allow_stub=False)
        run_dir = Path(run_dir) if run_dir is not None else Path("runs") / "vibeflow"
        registry = self._registry()
        if node_config_overrides or global_config is not None:
            prepared = self._bind_config(prepared, registry, node_config_overrides, global_config)
        plan = bind_python_workflow(
            prepared, source_roots=self.roots, namespaces=self._source_namespaces,
            root_block_trace_available=self._root_block_trace_available,
            source_hash_for_path=lambda path: self.metadata['files'][path.relative_to(self.path).as_posix()],
        )
        config_path = self.path / self.data['config_path']

        def create_plugins(owned):
            return checked_runtime_plugins(
                lambda: instantiate_lifecycle(self._lifecycle_bindings, workflow_id=str(config_path),
                                              config_path=config_path, owned=owned),
                config_path=config_path, effective_policy=self.data['health']['effective_policy'], run_dir=run_dir,
            )

        resources = RuntimeResources(
            self.roots, tuple(item.descriptor for item in self._lifecycle_bindings), create_plugins,
            lambda action: _checked_runtime_binding(action, health=self.health, run_dir=run_dir),
        )
        return PipelineRuntime(
            plan.graph, registry=registry, run_dir=run_dir, runtime_options=options,
            workflow_session=workflow_session, workflow_instance_id=workflow_instance_id,
            delegate_cli=delegate_cli, _execution_plan=plan, _resources=resources,
        )

    def _bind_config(self, prepared, registry, overrides, global_config):
        from vibeflow.core.config.binding import bind_graph_config
        from vibeflow.core.config.scope import ConfigBindingError, ConfigScope, normalize_node_config_overrides
        from vibeflow.targets.python.project.registry import NodeRegistryError
        from vibeflow.block_compiler.compiler import _block_id
        from vibeflow.block_compiler.model import freeze_json_object
        root_id = prepared.workflow.entry_block
        root = prepared.graph
        scope = global_config if global_config is not None else ConfigScope(values=prepared.globals[root_id])
        available = set(registry.available())
        try:
            overrides = normalize_node_config_overrides(overrides or {})
            config = bind_graph_config(root, lambda key: registry.descriptor(key) if key in available else None,
                global_config=scope, node_config_overrides=overrides, path_graph=self.prepared.graph)
        except ConfigBindingError as error:
            raise NodeRegistryError(str(error)) from error
        if config.findings:
            raise NodeRegistryError(config.findings[0].message, findings=config.findings)
        globals_by_block = {_block_id(path): values for path, values in config.scopes.items()}
        blocks = []
        for block in prepared.workflow.blocks:
            calls = []
            for call in block.nodes:
                bound = config.calls[(*block.path, call.id)]
                calls.append(replace(call, params=freeze_json_object(bound.params), max_concurrency=bound.max_concurrency,
                    workflow_operations=freeze_json_object(bound.operation_facts())))
            blocks.append(replace(block, nodes=tuple(calls)))
        return replace(prepared, workflow=replace(prepared.workflow, blocks=tuple(blocks)), globals=globals_by_block)

    def effective_options(self, overrides=None):
        from vibeflow.targets.python.runtime.options import merge_runtime_options
        return merge_runtime_options(self.data['runtime_options'], overrides)

    def _run_health(self, *, selected, delegate_cli):
        health = self.health
        if not delegate_cli:
            return health
        if not selected:
            stored = self.data['delegate_findings']
        else:
            stored = self.data['delegate_findings_by_entry'][selected]
        findings = tuple(HealthFinding(**item) for item in deepcopy(stored))
        return apply_delegate_cli_findings(health, findings)

    @contextmanager
    def _checked_invocation(self, initial, *, run_root, run_id, prepared_run_dir, runtime_options, entry, delegate_cli,
                            **runtime_arguments):
        from vibeflow.targets.python.runtime.observation import observe_run
        from vibeflow.targets.python.runtime.summaries import summarize_mapping
        from vibeflow.tooling.application.python.run_directory import prepare_run_dir
        from .execution import (
            CheckedRunError, CheckedRunResult, _ensure_trace_files, _new_run_id, _write_json,
            _checked_run_refusal,
        )
        from .reports import workflow_entry_error_report

        actual_id = _new_run_id() if run_id is None else run_id
        directory = prepared_run_dir or prepare_run_dir(run_root, actual_id)
        effective = self.effective_options(runtime_options)
        with observe_run(directory, effective):
            _write_json(directory / 'input_summary.json', summarize_mapping(dict(initial or {})))
            try:
                prepared = select_python_entry(self.prepared, entry)
            except WorkflowEntryError as error:
                health = workflow_entry_error_report(error, effective_policy=self.health.effective_policy)
                raise _checked_run_refusal(actual_id, directory, health) from error
            health = self._run_health(selected=prepared.workflow.selected_entry, delegate_cli=delegate_cli)
            _write_json(directory / 'health_report.json', health.to_dict())
            _write_json(directory / 'effective_policy.json', health.effective_policy)
            if health.status in {'FAIL', 'ERROR'}:
                raise CheckedRunError('bundle run refused: invalid delegated CLI contract',
                                      CheckedRunResult(actual_id, directory, health))
            runtime = self._create_runtime(prepared, options=effective, run_dir=directory,
                                           delegate_cli=delegate_cli, **runtime_arguments)
            try:
                yield runtime, actual_id, directory, health
            finally:
                _ensure_trace_files(directory)

    def run(self, initial=None, *, runtime_options=None, workflow_session=None, run_root=None, run_id=None,
            delegate_cli=False, node_config_overrides=None, global_config=None, _prepared_run_dir=None, entry=None,
            signal=None, workflow_instance_id=None):
        from .execution import checked_result

        with self._checked_invocation(
            initial, runtime_options=runtime_options, workflow_session=workflow_session, run_root=run_root,
            run_id=run_id, delegate_cli=delegate_cli, node_config_overrides=node_config_overrides,
            global_config=global_config, prepared_run_dir=_prepared_run_dir, entry=entry,
            workflow_instance_id=workflow_instance_id,
        ) as (runtime, actual_id, directory, health):
            context = runtime.run(initial, signal=signal)
            return checked_result(actual_id, directory, health, context, runtime.output_specs)

    async def run_async(self, initial=None, *, runtime_options=None, workflow_session=None, run_root=None, run_id=None,
                        delegate_cli=False, node_config_overrides=None, global_config=None, _prepared_run_dir=None, entry=None,
                        signal=None, workflow_instance_id=None):
        from .execution import checked_result

        with self._checked_invocation(
            initial, runtime_options=runtime_options, workflow_session=workflow_session, run_root=run_root,
            run_id=run_id, delegate_cli=delegate_cli, node_config_overrides=node_config_overrides,
            global_config=global_config, prepared_run_dir=_prepared_run_dir, entry=entry,
            workflow_instance_id=workflow_instance_id,
        ) as (runtime, actual_id, directory, health):
            context = await runtime.run_async(initial, signal=signal)
            return checked_result(actual_id, directory, health, context, runtime.output_specs)

    @property
    def health(self):
        report = deepcopy(self.data['health'])
        for key in ('errors', 'warnings', 'skipped'):
            report[key] = tuple(HealthFinding(**item) for item in report[key])
        return HealthReport(**report)

    def _path(self, value):
        return str(self.path / value[len('@bundle/'):]) if value.startswith('@bundle/') else value

    def _descriptor(self, value):
        value = deepcopy(value)
        for implementation in value.get('implementations',()):
            for source in (implementation['source'],*implementation.get('implementation_files',())):
                if source['kind'] == 'file':
                    source['ref'] = self._path(source['ref'])
        return decode_resource(value)


def load_bundle(path):
    return PythonBundle(path)
