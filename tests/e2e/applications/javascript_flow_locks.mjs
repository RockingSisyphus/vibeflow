// Coordinate test business work through the host and observe public outcomes.
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}

async function errorCode(promise) {
  try { await promise; }
  catch (error) { return error.code; }
  return "succeeded";
}

export async function runScenario(holder, waiting, sync, unlocked) {
  const body = deferred(), cleanup = deferred(), cleaning = deferred(), held = deferred();
  const events = [], holderScope = [], waiterScope = [];
  let affected, failedExit;
  const probe = {
    value: "free", events, body: body.promise, cleanup: cleanup.promise,
    cleaning() { events.push("cleaning"); cleaning.resolve(); },
  };
  globalThis.vibeFlowLockProbe = probe;
  const stopHolder = new AbortController();
  const first = errorCode(holder.runWorkflowAsync({}, {signal: stopHolder.signal, onTrace(event) {
    if (event.kind === "global_state_enter") held.resolve();
    if (event.kind.startsWith("global_state_")) holderScope.push(event.kind);
    if (event.kind === "global_state_exit") failedExit = event.failed;
    if (event.kind === "global_state_may_have_changed") affected = event.nodes;
    if (event.kind === "lock_released") events.push("holder released");
  }}));
  await held.promise;
  let busy = "succeeded";
  try { sync.runWorkflow({}); }
  catch (error) { busy = error.code; }

  const stopWaiter = new AbortController(), pending = deferred();
  const second = errorCode(waiting.runWorkflowAsync({}, {signal: stopWaiter.signal, onTrace(event) {
    if (event.kind === "lock_wait") pending.resolve();
  }}));
  await pending.promise;
  const anotherPending = deferred();
  const third = waiting.runWorkflowAsync({}, {onTrace(event) {
    if (event.kind === "lock_wait") anotherPending.resolve();
    if (event.kind === "lock_acquired") events.push("waiter acquired");
    if (event.kind === "global_state_enter") {
      const {nodePath, key, scope} = event;
      waiterScope.push({nodePath, key, scope});
    }
  }});
  await anotherPending.promise;
  stopWaiter.abort();
  const cancelledWaiter = await second;
  stopHolder.abort();
  body.resolve();
  await cleaning.promise;
  if (probe.value !== "held" || events.includes("waiter acquired")) {
    throw new Error("lock was released before the holder finished cleaning up");
  }
  cleanup.resolve();
  const cancelledHolder = await first;
  await third;
  sync.runWorkflow({});
  const unlockedScope = [];
  unlocked.runWorkflow({}, {onTrace(event) {
    if (event.kind.startsWith("global_state_") || event.kind.startsWith("lock_")) unlockedScope.push(event.kind);
  }});
  delete globalThis.vibeFlowLockProbe;
  return {busy, cancelledWaiter, cancelledHolder, events, holderScope, affected, waiterScope, failedExit, unlockedScope};
}
