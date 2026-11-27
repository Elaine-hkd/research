import wave

import pytest

from datasets.skillgenbench_regrade import compare_wav, run


def test_regrade_rejects_original_destination_before_writing(tmp_path):
    package, logs = tmp_path / 'package', tmp_path / 'logs'
    package.mkdir()
    logs.mkdir()
    with pytest.raises(ValueError, match='outside'):
        run(package, logs, package / 'revised')
    assert list(package.iterdir()) == []


def test_wav_reference_uses_pcm_and_parameters(tmp_path):
    a, b = tmp_path / 'a.wav', tmp_path / 'b.wav'
    def save(path, frames):
        with wave.open(str(path), 'wb') as f:
            f.setparams((1, 2, 44100, 0, 'NONE', 'not compressed'))
            f.writeframes(frames)
    save(a, b'\x01\x00' * 100)
    save(b, b'\x01\x00' * 100)
    assert compare_wav(a, b)['status'] == 'passed'
    save(b, b'\x02\x00' * 100)
    assert compare_wav(a, b)['status'] == 'failed'
    assert compare_wav(tmp_path / 'missing', b)['status'] == 'unavailable'
