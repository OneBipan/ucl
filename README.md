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
Bench summaries: `docs/bench/README.md`.
