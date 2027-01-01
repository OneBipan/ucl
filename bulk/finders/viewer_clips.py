"""viewer_clips: where viewers pressed "clip" on this VOD -- a free, direct audience label. HTTP only (~1 s per VOD).

  Twitch: public GQL (gql.twitch.tv) with the Twitch web app's public client id (not a secret; the same id the website
          sends), `video(id){clips{videoOffsetSeconds durationSeconds viewCount}}`, paged. videoOffsetSeconds is the
          clip's START on the VOD.
  Kick:   kick.com/api/v2/channels/<slug>/clips (sorted by date, first pages only: later paging was unreliable in our
          round-3 test). A clip belongs to this VOD when its livestream id matches the source's, else when it was
          created inside [VOD start, VOD end]; the clip ENDS at created_at (Kick clips the last N seconds), so
          start = created_at - VOD start - duration (vod_starts_at wins when the API gives it).
Approach from SuperSonicHub1/clip-origins (Unlicense) and our round-3 probe; own code. Each clip overlapping the range is
one candidate (peak = clip middle, span = the clip); score grows with log10(views) (a clip 1 person watched scores
~0.45, one with 1,000 views ~0.85). Opt-in (card lists viewer_clips). No clips, another platform, or any HTTP error ->
skipped with a reason, never a failure. cfg: min_views (default 1), max_clips (300), timeout_s (15)."""
import datetime as dt
import json
import math
import urllib.request

from .common import cand

CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"     # Twitch web app's public client id (shipped in twitch.tv's own JS)
GQL = '''query($id:ID!,$after:Cursor){video(id:$id){lengthSeconds clips(first:100, after:$after){edges{cursor node{id title videoOffsetSeconds durationSeconds viewCount}} pageInfo{hasNextPage}}}}'''
DEFAULT = {"min_views": 1, "max_clips": 300, "timeout_s": 15, "kick_pages": 5}
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


def _post(url, body, headers, timeout):
    r = urllib.request.Request(url, json.dumps(body).encode(), dict(headers, **{"Content-Type": "application/json"}))
    return json.load(urllib.request.urlopen(r, timeout=timeout))


def _get(url, timeout):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=dict(UA, Accept="application/json")), timeout=timeout))


def twitch_clips(vid, c, post=_post):
    """-> [{start, dur, views, id, title}] (start = seconds on the VOD)."""
    out, after = [], None
    for _ in range(max(1, c["max_clips"] // 100 + 1)):
        d = post("https://gql.twitch.tv/gql", {"query": GQL, "variables": {"id": str(vid), "after": after}}, {"Client-ID": CLIENT_ID}, c["timeout_s"])
        if d.get("errors"): raise RuntimeError(str(d["errors"])[:200])
        v = (d.get("data") or {}).get("video")
        if not v: break
        cl = v["clips"]; edges = cl.get("edges") or []
        for e in edges:
            n = e["node"]
            if n.get("videoOffsetSeconds") is None: continue
            out.append({"start": float(n["videoOffsetSeconds"]), "dur": float(n.get("durationSeconds") or 30), "views": int(n.get("viewCount") or 0),
                        "id": n.get("id"), "title": n.get("title") or ""})
        if not cl.get("pageInfo", {}).get("hasNextPage") or not edges or len(out) >= c["max_clips"]: break
        after = edges[-1].get("cursor")
    return out


def _iso(s):
    return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def kick_clips(slug, start_epoch, dur, c, get=_get, livestream_id=None):
    out, cursor = [], None
    for _ in range(c["kick_pages"]):
        d = get(f"https://kick.com/api/v2/channels/{slug}/clips?sort=date&time=all" + (f"&cursor={cursor}" if cursor else ""), c["timeout_s"])
        clips = d.get("clips") or []
        for x in clips:
            try: t = _iso(x["created_at"])
            except Exception: continue
            dd = float(x.get("duration") or 30)
            mine = (livestream_id and str(x.get("livestream_id")) == str(livestream_id)) or (start_epoch <= t <= start_epoch + dur + 60)
            if not mine: continue
            st = float(x["vod_starts_at"]) if x.get("vod_starts_at") not in (None, "") else t - start_epoch - dd
            out.append({"start": st, "dur": dd, "views": int(x.get("views") or x.get("view_count") or 0), "id": x.get("id"), "title": x.get("title") or ""})
        cursor = d.get("nextCursor")
        if not cursor or not clips: break
        try:
            if _iso(clips[-1]["created_at"]) < start_epoch - 3600: break          # sorted newest first: past this VOD
        except Exception: pass
    return out


def score_of(views):
    return float(min(1.0, 0.45 + 0.13 * math.log10(max(1, views))))


def run(ctx, cfg=None, fetch=None):
    c = dict(DEFAULT, **(cfg or {})); m = ctx.meta or {}; plat = m.get("platform")
    try:
        if fetch: clips = fetch(m, c)
        elif plat == "twitch": clips = twitch_clips(m.get("id"), c)
        elif plat == "kick":
            se = m.get("start_epoch")
            if not se: return {"candidates": [], "series": {}, "info": {"skipped": "kick: no VOD start time in the source meta"}}
            clips = kick_clips(m.get("channel"), float(se), ctx.total or ctx.t1, c, livestream_id=m.get("livestream_id"))
        else: return {"candidates": [], "series": {}, "info": {"skipped": f"no viewer clips on platform {plat or 'file'}"}}
    except Exception as ex:
        return {"candidates": [], "series": {}, "info": {"skipped": f"viewer clips unavailable: {type(ex).__name__}: {str(ex)[:160]}"}}
    inside = [x for x in clips if x["views"] >= c["min_views"] and x["start"] < ctx.t1 and x["start"] + x["dur"] > ctx.t0]
    if not inside: return {"candidates": [], "series": {}, "info": {"skipped": f"no viewer clips in range ({len(clips)} on the VOD)", "clips_on_vod": len(clips)}}
    out = []
    for x in inside:
        a, b = max(ctx.t0, x["start"]), min(ctx.t1, x["start"] + x["dur"])
        out.append(cand("viewer_clips", "viewer_clip", (a + b) / 2, score_of(x["views"]), a, b,
                        why=f"viewers clipped this ({x['views']} views): {x['title'][:60]}", viewer_views=float(x["views"]), viewer_clip_id=str(x.get("id"))))
    return {"candidates": out, "series": {}, "info": {"clips_on_vod": len(clips), "clips_in_range": len(inside)}}
