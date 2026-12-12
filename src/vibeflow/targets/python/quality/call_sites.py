"""Lexical call facts over already parsed Python snapshots. No imports or execution."""
import ast


def _value(node, names):
    if isinstance(node, ast.Name):
        return names.get(node.id, {"chain": (node.id,)})
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        key = node.attr if isinstance(node, ast.Attribute) else _string(node.slice)
        base = _value(node.value, names)
        if key and base:
            if "fields" in base:
                return base["fields"].get(key)
            if "chain" in base:
                return {**base, "chain": (*base["chain"], key)}
    if isinstance(node, ast.Dict) and all(_string(key) for key in node.keys):
        return {"fields": {_string(key): _value(value, names) for key, value in zip(node.keys, node.values)}}
    if isinstance(node, ast.Call):
        factory = _value(node.func, names)
        if factory and factory.get("module"):
            first = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "path"), None)
            argument = (_value(first, names) or {}).get("literal")
            if factory["module"] == "pathlib" and factory["chain"] == ("Path",) and len(node.args) == 1 and argument:
                return {"literal": argument}
            return {**factory, "chain": (*factory["chain"], "()"), "argument": argument}
    if _string(node):
        return {"literal": _string(node)}
    return None


def _string(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


class _Calls(ast.NodeVisitor):
    def __init__(self, path, entry):
        self.path, self.entry = path, entry
        self.names, self.sites, self.redirects = {}, [], []
        self.forwarded = set()
        self.class_name = ""
        self.caller, self.statements, self.implementation = "<module>", 0, False

    def visit_ClassDef(self, node):
        child = _Calls(self.path, self.entry)
        child.names = self.names.copy()
        child.caller = node.name
        child.class_name = node.name
        for statement in node.body:
            child.visit(statement)
        self.sites.extend(child.sites)

    def visit_FunctionDef(self, node):
        child = _Calls(self.path, self.entry)
        child.caller = f"{self.class_name}.{node.name}" if self.class_name else node.name
        child.statements = len(node.body)
        child.implementation = self.entry == (self.path, node.lineno)
        child.names = self.names.copy()
        parameters = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        for arg in parameters:
            child.names[arg.arg] = None
        if child.implementation:
            for arg, role in zip(parameters[1:], ("inputs", "params", "context")):
                child.names[arg.arg] = {"chain": ("$" + role,)}
        returned = [part.value for part in node.body if isinstance(part, ast.Return)]
        for result in returned:
            for value in (result.values if isinstance(result, ast.Dict) else (result,)):
                if isinstance(value, ast.Name):
                    value = next((s.value for s in node.body if isinstance(s, ast.Assign)
                                  and any(isinstance(t, ast.Name) and t.id == value.id for t in s.targets)), None)
                child.forwarded.add(value.value if isinstance(value, ast.Await) else value)
        for statement in node.body:
            child.visit(statement)
        self.sites.extend(child.sites)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        # Lambdas introduce a distinct parameter scope.
        child = _Calls(self.path, self.entry)
        child.caller = self.caller
        child.names = {**self.names, **{arg.arg: None for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}}
        child.visit(node.body)
        self.sites.extend(child.sites)

    def visit_ImportFrom(self, node):
        module = "." * node.level + (node.module or "")
        for item in node.names:
            name = item.asname or item.name
            self.names[name] = {"module": module, "chain": (item.name,)}
            if self.caller == "<module>":
                self.redirects.append({"module": module, "name": name, "exported": item.name})

    def visit_Import(self, node):
        for item in node.names:
            name = item.asname or item.name.split(".")[0]
            self.names[name] = {"module": item.name if item.asname else name, "chain": ()}

    def visit_Assign(self, node):
        self.visit(node.value)
        value = _value(node.value, self.names)
        for target in getattr(node, "targets", ()) or (node.target,):
            if isinstance(target, ast.Name):
                self.names[target.id] = value

    def visit_AnnAssign(self, node):
        if node.value:
            self.visit_Assign(node)

    def visit_Call(self, node):
        value = _value(node.func, self.names) or {}
        chain = value.get("chain", ())
        role = chain[0][1:] if chain and chain[0].startswith("$") else ""
        keyword = {kw.arg: _value(kw.value, self.names) for kw in node.keywords}
        request = (_value(node.args[0], self.names) or {}).get("fields", {}) if node.args else keyword
        reference = request.get("workflow") or {}
        workflow = reference.get("fields", {})
        target = {k: v["literal"] for k, v in workflow.items() if v and "literal" in v and k in ("root", "path", "entry")}
        launch = (request.get("launch") or {}).get("fields", {})
        entry = (keyword.get("entry") or {}).get("literal")
        callbacks = []
        for key, field in request.items():
            if not key or not field:
                continue
            values = ((key + "." + k, v) for k, v in field["fields"].items()) if "fields" in field else ((key, field),)
            callbacks.extend({"key": name, "symbol": ref["chain"][0], "module": ref.get("module")}
                             for name, ref in values if ref and len(ref.get("chain", ())) == 1)
        self.sites.append({"path": self.path, "line": node.lineno, "column": node.col_offset + 1,
            "caller": self.caller, "implementation": self.implementation, "statements": self.statements,
            "forwarded": node in self.forwarded, "origin": role or ("import" if value.get("module") else "local"),
            "chain": chain[1:] if role else chain, "module": value.get("module"), "argument": value.get("argument"),
            "workflow_fields": tuple(workflow) if "fields" in reference else None,
            "target": target, "launch": (launch.get("kind") or {}).get("literal"), "entry": entry,
            "dynamic_entry": ("entry" in keyword and not entry) or None in keyword, "callbacks": callbacks})
        self.generic_visit(node)


def source_calls(path, tree, entry=None):
    visitor = _Calls(path, entry)
    if tree is not None:
        visitor.visit(tree)
    return {"sites": tuple(visitor.sites), "redirects": tuple(visitor.redirects)}


def resource_calls(sources, node=None):
    entry = None
    if node:
        symbol = sources.symbol(node.path, node.symbol)
        method = sources.class_members(symbol).get("run_pure") if symbol else None
        if method:
            entry = (method.path, method._node.lineno)
    return tuple(site for file in sources.files for site in source_calls(file.path, file._tree, entry)["sites"])
