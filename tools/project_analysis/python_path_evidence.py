"""Find structural evidence along Python call, state and configuration paths."""

from __future__ import annotations

import ast
from collections import defaultdict, deque
import posixpath
from urllib.parse import unquote, urlsplit

from .python_source_index import assigned, brief, in_scope, name_of, string_key


def leaf(expr):
    return expr.attr if isinstance(expr, ast.Attribute) else name_of(expr)


def location(function, node):
    return {"file": function.module.path, "line": node.lineno, "function": function.name,
            "expression": brief(node), "conditions": function.conditions(node)}


def schema_objects(value, pointer=""):
    if not isinstance(value, dict):
        return
    yield pointer, value
    for group in ("properties", "$defs", "definitions", "patternProperties", "dependentSchemas"):
        if isinstance(children := value.get(group), dict):
            for key, child in children.items():
                escaped = key.replace("~", "~0").replace("/", "~1")
                yield from schema_objects(child, f"{pointer}/{group}/{escaped}")
    for group in ("allOf", "anyOf", "oneOf", "prefixItems"):
        if isinstance(children := value.get(group), list):
            for position, child in enumerate(children):
                yield from schema_objects(child, f"{pointer}/{group}/{position}")
    for group in ("items", "additionalProperties", "if", "then", "else", "contains", "not"):
        if group in value:
            yield from schema_objects(value[group], f"{pointer}/{group}")


def get_field(expr):
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "get" and expr.args:
        if key := string_key(expr.args[0]):
            return name_of(expr.func.value), key
    return None, None


def alias_reads(function):
    for node in function.calls:
        receiver, field = get_field(node)
        if receiver and len(node.args) == 2:
            other_receiver, other_field = get_field(node.args[1])
            if receiver == other_receiver and other_field != field:
                yield receiver, field, other_field, node
    for node in function.nodes:
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            for left, right in zip(node.values, node.values[1:]):
                receiver, field = get_field(left)
                other_receiver, other_field = get_field(right)
                if receiver and receiver == other_receiver and other_field != field:
                    yield receiver, field, other_field, node


def schema_aliases(index, schemas, *, minimum=2):
    objects = []
    for path, schema in schemas.items():
        for pointer, node in schema_objects(schema):
            required = {key for key in (node.get("required") or []) if isinstance(key, str)}
            properties = set(node.get("properties") or {})
            if required:
                objects.append((path, pointer, required, properties | required))
    for function in index.functions.values():
        grouped = defaultdict(dict)
        for receiver, leading, fallback, node in alias_reads(function):
            grouped[receiver][leading, fallback] = node
        for group in grouped.values():
            for path, pointer, required, properties in objects:
                omitted = [(primary, fallback) for primary, fallback in group
                           if primary in required and fallback not in properties]
                if len(omitted) >= minimum:
                    yield {"schema": path, "pointer": pointer,
                           "aliases": [{"required": primary, "fallback": fallback,
                                        **location(function, group[primary, fallback])}
                                       for primary, fallback in sorted(omitted)]}


def delegated_target(index, function):
    statements = function.node.body
    if ast.get_docstring(function.node) is not None:
        statements = statements[1:]
    if len(statements) != 1 or not isinstance(statements[0], ast.Return):
        return None, None
    expr = statements[0].value
    while isinstance(expr, ast.Attribute):
        expr = expr.value
    if isinstance(expr, ast.Call):
        return index.resolve(function, expr), expr
    return None, None


def call_arguments(call):
    return {str(index): brief(arg) for index, arg in enumerate(call.args)} | {
        item.arg: brief(item.value) for item in call.keywords if item.arg is not None
    }


def argument_shape(expr):
    return leaf(expr) if isinstance(expr, (ast.Attribute, ast.Name)) else brief(expr)


def shared_argument_count(first, second):
    left, right = call_arguments(first), call_arguments(second)
    common = sum(left[key] == right[key] for key in left.keys() & right.keys())
    common += sum(
        argument_shape(a) == argument_shape(b) and brief(a) != brief(b)
        for a, b in zip(first.args, second.args)
    )
    return common


def ancestors(caller, incoming, depth):
    seen = {caller: []}
    queue = deque([caller])
    while queue:
        target = queue.popleft()
        if len(seen[target]) >= depth:
            continue
        for parent, call in incoming[target]:
            if parent not in seen:
                seen[parent] = [location(parent, call), *seen[target]]
                queue.append(parent)
    return seen


def related_calls(index, depth):
    incoming = defaultdict(list)
    external = defaultdict(list)
    for function in index.functions.values():
        for call in function.calls:
            callee = index.resolve(function, call)
            if callee is None:
                continue
            incoming[callee].append((function, call))
            wrapper = callee
            forwarding = []
            seen = {callee}
            for _ in range(depth):
                target, forwarding_call = delegated_target(index, callee)
                if target is None or target in seen:
                    break
                forwarding.append(location(callee, forwarding_call))
                callee = target
                seen.add(callee)
            if callee.module is not function.module and wrapper is not function:
                external[callee].append((function, call, forwarding))
    for callee, calls in external.items():
        for offset, (left, first, first_chain) in enumerate(calls):
            for right, second, second_chain in calls[offset + 1:]:
                if left.module is right.module or shared_argument_count(first, second) < 2:
                    continue
                left_roots, right_roots = ancestors(left, incoming, depth), ancestors(right, incoming, depth)
                common = min(left_roots.keys() & right_roots.keys(),
                             key=lambda root: (len(left_roots[root]) + len(right_roots[root]),
                                               root.module.path, root.node.lineno), default=None)
                yield {"callee": {"file": callee.module.path, "line": callee.node.lineno, "function": callee.name},
                       "arguments": [call_arguments(first), call_arguments(second)],
                       "conditional_returns": [location(callee, ret) for ret in callee.returns if callee.conditions(ret)],
                       "conditional_dispatch": [
                           location(callee, node) for node in callee.nodes if isinstance(node, ast.IfExp)
                           and (isinstance(node.body, ast.Call) or isinstance(node.orelse, ast.Call))
                       ],
                       "paths": [
                           [*left_roots.get(common, []), location(left, first), *first_chain],
                           [*right_roots.get(common, []), location(right, second), *second_chain],
                       ],
                       "shared_entry": {"file": common.module.path, "line": common.node.lineno,
                                        "function": common.name} if common is not None else None}


def effects(function, nodes):
    for statement in nodes:
        for node in in_scope(statement):
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    yield location(function, item.context_expr) | {"kind": "context"}
            elif isinstance(node, (ast.Call, ast.Raise, ast.Return)):
                yield location(function, node) | {"kind": type(node).__name__.lower()}
            elif any(isinstance(target, (ast.Subscript, ast.Attribute)) for target, _ in assigned(node)):
                yield location(function, node) | {"kind": "state_write"}


def state_and_policies(index, js_policies):
    identities = []
    branches = defaultdict(list, js_policies)
    contexts = defaultdict(list)
    for function in index.functions.values():
        for node in function.nodes:
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if isinstance(item.context_expr, ast.Call):
                        name = leaf(item.context_expr.func).removesuffix("_async").removesuffix("_sync")
                        if name:
                            contexts[name].append(location(function, item.context_expr) | {
                                "async": isinstance(node, ast.AsyncWith), "active": list(effects(function, node.body)),
                            })
            if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
                continue
            comparison = node.test
            if len(comparison.ops) != 1:
                continue
            operator = comparison.ops[0]
            left, right = comparison.left, comparison.comparators[0]
            if isinstance(operator, (ast.Is, ast.IsNot)) and name_of(left) and name_of(right):
                parent = function.module.parents[node]
                body = next((value for _, value in ast.iter_fields(parent)
                             if isinstance(value, list) and node in value), [])
                following = body[body.index(node) + 1:body.index(node) + 3] if body else []
                conditional = list(effects(function, node.body))
                if any(effect["kind"] == "state_write" for effect in conditional):
                    identities.append(location(function, comparison) | {
                        "guarded_effects": conditional, "following_effects": list(effects(function, following)),
                    })
            if isinstance(operator, (ast.Eq, ast.NotEq)) and (value := string_key(right)) and name_of(left):
                branches[leaf(left), value].append(location(function, comparison) | {
                    "effects": list(effects(function, node.body)),
                })
    return {
        "identity_guards": identities,
        "shared_branch_keys": [
            {"field": field, "value": value, "branches": sites}
            for (field, value), sites in sorted(branches.items())
            if len({site["file"] for site in sites}) > 1
        ],
        "shared_contexts": [
            {"context": name, "sites": sites} for name, sites in sorted(contexts.items())
            if len({site["file"] for site in sites}) > 1
        ],
    }


def iter_key(generator, expr):
    if (isinstance(generator.target, ast.Name) and isinstance(generator.iter, ast.Attribute)
            and isinstance(expr, ast.Attribute) and name_of(expr.value) == generator.target.id):
        return generator.iter.attr, expr.attr
    return None


def membership_projections(index):
    groups = defaultdict(list)
    for function in index.functions.values():
        tables = {}
        for node in function.nodes:
            for target, value in assigned(node):
                if not (isinstance(target, ast.Name) and isinstance(value, (ast.DictComp, ast.SetComp))
                        and len(value.generators) == 1):
                    continue
                if key := iter_key(value.generators[0], value.key if isinstance(value, ast.DictComp) else value.elt):
                    tables[target.id] = (*key, node)
        for node in function.nodes:
            if not isinstance(node, ast.comprehension):
                continue
            for guard in node.ifs:
                if not (isinstance(guard, ast.Compare) and len(guard.ops) == 1 and isinstance(guard.ops[0], ast.In)):
                    continue
                table = tables.get(name_of(guard.comparators[0]))
                key = iter_key(node, guard.left)
                if table and key and table[1] == key[1] and table[0] != key[0]:
                    groups[key[0], table[0], key[1]].append(
                        location(function, guard) | {"table": location(function, table[2])}
                    )
    for (searched, index_field, key), sites in sorted(groups.items()):
        if len({site["file"] for site in sites}) > 1:
            yield {"source_collection": searched, "lookup_collection": index_field,
                   "match_key": key, "sites": sites}


def shared_schema_objects(schemas):
    objects = {(path, pointer): node
               for path, schema in schemas.items() for pointer, node in schema_objects(schema)}
    refs = defaultdict(list)
    for (path, pointer), node in objects.items():
        if not isinstance(reference := node.get("$ref"), str):
            continue
        try:
            url = urlsplit(reference)
        except ValueError:
            continue
        if url.scheme or url.netloc or url.query:
            continue
        destination = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(url.path))) if url.path else path
        target = (destination, unquote(url.fragment))
        if target in objects:
            refs[target].append({"file": path, "pointer": pointer})
    for (path, pointer), sites in sorted(refs.items()):
        properties = objects[path, pointer].get("properties")
        if isinstance(properties, dict) and len({site["file"] for site in sites}) >= 2:
            yield set(properties), {"file": path, "pointer": pointer, "references": sites}


def bound_arguments(index, caller, call, callee):
    formal = [*callee.node.args.posonlyargs, *callee.node.args.args]
    parent = callee.module.parents[callee.node]
    is_static = any(name_of(decorator).rsplit(".", 1)[-1] == "staticmethod"
                    for decorator in callee.node.decorator_list)
    if formal and isinstance(parent, ast.ClassDef) and not is_static and isinstance(call.func, ast.Attribute):
        receiver = index.qualified(caller, name_of(call.func.value))
        if receiver not in index.classes:
            formal = formal[1:]
    yield from zip((param.arg for param in formal), call.args)
    yield from ((item.arg, item.value) for item in call.keywords if item.arg is not None)


def parameter_fields(function, parameter):
    aliases = {parameter}
    reads = {}
    for node in function.nodes:
        for target, value in assigned(node):
            if isinstance(target, ast.Name) and isinstance(value, ast.Name) and value.id in aliases:
                aliases.add(target.id)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and name_of(node.value) in aliases:
            reads.setdefault(node.attr, node)
        elif isinstance(node, ast.Call):
            receiver, field = get_field(node)
            if receiver in aliases:
                reads.setdefault(field, node)
    return reads


def recursive_field_reads(index, function, parameter, depth, visited):
    if (function, parameter) in visited:
        return set()
    visited.add((function, parameter))
    fields = set(parameter_fields(function, parameter))
    if depth > 0:
        for call in function.calls:
            if callee := index.resolve(function, call):
                for formal, actual in bound_arguments(index, function, call, callee):
                    if name_of(actual) == parameter:
                        fields.update(recursive_field_reads(index, callee, formal, depth - 1, visited))
    return fields


def outer_only_fields(index, schemas, depth):
    common_schemas = list(shared_schema_objects(schemas))
    if not common_schemas:
        return
    for outer in index.functions.values():
        typed = {param.arg: index.qualified(outer, name_of(param.annotation))
                 for param in (*outer.node.args.posonlyargs, *outer.node.args.args, *outer.node.args.kwonlyargs)
                 if param.annotation is not None}
        for call in outer.calls:
            worker = index.resolve(outer, call)
            if worker is None or worker is outer:
                continue
            recursive = [item for item in worker.calls if index.resolve(worker, item) is worker]
            if not recursive:
                continue
            worker_types = {param.arg: index.qualified(worker, name_of(param.annotation))
                            for param in (*worker.node.args.posonlyargs, *worker.node.args.args, *worker.node.args.kwonlyargs)
                            if param.annotation is not None}
            for formal, actual in bound_arguments(index, outer, call, worker):
                param = name_of(actual)
                dtype = typed.get(param)
                if not dtype or dtype != worker_types.get(formal):
                    continue
                child_calls = [item for item in recursive
                               if any(name == formal and name_of(value) != formal
                                      for name, value in bound_arguments(index, worker, item, worker))]
                if not child_calls:
                    continue
                outer_reads = parameter_fields(outer, param)
                worker_reads = recursive_field_reads(index, worker, formal, depth, set())
                for keys, schema in common_schemas:
                    if len(keys & worker_reads) < 2:
                        continue
                    for field in sorted(keys & (outer_reads.keys() - worker_reads)):
                        yield {"field": field, "type": dtype, "outer_read": location(outer, outer_reads[field]),
                               "initial_call": location(outer, call),
                               "recursive_calls": [location(worker, item) for item in child_calls],
                               "shared_schema": schema, "worker_schema_fields_read": sorted(keys & worker_reads)}


def scan(index, schemas, javascript_policies, depth):
    return {
        "schema_aliases": list(schema_aliases(index, schemas)),
        "outer_only_fields": list(outer_only_fields(index, schemas, depth)),
        "possible_shared_work": list(related_calls(index, depth)),
        "membership_projections": list(membership_projections(index)),
        **state_and_policies(index, javascript_policies),
    }
