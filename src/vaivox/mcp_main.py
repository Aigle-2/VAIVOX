r"""VAIVOX MCP server entry point — headless wiring for the stdio introspection server.

Wired as the ``vaivox-mcp`` console script (install with ``uv sync --extra mcp``). It
resolves the per-user data directory, builds the read query use cases over the *persisted*
state (config, telemetry log, vocabulary under ``%LOCALAPPDATA%\VAIVOX``), and serves them
over stdio via :func:`vaivox.infrastructure.api.mcp_server.build_mcp_server`.

It is a separate process, and the desktop app need not be running: what the app alone knows or
can do goes through its HTTP API, if the user turned it on (ADR-0016). Logging goes to
**stderr** so the stdio MCP protocol on stdout stays clean.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping

from vaivox.application.queries import (
    ComputeMetrics,
    ComputeNearMissReport,
    DescribeStatus,
    DescribeVocabulary,
    DryRunReconcile,
    ListCommands,
    ListRecentReconciliations,
)
from vaivox.domain.commands.interpretation import StaticCommand
from vaivox.infrastructure.api.live_client import LiveAppClient
from vaivox.infrastructure.api.mcp_server import IntrospectionTools, build_mcp_server
from vaivox.infrastructure.config.identity import VAIVOX
from vaivox.infrastructure.config.settings import VaivoxConfiguration
from vaivox.infrastructure.diagnostics.installation import check_installation
from vaivox.infrastructure.telemetry.jsonl_reader import JsonlTelemetryReader
from vaivox.infrastructure.vocabulary.command_catalog import load_command_catalog
from vaivox.infrastructure.vocabulary.jsonl_repository import JsonlVocabularyRepository
from vaivox.infrastructure.vocabulary.phrase_index import load_phrase_index
from vaivox.infrastructure.vocabulary.reconciliation_vocabulary import (
    RepositoryReconciliationVocabulary,
)
from vaivox.main import _ensure_src_on_path, _resolve_app_data_dir, _resolve_app_path

_LOGGER = logging.getLogger(__name__)


class _HeadlessRecorder:
    """A no-op recorder for the read-only MCP reader (a separate process never records)."""

    @property
    def is_recording(self) -> bool:
        """Always ``False`` — the reader process does not capture audio."""
        return False

    def start(self) -> None:
        """Unsupported in the reader process."""
        raise NotImplementedError("the MCP reader does not record audio")

    def stop(self) -> str | None:
        """Unsupported in the reader process."""
        raise NotImplementedError("the MCP reader does not record audio")


class _SavedConfiguration:
    """The configuration as saved now: an agent may edit it while this process runs."""

    def __init__(self, app_path: str, app_data_dir: str) -> None:
        self._app_path = app_path
        self._app_data_dir = app_data_dir

    def load(self) -> VaivoxConfiguration:
        """Read ``settings.cfg`` again."""
        return VaivoxConfiguration(self._app_path, self._app_data_dir)

    def get_safe_configuration(self) -> Mapping[str, str]:
        """Return the configuration with secrets redacted."""
        return self.load().get_safe_configuration()

    def get_stt_backend(self) -> str:
        """Return the configured speech-to-text backend."""
        return self.load().get_stt_backend()


def build_tools(app_path: str, app_data_dir: str) -> IntrospectionTools:
    """Wire the tools over the saved per-user state and the running app.

    Args:
        app_path: Directory holding the bundled default configuration.
        app_data_dir: The per-user data directory the app persists state into.

    Returns:
        The :class:`~vaivox.infrastructure.api.mcp_server.IntrospectionTools` bundle.
    """
    config = _SavedConfiguration(app_path, app_data_dir)
    vocabulary_repository = JsonlVocabularyRepository(app_data_dir, default_source_dir=app_path)
    reconciliation_vocabulary = RepositoryReconciliationVocabulary(vocabulary_repository)

    def get_static_commands() -> list[StaticCommand]:
        catalog = load_command_catalog(app_data_dir, load_phrase_index(app_data_dir))
        return [StaticCommand(entry.phrase, entry.aircraft) for entry in catalog]

    return IntrospectionTools(
        DescribeStatus(_HeadlessRecorder(), config),
        DryRunReconcile(reconciliation_vocabulary),
        ListRecentReconciliations(JsonlTelemetryReader(app_data_dir)),
        ComputeMetrics(JsonlTelemetryReader(app_data_dir)),
        DescribeVocabulary(vocabulary_repository),
        ComputeNearMissReport(JsonlTelemetryReader(app_data_dir)),
        ListCommands(get_static_commands),
        lambda: check_installation(config.load()),
        LiveAppClient(config.load),
    )


def main() -> None:
    """Resolve paths, wire the tools, and serve the MCP server over stdio."""
    _ensure_src_on_path()
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    app_path = _resolve_app_path()
    app_data_dir = _resolve_app_data_dir(VAIVOX.data_dir_name)
    _LOGGER.info("Starting VAIVOX MCP server (data dir: %s)", app_data_dir)
    server = build_mcp_server(build_tools(app_path, app_data_dir))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
