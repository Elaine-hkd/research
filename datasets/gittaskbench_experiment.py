"""Frozen single-candidate experiment adapter, preserving upstream task runtime."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil

from datasets import gittaskbench as original
from tools.local_registry import FrozenSkillRegistry
from utils.json_io import write_json


class VerifierInfrastructureError(RuntimeError):
    """The verifier did not produce a valid benchmark measurement."""


def _skill_manifest(directory):
    """Hash complete trees, including empty directories, with portable paths."""
    if directory.is_symlink() or directory.is_junction() or not directory.is_dir():
        raise ValueError(f"Unsafe or missing skill directory: {directory}")
    entries = []
    for path in sorted(directory.rglob("*"), key=lambda p: p.relative_to(directory).as_posix()):
        if path.is_symlink() or path.is_junction() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Unsafe skill resource: {path}")
        entry = {"path": path.relative_to(directory).as_posix(),
                 "type": "directory" if path.is_dir() else "file"}
        if path.is_file():
            raw = path.read_bytes()
            entry.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        entries.append(entry)
    if not (directory / "SKILL.md").is_file():
        raise ValueError(f"Missing SKILL.md: {directory}")
    encoded = json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest(), entries


def _candidate(task):
    skill_id = original._identifier(task.metadata.get("skill_id"), "skill_id")
    if skill_id in {".", ".."}:
        raise ValueError("skill_id must be one directory component")
    package = original.read_package_index(Path(task.source["index"]), task_format=original.TASK_FORMAT)
    path = task.metadata.get("skill_path")
    if not isinstance(path, str) or chr(92) in path:
        raise ValueError("skill_path must be a package-relative POSIX directory")
    # resource_path enforces package confinement and rejects linked ancestors.
    directory = original.resource_path(package.root, path)
    digest, entries = _skill_manifest(directory)
    return skill_id, directory, digest, entries


def load_tasks(index: Path, task_ids=None, *, sandbox="docker"):
    tasks = []
    for task in original.load_tasks(index, task_ids, sandbox=sandbox):
        row = task.source.get("row", {})
        declared = {key: row.get(key) for key in ("skill_id", "skill_path")}
        if any(value is not None for value in declared.values()):
            task = replace(task, metadata={**task.metadata, **declared})
            _, _, digest, _ = _candidate(task)
            expected = row.get("skill_sha256")
            if expected is not None and expected != digest:
                raise ValueError("skill_sha256 differs from complete candidate directory")
            task = replace(task, metadata={**task.metadata, "skill_sha256": digest},
                           source={**task.source, **declared, "skill_sha256": digest})
        tasks.append(replace(task, agent_timeout_sec=1800))
    return tasks


def prepare_task(task, destination: Path, condition: str):
    if condition not in {"no-skill", "with-skill"}:
        raise ValueError(f"Unsupported condition: {condition}")
    if condition == "no-skill":
        return original.prepare_task(task, destination, condition)
    skill_id, source, digest, entries = _candidate(task)
    if digest != task.source.get("skill_sha256") or digest != task.metadata.get("skill_sha256"):
        raise ValueError("Candidate skill changed after task loading")
    # Reuse all upstream inputs, repository, runtime and task instruction unchanged.
    prepared = original.prepare_task(task, destination, "no-skill")
    skills_dir = destination / "skills"
    target = skills_dir / skill_id
    shutil.copytree(source, target)
    copied_digest, copied_entries = _skill_manifest(target)
    if (copied_digest, copied_entries) != (digest, entries):
        raise ValueError("Skill snapshot differs from candidate")
    metadata, body = original._front_matter(target / "SKILL.md")
    if not body or any(not isinstance(metadata.get(key), str) or not metadata[key].strip()
                       for key in ("name", "description")):
        raise ValueError("Candidate SKILL.md needs name, description and nonempty body")
    manifest = {"schema_version": 1, "skill_id": skill_id, "sha256": digest, "entries": entries,
                "provenance": {"task_id": task.id, "index": task.source["index"],
                               "skill_path": task.metadata["skill_path"],
                               "index_sha256": task.source["index_sha256"],
                               "dataset_sha256": task.source["dataset_sha256"]}}
    write_json(destination / "skill_manifest.json", manifest)
    catalog = [{"name": skill_id, "skill_id": skill_id,
                "description": metadata["description"].strip(),
                "path": f"skills/{skill_id}/SKILL.md", "manifest_path": "skill_manifest.json",
                "sha256": digest, "skill_sha256": digest,
                "skill_md_sha256": hashlib.sha256((target / "SKILL.md").read_bytes()).hexdigest()}]
    summary_path = destination / "task.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    write_json(summary_path, {**summary, "condition": condition, "skills": [skill_id]})
    return replace(prepared, skills_dir=skills_dir, skill_catalog=catalog)


create_environment = original.create_environment


async def setup_environment(context):
    if context.condition not in {"no-skill", "with-skill"}:
        raise ValueError(f"Unsupported condition: {context.condition}")
    allowed = []
    if context.condition == "with-skill":
        skill_id = context.task.metadata.get("skill_id")
        catalog = context.prepared.skill_catalog
        if (context.prepared.skills_dir != context.prepared.task_dir / "skills"
                or len(catalog) != 1 or catalog[0].get("name") != skill_id
                or catalog[0].get("skill_id") != skill_id
                or catalog[0].get("path") != f"skills/{skill_id}/SKILL.md"):
            raise ValueError("with-skill must expose exactly the current candidate")
        digest, _ = _skill_manifest(context.prepared.skills_dir / skill_id)
        if (digest != context.task.source.get("skill_sha256")
                or digest != context.task.metadata.get("skill_sha256")
                or digest != catalog[0].get("skill_sha256")):
            raise ValueError("Frozen skill snapshot changed before setup")
        allowed = [skill_id]
    registry = FrozenSkillRegistry(context.prepared.task_dir / "skills", allowed_skills=allowed)
    await original.setup_environment(context)
    context.environment.executor.registry = registry


_INVENTORY = '''import hashlib,json,os,stat,sys
from pathlib import Path
root=Path(sys.argv[1]); files=[]
if root.is_symlink(): raise ValueError('output root is a symlink')
if root.exists():
 if not root.is_dir(): raise ValueError('output root is not a directory')
 for base,dirs,names in os.walk(root,followlinks=False):
  for name in dirs+names:
   p=Path(base)/name; mode=p.lstat().st_mode
   if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)): raise ValueError('unsafe output entry: '+str(p))
  for name in names:
   p=Path(base)/name; digest=hashlib.sha256()
   with p.open('rb') as stream:
    for chunk in iter(lambda:stream.read(1048576),b''): digest.update(chunk)
   files.append({'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':digest.hexdigest()})
print(json.dumps({'exists':root.exists(),'files':sorted(files,key=lambda x:x['path'])}))
'''


def _inventory_local(root):
    if root.is_symlink() or root.is_junction():
        raise ValueError(f"Unsafe output root: {root}")
    if root.exists() and not root.is_dir():
        raise ValueError(f"Output root is not a directory: {root}")
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.is_junction() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Unsafe output entry: {path}")
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1048576), b""):
                    digest.update(chunk)
            files.append({"path": path.relative_to(root).as_posix(),
                          "bytes": path.stat().st_size, "sha256": digest.hexdigest()})
    return {"exists": root.exists(), "files": files}


def _validate_inventory(inventory):
    if not isinstance(inventory, dict) or type(inventory.get("exists")) is not bool or not isinstance(inventory.get("files"), list):
        raise ValueError("Invalid output inventory")
    names = []
    for item in inventory["files"]:
        name = item.get("path")
        if (not isinstance(name, str) or not name or chr(92) in name or ":" in name
                or PurePosixPath(name).is_absolute() or PureWindowsPath(name).drive
                or any(part in {"", ".", ".."} for part in name.split("/"))):
            raise ValueError(f"Unsafe exported output path: {name!r}")
        if type(item.get("bytes")) is not int or item["bytes"] < 0:
            raise ValueError("Invalid output byte count")
        if not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64:
            raise ValueError("Invalid output SHA256")
        names.append(name)
    if len(names) != len(set(names)) or (not inventory["exists"] and names):
        raise ValueError("Inconsistent output inventory")


async def _export_generated_output(context):
    container = original._container(context.environment)
    source = "/task/output" if container else context.prepared.task_dir / "output"
    destination = context.output_dir / "generated-output"
    manifest_path = context.output_dir / "generated-output-manifest.json"
    context.output_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"source": str(source), "phase": "before-verifier", "status": "exporting", "files": []}
    write_json(manifest_path, manifest)
    try:
        if container:
            run = await context.environment.execute(
                [original._python(context), "-c", _INVENTORY, str(source)], timeout=120)
            if run.timed_out or not run.success:
                raise RuntimeError(f"Output inventory failed: {run.stderr}")
            inventory = json.loads(run.stdout)
        else:
            inventory = _inventory_local(source)
        _validate_inventory(inventory)
        if destination.exists():
            raise FileExistsError(f"Output archive already exists: {destination}")
        destination.mkdir()
        if inventory["exists"]:
            if container:
                await context.environment.download(str(source), destination, directory=True)
            else:
                shutil.copytree(source, destination, dirs_exist_ok=True)
        local = _inventory_local(destination)
        if sorted(local["files"], key=lambda x: x["path"]) != sorted(inventory["files"], key=lambda x: x["path"]):
            raise ValueError("Exported output inventory or SHA256 differs from source")
        manifest.update(status="complete", source_exists=inventory["exists"], files=local["files"],
                        total_bytes=sum(item["bytes"] for item in local["files"]))
    except Exception as exc:
        manifest.update(status="error", error_type=type(exc).__name__, error=str(exc))
        write_json(manifest_path, manifest)
        raise
    write_json(manifest_path, manifest)
    return manifest


def _validate_raw(path):
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not rows:
            raise ValueError("missing or empty raw verdict")
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("Process")) is not bool
                    or type(row.get("Result")) is not bool
                    or not isinstance(row.get("comments", ""), str)
                    or (row["Result"] and not row["Process"])):
                raise ValueError("invalid Process/Result/comments schema")
    except (OSError, UnicodeError, ValueError) as exc:
        raise VerifierInfrastructureError(f"Invalid official verifier results: {exc}") from exc


def _normalize_transport(path):
    """Keep raw bytes; normalize record delimiters and exact True/False strings."""
    raw = path.read_bytes()
    (path.parent / "results.raw.jsonl").write_bytes(raw)
    text = raw.decode("utf-8")
    rows = []
    offset = 0
    patched = False
    boolean_patch = False
    decoder = json.JSONDecoder()
    while offset < len(text):
        while offset < len(text) and text[offset].isspace():
            offset += 1
        if offset == len(text):
            break
        row, end = decoder.raw_decode(text, offset)
        if not isinstance(row, dict):
            raise ValueError("Raw verdict must contain JSON objects")
        changed = False
        for key in ('Process', 'Result'):
            if type(row.get(key)) is str and row[key] in ('True', 'False'):
                row[key] = row[key] == 'True'
                changed = boolean_patch = True
        rows.append(json.dumps(row, ensure_ascii=False) if changed else text[offset:end])
        offset = end
        if text.startswith(chr(92) + "n", offset):
            patched = True
            offset += 2
        elif offset < len(text) and not text[offset].isspace():
            raise ValueError("Unsupported trailing verifier bytes")
    if not rows:
        raise ValueError("Empty raw verdict")
    normalized = "".join(row + chr(10) for row in rows)
    (path.parent / "results.normalized.jsonl").write_text(normalized, encoding="utf-8")
    if patched or boolean_patch:
        path.write_text(normalized, encoding="utf-8")
    write_json(path.parent / "transport.json", {"literal_backslash_n_patch": patched, "string_boolean_patch": boolean_patch})
    return patched


async def evaluate(context, agent):
    await _export_generated_output(context)
    verifier_dir = context.output_dir / "verifier"
    verifier_dir.mkdir(parents=True, exist_ok=True)
    execute = context.environment.execute
    download = getattr(context.environment, "download", None)
    transport = {"patched": False}
    captured = []

    async def recording_download(source, destination, **kwargs):
        await download(source, destination, **kwargs)
        if Path(destination).resolve() == (verifier_dir / "results.jsonl").resolve():
            transport["patched"] = _normalize_transport(Path(destination))

    async def recording_execute(argv, **kwargs):
        run = await execute(argv, **kwargs)
        if len(argv) > 1 and str(argv[1]).replace(chr(92), "/").endswith("/test_script.py"):
            captured.append(run)
            (verifier_dir / "stdout.txt").write_text(run.stdout or "", encoding="utf-8")
            (verifier_dir / "stderr.txt").write_text(run.stderr or "", encoding="utf-8")
            write_json(verifier_dir / "execution.json", {
                "argv": list(argv), "cwd": kwargs.get("cwd"), "timeout_sec": kwargs.get("timeout"),
                "exit_code": run.exit_code, "timed_out": bool(run.timed_out)})
        return run

    context.environment.execute = recording_execute
    if download is not None:
        context.environment.download = recording_download
    try:
        try:
            score = await original.evaluate(context, agent)
        except Exception as exc:
            raise VerifierInfrastructureError(f"Official verifier failed: {exc}") from exc
    finally:
        context.environment.execute = execute
        if download is not None:
            context.environment.download = download
    if len(captured) != 1:
        raise VerifierInfrastructureError("Expected exactly one official verifier execution")
    run = captured[0]
    if run.timed_out or run.exit_code != 0:
        raise VerifierInfrastructureError(
            f"Official verifier process failed: exit_code={run.exit_code}, timed_out={run.timed_out}")
    result_path = verifier_dir / "results.jsonl"
    if result_path.exists() and not (verifier_dir / "results.raw.jsonl").exists():
        transport["patched"] = _normalize_transport(result_path)
    _validate_raw(result_path)
    return replace(score, metrics={**score.metrics, "verifier_transport_patch": transport["patched"]})
