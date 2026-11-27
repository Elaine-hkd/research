"""Import the public SkillGenBench release without inventing repo checkouts or Dockerfiles.

Usage: python -m datasets.skillgenbench_import OUTPUT --task-id PDFPlumber_gtb01
       python -m datasets.skillgenbench_import OUTPUT --task-id PDFPlumber_gtb02

Only the files published at the pinned Hugging Face revision are downloaded. The
source tree is generation material; evaluation bundles must not be exposed to an
agent. The upstream release does not include repository checkouts or Dockerfiles.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote, urljoin, urlparse
from urllib.request import Request, urlopen

from datasets.package import resource_path


REPOSITORY = "anonymous-skillgenbench/SkillGenBench"
REVISION = "4e23915c65f0f1e7c8bacea00feb33974d936ef9"
MIRROR = "https://hf-mirror.com"
MANIFEST = "data/task_manifest.csv"
TASK_FORMAT = "research-skillgenbench-v1"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_LFS_POINTER = b"version https://git-lfs.github.com/spec/v1\n"


def _relative(value: str) -> str:
    """Reject unsafe upstream paths before URL construction or local writes."""
    if not isinstance(value, str) or not value or "\\" in value or any(
        part in ("", ".", "..") for part in value.split("/")
    ) or any(c in value for c in '\x00:<>"|?*#%') or value.startswith("/"):
        raise ValueError(f"Unsafe upstream path: {value!r}")
    return value


def _root_path(root: Path, value: str) -> Path:
    return resource_path(root, _relative(value), must_exist=False)


def _request(url: str) -> tuple[bytes, object]:
    with urlopen(Request(url, headers={"User-Agent": "research-skillgenbench-import/1"}), timeout=60) as response:
        return response.read(), response.headers


def _urls(mirror: str, revision: str, relative: str, *, tree: bool = False) -> str:
    if not _SHA.fullmatch(revision):
        raise ValueError("Revision must be a pinned 40-character commit SHA")
    if urlparse(mirror).scheme not in ("https", "http") or not urlparse(mirror).netloc:
        raise ValueError("Mirror must be an HTTP(S) origin")
    prefix = "api/datasets" if tree else "datasets"
    action = "tree" if tree else "resolve"
    return f"{mirror.rstrip('/')}/{prefix}/{REPOSITORY}/{action}/{revision}/{quote(_relative(relative), safe='/')}"


def _tree(mirror: str, revision: str, directory: str) -> list[dict]:
    url = _urls(mirror, revision, directory, tree=True) + "?recursive=true&expand=true"
    files: list[dict] = []
    seen_pages: set[str] = set()
    while url:
        if url in seen_pages:
            raise ValueError(f"Repeated tree pagination URL: {url}")
        seen_pages.add(url)
        raw, headers = _request(url)
        page = json.loads(raw)
        if not isinstance(page, list):
            raise ValueError(f"Unexpected tree response for {directory}")
        for entry in page:
            if not isinstance(entry, dict) or entry.get("type") not in ("file", "directory"):
                raise ValueError(f"Unexpected tree entry: {entry!r}")
            path = _relative(entry.get("path"))
            if not path.startswith(directory + "/"):
                raise ValueError(f"Tree entry escaped {directory}: {path}")
            if entry["type"] == "file":
                files.append(entry)
        link = headers.get("Link", "")
        next_url = next((part.split(";", 1)[0].strip(" <>") for part in link.split(",")
                         if 'rel="next"' in part), "")
        if next_url:
            next_url = urljoin(url, next_url)
            if urlparse(next_url).netloc != urlparse(mirror).netloc or not next_url.startswith(
                f"{mirror.rstrip('/')}/api/datasets/{REPOSITORY}/tree/{revision}/"
            ):
                raise ValueError(f"Unsafe pagination URL: {next_url}")
        url = next_url
    if len({item["path"] for item in files}) != len(files):
        raise ValueError(f"Duplicate tree entries under {directory}")
    return files


def _expected(entry: dict) -> tuple[str, str, int]:
    size = entry.get("size")
    if type(size) is not int or size < 0:
        raise ValueError(f"Missing file size for {entry.get('path')}")
    lfs = entry.get("lfs")
    if lfs is not None:
        if not isinstance(lfs, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(lfs.get("oid", ""))):
            raise ValueError(f"Missing LFS SHA-256 for {entry['path']}")
        if lfs.get("size") != size:
            raise ValueError(f"Inconsistent LFS size for {entry['path']}")
        return "sha256", lfs["oid"], size
    oid = entry.get("oid")
    if not isinstance(oid, str) or not _SHA.fullmatch(oid):
        raise ValueError(f"Missing git blob SHA-1 for {entry['path']}")
    return "git-sha1", oid, size


def _valid(raw: bytes, entry: dict) -> bool:
    algorithm, expected, size = _expected(entry)
    if len(raw) != size or raw.startswith(_LFS_POINTER):
        return False
    digest = (hashlib.sha256(raw).hexdigest() if algorithm == "sha256" else
              hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest())
    return digest == expected


def _download(root: Path, mirror: str, revision: str, entry: dict) -> None:
    path = _root_path(root, entry["path"])
    if path.is_file() and _valid(path.read_bytes(), entry):
        return
    raw, _ = _request(_urls(mirror, revision, entry["path"]))
    if not _valid(raw, entry):
        raise ValueError(f"Downloaded file hash/size mismatch (or unresolved LFS pointer): {entry['path']}")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Check again after creating parents: never overwrite a link planted in the output.
    path = _root_path(root, entry["path"])
    fd, temporary = tempfile.mkstemp(prefix=".skillgenbench-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_json(root: Path, name: str, document: dict) -> None:
    raw = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path = _root_path(root, name)
    fd, temporary = tempfile.mkstemp(prefix=".skillgenbench-", dir=root)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def import_dataset(output: str | Path, *, task_ids: list[str] | None = None,
                   revision: str = REVISION, mirror: str = MIRROR) -> Path:
    """Import selected manifest tasks plus their source shared files and evaluation bundles.

    Re-running validates cached bytes against Git/LFS object digests. An omitted
    task_ids selects the entire manifest; an explicit list must be nonempty.
    """
    if not _SHA.fullmatch(revision):
        raise ValueError("Revision must be a pinned 40-character commit SHA")
    output = Path(output)
    if output.is_symlink() or output.is_junction():
        raise ValueError(f"Output must be a real directory: {output}")
    root = output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not root.is_dir():
        raise ValueError(f"Output must be a real directory: {root}")
    metadata_path = _root_path(root, "dataset.json")
    if metadata_path.is_file():
        previous = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        if (previous.get("id"), previous.get("version")) != ("skillgenbench", revision):
            raise ValueError("Output already contains a different dataset or revision; use a fresh directory")
    manifest_entry = next((entry for entry in _tree(mirror, revision, "data")
                           if entry["path"] == MANIFEST), None)
    if manifest_entry is None:
        raise ValueError("Upstream manifest is missing")
    _download(root, mirror, revision, manifest_entry)
    manifest = _root_path(root, MANIFEST).read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(manifest)))
    required = ("task_id", "data_source_path", "skill_evaluation_path", "instruction_path",
                "task_toml_path", "repo_slug", "skill_scope", "docker_image", "source")
    if not rows or any(not all(row.get(key) for key in required) for row in rows):
        raise ValueError("Manifest is empty or missing required columns/values")
    by_id: dict[str, dict] = {}
    for row in rows:
        task_id = row["task_id"]
        if not _ID.fullmatch(task_id) or task_id in by_id:
            raise ValueError(f"Invalid/duplicate task ID: {task_id!r}")
        for key in ("data_source_path", "skill_evaluation_path", "instruction_path", "task_toml_path"):
            _relative(row[key])
        source_path, evaluation_path = row["data_source_path"], row["skill_evaluation_path"]
        if (not source_path.startswith("data_source/") or not evaluation_path.startswith("skill_evaluation/")
                or not row["instruction_path"].startswith(evaluation_path + "/")
                or not row["task_toml_path"].startswith(evaluation_path + "/")):
            raise ValueError(f"Unexpected manifest resource paths for {task_id}")
        by_id[task_id] = row
    selected = list(by_id) if task_ids is None else list(task_ids)
    if not selected or len(set(selected)) != len(selected) or any(task_id not in by_id for task_id in selected):
        raise ValueError("Task selection must contain unique known task IDs")
    directories: set[str] = set()
    tasks: list[dict] = []
    for task_id in selected:
        row = by_id[task_id]
        source_path, evaluation_path = row["data_source_path"], row["skill_evaluation_path"]
        directories.update((source_path, evaluation_path, source_path.rsplit("/tasks/", 1)[0] + "/shared"
                            if "/tasks/" in source_path else source_path))
        tasks.append({"id": task_id, "source_path": source_path, "evaluation_path": evaluation_path,
                      "instruction_path": row["instruction_path"], "task_toml_path": row["task_toml_path"],
                      "repo_slug": row["repo_slug"], "skill_scope": row["skill_scope"],
                      "docker_image": row["docker_image"], "source": row["source"],
                      "repo_checkout_available": False, "dockerfile_available": False})
    entries: dict[str, dict] = {}
    for directory in sorted(directories):
        for entry in _tree(mirror, revision, directory):
            entries[entry["path"]] = entry
    for task in tasks:
        for name in (task["instruction_path"], task["task_toml_path"],
                     task["source_path"] + "/task.json"):
            if name not in entries:
                raise ValueError(f"Missing upstream task resource: {name}")
    for entry in entries.values():
        _download(root, mirror, revision, entry)
    _write_json(root, "dataset.json", {
        "schema_version": 1, "id": "skillgenbench", "version": revision,
        "task_format": TASK_FORMAT,
        "repo_checkout_available": False, "dockerfile_available": False,
        "provenance": {"repository": f"https://huggingface.co/datasets/{REPOSITORY}",
                       "revision": revision, "mirror": mirror,
                       "manifest": MANIFEST, "manifest_sha256": hashlib.sha256(
                           _root_path(root, MANIFEST).read_bytes()).hexdigest(),
                       "note": "Public release omits repository checkouts and Dockerfiles."},
    })
    _write_json(root, "index.json", {"schema_version": 1, "task_count": len(tasks), "tasks": tasks})
    return root


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Dataset package output directory")
    parser.add_argument("--task-id", dest="task_ids", action="append", help="Repeat to select tasks (default: all)")
    parser.add_argument("--revision", default=REVISION, help="Pinned upstream 40-character commit SHA")
    parser.add_argument("--mirror", default=MIRROR, help="Hugging Face-compatible origin")
    args = parser.parse_args(argv)
    package = import_dataset(args.output, task_ids=args.task_ids, revision=args.revision, mirror=args.mirror)
    print(f"Imported {json.loads((package / 'index.json').read_text(encoding='utf-8'))['task_count']} tasks into {package}")


if __name__ == "__main__":
    main()
