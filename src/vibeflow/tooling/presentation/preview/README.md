<!-- vibeflow-directory-purpose -->
# Preview data

This directory owns architecture snapshot writers, append-only history, and maintenance commands. `catalog.py` defines the snapshot version. `tooling/application/presentation_targets.py` handles Target loading and workspace resolution. `presentation/viewer.py` installs the browser assets from `tools/workflow-viewer`. Generated histories and temporary workspaces stay outside maintained source.
