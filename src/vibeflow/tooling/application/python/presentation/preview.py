"""Publish the Python command's already prepared architecture facts."""
from pathlib import Path
from vibeflow.tooling.presentation.preview.exporter import publish_preview
from vibeflow.tooling.application.presentation_targets import preview_workspace
from vibeflow.tooling.presentation.viewer import install_for_record

def python_preview(prepared, *, config, workspace=None, preview_root=None, category="review", status="passed", check_status=None):
    workspace = preview_workspace(config, workspace)
    root = Path(preview_root or (workspace.root if workspace else Path(config).resolve().parent))
    from vibeflow.tooling.application.presentation_targets import prepare_targets
    preview, targets = prepare_targets(prepared.preview_data(), config=config, workspace=workspace, load_own_target=_load_own_target)
    record = publish_preview(root=root, category=category, status=status, **preview,
        check_status=check_status, target_graphs=targets, workspace=workspace)
    install_for_record(record)
    return record


def _load_own_target(path, workspace):
    from vibeflow.tooling.application.python.workspace_service import load_workspace_presentation

    presentation, health = load_workspace_presentation(path, workspace=workspace)
    if presentation is None:
        raise ValueError("target facts unavailable: " + str(health.to_dict()))
    return presentation.preview_data()
