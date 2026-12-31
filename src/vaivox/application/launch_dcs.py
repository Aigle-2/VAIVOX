"""Open everything a flight needs, in the right order (ADR-0017)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from vaivox.application.ports import FlightPrograms, StatusLevel, StatusReporter

#: How long VoiceAttack and VAICOM get to start.
START_TIMEOUT_SECONDS = 60


class LaunchDcs:
    """Open VoiceAttack, wait until the DCS files are ready, then open SRS and DCS.

    DCS reads its radio panel once, when it starts. VAICOM writes that file each time
    VoiceAttack starts, and VAIVOX adds its hook after it, so DCS must come last.
    """

    def __init__(
        self,
        programs: FlightPrograms,
        reporter: StatusReporter,
        wait: Callable[[float], bool],
    ) -> None:
        """Wire the use case.

        Args:
            programs: The programs to open and check.
            reporter: Tells the pilot what is happening.
            wait: Sleeps for the given seconds and returns ``True`` when VAIVOX is closing.
        """
        self._programs = programs
        self._reporter = reporter
        self._wait = wait

    def execute(self, start_anyway: Callable[[Sequence[str]], bool]) -> bool:
        """Open the programs.

        Args:
            start_anyway: Asks the pilot whether to open DCS despite these problems.

        Returns:
            Whether DCS was opened.
        """
        if self._programs.dcs_is_running():
            self._reporter.report("DCS is already running", StatusLevel.WARNING)
            return False
        problems = self._prepare()
        if problems is None:
            return False
        for problem in problems:
            self._reporter.report(problem, StatusLevel.WARNING)
        if problems and not start_anyway(problems):
            self._reporter.report("DCS was not started", StatusLevel.WARNING)
            return False
        srs_problem = self._programs.open_srs()
        if srs_problem is not None:
            self._reporter.report(srs_problem, StatusLevel.WARNING)
        dcs_problem = self._programs.open_dcs()
        if dcs_problem is not None:
            self._reporter.report(dcs_problem, StatusLevel.ERROR)
            return False
        self._reporter.report("Starting DCS", StatusLevel.SUCCESS)
        return True

    def _prepare(self) -> list[str] | None:
        """Return what is not ready for the flight, or ``None`` when VAIVOX is closing."""
        problems: list[str] = []
        self._reporter.report("Waiting for VoiceAttack and VAICOM...", StatusLevel.INFO)
        voiceattack_problem = self._programs.open_voiceattack()
        for advice in self._programs.advice():
            self._reporter.report(advice, StatusLevel.WARNING)
        if voiceattack_problem is not None:
            problems.append(voiceattack_problem)
        else:
            for _second in range(START_TIMEOUT_SECONDS):
                if self._programs.voiceattack_is_ready() and self._programs.vaicom_is_ready():
                    break
                if self._wait(1.0):
                    return None
            else:
                problems.append(self._what_did_not_start())
        panel_problem = self._programs.prepare_radio_panel()
        if panel_problem is not None:
            problems.append(panel_problem)
        return problems

    def _what_did_not_start(self) -> str:
        if not self._programs.voiceattack_is_ready():
            return (
                "The VAIVOX plugin does not answer in VoiceAttack. Check that plugins are "
                "enabled in the VoiceAttack options."
            )
        return "VAICOM did not start in VoiceAttack. Look at the VoiceAttack window."
