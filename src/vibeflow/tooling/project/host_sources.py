"""Prepare workspace-local call and coverage facts without importing host code."""
import json
from collections import defaultdict
from os.path import relpath
from pathlib import Path

from vibeflow.targets.shared.quality_support import SourceQualityFacts
from .inventory import UNSCANNED_DIRECTORIES, directory_entries

SUFFIXES = {"python": {".py"}, "javascript": {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts"}}
EXCLUDED = UNSCANNED_DIRECTORIES | {"build", "dist", "generated", "__generated__", "vendor", "tests", "test", "coverage"}


def _name(path, base):
    return Path(relpath(path, base)).as_posix()


def _inventory(inventory):
    for row in inventory.entries["project"]:
        yield inventory.workspace.root / row["path"], row
    for root in inventory.workspace.roots:
        for row in inventory.entries["roots"].get(root.id, ()):
            yield root.path / row["path"], row


def _excluded(path, excluded, base):
    if path.is_symlink():
        return "symlink"
    if any(path.is_relative_to(base) for base in excluded):
        return "configured"
    if path.name.endswith((".d.ts", ".d.mts", ".d.cts", ".generated.py")):
        return "generated"
    parts = Path(relpath(path, base)).parts
    return next((part for part in reversed(parts) if part in EXCLUDED), "")


def _selection(workspace, inventory, resources, packages, products):
    config = workspace.workflow_hosts
    excluded = tuple((workspace.root / item).resolve() for item in config.get("exclude", ()))
    owned, support = defaultdict(set), defaultdict(set)
    for row in resources:
        owner = row["kind"] + ":" + row["id"]
        owned[Path(row["path"])].add(owner)
        for value in row.get("implementation_paths", ()):
            support[Path(value)].add(owner)
    for package in packages:
        owner = "plugin:" + package["id"]
        owned[Path(package["source"])].add(owner)
        for source in package["source_paths"]:
            support[Path(source)].add(owner)
    selected, coverage, issues = {}, {}, []
    artifacts = set(products) | {(workspace.root / item["path"]).resolve() for item in config.get("artifacts", ())}
    extensions = set.union(*SUFFIXES.values())

    def record(path, row):
        if path in coverage:
            return
        if row["kind"] == "directory":
            if not row["traversed"] and path.name in UNSCANNED_DIRECTORIES:
                coverage[path] = {"role": "excluded", "reason": path.name}
        elif path.suffix in extensions:
            reason = _excluded(path, excluded, workspace.root)
            if path in owned:
                coverage[path] = {"role": "registered", "owners": sorted(owned[path])}
            elif path in support:
                coverage[path] = {"role": "support", "owners": sorted(support[path])}
            elif path in artifacts or any(parent in artifacts for parent in path.parents):
                coverage[path] = {"role": "excluded", "reason": "artifact"}
            elif reason:
                coverage[path] = {"role": "excluded", "reason": reason}
            else:
                coverage[path] = {"role": "untracked"}

    for path, row in _inventory(inventory):
        record(path, row)
    for source in config.get("sources", ()):
        root = workspace.root_by_id(source["root"])
        base = workspace.root / source["path"]
        if not base.exists() or base.is_symlink():
            issues.append({"path": source["path"], "message": "Host source is missing or a symlink"})
            continue
        base = base.resolve()
        if base.is_file():
            record(base, {"kind":"file"})
        elif not base.is_relative_to(workspace.root):
            for row in directory_entries(base):
                record(base / row["path"], row)
        matched = False
        for path, row in coverage.items():
            if not path.is_relative_to(base) or path.suffix not in SUFFIXES[root.project_target]:
                continue
            if row["role"] == "untracked":
                selected[path] = root.id
                row.update(role="host", root=root.id)
            matched |= row["role"] == "host" and row["root"] == root.id
        if not matched:
            issues.append({"path": source["path"], "message": "No eligible host sources for this root and Target"})
    return selected, coverage, issues


def _products(workspace, inventory):
    """An AOT output can be identified without parsing its generated implementation."""
    products = {}
    for path, row in _inventory(inventory):
        if path.name != "vibeflow-build.json" or path.is_symlink() or row["kind"] != "file":
            continue
        try:
            launch_file = path.with_name("workflow-launches.json")
            if launch_file.is_symlink() or not launch_file.is_file():
                continue
            manifest = json.loads(path.read_text(encoding="utf-8"))
            launches = json.loads(launch_file.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or not isinstance(launches, dict):
                continue
            if not str(manifest.get("format", "")).startswith("vibeflow.aot-build.") or not isinstance(launches.get("workflow"), dict):
                continue
            if not all(isinstance(launches["workflow"].get(field), str) for field in ("root","path")):
                continue
            entry = manifest.get("entry")
            if isinstance(entry, str) and Path(entry).name == entry:
                products[path.parent / entry] = launches["workflow"]
                products[path.parent] = launches["workflow"]
        except (ValueError, OSError):
            continue
    for item in workspace.workflow_hosts.get("artifacts", ()):
        products[(workspace.root / item["path"]).resolve()] = item["workflow"]
    return products


def _resolve(path, module, imports, known, base):
    if not module:
        return path
    if path.suffix == ".py":
        dots = len(module) - len(module.lstrip("."))
        folder = path.parent
        for _ in range(max(0, dots - 1)):
            folder = folder.parent
        stem = module.lstrip(".").replace(".", "/")
        for directory in (folder,) if dots else (folder, base):
            for candidate in (directory / (stem + ".py"), directory / stem / "__init__.py", directory / stem):
                if candidate in known:
                    return candidate
        return None
    if module in imports and Path(imports[module]) in known:
        return Path(imports[module])
    if not module.startswith("."):
        return None
    file = (path.parent / module).resolve()
    return next((value for value in (file, *(file.with_suffix(suffix) for suffix in sorted(SUFFIXES["javascript"])))
                 if value in known), None)


def _links(workspace, records, products):
    base = workspace.root
    known = records.keys() | products.keys()
    redirects = {}
    for path, item in records.items():
        for alias in item["redirects"]:
            target = _resolve(path, alias["module"], item["imports"], known, base)
            if target:
                redirects[path, alias["name"]] = (target, alias["exported"])
    for path, item in records.items():
        for site in item["sites"]:
            chain = site["chain"]
            name = chain[0] if len(chain) == 1 else ""
            target = _resolve(path, site.get("module"), item["imports"], known, base)
            seen = set()
            while (target, name) in redirects and (target, name) not in seen:
                seen.add((target, name))
                target, name = redirects[target, name]
            if site.get("argument") and path.suffix == ".py":
                argument = Path(site["argument"])
                target = next((p for p in ((base / argument).resolve(), (path.parent / argument).resolve())
                               if p in products), target)
            callbacks = []
            for callback in site.get("callbacks", ()):
                origin = _resolve(path, callback.get("module"), item["imports"], known, base)
                if origin:
                    callbacks.append({**callback, "path": _name(origin, base)})
            yield {**site, "path": _name(path, base), "resolved_path": _name(target, base) if target else "",
                   "resolved_symbol": name, "artifact": products.get(target), "callbacks": callbacks}


def project_source_facts(preparation, inventory, resources, packages):
    from vibeflow.tooling.application.project_targets import preparation_adapter
    workspace = preparation.workspace
    result = {"workflow_hosts": workspace.workflow_hosts, "host_analysis_complete": False}
    if not preparation.usage_complete:
        return result
    products = _products(workspace, inventory) if workspace.workflow_hosts.get("sources") else {}
    selected, coverage, issues = _selection(workspace, inventory, resources, packages, products)
    records, metrics, problems = {}, [], []
    for root in workspace.roots:
        files = sorted(path for path, owner in selected.items() if owner == root.id)
        if not files:
            continue
        adapter = preparation_adapter(root.project_target)
        cache = preparation.source_cache.syntax_caches.setdefault(root.project_target, {})
        rows, files_info, errors = adapter.host_sources(workspace, root, files,
            node_command=preparation.node_command, syntax_cache=cache)
        records.update(rows)
        metrics.extend(files_info)
        problems.extend(errors)
    for file in metrics:
        coverage[(workspace.root / file.path).resolve()]["lines"] = file.lines
    for problem in problems:
        issues.append({"path":problem.source_location["path"], "message":problem.message})
    result.update(call_sites=tuple(_links(workspace, records, products)),
        source_coverage=tuple({"path":_name(path, workspace.root), **row} for path,row in sorted(coverage.items())),
        host_quality=SourceQualityFacts(str(workspace.root), tuple(metrics), tuple(problems)),
        host_analysis_complete=inventory.complete and not issues, host_issues=tuple(issues))
    return result
