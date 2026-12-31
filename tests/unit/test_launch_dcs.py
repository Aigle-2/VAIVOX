"""Unit tests for the "Launch DCS" action (ADR-0017)."""

from __future__ import annotations

import ssl
import sys
from pathlib import Path

import pytest

from vaivox.application.launch_dcs import START_TIMEOUT_SECONDS, LaunchDcs
from vaivox.application.ports import FlightPrograms
from vaivox.infrastructure.config.settings import VaivoxConfiguration
from vaivox.infrastructure.dcs import flight_programs
from vaivox.infrastructure.dcs.flight_programs import WindowsFlightPrograms, is_older
from vaivox.infrastructure.dcs.hook_installer import DcsHookInstaller

STEAM_DCS = r"dcs_install_dir=F:\SteamLibrary\steamapps\common\DCSWorld"
STANDALONE_DCS = r"dcs_install_dir=C:\DCS World"


class FakePrograms:
    """A computer where VoiceAttack, then VAICOM, need some time to start."""

    def __init__(self, *, plugin_after=0, vaicom_after=0, dcs_running=False, problems=None):
        self.calls = []
        self.seconds = 0
        self.plugin_after = plugin_after
        self.vaicom_after = vaicom_after
        self.dcs_running = dcs_running
        self.problems = problems or {}

    def _do(self, name):
        self.calls.append(name)
        return self.problems.get(name)

    def dcs_is_running(self):
        return self.dcs_running

    def open_voiceattack(self):
        return self._do("voiceattack")

    def voiceattack_is_ready(self):
        return self.seconds >= self.plugin_after

    def vaicom_is_ready(self):
        return self.seconds >= self.vaicom_after

    def prepare_radio_panel(self):
        self.calls.append(f"panel@{self.seconds}")
        return self.problems.get("panel")

    def advice(self):
        return self.problems.get("advice", ())

    def open_srs(self):
        return self._do("srs")

    def open_dcs(self):
        return self._do("dcs")


class Reporter:
    def __init__(self):
        self.messages = []

    def report(self, message, level=None):
        self.messages.append(message)


def _launch(programs, *, answer=False, closing=False):
    asked = []

    def wait(seconds):
        programs.seconds += seconds
        return closing

    def start_anyway(problems):
        asked.append(list(problems))
        return answer

    reporter = Reporter()
    started = LaunchDcs(programs, reporter, wait).execute(start_anyway)
    return started, asked, reporter.messages


def test_dcs_starts_last_once_vaicom_has_written_its_files():
    programs = FakePrograms(plugin_after=2, vaicom_after=5)
    assert isinstance(programs, FlightPrograms)

    started, asked, _messages = _launch(programs)

    assert started
    assert asked == []
    assert programs.calls == ["voiceattack", "panel@5.0", "srs", "dcs"]


def test_nothing_is_opened_while_dcs_runs():
    programs = FakePrograms(dcs_running=True)

    started, _asked, _messages = _launch(programs)

    assert not started
    assert programs.calls == []


@pytest.mark.parametrize("answer", [True, False])
@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"plugin_after": 999}, "plugin does not answer"),
        ({"vaicom_after": 999}, "VAICOM did not start"),
        ({"problems": {"voiceattack": "VoiceAttack 2 was not found"}}, "not found"),
        ({"problems": {"panel": "panel not found"}}, "panel not found"),
    ],
)
def test_the_pilot_decides_when_something_is_not_ready(changes, expected, answer):
    programs = FakePrograms(**changes)

    started, asked, _messages = _launch(programs, answer=answer)

    assert len(asked) == 1
    assert len(asked[0]) == 1
    assert expected in asked[0][0]
    assert started is answer
    assert ("dcs" in programs.calls) is answer
    assert programs.seconds <= START_TIMEOUT_SECONDS


def test_advice_and_a_missing_srs_do_not_stop_the_flight():
    programs = FakePrograms(problems={"advice": ("SRS 2.5 is available",), "srs": "SRS not found"})

    started, asked, messages = _launch(programs)

    assert started
    assert asked == []
    assert {"SRS 2.5 is available", "SRS not found"} <= set(messages)


def test_closing_vaivox_while_waiting_opens_nothing_more():
    programs = FakePrograms(plugin_after=999)

    started, asked, _messages = _launch(programs, closing=True)

    assert not started
    assert asked == []
    assert programs.calls == ["voiceattack"]


def test_dcs_that_cannot_start_is_reported():
    started, _asked, messages = _launch(FakePrograms(problems={"dcs": "DCS was not found"}))

    assert not started
    assert messages[-1] == "DCS was not found"


@pytest.fixture
def opened(monkeypatch):
    """What would have been opened. Nothing really starts, and nothing is running."""
    targets = []
    monkeypatch.setattr(
        flight_programs, "_open", lambda *call: targets.append((call[0], *call[2:]))
    )
    monkeypatch.setattr(flight_programs, "_find_steam", lambda: Path("C:/Steam/steam.exe"))
    monkeypatch.setattr(flight_programs, "is_process_running", lambda _name: False)
    monkeypatch.setattr(flight_programs, "discover_dcs_install_dir", lambda: None)
    monkeypatch.setattr(flight_programs, "_find_srs_client", lambda: Path("C:/SRS/client.exe"))
    monkeypatch.setattr(
        flight_programs.vaicom_generator_core, "discover_vaicom_root", lambda: Path("C:/VAICOM")
    )
    return targets


def _programs(tmp_path, settings="", installer=None):
    (tmp_path / "settings.cfg").write_text(settings, encoding="utf-8")
    return WindowsFlightPrograms(VaivoxConfiguration(str(tmp_path), str(tmp_path)), installer)


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        (STEAM_DCS, (str(Path("C:/Steam/steam.exe")), "-applaunch 223750 --no-launcher")),
        (f"{STEAM_DCS}\ndcs_skip_launcher=false", ("steam://rungameid/223750", "")),
        (STANDALONE_DCS, (str(Path(r"C:\DCS World") / "bin" / "DCS.exe"), "--no-launcher")),
        (
            f"{STANDALONE_DCS}\ndcs_skip_launcher=false",
            (str(Path(r"C:\DCS World") / "bin" / "DCS.exe"), ""),
        ),
        (f"{STEAM_DCS}\ndcs_launch_target=C:\\my dcs.lnk", (r"C:\my dcs.lnk",)),
    ],
)
def test_dcs_is_opened_the_way_it_was_installed(tmp_path, opened, settings, expected):
    assert _programs(tmp_path, settings).open_dcs() is None
    assert opened == [expected]


def test_steam_opens_dcs_when_its_program_was_not_found(tmp_path, opened, monkeypatch):
    monkeypatch.setattr(flight_programs, "_find_steam", lambda: None)

    assert _programs(tmp_path, STEAM_DCS).open_dcs() is None
    assert opened == [("steam://rungameid/223750", "")]


def test_dcs_that_was_not_found_is_a_problem(tmp_path, opened):
    assert "not found" in _programs(tmp_path).open_dcs()
    assert opened == []


def test_srs_is_opened_only_when_asked(tmp_path, opened):
    assert _programs(tmp_path).open_srs() is None
    assert opened == []

    assert _programs(tmp_path, "launch_srs=true").open_srs() is None
    assert opened == [(str(Path("C:/SRS/client.exe")),)]


def test_a_running_program_is_not_opened_again(tmp_path, opened, monkeypatch):
    monkeypatch.setattr(flight_programs, "is_process_running", lambda _name: True)
    programs = _programs(tmp_path, "launch_srs=true")

    assert programs.open_voiceattack() is None
    assert programs.open_srs() is None
    assert opened == []


def test_vaicom_is_ready_once_its_port_is_open(tmp_path, opened, monkeypatch):
    class Result:
        stdout = "  UDP    0.0.0.0:334920         *:*\n"

    monkeypatch.setattr(flight_programs.subprocess, "run", lambda *_a, **_k: Result)
    programs = _programs(tmp_path)
    assert not programs.vaicom_is_ready()

    Result.stdout += "  UDP    0.0.0.0:33492          *:*\n"
    assert programs.vaicom_is_ready()


def test_the_flight_does_not_wait_for_a_vaicom_that_is_not_installed(tmp_path, opened, monkeypatch):
    monkeypatch.setattr(flight_programs.vaicom_generator_core, "discover_vaicom_root", lambda: None)
    monkeypatch.setattr(flight_programs, "_udp_port_is_open", lambda _port: False)

    assert _programs(tmp_path).vaicom_is_ready()


def test_only_a_failed_hook_is_a_problem(tmp_path):
    panel = tmp_path / "panel.lua"
    installer = DcsHookInstaller(panel)
    assert "panel not found" in _programs(tmp_path, installer=installer).prepare_radio_panel()

    panel.write_text("-- stock\n", encoding="utf-8")
    assert _programs(tmp_path, installer=installer).prepare_radio_panel() is None
    assert "VAIVOX_F10_HOOK" in panel.read_text(encoding="utf-8")
    assert _programs(tmp_path).prepare_radio_panel() is None  # live menu turned off


def test_outdated_programs_are_reported_unless_turned_off(tmp_path, opened, monkeypatch):
    monkeypatch.setattr(flight_programs, "_file_version", lambda _program: "2.4.1.0")
    latest = {"Penecruz/VAICOM-Community": "v2.4.1.0"}
    monkeypatch.setattr(
        flight_programs, "_latest_release", lambda name: latest.get(name, "2.5.0.1")
    )

    (advice,) = _programs(tmp_path).advice()
    assert "SRS 2.5.0.1 is available, you have 2.4.1.0" in advice

    monkeypatch.setattr(flight_programs, "_latest_release", lambda _name: pytest.fail("called"))
    assert _programs(tmp_path, "check_updates=false").advice() == []


def test_no_answer_from_github_is_not_a_problem(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("offline")

    monkeypatch.setattr(flight_programs.request, "urlopen", refuse)
    assert flight_programs._latest_release("some/repository") is None


@pytest.mark.skipif(sys.platform != "win32", reason="reads the Windows certificate stores")
def test_expired_intermediate_certificates_of_windows_are_not_loaded(monkeypatch):
    # Seen on 2026-12-31: an "ISRG Root X2" expired in 2025, cached by Windows, hid GitHub's own.
    stores = []
    read_store = ssl.enum_certificates

    def record(store):
        stores.append(store)
        return read_store(store)

    monkeypatch.setattr(ssl, "enum_certificates", record)
    context = flight_programs._tls_context()

    assert stores == ["ROOT"]
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname


@pytest.mark.parametrize(
    ("installed", "latest", "expected"),
    [
        ("2.4.1.0", "2.5.0.1", True),
        ("3.2.1.0", "v3.2.1.0", False),
        ("3.2.1.0", "v3.2.1", False),
        ("3.2.1.3", "v3.2.1.0", False),
        ("3.2.9.0", "v3.2.10.0", True),
    ],
)
def test_versions_are_compared_as_numbers(installed, latest, expected):
    assert is_older(installed, latest) is expected
