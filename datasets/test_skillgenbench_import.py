"""Offline tests for the public SkillGenBench importer (stdlib only)."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from datasets.package import read_package
from datasets import skillgenbench_import as importer


REVISION = "a" * 40


def _entry(path, content, *, lfs=False):
    if lfs:
        return {"type": "file", "path": path, "size": len(content),
                "lfs": {"oid": hashlib.sha256(content).hexdigest(), "size": len(content)},
                "oid": "b" * 40}
    git = hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
    return {"type": "file", "path": path, "size": len(content), "oid": git}


def _fixture():
    rows = []
    files = {}
    for task_id in ("PDFPlumber_gtb01", "PDFPlumber_gtb02"):
        source = f"data_source/repo2skill/pdfplumber/tasks/{task_id}"
        evaluation = f"skill_evaluation/repo2skill/pdfplumber/{task_id}"
        rows.append(f"{task_id},{source},{evaluation},{evaluation}/instruction.md,{evaluation}/task.toml,pdfplumber,task,light,Code Repo\n")
        files[source + "/task.json"] = json.dumps({"task_id": task_id}).encode()
        files[source + "/materials/docs/README.md"] = b"public docs\n"
        files[evaluation + "/instruction.md"] = b"Generate a skill\n"
        files[evaluation + "/task.toml"] = b"[runtime]\ndocker_image='light'\n"
        files[evaluation + "/context/input/sample.pdf"] = b"%PDF-1.7\x00\xffbinary"
        files[evaluation + "/tests/test.sh"] = b"#!/bin/sh\n"
    files["data_source/repo2skill/pdfplumber/shared/source.toml"] = b"name='pdfplumber'\n"
    files[importer.MANIFEST] = (
        "task_id,data_source_path,skill_evaluation_path,instruction_path,task_toml_path,repo_slug,skill_scope,docker_image,source\n"
        + "".join(rows)).encode()
    entries = {path: _entry(path, content, lfs=path.endswith("sample.pdf")) for path, content in files.items()}
    calls = []

    def tree(mirror, revision, directory):
        assert revision == REVISION
        return [entry for path, entry in entries.items() if path.startswith(directory + "/")]

    def request(url):
        path = url.split("/resolve/" + REVISION + "/", 1)[1]
        calls.append(path)
        return files[path], {}

    return files, entries, tree, request, calls


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "package"

    def test_selection_binary_and_cache(self):
        files, _, tree, request, calls = _fixture()
        with patch.object(importer, "_tree", side_effect=tree), patch.object(importer, "_request", side_effect=request):
            result = importer.import_dataset(self.root, task_ids=["PDFPlumber_gtb02"], revision=REVISION)
            package = read_package(result, task_format=importer.TASK_FORMAT)
            self.assertEqual(package.index["task_count"], 1)
            row = package.index["tasks"][0]
            self.assertEqual(row["id"], "PDFPlumber_gtb02")
            self.assertFalse(row["repo_checkout_available"])
            self.assertFalse(row["dockerfile_available"])
            self.assertEqual(package.metadata["provenance"]["revision"], REVISION)
            binary_path = result / row["evaluation_path"] / "context/input/sample.pdf"
            self.assertEqual(binary_path.read_bytes(), files[row["evaluation_path"] + "/context/input/sample.pdf"])
            self.assertFalse((result / "skill_evaluation/repo2skill/pdfplumber/PDFPlumber_gtb01").exists())
            first_calls = len(calls)
            importer.import_dataset(result, task_ids=["PDFPlumber_gtb02"], revision=REVISION)
            self.assertEqual(len(calls), first_calls)
            binary_path.write_bytes(b"damaged")
            importer.import_dataset(result, task_ids=["PDFPlumber_gtb02"], revision=REVISION)
            self.assertEqual(len(calls), first_calls + 1)
            self.assertEqual(binary_path.read_bytes(), files[row["evaluation_path"] + "/context/input/sample.pdf"])

    def test_lfs_pointer_rejected(self):
        _, _, tree, request, _ = _fixture()

        def pointer(url):
            raw, headers = request(url)
            if url.endswith("sample.pdf"):
                return b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64, headers
            return raw, headers

        with patch.object(importer, "_tree", side_effect=tree), patch.object(importer, "_request", side_effect=pointer):
            with self.assertRaisesRegex(ValueError, "hash/size mismatch"):
                importer.import_dataset(self.root, task_ids=["PDFPlumber_gtb01"], revision=REVISION)
        self.assertFalse((self.root / "index.json").exists())

    def test_unsafe_paths_and_revision(self):
        with self.assertRaisesRegex(ValueError, "Unsafe upstream path"):
            importer._relative("data_source/../escape")
        with self.assertRaisesRegex(ValueError, "pinned"):
            importer.import_dataset(self.root, revision="main")
        with patch.object(importer, "_request", return_value=(json.dumps([
            {"path": "data_source/../escape", "type": "file", "size": 1, "oid": "a" * 40}
        ]).encode(), {})):
            with self.assertRaisesRegex(ValueError, "Unsafe upstream path"):
                importer._tree(importer.MIRROR, REVISION, "data_source")

    def test_existing_package_revision_mismatch(self):
        self.root.mkdir()
        (self.root / "dataset.json").write_text(json.dumps({"id": "skillgenbench", "version": "b" * 40}))
        with self.assertRaisesRegex(ValueError, "different dataset or revision"):
            importer.import_dataset(self.root, revision=REVISION)

    def test_invalid_selection_before_task_download(self):
        _, _, tree, request, calls = _fixture()
        with patch.object(importer, "_tree", side_effect=tree), patch.object(importer, "_request", side_effect=request):
            with self.assertRaisesRegex(ValueError, "unique known"):
                importer.import_dataset(self.root, task_ids=["unknown"], revision=REVISION)
            with self.assertRaisesRegex(ValueError, "unique known"):
                importer.import_dataset(self.root, task_ids=[], revision=REVISION)
            self.assertEqual(calls, [importer.MANIFEST])


if __name__ == "__main__":
    unittest.main()
