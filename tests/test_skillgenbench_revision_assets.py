"""Offline revision tests; build destinations are always pytest temporary dirs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import pytest

from datasets import skillgenbench_revision_assets as assets


@pytest.fixture
def package(tmp_path):
    source = Path(__file__).resolve().parents[1] / "data" / "skillgenbench-noskill15-complete"
    if not source.exists():
        pytest.skip("Audited local SkillGenBench package is not installed")
    # Only the four audited inputs, not the 18 MB old PDFs or whole package.
    root = tmp_path / "package"
    for suffix in assets._INPUTS.values():
        relative = "skill_evaluation/" + suffix
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, path)
    return root


def _snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def test_build_references_and_manifest_without_mutating_sources(package, tmp_path):
    before = _snapshot(package)
    destination = tmp_path / "revision"
    manifest = assets.build_assets(package, destination)
    assert _snapshot(package) == before
    manifest_raw = (destination / "manifest.json").read_bytes()
    assert manifest_raw.endswith(b"\n")
    assert not manifest_raw.endswith(b"\\n")
    assert manifest == json.loads(manifest_raw.decode("utf-8"))
    assert manifest["schema_version"] == 1
    assert manifest["revision"] == "v1"
    assert manifest["source_package"] == package.resolve().as_posix()
    assert set(manifest["tasks"]) == set(assets._INPUTS)
    for task in ("SoundFile_gen01", "Docling_gen01"):
        assert manifest["tasks"][task]["status"] == "asset_invalid"
        assert manifest["tasks"][task]["action"] == "requires_new_input_and_rerun"
        assert manifest["tasks"][task]["artifacts"] == []
        assert isinstance(manifest["tasks"][task]["reason"], str)
        assert manifest["tasks"][task]["reason"]
    for task in ("SoundFile_gen03", "PyPDF2_gen01"):
        assert manifest["tasks"][task]["status"] == "repaired"
        artifact, = manifest["tasks"][task]["artifacts"]
        raw = (destination / artifact["path"]).read_bytes()
        assert artifact == {"path": artifact["path"], **assets._fingerprint(raw)}
    mono_source = package / "skill_evaluation" / assets._INPUTS["SoundFile_gen03"]
    assert (destination / assets._AUDIO_OUT).read_bytes() == mono_source.read_bytes()
    pdf_source = package / "skill_evaluation" / assets._INPUTS["PyPDF2_gen01"]
    assets._validate_pdf(pdf_source.read_bytes(), (destination / assets._PDF_OUT).read_bytes())
    assert manifest["tasks"]["PyPDF2_gen01"]["pages_one_based"] == list(range(8, 16))
    assert manifest["pdf_writer"]["name"] in ("pypdf", "PyPDF2", "pypdfium2")
    assert {p.relative_to(destination).as_posix() for p in destination.rglob("*") if p.is_file()} == {
        "manifest.json", assets._AUDIO_OUT, assets._PDF_OUT}
    existing = _snapshot(destination)
    mtimes = {p: p.stat().st_mtime_ns for p in destination.rglob("*") if p.is_file()}
    assert assets.build_assets(package, destination) == manifest
    assert _snapshot(destination) == existing
    assert {p: p.stat().st_mtime_ns for p in mtimes} == mtimes


@pytest.mark.parametrize("task", list(assets._INPUTS))
def test_source_hash_guard_rejects_changed_input(package, tmp_path, task):
    path = package / "skill_evaluation" / assets._INPUTS[task]
    path.write_bytes(path.read_bytes() + b"changed")
    destination = tmp_path / "revision"
    with pytest.raises(ValueError, match="Source hash guard"):
        assets.build_assets(package, destination)
    assert not destination.exists()


@pytest.mark.parametrize("relative", [".", "revision", "skill_evaluation/new-revision"])
def test_reject_destination_within_source(package, relative):
    before = _snapshot(package)
    with pytest.raises(ValueError, match="outside source"):
        assets.build_assets(package, package / relative)
    assert _snapshot(package) == before


def test_reject_source_ancestor_destination(package):
    with pytest.raises(ValueError, match="outside source"):
        assets.build_assets(package, package.parent)


@pytest.mark.parametrize("tamper", ["audio", "pdf", "manifest", "extra", "unknown"])
def test_refuse_non_equivalent_existing_revision(package, tmp_path, tamper):
    destination = tmp_path / "revision"
    if tamper == "unknown":
        destination.mkdir()
        (destination / "keep.txt").write_text("do not overwrite", encoding="utf-8")
    else:
        assets.build_assets(package, destination)
        if tamper == "audio":
            (destination / assets._AUDIO_OUT).write_bytes(b"wrong")
        elif tamper == "pdf":
            (destination / assets._PDF_OUT).write_bytes(b"wrong")
        elif tamper == "manifest":
            manifest_path = destination / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["tasks"]["SoundFile_gen01"]["status"] = "repaired"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        else:
            (destination / "extra.bin").write_bytes(b"keep")
    before = _snapshot(destination)
    with pytest.raises(ValueError, match="non-equivalent"):
        assets.build_assets(package, destination)
    assert _snapshot(destination) == before


def test_extraction_failure_does_not_publish_partial_assets(package, tmp_path, monkeypatch):
    def fail(raw):
        raise RuntimeError("writer unavailable")
    monkeypatch.setattr(assets, "_extract_pdf", fail)
    destination = tmp_path / "revision"
    with pytest.raises(RuntimeError, match="writer unavailable"):
        assets.build_assets(package, destination)
    assert not destination.exists()


def test_source_changed_during_build_is_not_published(package, tmp_path, monkeypatch):
    extract = assets._extract_pdf

    def mutate(raw):
        result = extract(raw)
        source = package / "skill_evaluation" / assets._INPUTS["SoundFile_gen03"]
        source.write_bytes(source.read_bytes() + b"concurrent change")
        return result

    monkeypatch.setattr(assets, "_extract_pdf", mutate)
    destination = tmp_path / "revision"
    with pytest.raises(ValueError, match="Source hash guard"):
        assets.build_assets(package, destination)
    assert not destination.exists()


def test_self_consistent_but_wrong_audio_is_not_equivalent(package, tmp_path):
    destination = tmp_path / "revision"
    assets.build_assets(package, destination)
    artifact = destination / assets._AUDIO_OUT
    raw = artifact.read_bytes()[:-2] + b"\x00\x00"
    artifact.write_bytes(raw)
    path = destination / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["tasks"]["SoundFile_gen03"]["artifacts"] = [
        {"path": assets._AUDIO_OUT, **assets._fingerprint(raw)}]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    before = _snapshot(destination)
    with pytest.raises(ValueError, match="non-equivalent"):
        assets.build_assets(package, destination)
    assert _snapshot(destination) == before


def test_page_extraction_preserves_pdf_content_streams(package, tmp_path):
    # Text equality alone could pass for blank pages; require PDF page content and
    # font resources as evidence that the extraction did not render page images.
    import pdfplumber
    destination = tmp_path / "revision"
    assets.build_assets(package, destination)
    with pdfplumber.open(destination / assets._PDF_OUT) as pdf:
        assert len(pdf.pages) == 8
        for page in pdf.pages:
            assert page.chars
            assert page.page_obj.attrs.get("Contents") is not None
            assert page.page_obj.attrs.get("Resources") is not None
