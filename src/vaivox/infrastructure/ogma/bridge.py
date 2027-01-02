"""The bridge to Ogma: who gets each call, and Ogma's view of the radio button (ADR-0018).

A daemon thread keeps the link alive and tells Ogma when the radio button is pressed and
released, so recording never waits for the network. Only :meth:`OgmaBridge.call` runs on the
caller's thread, because its answer decides where the sentence goes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic, perf_counter
from typing import Any
from uuid import uuid4

from vaivox.application.ports import (
    AtcDecision,
    AtcInquiry,
    AtcIntent,
    AtcReading,
    AtcReply,
    StatusLevel,
    StatusReporter,
)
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
#: The language model is asked to read these: more would be too slow, and Ogma has fewer.
_MAX_INTENTS = 200
_MAX_MEANING_CHARS = 400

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
        #: What to send, for which press, and the moment it is about.
        self._jobs: SimpleQueue[tuple[str, str, float]] = SimpleQueue()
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
        #: When the sentence began and ended; ``None`` until then. ``perf_counter`` never goes
        #: back either, and ``monotonic`` only counts by 16 ms on Windows.
        self._began: float | None = None
        self._ended: float | None = None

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
        self._began, self._ended = perf_counter(), None
        if self.linked:
            self._transmission = uuid4().hex
            self._jobs.put(("press", self._transmission, self._began))

    def recorded(self) -> None:
        """Note when the sentence ends: Ogma is told with the call."""
        self._ended = perf_counter()

    def release(self) -> None:
        """Tell Ogma, in the background, that the press ends without a call."""
        transmission = self._end_transmission()
        if transmission:
            self._jobs.put(("release", transmission, self._end()))

    def _end(self) -> float:
        return perf_counter() if self._ended is None else self._ended

    def call(self, text: str, word_for_word: bool, can_classify: bool = False) -> AtcReply:
        """Ask Ogma whether ``text`` is for its controllers, and wait for the answer.

        Only an explicit answer, or a request Ogma never received, lets the sentence go
        elsewhere. After a request that may have been processed, the same id is sent once
        more: Ogma then repeats its first answer without acting twice.

        Ogma learns how long ago the sentence began and ended, not when: the two programs
        need no common clock, and the delay of transcription does not count.
        """
        transmission = self._end_transmission()
        ended = self._end()
        began = ended if self._began is None else min(self._began, ended)
        if not self.linked:
            if transmission:
                self._jobs.put(("release", transmission, ended))
            return AtcReply(AtcDecision.LEFT)
        transmission = transmission or uuid4().hex
        command: dict[str, object] = {
            "v": _PROTOCOL_VERSION,
            "do": "call",
            "id": transmission,
            "text": text.encode("utf-8", "ignore")[:_MAX_TEXT_BYTES].decode("utf-8", "ignore"),
            "local": "exact" if word_for_word else "none",
            "radio": 0,
            "canClassify": can_classify,
        }
        may_have_acted = False
        for _attempt in range(2):
            now = perf_counter()
            ages = {"fromMs": _milliseconds(now - began), "toMs": _milliseconds(now - ended)}
            try:
                answer = self._client.send(command | ages)
            except OgmaSilentError as error:
                _LOGGER.warning("Ogma did not answer a call: %s", error)
                may_have_acted = True
                continue
            except (OgmaUnreachableError, OgmaRefusedError) as error:
                self._lose_link(error)
                break
            reply = _reply(answer, transmission)
            if reply is not None:
                return reply
            if not self._notice_error(answer):
                _LOGGER.warning("Ogma gave an unusable answer to a call.")
                may_have_acted = True
                continue
            break
        # The heartbeat would otherwise keep the press open in Ogma.
        self._jobs.put(("release", transmission, ended))
        return AtcReply(AtcDecision.UNKNOWN if may_have_acted else AtcDecision.LEFT)

    def classified(self, call_id: str, reading: AtcReading | None) -> AtcReply | None:
        """Tell Ogma what a call means. An empty act makes it decide at once, alone."""
        command: dict[str, object] = {
            "v": _PROTOCOL_VERSION,
            "do": "classified",
            "id": call_id,
            "act": "" if reading is None else reading.act.value,
            "intent": "" if reading is None else reading.intent,
            "sure": reading is not None and reading.sure,
        }
        for _attempt in range(2):  # Ogma ignores the second one if it has read the first
            try:
                answer = self._client.send(command)
            except OgmaSilentError as error:
                _LOGGER.warning("Ogma did not answer about a call it was told of: %s", error)
                continue
            except (OgmaUnreachableError, OgmaRefusedError) as error:
                self._lose_link(error)
                return None
            self._notice_error(answer)
            return _reply(answer, call_id)
        return None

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

    def _send_job(self, do: str, transmission: str, moment: float) -> None:
        if do == "press":
            with self._press_lock:
                if transmission == self._transmission:
                    self._pressed = transmission
                    age = _milliseconds(perf_counter() - moment)
                    self._send(do, id=transmission, radio=0, fromMs=age)
        elif transmission == self._pressed:
            self._pressed = ""
            self._send(do, id=transmission, toMs=_milliseconds(perf_counter() - moment))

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


def _milliseconds(seconds: float) -> float:
    return round(max(0.0, seconds) * 1000, 1)


def _reply(answer: Mapping[str, Any], call_id: str) -> AtcReply | None:
    """Return Ogma's decision, or ``None`` when ``answer`` holds none."""
    taken = answer.get("taken")
    if not isinstance(taken, bool):
        return None
    return AtcReply(
        AtcDecision.TAKEN if taken else AtcDecision.LEFT,
        heard=answer.get("heard") is True,
        why=_one_line(answer.get("why")),
        by=_one_line(answer.get("by")),
        call_id=call_id,
        inquiry=_inquiry(answer.get("classify")) if taken else None,
    )


def _inquiry(wanted: object) -> AtcInquiry | None:
    """Return what Ogma wants to know, dropping what is not in the expected form."""
    if not isinstance(wanted, dict):
        return None
    listed = wanted.get("intents")
    intents = [
        AtcIntent(entry["id"], " ".join(str(entry.get("desc") or "").split())[:_MAX_MEANING_CHARS])
        for entry in (listed if isinstance(listed, list) else ())
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]
    ]
    return AtcInquiry(
        phase=_one_line(wanted.get("phase")),
        asking=_one_line(wanted.get("asking")),
        readback=wanted.get("readback") is True,
        intents=tuple(intents[:_MAX_INTENTS]),
    )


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
