"""Client of the running application's localhost API (ADR-0016).

The MCP server is a separate process: it reads saved files, but only the running application
knows the current mission and can send a command. This client reaches it through the HTTP API,
so what the user allowed in ``settings.cfg`` (``api_enabled``, ``api_actions_enabled``) applies
to MCP agents too.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from typing import Any
from urllib.parse import urlencode

from vaivox.infrastructure.api.introspection import is_loopback_host
from vaivox.infrastructure.config.settings import VaivoxConfiguration

_READ_TIMEOUT_SECONDS = 5.0
#: Generating the vocabulary, or asking the language model, takes a while.
_ACTION_TIMEOUT_SECONDS = 90.0


class LiveAppError(Exception):
    """The running application did not answer; the message says what to do."""


class LiveAppClient:
    """Call the running application's API with the address and token of ``settings.cfg``."""

    def __init__(self, load_config: Callable[[], VaivoxConfiguration]) -> None:
        """Wire the configuration loader.

        Args:
            load_config: Reads ``settings.cfg``. It is called for each request, so a change
                applies without restarting the agent.
        """
        self._load_config = load_config

    def get(self, path: str, parameters: Mapping[str, str | int] | None = None) -> dict[str, Any]:
        """Read ``path``.

        Raises:
            LiveAppError: If the application did not answer.
        """
        target = f"{path}?{urlencode(parameters)}" if parameters else path
        return self._request("GET", target, None, _READ_TIMEOUT_SECONDS)

    def post(self, path: str, payload: Mapping[str, str]) -> dict[str, Any]:
        """Send ``payload`` to ``path``.

        Raises:
            LiveAppError: If the application did not answer or refused.
        """
        return self._request("POST", path, json.dumps(payload), _ACTION_TIMEOUT_SECONDS)

    def _request(
        self, method: str, target: str, body: str | None, timeout: float
    ) -> dict[str, Any]:
        config = self._load_config()
        if not config.get_bool_setting("api_enabled", False):
            raise LiveAppError(
                "The user has not opened VAIVOX to agents. If they agree, set api_enabled=true in "
                f"{config.app_data_location}\\settings.cfg, then restart VAIVOX."
            )
        host = config.get_api_host()
        if not is_loopback_host(host):
            raise LiveAppError(f"api_host must be 127.0.0.1, not {host}.")
        headers = {"Content-Type": "application/json"}
        token = config.get_setting("api_token").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"

        connection = HTTPConnection(host, config.get_api_port(), timeout=timeout)
        try:
            try:
                connection.connect()
            except OSError as error:
                raise LiveAppError(
                    "VAIVOX is not running, or was started before api_enabled was set. "
                    "Start or restart it."
                ) from error
            connection.request(method, target, body, headers)
            response = connection.getresponse()
            payload = json.loads(response.read())
        except (OSError, HTTPException, ValueError) as error:
            raise LiveAppError(
                "VAIVOX received the request but did not answer correctly. A command may have "
                "been sent: check recent_reconciliations before trying again."
            ) from error
        finally:
            connection.close()

        if response.status == HTTPStatus.OK and isinstance(payload, dict):
            return payload
        reason = payload.get("error") if isinstance(payload, dict) else None
        raise LiveAppError(_explain(response.status, reason))


def _explain(status: int, reason: object) -> str:
    if status == HTTPStatus.UNAUTHORIZED:
        return "VAIVOX refused the token: api_token changed since it started. Restart VAIVOX."
    if status == HTTPStatus.FORBIDDEN:
        return (
            "The user has not allowed agents to act. If they agree, set "
            "api_actions_enabled=true in settings.cfg, then restart VAIVOX."
        )
    if status == HTTPStatus.NOT_FOUND:
        return "The running VAIVOX is older than this MCP server. Update VAIVOX."
    return f"VAIVOX answered {status}: {reason or 'no reason given'}."
