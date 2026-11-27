"""Read-only, stdlib-only checks for the SkillGenBench format revision.

Every public validator returns ``{status, reason, evidence}``.  Status is one of
passed/failed/unavailable/needs_review.  A pass establishes only the stated
format contract, not extraction accuracy, tool usage, or a replacement score.
Missing/unreadable artifacts are unavailable; present but invalid artifacts fail.
No validator writes artifacts or changes the original benchmark results.
"""

from __future__ import annotations

import ast
import csv
import hashlib
import json
import math
from pathlib import Path
import struct
from typing import Any
import warnings


Result = dict[str, Any]


def _result(status: str, reason: str, **evidence: Any) -> Result:
    return {"status": status, "reason": reason, "evidence": evidence}


def _read(path: str | Path) -> tuple[bytes | None, dict[str, Any]]:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, {"path": str(path), "error": str(exc)}
    return raw, {"path": str(path), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _integer(value: Any, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def validate_pdfplumber_csv(actual_path: str | Path, reference_path: str | Path) -> Result:
    """Compare CSV cells exactly after dropping rows whose every cell is ''.

    Whitespace-only cells, column count, order, case, and embedded newlines stay
    significant.  Both files are parsed with newline='' (including quoted cells).
    """
    evidence = {}
    rows = []
    for label, path in (("actual", actual_path), ("reference", reference_path)):
        raw, info = _read(path)
        evidence[label] = info
        if raw is None:
            return _result("unavailable", f"{label} CSV unavailable", **evidence)
        try:
            # StringIO with newline='' preserves quoted CRLFs exactly.
            from io import StringIO
            parsed = list(csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True))
        except (UnicodeError, csv.Error) as exc:
            return _result("failed", f"Invalid {label} CSV: {exc}", **evidence)
        kept = [row for row in parsed if any(cell != "" for cell in row)]
        info.update(rows=len(parsed), nonempty_rows=len(kept), ignored_empty_rows=len(parsed) - len(kept))
        rows.append(kept)
    if not rows[1]:
        return _result("unavailable", "Reference has no nonempty CSV rows", **evidence)
    if rows[0] != rows[1]:
        mismatch = next((i for i, pair in enumerate(zip(*rows)) if pair[0] != pair[1]), min(map(len, rows)))
        return _result("failed", "CSV cells differ after removing completely empty rows", first_different_row=mismatch, **evidence)
    return _result("passed", "Exact CSV cell equality ignoring completely empty rows", **evidence)


def _bbox(box: Any, page: Any = None) -> bool:
    if not isinstance(box, dict) or not all(_number(box.get(k)) for k in ("l", "t", "r", "b")):
        return False
    origin = box.get("coord_origin")
    if origin not in ("TOPLEFT", "BOTTOMLEFT"):
        return False
    l, t, r, b = (box[k] for k in ("l", "t", "r", "b"))
    if not (0 <= l < r and min(t, b) >= 0 and (t < b if origin == "TOPLEFT" else b < t)):
        return False
    if isinstance(page, dict):
        size = page.get("size", {})
        if not isinstance(size, dict):
            return False
        width, height = size.get("width"), size.get("height")
        if not (_number(width) and _number(height) and width > 0 and height > 0):
            return False
        if r > width + 0.01 or max(t, b) > height + 0.01:
            return False
    return True


def validate_docling_json(path: str | Path) -> Result:
    """Validate native Docling tables, spans, page provenance and cell geometry.

    Empty cells are legal; every table must contain some non-whitespace text.
    Native table-level prov plus cell bbox is accepted without inventing a root
    metadata key or per-cell provenance indices.  This is structural validation,
    not proof that all source tables/text were extracted accurately.
    """
    raw, info = _read(path)
    if raw is None:
        return _result("unavailable", "Docling JSON unavailable", artifact=info)
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        return _result("failed", f"Invalid JSON: {exc}", artifact=info)
    errors = []
    tables = doc.get("tables") if isinstance(doc, dict) else None
    if not isinstance(doc, dict) or doc.get("schema_name") != "DoclingDocument":
        errors.append("Expected native DoclingDocument schema_name")
    if not isinstance(tables, list) or not tables:
        return _result("failed", "No nonempty tables list", artifact=info, errors=errors)
    pages = doc.get("pages", {})
    if not isinstance(pages, dict) or not pages:
        errors.append("Missing native pages mapping for provenance resolution")
        pages = {}
    cell_count = text_count = merged = 0
    for ti, table in enumerate(tables):
        prefix = f"table[{ti}]"
        if not isinstance(table, dict):
            errors.append(f"{prefix}: expected object")
            continue
        prov = table.get("prov")
        page_records = []
        if not isinstance(prov, list) or not prov:
            errors.append(f"{prefix}: missing table provenance")
        else:
            for pi, entry in enumerate(prov):
                if not isinstance(entry, dict):
                    errors.append(f"{prefix}.prov[{pi}]: expected object")
                    continue
                pn = entry.get("page_no")
                page = pages.get(str(pn)) if _integer(pn, 1) else None
                if not isinstance(page, dict) or not _bbox(entry.get("bbox"), page):
                    errors.append(f"{prefix}.prov[{pi}]: invalid page reference or bbox")
                else:
                    page_records.append(page)
        data = table.get("data")
        cells = data.get("table_cells") if isinstance(data, dict) else None
        if not isinstance(cells, list) or not cells:
            errors.append(f"{prefix}: missing data.table_cells")
            continue
        nr, nc = data.get("num_rows"), data.get("num_cols")
        dimensions_ok = _integer(nr, 1) and _integer(nc, 1)
        if not dimensions_ok:
            errors.append(f"{prefix}: invalid num_rows/num_cols")
        nonempty = 0
        for ci, cell in enumerate(cells):
            cp = f"{prefix}.cell[{ci}]"
            cell_count += 1
            if not isinstance(cell, dict):
                errors.append(f"{cp}: expected object")
                continue
            text = cell.get("text")
            if not isinstance(text, str):
                errors.append(f"{cp}: text must be a string")
            has_text = isinstance(text, str) and bool(text.strip())
            nonempty += int(has_text)
            rs, cs = cell.get("row_span"), cell.get("col_span")
            offsets = [cell.get(k) for k in ("start_row_offset_idx", "end_row_offset_idx", "start_col_offset_idx", "end_col_offset_idx")]
            if not (_integer(rs, 1) and _integer(cs, 1) and all(_integer(v) for v in offsets)):
                errors.append(f"{cp}: invalid spans/offsets")
            else:
                sr, er, sc, ec = offsets
                if er - sr != rs or ec - sc != cs or (dimensions_ok and (er > nr or ec > nc)):
                    errors.append(f"{cp}: spans disagree with offsets/dimensions")
                merged += int(rs > 1 or cs > 1)
            box = cell.get("bbox")
            # Empty placeholder cells may have no box in native exports.
            if has_text or box is not None:
                if not page_records or not any(_bbox(box, page) for page in page_records):
                    errors.append(f"{cp}: missing/invalid cell bbox on provenance page")
        text_count += nonempty
        if not nonempty:
            errors.append(f"{prefix}: all cell content empty")
    evidence = dict(artifact=info, tables=len(tables), cells=cell_count, nonempty_cells=text_count,
                    merged_cells=merged, provenance="table.prov + cell.bbox", errors=errors,
                    scope="native structural validity only; extraction accuracy not established")
    return _result("failed" if errors else "passed", "Native Docling structure invalid" if errors else "Native Docling table structure and location provenance valid", **evidence)


def _riff_chunks(raw: bytes) -> list[tuple[bytes, bytes]]:
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("Expected RIFF/WAVE header")
    end = struct.unpack_from("<I", raw, 4)[0] + 8
    if end != len(raw):
        raise ValueError("RIFF size does not match file length")
    chunks = []
    offset = 12
    while offset < end:
        if offset + 8 > end:
            raise ValueError("Truncated chunk header")
        cid, size = struct.unpack_from("<4sI", raw, offset)
        start = offset + 8
        stop = start + size
        padded = stop + (size & 1)
        if padded > end:
            raise ValueError("Chunk payload/padding exceeds RIFF boundary")
        chunks.append((cid, raw[start:stop]))
        offset = padded
    return chunks


def validate_remotion_wav(path: str | Path) -> Result:
    """Check PCM/IEEE-float audio and explicit JSON waveform/envelope metadata.

    Only JSON object fields named waveform/envelope are amplitude candidates.
    Arbitrary bytes, PCM data, JSON arrays and other numeric fields never count.
    Each candidate independently needs >=100 finite, non-boolean [-1,1] values.
    """
    raw, info = _read(path)
    if raw is None:
        return _result("unavailable", "WAV unavailable", artifact=info)
    try:
        chunks = _riff_chunks(raw)
        fmts = [v for k, v in chunks if k == b"fmt "]
        audio = [v for k, v in chunks if k == b"data"]
        if len(fmts) != 1 or len(audio) != 1 or len(fmts[0]) < 16:
            raise ValueError("Expected one fmt chunk and one data chunk")
        fmt, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmts[0])
        if fmt not in (1, 3):
            return _result("unavailable", f"Unsupported audio format tag {fmt}", artifact=info)
        if channels < 1 or bits not in ((8, 16, 24, 32) if fmt == 1 else (32, 64)):
            raise ValueError("Invalid channel count or sample width")
        if rate != 44100:
            raise ValueError(f"Audio sample rate is {rate}, expected 44100")
        width = bits // 8
        if align != channels * width or byte_rate != rate * align:
            raise ValueError("Inconsistent audio block alignment/byte rate")
        payload = audio[0]
        if not payload or len(payload) % align:
            raise ValueError("Empty or partial audio frames")
        squares = 0.0
        samples = 0
        for (sample_bytes,) in struct.iter_unpack(f"{width}s", payload):
            if fmt == 3:
                value = struct.unpack("<f" if bits == 32 else "<d", sample_bytes)[0]
            elif bits == 8:
                value = (sample_bytes[0] - 128) / 128
            else:
                value = int.from_bytes(sample_bytes, "little", signed=True) / (1 << (bits - 1))
            if not math.isfinite(value):
                raise ValueError("Nonfinite audio sample")
            squares += value * value
            samples += 1
        rms = math.sqrt(squares / samples)
        if rms <= 0.01:
            raise ValueError("Audio is too silent (RMS <= 0.01)")
        candidates = []
        for cid, payload in chunks:
            if cid in (b"fmt ", b"data"):
                continue
            try:
                obj = json.loads(payload.decode("utf-8"))
            except (UnicodeError, ValueError):
                continue
            if isinstance(obj, dict):
                for field in ("waveform", "envelope"):
                    values = obj.get(field)
                    if values is not None:
                        valid = isinstance(values, list) and len(values) >= 100 and all(_number(v) and -1 <= v <= 1 for v in values)
                        candidates.append({"chunk": cid.decode("ascii", errors="replace"), "field": field,
                                           "points": len(values) if isinstance(values, list) else 0, "valid": valid})
        evidence = dict(artifact=info, chunks=[k.decode("ascii", errors="replace") for k, _ in chunks],
                        sample_rate=rate, channels=channels, frames=len(audio[0]) // align, rms=rms,
                        waveform_candidates=candidates)
        if not any(c["valid"] for c in candidates):
            return _result("failed", "No explicit JSON waveform/envelope field with >=100 finite normalized values", **evidence)
        return _result("passed", "Valid WAV audio and explicit JSON waveform/envelope metadata", **evidence)
    except (ValueError, struct.error, OverflowError) as exc:
        return _result("failed", str(exc), artifact=info)


def _subplots_evidence(text: str) -> list[str]:
    """Recognize literal 4x1 subplot calls, without executing logged code."""
    matches = []
    try:
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError:
        return matches
    def inspect(value: Any) -> None:
        if isinstance(value, dict):
            for child in value.values():
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)
        elif isinstance(value, str):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    tree = ast.parse(value)
            except (SyntaxError, ValueError):
                return
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "subplots":
                    continue
                kw = {item.arg: item.value for item in node.keywords}
                row = node.args[0] if node.args else kw.get("nrows")
                col = node.args[1] if len(node.args) > 1 else kw.get("ncols")
                if isinstance(row, ast.Constant) and type(row.value) is int and row.value == 4 and isinstance(col, ast.Constant) and type(col.value) is int and col.value == 1:
                    matches.append(ast.unparse(node))
    for record in records:
        if isinstance(record, dict) and record.get("type") == "call":
            inspect(record)
    return matches


def review_neurokit(path: str | Path, tool_log_path: str | Path | None = None) -> Result:
    """Record PNG dimensions/logged layout intent; never score by aspect ratio.

    A tool-call log documents intent, not the content of the resulting figure.
    Physiological correctness, rendered axes and cvxEDA remain for review.
    """
    raw, info = _read(path)
    if raw is None:
        return _result("unavailable", "NeuroKit plot unavailable", artifact=info)
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return _result("failed", "Expected PNG with IHDR", artifact=info)
    width, height = struct.unpack_from(">II", raw, 16)
    if not width or not height:
        return _result("failed", "Invalid PNG dimensions", artifact=info)
    evidence = dict(artifact=info, width=width, height=height, height_width_ratio=height / width,
                    ratio_used_for_scoring=False, subplot_calls=[])
    if tool_log_path is not None:
        log, log_info = _read(tool_log_path)
        evidence["tool_log"] = log_info
        if log is not None:
            try:
                evidence["subplot_calls"] = _subplots_evidence(log.decode("utf-8"))
            except UnicodeError:
                evidence["tool_log_decode_error"] = True
    return _result("needs_review", "PNG dimensions and logged subplot intent do not establish rendered structure or physiological correctness", **evidence)


def review_trafilatura(actual_path: str | Path, reference_path: str | Path, task_id: str) -> Result:
    """Preserve disputed text/metadata semantics for both Trafilatura tasks."""
    evidence = {"task_id": task_id, "semantic_normalization_applied": False}
    decoded = []
    for label, path in (("actual", actual_path), ("reference", reference_path)):
        raw, info = _read(path)
        evidence[label] = info
        if raw is None:
            return _result("unavailable", f"{label} Trafilatura artifact unavailable", **evidence)
        try:
            text = raw.decode("utf-8")
        except UnicodeError as exc:
            return _result("failed", f"Invalid UTF-8: {exc}", **evidence)
        decoded.append(text)
        info["characters"] = len(text)
    evidence.update(exact_equal=decoded[0] == decoded[1], whitespace_tokens_equal=decoded[0].split() == decoded[1].split())
    return _result("needs_review", "Main-body inclusion / publisher-prefix and field comparison policy needs adjudication", **evidence)
