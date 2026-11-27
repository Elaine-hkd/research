"""Offline contract tests for the SkillGenBench adapter."""

import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from datasets import skillgenbench as adapter
from environment.base import CommandResult
from evaluation.contracts import TrialContext


@pytest.fixture
def package(tmp_path):
    root = tmp_path / "package"
    root.mkdir()
    task_id = "PDFPlumber_gtb01"
    eval_dir = root / "skill_evaluation" / "repo2skill" / "pdfplumber" / task_id
    source = root / "data_source" / "repo2skill" / "pdfplumber" / "tasks" / task_id
    (source / "materials" / "inputs").mkdir(parents=True)
    (source / "materials" / "docs").mkdir(parents=True)
    (source / "materials" / "inputs" / "public.pdf").write_bytes(b"PDF")
    (source / "materials" / "inputs" / "official.pdf").write_bytes(b"source-version")
    shared = source.parent.parent / "shared" / "materials"
    (shared / "docs").mkdir(parents=True)
    (shared / "docs" / "README.md").write_text("Shared docs", encoding="utf-8")
    (shared / "tools").mkdir(parents=True)
    (shared / "tools" / "extract_pdf_text.py").write_text("print('visible')", encoding="utf-8")
    (source / "task.json").write_text('{"expected_output_file":"WRONG.txt"}', encoding="utf-8")
    (eval_dir / "context" / "groundtruth" / "PDFPlumber_01").mkdir(parents=True)
    (eval_dir / "context" / "groundtruth" / "PDFPlumber_01" / "gt.txt").write_text("secret", encoding="utf-8")
    (eval_dir / "context" / "input").mkdir(parents=True)
    (eval_dir / "context" / "input" / "official.pdf").write_bytes(b"PDF2")
    (eval_dir / "tests").mkdir(parents=True)
    (eval_dir / "tests" / "test.sh").write_text("#!/bin/bash\necho 1 > /logs/verifier/reward.txt\n", encoding="utf-8")
    (eval_dir / "instruction.md").write_text("Please write output/first_page_text.txt", encoding="utf-8")
    (eval_dir / "task.toml").write_text('''[agent]
timeout_sec = 300
[runtime]
docker_image = "light"
needs_reference_repo = false
[context]
groundtruth_dir = "context/groundtruth"
[validation]
tests_dir = "tests"
runner = "tests/test.sh"
[expected]
output_file = "first_page_text.txt"
''', encoding="utf-8")
    (root / "environment").mkdir()
    (root / "environment" / "Dockerfile").write_text("FROM python:3.11-slim\n", encoding="utf-8")
    row = {"id": task_id, "repo_slug": "pdfplumber", "source_path": source.relative_to(root).as_posix(),
           "evaluation_path": eval_dir.relative_to(root).as_posix(),
           "instruction_path": (eval_dir / "instruction.md").relative_to(root).as_posix(),
           "task_toml_path": (eval_dir / "task.toml").relative_to(root).as_posix(),
           "docker_image": "light", "repo_checkout_available": False, "skill_scope": "task", "source": "Code Repo"}
    (root / "dataset.json").write_text(json.dumps({"schema_version": 1, "id": "skillgenbench", "version": "test",
                                                   "task_format": adapter.TASK_FORMAT}), encoding="utf-8")
    (root / "index.json").write_text(json.dumps({"schema_version": 1, "tasks": [row]}), encoding="utf-8")
    return root


def test_environment_factory_accepts_cli_docker_option(package, tmp_path):
    (package / "task.md").write_text("test task", encoding="utf-8")
    environment = adapter.create_environment(package, output_dir=tmp_path / "runtime",
                                             sandbox="docker", default_timeout=600)
    assert environment.workdir == "/workspace"
    with pytest.raises(ValueError, match="docker sandbox"):
        adapter.create_environment(package, output_dir=tmp_path / "other", sandbox="local")


def test_pdf_verifier_patch_requires_pinned_bytes(tmp_path, monkeypatch):
    original = tmp_path / "official"
    original.mkdir()
    script = original / "test_script.py"
    raw = b'flag = b"' + bytes([1]) + b'"\nempty = b"' + bytes([0, 0]) + b'"\n'
    script.write_bytes(raw)
    monkeypatch.setattr(adapter, "_PDF_VERIFIER_SHA256", {"PDFPlumber_gtb01": hashlib.sha256(raw).hexdigest()})
    label = adapter._verifier_compatibility_copy(original, tmp_path / "staged", "PDFPlumber_gtb01")
    assert label == "pinned-pdfplumber-python-literal-control-bytes"
    assert script.read_bytes() == raw
    patched = (tmp_path / "staged" / "test_script.py").read_bytes()
    compile(patched, "test_script.py", "exec")
    assert bytes([0]) not in patched and b"\\x00" in patched
    script.write_bytes(raw + b"# changed\n")
    with pytest.raises(ValueError, match="版本"):
        adapter._verifier_compatibility_copy(original, tmp_path / "rejected", "PDFPlumber_gtb01")


def test_load_and_prepare_isolate_hidden_material(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    task = adapter.load_tasks(package / "index.json")[0]
    assert task.agent_timeout_sec == 1800
    assert task.instruction == "Please write output/first_page_text.txt"
    target = tmp_path / "trial"
    prepared = adapter.prepare_task(task, target, "no-skill")
    assert prepared.skill_catalog == []
    assert (target / "input" / "official.pdf").exists()
    assert (target / "input" / "public.pdf").exists()
    assert (target / "input" / "official.pdf").read_bytes() == b"PDF2"
    assert (target / "tools" / "extract_pdf_text.py").exists()
    assert (target / "docs" / "README.md").read_text(encoding="utf-8") == "Shared docs"
    assert (target / "output").is_dir()
    assert not (target / "skill").exists()
    assert not (target / "data").exists()
    assert not (target / "tests").exists()
    assert not (target / "task.json").exists()
    assert not (target / "skills").exists()
    assert not (target / "context").exists()
    assert "secret" not in (target / "task.md").read_text(encoding="utf-8")


def test_skill_precedence_and_missing_template(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    task = adapter.load_tasks(package / "index.json")[0]
    with pytest.raises(ValueError, match="with-skill"):
        adapter.prepare_task(task, tmp_path / "missing-skill", "with-skill")
    for name in (task.id, "pdfplumber"):
        folder = package / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: public\n---\nsteps\n", encoding="utf-8")
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "skill-trial", "with-skill")
    assert prepared.skill_catalog[0]["path"] == f"skills/{task.id}/SKILL.md"
    assert (tmp_path / "skill-trial" / "skill" / "SKILL.md").read_bytes() == (package / "skills" / task.id / "SKILL.md").read_bytes()
    (package / "environment" / "Dockerfile").unlink()
    with pytest.raises(FileNotFoundError, match="Dockerfile"):
        adapter.prepare_task(task, tmp_path / "without-template", "no-skill")


def test_reject_private_visible_and_invalid_paths(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    task = adapter.load_tasks(package / "index.json")[0]
    private = package / task.source["row"]["source_path"] / "materials" / "inputs" / "groundtruth.txt"
    private.write_text("secret", encoding="utf-8")
    with pytest.raises(ValueError, match="疑似测试/真值"):
        adapter.prepare_task(task, tmp_path / "bad-materials", "no-skill")
    private.unlink()
    index = json.loads((package / "index.json").read_text(encoding="utf-8"))
    index["tasks"][0]["source_path"] = "../../escape"
    (package / "index.json").write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(ValueError, match="资源路径"):
        adapter.load_tasks(package / "index.json")


def _update_row(package, **values):
    path = package / "index.json"
    index = json.loads(path.read_text(encoding="utf-8"))
    index["tasks"][0].update(values)
    path.write_text(json.dumps(index), encoding="utf-8")


def _make_skill(package, name="candidate"):
    folder = package / "skills" / name
    (folder / "resources").mkdir(parents=True)
    (folder / "SKILL.md").write_text("steps", encoding="utf-8")
    (folder / "resources" / "helper.py").write_text("print('public')", encoding="utf-8")
    return folder


def test_expanded_identity_complete_candidate_and_frozen_hash(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    folder = _make_skill(package)
    full_hash, manifest = adapter._skill_manifest(folder)
    _update_row(package, id="expanded-01", original_task_id="PDFPlumber_gtb01",
                skill_id="candidate", skill_sha256=full_hash)
    task = adapter.load_tasks(package / "index.json")[0]
    assert task.id == "expanded-01" and task.metadata["original_task_id"] == "PDFPlumber_gtb01"
    assert task.metadata["skill_sha256"] == full_hash
    prepared = adapter.prepare_task(task, tmp_path / "paired", "with-skill")
    catalog = prepared.skill_catalog[0]
    assert catalog["name"] == catalog["skill_id"] == "candidate"
    assert catalog["sha256"] == full_hash != catalog["skill_md_sha256"]
    assert (prepared.task_dir / "skills/candidate/resources/helper.py").read_bytes() == (folder / "resources/helper.py").read_bytes()
    assert (prepared.task_dir / "skill/resources/helper.py").is_file()
    assert json.loads((prepared.task_dir / catalog["manifest_path"]).read_text())["entries"] == manifest
    control = adapter.prepare_task(task, tmp_path / "control", "no-skill")
    assert not control.skills_dir and not control.skill_catalog
    for name in ("input", "docs", "tools"):
        baseline_files = {p.relative_to(prepared.task_dir / name): p.read_bytes() for p in (prepared.task_dir / name).rglob("*") if p.is_file()}
        control_files = {p.relative_to(control.task_dir / name): p.read_bytes() for p in (control.task_dir / name).rglob("*") if p.is_file()}
        assert baseline_files == control_files
    (folder / "resources/helper.py").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="发生变化"):
        adapter.prepare_task(task, tmp_path / "mutated", "with-skill")
    with pytest.raises(ValueError, match="skill_sha256"):
        adapter.load_tasks(package / "index.json")


@pytest.mark.parametrize("value", ["../escape", "bad/name", "", "C:drive"])
def test_reject_unsafe_skill_id(package, value):
    _update_row(package, skill_id=value)
    with pytest.raises(ValueError, match="skill_id"):
        adapter.load_tasks(package / "index.json")


class FakeDocker:
    def __init__(self):
        from types import SimpleNamespace
        self.executor = SimpleNamespace(registry=None)
        self.uploads = []
        self.commands = []

    async def execute(self, argv, *, cwd=None, timeout=60):
        self.commands.append(argv)
        if argv[:2] == ["python", "-c"]:
            return CommandResult(0, '{"exists": false, "files": []}', "")
        return CommandResult(0, "", "")

    async def upload(self, source, destination):
        self.uploads.append((Path(source), destination))

    async def download(self, source, destination, *, directory=False):
        if source == "/logs/verifier/reward.txt":
            Path(destination).write_text("1\n", encoding="utf-8")
        elif source == "/logs/verifier/ctrf.json":
            Path(destination).write_text('{"results":{"summary":{"tests":1,"passed":1,"failed":0}}}', encoding="utf-8")
        elif source == "/logs/verifier/benchmark_result.jsonl":
            Path(destination).write_text('{"Process": true, "Result": true}\n', encoding="utf-8")
        else:
            raise AssertionError(source)


def test_setup_then_evaluate_only_late_uploads_private_data(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")
    environment = FakeDocker()
    context = TrialContext(task, prepared, environment, tmp_path / "results", "no-skill", 0)
    asyncio.run(adapter.setup_environment(context))
    assert [destination for _, destination in environment.uploads] == ["/workspace"]
    assert environment.executor.registry.allowed == frozenset()
    score = asyncio.run(adapter.evaluate(context, None))
    assert score.reward == 1
    assert [destination for _, destination in environment.uploads] == [
        "/workspace", "/workspace/tests", "/workspace/data/groundtruth"]
    assert ["bash", "/workspace/tests/test.sh"] in environment.commands
    assert (context.output_dir / "verifier" / "result.json").exists()
    assert (context.output_dir / "verifier" / "benchmark_result.jsonl").exists()


@pytest.mark.parametrize("raw, error", [
    ("", ValueError), ("not-json", ValueError),
    ('{"Process": "false", "Result": false}', ValueError),
    ('{"Process": false, "Result": true}', ValueError),
    ('{"Process": true, "Result": false, "comments": "Reference file not found: /private/gt"}', RuntimeError),
    ('{"Process": true, "Result": false, "comments": "pypdf unavailable for exact PDF comparison: missing"}', RuntimeError),
])
def test_raw_verifier_rejects_invalid_and_infrastructure(tmp_path, raw, error):
    path = tmp_path / "benchmark_result.jsonl"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(error):
        adapter._read_benchmark_result(path)


def test_setup_exposes_only_frozen_candidate_resources(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    _make_skill(package)
    _make_skill(package, "unrelated")
    _update_row(package, skill_id="candidate")
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "with-skill")
    environment = FakeDocker()
    context = TrialContext(task, prepared, environment, tmp_path / "results", "with-skill", 0)
    asyncio.run(adapter.setup_environment(context))
    registry = environment.executor.registry
    assert registry.allowed == frozenset({"candidate"})
    assert registry.load_resource("candidate", "resources/helper.py") == "print('public')"
    (prepared.skills_dir / "candidate/resources/helper.py").write_text("mutated", encoding="utf-8")
    assert registry.load_resource("candidate", "resources/helper.py") == "print('public')"
    with pytest.raises(ValueError, match="unexposed"):
        registry.load_skill("unrelated")


def test_missing_agent_output_remains_valid_zero(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    _update_row(package, id="expanded", original_task_id="PDFPlumber_gtb01")
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")
    patched_ids = []
    monkeypatch.setattr(adapter, "_verifier_compatibility_copy", lambda tests, destination, task_id: patched_ids.append(task_id))

    class MissingOutputDocker(FakeDocker):
        async def download(self, source, destination, *, directory=False):
            values = {
                "reward.txt": "0\n",
                "ctrf.json": '{"results":{"summary":{"tests":1,"passed":0,"failed":1}}}',
                "benchmark_result.jsonl": '{"Process":false,"Result":false,"comments":"Output file not found: /workspace/output/result"}\n',
            }
            Path(destination).write_text(values[Path(source).name], encoding="utf-8")

    context = TrialContext(task, prepared, MissingOutputDocker(), tmp_path / "results", "no-skill", 0)
    score = asyncio.run(adapter.evaluate(context, None))
    assert score.reward == 0 and patched_ids == ["PDFPlumber_gtb01"]
    assert (context.output_dir / "verifier/stderr.txt").exists()


@pytest.mark.parametrize("failure", ["missing", "malformed", "exit", "timeout"])
def test_verifier_failure_preserves_logs(package, tmp_path, monkeypatch, failure):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")

    class BrokenDocker(FakeDocker):
        async def execute(self, argv, **kwargs):
            if argv[0] == "bash":
                return CommandResult(1 if failure == "exit" else 0, "raw stdout", "raw stderr", timed_out=failure == "timeout")
            if failure == "missing" and argv == ["test", "-f", "/logs/verifier/benchmark_result.jsonl"]:
                return CommandResult(1, "", "")
            return await super().execute(argv, **kwargs)

        async def download(self, source, destination, **kwargs):
            if failure == "malformed" and source.endswith("benchmark_result.jsonl"):
                Path(destination).write_text("broken JSONL", encoding="utf-8")
            else:
                await super().download(source, destination, **kwargs)

    context = TrialContext(task, prepared, BrokenDocker(), tmp_path / "results", "no-skill", 0)
    with pytest.raises((ValueError, RuntimeError, TimeoutError)):
        asyncio.run(adapter.evaluate(context, None))
    assert (context.output_dir / "verifier/stderr.txt").read_text() == "raw stderr"
    assert (context.output_dir / "verifier/stdout.txt").read_text() == "raw stdout"
    if failure != "missing":
        assert (context.output_dir / "verifier/benchmark_result.jsonl").exists()


def _generated_config(package, *, mode="single_file", reference="groundtruth/generated/output.gif", declared=None):
    row = json.loads((package / "index.json").read_text())["tasks"][0]
    path = package / row["task_toml_path"]
    declaration = '' if declared is None else f'groundtruth_dir = "{declared}"'
    config = path.read_text().replace('groundtruth_dir = "context/groundtruth"', declaration)
    config += f'\n[evaluation]\nreference_mode = "{mode}"\nreference_relpath = "{reference}"\n'
    path.write_text(config, encoding="utf-8")
    return package / row["evaluation_path"]


@pytest.mark.parametrize("mode, reference, declared", [
    ("single_file", "groundtruth/generated/output.gif", None),
    ("single_file", "groundtruth/input_audio.wav", None),
    ("directory", "groundtruth/generated", None),
    ("none", "", None),
    ("single_file", "groundtruth/generated/output.gif", "context/groundtruth"),
    ("directory", "groundtruth/generated", "context/groundtruth"),
    ("single_file", "groundtruth/input_audio.wav", "groundtruth"),
])
def test_generated_layout_late_staging(package, tmp_path, monkeypatch, mode, reference, declared):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    evaluation = _generated_config(package, mode=mode, reference=reference, declared=declared)
    truth = evaluation / (declared or "groundtruth")
    if mode != "none":
        asset = truth / reference[len("groundtruth/"):]
        if mode == "directory":
            asset.mkdir(parents=True)
            asset = asset / "reference.txt"
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_bytes(b"hidden generated reference")
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")
    assert not (prepared.task_dir / "groundtruth").exists()
    assert not (prepared.task_dir / "data").exists()

    class InspectDocker(FakeDocker):
        async def upload(self, source, destination):
            if destination == "/workspace/data/groundtruth":
                assert Path(source) == truth
                assert (Path(source) / asset.relative_to(truth)).read_bytes() == b"hidden generated reference"
            await super().upload(source, destination)

    environment = InspectDocker()
    context = TrialContext(task, prepared, environment, tmp_path / "results", "no-skill", 0)
    asyncio.run(adapter.setup_environment(context))
    assert len(environment.uploads) == 1
    assert asyncio.run(adapter.evaluate(context, None)).reward == 1
    expected = ["/workspace", "/workspace/tests"]
    if mode != "none":
        expected.append("/workspace/data/groundtruth")
    assert [destination for _, destination in environment.uploads] == expected
    if mode == "none":
        assert not any(command[0] == "mkdir" and "/workspace/data/groundtruth" in command for command in environment.commands)


@pytest.mark.parametrize("declared", [None, "context/groundtruth"])
def test_missing_generated_truth_fails_before_verifier_upload(package, tmp_path, monkeypatch, declared):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    evaluation = _generated_config(package, declared=declared)
    if declared:
        # An alternate undeclared reference must never satisfy a missing asset.
        alternate = evaluation / "groundtruth/generated/output.gif"
        alternate.parent.mkdir(parents=True)
        alternate.write_bytes(b"wrong source")
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")
    environment = FakeDocker()
    context = TrialContext(task, prepared, environment, tmp_path / "results", "no-skill", 0)
    with pytest.raises(FileNotFoundError):
        asyncio.run(adapter.evaluate(context, None))
    assert environment.uploads == [] and environment.commands == []


@pytest.mark.parametrize("declared", [None, "context/groundtruth"])
@pytest.mark.parametrize("mode, reference", [
    ("single_file", "../groundtruth/escape"),
    ("single_file", "groundtruth/../../escape"),
    ("single_file", "/groundtruth/escape"),
    ("single_file", "C:/groundtruth/escape"),
    ("single_file", "context/input/public.pdf"),
    ("single_file", ""),
    ("none", "groundtruth/secret"),
    ("unknown", "groundtruth/secret"),
])
def test_generated_truth_rejects_unsafe_declarations(package, mode, reference, declared):
    _generated_config(package, mode=mode, reference=reference, declared=declared)
    with pytest.raises(ValueError):
        adapter.load_tasks(package / "index.json")


def test_generated_truth_rejects_links(package, tmp_path):
    evaluation = _generated_config(package)
    target = tmp_path / "outside"
    target.mkdir()
    try:
        (evaluation / "groundtruth").symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    with pytest.raises(ValueError, match="链接"):
        adapter.load_tasks(package / "index.json")


@pytest.mark.parametrize("hidden", ["/workspace/tests", "/workspace/data/groundtruth", "/workspace/data"])
def test_verifier_rejects_agent_created_links(package, tmp_path, monkeypatch, hidden):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")

    class LinkDocker(FakeDocker):
        async def execute(self, argv, **kwargs):
            if argv[0] == "test" and hidden in argv and "-L" in argv:
                return CommandResult(1, "", "")
            return await super().execute(argv, **kwargs)

    environment = LinkDocker()
    context = TrialContext(task, prepared, environment, tmp_path / "results", "no-skill", 0)
    with pytest.raises(ValueError, match="agent 阶段"):
        asyncio.run(adapter.evaluate(context, None))
    assert environment.uploads == []


def test_reject_inconsistent_official_results(package, tmp_path, monkeypatch):
    monkeypatch.setattr("environment.tasks.prepare_container_task", lambda path: path)
    monkeypatch.setattr("environment.DockerEnvironment", FakeDocker)
    task = adapter.load_tasks(package / "index.json")[0]
    prepared = adapter.prepare_task(task, tmp_path / "trial", "no-skill")

    class InconsistentDocker(FakeDocker):
        async def download(self, source, destination, *, directory=False):
            if source == "/logs/verifier/reward.txt":
                Path(destination).write_text("0\n", encoding="utf-8")
            else:
                await super().download(source, destination, directory=directory)

    context = TrialContext(task, prepared, InconsistentDocker(), tmp_path / "results", "no-skill", 0)
    with pytest.raises(ValueError, match="不一致"):
        asyncio.run(adapter.evaluate(context, None))


@pytest.mark.parametrize("failure", [None, "hash", "path", "download"])
def test_generated_output_export_binary_paths_and_failure(tmp_path, failure):
    from types import SimpleNamespace
    payload = bytes(range(256)) + b"\x00\xffPNG\r\n"
    name = "nested folder/image.bin"

    class OutputDocker:
        async def execute(self, argv, **kwargs):
            inventory = {"exists": True, "files": [{"path": "../escape" if failure == "path" else name,
                         "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}]}
            return CommandResult(0, json.dumps(inventory), "")

        async def download(self, source, destination, *, directory=False):
            assert source == "/workspace/output" and directory
            if failure == "download":
                raise OSError("copy failed")
            target = Path(destination) / name
            target.parent.mkdir(parents=True)
            target.write_bytes(b"corrupt" if failure == "hash" else payload)

    context = SimpleNamespace(environment=OutputDocker(), output_dir=tmp_path / "trial")
    if failure:
        with pytest.raises((ValueError, OSError)):
            asyncio.run(adapter._export_generated_output(context))
    else:
        result = asyncio.run(adapter._export_generated_output(context))
        assert result["status"] == "complete" and result["total_bytes"] == len(payload)
        assert (context.output_dir / "generated-output" / name).read_bytes() == payload
    manifest = json.loads((context.output_dir / "generated-output-manifest.json").read_text())
    assert manifest["status"] == ("error" if failure else "complete")
    if failure:
        assert manifest["error"]
