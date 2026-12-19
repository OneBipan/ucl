#!/usr/bin/env python3
"""Style presets per campaign and footage type (stdlib only). Files: presets/<campaign>/<footage_type>.json (style:
framing method params, captions, cuts) and presets/<campaign>/discovery.json (discovery weights, lengths, compliance).
Lookup falls back to presets/_default/<name>.json. An approved style is reused automatically by every later job of that
campaign + footage type (bulk.yml resolves it per clip); owner feedback {verdict, reasons[], preserve[]} updates it.

usage: python -m bulk.presets resolve <campaign> <name>            -> prints the preset path used
       python -m bulk.presets feedback <campaign> <type> <feedback.json> [--clip-style style.json]
Feedback tags (reasons, kind:name) and their bounded effect; keys named in preserve[] are never changed:
  framing:pan_too_fast  pan_px_s x0.8 (>=200)      framing:window_jumpy  hold_px +12 (<=120)
  framing:cam_too_big   max_cam_frac -0.04 (>=0.25) framing:cam_too_small max_cam_frac +0.04 (<=0.5)
  captions:too_many_red red_cap -1 (>=0)          captions:more_red     red_cap +1 (<=4)
  cuts:too_long         max_len -5 (>=20)         cuts:too_short        min_len +3 (<= max_len-5)
  discovery:more        floor -0.1 (>=0.5)        discovery:fewer       floor +0.1 (<=3)
verdict approve -> status "approved" + the clip's style snapshot appended to approved[] (newest first, max 10).
"""
import json, os, sys, time

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets")
TAGS = {
    "framing:pan_too_fast": ("framing.pan_px_s", lambda v: max(200, round(v * 0.8))),
    "framing:window_jumpy": ("framing.hold_px", lambda v: min(120, v + 12)),
    "framing:cam_too_big": ("framing.max_cam_frac", lambda v: max(0.25, round(v - 0.04, 2))),
    "framing:cam_too_small": ("framing.max_cam_frac", lambda v: min(0.5, round(v + 0.04, 2))),
    "captions:too_many_red": ("captions.red_cap", lambda v: max(0, v - 1)),
    "captions:more_red": ("captions.red_cap", lambda v: min(4, v + 1)),
    "cuts:too_long": ("cuts.max_len", lambda v: max(20, v - 5)),
    "cuts:too_short": ("cuts.min_len", lambda v: v + 3),
    "discovery:more": ("floor", lambda v: max(0.5, round(v - 0.1, 2))),
    "discovery:fewer": ("floor", lambda v: min(3.0, round(v + 0.1, 2))),
}


def path(campaign, name, root=ROOT):
    for c in (campaign, "_default"):
        p = os.path.join(root, c, f"{name}.json")
        if os.path.exists(p): return p
    return None


def load(campaign, name, root=ROOT):
    p = path(campaign, name, root)
    return (json.load(open(p)) if p else {}), p


def _get(d, k):
    for part in k.split("."): d = d.get(part, {}) if isinstance(d, dict) else {}
    return d if d != {} else None


def _set(d, k, v):
    parts = k.split(".")
    for part in parts[:-1]: d = d.setdefault(part, {})
    d[parts[-1]] = v


def apply_feedback(preset, fb, clip_style=None, now=None):
    """-> (new preset, changes). Bounded, reversible (history keeps old values), never touches preserve[] keys."""
    P = json.loads(json.dumps(preset)); keep = set(fb.get("preserve") or []); changes = []
    for tag in fb.get("reasons") or []:
        if tag not in TAGS: continue
        key, fn = TAGS[tag]
        if key in keep or any(key.startswith(k + ".") or k == key.split(".")[0] for k in keep): continue
        old = _get(P, key)
        if old is None: continue
        new = fn(old)
        if key == "cuts.min_len" and _get(P, "cuts.max_len") is not None: new = min(new, _get(P, "cuts.max_len") - 5)
        if new != old: _set(P, key, new); changes.append({"key": key, "old": old, "new": new, "tag": tag})
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if fb.get("verdict") == "approve":
        P["status"] = "approved"
        P["approved"] = ([{"at": stamp, "clip": fb.get("clip"), "job_id": fb.get("job_id"), "style": clip_style or {}}] + (P.get("approved") or []))[:10]
    P.setdefault("history", []).append({"at": stamp, "job_id": fb.get("job_id"), "clip": fb.get("clip"), "verdict": fb.get("verdict"),
                                        "reasons": fb.get("reasons", []), "preserve": sorted(keep), "changes": changes})
    P["history"] = P["history"][-50:]
    return P, changes


def main(a):
    if a[:1] == ["resolve"]:
        print(path(a[1], a[2]) or ""); return 0
    if a[:1] == ["feedback"]:
        camp, typ, fbp = a[1], a[2], a[3]
        cs = json.load(open(a[a.index("--clip-style") + 1])) if "--clip-style" in a else None
        P, src = load(camp, typ)
        P.setdefault("campaign", camp); P.setdefault("footage_type", typ)
        new, ch = apply_feedback(P, json.load(open(fbp)), cs)
        out = os.path.join(ROOT, camp, f"{typ}.json"); os.makedirs(os.path.dirname(out), exist_ok=True)
        json.dump(new, open(out, "w"), indent=1, ensure_ascii=False)
        print(json.dumps({"preset": out, "from": src, "status": new.get("status"), "changes": ch})); return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
