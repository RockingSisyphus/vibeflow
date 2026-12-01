import {defineNode} from "@vibeflow/plugin";

function contract(requires = [], provides = {}) {
  return {
    requires: requires.map(type => ({type, cardinality: "exactly_one", display_name: type})),
    provides: Object.entries(provides).map(([key, type]) => ({key, type, display_name: key})),
    input_semantics: Object.fromEntries(requires.map(key => [key, [`Formula value ${key}`]])),
    output_semantics: Object.fromEntries(Object.keys(provides).map(key => [key, [`Formula value ${key}`]])),
  };
}

const value = (inputs, key) => inputs[key].value;
const pause = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

export const terminal = defineNode({
  id: "managed_math.terminal", node_type: "vibeflow.type.terminal", rulesets: [], contract: {},
  run() { return {}; },
});

export const prepare = defineNode({
  id: "managed_math.prepare", node_type: "vibeflow.type.process", rulesets: [], contract: contract(["problem"], {operands: "problem"}),
  run(inputs) { return {operands: {...value(inputs, "problem")}}; },
});

export const differenceSquare = defineNode({
  id: "managed_math.difference_square", node_type: "vibeflow.type.process", rulesets: [], completion: "suspend",
  contract: contract(["problem"], {direct: "direct"}),
  async run(inputs) {
    const {x, y, scenario} = value(inputs, "problem");
    await pause(30);
    if (["error_stop", "continue", "propagate"].includes(scenario)) {
      throw new Error("direct difference calculation failed");
    }
    return {direct: (x - y) ** 2};
  },
});

export const sumSquare = defineNode({
  id: "managed_math.sum_square", node_type: "vibeflow.type.process", rulesets: [], contract: contract(["problem"], {sum_square: "sum_square"}),
  run(inputs) {
    const {x, y} = value(inputs, "problem");
    return {sum_square: (x + y) ** 2};
  },
});

async function fourProduct(problem, context, backup) {
  const {x, y, scenario} = problem;
  context.trace("formula_source_opened");
  try {
    const usesBackup = ["nested_recover", "nested_timeout", "nested_race"].includes(scenario);
    const heldPrimary = [
      "hit", "error_stop", "timeout", "propagate", "nested_timeout", "nested_race", "cleanup_error",
    ].includes(scenario);
    if ((backup && !usesBackup) || (!backup && heldPrimary)) {
      const {signal} = context;
      if (!signal.aborted) {
        await new Promise(resolve => signal.addEventListener("abort", resolve, {once: true}));
      }
      signal.throwIfAborted();
    }
    await pause(backup ? 40 : 10);
    if (!backup && ["nested_recover", "nested_propagate"].includes(scenario)) {
      throw new Error("primary product calculation failed");
    }
    return 4 * x * y;
  } finally {
    await pause(4);
    context.trace("formula_source_closed");
    if (!backup && scenario === "cleanup_error") throw new Error("primary product cleanup failed");
  }
}

export const product = defineNode({
  id: "managed_math.product", node_type: "vibeflow.type.process", rulesets: [], completion: "suspend",
  contract: contract(["problem"], {product: "product"}),
  async run(inputs, _params, context) {
    return {product: await fourProduct(value(inputs, "problem"), context, false)};
  },
});

export const backupProduct = defineNode({
  id: "managed_math.backup_product", node_type: "vibeflow.type.process", rulesets: [], completion: "suspend",
  contract: contract(["problem"], {backup_product: "backup_product"}),
  async run(inputs, _params, context) {
    return {backup_product: await fourProduct(value(inputs, "problem"), context, true)};
  },
});

export const subtract = defineNode({
  id: "managed_math.subtract", node_type: "vibeflow.type.process", rulesets: [], contract: contract(["terms"], {expanded: "expanded"}),
  run(inputs) {
    const terms = value(inputs, "terms");
    return {expanded: {base: terms.sum_square - terms.product, terms}};
  },
});

export const checkResult = defineNode({
  id: "managed_math.check_result", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["selection"], {base_report: "base_report", method: "method"}),
  run(inputs) {
    const report = value(inputs, "selection");
    return {base_report: report, method: report.method};
  },
});

export const recover = defineNode({
  id: "managed_math.recover", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["problem", "base_report"], {recomputed: "base_report"}),
  run(inputs) {
    const {x, y} = value(inputs, "problem");
    return {recomputed: {...value(inputs, "base_report"), base: x * x - 2 * x * y + y * y}};
  },
});

export const double = defineNode({
  id: "managed_math.double", node_type: "vibeflow.type.process", rulesets: [], contract: contract(["base_report"], {scaled: "scaled"}),
  run(inputs) {
    const report = value(inputs, "base_report");
    return {scaled: {...report, value: 2 * report.base}};
  },
});

export const offset = defineNode({
  id: "managed_math.offset", node_type: "vibeflow.type.process", rulesets: [], contract: contract(["scaled"], {result: "result"}),
  run(inputs) {
    const report = value(inputs, "scaled");
    return {result: {...report, value: report.value + 3}};
  },
});

export const selectGroup = defineNode({
  id: "managed_math.select_group", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["problem", "group_mode"], {grouped_operands: "problem", group: "group_mode"}),
  run(inputs) {
    return {grouped_operands: value(inputs, "problem"), group: value(inputs, "group_mode")};
  },
});

export const expandedGroupResult = defineNode({
  id: "managed_math.expanded_group_result", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["sum_square", "product"], {expanded_result: "group_result"}),
  run(inputs) {
    return {expanded_result: 2 * (value(inputs, "sum_square") - value(inputs, "product")) + 3};
  },
});

export const offsetTerm = defineNode({
  id: "managed_math.offset_term", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract([], {offset_term: "offset_term"}),
  run() { return {offset_term: 3}; },
});

export const managedGroupResult = defineNode({
  id: "managed_math.managed_group_result", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["selection", "offset_term"], {managed_result: "group_result"}),
  run(inputs) {
    return {managed_result: 2 * value(inputs, "selection").base + value(inputs, "offset_term")};
  },
});

const linked = {
  node_type: "vibeflow.type.concurrent", rulesets: [],
  link_inputs(inputs) { return {problem: value(inputs, "problem")}; },
  link_outputs(outputs) { return outputs.result; },
};

export const inner = defineNode({
  ...linked, id: "managed_math.inner", contract: contract(["problem"], {terms: "terms"}),
  run(inputs) {
    const {scenario} = value(inputs, "problem");
    return {async manage_tasks(tasks) {
      const square = await tasks.wait("fast");
      if (scenario === "nested_timeout") {
        if (await tasks.wait("slow", 15) !== null) throw new Error("the primary product did not time out");
        tasks.cancel("slow");
      } else if (scenario === "nested_race") {
        const winner = await tasks.waitAny(["slow", "backup"]);
        if (winner.id !== "backup" || winner.state !== "succeeded") throw new Error("the backup product did not win");
        tasks.cancel("slow");
      }
      const primary = await tasks.wait("slow");
      if (scenario === "nested_propagate") throw primary.error;
      if (primary.state === "succeeded") tasks.cancel("backup");
      const backup = await tasks.wait("backup");
      const product = primary.state === "succeeded" ? primary.outputs.product : backup.outputs.backup_product;
      return {terms: {sum_square: square.outputs.sum_square, product, primary: primary.state, backup: backup.state}};
    }};
  },
});

export const outer = defineNode({
  ...linked, id: "managed_math.outer", contract: contract(["problem"], {selection: "selection"}),
  run(inputs) {
    const {scenario} = value(inputs, "problem");
    return {async manage_tasks(tasks) {
      if (["hit", "error_stop", "propagate", "cleanup_error"].includes(scenario)) {
        const first = await tasks.waitAny(["fast", "slow"]);
        if (scenario === "propagate") throw first.error;
        tasks.cancel("slow");
      } else if (scenario === "timeout") {
        while (tasks.status("slow") === "pending") await pause(1);
        for (let attempt = 0; attempt < 2; attempt += 1) {
          if (await tasks.wait("slow", 10) !== null) throw new Error("the expanded calculation did not time out");
        }
        tasks.cancel("slow");
      } else if (scenario === "queued") {
        while (tasks.status("fast") === "pending") await pause(1);
        if (tasks.status("slow") !== "pending") throw new Error("the expanded calculation was not queued");
        tasks.cancel("slow");
        if ((await tasks.wait("slow", 0))?.state !== "cancelled") {
          throw new Error("the queued calculation did not settle");
        }
      }
      const fast = await tasks.wait("fast");
      const slow = await tasks.wait("slow");
      const report = {fast: fast.state, slow: slow.state};
      if (scenario === "cleanup_error" && slow.state === "failed") {
        report.cleanup_errors = slow.error.cleanupErrors.map(error => error.cause?.message ?? error.message);
      }
      if (slow.state === "succeeded") {
        const alternative = slow.outputs.expanded;
        if (fast.state === "succeeded" && fast.outputs.direct !== alternative.base) throw new Error("the formulas disagree");
        Object.assign(report, alternative, {method: "expanded"});
      } else if (fast.state === "succeeded") {
        Object.assign(report, {base: fast.outputs.direct, method: "direct"});
      } else {
        report.method = "recovery";
      }
      return {selection: report};
    }};
  },
});
