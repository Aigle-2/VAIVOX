# Security Model

VAIVOX is a local desktop companion for VoiceAttack, VAICOM, and DCS. It is not designed
as a network service.

## Local Sockets

- The inbound control socket binds to `127.0.0.1:65432` by default.
- The VoiceAttack plugin listener is expected on `127.0.0.1:65433`.
- Non-local control binds are refused at runtime.
- A non-local `voiceattack_host` logs a warning because commands would leave the local
  machine.

These defaults allow VAIVOX to be installed side by side with upstream WhisperAttack
without clobbering files or VoiceAttack plugin identity, but they do not support running
both STT servers at the same time while the localhost ports are shared.

## Introspection API

The HTTP introspection API is off by default. When enabled, it is restricted to localhost
binds and can require a bearer token with `api_token`. Requests sent by a web page are refused, so a
site open in your browser cannot fire commands.

Mutating actions are separately gated by `api_actions_enabled=false` by default. POST
bodies are capped by `api_max_post_bytes`; oversized requests return `413 Payload Too
Large`.

The MCP server for AI agents runs only when your agent starts it. It reads your saved settings,
without the secrets, and the history of what you said, and gives them to your agent, which sends them
to its AI provider. It can act only through the introspection API, with the same two settings
(ADR-0016).

## Speech Recognition

With `elevenlabs` (default), `openai`, or `deepgram`, VAIVOX sends that provider what you say while you
hold push-to-talk, with words from your vocabulary. With `parakeet` or `faster_whisper`, your voice
stays on this computer.

`parakeet` downloads its model once from GitHub. VAIVOX refuses a file whose SHA-256 is not the expected
one, and unpacks only the files it knows (ADR-0019).

## Secrets

Provider keys should live in user environment variables, not in `settings.cfg`. VAIVOX
redacts config keys containing `api_key`, `token`, `secret`, or `password` before writing
configuration to the UI, logs, or introspection responses.

## AI Fallback

The AI fallback (ADR-0013) is off by default. When it is on and VoiceAttack does not know a
command, VAIVOX sends the provider you chose the transcribed sentence and a shortlist of your
command names (30 by default). It sends no audio, file, or account detail. What the provider
keeps is governed by its own terms.

If you also turn on other languages (ADR-0014), VAIVOX sends your command names to that provider
once per language, to translate them.

- Keys are read from environment variables only and are never logged.
- Addresses must use `https`, except on this computer. Redirects are refused, so a key cannot
  be forwarded to another host.
- A preset's key is not sent to a changed address unless `llm_api_key_env` names it explicitly.
- The model can only pick from the shortlist. VAIVOX then checks numbers and negations, and
  never offers `Eject` commands.

## Ogma Bridge

The Ogma bridge (ADR-0018) is off by default. When it is on, VAIVOX talks to Ogma at `127.0.0.1` only,
on `ogma_port`, and follows no redirect. It sends the transcript of what you say, kneeboard notes
excepted, and when the radio button is pressed and released. It sends no audio.

- **Your calls to Ogma's controllers now go through VAIVOX's speech recognition.** Ogma alone recognizes
  your voice on your computer. With ElevenLabs, OpenAI, or Deepgram, the recording is sent to that
  provider. Use `parakeet` to keep it on your computer.
- **With the AI fallback on, the text of each call Ogma takes goes to your language-model provider**, with
  the flight phase, the question the controller asked, and the list of possible requests. What is not for
  Ogma's controllers is never sent for this reason. Turn the AI fallback off to stop it. The model only
  picks from fixed lists, and Ogma checks its answer and reads every number itself.
- Ogma suggests words to recognize, such as airfields and callsigns, possibly with pilot names. Up to 50
  are sent to that provider with each recording. Remove `mission_f10` from `stt_keyterm_sources` to stop
  it, along with the names of the mission's F10 menu.
- There is no password, as for the other local ports. A program on your computer that takes Ogma's port
  could read your transcripts and keep commands from reaching VoiceAttack.

## Update Check

When you click **Launch DCS**, VAIVOX asks `api.github.com` for the latest version of VAICOM and SRS,
if they are installed. It sends nothing about you or your computer beyond the request itself, and it
installs nothing. Set `check_updates=false` in `settings.cfg` to turn it off (ADR-0017).

## Telemetry

Telemetry is local-only and enabled by default. It writes reconciliation records,
including transcribed utterance text, to `%LOCALAPPDATA%\VAIVOX\telemetry.jsonl`.

Set `telemetry_enabled=false` in `settings.cfg` to disable telemetry.
