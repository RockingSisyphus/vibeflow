// The emitter prepares entry and route facts. All mutable scheduling data belongs
// to a single block invocation.
function openStaticBlock(program, callIndex, initial, root, path, entry, workflow) {
  const [blockIndex, , params, children] = program.calls[callIndex];
  const [, nodes, variants] = program.blocks[blockIndex];
  const [starts, checks] = variants[entry ?? 0];
  const state = createStaticState(workflow, initial, root, path);
  for (let index = 0; index < nodes.length; index += 1) {
    const node = nodes[index][0];
    initializeInbox(state, node.id);
    const seed = checks[index]?.[0];
    if (seed !== null && seed !== undefined) seedInbox(state, node.id, seed);
  }
  return {
    nodes, params, children, checks, state,
    pending: new Map(starts.map(index => [index, new Set()])),
    activeDispatches: new Map(), completed: false,
  };
}

function canStartStaticNode(block, index, dispatches) {
  for (const dispatch of dispatches) {
    if (dispatch.active >= dispatch.limit) return false;
  }
  const check = block.checks[index];
  if (check === undefined) return false;
  const [, policy, edges, required] = check;
  const {state} = block;
  if (policy === "all" && !edges.every(edge => state.activeEdges.has(edge))) return false;
  if (policy === "any_active" && !edges.some(edge => state.activeEdges.has(edge))) return false;
  const inbox = state.inboxes[block.nodes[index][0].id];
  return required.every(type => inbox.some(item => item.type === type));
}

function startStaticNode(block, index, node) {
  const {state, pending, activeDispatches} = block;
  if (state.stepCount >= state.workflow.max_steps) {
    throw vfError("VF_MAX_STEPS", "workflow exceeded max_steps", state.workflow);
  }
  state.stepCount += 1;
  const inputs = prepareStaticNode(node, state);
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
  const [node, , routes, terminal, limit] = block.nodes[index];
  const {state, pending} = block;
  const values = conditionValues(inputs, outputs);
  const envelopes = outputEnvelopes(node, outputs);
  for (const envelope of envelopes) recordCandidate(state, envelope);
  for (const [, edge, , condition] of routes) {
    if (edge !== null && condition !== null) state.activeEdges.delete(edge);
  }
  const targets = new Set();
  const transfers = new Map();
  for (const [target, edge, accepts, condition] of routes) {
    if (block.checks[target] === undefined) continue;
    if (condition !== null && !conditionMatches(condition, values)) continue;
    const targetId = block.nodes[target][0].id;
    if (edge !== null) {
      state.activeEdges.add(edge);
      targets.add(target);
      emitTrace(state.root, "edge_activated", {source: node.id, target: targetId, path: state.path});
    }
    if (accepts !== null) transfers.set(targetId, accepts);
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
  if (terminal) block.completed = true;
}

function staticNodeLocation(node, state) {
  return {nodeId: node.id, nodePath: nodePath(state, node.id), blockPath: formatBlockPath(state.path)};
}

function* staticNodeLifecycle(program, block, index, hook, asynchronous) {
  const {state} = block;
  const [node, [execute, target]] = block.nodes[index];
  const location = staticNodeLocation(node, state);
  const event = {...location, type: node.definition_id};
  try {
    const inputs = startStaticNode(block, index, node);
    yield hook(state.root, "beforeNode", event);
    if (asynchronous) throwIfAborted(state.root.signal, state.workflow, event.nodePath, event.blockPath);
    const outputs = yield execute(program, block, index, node, target, inputs);
    finishStaticNode(node, state);
    yield hook(state.root, "afterNode", {...event, outputKeys: Object.keys(outputs || {}).sort()});
    if (asynchronous) throwIfAborted(state.root.signal, state.workflow, event.nodePath, event.blockPath);
    activateStaticRoutes(block, index, outputs, inputs);
  } catch (cause) {
    const failure = recordExecutionFailure(state.root, cause, state.workflow, state.path, node.id);
    yield hook(state.root, "nodeFailed", runtimeFailureDetails(failure, location), true);
    throw failure;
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

async function dispatchStaticBlockAsync(program, block, running) {
  const {state, pending} = block;
  while (pending.size || running.size) {
    throwIfAborted(state.root.signal, state.workflow);
    for (const [index, dispatches] of pending) {
      if (state.root.signal.aborted) break;
      if (running.has(index) || !canStartStaticNode(block, index, dispatches)) continue;
      const execution = runLifecycleAsync(staticNodeLifecycle(program, block, index, invokeRuntimeHookAsync, true));
      running.set(index, execution.then(() => ({index}), error => ({index, error})));
    }
    if (!running.size) break;
    const outcome = await Promise.race(running.values());
    running.delete(outcome.index);
    releaseStaticDispatch(block, outcome.index);
    if (outcome.error) throw outcome.error;
  }
}

function* staticBlockLifecycle(hook, dispatch, running, program, call, initial, root, path, entry) {
  const location = {blockPath: formatBlockPath(path), path: [...path]};
  const workflow = staticBlockMetadata(program, call, root, entry);
  try {
    yield hook(root, "beforeBlock", {...location, path: [...path]});
    const block = openStaticBlock(program, call, initial, root, path, entry, workflow);
    yield dispatch(program, block, running);
    const publicOutputs = finalizeOutputs(block.state);
    yield hook(root, "afterBlock", location);
    return {publicOutputs, candidates: block.state.candidates, completed: block.completed};
  } catch (cause) {
    const failure = recordExecutionFailure(root, cause, workflow, path);
    if (running) yield Promise.all(running.values());
    yield hook(root, "blockFailed", runtimeFailureDetails(failure, location), true);
    throw failure;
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
