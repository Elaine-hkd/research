"""SkillGenBench task adapter; verifier resources are staged only after the agent stops.

The upstream release does not ship container images. A dataset package must supply an
explicit Dockerfile template under environment/Dockerfile (or name a package-relative
file in dataset.json's dockerfile_template). This adapter never guesses an image.
"""

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import tomllib

import yaml

from datasets.package import read_package_index, resource_path
from evaluation.contracts import AgentResult, PreparedTask, Score, Task, TrialContext
from utils.json_io import write_json


TASK_FORMAT = "research-skillgenbench-v1"
CONTAINER_ROOT = "/workspace"
_PRIVATE = re.compile(r"(^|[._-])(test|tests|verifier|verification|groundtruth|ground_truth|answer|answers|solution|oracle)([._-]|$)", re.I)
_PDF_VERIFIER_SHA256 = {
    "PDFPlumber_gtb01": "d2e0f7a98d72f12b5f890c9060ce3ece3c6cdf3967263a5050637db50241484a",
    "PDFPlumber_gtb02": "e7690f5ef22d2e2d1de84350f17ad753be818c6996f135d38780c19dd9b5c322",
}


def _verifier_compatibility_copy(tests: Path, destination: Path, task_id: str) -> str | None:
    """Repair the two pinned upstream PDF scripts' invalid literal control bytes."""
    shutil.copytree(tests, destination)
    script = destination / "test_script.py"
    expected = _PDF_VERIFIER_SHA256.get(task_id)
    if expected is None or not script.is_file():
        return None
    raw = script.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"官方校验脚本版本与已审核的兼容补丁不匹配：{script}")
    patched = raw.replace(b'"' + bytes([1]) + b'"', b'"\\x01"')
    patched = patched.replace(b'"' + bytes([0, 0]) + b'"', b'"\\x00\\x00"')
    patched = patched.replace(b'"' + bytes([0]) + b'"', b'"\\x00"')
    if patched == raw or bytes([0]) in patched:
        raise ValueError(f"无法安全修补官方校验脚本：{script}")
    compile(patched, str(script), "exec")
    script.write_bytes(patched)
    return "pinned-pdfplumber-python-literal-control-bytes"


def _resource(root: Path, value: str, label: str, *, exists: bool = True) -> Path:
    if not isinstance(value, str):
        raise ValueError(f"{label} 缺少包内相对路径")
    return resource_path(root, value, must_exist=exists)


def _tree_safe(directory: Path) -> None:
    if directory.is_symlink() or directory.is_junction() or not directory.is_dir():
        raise ValueError(f"资源必须是无链接目录：{directory}")
    for path in directory.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"资源目录不允许链接：{path}")


def _groundtruth(evaluation: Path, config: dict, *, must_exist: bool) -> Path | None:
    """Resolve legacy and generated layouts without exposing or inventing references.

    Generated references use a groundtruth/ prefix naming the verifier mount;
    an explicit context.groundtruth_dir determines its package source directory.
    Unchanged wrappers consume its contents at /workspace/data/groundtruth.
    Loading validates the declaration even when private assets are not downloaded.
    Evaluation requires every declared reference to exist.
    """
    context = config.get("context", {})
    grading = config.get("evaluation", {})
    if not isinstance(context, dict) or not isinstance(grading, dict):
        raise ValueError("task.toml 的 context/evaluation 必须为表")
    declared = context.get("groundtruth_dir")
    if declared is not None and (not isinstance(declared, str) or declared not in {"context/groundtruth", "groundtruth"}):
        raise ValueError("未支持的官方 groundtruth 路径")
    mode = grading.get("reference_mode")
    reference = grading.get("reference_relpath", "")
    if mode is not None:
        if mode == "none":
            if reference != "" or declared is not None:
                raise ValueError("无真值任务不能声明 groundtruth 路径")
            return None
        if not isinstance(mode, str) or mode not in {"single_file", "directory"}:
            raise ValueError("未支持的官方 reference_mode")
        if not isinstance(reference, str) or not reference.startswith("groundtruth/") or "\\" in reference:
            raise ValueError("官方 reference_relpath 必须位于 groundtruth/ 内且使用 / 分隔")
        # Validate the original spelling before mapping the mount prefix, so a
        # declared legacy directory cannot normalize away traversal components.
        _resource(evaluation, reference, "reference_relpath", exists=False)
        declared = declared or "groundtruth"
        reference_path = _resource(
            evaluation, declared + "/" + reference[len("groundtruth/"):],
            "reference_relpath", exists=must_exist,
        )
        if must_exist and (not reference_path.is_file() if mode == "single_file" else not reference_path.is_dir()):
            raise ValueError(f"官方 reference_mode 与资源类型不一致：{reference_path}")
    if declared is None:
        raise ValueError("缺少官方 groundtruth/reference_mode 声明")
    truth = _resource(evaluation, declared, "groundtruth_dir", exists=must_exist)
    if must_exist or truth.exists():
        _tree_safe(truth)
    return truth


def _task_config(path: Path) -> dict:
    config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError(f"task.toml 必须为表：{path}")
    return config


def _timeout(config: dict) -> float:
    agent = config.get("agent", {})
    if not isinstance(agent, dict):
        raise ValueError("task.toml 的 agent 必须为表")
    timeout = agent.get("timeout_sec", 900)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("task.toml 的 agent.timeout_sec 必须为有限正数")
    # Paired execution uses the same fixed budget, independent of upstream defaults.
    return 1800.0


def _identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value) or value in {".", ".."}:
        raise ValueError(f"{label} 必须是安全目录名")
    return value


def _skill_manifest(directory: Path) -> tuple[str, list[dict]]:
    """Hash the whole candidate tree with portable paths and exact file bytes."""
    _tree_safe(directory)
    manifest = []
    for path in sorted(directory.rglob("*"), key=lambda item: item.relative_to(directory).as_posix()):
        entry = {"path": path.relative_to(directory).as_posix(), "type": "directory" if path.is_dir() else "file"}
        if path.is_file():
            raw = path.read_bytes()
            entry.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        elif not path.is_dir():
            raise ValueError(f"技能资源必须是普通文件或目录：{path}")
        manifest.append(entry)
    encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest(), manifest


def _candidate(root: Path, row: dict) -> tuple[str | None, str | None]:
    names = [row["skill_id"]] if row.get("skill_id") is not None else [row["id"], row["repo_slug"]]
    for name in names:
        directory = _resource(root, f"skills/{_identifier(name, 'skill_id')}", "skill directory", exists=False)
        if (directory / "SKILL.md").is_file():
            return name, _skill_manifest(directory)[0]
    return None, None


def load_tasks(index: Path, task_ids: list[str] | None = None) -> list[Task]:
    package = read_package_index(index, task_format=TASK_FORMAT)
    by_id = {row["id"]: row for row in package.index["tasks"]}
    if task_ids is None:
        selected = list(by_id)
    else:
        if not isinstance(task_ids, (list, tuple)) or len(set(map(str, task_ids))) != len(task_ids):
            raise ValueError("task_ids 必须是无重复的任务 ID 列表")
        selected = list(task_ids)
    if any(not isinstance(item, str) or item not in by_id for item in selected):
        raise ValueError("task_ids 包含未知或无效任务 ID")
    tasks = []
    for task_id in selected:
        row = by_id[task_id]
        source = _resource(package.root, row.get("source_path"), "source_path", exists=False)
        evaluation = _resource(package.root, row.get("evaluation_path"), "evaluation_path", exists=False)
        instruction_file = _resource(package.root, row.get("instruction_path"), "instruction_path")
        task_file = _resource(package.root, row.get("task_toml_path"), "task_toml_path")
        if not instruction_file.is_relative_to(evaluation) or not task_file.is_relative_to(evaluation):
            raise ValueError(f"任务指令和配置必须位于独立评分目录内：{task_id}")
        if source.is_relative_to(evaluation) or evaluation.is_relative_to(source):
            raise ValueError(f"评分目录不能与可见素材目录重叠：{task_id}")
        instruction = instruction_file.read_text(encoding="utf-8-sig").strip()
        if not instruction:
            raise ValueError(f"空的任务指令：{task_id}")
        config = _task_config(task_file)
        validation = config.get("validation", {})
        if not isinstance(validation, dict) or validation.get("runner") != "tests/test.sh" or validation.get("tests_dir") != "tests":
            raise ValueError(f"未支持的官方测试入口：{task_id}")
        _groundtruth(evaluation, config, must_exist=False)
        runtime = config.get("runtime", {})
        if not isinstance(runtime, dict) or runtime.get("docker_image") != "light" or runtime.get("needs_reference_repo") is not False:
            raise ValueError(f"需要独立镜像/仓库的任务尚不支持：{task_id}")
        if row.get("docker_image") != "light" or row.get("repo_checkout_available") is not False:
            raise ValueError(f"任务索引的运行时前提不匹配：{task_id}")
        repo_slug = row.get("repo_slug")
        if not isinstance(repo_slug, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", repo_slug) or repo_slug in {".", ".."}:
            raise ValueError(f"repo_slug 必须是安全目录名：{task_id}")
        original_task_id = _identifier(row.get("original_task_id", task_id), "original_task_id")
        if row.get("skill_id") is not None:
            _identifier(row["skill_id"], "skill_id")
        expected_hash = row.get("skill_sha256")
        if expected_hash is not None and (not isinstance(expected_hash, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected_hash)):
            raise ValueError("skill_sha256 必须是完整目录清单的 SHA-256")
        skill_id, skill_hash = _candidate(package.root, row)
        if expected_hash is not None and (skill_hash is None or expected_hash.lower() != skill_hash):
            raise ValueError("skill_sha256 与候选技能目录不匹配")
        tasks.append(Task(
            id=task_id, instruction=instruction, agent_timeout_sec=_timeout(config),
            metadata={"original_task_id": original_task_id, "repo_slug": repo_slug,
                      "skill_id": skill_id or row.get("skill_id"), "skill_sha256": skill_hash,
                      "docker_image": row.get("docker_image"),
                      "source": row.get("source"), "skill_scope": row.get("skill_scope")},
            source={"index": str(package.index_path), "row": row,
                    "index_sha256": package.index_sha256, "dataset_sha256": package.dataset_sha256,
                    "skill_id": skill_id, "skill_sha256": skill_hash,
                    "instruction_sha256": hashlib.sha256(instruction_file.read_bytes()).hexdigest(),
                    "task_toml_sha256": hashlib.sha256(task_file.read_bytes()).hexdigest()},
        ))
    return tasks


def _copy_public_tree(original: Path, target: Path, *, replace: bool = False) -> None:
    if not original.exists():
        return
    _tree_safe(original)
    for path in original.rglob("*"):
        if any(_PRIVATE.search(part) for part in path.relative_to(original).parts):
            raise ValueError(f"可见素材含疑似测试/真值路径：{path}")
        relative = path.relative_to(original)
        staged = target / relative
        if path.is_dir():
            if staged.exists() and not staged.is_dir():
                raise ValueError(f"可见素材目标发生类型冲突：{relative}")
            staged.mkdir(parents=True, exist_ok=True)
        else:
            if staged.exists() and (not replace or not staged.is_file()):
                raise ValueError(f"可见素材目标发生同名冲突：{relative}")
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, staged)


def _copy_visible(source: Path, evaluation: Path, destination: Path, root: Path) -> None:
    """Select public sources; official evaluation inputs override source duplicates."""
    _tree_safe(source)
    shared = source.parent.parent / "shared" / "materials"
    if not shared.is_relative_to(root):
        raise ValueError("共享素材路径超出数据包")
    shared = resource_path(root, shared.relative_to(root).as_posix(), must_exist=False)
    for original, target, replace in (
        (shared / "docs", "docs", False),
        (shared / "tools", "tools", False),
        (source / "materials" / "inputs", "input", False),
        (source / "materials" / "docs", "docs", True),
        (source / "materials" / "tools", "tools", False),
        (evaluation / "context" / "input", "input", True),
        (evaluation / "context" / "docs", "docs", True),
    ):
        target_dir = destination / target
        target_dir.mkdir(exist_ok=True)
        _copy_public_tree(original, target_dir, replace=replace)
    (destination / "output").mkdir(exist_ok=True)


def prepare_task(task: Task, destination: Path, condition: str) -> PreparedTask:
    if condition not in {"no-skill", "with-skill"}:
        raise ValueError(f"不支持的实验条件：{condition}")
    package = read_package_index(Path(task.source["index"]), task_format=TASK_FORMAT)
    if (package.index_sha256 != task.source["index_sha256"]
            or package.dataset_sha256 != task.source["dataset_sha256"]):
        raise ValueError("计划生成后，数据集描述或索引发生变化")
    row = task.source["row"]
    instruction = _resource(package.root, row["instruction_path"], "instruction_path")
    toml_path = _resource(package.root, row["task_toml_path"], "task_toml_path")
    if (hashlib.sha256(instruction.read_bytes()).hexdigest() != task.source["instruction_sha256"]
            or hashlib.sha256(toml_path.read_bytes()).hexdigest() != task.source["task_toml_sha256"]):
        raise ValueError("计划生成后，任务指令或配置发生变化")
    source = _resource(package.root, row["source_path"], "source_path")
    evaluation = _resource(package.root, row["evaluation_path"], "evaluation_path")
    if not source.is_dir() or not evaluation.is_dir():
        raise ValueError("任务素材或评分目录未下载")
    template_name = package.metadata.get("dockerfile_template", "environment/Dockerfile")
    template = _resource(package.root, template_name, "dockerfile_template")
    if not template.is_file():
        raise ValueError(f"SkillGenBench 未附 Dockerfile；请提供有效的包内模板：{template}")
    if destination.is_symlink() or destination.is_junction():
        raise ValueError(f"任务目标目录不允许链接：{destination}")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError(f"任务目标目录必须为空：{destination}")
    _tree_safe(source)
    skill_source = None
    skill_name = None
    if condition == "with-skill":
        skill_name, current_hash = _candidate(package.root, row)
        if skill_name is None:
            raise ValueError("with-skill 需要 skills/<skill_id 或 task_id 或 repo_slug>/SKILL.md")
        if (skill_name, current_hash) != (task.source.get("skill_id"), task.source.get("skill_sha256")):
            raise ValueError("计划生成后，候选技能目录发生变化；请重新生成计划")
        expected = row.get("skill_sha256")
        if expected is not None and current_hash != expected.lower():
            raise ValueError("skill_sha256 与候选技能目录不匹配")
        skill_source = _resource(package.root, f"skills/{skill_name}", "skill directory")
    destination.mkdir(parents=True, exist_ok=True)
    _copy_visible(source, evaluation, destination, package.root)
    dockerfile = destination / "environment" / "Dockerfile"
    dockerfile.parent.mkdir()
    shutil.copy2(template, dockerfile)
    from environment.tasks import prepare_container_task
    prepare_container_task(destination)
    skills_dir = None
    catalog = []
    if skill_source is not None:
        skills_dir = destination / "skills"
        target_dir = skills_dir / skill_name
        shutil.copytree(skill_source, target_dir)
        full_hash, manifest = _skill_manifest(target_dir)
        if full_hash != task.source["skill_sha256"]:
            raise ValueError("复制过程中候选技能发生变化")
        shutil.copytree(target_dir, destination / "skill")
        target = target_dir / "SKILL.md"
        write_json(destination / "skill_manifest.json", {"skill_id": skill_name, "sha256": full_hash, "entries": manifest})
        content = target.read_text(encoding="utf-8-sig")
        meta = yaml.safe_load(content.split("---", 2)[1]) if content.startswith("---\n") and content.count("---") >= 2 else {}
        if not isinstance(meta, dict):
            meta = {}
        catalog = [{"name": skill_name, "skill_id": skill_name,
                    "description": str(meta.get("description") or "SkillGenBench skill"),
                    "path": f"skills/{skill_name}/SKILL.md", "manifest_path": "skill_manifest.json",
                    "sha256": full_hash, "skill_sha256": full_hash,
                    "skill_md_sha256": hashlib.sha256(target.read_bytes()).hexdigest()}]
    header = yaml.safe_dump({"schema_version": "1.3", "metadata": {"author_name": "SkillGenBench"},
                             "agent": {"timeout_sec": task.agent_timeout_sec},
                             "sandbox": {"os": "linux", "network_mode": "public", "cpus": 1,
                                         "memory_mb": 4096, "storage_mb": 10240, "gpus": 0}},
                            sort_keys=False)
    (destination / "task.md").write_text(f"---\n{header}---\n\n{task.instruction}\n", encoding="utf-8")
    return PreparedTask(destination, skills_dir, catalog)


def create_environment(task_dir: Path, *, output_dir: Path, **options):
    from environment import DockerEnvironment
    if not (task_dir / "environment" / "Dockerfile").is_file():
        raise ValueError("SkillGenBench 需要预先配置 Dockerfile 模板，官方不提供镜像")
    sandbox = options.pop("sandbox", "docker")
    if sandbox != "docker":
        raise ValueError("SkillGenBench 仅支持 docker sandbox")
    return DockerEnvironment(task_dir, output_dir=output_dir, workdir=CONTAINER_ROOT,
                             cleanup_volumes=True, **options)


async def _run(context: TrialContext, argv: list[str], *, cwd: str = CONTAINER_ROOT, timeout: float = 60):
    result = await context.environment.execute(argv, cwd=cwd, timeout=timeout)
    if result.timed_out:
        raise TimeoutError(f"容器操作超时：{argv[0]}")
    if not result.success:
        raise RuntimeError(f"容器操作失败：{argv[0]}：{result.stderr[-1000:]}")
    return result


async def setup_environment(context: TrialContext) -> None:
    from environment import DockerEnvironment
    if not isinstance(context.environment, DockerEnvironment):
        raise TypeError("SkillGenBench 任务仅支持 DockerEnvironment；需要包内 Dockerfile 模板")
    if context.condition == "with-skill" and (not context.prepared.skills_dir or not context.prepared.skill_catalog):
        raise ValueError("with-skill 未提供外部技能")
    if context.condition == "no-skill" and (context.prepared.skills_dir or context.prepared.skill_catalog):
        raise ValueError("no-skill 不允许技能")
    if context.condition not in {"no-skill", "with-skill"}:
        raise ValueError("未知实验条件")
    for item in context.prepared.skill_catalog:
        snapshot_hash, _ = _skill_manifest(context.prepared.task_dir / "skills" / item["skill_id"])
        if snapshot_hash != item["skill_sha256"]:
            raise ValueError("准备后的技能快照发生变化")
    from tools.local_registry import FrozenSkillRegistry
    context.environment.executor.registry = FrozenSkillRegistry(
        context.prepared.task_dir / "skills",
        allowed_skills=[item["name"] for item in context.prepared.skill_catalog],
    )
    await context.environment.upload(context.prepared.task_dir, CONTAINER_ROOT)
    await _run(context, ["test", "-f", f"{CONTAINER_ROOT}/task.md"])
    if context.condition == "no-skill":
        for hidden in (f"{CONTAINER_ROOT}/skills", f"{CONTAINER_ROOT}/skill"):
            result = await context.environment.execute(["test", "!", "-e", hidden])
            if result.timed_out or not result.success:
                raise ValueError(f"no-skill 镜像内存在技能或检查超时：{hidden}")
    else:
        await _run(context, ["test", "-f", f"{CONTAINER_ROOT}/skill/SKILL.md"])


def _read_benchmark_result(path: Path) -> dict:
    """Validate raw upstream outcomes; missing output is an ordinary task failure."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        if not lines:
            raise ValueError("empty JSONL")
        rows = [json.loads(line) for line in lines]
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("Process")) is not bool
                    or type(row.get("Result")) is not bool
                    or not isinstance(row.get("comments", ""), str)):
                raise ValueError("invalid Process/Result/comments schema")
            if row["Result"] and not row["Process"]:
                raise ValueError("Result=true requires Process=true")
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"官方 benchmark_result.jsonl 无效：{exc}") from exc
    result = rows[-1]
    comments = result.get("comments", "")
    # Audited upstream messages for absent private reference/dependencies. Do not
    # classify Process=false itself: upstream uses it for missing agent output.
    infrastructure = comments.startswith(("Reference file not found:", "Reference directory not found:",
                                           "Invalid oracle JSON:", "Oracle JSON must be an object"))
    infrastructure |= bool(re.search(r"(?:Pillow|pypdf|MoviePy|NumPy|Image similarity comparison) unavailable", comments))
    if infrastructure:
        raise RuntimeError(f"官方校验基础设施错误：{comments}")
    return result


async def _export_generated_output(context: TrialContext) -> dict:
    """Preserve exact binary outputs before the verifier or container cleanup."""
    manifest_path = context.output_dir / "generated-output-manifest.json"
    manifest = {"source": "/workspace/output", "phase": "before-verifier", "status": "exporting", "files": []}
    context.output_dir.mkdir(parents=True, exist_ok=True)
    write_json(manifest_path, manifest)
    try:
        # Hash remotely before transfer, rejecting links and special files. Docker
        # download(directory=True) uses compose cp, preserving arbitrary bytes.
        script = '''import hashlib,json,os,stat
from pathlib import Path
root=Path('/workspace/output')
files=[]
if root.is_symlink(): raise ValueError('output root is a symlink')
if root.exists():
 if not root.is_dir(): raise ValueError('output root is not a directory')
 for base,dirs,names in os.walk(root,followlinks=False):
  for name in dirs+names:
   p=Path(base)/name
   mode=p.lstat().st_mode
   if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)): raise ValueError('unsafe output entry: '+str(p))
  for name in names:
   p=Path(base)/name
   digest=hashlib.sha256()
   with p.open('rb') as f:
    for chunk in iter(lambda:f.read(1048576),b''): digest.update(chunk)
   files.append({'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':digest.hexdigest()})
print(json.dumps({'exists':root.exists(),'files':sorted(files,key=lambda x:x['path'])}))
'''
        remote = await _run(context, ["python", "-c", script], timeout=120)
        inventory = json.loads(remote.stdout)
        files = inventory["files"]
        for item in files:
            path = item["path"]
            if (not isinstance(path, str) or "\\" in path or ":" in path
                    or path.startswith("/") or any(p in {"", ".", ".."} for p in path.split("/"))):
                raise ValueError(f"unsafe exported output path: {path}")
        destination = context.output_dir / "generated-output"
        if destination.exists():
            raise FileExistsError(f"output export destination already exists: {destination}")
        destination.mkdir()
        if inventory["exists"]:
            await context.environment.download("/workspace/output", destination, directory=True)
        _tree_safe(destination)
        local_files = sorted(p.relative_to(destination).as_posix() for p in destination.rglob("*") if p.is_file())
        if local_files != sorted(item["path"] for item in files):
            raise ValueError("exported output file list differs from container inventory")
        for item in files:
            local = destination / item["path"]
            digest = hashlib.sha256()
            with local.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1048576), b""):
                    digest.update(chunk)
            if local.stat().st_size != item["bytes"] or digest.hexdigest() != item["sha256"]:
                raise ValueError(f"exported output hash differs: {item['path']}")
        manifest.update(status="complete", source_exists=inventory["exists"], files=files,
                        total_bytes=sum(item["bytes"] for item in files))
    except Exception as exc:
        manifest.update(status="error", error_type=type(exc).__name__, error=str(exc))
        write_json(manifest_path, manifest)
        raise
    write_json(manifest_path, manifest)
    return manifest


async def evaluate(context: TrialContext, agent: AgentResult) -> Score:
    """Run the task's own tests/test.sh after agent execution, parse reward.txt."""
    from environment import DockerEnvironment
    if not isinstance(context.environment, DockerEnvironment):
        raise TypeError("SkillGenBench 官方 Bash 测试需要 DockerEnvironment")
    package = read_package_index(Path(context.task.source["index"]), task_format=TASK_FORMAT)
    row = context.task.source["row"]
    evaluation = _resource(package.root, row["evaluation_path"], "evaluation_path")
    config = _task_config(_resource(package.root, row["task_toml_path"], "task_toml_path"))
    tests = _resource(package.root, f"{row['evaluation_path']}/{config['validation']['tests_dir']}", "tests_dir")
    _tree_safe(tests)
    script = tests / "test.sh"
    if not script.is_file() or script.is_symlink():
        raise FileNotFoundError(f"缺少官方逐题测试脚本：{script}")
    truth = _groundtruth(evaluation, config, must_exist=True)
    output_export = await _export_generated_output(context)
    # Hidden material is absent throughout agent execution; never overwrite a preexisting path.
    parent = await context.environment.execute(["test", "!", "-L", "/workspace/data"])
    if parent.timed_out or not parent.success:
        raise ValueError("agent 阶段容器内评分材料父目录为链接：/workspace/data")
    for hidden in ("/workspace/tests", "/workspace/data/groundtruth"):
        result = await context.environment.execute(["test", "!", "-e", hidden, "-a", "!", "-L", hidden])
        if result.timed_out or not result.success:
            raise ValueError(f"agent 阶段容器内已有评分材料：{hidden}")
    for artifact in ("reward.txt", "ctrf.json", "benchmark_result.jsonl"):
        result = await context.environment.execute(["test", "!", "-e", f"/logs/verifier/{artifact}"])
        if result.timed_out or not result.success:
            raise ValueError(f"agent 阶段容器内已有评分结果：{artifact}")
    directories = ["/workspace/tests", "/logs/verifier"]
    if truth is not None:
        directories.append("/workspace/data/groundtruth")
    await _run(context, ["mkdir", "-p", *directories])
    with tempfile.TemporaryDirectory(prefix="skillgenbench-verifier-") as temporary:
        staged_tests = Path(temporary) / "tests"
        compatibility_patch = _verifier_compatibility_copy(tests, staged_tests, context.task.metadata["original_task_id"])
        await context.environment.upload(staged_tests, "/workspace/tests")
        if truth is not None:
            await context.environment.upload(truth, "/workspace/data/groundtruth")
    verifier = await context.environment.execute(["bash", "/workspace/tests/test.sh"], cwd=CONTAINER_ROOT, timeout=600)
    artifacts = context.output_dir / "verifier"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "stdout.txt").write_text(verifier.stdout, encoding="utf-8")
    (artifacts / "stderr.txt").write_text(verifier.stderr, encoding="utf-8")
    write_json(artifacts / "execution.json", {"exit_code": verifier.exit_code, "timed_out": verifier.timed_out})
    missing = []
    for name in ("reward.txt", "ctrf.json", "benchmark_result.jsonl"):
        remote = f"/logs/verifier/{name}"
        present = await context.environment.execute(["test", "-f", remote])
        if present.timed_out or not present.success:
            missing.append(name)
        else:
            await context.environment.download(remote, artifacts / name)
    if verifier.timed_out:
        raise TimeoutError("官方评分脚本执行超时")
    if verifier.exit_code != 0:
        raise RuntimeError(f"官方 test.sh 非零退出：{verifier.exit_code}：{verifier.stderr[-1000:]}")
    if missing:
        raise ValueError(f"官方 test.sh 未产生必要评分文件：{', '.join(missing)}")
    local = artifacts / "reward.txt"
    raw_result = _read_benchmark_result(artifacts / "benchmark_result.jsonl")
    try:
        reward = float(local.read_text(encoding="utf-8").strip())
    except ValueError as exc:
        raise ValueError("官方 reward.txt 必须是数值") from exc
    if not math.isfinite(reward) or not 0 <= reward <= 1:
        raise ValueError("官方 reward.txt 必须是 0 到 1 间的有限数值")
    if reward != int(raw_result["Result"] and raw_result["Process"]):
        raise ValueError("官方 reward.txt 与 benchmark_result.jsonl 结果不一致")
    ctrf = local.parent / "ctrf.json"
    try:
        summary = json.loads(ctrf.read_text(encoding="utf-8"))["results"]["summary"]
        total, passed, failed = (summary[key] for key in ("tests", "passed", "failed"))
        if any(type(value) is not int for value in (total, passed, failed)) or (total, passed + failed) != (1, 1):
            raise ValueError("官方 CTRF 测试数无效")
        if reward != passed:
            raise ValueError("官方 reward.txt 与 CTRF 结果不一致")
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("官方 CTRF 结果无效") from exc
    metrics = {"reward_basis": "official_tests/test.sh", "exit_code": verifier.exit_code,
               "output_export": {"manifest": "generated-output-manifest.json", "status": output_export["status"],
                                 "file_count": len(output_export["files"]), "total_bytes": output_export["total_bytes"]},
               "verifier_compatibility_patch": compatibility_patch,
               "original_task_id": context.task.metadata["original_task_id"],
               "repo_slug": context.task.metadata["repo_slug"],
               "skill_id": context.task.metadata.get("skill_id"),
               "skill_sha256": context.task.metadata.get("skill_sha256"),
               "raw_outcome": raw_result,
               "skill_catalog": [item["name"] for item in context.prepared.skill_catalog]}
    write_json(local.parent / "result.json", {"reward": reward, "metrics": metrics,
                                                 "stdout_tail": verifier.stdout[-4000:],
                                                 "stderr_tail": verifier.stderr[-4000:]})
    return Score(reward, metrics)
