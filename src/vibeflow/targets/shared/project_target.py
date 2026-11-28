"""Project Target identifiers shared by workspace, resource and AOT contracts."""

from typing import Literal, get_args


ProjectTarget = Literal["python", "javascript"]
PROJECT_TARGET_CHOICES = get_args(ProjectTarget)
PROJECT_TARGETS = frozenset(PROJECT_TARGET_CHOICES)
PROJECT_TARGET_LABEL = " or ".join(repr(target) for target in PROJECT_TARGET_CHOICES)
