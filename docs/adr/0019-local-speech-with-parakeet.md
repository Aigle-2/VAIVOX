# ADR-0019: Recognize speech on this computer with Parakeet

**Status:** Accepted
**Date:** 2027-01-02
**Deciders:** Project owner (Aigle_2)

## Context

Speech can be recognized without an online provider, but the only local backend, `faster_whisper`, is
not in the normal release: it needs the full build with Torch, and the memory of the graphics card DCS
uses. The voice ATC [Ogma](https://github.com/Complexfr/Ogma---DCS-World-ATC) recognizes the same pilots'
voices on the processor, with NVIDIA's Parakeet model.

Both were measured on one computer (Ryzen 7 7700X, RTX 5080) with the same 612 recordings of synthetic
voices: 82 ATC calls and 71 commands, said by 2 American voices and 2 voices with a strong French accent.
`Sent` is what VAIVOX would send, checked on the 49 commands that are in a real VAICOM list of 2,000.

| | Parakeet 0.6B v2 | Whisper `small.en` | Whisper `large-v3-turbo` |
| --- | --- | --- | --- |
| ATC calls understood by Ogma, American | 95 % | 97 % | 96 % |
| ATC calls understood by Ogma, French accent | 59 % | 33 % | 55 % |
| Commands sent without the AI fallback, American | 45 % | 49 % | 65 % |
| Commands sent without the AI fallback, French accent | 3 % | 2 % | 4 % |
| Right command among the 30 offered to the AI, American | 99 % | 97 % | 98 % |
| Right command among the 30 offered to the AI, French accent | 48 % | 29 % | 56 % |
| Median time | 0.12 s, processor | 0.05 s, graphics card (1.45 s, processor) | 0.08 s, graphics card |
| Graphics memory | none | 0.7 GB | 1.7 GB |

None of the three sent a wrong command.

## Decision

Add the `parakeet` backend, in the **normal release**. ElevenLabs stays the default.

1. **Same library, version, model, and setting as Ogma** (sherpa-onnx 2.0.4, Parakeet TDT 0.6B v2), so
   both programs hear the same thing, and a fix in one is worth copying to the other.
2. **The model is downloaded once**, at the first start with this backend (480 MB), from the sherpa-onnx
   releases. Its SHA-256 is pinned: another file is refused. Only known file names are unpacked, and the
   folder appears once complete. `parakeet_model_dir` uses a folder that is already there, such as
   Ogma's, and never writes to it.
3. **English by default.** `parakeet_model=v3` is the model for 25 European languages, for those who turn
   on [other languages](0014-one-time-command-translation.md). Its accuracy has not been measured.
4. **The noise of the microphone is not a command.** On a press without speech, Parakeet writes "Yeah." or
   "Mm-hmm." Such a word is dropped when the sound level never changes.
5. **Without `stt_backend`, VAIVOX uses Parakeet** instead of `faster_whisper`, which the normal release
   does not have. The shipped `settings.cfg` still says `elevenlabs`.

`faster_whisper` stays in the full build, for those who want Whisper on their graphics card.

## Consequences

- No key, no cost, nothing sent, and no graphics memory. The release grows by about 30 MB unpacked.
- **The vocabulary of the pilot does not help Parakeet** as it helps the online providers. Turning on the
  [AI fallback](0013-language-model-fallback.md) matters more with this backend.
- The model takes about 700 MB of memory. With Ogma running too, each program loads its own.
- The measures use synthetic voices, and the accent is exaggerated. Ogma's rules were tuned with voices of
  this kind. Real pilots, cockpit noise, and ElevenLabs were not measured.
- If the publisher replaces the archive, new downloads are refused until VAIVOX pins the new one.

## Alternatives considered

- **Favoring the pilot's commands while decoding.** With the 1,841 phrases of a real list, American voices
  went from 45 % to 53 % of commands sent, but wrong commands appeared with the accent (2 %, and 11 % with
  more weight), and each sentence took 60 ms more.
- **Whisper `small.en` with the commands in its prompt.** It reached 97 %, but with only the 71 commands of
  the test in the prompt. A prompt holds about 220 tokens, and a real list has 2,000 phrases.
- **Asking Ogma to transcribe.** VAIVOX would stop working without Ogma.
