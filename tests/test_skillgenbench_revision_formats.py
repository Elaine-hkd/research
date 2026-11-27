"""Offline regression and adversarial tests for revision format contracts."""

import copy
import hashlib
import json
from pathlib import Path
import struct

import pytest

from datasets.skillgenbench_revision_formats import (
    review_neurokit,
    review_trafilatura,
    validate_docling_json,
    validate_pdfplumber_csv,
    validate_remotion_wav,
)


def save(tmp_path, name, content):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def test_csv_ignores_only_completely_empty_rows(tmp_path):
    actual = save(tmp_path, "actual.csv", 'a,"b\nc"\r\n1,2\r\n')
    ref = save(tmp_path, "ref.csv", '\r\na,"b\nc"\r\n,,\r\n1,2\r\n\r\n')
    result = validate_pdfplumber_csv(actual, ref)
    assert result["status"] == "passed"
    assert result["evidence"]["reference"]["ignored_empty_rows"] == 3
    ref.write_text('a,"b\nc"\n1,2\n \n', encoding="utf-8")
    assert validate_pdfplumber_csv(actual, ref)["status"] == "failed"


@pytest.mark.parametrize("changed", ['a,b\n2,1\n', 'a,b,\n1,2\n', 'a,B\n1,2\n', 'a,b\n1, 2\n'])
def test_csv_does_not_normalize_content(tmp_path, changed):
    a = save(tmp_path, "a.csv", changed)
    b = save(tmp_path, "b.csv", 'a,b\n1,2\n')
    assert validate_pdfplumber_csv(a, b)["status"] == "failed"


def native_doc():
    return {"schema_name": "DoclingDocument", "pages": {"1": {"size": {"width": 200, "height": 300}}},
            "tables": [{"prov": [{"page_no": 1, "bbox": {"l": 0, "t": 290, "r": 190, "b": 0, "coord_origin": "BOTTOMLEFT"}}],
                        "data": {"num_rows": 1, "num_cols": 2, "table_cells": [
                            {"text": "merged", "row_span": 1, "col_span": 2,
                             "start_row_offset_idx": 0, "end_row_offset_idx": 1,
                             "start_col_offset_idx": 0, "end_col_offset_idx": 2,
                             "bbox": {"l": 1, "t": 2, "r": 80, "b": 20, "coord_origin": "TOPLEFT"}}]}}]}


def test_docling_native_provenance_without_metadata_or_cell_prov(tmp_path):
    path = save(tmp_path, "doc.json", json.dumps(native_doc()))
    result = validate_docling_json(path)
    assert result["status"] == "passed"
    assert result["evidence"]["merged_cells"] == 1


@pytest.mark.parametrize("mutation", ["page", "span", "offset", "bbox", "text", "cells", "nonfinite", "origin"])
def test_docling_rejects_broken_native_structure(tmp_path, mutation):
    doc = copy.deepcopy(native_doc())
    table = doc["tables"][0]
    cell = table["data"]["table_cells"][0]
    if mutation == "page":
        table["prov"][0]["page_no"] = 99
    elif mutation == "span":
        cell["col_span"] = True
    elif mutation == "offset":
        cell["end_col_offset_idx"] = 3
    elif mutation == "bbox":
        cell["bbox"]["r"] = 900
    elif mutation == "text":
        cell["text"] = "  "
    elif mutation == "cells":
        table["data"]["table_cells"] = []
    elif mutation == "nonfinite":
        cell["bbox"]["l"] = float("nan")
    else:
        cell["bbox"]["coord_origin"] = "UNKNOWN"
    path = save(tmp_path, "doc.json", json.dumps(doc))
    assert validate_docling_json(path)["status"] == "failed"


def test_docling_empty_placeholder_and_empty_table(tmp_path):
    doc = native_doc()
    table = doc["tables"][0]
    table["data"]["num_cols"] = 3
    table["data"]["table_cells"].append({
        "text": "", "row_span": 1, "col_span": 1,
        "start_row_offset_idx": 0, "end_row_offset_idx": 1,
        "start_col_offset_idx": 2, "end_col_offset_idx": 3, "bbox": None,
    })
    path = save(tmp_path, "doc.json", json.dumps(doc))
    assert validate_docling_json(path)["status"] == "passed"
    table["data"]["table_cells"][0]["text"] = ""
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert validate_docling_json(path)["status"] == "failed"


@pytest.mark.parametrize("raw", [b"{broken", b"[]", b"null", b"{}"])
def test_docling_malformed_or_wrong_schema(tmp_path, raw):
    assert validate_docling_json(save(tmp_path, "bad.json", raw))["status"] == "failed"


def chunk(cid, content):
    return cid + struct.pack("<I", len(content)) + content + (b"\0" if len(content) % 2 else b"")


def wav(metadata=None, rate=44100, data=None, extra=b""):
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    audio = struct.pack("<200h", *([12000, -12000] * 100)) if data is None else data
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", audio) + chunk(b"JUNK", b"x")
    if metadata is not None:
        body += chunk(b"wvfm", json.dumps(metadata).encode())
    body += extra
    return b"RIFF" + struct.pack("<I", len(body)) + body


@pytest.mark.parametrize("field", ["waveform", "envelope"])
def test_wav_explicit_json_field_and_odd_chunk_padding(tmp_path, field):
    path = save(tmp_path, "audio.wav", wav({field: [-1, 0, 1] * 40, "unrelated": [2, 3]}))
    result = validate_remotion_wav(path)
    assert result["status"] == "passed"
    assert result["evidence"]["waveform_candidates"][0]["points"] == 120
    assert result["evidence"]["frames"] == 200


@pytest.mark.parametrize("metadata", [
    {"waveform": [0.1] * 99}, {"other": [0.1] * 120}, [0.1] * 120,
    {"waveform": [True] * 120}, {"waveform": [float("nan")] * 120},
    {"waveform": [float("inf")] * 120}, {"waveform": [1.1] * 120},
    {"waveform": [[0.1]] * 120}, {"waveform": ["0.1"] * 120},
])
def test_wav_no_numeric_false_positives(tmp_path, metadata):
    path = save(tmp_path, "audio.wav", wav(metadata))
    assert validate_remotion_wav(path)["status"] == "failed"


def test_wav_does_not_treat_arbitrary_binary_chunk_as_floats(tmp_path):
    path = save(tmp_path, "audio.wav", wav(extra=chunk(b"blah", struct.pack("<120f", *([0.2] * 120)))))
    assert validate_remotion_wav(path)["status"] == "failed"


@pytest.mark.parametrize("mode", ["rate", "silent", "empty", "truncated", "size", "chunk", "partial", "missing_pad"])
def test_wav_audio_and_boundaries(tmp_path, mode):
    metadata = {"waveform": [0.1] * 120}
    raw = wav(metadata)
    if mode == "rate":
        raw = wav(metadata, rate=48000)
    elif mode == "silent":
        raw = wav(metadata, data=b"\0" * 400)
    elif mode == "empty":
        raw = wav(metadata, data=b"")
    elif mode == "truncated":
        raw = raw[:-1]
    elif mode == "size":
        raw += b"extra"
    elif mode == "chunk":
        raw = wav(metadata, extra=b"ABCD" + struct.pack("<I", 400))
    elif mode == "partial":
        raw = wav(metadata, data=b"\x01")
    else:
        # The final odd chunk lacks required padding, while RIFF length is exact.
        raw = wav(metadata, extra=b"abcd" + struct.pack("<I", 1) + b"x")
    path = save(tmp_path, "audio.wav", raw)
    assert validate_remotion_wav(path)["status"] == "failed"


def test_ambiguous_tasks_remain_needs_review(tmp_path):
    # Dimensions are evidence only, never a score threshold.
    png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 2267, 1817) + b"\x08\x02\0\0\0" + b"\0" * 4
    path = save(tmp_path, "plot.png", png)
    log = save(tmp_path, "calls.jsonl", json.dumps({"type": "call", "arguments": {"code": "fig, ax = plt.subplots(4, 1, figsize=(15,12), sharex=True)"}}) + "\n")
    result = review_neurokit(path, log)
    assert result["status"] == "needs_review"
    assert len(result["evidence"]["subplot_calls"]) == 1
    assert result["evidence"]["ratio_used_for_scoring"] is False
    for task in ("Trafilatura_gtb01", "Trafilatura_gtb03"):
        a = save(tmp_path, "actual.txt", "author: 发布者：中国散文网\n")
        b = save(tmp_path, "reference.txt", "author:中国散文网\n")
        result = review_trafilatura(a, b, task)
        assert result["status"] == "needs_review"
        assert result["evidence"]["semantic_normalization_applied"] is False
        assert result["evidence"]["whitespace_tokens_equal"] is False


def test_unavailable_inputs(tmp_path):
    missing = tmp_path / "missing"
    for validator in (validate_docling_json, validate_remotion_wav, review_neurokit):
        assert validator(missing)["status"] == "unavailable"
    assert validate_pdfplumber_csv(missing, missing)["status"] == "unavailable"
    assert review_trafilatura(missing, missing, "Trafilatura_gtb01")["status"] == "unavailable"


ROOT = Path(__file__).resolve().parents[1]
TRIALS = ROOT / "logs/exp/skillgenbench/dsh/deepseek-flash/skillgenbench-noskill15-flash-1x/trials"
EVAL = ROOT / "data/skillgenbench-noskill15-complete/skill_evaluation/repo2skill"


@pytest.mark.parametrize("task,filename,expected", [
    ("PDFPlumber_gtb02", "pdf_tables.csv", "passed"),
    ("Docling_gen03", "tables_output.json", "passed"),
    ("Remotion_gen01", "output.wav", "passed"),
    ("NeuroKit_gen01", "eda_decomposition.png", "needs_review"),
    ("Trafilatura_gtb01", "article_text.txt", "needs_review"),
    ("Trafilatura_gtb03", "metadata.txt", "needs_review"),
])
def test_retained_outputs_are_read_only(task, filename, expected):
    path = TRIALS / f"{task}__no-skill__001/generated-output" / filename
    if not path.exists():
        pytest.skip("Retained experiment artifacts not present in this checkout")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    if task.startswith("PDFPlumber"):
        result = validate_pdfplumber_csv(path, EVAL / "pdfplumber/PDFPlumber_gtb02/context/groundtruth/PDFPlumber_02/gt.csv")
    elif task.startswith("Docling"):
        result = validate_docling_json(path)
    elif task.startswith("Remotion"):
        result = validate_remotion_wav(path)
    elif task.startswith("NeuroKit"):
        result = review_neurokit(path, path.parent.parent / "agent/tool-calls.jsonl")
    else:
        number = "01" if task.endswith("01") else "03"
        result = review_trafilatura(path, EVAL / f"trafilatura/{task}/context/groundtruth/Trafilatura_{number}/gt.txt", task)
    assert result["status"] == expected, result
    assert result["evidence"]["artifact" if task.startswith(("Docling", "Remotion", "NeuroKit")) else "actual"]["sha256"] == before
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    print(json.dumps({"task": task, "result": result}, ensure_ascii=True))
