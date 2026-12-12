// The emitter prepares entry and route facts. All mutable scheduling data belongs
// to a single block invocation.
function openStaticBlock(program, callIndex, initial, root, path, entry, workflow, executionLease) {
  const [blockIndex, , params, children] = program.calls[callIndex];
  const [, nodes, variants] = program.blocks[blockIndex];
  const [starts, checks, exits] = variants[entry ?? 0];
  const state = createStaticState(workflow, initial, root, path);
  for (let index = 0; index < nodes.length; index += 1) {
    const node = nodes[index][0];
    initializeInbox(state, node.id);
    const seed = checks[index]?.[0];
    if (seed !== null && seed !== undefined) seedInbox(state, node.id, seed);
  }
  return {
    nodes, params, children, checks, exits, reachedExit: false, state, executionLease,
    pending: new Map(starts.map(index => [index, new Set()])),
    activeDispatches: new Map(),
  };
}

function staticTriggerReady(block, index) {
  const check = block.checks[index];
  if (check === undefined) return false;
  const [, policy, edges] = check;
  const {activeEdges} = block.state;
  if (policy === "all") return edges.every(edge => activeEdges.has(edge));
  if (policy === "any_active") return edges.some(edge => activeEdges.has(edge));
  return true;
}

function canStartStaticNode(block, index, dispatches) {
  for (const dispatch of dispatches) {
    if (dispatch.active >= dispatch.limit) return false;
  }
  if (!staticTriggerReady(block, index)) return false;
  const [, , , required] = block.checks[index];
  const inbox = block.state.inboxes[block.nodes[index][0].id];
  return required.every(type => inbox.some(item => item.type === type));
}

function startStaticNode(block, index, node, invocationState) {
  const {state, pending, activeDispatches} = block;
  if (state.stepCount >= state.workflow.max_steps) {
    throw vfError("VF_MAX_STEPS", "workflow exceeded max_steps", state.workflow);
  }
  state.stepCount += 1;
  const inputs = prepareStaticNode(node, invocationState);
  const [, policy, edges] = block.checks[index];
  if (policy === "all") {
    for (const edge of edges) state.activeEdges.delete(edge);
  }
  const dispatches = pending.get(index);
  for (const dispatch of dispatches) dispatch.active += 1;
  activeDispatches.set(index, dispatches);
  pending.delete(index);
  return inputs;
}

function releaseStaticDispatch(block, index) {
  for (const dispatch of block.activeDispatches.get(index) || []) dispatch.active -= 1;
  block.activeDispatches.delete(index);
}

function activateStaticRoutes(block, index, outputs, inputs) {
  const [node, , routes, limit] = block.nodes[index];
  const {state, pending} = block;
  if (block.exits.includes(index)) block.reachedExit = true;
  const values = conditionValues(inputs, outputs ?? {});
  const envelopes = outputs === null ? [] : outputEnvelopes(node, outputs);
  for (const envelope of envelopes) recordCandidate(state, envelope);
  for (const [, edge, condition, , contract] of routes) {
    if (edge !== null && (condition !== null || contract.optionalTrigger)) state.activeEdges.delete(edge);
  }
  const targets = new Set();
  const transfers = new Map();
  for (const [target, edge, condition, handler, contract] of routes) {
    if (block.checks[target] === undefined) continue;
    if (condition !== null && !conditionMatches(condition, values)) continue;
    const targetId = block.nodes[target][0].id;
    const available = envelopes.filter(item => contract.outputs.includes(item.key)).map(item => item.key);
    let decision;
    try {
      decision = immediatePluginResult(handler(Object.freeze({source: node.id, target: targetId,
        available: Object.freeze(available), values: Object.freeze({...values}),
        config: deepFreeze(contract.config)})), "EdgeType must decide immediately");
      if (!decision || typeof decision !== "object" || Array.isArray(decision)
          || Object.keys(decision).some(key => !["trigger", "outputs", "events"].includes(key))) {
        throw new TypeError("return an immediate decision containing trigger, outputs or events");
      }
      const {trigger = false, outputs: delivered = [], events = []} = decision;
      if (typeof trigger !== "boolean") throw new TypeError("trigger must be a boolean");
      if (trigger && edge === null) throw new TypeError("trigger was not declared in produces");
      if (!trigger && edge !== null && !contract.optionalTrigger) {
        throw new TypeError("the declared trigger may only be omitted when optional");
      }
      if (!Array.isArray(delivered) || delivered.some(key => !available.includes(key))) {
        throw new TypeError("outputs must name available outputs declared by the edge");
      }
      if (contract.mustDeliver && new Set(delivered).size !== available.length) {
        throw new TypeError("the declared output delivery may only be omitted when optional");
      }
      if (!Array.isArray(events) || events.some(name => !contract.events.includes(name))) {
        throw new TypeError("events must be declared in produces");
      }
      decision = {trigger, delivered, events};
    } catch (cause) {
      throw vfError("VF_EDGE_RUNTIME", `edge '${node.id} -> ${targetId}' handler failed: ${cause.message}`,
        state.workflow, {nodePath: nodePath(state, node.id), cause});
    }
    if (decision.trigger) {
      state.activeEdges.add(edge);
      targets.add(target);
      emitTrace(state.root, "edge_activated", {source: node.id, target: targetId, path: state.path});
    }
    if (decision.delivered.length) {
      if (!transfers.has(targetId)) transfers.set(targetId, new Set());
      for (const key of decision.delivered) transfers.get(targetId).add(key);
    }
    for (const event of decision.events) emitTrace(state.root, event, {source: node.id, target: targetId, path: state.path});
  }
  for (const [targetId, accepts] of transfers) {
    deliverStatic(envelopes, state, targetId, accepts);
  }
  // Only scheduling routes create triggers. A blocked trigger remains pending
  // so an independent transfer can satisfy its requirements on a later turn.
  const dispatch = limit === null ? null : {limit, active: 0};
  for (const target of targets) {
    if (!pending.has(target)) pending.set(target, new Set());
    if (dispatch !== null) pending.get(target).add(dispatch);
  }
}

function staticNodeLocation(node, state) {
  return {nodeId: node.id, nodePath: nodePath(state, node.id), blockPath: formatBlockPath(state.path)};
}

function* runStaticNodeOperation(execute, program, block, index, node, target, inputs, lease, event, asynchronous) {
  const {state} = block;
  const root = state.root;
  const scopeError = (message, cause) => vfError("VF_AOT_FLOW_RUNTIME", message, state.workflow, {...event, cause});
  let close;
  try {
    close = immediatePluginResult(node.flowScope({
      location: event, lock: lockDetails(lease), failureObservers: root.flowFailureObservers,
      emit: (kind, details) => emitTrace(root, kind, details, true),
    }), "FlowKind scope must return a cleanup function immediately");
    if (typeof close !== "function") throw new TypeError("FlowKind scope must return a cleanup function");
  } catch (cause) {
    if (asynchronous && cause instanceof PluginCompletionError) yield cause.settled;
    throw scopeError("FlowKind scope could not be opened", cause);
  }
  let failure;
  try {
    return yield execute(program, block, index, node, target, inputs, lease);
  } catch (cause) {
    failure = recordExecutionFailure(state.root, cause, state.workflow, state.path, node.id);
    throw failure;
  } finally {
    try {
      const result = close(Boolean(failure));
      yield asynchronous ? result : immediatePluginResult(result, "sync FlowKind scope cleanup returned pending work");
    }
    catch (cause) {
      const cleanup = scopeError("FlowKind scope cleanup failed", cause);
      if (!failure) throw cleanup;
      recordRunFailure(root, cleanup, {cleanup: true});
    }
  }
}

function* staticNodeLifecycle(program, block, index, hook, asynchronous, invocationRoot) {
  const state = invocationRoot ? {...block.state, root: invocationRoot} : block.state;
  const invocation = invocationRoot ? {...block, state} : block;
  const [node, [execute, target]] = block.nodes[index];
  const location = staticNodeLocation(node, state);
  const event = {...location, type: node.definition_id};
  let lease;
  try {
    const inputs = startStaticNode(block, index, node, state);
    const acquisition = acquireExecutionLock(state.root, node.executionLock, block.executionLease, event, asynchronous);
    lease = acquisition instanceof Promise ? yield acquisition : acquisition;
    throwIfAborted(state.root.signal, state.workflow, event.nodePath, event.blockPath);
    yield hook(state.root, "beforeNode", event);
    if (asynchronous) throwIfAborted(state.root.signal, state.workflow, event.nodePath, event.blockPath);
    const outputs = node.flowScope
      ? yield* runStaticNodeOperation(execute, program, invocation, index, node, target, inputs, lease, event, asynchronous)
      : yield execute(program, invocation, index, node, target, inputs, lease);
    finishStaticNode(node, state);
    yield hook(state.root, "afterNode", {...event, outputKeys: Object.keys(outputs || {}).sort()});
    if (asynchronous) throwIfAborted(state.root.signal, state.workflow, event.nodePath, event.blockPath);
    if (!invocationRoot) activateStaticRoutes(block, index, outputs, inputs);
    return {outputs, inputs};
  } catch (cause) {
    const failure = recordExecutionFailure(state.root, cause, state.workflow, state.path, node.id);
    yield hook(state.root, "nodeFailed", runtimeFailureDetails(failure, location), true);
    throw failure;
  } finally {
    releaseExecutionLock(state.root, lease, event);
  }
}

function dispatchStaticBlockSync(program, block) {
  const {state, pending} = block;
  while (pending.size) {
    throwIfAborted(state.root.signal, state.workflow);
    let progressed = false;
    for (const [index, dispatches] of [...pending]) {
      if (!canStartStaticNode(block, index, dispatches)) continue;
      progressed = true;
      runLifecycleSync(staticNodeLifecycle(program, block, index, invokeRuntimeHookSync, false));
      releaseStaticDispatch(block, index);
    }
    if (!progressed) break;
  }
}

async function executeStaticCallAsync(program, block, index, supervisor) {
  const name = block.nodes[index][0].id;
  if (supervisor === undefined || !supervisor.contains(name)) {
    return runLifecycleAsync(staticNodeLifecycle(program, block, index, invokeRuntimeHookAsync, true));
  }
  const upstream = block.state.root;
  const controller = new AbortController();
  const root = Object.assign(Object.create(upstream), {
    controller, failure: null, signal: AbortSignal.any([upstream.signal, controller.signal]),
  });
  let inputs = {};
  const outputs = await supervisor.runCall(name,
    async () => {
      try {
        const result = await runLifecycleAsync(staticNodeLifecycle(program, block, index, invokeRuntimeHookAsync, true, root));
        inputs = result.inputs;
        return result.outputs;
      } catch (error) {
        const failure = root.failure ?? error;
        // Preserve nested cleanup errors when the enclosing scope is already stopping.
        if (upstream.signal.aborted) recordRunFailure(upstream, failure, {cleanup: true});
        throw failure;
      }
    },
    reason => controller.abort(reason));
  throwIfAborted(upstream.signal, block.state.workflow);
  block.pending.delete(index);
  activateStaticRoutes(block, index, outputs, inputs);
}

async function dispatchStaticBlockAsync(program, block, running, supervisor) {
  const {state, pending} = block;
  const completed = [];
  let wake;
  const complete = index => {
    completed.push(index);
    wake?.();
    wake = undefined;
  };
  while (pending.size || running.size) {
    throwIfAborted(state.root.signal, state.workflow);
    for (const [index, dispatches] of pending) {
      if (state.root.signal.aborted) break;
      if (running.has(index)) continue;
      if (!supervisor?.skipped(block.nodes[index][0].id) && !canStartStaticNode(block, index, dispatches)) continue;
      const execution = executeStaticCallAsync(program, block, index, supervisor);
      running.set(index, execution.then(() => complete(index), error => {
        recordExecutionFailure(state.root, error, state.workflow, state.path, block.nodes[index][0].id);
        complete(index);
      }));
    }
    if (!running.size) break;
    if (!completed.length) await new Promise(resolve => { wake = resolve; });
    const index = completed.shift();
    running.delete(index);
    releaseStaticDispatch(block, index);
    if (state.root.failure) throw state.root.failure;
  }
}

function* staticBlockLifecycle(hook, dispatch, running, program, call, initial, root, path, entry, inherited, supervisor) {
  const location = {blockPath: formatBlockPath(path), path: [...path]};
  const workflow = staticBlockMetadata(program, call, root, entry);
  let lease;
  try {
    const acquisition = acquireExecutionLock(root, entry === undefined ? workflow.execution_lock : null,
      inherited ?? root.executionLease, location, running !== null);
    lease = acquisition instanceof Promise ? yield acquisition : acquisition;
    throwIfAborted(root.signal, workflow, "", location.blockPath);
    yield hook(root, "beforeBlock", {...location, path: [...path]});
    const block = openStaticBlock(program, call, initial, root, path, entry, workflow, lease);
    yield dispatch(program, block, running, supervisor);
    // The remaining selected calls cannot receive any more data.
    for (const index of block.pending.keys()) {
      if (staticTriggerReady(block, index)) requirementsFromInbox(block.nodes[index][0], block.state);
    }
    if (block.exits.length && !block.reachedExit) {
      const expected = block.exits.map(index => block.nodes[index][0].id);
      const waiting = [...block.pending.keys()].map(index => block.nodes[index][0].id).sort();
      const detail = `no declared end node completed (expected: ${expected.join(", ")})`
        + (waiting.length ? `; waiting calls: ${waiting.join(", ")}` : "");
      throw vfError("VF_END_NOT_REACHED", detail, workflow);
    }
    const publicOutputs = finalizeOutputs(block.state);
    yield hook(root, "afterBlock", location);
    return publicOutputs;
  } catch (cause) {
    const failure = recordExecutionFailure(root, cause, workflow, path);
    if (running) yield Promise.all(running.values());
    yield hook(root, "blockFailed", runtimeFailureDetails(failure, location), true);
    throw failure;
  } finally {
    releaseExecutionLock(root, lease, location);
  }
}

function executeStaticBlockSync(...args) {
  return runLifecycleSync(staticBlockLifecycle(invokeRuntimeHookSync, dispatchStaticBlockSync, null, ...args));
}

function executeStaticBlockAsync(...args) {
  return runLifecycleAsync(staticBlockLifecycle(invokeRuntimeHookAsync, dispatchStaticBlockAsync, new Map(), ...args));
}

function staticBlockMetadata(program, call, root, entry) {
  if (entry !== undefined) return root.workflow;
  const [block, workflowId] = program.calls[call];
  return {...program.blocks[block][0], workflow_id: workflowId};
}
