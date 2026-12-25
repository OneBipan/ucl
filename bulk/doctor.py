"""Campaign health check (stdlib, no network): python -m bulk.doctor <campaign> [--overrides S | --overrides-env VAR] [--json]

Resolves the campaign spec for 'any' and every footage type (bulk/spec.py: every layer validated), then lists, from the
registries: the layers used, every switch that is ON (and the reserved ones switched on = what verdict.json will list in
spec_unhonoured), the layout per footage type with how far it renders, the QA policy per check (advisory ones flagged),
the moment-first ingest state with each signal on/off and its weight, and warnings (things that will not do what they
seem to). Exit 0 = valid (warnings allowed), 1 = invalid spec, 2 = usage.
Full matrix across all campaigns and types: docs/SWITCHES.md (python -m bulk.switches)."""
import json, os, sys

from . import spec as SP, overlays as OV, layouts as LY, qa_registry as QR
from .moments import SIGNALS
from .switches import bool_keys, status_of


def check(campaign, overrides=""):
    out = {"campaign": campaign, "ok": True, "errors": [], "warnings": []}
    for ft in (None,) + SP.FOOTAGE_TYPES:
        try: SP.resolve(campaign, ft, overrides)
        except SP.SpecError as ex: out["errors"].append(f"[{ft or 'any'}] {ex}")
    if out["errors"]: out["ok"] = False; return out
    S = SP.resolve(campaign, None, overrides)
    out["type"] = S.get("type") or ""; out["spec_sha256"] = SP.sha(S)
    out["layers"] = [l.get("file") or ("overrides: " + l.get("text", "")) for l in S["_meta"]["layers"]]
    keys = bool_keys(SP.resolve("_default", None))
    out["on"] = [k for k in keys if SP.get(S, k) is True]
    out["off"] = [k for k in keys if SP.get(S, k) is False]
    out["unhonoured"] = SP.not_implemented_enabled(S)
    if SP.get(S, "overlays.enabled") is False: out["warnings"].append("overlays.enabled=false: nothing is drawn on the picture (title, captions, graphics)")
    eng = SP.get(S, "render.engine") or "engine"; out["render_engine"] = eng
    lf = SP.get(S, "framing.layout_for") or {}
    out["layouts"] = {ft: {"layout": lf.get(ft) or ("facecam_screen" if ft == "facecam_screen" else "fallback (old route)"),
                           "render": LY.LAYOUTS.get(lf.get(ft) or ("facecam_screen" if ft == "facecam_screen" else "fallback"), {}).get("render")}
                      for ft in SP.FOOTAGE_TYPES}
    for ft, d in out["layouts"].items():
        if d["render"] == "geometry" and eng == "repo" and LY.rendered(d["layout"], "repo"): d["render"] = "repo"
        if d["render"] == "geometry": out["warnings"].append(f"footage {ft} -> {d['layout']}: geometry only; clips of it render with engine framing and REVIEW framing_fallback"
                                                             " (render.engine=repo draws it)")
    if eng == "repo":
        out["warnings"].append("render.engine=repo: bulk/render makes the final video from the EDL (engine keeps analysis + verify); "
                               "a clip with engine-only content falls back to the engine and is listed in spec_unhonoured")
    pol = SP.get(S, "qa.checks") or {}
    out["qa"] = {i: pol.get(i, "required") for i in QR.ids()}
    adv = [i for i, p in out["qa"].items() if p == "advisory"]
    if adv: out["warnings"].append(f"advisory QA checks (their FAIL becomes REVIEW, never PASS): {', '.join(adv)}")
    m = S.get("moments") or {}
    out["moments"] = {"enabled": bool(m.get("enabled")),
                      "signals": {k: {"on": bool(((m.get("signals") or {}).get(k) or {}).get("enabled")) and float(((m.get("signals") or {}).get(k) or {}).get("weight", 0)) > 0,
                                      "weight": ((m.get("signals") or {}).get(k) or {}).get("weight"), "platforms": list(d["platforms"]), "status": d["status"]}
                                  for k, d in SIGNALS.items()}}
    if m.get("enabled"):
        on = [k for k, v in out["moments"]["signals"].items() if v["on"]]
        plats = sorted({p for k in on for p in SIGNALS[k]["platforms"]})
        out["moments"]["platforms_covered"] = plats
        if not any(SIGNALS[k]["family"] == "audience" for k in on): out["warnings"].append("moments: no audience signal on (viewer clips / Most replayed / comment timestamps)")
        if (m.get("signals") or {}).get("audio_energy", {}).get("allow_video_fallback"):
            out["warnings"].append("moments.signals.audio_energy.allow_video_fallback=true: a platform without audio-only streams downloads the lowest video")
    from . import textspec as TS
    out["text"] = TS.summary(S)
    for what in ("title", "captions"):
        if (S.get(what) or {}).get("auto_avoid") and eng != "repo":
            out["warnings"].append(f"{what}.auto_avoid on: applied by the repo renderer only (render.engine=repo); the engine path keeps the placement rule")
    if TS.aspect(S) != "9:16":
        out["warnings"].append(f"output.aspect {TS.aspect(S)}: " + ("drawn by bulk/render; QA output_format REVIEW (QA geometry is 9:16)" if eng == "repo"
                                                                    else "the engine renders 9:16 only: set render.engine=repo (or the run input render_engine=repo)"))
    if float(((S.get("framing") or {}).get("zoom") or {}).get("min_fit", 1.0)) < 1.0 and eng != "repo":
        out["warnings"].append("framing.zoom.min_fit < 1: repo renderer only; the engine path keeps zoom.min")
    if out["unhonoured"]: out["warnings"].append(f"{len(out['unhonoured'])} switch(es) on that are not built (spec_unhonoured)")
    return out


def text(r):
    L = [f"campaign {r['campaign']}: {'VALID' if r['ok'] else 'INVALID'}"]
    if not r["ok"]: return "\n".join(L + ["  " + e for e in r["errors"]])
    L += [f"type: {r['type'] or '-'}   spec sha256 {r['spec_sha256'][:12]}", "layers: " + " <- ".join(r["layers"]), "", "switches ON:"]
    L += [f"  {k:52s} {status_of(k)}" for k in r["on"]]
    L += ["switches off: " + ", ".join(r["off"])]
    if r["unhonoured"]: L += ["", "ON but not built (will be listed in spec_unhonoured):"] + [f"  {x}" for x in r["unhonoured"]]
    L += ["", f"final video: render.engine={r.get('render_engine')}"]
    L += ["", "text layer (docs/TEXT.md):"] + [f"  {x}" for x in r.get("text") or []]
    L += ["", "layouts (footage type -> layout, render):"] + [f"  {ft:16s} {d['layout']:22s} {d['render']}" for ft, d in r["layouts"].items()]
    L += ["", "QA checks: " + ", ".join(f"{i}={p}{'*' if i in QR.LOCKED_REQUIRED else ''}" for i, p in r["qa"].items()) + "   (* locked)"]
    mo = r["moments"]
    L += ["", f"moments (moment-first ingest): {'ENABLED' if mo['enabled'] else 'disabled'}"]
    L += [f"  {'ON ' if v['on'] else 'off'} {k:20s} w={v['weight']!s:4s} {','.join(v['platforms']):26s} {v['status']}" for k, v in mo["signals"].items()]
    L += ["", "warnings:" if r["warnings"] else "warnings: none"] + [f"  - {w}" for w in r["warnings"]]
    return "\n".join(L)


def main(a):
    if not a or a[0].startswith("-"): print(__doc__); return 2
    ov = a[a.index("--overrides") + 1] if "--overrides" in a else ""
    if "--overrides-env" in a: ov = os.environ.get(a[a.index("--overrides-env") + 1], "")
    r = check(a[0], ov)
    print(json.dumps(r, indent=1) if "--json" in a else text(r))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
