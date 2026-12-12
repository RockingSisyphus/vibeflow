/** Runtime decision for the transfer edge. */
export function decide(edge) {
  return {outputs: edge.available};
}
