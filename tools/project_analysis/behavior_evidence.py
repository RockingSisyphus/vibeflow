"""Run declared entry points against the same input and compare observed results."""

from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urljoin

from .python_path_evidence import schema_aliases
from .python_source_index import PythonSources


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def at_pointer(value, pointer):
    if pointer == "":
        return value
    if not pointer.startswith("/"):
        raise ValueError(f"invalid JSON pointer {pointer!r}")
    for piece in pointer.split("/")[1:]:
        key = piece.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and key.isdecimal():
            value = value[int(key)]
        else:
            value = value[key]
    return value


def expand(template, variables):
    for name, value in variables.items():
        template = template.replace("{" + name + "}", str(value))
    return template


def path_for(value, variables, base):
    return (base / expand(value, variables)).resolve()


def within(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"input must be inside the fixture: {relative}")
    return path


def changed_value(schema_type):
    types = {schema_type} if isinstance(schema_type, str) else set(schema_type or ())
    for kind, value in (("array", []), ("object", {}), ("null", None), ("boolean", False), ("string", ""), ("number", 0.5)):
        if kind not in types:
            return value
    raise ValueError("the declared schema types have no supported alternate value")


def generated_cases(document, plan, schemas, source):
    aliases = None
    for item in plan:
        target = item["at"]
        schema_file, schema = schemas[item["schema_entry"]]
        pointer = item.get("schema_pointer", "")
        shape = at_pointer(schema, pointer)
        record = at_pointer(document, target)
        if not isinstance(record, dict) or not isinstance(shape, dict):
            raise ValueError("an input generator needs an object and its schema object")
        changes = item.get("mutations", ["required", "wrong_type", "aliases"])
        prefix = item.get("name", target or "root")

        for key in shape.get("required", []):
            if "required" in changes and key in record:
                mutated = deepcopy(document)
                del at_pointer(mutated, target)[key]
                yield f"{prefix} remove {key}", mutated, {"kind": "missing", "at": target, "keys": [key]}
        if "wrong_type" in changes:
            for key, prop in shape.get("properties", {}).items():
                if key in record and isinstance(prop, dict) and "type" in prop:
                    try:
                        alternate = changed_value(prop["type"])
                    except ValueError:
                        continue
                    mutated = deepcopy(document)
                    at_pointer(mutated, target)[key] = alternate
                    if canonical(alternate) != canonical(record[key]):
                        yield f"{prefix} change type of {key}", mutated, {"kind": "wrong_type", "at": target, "keys": [key]}

        if "aliases" not in changes:
            continue
        if aliases is None:
            aliases = list(schema_aliases(PythonSources(source),
                                          {str(file): schema for file, schema in schemas.values()}, minimum=1))
        substitutions = {}
        for hint in aliases:
            if hint["schema"] != str(schema_file) or hint["pointer"] != pointer:
                continue
            candidates = {(leaf["required"], leaf["fallback"]): leaf for leaf in hint["aliases"]
                          if leaf["required"] in record and leaf["fallback"] not in record}
            for pair, site in candidates.items():
                substitutions.setdefault((pair,), []).append(site)
            if (len(candidates) > 1 and len({pair[0] for pair in candidates}) == len(candidates)
                    and len({pair[1] for pair in candidates}) == len(candidates)):
                substitutions.setdefault(tuple(sorted(candidates)), []).extend(candidates.values())
        for group, sites in sorted(substitutions.items()):
            mutated = deepcopy(document)
            entry = at_pointer(mutated, target)
            for key, alias in group:
                entry[alias] = entry.pop(key)
            description = ", ".join(f"{key} -> {alias}" for key, alias in group)
            yield (f"{prefix} aliases {description}", mutated,
                   {"kind": "alias", "at": target, "keys": dict(group), "source_locations": sites})


def build_validator(path, schema):
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012

    if isinstance(schema, dict):
        schema = {"$id": path.as_uri(), **schema}
    namespace = schema.get("$id", path.as_uri()) if isinstance(schema, dict) else path.as_uri()
    resources = []
    for candidate in sorted({path, *path.parent.glob("*.json")}):
        definition = schema if candidate == path else read_json(candidate)
        if not isinstance(definition, (dict, bool)):
            continue
        resource = Resource.from_contents(definition, default_specification=DRAFT202012)
        resources.extend((uri, resource) for uri in {candidate.as_uri(), urljoin(namespace, candidate.name)})
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as error:
        raise ValueError(f"{path}: {error.message}") from error
    return Draft202012Validator(schema, registry=Registry().with_resources(resources).crawl())


def validate(validator, path):
    failures = list(validator.iter_errors(read_json(path)))
    return {
        "accepted": not failures,
        "errors": [{"path": list(failure.absolute_path), "schema_path": list(failure.absolute_schema_path),
                    "keyword": failure.validator, "message": failure.message} for failure in failures],
    }


def wrapped_command(argv, trace, variables, job):
    start = 2 if argv[1:2] == ["-B"] else 1
    target = argv[start:]
    if not target or (target[0].startswith("-") and target[0] != "-m") or target == ["-m"]:
        raise ValueError("Python trace expects python [-B] -m module ... or python [-B] script.py ...")
    config = job / "trace-config.json"
    output = job / "trace-result.json"
    source = path_for(trace.get("source", "{source}"), variables, variables["workspace"])
    incl = trace.get("include", ["*"])
    if not isinstance(incl, list) or not incl or not all(isinstance(item, str) and item for item in incl):
        raise ValueError("trace include patterns must be a nonempty list of strings")
    config.write_text(canonical({**trace, "source": str(source), "include": incl, "output": str(output)}),
                      encoding="utf-8")
    runner = Path(__file__).with_name("execution_trace.py")
    return [*argv[:start], str(runner), str(config), *target], output


def observe(plan, variables, *, value=None, process=None):
    observations, errors = {}, {}
    values = {("stdout", None): value} if process is None else {}
    for name, recipe in plan.items():
        try:
            if "exit_codes" in recipe:
                if process is None:
                    raise ValueError("exit_codes applies to a command")
                observed = process.returncode in recipe["exit_codes"]
            else:
                origin = expand(recipe.get("from", "stdout"), variables)
                prefix = recipe.get("line_prefix")
                key = (origin, prefix)
                if key not in values:
                    if origin == "stdout" and process is not None:
                        payload = process.stdout
                        if prefix is not None:
                            matched = [line[len(prefix):] for line in payload.splitlines() if line.startswith(prefix)]
                            if len(matched) != 1:
                                raise ValueError(f"expected one stdout line with prefix {prefix!r}, found {len(matched)}")
                            payload = matched[0]
                        values[key] = json.loads(payload)
                    elif prefix is not None:
                        raise ValueError("line_prefix applies to command stdout")
                    else:
                        values[key] = read_json(variables["workspace"] / origin)
                observed = at_pointer(values[key], recipe.get("pointer", ""))
                if "one_of" in recipe:
                    observed = any(canonical(observed) == canonical(expected) for expected in recipe["one_of"])
            observations[name] = observed
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            errors[name] = f"{type(error).__name__}: {error}"
    return observations, errors


def execute(entry, variables, job, validator, timeout):
    if validator is not None:
        try:
            value = validate(validator, variables["input"])
            results, errors = observe(entry["observe"], variables, value=value)
        except Exception as error:
            return {"error": f"schema observation failed: {error}", "observations": {}}
        return {"observations": results, "observation_errors": errors}

    argv = [expand(arg, variables) for arg in entry["argv"]]
    env = {**os.environ, **{key: expand(val, variables) for key, val in entry.get("env", {}).items()}}
    temporary = job / "tmp"
    temporary.mkdir()
    env.update(TMPDIR=str(temporary), TMP=str(temporary), TEMP=str(temporary), PYTHONDONTWRITEBYTECODE="1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    trace_file = None
    if "trace" in entry:
        argv, trace_file = wrapped_command(argv, entry["trace"], variables, job)
    cwd = path_for(entry.get("cwd", "{workspace}"), variables, variables["workspace"])
    try:
        for number, command in enumerate(entry.get("before", ()), start=1):
            preparation = subprocess.run([expand(arg, variables) for arg in command], cwd=cwd, env=env,
                                         capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
            if preparation.returncode:
                return {"error": f"preparation command {number} exited {preparation.returncode}", "observations": {},
                        "preparation_output": {"stdout": preparation.stdout[-2500:], "stderr": preparation.stderr[-2500:]}}
        process = subprocess.run(argv, cwd=cwd, env=env, capture_output=True,
                                 encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"error": str(error), "observations": {}}
    if process.returncode < 0:
        return {"error": f"child terminated by signal {-process.returncode}", "observations": {}}
    results, errors = observe(entry["observe"], variables, process=process)
    row = {"exit_code": process.returncode, "observations": results, "observation_errors": errors}
    if errors and process.stderr:
        row["stderr_tail"] = process.stderr[-1500:]
    if trace_file is not None:
        try:
            row["trace"] = read_json(trace_file)
        except (OSError, ValueError) as error:
            row["trace"] = {"error": f"trace unavailable: {error}", "stderr_tail": process.stderr[-1500:]}
    return row


def field_comparison(left, right, observations, fields):
    first, second = observations
    result = {}
    for name in fields:
        values = {label: value[name] for label, value in ((left, first), (right, second)) if name in value}
        if len(values) < 2:
            status = "inconclusive"
        else:
            status = "equal" if canonical(first[name]) == canonical(second[name]) else "different"
        result[name] = {"status": status, "values": values}
    return result


def compare(entries, projections):
    for comparison in projections:
        left, right = comparison["entries"]
        observations = [entries[name]["observations"] for name in (left, right)]
        fields = field_comparison(left, right, observations, comparison["fields"])
        yield {"entries": [left, right], "fields": fields}


def compare_cases(rows, projections):
    by_case = {row["case"]: row["entries"] for row in rows}
    for comparison in projections:
        entry = comparison["entry"]
        left, right = comparison["cases"]
        observations = [by_case[name][entry]["observations"] for name in (left, right)]
        fields = field_comparison(left, right, observations, comparison["fields"])
        yield {"entry": entry, "cases": [left, right], "fields": fields}


def run(path, source):
    path = path.resolve()
    plan = read_json(path)
    variables = {"source": source, "manifest": path.parent, "python": sys.executable}
    fixture = path_for(plan["fixture"], variables, path.parent)
    input_file = plan.get("input")
    if input_file is None and (plan.get("generate") or plan.get("cases")
                               or any("schema" in entry for entry in plan["entrypoints"].values())):
        raise ValueError("schema validation and input variants need an input path inside the fixture")
    schemas = {
        name: (schema, read_json(schema))
        for name, entry in plan["entrypoints"].items() if "schema" in entry
        for schema in [path_for(entry["schema"], variables, path.parent)]
    }
    validators = {name: build_validator(file, schema) for name, (file, schema) in schemas.items()}
    inputs = [("baseline", None, None)]
    for case in plan.get("cases", []):
        variant = path_for(case["input"], variables, path.parent)
        inputs.append((case["name"], variant.read_bytes(), {"kind": "fixture"}))
    generators = plan.get("generate", [])
    if generators:
        document = read_json(within(fixture, input_file))
        inputs.extend((name, canonical(value).encode("utf-8"), evidence)
                      for name, value, evidence in generated_cases(document, generators, schemas, source))
    if len({name for name, _, _ in inputs}) != len(inputs):
        raise ValueError("replay case names must be distinct")

    comparisons = plan.get("compare", [])
    rows = []
    with TemporaryDirectory(prefix="behavior-replay-") as directory:
        root = Path(directory).resolve()
        for case_number, (name, content, change) in enumerate(inputs):
            entries = {}
            for index, (entry_name, entry) in enumerate(plan["entrypoints"].items()):
                job = root / f"{case_number}-{index}"
                workspace = job / "workspace"
                shutil.copytree(fixture, workspace, symlinks=True,
                                ignore=shutil.ignore_patterns(".git", "__pycache__"))
                bound = {**variables, "workspace": workspace}
                if input_file is not None:
                    bound["input"] = within(workspace, input_file)
                    if content is not None:
                        bound["input"].write_bytes(content)
                entries[entry_name] = execute(entry, bound, job, validators.get(entry_name),
                                              entry.get("timeout", plan.get("timeout", 60)))
            rows.append({"case": name, "change": change, "entries": entries,
                         "comparisons": list(compare(entries, comparisons))})
    totals = Counter(field["status"] for row in rows for pair in row["comparisons"] for field in pair["fields"].values())
    result = {"manifest": str(path), "cases": rows, "comparison_counts": dict(sorted(totals.items()))}
    if plan.get("compare_cases"):
        result["case_comparisons"] = list(compare_cases(rows, plan["compare_cases"]))
    return result
