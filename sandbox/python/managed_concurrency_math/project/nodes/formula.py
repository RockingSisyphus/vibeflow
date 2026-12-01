"""Evaluate 2(x-y)² + 3 with independent and managed calculation paths."""

import asyncio

from vibeflow.targets.python.sdk import node


def contract(requires=(), **provides):
    return {
        "requires": [{"type": key, "cardinality": "exactly_one", "display_name": key} for key in requires],
        "provides": [{"key": key, "type": kind, "display_name": key} for key, kind in provides.items()],
        "input_semantics": {key: [f"Formula value {key}"] for key in requires},
        "output_semantics": {key: [f"Formula value {key}"] for key in provides},
    }


def value(inputs, key):
    return inputs[key]["value"]


@node(id="managed_math.terminal", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Terminal:
    def run_pure(self, inputs, params):
        return {}


@node(id="managed_math.prepare", node_type="vibeflow.type.process", rulesets=[], contract=contract(("problem",), operands="problem"))
class Prepare:
    def run_pure(self, inputs, params):
        return {"operands": dict(value(inputs, "problem"))}


@node(id="managed_math.difference_square", node_type="vibeflow.type.process", rulesets=[], contract=contract(("problem",), direct="direct"))
class DifferenceSquare:
    async def run_pure(self, inputs, params):
        problem = value(inputs, "problem")
        await asyncio.sleep(.03)
        if problem["scenario"] in {"error_stop", "continue", "propagate"}:
            raise ArithmeticError("direct difference calculation failed")
        return {"direct": (problem["x"] - problem["y"]) ** 2}


@node(id="managed_math.sum_square", node_type="vibeflow.type.process", rulesets=[], contract=contract(("problem",), sum_square="sum_square"))
class SumSquare:
    def run_pure(self, inputs, params):
        problem = value(inputs, "problem")
        return {"sum_square": (problem["x"] + problem["y"]) ** 2}


async def four_product(problem, context, *, backup):
    scenario = problem["scenario"]
    context.trace("formula_source_opened", {})
    try:
        uses_backup = scenario in {"nested_recover", "nested_timeout", "nested_race"}
        held_primary = scenario in {
            "hit", "error_stop", "timeout", "propagate", "nested_timeout", "nested_race", "cleanup_error",
        }
        if (backup and not uses_backup) or (not backup and held_primary):
            await asyncio.Event().wait()
        await asyncio.sleep(.04 if backup else .01)
        if not backup and scenario in {"nested_recover", "nested_propagate"}:
            raise ArithmeticError("primary product calculation failed")
        return 4 * problem["x"] * problem["y"]
    finally:
        await asyncio.sleep(.004)
        context.trace("formula_source_closed", {})
        if not backup and scenario == "cleanup_error":
            raise ArithmeticError("primary product cleanup failed")


@node(id="managed_math.product", node_type="vibeflow.type.process", rulesets=[], contract=contract(("problem",), product="product"))
class Product:
    async def run_pure(self, inputs, params, context):
        return {"product": await four_product(value(inputs, "problem"), context, backup=False)}


@node(id="managed_math.backup_product", node_type="vibeflow.type.process", rulesets=[], contract=contract(("problem",), backup_product="backup_product"))
class BackupProduct:
    async def run_pure(self, inputs, params, context):
        return {"backup_product": await four_product(value(inputs, "problem"), context, backup=True)}


@node(id="managed_math.subtract", node_type="vibeflow.type.process", rulesets=[], contract=contract(("terms",), expanded="expanded"))
class Subtract:
    def run_pure(self, inputs, params):
        terms = value(inputs, "terms")
        return {"expanded": {"base": terms["sum_square"] - terms["product"], "terms": terms}}


@node(id="managed_math.check_result", node_type="vibeflow.type.process", rulesets=[],
      contract=contract(("selection",), base_report="base_report", method="method"))
class CheckResult:
    def run_pure(self, inputs, params):
        report = value(inputs, "selection")
        return {"base_report": report, "method": report["method"]}


@node(id="managed_math.recover", node_type="vibeflow.type.process", rulesets=[],
      contract=contract(("problem", "base_report"), recomputed="base_report"))
class Recover:
    def run_pure(self, inputs, params):
        problem = value(inputs, "problem")
        x, y = problem["x"], problem["y"]
        return {"recomputed": {**value(inputs, "base_report"), "base": x * x - 2 * x * y + y * y}}


@node(id="managed_math.double", node_type="vibeflow.type.process", rulesets=[], contract=contract(("base_report",), scaled="scaled"))
class Double:
    def run_pure(self, inputs, params):
        report = value(inputs, "base_report")
        return {"scaled": {**report, "value": 2 * report["base"]}}


@node(id="managed_math.offset", node_type="vibeflow.type.process", rulesets=[], contract=contract(("scaled",), result="result"))
class Offset:
    def run_pure(self, inputs, params):
        report = value(inputs, "scaled")
        return {"result": {**report, "value": report["value"] + 3}}


@node(id="managed_math.select_group", node_type="vibeflow.type.process", rulesets=[],
      contract=contract(("problem", "group_mode"), grouped_operands="problem", group="group_mode"))
class SelectGroup:
    def run_pure(self, inputs, params):
        return {"grouped_operands": value(inputs, "problem"), "group": value(inputs, "group_mode")}


@node(id="managed_math.expanded_group_result", node_type="vibeflow.type.process", rulesets=[],
      contract=contract(("sum_square", "product"), expanded_result="group_result"))
class ExpandedGroupResult:
    def run_pure(self, inputs, params):
        return {"expanded_result": 2 * (value(inputs, "sum_square") - value(inputs, "product")) + 3}


@node(id="managed_math.offset_term", node_type="vibeflow.type.process", rulesets=[],
      contract=contract((), offset_term="offset_term"))
class OffsetTerm:
    def run_pure(self, inputs, params):
        return {"offset_term": 3}


@node(id="managed_math.managed_group_result", node_type="vibeflow.type.process", rulesets=[],
      contract=contract(("selection", "offset_term"), managed_result="group_result"))
class ManagedGroupResult:
    def run_pure(self, inputs, params):
        return {"managed_result": 2 * value(inputs, "selection")["base"] + value(inputs, "offset_term")}


class LinkedFormula:
    def link_inputs(self, inputs, params):
        return {"problem": value(inputs, "problem")}

    def link_outputs(self, outputs, params):
        return outputs["result"]


@node(id="managed_math.inner", node_type="vibeflow.type.concurrent", rulesets=[],
      contract=contract(("problem",), terms="terms"), link_adapter=True)
class Inner(LinkedFormula):
    def run_pure(self, inputs, params):
        scenario = value(inputs, "problem")["scenario"]

        async def manage(tasks):
            square = await tasks.wait("fast")
            if scenario == "nested_timeout":
                if await tasks.wait("slow", 15) is not None:
                    raise ArithmeticError("the primary product did not time out")
                tasks.cancel("slow")
            elif scenario == "nested_race":
                winner = await tasks.wait_any(["slow", "backup"])
                if winner["id"] != "backup" or winner["state"] != "succeeded":
                    raise ArithmeticError("the backup product did not win")
                tasks.cancel("slow")
            primary = await tasks.wait("slow")
            if scenario == "nested_propagate":
                raise primary["error"]
            if primary["state"] == "succeeded":
                tasks.cancel("backup")
            backup = await tasks.wait("backup")
            product = primary["outputs"]["product"] if primary["state"] == "succeeded" else backup["outputs"]["backup_product"]
            return {"terms": {"sum_square": square["outputs"]["sum_square"], "product": product,
                              "primary": primary["state"], "backup": backup["state"]}}
        return {"manage_tasks": manage}


@node(id="managed_math.outer", node_type="vibeflow.type.concurrent", rulesets=[],
      contract=contract(("problem",), selection="selection"), link_adapter=True)
class Outer(LinkedFormula):
    def run_pure(self, inputs, params):
        scenario = value(inputs, "problem")["scenario"]

        async def manage(tasks):
            if scenario in {"hit", "error_stop", "propagate", "cleanup_error"}:
                first = await tasks.wait_any(["fast", "slow"])
                if scenario == "propagate":
                    raise first["error"]
                tasks.cancel("slow")
            elif scenario == "timeout":
                while tasks.status("slow") == "pending":
                    await asyncio.sleep(.001)
                for _ in range(2):
                    if await tasks.wait("slow", 10) is not None:
                        raise ArithmeticError("the expanded calculation did not time out")
                tasks.cancel("slow")
            elif scenario == "queued":
                while tasks.status("fast") == "pending":
                    await asyncio.sleep(.001)
                if tasks.status("slow") != "pending":
                    raise ArithmeticError("the expanded calculation was not queued")
                tasks.cancel("slow")
                if (await tasks.wait("slow", 0))["state"] != "cancelled":
                    raise ArithmeticError("the queued calculation did not settle")
            fast, slow = await tasks.wait("fast"), await tasks.wait("slow")
            report = {"fast": fast["state"], "slow": slow["state"]}
            if scenario == "cleanup_error" and slow["state"] == "failed":
                report["cleanup_errors"] = [str(error) for error in slow["error"].cleanup_errors]
            if slow["state"] == "succeeded":
                alternative = slow["outputs"]["expanded"]
                if fast["state"] == "succeeded" and fast["outputs"]["direct"] != alternative["base"]:
                    raise ArithmeticError("the formulas disagree")
                report.update(alternative, method="expanded")
            elif fast["state"] == "succeeded":
                report.update(base=fast["outputs"]["direct"], method="direct")
            else:
                report.update(method="recovery")
            return {"selection": report}
        return {"manage_tasks": manage}
