export function decide(edge) {
  return {trigger: edge.values.scaled > edge.config.limit, outputs: edge.available};
}

export function observe(edge) {
  return {outputs: edge.available, events: ["math_edge_observed"]};
}
