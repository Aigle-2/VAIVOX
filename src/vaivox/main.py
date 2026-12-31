"""VAIVOX bootstrap: the single application entry point.

Wired as the ``vaivox`` console script (``pyproject.toml``) and as the PyInstaller
build target. It resolves paths, configures logging, takes the single-instance lock,
and runs the windowed app built by the composition root. Heavy imports are deferred
into :func:`main` so importing this module never pulls in the UI stack.

``--check-install [FILE]`` checks the installation and exits without opening the app.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import traceback
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

_LOGGER = logging.getLogger(__name__)


def _ensure_src_on_path() -> None:
    """Make the in-repo ``src/`` package importable when run directly from source."""
    src_path = Path(__file__).resolve().parents[1]
    if src_path.is_dir() and str(src_path) not in sys.path:
        sys.path.insert(0, str(src_path))


def _resolve_app_path() -> str:
    """Return the directory holding the bundled assets and default configuration."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    source_root = Path(__file__).resolve().parents[2]
    if (source_root / "settings.cfg").is_file():
        return str(source_root)
    # Installed as a package: the wheel carries the same files (pyproject.toml, force-include).
    return str(Path(__file__).resolve().parent / "defaults")


def _resolve_app_data_dir(data_dir_name: str) -> str:
    """Return (creating if needed) the per-user data directory for overrides/logs."""
    local_appdata = os.getenv("LOCALAPPDATA") or os.path.expanduser("~")
    app_data_dir = os.path.join(local_appdata, data_dir_name)
    os.makedirs(app_data_dir, exist_ok=True)
    return app_data_dir


def _start_logging(app_data_dir: str, log_file_name: str) -> None:
    """Start file logging into the per-user data directory."""
    log_file = os.path.join(app_data_dir, log_file_name)
    logging.basicConfig(
        filename=log_file,
        filemode="w",
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    logging.getLogger().setLevel(logging.INFO)


def _check_install(arguments: Sequence[str]) -> int:
    """Write the installation report as JSON (ADR-0016).

    Args:
        arguments: Optionally, the file to write. By default the report is printed; the
            packaged app has no console, so it writes ``install_report.json`` in the data
            directory instead.

    Returns:
        The exit code: 0 when nothing is missing, 1 otherwise.
    """
    from vaivox.infrastructure.config.identity import VAIVOX
    from vaivox.infrastructure.config.settings import VaivoxConfiguration
    from vaivox.infrastructure.diagnostics.installation import check_installation

    app_data_dir = _resolve_app_data_dir(VAIVOX.data_dir_name)
    report = check_installation(VaivoxConfiguration(_resolve_app_path(), app_data_dir))
    text = json.dumps(asdict(report), indent=2)
    if arguments or sys.stdout is None:
        file = Path(arguments[0]) if arguments else Path(app_data_dir) / "install_report.json"
        file.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if report.nothing_missing else 1


def main() -> None:
    """Run the application under a single-instance lock."""
    _ensure_src_on_path()
    if sys.argv[1:2] == ["--check-install"]:
        sys.exit(_check_install(sys.argv[2:]))

    from pid import PidFile, PidFileError

    from vaivox.infrastructure.config.identity import VAIVOX
    from vaivox.infrastructure.ui.app import VaivoxApp, show_error_dialog

    app_path = _resolve_app_path()
    app_data_dir = _resolve_app_data_dir(VAIVOX.data_dir_name)

    lock_file = os.path.join(app_data_dir, VAIVOX.instance_lock_name)
    try:
        with PidFile(lock_file):
            # Logging truncates the log file (filemode="w"), so it must only start
            # AFTER the single-instance lock is held: a double-launch would otherwise
            # wipe the live instance's log before exiting "already running".
            _start_logging(app_data_dir, VAIVOX.log_file_name)
            app = VaivoxApp(app_path, app_data_dir)
            app.run()
    except PidFileError:
        # Another instance already holds the lock.
        show_error_dialog(f"{VAIVOX.name} is already running")
    except Exception as error:
        trace = traceback.format_exc()
        _LOGGER.error("Server error: %s\n\n%s", error, trace)
        show_error_dialog(f"Unexpected server error: {error}")


if __name__ == "__main__":
    main()
