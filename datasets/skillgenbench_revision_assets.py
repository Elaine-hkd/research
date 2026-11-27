"""Offline, hash-pinned SkillGenBench v1 reference repairs.

Nothing runs on import. Call ``build_assets(source_package, destination)`` explicitly;
recommended destination is ``data/skillgenbench-revisions/v1``. Only two reference
files and manifest.json are emitted, never a copy of the source package. All paths
in source_files are source-package-relative; artifact paths are revision-relative.
Invalid tasks deliberately have no artifacts and require a new input and rerun.
"""
from __future__ import annotations

import hashlib
import importlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import wave


_INPUTS = {
    "SoundFile_gen01": "repo2skill/soundfile/SoundFile_gen01/context/input/SoundFile_gen01_input.wav",
    "SoundFile_gen03": "repo2skill/soundfile/SoundFile_gen03/context/input/SoundFile_gen03_input.wav",
    "PyPDF2_gen01": "repo2skill/pypdf2/PyPDF2_gen01/context/input/PyPDF2_gen01_input.pdf",
    "Docling_gen01": "repo2skill/docling/Docling_gen01/context/input/Docling_gen01_input.html",
}
# Current context inputs, independently measured in the read-only asset audit.
SOURCE_SHA256 = dict(zip(_INPUTS, (
    "348bdb49ed3b32cb6de522326420b8007497b73975ecdcbb715ba1255d6a052d",
    "2f367f46b701c582bf190f8ef60ef4fa2dd2069c5fbec555490418932ab1390f",
    "ac682f6d4c0763d2007d5c524393f00daaca214b9dc79789caffcb8caaf4b55b",
    "1bf9729fa999dc40b3db9ea75337199f4ad461264489839d5aa9ee7f5c1da56a",
)))
_AUDIT = "skillgenbench-asset-audit.md (2026-11-26)"
_AUDIO_OUT = "groundtruth/SoundFile_gen03/SoundFile_gen03_input.wav"
_PDF_OUT = "groundtruth/PyPDF2_gen01/range.pdf"


def _fingerprint(raw: bytes) -> dict:
    return {"sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}


def _pdf_library():
    """Use local page-object writers only; do not install anything."""
    for name in ("pypdf", "PyPDF2", "pypdfium2"):
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise
    raise RuntimeError("Install a local pypdf, PyPDF2 or pypdfium2 before building PDF assets")


def _extract_pdf(raw: bytes) -> tuple[bytes, dict]:
    library = _pdf_library()
    output = io.BytesIO()
    if library.__name__ == "pypdfium2":
        with library.PdfDocument(raw) as source, library.PdfDocument.new() as target:
            if len(source) != 19:
                raise ValueError("Expected current 19-page PDF input")
            target.import_pages(source, pages=list(range(7, 15)))
            target.save(output)
    else:
        reader = library.PdfReader(io.BytesIO(raw))
        if len(reader.pages) != 19:
            raise ValueError("Expected current 19-page PDF input")
        writer = library.PdfWriter()
        for page in reader.pages[7:15]:
            writer.add_page(page)
        writer.write(output)
    version = getattr(library, "__version__", None)
    if version is None and library.__name__ == "pypdfium2":
        version = str(library.PYPDFIUM_INFO.version)
    return output.getvalue(), {"name": library.__name__, "version": str(version)}


def _validate_pdf(source: bytes, reference: bytes) -> None:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(source)) as original, pdfplumber.open(io.BytesIO(reference)) as result:
        if len(original.pages) != 19 or len(result.pages) != 8:
            raise ValueError("PDF reference must contain eight pages from a 19-page input")
        for number, (left, right) in enumerate(zip(original.pages[7:15], result.pages), 8):
            if (left.extract_text() != right.extract_text()
                    or left.mediabox != right.mediabox
                    or left.cropbox != right.cropbox
                    or left.rotation != right.rotation
                    or [stream.get_data() for stream in left.page_obj.contents]
                    != [stream.get_data() for stream in right.page_obj.contents]):
                raise ValueError(f"PDF reference content/geometry mismatch at source page {number}")


def _audio_info(raw: bytes) -> dict:
    with wave.open(io.BytesIO(raw)) as audio:
        return {"sample_rate": audio.getframerate(), "channels": audio.getnchannels(),
                "sample_width_bytes": audio.getsampwidth(), "frames": audio.getnframes()}


def _load_sources(root: Path) -> tuple[dict, dict]:
    contents, fingerprints = {}, {}
    for task, suffix in _INPUTS.items():
        relative = "skill_evaluation/" + suffix
        path = root / relative
        if not path.resolve().is_relative_to(root):
            raise ValueError(f"Source path escapes source package: {relative}")
        raw = path.read_bytes()
        fingerprint = _fingerprint(raw)
        if fingerprint["sha256"] != SOURCE_SHA256[task]:
            raise ValueError(f"Source hash guard rejected {task}: {relative}")
        contents[task] = raw
        fingerprints[relative] = fingerprint
    return contents, fingerprints


def _task_specs(contents: dict) -> dict:
    mono = _audio_info(contents["SoundFile_gen03"])
    if mono != {"sample_rate": 44100, "channels": 1, "sample_width_bytes": 2, "frames": 1000}:
        raise ValueError("SoundFile_gen03 current input must be mono PCM16, 44100 Hz, 1000 frames")
    short = _audio_info(contents["SoundFile_gen01"])
    html = contents["Docling_gen01"].decode("utf-8")
    if short["frames"] >= 2205 or len(html) != 50000:
        raise ValueError("Invalid-input evidence no longer matches current audited source")
    tasks = {}
    for task in _INPUTS:
        tasks[task] = {"source": "skill_evaluation/" + _INPUTS[task], "artifacts": []}
    tasks["SoundFile_gen03"].update(
        status="repaired", action="use_revision_reference",
        rule="Exact byte copy of current task mono input; preserve encoding and all 1000 frames.",
        input_properties=mono)
    tasks["PyPDF2_gen01"].update(
        status="repaired", action="use_revision_reference",
        rule="Current context input only: one-based inclusive pages 8-15; zero-based range(7, 15). Copy page objects, no rasterization.",
        source_page_count=19, pages_one_based=list(range(8, 16)),
        validation="pdfplumber: eight pages; per-page text, decoded content streams, MediaBox, CropBox and rotation equal source pages")
    tasks["SoundFile_gen01"].update(
        status="asset_invalid", action="requires_new_input_and_rerun",
        reason="Current audio ends before requested start frame 2205 (0.05s); no fabrication, looping, padding or restoration of short old input.",
        input_properties=short, requested_start_frame=2205, requested_end_frame=6615)
    tasks["Docling_gen01"].update(
        status="asset_invalid", action="requires_new_input_and_rerun",
        reason="Current HTML is truncated at 50000 Unicode characters; do not substitute model-generated or newly fetched pages, or an old PDF task.",
        input_characters=len(html))
    return tasks


def _existing(destination: Path, base: dict, contents: dict) -> dict:
    """Accept an intact equivalent revision without rewriting any bytes."""
    try:
        if destination.is_symlink() or not destination.is_dir():
            raise ValueError("Destination is not a regular revision directory")
        entries = list(destination.rglob("*"))
        if any(path.is_symlink() for path in entries):
            raise ValueError("Revision contains symlinks")
        if {p.relative_to(destination).as_posix() for p in entries if p.is_file()} != {
            "manifest.json", _AUDIO_OUT, _PDF_OUT
        }:
            raise ValueError("Revision contains missing or unexpected files")
        manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
        comparable = json.loads(json.dumps(manifest))
        for task, path in (("SoundFile_gen03", _AUDIO_OUT), ("PyPDF2_gen01", _PDF_OUT)):
            artifacts = comparable["tasks"][task]["artifacts"]
            raw = (destination / path).read_bytes()
            if artifacts != [{"path": path, **_fingerprint(raw)}]:
                raise ValueError("Revision artifact hash mismatch")
            comparable["tasks"][task]["artifacts"] = []
        # Provenance must be present, but an installed writer upgrade does not
        # invalidate an already verified reference.
        if not comparable.pop("pdf_writer").get("name"):
            raise ValueError("Missing PDF writer provenance")
        if comparable != base:
            raise ValueError("Revision manifest differs from expected source/rules")
        if (destination / _AUDIO_OUT).read_bytes() != contents["SoundFile_gen03"]:
            raise ValueError("Revision mono reference differs from source")
        _validate_pdf(contents["PyPDF2_gen01"], (destination / _PDF_OUT).read_bytes())
        return manifest
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Refusing non-equivalent existing revision: {destination}") from exc


def build_assets(source_package: Path, destination: Path) -> dict:
    """Build an offline, source-hash-guarded revision and return its manifest.

    Raises ValueError for unknown source bytes, unsafe destinations, or existing
    non-equivalent assets. Existing equivalent revisions are verified and reused.
    Sources and historical logs are never written. No network/model calls occur.
    """
    source = Path(source_package).resolve(strict=True)
    requested = Path(destination)
    if requested.is_symlink():
        raise ValueError("Destination must not be a symlink")
    target = requested.resolve()
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("Destination must be outside source package and its ancestors")
    contents, fingerprints = _load_sources(source)
    base = {"schema_version": 1, "revision": "v1", "source_package": source.as_posix(),
            "evidence": _AUDIT, "source_files": fingerprints, "tasks": _task_specs(contents)}
    if target.exists():
        return _existing(target, base, contents)
    pdf, writer = _extract_pdf(contents["PyPDF2_gen01"])
    _validate_pdf(contents["PyPDF2_gen01"], pdf)
    # Re-read all pinned inputs before publishing, guarding concurrent changes.
    if _load_sources(source)[1] != fingerprints:
        raise ValueError("Source hash guard detected concurrent modification")
    manifest = {**base, "pdf_writer": writer}
    assets = {_AUDIO_OUT: contents["SoundFile_gen03"], _PDF_OUT: pdf}
    for task, path in (("SoundFile_gen03", _AUDIO_OUT), ("PyPDF2_gen01", _PDF_OUT)):
        manifest["tasks"][task]["artifacts"] = [{"path": path, **_fingerprint(assets[path])}]
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".skillgenbench-revision-", dir=target.parent))
    try:
        for relative, raw in assets.items():
            file = staging / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(raw)
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        # rename never merges with an existing directory. On Windows this also
        # rejects a concurrent creator; no existing revision file is overwritten.
        if target.exists():
            raise ValueError("Destination appeared during revision build")
        staging.rename(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return manifest
