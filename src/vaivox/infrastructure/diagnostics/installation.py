"""Check a VAIVOX installation and say what remains to be done (ADR-0016).

Made for an AI agent installing VAIVOX, and useful to people too. :func:`collect_facts` looks at
the computer without changing anything; :func:`evaluate` turns the facts into steps, each with
who can do it. API keys are only reported as present or absent.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from vaivox import __version__
from vaivox.infrastructure.config.settings import VaivoxConfiguration
from vaivox.infrastructure.dcs.flight_programs import (
    DUPLICATE_VAICOM_CODE,
    is_listening,
    repair_panel_advice,
)
from vaivox.infrastructure.dcs.hook_installer import (
    discover_dcs_install_dir,
    discover_panel_path,
    has_duplicate_vaicom_code,
)
from vaivox.infrastructure.stt.parakeet_model import missing_files, model_dir
from vaivox.infrastructure.vocabulary import vaicom_generator_core
from vaivox.infrastructure.vocabulary.command_catalog import load_command_catalog

_PLUGIN_DLL = "VaivoxVAPlugin.dll"
_LOCAL_BACKENDS = ("parakeet", "faster_whisper")
_GUIDE = "https://github.com/Aigle-2/VAIVOX/blob/main"
_VAICOM_GUIDE = f"{_GUIDE}/VAICOM%20PRO/VAICOM_INTEGRATION.md"


class CheckStatus(StrEnum):
    """The result of one check."""

    OK = "ok"
    MISSING = "missing"
    """VAIVOX cannot work without it."""
    WARNING = "warning"
    """VAIVOX works with limits, or something is not running right now."""
    UNKNOWN = "unknown"
    """It cannot be checked from outside: ask the user."""


class Actor(StrEnum):
    """Who can do the step."""

    AGENT = "agent"
    USER = "user"


@dataclass(frozen=True)
class Check:
    """One check, with the step to take when it is not ``ok``."""

    id: str
    status: CheckStatus
    detail: str
    fix: str | None = None
    who: Actor | None = None


@dataclass(frozen=True)
class InstallationReport:
    """The result of every check.

    Attributes:
        version: The VAIVOX version that ran the checks.
        nothing_missing: Whether no check is ``missing``. Warnings and unknowns may remain.
        data_dir: Where the user's settings, logs, and generated files are.
        checks: The checks, in installation order.
    """

    version: str
    nothing_missing: bool
    data_dir: str
    checks: tuple[Check, ...]


@dataclass(frozen=True)
class InstallationFacts:
    """What was found on this computer."""

    data_dir: str
    is_windows: bool
    dcs_dir: str | None
    live_menu_enabled: bool
    dcs_hook_installed: bool
    damaged_panel: str | None
    voiceattack_dir: str | None
    plugin_dir: str
    plugin_installed: bool
    duplicate_plugin_dir: str | None
    vaicom_dir: str | None
    vaicom_keywords_exported: bool
    stt_backend: str
    stt_key_name: str | None
    stt_key_present: bool
    speech_model_missing: bool
    command_count: int
    app_running: bool
    plugin_listening: bool
    api_enabled: bool
    api_actions_enabled: bool


def check_installation(config: VaivoxConfiguration) -> InstallationReport:
    """Look at this computer and return the report. Nothing is changed."""
    return evaluate(collect_facts(config))


def collect_facts(config: VaivoxConfiguration) -> InstallationFacts:
    """Gather what :func:`evaluate` needs, without changing anything."""
    dcs_dir = config.get_setting("dcs_install_dir").strip() or discover_dcs_install_dir()
    panel = discover_panel_path(dcs_dir)
    voiceattack_dir = vaicom_generator_core.discover_voiceattack_dir()
    plugin_dir = Path(os.getenv("APPDATA", "")) / "VoiceAttack2" / "Apps" / "VAIVOX"
    duplicate = voiceattack_dir / "Apps" / "VAIVOX" if voiceattack_dir else None
    vaicom_dir = vaicom_generator_core.discover_vaicom_root()
    backend = config.get_stt_backend()
    key_name = (
        None
        if backend in _LOCAL_BACKENDS
        else config.get_provider_setting(backend, "api_key_env", f"{backend.upper()}_API_KEY")
    )
    return InstallationFacts(
        data_dir=config.app_data_location,
        is_windows=sys.platform == "win32",
        dcs_dir=str(dcs_dir) if panel else None,
        live_menu_enabled=config.get_bool_setting("vaicom_f10_live_menu", True),
        dcs_hook_installed=panel is not None and _contains(panel, b"VAIVOX_F10_HOOK"),
        damaged_panel=str(panel) if panel and has_duplicate_vaicom_code(panel) else None,
        voiceattack_dir=str(voiceattack_dir) if voiceattack_dir else None,
        plugin_dir=str(plugin_dir),
        plugin_installed=(plugin_dir / _PLUGIN_DLL).is_file(),
        duplicate_plugin_dir=(
            str(duplicate) if duplicate and (duplicate / _PLUGIN_DLL).is_file() else None
        ),
        vaicom_dir=str(vaicom_dir) if vaicom_dir else None,
        vaicom_keywords_exported=vaicom_dir is not None
        and any((vaicom_dir / "Export" / f"keywords.{kind}").is_file() for kind in ("txt", "html")),
        stt_backend=backend,
        stt_key_name=key_name,
        stt_key_present=key_name is not None and _environment_variable_is_set(key_name),
        speech_model_missing=backend == "parakeet" and bool(missing_files(model_dir(config))),
        command_count=len(load_command_catalog(config.app_data_location)),
        app_running=is_listening(config.get_control_host(), config.get_control_port()),
        plugin_listening=is_listening(config.get_voiceattack_host(), config.get_voiceattack_port()),
        api_enabled=config.get_bool_setting("api_enabled", False),
        api_actions_enabled=config.get_bool_setting("api_actions_enabled", False),
    )


def evaluate(facts: InstallationFacts) -> InstallationReport:
    """Turn ``facts`` into checks, in the order the installation is done."""
    checks = (
        _check(
            "windows",
            facts.is_windows,
            "Windows",
            "VAIVOX only runs on Windows",
            "Continue on the Windows computer that runs DCS.",
            Actor.USER,
        ),
        _check(
            "dcs",
            facts.dcs_dir is not None,
            f"DCS World found in {facts.dcs_dir}",
            "DCS World was not found",
            "Install DCS World. If it is installed, set dcs_install_dir in settings.cfg.",
            Actor.USER,
        ),
        _check(
            "voiceattack",
            facts.voiceattack_dir is not None,
            f"VoiceAttack 2 found in {facts.voiceattack_dir}. Version 2.1.8 or later is required.",
            "VoiceAttack 2 was not found",
            "Install VoiceAttack 2, version 2.1.8 or later. If it is in an unusual folder, set the "
            "VOICEATTACK_DIR environment variable to that folder.",
            Actor.USER,
        ),
        _vaicom_check(facts),
        _plugin_check(facts),
        _speech_check(facts),
        Check(
            "push_to_talk",
            CheckStatus.UNKNOWN,
            "The push-to-talk buttons and the VoiceAttack options cannot be read from outside",
            "Ask the user to confirm: speech recognition is off and plugins are enabled in "
            "VoiceAttack, and each push-to-talk button calls the VAIVOX plugin. Guide: "
            f"{_VAICOM_GUIDE}",
            Actor.USER,
        ),
        _check(
            "vaivox_running",
            facts.app_running,
            "VAIVOX is running",
            "VAIVOX is not running",
            "Start VAIVOX.",
            Actor.AGENT,
            CheckStatus.WARNING,
        ),
        _check(
            "voiceattack_plugin_running",
            facts.plugin_listening,
            "The VAIVOX plugin answers in VoiceAttack",
            "The VAIVOX plugin does not answer: VoiceAttack is closed, or plugins are not enabled",
            "Start VoiceAttack and enable plugins (Options > General > Enable Plugin Support).",
            Actor.USER,
            CheckStatus.WARNING,
        ),
        _check(
            "commands",
            facts.command_count > 0,
            f"{facts.command_count} commands were read from VAICOM",
            "The VAICOM commands have not been read yet",
            "Start VAIVOX: it reads them in the background.",
            Actor.AGENT,
            CheckStatus.WARNING,
        ),
        _dcs_hook_check(facts),
        _agent_access_check(facts),
    )
    return InstallationReport(
        version=__version__,
        nothing_missing=all(check.status is not CheckStatus.MISSING for check in checks),
        data_dir=facts.data_dir,
        checks=checks,
    )


def _check(
    identifier: str,
    passed: bool,
    detail: str,
    problem: str,
    fix: str,
    who: Actor,
    status: CheckStatus = CheckStatus.MISSING,
) -> Check:
    if passed:
        return Check(identifier, CheckStatus.OK, detail)
    return Check(identifier, status, problem, fix, who)


def _vaicom_check(facts: InstallationFacts) -> Check:
    if facts.vaicom_dir is None:
        return Check(
            "vaicom",
            CheckStatus.WARNING,
            "VAICOM Community was not found: only the user's own VoiceAttack commands will work",
            "Install VAICOM Community: https://github.com/Penecruz/VAICOM-Community",
            Actor.USER,
        )
    return _check(
        "vaicom",
        facts.vaicom_keywords_exported,
        f"VAICOM found in {facts.vaicom_dir}, with its keywords exported",
        f"VAICOM found in {facts.vaicom_dir}, but its keywords are not exported",
        f"Follow step 4 of {_VAICOM_GUIDE}",
        Actor.USER,
        CheckStatus.WARNING,
    )


def _plugin_check(facts: InstallationFacts) -> Check:
    if facts.duplicate_plugin_dir is not None:
        return Check(
            "voiceattack_plugin",
            CheckStatus.WARNING,
            f"A copy of the VAIVOX plugin is in the program folder: {facts.duplicate_plugin_dir}",
            "Close VoiceAttack and run 'Install VAIVOX VoiceAttack Plugin.exe', which removes it.",
            Actor.USER,
        )
    return _check(
        "voiceattack_plugin",
        facts.plugin_installed,
        f"The VAIVOX plugin is in {facts.plugin_dir}",
        "The VAIVOX plugin is not installed",
        "With VoiceAttack closed, copy the content of VoiceAttack\\Apps\\VAIVOX, from the VAIVOX "
        f"release folder, to {facts.plugin_dir}",
        Actor.AGENT,
    )


def _speech_check(facts: InstallationFacts) -> Check:
    if facts.speech_model_missing:
        return Check(
            "speech_to_text",
            CheckStatus.WARNING,
            "Speech is recognized on this computer, but the speech model is not there yet",
            "Start VAIVOX: it downloads the model once (480 MB). If parakeet_model_dir is set in "
            "settings.cfg, check that folder instead.",
            Actor.AGENT,
        )
    if facts.stt_key_name is None:
        return Check(
            "speech_to_text", CheckStatus.OK, "Speech is recognized on this computer, without a key"
        )
    return _check(
        "speech_to_text",
        facts.stt_key_present,
        f"{facts.stt_backend} is selected and {facts.stt_key_name} is set (not tested)",
        f"{facts.stt_backend} is selected but {facts.stt_key_name} is not set",
        "Ask the user to run 'Set STT API Key.cmd' themselves and never to paste the key in the "
        "chat. Then restart VAIVOX.",
        Actor.USER,
    )


def _dcs_hook_check(facts: InstallationFacts) -> Check:
    if facts.damaged_panel is not None:
        return Check(
            "dcs_f10_menu",
            CheckStatus.WARNING,
            DUPLICATE_VAICOM_CODE,
            repair_panel_advice(Path(facts.damaged_panel)),
            Actor.USER,
        )
    if not facts.live_menu_enabled:
        return Check(
            "dcs_f10_menu", CheckStatus.OK, "Turned off by the user (vaicom_f10_live_menu=false)"
        )
    return _check(
        "dcs_f10_menu",
        facts.dcs_hook_installed,
        "The block that reads the mission's F10 menu is in the DCS radio panel",
        "The block that reads the mission's F10 menu is not in the DCS radio panel yet",
        "Tell the user that VAIVOX adds it to RadioCommandDialogsPanel.lua when it starts, then "
        "start VAIVOX before DCS.",
        Actor.AGENT,
        CheckStatus.WARNING,
    )


def _agent_access_check(facts: InstallationFacts) -> Check:
    if not facts.api_enabled:
        return Check(
            "agent_access",
            CheckStatus.WARNING,
            "Agents can read the saved files but cannot reach the running VAIVOX",
            "Only if the user agrees: set api_enabled=true and a random api_token in "
            f"{facts.data_dir}\\settings.cfg, then restart VAIVOX. Sending commands also needs "
            "api_actions_enabled=true.",
            Actor.USER,
        )
    actions = "may" if facts.api_actions_enabled else "may not"
    return Check(
        "agent_access", CheckStatus.OK, f"Agents may read the running VAIVOX and {actions} act"
    )


def _contains(path: Path, text: bytes) -> bool:
    try:
        return text in path.read_bytes()
    except OSError:
        return False


def _environment_variable_is_set(name: str) -> bool:
    """Whether ``name`` is set for the user, even if this process started before it was."""
    if os.getenv(name, "").strip():
        return True
    try:
        import winreg
    except ImportError:
        return False
    for hive, key_path in (
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
    ):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                value, _kind = winreg.QueryValueEx(key, name)
        except OSError:
            continue
        if str(value).strip():
            return True
    return False
