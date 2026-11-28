"""Parse Python source once and resolve explicitly visible local calls."""

from __future__ import annotations

import ast
from collections import defaultdict
import importlib.util
import os
from pathlib import Path
import subprocess


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.ClassDef, ast.Lambda)
IGNORED_DIRECTORIES = {"__pycache__", "node_modules"}


def in_scope(node):
    yield node
    if not isinstance(node, SCOPES):
        for child in ast.iter_child_nodes(node):
            yield from in_scope(child)


def name_of(expr):
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        prefix = name_of(expr.value)
        return f"{prefix}.{expr.attr}" if prefix else ""
    return ""


def string_key(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def unpack(target, value):
    if isinstance(target, (ast.Tuple, ast.List)):
        matching = isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts)
        for index, item in enumerate(target.elts):
            yield from unpack(item, value.elts[index] if matching else value)
    elif not isinstance(target, ast.Starred):
        yield target, value


def assigned(node):
    if isinstance(node, ast.Assign):
        for target in node.targets:
            yield from unpack(target, node.value)
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
        yield from unpack(node.target, node.value)


def brief(node):
    return ast.unparse(node).replace("\n", " ")


def imports_in(nodes, package):
    found = {}
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            namespace = node.module or ""
            if node.level:
                try:
                    namespace = importlib.util.resolve_name("." * node.level + namespace, package)
                except ImportError:
                    continue
            for alias in node.names:
                found[alias.asname or alias.name] = f"{namespace}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                found[alias.asname or root] = alias.name if alias.asname else root
    return found


class Module:
    def __init__(self, root, path, parts):
        self.path = path.relative_to(root).as_posix()
        self.name = ".".join(parts)
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=self.path)
        self.parents = {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}
        self.package = self.name if path.name == "__init__.py" else self.name.rpartition(".")[0]
        self.imports = imports_in(in_scope(self.tree), self.package)
        self.globals = defaultdict(list)
        for node in self.tree.body:
            for target, value in assigned(node):
                if isinstance(target, ast.Name):
                    self.globals[target.id].append((node, value))


class Function:
    def __init__(self, module, node, name):
        self.module = module
        self.node = node
        self.name = name
        self.nodes = [node for stmt in node.body for node in in_scope(stmt)]
        self.returns = [node for node in self.nodes if isinstance(node, ast.Return) and node.value is not None]
        self.calls = [node for node in self.nodes if isinstance(node, ast.Call)]
        self.imports = imports_in(self.nodes, module.package)
        self.locals = defaultdict(list)
        for node in self.nodes:
            for target, value in assigned(node):
                if isinstance(target, ast.Name):
                    self.locals[target.id].append((node, value))

    def locus(self, node, form, expr):
        return {"file": self.module.path, "function": self.name, "line": node.lineno,
                "form": form, "expression": brief(expr), "conditions": self.conditions(node)}

    def conditions(self, node):
        conditions = []
        while (parent := self.module.parents.get(node)) is not None and parent is not self.node:
            if isinstance(parent, (ast.If, ast.IfExp)) and node is not parent.test:
                branch = "if" if node is parent.body or isinstance(parent.body, list) and node in parent.body else "else of"
                conditions.append(f"{branch} {brief(parent.test)}")
            if isinstance(parent, (ast.For, ast.AsyncFor)):
                conditions.append(f"for {brief(parent.target)} in {brief(parent.iter)}")
            if isinstance(parent, ast.ExceptHandler):
                conditions.append(f"except {brief(parent.type) if parent.type else '*'}")
            if isinstance(parent, (ast.Try, ast.TryStar)) and node in parent.finalbody:
                conditions.append("finally")
            node = parent
        return list(reversed(conditions))


def collect_definitions(module, body, container, classes):
    for stmt in body:
        if isinstance(stmt, (*FUNCTIONS, ast.ClassDef)):
            name = f"{container}.{stmt.name}" if container else stmt.name
            if isinstance(stmt, FUNCTIONS):
                yield Function(module, stmt, name)
            else:
                classes.add(f"{module.name}.{name}".strip("."))
            yield from collect_definitions(module, stmt.body, name, classes)
        elif not isinstance(stmt, ast.Lambda):
            yield from collect_definitions(module, ast.iter_child_nodes(stmt), container, classes)


def source_files(root, suffixes):
    if (root / ".git").exists():
        try:
            listing = subprocess.run(
                ("git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"),
                cwd=root, capture_output=True, check=True,
            ).stdout
        except FileNotFoundError:
            pass
        else:
            for name in sorted(set(listing.split(b"\0")) - {b""}):
                relative = Path(os.fsdecode(name))
                path = root / relative
                if relative.suffix not in suffixes or any(
                    part.startswith(".") or part in IGNORED_DIRECTORIES for part in relative.parts
                ):
                    continue
                if path.is_file() and not path.is_symlink() and not any(
                    (root / parent).is_symlink() for parent in relative.parents
                ):
                    yield path
            return
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = sorted(part for part in subdirectories
                                    if not part.startswith(".") and part not in IGNORED_DIRECTORIES)
        for name in sorted(filenames):
            path = Path(directory, name)
            if not name.startswith(".") and path.suffix in suffixes and not path.is_symlink() and path.is_file():
                yield path


class PythonSources:
    def __init__(self, root):
        self.modules = {}
        self.functions = {}
        self.classes = set()
        self.errors = []
        self._calls = {}
        self._names = {}
        package = (root.name,) if (root / "__init__.py").is_file() else ()
        for path in source_files(root, {".py"}):
            relative = path.relative_to(root).with_suffix("")
            parts = relative.parts[:-1] if path.name == "__init__.py" else relative.parts
            try:
                module = Module(root, path, (*package, *parts))
            except (OSError, UnicodeError, SyntaxError) as error:
                self.errors.append({"file": path.relative_to(root).as_posix(), "error": str(error)})
                continue
            self.modules[module.name] = module
            for function in collect_definitions(module, module.tree.body, "", self.classes):
                key = f"{module.name}.{function.name}".strip(".")
                self.functions[key] = function

    def exported(self, name):
        visited = set()
        while name not in visited:
            if name in self.functions or name in self.classes:
                return name
            visited.add(name)
            parts = name.split(".")
            for length in range(len(parts) - 1, -1, -1):
                module = self.modules.get(".".join(parts[:length]))
                if module and (alias := module.imports.get(parts[length])):
                    name = ".".join((alias, *parts[length + 1:]))
                    break
            else:
                return None
        return None

    def qualified(self, function, name):
        key = function, name
        if key not in self._names:
            self._names[key] = self._qualify(function, name)
        return self._names[key]

    def _qualify(self, function, name):
        if not name:
            return None
        root, separator, suffix = name.partition(".")
        prefix = f"{function.module.name}.{function.name}".strip(".")
        while prefix and prefix != function.module.name:
            if target := self.exported(f"{prefix}.{name}"):
                return target
            local = self.functions.get(prefix)
            if local and (alias := local.imports.get(root)):
                return self.exported(alias + separator + suffix)
            prefix = prefix.rpartition(".")[0]
        if alias := function.module.imports.get(root):
            return self.exported(alias + separator + suffix)
        return self.exported(f"{function.module.name}.{name}".strip(".")) or self.exported(name)

    def resolve(self, function, call):
        key = function, call
        if key not in self._calls:
            self._calls[key] = self._resolve(function, call)
        return self._calls[key]

    def _resolve(self, function, call):
        expr = call.func
        if name := self.qualified(function, name_of(expr)):
            if target := self.functions.get(name):
                return target
        if not isinstance(expr, ast.Attribute):
            return None
        receiver = expr.value
        owner = f"{function.module.name}.{function.name}".strip(".")
        if isinstance(receiver, ast.Name) and receiver.id in {"self", "cls"}:
            while owner and owner not in self.classes:
                owner = owner.rpartition(".")[0]
            return self.functions.get(f"{owner}.{expr.attr}")
        if isinstance(receiver, ast.Name):
            definitions = [value for site, value in function.locals.get(receiver.id, ()) if site.lineno < call.lineno]
            receiver = definitions[-1] if len(definitions) == 1 else receiver
        if isinstance(receiver, ast.Call):
            constructor = self.qualified(function, name_of(receiver.func))
            if constructor in self.classes:
                return self.functions.get(f"{constructor}.{expr.attr}")
        return None
