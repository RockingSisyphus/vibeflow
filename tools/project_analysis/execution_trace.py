"""Observe calls to selected Python functions in one invocation of a CLI."""

from collections import defaultdict
from dataclasses import fields, is_dataclass
from enum import Enum
from fnmatch import fnmatchcase
from functools import cache
from hashlib import sha256
import inspect
import json
from pathlib import Path, PurePath
import runpy
import sys
from time import perf_counter_ns
from types import MappingProxyType, MemberDescriptorType


class Unavailable(ValueError):
    pass


def record_name(value):
    kind = type(value)
    return f"{kind.__module__}.{kind.__qualname__}"


def digest(value):
    payload = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def stored_field(value, name):
    member = inspect.getattr_static(value, name)
    if isinstance(member, MemberDescriptorType):
        return member.__get__(value, type(value))
    if inspect.getattr_static(type(member), "__get__", None) is not None:
        raise Unavailable(f"computed record field {record_name(value)}.{name}")
    return member


class Snapshot:
    def __init__(self, budget):
        self.remaining = budget
        self.seen = {}

    def value(self, value, path=""):
        self.remaining -= 1
        if self.remaining < 0:
            raise Unavailable(f"value limit at {path or '/'}")
        kind = type(value)
        if kind in (type(None), bool, int, str):
            return value
        if kind is float:
            return ["float", value.hex()]
        if kind is bytes:
            return ["bytes", value.hex()]
        if isinstance(value, Enum):
            return ["enum", record_name(value), value.name]
        if isinstance(value, PurePath):
            return ["path", str(value)]

        if kind not in (tuple, list, dict, MappingProxyType, set, frozenset) and not (
            not isinstance(value, type) and is_dataclass(value)
        ):
            raise Unavailable(f"{record_name(value)} at {path or '/'}")
        identity = id(value)
        if identity in self.seen:
            return ["reference", self.seen[identity]]
        self.seen[identity] = len(self.seen)
        if kind in (tuple, list):
            return [kind.__name__, [self.value(item, f"{path}/{index}") for index, item in enumerate(value)]]
        if kind in (dict, MappingProxyType):
            return [kind.__name__, [[self.value(key, f"{path}/key"), self.value(item, f"{path}/{index}")]
                                    for index, (key, item) in enumerate(value.items())]]
        if kind in (set, frozenset):
            # An unordered member with its own object graph needs a canonical order.
            if any(type(item) not in (type(None), bool, float, int, str, bytes) and not isinstance(item, Enum)
                   for item in value):
                raise Unavailable(f"unordered structured values at {path or '/'}")
            return [kind.__name__, sorted((self.value(item, path) for item in value), key=digest)]
        return ["record", record_name(value),
                [[field.name, self.value(stored_field(value, field.name), f"{path}/{field.name}")]
                 for field in fields(value)]]


def observe_value(value, budget):
    try:
        return {"digest": digest(Snapshot(budget).value(value))}
    except (AttributeError, RuntimeError, TypeError, ValueError) as error:
        return {"unavailable": str(error)}


def argument_names(code):
    extra = bool(code.co_flags & inspect.CO_VARARGS) + bool(code.co_flags & inspect.CO_VARKEYWORDS)
    return code.co_varnames[:code.co_argcount + code.co_kwonlyargcount + extra]


class Recorder:
    def __init__(self, options):
        self.root = Path(options["source"]).resolve()
        self.include = options["include"]
        self.args = options.get("arguments", {})
        self.budget = options.get("value_limit", 30000)
        self.limit = options.get("call_limit", 2000)
        self.stack_limit = options.get("stack_limit", 18)
        self.value_groups = options.get("value_groups", {})
        self.calls = []
        self.omitted = 0
        self.active = {}
        self.file = cache(self.source_path)
        self.selected = cache(self.selection)

    def source_path(self, filename):
        if filename.startswith("<"):
            return None
        candidate = Path(filename).resolve()
        if candidate.is_relative_to(self.root):
            return candidate.relative_to(self.root).as_posix()
        return None

    def selection(self, code):
        file = self.file(code.co_filename)
        if file is not None and any(
            fnmatchcase(f"{file}:{code.co_qualname}" if ":" in rule else code.co_qualname, rule)
            for rule in self.include
        ):
            return file
        return None

    def stack(self, frame):
        chain = []
        while frame is not None and len(chain) < self.stack_limit:
            if (file := self.file(frame.f_code.co_filename)) is not None:
                chain.append({"file": file, "line": frame.f_lineno, "function": frame.f_code.co_qualname})
            frame = frame.f_back
        return list(reversed(chain))

    def start(self, code, _offset):
        file = self.selected(code)
        if file is None:
            return
        if len(self.calls) >= self.limit:
            self.omitted += 1
            return
        frame = sys._getframe(1)
        names = argument_names(code)
        selection = self.args.get(f"{file}:{code.co_qualname}", self.args.get(code.co_qualname, names))
        values = frame.f_locals
        captured = {name: observe_value(values[name], self.budget) if name in values
                    else {"unavailable": "argument not present"} for name in selection}
        group = {name: record["digest"] for name, record in captured.items() if "digest" in record}
        row = {
            "id": len(self.calls) + 1, "file": file, "function": code.co_qualname, "line": code.co_firstlineno,
            "stack": self.stack(frame.f_back), "argument_coverage": "all" if set(selection) == set(names) else "selected",
            "arguments": captured, "argument_digest": digest(sorted(group.items())) if len(captured) == len(group) else None,
            "outcome": "incomplete",
        }
        self.calls.append(row)
        self.active[id(frame)] = (row, perf_counter_ns())

    def returned(self, code, _offset, value):
        if self.selected(code) is None:
            return
        active = self.active.pop(id(sys._getframe(1)), None)
        if active:
            row, start = active
            row.update(outcome="returned", elapsed_ms=(perf_counter_ns() - start) / 1e6,
                       result=observe_value(value, self.budget))

    def unwound(self, code, _offset, error):
        if self.selected(code) is None:
            return
        active = self.active.pop(id(sys._getframe(1)), None)
        if active:
            row, start = active
            row.update(outcome="raised", elapsed_ms=(perf_counter_ns() - start) / 1e6, exception_type=record_name(error))

    def report(self):
        by_call = defaultdict(list)
        for call in self.calls:
            if call["argument_digest"] is not None and call["outcome"] != "incomplete":
                key = call["file"], call["function"], call["line"], call["argument_digest"]
                by_call[key].append(call)
        groups = []
        for (file, function, line, signature), calls in sorted(by_call.items()):
            if len(calls) < 2:
                continue
            outcomes = {call.get("result", {}).get("digest") for call in calls}
            groups.append({
                "file": file, "function": function, "line": line, "argument_digest": signature,
                "argument_coverage": calls[0]["argument_coverage"], "calls": [call["id"] for call in calls],
                "result_comparison": "unavailable" if None in outcomes else "same" if len(outcomes) == 1 else "different",
            })
        result = {"calls": self.calls, "matching_arguments": groups, "omitted_calls": self.omitted}
        if self.value_groups:
            result["shared_values"] = list(self.shared_values())
        return result

    def shared_values(self):
        for label, parameters in self.value_groups.items():
            occurrences = defaultdict(list)
            for call in self.calls:
                function = call["function"]
                parameter = parameters.get(f'{call["file"]}:{function}', parameters.get(function))
                if parameter is None:
                    continue
                value = call["arguments"].get(parameter, {}).get("digest")
                if value is not None:
                    occurrences[value].append({"call": call["id"], "file": call["file"],
                                               "function": function, "parameter": parameter})
            for value, sites in sorted(occurrences.items()):
                if len({(site["file"], site["function"]) for site in sites}) > 1:
                    yield {"label": label, "value_digest": value, "occurrences": sites}


def run_cli(target):
    if target[0] == "-m":
        module, *arguments = target[1:]
        sys.argv = [module, *arguments]
        if not sys.flags.safe_path:
            sys.path[0] = str(Path.cwd())
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    else:
        script, *arguments = target
        sys.argv = [script, *arguments]
        if not sys.flags.safe_path:
            sys.path[0] = str(Path(script).resolve().parent)
        runpy.run_path(script, run_name="__main__")


def main():
    config, *target = sys.argv[1:]
    options = json.loads(Path(config).read_text(encoding="utf-8"))
    outcome = Path(options["output"])
    monitoring = getattr(sys, "monitoring", None)
    if monitoring is None:
        outcome.write_text(json.dumps({"error": "Python tracing needs sys.monitoring (CPython 3.12+)"}),
                           encoding="utf-8")
        run_cli(target)
        return
    recorder = Recorder(options)
    tool = next((candidate for candidate in (monitoring.PROFILER_ID, 3, 4)
                 if monitoring.get_tool(candidate) is None), None)
    if tool is None:
        outcome.write_text(json.dumps({"error": "no available Python profiling slot"}), encoding="utf-8")
        run_cli(target)
        return
    events = monitoring.events
    monitoring.use_tool_id(tool, "execution_trace")
    monitoring.register_callback(tool, events.PY_START, recorder.start)
    monitoring.register_callback(tool, events.PY_RETURN, recorder.returned)
    monitoring.register_callback(tool, events.PY_UNWIND, recorder.unwound)
    monitoring.set_events(tool, events.PY_START | events.PY_RETURN | events.PY_UNWIND)
    try:
        run_cli(target)
    finally:
        monitoring.set_events(tool, 0)
        outcome.write_text(json.dumps(recorder.report(), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
