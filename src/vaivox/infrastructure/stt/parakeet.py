"""Local Parakeet speech-to-text adapter, on the processor (ADR-0019).

The same model and library as Ogma's voice ATC. ``sherpa_onnx`` and ``soundfile`` are imported
lazily, so the module imports without the ``app`` extra.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vaivox.application.ports import SpeechToTextError, StatusReporter
from vaivox.domain.reconciliation.model import Transcription
from vaivox.infrastructure.stt.parakeet_model import MODELS, missing_files, model_dir, obtain

if TYPE_CHECKING:
    from vaivox.infrastructure.config.settings import VaivoxConfiguration
    from vaivox.infrastructure.stt.keyterms import SttKeyterms

_BLANK_PENALTY = 1.0
"""Above 0, fewer short words are swallowed. The value Ogma uses."""

_FILLERS = frozenset(
    (
        *("yeah", "yes", "no", "okay", "ok", "right", "so", "oh", "i", "you"),
        *("uh", "um", "mm", "mhm", "hmm", "mm-hmm", "uh-huh", "hey", "bye", "thank you"),
    )
)
"""What Parakeet writes when it hears only the noise of the microphone."""


class ParakeetBackend:
    """On-device Parakeet backend: no graphics card, no key, nothing sent."""

    provider_name = "parakeet"

    def __init__(
        self,
        config: VaivoxConfiguration,
        _keyterms: SttKeyterms,
        reporter: StatusReporter | None = None,
    ) -> None:
        """Store configuration; the model is loaded in :meth:`load`.

        Args:
            config: The effective application configuration.
            _keyterms: Unused: favoring words did not improve this model (ADR-0019).
            reporter: Where to show the progress of the download.
        """
        self.config = config
        self.recognizer: Any = None
        self._reporter = reporter

    def load(self) -> None:
        """Load the model, after downloading it the first time.

        Raises:
            SpeechToTextError: If the library or the model is missing.
        """
        try:
            import sherpa_onnx
        except ImportError as import_error:
            raise SpeechToTextError(
                "The parakeet backend requires sherpa-onnx: run `uv sync --extra app`."
            ) from import_error

        directory = self._model_directory()
        threads = self.config.get_int_setting("parakeet_threads", 4, min_value=1, max_value=32)
        logging.info("Loading Parakeet from %s, threads=%s ...", directory, threads)
        try:
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(directory / "encoder.int8.onnx"),
                decoder=str(directory / "decoder.int8.onnx"),
                joiner=str(directory / "joiner.int8.onnx"),
                tokens=str(directory / "tokens.txt"),
                num_threads=threads,
                blank_penalty=_BLANK_PENALTY,
                model_type="nemo_transducer",
            )
        except Exception as error:
            raise SpeechToTextError(f"Parakeet could not be loaded: {error}") from error

    def transcribe(self, audio_path: str) -> Transcription:
        """Transcribe ``audio_path`` with the loaded model.

        Args:
            audio_path: Path to the recorded audio file.

        Returns:
            The transcript, empty for a recording without speech.
        """
        if self.recognizer is None:
            raise SpeechToTextError("Parakeet is not loaded.")
        samples, sample_rate = read_audio(audio_path)
        if len(samples) == 0:
            return Transcription(text="")
        stream = self.recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        self.recognizer.decode_stream(stream)
        text = stream.result.text.strip()
        if text.strip(" .,!?").lower() in _FILLERS and is_steady(samples):
            return Transcription(text="")
        return Transcription(text=text)

    def _model_directory(self) -> Path:
        name = self.config.get_setting("parakeet_model", "v2").strip().lower()
        model = MODELS.get(name)
        if model is None:
            raise SpeechToTextError(
                f"Unsupported parakeet_model '{name}'. Supported: {', '.join(MODELS)}."
            )
        directory = model_dir(self.config)
        if self.config.get_setting("parakeet_model_dir").strip():
            missing = missing_files(directory)
            if missing:
                raise SpeechToTextError(
                    f"parakeet_model_dir ({directory}) has no {', '.join(missing)}."
                )
            return directory
        obtain(model, directory, self._report)
        return directory

    def _report(self, message: str) -> None:
        logging.info(message)
        if self._reporter is not None:
            self._reporter.report(message)


def read_audio(audio_path: str) -> tuple[Any, int]:
    """Return the samples of a recording, in mono, and its sample rate."""
    import soundfile

    samples, sample_rate = soundfile.read(audio_path, dtype="float32", always_2d=True)
    return samples[:, 0], int(sample_rate)


def is_steady(samples: Sequence[float]) -> bool:
    """Return whether the sound level hardly changes: nobody spoke."""
    size = max(1, len(samples) // 20)
    levels = sorted(
        math.sqrt(math.fsum(float(x) * float(x) for x in samples[i : i + size]) / size)
        for i in range(0, len(samples) - size + 1, size)
    )
    return levels[-1] < 0.0015 or levels[-1] < 3 * levels[len(levels) // 4]
