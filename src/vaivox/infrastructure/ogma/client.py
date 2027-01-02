"""HTTP client of Ogma's bridge, on this computer only (ADR-0018, stdlib only).

What matters to the caller is not why a request failed but whether Ogma may have acted on it:
that decides whether the sentence may still go to VoiceAttack. Hence the three exceptions.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from typing import Any

DEFAULT_OGMA_PORT = 47810

_HOST = "127.0.0.1"
_PATH = "/api/bridge"
_CONNECT_TIMEOUT_SECONDS = 0.2
_ANSWER_TIMEOUT_SECONDS = 0.5
_MAX_RESPONSE_BYTES = 64 * 1024


class OgmaUnreachableError(Exception):
    """No connection: Ogma never received the request."""


class OgmaRefusedError(Exception):
    """An HTTP refusal: Ogma received the request and did nothing with it."""

    def __init__(self, status: int) -> None:
        """Keep ``status`` to tell an old version of Ogma from another refusal."""
        super().__init__(f"HTTP {status}")
        self.status = status


class OgmaSilentError(Exception):
    """The request left, but no usable answer came back: Ogma may have acted on it."""


class OgmaClient:
    """Exchange JSON with Ogma. ``http.client`` uses no proxy and follows no redirect."""

    def __init__(self, port: int = DEFAULT_OGMA_PORT) -> None:
        """Keep the port; the address is always this computer."""
        self._port = port

    def describe(self) -> dict[str, Any]:
        """Return what Ogma says about its bridge.

        Raises:
            OgmaUnreachableError: See the class.
            OgmaRefusedError: See the class.
            OgmaSilentError: See the class.
        """
        return self._exchange("GET", None)

    def send(self, command: Mapping[str, object]) -> dict[str, Any]:
        """Send one bridge command and return the answer.

        Raises:
            OgmaUnreachableError: See the class.
            OgmaRefusedError: See the class.
            OgmaSilentError: See the class.
        """
        return self._exchange("POST", json.dumps(command).encode("utf-8"))

    def _exchange(self, method: str, body: bytes | None) -> dict[str, Any]:
        connection = HTTPConnection(_HOST, self._port, timeout=_CONNECT_TIMEOUT_SECONDS)
        try:
            try:
                connection.connect()
            except OSError as error:
                raise OgmaUnreachableError(str(error)) from error
            connection.sock.settimeout(_ANSWER_TIMEOUT_SECONDS)
            try:
                headers = {} if body is None else {"Content-Type": "application/json"}
                connection.request(method, _PATH, body, headers)
                response = connection.getresponse()
                if HTTPStatus.MULTIPLE_CHOICES <= response.status < 500:
                    raise OgmaRefusedError(response.status)
                answer = json.loads(response.read(_MAX_RESPONSE_BYTES))
            except (OSError, HTTPException, ValueError, RecursionError) as error:
                raise OgmaSilentError(str(error) or type(error).__name__) from error
        finally:
            connection.close()
        if response.status != HTTPStatus.OK or not isinstance(answer, dict):
            raise OgmaSilentError(f"unusable answer (HTTP {response.status})")
        return answer
