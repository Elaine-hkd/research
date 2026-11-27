import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from datasets import gittaskbench_experiment as adapter
from evaluation.contracts import Task, Score
from environment.base import CommandResult


def context(tmp_path):
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    return SimpleNamespace(
        condition="no-skill", prepared=SimpleNamespace(task_dir=task_dir),
        output_dir=tmp_path / "trial", environment=SimpleNamespace(executor=SimpleNamespace()))


def test_load_forces_timeout(monkeypatch):
    monkeypatch.setattr(adapter.original, "load_tasks", lambda *a, **k: [Task("x", "prompt", {}, agent_timeout_sec=4)])
    assert adapter.load_tasks(Path("unused"))[0].agent_timeout_sec == 1800


def test_setup_empty_registry(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    setup = AsyncMock()
    monkeypatch.setattr(adapter.original, "setup_environment", setup)
    asyncio.run(adapter.setup_environment(ctx))
    setup.assert_awaited_once_with(ctx)
    assert ctx.environment.executor.registry.allowed == frozenset()
    assert ctx.environment.executor.registry.request("/search_skills", {}) == {"count": 0, "skills": []}
    with pytest.raises(ValueError):
        ctx.environment.executor.registry.load_skill("anything")


def skill_package(tmp_path):
    root = tmp_path / "package"
    root.mkdir()
    (root / "dataset.json").write_text(json.dumps({"schema_version": 1, "id": "fixture",
        "version": "1", "task_format": adapter.original.TASK_FORMAT}))
    (root / "query.json").write_text(json.dumps({"task_id": "task1", "task_description": "Do work"}))
    (root / "prompt.txt").write_text("Use the repository")
    (root / "assets").mkdir()
    (root / "assets/input.bin").write_bytes(b"input")
    skill = root / "candidates/current"
    (skill / "nested/empty").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: different-frontmatter-name\ndescription: Candidate description\n---\nUse resources.")
    (skill / "nested/resource.bin").write_bytes(bytes(range(256)))
    index = root / "index.json"
    index.write_text(json.dumps({"schema_version": 1, "tasks": [{"id": "task1",
        "query": "query.json", "prompt": "prompt.txt", "assets_dir": "assets",
        "verifier_args": ["--output", "{output}", "--result", "{result}"],
        "skill_id": "current", "skill_path": "candidates/current"}]}))
    return index, skill


def test_prepare_candidate_full_tree_and_noskill_compatibility(tmp_path):
    index, source = skill_package(tmp_path)
    task = adapter.load_tasks(index)[0]
    no = adapter.prepare_task(task, tmp_path / "no", "no-skill")
    yes = adapter.prepare_task(task, tmp_path / "yes", "with-skill")
    assert no.skills_dir is None and no.skill_catalog == []
    assert not (no.task_dir / "skills").exists()
    assert (yes.task_dir / "input/input.bin").read_bytes() == (no.task_dir / "input/input.bin").read_bytes()
    assert (yes.task_dir / "task.md").read_bytes() == (no.task_dir / "task.md").read_bytes()
    assert (yes.skills_dir / "current/nested/resource.bin").read_bytes() == bytes(range(256))
    assert (yes.skills_dir / "current/nested/empty").is_dir()
    assert yes.skill_catalog[0]["name"] == "current"
    manifest = json.loads((yes.task_dir / "skill_manifest.json").read_text())
    assert manifest["sha256"] == task.source["skill_sha256"] == task.metadata["skill_sha256"]
    assert manifest["provenance"]["skill_path"] == "candidates/current"
    assert manifest["provenance"]["index_sha256"] == task.source["index_sha256"]
    assert {row["path"] for row in manifest["entries"]} == {
        "SKILL.md", "nested", "nested/empty", "nested/resource.bin"}
    assert json.loads((yes.task_dir / "task.json").read_text())["condition"] == "with-skill"


def test_setup_candidate_registry_is_single_and_frozen(tmp_path, monkeypatch):
    index, _ = skill_package(tmp_path)
    task = adapter.load_tasks(index)[0]
    prepared = adapter.prepare_task(task, tmp_path / "prepared", "with-skill")
    ctx = SimpleNamespace(task=task, prepared=prepared, condition="with-skill",
                          environment=SimpleNamespace(executor=SimpleNamespace()))
    setup = AsyncMock()
    monkeypatch.setattr(adapter.original, "setup_environment", setup)
    asyncio.run(adapter.setup_environment(ctx))
    setup.assert_awaited_once_with(ctx)
    registry = ctx.environment.executor.registry
    assert registry.allowed == frozenset({"current"})
    assert registry.request("/search_skills", {})["skills"][0]["name"] == "current"
    assert registry.load_skill("current")["resources"] == ["nested/resource.bin"]
    old = registry.load_skill("current")["content"]
    (prepared.skills_dir / "current/SKILL.md").write_text("changed")
    assert registry.load_skill("current")["content"] == old
    with pytest.raises(ValueError):
        registry.load_skill("other")
    with pytest.raises(ValueError, match="changed"):
        asyncio.run(adapter.setup_environment(ctx))


@pytest.mark.parametrize("change", ["resource", "empty-directory"])
def test_candidate_changes_after_loading_are_rejected(tmp_path, change):
    index, source = skill_package(tmp_path)
    task = adapter.load_tasks(index)[0]
    if change == "resource":
        (source / "nested/resource.bin").write_bytes(b"changed")
    else:
        (source / "new-empty").mkdir()
    with pytest.raises(ValueError, match="changed"):
        adapter.prepare_task(task, tmp_path / "prepared", "with-skill")


@pytest.mark.parametrize("field,value", [("skill_path", "../escape"), ("skill_path", "C:/escape"),
    ("skill_path", None), ("skill_id", "../other"), ("skill_id", None), ("skill_sha256", "0" * 64)])
def test_candidate_metadata_rejects_invalid_declarations(tmp_path, field, value):
    index, _ = skill_package(tmp_path)
    document = json.loads(index.read_text())
    document["tasks"][0][field] = value
    index.write_text(json.dumps(document))
    with pytest.raises(ValueError):
        adapter.load_tasks(index)


@pytest.mark.parametrize("case", ["empty", "extra", "wrong-name"])
def test_setup_rejects_incorrect_candidate_catalog(tmp_path, monkeypatch, case):
    from dataclasses import replace
    index, _ = skill_package(tmp_path)
    task = adapter.load_tasks(index)[0]
    prepared = adapter.prepare_task(task, tmp_path / "prepared", "with-skill")
    catalog = prepared.skill_catalog
    if case == "empty":
        catalog = []
    elif case == "extra":
        catalog = catalog + [catalog[0]]
    else:
        catalog = [{**catalog[0], "name": "different-frontmatter-name"}]
    ctx = SimpleNamespace(task=task, prepared=replace(prepared, skill_catalog=catalog),
                          condition="with-skill", environment=SimpleNamespace(executor=SimpleNamespace()))
    setup = AsyncMock()
    monkeypatch.setattr(adapter.original, "setup_environment", setup)
    with pytest.raises(ValueError, match="exactly the current candidate"):
        asyncio.run(adapter.setup_environment(ctx))
    setup.assert_not_awaited()


def test_with_skill_rejects_missing_candidate(tmp_path):
    index, _ = skill_package(tmp_path)
    document = json.loads(index.read_text())
    del document["tasks"][0]["skill_id"]
    del document["tasks"][0]["skill_path"]
    index.write_text(json.dumps(document))
    task = adapter.load_tasks(index)[0]
    adapter.prepare_task(task, tmp_path / "no", "no-skill")
    with pytest.raises(ValueError):
        adapter.prepare_task(task, tmp_path / "yes", "with-skill")


def test_binary_recursive_archive(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    monkeypatch.setattr(adapter.original, "_container", lambda env: False)
    source = ctx.prepared.task_dir / "output" / "nested"
    source.mkdir(parents=True)
    payload = bytes(range(256)) + b"\x00\xff\x80"
    (source / "image.bin").write_bytes(payload)
    manifest = asyncio.run(adapter._export_generated_output(ctx))
    assert (ctx.output_dir / "generated-output/nested/image.bin").read_bytes() == payload
    assert manifest["files"] == [{"path": "nested/image.bin", "bytes": len(payload),
                                  "sha256": hashlib.sha256(payload).hexdigest()}]


def test_missing_output_is_archived_as_absent(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    monkeypatch.setattr(adapter.original, "_container", lambda env: False)
    manifest = asyncio.run(adapter._export_generated_output(ctx))
    assert manifest["source_exists"] is False
    assert manifest["files"] == []


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/escape", "a" + chr(92) + "b", "a/../b"])
def test_unsafe_manifest_paths(name):
    with pytest.raises(ValueError):
        adapter._validate_inventory({"exists": True, "files": [{"path": name, "bytes": 0, "sha256": "0" * 64}]})


@pytest.mark.parametrize("exit_code,timed_out,raw,raises", [
    (0, False, {"Process": True, "Result": False}, False),
    (0, False, {"Process": False, "Result": False}, False),
    (1, False, {"Process": True, "Result": True}, True),
    (0, True, {"Process": True, "Result": True}, True),
    (0, False, None, True),
    (0, False, {"Process": "yes", "Result": True}, True),
])
def test_verifier_infrastructure_separated(tmp_path, monkeypatch, exit_code, timed_out, raw, raises):
    ctx = context(tmp_path)
    monkeypatch.setattr(adapter, "_export_generated_output", AsyncMock())
    run = CommandResult(exit_code, "full stdout", "full stderr", timed_out=timed_out)
    execute = AsyncMock(return_value=run)
    ctx.environment.execute = execute

    async def evaluate(context, agent):
        await context.environment.execute(["python3", "/task/.evaluation/test_script.py"], timeout=600)
        if raw is not None:
            (context.output_dir / "verifier/results.jsonl").write_text(json.dumps(raw), encoding="utf-8")
        return Score(0)

    monkeypatch.setattr(adapter.original, "evaluate", evaluate)
    if raises:
        with pytest.raises(adapter.VerifierInfrastructureError):
            asyncio.run(adapter.evaluate(ctx, None))
    else:
        assert asyncio.run(adapter.evaluate(ctx, None)).reward == 0
    assert ctx.environment.execute is execute
    assert (ctx.output_dir / "verifier/stdout.txt").read_text() == "full stdout"
    assert (ctx.output_dir / "verifier/stderr.txt").read_text() == "full stderr"
    assert json.loads((ctx.output_dir / "verifier/execution.json").read_text())["exit_code"] == exit_code


@pytest.mark.parametrize("suffix,patched", [(chr(10), False), (chr(92) + "n", True)])
def test_literal_newline_transport(tmp_path, suffix, patched):
    raw = json.dumps({"Process": True, "Result": False}) + suffix
    path = tmp_path / "results.jsonl"
    path.write_bytes(raw.encode())
    assert adapter._normalize_transport(path) is patched
    assert (tmp_path / "results.raw.jsonl").read_bytes() == raw.encode()
    adapter._validate_raw(path)
    assert json.loads((tmp_path / "transport.json").read_text())["literal_backslash_n_patch"] is patched


@pytest.mark.parametrize("suffix", ["garbage", chr(92) + "t", chr(92) + "nBROKEN", "{}"])
def test_transport_rejects_unrelated_trailing_bytes(tmp_path, suffix):
    path = tmp_path / "results.jsonl"
    path.write_text(json.dumps({"Process": True, "Result": False}) + suffix)
    with pytest.raises(ValueError):
        adapter._normalize_transport(path)


@pytest.mark.parametrize("process,result", [("True", "True"), ("True", "False"), ("False", "False"), (True, "False")])
def test_exact_boolean_strings_normalized(tmp_path, process, result):
    path = tmp_path / "results.jsonl"
    raw = (json.dumps({"Process": process, "Result": result}) + chr(92) + "n").encode()
    path.write_bytes(raw)
    adapter._normalize_transport(path)
    adapter._validate_raw(path)
    row = json.loads(path.read_text())
    assert row["Process"] is (process is True or process == "True")
    assert row["Result"] is (result == "True")
    assert (tmp_path / "results.raw.jsonl").read_bytes() == raw
    assert json.loads((tmp_path / "transport.json").read_text())["string_boolean_patch"] is True


@pytest.mark.parametrize("invalid", ["false", "true", "FALSE", "0", "1", "yes", 0, 1, None])
def test_invalid_boolean_values_rejected(tmp_path, invalid):
    path = tmp_path / "results.jsonl"
    path.write_text(json.dumps({"Process": True, "Result": invalid}))
    adapter._normalize_transport(path)
    with pytest.raises(adapter.VerifierInfrastructureError):
        adapter._validate_raw(path)


def recovery_fixture(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("gtb_recovery", Path(__file__).parents[1] / "workspace/gtb10_recover_scores.py")
    recovery = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recovery)
    trial = tmp_path / "trial"
    (trial / "verifier").mkdir(parents=True)
    (trial / "generated-output").mkdir()
    (trial / "generated-output/x.bin").write_bytes(b"binary")
    inventory = adapter._inventory_local(trial / "generated-output")
    (trial / "generated-output-manifest.json").write_text(json.dumps({"status":"complete", "phase":"before-verifier", "source_exists":True, "files":inventory["files"], "total_bytes":6}))
    row = {"trial_id":"test", "status":"error", "finished_at":"done", "reward":None, "passed":None,
           "agent":{"usage":{"tokens":123}}, "errors":[{"stage":"evaluate", "type":"VerifierInfrastructureError", "message":recovery.SCHEMA_ERROR}], "failure_type":"evaluation_failure", "metrics":{}}
    (trial / "result.json").write_text(json.dumps(row))
    (trial / "error.txt").write_text("original traceback")
    (trial / "verifier/result.json").write_text(json.dumps({"reward":1,"metrics":{"output_mode":"file","uses_groundtruth":True},"verdict":{"Result":"True"},"stdout_tail":"original stdout","stderr_tail":"original stderr"}))
    (trial / "verifier/execution.json").write_text(json.dumps({"exit_code":0,"timed_out":False}))
    raw = json.dumps({"Process":True,"Result":"True"})
    (trial / "verifier/results.raw.jsonl").write_text(raw)
    (trial / "verifier/results.jsonl").write_text(raw)
    return recovery, trial


def test_recovery_dry_run_and_audited_apply(tmp_path):
    recovery, trial = recovery_fixture(tmp_path)
    before = (trial / "result.json").read_bytes()
    raw = (trial / "verifier/results.raw.jsonl").read_bytes()
    assert recovery.recover_trial(trial)["action"] == "eligible"
    assert (trial / "result.json").read_bytes() == before
    assert not (trial / "score-recovery-audit").exists()
    report = recovery.recover_trial(trial, apply=True)
    assert report["reward"] == 1
    row = json.loads((trial / "result.json").read_text())
    assert row["status"] == "completed" and row["errors"] == []
    assert row["agent"] == {"usage":{"tokens":123}}
    verifier = json.loads((trial / "verifier/result.json").read_text())
    assert verifier["reward"] == row["reward"] and verifier["metrics"] == row["metrics"]
    assert verifier["metrics"]["output_mode"] == "file" and verifier["metrics"]["uses_groundtruth"] is True
    assert verifier["stdout_tail"] == "original stdout" and verifier["stderr_tail"] == "original stderr"
    assert verifier["verdict"]["Result"] is True
    assert verifier["normalization"]["string_boolean_patch"] is True
    assert (trial / "score-recovery-audit/original/verifier/result.json").exists()
    assert row["recovery_history"][0]["original_errors"]
    assert (trial / "score-recovery-audit/original/result.json").read_bytes() == before
    assert (trial / "score-recovery-audit/original/error.txt").read_text() == "original traceback"
    assert not (trial / "error.txt").exists()
    assert (trial / "verifier/results.raw.jsonl").read_bytes() == raw
    with pytest.raises(ValueError):
        recovery.recover_trial(trial, apply=True)


def test_recovery_false_result_remains_zero(tmp_path):
    recovery, trial = recovery_fixture(tmp_path)
    (trial / "verifier/results.raw.jsonl").write_text(json.dumps({"Process":"True","Result":"False"}))
    report = recovery.recover_trial(trial, apply=True)
    assert report["reward"] == 0
    row = json.loads((trial / "result.json").read_text())
    assert row["status"] == "completed" and row["passed"] is False


@pytest.mark.parametrize("case", ["agent_failure", "extra_error", "nonzero", "timeout", "archive_error", "corrupt_binary", "invalid_boolean"])
def test_recovery_rejects_non_schema_or_invalid_evidence(tmp_path, case):
    recovery, trial = recovery_fixture(tmp_path)
    if case in {"agent_failure", "extra_error"}:
        path = trial / "result.json"
        row = json.loads(path.read_text())
        if case == "agent_failure":
            row["errors"][0]["stage"] = "agent"
        else:
            row["errors"].append({"stage":"cleanup","type":"RuntimeError","message":"bad"})
        path.write_text(json.dumps(row))
    elif case in {"nonzero", "timeout"}:
        (trial / "verifier/execution.json").write_text(json.dumps({"exit_code":1 if case == "nonzero" else 0,"timed_out":case == "timeout"}))
    elif case == "archive_error":
        path = trial / "generated-output-manifest.json"
        row = json.loads(path.read_text()); row["status"] = "error"; path.write_text(json.dumps(row))
    elif case == "corrupt_binary":
        (trial / "generated-output/x.bin").write_bytes(b"tamper")
    else:
        (trial / "verifier/results.raw.jsonl").write_text(json.dumps({"Process":True,"Result":"false"}))
    with pytest.raises((ValueError, adapter.VerifierInfrastructureError)):
        recovery.recover_trial(trial, apply=True)
    assert not (trial / "score-recovery-audit").exists()


def test_docker_archive_detects_corruption(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    monkeypatch.setattr(adapter.original, "_container", lambda env: True)
    ctx.environment.executor.python_executable = "python3"
    inventory = {"exists": True, "files": [{"path": "binary.dat", "bytes": 2,
                    "sha256": hashlib.sha256(b"ok").hexdigest()}]}
    ctx.environment.execute = AsyncMock(return_value=CommandResult(0, json.dumps(inventory), ""))

    async def download(source, destination, **kwargs):
        (destination / "binary.dat").write_bytes(b"NO")

    ctx.environment.download = download
    with pytest.raises(ValueError, match="SHA256"):
        asyncio.run(adapter._export_generated_output(ctx))
    assert json.loads((ctx.output_dir / "generated-output-manifest.json").read_text())["status"] == "error"
