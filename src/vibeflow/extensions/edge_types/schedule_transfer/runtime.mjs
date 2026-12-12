/** Runtime decision for the schedule_transfer edge. */
export function decide(edge) {
  return {trigger: true, outputs: edge.available};
}
