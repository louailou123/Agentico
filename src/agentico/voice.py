"""The microphone, open only while the talk keys are held, and the speech
model that can run on this PC."""

from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np
from freefall.audio import local_speech

from .recipients import PC_SPEECH

RATE = 24_000
BLOCK = 960  # 40 ms


class MicrophoneError(RuntimeError):
    """The message is for the user."""


class Recorder:
    """`on_pcm(bytes)` gets mono 16-bit sound at 24 kHz, `on_level(0..1)` how
    loud it is. Both are called on the sound driver's thread."""

    def __init__(self, on_pcm: Callable[[bytes], None], on_level: Callable[[float], None], sd=None) -> None:
        self.on_pcm, self.on_level = on_pcm, on_level
        self._sd = sd
        self._stream = None
        self._started = 0.0
        self._peak = 0

    def start(self) -> None:
        if self._sd is None:
            import sounddevice

            self._sd = sounddevice
        self._peak, self._started = 0, time.monotonic()
        try:
            self._stream = self._sd.RawInputStream(
                samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK, callback=self._heard
            )
            self._stream.start()
        except Exception as exc:  # PortAudioError, or no driver at all
            self._stream = None
            raise MicrophoneError(
                "No microphone could be opened. Plug one in, or allow it in Windows Settings > Privacy > Microphone."
            ) from exc

    def _heard(self, data, frames, when, status) -> None:
        pcm = bytes(data)
        loud = int(np.abs(np.frombuffer(pcm, np.int16).astype(np.int32)).max(initial=0))
        self._peak = max(self._peak, loud)
        self.on_level(min(1.0, loud / 12_000))
        self.on_pcm(pcm)

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    @property
    def silent(self) -> bool:
        """Not one sample of sound: muted, or blocked by Windows."""
        return self._peak == 0


def speech_model_ready() -> bool:
    return local_speech.runtime_available() and local_speech.installed(PC_SPEECH)


def speech_model_size() -> int:
    """Bytes to download."""
    return sum(size for _, size, _ in local_speech.MODELS[PC_SPEECH].files.values())


def install_speech_model(progress: Callable[[float], None]) -> None:
    """Download it from Hugging Face; every file is checked against a known
    hash. Raises LocalSpeechError with a message for the user."""
    folder = local_speech.model_dir(PC_SPEECH)
    for left in folder.glob("*.part"):  # of a download that was cut off
        left.unlink(missing_ok=True)
    local_speech.install(PC_SPEECH, progress)


def remove_speech_model() -> None:
    local_speech.remove(PC_SPEECH)
