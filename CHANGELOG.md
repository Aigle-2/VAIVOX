# Changelog

## Next version (not released yet)

### New

- **Speech recognition on your computer**, with `stt_backend=parakeet`: no key, no cost, nothing sent, and
  the graphics card stays free for DCS. It is in the normal release and downloads its model once (480 MB).
  ElevenLabs stays the default. With Parakeet, turn on the AI fallback too.
- **Ogma bridge**, off by default. One radio button for the voice ATC
  [Ogma](https://github.com/Complexfr/Ogma---DCS-World-ATC) and VoiceAttack: VAIVOX asks Ogma whether a
  call is for its controllers and sends the rest to VoiceAttack, never both. It needs a version of Ogma
  that has the bridge.
- With the AI fallback on too, the language model tells Ogma what your calls to its controllers mean. The
  text of these calls goes to your provider.

### Changed

- If `stt_backend` is empty, VAIVOX uses `parakeet` instead of `faster_whisper`.

### Known limits

- Parakeet was measured with synthetic voices only, not with real pilots.
- The Ogma bridge passes the automated tests against a fake Ogma. It has not been tried with the real
  one, or in flight.

## 0.11.0 (2026-12-31)

First public release of VAIVOX. It replaces
[WhisperAttackAPI](https://github.com/Aigle-2/WhisperAttackAPI) `v1.2.2-api.2`: the version numbers start
again, so 0.11.0 is newer than 1.2.2.

### New

- **AI fallback**, off by default. When VoiceAttack does not know what you said, a language model
  picks the command you meant from your own list, or none. Works with Anthropic, OpenAI, Gemini,
  Mistral, a local model, and others.
- **Other languages**, off by default, needs the AI fallback. Give commands in French, German,
  Spanish, Italian, Portuguese, Dutch, or Polish, alone or mixed with English. Only French has been
  measured.
- **Commands of your aircraft.** VAIVOX detects the aircraft you fly and ignores the commands of the
  others. In the F-4E, "Place the wheelchocks" sends the F-4E's own command.
- **Launch DCS**, a button that opens VoiceAttack, waits for VAICOM, then opens DCS, and SRS if you ask
  for it. DCS goes straight to its main menu; `dcs_skip_launcher=false` brings back Steam's version choice
  and the DCS launcher. The button also tells you when VAICOM or SRS is outdated.
- **AI agents** such as Claude Code or Codex can install VAIVOX with you, explain why a command failed,
  and, if you allow it, send commands. See [the guide](docs/AI_AGENTS.md).
- **ElevenLabs Scribe v3**, with `elevenlabs_model=scribe_v3`. Scribe v2 stays the default.

### Fixed

- With VAICOM 3.2, VAIVOX asked to restart DCS each time VoiceAttack started or closed.
- VAIVOX warned "DCS menu link lost" in the DCS main menu and while a mission was loading.
- A command that vaguely resembled an item of the mission's F10 menu could be dropped.
- Commands beyond the first 2,000 were missing from the generated vocabulary. It is regenerated
  once, at the first start.
- The README gave an ElevenLabs cost about six times too low. A short command costs about $0.0014.

### Since WhisperAttackAPI

- Commands are corrected toward the ones your VAICOM install really has, and VAIVOX shows whether
  VoiceAttack knew them.
- The mission's F10 menu is read live from DCS, and its items can be called by voice.
- A **Commands** window lists everything you can say.
- VAIVOX needs VoiceAttack 2 and its own plugin. It installs beside WhisperAttack, but the two cannot
  run at the same time.
- `README_FIRST.txt`, in the ZIP, explains how to keep your WhisperAttack vocabulary.

### Known limits

- The F10 fix passes the automated tests, but has not been confirmed in a live mission. Aircraft
  detection has only been confirmed in the F-4E.
- **Launch DCS** has been confirmed with the Steam version of DCS, not with the standalone version.
- Calls to the mission's F10 menu must stay in English.
- The programs are not signed, so Windows may warn you at the first start.
