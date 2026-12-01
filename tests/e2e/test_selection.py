"""Default, replaced, empty and nested rule selections emit normal diagnostics."""
from collections import Counter
import json
import shlex
import sys

import pytest

from .support import cli, command, example


@pytest.mark.parametrize("language",["python","javascript"])
@pytest.mark.parametrize("name",["default","dynamic","empty"])
def test_rule_scopes_and_local_choices(language,name,tmp_path,toolchain):
    work=example(tmp_path / "source",language+"/rule_selection",toolchain if language=="javascript" else None)
    result=cli(work,"validate","--workspace",work / "vibeflow_config.jsonc","--config",work / f"project/configs/{name}.jsonc","--json")
    report=json.loads(result.stdout)
    proofs=[item for item in report["warnings"] if item["rule_id"].startswith("SELECTION.")]
    graphs=[item["details"] for item in proofs if item["rule_id"]=="SELECTION.GRAPH"]
    local_all=[item["details"] for item in proofs if item["rule_id"]=="SELECTION.LOCAL"]
    local=[item for item in local_all if item["phase"]=="static"]
    expected={"default":[(),("left",),("right",),("takeover",)],"dynamic":[(),("takeover",)],"empty":[("takeover",)]}[name]
    assert Counter(tuple(item["entry"]) for item in graphs)==Counter(expected),graphs
    assert all(item["label"]==("selection.child" if item["entry"]==["takeover"] else "selection.whole" if name=="dynamic" else "selection.default") for item in graphs)
    covered=[tuple(graph["path"]) for item in graphs for graph in item["graphs"]]
    assert Counter(covered)==Counter([(),("left",),("right",),("takeover",)] if name!="empty" else [("takeover",)])
    assert all(item["phase"]=="static" and "muted" in item["background_nodes"] for item in graphs)
    assert Counter(tuple(item["path"]) for item in local)==Counter([
        ("direct",),("left","local"),("right","local"),("takeover","local"),("muted","local")])
    assert all(not item["forbidden"] for item in local)
    assert Counter(tuple(item["path"]) for item in local_all if item["phase"]=="import")==Counter([("direct",)])

    if name == "default":
        args = ("--workspace", work / "vibeflow_config.jsonc", "--config", work / "project/configs/default.jsonc")
        review = json.loads(cli(work, "review-rules", *args).stdout)
        choices = {row["call"]: row["selection"] for row in review["nodes"]}
        assert choices["direct"]["origin_kind"] == "node_type"
        assert choices["direct"]["references"] == ["selection.boundary_checks"]
        assert choices["start"]["origin_kind"] == "node"
        assert choices["start"]["node_override"] == []
        assert choices["disabled"]["origin_kind"] == "call"
        assert choices["disabled"]["call_override"] == []
        assert choices["disabled"]["type_defaults"] == ["selection.boundary_checks"]
        assert choices["disabled"]["references"] == []

        output = tmp_path / "architecture.jsonc"
        cli(work, "export-architecture", *args, "--output", output)
        lines = output.read_text(encoding="utf-8").splitlines()
        architecture = json.loads("\n".join(line for line in lines if not line.startswith("//")))
        calls = {row["id"]: row for row in architecture["workflow"]["nodes"]}
        details_args = shlex.split(architecture["details_command"])
        details = json.loads(command(sys.executable, "-B", *details_args[1:], cwd=work).stdout)
        assert details["rules"] == review
        assert details["node_type_rulesets"]["selection.boundary"] == ["selection.boundary_checks"]
        assert any(row["kind"] == "rule" and row["id"] == "selection.local_check" for row in details["resources"])
        assert "resource_use" not in architecture and "rule_selections" not in architecture
        assert "rulesets" not in architecture["node_types"]["selection.boundary"]
        for call in ("direct", "start", "disabled"):
            assert calls[call]["node_type"] == "selection.boundary"
            assert calls[call]["flow_kind"] == "terminal"
            assert calls[call]["presentation"]["values"]["shape"] == "hex"
            assert "rule_selection" not in calls[call]
        if language == "javascript":
            checks = architecture["rule_checks"]
            assert set(checks) == {"findings"}
            assert "SELECTION.LOCAL" in {item["code"] for item in checks["findings"]}
            assert report["rule_checks"]["facts"]["declarations"]
            assert report["rule_checks"]["subjects"]
