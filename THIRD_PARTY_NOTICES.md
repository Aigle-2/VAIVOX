# Third-party notices

## Libraries bundled in the release

The release ZIP contains Python 3.12, Tcl/Tk, and the libraries below. The license text of each
library is in `_internal\<name>.dist-info`. Versions are pinned in
[`uv.lock`](https://github.com/Aigle-2/VAIVOX/blob/main/uv.lock).

| License | Libraries |
| --- | --- |
| LGPL-3.0 | [pystray](https://github.com/moses-palmer/pystray) |
| LGPL-2.1 | [libsndfile](https://github.com/libsndfile/libsndfile), shipped by soundfile as a separate DLL |
| Apache-2.0 | pid, [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) |
| BSD | darkdetect, numpy, psutil, pyperclip, soundfile |
| MIT and similar | cffi, keyboard, pillow, PyYAML, rapidfuzz, six, sounddevice (with PortAudio), text2digits, ttkbootstrap, wcwidth |
| PSF-2.0 | Python, typing_extensions |

pystray and libsndfile are used unmodified. To run VAIVOX with your own version of either, run it
or rebuild it from its [source](https://github.com/Aigle-2/VAIVOX) with `build_exe.ps1`.

sherpa-onnx carries [ONNX Runtime](https://github.com/microsoft/onnxruntime), under the MIT License
(Copyright (c) Microsoft Corporation).

## Speech model downloaded on request

With `stt_backend=parakeet`, VAIVOX downloads NVIDIA's
[Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), or
[v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), converted by the sherpa-onnx project. Both are
under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) license. The release does not
contain them.

VAIVOX also interoperates with, but does not contain, the software below.

## VAICOM (VAICOM PRO / VAICOM-Community)

VAICOM PRO was created by **Hollywood_315** and open-sourced on 2022-10-31; it is
maintained by the community as **VAICOM-Community**, licensed under the **MIT License**
(Copyright (c) 2023 Penecruz):
<https://github.com/Penecruz/VAICOM-Community>

VAIVOX ships **no VAICOM code or data**. At runtime, on the user's machine only, VAIVOX:

- generates its vocabulary (keyterms + phrase index) locally from the user's own VAICOM
  installation and never redistributes the derived data (see
  [`docs/adr/`](docs/adr/) — ADR-0005);
- reads VAICOM's log file to surface mission F10 commands;
- speaks VAICOM's documented UDP protocol shapes for mission-menu actions with its own,
  independently written implementation.

[`docs/VAICOM_F10_EXECUTION_CONTRACT.md`](docs/VAICOM_F10_EXECUTION_CONTRACT.md) quotes a
few short VAICOM source excerpts for interoperability documentation; those excerpts are
© the VAICOM authors, reproduced under the MIT License with source citations.

## WhisperAttack and KneeboardWhisper

VAIVOX is derived from [WhisperAttack](https://github.com/nikoelt/WhisperAttack), itself derived from
[KneeboardWhisper](https://github.com/BojoteX/KneeboardWhisper). Both are under the MIT License, whose
notice (Copyright (c) 2024 Jesus Altuve) is kept in [`LICENSE`](LICENSE).
