"""Offline, versioned regrade. No agent, API credentials, or paid calls.

python -m datasets.skillgenbench_regrade --output reports/skillgenbench-revision-v1
"""
import argparse
import hashlib
import json
import wave
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = '4e23915c65f0f1e7c8bacea00feb33974d936ef9'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(paths):
    result = {}
    for base in paths:
        for path in sorted(base.rglob('*')):
            if path.is_file():
                result[str(path)] = sha(path)
    return result


def _result(status, reason, **evidence):
    return dict(status=status, reason=reason, evidence=evidence)


def compare_pdf(actual, reference):
    import pdfplumber
    if not actual.is_file():
        return _result('unavailable', 'Retained output missing')
    with pdfplumber.open(actual) as a, pdfplumber.open(reference) as b:
        def normalized(page):
            return (' '.join((page.extract_text() or '').split()), round(page.width, 2), round(page.height, 2))
        valid = len(a.pages) == len(b.pages) == 8 and all(normalized(x) == normalized(y) for x, y in zip(a.pages, b.pages))
        return _result('passed' if valid else 'failed', 'Compare current input pages 8–15: page count, geometry and text', actual_pages=len(a.pages), reference_pages=len(b.pages))


def compare_wav(actual, reference):
    if not actual.is_file():
        return _result('unavailable', 'Retained output missing')
    with wave.open(str(actual)) as a, wave.open(str(reference)) as b:
        same = a.getparams() == b.getparams() and a.readframes(a.getnframes()) == b.readframes(b.getnframes())
    return _result('passed' if same else 'failed', 'Lossless identity against this task input audio')


def run(package, logs, output, ffmpeg=None):
    from datasets.skillgenbench_revision_assets import build_assets
    from datasets.skillgenbench_revision_formats import validate_pdfplumber_csv, validate_docling_json, validate_remotion_wav, review_neurokit, review_trafilatura
    from datasets.skillgenbench_revision_video import validate_moviepy
    package, logs, output = map(lambda p: Path(p).resolve(), (package, logs, output))
    for protected in (package, logs):
        if output == protected or protected in output.parents:
            raise ValueError('Revision destination must be outside original package and logs')
    if (output / 'report.json').exists():
        raise FileExistsError('Completed revision is immutable; choose a fresh output directory')
    original_roots = [package, logs]
    old_logs = logs.with_name('skillgenbench-noskill15-flash-3x')
    if old_logs.is_dir():
        original_roots.append(old_logs)
    before = inventory(original_roots)
    output.mkdir(parents=True, exist_ok=True)
    assets = build_assets(package, output / 'assets')
    rows = json.loads((package / 'index.json').read_text(encoding='utf8'))
    if isinstance(rows, dict):
        rows = rows['tasks']
    records = []
    for row in rows:
        task = row['id']
        trial = logs / 'trials' / f'{task}__no-skill__001'
        if not (trial / 'result.json').exists():
            trial = old_logs / 'trials' / f'{task}__no-skill__001'
        original = json.loads((trial / 'result.json').read_text(encoding='utf8'))
        bundle = package / row['evaluation_path']
        saved = trial / 'generated-output'
        label = 'checker_incompatible'
        action = 'no_paid_rerun_needed_for_retained_artifact'
        if task in ('SoundFile_gen01', 'Docling_gen01'):
            label, action = 'asset_invalid', 'requires_new_input_and_rerun'
            result = _result('asset_invalid', assets['tasks'][task]['reason'])
        elif task == 'SoundFile_gen03':
            result = compare_wav(saved / 'output.wav', output / 'assets/groundtruth/SoundFile_gen03/SoundFile_gen03_input.wav')
        elif task == 'PyPDF2_gen01':
            result = compare_pdf(saved / 'range.pdf', output / 'assets/groundtruth/PyPDF2_gen01/range.pdf')
        elif task == 'PDFPlumber_gtb02':
            references = list((bundle / 'context/groundtruth').rglob('*.csv'))
            result = validate_pdfplumber_csv(saved / 'pdf_tables.csv', references[0])
        elif task == 'Docling_gen03':
            result = validate_docling_json(saved / 'tables_output.json')
            result['evidence']['retention_note'] = 'Live snapshot recovered before cleanup; equality to final scored file not proven'
            if result['status'] == 'passed':
                result['status'] = 'needs_review'
                result['reason'] += '; final-output provenance unverified'
        elif task == 'Remotion_gen01':
            result = validate_remotion_wav(saved / 'output.wav')
        elif task.startswith('MoviePy_'):
            source = next((bundle / 'context/input').glob('*.webm'))
            result = validate_moviepy(source, saved / 'faded_output.mp4', task, ffmpeg=ffmpeg) if ffmpeg else _result('unavailable', 'ffmpeg required')
        elif task == 'NeuroKit_gen01':
            result = review_neurokit(saved / 'eda_decomposition.png', trial / 'agent/tool-calls.jsonl')
        elif task.startswith('Trafilatura'):
            label = 'content_disputed'
            references = list((bundle / 'context/groundtruth').rglob('gt.txt'))
            filename = 'article_text.txt' if task.endswith('01') else 'metadata.txt'
            result = review_trafilatura(saved / filename, references[0], task)
        elif task == 'Crawl4AI_gen02':
            result = _result('unavailable', 'Size-only screenshot criterion withdrawn; actual screenshot was not retained')
            action = 'rerun_required_after_screenshot_checker_validation'
        else:
            label = 'unchanged'
            result = _result('original_pass', 'Original successful score retained; artifact not independently regraded')
        if result['status'] == 'needs_review':
            action = 'human_review_before_any_paid_rerun'
        if result['status'] == 'unavailable' and task != 'Crawl4AI_gen02':
            action = 'repair_local_regrade_or_recover_artifact_before_paid_rerun'
        files = {str(p.relative_to(saved)): {'sha256': sha(p), 'size_bytes': p.stat().st_size} for p in saved.rglob('*') if p.is_file()} if saved.exists() else {}
        records.append({'task_id': task, 'audit_label': label, 'original_reward': original.get('reward'), 'original_result': str(trial / 'result.json'), 'revised': result, 'next_action': action, 'retained_outputs': files})
    after = inventory(original_roots)
    if before != after:
        raise RuntimeError('Original package or experiment changed during offline regrade')
    counts = dict(Counter(r['revised']['status'] for r in records))
    report = {'revision': 'local-skillgenbench-v1', 'upstream_revision': PIN,
              'scope': 'Post-hoc diagnostic revision; not official leaderboard or unbiased held-out estimate',
              'original_passed': 2, 'original_total': 15, 'original_pass_rate': 2 / 15,
              'status_counts': counts, 'new_paid_calls': 0, 'original_inventory_unchanged': True,
              'validator_code_sha256': {name: sha(Path(__file__).with_name(name)) for name in ('skillgenbench_regrade.py', 'skillgenbench_revision_assets.py', 'skillgenbench_revision_formats.py', 'skillgenbench_revision_video.py')},
              'decoder_sha256': sha(Path(ffmpeg)) if ffmpeg and Path(ffmpeg).is_file() else None,
              'limitations': ['Artifact checks do not independently establish required library usage.', 'Unresolved and unavailable tasks have no revised numeric reward.', 'Docling_gen03 recovered snapshot lacks proof of final equality.'],
              'tasks': records}
    (output / 'original-inventory.json').write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding='utf8')
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    lines = ['# SkillGenBench local revision v1', '', 'Original official score: **2/15 (13.33%)**, unchanged.', '',
             'This post-hoc diagnostic is not an official or independent benchmark result. No new paid calls.', '',
             '| Task | Audit label | Revised artifact status | Next action |', '|---|---|---|---|']
    for record in records:
        lines.append(f"| {record['task_id']} | {record['audit_label']} | {record['revised']['status']} | {record['next_action']} |")
    lines += ['', 'Status counts: ' + json.dumps(counts), '', 'See report.json for criteria, measurements, hashes and provenance. Original source/data/log inventory verified unchanged.', '', 'Do not replace the original 2/15 with a fraction excluding unresolved tasks. New assets require a separately identified future run.']
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, default=ROOT / 'data/skillgenbench-noskill15-complete')
    parser.add_argument('--logs', type=Path, default=ROOT / 'logs/exp/skillgenbench/dsh/deepseek-flash/skillgenbench-noskill15-flash-1x')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--ffmpeg')
    args = parser.parse_args()
    report = run(args.package, args.logs, args.output, args.ffmpeg)
    print(json.dumps({'original': '2/15', 'revision_status_counts': report['status_counts'], 'new_paid_calls': 0}))


if __name__ == '__main__':
    main()
