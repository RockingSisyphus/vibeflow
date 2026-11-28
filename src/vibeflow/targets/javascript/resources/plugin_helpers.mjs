// Native runtime support; assembled by frontend.templates.
function runtimePluginError(
  code,
  descriptor,
  hook,
  cause,
  workflow,
  location = {},
) {
  const suffix = hook ? ` hook '${hook}'` : "";
  return vfError(
    code,
    `runtime plugin '${descriptor.id}'${suffix} failed`,
    workflow,
    {
      nodePath: location.nodePath || "",
      blockPath: location.blockPath || "/",
      cause,
    },
  );
}

function runtimePluginContext(workflow, descriptor, root) {
  return Object.freeze({
    abiVersion: VIBEFLOW_PLUGIN_ABI,
    pluginId: descriptor.id,
    pluginType: "runtime",
    target: descriptor.target,
    workflowId: workflow.workflow_id,
    config: deepFreeze(descriptor.config || {}),
    signal: root.signal,
  });
}

function runtimePluginSummary(root, details = {}) {
  return deepFreeze({
    workflowId: root.workflowId,
    entryMode: root.workflow.entry_mode,
    ...details,
  });
}

class PluginCompletionError extends TypeError {
  constructor(message, returned) {
    super(message);
    this.settled = Promise.resolve(returned).catch(cause => { this.cause = cause; });
  }
}

function immediatePluginResult(value, message) {
  if (typeof value?.then === "function") throw new PluginCompletionError(message, value);
  return value;
}

function createRuntimePlugins(root, descriptors, factories) {
  for (const descriptor of descriptors) {
    throwIfAborted(root.signal, root.workflow);
    try {
      const factory = factories[descriptor.factory_index];
      if (typeof factory !== "function") throw new TypeError("plugin module does not export createPlugin()");
      const instance = immediatePluginResult(factory(runtimePluginContext(root.workflow, descriptor, root)),
        "createPlugin() must return a RuntimePlugin object");
      if (!instance || typeof instance !== "object" || Array.isArray(instance)) {
        throw new TypeError("createPlugin() must return a RuntimePlugin object");
      }
      root.runtimePlugins.push({descriptor, instance});
    } catch (cause) {
      throw runtimePluginError("VF_RUNTIME_PLUGIN_CREATE", descriptor, "createPlugin", cause, root.workflow);
    }
  }
}

function* runtimeHooks(root, asynchronous, hook, details = {}, preserveFailure = false) {
  const summary = runtimePluginSummary(root, details);
  for (const record of root.runtimePlugins) {
    try {
      const callback = record.instance[hook];
      if (typeof callback !== "function") continue;
      yield asynchronous
        ? Promise.resolve().then(() => pluginCompletion(record, callback.call(record.instance, summary)))
        : immediatePluginResult(callback.call(record.instance, summary), "sync runtime hook returned pending work");
    } catch (cause) {
      const failure = runtimePluginError("VF_RUNTIME_PLUGIN_HOOK", record.descriptor, hook, cause, root.workflow, summary);
      recordRunFailure(root, failure, {cleanup: preserveFailure});
      if (asynchronous && cause instanceof PluginCompletionError) yield cause.settled;
      if (!preserveFailure) throw failure;
    }
  }
}

function invokeRuntimeHookSync(root, ...args) {
  return runLifecycleSync(runtimeHooks(root, false, ...args));
}

function invokeRuntimeHookAsync(root, ...args) {
  return runLifecycleAsync(runtimeHooks(root, true, ...args));
}

function* disposeRuntimePlugins(root, asynchronous) {
  while (root.runtimePlugins.length) {
    const record = root.runtimePlugins.pop();
    try {
      const result = record.instance.dispose?.();
      yield asynchronous
        ? pluginCompletion(record, result)
        : immediatePluginResult(result, "sync runtime disposal returned pending work");
    } catch (cause) {
      const failure = runtimePluginError("VF_RUNTIME_PLUGIN_DISPOSE", record.descriptor, "dispose", cause, root.workflow);
      recordRunFailure(root, failure, {cleanup: true});
      if (asynchronous && cause instanceof PluginCompletionError) yield cause.settled;
    }
  }
}

function disposeRuntimePluginsSync(root) {
  return runLifecycleSync(disposeRuntimePlugins(root, false));
}

function disposeRuntimePluginsAsync(root) {
  return runLifecycleAsync(disposeRuntimePlugins(root, true));
}

function pluginCompletion(record, value) {
  if (record.descriptor.completion === "immediate") {
    return immediatePluginResult(value, "immediate runtime lifecycle returned pending work");
  }
  return value;
}
