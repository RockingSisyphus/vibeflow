function loopValue(values, key, label, code, fail) {
  if (!Object.hasOwn(values, key)) {
    fail(code, `loop ${label} '${key}' is unavailable`);
  }
  return values[key];
}

export function* executeLoop({binding, options, inputs, childInputKeys, runChild, validateOptions, trace, fail}) {
  validateOptions(binding.schema, "Loop options");

  trace("loop_enter", {}, true);
  const values = Object.assign(Object.create(null), inputs);
  const {max_iterations: maximum = binding.schema.properties.max_iterations.default, stop_after: stop, stop_when: condition, carry = [], collect = []} = options;
  const defaultComparison = binding.schema.properties.stop_when.properties.equals.default;
  for (const item of carry) {
    values[item.as] = loopValue(values, item.from, "carry source", "VF_INPUT_REQUIRED", fail);
  }
  let stopped = false;
  for (let i = 0; i < (maximum ?? Infinity) && !stopped; i += 1) {
    const initial = Object.create(null);
    for (const key of childInputKeys) if (Object.hasOwn(values, key)) initial[key] = values[key];
    trace("loop_iteration", {iteration: i});
    Object.assign(values, yield* runChild(initial, `iter_${i}`));
    for (const item of carry) {
      values[item.as] = loopValue(values, item.update, "carry update", "VF_OUTPUT_KEYS", fail);
    }
    for (const item of collect) {
      const value = loopValue(values, item.from, "collect source", "VF_OUTPUT_KEYS", fail);
      if (!Object.hasOwn(values, item.as)) values[item.as] = [];
      if (!Array.isArray(values[item.as])) {
        fail("VF_OUTPUT_SCHEMA", `loop collect target '${item.as}' conflicts with a non-list value`);
      }
      values[item.as].push(value);
    }
    const count = i + 1;
    values["loop.iterations"] = count;
    stopped = count >= (stop ?? Infinity);
    if (!stopped && condition) {
      const value = loopValue(values, condition.from, "stop source", "VF_OUTPUT_KEYS", fail);
      if (typeof value !== "boolean") {
        fail("VF_OUTPUT_SCHEMA", `loop stop source '${condition.from}' must be boolean`);
      }
      stopped = value === (condition.equals ?? defaultComparison);
    }
  }
  if (!stopped && (stop !== undefined || condition)) {
    fail("VF_MAX_STEPS", `loop exceeded max_iterations=${maximum}`);
  }
  trace("loop_exit", {}, true);
  return values;
}
