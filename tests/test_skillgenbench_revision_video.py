import os
import subprocess

import pytest

from datasets.skillgenbench_revision_video import fade_factor, validate_moviepy


def test_fade_envelope_fixed_boundaries():
    assert [fade_factor(t, 15) for t in [0, 1, 2, 7, 13, 14, 15]] == [0, .5, 1, 1, 1, .5, 0]


def test_missing_output_not_model_failure(tmp_path):
    result = validate_moviepy(tmp_path / 'input', tmp_path / 'output', 'MoviePy_gen02', ffmpeg='nonexistent')
    assert result['status'] == 'unavailable'


@pytest.mark.skipif(not os.environ.get('REVISION_FFMPEG'), reason='Optional synthetic ffmpeg integration')
def test_synthetic_fade_passes_and_unchanged_video_fails(tmp_path):
    ffmpeg = os.environ['REVISION_FFMPEG']
    source, faded = tmp_path / 'source.mp4', tmp_path / 'faded.mp4'
    subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=c=gray:s=160x120:r=25:d=8', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=8', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(source)], check=True, timeout=60)
    subprocess.run([ffmpeg, '-v', 'error', '-i', str(source), '-vf', 'fade=t=in:st=0:d=2,fade=t=out:st=6:d=2', '-af', 'afade=t=in:st=0:d=2,afade=t=out:st=6:d=2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(faded)], check=True, timeout=60)
    result = validate_moviepy(source, faded, 'MoviePy_gen02', ffmpeg=ffmpeg)
    assert result['status'] == 'passed', result
    result = validate_moviepy(source, source, 'MoviePy_gen02', ffmpeg=ffmpeg)
    assert result['status'] == 'failed', result
