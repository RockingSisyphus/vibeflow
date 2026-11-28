"""Stable, language-neutral VibeFlow Core API."""

from __future__ import annotations

from vibeflow.core.compiler import (
    CompiledGraph,
    GraphCompileError,
    GraphCompiler,
    compile_core,
    explicit_flow_cycles,
)
from vibeflow.core.constants import (
    EFFECT_SCOPE_GLOBAL_STATE,
    EFFECT_SCOPE_NONE,
    EFFECT_SCOPE_TRUSTED,
    FlowKind,
    TARGET_FEATURE_EXECUTION_LOCKS,
    TARGET_FEATURE_GLOBAL_STATE,
)
from vibeflow.core.config.scope import (
    ConfigBindingError,
    ConfigScope,
    attach_global_config,
    config_override_conflicts,
    merge_config_scopes,
    node_invocation_scope,
    normalize_config_scope,
    normalize_node_config_overrides,
    scoped_node_params,
)
from vibeflow.core.contracts import (
    DataEnvelope,
    DataProvider,
    DataRequirement,
    PipelineInputSpec,
    PipelineOutputSpec,
    RunResult,
)
from vibeflow.core.flow import (
    EdgeSpec,
    ExecutionLockSpec,
    GraphConfig,
    GraphConfigError,
    NodeCallSpec,
    NodesetTypeSpec,
)
from vibeflow.core.findings import Finding, HealthFinding, HealthReport
from vibeflow.core.models import (
    CoreCompilation,
    CoreCompileRequest,
    ImplementationFact,
    ImplementationFacts,
    TargetFeatureSet,
    ValidatedWorkflow,
)
from vibeflow.core.config.node import (
    NodeConfigError,
    NodeConfigSpec,
    merge_node_config,
    normalize_node_config_spec,
)
from vibeflow.core.nodeset_dependencies import (
    NodesetDependency,
    NodesetDependencyGraph,
    NodesetDepthViolation,
    analyze_nodeset_dependencies,
    nodeset_dependency_cycles,
    nodeset_depth_violations,
)
from vibeflow.core.planned import PlannedBehavior


__all__ = [
    "CompiledGraph",
    "ConfigBindingError",
    "ConfigScope",
    "CoreCompilation",
    "CoreCompileRequest",
    "DataEnvelope",
    "DataProvider",
    "DataRequirement",
    "EdgeSpec",
    "EFFECT_SCOPE_GLOBAL_STATE",
    "EFFECT_SCOPE_NONE",
    "EFFECT_SCOPE_TRUSTED",
    "ExecutionLockSpec",
    "FlowKind",
    "TARGET_FEATURE_EXECUTION_LOCKS",
    "TARGET_FEATURE_GLOBAL_STATE",
    "ValidatedWorkflow",
    "analyze_nodeset_dependencies",
    "attach_global_config",
    "compile_core",
    "config_override_conflicts",
    "explicit_flow_cycles",
    "merge_config_scopes",
    "merge_node_config",
    "node_invocation_scope",
    "nodeset_dependency_cycles",
    "nodeset_depth_violations",
    "normalize_config_scope",
    "normalize_node_config_overrides",
    "normalize_node_config_spec",
    "scoped_node_params",
]
