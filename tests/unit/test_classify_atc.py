"""Unit tests for reading a radio call with a language model (ADR-0018)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from vaivox.application.classify_atc import (
    ANSWER_TIMEOUT_SECONDS,
    ClassifyAtc,
    system_prompt,
)
from vaivox.application.ports import (
    AtcAct,
    AtcInquiry,
    AtcIntent,
    AtcReading,
    LanguageModelError,
    StatusLevel,
)
from vaivox.domain.commands.languages import LANGUAGES

INQUIRY = AtcInquiry(
    phase="ground",
    intents=(AtcIntent("taxi", "taxi, as in: request taxi"), AtcIntent("info", "information")),
)


class Model:
    name = "fake/model"

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def generate(self, system, user, schema, timeout):
        self.asked.append((system, user, schema, timeout))
        return self.answer


class Clock:
    def __init__(self):
        self.time = datetime(2027, 1, 1, tzinfo=UTC)

    def now(self):
        self.time += timedelta(seconds=0.4)
        return self.time


class Reporter:
    def __init__(self):
        self.lines = []

    def report(self, message, level=StatusLevel.INFO):
        self.lines.append((message, level))


def _classify(answer, inquiry=INQUIRY, text="request taxi", **options):
    model, reporter = Model(answer), Reporter()
    use_case = ClassifyAtc(lambda: model, Clock(), reporter, **options)
    return use_case.execute(text, inquiry), model, reporter


@pytest.mark.parametrize("act", list(AtcAct))
def test_each_act_is_read(act):
    result, _, _ = _classify({"act": act.value, "intent": "NONE", "sure": True})
    assert result.reading == AtcReading(act, "", True)
    assert result.summary.decision == act.value
    assert result.summary.duration_ms == 400


@pytest.mark.parametrize("sure", [False, None, "true", 1])
def test_only_a_real_true_is_sure(sure):
    result, _, reporter = _classify({"act": "request", "intent": "taxi", "sure": sure})
    assert result.reading == AtcReading(AtcAct.REQUEST, "taxi", False)
    assert reporter.lines == [
        ("AI reading for Ogma: request taxi, not sure (fake/model, 0.4 s)", StatusLevel.DETAIL)
    ]


@pytest.mark.parametrize(
    "answer",
    [
        {"act": "clearance", "intent": "taxi", "sure": True},
        {"act": ["request"], "intent": "taxi", "sure": True},
        {"act": "request", "intent": "takeoff", "sure": True},
        {"act": "request", "intent": ["taxi"], "sure": True},
        {"intent": "taxi", "sure": True},
        "request",
    ],
)
def test_an_answer_ogma_did_not_offer_is_no_answer(answer):
    result, _, reporter = _classify(answer)
    assert result.reading is None
    assert result.summary.decision == "error"
    ((line, level),) = reporter.lines
    assert line.startswith("AI reading failed")
    assert level is StatusLevel.WARNING


def test_the_model_gets_the_words_the_situation_and_the_closed_list():
    _, model, _ = _classify({"act": "none", "intent": "NONE", "sure": False}, text="roulage ?")
    ((_, user, schema, timeout),) = model.asked
    assert "on the ground" in user
    assert "waiting for nothing" in user
    assert "taxi: taxi, as in: request taxi" in user
    assert 'Call: "roulage ?"' in user
    assert schema["properties"]["act"]["enum"] == [act.value for act in AtcAct]
    assert schema["properties"]["intent"]["enum"] == ["taxi", "info", "NONE"]
    assert timeout == ANSWER_TIMEOUT_SECONDS < 3


@pytest.mark.parametrize(
    ("inquiry", "expected"),
    [
        (AtcInquiry("ground", "taxi", True, INQUIRY.intents), "confirm taxi, as in: request taxi?"),
        (AtcInquiry("air", "land"), "a yes or a no to: confirm land?"),
        (AtcInquiry("air", "", True), "a readback of the last instruction"),
        (AtcInquiry(), "in an unknown place"),
    ],
)
def test_the_model_knows_what_the_controller_waits_for(inquiry, expected):
    _, model, _ = _classify({"act": "yes", "intent": "NONE", "sure": True}, inquiry)
    assert expected in model.asked[0][1]


def test_the_languages_of_the_pilot_are_named():
    french = (LANGUAGES["fr"],)
    _, model, _ = _classify(
        {"act": "none", "intent": "", "sure": False}, get_languages=lambda: french
    )
    assert model.asked[0][0] == system_prompt(french)
    assert "English, French, or a mix" in system_prompt(french)
    assert "The pilot speaks" not in system_prompt()


def _unusable():
    raise LanguageModelError("no key")


@pytest.mark.parametrize("get_model", [lambda: None, _unusable])
def test_without_a_model_ogma_is_told_nothing(get_model):
    reporter = Reporter()
    use_case = ClassifyAtc(get_model, Clock(), reporter)
    assert use_case.available() is False
    assert use_case.execute("request taxi", INQUIRY).reading is None
    assert reporter.lines == []
