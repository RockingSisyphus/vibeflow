// Native runtime support; assembled by frontend.templates.
function createRoot(workflow, schemas, normalized) {
  const instanceId=normalized.workflowInstanceId??Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)),value=>value.toString(16).padStart(2,"0")).join("");
  const controller = new AbortController();
  const parentSignal = normalized.signal;
  const propagate = () => controller.abort(parentSignal.reason);
  parentSignal?.addEventListener("abort", propagate, {once:true});
  if (parentSignal?.aborted) propagate();
  const root = {
    workflow,
    schemas,
    workflowId: workflow.workflow_id,
    identity: Object.freeze({self:()=>({id:instanceId})}),
    signal: controller.signal,
    traceMode: normalized.traceMode,
    onTrace: normalized.onTrace,
    statusStopping: normalized.statusStopping,
    statusUpdate: normalized.statusUpdate,
    kernelLog: normalized.kernelLog,
    workflowSession: normalized.workflowSession,
    controller,
    runtimePlugins: [],
    flowFailureObservers: new Map(),
  };
  const onAbort = () => {
    try { root.statusStopping?.(); }
    catch (error) { root.observationFailure ||= error; }
  };
  root.signal.addEventListener("abort", onAbort, {once:true});
  root.unsubscribeSignal = () => { root.signal.removeEventListener("abort", onAbort); parentSignal?.removeEventListener("abort", propagate); };
  return root;
}

function prepareWorkflowInvocation(workflow, schemas, options) {
  let normalized;
  try {
    normalized = normalizeOptions(workflow, options);
  } catch (cause) {
    throw ensureErrorLocation(cause, workflow, []);
  }
  const root = createRoot(workflow, schemas, normalized);
  try {
    throwIfAborted(root.signal, workflow);
    emitTrace(root, "run_start", {}, true);
    return root;
  } catch (cause) {
    root.unsubscribeSignal();
    throw ensureErrorLocation(cause, workflow, []);
  }
}

function assertWorkflowAbi(workflow) {
  if (workflow.abi_version !== VIBEFLOW_WORKFLOW_ABI) {
    throw vfError(
      "VF_INTERNAL",
      `generated workflow ABI '${workflow.abi_version}' is unsupported`,
      workflow,
    );
  }
}

function recordRunFailure(root, error, {cleanup = false} = {}) {
  if (!root.failure) {
    root.failure = root.signal.aborted && error.code !== "VF_ABORTED"
      ? abortFailure(root.signal, root.workflow) : error;
    root.controller.abort(root.failure);
  }
  const primary = root.failure;
  if (primary === error) return error;
  if (error.code === "VF_ABORTED") {
    for (const item of error.cleanupErrors || []) recordRunFailure(root, item, {cleanup: true});
    for (const item of error.executionErrors || []) recordRunFailure(root, item);
  } else if (!primary.cleanupErrors?.includes(error) && !primary.executionErrors?.includes(error)) {
    const field = cleanup || primary.code === "VF_ABORTED" ? "cleanupErrors" : "executionErrors";
    (primary[field] ||= []).push(error);
  }
  return error;
}

function recordExecutionFailure(root, cause, workflow = root.workflow, path = [], nodeId = "", options) {
  return recordRunFailure(root, ensureErrorLocation(cause, workflow, path, nodeId), options);
}

function runtimeFailureDetails(failure, location = {}) {
  return {...location, code: failure.code, message: failure.message};
}

function checkRootRun(root) {
  throwIfAborted(root.signal, root.workflow);
  if (root.observationFailure) throw root.observationFailure;
}

function finishRootRun(root, outputs) {
  if (!root.failure) {
    try { checkRootRun(root); }
    catch (cause) { recordExecutionFailure(root, cause); }
  }
  const failure = root.failure;
  if (failure) {
    for (const observer of root.flowFailureObservers.values()) {
      try { observer.report(failure); }
      catch (cause) { recordRunFailure(root, ensureErrorLocation(cause, root.workflow, []), {cleanup: true}); }
    }
    if (root.observationFailure && root.observationFailure !== failure.cause) {
      recordRunFailure(root, ensureErrorLocation(root.observationFailure, root.workflow, []), {cleanup: true});
    }
    if (failure.code !== "VF_TRACE_SINK_FAILED") {
      try { emitTrace(root, "run_failed", {code: failure.code, message: failure.message}, true); }
      catch (cause) { recordRunFailure(root, ensureErrorLocation(cause, root.workflow, []), {cleanup: true}); }
    }
    throw ensureErrorLocation(failure, root.workflow, []);
  }
  try { emitTrace(root, "run_end", {}, true); }
  catch (cause) { throw ensureErrorLocation(cause, root.workflow, []); }
  return outputs;
}

function* staticWorkflowLifecycle(workflow, schemas, plugins, factories, executeRoot, hook, dispose, asynchronous, inputs, options) {
  const root = prepareWorkflowInvocation(workflow, schemas, options);
  let outputs, pluginsReady = false;
  const lockLocation = {blockPath: "pipeline", path: []};
  try {
    try {
      const acquisition = acquireExecutionLock(root, workflow.execution_lock, null, lockLocation, asynchronous);
      root.executionLease = acquisition instanceof Promise ? yield acquisition : acquisition;
      checkRootRun(root);
      createRuntimePlugins(root, plugins, factories);
      pluginsReady = true;
      checkRootRun(root);
      yield hook(root, "beforeRun", {inputKeys: Object.keys(inputs || {}).sort()});
      checkRootRun(root);
      outputs = yield executeRoot(inputs, root, []);
      checkRootRun(root);
      yield hook(root, "afterRun", {outputKeys: Object.keys(outputs).sort()});
      checkRootRun(root);
    } catch (cause) {
      recordExecutionFailure(root, cause);
      if (pluginsReady) {
        yield hook(root, "runFailed", runtimeFailureDetails(root.failure), true);
      }
    } finally {
      try { yield dispose(root); }
      finally { releaseExecutionLock(root, root.executionLease, lockLocation); }
    }
    return finishRootRun(root, outputs);
  } finally {
    root.unsubscribeSignal();
  }
}

function createStaticWorkflow(run, hook, dispose, asynchronous, workflowMetadata, schemaCatalog, descriptors, factories, executeRoot) {
  const workflow = deepFreeze(workflowMetadata);
  const plugins = deepFreeze(descriptors);
  assertWorkflowAbi(workflow);
  return function invokeWorkflow(inputs, options) {
    return run(staticWorkflowLifecycle(
      workflow, schemaCatalog, plugins, factories, executeRoot, hook, dispose, asynchronous, inputs, options,
    ));
  };
}

function createStaticWorkflowSync(...setup) {
  return createStaticWorkflow(runLifecycleSync, invokeRuntimeHookSync, disposeRuntimePluginsSync, false, ...setup);
}

function createStaticWorkflowAsync(...setup) {
  return createStaticWorkflow(runLifecycleAsync, invokeRuntimeHookAsync, disposeRuntimePluginsAsync, true, ...setup);
}
