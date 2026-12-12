#!/usr/bin/env bash
# Rebuild the engine tree at ENGINE_REF from the encrypted base history bundle + small incremental bundles (engine_inc/, in order).
# New engine versions add one incremental bundle (KB), never another full snapshot.
set -euo pipefail
dec(){ openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:UCL_KEY -in "$1" -out "$2"; }
W="$RUNNER_TEMP/eng_git"; rm -rf "$W"; mkdir -p "$W"
dec engine_history.bundle.enc "$W/base.bundle"
git clone -q "$W/base.bundle" "$W/repo" 2>/dev/null
for f in $(ls engine_inc/*.bundle.enc 2>/dev/null | sort); do dec "$f" "$W/inc.bundle"; git -C "$W/repo" fetch -q "$W/inc.bundle" "refs/tags/*:refs/tags/*"; done
REF=$(cat ENGINE_REF); git -C "$W/repo" archive --prefix=engine/ "$REF" | tar x -C "$RUNNER_TEMP"
echo "engine $REF $(git -C "$W/repo" rev-parse "$REF^{tree}" | cut -c1-12)"; rm -rf "$W"
