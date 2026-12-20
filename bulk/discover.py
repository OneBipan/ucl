#!/usr/bin/env python3
"""Multi-signal moment discovery for long streams (stdlib only; any source, any campaign).

Input: transcript words [{w,s,e}] (source seconds), duration, optional per-second signal series (bulk/signals.py writes
them: audio energy, shouting, laughter-like bursts, scene change, motion, chat velocity, chat spam, emote floods), a
discovery preset (weights, lengths, cue lexicons, compliance rules; presets/<campaign>/discovery.json).
Output (candidates.json): every moment worth watching, ranked, de-duplicated, sized to the stream
(only moments that stand out from the stream's own peaks; no quota: a dead stream gives few or none), each with its signals, cue categories and a reason;
campaign compliance per candidate; agent_request.json (ucl-agent-request-1) only for uncertain candidates.

usage: python -m bulk.discover <words.json> <dur_s> <signals.json|-> <preset.json> <out_dir> [--job-id ID] [--timeline t.json]
"""
import json, math, os, re, sys

VERSION = "ucl-discover-2"

# transcript cue lexicons (generic; a preset may add words per category)
CUES = {
    "funny": r"\b(?:haha+|hahaha+|lol|lmao|lmfao|i'?m dead|dying|hilarious|funny|joke|joking|kidding|laugh\w*|bruh|clown\w*)\b",
    "roast": r"\b(?:idiot\w*|stupid|dumb|moron|shut up|you'?re (?:wrong|trash|done)|what are you doing|are you serious|embarrass\w*|"
             r"pathetic|loser|trash|garbage|disgusting|ridiculous|clown|get out|how dare|stop it|listen to me|you don'?t understand)\b",
    "money": r"(?:\$\s?\d[\d,.]*\s?[kmb]?\b|\b\d[\d,.]*\s?(?:k|grand|dollars?|bucks|million|billion|thousand)\b|\b(?:million|billion|thousand)\b)",
    "spend": r"\b(?:bought|buy|buying|purchase\w*|spent|spend\w*|paid|pay|paying|cost\w*|price\w*|order\w*|gift\w*|donat\w*|sub(?:scri\w*)?s?)\b",
    "trade": r"\b(?:profit\w*|loss\w*|lost|won|win\w*|green|red|liquidat\w*|stopped out|take profit|short\w*|long\w*|entry|exit)\b",
    "shock": r"\b(?:no way|what[?!]+|what the|holy|oh my god|omg|insane|crazy|unbelievable|wtf|are you kidding|i can'?t believe|shocking|wild)\b",
    "hot_take": r"\b(?:honestly|unpopular|hot take|truth is|nobody (?:talks|tells)|the problem is|never ever|worst|best ever|overrated|underrated|scam)\b",
    "clip_request": r"\b(?:clip (?:that|this|it)|clippers?|somebody clip|clip the)\b",
    "hype": r"\b(?:let'?s go+|lets go+|yes+!*|boom|huge|massive|we did it|gg|baby|come on+|let'?s f\w*)\b",
}
FAMILY = {"audio": ("audio_db", "shout", "laugh", "shout_tag", "cheer"), "visual": ("scene", "motion"), "chat": ("chat_msgs", "chat_spam", "chat_emote"),
          "transcript": ("cue",), "audience": ("replay", "viewer_clips")}
DEFAULT = {
    "target_per_hour": 10, "max_per_hour": 30, "min_len": 10, "max_len": 70, "pre_s": 20, "post_s": 7, "edge_frac": 0.35, "setup_s": 14, "tail_s": 7, "chat_lag_s": 6,
    "overlap_max": 0.35, "floor": 1.2, "min_families": 2, "fill_to_target": False, "rel_z": 1.5, "min_signal": 0.6, "uncertain_band": 0.15,
    "weights": {"audio_db": 0.6, "shout": 0.9, "laugh": 1.2, "shout_tag": 0.9, "cheer": 0.8, "scene": 0.25, "motion": 0.2, "chat_msgs": 1.2, "chat_spam": 0.8,
                "chat_emote": 0.8, "cue": 1.0, "replay": 1.5, "viewer_clips": 2.0},
    "cue_weights": {"funny": 1.0, "roast": 1.0, "money": 0.9, "spend": 0.7, "trade": 0.4, "shock": 0.8, "hot_take": 0.7, "hype": 0.8, "clip_request": 1.5},
    "extra_cues": {}, "compliance": {},
}


def _sentences(words):
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and w["s"] - words[i - 1]["e"] >= 0.45: out.append(cur); cur = []
        cur.append(w)
        if re.search(r"[.!?]$", w["w"]): out.append(cur); cur = []
    if cur: out.append(cur)
    return [{"s": x[0]["s"], "e": x[-1]["e"], "text": " ".join(w["w"] for w in x)} for x in out]


def robust_z(xs, cap=4.0):
    """(x - median) / (1.4826 * MAD), clipped to [0, cap]; a flat or missing series is all zero."""
    v = sorted(x for x in xs if x is not None and math.isfinite(x))
    if len(v) < 10: return [0.0] * len(xs)
    med = v[len(v) // 2]; mad = sorted(abs(x - med) for x in v)[len(v) // 2] * 1.4826
    if mad <= 1e-9:
        mad = (v[int(len(v) * 0.98)] - med) / 3 or 0
        if mad <= 1e-9:                    # sparse series (viewer clips, rare tags): mostly zero, a few hot seconds
            top = v[-1] - med
            if top <= 1e-9: return [0.0] * len(xs)
            mad = top / cap
    return [0.0 if x is None or not math.isfinite(x) else max(0.0, min(cap, (x - med) / mad)) for x in xs]


def smooth(xs, r=2):
    n = len(xs); pre = [0.0]
    for x in xs: pre.append(pre[-1] + x)
    return [(pre[min(n, i + r + 1)] - pre[max(0, i - r)]) / (min(n, i + r + 1) - max(0, i - r)) for i in range(n)]


def cue_series(words, n, cfg):
    """Per second: weighted cue hits; per category: list of (t, word)."""
    pats = {k: re.compile(p + ("|" + "|".join(map(re.escape, cfg["extra_cues"].get(k, []))) if cfg["extra_cues"].get(k) else ""), re.I)
            for k, p in CUES.items()}
    for k, extra in cfg["extra_cues"].items():
        if k not in pats and extra: pats[k] = re.compile(r"\b(?:" + "|".join(map(re.escape, extra)) + r")\b", re.I)
    ser = [0.0] * n; hits = {k: [] for k in pats}
    # 3-word sliding text so multi-word cues ("no way", "let's go") match
    for i, w in enumerate(words):
        t = int(w["s"])
        if not 0 <= t < n: continue
        txt = " ".join(x["w"] for x in words[i:i + 3]).lower()
        for k, p in pats.items():
            m = p.match(txt) or (p.search(w["w"].lower()) if k == "money" else None)
            if m:
                ser[t] += cfg["cue_weights"].get(k, 0.6); hits[k].append((round(w["s"], 1), m.group(0)))
        if w["w"].endswith("!"): ser[t] += 0.3
    return ser, hits


def chat_lagged(series, lag):
    return series[lag:] + [0.0] * lag if lag > 0 else series


def fuse(words, dur, signals, cfg):
    n = int(math.ceil(dur)) + 1
    cue, hits = cue_series(words, n, cfg)
    Z, avail = {}, []
    for k in FAMILY["audio"] + FAMILY["visual"] + FAMILY["chat"] + FAMILY["audience"]:
        s = (signals or {}).get(k)
        if not s: continue
        s = (list(s) + [0.0] * n)[:n]
        if k.startswith("chat"): s = chat_lagged(s, int(cfg["chat_lag_s"]))
        z = robust_z(s)
        if any(z): Z[k] = z; avail.append(k)
    dens = [5 * x for x in smooth(cue, 2)]                     # cue density: hits within +-2 s (a single word is weak)
    Z["cue"] = [min(4.0, x) for x in dens]; avail.append("cue")
    W = cfg["weights"]
    F = [sum(W.get(k, 0) * Z[k][i] for k in Z) for i in range(n)]
    return smooth(F, 2), Z, hits, avail


def _family(k): return next(f for f, ks in FAMILY.items() if k in ks)


def _snap_start(t, starts, lo):
    c = [x for x in starts if lo <= x <= t + 0.5]
    return c[-1] if c else max(lo, t)


def _snap_end(t, ends, hi):
    c = [x for x in ends if t - 0.5 <= x <= hi]
    return c[0] if c else min(hi, t)


def windows(F, S, dur, cfg, spans=()):
    """Peaks of the fused curve -> windows sized by the moment itself, not a fixed length.
    Edges, in order of trust: (1) a viewer clip that covers the peak (viewers chose its start and end); (2) the signal's own
    shape: start where the curve first rises above edge_frac x peak (plus the sentence that sets it up), end when it has
    fallen back below that for 2 s (the reaction is over); both snapped to sentence edges. Reference shorts: open
    mid-action, end on the reaction, 10.8-66.6 s. min_len / max_len are only guard rails."""
    n = len(F); peaks = []
    for i in range(n):
        if F[i] < cfg["min_signal"]: continue
        lo, hi = max(0, i - 10), min(n, i + 11)
        if F[i] >= max(F[lo:hi]) and (not peaks or i - peaks[-1] >= 8): peaks.append(i)
    out = []
    starts = [x["s"] for x in S]; ends = [x["e"] for x in S]
    base = sorted(F)[int(0.75 * (n - 1))] if n else 0.0        # the stream's ordinary level (75th pct of every second)
    for p in peaks:
        lvl = base + cfg["edge_frac"] * max(0.0, F[p] - base); how = "signal shape"
        cov = [x for x in spans if x[0] - 1 <= p <= x[1] + 1]
        if cov:
            a0, b0, _ = max(cov, key=lambda x: x[2]); how = "viewer clip"
        else:
            r, dip = p, 0
            while r > 0 and p - r < cfg["pre_s"]:
                dip = dip + 1 if F[r - 1] < lvl else 0
                if dip > 2: break
                r -= 1
            f, dip = p, 0
            while f < n - 1 and f - p < cfg["max_len"]:
                dip = dip + 1 if F[f + 1] < lvl else 0
                if dip > 2: break
                f += 1
            a0, b0 = r, f + 1
        a = _snap_start(a0, starts, max(0.0, a0 - 6))
        if how == "signal shape":                     # the setup: a stranger needs the line that leads in (owner-approved
            lead = p - cfg["setup_s"]                  # clip c11_D024: 10 s of lead-in before the peak)
            if a > lead:
                prev = [x for x in starts if lead - 3 <= x <= a]
                a = prev[0] if prev else a
        b0 = max(b0, p + cfg["tail_s"]) if how == "signal shape" else b0   # let the reaction land
        b = _snap_end(b0, ends, min(dur, b0 + 4))
        if b - a < cfg["min_len"]:
            eb = [x for x in ends if x >= a + cfg["min_len"]]; b = eb[0] if eb and eb[0] - a <= cfg["min_len"] + 6 else min(dur, a + cfg["min_len"])
        if b - a > cfg["max_len"]:          # keep the peak: trim the setup first, then the tail
            sa = [x for x in starts if b - cfg["max_len"] <= x <= p]; a = sa[0] if sa else max(a, b - cfg["max_len"])
            if b - a > cfg["max_len"]:
                eb = [x for x in ends if p < x <= a + cfg["max_len"]]; b = eb[-1] if eb else a + cfg["max_len"]
        if b - a >= cfg["min_len"] * 0.8: out.append((round(a, 2), round(b, 2), p, how))
    return out


def _ov(x, y):
    inter = max(0.0, min(x["e"], y["e"]) - max(x["s"], y["s"]))
    return inter / max(1e-6, min(x["e"] - x["s"], y["e"] - y["s"]))


MONEY = re.compile(r"\$\s?\d[\d,.]*\s?[kKmMbB]?|\b\d[\d,.]*\s?(?:k|K|grand|dollars?|bucks|million|billion|thousand)\b")


def compliance(text, cfg):
    """Campaign rules on the candidate's transcript. -> {ok, flags[], money_exact[], hashtags[], render_checks[]}"""
    C = cfg.get("compliance") or {}; flags = []
    low = text.lower()
    for pat in C.get("negative_patterns", []):
        m = re.search(pat, low)
        if m: flags.append(f"possible negative portrayal: '{m.group(0)}'")
    for pat in C.get("banned_patterns", []):
        m = re.search(pat, low)
        if m: flags.append(f"banned content: '{m.group(0)}'")
    money = sorted(set(m.group(0).strip() for m in MONEY.finditer(text)))
    hits = [k for k in (C.get("casino_words") or []) if re.search(r"\b" + re.escape(k) + r"\b", low)]
    if hits: flags.append(f"casino / gambling talk ({', '.join(hits[:4])}): check the screen for banned logos")
    return {"ok": not flags, "flags": flags, "money_exact": money if C.get("exact_money", True) else [], "banned_screen": C.get("banned_screen", []),
            "hashtags": C.get("hashtags", []), "render_checks": C.get("render_checks", [])}


def discover(words, dur, signals=None, preset=None, timeline=None):
    cfg = json.loads(json.dumps(DEFAULT))
    for k, v in (preset or {}).items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict): cfg[k].update(v)
        else: cfg[k] = v
    words = sorted((w for w in words if 0 <= w["s"] < w["e"] <= dur + 0.5), key=lambda w: w["s"])
    if timeline and not signals:            # coarse fallback: the analyze timeline (10 s rows) expanded per second
        signals = {"audio_db": [], "motion": [], "scene": [], "chat_msgs": []}
        n = int(math.ceil(dur)) + 1
        for k, f in (("audio_db", "loud_db"), ("motion", "motion"), ("scene", "cuts"), ("chat_msgs", "chat_x")):
            s = [0.0] * n
            for r in timeline:
                for t in range(int(r["s"]), min(n, int(r["e"]))): s[t] = float(r.get(f) or 0)
            signals[k] = s
    F, Z, hits, avail = fuse(words, dur, signals, cfg)
    S = _sentences(words)
    rows = []
    spans = [tuple(x) for x in ((signals or {}).get("clip_spans") or [])]
    for a, b, p, how in windows(F, S, dur, cfg, spans):
        seg = F[int(a):int(b) + 1] or [0]
        top = sorted(seg, reverse=True)[:5]; score = sum(top) / len(top)
        contrib = {k: round(max(Z[k][int(a):int(b) + 1] or [0]), 2) for k in Z}
        fams = sorted({_family(k) for k, v in contrib.items() if v >= 1.5})
        cats = {k: [h for h in v if a <= h[0] <= b] for k, v in hits.items()}
        cats = {k: v for k, v in cats.items() if v}
        text = " ".join(w["w"] for w in words if a <= w["s"] < b)
        lead = sorted(((cfg["weights"].get(k, 0) * v, k) for k, v in contrib.items()), reverse=True)[:3]
        reason = "; ".join(f"{k} z={contrib[k]}" for _, k in lead if contrib[k] > 0)
        if cats: reason += " | cues: " + ", ".join(f"{k}({', '.join(sorted({h[1] for h in v})[:3])})" for k, v in sorted(cats.items(), key=lambda kv: -len(kv[1])))
        kind = max(cats, key=lambda k: len(cats[k]) * cfg["cue_weights"].get(k, .5)) if cats else None
        if contrib.get("chat_msgs", 0) >= 3 or contrib.get("chat_emote", 0) >= 3 or contrib.get("chat_spam", 0) >= 3: kind = "chat_explosion" if not kind else kind
        if not kind: kind = "reaction" if contrib.get("shout", 0) + contrib.get("laugh", 0) >= 2 else "moment"
        cue_bonus = min(2.0, 0.25 * sum(Z["cue"][int(a):int(b) + 1]))      # density of cue words over the whole window
        rows.append({"s": a, "e": b, "peak": p, "score": round(score + cue_bonus + 0.25 * len(fams), 3), "category": kind,
                     "families": fams, "signals": contrib, "cues": {k: [list(h) for h in v[:6]] for k, v in cats.items()},
                     "reason": reason, "text": text, "compliance": compliance(text, cfg), "edges": how})
    rows.sort(key=lambda r: -r["score"]); kept = []
    for r in rows:
        if all(_ov(r, k) <= cfg["overlap_max"] for k in kept): kept.append(r)
    hours = dur / 3600.0
    target = max(1, int(math.ceil(cfg["target_per_hour"] * hours))); cap = max(target, int(math.ceil(cfg["max_per_hour"] * hours)))
    # the bar is relative to THIS stream: a moment must stand out from the stream's own peaks (median + rel_z x spread),
    # so a hype-heavy stream does not turn every shout into a clip and a calm one still surfaces its real highlights
    sc = sorted(r["score"] for r in kept)
    if len(sc) >= 30:                     # enough peaks for the stream to have its own "ordinary"
        med = sc[len(sc) // 2]; spread = 1.4826 * sorted(abs(x - med) for x in sc)[len(sc) // 2] or 1e-6
        bar = max(cfg["floor"], med + cfg["rel_z"] * spread)
    else: bar = cfg["floor"]
    sel = [r for r in kept if r["score"] >= bar]
    # quality, not quota (owner 2026-12-20): only strong moments, never filled up to a count. A moment needs the score
    # floor AND two signal families (or a chat explosion); a dead stream gives few or none. fill_to_target is opt-in.
    need = min(cfg["min_families"], len({_family(k) for k in avail}))     # transcript-only source: one family is all there is
    strong = lambda r: "audience" in r["families"] or len(r["families"]) >= need     # viewers replayed / clipped it or r["signals"].get("chat_msgs", 0) >= 3 or r["signals"].get("chat_emote", 0) >= 3
    sel = [r for r in sel if strong(r)]
    if cfg["fill_to_target"] and len(sel) < target: sel = kept[:target]
    sel = sel[:cap]
    cut = sel[-1]["score"] if sel else 0
    for i, r in enumerate(sel, 1):
        r["rank"] = i
        why = []
        if r["score"] < cfg["floor"]: why.append("below the score floor (taken to reach the per-hour target)")
        elif r["score"] <= cfg["floor"] * (1 + cfg["uncertain_band"]): why.append("score near the floor")
        if len(r["families"]) <= 1 and "chat" not in r["families"]: why.append("one signal family only")
        if not r["compliance"]["ok"]: why += r["compliance"]["flags"]
        r["confidence"] = round(max(0.05, min(0.95, 0.4 + 0.12 * len(r["families"]) + 0.1 * min(3, r["score"] - cfg["floor"]) - (0.4 if not r["compliance"]["ok"] else 0))), 2)
        r["uncertain"] = (bool(why) and r["confidence"] < 0.6) or not r["compliance"]["ok"]   # a campaign flag always goes to the agent
        r["uncertain_why"] = why
    sel_t = sorted(sel, key=lambda r: r["s"])
    for i, r in enumerate(sel_t, 1): r["id"] = f"D{i:03d}"
    per_hour = {}
    for r in sel_t:
        h = int(r["s"] // 3600); per_hour[h] = per_hour.get(h, 0) + 1
    return {"version": VERSION, "dur": round(dur, 2), "hours": round(hours, 3), "target": target, "cap": cap,
            "signals_available": avail, "peaks": len(rows), "after_dedupe": len(kept), "selected": len(sel_t),
            "per_hour": {f"h{h + 1}": c for h, c in sorted(per_hour.items())},
            "per_hour_rate": round(len(sel_t) / max(hours, 1e-6), 1), "bar": round(bar, 3), "preset": {k: cfg[k] for k in ("target_per_hour", "floor", "min_len", "max_len")},
            "candidates": sel_t}


def agent_request(res, job_id, fid):
    qs = []
    for r in res["candidates"]:
        if not r["uncertain"]: continue
        qs.append({"id": f"{r['id']}-selection", "clip": r["id"], "field": "selection",
                   "question": "Is this moment worth a clip for the campaign (complete, watchable, campaign-safe)?",
                   "current": "keep", "confidence": r["confidence"], "why": "; ".join(r["uncertain_why"]) + f" | {r['reason']}",
                   "options": ["accept", "reject_clip"], "answer_type": "accept_or_replace",
                   "evidence": {"span": f"{r['s']}-{r['e']}", "transcript": r["text"], "signals": r["signals"], "compliance": r["compliance"]}})
    if not qs: return None
    return {"version": "ucl-agent-request-1", "job_id": job_id, "request_id": f"{job_id}-{fid}-disc1", "state": "needs_agent",
            "plan": "candidates.json",
            "instructions": "Answer each question in agent_response.json (AGENT.md 'Answering'): accept keeps the candidate, reject_clip drops it. "
                            "Use only the transcript, signals and compliance given here.", "questions": qs, "clips": {}}


def main(a):
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    words = json.load(open(a[0])); words = words.get("words", []) if isinstance(words, dict) else words
    dur = float(a[1]); sig = json.load(open(a[2])) if a[2] != "-" and os.path.exists(a[2]) else None
    preset = json.load(open(a[3])) if os.path.exists(a[3]) else {}
    tl = json.load(open(opt("--timeline"))) if opt("--timeline") and os.path.exists(opt("--timeline")) else None
    od = a[4]; os.makedirs(od, exist_ok=True)
    res = discover(words, dur, (sig or {}).get("series") if sig and "series" in (sig or {}) else sig, preset, tl)
    res["signal_sources"] = (sig or {}).get("sources", {}) if sig else {"fallback": "analyze timeline 10 s rows" if tl else "transcript only"}
    jid = opt("--job-id", "job"); fid = opt("--fid", "src")
    json.dump(res, open(os.path.join(od, "candidates.json"), "w"), indent=1, ensure_ascii=False)
    rq = agent_request(res, jid, fid)
    if rq: json.dump(rq, open(os.path.join(od, "agent_request.json"), "w"), indent=1, ensure_ascii=False)
    print(f"discover: {res['selected']} candidates ({res['per_hour_rate']}/h, target {res['target']}), peaks {res['peaks']}, "
          f"after dedupe {res['after_dedupe']}, signals {','.join(res['signals_available'])}, uncertain {len(rq['questions']) if rq else 0}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
