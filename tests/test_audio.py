from dataclasses import replace

from src.audio import VADBuffer
from src.config import settings


def test_vad_processes_speech_after_initial_silence():
    vad = VADBuffer(replace(settings, vad_endpoint_seconds=0.032))
    silence = bytes(vad.frame_size)
    speech = b"\x01\x00" * (vad.frame_size // 2)
    vad._is_speech = lambda frame: frame == speech

    vad.append(silence)
    assert vad.process() == []

    for _ in range(4):
        vad.append(speech)
        assert vad.process() == []

    vad.append(silence)
    utterances = vad.process()
    assert len(utterances) == 1
    assert len(utterances[0]) >= vad.frame_size * 4
