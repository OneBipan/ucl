#!/usr/bin/env bash
# Finder models + tools for the finders-v2 moment stage and the card queue (core-v2, 2026-12-29). Free, official sources,
# every file sha256-pinned; a cached copy (actions/cache on $UCL_MODELS) is re-checked, a bad one re-downloaded.
#   CED-tiny audio tagging, int8 ONNX (Apache-2.0)        k2-fsa/sherpa-onnx release audio-tagging-models
#   WeSpeaker CAM++ en voxceleb speaker embedding (Apache-2.0) k2-fsa/sherpa-onnx release speaker-recongition-models
#   TwitchDownloaderCLI 1.56.7 Linux x64 (MIT)             lay295/TwitchDownloader release (Twitch chat replay)   [--twitch]
#   beat_this small0 checkpoint, 8 MB (MIT code + weights)  CPJKU/beat_this official JKU cloud share                [--beats]
#     (needs torch + beat_this in the venv to be used; bulk/finders/beats.py falls back to numpy without them)
# Writes UCL_CED_DIR, UCL_SPK_MODEL (and UCL_TWITCHDL) to $GITHUB_ENV when set, else prints them as export lines.
# Usage: bash ci/finder_models.sh [--twitch] [--beats]      (UCL_MODELS defaults to ~/.cache/ucl_models)
set -euo pipefail
M="${UCL_MODELS:-$HOME/.cache/ucl_models}"; mkdir -p "$M"
CED_TAG=sherpa-onnx-ced-tiny-audio-tagging-2024-04-19
CED_SHA256=84baf315b57d61aa69480c4fee878dab54cbc7be3e877db334e65d8b087e23c3
SPK_FILE='wespeaker_en_voxceleb_CAM++.onnx'
SPK_URL='https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_CAM%2B%2B.onnx'
SPK_SHA256=00eddc01af58afef93d870df1138e41711619b4b7c1c505b48106ee003daa833
TDL_URL=https://github.com/lay295/TwitchDownloader/releases/download/1.56.7/TwitchDownloaderCLI-1.56.7-Linux-x64.zip
TDL_SHA256=a56853b291b096687c3bb67f747959cea9b58695fb578a4e5719315f14931926
BT_URL=https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/small0.ckpt
BT_SHA256=6074be2c4d490c5f6101fcc374a1ec72ae93456e23bb6019783b849f5dc7d47b
WANT_TDL=""; WANT_BT=""
for a in "$@"; do case "$a" in --twitch) WANT_TDL=1;; --beats) WANT_BT=1;; esac; done

ok(){ [ -s "$1" ] && echo "$2  $1" | sha256sum -c --status -; }
get(){ curl -fsSL --retry 3 --retry-delay 5 -o "$1.part" "$2"; echo "$3  $1.part" | sha256sum -c - >/dev/null; mv "$1.part" "$1"; }

# CED-tiny: the tar is pinned; the two files we keep get their own sha recorded on first extract (cache re-check)
if [ ! -s "$M/ced/model.int8.onnx" ] || ! (cd "$M/ced" && sha256sum -c --status files.sha256 2>/dev/null); then
  rm -rf "$M/ced"; mkdir -p "$M/ced"
  get /tmp/ced.tar.bz2 "https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/$CED_TAG.tar.bz2" "$CED_SHA256"
  python3 -c "import tarfile,sys; t=tarfile.open(sys.argv[1],'r:bz2'); [t.extract(sys.argv[3]+'/'+n, sys.argv[2], filter='data') for n in ('model.int8.onnx','class_labels_indices.csv')]" /tmp/ced.tar.bz2 /tmp "$CED_TAG"
  mv "/tmp/$CED_TAG/model.int8.onnx" "/tmp/$CED_TAG/class_labels_indices.csv" "$M/ced/"; rm -f /tmp/ced.tar.bz2
  (cd "$M/ced" && sha256sum model.int8.onnx class_labels_indices.csv > files.sha256)
  echo "CED-tiny downloaded"
else echo "CED-tiny cached"; fi

mkdir -p "$M/spk"
if ok "$M/spk/$SPK_FILE" "$SPK_SHA256"; then echo "CAM++ cached"; else get "$M/spk/$SPK_FILE" "$SPK_URL" "$SPK_SHA256"; echo "CAM++ downloaded"; fi

TDL=""
if [ -n "$WANT_TDL" ]; then
  if [ ! -x "$M/tdl/TwitchDownloaderCLI" ]; then
    mkdir -p "$M/tdl"; get /tmp/tdl.zip "$TDL_URL" "$TDL_SHA256"
    python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" /tmp/tdl.zip "$M/tdl"; chmod +x "$M/tdl/TwitchDownloaderCLI"; rm -f /tmp/tdl.zip
    echo "TwitchDownloaderCLI downloaded"
  else echo "TwitchDownloaderCLI cached"; fi
  TDL="$M/tdl/TwitchDownloaderCLI"
fi

BT=""
if [ -n "$WANT_BT" ]; then
  mkdir -p "$M/beat_this"
  if ok "$M/beat_this/small0.ckpt" "$BT_SHA256"; then echo "beat_this small0 cached"; else get "$M/beat_this/small0.ckpt" "$BT_URL" "$BT_SHA256"; echo "beat_this small0 downloaded"; fi
  BT="$M/beat_this/small0.ckpt"
fi

out(){ if [ -n "${GITHUB_ENV:-}" ]; then echo "$1=$2" >> "$GITHUB_ENV"; else echo "export $1='$2'"; fi; }
out UCL_CED_DIR "$M/ced"
out UCL_SPK_MODEL "$M/spk/$SPK_FILE"
[ -n "$TDL" ] && out UCL_TWITCHDL "$TDL"
[ -n "$BT" ] && out UCL_BEAT_THIS_CKPT "$BT"
ls -la "$M/ced" "$M/spk" | grep -v '^total' >&2
