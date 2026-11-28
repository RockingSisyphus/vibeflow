// Lifecycle steps yield only at places where the async execution waits.
function runLifecycleSync(steps) {
  let step = steps.next();
  while (!step.done) step = steps.next(step.value);
  return step.value;
}

async function runLifecycleAsync(steps) {
  let step = steps.next();
  while (!step.done) {
    let result;
    try {
      result = await step.value;
    } catch (error) {
      step = steps.throw(error);
      continue;
    }
    step = steps.next(result);
  }
  return step.value;
}

// Each actual Node invocation owns SDK operations, including Promise.race losers.
// This is an execution record, not a public task group or a data value.
class NodeExecution {
  constructor(parentSignal) {
    this.controller = new AbortController();
    this.signal = this.controller.signal;
    this.operations = new Set();
    this.active = true;
    this.stopping = false;
    this.parentSignal = parentSignal;
    this.abort = () => this.controller.abort(parentSignal.reason);
    parentSignal.addEventListener("abort", this.abort, {once:true});
    if (parentSignal.aborted) this.abort();
  }
  own(promise) {
    this.operations.add(promise);
    promise.then(()=>this.operations.delete(promise),()=>this.operations.delete(promise));
    return promise;
  }
  stop() {
    this.stopping = true;
    this.controller.abort("Node exiting");
  }
  deactivate() {
    this.active = false;
    this.parentSignal.removeEventListener("abort", this.abort);
  }
  exitSync() {
    this.stop();
    this.deactivate();
  }
  async exit() {
    this.stop();
    const failures = [];
    try {
      while (this.operations.size) {
        const outcomes = await Promise.allSettled([...this.operations]);
        for (const outcome of outcomes) {
          if (outcome.status === "rejected" && (outcome.reason?.code !== "VF_ABORTED" || outcome.reason?.cleanupErrors?.length))
            failures.push(outcome.reason);
        }
      }
    } finally {
      this.deactivate();
      this.operations.clear();
    }
    if (failures.length) {
      const first = failures[0];
      if (failures.length > 1) (first.cleanupErrors ||= []).push(...failures.slice(1));
      throw first;
    }
  }
}
