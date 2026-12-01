from __future__ import annotations

from vibeflow.block_compiler.model import WORKFLOW_ABI_VERSION
from vibeflow.targets.javascript.resources import read_text


def _base_runtime_source() -> str:
    names = ("runtime_helpers.mjs", "workflow_session.mjs", "plugin_helpers.mjs",
             "root_helpers.mjs", "status_helpers.mjs", "execution_helpers.mjs", "execution_locks.mjs",
             "static_scheduler.mjs", "static_composites.mjs")
    abi = f'export const VIBEFLOW_WORKFLOW_ABI = "{WORKFLOW_ABI_VERSION}";'
    return "\n".join((abi, *(read_text(name) for name in names)))


_BASE_RUNTIME_SOURCE = _base_runtime_source()


def runtime_source(sources):
    return "\n".join((_BASE_RUNTIME_SOURCE, *sources.inline))


ABORT_SIGNAL_DECLARATION = """\
export interface VibeFlowAbortSignal {
  readonly aborted: boolean;
  readonly reason: unknown;
  readonly onabort: ((event: any) => unknown) | null;
  throwIfAborted(): void;
  addEventListener(type: string, listener: any, options?: any): void;
  removeEventListener(type: string, listener: any, options?: any): void;
  dispatchEvent(event: any): boolean;
}
"""


DECLARATION_PREAMBLE = (
    """\
export type WorkflowTraceMode = "off" | "boundary" | "full";

"""
    + ABORT_SIGNAL_DECLARATION
    + """
export interface WorkflowRunStatus {
  readonly state: "starting" | "running" | "stopping" | "succeeded" | "failed";
  readonly error: string | null;
  readonly updated_at: string;
  readonly info?: readonly Readonly<Record<string, unknown>>[];
}

export interface WorkflowTraceEvent {
  readonly kind: string;
  readonly workflowId: string;
  readonly nodeId?: string;
  readonly nodePath?: string;
  readonly path?: readonly string[];
  readonly [key: string]: unknown;
}

export class VibeFlowWorkflowError extends Error {
  readonly code: string;
  readonly workflowId: string;
  readonly nodePath: string;
  readonly blockPath: string;
  readonly executionErrors?: readonly Error[];
  readonly cleanupErrors?: readonly Error[];
}
"""
)


__all__ = [
    "ABORT_SIGNAL_DECLARATION",
    "DECLARATION_PREAMBLE",
    "runtime_source",
]

WORKFLOW_CONTEXT_DECLARATION = read_text("workflow_contracts.d.ts")
