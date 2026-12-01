// Runtime behavior for the JavaScript Global State FlowKind.
function globalStateScope(root, location, lease) {
  const details = {...location, ...lockDetails(lease)};
  emitTrace(root, "global_state_enter", details, true);
  const key = "vibeflow.flow_kind.global_state";
  const observer = root.flowFailureObservers.get(key);
  if (observer) {
    observer.nodes.push(location.nodePath);
    observer.lastLocation = details;
  } else {
    root.flowFailureObservers.set(key, {
      nodes: [location.nodePath],
      lastLocation: details,
      report(failure) {
        emitTrace(root, "global_state_may_have_changed", {
          ...this.lastLocation, nodes: [...this.nodes], message: failure.message,
        }, true);
      },
    });
  }
  return failed => emitTrace(root, "global_state_exit", {...details, failed}, true);
}
