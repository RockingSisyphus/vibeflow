"""Connect a checked Python source or AOT invocation to a neutral host protocol."""
from collections.abc import Mapping
from functools import partial
import json
from pathlib import Path

from vibeflow.coordination.async_support import owned_thread
from vibeflow.core.workflows.entries import default_entry_name
from vibeflow.tooling.project.config_loader import ConfigLoadError, load_raw_config_document


def _preferred_entry(args_entry, declaration):
    if args_entry is not None:
        return args_entry
    if not isinstance(declaration, Mapping):
        return None
    entries = declaration.get("entries", {})
    default = declaration.get("default_entry", "")
    if isinstance(entries, Mapping) and isinstance(default, str):
        return default_entry_name(entries, default)
    return None


async def run_python(args):
    from vibeflow.coordination.host import run_host
    from vibeflow.targets.python.runtime.lifecycle import CancellationSignal
    signal = CancellationSignal()
    initial = json.loads(Path(args.input).read_text(encoding="utf-8")) if args.input else {}
    document_error = None
    document = None
    if args.bundle:
        from vibeflow.tooling.application.python.bundle import load_bundle
        bundle = load_bundle(args.bundle)
        workflow = bundle.data["workflow_reference"]
        declaration = bundle.workflow_descriptor
    else:
        bundle = None
        from vibeflow.tooling.project.workspace_loader import load_workspace_config, load_project_workspace
        workspace = load_workspace_config(Path(args.workspace)) if args.workspace else load_project_workspace(Path(args.config))
        config_path = Path(args.config).resolve()
        root = workspace.root_for_path(config_path)
        workflow = {"root":root.id, "path":config_path.relative_to(root.path).as_posix()}
        try:
            # Registration uses root metadata. The checked run expands imports
            # from this same document when the caller starts the workflow.
            document = load_raw_config_document(config_path)
        except ConfigLoadError as error:
            # The registered instance still reports a configuration failure to its caller.
            document_error = error
        declaration = document.data.get("pipeline", {}) if document is not None else {}

    preferred = _preferred_entry(args.entry, declaration)

    async def execute(client):
        if document_error is not None:
            raise document_error
        options = dict(initial={**initial, **client.inputs},
            entry=client.entry if client.entry is not None else preferred,
            workflow_session=client.session(), run_root=args.run_root, signal=signal)
        options["workflow_instance_id"] = client.id
        if bundle is not None:
            asynchronous = bundle.workflow.entry_mode == "async"
            run = partial(bundle.run_async if asynchronous else bundle.run, **options)
        else:
            from vibeflow.tooling.application.python.source_run import run_workspace_checked, run_workspace_checked_async
            from vibeflow.tooling.project.inventory import WorkflowDocument
            from vibeflow.tooling.project.preparation import ProjectPreparation

            preparation = ProjectPreparation(workspace, root=root, workflow=config_path,
                known_workflows=(WorkflowDocument(root.id, document),))
            options.update(workspace=workspace, preview_root=args.preview_root, _preparation=preparation)
            asynchronous = isinstance(declaration, Mapping) and declaration.get("entry_mode") == "async"
            run = partial(run_workspace_checked_async if asynchronous else run_workspace_checked, config_path, **options)
        result = await run() if asynchronous else await owned_thread(
            run, name="vibeflow-workflow", on_cancel=signal.request_stop)
        return result.public_outputs

    return await run_host(execute, workflow=workflow, stop=signal.request_stop, url=args.url,
                          identifier=args.id, entry=preferred if preferred and preferred.strip() else None)
