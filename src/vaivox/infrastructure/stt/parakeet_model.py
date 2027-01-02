"""Find or download the files of the local Parakeet model (ADR-0019)."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib import request

from vaivox.application.ports import SpeechToTextError
from vaivox.infrastructure.tls import tls_context

if TYPE_CHECKING:
    from vaivox.infrastructure.config.settings import VaivoxConfiguration

_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
_FILES = (
    "encoder.int8.onnx",
    "encoder.int8.weights",
    "decoder.int8.onnx",
    "joiner.int8.onnx",
    "tokens.txt",
)
_CHUNK = 1 << 20
_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class ParakeetModel:
    """A published model. A file that does not match ``sha256`` is refused."""

    archive: str
    sha256: str
    size: int

    @property
    def url(self) -> str:
        """Where the archive is published."""
        return _RELEASE + self.archive


# The archives Ogma uses, with the same checksums.
MODELS = {
    "v2": ParakeetModel(
        "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2",
        "32138e576b4f074155bb3c51f3a7c242c741948b5fce2c6e670cfbf43ccd4775",
        482423982,
    ),
    "v3": ParakeetModel(
        "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
        "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d",
        488140948,
    ),
}


def model_dir(config: VaivoxConfiguration) -> Path:
    """Return the folder of the configured model, whether or not it is complete."""
    chosen = config.get_setting("parakeet_model_dir").strip()
    if chosen:
        return Path(os.path.expandvars(chosen))
    name = config.get_setting("parakeet_model", "v2").strip().lower()
    return Path(config.app_data_location) / "models" / f"parakeet-{name}"


def missing_files(directory: Path) -> list[str]:
    """Return the model files that are not in ``directory``."""
    return [name for name in _FILES if not (directory / name).is_file()]


def obtain(model: ParakeetModel, directory: Path, report: Callable[[str], None]) -> None:
    """Download ``model`` into ``directory``, unless it is already there.

    The folder appears only once it is complete, so an interrupted download starts again.

    Args:
        model: The model to download.
        directory: Its folder, created here.
        report: Called with a message for the user as the download advances.

    Raises:
        SpeechToTextError: If the download fails or does not match the published file.
    """
    if not missing_files(directory):
        return
    archive = directory.with_name(directory.name + ".download")
    partial = directory.with_name(directory.name + ".part")
    try:
        directory.parent.mkdir(parents=True, exist_ok=True)
        report(f"Downloading the speech model, once only ({model.size // 1_000_000} MB) ...")
        _download(model, archive, report)
        report("Unpacking the speech model ...")
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir()
        _unpack(archive, partial)
        missing = missing_files(partial)
        if missing:
            raise SpeechToTextError(f"The speech model has no {', '.join(missing)}.")
        shutil.rmtree(directory, ignore_errors=True)
        partial.rename(directory)
    except (OSError, tarfile.TarError, EOFError) as error:
        raise SpeechToTextError(
            f"The speech model could not be downloaded: {error}. Restart VAIVOX to try again."
        ) from error
    finally:
        _remove(archive)


def _download(model: ParakeetModel, target: Path, report: Callable[[str], None]) -> None:
    digest = hashlib.sha256()
    done, step = 0, 0
    with (
        request.urlopen(model.url, timeout=_TIMEOUT_SECONDS, context=tls_context()) as response,
        target.open("wb") as file,
    ):
        while chunk := response.read(_CHUNK):
            done += len(chunk)
            if done > model.size:
                break
            file.write(chunk)
            digest.update(chunk)
            if done * 10 // model.size > step:
                step = done * 10 // model.size
                report(f"Speech model: {step * 10} %")
    if done < model.size:
        raise OSError("the connection was cut")
    if digest.hexdigest() != model.sha256:
        raise SpeechToTextError(
            "The speech model is not the expected file, so VAIVOX refused it. Your network may "
            "have replaced it, or its publisher did: try another connection, or a newer VAIVOX."
        )


def _unpack(archive: Path, directory: Path) -> None:
    """Extract the known files only, under their own name: no path of the archive is used."""
    with tarfile.open(archive, "r|bz2") as content:
        for member in content:
            name = member.name.rsplit("/", 1)[-1]
            source = content.extractfile(member) if member.isfile() and name in _FILES else None
            if source is not None:
                with source, (directory / name).open("wb") as file:
                    shutil.copyfileobj(source, file, _CHUNK)


def _remove(file: Path) -> None:
    try:
        file.unlink(missing_ok=True)
    except OSError as error:
        logging.warning("Could not remove %s: %s", file, error)
