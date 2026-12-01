function copyStaticParams(value) {
  if (Array.isArray(value)) return value.map(copyStaticParams);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, copyStaticParams(item)]));
  }
  return value;
}

function executeStaticNodeSync(_program, block, index, node, implementation, inputs) {
  return runLifecycleSync(staticImplementationLifecycle(
    implementation, node, copyStaticParams(block.params[index]), inputs, block.state, false,
  ));
}

async function executeStaticNodeAsync(_program, block, index, node, implementation, inputs) {
  return runLifecycleAsync(staticImplementationLifecycle(
    implementation, node, copyStaticParams(block.params[index]), inputs, block.state, true,
  ));
}

function staticNodesetInputs(program, child, outputs, inputs, state, event) {
  emitTrace(state.root, "nodeset_enter", {nodeId: event.nodeId, nodePath: event.nodePath}, true);
  if (typeof outputs === "string") {
    throw vfError("VF_OUTPUT_CARDINALITY", outputs, state.workflow, {nodePath: event.nodePath});
  }
  const metadata = program.blocks[program.calls[child][0]][0];
  return rawInputsForChild(metadata.inputs, inputs, state.workflow, event.nodeId);
}

function staticNodesetOutputs(node, mapping, childOutputs, state, event) {
  const outputs = outputsFromChild(node, mapping, childOutputs, state);
  emitTrace(state.root, "nodeset_exit", {nodeId: event.nodeId, nodePath: event.nodePath}, true);
  return outputs;
}

function* staticNodesetLifecycle(executeBlock, hook, program, block, index, node, mapping, inputs, lease) {
  const {state} = block;
  const child = block.children[index];
  const event = staticNodeLocation(node, state);
  try {
    yield hook(state.root, "beforeNodeset", event);
    const initial = staticNodesetInputs(program, child, mapping, inputs, state, event);
    const result = yield executeBlock(program, child, initial, state.root, [...state.path, node.id], undefined, lease);
    const outputs = staticNodesetOutputs(node, mapping, result, state, event);
    yield hook(state.root, "afterNodeset", event);
    return outputs;
  } catch (cause) {
    const failure = recordExecutionFailure(state.root, cause, state.workflow, state.path, node.id);
    yield hook(state.root, "nodesetFailed", runtimeFailureDetails(failure, event), true);
    throw failure;
  }
}

function executeStaticNodesetSync(...args) {
  return runLifecycleSync(staticNodesetLifecycle(executeStaticBlockSync, invokeRuntimeHookSync, ...args));
}

function executeStaticNodesetAsync(...args) {
  return runLifecycleAsync(staticNodesetLifecycle(executeStaticBlockAsync, invokeRuntimeHookAsync, ...args));
}

function linkMapping(implementation, method, input, params, state) {
  const value = implementation[method](input, copyStaticParams(params));
  if (typeof value?.then === "function") {
    Promise.resolve(value).catch(() => {});
    throw vfError("VF_COMPLETION_MISMATCH", `${method} must be synchronous`, state.workflow);
  }
  assertObject(value, "VF_OUTPUT_SCHEMA", `${method} must return an object`, state.workflow);
  return value;
}

function linkedChildInputs(metadata, values, state, event) {
  if (!metadata.multiple_inputs?.length) return values;
  const initial = {...values};
  const multiple = new Map();
  for (const key of metadata.multiple_inputs) {
    if (!Object.hasOwn(values, key)) continue;
    if (!Array.isArray(values[key])) {
      throw vfError("VF_INPUT_REQUIRED", `linked Node input '${key}' must be an array`, state.workflow, {nodePath: event.nodePath});
    }
    multiple.set(key, values[key]);
  }
  Object.defineProperty(initial, __vfMultipleInputs, {value: multiple});
  return initial;
}

class LinkedChildRequest {
  constructor(inputs, segment, supervisor) {
    this.inputs = inputs;
    this.segment = segment;
    this.supervisor = supervisor;
  }
}

function* requestLinkedChild(inputs, segment, supervisor) {
  return yield new LinkedChildRequest(inputs, segment, supervisor);
}

function* runLinkedStrategy(steps, runChild, recordFailure, fail) {
  if (typeof steps?.next !== "function" || typeof steps[Symbol.iterator] !== "function") {
    if (typeof steps?.then === "function") Promise.resolve(steps).catch(() => {});
    fail("VF_AOT_FLOW_RUNTIME", "linked FlowKind runtime must return a synchronous generator");
  }
  try {
    let step = steps.next();
    while (!step.done) {
      if (!(step.value instanceof LinkedChildRequest)) {
        if (typeof step.value?.then === "function") Promise.resolve(step.value).catch(() => {});
        fail("VF_AOT_FLOW_RUNTIME", "linked FlowKind runtime must yield child requests using runChild");
      }
      const {inputs, segment, supervisor} = step.value;
      step = steps.next(yield* runChild(inputs, segment, supervisor));
    }
    return step.value;
  } catch (cause) {
    const failure = recordFailure(cause);
    try { steps.return(); }
    catch (cleanup) { recordFailure(cleanup, {cleanup: true}); }
    throw failure;
  }
}

function* staticLinkLifecycle(executeBlock, asynchronous, program, block, index, node, [implementation, composite], inputs, lease) {
  const {state} = block;
  const event = staticNodeLocation(node, state);
  const child = block.children[index];
  const metadata = program.blocks[program.calls[child][0]][0];
  const params = block.params[index];
  const path = [...state.path, node.id];
  const fail = (code, message) => { throw vfError(code, message, state.workflow, event); };
  function recordFailure(cause, options) {
    const {signal} = state.root;
    const error = isSignalCancellation(cause, signal)
      ? abortFailure(signal, state.workflow, event.nodePath, event.blockPath) : cause;
    return recordExecutionFailure(state.root, error, state.workflow, state.path, node.id, options);
  }
  function* runChild(values, segment, supervisor) {
    assertObject(values, "VF_INPUT_REQUIRED", "linked child inputs must be an object", state.workflow);
    if (segment !== undefined && (typeof segment !== "string" || !segment)) {
      fail("VF_AOT_FLOW_RUNTIME", "linked child trace segment must be a non-empty string");
    }
    const initial = linkedChildInputs(metadata, values, state, event);
    const childPath = segment === undefined ? path : [...path, segment];
    if (supervisor !== undefined) {
      if (!asynchronous) fail("VF_COMPLETION_MISMATCH", "supervised linked calls require async execution");
      return yield supervisor.runChild(
        () => executeBlock(program, child, initial, state.root, childPath, undefined, lease, supervisor),
        state.root.signal,
        recordFailure,
      );
    }
    return yield executeBlock(program, child, initial, state.root, childPath, undefined, lease);
  }

  emitTrace(state.root, "link_enter", event, true);
  let options;
  if (composite) {
    options = yield* staticImplementationLifecycle(
      implementation, node, copyStaticParams(params), inputs, state, asynchronous, false,
    );
    assertObject(options, "VF_OUTPUT_SCHEMA", "linked node must return an object containing composite options", state.workflow);
  }
  const mappedInputs = linkMapping(implementation, "link_inputs", inputs, params, state);
  let values;
  if (!composite) {
    values = yield* runChild(mappedInputs);
  } else {
    const [strategy, binding] = composite;
    if (typeof strategy !== "function") fail("VF_AOT_FLOW_RUNTIME", "linked FlowKind runtime has no callable export");
    const steps = strategy(Object.freeze({
      binding: copyStaticParams(binding),
      options,
      inputs: mappedInputs,
      childInputKeys: Object.freeze(metadata.inputs.map(port => port.key)),
      runChild: requestLinkedChild,
      validateOptions(schema, label) {
        const failure = validateJsonSchema(options, schema, label);
        if (failure) fail("VF_OUTPUT_SCHEMA", failure);
      },
      trace(kind, details = {}, boundary = false) {
        emitTrace(state.root, kind, {...details, ...event}, boundary);
      },
      fail,
    }));
    values = yield* runLinkedStrategy(steps, runChild, recordFailure, fail);
    assertObject(values, "VF_OUTPUT_SCHEMA", "linked FlowKind runtime must return an object for link_outputs", state.workflow);
  }
  const outputs = validateNodeOutputs(node, linkMapping(implementation, "link_outputs", values, params, state), state);
  emitTrace(state.root, "link_exit", event, true);
  return outputs;
}

function executeStaticLinkSync(...args) {
  return runLifecycleSync(staticLinkLifecycle(executeStaticBlockSync, false, ...args));
}

function executeStaticLinkAsync(...args) {
  return runLifecycleAsync(staticLinkLifecycle(executeStaticBlockAsync, true, ...args));
}
