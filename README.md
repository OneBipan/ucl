# ucl

Development and test harness for a short-video editing engine.

The engine source is kept as an encrypted git history: `engine_history.bundle.enc` (base) plus small encrypted
increments in `engine_inc/` (applied in order). `ENGINE_REF` names the engine tag to build and `ENGINE_TREE` its expected
git tree; `.github/engine.sh` rebuilds and checks it. `reference.enc` is the approved benchmark clip. Workflows decrypt
with a repository secret and upload results only as encrypted, short-lived artifacts. Nothing is published from this
repository.

## Evidence packs after the analyze artifact expires
Analyze artifacts live 1 day. To produce from an older analysis, commit the encrypted pack (same key, unchanged bytes of the
artifact's `pack.enc`) as `packs/pack-<source>.enc`; `produce.yml` then uses it instead of downloading the artifact.

## Runner dependencies (all installed inside the workflow, nothing from a developer machine)
- Python 3.12: `actions/setup-python@v5` (pip cache keyed on `requirements.lock`).
- Python packages: pinned in `requirements.lock`, installed into the engine venv by `ci/install.sh` (engine) — numpy,
  pillow, opencv-python-headless (YuNet `FaceDetectorYN`), sherpa-onnx (ASR), rapidocr-onnxruntime + onnxruntime (OCR),
  PyYAML, yt-dlp, curl_cffi, gdown.
- ffmpeg + ffprobe: static build downloaded by `ci/install.sh` (johnvansickle release, archive-verified; fallback BtbN 8.1),
  cached in `~/ucl-cache` via `actions/cache` (key `ucl-tools-v2-<hash of requirements.lock>`).
- Models: `fetch_models.py --skip-llm` downloads Parakeet TDT 0.6b v2 int8 (sherpa-onnx release, ASR) and YuNet
  `face_detection_yunet_2023mar.onnx` (OpenCV Zoo, sha256-checked) into the same cache. Haar cascade, caption fonts and
  Noto Color Emoji are files inside the engine.
- Each run records versions in `logs/env.txt` and model status in `logs/models.log` (diagnostics artifact).
- Framing trial only (`.github/workflows/framing-trial.yml`, manual dispatch, helper scripts in `ci/oss/`; not used by produce):
  - docling-project/ScreenParser (Apache-2.0): YOLO11-L weights `best.pt` from Hugging Face revision `f029e565`
    (sha256 `dbcb4f58…ab88` checked), run with ultralytics 8.4.249 on torch 2.14.1+cpu / torchvision 0.29.1+cpu
    (PyTorch CPU index) + opencv-python-headless, in a separate venv. Weights and pip wheels cached in `~/oss-cache`.
  - osbytes/reelsaw (AGPL-3.0): source at tag v0.60.2 (`4a7b438`), shallow-fetched; Node 24 (`actions/setup-node@v4`),
    pnpm 11.17.0 via corepack, `pnpm install --frozen-lockfile --filter @reelsaw/server...` (pnpm store cached in
    `~/.pnpm-store`); YuNet 2026may + PP-OCRv4 det ONNX models with reelsaw's own sha256 pins. Run through `tsx` with
    `ci/oss/ucl-frame.ts` (layout decision + reelsaw `layoutFilter` render, no database, no LLM). The GHCR image is not
    used: it ships only the minified server bundle, without the eval/sample tools.
  - Scene cuts, face tracking and text detection in the trial come from reelsaw's own modules (ffmpeg scene scores,
    YuNet + its tracker, PP-OCRv4 det); no separate PySceneDetect install is needed for it.
  - Framing router `framing/` (classifier, method registry, `facecam_screen` method, marked fallbacks, agent handoff,
    tests; doc `framing/README.md`): pure Python stdlib, plus Pillow from the engine venv for the phone stills. Tests run
    first in `framing-trial.yml`. Exact ScreenParser-side versions: `ci/oss/constraints-screenparser.txt`.
  - Both caches: `actions/cache` key `oss-trial-v1-<reelsaw sha>-<ScreenParser rev>-<torch>-<ultralytics>`.
Bench summaries: `docs/bench/README.md`.
