/** Node definition defaults; the SDK supplies the common resource declaration. */
export function nodeDefinition(declare, value) {
  const options = {...value};
  if (typeof options.node_type !== "string" || !options.node_type.trim()) throw new TypeError("node.node_type must reference a NodeType");
  options.display_name ??= options.id;
  options.description ??= options.id;
  options.version ??= "1.0.0";
  const {link_inputs, link_outputs} = options;
  delete options.link_inputs;
  delete options.link_outputs;
  if (options.link_adapter || link_inputs !== undefined || link_outputs !== undefined) {
    if (typeof options.run !== "function" || typeof link_inputs !== "function" || typeof link_outputs !== "function") {
      throw new TypeError(`Node '${options.id}' must implement run, link_inputs and link_outputs`);
    }
    options.link_adapter = true;
    const run = options.run;
    options.run = Object.assign((...args) => run(...args), {link_inputs, link_outputs});
  }
  return declare("node", options, "run");
}
