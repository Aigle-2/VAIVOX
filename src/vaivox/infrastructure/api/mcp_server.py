r"""MCP server adapter: VAIVOX as native tools for AI agents (ADR-0010, ADR-0016).

It runs as a standalone stdio process (wired headlessly by :mod:`vaivox.mcp_main`). Its tools
read the state saved under ``%LOCALAPPDATA%\VAIVOX``, so they work even when the desktop app is
closed. What only the running app knows or can do (the current mission, sending a command) goes
through its HTTP API with :class:`~vaivox.infrastructure.api.live_client.LiveAppClient`, and is
therefore subject to the same switches in ``settings.cfg``.

The ``mcp`` dependency is an **optional extra** (``uv sync --extra mcp``) and is imported
**lazily** inside :func:`build_mcp_server`: this module imports cleanly in the
dependency-light gate environment (the package smoke test imports every module), and the
tool bodies (:class:`IntrospectionTools`) are exercised without ``mcp`` installed.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from vaivox.application.queries import (
    DEFAULT_COMMANDS_LIMIT,
    DEFAULT_RECENT_LIMIT,
    ComputeMetrics,
    ComputeNearMissReport,
    DescribeStatus,
    DescribeVocabulary,
    DryRunReconcile,
    ListCommands,
    ListRecentReconciliations,
)
from vaivox.infrastructure.api.introspection import (
    DEFAULT_NEAR_MISS_WINDOW,
    MAX_COMMANDS_LIMIT,
    MAX_NEAR_MISS_WINDOW,
    MAX_RECONCILIATIONS_LIMIT,
)
from vaivox.infrastructure.api.live_client import LiveAppClient, LiveAppError
from vaivox.infrastructure.diagnostics.installation import InstallationReport

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

_INSTRUCTIONS = """\
VAIVOX turns push-to-talk speech into DCS World radio commands, through VoiceAttack 2 and VAICOM.

- Installing or repairing: call check_installation, do the steps marked "agent", ask the user to \
do those marked "user", then call it again. Never ask for an API key in the chat.
- Finding what the pilot can say: call list_commands.
- A command did not work: call recent_reconciliations, then dry_run with the same words.
- Acting in the game: send_command fires a real command. Call it only when the user asks for that \
command, with a wording from list_commands, and once per request.
"""


class IntrospectionTools:
    """The MCP tool bodies (transport-agnostic, ``mcp``-free).

    Each method returns a JSON-serializable dict, so the tool logic is unit-tested without the
    ``mcp`` dependency (only :func:`build_mcp_server` needs it).

    ``status``, ``dry_run`` and ``list_commands`` ask the running app first, because it knows
    the current mission and aircraft, then fall back to the saved files. ``answered_by`` says
    which one answered.
    """

    def __init__(
        self,
        describe_status: DescribeStatus,
        dry_run: DryRunReconcile,
        recent_reconciliations: ListRecentReconciliations,
        compute_metrics: ComputeMetrics,
        describe_vocabulary: DescribeVocabulary,
        near_miss_report: ComputeNearMissReport,
        list_commands: ListCommands,
        check_installation: Callable[[], InstallationReport],
        live_app: LiveAppClient,
    ) -> None:
        """Wire the query use cases the HTTP adapter uses, and the running app."""
        self._describe_status = describe_status
        self._dry_run = dry_run
        self._recent_reconciliations = recent_reconciliations
        self._compute_metrics = compute_metrics
        self._describe_vocabulary = describe_vocabulary
        self._near_miss_report = near_miss_report
        self._list_commands = list_commands
        self._check_installation = check_installation
        self._live_app = live_app

    def check_installation(self) -> dict[str, Any]:
        """Return the installation checks, with the step to take for each problem."""
        return asdict(self._check_installation())

    def status(self) -> dict[str, Any]:
        """Return VAIVOX version, recording flag, STT backend, and redacted config."""
        return self._live_or_saved(
            lambda: self._live_app.get("/status"),
            lambda: asdict(self._describe_status.execute()),
        )

    def dry_run(self, text: str) -> dict[str, Any]:
        """Run ``text`` through the full reconciliation pipeline (no mic / VoiceAttack)."""
        return self._live_or_saved(
            lambda: self._live_app.post("/reconcile/dry-run", {"text": text}),
            lambda: asdict(self._dry_run.execute(text)),
        )

    def list_commands(
        self, search: str = "", limit: int = DEFAULT_COMMANDS_LIMIT
    ) -> dict[str, Any]:
        """Return what the pilot can say, filtered by the words of ``search``."""
        limit = max(1, min(limit, MAX_COMMANDS_LIMIT))
        return self._live_or_saved(
            lambda: self._live_app.get("/commands", {"search": search, "limit": limit}),
            lambda: asdict(self._list_commands.execute(search, limit)),
        )

    def send_command(self, text: str) -> dict[str, Any]:
        """Send ``text`` as if the pilot had said it.

        Raises:
            LiveAppError: If VAIVOX is closed or the user has not allowed actions.
        """
        return self._live_app.post("/reconcile/simulate", {"text": text})

    def refresh_vocabulary(self) -> dict[str, Any]:
        """Read the commands of the user's VAICOM again and apply them at once.

        Raises:
            LiveAppError: If VAIVOX is closed or the user has not allowed actions.
        """
        return self._live_app.post("/vocabulary/generate", {})

    @staticmethod
    def _live_or_saved(
        ask_live_app: Callable[[], Mapping[str, Any]],
        read_saved_files: Callable[[], Mapping[str, Any]],
    ) -> dict[str, Any]:
        try:
            return {**ask_live_app(), "answered_by": "running_app"}
        except LiveAppError as error:
            return {
                **read_saved_files(),
                "answered_by": "saved_files",
                "running_app_problem": str(error),
            }

    def recent_reconciliations(self, limit: int = DEFAULT_RECENT_LIMIT) -> dict[str, Any]:
        """Return the last ``limit`` recorded reconciliation events (oldest first).

        ``limit`` is clamped to ``[1, MAX_RECONCILIATIONS_LIMIT]`` — the same upper
        bound the HTTP API applies to ``GET /reconciliations``.
        """
        limit = max(1, min(limit, MAX_RECONCILIATIONS_LIMIT))
        return asdict(self._recent_reconciliations.execute(limit))

    def metrics(self) -> dict[str, Any]:
        """Return live match / wrong-match / not-found / unknown / abstain counts + rates."""
        return asdict(self._compute_metrics.execute())

    def vocabulary(self) -> dict[str, Any]:
        """Return loaded vocabulary entries + usage stats, grouped by kind."""
        return asdict(self._describe_vocabulary.execute())

    def near_misses(self, window: int = DEFAULT_NEAR_MISS_WINDOW) -> dict[str, Any]:
        """Return the aggregated near-miss review report over recent telemetry.

        ``window`` is clamped to ``[1, MAX_NEAR_MISS_WINDOW]`` — the same upper bound
        the HTTP API applies to ``GET /near-misses`` — so a negative window never
        silently yields an empty report.
        """
        window = max(1, min(window, MAX_NEAR_MISS_WINDOW))
        return asdict(self._near_miss_report.execute(window))


def build_mcp_server(tools: IntrospectionTools, name: str = "vaivox") -> FastMCP:
    """Build a FastMCP server registering the introspection tools (lazy ``mcp`` import).

    Args:
        tools: The introspection tool bodies to expose.
        name: The MCP server name advertised to clients.

    Returns:
        A configured ``FastMCP`` server (call ``.run(transport="stdio")`` to serve).
    """
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    server = FastMCP(name, instructions=_INSTRUCTIONS)
    server.add_tool(
        tools.check_installation,
        name="check_installation",
        description=(
            "Check DCS, VoiceAttack 2, VAICOM, the plugin, the speech-to-text key (present or "
            "not, never its value) and what is running. Each problem comes with the step to "
            "take and who can do it: agent or user. Changes nothing."
        ),
        annotations=read_only,
    )
    server.add_tool(
        tools.list_commands,
        name="list_commands",
        description=(
            "What the pilot can say now: VoiceAttack commands, and the mission's F10 menu when "
            "VAIVOX is running. Replace slots such as [1..20] with a value. Args: search (words "
            "the command must contain), limit (default 50, max 500)."
        ),
        annotations=read_only,
    )
    server.add_tool(
        tools.send_command,
        name="send_command",
        description=(
            "Send a command to DCS as if the pilot had said it. THIS ACTS IN THE GAME: only when "
            "the user asks for that command. In the result, match.matched=true means VoiceAttack "
            "knew it, and dispatch.accepted=false means nothing was sent; DCS itself confirms "
            "nothing. Needs VAIVOX running, api_enabled and api_actions_enabled. Args: text."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
        ),
    )
    server.add_tool(
        tools.refresh_vocabulary,
        name="refresh_vocabulary",
        description=(
            "Read the commands of the user's VAICOM again, after they changed, and apply them "
            "without a restart. Needs VAIVOX running, api_enabled and api_actions_enabled."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
    )
    server.add_tool(
        tools.status,
        name="status",
        description="VAIVOX version, recording flag, STT backend, and redacted effective config.",
        annotations=read_only,
    )
    server.add_tool(
        tools.dry_run,
        name="dry_run",
        description=(
            "Run an utterance through the full reconciliation pipeline (cleanup + fuzzy "
            "correction) and return every stage, with no mic and no VoiceAttack. Sends "
            "nothing. resolution is the command it would pick, and is null when VAIVOX is not "
            "running or nothing matches. Args: text."
        ),
        annotations=read_only,
    )
    server.add_tool(
        tools.recent_reconciliations,
        name="recent_reconciliations",
        description="The last N reconciliation events (default 20), oldest first. Args: limit.",
        annotations=read_only,
    )
    server.add_tool(
        tools.metrics,
        name="metrics",
        description="Live match / wrong-match / not-found / unknown / abstain counts and rates.",
        annotations=read_only,
    )
    server.add_tool(
        tools.vocabulary,
        name="vocabulary",
        description="Loaded vocabulary entries + usage stats (hits / last_used), by kind.",
        annotations=read_only,
    )
    server.add_tool(
        tools.near_misses,
        name="near_misses",
        description=(
            "Aggregated near-miss review report: utterances that keep abstaining or "
            "coming back not-matched, with the candidate phrases the snapper almost "
            "chose. Args: window (recent events to scan, default 1000)."
        ),
        annotations=read_only,
    )
    return server
