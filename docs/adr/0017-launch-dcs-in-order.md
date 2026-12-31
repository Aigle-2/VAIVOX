# ADR-0017: Launch the flight programs in order

**Status:** Accepted
**Date:** 2026-12-31
**Deciders:** Project owner (Aigle_2)

## Context

VAIVOX depends on VoiceAttack, VAICOM, and DCS, and pilots often add SRS. Order matters because of one
file, `RadioCommandDialogsPanel.lua`:

- DCS reads it once, when it starts.
- VAICOM rewrites it each time VoiceAttack starts **and** closes.
- VAIVOX adds its F10 hook to it (ADR-0012).

Nothing enforced the order, and a closed VoiceAttack was only noticed at the first command. Two VAICOM
behaviors, read in its source and seen on a real install (2026-12), made it worse:

- Since 3.2 VAICOM keeps other tools' blocks but adds a blank line at each write. VAIVOX took it for a
  change, rewrote its hook and, with DCS running, wrongly ordered a restart.
- Its upgrade to 3.2 can leave the previous version's code after the new one. The last copy wins.

## Decision

- **A "Launch DCS" button.** It opens VoiceAttack, waits for the VAIVOX plugin to answer and for VAICOM to
  open UDP port 33492, which it does after writing the DCS files. Then it checks the hook and opens SRS
  (optional) and DCS.
- **The pilot decides.** When something is not ready after 60 seconds, VAIVOX says what and asks whether to
  start DCS anyway.
- **It reports and never updates.** Outdated VAICOM or SRS versions and duplicated VAICOM code are only
  reported. The version check asks GitHub and can be turned off (`check_updates`).
- **Straight to the main menu.** DCS starts without the version choice in Steam and the DCS launcher
  (`steam.exe -applaunch 223750 --no-launcher`). `dcs_skip_launcher=false`
  brings them back, for example to choose VR. `DCS.exe` cannot be opened directly with the Steam version: it
  starts again through Steam.
- **Blank lines at the end of the panel are not a change.**

## Options considered

- **Removing the DCS hook**, by reading the F10 menu in VAICOM's memory from the VAIVOX plugin, which runs
  in the same process. No shared file any more, but it relies on VAICOM's internals, and an outdated menu
  would fire the wrong action. To be prototyped.
- **Moving the hook to `Scripts/Hooks`**, as SRS 2.5 did. That file would be VAIVOX's own, but DCS seems to
  run it apart from the radio panel, so the F10 menu may be out of reach. Not tested.
- **Repairing VAICOM's duplicated code.** The file belongs to DCS and the code to VAICOM: the pilot is told
  how to do it instead.

## Consequences

- One click replaces an order to remember. Starting the programs by hand still works.
- VAIVOX relies on VAICOM's port number. If it changes, the wait ends with the question, not a failure.
- VoiceAttack and DCS versions are not checked: Steam and their own updaters do it.
- Some clicks stay: the Windows prompt when VoiceAttack or SRS runs as administrator, and the VoiceAttack
  tips window, as its plugins wait for it.
