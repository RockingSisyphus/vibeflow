/** Invocation-local management for the task calls in a linked Nodeset. */
class TaskScope {
  constructor(names, callback) {
    this.callback = callback;
    this.controller = new AbortController();
    this.active = false;
    this.tasks = new Map(names.map(name => [
      name, {waiters: new Set(), outcome: null, stop: null, cancellationRequested: false},
    ]));
  }

  contains(name) { return this.tasks.has(name); }

  skipped(name) {
    const task = this.tasks.get(name);
    return Boolean(task?.cancellationRequested && task.outcome);
  }

  task(name) {
    const task = this.tasks.get(name);
    if (!task) throw new RangeError(`unknown managed task '${name}'`);
    return task;
  }

  finish(task, outcome) {
    task.outcome = outcome;
    for (const waiter of task.waiters) waiter(outcome);
  }

  cancel(name) {
    const task = this.task(name);
    if (task.outcome || task.cancellationRequested) return false;
    task.cancellationRequested = true;
    if (task.stop) task.stop("managed task cancelled");
    else this.finish(task, {id: name, state: "cancelled"});
    return true;
  }

  async runCall(name, invoke, stop) {
    const task = this.task(name);
    if (task.outcome) return null;
    task.stop = stop;
    let outputs = null;
    let outcome = {id: name, state: "cancelled"};
    try {
      const returned = await invoke();
      if (!task.cancellationRequested) {
        outputs = returned;
        outcome = {id: name, state: "succeeded", outputs: {...outputs}};
      }
    } catch (error) {
      if (!task.cancellationRequested || error.code !== "VF_ABORTED"
          || error.cleanupErrors?.length || error.executionErrors?.length) {
        outcome = {id: name, state: "failed", error};
      }
    } finally {
      task.stop = null;
    }
    this.finish(task, outcome);
    return outputs;
  }

  requireActive() {
    if (!this.active) throw new Error("the task manager is no longer active in this invocation");
  }

  async waitAny(names, timeoutMs) {
    this.requireActive();
    const tasks = Array.from(names, name => this.task(name));
    if (!tasks.length) throw new RangeError("waitAny requires at least one task");
    if (timeoutMs != null && (!Number.isFinite(timeoutMs) || timeoutMs < 0 || timeoutMs > 2147483647)) {
      throw new RangeError("timeoutMs must be between 0 and 2147483647");
    }
    const {signal} = this;
    signal.throwIfAborted();
    const completed = tasks.find(task => task.outcome);
    if (completed) return {...completed.outcome};
    return new Promise((resolve, reject) => {
      let timer;
      const dispose = () => {
        for (const task of tasks) task.waiters.delete(finish);
        signal.removeEventListener("abort", abort);
        clearTimeout(timer);
      };
      const finish = outcome => {
        dispose();
        resolve(outcome === null ? null : {...outcome});
      };
      const abort = () => {
        dispose();
        reject(signal.reason);
      };
      for (const task of tasks) task.waiters.add(finish);
      signal.addEventListener("abort", abort, {once: true});
      if (timeoutMs != null) timer = setTimeout(finish, timeoutMs, null);
    });
  }

  async manage() {
    this.active = true;
    try {
      const result = await this.callback(Object.freeze({
        signal: this.signal,
        status: name => {
          this.requireActive();
          const task = this.task(name);
          return task.outcome?.state ?? (task.cancellationRequested ? "stopping" : task.stop ? "running" : "pending");
        },
        wait: (name, timeoutMs) => this.waitAny([name], timeoutMs),
        waitAny: (names, timeoutMs) => this.waitAny(names, timeoutMs),
        cancel: name => { this.requireActive(); return this.cancel(name); },
      }));
      if (result === null || typeof result !== "object" || Array.isArray(result)) {
        throw new TypeError("Concurrent manage_tasks must return an object");
      }
      return {...result};
    } finally {
      this.active = false;
    }
  }

  async runChild(invoke, parent, recordFailure) {
    this.signal = AbortSignal.any([parent, this.controller.signal]);
    const body = Promise.resolve().then(invoke);
    const manager = this.manage().catch(error => {
      throw recordFailure(error, {cleanup: this.signal.aborted});
    });
    try {
      const outputs = await Promise.race([body, manager.then(() => body)]);
      if ([...this.tasks.values()].some(task => !task.outcome)) {
        throw new Error("Concurrent Nodeset exited without settling all declared tasks");
      }
      this.result = await manager;
      parent.throwIfAborted();
      return outputs;
    } catch (error) {
      if (!parent.aborted) throw recordFailure(error);
      throw error;
    } finally {
      for (const name of this.tasks.keys()) this.cancel(name);
      this.controller.abort(new Error("Concurrent manager ended"));
      await Promise.allSettled([body, manager]);
    }
  }
}

export function* executeGroup(context) {
  const callback = context.options.manage_tasks;
  if (typeof callback !== "function") {
    context.fail("VF_COMPOSITE_OPTIONS", "Concurrent options must contain a manage_tasks callback");
  }
  const scope = new TaskScope(context.binding.tasks, callback);
  const body = yield* context.runChild(context.inputs, undefined, scope);
  return {body, result: scope.result};
}
