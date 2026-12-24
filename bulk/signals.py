#!/usr/bin/env python3
"""Per-second discovery signals for a whole source (runner only; numpy + ffmpeg + optional curl_cffi / yt_dlp).

  audio  (from a low-res proxy of the full source, 8 kHz mono):  audio_db  per-second RMS dBFS
                                                                   shout     share of 50 ms frames >= p97 + 3 dB
                                                                   laugh     laughter-like bursts (heuristic: periodic 4-8 Hz
                                                                             energy pulses on loud voiced audio); labelled heuristic
  visual (2 fps, 64x36 gray):                                      motion    mean abs frame difference
                                                                   scene     histogram change (cuts, scene switches, pop-ups)
  chat   (replay, when the platform offers it):                    chat_msgs messages per second
                                                                   chat_spam share of repeated messages in a 5 s window
                                                                   chat_emote share of emote-only messages
  audience (what viewers themselves chose; the strongest proof a moment is wanted):
                                                                   replay    YouTube 'Most replayed' heat (0-1 per second)
                                                                   viewer_clips  clips viewers cut from this VOD, per second
                                                                             covered, weighted log10(1 + views) (Twitch, Kick)
                                                                   clip_spans the viewer clips themselves [start, end, views]:
                                                                             discovery uses their edges as start/end evidence
Chat replay sources: Kick (web.kick.com chat history, 5 s pages), Twitch (engine chat.fetch), YouTube (yt-dlp live_chat).
A missing source is recorded in "sources" with its reason; discovery runs on whatever exists.

usage: python -m bulk.signals <media_or_-> <source_url> <dur_s> <out.json> [--chat-only] [--no-chat]
"""
import json, math, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor


def audio_series(path, dur):
    import numpy as np
    sr = 8000; n = int(math.ceil(dur)) + 1; fr = sr // 20          # 50 ms frames
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], stdout=subprocess.PIPE)
    db = []
    while True:
        b = p.stdout.read(sr * 2 * 60)
        if not b: break
        x = np.frombuffer(b[: len(b) // (fr * 2) * fr * 2], np.int16).astype(np.float32) / 32768
        x = x.reshape(-1, fr); db += list(20 * np.log10(np.sqrt((x ** 2).mean(1)) + 1e-6))
    p.wait()
    e = np.array(db or [-90.0]); thr = max(np.percentile(e, 97), np.median(e) + 12) if len(e) > 100 else 0
    A, Sh, La = [0.0] * n, [0.0] * n, [0.0] * n
    for s in range(min(n, len(e) // 20 + 1)):
        seg = e[s * 20:(s + 1) * 20]
        if not len(seg): continue
        A[s] = float(10 * np.log10(np.mean(10 ** (seg / 10)) + 1e-12)); Sh[s] = float((seg >= thr).mean())
        w = e[max(0, s * 20 - 10):(s + 1) * 20 + 10]
        if len(w) >= 24 and w.mean() > np.median(e) + 6:
            v = w - w.mean(); ac = np.correlate(v, v, "full")[len(v) - 1:]; ac = ac / (ac[0] + 1e-9)
            La[s] = float(max(0.0, ac[3:6].max()))               # lag 150-250 ms = 4-7 pulses per second
    return {"audio_db": A, "shout": Sh, "laugh": La}


TAG_SETS = {"laugh": ("Laughter", "Giggle", "Belly laugh", "Chuckle, chortle", "Snicker", "Baby laughter"),
            "shout_tag": ("Shout", "Yell", "Screaming", "Children shouting"),
            "cheer": ("Cheering", "Applause", "Crowd")}
CED_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/sherpa-onnx-ced-tiny-audio-tagging-2024-04-19.tar.bz2"
CED_SHA256 = "84baf315b57d61aa69480c4fee878dab54cbc7be3e877db334e65d8b087e23c3"


def tag_series(path, dur, model_dir, win=2.0):
    """CED-tiny (AudioSet, int8 ONNX via sherpa-onnx, CPU ~8 ms per 2 s window): per-second probability of laughter,
    shouting and cheering (max over the 2 s windows that cover the second)."""
    import numpy as np, sherpa_onnx as so
    T = so.AudioTagging(so.AudioTaggingConfig(model=so.AudioTaggingModelConfig(ced=os.path.join(model_dir, "model.int8.onnx"), num_threads=2),
                                              labels=os.path.join(model_dir, "class_labels_indices.csv"), top_k=60))
    sr = 16000; n = int(math.ceil(dur)) + 1; step = int(sr * win)
    out = {k: [0.0] * n for k in TAG_SETS}
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], stdout=subprocess.PIPE)
    k = 0
    while True:
        b = p.stdout.read(step * 2)
        if len(b) < sr: break
        x = np.frombuffer(b[: len(b) // 2 * 2], np.int16).astype(np.float32) / 32768
        st = T.create_stream(); st.accept_waveform(sr, x); ev = {e.name: e.prob for e in T.compute(st)}
        for key, names in TAG_SETS.items():
            v = max((ev.get(nm, 0.0) for nm in names), default=0.0)
            for t in range(int(k * win), min(n, int((k + 1) * win))): out[key][t] = max(out[key][t], float(v))
        k += 1
    p.wait()
    return out


def visual_series(path, dur):
    import numpy as np
    n = int(math.ceil(dur)) + 1; W, H = 64, 36
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf", f"fps=2,scale={W}:{H},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True).stdout
    f = np.frombuffer(raw[: len(raw) // (W * H) * W * H], np.uint8).reshape(-1, H, W).astype(np.int16)
    M, S = [0.0] * n, [0.0] * n
    for i in range(1, len(f)):
        t = int(i / 2)
        if t >= n: break
        d = float(np.abs(f[i] - f[i - 1]).mean())
        h1 = np.histogram(f[i], 16, (0, 256))[0]; h0 = np.histogram(f[i - 1], 16, (0, 256))[0]
        sc = float(np.abs(h1 - h0).sum() / (2 * W * H))
        M[t] = max(M[t], d); S[t] = max(S[t], sc)
    return {"motion": M, "scene": S}


EMOTE = re.compile(r"\[emote:\d+:[^\]]*\]")


def chat_series(msgs, dur):
    """msgs: [(t_seconds, text)] -> per-second msgs, spam, emote share."""
    n = int(math.ceil(dur)) + 1; C, Sp, Em = [0.0] * n, [0.0] * n, [0.0] * n
    by = [[] for _ in range(n)]
    for t, txt in msgs:
        if 0 <= t < n: by[int(t)].append(txt)
    for s in range(n):
        C[s] = float(len(by[s]))
        win = [x for k in range(max(0, s - 2), min(n, s + 3)) for x in by[k]]
        if len(win) >= 3:
            norm = [re.sub(r"\W+", "", EMOTE.sub(lambda m: m.group(0).split(":")[-1], x.lower()))[:24] for x in win]
            top = max(norm.count(x) for x in set(norm)); Sp[s] = top / len(win)
            Em[s] = sum(1 for x in win if not EMOTE.sub("", x).strip()) / len(win)
    return {"chat_msgs": C, "chat_spam": Sp, "chat_emote": Em}


def _iso(s):
    from datetime import datetime, timezone
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def kick_chat(url, dur, budget_s=420, workers=8):
    from curl_cffi import requests as R
    m = re.search(r"kick\.com/([^/]+)/videos/([0-9a-f-]+)", url)
    if not m: raise ValueError("not a kick VOD url")
    slug, uuid = m.groups(); s = R.Session(impersonate="chrome")
    cid = s.get(f"https://kick.com/api/v2/channels/{slug}", timeout=30).json()["id"]
    vids = s.get(f"https://web.kick.com/api/v1/channels/{cid}/videos", timeout=30).json().get("data", [])
    v = next((x for x in vids if x.get("id") == uuid), None)
    if not v: raise RuntimeError("VOD not in the channel's recent video list")
    t0 = _iso(v["start_time"]); from datetime import timedelta
    out, errs, t_start = [], [0], time.time()

    def page(k):
        if time.time() - t_start > budget_s: return []
        st = (t0 + timedelta(seconds=5 * k)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        for a in range(4):
            try:
                r = R.get(f"https://web.kick.com/api/v1/chat/{cid}/history", params={"start_time": st}, impersonate="chrome", timeout=20)
                if r.status_code == 429: time.sleep(2 + 2 * a); continue
                return kick_chat_messages(r.json(), t0)
            except Exception: time.sleep(1 + a)
        errs[0] += 1; return []
    with ThreadPoolExecutor(workers) as ex:
        for ms in ex.map(page, range(int(dur // 5) + 1)): out += ms
    seen = {}; [seen.setdefault((round(t, 2), x), (t, x)) for t, x in out]
    return sorted(seen.values()), {"platform": "kick", "pages": int(dur // 5) + 1, "failed_pages": errs[0], "messages": len(seen),
                                   "complete": errs[0] == 0 and time.time() - t_start <= budget_s}


def kick_chat_messages(js, t0):
    """One Kick chat-history page (web.kick.com /api/v1/chat/<cid>/history JSON) -> [(t_s from VOD start, text)]."""
    ms = (js.get("data") or {}).get("messages") or []
    return [((_iso(x["created_at"]) - t0).total_seconds(), x.get("content") or "") for x in ms]


def youtube_chat_lines(lines):
    """yt-dlp live_chat.json lines (one replayChatItemAction per line) -> [(t_s, text)]; emoji as :id:."""
    out = []
    for ln in lines:
        try:
            a = json.loads(ln)["replayChatItemAction"]; t = int(a["videoOffsetTimeMsec"]) / 1000
            for it in a["actions"]:
                r = it.get("addChatItemAction", {}).get("item", {}).get("liveChatTextMessageRenderer")
                if r: out.append((t, "".join(x.get("text", ":" + x.get("emoji", {}).get("emojiId", "e") + ":") for x in r["message"]["runs"])))
        except Exception: continue
    return out


def youtube_chat(url, dur):
    import yt_dlp, tempfile, glob
    d = tempfile.mkdtemp()
    with yt_dlp.YoutubeDL({"skip_download": True, "writesubtitles": True, "subtitleslangs": ["live_chat"], "outtmpl": f"{d}/c", "quiet": True}) as y:
        y.download([url])
    out = []
    for f in glob.glob(f"{d}/*.json"):
        with open(f) as fh: out += youtube_chat_lines(fh)
    return out, {"platform": "youtube", "messages": len(out)}


def chat_for(url, dur):
    if "kick.com/" in url: return kick_chat(url, dur)
    if "youtube.com/" in url or "youtu.be/" in url: return youtube_chat(url, dur)
    if "twitch.tv/videos/" in url:
        import chat as TC          # engine module (Twitch GQL replay)
        vod = re.search(r"videos/(\d+)", url).group(1)
        ms = TC.fetch(vod, 0, int(dur)); return [(m["t"], m.get("text", m.get("msg", ""))) for m in ms], {"platform": "twitch", "messages": len(ms)}
    raise ValueError("no chat replay source for this platform")


TWITCH_GQL, TWITCH_CID = "https://gql.twitch.tv/gql", "kimne78kx3ncx6brgo4mv6wki5h1ko"     # public web client id


def spans_series(spans, dur):
    """[(start, end, views)] -> per-second weight log10(1 + views) summed over the clips covering that second."""
    n = int(math.ceil(dur)) + 1; S = [0.0] * n
    for a, b, v in spans:
        for t in range(max(0, int(a)), min(n, int(math.ceil(b)))): S[t] += math.log10(1 + max(0, v))
    return S


def youtube_replayed(url, dur):
    """yt-dlp 'heatmap' (YouTube Most replayed): [{start_time, end_time, value 0-1}] -> per-second replay heat."""
    hm, how = [], "yt-dlp heatmap"
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"skip_download": True, "quiet": True}) as y: hm = y.extract_info(url, download=False).get("heatmap") or []
    except Exception as ex: how = f"yt-dlp failed ({type(ex).__name__}); watch-page markers"
    if not hm:
        import urllib.request
        rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36", "Accept-Language": "en",
                                                  "Cookie": "CONSENT=YES+1"})
        hm = parse_heat_markers(urllib.request.urlopen(rq, timeout=30).read().decode("utf-8", "replace")); how = "watch-page markers"
    if not hm: raise RuntimeError("no Most replayed data for this video (too few views or not shown)")
    n = int(math.ceil(dur)) + 1; S = [0.0] * n
    for h in hm:
        for t in range(max(0, int(h["start_time"])), min(n, int(math.ceil(h["end_time"])))): S[t] = max(S[t], float(h["value"]))
    return S, {"platform": "youtube", "heat_segments": len(hm), "via": how}


def parse_heat_markers(html):
    """Most replayed markers from a watch page (both page formats) -> [{start_time, end_time, value}]."""
    out = []
    for m in re.finditer(r'"startMillis":"?(\d+)"?,"durationMillis":"?(\d+)"?,"intensityScoreNormalized":([0-9.eE-]+)', html):
        a, d, v = int(m.group(1)) / 1000, int(m.group(2)) / 1000, float(m.group(3)); out.append({"start_time": a, "end_time": a + d, "value": v})
    if not out:
        for m in re.finditer(r'"timeRangeStartMillis":"?(\d+)"?,"markerDurationMillis":"?(\d+)"?,"heatMarkerIntensityScoreNormalized":([0-9.eE-]+)', html):
            a, d, v = int(m.group(1)) / 1000, int(m.group(2)) / 1000, float(m.group(3)); out.append({"start_time": a, "end_time": a + d, "value": v})
    return out


def twitch_clips(url, dur, pages=10):
    """Viewer clips of one Twitch VOD (GQL user clips, newest month + all time, matched by video id)."""
    import urllib.request
    vod = re.search(r"videos/(\d+)", url).group(1)
    def gql(q):
        rq = urllib.request.Request(TWITCH_GQL, json.dumps({"query": q}).encode(), {"Client-Id": TWITCH_CID, "Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(rq, timeout=30))["data"]
    login = gql(f'query{{video(id:"{vod}"){{owner{{login}}}}}}')["video"]["owner"]["login"]
    spans, seen = [], set()
    for period in ("LAST_DAY", "LAST_WEEK", "LAST_MONTH", "ALL_TIME"):
        cur = None
        for _ in range(pages):
            after = f',after:"{cur}"' if cur else ""
            d = gql(f'query{{user(login:"{login}"){{clips(first:100{after},criteria:{{period:{period},sort:VIEWS_DESC}}){{edges{{cursor node{{slug viewCount durationSeconds videoOffsetSeconds video{{id}}}}}} pageInfo{{hasNextPage}}}}}}}}')
            c = (d.get("user") or {}).get("clips")
            if not c: break
            spans += twitch_clip_spans(c["edges"], vod, seen)
            cur = c["edges"][-1]["cursor"] if c["edges"] else None
            if not cur or not c["pageInfo"]["hasNextPage"]: break          # Twitch often gives no cursor: one page
    return spans, {"platform": "twitch", "clips": len(spans)}


def twitch_clip_spans(edges, vod, seen=None):
    """Twitch GQL clip edges -> [(start, end, views)] of the clips cut from VOD `vod` (slugs in `seen` skipped, added)."""
    seen = set() if seen is None else seen; out = []
    for e in edges:
        nd = e["node"]
        if (nd.get("video") or {}).get("id") == vod and nd["slug"] not in seen and nd.get("videoOffsetSeconds") is not None:
            seen.add(nd["slug"]); a = float(nd["videoOffsetSeconds"]); out.append((a, a + float(nd["durationSeconds"]), int(nd["viewCount"])))
    return out


def kick_clip_spans(clips, t0, dur):
    """Kick clip list page -> ([(start, end, views)], stop): a clip ends when it is created, so start = created_at - VOD start
    - duration (approximate). stop = a clip older than the VOD was seen (the list is newest first)."""
    out, stop = [], False
    for c in clips or []:
        off = (_iso(c["created_at"]) - t0).total_seconds()
        if off < 0: stop = True; continue
        if off <= dur + 120: out.append((max(0.0, off - float(c.get("duration") or 30)), min(dur, off), int(c.get("views") or c.get("view_count") or 0)))
    return out, stop


def kick_clips(url, dur, pages=20):
    """Viewer clips made during one Kick VOD: newest-first clip list, kept when created inside the VOD's time; a clip ends
    when it is created, so start = created_at - VOD start - duration (approximate to a few seconds)."""
    from curl_cffi import requests as R
    slug, uuid = re.search(r"kick\.com/([^/]+)/videos/([0-9a-f-]+)", url).groups(); s = R.Session(impersonate="chrome")
    cid = s.get(f"https://kick.com/api/v2/channels/{slug}", timeout=30).json()["id"]
    v = next(x for x in s.get(f"https://web.kick.com/api/v1/channels/{cid}/videos", timeout=30).json().get("data", []) if x.get("id") == uuid)
    t0 = _iso(v["start_time"]); spans, cur = [], None
    for _ in range(pages):
        r = s.get(f"https://kick.com/api/v2/channels/{slug}/clips", params={"sort": "date", "time": "all", **({"cursor": cur} if cur else {})}, timeout=30).json()
        got, stop = kick_clip_spans(r.get("clips"), t0, dur); spans += got
        cur = r.get("nextCursor")
        if stop or not cur: break
    return spans, {"platform": "kick", "clips": len(spans), "timing": "approximate (created_at - duration)"}


def audience_for(url, dur):
    """-> (series dict, info). Never raises for a platform without the data; the reason is in info."""
    if "youtube.com/" in url or "youtu.be/" in url:
        S, info = youtube_replayed(url, dur); return {"replay": S}, info
    if "twitch.tv/videos/" in url: spans, info = twitch_clips(url, dur)
    elif "kick.com/" in url: spans, info = kick_clips(url, dur)
    else: raise ValueError("no audience data source for this platform")
    return {"viewer_clips": spans_series(spans, dur), "clip_spans": [list(x) for x in spans]}, info


def main(a):
    media, url, dur, out = a[0], a[1], float(a[2]), a[3]
    res = {"version": "ucl-signals-1", "dur": dur, "series": {}, "sources": {}, "timing_s": {}}
    if media != "-" and "--chat-only" not in a:
        for name, fn in (("audio", audio_series), ("visual", visual_series)):
            t = time.time()
            try: res["series"].update(fn(media, dur)); res["sources"][name] = "proxy media"
            except Exception as ex: res["sources"][name] = f"unavailable: {type(ex).__name__}: {str(ex)[:120]}"
            res["timing_s"][name] = round(time.time() - t, 1)
        res["sources"]["laugh"] = "heuristic (periodic energy bursts), not a trained laughter model"
        md = os.environ.get("UCL_CED_DIR")
        t = time.time()
        if md and os.path.exists(os.path.join(md, "model.int8.onnx")):
            try:
                res["series"].update(tag_series(media, dur, md))
                res["sources"]["audio_tags"] = "CED-tiny int8 (sherpa-onnx, AudioSet): laugh, shout_tag, cheer"
                res["sources"]["laugh"] = "CED-tiny laughter tags (replaces the heuristic)"
            except Exception as ex: res["sources"]["audio_tags"] = f"unavailable: {type(ex).__name__}: {str(ex)[:160]}"
        else: res["sources"]["audio_tags"] = "unavailable: UCL_CED_DIR not set / model missing"
        res["timing_s"]["audio_tags"] = round(time.time() - t, 1)
    if "--no-chat" not in a:
        t = time.time()
        try:
            msgs, info = chat_for(url, dur); res["series"].update(chat_series(msgs, dur)); res["sources"]["chat"] = info
        except Exception as ex: res["sources"]["chat"] = f"unavailable: {type(ex).__name__}: {str(ex)[:160]}"
        res["timing_s"]["chat"] = round(time.time() - t, 1)
    if "--no-audience" not in a:
        t = time.time()
        try:
            ser, info = audience_for(url, dur); res["series"].update(ser); res["sources"]["audience"] = info
        except Exception as ex: res["sources"]["audience"] = f"unavailable: {type(ex).__name__}: {str(ex)[:160]}"
        res["timing_s"]["audience"] = round(time.time() - t, 1)
    json.dump(res, open(out, "w"))
    print(json.dumps({"sources": res["sources"], "timing_s": res["timing_s"], "series": sorted(res["series"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
