"""Find, check, and open the programs a flight needs on Windows (ADR-0017)."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import ssl
import subprocess
import sys
from collections.abc import Sequence
from http.client import HTTPException
from pathlib import Path, PureWindowsPath
from urllib import request

from vaivox.infrastructure.config.settings import VaivoxConfiguration
from vaivox.infrastructure.dcs.hook_installer import (
    DcsHookInstaller,
    discover_dcs_install_dir,
    discover_panel_path,
    has_duplicate_vaicom_code,
    is_dcs_running,
    is_process_running,
)
from vaivox.infrastructure.vocabulary import vaicom_generator_core

_LOGGER = logging.getLogger(__name__)

#: VAICOM opens this UDP port once it has written the DCS files.
_VAICOM_PORT = 33492
_STEAM_DCS_ID = "223750"
_SKIP_LAUNCHER = "--no-launcher"
_VAICOM_REPOSITORY = "Penecruz/VAICOM-Community"
_SRS_REPOSITORY = "ciribob/DCS-SimpleRadioStandalone"
_SRS_CLIENT = "SR-ClientRadio.exe"

DUPLICATE_VAICOM_CODE = "VAICOM's code is twice in the DCS radio panel, and DCS uses the older copy"


class WindowsFlightPrograms:
    """The :class:`~vaivox.application.ports.FlightPrograms` of this computer."""

    def __init__(
        self, config: VaivoxConfiguration, hook_installer: DcsHookInstaller | None
    ) -> None:
        """Wire the settings and the hook installer (``None`` when it is off or DCS is unknown)."""
        self._config = config
        self._hook_installer = hook_installer

    def dcs_is_running(self) -> bool:
        """Return whether DCS is running."""
        return is_dcs_running()

    def open_voiceattack(self) -> str | None:
        """Open VoiceAttack, unless it is already running."""
        if is_process_running("VoiceAttack.exe"):
            return None
        folder = vaicom_generator_core.discover_voiceattack_dir()
        if folder is None:
            return "VoiceAttack 2 was not found. Start it yourself, then try again."
        return _open(str(folder / "VoiceAttack.exe"), "VoiceAttack")

    def voiceattack_is_ready(self) -> bool:
        """Return whether the VAIVOX plugin answers in VoiceAttack."""
        return is_listening(
            self._config.get_voiceattack_host(), self._config.get_voiceattack_port()
        )

    def vaicom_is_ready(self) -> bool:
        """Return whether VAICOM has finished writing the DCS files, or is not installed."""
        return vaicom_generator_core.discover_vaicom_root() is None or _udp_port_is_open(
            _VAICOM_PORT
        )

    def prepare_radio_panel(self) -> str | None:
        """Put the F10 hook in the DCS radio panel, when the live menu is on."""
        if self._hook_installer is None:
            return None
        result = self._hook_installer.ensure_installed()
        if result in ("already current", "installed", "updated"):
            return None
        return f"The F10 commands will not work: DCS radio panel, {result}"

    def advice(self) -> Sequence[str]:
        """Return a damaged radio panel and outdated programs."""
        found: list[str] = []
        panel = discover_panel_path(self._dcs_dir())
        if panel is not None and has_duplicate_vaicom_code(panel):
            found.append(f"{DUPLICATE_VAICOM_CODE}. {repair_panel_advice(panel)}")
        if self._config.get_bool_setting("check_updates", True):
            vaicom = vaicom_generator_core.discover_vaicom_root()
            if vaicom is not None:
                found += _update_advice("VAICOM", vaicom / "VAICOMPRO.dll", _VAICOM_REPOSITORY)
            srs = _find_srs_client()
            if srs is not None:
                found += _update_advice("SRS", srs, _SRS_REPOSITORY)
        return found

    def open_srs(self) -> str | None:
        """Open SRS when ``launch_srs`` is on, unless it is already running."""
        if not self._config.get_bool_setting("launch_srs", False) or is_process_running(
            _SRS_CLIENT
        ):
            return None
        client = _find_srs_client()
        if client is None:
            return "SRS was not found: start it yourself"
        return _open(str(client), "SRS")

    def open_dcs(self) -> str | None:
        """Open DCS: ``dcs_launch_target`` when set, else through Steam or its own program.

        ``dcs_skip_launcher`` goes straight to the DCS main menu, without Steam's choice of
        version and the DCS launcher.
        """
        target = self._config.get_setting("dcs_launch_target").strip()
        if target:
            return _open(target, "DCS")
        folder = self._dcs_dir()
        if folder is None:
            return "DCS World was not found: set dcs_install_dir in settings.cfg"
        skip_launcher = self._config.get_bool_setting("dcs_skip_launcher", True)
        program, arguments = dcs_launch_command(
            PureWindowsPath(folder), _find_steam(), skip_launcher
        )
        return _open(program, "DCS", arguments)

    def _dcs_dir(self) -> str | None:
        return self._config.get_setting("dcs_install_dir").strip() or discover_dcs_install_dir()


def dcs_launch_command(
    install_dir: PureWindowsPath, steam: Path | None, skip_launcher: bool
) -> tuple[str, str]:
    """Return what opens the DCS installed in ``install_dir``, and its arguments.

    The Steam version must start through Steam: its ``DCS.exe`` sends the pilot back there.
    ``-applaunch`` takes the first version in Steam's list, the normal one, without asking.
    """
    if "steamapps" not in (part.casefold() for part in install_dir.parts):
        program = str(install_dir / "bin" / "DCS.exe")
        return program, _SKIP_LAUNCHER if skip_launcher else ""
    if skip_launcher and steam is not None:
        return str(steam), f"-applaunch {_STEAM_DCS_ID} {_SKIP_LAUNCHER}"
    return f"steam://rungameid/{_STEAM_DCS_ID}", ""


def repair_panel_advice(panel: Path) -> str:
    """Return how to get a clean radio panel."""
    return (
        f"To repair it, close DCS and VoiceAttack, rename {panel}, then start VoiceAttack: "
        "VAICOM writes a clean file."
    )


def is_listening(host: str, port: int) -> bool:
    """Whether a program listens on ``port``. Both VAIVOX listeners ignore an empty connection."""
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def is_older(installed: str, latest: str) -> bool:
    """Return whether version ``installed`` comes before ``latest``, e.g. ``v3.2.1.0``."""
    old, new = ([int(part) for part in re.findall(r"\d+", text)] for text in (installed, latest))
    length = max(len(old), len(new))
    return old + [0] * (length - len(old)) < new + [0] * (length - len(new))


def _open(target: str, name: str, arguments: str = "") -> str | None:
    """Open a program, shortcut, or address, from the program's own folder."""
    if sys.platform != "win32":
        return f"{name} can only be started on Windows"
    folder = os.path.dirname(target) if os.path.isfile(target) else None
    try:
        if folder:
            os.startfile(target, arguments=arguments, cwd=folder)
        else:
            os.startfile(target)
    except OSError as error:
        _LOGGER.warning("Could not start %s (%s): %s", name, target, error)
        return f"{name} could not be started: {error}"
    return None


def _udp_port_is_open(port: int) -> bool:
    """Whether a program holds this UDP port. Binding it to find out could take it from VAICOM."""
    try:
        completed = subprocess.run(
            ["netstat", "-an", "-p", "UDP"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return re.search(rf":{port}\s", completed.stdout) is not None


def _find_steam() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            program, _kind = winreg.QueryValueEx(key, "SteamExe")
    except OSError:
        return None
    steam = Path(str(program))
    return steam if steam.is_file() else None


def _find_srs_client() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\DCS-SR-Standalone") as key:
            folder, _kind = winreg.QueryValueEx(key, "SRPathStandalone")
    except OSError:
        return None
    for candidate in (Path(str(folder)) / "Client" / _SRS_CLIENT, Path(str(folder)) / _SRS_CLIENT):
        if candidate.is_file():
            return candidate
    return None


def _update_advice(name: str, program: Path, repository: str) -> list[str]:
    """Return one line when a newer version was published; nothing when it cannot be known."""
    installed = _file_version(program)
    latest = _latest_release(repository) if installed else None
    if installed is None or latest is None or not is_older(installed, latest):
        return []
    return [
        f"{name} {latest.removeprefix('v')} is available, you have {installed}. "
        "Update it before your next flight."
    ]


def _latest_release(repository: str) -> str | None:
    address = f"https://api.github.com/repos/{repository}/releases/latest"
    try:
        with request.urlopen(
            request.Request(address, headers={"User-Agent": "VAIVOX"}),
            timeout=3,
            context=_tls_context(),
        ) as response:
            tag = json.loads(response.read(1024 * 1024)).get("tag_name")
    except (OSError, HTTPException, ValueError, AttributeError) as error:
        _LOGGER.info("Could not read the latest version of %s: %s", repository, error)
        return None
    return tag if isinstance(tag, str) else None


def _tls_context() -> ssl.SSLContext:
    """Return a verifying context that trusts only the Windows root certificates.

    Python also loads the intermediate certificates Windows has cached. An expired one, such as
    the ``ISRG Root X2`` of 2025, then wins over the valid one GitHub sends, and the check fails.
    """
    if sys.platform != "win32":
        return ssl.create_default_context()
    roots = b"".join(
        certificate
        for certificate, encoding, trust in ssl.enum_certificates("ROOT")
        if encoding == "x509_asn"
        and (trust is True or (trust and ssl.Purpose.SERVER_AUTH.oid in trust))
    )
    return ssl.create_default_context(cadata=roots) if roots else ssl.create_default_context()


def _file_version(program: Path) -> str | None:
    """Return the version Windows shows for a program, e.g. ``3.2.1.0``."""
    if sys.platform != "win32":
        return None
    import ctypes

    library = ctypes.WinDLL("version")
    size = library.GetFileVersionInfoSizeW(str(program), None)
    if not size:
        return None
    buffer = ctypes.create_string_buffer(size)
    value = ctypes.c_void_p()
    length = ctypes.c_uint()
    if not library.GetFileVersionInfoW(str(program), 0, size, buffer) or not (
        library.VerQueryValueW(buffer, "\\", ctypes.byref(value), ctypes.byref(length))
        and value.value
    ):
        return None
    # VS_FIXEDFILEINFO: the file version is in its third and fourth 32-bit fields.
    fields = ctypes.cast(value, ctypes.POINTER(ctypes.c_uint32))
    high, low = fields[2], fields[3]
    return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"
