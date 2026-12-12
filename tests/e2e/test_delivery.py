"""Actual wheel/sdist installs and extracted distribution user workflows."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tomllib
import zipfile

import pytest

from .support import ROOT, command, example, serve, write


pytestmark=pytest.mark.delivery


def interpreter(directory):
    return directory / ("Scripts/python.exe" if os.name=="nt" else "bin/python")


@pytest.fixture(scope="module")
def installable_packages(tmp_path_factory):
    root=tmp_path_factory.mktemp("python-packages")
    source=root / "source";source.mkdir()
    for name in ("pyproject.toml","MANIFEST.in","LICENSE"):
        shutil.copy2(ROOT / name,source / name)
    shutil.copytree(ROOT / "src",source / "src",ignore=shutil.ignore_patterns("__pycache__","*.pyc","*.egg-info"))
    shutil.copytree(ROOT / "tools/workflow-viewer",source / "tools/workflow-viewer")
    command(sys.executable,"-B","-m","build","--outdir",root / "packages",cwd=source)
    wheelhouse=root / "build-dependencies"
    command(sys.executable,"-m","pip","--disable-pip-version-check","download","--dest",wheelhouse,
        "setuptools>=77","wheel>=0.43",cwd=root)
    return root


@pytest.mark.parametrize("format",["wheel","sdist"])
def test_installed_package_executes_without_checkout(installable_packages,tmp_path,format,toolchain):
    root=installable_packages
    venv=tmp_path / "environment"
    command(sys.executable,"-m","venv",venv,cwd=tmp_path)
    python=interpreter(venv)
    command(python,"-m","pip","--disable-pip-version-check","install","--no-index","--find-links",root / "build-dependencies",
        "setuptools","wheel",cwd=tmp_path,env={"PYTHONPATH":None})
    package=next((root / "packages").glob("*.whl" if format=="wheel" else "*.tar.gz"))
    command(python,"-m","pip","--disable-pip-version-check","install","--no-deps","--no-index","--no-build-isolation",package,
        cwd=tmp_path,env={"PYTHONPATH":None})
    command(python,"-B","-m","vibeflow","--help",cwd=tmp_path,env={"PYTHONPATH":None})
    work=example(tmp_path / "workspace","python/minimal")
    target=tmp_path / "bundle"
    command(python,"-B","-m","vibeflow","build","--workspace",work / "vibeflow_config.jsonc","--config",
        work / "project/configs/config_with_imports.jsonc","--out-dir",target,cwd=tmp_path,env={"PYTHONPATH":None})
    shutil.rmtree(work)
    request=write(tmp_path / "request.json",{})
    result=command(python,"-B",ROOT / "tests/e2e/applications/python_run.py","bundle",target,request,tmp_path / "runs",
        cwd=tmp_path,env={"PYTHONPATH":None})
    payload=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["outputs"]=={"value.out":5}
    js=example(tmp_path / "javascript","javascript/minimal",toolchain)
    built=command(python,"-B","-m","vibeflow","build","--workspace",js / "vibeflow_config.jsonc","--config",
        js / "project/configs/greeting.jsonc","--target","node","--profile","single-esm","--out-dir",tmp_path / "js-bundle",
        cwd=tmp_path,env={"PYTHONPATH":None})
    shutil.rmtree(js)
    request=write(tmp_path / "js-request.json",{"initial":{"name":"Ada"},"mode":"async","session":True})
    result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",json.loads(built.stdout)["entry"],request,cwd=tmp_path)
    payload=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["output"]=={"greeting":"Hello, Ada! (2026-01-02T03:04:05Z)"}


@pytest.fixture(scope="module")
def distribution_archives(tmp_path_factory):
    root=tmp_path_factory.mktemp("distribution-candidate")
    command(sys.executable,"-B",ROOT / "distribution/build.py","--output-dir",root / "collaborative",
        "--autonomous-output-dir",root / "autonomous","--archive-dir",root / "archives",cwd=ROOT,env={"PYTHONPATH":None},timeout=180)
    archives=list((root / "archives").glob("*.zip"))
    assert len(archives)==2,archives
    # All subsequent checks use ZIPs; the original candidate trees are gone.
    shutil.rmtree(root / "collaborative");shutil.rmtree(root / "autonomous")
    return archives


def test_release_checksums_follow_their_archives(distribution_archives, tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    working_files = command("git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", cwd=ROOT).stdout
    for name in filter(None, working_files.split("\0")):
        source = ROOT / name
        if source.is_file():
            destination = checkout / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

    dist, archive = checkout / "dist", checkout / "archive"
    project_file = checkout / "pyproject.toml"
    project = project_file.read_text(encoding="utf-8")
    previous_version = tomllib.loads(project)["project"]["version"]
    version = f"{int(previous_version.split('.')[0]) + 1}.0.0"
    profiles = {"collaborative": "vibeflow-distribution", "autonomous": "vibeflow-distribution-autonomous"}

    def checksum_content(directory, release, *selected):
        lines = []
        for profile in selected:
            name = f"{profiles[profile]}-{release}.zip"
            lines.append(f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n")
        return "".join(lines)

    for profile, name in profiles.items():
        package = next(path for path in distribution_archives if path.name == f"{name}-{previous_version}.zip")
        shutil.copy2(package, dist / package.name)
        unpacked = tmp_path / profile
        with zipfile.ZipFile(package) as zipped:
            zipped.extractall(unpacked)
        (unpacked / "vibeflow-distribution").rename(dist / name)
    old_checksum = f"SHA256SUMS-{previous_version}.txt"
    old_content = checksum_content(dist, previous_version, *profiles)
    write(dist / old_checksum, old_content)
    write(project_file, project.replace(f'version = "{previous_version}"', f'version = "{version}"', 1))

    build = (sys.executable, "-B", checkout / "distribution/build.py")
    command(*build, "--profile", "autonomous", cwd=checkout, timeout=180)
    new_checksum = f"SHA256SUMS-{version}.txt"
    assert (dist / old_checksum).read_text(encoding="utf-8") == checksum_content(dist, previous_version, "collaborative")
    assert (archive / old_checksum).read_text(encoding="utf-8") == checksum_content(archive, previous_version, "autonomous")
    assert (dist / new_checksum).read_text(encoding="utf-8") == checksum_content(dist, version, "autonomous")
    assert not (dist / f"vibeflow-distribution-autonomous-{previous_version}.zip").exists()

    command(*build, cwd=checkout, timeout=180)
    command(sys.executable, "-B", checkout / "repo_check/run.py", "--profile", "all", cwd=checkout)
    assert (dist / new_checksum).read_text(encoding="utf-8") == checksum_content(dist, version, *profiles)
    assert not (dist / old_checksum).exists()
    assert not (dist / f"vibeflow-distribution-{previous_version}.zip").exists()
    assert (archive / old_checksum).read_text(encoding="utf-8") == old_content
    assert checksum_content(archive, previous_version, *profiles) == old_content


@pytest.mark.parametrize("profile",["collaborative","autonomous"])
def test_extracted_profile_install_rename_run_and_deploy(distribution_archives,tmp_path,toolchain,profile):
    archive=next(path for path in distribution_archives if ("autonomous" in path.name)==(profile=="autonomous"))
    with zipfile.ZipFile(archive) as package:package.extractall(tmp_path / "extract")
    work=next((tmp_path / "extract").iterdir())
    metadata=json.loads((work / "DISTRIBUTION.json").read_text(encoding="utf-8"))
    assert metadata["development_profile"]==profile
    python_root=work / "renamed_python";javascript_root=work / "renamed_javascript"
    (work / "python_project").rename(python_root);(work / "javascript_project").rename(javascript_root)
    workspace=json.loads((work / "vibeflow_config.jsonc").read_text(encoding="utf-8"))
    for item in workspace["roots"]:
        item["path"]={"python_project":"renamed_python","javascript_project":"renamed_javascript"}[item["path"]]
        item["id"]="custom_"+item["id"]
    write(work / "vibeflow_config.jsonc",workspace)
    command(sys.executable,"-B",work / "run.py","verify-kernel",cwd=tmp_path,env={"PYTHONPATH":None})
    (javascript_root / "node_modules").symlink_to(toolchain / "node_modules",target_is_directory=True)
    for app in (python_root,javascript_root):
        command(sys.executable,"-B",work / "run.py","review","--config",app / "configs/main.jsonc",
            cwd=tmp_path,env={"PYTHONPATH":None})
        command(sys.executable,"-B",work / "run.py","validate","--config",app / "configs/main.jsonc","--json",
            cwd=tmp_path,env={"PYTHONPATH":None})
        document=(app / "ARCHITECTURE.jsonc").read_text(encoding="utf-8")
        architecture=json.loads("\n".join(line for line in document.splitlines() if not line.startswith("//")))
        query=shlex.split(architecture["details_command"])
        details=json.loads(command(sys.executable,"-B",*query[1:],cwd=work,env={"PYTHONPATH":None}).stdout)
        assert details["node_type_rulesets"]["vibeflow.type.process"] == ["vibeflow.process"]
        assert any(row["definition_id"]=="minimal.process_payload" for row in details["rules"]["nodes"])
        assert any(row["kind"]=="node" and row["id"]=="minimal.process_payload" for row in details["resources"])
    target=tmp_path / "deployed"
    initial=tmp_path / "initial.json";shutil.copy2(python_root / "probe_input.json",initial)
    command(sys.executable,"-B",work / "run.py","build","--config",python_root / "configs/main.jsonc","--out-dir",target,
        cwd=tmp_path,env={"PYTHONPATH":None})
    built=command(sys.executable,"-B",work / "run.py","build","--config",javascript_root / "configs/main.jsonc",
        "--target","node","--profile","esm-module","--out-dir",javascript_root / "build/node",cwd=tmp_path,env={"PYTHONPATH":None})
    probe=command("node",javascript_root / "scripts/workflow_execution_probe.mjs",cwd=work,env={"PYTHONPATH":None})
    assert json.loads(probe.stdout)["status"]=="PASS"
    deployed_javascript=tmp_path / "javascript-bundle"
    shutil.copytree(javascript_root / "build/node",deployed_javascript)
    js_initial=json.loads((javascript_root / "probe_input.json").read_text(encoding="utf-8"))
    js_request=write(tmp_path / "javascript-request.json",{"initial":js_initial})
    shutil.rmtree(tmp_path / "extract")
    deployed_result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",deployed_javascript / "workflow.js",js_request,cwd=tmp_path)
    output=json.loads(next(line[7:] for line in deployed_result.stdout.splitlines() if line.startswith("RESULT ")))["output"]
    assert output == {"response":js_initial["request"]},output
    result=command(sys.executable,"-B",target / "run.py","run","--input",initial,"--runtime-profile","train",
        "--run-root",tmp_path / "runs",cwd=tmp_path,env={"PYTHONPATH":None})
    assert json.loads(result.stdout)["status"] in {"PASS","CONCERNS"}


@pytest.mark.parametrize("profile", ["collaborative", "autonomous"])
def test_extracted_profile_builds_and_runs_browser_flow_kinds(
    distribution_archives, tmp_path, toolchain, browser_runtime, profile,
):
    archive = next(path for path in distribution_archives if ("autonomous" in path.name) == (profile == "autonomous"))
    with zipfile.ZipFile(archive) as package:
        package.extractall(tmp_path / "extract")
    launcher = tmp_path / "extract/vibeflow-distribution/run.py"
    web = tmp_path / "web"
    entries = {}
    for name, sample, config in (
        ("loop", "workflow_math", "loop.jsonc"),
        ("concurrent", "managed_concurrency_math", "formula.jsonc"),
        ("state", "integration", "global_state_locked.jsonc"),
    ):
        source = example(tmp_path / "projects" / name, f"javascript/{sample}", toolchain)
        args = ("--workspace", source / "vibeflow_config.jsonc", "--config", source / "project/configs" / config)
        built = command(sys.executable, "-B", launcher, "build", *args,
                        "--target", "browser", "--profile", "single-esm", "--out-dir", web / name,
                        cwd=source, env={"PYTHONPATH": None})
        entries[name] = "./" + Path(json.loads(built.stdout)["entry"]).relative_to(web).as_posix()
        command(sys.executable, "-B", launcher, "validate", *args, "--json",
                cwd=source, env={"PYTHONPATH": None})

    shutil.rmtree(tmp_path / "extract")
    shutil.rmtree(tmp_path / "projects")
    page = write(web / "index.html", """
<meta charset="utf-8">
<button id="run">Calculate</button>
<pre id="result"></pre>
<script type="module">
import {runWorkflow} from LOOP_ENTRY;
import {runWorkflowAsync} from CONCURRENT_ENTRY;
import {runWorkflow as updateState} from STATE_ENTRY;
document.querySelector("#run").addEventListener("click", async () => {
    const loop = runWorkflow({x: 4});
    const concurrent = await runWorkflowAsync({problem: {x: 4, y: -2, scenario: "both"}});
    const state = updateState({});
    document.querySelector("#result").textContent = JSON.stringify({loop, concurrent, state});
});
</script>
""".replace("LOOP_ENTRY", json.dumps(entries["loop"]))
        .replace("CONCURRENT_ENTRY", json.dumps(entries["concurrent"]))
        .replace("STATE_ENTRY", json.dumps(entries["state"])))
    with serve(web) as url:
        response = command("node", ROOT / "tests/e2e/browser/application.cjs",
                           browser_runtime / "package.json", url + "/" + page.name,
                           cwd=tmp_path, timeout=30)
    assert json.loads(response.stdout) == {
        "loop": {"result": 7, "iterations": 3},
        "state": {"count": 1},
        "concurrent": {"result": {
            "base": 36, "value": 75, "method": "expanded", "fast": "succeeded", "slow": "succeeded",
            "terms": {"sum_square": 4, "product": -32, "primary": "succeeded", "backup": "cancelled"},
        }},
    }
