# Third-party work

Full licence texts are in [app/licenses.txt](app/licenses.txt) and [web/licenses.txt](web/licenses.txt), which are also part of the published apps.

| What | Where | Licence |
|---|---|---|
| [U²-Net-p](https://github.com/xuebinqin/U-2-Net), subject outline | `web/core/subject.gsu` | Apache-2.0, converted, 16-bit weights |
| [Depth Anything V2 **Small**](https://github.com/DepthAnything/Depth-Anything-V2), distance | `web/core/depth.gsu` | Apache-2.0, converted, 8-bit weights. The larger versions are non-commercial and are not used |
| [timm](https://github.com/huggingface/pytorch-image-models) MobileNetV3-Small, starting point of the automatic developing model, of the framing judge and of the models that stand photos up, read the finished tones and find lens glare | `web/core/tone.gsu`, `web/core/frame.gsu`, `web/core/turn.gsu`, `web/core/aim.gsu`, `web/core/glare.gsu` | Apache-2.0, retrained |
| [Pretendard](https://github.com/orioncactus/pretendard), subset renamed "Gosu Sans" | `web/fonts/gosu-sans.woff2` | SIL OFL 1.1 |
| Pretendard, ten letters for the headline, renamed "Gosu Poster" | `app/fonts/poster.woff2` | SIL OFL 1.1 |
| [IBM Plex Sans KR](https://github.com/IBM/plex), subset renamed "Gosu Edge" | `app/fonts/edge-*.woff2` | SIL OFL 1.1 |
| Rust crates in `gosu.wasm`, see `core/Cargo.lock` | `web/core/gosu.wasm` | MIT, Apache-2.0, BSD-3-Clause, Zlib, 0BSD or IJG |

This software is based in part on the work of the Independent JPEG Group.

## Photos

- The automatic developing model, the framing judge and the models for tones and lens glare were trained only on photos marked public domain or CC0 in [PD12M](https://huggingface.co/datasets/Spawning/PD12M) by Spawning.
- Photos for the framing judge were chosen and ranked with the [improved aesthetic predictor](https://github.com/christophschuhmann/improved-aesthetic-predictor) (Apache-2.0) on [CLIP](https://github.com/openai/CLIP) (MIT). Only its scores were used; neither model is included here.
- Demo pictures in `app/demo` and `web/demo` come from the same collection. Their sources are listed in the `sources.txt` beside them.
- [MIT-Adobe FiveK](https://data.csail.mit.edu/graphics/fivek/) and the Flickr Cropping Dataset were used on a developer's machine to measure results. They are for research, so neither their photos nor anything trained on them is included here.
- Test pictures in `tests/fixtures` are drawn by a script.

## HEIC

Reading HEIC involves the H.265 format, on which third parties hold patents in some countries. If you ship a commercial product, check whether you need a licence, or build the core without it.
