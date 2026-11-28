"""Compare repeated record values across sections of an emitted JSON object."""

from collections import defaultdict
from itertools import combinations
import json
from unicodedata import category


def pointer_child(pointer, key):
    escaped = str(key).replace("~", "~0").replace("/", "~1")
    return f"{pointer}/{escaped}"


def containers(section, pointer):
    stack = [(section, pointer)]
    while stack:
        node, pointer = stack.pop()
        if isinstance(node, dict):
            yield node, pointer
            stack.extend((value, pointer_child(pointer, key)) for key, value in sorted(node.items(), reverse=True))
        elif isinstance(node, list):
            yield node, pointer
            stack.extend((value, pointer_child(pointer, index)) for index, value in reversed(list(enumerate(node))))


def scalar_pairs(record):
    scalars = sorted((key, value) for key, value in record.items()
                     if isinstance(value, (str, int, float)) and not isinstance(value, bool) and value != "")
    for ((first, first_value), (second, second_value)) in combinations(scalars, 2):
        yield first, second, json.dumps(first_value), json.dumps(second_value)


def projections(value):
    hits = defaultdict(lambda: defaultdict(list))
    for section, child in sorted(value.items()):
        for record, pointer in containers(child, pointer_child("", section)):
            if isinstance(record, dict):
                for pair in scalar_pairs(record):
                    hits[pair][section].append(pointer)
    by_fields = defaultdict(list)
    for (first, second, left_value, right_value), sections in hits.items():
        for left, right in combinations(sorted(sections), 2):
            by_fields[(left, right), (first, second)].append({
                "values": [json.loads(left_value), json.loads(right_value)],
                "locations": {left: sections[left], right: sections[right]},
            })
    for (sections, fields), matching in sorted(by_fields.items()):
        if all(len({row["values"][i] for row in matching}) > 1 for i in (0, 1)):
            yield {"sections": sections, "fields": fields, "matching_rows": matching}


def repeated_rows(value):
    for rows, pointer in containers(value, ""):
        if not isinstance(rows, list) or len(rows) < 2:
            continue
        signatures = defaultdict(list)
        for index, row in enumerate(rows):
            if isinstance(row, dict):
                for signature in scalar_pairs(row):
                    signatures[signature].append(index)
        clusters = defaultdict(dict)
        for (first, second, left, right), indices in signatures.items():
            if len(indices) > 1:
                clusters[tuple(indices)].update({first: json.loads(left), second: json.loads(right)})
        for indices, same in sorted(clusters.items()):
            if not any(isinstance(value, str) and (
                len(value.split()) >= 2 or len(value) >= 4 and any(category(char) == "Lo" for char in value)
            ) for value in same.values()):
                continue
            fields = set().union(*(rows[index] for index in indices)) - same.keys()
            differing = sorted(field for field in fields
                               if len({json.dumps(rows[index].get(field), sort_keys=True) for index in indices}) > 1)
            yield {"collection": pointer, "locations": [pointer_child(pointer, index) for index in indices],
                   "common_values": same, "differing_fields": differing}


def scan(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        return {"file": str(path), "error": str(error), "overlaps": [], "repeated_rows": []}
    return {"file": str(path), "overlaps": list(projections(value)) if isinstance(value, dict) else [],
            "repeated_rows": list(repeated_rows(value))}
