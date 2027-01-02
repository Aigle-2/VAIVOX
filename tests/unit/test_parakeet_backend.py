"""The local Parakeet backend: its model is downloaded once, checked, and never half installed."""

from __future__ import annotations

import hashlib
import io
import math
import ssl
import sys
import tarfile
from types import SimpleNamespace

import pytest

from vaivox.application.ports import SpeechToTextError
from vaivox.infrastructure.config.settings import VaivoxConfiguration
from vaivox.infrastructure.stt import parakeet, parakeet_model
from vaivox.infrastructure.stt.parakeet import ParakeetBackend, is_steady
from vaivox.infrastructure.stt.parakeet_model import ParakeetModel, missing_files, model_dir, obtain

FILES = ("encoder.int8.onnx", "encoder.int8.weights", "decoder.int8.onnx", "joiner.int8.onnx")
SPEECH = [0.0] * 400 + [0.3 * math.sin(i) for i in range(400)]
NOISE = [0.001 * math.sin(i) for i in range(800)]


def make_archive(names=(*FILES, "tokens.txt")):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:bz2") as archive:
        for name in names:
            content = f"content of {name}".encode()
            member = tarfile.TarInfo(f"model/{name}")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return data.getvalue()


def serve(monkeypatch, body):
    requests = []

    def urlopen(url, timeout, context):
        assert context.verify_mode is ssl.CERT_REQUIRED
        requests.append(url)
        return io.BytesIO(body)

    monkeypatch.setattr(parakeet_model.request, "urlopen", urlopen)
    return requests


def published(body, **changes):
    values = {"sha256": hashlib.sha256(body).hexdigest(), "size": len(body), **changes}
    return ParakeetModel("model.tar.bz2", **values)


def make_config(tmp_path, settings=""):
    (tmp_path / "settings.cfg").write_text(settings, encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return VaivoxConfiguration(str(tmp_path), str(data_dir))


def install(directory):
    directory.mkdir(parents=True)
    for name in (*FILES, "tokens.txt"):
        (directory / name).write_bytes(b"x")


def fake_library(monkeypatch, result="", error=None):
    """Replace sherpa_onnx, and return the options the model is loaded with."""
    options = {}

    class Recognizer:
        @classmethod
        def from_transducer(cls, **given):
            if error is not None:
                raise error
            options.update(given)
            return cls()

        def create_stream(self):
            return SimpleNamespace(
                accept_waveform=lambda rate, samples: options.update(rate=rate),
                result=SimpleNamespace(text=result),
            )

        def decode_stream(self, stream):
            pass

    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OfflineRecognizer=Recognizer))
    return options


class Reporter:
    def __init__(self):
        self.messages = []

    def report(self, message, level=None):
        self.messages.append(message)


def test_the_model_is_downloaded_once(tmp_path, monkeypatch):
    body = make_archive()
    requests = serve(monkeypatch, body)
    said = []

    obtain(published(body), tmp_path / "models" / "v2", said.append)
    obtain(published(body), tmp_path / "models" / "v2", said.append)

    assert requests == [published(body).url]
    assert (tmp_path / "models" / "v2" / "tokens.txt").read_bytes() == b"content of tokens.txt"
    assert [entry.name for entry in (tmp_path / "models").iterdir()] == ["v2"]
    assert "Speech model: 100 %" in said


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"sha256": "0" * 64}, "not the expected file"),
        ({"size": 10}, "not the expected file"),
        ({"size": 1_000_000}, "connection was cut"),
    ],
)
def test_a_wrong_download_is_refused(tmp_path, monkeypatch, changes, message):
    body = make_archive()
    serve(monkeypatch, body)

    with pytest.raises(SpeechToTextError, match=message):
        obtain(published(body, **changes), tmp_path / "v2", lambda _message: None)

    assert list(tmp_path.iterdir()) == []


def test_an_incomplete_archive_installs_nothing(tmp_path, monkeypatch):
    body = make_archive(names=FILES)
    serve(monkeypatch, body)

    with pytest.raises(SpeechToTextError, match=r"tokens\.txt"):
        obtain(published(body), tmp_path / "v2", lambda _message: None)

    assert not (tmp_path / "v2").exists()


def test_an_interrupted_installation_starts_again(tmp_path, monkeypatch):
    body = make_archive()
    serve(monkeypatch, body)
    (tmp_path / "v2.part").mkdir()
    (tmp_path / "v2.part" / "old").write_bytes(b"x")
    (tmp_path / "v2").mkdir()
    (tmp_path / "v2" / "tokens.txt").write_bytes(b"old")

    obtain(published(body), tmp_path / "v2", lambda _message: None)

    assert missing_files(tmp_path / "v2") == []
    assert not (tmp_path / "v2" / "old").exists()
    assert (tmp_path / "v2" / "tokens.txt").read_bytes() == b"content of tokens.txt"


def test_no_path_of_the_archive_is_used(tmp_path, monkeypatch):
    body = make_archive(names=("../../evil.txt", "../tokens.txt", *FILES))
    serve(monkeypatch, body)

    obtain(published(body), tmp_path / "models" / "v2", lambda _message: None)

    assert sorted(entry.name for entry in tmp_path.rglob("*")) == sorted(
        ["models", "v2", "tokens.txt", *FILES]
    )


def test_the_model_is_loaded_from_the_data_folder(tmp_path, monkeypatch):
    config = make_config(tmp_path, "parakeet_model=v3\nparakeet_threads=2\n")
    install(model_dir(config))
    options = fake_library(monkeypatch)

    ParakeetBackend(config, None).load()

    assert model_dir(config) == tmp_path / "data" / "models" / "parakeet-v3"
    assert options["encoder"] == str(model_dir(config) / "encoder.int8.onnx")
    assert options["num_threads"] == 2


def test_the_model_of_ogma_can_be_used(tmp_path, monkeypatch):
    config = make_config(tmp_path, f"parakeet_model_dir={tmp_path / 'ogma'}\n")
    install(tmp_path / "ogma")
    options = fake_library(monkeypatch)

    ParakeetBackend(config, None).load()

    assert options["tokens"] == str(tmp_path / "ogma" / "tokens.txt")


def test_a_chosen_folder_is_never_filled(tmp_path, monkeypatch):
    requests = serve(monkeypatch, make_archive())
    fake_library(monkeypatch)
    config = make_config(tmp_path, f"parakeet_model_dir={tmp_path / 'ogma'}\n")

    with pytest.raises(SpeechToTextError, match="parakeet_model_dir"):
        ParakeetBackend(config, None).load()

    assert requests == []
    assert not (tmp_path / "ogma").exists()


def test_the_download_is_shown(tmp_path, monkeypatch):
    body = make_archive()
    serve(monkeypatch, body)
    fake_library(monkeypatch)
    monkeypatch.setitem(parakeet_model.MODELS, "v2", published(body))
    reporter = Reporter()

    ParakeetBackend(make_config(tmp_path), None, reporter).load()

    assert reporter.messages[0].startswith("Downloading the speech model")


def test_an_unknown_model_is_refused(tmp_path, monkeypatch):
    fake_library(monkeypatch)

    with pytest.raises(SpeechToTextError, match="v2, v3"):
        ParakeetBackend(make_config(tmp_path, "parakeet_model=v9\n"), None).load()


def test_a_missing_library_is_explained(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)

    with pytest.raises(SpeechToTextError, match="sherpa-onnx"):
        ParakeetBackend(make_config(tmp_path), None).load()


def test_a_model_that_does_not_load_is_explained(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    install(model_dir(config))
    fake_library(monkeypatch, error=RuntimeError("bad model"))

    with pytest.raises(SpeechToTextError, match="bad model"):
        ParakeetBackend(config, None).load()


@pytest.mark.parametrize(
    ("heard", "samples", "expected"),
    [
        (" Request rejoin. ", SPEECH, "Request rejoin."),
        ("Yes.", SPEECH, "Yes."),
        ("Yeah.", NOISE, ""),
        ("Mm-hmm.", NOISE, ""),
        ("Gear up.", NOISE, "Gear up."),
        ("Yeah.", [], ""),
    ],
)
def test_the_noise_of_the_microphone_is_not_a_command(
    tmp_path, monkeypatch, heard, samples, expected
):
    config = make_config(tmp_path)
    install(model_dir(config))
    fake_library(monkeypatch, result=heard)
    monkeypatch.setattr(parakeet, "read_audio", lambda _path: (samples, 16000))
    backend = ParakeetBackend(config, None)
    backend.load()

    assert backend.transcribe("audio.wav").text == expected


def test_transcribing_before_loading_is_an_error(tmp_path):
    with pytest.raises(SpeechToTextError):
        ParakeetBackend(make_config(tmp_path), None).transcribe("audio.wav")


def test_silence_is_steady_and_speech_is_not():
    assert is_steady([0.0] * 5)
    assert is_steady(NOISE)
    assert not is_steady(SPEECH)
