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
    const field = Object.entries({run: options.run, link_inputs, link_outputs})
      .find(([, implementation]) => typeof implementation !== "function")?.[0];
    if (field) {
      const error = new TypeError(`Node '${options.id}' must implement ${field}`);
      error.code = "DESCRIPTOR.INVALID";
      error.details = {location: {...options.__origin, field}};
      throw error;
    }
    options.link_adapter = true;
    const run = options.run;
    options.run = Object.assign((...args) => run(...args), {link_inputs, link_outputs});
  }
  return declare("node", options, "run");
}
