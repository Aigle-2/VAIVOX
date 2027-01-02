"""Integration tests: one recipient per call, whatever Ogma does (ADR-0018).

The real bridge and HTTP client talk to a fake Ogma over a real socket. Each row of the
behavior table of ADR-0018 has its test, and each one counts what reached VoiceAttack.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.integration.test_record_command_flow import (
    FakeClock,
    FakeCommandDispatcher,
    FakeCommandSink,
    FakeConfig,
    FakeKneeboardSink,
    FakeRecorder,
    FakeReporter,
    FakeSpeechToText,
    FakeSurfaceMatcher,
    FakeTelemetry,
    FakeTelemetryReader,
    FakeVocabularyRepository,
)
from vaivox.application.classify_atc import ClassifyAtc
from vaivox.application.interpret_command import InterpretCommand
from vaivox.application.ports import AtcDecision, LanguageModelError, StatusLevel
from vaivox.application.queries import ComputeMetrics
from vaivox.application.record_command import StartRecording, StopAndReconcile
from vaivox.domain.commands.interpretation import StaticCommand
from vaivox.domain.reconciliation.snapper import PhraseSnapper
from vaivox.domain.telemetry.model import MatchOutcome
from vaivox.infrastructure.ogma import client as ogma_client
from vaivox.infrastructure.ogma.bridge import OgmaBridge
from vaivox.infrastructure.ogma.client import OgmaClient

SPOKEN = "kobuletti tower request taxi"
CORRECTED = "Kobuleti tower request taxi"
SILENT = "silent"
CUT = "cut"
ABOUT = {"v": [1], "ogma": "0.52.0", "on": True, "leaseMs": 6000, "words": ["Batumi Tower"]}
TAKEN = {"v": 1, "taken": True, "heard": True, "why": "", "by": "name"}
LEFT = {"v": 1, "taken": False, "heard": False, "why": "", "by": "none"}
INQUIRY = {
    "phase": "ground",
    "asking": "",
    "readback": False,
    "intents": [{"id": "startup", "desc": "engine start"}, {"id": "taxi", "desc": "taxi"}],
}
ASKED = {**TAKEN, "by": "frequency", "classify": INQUIRY}
UNKNOWN_COMMAND = MatchOutcome(matched=False)


class FakeOgma:
    """Answer the bridge protocol from a script, and record every request."""

    def __init__(self):
        self.about = ABOUT
        self.calls = []  # answers to successive calls; the last one repeats
        self.press = {"v": 1, "radio": 0, "why": ""}
        self.hello = {"v": 1, "on": True}
        self.classified = TAKEN
        self.requests = []
        self.headers = []
        self.closing = threading.Event()
        ogma = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                ogma.headers.append(dict(self.headers))
                ogma.requests.append({"do": "GET"})
                self._answer(ogma.about)

            def do_POST(self):
                ogma.headers.append(dict(self.headers))
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ogma.requests.append(body)
                if body["do"] == "call":
                    answer = ogma.calls.pop(0) if len(ogma.calls) > 1 else ogma.calls[0]
                else:
                    answer = {
                        "press": ogma.press,
                        "hello": ogma.hello,
                        "classified": ogma.classified,
                    }.get(body["do"], {"v": 1})
                self._answer(answer)

            def _answer(self, answer):
                if answer == SILENT:
                    ogma.closing.wait(5)
                    return
                if answer == CUT:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                status, body = (answer, {"v": 1}) if isinstance(answer, int) else (200, answer)
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                if 300 <= status < 400:
                    self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()

    def sent(self, do):
        return [request for request in self.requests if request["do"] == do]

    def close(self):
        self.closing.set()
        self._server.shutdown()
        self._server.server_close()


class Learner:
    def __init__(self):
        self.calls = 0

    def execute(self, *_args):
        self.calls += 1


class Model:
    name = "fake/first"

    def __init__(self):
        self.calls = 0

    def choose(self, system, user, choices):
        self.calls += 1
        return choices[0]


class Reader:
    """A language model that reads calls: gives ``answer``, or raises it."""

    name = "fake/reader"

    def __init__(self, answer):
        self.answer = answer
        self.prompts = []

    def generate(self, system, user, schema, timeout):
        self.prompts.append(user)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Flow:
    """The push-to-talk use cases over a real bridge, or without any."""

    def __init__(
        self, port=None, *, enabled=True, text=SPOKEN, snapper=None, outcomes=None, reader=None
    ):
        self.enabled = enabled
        self.sink = FakeCommandSink(outcomes=outcomes)
        self.kneeboard = FakeKneeboardSink()
        self.reporter = FakeReporter()
        self.telemetry = FakeTelemetry()
        self.learner = Learner()
        self.model = Model()
        self.exit = threading.Event()
        self.bridge = None
        if port is not None:
            self.bridge = OgmaBridge(
                OgmaClient(port), lambda: self.enabled, self.reporter, self.exit, heartbeat=0.05
            )
        recorder = self.recorder = FakeRecorder(recording=False)
        self.start = StartRecording(recorder, self.reporter, self.bridge)
        self.stop = StopAndReconcile(
            recorder,
            FakeSpeechToText(text),
            FakeCommandDispatcher(self.sink),
            self.kneeboard,
            FakeConfig(),
            self.reporter,
            FakeClock(),
            self.telemetry,
            FakeSurfaceMatcher(),
            snapper or PhraseSnapper([]),
            FakeVocabularyRepository(),
            learn_from_outcome=self.learner,
            interpret_command=InterpretCommand(
                lambda: self.model,
                lambda: [StaticCommand("Kobuleti tower request startup")],
                lambda: None,
                FakeClock(),
                self.reporter,
            ),
            atc_bridge=self.bridge,
            classify_atc=ClassifyAtc(lambda: reader, FakeClock(), self.reporter),
        )

    def link(self):
        self.bridge._beat()
        return self

    def drain(self):
        """Do the background work now, in order."""
        while not self.bridge._jobs.empty():
            self.bridge._send_job(*self.bridge._jobs.get())

    def say(self):
        self.start.execute()
        if self.bridge is not None:
            self.drain()
        self.stop.execute()
        if self.bridge is not None:
            self.drain()

    def bridge_lines(self):
        return [line for line in self.reporter.messages() if line.startswith("Ogma bridge:")]


@pytest.fixture
def ogma():
    server = FakeOgma()
    yield server
    server.close()


@pytest.fixture
def quick(monkeypatch):
    """Shorten the wait for a mute Ogma."""
    monkeypatch.setattr(ogma_client, "_ANSWER_TIMEOUT_SECONDS", 0.15)


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _as_today(flow):
    """Assert that the flow did what it does without a bridge."""
    today = Flow()
    today.say()
    assert flow.sink.sent == today.sink.sent == [CORRECTED]
    assert flow.telemetry.outcomes == today.telemetry.outcomes
    assert flow.learner.calls == today.learner.calls == 1
    lines = [line for line in flow.reporter.lines if not line[0].startswith("Ogma bridge:")]
    assert lines == today.reporter.lines


def _nothing_sent(flow):
    assert flow.sink.sent == []
    assert flow.kneeboard.sent == []
    assert flow.learner.calls == 0
    assert flow.model.calls == 0
    (outcome,) = flow.telemetry.outcomes
    assert outcome.destination == "ogma"
    assert outcome.match is None
    return outcome


# -- the setting is off ---------------------------------------------------------------


def test_off_the_bridge_sends_nothing_and_changes_nothing(ogma):
    flow = Flow(ogma.port, enabled=False)
    flow.bridge.start()
    time.sleep(0.2)
    flow.start.execute()
    flow.stop.execute()
    time.sleep(0.1)
    flow.exit.set()

    assert ogma.requests == []
    assert flow.bridge_lines() == []
    assert flow.bridge.words() == ()
    _as_today(flow)


def test_turning_the_bridge_off_applies_to_the_next_call(ogma):
    flow = Flow(ogma.port).link()
    flow.enabled = False
    flow.say()
    assert ogma.sent("call") == []
    _as_today(flow)


# -- Ogma is not available --------------------------------------------------------------


def test_without_ogma_everything_works_as_today_with_one_status_line():
    flow = Flow(_free_port()).link()
    flow.link().link()
    flow.say()
    _as_today(flow)
    assert flow.bridge_lines() == [
        "Ogma bridge: Ogma is not running. Everything goes to VoiceAttack."
    ]


def test_ogma_closed_since_the_last_heartbeat_loses_no_command(ogma):
    flow = Flow(ogma.port).link()
    ogma.close()
    flow.say()
    flow.link()
    _as_today(flow)
    assert len(flow.bridge_lines()) == 2  # connected, then not running


@pytest.mark.parametrize(
    ("about", "expected"),
    [
        (404, "too old"),
        (403, "HTTP 403"),
        ({**ABOUT, "on": False}, "off in Ogma"),
        ({**ABOUT, "v": [2]}, "different versions"),
        (b"<html>another program</html>", "does not answer"),
        (SILENT, "does not answer"),
    ],
)
def test_an_unusable_ogma_is_never_asked(ogma, quick, about, expected):
    ogma.about = about
    flow = Flow(ogma.port).link().link()
    flow.say()
    assert {request["do"] for request in ogma.requests} == {"GET"}
    _as_today(flow)
    (line,) = flow.bridge_lines()
    assert expected in line


@pytest.mark.parametrize(
    "answer",
    [
        {"v": 1, "error": "off"},
        {"v": 1, "error": "version"},
        {"v": 1, "error": "closing"},
        {"v": 1, "error": "request"},
        403,
        404,
        415,
        302,
    ],
)
def test_a_call_ogma_explicitly_refuses_goes_to_voiceattack_once(ogma, answer):
    ogma.calls = [answer]
    flow = Flow(ogma.port).link()
    flow.say()
    assert len(ogma.sent("call")) == 1
    _as_today(flow)


# -- Ogma decides -----------------------------------------------------------------------


def test_a_call_taken_by_ogma_goes_nowhere_else(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port).link()
    flow.say()

    outcome = _nothing_sent(flow)
    assert outcome.sent_text == SPOKEN
    assert outcome.dispatch.target_kind == "ogma"
    assert outcome.dispatch.accepted is True
    assert outcome.dispatch.detail == "name"
    assert (f"Sent to Ogma: '{SPOKEN}'", StatusLevel.SUCCESS) in flow.reporter.lines
    assert [request["do"] for request in ogma.requests] == ["GET", "hello", "press", "call"]


def test_a_call_on_the_wrong_frequency_shows_why_and_goes_nowhere_else(ogma):
    ogma.calls = [{**TAKEN, "heard": False, "why": "Tower is on 131.000"}]
    flow = Flow(ogma.port).link()
    flow.say()
    assert _nothing_sent(flow).dispatch.accepted is False
    assert ("Ogma: Tower is on 131.000", StatusLevel.WARNING) in flow.reporter.lines


def test_a_call_ogma_leaves_works_as_today(ogma):
    ogma.calls = [LEFT]
    flow = Flow(ogma.port).link()
    flow.say()
    assert len(ogma.sent("call")) == 1
    _as_today(flow)


def test_a_call_ogma_leaves_may_still_use_the_language_model(ogma):
    ogma.calls = [LEFT]
    flow = Flow(ogma.port, outcomes=[UNKNOWN_COMMAND, None]).link()
    flow.say()
    assert flow.sink.sent == [CORRECTED, "Kobuleti tower request startup"]


# -- connected, but no usable answer ------------------------------------------------------


@pytest.mark.parametrize("answer", [SILENT, CUT, 500, b"not json", b"[]", {"v": 1}])
def test_a_mute_ogma_is_asked_twice_with_the_same_id_then_nothing_is_sent(ogma, quick, answer):
    ogma.calls = [answer]
    flow = Flow(ogma.port).link()
    flow.say()

    outcome = _nothing_sent(flow)
    assert outcome.dispatch.accepted is False
    first, second = ogma.sent("call")
    assert second["fromMs"] >= first["fromMs"]  # the sentence is older by then
    assert {**first, "fromMs": 0, "toMs": 0} == {**second, "fromMs": 0, "toMs": 0}
    assert flow.reporter.lines[-1] == (
        "Ogma did not answer. Nothing was sent to VoiceAttack: say it again.",
        StatusLevel.ERROR,
    )
    # The press must not stay open: the heartbeat would keep the controllers waiting.
    assert [request["id"] for request in ogma.sent("release")] == [first["id"]]


@pytest.mark.parametrize(
    "second", [TAKEN, {"v": 1, "error": "closing"}, {"v": 1, "error": "off"}, 404]
)
def test_after_a_silence_only_a_clear_no_lets_the_call_go_to_voiceattack(ogma, quick, second):
    ogma.calls = [SILENT, second]
    flow = Flow(ogma.port).link()
    flow.say()
    assert len(ogma.sent("call")) == 2
    _nothing_sent(flow)


def test_after_a_silence_a_clear_no_sends_the_command_once(ogma, quick):
    ogma.calls = [SILENT, LEFT]
    flow = Flow(ogma.port).link()
    flow.say()
    _as_today(flow)


def test_ogma_stopping_between_the_two_tries_sends_nothing(ogma, quick, monkeypatch):
    flow = Flow(ogma.port).link()
    ogma.calls = [SILENT]
    real_send = OgmaClient.send

    def send(client, command):
        if command["do"] == "call" and ogma.sent("call"):
            raise ogma_client.OgmaUnreachableError("refused")
        return real_send(client, command)

    monkeypatch.setattr(OgmaClient, "send", send)
    flow.say()
    _nothing_sent(flow)


def test_the_real_delays_hold(ogma):
    ogma.calls = [SILENT]
    flow = Flow(ogma.port).link()
    started = time.monotonic()
    reply = flow.bridge.call(SPOKEN, False)
    assert reply.decision is AtcDecision.UNKNOWN
    assert 0.9 <= time.monotonic() - started < 2.0


# -- what is sent ---------------------------------------------------------------------------


def test_the_call_carries_the_raw_words_and_no_invented_measure(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port).link()
    flow.say()
    (press,) = ogma.sent("press")
    (call,) = ogma.sent("call")
    assert press.pop("fromMs") >= 0
    assert press == {"v": 1, "do": "press", "id": call["id"], "radio": 0}
    assert call.pop("fromMs") >= call.pop("toMs") >= 0
    assert call == {
        "v": 1,
        "do": "call",
        "id": call["id"],
        "text": SPOKEN,
        "local": "none",
        "radio": 0,
        "canClassify": False,
    }
    assert 1 <= len(call["id"]) <= 64
    for headers in ogma.headers:
        assert headers["Host"] == f"127.0.0.1:{ogma.port}"
        assert "Origin" not in headers


def test_ogma_learns_when_the_sentence_was_said_not_when_it_was_transcribed(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port).link()
    transcribe = flow.stop._stt.transcribe

    def slowly(path):
        time.sleep(0.3)
        return transcribe(path)

    flow.stop._stt.transcribe = slowly
    flow.start.execute()
    time.sleep(0.2)
    flow.drain()  # the press leaves late
    flow.stop.execute()
    (press,) = ogma.sent("press")
    (call,) = ogma.sent("call")
    assert 190 <= press["fromMs"] < 300
    assert 290 <= call["toMs"] < 450
    assert 190 <= call["fromMs"] - call["toMs"] < 300


def test_a_sentence_that_began_before_the_link_keeps_its_start(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port)
    flow.start.execute()
    time.sleep(0.1)
    flow.link()
    flow.stop.execute()
    assert ogma.sent("press") == []
    (call,) = ogma.sent("call")
    assert call["fromMs"] >= 95
    assert call["toMs"] < 95


def test_a_release_says_when_the_sentence_ended(ogma):
    flow = Flow(ogma.port, text="").link()
    flow.say()
    (release,) = ogma.sent("release")
    assert 0 <= release["toMs"] < 1000


# -- what a call means ------------------------------------------------------------------------


def test_the_language_model_reads_a_call_ogma_asks_about(ogma):
    ogma.calls = [ASKED]
    reader = Reader({"act": "request", "intent": "taxi", "sure": True})
    flow = Flow(ogma.port, reader=reader).link()
    flow.say()

    outcome = _nothing_sent(flow)
    (call,) = ogma.sent("call")
    assert call["canClassify"] is True
    assert ogma.sent("classified") == [
        {
            "v": 1,
            "do": "classified",
            "id": call["id"],
            "act": "request",
            "intent": "taxi",
            "sure": True,
        }
    ]
    (prompt,) = reader.prompts
    assert SPOKEN in prompt
    assert outcome.dispatch.accepted is True
    assert outcome.interpretation.model == "fake/reader"
    assert outcome.interpretation.decision == "request"
    assert outcome.interpretation.command == "taxi"
    assert outcome.interpretation.candidates == 2


@pytest.mark.parametrize(
    "answer",
    [
        LanguageModelError("timeout"),
        RuntimeError("bug"),
        {"act": "dance", "intent": "taxi", "sure": True},
        {"act": "request", "intent": "land", "sure": True},
        {},
        [],
    ],
)
def test_without_a_usable_reading_ogma_is_told_at_once_to_decide_alone(ogma, answer):
    ogma.calls = [ASKED]
    flow = Flow(ogma.port, reader=Reader(answer)).link()
    flow.say()
    (told,) = ogma.sent("classified")
    assert (told["act"], told["intent"], told["sure"]) == ("", "", False)
    assert _nothing_sent(flow).interpretation.decision == "error"


@pytest.mark.parametrize("answer", [LEFT, TAKEN])
def test_the_language_model_is_not_asked_when_ogma_does_not_want_it(ogma, answer):
    ogma.calls = [answer]
    reader = Reader({"act": "request", "intent": "taxi", "sure": True})
    Flow(ogma.port, reader=reader).link().say()
    assert reader.prompts == []
    assert ogma.sent("classified") == []


@pytest.mark.parametrize(
    "inquiry", [7, [], {"intents": 7}, {"intents": [7, {}, {"id": ""}, {"id": 7}, {"id": "taxi"}]}]
)
def test_a_strange_inquiry_never_stops_the_flow(ogma, inquiry):
    ogma.calls = [{**TAKEN, "classify": inquiry}]
    reader = Reader({"act": "none", "intent": "NONE", "sure": False})
    flow = Flow(ogma.port, reader=reader).link()
    flow.say()
    _nothing_sent(flow)
    assert len(ogma.sent("classified")) == (1 if isinstance(inquiry, dict) else 0)


@pytest.mark.parametrize(
    ("answer", "times"),
    [(SILENT, 2), (500, 2), (404, 1), ({"v": 1}, 1), ({"v": 1, "error": "off"}, 1)],
)
def test_the_reading_may_get_no_answer(ogma, quick, answer, times):
    # Ogma had already decided, or is gone: nothing else to do.
    ogma.calls, ogma.classified = [ASKED], answer
    reader = Reader({"act": "refusal", "intent": "NONE", "sure": True})
    flow = Flow(ogma.port, reader=reader).link()
    flow.say()
    assert len(ogma.sent("classified")) == times
    assert _nothing_sent(flow).dispatch.accepted is True


def test_a_call_lost_after_its_reading_shows_why(ogma):
    ogma.calls, ogma.classified = [ASKED], {**TAKEN, "heard": False, "why": "too late"}
    reader = Reader({"act": "request", "intent": "taxi", "sure": True})
    flow = Flow(ogma.port, reader=reader).link()
    flow.say()
    assert _nothing_sent(flow).dispatch.accepted is False
    assert flow.reporter.lines[-1] == ("Ogma: too late", StatusLevel.WARNING)


def test_the_reading_leaves_the_radio_button_free(ogma):
    ogma.calls = [ASKED]
    later = []
    reader = Reader({"act": "request", "intent": "taxi", "sure": True})
    flow = Flow(ogma.port, reader=reader).link()
    flow.stop._run_in_background = later.append
    flow.say()
    assert reader.prompts == []
    assert flow.telemetry.outcomes == []
    flow.start.execute()  # the next sentence
    (step,) = later
    step()
    assert len(ogma.sent("classified")) == 1
    _nothing_sent(flow)


def test_each_press_has_its_own_id(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port).link()
    flow.say()
    flow.say()
    first, second = ogma.sent("call")
    assert first["id"] != second["id"]


def test_a_command_known_word_for_word_is_announced(ogma):
    ogma.calls = [LEFT]
    flow = Flow(ogma.port, snapper=PhraseSnapper([CORRECTED])).link()
    flow.say()
    (call,) = ogma.sent("call")
    assert call["local"] == "exact"


def test_a_long_text_is_cut_to_400_bytes_between_two_characters(ogma):
    ogma.calls = [TAKEN]
    Flow(ogma.port).link().bridge.call("a" + "é" * 300, False)
    (call,) = ogma.sent("call")
    assert call["text"] == "a" + "é" * 199


# -- the radio button -----------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "note kobuleti is open"])
def test_a_press_without_a_call_is_released(ogma, text):
    flow = Flow(ogma.port, text=text).link()
    flow.say()
    (press,) = ogma.sent("press")
    assert [request["id"] for request in ogma.sent("release")] == [press["id"]]
    assert ogma.sent("call") == []
    assert flow.sink.sent == []
    assert flow.kneeboard.sent == (["Kobuleti is open"] if text else [])


def test_a_recording_that_fails_to_start_is_released(ogma):
    flow = Flow(ogma.port).link()

    def fail():
        raise RuntimeError("no microphone")

    flow.start._recorder.start = fail
    with pytest.raises(RuntimeError):
        flow.start.execute()
    assert flow.bridge._transmission == ""


def test_a_press_already_over_is_never_sent_late(ogma):
    # Sent after the call, it would leave the controllers waiting for nothing.
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port).link()
    flow.start.execute()
    flow.stop.execute()
    flow.drain()
    assert ogma.sent("press") == []
    assert len(ogma.sent("call")) == 1


def test_a_mute_ogma_never_delays_the_recording(ogma):
    ogma.press = SILENT
    flow = Flow(ogma.port)
    flow.bridge.start()
    _wait_until(lambda: flow.bridge.linked)
    started = time.monotonic()
    flow.start.execute()
    assert time.monotonic() - started < 0.1
    _wait_until(lambda: ogma.sent("press"))
    flow.exit.set()


def test_the_call_waits_for_a_press_being_sent(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port)
    flow.bridge.start()
    _wait_until(lambda: flow.bridge.linked)
    for _ in range(20):
        flow.start.execute()
        flow.stop.execute()
    flow.exit.set()
    called = set()
    for request in list(ogma.requests):
        if request["do"] == "call":
            called.add(request["id"])
        elif request["do"] == "press":
            assert request["id"] not in called
    assert len(called) == 20


# -- the link ---------------------------------------------------------------------------------


def test_the_heartbeat_keeps_the_lease_and_finds_ogma_again(ogma):
    flow = Flow(ogma.port)
    flow.bridge.start()
    _wait_until(lambda: len(ogma.sent("hello")) >= 3)
    ogma.hello = {"v": 1, "error": "closing"}
    ogma.about = 404
    _wait_until(lambda: not flow.bridge.linked)
    ogma.hello = {"v": 1, "on": True}
    ogma.about = ABOUT
    _wait_until(lambda: flow.bridge.linked)
    flow.exit.set()
    assert flow.bridge_lines()[-1] == "Ogma bridge: connected to Ogma 0.52.0"


def test_a_busy_ogma_keeps_the_link(ogma, quick):
    flow = Flow(ogma.port).link()
    ogma.hello = ogma.about = SILENT
    flow.bridge._words_due = 0.0
    flow.link()
    assert flow.bridge.linked


def test_only_words_a_provider_accepts_are_kept(ogma):
    ogma.about = {
        **ABOUT,
        "words": ["Batumi Tower", " X-ray ", "Batumi :1.0", "", 7, "a" * 51, *["taxi"] * 100],
    }
    flow = Flow(ogma.port).link()
    assert flow.bridge.words()[:3] == ("Batumi Tower", "X-ray", "taxi")
    assert len(flow.bridge.words()) == 50
    ogma.close()
    flow.bridge._send("hello")
    assert flow.bridge.words() == ()


def test_calls_taken_by_ogma_do_not_count_as_commands(ogma):
    ogma.calls = [TAKEN]
    flow = Flow(ogma.port).link()
    flow.say()
    assert ComputeMetrics(FakeTelemetryReader(flow.telemetry.outcomes)).execute().total == 0
