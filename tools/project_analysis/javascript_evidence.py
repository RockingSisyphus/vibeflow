"""Structural evidence from JavaScript and TypeScript syntax trees."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import re


FUNCTION_NODES = {
    "function_declaration", "generator_function_declaration", "function_expression",
    "generator_function", "arrow_function", "method_definition",
}
DIALECTS = {
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
}


def parsers():
    available, missing = {}, {}
    try:
        from tree_sitter import Language, Parser
    except ImportError as error:
        return available, dict.fromkeys(set(DIALECTS.values()), str(error))
    try:
        import tree_sitter_javascript

        available["javascript"] = Parser(Language(tree_sitter_javascript.language()))
    except (ImportError, TypeError, ValueError) as error:
        missing["javascript"] = str(error)
    try:
        import tree_sitter_typescript

        available["typescript"] = Parser(Language(tree_sitter_typescript.language_typescript()))
        available["tsx"] = Parser(Language(tree_sitter_typescript.language_tsx()))
    except (ImportError, TypeError, ValueError) as error:
        for dialect in {"typescript", "tsx"} - available.keys():
            missing[dialect] = str(error)
    return available, missing


def code(node):
    return " ".join(node.text.decode("utf-8").split()) if node is not None else ""


def line(node):
    return node.start_point.row + 1


def field(node, name):
    return node.child_by_field_name(name)


def walk(node, *, nested=False):
    stack = [node]
    while stack:
        child = stack.pop()
        yield child
        if nested or child.type not in FUNCTION_NODES:
            stack.extend(reversed(child.named_children))


def tail(node):
    if node is None:
        return ""
    if node.type in {"identifier", "property_identifier", "private_property_identifier", "this"}:
        return code(node)
    if node.type == "member_expression":
        return code(field(node, "property"))
    return ""


def string(node):
    if node is None or node.type != "string":
        return ""
    return node.text.decode("utf-8")[1:-1]


def conditions(node, scope):
    result = []
    while (parent := node.parent) is not None and parent != scope:
        if parent.type == "if_statement":
            if node == field(parent, "consequence"):
                result.append("if " + code(field(parent, "condition")))
            elif node == field(parent, "alternative"):
                result.append("else of " + code(field(parent, "condition")))
        elif parent.type in {"catch_clause", "finally_clause"}:
            result.append(f"{parent.type} at {line(parent)}")
        elif parent.type in {"for_statement", "for_in_statement", "while_statement"}:
            result.append(f"{parent.type} at {line(parent)}")
        node = parent
    return list(reversed(result))


def normalized(name):
    words = re.split(r"_|(?<=[a-z0-9])(?=[A-Z])", name)
    return "_".join(lower for word in words if (lower := word.lower()) not in {"async", "sync"})


def call_key(node):
    called = field(node, "function") if node.type == "call_expression" else field(node, "constructor")
    args = field(node, "arguments")
    labels = tuple(value for arg in args.named_children[:2] if (value := string(arg))) if args else ()
    return normalized(tail(called)), labels


@dataclass
class Scope:
    file: str
    name: str
    node: object
    body: object

    def site(self, node):
        return {"file": self.file, "line": line(node), "function": self.name,
                "expression": code(node), "conditions": conditions(node, self.node)}

    def effects(self, node):
        for part in walk(node):
            if part.type in {"call_expression", "new_expression"}:
                yield self.site(part) | {"kind": "call"}
            elif part.type in {"throw_statement", "return_statement", "await_expression",
                              "assignment_expression", "augmented_assignment_expression"}:
                yield self.site(part) | {"kind": part.type}


def scopes(root, path):
    yield Scope(path, "<module>", root, root)
    stack = [(root, ())]
    while stack:
        node, parents = stack.pop()
        if node.type in FUNCTION_NODES:
            name = field(node, "name")
            if name is None and node.parent.type in {"variable_declarator", "pair"}:
                name = field(node.parent, "name") or field(node.parent, "key")
            name = code(name) if name is not None else f"<anonymous@{line(node)}>"
            parents = (*parents, name)
            if body := field(node, "body"):
                yield Scope(path, ".".join(parents), node, body)
        stack.extend((child, parents) for child in reversed(node.named_children))


def option_read(node):
    if node is not None and node.type in {"member_expression", "subscript_expression"}:
        return code(field(node, "property")) or string(field(node, "index"))
    if node is not None and node.type == "binary_expression" and code(field(node, "operator")) in {"||", "??"}:
        return option_read(field(node, "left"))
    return ""


def comparisons(scope, nodes):
    bindings = defaultdict(list)
    for node in nodes:
        if node.type == "variable_declarator":
            bindings[tail(field(node, "name"))].append((node.start_byte, option_read(field(node, "value"))))
        elif node.type in {"assignment_expression", "augmented_assignment_expression"}:
            bindings[tail(field(node, "left"))].append((node.start_byte, ""))
        if node.type != "binary_expression" or code(field(node, "operator")) not in {"==", "===", "!=", "!=="}:
            continue
        left, right = field(node, "left"), field(node, "right")
        if string(left):
            left, right = right, left
        value = string(right)
        name = option_read(left)
        origin = bindings.get(tail(left), [])
        if not name and len(origin) == 1:
            name = origin[0][1]
        if not name or not value:
            continue
        guard = node
        while guard.parent is not None and guard.parent != scope.node:
            parent = guard.parent
            if parent.type == "if_statement" and guard == field(parent, "condition"):
                yield name, value, node, field(parent, "consequence")
                break
            if parent.type not in {"parenthesized_expression", "binary_expression", "unary_expression"}:
                break
            guard = parent


def reachable(start, edges, depth, other_handlers):
    distance = dict.fromkeys(start, 0)
    queue = deque(start)
    while queue:
        key = queue.popleft()
        if distance[key] >= depth:
            continue
        for target in edges[key] - distance.keys() - other_handlers:
            distance[target] = distance[key] + 1
            queue.append(target)
    return set(distance)


def dispatch_groups(scopes, selections, depth):
    local = {scope.name: scope for scope in scopes if "." not in scope.name and not scope.name.startswith("<")}
    edges = defaultdict(set)
    for name, scope in local.items():
        for node in walk(scope.body):
            if node.type == "call_expression":
                called = field(node, "function")
                if called.type == "identifier" and code(called) in local:
                    edges[name].add(code(called))
    grouped = defaultdict(list)
    for scope, option, value, condition, body in selections:
        direct = sorted({code(called) for node in walk(body) if node.type == "call_expression"
                         and (called := field(node, "function")).type == "identifier" and code(called) in local})
        if direct:
            grouped[scope.name, option].append((value, scope.site(condition), direct))
    for (_, option), branches in grouped.items():
        handlers = set().union(*(direct for _, _, direct in branches))
        branches = [
            (value, site, direct, reachable(direct, edges, depth, handlers - set(direct)))
            for value, site, direct in branches
        ]
        distinct = {tuple(direct): helpers for _, _, direct, helpers in branches}
        if len(distinct) < 2:
            continue
        common = set.intersection(*distinct.values())
        if sum(len(helpers - common) > 1 for helpers in distinct.values()) < 2:
            continue
        yield {
            "file": scopes[0].file, "selector": option, "shared_helpers": sorted(common),
            "branches": [
                {"value": value, "condition": site, "calls": direct,
                 "calls_other_handlers": sorted(set().union(*(edges[name] for name in helpers)) & (handlers - set(direct))),
                 "local_helpers": [{"name": name, "line": line(local[name].node)} for name in sorted(helpers - common)]}
                for value, site, direct, helpers in branches
            ],
            "module_entrypoints": [site for site in scopes[0].effects(scopes[0].body)
                                   if site["kind"] == "call" and site["conditions"]],
        }


def handlers(scope, nodes):
    return [{"line": line(node), "function": scope.name, "kind": node.type,
             "effects": list(scope.effects(field(node, "body")))}
            for node in nodes if node.type in {"catch_clause", "finally_clause"}]


def variant_groups(variants, nested_scopes):
    for name, group in sorted(variants.items()):
        for offset, (first, left, left_keys) in enumerate(group):
            for second, right, right_keys in group[offset + 1:]:
                if first.name == second.name:
                    continue
                shared = left_keys & right_keys
                if len(shared) < 2:
                    continue
                yield {"family": name, "shared_calls": sorted(shared), "variants": [
                    {"file": scope.file, "line": line(scope.node), "function": scope.name,
                     "effects": list(scope.effects(scope.body)),
                     "handlers": handlers(scope, nodes),
                     "nested_handlers": nested_scopes.get((scope.file, scope.name), [])}
                    for scope, nodes in ((first, left), (second, right))
                ]}


def scan(root, paths, depth):
    available, missing = parsers()
    errors, dispatch = [], []
    counts, variants, policies, nested_scopes = defaultdict(int), defaultdict(list), defaultdict(list), defaultdict(list)
    for path in paths:
        dialect = DIALECTS[path.suffix]
        parser = available.get(dialect)
        if parser is None:
            continue
        name = path.relative_to(root).as_posix()
        try:
            tree = parser.parse(path.read_text(encoding="utf-8").encode("utf-8"))
        except (UnicodeError, OSError) as error:
            errors.append({"file": name, "error": str(error)})
            continue
        counts[dialect] += 1
        if tree.root_node.has_error:
            errors.append({"file": name, "error": "syntax tree contains errors",
                           "lines": sorted({line(node) for node in walk(tree.root_node, nested=True)
                                            if node.is_error or node.has_error and not node.named_children})})
            continue
        units = list(scopes(tree.root_node, name))
        selections = []
        for scope in units:
            nodes = list(walk(scope.body))
            if "." in scope.name:
                owner = scope.name.rpartition(".")[0]
                nested_scopes[scope.file, owner].extend(handlers(scope, nodes))
            for option, value, condition, body in comparisons(scope, nodes):
                selections.append((scope, option, value, condition, body))
                policies[option, value].append(scope.site(condition) | {"effects": list(scope.effects(body))})
            short = scope.name.rsplit(".", 1)[-1]
            key = normalized(short)
            if key and not short.startswith("<"):
                calls = {call_key(node) for node in nodes if node.type in {"call_expression", "new_expression"}}
                variants[key].append((scope, nodes, {call for call in calls if call[0]}))
        dispatch.extend(dispatch_groups(units, selections, depth))
    return {"files": dict(counts), "missing_parsers": dict(sorted(missing.items())), "parse_errors": errors,
            "dispatch_groups": dispatch, "related_variants": list(variant_groups(variants, nested_scopes))}, policies
