// Bundles loaded into the same realm coordinate through the same table.
const executionLocksKey = Symbol.for("vibeflow.execution-locks");

function executionLockTable() {
  return globalThis[executionLocksKey] ??= new Map();
}

function lockDetails(lease) {
  return lease ? { key: lease.key, domain: lease.key, scope: lease.scope } : {};
}

function releaseExecutionLock(root, lease, location) {
  if (!lease?.release) return;
  lease.release();
  try {
    emitTrace(root, "lock_released", {...location, ...lockDetails(lease)}, true);
  } catch (cause) {
    recordRunFailure(root, ensureErrorLocation(cause, root.workflow, []), {cleanup: true});
  }
}

function acquireExecutionLock(root, declared, inherited, location, asynchronous) {
  if (!declared) return inherited && {...inherited, release: null};
  const {key, scope} = declared;
  if (inherited?.key === key) return {key, scope, release: null};
  const {signal, workflow} = root;
  const abort = () => abortFailure(signal, workflow, location.nodePath, location.blockPath);
  if (signal.aborted) throw abort();
  emitTrace(root, "lock_wait", {...location, key, domain: key, scope}, true);
  if (signal.aborted) throw abort();

  const locks = executionLockTable();
  const grant = domain => {
    const lease = {key, scope, release() {
      const next = domain.waiters.values().next().value;
      if (next) next();
      else locks.delete(key);
    }};
    try {
      if (signal.aborted) throw abort();
      emitTrace(root, "lock_acquired", {...location, ...lockDetails(lease)}, true);
      return lease;
    } catch (cause) {
      lease.release();
      throw cause;
    }
  };
  const active = locks.get(key);
  if (!active) {
    const domain = {waiters: new Set()};
    locks.set(key, domain);
    return grant(domain);
  }
  if (!asynchronous) {
    throw vfError("VF_EXECUTION_LOCK_BUSY", `execution_lock '${key}' is already held`, workflow, location);
  }
  return new Promise((resolve, reject) => {
    const ready = () => {
      active.waiters.delete(ready);
      signal.removeEventListener("abort", cancelled);
      resolve();
    };
    const cancelled = () => {
      active.waiters.delete(ready);
      signal.removeEventListener("abort", cancelled);
      reject(abort());
    };
    active.waiters.add(ready);
    signal.addEventListener("abort", cancelled, {once: true});
  }).then(() => grant(active));
}
