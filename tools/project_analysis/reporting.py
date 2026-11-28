"""Compact repeated comparisons without dropping their inputs or conclusions."""

from collections import defaultdict
import json


MIN_GROUP_SIZE = 16


def _shared_work_scope(row):
    if row["shared_entry"] is not None:
        return None
    callee = row["callee"]
    return callee["file"], callee["function"], callee["line"]


def _local_variant_scope(row):
    first, second = row["variants"]
    if first["file"] == second["file"]:
        return first["file"]
    return None


def _pack_group(scope, rows, side_fields):
    common = {
        key: value for key, value in rows[0].items()
        if key not in side_fields and all(row[key] == value for row in rows[1:])
    }
    sites = []
    site_ids = {}
    pairs = []
    for row in rows:
        indices = []
        for side in range(2):
            site = {key: row[key][side] for key in side_fields}
            signature = json.dumps(site, sort_keys=True, separators=(",", ":"))
            if signature not in site_ids:
                site_ids[signature] = len(sites)
                sites.append(site)
            indices.append(site_ids[signature])
        pair = {key: value for key, value in row.items() if key not in common and key not in side_fields}
        pairs.append({**pair, "sites": indices})
    return {"scope": scope, "pair_count": len(rows), "common": common, "sites": sites, "pairs": pairs}


def _compact_pairs(rows, scope_for, side_fields):
    by_scope = defaultdict(list)
    scopes = [scope_for(row) for row in rows]
    for scope, row in zip(scopes, rows):
        if scope is not None:
            by_scope[scope].append(row)
    groups = {scope: other_rows for scope, other_rows in by_scope.items() if len(other_rows) >= MIN_GROUP_SIZE}
    return ([row for scope, row in zip(scopes, rows) if scope not in groups],
            [_pack_group(scope, other_rows, side_fields) for scope, other_rows in groups.items()])


def compact_comparisons(report):
    report["possible_shared_work"], report["shared_work_groups"] = _compact_pairs(
        report["possible_shared_work"], _shared_work_scope, ("paths", "arguments"),
    )
    javascript = report["javascript"]
    javascript["related_variants"], javascript["variant_groups"] = _compact_pairs(
        javascript["related_variants"], _local_variant_scope, ("variants",),
    )
