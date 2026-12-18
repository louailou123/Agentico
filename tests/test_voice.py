"""The microphone, with a fake sound driver: no test records anybody."""

import numpy as np
import pytest

from agentico.voice import MicrophoneError, Recorder, speech_model_ready, speech_model_size


class FakeSound:
    def __init__(self, fail=False):
        self.fail, self.open, self.options = fail, False, None

    def RawInputStream(self, **options):  # noqa: N802
        if self.fail:
            raise OSError("no device")
        self.options = options
        return self

    def start(self):
        self.open = True

    def stop(self):
        self.open = False

    def close(self):
        self.open = False

    def hear(self, samples):
        self.options["callback"](np.array(samples, np.int16).tobytes(), len(samples), None, None)


def test_sends_what_the_engine_takes_and_closes_the_microphone():
    sd, pcm, levels = FakeSound(), [], []
    r = Recorder(pcm.append, levels.append, sd)
    assert not sd.open
    r.start()
    assert (sd.options["samplerate"], sd.options["channels"], sd.options["dtype"]) == (24000, 1, "int16")
    sd.hear([0, 6000, -12000])
    r.stop()
    assert pcm == [np.array([0, 6000, -12000], np.int16).tobytes()] and levels == [1.0]
    assert not sd.open and not r.silent


def test_a_muted_microphone_is_noticed():
    sd = FakeSound()
    r = Recorder(lambda _: None, lambda _: None, sd)
    r.start()
    sd.hear([0] * 960)
    r.stop()
    assert r.silent


def test_no_microphone_is_a_message_not_a_crash():
    r = Recorder(lambda _: None, lambda _: None, FakeSound(fail=True))
    with pytest.raises(MicrophoneError, match="microphone"):
        r.start()
    r.stop()


def test_this_pc_can_record_in_that_format():
    """Asks the driver; nothing is recorded."""
    import sounddevice as sd

    try:
        sd.query_devices(kind="input")
    except Exception:
        pytest.skip("no microphone here")
    sd.check_input_settings(samplerate=24000, channels=1, dtype="int16")


def test_the_speech_model_is_not_there_until_downloaded():
    assert not speech_model_ready()
    assert 100_000_000 < speech_model_size() < 400_000_000
