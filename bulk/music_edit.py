"""music_edit recipe: footage spans + a song snippet + a hook line -> one beat-cut vertical edit job for bulk/card_edl.

  build_job(card, pool, hook, index=0) -> job
    pool   footage spans [{"src": path, "start": s, "end": s, "score"?: 0..1}] (finder moments, e.g. visual_scenic, or a
           hand list); the edit never uses a span outside them
    song   card.audio.song_file at card.audio.snippet_offset_s, length snippet_len_s (default: the file / fixed_s)
  Steps: beats of the snippet (bulk/media.beats, librosa, cached) -> shot boundaries every beats_per_shot beats, merged /
  split to stay within [min_shot_s, max_shot_s], one boundary moved onto the drop -> each shot filled with the best unused
  window of the pool (motion x brightness x detail on a 2 fps profile; no window used twice; dark / still windows
  skipped) -> spans back to back, audio mode song_replace, length = the snippet (the edit follows the song).
  `index` rotates the pool order so several edits from one pool differ."""
from . import media as MD


def shot_bounds(bt, D, per=4, lo=0.9, hi=3.2):
    """beats (s) -> shot boundaries [0, ..., D] on beats, every `per` beats, each shot lo..hi s; the drop (bt['drop']) is a cut."""
    B = [b for b in bt["beats"] if 0.05 < b < D - 0.2]
    if len(B) < 2:
        n = max(1, int(D / 2.0)); return [round(D * k / n, 3) for k in range(n + 1)]
    cuts = [0.0]; i = per - 1
    while i < len(B):
        c = B[i]
        if c - cuts[-1] >= lo: cuts.append(c)
        i += per
    out = [0.0]
    for c in cuts[1:] + [D]:                                  # split long shots on intermediate beats
        while c - out[-1] > hi:
            mid = [b for b in B if out[-1] + lo <= b <= out[-1] + hi]
            out.append(mid[-1] if mid else out[-1] + hi)
        out.append(c)
    out = sorted(set(round(x, 3) for x in out))
    if D - out[-2] < lo and len(out) > 2: out.pop(-2)
    dp = float(bt.get("drop") or 0)
    if lo < dp < D - lo:                                      # land a cut exactly on the drop
        k = min(range(1, len(out) - 1), key=lambda j: abs(out[j] - dp)) if len(out) > 2 else None
        if k is not None and abs(out[k] - dp) < hi / 2 and out[k - 1] + lo * 0.6 < dp < out[k + 1] - lo * 0.6: out[k] = round(dp, 3)
    return out


def _windows(pool):
    """-> per pool span its 2 fps profile [{t, motion, bright, detail}] (cached)."""
    return [(p, MD.motion_profile(p["src"], float(p["start"]), float(p["end"]), fps=2.0)) for p in pool]


def _score(prof, a, b):
    xs = [q for q in prof if a <= q["t"] < b]
    if not xs: return -1.0
    br = min(q["bright"] for q in xs); mo = sum(q["motion"] for q in xs) / len(xs); de = sum(q["detail"] for q in xs) / len(xs)
    if br < 0.07: return -1.0                                 # dark / fade-to-black
    if mo < 0.002: mo *= 0.3                                  # a still / menu
    if mo > 0.18: mo = 0.18 - (mo - 0.18)                     # a flash / hard cut storm
    return min(1.0, mo / 0.05) * 0.6 + min(1.0, de / 0.06) * 0.3 + min(1.0, br / 0.3) * 0.1


def fill(pool, lens, index=0, avoid=None):
    """shot lengths -> spans [{src, in, out, score}] from the pool's best unused windows (round-robin start by index).
    avoid {src: [(in, out)]}: windows earlier edits of the same run took (no shot is reused across edits while the pool
    has fresh footage); the spans chosen here are added to it."""
    W = _windows(pool); spans = []
    used = {i: [tuple(u) for u in (avoid or {}).get(W[i][0]["src"], []) if float(W[i][0]["start"]) - 1 <= u[0] <= float(W[i][0]["end"]) + 1] for i in range(len(W))}
    if avoid is not None:                                     # the pool must still hold every shot; else forget the old edits
        free = sum(max(0.0, float(p["end"]) - float(p["start"]) - sum(u1 - u0 for u0, u1 in used[i])) for i, (p, _) in enumerate(W))
        if free < sum(lens) * 1.5: used = {i: [] for i in range(len(W))}
    order = list(range(len(W))); order = order[index % max(1, len(order)):] + order[:index % max(1, len(order))]
    for k, L in enumerate(lens):
        best = None
        for j in order[k % len(order):] + order[:k % len(order)]:
            p, prof = W[j]; a0, a1 = float(p["start"]), float(p["end"])
            t = a0
            while t + L <= a1 + 1e-6:
                if not any(t < u1 and t + L > u0 for u0, u1 in used[j]):
                    s = _score(prof, t, t + L) + 0.15 * float(p.get("score") or 0)
                    if best is None or s > best[0]: best = (s, j, t)
                t += 0.5
            if best and best[0] > 0.55: break                 # good enough in this span: keep the variety of the round-robin
        if best is None: raise ValueError(f"footage pool too short for shot {k} ({L:.2f} s)")
        s, j, t = best; used[j].append((t - 0.5, t + L + 0.5))
        if avoid is not None: avoid.setdefault(W[j][0]["src"], []).append((t - 0.5, t + L + 0.5))
        spans.append({"src": W[j][0]["src"], "in": round(t, 3), "out": round(t + L, 3), "score": round(s, 3)})
    return spans


def build_job(card, pool, hook, index=0, clip=None, avoid=None):
    A = card.get("audio") or {}; E = (card.get("edit") or {}).get("beat_cuts") or {}
    from .card import resolve_path
    files = A.get("song_files") or [A.get("song_file")]
    song = resolve_path(files[index % len(files)], card); off = float(A.get("snippet_offset_s") or 0)
    D = (A.get("snippet_len_s") if len(files) == 1 else None) or (card.get("length") or {}).get("fixed_s")
    if not D: D = MD.probe(song)["dur"] - off
    D = round(float(D), 3)
    bt = MD.beats(song, off, D)
    bounds = shot_bounds(bt, D, int(E.get("beats_per_shot") or 4), float(E.get("min_shot_s") or 0.9), float(E.get("max_shot_s") or 3.2)) if E.get("on", True) else [0.0, D]
    lens = [round(b - a, 3) for a, b in zip(bounds, bounds[1:])]
    spans = fill(pool, lens, index, avoid)
    return {"clip": clip or f"{card['slug']}_edit{index}.mp4", "spans": spans, "hook": hook, "index": index, "song_offset": off, "song_file": song,
            "beats": {"tempo": bt["tempo"], "cuts": bounds, "drop": bt["drop"]}, "audio_mode": "song_replace"}
