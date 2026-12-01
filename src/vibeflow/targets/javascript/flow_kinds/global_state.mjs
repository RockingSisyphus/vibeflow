// Runtime behavior for the JavaScript Global State FlowKind.
export function globalStateScope({location, lock, emit, failureObservers}) {
  const details = {...location, ...lock};
  emit("global_state_enter", details);
  const key = "vibeflow.flow_kind.global_state";
  const observer = failureObservers.get(key);
  if (observer) {
    observer.nodes.push(location.nodePath);
    observer.lastLocation = details;
  } else {
    failureObservers.set(key, {
      nodes: [location.nodePath],
      lastLocation: details,
      report(failure) {
        emit("global_state_may_have_changed", {
          ...this.lastLocation, nodes: [...this.nodes], message: failure.message,
        });
      },
    });
  }
  return failed => emit("global_state_exit", {...details, failed});
}
