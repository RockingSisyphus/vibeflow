"""Resources owned by one Python invocation of a prepared workflow."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TYPE_CHECKING

if TYPE_CHECKING:
    from vibeflow.core.descriptors import PluginDescriptor
    from vibeflow.targets.python.project.plugins import PluginRegistry
    from .planning import ExecutionPlan


@dataclass(frozen=True)
class RuntimeResources:
    source_roots: tuple[Path, ...]
    descriptors: tuple[PluginDescriptor, ...]
    create_plugins: Callable[[list[object] | None], PluginRegistry]
    bind_nodes: Callable[[Callable[[], ExecutionPlan]], ExecutionPlan]
    plugins_ready: Callable[[PluginRegistry], None] | None = None
