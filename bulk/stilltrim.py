"""Cut a still span out of a plan at a clean pause (spec render.static_motion.trim_uncleared, repo renderer; 2026-12-26).

When the drawn clip still holds a whole-frame still run (the engine freeze rule: 135 x 240 grey, mean abs diff < 0.25
for >= 1.0 s REVIEW / 2.5 s FAIL) after every drift round (bulk/render), the run cannot be cleared honestly by motion
(a flat picture: nothing to move). Then the part of it that is still is removed from the plan:

  pick_cut(words_out, run, D, max_trim_s)  a cut [a, b] on the output clock with a and b each inside a pause between
                                            words (no word straddles either cut: never mid-word), the still run left on
                                            either side shorter than the freeze REVIEW length, b - a <= max_trim_s, the
                                            smallest such cut; None when there is none (the run stays: QA reports it).
  cut_plan(plan, a, b)                      remove [a, b] from the plan: video / audio clips split, later clips moved up,
                                            director beats, graphics, caption words, sfx, mutes / bleeps, window segments
                                            and panel / cam keys mapped, duration shortened. -> seconds removed.
Pure functions (stdlib); the bridge rebuilds the EDL from the cut plan and renders once more."""

GAP_MIN_S = 0.12          # a pause between two words at least this long can hold a cut
PAD_S = 0.04              # the cut stays this far from either word
STILL_LEFT_MAX_S = 0.95   # still run left on either side of the cut (< the freeze rule's 1.0 s REVIEW)


def words_out(plan, words):
    """Local words (sub-job clock) -> [(s_out, e_out)] through the plan's director beats (as endings.last_word_out)."""
    beats = (plan.get("director") or {}).get("beats") or []
    out = []
    for b in beats:
        at = float(b.get("at") or 0)
        for w in words or []:
            if b["s"] - 0.05 <= w["s"] and w["e"] <= b["e"] + 0.05:
                out.append((round(at + w["s"] - b["s"], 3), round(at + w["e"] - b["s"], 3)))
    return sorted(out)


def cut_points(wo, D):
    """Output times a cut may sit at: inside pauses >= GAP_MIN_S (PAD_S from the words), plus before the first / after the
    last word. -> [(lo, hi)] intervals."""
    pts = []
    if not wo: return [(0.0, D)]
    if wo[0][0] - PAD_S > 0: pts.append((0.0, wo[0][0] - PAD_S))
    for (s0, e0), (s1, e1) in zip(wo, wo[1:]):
        if s1 - e0 >= GAP_MIN_S: pts.append((e0 + PAD_S, s1 - PAD_S))
    if D - wo[-1][1] > PAD_S: pts.append((wo[-1][1] + PAD_S, D))
    return [(round(a, 3), round(b, 3)) for a, b in pts if b >= a]


def pick_cut(wo, run, D, max_trim_s=4.0, edge_s=0.5):
    """run {t0, t1} (output s) -> {a, b, removed_s, left_before_s, left_after_s} or None."""
    t0, t1 = float(run["t0"]), float(run["t1"])
    pts = cut_points(wo, D); best = None
    for lo_a, hi_a in pts:
        a = min(hi_a, max(lo_a, t0 + STILL_LEFT_MAX_S - 0.05))           # as late as the still part before it allows
        if a < lo_a or a > hi_a or a - t0 > STILL_LEFT_MAX_S or a < edge_s: continue
        for lo_b, hi_b in pts:
            b = max(lo_b, min(hi_b, t1 - STILL_LEFT_MAX_S + 0.05))
            if b < lo_b or b > hi_b or b <= a or t1 - b > STILL_LEFT_MAX_S or b > D - edge_s: continue
            if b - a > max_trim_s: continue
            if best is None or b - a < best["removed_s"]:
                best = {"a": round(a, 3), "b": round(b, 3), "removed_s": round(b - a, 3),
                        "left_before_s": round(max(0.0, a - t0), 3), "left_after_s": round(max(0.0, t1 - b), 3)}
    return best


def _map(t, a, b):
    t = float(t); d = b - a
    if t <= a: return t
    if t >= b: return round(t - d, 3)
    return a


def _clips(clips, a, b):
    d = b - a; out = []
    for c in clips or []:
        at = float(c.get("at", 0)); n = float(c["out"]) - float(c["in"]); e = at + n
        if e <= a + 1e-4: out.append(c); continue
        if at >= b - 1e-4: out.append(dict(c, at=round(at - d, 3))); continue
        if at < a: out.append(dict(c, out=round(float(c["in"]) + (a - at), 3)))
        if e > b: out.append(dict(c, at=round(a, 3), **{"in": round(float(c["in"]) + (b - at), 3)}))
    return out


def _keys(keys, a, b):
    if not keys: return keys
    out = []
    for k in keys:
        k = list(k); t = float(k[0])
        if a < t < b: continue
        k[0] = _map(t, a, b); out.append(k)
    return out


def cut_plan(plan, a, b):
    """Remove output interval [a, b] from the plan (mutates). -> seconds removed."""
    D = float(plan.get("duration") or 0); a, b = float(a), float(b)
    if not D or b <= a or a <= 0 or b >= D: return 0.0
    d = b - a
    for L in plan.get("video") or []:
        L["clips"] = _clips(L.get("clips") or [], a, b)
        lay = L.get("layout") or {}; pn = lay.get("panel") or {}
        if pn.get("keys"): pn["keys"] = _keys(pn["keys"], a, b)
        win = pn.get("win") or {}
        if win.get("segs_out"):
            segs = []
            for g in win["segs_out"]:
                t0, t1 = _map(g["t0"], a, b), _map(g["t1"], a, b)
                if t1 - t0 < 1e-3: continue
                segs.append(dict(g, t0=t0, t1=t1, keys=_keys(g.get("keys") or [], a, b) or [[t0] + list((g.get("keys") or [[0, 0, 0]])[0][1:])]))
            if segs: segs[0]["t0"] = 0.0
            win["segs_out"] = segs
        cam = lay.get("cam") or {}
        if cam.get("cam_keys"): cam["cam_keys"] = _keys(cam["cam_keys"], a, b) or cam["cam_keys"][:1]
    for A in (plan.get("audio") or {}).get("layers") or []: A["clips"] = _clips(A.get("clips") or [], a, b)
    au = plan.get("audio") or {}
    au["sfx"] = [dict(s, t=_map(s["t"], a, b)) for s in au.get("sfx") or [] if not (a < float(s.get("t", 0)) < b)]
    for k in ("bleeps", "mutes"):
        if au.get(k): au[k] = [[_map(x, a, b), _map(y, a, b)] for x, y in au[k] if _map(y, a, b) - _map(x, a, b) > 1e-3]
    bs = (plan.get("director") or {}).get("beats") or []
    if bs:
        nb = []
        for bt in bs:
            at = float(bt.get("at") or 0); n = bt["e"] - bt["s"]; e = at + n
            if e <= a + 1e-4: nb.append(bt); continue
            if at >= b - 1e-4: nb.append(dict(bt, at=round(at - d, 3))); continue
            if at < a: nb.append(dict(bt, e=round(bt["s"] + (a - at), 3)))
            if e > b: nb.append(dict(bt, at=round(a, 3), s=round(bt["s"] + (b - at), 3)))
        plan["director"]["beats"] = nb
    gs = []
    for g in plan.get("graphics") or []:
        t0 = _map(g.get("t0", 0), a, b); t1 = _map(g["t1"], a, b) if g.get("t1") is not None else None
        if t1 is not None and t1 - t0 < 1e-3: continue
        gs.append(dict(g, t0=t0, **({"t1": t1} if t1 is not None else {})))
    plan["graphics"] = gs
    cap = plan.get("captions")
    if cap and cap.get("words"):
        cap["words"] = [dict(w, s=_map(w["s"], a, b), e=_map(w["e"], a, b)) for w in cap["words"]
                        if isinstance(w, dict) and not (w["s"] >= a - 1e-3 and w["e"] <= b + 1e-3)]
    plan["duration"] = round(D - d, 3)
    plan.setdefault("_still_trims", []).append({"a": round(a, 3), "b": round(b, 3), "removed_s": round(d, 3)})
    return round(d, 3)
