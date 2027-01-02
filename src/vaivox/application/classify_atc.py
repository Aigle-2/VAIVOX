"""Use case: ask a language model what a radio call to Ogma's ATC does (ADR-0018).

Ogma decides that the call is for its controllers, and lists what it may mean. The model only
picks an act and an entry of that list. Ogma checks the answer, reads every number from the
transcript itself, and decides alone when there is no answer.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from vaivox.application.ports import (
    AtcAct,
    AtcInquiry,
    AtcReading,
    Clock,
    LanguageModel,
    LanguageModelError,
    StatusLevel,
    StatusReporter,
)
from vaivox.domain.commands.languages import SpokenLanguage
from vaivox.domain.telemetry.model import InterpretationSummary

_LOGGER = logging.getLogger(__name__)

NO_INTENT = "NONE"

#: Ogma decides alone after 3 seconds: a later answer would be paid for and ignored.
ANSWER_TIMEOUT_SECONDS = 2.5

_SYSTEM_PROMPT = """\
You read a pilot's radio call to an air traffic controller of DCS World and say what it does.
A program acts on your answer. Clearing an aircraft that did not ask for it is dangerous. An \
unsure answer is harmless: the controller asks the pilot to confirm.
The call comes from speech recognition: words may be misheard as similar-sounding ones.
{spoken}
"act" is the first of these that applies:
- emergency: distress or a failure happening now (mayday, pan, fire, engine out, fuel nearly gone, \
loss of control, ejecting), even if the call also refuses or asks something. Practice failures \
(simulated flameout) and "eject flares" are not emergencies.
- refusal: the pilot cannot or will not do something, cancels it, or takes it back, even if the \
call holds the words of a request: "unable to taxi", "we cannot take off", "cancel the landing".
- no: a no to the question the controller is waiting on.
- yes: a plain yes to the question the controller is waiting on. Never when no question is \
waiting. "Roger", "stand by" and "is that correct?" are not a yes.
- readback: the pilot repeats or acknowledges an instruction, and a readback is expected.
- request: the pilot asks for, or reports, one thing of the list, now and without a condition.
- question: the pilot only wants information.
- none: anything else, such as noise, talk to somebody else, a wish for later ("when number one is \
airborne", "in five minutes"), or several requests at once.
"intent" is the id of the listed request that the call makes, for a request or a question. \
Otherwise, or if no entry fits exactly, it is NONE.
"sure" is true only if the call is clear and complete, and no other reading is plausible.

Examples, with taxi listed:
"Batumi ground, Colt one one, request taxi" -> {"act": "request", "intent": "taxi", "sure": true}
"could we get rolling to the runway" -> {"act": "request", "intent": "taxi", "sure": true}
"we can't taxi, brakes are stuck" -> {"act": "refusal", "intent": "NONE", "sure": true}
"request tax see uh" -> {"act": "request", "intent": "taxi", "sure": false}
"mayday, unable to land" -> {"act": "emergency", "intent": "NONE", "sure": true}

Reply with only a JSON object: {"act": "<act>", "intent": "<id>", "sure": <true or false>}"""

_PHASES = {"ground": "on the ground", "air": "in the air"}


def system_prompt(languages: Sequence[SpokenLanguage] = ()) -> str:
    """Return the instructions, for a pilot who speaks English and ``languages``."""
    spoken = ""
    if languages:
        names = ", ".join(language.name for language in languages)
        spoken = f"The pilot speaks English, {names}, or a mix of them in one sentence.\n"
    return _SYSTEM_PROMPT.replace("{spoken}", spoken)


def _user_prompt(text: str, inquiry: AtcInquiry) -> str:
    meanings = {intent.id: intent.meaning for intent in inquiry.intents}
    waiting = "nothing"
    if inquiry.asking:
        waiting = f"a yes or a no to: confirm {meanings.get(inquiry.asking, inquiry.asking)}?"
    elif inquiry.readback:
        waiting = "a readback of the last instruction"
    listing = "\n".join(f"{intent.id}: {intent.meaning}" for intent in inquiry.intents)
    return (
        f"The aircraft is {_PHASES.get(inquiry.phase, 'in an unknown place')}.\n"
        f"The controller is waiting for {waiting}.\n"
        f"Requests:\n{listing}\n{NO_INTENT}: none of them\n\n"
        f'Call: "{text}"'
    )


def _schema(inquiry: AtcInquiry) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            "act": {"type": "string", "enum": [act.value for act in AtcAct]},
            "intent": {
                "type": "string",
                "enum": [*(intent.id for intent in inquiry.intents), NO_INTENT],
            },
            "sure": {"type": "boolean"},
        },
        "required": ["act", "intent", "sure"],
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Classification:
    """What the model made of a call.

    Attributes:
        reading: What to tell Ogma, or ``None`` when the model gave nothing usable.
        summary: The telemetry record of the attempt.
    """

    reading: AtcReading | None
    summary: InterpretationSummary


class ClassifyAtc:
    """Ask the model what a call does, and check that the answer is one Ogma offered."""

    def __init__(
        self,
        get_model: Callable[[], LanguageModel | None],
        clock: Clock,
        reporter: StatusReporter,
        get_languages: Callable[[], Sequence[SpokenLanguage]] = tuple,
    ) -> None:
        """Wire the model.

        Args:
            get_model: The configured model, read per call; ``None`` when the feature is off.
                May raise ``LanguageModelError``.
            clock: Measures how long the model took.
            reporter: Shows the outcome to the pilot.
            get_languages: The languages the pilot speaks besides English (ADR-0014).
        """
        self._get_model = get_model
        self._clock = clock
        self._reporter = reporter
        self._get_languages = get_languages

    def available(self) -> bool:
        """Return whether a model can be asked. Without one, Ogma understands calls alone."""
        return self._model() is not None

    def execute(self, text: str, inquiry: AtcInquiry) -> Classification:
        """Ask what ``text`` does. Never raises: Ogma is waiting for an answer, even an empty one.

        Args:
            text: The transcript, as sent to Ogma.
            inquiry: What Ogma wants to know.

        Returns:
            The reading and its telemetry record.
        """
        model = self._model()
        if model is None:  # turned off since the call
            return Classification(None, InterpretationSummary(model="", decision="error"))
        started = self._clock.now()
        reading: AtcReading | None = None
        error_text: str | None = None
        try:
            answer = model.generate(
                system_prompt(self._get_languages()),
                _user_prompt(text, inquiry),
                _schema(inquiry),
                ANSWER_TIMEOUT_SECONDS,
            )
            reading = _checked(answer, inquiry)
        except LanguageModelError as error:
            error_text = str(error)
        except Exception as error:
            _LOGGER.exception("The language model failed on a call to Ogma.")
            error_text = type(error).__name__
        elapsed = (self._clock.now() - started).total_seconds()
        self._report(model.name, reading, elapsed, error_text)
        return Classification(
            reading,
            InterpretationSummary(
                model=model.name,
                decision="error" if reading is None else reading.act.value,
                command=None if reading is None else reading.intent or None,
                candidates=len(inquiry.intents),
                duration_ms=round(elapsed * 1000),
                error=error_text,
            ),
        )

    def _model(self) -> LanguageModel | None:
        try:
            return self._get_model()
        except LanguageModelError as error:
            _LOGGER.warning("The language model cannot read calls to Ogma: %s", error)
            return None

    def _report(
        self, model: str, reading: AtcReading | None, elapsed: float, error: str | None
    ) -> None:
        timing = f"{model}, {elapsed:.1f} s"
        if reading is None:
            _LOGGER.warning("AI reading of a call failed (%s): %s", timing, error)
            self._reporter.report(
                f"AI reading failed ({timing}): {error}. Ogma decides alone.", StatusLevel.WARNING
            )
            return
        meaning = " ".join(filter(None, (reading.act.value, reading.intent)))
        doubt = "" if reading.sure else ", not sure"
        self._reporter.report(
            f"AI reading for Ogma: {meaning}{doubt} ({timing})", StatusLevel.DETAIL
        )


def _checked(answer: object, inquiry: AtcInquiry) -> AtcReading:
    """Return the reading ``answer`` holds: not every provider enforces the schema.

    Raises:
        LanguageModelError: If the act is not one of :class:`AtcAct`, or the intent is unknown.
    """
    fields = answer if isinstance(answer, dict) else {}
    try:
        act = AtcAct(fields.get("act"))
    except ValueError:
        raise LanguageModelError("the reply holds no known act") from None
    intent = fields.get("intent")
    if intent in (None, "", NO_INTENT):
        intent = ""
    elif intent not in {offered.id for offered in inquiry.intents}:
        raise LanguageModelError("the reply holds an intent Ogma did not offer")
    return AtcReading(act=act, intent=str(intent), sure=fields.get("sure") is True)


__all__ = [
    "ANSWER_TIMEOUT_SECONDS",
    "NO_INTENT",
    "Classification",
    "ClassifyAtc",
    "system_prompt",
]
