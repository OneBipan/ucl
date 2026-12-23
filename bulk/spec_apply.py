"""Resolved campaign spec -> one render plan (stdlib, pure; called by bulk/render_bridge.py inside produce.render_one).

apply(plan, spec, rec) edits the engine plan the director made and returns (plan, report):
  captions   enabled false -> speech captions removed (title stays); style -> ucl_style (registry) or the engine's
             seam_highlight; words_per_page / case / font / animation / highlight / emoji / red_cap -> cap["ucl"];
             position seam | top | bottom | auto (bulk/placement.py)
  title      the engine's 3.8 s headline -> whole-clip title_box (duration whole_clip) at auto_free_space | seam | fixed y;
             case; emoji from the keyword map as PNG overlays; text_source none / enabled false -> no title
  graphics   every drawable element has a switch (spec.GRAPHIC_SWITCHES: name_tag, meter, number_pop, quote_line, end_card,
             progress_bar, emoji_inline, flash, zoom_punch, splash_insert): enabled false removes it from the plan;
             overlays.enabled false removes everything drawn on the picture (captions, title, all graphics)
  title text gate (bulk/titles.py, spec title.rules): generic hype / empty phrase / length / emoji -> replaced by the best
             passing candidate from the clip's own words (on_reject replace), dropped (drop) or kept for QA REVIEW (keep);
             the title is drawn in its own style (title_styles), never the caption font
report["unhonoured"] lists every spec key this run could not honour (reserved features switched on, engine-drawn styles that
ignore a parameter, features the planner gave no content for), so nothing silently pretends to work."""
import copy, re

from . import placement as PL
from . import spec as SP
from . import titles as TT
from . import fontlib as FL

FEATURE_GRAPHICS = SP.GRAPHIC_SWITCHES


def _seam(plan):
    return int(((((plan.get("video") or [{}])[0].get("layout") or {}).get("cam") or {}).get("seam")) or 0)


def _cap_box_h(style):
    return int(min(130, style.get("size", 96)) * 1.35) + 24


def _title_ucl(T):
    """Spec title overrides handed to the title style (caption_styles.title_style)."""
    return {k: T.get(k) for k in ("font", "weight", "size", "case", "colour", "stroke_px", "background", "highlight")}


def _title_box_h(txt, T):
    """Height reserved for the title band. Never less than the pre-2026-12-23 reservation (old white box: ~26 chars per
    line, 58 px) so the caption placement stays exactly where it was (owner 2026-12-23: caption location is fine); the
    new title is centred in that band. Taller new titles reserve their real height (captions then move, never overlap)."""
    from . import caption_styles as CS
    g = {"text": txt, "style": T.get("style"), "ucl": _title_ucl(T), "max_lines": int(T.get("max_lines", 2)), "yc": 0}
    lines = min(int(T.get("max_lines", 2)), max(1, (len(txt) + 25) // 26)); legacy = int(lines * (58 if lines <= 2 else 50) * 1.25 + 2 * 16 + 8)
    return max(legacy, int(CS.title_geometry(g, None)["box"][3]) + 8)


def _title_case(txt, case, keep=()):
    return TT.recase(txt, case, keep)


def title_text(raw, S, spoken="", screen=""):
    """Gate the planner / agent title (spec title.rules) -> (text or '', report). Never draws a generic title."""
    T = S.get("title") or {}; R = TT.rules_of(S); lex = (S.get("_registry") or {}).get("titles") or TT.lexicon(S.get("campaign") or "_default")
    v = TT.evaluate(raw, None, R, lex); rep = {"in": raw, "gate": {k: v[k] for k in ("ok", "score", "reasons", "concrete", "generic")}}
    if v["ok"]: rep["action"] = "kept"; return raw, rep
    act = (T.get("rules") or {}).get("on_reject", "replace")
    if act == "keep": rep["action"] = "kept_rejected (QA title_text REVIEW)"; return raw, rep
    if act == "replace":
        c = TT.candidates({"spoken": spoken, "screen": screen}, R, lex, n=3)
        rep["candidates"] = c
        if c: rep["action"] = "replaced"; return c[0]["title"], rep
    rep["action"] = "dropped (no passing title)"; return "", rep


def keyword_emoji(words, emap, limit=6):
    """Spoken words -> {WORD: emoji} for the engine's seam_highlight (one emoji per page is drawn by gfx_ass)."""
    out = {}
    for w in words:
        k = re.sub(r"[^a-z0-9$']", "", str(w.get("w", "")).lower())
        if not k or k.upper() in out: continue
        e = emap.get(k) or next((v for p, v in emap.items() if p.endswith("*") and k.startswith(p[:-1])), None)
        if e: out[re.sub(r"[.,?!]+$", "", str(w["w"])).upper()] = e
        if len(out) >= limit: break
    return out


def apply(plan, S, rec=None, fonts_ok=None):
    P = copy.deepcopy(plan); R = S.get("_registry") or {}; rep = {"unhonoured": [], "placement": {}, "notes": []}
    un = rep["unhonoured"]; un += SP.not_implemented_enabled(S)
    seam = _seam(P); H = int((P.get("output") or {}).get("h", 1920)); W = int((P.get("output") or {}).get("w", 1080))
    margins = PL.safe_margins(S.get("platform"), W, H)
    geom = PL.geometry(rec, seam, W, H) if seam else {"known": False, "blockers": [], "notes": ["no cam panel (seam) in this layout"]}
    rep["placement"]["geometry"] = {"known": geom["known"], "blockers": geom["blockers"][:40], "notes": geom["notes"], "safe_margins": margins}
    C = dict(S.get("captions") or {}); T = dict(S.get("title") or {})
    styles = R.get("caption_styles") or {}
    spoken = " ".join(str(w.get("w", "")) for w in ((P.get("captions") or {}).get("words") or []) if isinstance(w, dict))
    screen = str(P.pop("title_evidence", "") or "")      # optional screen text the agent saw (never sent to the engine)
    master = (S.get("overlays") or {}).get("enabled", True)
    if not master:                                       # owner 2026-12-23: anything on screen can be switched off
        C["enabled"] = False; T["enabled"] = False
        rep["notes"].append("overlays.enabled=false: captions, title and every graphic removed")
    # ---- graphics features on/off
    gs = []
    for g in P.get("graphics", []):
        gid = g.get("id")
        if not master and gid != "headline":
            rep["notes"].append(f"{gid} removed (overlays.enabled=false)"); continue
        if gid in FEATURE_GRAPHICS and not (S.get(gid) or {}).get("enabled", True):
            rep["notes"].append(f"{gid} removed (spec {gid}.enabled=false)"); continue
        gs.append(g)
    for gid in ("number_pop", "quote_line", "end_card"):
        if (S.get(gid) or {}).get("enabled") and not any(g.get("id") == gid for g in gs):
            un.append(f"{gid}.enabled: the planner gave this clip no {gid} content (not generated)")
    P["graphics"] = gs
    # ---- title first in the cam panel (above / below the face) when it fits there; captions then keep clear of it
    bands = []; title_pre = None; ttxt = None
    hl = next((g for g in P.get("graphics", []) if g.get("id") == "headline"), None)
    if hl and T.get("enabled", True) and T.get("text_source") != "none":
        raw = " ".join((hl.get("params") or {}).get("lines") or []).strip()
        ttxt, trep = title_text(raw, S, spoken, screen); rep["title"] = trep
        if ttxt:
            ts = (R.get("title_styles") or {}).get(T.get("style")) or {}
            case = T.get("case") if T.get("case") not in (None, "style") else ts.get("case", "as_is")
            keep = list(((R.get("titles") or {}).get("entities")) or []) + screen.split()
            ttxt = _title_case(ttxt, case, keep); trep["out"] = ttxt; trep["case"] = case
        if trep.get("action", "").startswith(("replaced", "dropped")): rep["notes"].append(f"title {trep['action']}: {raw!r} ({'; '.join(trep['gate']['reasons'])})")
    if hl and ttxt and seam and geom.get("known") and T.get("enabled", True) and T.get("text_source") != "none" \
            and T.get("placement", "auto_free_space") == "auto_free_space":
        _t = ttxt
        if _t:
            _th = _title_box_h(_t, T)
            capr = None
            if P.get("captions") and C.get("enabled", True) and C.get("position", "auto") == "auto":
                capr, r = PL.place_pair(geom, margins, seam, _cap_box_h((R.get("caption_styles") or {}).get(C.get("style", "seam_highlight")) or {"size": 96}), _th)
            else: r = PL.place(geom, margins, seam, _th, box_w=900, extra=[], role="title")
            if r and r["mode"] != "no_room": title_pre = r; bands.append([0, r["band"][0], W, r["band"][1]])
            if capr: rep["placement"]["_pair_captions"] = capr
    # ---- captions
    cap = P.get("captions")
    if cap and not C.get("enabled", True):
        P.pop("captions"); cap = None; rep["notes"].append("speech captions removed (spec captions.enabled=false); title kept if enabled")
    elif cap:
        name = C.get("style", "seam_highlight"); st = styles.get(name) or {}
        if st.get("engine"):
            cap["style"] = "seam_highlight"; cap.pop("ucl_style", None)
            for k, ok in (("words_per_page", lambda v: v == st.get("max_words", 3)), ("case", lambda v: v in ("style", st.get("case"))),
                          ("font", lambda v: v == "style"), ("animation", lambda v: v in ("style", "none"))):
                if not ok(C.get(k)): un.append(f"captions.{k}={C.get(k)!r}: engine style {name} draws its own (not honoured)")
            for k, dflt in (("size", 0), ("weight", "style"), ("stroke_px", -1), ("background", "style")):
                if C.get(k, dflt) != dflt: un.append(f"captions.{k}={C.get(k)!r}: engine style {name} draws its own (not honoured)")
            if any(v not in (None, "style") for v in (C.get("colour") or {}).values()):
                un.append(f"captions.colour={C.get('colour')!r}: engine style {name} draws its own (not honoured)")
            if (C.get("highlight") or {}).get("word") not in ("style", (st.get("colours") or {}).get("highlight")):
                un.append(f"captions.highlight.word={(C.get('highlight') or {}).get('word')!r}: engine style {name} keeps yellow")
        else:
            cap["style"] = "seam_highlight"; cap["ucl_style"] = name     # seam_highlight = the engine's caption path; ucl_style draws
            cap["ucl"] = {"words_per_page": C.get("words_per_page"), "case": C.get("case"), "font": C.get("font"), "animation": C.get("animation"),
                          "highlight": (C.get("highlight") or {}).get("word"), "key": (C.get("highlight") or {}).get("key"),
                          "emoji": C.get("emoji") or {}, "weight": C.get("weight"), "size": C.get("size"), "colour": C.get("colour"),
                          "stroke_px": C.get("stroke_px"), "background": C.get("background")}
            font = st.get("font") if C.get("font") in (None, "style") else C.get("font")
            if font and font != "engine" and fonts_ok is not None and not FL.installed(font, fonts_ok, R.get("fonts")):
                un.append(f"captions font {font!r} not installed on this runner: engine font used")
        if cap.get("red") is not None: cap["red"] = list(cap["red"])[:int(C.get("red_cap", 2))]
        em = C.get("emoji") or {}
        if not em.get("enabled", True) or em.get("source") == "none" or int(em.get("per_page_max", 1)) == 0:
            cap.pop("emoji", None)
        elif em.get("source") == "keywords" and not cap.get("emoji"):
            ke = keyword_emoji(cap.get("words") or [], R.get("emoji_map") or {})
            if ke: cap["emoji"] = ke
        elif em.get("source") == "llm_tag" and not cap.get("emoji"):
            rep["notes"].append("captions.emoji.source llm_tag: the planner tagged no emoji for this clip")
        if int(em.get("per_page_max", 1)) > 1: un.append("captions.emoji.per_page_max > 1: one emoji per page is drawn")
        # position
        ch = _cap_box_h(st or {"size": 96}); pos = C.get("position", "auto")
        if pos == "auto":
            r = rep["placement"].pop("_pair_captions", None) or (PL.place(geom, margins, seam, ch, extra=list(bands)) if seam else None)
            if r and r["mode"] != "no_room": cap["y"] = r["y"]; rep["placement"]["captions"] = r
            else: rep["placement"]["captions"] = r or {"mode": "seam_rule", "why": "no geometry: caption y kept (seam rule)", "y": cap.get("y")}
        elif pos == "top": cap["y"] = margins["top"] + ch // 2 + 20; rep["placement"]["captions"] = {"mode": "top", "y": cap["y"]}
        elif pos == "bottom": cap["y"] = H - margins["bottom"] - ch // 2 - 20; rep["placement"]["captions"] = {"mode": "bottom", "y": cap["y"]}
        else: rep["placement"]["captions"] = {"mode": "seam", "y": cap.get("y")}
        y = int(cap.get("y", seam or 760)); bands.append([0, y - ch // 2, W, y + ch // 2])
    # ---- title (engine headline -> whole-clip title_box)
    out = []
    for g in P.get("graphics", []):
        if g.get("id") != "headline": out.append(g); continue
        if not T.get("enabled", True) or T.get("text_source") == "none":
            rep["notes"].append("engine headline removed (spec title off)"); continue
        if not ttxt: rep["notes"].append("engine headline removed (title gate: no passing title)"); continue
        txt = ttxt
        if not seam:                                     # no cam panel: keep the engine headline position, but our style
            tg = {"id": "title_box", "text": txt, "t0": g.get("t0", 0), "t1": (P.get("duration") or g.get("t1")) if T.get("duration") != "intro" else g.get("t1"),
                  "yc": int(margins["top"] + 160), "max_lines": int(T.get("max_lines", 2)), "style": T.get("style"), "ucl": _title_ucl(T),
                  "why": "hook title (spec title; no cam seam: top of the safe area)"}
            out.append(tg); rep["placement"]["title"] = {"mode": "top_safe", "y": tg["yc"]}; continue
        tg = {"id": "title_box", "text": txt, "t0": 0, "t1": (P.get("duration") or g.get("t1")) if T.get("duration") != "intro" else g.get("t1"), "y": seam + 210,
              "max_lines": int(T.get("max_lines", 2)), "style": T.get("style"), "ucl": _title_ucl(T), "why": "hook title (spec title, own style)"}
        te = T.get("emoji") or {}
        if te.get("enabled") and te.get("source") != "none" and int(te.get("max", 1)) > 0:
            from .caption_styles import pick_emoji
            e = pick_emoji(txt.split(), R.get("emoji_map") or {}, int(te.get("max", 1)))
            if e: tg["emoji"] = e; tg["emoji_on"] = True
            else: rep["notes"].append("title emoji: no keyword in the title text")
        th = _title_box_h(txt, T)
        pl = T.get("placement", "auto_free_space")
        if pl == "fixed": tg["yc"] = int(T.get("fixed_y") or seam); rep["placement"]["title"] = {"mode": "fixed", "y": tg["yc"]}
        elif pl == "auto_free_space":
            r = title_pre or PL.place(geom, margins, seam, th, box_w=900, extra=bands, role="title")
            if r and r["mode"] != "no_room": tg["yc"] = r["y"]; rep["placement"]["title"] = r
            else: rep["placement"]["title"] = r or {"mode": "seam_rule", "why": "no geometry: old seam rule (box bottom at seam + 202)", "y": tg["y"]}
        else: rep["placement"]["title"] = {"mode": "seam", "y": tg["y"]}
        out.append(tg)
    P["graphics"] = out
    tf = SP.effective_font(S, "title")
    if any(g.get("id") == "title_box" for g in out) and tf not in (None, "engine") and fonts_ok is not None and not FL.installed(tf, fonts_ok, R.get("fonts")):
        un.append(f"title font {tf!r} not installed on this runner: DejaVu Sans bold used (still not the caption font)")
    # ---- framing keys the router could not honour for this clip
    F = S.get("framing") or {}
    if F.get("follow", {}).get("mode") == "activity": un.append("framing.follow.mode activity: router follows targets (activity follow not built)")
    if F.get("no_gap") is False: un.append("framing.no_gap false: the router always fills the cam panel (no gap)")
    if (F.get("zoom") or {}).get("mode") == "fit_content":
        if not rec or rec.get("used") != "router": un.append("framing.zoom fit_content: engine fallback layout for this clip, no zoom")
        elif float(rec.get("scale") or 1.0) <= 1.0001: rep["notes"].append("framing.zoom fit_content: content wider than 1080 px or no target -> native scale")
    if F.get("method") == "fallback": un.append("framing.method fallback: forced fallback not wired; router decides per shot")
    return P, rep
