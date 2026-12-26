# Third-party licenses (License_Register)

This register covers the optional AI-animated speaker feature (`speaker_engine = "ai"`).
It lists SadTalker, its model weights, GFPGAN and every library that SadTalker's `requirements.txt` pulls in.

- Date checked: **2026-12-26** for every row.
- SadTalker source checked: `OpenTalker/SadTalker`, branch `main`, commit `ede53c597821f74383b1e5d4d217b1a18d36197d` (2026-12-24).
- Versions come from SadTalker's `requirements.txt`. "unpinned" means the file has no version, and the version shown is the latest on PyPI on the date checked.
- This repository contains **no SadTalker code and no model weights**. `scripts/install_sadtalker.sh` downloads them from their upstream sources into `tools/SadTalker/`, which is git-ignored.
- Rule: every row whose redistribution is `unclear` or `no` is marked **do not redistribute**. Such material must never be committed or bundled with this repository.
- This register is a technical check, not legal advice.

## Register

| Name | Version | License | Source URL | Redistribution allowed | Date checked | Note |
| --- | --- | --- | --- | --- | --- | --- |
| SadTalker (code) | main @ ede53c5 | Apache-2.0 (the LICENSE file says Apache-2.0 "except for the third-party components listed below", and lists none) | https://github.com/OpenTalker/SadTalker | yes (but not shipped: downloaded upstream) | 2026-12-26 | README says the non-commercial restriction was removed. Not an official Tencent product. The README disclaimer forbids use that harms others' rights (fraud, deception, portrait rights). Keep the Apache-2.0 LICENSE if ever redistributed. |
| SadTalker model weights (`SadTalker_V0.0.2_256.safetensors`, `SadTalker_V0.0.2_512.safetensors`, `mapping_00109-model.pth.tar`, `mapping_00229-model.pth.tar`) | v0.0.2-rc | unclear: no license file is attached to the release or to the checkpoints | https://github.com/OpenTalker/SadTalker/releases/tag/v0.0.2-rc | unclear: **do not redistribute** | 2026-12-26 | The repo's Apache-2.0 grant covers the code. It does not state terms for the weights. The weights were trained with third-party models and datasets (Deep3DFaceReconstruction, Wav2Lip, face-vid2vid), some with non-commercial terms. Download only through the install script. |
| Legacy SadTalker checkpoints (`wav2lip.pth`, `shape_predictor_68_face_landmarks.dat`, `facevid2vid_*`, `BFM_Fitting`) | v0.0.2 | unclear (Wav2Lip and the dlib 68-landmark model carry non-commercial research terms upstream) | https://github.com/OpenTalker/SadTalker/blob/main/scripts/download_models.sh | no / unclear: **do not redistribute** | 2026-12-26 | Commented out in the upstream download script; not fetched by our install script. |
| GFPGAN (code, installed as `gfpgan`) | unpinned (1.3.8) | Apache-2.0 | https://github.com/TencentARC/GFPGAN | yes (not shipped) | 2026-12-26 | README: "released under Apache License Version 2.0". |
| GFPGAN weights `GFPGANv1.4.pth` | v1.3.0 release | unclear: the release carries no separate weights license | https://github.com/TencentARC/GFPGAN/releases/tag/v1.3.0 | unclear: **do not redistribute** | 2026-12-26 | Trained on FFHQ; dataset terms are not restated for the weights. Optional enhancer only. |
| facexlib weights (`alignment_WFLW_4HG.pth`, `detection_Resnet50_Final.pth`, `parsing_parsenet.pth`) | v0.1.0, v0.2.2 | unclear: facexlib says each model keeps its original license | https://github.com/xinntao/facexlib/releases | unclear: **do not redistribute** | 2026-12-26 | Optional enhancer only. |
| numpy | 1.23.4 | BSD-3-Clause | https://github.com/numpy/numpy | yes | 2026-12-26 | |
| face_alignment | 1.3.5 | BSD-3-Clause | https://github.com/1adrianb/face-alignment | yes | 2026-12-26 | The code is BSD; the pretrained face-alignment weights it downloads are not covered here and are not redistributed. |
| imageio | 2.19.3 | BSD-2-Clause | https://github.com/imageio/imageio | yes | 2026-12-26 | |
| imageio-ffmpeg | 0.4.7 | BSD-2-Clause | https://github.com/imageio/imageio-ffmpeg | yes | 2026-12-26 | The wheel bundles an FFmpeg binary under its own LGPL/GPL terms. Do not redistribute that binary. |
| librosa | 0.9.2 | ISC | https://github.com/librosa/librosa | yes | 2026-12-26 | |
| numba | unpinned (0.68.1) | BSD-2-Clause (PyPI: BSD) | https://github.com/numba/numba | yes | 2026-12-26 | |
| resampy | 0.3.1 | ISC | https://github.com/bmcfee/resampy | yes | 2026-12-26 | |
| pydub | 0.25.1 | MIT | https://github.com/jiaaro/pydub | yes | 2026-12-26 | |
| scipy | 1.10.1 | BSD-3-Clause (bundled components have compatible licenses) | https://github.com/scipy/scipy | yes | 2026-12-26 | |
| kornia | 0.6.8 | Apache-2.0 | https://github.com/kornia/kornia | yes | 2026-12-26 | |
| tqdm | unpinned (4.70.2) | MPL-2.0 AND MIT | https://github.com/tqdm/tqdm | yes | 2026-12-26 | |
| yacs | 0.1.8 | Apache-2.0 | https://github.com/rbgirshick/yacs | yes | 2026-12-26 | |
| pyyaml | unpinned (6.0.5) | MIT | https://github.com/yaml/pyyaml | yes | 2026-12-26 | |
| joblib | 1.1.0 | BSD-3-Clause | https://github.com/joblib/joblib | yes | 2026-12-26 | |
| scikit-image | 0.19.3 | BSD-3-Clause | https://github.com/scikit-image/scikit-image | yes | 2026-12-26 | |
| basicsr | git archive 8d56e3a (PyPI latest 1.4.2) | Apache-2.0 | https://github.com/XPixelGroup/BasicSR | yes | 2026-12-26 | Pinned by URL and sha256 in SadTalker's `requirements.txt`. |
| facexlib | 0.3.0 | unclear: PyPI says Apache-2.0, the README says MIT, and the package bundles code from projects with other licenses (SORT is GPL-3.0, MODNet is CC 4.0) | https://github.com/xinntao/facexlib | unclear: **do not redistribute** | 2026-12-26 | Install from PyPI at the user's side only. |
| gradio | unpinned (6.34.0) | Apache-2.0 | https://github.com/gradio-app/gradio | yes | 2026-12-26 | Used only by SadTalker's web UI, not by our command-line call. |
| av (PyAV) | unpinned (19.1.0) | BSD-3-Clause | https://github.com/PyAV-Org/PyAV | yes | 2026-12-26 | The wheel bundles FFmpeg libraries under LGPL/GPL terms. Do not redistribute them. |
| safetensors | unpinned (0.8.0) | Apache-2.0 | https://github.com/huggingface/safetensors | yes | 2026-12-26 | |
| torch (installed by the install script, not in SadTalker's `requirements.txt`) | chosen by the install script (latest 2.16.0) | BSD-3-Clause (PyPI expression lists several bundled permissive licenses) | https://github.com/pytorch/pytorch | yes | 2026-12-26 | CUDA builds bundle NVIDIA libraries under NVIDIA's license. Do not redistribute them. |
| torchvision (same) | chosen by the install script (latest 0.29.2) | BSD-3-Clause | https://github.com/pytorch/vision | yes | 2026-12-26 | |
| torchaudio (same) | chosen by the install script (latest 2.11.1) | BSD-2-Clause | https://github.com/pytorch/audio | yes | 2026-12-26 | |

## Items kept out of the repository

These are marked **do not redistribute**. They must stay out of version control, and the install script must fetch them from upstream on the user's machine:

- All SadTalker model weights and legacy checkpoints.
- GFPGAN and facexlib weights.
- The `facexlib` package, and FFmpeg or CUDA binaries bundled inside `imageio-ffmpeg`, `av` and the CUDA builds of PyTorch.

`.gitignore` excludes `tools/SadTalker/` (task 1.2). The smoke test in task 7.5 checks that no weight files are in the repository.

## Open points for the maintainer

1. SadTalker publishes no license for its weights. If you need certainty for commercial use, ask the SadTalker authors (https://github.com/OpenTalker/SadTalker/issues).
2. The feature produces synthetic talking-head video of a real person's photo. Use only photos you have the right to use, and follow the SadTalker disclaimer.
