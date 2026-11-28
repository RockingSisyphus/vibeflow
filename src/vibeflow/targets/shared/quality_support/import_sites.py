"""Source locations shared by import diagnostics."""

from collections.abc import Mapping, Sequence


def first_group_import_location(groups: Sequence[Mapping[str, object]]) -> dict[str, object]:
    for group in groups:
        sites = group.get("import_sites")
        if isinstance(sites, Sequence):
            location = first_import_location(sites)
            if location:
                return location
    return {}


def first_import_location(sites: Sequence[Mapping[str, object]]) -> dict[str, object]:
    for site in sites:
        if not isinstance(site, Mapping):
            continue
        path = str(site.get("path", "")).strip()
        if not path:
            continue
        location: dict[str, object] = {"path": path}
        if site.get("line"):
            location["line"] = site["line"]
        if site.get("column"):
            location["column"] = site["column"]
        return location
    return {}
