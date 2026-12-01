"""Configure real addition plugins and run their packaged workflows."""
import json
from pathlib import Path
import shutil
import sys

import pytest

from .support import ROOT, cli, command, example, findings, write


@pytest.fixture(params=["python", "javascript"])
def addition(tmp_path, toolchain, request):
    language = request.param
    source = example(tmp_path / "source", language + "/plugin_addition",
                     toolchain if language == "javascript" else None)
    return language, source


def build_addition(language, source, config, bundle, *, success=True):
    target = ["--target", "node", "--profile", "single-esm"] if language == "javascript" else []
    return cli(source, "build", "--workspace", source / "vibeflow_config.jsonc",
               "--config", config, "--out-dir", bundle, *target, success=success)


@pytest.mark.parametrize(("name", "label", "expected"), [
    ("default", "standard", 8),
    ("override", "estimate", 9),
])
def test_selected_plugins_build_and_run_relocatable_addition(addition, tmp_path, name, label, expected):
    language, source = addition
    config = source / "project/configs" / f"{name}.jsonc"
    workspace = source / "vibeflow_config.jsonc"
    selected = cli(source, "inspect-resources", "--workspace", workspace, "--config", config,
                   "--kind", "base_lib", "--id", "addition.math", "--json")
    resource, = json.loads(selected.stdout)["resources"]
    assert resource["origin"]["owner"]["id"] == "addition.plugin"
    assert "Addition complete" not in selected.stdout + selected.stderr
    assert "Prepared addition workflow" not in selected.stdout + selected.stderr

    bundle = tmp_path / "bundle"
    built = build_addition(language, source, config, bundle)
    if language == "python":
        assert f"Prepared addition workflow ({label})" in built.stdout + built.stderr
    else:
        manifest = Path(json.loads(built.stdout)["manifest"])
        annotations = json.loads(manifest.read_text(encoding="utf-8"))["target_metadata"]["plugins"]["annotations"]
        assert any(row["plugin_id"] == "addition.compiler" and row["operation"] == "addition" for row in annotations)

    relocated = bundle.rename(tmp_path / "relocated")
    shutil.rmtree(source)
    if language == "python":
        for execution in ("plan", "block", "compiled"):
            request = write(tmp_path / "request.json", {
                "initial": {"a": 5}, "runtime_options": {"execution": execution},
            })
            result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                             "bundle", relocated, request, tmp_path / "runs",
                             cwd=tmp_path, env={"PYTHONPATH": None})
            assert_addition(result, label, expected, "outputs")
    else:
        request = write(tmp_path / "request.json", {"initial": {"a": 5}})
        result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs",
                         relocated / "index.js", request, cwd=tmp_path)
        assert_addition(result, label, expected, "output")


def assert_addition(result, label, expected, output_key):
    lines = result.stdout.splitlines()
    assert f"Addition complete ({label})" in lines, result.stdout
    outcome, = (line[7:] for line in lines if line.startswith("RESULT "))
    assert json.loads(outcome)[output_key] == {"result": expected}


def test_invalid_plugin_config_is_reported_before_publication(addition, tmp_path):
    language, source = addition
    config = source / "project/configs/override.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    reporting = next(item for item in data["plugins"] if "config" in item and "label" in item["config"])
    reporting["config"]["label"] = 3
    write(config, data)
    result = cli(source, "validate", "--workspace", source / "vibeflow_config.jsonc",
                 "--config", config, "--json", success=False)
    assert result.returncode != 0
    assert any(row["code"] == "PLUGIN.SELECTION.CONFIG_SCHEMA" and
               reporting["id"] in row["message"] and ".label" in row["message"]
               for row in findings(result)), result.stdout
    bundle = tmp_path / "rejected"
    result = build_addition(language, source, config, bundle, success=False)
    assert result.returncode != 0
    assert "PLUGIN.SELECTION.CONFIG_SCHEMA" in result.stdout + result.stderr
    assert not bundle.exists()


def test_architecture_shows_planned_plugins_and_excludes_disabled_plugins(addition, tmp_path):
    language, source = addition
    config = source / "project/configs/default.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    extension = "py" if language == "python" else "ts"
    data["plugins"].extend([
        {"id": "addition.export", "status": "planned", "type": "runtime",
         "source": {"kind": "file", "ref": f"plugins/export/plugin.{extension}"}},
        {"id": "addition.disabled", "enabled": False,
         "source": {"kind": "file", "ref": f"plugins/disabled/plugin.{extension}"}},
    ])
    write(config, data)
    output = tmp_path / "ARCHITECTURE.jsonc"
    cli(source, "export-architecture", "--workspace", source / "vibeflow_config.jsonc",
        "--config", config, "--output", output)
    lines = output.read_text(encoding="utf-8").splitlines()
    architecture = json.loads("\n".join(line for line in lines if not line.startswith("//")))
    resources = architecture["implementation_graph"]["resources"]
    assert resources["plugin_declaration:addition.export"]["status"] == "planned"
    assert "plugin_declaration:addition.disabled" not in resources
