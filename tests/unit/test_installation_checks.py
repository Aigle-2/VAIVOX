"""Unit tests for the installation checks an agent follows (ADR-0016)."""

from __future__ import annotations

import json
import sys
from dataclasses import replace

import pytest

import vaivox.main as main_module
from vaivox.infrastructure.config.settings import VaivoxConfiguration
from vaivox.infrastructure.diagnostics import installation
from vaivox.infrastructure.diagnostics.installation import (
    CheckStatus,
    InstallationFacts,
    collect_facts,
    evaluate,
)
from vaivox.infrastructure.vocabulary import vaicom_generator_core

READY = InstallationFacts(
    data_dir="C:/data",
    is_windows=True,
    dcs_dir="C:/DCS",
    live_menu_enabled=True,
    dcs_hook_installed=True,
    damaged_panel=None,
    voiceattack_dir="C:/VoiceAttack 2",
    plugin_dir="C:/Apps/VAIVOX",
    plugin_installed=True,
    duplicate_plugin_dir=None,
    vaicom_dir="C:/VAICOMPRO",
    vaicom_keywords_exported=True,
    stt_backend="elevenlabs",
    speech_model_missing=False,
    stt_key_name="ELEVENLABS_API_KEY",
    stt_key_present=True,
    command_count=1200,
    app_running=True,
    plugin_listening=True,
    api_enabled=True,
    api_actions_enabled=False,
)


def _problems(**changes):
    report = evaluate(replace(READY, **changes))
    problems = {check.id: check for check in report.checks if check.status is not CheckStatus.OK}
    return report, problems


def test_a_complete_installation_only_leaves_what_the_user_must_confirm():
    report, problems = _problems()

    assert report.nothing_missing
    assert list(problems) == ["push_to_talk"]
    assert problems["push_to_talk"].status is CheckStatus.UNKNOWN


@pytest.mark.parametrize(
    ("changes", "identifier", "status", "who"),
    [
        ({"dcs_dir": None}, "dcs", "missing", "user"),
        ({"voiceattack_dir": None}, "voiceattack", "missing", "user"),
        ({"plugin_installed": False}, "voiceattack_plugin", "missing", "agent"),
        ({"duplicate_plugin_dir": "C:/old"}, "voiceattack_plugin", "warning", "user"),
        ({"vaicom_dir": None}, "vaicom", "warning", "user"),
        ({"vaicom_keywords_exported": False}, "vaicom", "warning", "user"),
        ({"stt_key_present": False}, "speech_to_text", "missing", "user"),
        ({"speech_model_missing": True}, "speech_to_text", "warning", "agent"),
        ({"command_count": 0}, "commands", "warning", "agent"),
        ({"dcs_hook_installed": False}, "dcs_f10_menu", "warning", "agent"),
        ({"damaged_panel": "C:/DCS/panel.lua"}, "dcs_f10_menu", "warning", "user"),
        ({"app_running": False}, "vaivox_running", "warning", "agent"),
        ({"api_enabled": False}, "agent_access", "warning", "user"),
    ],
)
def test_each_problem_says_what_to_do_and_who_can(changes, identifier, status, who):
    report, problems = _problems(**changes)

    assert set(problems) == {identifier, "push_to_talk"}
    assert (problems[identifier].status, problems[identifier].who) == (status, who)
    assert problems[identifier].fix
    assert report.nothing_missing is (status != "missing")


def test_optional_features_turned_off_are_not_problems():
    _report, problems = _problems(
        live_menu_enabled=False, dcs_hook_installed=False, stt_key_name=None, stt_key_present=False
    )

    assert list(problems) == ["push_to_talk"]


@pytest.fixture
def computer(monkeypatch, tmp_path):
    """A computer with VoiceAttack and the plugin, and nothing listening."""
    voiceattack = tmp_path / "VoiceAttack 2"
    voiceattack.mkdir()
    (voiceattack / "VoiceAttack.exe").touch()
    plugin = tmp_path / "VoiceAttack2" / "Apps" / "VAIVOX"
    plugin.mkdir(parents=True)
    (plugin / "VaivoxVAPlugin.dll").touch()
    monkeypatch.setenv("VOICEATTACK_DIR", str(voiceattack))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("ELEVENLABS_API_KEY", "very-secret")
    monkeypatch.setattr(installation, "discover_dcs_install_dir", lambda: None)
    monkeypatch.setattr(vaicom_generator_core, "discover_vaicom_root", lambda: None)
    monkeypatch.setattr(installation, "is_listening", lambda _host, _port: False)
    (tmp_path / "settings.cfg").write_text("stt_backend=elevenlabs\n", encoding="utf-8")
    return tmp_path


def test_facts_are_read_from_the_computer(computer):
    facts = collect_facts(VaivoxConfiguration(str(computer), str(computer)))

    assert facts.voiceattack_dir == str(computer / "VoiceAttack 2")
    assert facts.plugin_installed
    assert facts.stt_key_present
    assert facts.dcs_dir is None


def test_command_line_writes_the_report_without_the_key(computer, monkeypatch, capsys):
    monkeypatch.setattr(main_module, "_resolve_app_path", lambda: str(computer))
    file = computer / "report.json"
    monkeypatch.setattr(sys, "argv", ["vaivox", "--check-install", str(file)])

    with pytest.raises(SystemExit) as exit_info:
        main_module.main()

    text = file.read_text(encoding="utf-8")
    assert exit_info.value.code == 1  # DCS is missing
    assert json.loads(text)["nothing_missing"] is False
    assert "very-secret" not in text

    # Without a file it prints, and the packaged app, which has no console, uses its data folder.
    main_module._check_install([])
    assert json.loads(capsys.readouterr().out)["version"]
    monkeypatch.setattr(sys, "stdout", None)
    main_module._check_install([])
    assert (computer / "VAIVOX" / "install_report.json").is_file()
