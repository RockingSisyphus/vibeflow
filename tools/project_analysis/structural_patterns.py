"""Read-only evidence scanner for a Python package and its JSON schemas."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import importlib.util
import re

from .python_path_evidence import schema_objects


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.comprehension)
BRANCHES = (*LOOPS, ast.If, ast.Match, ast.Try, ast.TryStar)
ITERATION = (*LOOPS, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
DIAGNOSTIC = re.compile(r"[A-Z][A-Z0-9]*(?:[._][A-Z0-9]+)+")


@dataclass
class Module:
    name: str
    path: str
    tree: ast.Module
    parents: dict[ast.AST, ast.AST] = field(init=False)
    imports: dict[str, str] = field(init=False)

    def __post_init__(self):
        self.parents = {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}
        self.imports = {}
        package = self.name if self.path.endswith("__init__.py") else self.name.rpartition(".")[0]
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            namespace = node.module or ""
            if node.level:
                if not package:
                    continue
                try:
                    namespace = importlib.util.resolve_name("." * node.level + namespace, package)
                except ImportError:
                    continue
            for item in node.names:
                self.imports[item.asname or item.name] = f"{namespace}.{item.name}"

    def site(self, node, **details):
        return {"path": self.path, "line": node.lineno, **details}

    def ancestor(self, node, types):
        parent = self.parents.get(node)
        while parent is not None and not isinstance(parent, FUNCTIONS):
            if isinstance(parent, types):
                return parent
            parent = self.parents.get(parent)
        return None


def report(code, subject, locations, **facts):
    return {
        "code": code,
        "subject": subject,
        "locations": sorted(locations, key=lambda item: (item["path"], item["line"])),
        **facts,
    }


def multi_file(locations):
    return len({site["path"] for site in locations}) > 1


def leaf(expression):
    if isinstance(expression, ast.Name):
        return expression.id
    return expression.attr if isinstance(expression, ast.Attribute) else ""


def literal(expression):
    return expression.value if isinstance(expression, ast.Constant) else None


def choices(expression):
    if isinstance(expression, ast.Call) and leaf(expression.func) in {"frozenset", "set", "list", "tuple"}:
        if len(expression.args) == 1 and not expression.keywords:
            expression = expression.args[0]
    if isinstance(expression, (ast.Tuple, ast.List, ast.Set)):
        values = [literal(item) for item in expression.elts]
        if all(isinstance(value, str) for value in values):
            return tuple(sorted(set(values)))
    return ()


def enum_locations(value):
    for pointer, node in schema_objects(value):
        options = node.get("enum")
        if isinstance(options, list) and all(isinstance(item, str) for item in options):
            yield tuple(sorted(set(options))), f"{pointer}/enum"


def choice_findings(modules, schemas):
    locations = defaultdict(dict)
    anchored = set()

    def add(domain, item, explicit=False):
        if len(domain) < 2:
            return
        key = (item["path"], item["line"], item.get("pointer", ""))
        if explicit or key not in locations[domain]:
            locations[domain][key] = item
        if explicit:
            anchored.add(domain)

    for module in modules:
        for statement in module.tree.body:
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else (statement.target,)
                names = [name.id for name in targets if isinstance(name, ast.Name) and name.id.isupper()]
                if names:
                    add(choices(statement.value), module.site(statement, context=", ".join(names)), explicit=True)
        for node in ast.walk(module.tree):
            if isinstance(node, ast.keyword) and node.arg == "choices":
                add(choices(node.value), module.site(node, context="choices="), explicit=True)
            elif isinstance(node, ast.Subscript):
                name = leaf(node.value)
                if name == "Literal" or module.imports.get(name) == "typing.Literal":
                    add(choices(node.slice), module.site(node, context="Literal"), explicit=True)
            elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
                domain = choices(node)
                tokens = isinstance(module.parents.get(node), (ast.Compare, *LOOPS)) and all(
                    value and all(not char.isalnum() for char in value) for value in domain
                )
                add(domain, module.site(node, context="literal"), explicit=tokens)
    for path, schema in schemas.items():
        for domain, pointer in enum_locations(schema):
            add(domain, {"path": path, "line": 1, "context": "enum", "pointer": pointer}, explicit=True)
    for domain, sites in locations.items():
        if domain in anchored and multi_file(sites.values()):
            yield report("REPEATED_CHOICES", ", ".join(domain), sites.values(), values=domain)


def data_findings(module):
    records = {node.name: node for node in module.tree.body if isinstance(node, ast.ClassDef)
               and any(leaf(dec.func if isinstance(dec, ast.Call) else dec) == "dataclass"
                       for dec in node.decorator_list)}
    fields = {name: {item.target.id: item for item in node.body
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)}
              for name, node in records.items()}
    constants = {node.targets[0].id: choices(node.value) for node in module.tree.body
                 if isinstance(node, ast.Assign) and len(node.targets) == 1
                 and isinstance(node.targets[0], ast.Name)}
    for name, members in fields.items():
        for member in members.values():
            annotation_names = {node.id for node in ast.walk(member.annotation) if isinstance(node, ast.Name)}
            for child_name in sorted((annotation_names & fields.keys()) - {name}):
                child_fields = fields[child_name]
                shared = sorted(key for key in members.keys() & child_fields.keys()
                                if ast.dump(members[key].annotation) == ast.dump(child_fields[key].annotation))
                if len(shared) >= 2:
                    yield report("OVERLAPPING_RECORDS", f"{name} / {child_name}",
                                 [module.site(records[name]), module.site(records[child_name])],
                                 reference=member.target.id, fields=shared)
        for check in ast.walk(records[name]):
            if (
                not isinstance(check, ast.Compare) or len(check.ops) != 1
                or not isinstance(check.ops[0], ast.NotIn) or not isinstance(check.left, ast.Attribute)
                or not isinstance(check.left.value, ast.Name) or check.left.value.id != "self"
            ):
                continue
            member = members.get(check.left.attr)
            if member is None:
                continue
            allowed = constants.get(leaf(check.comparators[0]), ()) or choices(check.comparators[0])
            if len(allowed) == 1 and literal(member.value) == allowed[0]:
                yield report("SINGLE_VALUE_FIELD", f"{name}.{check.left.attr}",
                             [module.site(member), module.site(check)], value=allowed[0])

    for node in ast.walk(module.tree):
        if isinstance(node, ast.Dict):
            items = [(literal(key), value) for key, value in zip(node.keys, node.values)]
        elif isinstance(node, ast.Call) and (leaf(node.func)[:1].isupper() or leaf(node.func) == "replace"):
            items = [(item.arg, item.value) for item in node.keywords]
        else:
            continue
        repeated = defaultdict(set)
        for key, value in items:
            if isinstance(key, str) and isinstance(value, (ast.Name, ast.Attribute, ast.Call)):
                repeated[(ast.dump(value), ast.unparse(value))].add(key)
        for (_, expression), keys in repeated.items():
            if len(keys) > 1:
                yield report("REPEATED_RECORD_VALUE", ", ".join(sorted(keys)), [module.site(node)],
                             expression=expression)

    for node in ast.walk(module.tree):
        if not isinstance(node, ast.DictComp) or not isinstance(node.key, ast.Attribute):
            continue
        for generator in node.generators:
            if not isinstance(generator.iter, ast.Call) or not isinstance(generator.target, ast.Name):
                continue
            call = generator.iter
            helper = module.imports.get(leaf(call.func), "")
            if helper != "dataclasses.fields" or node.key.attr != "name" or leaf(node.key.value) != generator.target.id:
                continue
            if any(isinstance(item, ast.Call) and leaf(item.func) == "getattr"
                   and len(item.args) >= 2 and ast.dump(item.args[1]) == ast.dump(node.key)
                   for item in ast.walk(node.value)):
                yield report("REFLECTED_RECORD_FIELDS", ast.unparse(call), [module.site(node)])


def local_functions(modules):
    return {
        f"{module.name}.{node.name}": (module, node)
        for module in modules for node in module.tree.body if isinstance(node, FUNCTIONS)
    }


def resolve_symbol(module, name, functions, aliases):
    qualified = f"{module.name}.{name}"
    seen = set()
    while qualified not in functions and qualified in aliases and qualified not in seen:
        seen.add(qualified)
        qualified = aliases[qualified]
    return qualified


def record_return(function):
    returns = [stmt.value for stmt in function.body if isinstance(stmt, ast.Return)]
    if len(returns) == 1 and isinstance(returns[0], ast.Dict):
        return {literal(key): value for key, value in zip(returns[0].keys, returns[0].values)
                if isinstance(literal(key), str)}
    return {}


def projected_keys(module, function, name):
    names = [node for node in ast.walk(function) if isinstance(node, ast.Name) and node.id == name]
    if sum(isinstance(node.ctx, ast.Store) for node in names) != 1:
        return set()
    fields = set()
    for use in (node for node in names if isinstance(node.ctx, ast.Load)):
        parent = module.parents.get(use)
        if not isinstance(parent, ast.Subscript) or parent.value is not use:
            return set()
        key = literal(parent.slice)
        if isinstance(key, str):
            fields.add(key)
            continue
        owner = parent
        while owner in module.parents and not isinstance(owner, (ast.DictComp, ast.stmt)):
            owner = module.parents[owner]
        if not isinstance(owner, ast.DictComp) or not isinstance(parent.slice, ast.Name):
            return set()
        domains = [choices(item.iter) for item in owner.generators if isinstance(item.target, ast.Name)
                   and item.target.id == parent.slice.id]
        if not domains or not domains[0]:
            return set()
        fields.update(domains[0])
    return fields


def guard_pattern(module, node):
    guard = module.ancestor(node, ast.If)
    if guard is None:
        return ""
    # Compare the shapes of the guards and retain constants and attribute names.
    return re.sub(r"Name\(id='[^']+', ctx=Load\(\)\)", "Name()", ast.dump(guard.test))


def function_findings(modules):
    functions = local_functions(modules)
    aliases = {f"{module.name}.{name}": reference for module in modules
               for name, reference in module.imports.items()}
    iterative = {name for name, (_, function) in functions.items()
                 if len(function.body) >= 3
                 and any(isinstance(node, ITERATION) for node in ast.walk(function))}
    returns = {name: record_return(function) for name, (_, function) in functions.items()}
    repeats = defaultdict(list)
    bodies = defaultdict(list)
    diagnostics = defaultdict(dict)
    actions = []
    for module in modules:
        for function in (node for node in ast.walk(module.tree) if isinstance(node, FUNCTIONS)):
            if function.name.startswith("__") and function.name.endswith("__"):
                continue
            body = function.body[1:] if ast.get_docstring(function, clean=False) else function.body
            nodes = [node for statement in body for node in ast.walk(statement)]
            if any(isinstance(node, BRANCHES) for node in nodes):
                bodies[tuple(ast.dump(stmt) for stmt in body)].append(module.site(function, function=function.name))
            calls = {re.sub(r"_?(?:async|sync)$", "", leaf(node.func), flags=re.I)
                     for node in nodes if isinstance(node, ast.Call)}
            action_names = {name for name in calls if name.lstrip("_").count("_") >= 1}
            if len(action_names) >= 4:
                actions.append((module.site(function, function=function.name), action_names))
            for node in nodes:
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    resolved = resolve_symbol(module, node.func.id, functions, aliases)
                    if resolved in iterative and (node.args or node.keywords):
                        signature = (resolved, tuple(ast.dump(arg) for arg in node.args),
                                     tuple((kw.arg, ast.dump(kw.value)) for kw in node.keywords))
                        location = module.site(node, call=ast.unparse(node), caller=function.name)
                        repeats[signature].append((location, module.ancestor(node, ITERATION) is not None))
                if isinstance(node, ast.Call):
                    callee = leaf(node.func)
                    if module.ancestor(node, ast.Raise) or callee.lower().endswith(("error", "finding", "diagnostic")):
                        values = [literal(arg) for arg in node.args[:2]]
                        values.extend(literal(kw.value) for kw in node.keywords if kw.arg in {"code", "rule_id"})
                        guard = guard_pattern(module, node)
                        for value in values:
                            if guard and isinstance(value, str) and DIAGNOSTIC.fullmatch(value):
                                diagnostics[value, guard][module.path, node.lineno] = module.site(node, caller=function.name)
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    call = node.value
                    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                        continue
                    resolved = resolve_symbol(module, call.func.id, functions, aliases)
                    exported = returns.get(resolved, {})
                    if len(exported) < 3:
                        continue
                    selected = projected_keys(module, function, node.targets[0].id)
                    omitted = exported.keys() - selected
                    if not selected or not selected < exported.keys() or len(omitted) < 2:
                        continue
                    if not any(isinstance(child, ITERATION) for key in omitted for child in ast.walk(exported[key])):
                        continue
                    owner, callee = functions[resolved]
                    yield report("PARTIAL_RESULT_PROJECTION", resolved,
                                 [owner.site(callee), module.site(node, caller=function.name)],
                                 selected=sorted(selected), unused_on_this_path=sorted(omitted))
    for locations in bodies.values():
        if multi_file(locations):
            yield report("REPEATED_BRANCHING_BODY", ", ".join(sorted({site["function"] for site in locations})), locations)
    for (resolved, _, _), candidates in repeats.items():
        locations = list({(site["path"], site["line"]): site for site, _ in candidates}.values())
        if multi_file(locations) and any(in_loop for _, in_loop in candidates):
            yield report("REPEATED_TRANSFORM_CALL", resolved, locations)
    for (code, _), candidates in diagnostics.items():
        locations = candidates.values()
        if multi_file(locations):
            yield report("REPEATED_DIAGNOSTIC", code, locations)
    counts = Counter(action for _, names in actions for action in names)
    for index, (first, first_names) in enumerate(actions):
        for second, other_names in actions[index + 1:]:
            if first["path"] == second["path"]:
                continue
            shared = {name for name in first_names & other_names if counts[name] <= 8}
            if len(shared) >= 4 and 2 * len(shared) >= min(len(first_names), len(other_names)):
                yield report("SIMILAR_ORCHESTRATION", f'{first["function"]} / {second["function"]}',
                             [first, second], actions=sorted(shared))


def summarize(modules, schemas):
    findings = sorted(
        [*choice_findings(modules, schemas), *(item for module in modules for item in data_findings(module)),
         *function_findings(modules)],
        key=lambda item: (item["code"], item["locations"][0]["path"], item["locations"][0]["line"], item["subject"]),
    )
    return {"python_modules": len(modules), "schemas": len(schemas),
               "counts": dict(Counter(item["code"] for item in findings)), "findings": findings}
