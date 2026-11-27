"""Source-relative fade checks for the separately versioned local benchmark.

Requires ffmpeg and numpy. Never adjusts source media or solver output.
"""
import math
import re
import subprocess
from pathlib import Path


def _run(ffmpeg, args):
    p = subprocess.run([str(ffmpeg), '-v', 'error', *args], capture_output=True, timeout=90)
    if p.returncode:
        raise ValueError(p.stderr.decode('utf8', errors='replace')[-2000:])
    return p.stdout


def _metadata(ffmpeg, path):
    p = subprocess.run([str(ffmpeg), '-hide_banner', '-i', str(path)], capture_output=True, timeout=30)
    text = p.stderr.decode('utf8', errors='replace')
    duration = re.search(r'Duration: (\d+):(\d+):(\d+(?:\.\d+)?)', text)
    size = re.search(r'Video:.*?\b(\d{2,5})x(\d{2,5})\b', text)
    if not duration or not size:
        raise ValueError('Cannot determine video duration/dimensions')
    h, m, s = map(float, duration.groups())
    fps = re.search(r'Video:.*?([\d.]+) fps', text)
    if not fps:
        raise ValueError('Cannot determine source frame rate')
    return h * 3600 + m * 60 + s, tuple(map(int, size.groups())), 'Audio:' in text, float(fps.group(1))


def fade_factor(t, duration, seconds=2.0):
    return max(0.0, min(1.0, t / seconds, (duration - t) / seconds))


def validate_moviepy(source: Path, output: Path, task_id: str, *, ffmpeg: str):
    if not source.is_file() or not output.is_file():
        return {'status': 'unavailable', 'reason': 'Source or retained output missing', 'evidence': {}}
    try:
        import numpy as np
        duration, size, audio, fps = _metadata(ffmpeg, source)
        out_duration, out_size, out_audio, out_fps = _metadata(ffmpeg, output)
        evidence = {'source_duration': duration, 'output_duration': out_duration,
                    'source_dimensions': size, 'output_dimensions': out_size,
                    'protocol': 'relative-fade-v1', 'video_samples': [], 'audio_samples': []}
        failures = []
        evidence.update(source_fps=fps, output_fps=out_fps)
        if size != out_size or abs(duration - out_duration) > .15 or abs(fps - out_fps) > .1:
            failures.append('Duration, dimensions or frame rate changed')
        times = sorted(set([.5, 1., 1.5, 2., duration / 2, duration - 2, duration - 1.5, duration - 1, duration - .5]))
        for t in times:
            if not 0 < t < min(duration, out_duration):
                continue
            def frame(path):
                raw = _run(ffmpeg, ['-ss', str(t), '-i', str(path), '-frames:v', '1', '-vf', 'scale=64:36', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
                if len(raw) != 64 * 36 * 3:
                    raise ValueError('Incomplete decoded frame')
                return np.frombuffer(raw, dtype=np.uint8).astype(float)
            original, actual = frame(source), frame(output)
            factor = fade_factor(t, duration)
            mae = float(np.mean(np.abs(actual - original * factor)))
            item = {'time': t, 'factor': factor, 'source_mean': float(original.mean()), 'output_mean': float(actual.mean()), 'mae': mae}
            evidence['video_samples'].append(item)
            # Codec rounding and <1 frame timestamp alignment are tolerated;
            # thresholds are fixed for all candidates, independent of output values.
            if mae > 12:
                failures.append(f'Video envelope/content mismatch at {t:.3f}s')
        if audio and not out_audio:
            failures.append('Source audio track missing from output')
        if audio and out_audio:
            for t in [.5, 1., duration / 2, duration - 1., duration - .5]:
                def rms(path):
                    raw = _run(ffmpeg, ['-ss', str(t), '-i', str(path), '-t', '0.1', '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'])
                    samples = np.frombuffer(raw, dtype='<f4')
                    if len(samples) < 800 or not np.isfinite(samples).all():
                        raise ValueError('Insufficient or nonfinite decoded audio')
                    return float(np.sqrt(np.mean(samples.astype(float) ** 2)))
                original, actual = rms(source), rms(output)
                factor = fade_factor(t + .05, duration) if task_id == 'MoviePy_gen02' else 1.
                expected = original * factor
                evidence['audio_samples'].append({'time': t, 'source_rms': original, 'output_rms': actual, 'expected_rms': expected})
                if abs(actual - expected) > max(.003, expected * .35):
                    failures.append(f'Audio envelope mismatch at {t:.3f}s')
        return {'status': 'failed' if failures else 'passed', 'reason': '; '.join(failures) or 'Source-relative fade and decoded audio checks passed', 'evidence': evidence}
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as exc:
        return {'status': 'unavailable', 'reason': f'Decoder unavailable or failed: {exc}', 'evidence': {}}
