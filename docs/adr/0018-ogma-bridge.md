# ADR-0018: One radio button for Ogma and VoiceAttack

**Status:** Accepted
**Date:** 2027-01-02
**Deciders:** Project owner (Aigle_2), with the agreement of Ogma's owner

## Context

[Ogma](https://github.com/Complexfr/Ogma---DCS-World-ATC) is a voice ATC for DCS. It runs on the
pilot's computer and listens to its own radio keys. A pilot who also uses VAICOM needs one button for
Ogma and another for VAIVOX, or both programs answer the same sentence.

VAIVOX cannot tell who a call is for: it does not know the frequency, the question a controller just
asked, or the readback one is waiting for. Ogma does.

## Decision

Add an optional bridge, **off by default** (`ogma_bridge`), to Ogma's local address
`http://127.0.0.1:47810/api/bridge`. The protocol is shared with Ogma: change it in both programs.

1. **Ogma decides, VAIVOX asks.** VAIVOX transcribes, resolves the command, then sends the raw
   transcript and whether it has a command with exactly these words (`local`: `exact` or `none`). It
   dispatches nothing before the answer.
2. **One recipient, never two.** A lost call can be said again; a doubled order cannot be taken back.

   | Case | What VAIVOX does |
   | --- | --- |
   | Bridge off, Ogma absent, too old, off, closing, or of another protocol version | Works as without the bridge |
   | Ogma takes the call | Nothing goes to VoiceAttack, the phrase snap, learning, or the AI fallback |
   | Ogma takes it and asks what it means | The same, and the language model is asked once (rule 8) |
   | Ogma takes it, but no controller heard it | The same, and the reason is shown |
   | Ogma leaves the call | Works as without the bridge |
   | Connected, but no usable answer within 500 ms | Asks once more with the same id, then sends nothing and says so |

   After a silent first try, only a clear "not for me" lets the sentence go to VoiceAttack: Ogma may
   have acted on the first request. The same id makes Ogma repeat its answer without acting twice.
3. **The link lives in the background.** A thread sends `hello` every 2 seconds, which keeps Ogma from
   listening to its own keys, and `press` and `release`, so recording never waits. A call waits for its
   own `press` to be sent, and a `press` that comes too late is dropped. Without a link, a sentence goes
   to VoiceAttack at once. Ogma listens to its own keys again 6 seconds after the last message.
4. **"Exactly these words" is not a score.** The resolver and the snapper flag it where they compare the
   whole sentence. Inferred matches also score 100.
5. **Kneeboard notes and simulated sentences** (`POST /reconcile/simulate`) never go to Ogma.
6. **Ogma's words help speech recognition.** At most 50 are added to the live `mission_f10` keyterms, so
   they cannot push out the pilot's vocabulary with a provider that accepts 100.

7. **VAIVOX dates each sentence.** `press` carries `fromMs`, `release` carries `toMs`, and `call` both: how
   many milliseconds ago the recording began and ended, when the request leaves. Ogma needs them to find
   the radio that was selected and the question that had been asked by then, whatever transcription
   took. Ages need no common clock. They come from `perf_counter`, since `monotonic` counts by 16 ms on
   Windows. Only one of the two programs records a sentence: while the heartbeat runs, Ogma transcribes
   the pilot from nowhere else, SRS included.
8. **The language model reads the calls Ogma asks about.** If one is configured (`llm_enabled`), `call`
   says `canClassify: true`. Ogma decides first, alone, whether the call is for it, so the model is never
   asked about anything else. It may then answer with `classify`: the flight phase, the question or the
   readback it waits for, and the closed list of requests that fit. `ClassifyAtc` asks the model for
   three fields and sends them back with the same `id`, off the push-to-talk thread:

   | Field of `classified` | Value |
   | --- | --- |
   | `act` | `emergency`, `refusal`, `yes`, `no`, `request`, `question`, `readback`, `none`; empty when there is no usable answer |
   | `intent` | One of the listed ids, or empty |
   | `sure` | `false` makes the controller ask the pilot to confirm |

   The model returns no number, runway, or callsign: Ogma reads them in the transcript. An act or an
   intent out of the lists counts as no answer. VAIVOX waits 2.5 seconds for the model. Ogma decides
   alone at 3 seconds, or at once when told that there is no answer, and ignores what comes later.

## Consequences

- With the AI fallback and the bridge both on, every call Ogma takes goes to the language model, except
  clear emergencies and calls to the AWACS, tanker, and the like. It costs money with an online provider,
  and the controller answers after the model does.
- How often a model reads a call correctly has not been measured. The guards of Ogma apply to what it says.
- With an online speech-to-text provider, calls to Ogma's controllers leave the computer, which they do
  not with Ogma alone. See [SECURITY_MODEL.md](../SECURITY_MODEL.md#ogma-bridge).
- An Ogma that is stuck but still connected blocks every command, each with an error message, until it
  is closed or the bridge is turned off. This is the price of rule 2.
- The protocol has no password. A program that takes Ogma's port could read and swallow the sentences.
- The radio is always sent as 0: VAIVOX does not know which one was pressed, so Ogma reads the SRS key.
- The optional `voice` measures (first word, duration, pauses) are not sent: VAIVOX does not measure them
  on the recording, and Ogma must not receive invented ones. Ogma then treats the call as typed.
- Calls taken by Ogma are recorded with the destination `ogma` and left out of the match rates.
- Tested against a fake Ogma. The real client was also run once against the bridge code of Ogma, in its
  test program. The two released programs have not been tried together, nor in flight.

## Alternatives considered

- **VAIVOX decides from the words**, as `addresses_controller` does for the F10 menu. It would miss
  readbacks, answers, and calls that only the frequency identifies.
- **Sending to both programs.** Two controllers would answer.
- **Falling back to VoiceAttack when Ogma is silent.** It loses fewer calls, but can double an order.
