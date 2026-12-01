"""Build a relocatable Python package from the checked common workflow plan."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
from pathlib import Path
import platform
import shutil

from vibeflow.core.findings import HealthReport
from vibeflow.targets.shared.aot import BuildResult, artifact_manifest, staged_build, write_manifest
from vibeflow.targets.python.runtime.preparation import prepare_python_workflow, bind_python_workflow
from vibeflow.targets.python.runtime.errors import PlannedExecutionError
from vibeflow.tooling.application.python.bundle_manifest import PYTHON_AOT
from vibeflow.tooling.application.python.bundle_snapshot import encode_native_graph
from vibeflow.tooling.application.python.delegate_contract import delegate_cli_contract_findings
from vibeflow.tooling.project.workspace_model import WorkspaceConfig


@dataclass(frozen=True)
class PythonBuildResult(BuildResult):
    health: HealthReport


class PythonBuildError(ValueError):
    def __init__(self, health: HealthReport):
        self.health = health
        self.code = health.errors[0].code if health.errors else "VF_BUILD_FAILED"
        super().__init__(health.errors[0].message if health.errors else f"workflow check ended with {health.status}")


@dataclass(frozen=True)
class PythonBuildRequest:
    workspace: str | Path | WorkspaceConfig
    config: str | Path
    out_dir: str | Path
    include: tuple[str, ...] = ()
    replace: bool = False
    runtime_options: object | None = None
    preview_root: str | Path | None = None


def build_python_aot(request: PythonBuildRequest) -> PythonBuildResult:
    from vibeflow.tooling.project.workspace_loader import load_workspace_config
    from vibeflow.tooling.application.python.workspace_service import (
        _environment_or_report, _prepare_workspace_graph, _validate_prepared_workspace_graph)
    from vibeflow.tooling.application.python.project.project_options import _workspace_runtime_options
    from vibeflow.targets.python.project.check_session import python_check_scope
    from vibeflow.core.descriptors.json_values import thaw_json

    workspace = request.workspace if isinstance(request.workspace, WorkspaceConfig) else load_workspace_config(request.workspace)
    config = Path(request.config).resolve()
    from vibeflow.tooling.project.preparation import ProjectPreparation
    preparation = ProjectPreparation(workspace, root=workspace.root_for_path(config),
        workflow=config, includes=request.include)
    environment = _environment_or_report(workspace,config,preparation=preparation)
    if isinstance(environment,HealthReport):
        raise PythonBuildError(environment)
    with python_check_scope(environment.registry):
        checked = _prepare_workspace_graph(config,workspace=workspace,env=environment)
        if isinstance(checked,HealthReport):
            raise PythonBuildError(checked)
        options = _workspace_runtime_options(config,workspace=workspace,overrides=request.runtime_options)
        health = _validate_prepared_workspace_graph(checked,env=environment,workspace=workspace,
            rule_phase='run')
        if health.status in {'FAIL','ERROR'}:
            raise PythonBuildError(health)
        compilation = checked.compilation
        try:
            prepared = prepare_python_workflow(compilation, registry=environment.registry,
                global_config=checked.resources.global_config, allow_planned_stub=options.allow_planned_stub)
        except PlannedExecutionError as error:
            raise PythonBuildError(replace(health, status="FAIL", errors=(*health.errors, error.finding))) from error
        native_plan = bind_python_workflow(prepared, source_roots=environment.registry.source_roots,
                                           namespaces=environment.registry.source_namespaces)
        framework = Path(__file__).resolve().parents[3]
        owner = workspace.root_for_path(config)
        # Preserve the project tree: root-local and project-qualified imports
        # must refer to the same files after relocation.
        destinations = {owner.path.resolve(): str(Path('shared') / owner.path.resolve().relative_to(workspace.root.resolve())),
                        workspace.root.resolve(): 'shared'}
        used = {call.definition_id for block in prepared.workflow.blocks for call in block.nodes
            if call.status != 'planned' and (not call.is_nodeset or call.link_kind)}
        from vibeflow.tooling.application.python.build_inputs import python_build_inputs
        inputs = python_build_inputs(environment.registry, used, checked.resources.resource_use, native_plan,
                                     flow_module_origins=prepared.flow_module_origins)
        from vibeflow.tooling.application.python.build_dependencies import implementation_packages, copy_implementation_packages
        dependency_roots, dependency_resources, bundled_modules = implementation_packages(inputs,
            roots=tuple(destinations), framework=framework)
        mappings = sorted(list(destinations.items())
            + list(dependency_roots) + [(framework,'_framework/vibeflow')],key=lambda item:len(str(item[0])),reverse=True)

        def relative(path):
            path = Path(path).resolve()
            for source,destination in mappings:
                if path.is_relative_to(source):
                    return str(Path(destination) / path.relative_to(source))
            raise ValueError(f'AOT implementation is outside the declared roots: {path}')

        def relocate(value):
            return '@bundle/' + relative(value) if value else value

        def descriptor_value(descriptor):
            value = descriptor.to_dict()
            for implementation in value.get('implementations',()):
                for source in (implementation.get('source',{}),*implementation.get('implementation_files',())):
                    if source.get('kind') == 'file' and Path(source['ref']).is_absolute():
                        source['ref'] = '@bundle/' + relative(source['ref'])
            return value

        from vibeflow.block_compiler import map_plan_sources
        def bundle_source(source):
            if source.kind in {'module', 'package'} and source.ref in bundled_modules:
                return replace(source, kind='file', ref='@bundle/' + bundled_modules[source.ref].as_posix())
            if source.kind not in {'native', 'catalog'} and Path(source.ref).is_absolute():
                return replace(source, ref=relocate(source.ref))
            return source

        prepared = replace(prepared, workflow=map_plan_sources(prepared.workflow, bundle_source))

        records = {record['id']:record for record in environment.registry.prepared_resources.records}
        def plugin_reference(plugin_id):
            record = records[plugin_id]
            source = thaw_json(record['source'])
            if source['kind'] == 'file' and Path(source['ref']).is_absolute():
                source['ref'] = '@bundle/' + relative(source['ref'])
            base = workspace.root if record.get('scope') == 'project' else workspace.root_by_id(record['root']).path
            return {'source':source,'root':destinations[base.resolve()]}

        registry = environment.registry
        nodes = []
        node_types = {}
        for key in sorted(used):
            descriptor = registry.descriptor(key)
            node_types[descriptor.node_type] = descriptor.type_descriptor.to_dict()
            info = registry.source_info(key)
            path, symbol, _, load_root = registry.source_locations[key]
            implementation = registry.native_binding("node", key)
            # Plugin exports retain the namespace that loaded the class, which
            # need not be the plugin owner's source-analysis directory.
            load_root = next((root for root, namespace in registry.source_namespaces.items()
                if getattr(implementation, '__module__', '').startswith(namespace.name + '.')), load_root)
            binding = {'path':relative(path),'export':symbol,'load_root':relative(load_root)}
            nodes.append({'descriptor':descriptor_value(descriptor),'binding':binding,
                'source':relocate(info.path),'source_line':info.line})
        plugins = []
        for selection in registry.prepared_resources.lifecycle_selections:
            if selection.get('status') == 'planned':
                continue
            descriptor = registry.prepared_resources.catalogs.plugins.require(selection['id'])
            if not checked.resources.resource_use.allows('plugin', descriptor.id):
                continue
            if descriptor.plugin_type != 'runtime':
                continue
            origin = registry.prepared_resources.catalogs.origins[('plugins',descriptor.id)]
            item = {'descriptor':descriptor_value(descriptor),'plugin':plugin_reference(origin.owner.plugin_id),
                'config':thaw_json(selection['config'])}
            if registry.native_binding("plugin", descriptor.id) is None:
                from vibeflow.tooling.application.python.project.declarations import _implementation_path
                owner = registry.resource_roots[('plugins',descriptor.id)]
                source = descriptor.implementations[0].source
                item['factory_path'] = relative(_implementation_path(source.kind,source.ref,owner.path,registry.source_roots))
            plugins.append(item)

        delegate_findings = delegate_cli_contract_findings(compilation.workflow.graph)
        from vibeflow.core.workflows.entries import project_entry
        delegate_entries = {
            name: [finding.to_dict() for finding in delegate_cli_contract_findings(
                project_entry(compilation.workflow.graph, compilation.compiled_graph, name)[0])]
            for name in compilation.workflow.graph.entries}
        native_config, planned_types = encode_native_graph(prepared.graph, relocate=relocate)
        node_types.update(planned_types)
        flow_kinds = registry.prepared_resources.catalogs.flow_kinds
        kind_ids = sorted({definition["flow_kind"] for definition in node_types.values()})
        data = dict(workflow_reference={"root":workspace.root_for_path(config).id, "path":config.relative_to(workspace.root_for_path(config).path).as_posix()}, resource_use=checked.resources.resource_use.to_dict(),
            delegate_findings=[finding.to_dict() for finding in delegate_findings], delegate_findings_by_entry=delegate_entries,
            workflow=prepared.workflow.to_dict(),
            native_config=native_config, globals=thaw_json(prepared.globals),
            source_roots=list(dict.fromkeys([*destinations.values(),*(destination for _,destination in dependency_roots)])),
            source_import_roots={relative(root):[relative(path) for path in namespace.roots]
                                 for root,namespace in registry.source_namespaces.items()},
            nodes=nodes,node_types=node_types,
            flow_kinds={kind: flow_kinds.require(kind).to_dict() for kind in kind_ids}, plugins=plugins,
            config_path=relative(config),runtime_options=asdict(options),health=health.to_dict())
        from vibeflow.tooling.application.python.build_files import python_bundle_files, copy_python_framework
        files = python_bundle_files(workspace, environment.registry, config, inputs,
            out_dir=Path(request.out_dir).resolve(), include=request.include)
        used_nodesets = {call.nodeset_type_id for block in prepared.workflow.blocks for call in block.nodes if call.child_block}
        sources = (prepared.graph.nodeset_types[key].graph.source_path for key in used_nodesets)
        files = tuple(sorted({*files, *(Path(path) for path in (prepared.graph.source_path, *sources) if path)}))
        from vibeflow.tooling.presentation.preview.diagnostics import incidental_preview, preview_operation
        from vibeflow.tooling.application.python.presentation.preview import python_preview
        def publish_build_preview():
            presentation = checked.presentation_for(environment.registry, workspace=workspace)
            return python_preview(presentation, config=config, workspace=workspace,
                preview_root=request.preview_root, category="build", status="building", check_status=health.status)
        preview_record = incidental_preview(publish_build_preview)
        with preview_operation(preview_record), staged_build(
            request.out_dir, replace=request.replace, contract=PYTHON_AOT
        ) as staging:
            copy_python_framework(staging/'_framework/vibeflow')
            from vibeflow.tooling.project.workflow_launches import write_bundle_launches
            from vibeflow.core.workflows.coordination import plan_workflow_operations, workflow_descriptor
            from vibeflow.core.workflows.references import launch_declarations
            data['workflow_descriptor'] = workflow_descriptor(prepared.workflow, data['workflow_reference'])
            launches = launch_declarations(plan_workflow_operations(prepared.workflow), caller=data['workflow_reference'])
            write_bundle_launches(staging, launches, base=relative(workspace.root_for_path(config).path), workflow=data["workflow_reference"])
            copy_implementation_packages(dependency_resources,staging)
            for source in files:
                target = staging / relative(source)
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,target)
            (staging/'python-workflow.json').write_text(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",", ":"),allow_nan=False)+'\n',encoding='utf-8')
            (staging/'run.py').write_text("from pathlib import Path\nimport sys\nsys.dont_write_bytecode = True\nROOT = Path(__file__).resolve().parent\nsys.path.insert(0, str(ROOT / '_framework'))\nfrom vibeflow.tooling.application.python.bundle_cli import main\nif __name__ == '__main__':\n    raise SystemExit(main(ROOT))\n",encoding='utf-8')
            manifest = artifact_manifest(staging,workflow=prepared.workflow,contract=PYTHON_AOT,entry='run.py',
                plan_sha256=hashlib.sha256(prepared.workflow.to_json().encode()).hexdigest(),
                target_metadata=dict(target='python',profile='python-package',toolchain={'python':platform.python_version()},bindings='python-workflow.json'))
            write_manifest(staging,manifest)
        output = Path(request.out_dir).resolve()
        return PythonBuildResult(output,output/'run.py',output/'vibeflow-build.json',{'python':platform.python_version()},
            tuple([*manifest['files'],'vibeflow-build.json']), health)
