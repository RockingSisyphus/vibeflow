"""Portable workspace declarations for host sources, products and external triggers."""
from posixpath import normpath
from collections.abc import Mapping

from vibeflow.core.rules.models import readonly
from vibeflow.core.workflows.references import workflow_reference
from .architecture_types import WorkspaceConfigError


def _relative(value):
    if not isinstance(value, str) or not value.strip() or "\\" in value or ":" in value or value.startswith("/"):
        raise ValueError("expected a workspace-relative path")
    return normpath(value)


def _target(row):
    target = workflow_reference(row["workflow"])
    if not target["root"]:
        raise ValueError("workflow.root must name a root")
    return target


def _rows(data, name, fields, optional=()):
    rows = data.get(name, [])
    if not isinstance(rows, list):
        raise ValueError(f"{name} must be an array")
    for row in rows:
        if not isinstance(row, Mapping) or not set(fields) <= row.keys() <= set(fields) | set(optional):
            raise ValueError(f"{name} expects {', '.join(fields)}")
        yield row


def _text(row, field):
    if not isinstance(row[field], str) or not row[field].strip():
        raise ValueError(f"{field} must be a non-empty string")
    return row[field].strip()


def host_config(data, path):
    try:
        if not isinstance(data, Mapping) or set(data) - {"sources", "artifacts", "entries", "exclude"}:
            raise ValueError("expected sources, artifacts, entries or exclude")
        sources = [{"path": _relative(row["path"]), "root": _text(row, "root")}
                   for row in _rows(data, "sources", ("path", "root"))]
        artifacts = []
        for row in _rows(data, "artifacts", ("path", "workflow")):
            target = _target(row)
            if "entry" in target:
                raise ValueError("select named entries at the trigger, not the artifact")
            artifacts.append({"path": _relative(row["path"]), "workflow": target})
        if len({item["path"] for item in artifacts}) != len(artifacts):
            raise ValueError("artifact paths must be unique")
        entries = []
        for row in _rows(data, "entries", ("path", "symbol", "trigger", "workflow"), ("line",)):
            item = {"path": _relative(row["path"]), "symbol": _text(row, "symbol"),
                    "trigger": _text(row, "trigger"), "workflow": _target(row)}
            if "line" in row:
                if type(row["line"]) is not int or row["line"] < 1:
                    raise ValueError("entry line must be a positive integer")
                item["line"] = row["line"]
            entries.append(item)
        if not isinstance(data.get("exclude", []), list):
            raise ValueError("exclude must be a list of paths")
        return readonly({"sources": sources, "artifacts": artifacts, "entries": entries,
                         "exclude": [_relative(item) for item in data.get("exclude", [])]})
    except ValueError as error:
        raise WorkspaceConfigError("WORKSPACE.HOSTS.INVALID", f"workflow_hosts: {error}", {"path": str(path)}) from error
