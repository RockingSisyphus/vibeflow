"""Prepare and execute a checked Python source workflow in either entry mode."""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

from vibeflow.core.findings import HealthReport
from vibeflow.targets.python.project.check_session import python_check_scope
from vibeflow.targets.python.project.plugins import instantiate_lifecycle
from vibeflow.targets.python.project.registry import NodeRegistry
from vibeflow.targets.python.runtime.run_resources import RuntimeResources
from vibeflow.targets.python.runtime.errors import PlannedExecutionError
from vibeflow.targets.python.runtime.preparation import PreparedPythonWorkflow, bind_python_workflow, prepare_python_workflow
from vibeflow.targets.python.runtime.options import RuntimeOptions
from vibeflow.targets.python.runtime.summaries import summarize_mapping
from vibeflow.tooling.project.workspace_model import WorkspaceConfig

from .execution import (
    CheckedRunError, CheckedRunResult, _new_run_id, _ensure_trace_files, _checked_runtime_binding,
    _checked_run_refusal, _write_json, _write_refused_artifacts, checked_result,
)
from .preflight import write_preflight_artifacts
from .project.lifecycle import checked_runtime_plugins, select_lifecycle_bindings
from .project.prepared_graph import PreparedWorkspaceGraph
from .run_directory import prepare_run_dir, validate_run_id
from .run_observation import observed_checked_run
from .workspace_service import _environment_or_report, _prepare_workspace_graph, _validate_prepared_workspace_graph


@dataclass
class _SourceRun:
    config_path: str | Path
    prepared: PreparedWorkspaceGraph
    execution: PreparedPythonWorkflow
    registry: NodeRegistry
    run_dir: Path
    options: RuntimeOptions
    health: HealthReport

    def _record_plugins(self, runtime_plugins):
        self.health = replace(self.health, info={**self.health.info, "plugins": {"plugins": [
            *self.prepared.plugin_registry.to_dict()["plugins"], *runtime_plugins.to_dict()["plugins"],
        ]}})
        _write_json(self.run_dir / "health_report.json", self.health.to_dict())

    def _checked_binding(self, action):
        return _checked_runtime_binding(action, health_factory=lambda: self.health, run_dir=self.run_dir)

    @contextmanager
    def runtime(self, *, delegate_cli, workflow_session, workflow_instance_id):
        from vibeflow.targets.python.runtime.engine import PipelineRuntime
        from vibeflow.targets.python.sdk.loading import source_paths

        bindings = select_lifecycle_bindings(self.registry, plugin_types=("runtime",))

        def create_plugins(owned):
            return checked_runtime_plugins(
                lambda: instantiate_lifecycle(bindings, workflow_id=str(self.config_path),
                                              config_path=self.config_path, owned=owned),
                config_path=self.config_path, effective_policy=self.prepared.effective_policy, run_dir=self.run_dir,
            )

        resources = RuntimeResources(tuple(self.registry.source_roots), tuple(item.descriptor for item in bindings),
                                     create_plugins, self._checked_binding, self._record_plugins)
        try:
            with source_paths(resources.source_roots):
                plan = self._checked_binding(lambda: bind_python_workflow(
                    self.execution, source_roots=resources.source_roots, namespaces=self.registry.source_namespaces))
                runtime = PipelineRuntime(
                    plan.graph, registry=self.registry, run_dir=self.run_dir, runtime_options=self.options,
                    workflow_session=workflow_session, workflow_instance_id=workflow_instance_id,
                    delegate_cli=delegate_cli, _execution_plan=plan, _resources=resources,
                )
            yield runtime
        finally:
            _ensure_trace_files(self.run_dir)

    def finish(self, context, runtime):
        return checked_result(self.run_dir.name, self.run_dir, self.health, context, runtime.output_specs)

    async def execute_async(self, initial, *, delegate_cli, workflow_session, workflow_instance_id, signal):
        with self.runtime(delegate_cli=delegate_cli, workflow_session=workflow_session,
                          workflow_instance_id=workflow_instance_id) as runtime:
            context = await runtime.run_async(initial, signal=signal)
        return self.finish(context, runtime)


@contextmanager
def _prepare_run(config_path, *, workspace, initial, run_root, run_id,
                 runtime_options, delegate_cli, prepared_run_dir, entry, preparation):
    run_id = _new_run_id() if run_id is None else validate_run_id(run_id)
    if prepared_run_dir is None:
        run_dir = prepare_run_dir(run_root, run_id)
    else:
        run_dir = Path(prepared_run_dir)
        expected = (Path(run_root) if run_root is not None else Path("runs")) / run_id
        if run_dir != expected or not run_dir.is_dir():
            raise ValueError("_prepared_run_dir must be the already claimed directory for this checked run")
    _write_json(run_dir / "input_summary.json", summarize_mapping(initial or {}, include_mapping_keys=runtime_options.summary_keys))
    env = _environment_or_report(workspace, Path(config_path), preparation=preparation)
    if isinstance(env, HealthReport):
        raise _checked_run_refusal(run_id, run_dir, env)

    with python_check_scope(env.registry):
        prepared = _prepare_workspace_graph(Path(config_path), workspace=workspace, env=env,
                                            for_execution=True, entry=entry)
        if isinstance(prepared, HealthReport):
            raise _checked_run_refusal(run_id, run_dir, prepared)
        options = runtime_options
        _write_json(run_dir / "effective_policy.json", prepared.effective_policy.to_dict())
        health = _validate_prepared_workspace_graph(prepared, env=env, workspace=workspace,
            rule_phase="run", delegate_cli=delegate_cli)
        if health.status in {"FAIL", "ERROR"}:
            _write_refused_artifacts(run_dir, health)
            raise CheckedRunError(f"run refused: health status {health.status}", CheckedRunResult(run_id, run_dir, health))
        presentation = prepared.presentation_for(env.registry, workspace=workspace)
        try:
            execution = _checked_runtime_binding(lambda: prepare_python_workflow(
                prepared.compilation, registry=env.registry, global_config=prepared.resources.global_config,
                for_execution=True, allow_planned_stub=options.allow_planned_stub), health_factory=lambda: health, run_dir=run_dir)
        except PlannedExecutionError as error:
            failed = replace(health, status="FAIL", errors=(*health.errors, error.finding))
            write_preflight_artifacts(run_dir, presentation, failed)
            _ensure_trace_files(run_dir)
            raise CheckedRunError("run refused: planned nodes are not executable", CheckedRunResult(run_id, run_dir, failed)) from error
        write_preflight_artifacts(run_dir, presentation, health)
        yield _SourceRun(config_path, prepared, execution, env.registry, run_dir, options, health)


@observed_checked_run
def run_workspace_checked(
    config_path: str | Path, *, workspace: WorkspaceConfig, initial: Mapping[str, Any] | None = None,
    run_root: str | Path | None = None, run_id: str | None = None, runtime_options: object | None = None,
    delegate_cli: bool = False, workflow_session: object | None = None, workflow_instance_id: str | None = None,
    _prepared_run_dir: Path | None = None, preview_root: str | Path | None = None,
    entry: str | None = None, signal=None, _dispatch_async: bool = False, _preparation=None,
) -> CheckedRunResult:
    with _prepare_run(config_path, workspace=workspace, initial=initial, run_root=run_root, run_id=run_id,
                      runtime_options=runtime_options, delegate_cli=delegate_cli, prepared_run_dir=_prepared_run_dir,
                      entry=entry, preparation=_preparation) as run:
        if _dispatch_async and run.prepared.graph.entry_mode == "async":
            import asyncio
            return asyncio.run(run.execute_async(initial, delegate_cli=delegate_cli,
                workflow_session=workflow_session, workflow_instance_id=workflow_instance_id, signal=signal))
        with run.runtime(delegate_cli=delegate_cli, workflow_session=workflow_session,
                         workflow_instance_id=workflow_instance_id) as runtime:
            context = runtime.run(initial, signal=signal)
        return run.finish(context, runtime)


@observed_checked_run
async def run_workspace_checked_async(
    config_path: str | Path, *, workspace: WorkspaceConfig, initial: Mapping[str, Any] | None = None,
    run_root: str | Path | None = None, run_id: str | None = None, runtime_options: object | None = None,
    delegate_cli: bool = False, workflow_session: object | None = None, workflow_instance_id: str | None = None,
    _prepared_run_dir: Path | None = None, preview_root: str | Path | None = None,
    entry: str | None = None, signal=None, _preparation=None,
) -> CheckedRunResult:
    with _prepare_run(config_path, workspace=workspace, initial=initial, run_root=run_root, run_id=run_id,
                      runtime_options=runtime_options, delegate_cli=delegate_cli, prepared_run_dir=_prepared_run_dir,
                      entry=entry, preparation=_preparation) as run:
        return await run.execute_async(initial, delegate_cli=delegate_cli,
            workflow_session=workflow_session, workflow_instance_id=workflow_instance_id, signal=signal)
