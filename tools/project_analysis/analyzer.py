"""Locate possible maintenance issues with source evidence and optional behavior replay."""

from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from subprocess import CalledProcessError
import sys

from . import artifact_evidence, behavior_evidence, javascript_evidence, python_path_evidence, structural_patterns
from .python_source_index import PythonSources, assigned, brief, in_scope, name_of, source_files, string_key
from .reporting import compact_comparisons


def arguments(call, function):
    positional = (*function.node.args.posonlyargs, *function.node.args.args)
    result = {formal.arg: actual for formal, actual in zip(positional, call.args)}
    result.update((item.arg, item.value) for item in call.keywords if item.arg is not None)
    return result


@dataclass(frozen=True)
class Write:
    mapping: str
    field: str | None
    value: ast.expr
    node: ast.AST
    form: str
    via: ast.AST | None = None


def dict_literal(value):
    return isinstance(value, ast.Dict) or (isinstance(value, ast.Call) and name_of(value.func) == "dict")


def record_constructor(value):
    return isinstance(value, ast.Call) and name_of(value.func).rsplit(".", 1)[-1][:1].isupper()


def mapping_fields(mapping, value, node, form):
    if isinstance(value, ast.Dict):
        fields = []
        for key, item in zip(value.keys, value.values):
            if key is None:
                fields.extend(mapping_fields(mapping, item, node, form))
            else:
                fields.append(Write(mapping, string_key(key), item, node, form))
        return fields
    if record_constructor(value) or isinstance(value, ast.Call) and name_of(value.func) == "dict":
        fields = [
            field for arg in value.args for field in mapping_fields(mapping, arg, node, form)
        ] if dict_literal(value) else []
        for item in value.keywords:
            if item.arg is None:
                fields.extend(mapping_fields(mapping, item.value, node, form))
            else:
                fields.append(Write(mapping, item.arg, item.value, item.value, form))
        return fields
    return [Write(mapping, None, value, node, form)]


def mapping_writes(nodes):
    for node in nodes:
        for target, value in assigned(node):
            if isinstance(target, ast.Subscript):
                if mapping := name_of(target.value):
                    yield Write(mapping, string_key(target.slice), value, node, "item assignment")
            elif isinstance(node, ast.AugAssign) and isinstance(node.op, ast.BitOr):
                if mapping := name_of(target):
                    yield from mapping_fields(mapping, value, node, "mapping union")
            elif dict_literal(value) and (mapping := name_of(target)):
                yield from mapping_fields(mapping, value, node, "mapping literal")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and (mapping := name_of(node.func.value)):
            if node.func.attr == "update":
                for value in node.args:
                    yield from mapping_fields(mapping, value, node, "mapping update")
                for keyword in node.keywords:
                    yield Write(mapping, keyword.arg, keyword.value, node, "mapping update")
            elif node.func.attr == "setdefault" and len(node.args) > 1:
                yield Write(mapping, string_key(node.args[0]), node.args[1], node, "mapping default")


def upstream(index, function, expr, before, depth, visited):
    if depth <= 0:
        return
    for node in in_scope(expr):
        targets = []
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            locals_before = [(site, value) for site, value in function.locals.get(node.id, ()) if site.lineno < before]
            for site, value in locals_before or function.module.globals.get(node.id, ()):
                targets.append((function, site, value, f"definition of {node.id}"))
        if isinstance(node, ast.Call) and (callee := index.resolve(function, node)):
            targets.extend((callee, ret, ret.value, f"return from {callee.name}") for ret in callee.returns)
        for owner, site, value, form in targets:
            key = (owner.module.path, site.lineno, form)
            if key not in visited:
                visited.add(key)
                yield owner.locus(site, form, value)
                yield from upstream(index, owner, value, site.lineno, depth - 1, visited)


def dynamic_mapping_input(helper, write, actuals):
    node = write.node
    while (node := helper.module.parents.get(node)) is not None and node is not helper.node:
        if isinstance(node, (ast.For, ast.AsyncFor)) and isinstance(node.iter, ast.Call):
            target = node.iter.func
            if isinstance(target, ast.Attribute) and target.attr == "items":
                if actual := actuals.get(name_of(target.value)):
                    return actual
    return None


def references(expr):
    return {name for node in in_scope(expr)
            if isinstance(node, (ast.Name, ast.Attribute)) and (name := name_of(node))}


def exposed_names(function, result, before):
    reachable = references(result)
    known = set()
    for _ in range(3):
        todo = reachable - known
        if not todo:
            break
        known.update(todo)
        for name in todo:
            for site, value in function.locals.get(name, ()):
                if site.lineno < before and isinstance(value, (ast.Name, ast.Attribute, ast.Dict, ast.List, ast.Tuple)):
                    reachable.update(references(value))
    return reachable


def collection_items(call):
    if not call.args:
        return []
    action = call.func.attr
    if action == "append" or action == "insert" and len(call.args) > 1:
        return [call.args[-1]]
    if action == "extend" and isinstance(call.args[0], (ast.List, ast.Tuple)):
        return call.args[0].elts
    if action == "extend" and isinstance(call.args[0], (ast.ListComp, ast.GeneratorExp)):
        return [call.args[0].elt]
    return []


def output_map_writes(index, writes, function, result, output):
    returned = exposed_names(function, result, output.lineno)
    for write in writes[function]:
        if write.node.lineno <= output.lineno and write.mapping in returned:
            yield write, None
    for call in function.calls:
        if call.lineno >= output.lineno:
            continue
        if isinstance(call.func, ast.Attribute):
            mapping = name_of(call.func.value)
            if mapping in returned:
                for item in collection_items(call):
                    if dict_literal(item) or record_constructor(item):
                        yield from ((write, None) for write in mapping_fields(mapping, item, call, "list record"))
                    elif item_name := name_of(item):
                        for write in writes[function]:
                            if write.mapping == item_name and write.node.lineno < output.lineno:
                                yield Write(mapping, write.field, write.value, write.node, "appended record", call), None
        helper = index.resolve(function, call)
        if helper is None or not helper.name.startswith(function.name + ".") or helper.module is not function.module:
            continue
        actuals = arguments(call, helper)
        for write in writes[helper]:
            actual_target = name_of(actuals.get(write.mapping))
            mapping = actual_target or write.mapping
            if mapping not in returned:
                continue
            if write.mapping in helper.locals and not actual_target:
                continue
            origin = dynamic_mapping_input(helper, write, actuals)
            if write.field is None and isinstance(origin, ast.Dict):
                yield from ((entry, (helper, write)) for entry in mapping_fields(mapping, origin, call, "nested write"))
            else:
                candidate = origin if origin is not None else call
                yield Write(mapping, write.field, candidate, call, "nested write"), (helper, write)
        for nested_call in helper.calls:
            if not isinstance(nested_call.func, ast.Attribute):
                continue
            mapping = name_of(nested_call.func.value)
            if mapping not in returned or mapping in helper.locals:
                continue
            for item in collection_items(nested_call):
                for write in writes[helper]:
                    if write.mapping == name_of(item):
                        yield Write(mapping, write.field, call, call, "nested appended record"), (helper, write)


def outputs(function):
    for ret in function.returns:
        yield ret, ret.value, None
    for call in function.calls:
        if not (isinstance(call.func, ast.Attribute) and call.args):
            continue
        if call.func.attr in {"write_text", "write_bytes"}:
            for serializer in in_scope(call.args[0]):
                if (isinstance(serializer, ast.Call) and serializer.args
                        and name_of(serializer.func) in {"json.dumps", "pickle.dumps"}):
                    yield call, serializer.args[0], brief(call.func.value)
        elif name_of(call.func) in {"json.dump", "pickle.dump"} and len(call.args) >= 2:
            yield call, call.args[0], brief(call.args[1])


def observations(index, writes, function, depth):
    for output, result, sink in outputs(function):
        if dict_literal(result) or record_constructor(result):
            possible = [(item, None) for item in mapping_fields("output", result, output, "output field")]
        else:
            possible = []
        possible.extend(output_map_writes(index, writes, function, result, output))
        keys = defaultdict(set)
        for write, _ in possible:
            if write.field is not None:
                keys[write.mapping].add(write.field)
        for write, nested in possible:
            record = function.locus(write.node, write.form, write.value)
            record.update(container=write.mapping, output_line=output.lineno)
            if sink is None:
                record["return_line"] = output.lineno
            else:
                record["sink"] = sink
            if write.via is not None:
                record["via_line"] = write.via.lineno
            if nested is not None:
                helper, original = nested
                record["nested_write"] = helper.locus(original.node, original.form, original.value)
            record["upstream"] = list(upstream(index, function, write.value, write.node.lineno, depth, set()))
            for field in [write.field] if write.field is not None else sorted(keys[write.mapping] or {"*"}):
                yield field, {**record, "key_exact": write.field is not None}


def scan(index, depth):
    by_field = defaultdict(dict)
    artifacts = defaultdict(dict)
    collections = defaultdict(dict)
    writes = {function: list(mapping_writes(function.nodes)) for function in index.functions.values()}
    for function in index.functions.values():
        for field, writer in observations(index, writes, function, depth):
            path = writer["file"], writer["function"], writer["container"], writer["line"], writer["expression"]
            by_field[field][path] = writer
            if "sink" in writer:
                artifacts[writer["file"], writer["sink"], writer["output_line"]][field, *path] = writer
            if writer["form"] in {"list record", "appended record", "nested appended record"}:
                collections[writer["file"], writer["function"], writer["container"]][field, *path] = writer
    candidates = [
        {"field": field, "writes": [writers[key] for key in sorted(writers)]}
        for field, writers in sorted(by_field.items())
        if len(writers) > 1
    ]
    return {"files": len(index.modules), "functions": len(index.functions), "candidate_fields": len(candidates),
            "candidate_writes": sum(len(row["writes"]) for row in candidates),
            "parse_errors": index.errors, "candidates": candidates,
            "artifacts": [
                {"file": file, "sink": sink, "line": line,
                 "writes": [{"field": key[0], **writer} for key, writer in sorted(writes.items())]}
                for (file, sink, line), writes in sorted(artifacts.items())
            ],
            "collection_records": [
                {"file": file, "function": function, "collection": container,
                 "fields": [{"field": key[0], **writer} for key, writer in sorted(writes.items())]}
                for (file, function, container), writes in sorted(collections.items())
            ]}


def structural_report(index, schemas):
    modules = [structural_patterns.Module(module.name, module.path, module.tree)
               for module in index.modules.values()]
    return structural_patterns.summarize(modules, schemas)


def artifact_reports(index, paths):
    reports = [artifact_evidence.scan(path.resolve()) for path in paths]
    duplicates = [row for report in reports for row in report["repeated_rows"]]
    values = {value for row in duplicates for value in row["common_values"].values() if isinstance(value, str)}
    sites = defaultdict(list)
    if values:
        for module in index.modules.values():
            for node in ast.walk(module.tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in values:
                    sites[node.value].append({"file": module.path, "line": node.lineno})
    for row in duplicates:
        row["source_literals"] = [
            {"field": field, "value": value, "sites": sites[value]} for field, value in row["common_values"].items()
            if isinstance(value, str) and value in sites
        ]
    return reports


def analyze(root, depth, origins_only, paths):
    index = PythonSources(root)
    report = scan(index, depth)
    if paths:
        report["artifact_overlaps"] = artifact_reports(index, paths)
    if origins_only:
        return report
    schemas, schema_errors = {}, []
    for path in source_files(root, {".json"}):
        if path.name.endswith(".schema.json"):
            relative = path.relative_to(root).as_posix()
            try:
                schemas[relative] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError) as error:
                schema_errors.append({"file": relative, "error": str(error)})
    foreign, policies = javascript_evidence.scan(root, source_files(root, javascript_evidence.DIALECTS), depth)
    report["structure"] = structural_report(index, schemas)
    report["schema_parse_errors"] = schema_errors
    report.update(python_path_evidence.scan(index, schemas, policies, depth))
    report["javascript"] = foreign
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, default=Path(__file__).resolve().parents[2],
                        help="source directory (default: this checkout)")
    parser.add_argument("--depth", type=int, default=4, help="steps when following definitions and known helper calls")
    parser.add_argument("--origins-only", action="store_true", help="report Python output provenance only")
    parser.add_argument("--all-candidates", action="store_true", help="emit every comparison as a separate record")
    parser.add_argument("--artifact", action="append", type=Path, default=[],
                        help="compare repeated records in an emitted JSON file (repeatable)")
    parser.add_argument("--replay", type=Path,
                        help="run the declared entry points and report differences and optional Python traces")
    args = parser.parse_args()
    if not args.source.is_dir() or args.depth < 0:
        parser.error("provide a source directory and a nonnegative depth")
    root = args.source.resolve()
    if args.replay is not None and (args.artifact or args.origins_only or args.all_candidates):
        parser.error("--replay uses a separate report. Run source and artifact scans separately.")
    try:
        if args.replay is not None:
            report = behavior_evidence.run(args.replay, root)
        else:
            report = analyze(root, args.depth, args.origins_only, args.artifact)
            if not (args.origins_only or args.all_candidates):
                compact_comparisons(report)
    except CalledProcessError as error:
        parser.error(error.stderr.decode("utf-8", errors="replace").strip() or str(error))
    except (OSError, ValueError, ImportError, KeyError, IndexError, TypeError) as error:
        parser.error(str(error))
    sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
