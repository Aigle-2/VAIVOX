"""The bridge to Ogma: who gets each call, and Ogma's view of the radio button (ADR-0018).

A daemon thread keeps the link alive and tells Ogma when the radio button is pressed and
released, so recording never waits for the network. Only :meth:`OgmaBridge.call` runs on the
caller's thread, because its answer decides where the sentence goes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic
from typing import Any
from uuid import uuid4

from vaivox.application.ports import AtcDecision, AtcReply, StatusLevel, StatusReporter
from vaivox.infrastructure.ogma.client import (
    OgmaClient,
    OgmaRefusedError,
    OgmaSilentError,
    OgmaUnreachableError,
)

_LOGGER = logging.getLogger(__name__)

_PROTOCOL_VERSION = 1
#: Ogma takes its own radio keys back 6 seconds after the last message.
_HEARTBEAT_SECONDS = 2.0
#: The words to favor change with the airfield.
_WORDS_REFRESH_SECONDS = 30.0
_MAX_TEXT_BYTES = 400
#: Speech-to-text providers limit the number of terms (100 for Deepgram): Ogma's must not push
#: out the pilot's own vocabulary.
_MAX_WORDS = 50
_MAX_WORD_CHARS = 50
#: A provider refuses the whole request for one term with an unexpected character.
_WORD = re.compile(r"\w[\w .'/-]*")
_MAX_REASON_CHARS = 200

_NOT_RUNNING = "Ogma is not running. Everything goes to VoiceAttack."
_ERRORS = {
    "off": "the bridge is off in Ogma. Everything goes to VoiceAttack.",
    "version": "Ogma and VAIVOX use different versions of the bridge. Update both.",
    "closing": _NOT_RUNNING,
}


class OgmaBridge:
    """Implement :class:`~vaivox.application.ports.AtcBridge` over Ogma's local HTTP API."""

    def __init__(
        self,
        client: OgmaClient,
        enabled: Callable[[], bool],
        reporter: StatusReporter,
        exit_event: Event,
        heartbeat: float = _HEARTBEAT_SECONDS,
    ) -> None:
        """Wire the bridge; nothing is sent before :meth:`start`.

        Args:
            client: The HTTP client.
            enabled: Whether the pilot turned the bridge on, read live.
            reporter: Shows each change of the link, once.
            exit_event: Stops the background thread.
            heartbeat: Seconds between two messages to Ogma.
        """
        self._client = client
        self._enabled = enabled
        self._reporter = reporter
        self._exit_event = exit_event
        self._heartbeat = heartbeat
        self._jobs: SimpleQueue[tuple[str, str]] = SimpleQueue()
        self._status_lock = Lock()
        self._status = ""
        self._linked = False
        self._words: tuple[str, ...] = ()
        self._words_due = 0.0
        #: The id of the current press, until it is called or released.
        self._transmission = ""
        #: The last id Ogma may have heard a press for, so that a release is owed.
        self._pressed = ""
        self._press_lock = Lock()

    def start(self) -> None:
        """Start the background thread. It sends nothing while the bridge is off."""
        Thread(target=self._run, name="vaivox-ogma-bridge", daemon=True).start()

    @property
    def linked(self) -> bool:
        """Whether Ogma currently accepts calls."""
        return self._linked and self._enabled()

    def words(self) -> tuple[str, ...]:
        """Return the words Ogma wants speech recognition to favor; empty without a link."""
        return self._words if self.linked else ()

    def press(self) -> None:
        """Tell Ogma, in the background, that the radio button is down."""
        if self.linked:
            self._transmission = uuid4().hex
            self._jobs.put(("press", self._transmission))

    def release(self) -> None:
        """Tell Ogma, in the background, that the press ends without a call."""
        transmission = self._end_transmission()
        if transmission:
            self._jobs.put(("release", transmission))

    def call(self, text: str, word_for_word: bool) -> AtcReply:
        """Ask Ogma whether ``text`` is for its controllers, and wait for the answer.

        Only an explicit answer, or a request Ogma never received, lets the sentence go
        elsewhere. After a request that may have been processed, the same id is sent once
        more: Ogma then repeats its first answer without acting twice.
        """
        transmission = self._end_transmission()
        if not self.linked:
            if transmission:
                self._jobs.put(("release", transmission))
            return AtcReply(AtcDecision.LEFT)
        transmission = transmission or uuid4().hex
        command: dict[str, object] = {
            "v": _PROTOCOL_VERSION,
            "do": "call",
            "id": transmission,
            "text": text.encode("utf-8", "ignore")[:_MAX_TEXT_BYTES].decode("utf-8", "ignore"),
            "local": "exact" if word_for_word else "none",
            "radio": 0,
        }
        may_have_acted = False
        for _attempt in range(2):
            try:
                answer = self._client.send(command)
            except OgmaSilentError as error:
                _LOGGER.warning("Ogma did not answer a call: %s", error)
                may_have_acted = True
                continue
            except (OgmaUnreachableError, OgmaRefusedError) as error:
                self._lose_link(error)
                break
            taken = answer.get("taken")
            if isinstance(taken, bool):
                return AtcReply(
                    AtcDecision.TAKEN if taken else AtcDecision.LEFT,
                    heard=answer.get("heard") is True,
                    why=_one_line(answer.get("why")),
                    by=_one_line(answer.get("by")),
                )
            if not self._notice_error(answer):
                _LOGGER.warning("Ogma gave an unusable answer to a call.")
                may_have_acted = True
                continue
            break
        # The heartbeat would otherwise keep the press open in Ogma.
        self._jobs.put(("release", transmission))
        return AtcReply(AtcDecision.UNKNOWN if may_have_acted else AtcDecision.LEFT)

    def _end_transmission(self) -> str:
        """Close the current press. One being sent arrives first; one not sent yet never is."""
        transmission, self._transmission = self._transmission, ""
        with self._press_lock:
            return transmission

    def _run(self) -> None:
        next_beat = monotonic()
        while not self._exit_event.is_set():
            try:
                job = self._jobs.get(timeout=max(0.0, next_beat - monotonic()))
            except Empty:
                job = None
                next_beat = monotonic() + self._heartbeat
            try:
                if job is None:
                    self._beat()
                else:
                    self._send_job(*job)
            except Exception:
                _LOGGER.exception("The Ogma bridge failed.")

    def _beat(self) -> None:
        if not self._enabled():
            self._linked = False
            self._status = ""
            return
        if not self._linked or monotonic() >= self._words_due:
            self._describe()
        if self._linked:
            self._send("hello")

    def _describe(self) -> None:
        try:
            answer = self._client.describe()
        except OgmaSilentError:
            # A link already made survives: Ogma may only be busy.
            if not self._linked:
                self._show("Ogma does not answer. Everything goes to VoiceAttack.")
            return
        except (OgmaUnreachableError, OgmaRefusedError) as error:
            self._lose_link(error)
            return
        versions = answer.get("v")
        if not isinstance(versions, list) or _PROTOCOL_VERSION not in versions:
            self._notice_error({"error": "version"})
        elif answer.get("on") is not True:
            self._notice_error({"error": "off"})
        else:
            self._words = _usable_words(answer.get("words"))
            self._words_due = monotonic() + _WORDS_REFRESH_SECONDS
            self._linked = True
            version = _one_line(answer.get("ogma"))
            self._show(f"connected to Ogma {version}".strip(), StatusLevel.SUCCESS)

    def _send_job(self, do: str, transmission: str) -> None:
        if do == "press":
            with self._press_lock:
                if transmission == self._transmission:
                    self._pressed = transmission
                    self._send(do, id=transmission, radio=0)
        elif transmission == self._pressed:
            self._pressed = ""
            self._send(do, id=transmission)

    def _send(self, do: str, **fields: object) -> None:
        """Send a command whose answer changes nothing but the link."""
        try:
            answer = self._client.send({"v": _PROTOCOL_VERSION, "do": do, **fields})
        except OgmaSilentError as error:
            _LOGGER.info("Ogma did not answer '%s': %s", do, error)
        except (OgmaUnreachableError, OgmaRefusedError) as error:
            self._lose_link(error)
        else:
            if answer.get("on") is False:
                answer = {"error": "off"}
            self._notice_error(answer)

    def _notice_error(self, answer: dict[str, Any]) -> bool:
        """Return whether ``answer`` is an error, dropping the link if it ends the bridge."""
        error = answer.get("error")
        if not isinstance(error, str):
            return False
        if error in _ERRORS:
            self._linked = False
            self._show(_ERRORS[error])
        else:
            _LOGGER.warning("Ogma refused a bridge command: %s", _one_line(error))
        return True

    def _lose_link(self, error: OgmaUnreachableError | OgmaRefusedError) -> None:
        self._linked = False
        if isinstance(error, OgmaUnreachableError):
            self._show(_NOT_RUNNING)
        elif error.status == 404:
            self._show("this version of Ogma is too old. Everything goes to VoiceAttack.")
        else:
            self._show(f"Ogma refused the connection ({error}). Everything goes to VoiceAttack.")

    def _show(self, status: str, level: StatusLevel = StatusLevel.WARNING) -> None:
        """Report ``status`` unless it is already the last one shown."""
        with self._status_lock:
            if status == self._status:
                return
            self._status = status
        self._reporter.report(f"Ogma bridge: {status}", level)


def _usable_words(words: object) -> tuple[str, ...]:
    if not isinstance(words, list):
        return ()
    usable = [
        word.strip()
        for word in words
        if isinstance(word, str)
        and len(word.strip()) <= _MAX_WORD_CHARS
        and _WORD.fullmatch(word.strip())
    ]
    return tuple(usable[:_MAX_WORDS])


def _one_line(value: object) -> str:
    """Return a text received from Ogma in a form fit for one status line."""
    return " ".join(value.split())[:_MAX_REASON_CHARS] if isinstance(value, str) else ""


__all__ = ["OgmaBridge"]
