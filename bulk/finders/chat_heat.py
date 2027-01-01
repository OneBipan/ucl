"""chat_heat: chat explosions measured as UNIQUE chatters per window (spam resistant), against a local baseline.

Why unique chatters (clip-grid, MIT, does the same): one person flooding 30 messages is not an audience reaction; 30
different people typing within seconds is. Bots and !commands are dropped. A burst is
  u(t)   = distinct senders in [t, t + window_s)
  base   = rolling median of u over baseline_s (a busy hour does not hide a quiet hour's spike)
  z      = (u - base) / sqrt(base + 1)                (Poisson-like lift)
  lift   = u / (base + 1)
and qualifies when z >= z_min and lift >= lift_min and u >= min_unique. The event happened BEFORE chat reacted: the peak
is set lag_s before the burst onset. The burst's top tokens classify it (laugh / hype / shock / sad) and go in `why`.

"Clip it" calls (idea from Hypeline, https://github.com/Angel-Casas/Hypeline, MIT; our own code): distinct senders typing
"clip it / clip that / clip this / clipped / CLIP" per window_s, against their rolling median. On the Kai window 3 of
4 calls in 10 min landed inside the moment (crash 577, calls 587-595). A call run of >= clip_min_unique different
senders lifts the chat burst it falls in (+clip_boost per sender over the minimum, at most clip_boost_max) or, with
no burst nearby, becomes its own chat_clipcall candidate (score <= clip_max_score, peak clip_lag_s before the first
call). clip_calls: false turns it off."""
import re
from collections import Counter

import numpy as np

from .common import cand, rolling_baseline, peaks, extent

DEFAULT = {"window_s": 10, "baseline_s": 600, "z_min": 3.0, "lift_min": 2.0, "min_unique": 6, "lag_s": 6, "gap_s": 25,
           "laugh_min_unique": 5, "laugh_z_min": 3.0, "laugh_share_min": 0.25,
           "clip_calls": True, "clip_min_unique": 3, "clip_lag_s": 10, "clip_boost": 0.05, "clip_boost_max": 0.15, "clip_max_score": 0.8}
BOTS = re.compile(r"^(?:nightbot|streamelements|streamlabs|moobot|fossabot|botrix|kickbot|wizebot|sery_bot|soundalerts|streamerbot|commanderroot)$|_bot$", re.I)
EMOTE = re.compile(r"\[emote:\d+:([^\]]*)\]")
CLASSES = {
    "laugh": re.compile(r"^(?:l+o+l+|lmf?a+o+|kekw?|omegalul|lul+|icant|ic+ant|dead|haha+|hah+a|xd+|😂+|🤣+|💀+|kek|pepelaugh|lmaoo+|ahah+|looo+l)$"
                        r"|kek|laugh|lul|lmao|omegalul|icant", re.I),           # 2nd line: emote names (collectiblesGoldenKEKLEO, PepeLaugh)
    "hype": re.compile(r"^(?:w+|pog+|poggers|pogchamp|letsgo+|lets|go+|🔥+|goat|ez|clutch|insane|hype|gg+)$", re.I),
    "shock": re.compile(r"^(?:wtf|omg|what+|no+|way|\?+|!+|monkas|😳+|😱+|bruh+|holy|sheesh|yo+)$", re.I),
    "sad": re.compile(r"^(?:l|f|rip|sadge|o7|😭+|nooo+)$", re.I),
}


CLIPCALL = re.compile(r"\bclip+\s*(?:it+|that+|this+|dat|tha+t)\b|\bclipp(?:ed|ing)\b|^\W*clip+\W*$|\bclipper+s?\b", re.I)


def clip_calls(msgs, dur, window_s):
    """-> (distinct senders per window typing a clip call, [(t, user)] calls)."""
    cm = [(t, u, x) for t, u, x in msgs if CLIPCALL.search(x or "")]
    return (unique_series(cm, dur, window_s) if cm else np.zeros(int(np.ceil(dur)) + 1)), [(t, u) for t, u, _x in cm]


STOP = set("a an the is are was be to of and or in on at it its i im you u he she they we me my your this that what so not do does did for "
           "with just like have has had no yes yo bro lol".split())


def tokens(text):
    t = EMOTE.sub(lambda m: " " + m.group(1) + " ", text or "")
    return [w for w in re.split(r"[\s,.]+", t.strip()) if w]


def clean(msgs):
    """[(t, user, text)] -> same without bots, !commands and empty texts."""
    return [(float(t), str(u), x) for t, u, x in msgs if not BOTS.search(str(u)) and not (x or "").lstrip().startswith("!") and (x or "").strip()]


def unique_series(msgs, dur, window_s):
    n = int(np.ceil(dur)) + 1
    per = [set() for _ in range(n)]
    for t, u, _x in msgs:
        if 0 <= t < n: per[int(t)].add(u)
    U = np.zeros(n); W = int(window_s)
    from collections import defaultdict
    cnt = defaultdict(int); cur = 0
    for i in range(n + W):                            # sliding window of distinct users (add i, drop i - W)
        if i < n:
            for u in per[i]:
                cnt[u] += 1
                if cnt[u] == 1: cur += 1
        j = i - W
        if j >= 0:
            if j < n: U[j] = cur
            for u in per[j] if j < n else ():
                cnt[u] -= 1
                if cnt[u] == 0: cur -= 1
    return U


def rate_series(msgs, dur):
    """Distinct senders per 1 s bin, smoothed over 3 s."""
    n = int(np.ceil(dur)) + 1; per = [set() for _ in range(n)]
    for t, u, _x in msgs:
        if 0 <= t < n: per[int(t)].add(u)
    r = np.array([len(x) for x in per], float)
    return np.convolve(np.pad(r, 1, mode="edge"), np.ones(3) / 3, "valid")


def burst_onset(R, a, b):
    """First second in [a, b) where the per-second rate reaches half of its rise (local baseline = the 30 s before)."""
    if b <= a: return a
    seg = R[a:b]; base = float(np.median(R[max(0, a - 30):a])) if a > 0 else float(np.min(seg))
    top = float(seg.max()); lim = base + 0.35 * (top - base)
    k = int(np.argmax(seg >= lim)); return a + k


def laugh_series(msgs, dur, window_s):
    """Distinct senders per window whose message carries a laugh token (KEKW, LMAO, 😂 ...): a laugh that does not
    lift total chat volume (a busy chat that just switches to laughing) still shows here."""
    lm = [(t, u, x) for t, u, x in msgs if any(CLASSES["laugh"].search(w) for w in tokens(x))]
    return unique_series(lm, dur, window_s) if lm else np.zeros(int(np.ceil(dur)) + 1)


def classify(texts):
    c = Counter()
    for x in texts:
        seen = set()
        for w in tokens(x):
            for k, rx in CLASSES.items():
                if k not in seen and rx.search(w): c[k] += 1; seen.add(k)
    return c


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {}))
    try: raw = ctx.chat()
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"{type(ex).__name__}: {str(ex)[:200]}"}}
    msgs = clean(raw); dur = ctx.dur
    if len(msgs) < 20: return {"candidates": [], "series": {}, "info": {"skipped": f"too little chat ({len(msgs)} messages)", "messages": len(raw)}}
    U = unique_series(msgs, dur, c["window_s"])
    base = rolling_baseline(U, c["baseline_s"])
    z = (U - base) / np.sqrt(base + 1.0); lift = U / (base + 1.0)
    ok = (z >= c["z_min"]) & (lift >= c["lift_min"]) & (U >= c["min_unique"])
    zz = np.where(ok, z, 0.0)
    R = rate_series(msgs, dur)
    out = []
    by_sec = {}
    for t, u, x in msgs: by_sec.setdefault(int(t), []).append((u, x))
    for i in peaks(zz, c["z_min"], c["gap_s"]):
        a, b = extent(zz, i, 0.4, c["z_min"] * 0.6)
        onset = burst_onset(R, a, min(len(R), b + int(c["window_s"])))
        ux = [(u, x) for s in range(a, min(len(U), b + int(c["window_s"]))) for u, x in by_sec.get(s, [])]
        texts = [x for _u, x in ux]
        cls = classify(texts); kind = cls.most_common(1)[0][0] if cls else "burst"
        pairs = {(u, t.lower()) for u, x in ux for t in tokens(x) if t.lower() not in STOP and len(t) > 1}
        toks = Counter(t for _u, t in pairs)                       # a token counts once per distinct sender
        top = ", ".join(f"{w} x{k}" for w, k in toks.most_common(4))
        score = float(np.clip(0.45 + (z[i] - c["z_min"]) * 0.08, 0, 1))
        peak = max(0.0, onset - c["lag_s"])
        out.append(cand("chat_heat", f"chat_{kind}", ctx.t0 + peak, score, ctx.t0 + max(0, onset - c["lag_s"]), ctx.t0 + b + c["window_s"] - c["lag_s"],
                        why=f"{int(U[i])} unique chatters in {c['window_s']} s vs baseline {base[i]:.1f} (z {z[i]:.1f}, x{lift[i]:.1f}); top: {top}",
                        chat_unique=float(U[i]), chat_z=float(z[i]), chat_lift=float(lift[i]), chat_class=kind))
    # laugh-density bursts: many different people laughing at once, even when total chat volume did not jump
    LU = laugh_series(msgs, dur, c["window_s"]); lbase = rolling_baseline(LU, c["baseline_s"])
    lz = (LU - lbase) / np.sqrt(lbase + 1.0); share = LU / np.maximum(U, 1.0)
    lok = (LU >= c["laugh_min_unique"]) & (lz >= c["laugh_z_min"]) & (share >= c["laugh_share_min"])
    lzz = np.where(lok, lz, 0.0); n_laugh = 0
    for i in peaks(lzz, c["laugh_z_min"], c["gap_s"]):
        a, b = extent(lzz, i, 0.4, c["laugh_z_min"] * 0.6)
        if any(abs((ctx.t0 + max(0, a - c["lag_s"])) - o["peak_s"]) < c["gap_s"] for o in out): continue      # already a volume burst
        onset = burst_onset(R, a, min(len(R), b + int(c["window_s"]))); peak = max(0.0, min(onset, a) - c["lag_s"])
        score = float(np.clip(0.42 + (lz[i] - c["laugh_z_min"]) * 0.06 + 0.1 * (share[i] - c["laugh_share_min"]), 0, 0.85))
        out.append(cand("chat_heat", "chat_laugh", ctx.t0 + peak, score, ctx.t0 + peak, ctx.t0 + b + c["window_s"] - c["lag_s"],
                        why=f"{int(LU[i])} different chatters laughing in {c['window_s']} s vs baseline {lbase[i]:.1f} (z {lz[i]:.1f}, {share[i]:.0%} of senders)",
                        chat_unique=float(U[i]), chat_laugh_unique=float(LU[i]), chat_z=float(lz[i]), chat_class="laugh", chat_mode="laugh_density"))
        n_laugh += 1
    n_clip = 0; CU = None
    if c.get("clip_calls", True):
        CU, calls = clip_calls(msgs, dur, c["window_s"]); cbase = rolling_baseline(CU, c["baseline_s"])
        cok = (CU >= c["clip_min_unique"]) & (CU >= 2 * cbase + 1)
        for i in peaks(np.where(cok, CU, 0.0), c["clip_min_unique"], c["gap_s"]):
            first = min([t for t, _u in calls if i <= t < i + c["window_s"]] or [i]); n = int(CU[i])
            peak = max(0.0, first - c["clip_lag_s"]); boost = min(c["clip_boost_max"], c["clip_boost"] * (n - c["clip_min_unique"] + 1))
            near = [o for o in out if o["start_s"] - c["gap_s"] <= ctx.t0 + first <= o["end_s"] + c["gap_s"]]
            if near:
                o = max(near, key=lambda o: o["score"]); o["score"] = round(min(1.0, o["score"] + boost), 3)
                o["signals"]["chat_clip_calls"] = float(n); o["why"] += f"; {n} chatters called 'clip it'"
            else:
                out.append(cand("chat_heat", "chat_clipcall", ctx.t0 + peak, min(c["clip_max_score"], 0.5 + boost), ctx.t0 + peak, ctx.t0 + first + c["window_s"],
                                why=f"{n} different chatters called 'clip it' within {c['window_s']} s", chat_clip_calls=float(n), chat_class="clipcall", chat_mode="clip_calls"))
            n_clip += 1
    out.sort(key=lambda o: o["peak_s"])
    series = np.clip(zz / 10.0, 0, 1)
    lser = np.clip(LU / np.maximum(lbase + c["laugh_min_unique"], 1.0) / 2.0, 0, 1)      # ~0.5 at baseline+min, 1 at twice that
    return {"candidates": out, "series": {"chat_heat": series.round(3).tolist(), "chat_laugh": lser.round(3).tolist()},
            "info": {"messages": len(raw), "kept_messages": len(msgs), "unique_users": len({u for _t, u, _x in msgs}), "median_unique_per_window": float(np.median(U)),
                     "bursts": len([o for o in out if o["signals"].get("chat_mode") is None]), "laugh_bursts": n_laugh, "clip_call_runs": n_clip, "cfg": c}}
