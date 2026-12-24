"""Collect moment inputs for one source WITHOUT downloading its video (runner only: network, yt_dlp, curl_cffi, ffmpeg).

collect(url, out_dir, msp, dur) writes, for each switched-on signal that the platform offers (bulk/moments SIGNALS):
  info.json        slim yt-dlp metadata: duration, platform, heatmap, chapters, description, comments [{text, like_count}]
  captions.json3   platform captions (YouTube; transcript_keywords)
  chat.json        [[t, text]] chat replay (bulk.signals.chat_for: Kick / YouTube / Twitch)
  clip_spans.json  [[start, end, views]] viewer clips (bulk.signals twitch_clips / kick_clips)
  audio_db.json    per-second dBFS of an AUDIO-ONLY stream (audio_energy, off by default; refuses a video stream unless
                   allow_video_fallback)
  collect.json     per input: ok / skipped / failed with the reason, counts and seconds; never a url, a text or a key.
Every step is independent: one failing input is recorded and the others still run. Untested on a real source as of
2026-12-24 (pure parsers are tested offline: bulk/tests/test_moments.py)."""
import array, json, math, os, subprocess, time, urllib.request

from ..util import platform_of, dump_json
from .. import signals as SG

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36", "Accept-Language": "en"}


def pcm_db(raw, sr=8000):
    """Signed 16-bit mono PCM bytes -> per-second RMS dBFS (silence -> -90)."""
    a = array.array("h"); a.frombytes(raw[:len(raw) // 2 * 2]); out = []
    for i in range(0, len(a), sr):
        ch = a[i:i + sr]
        if not ch: break
        rms = math.sqrt(sum(x * x for x in ch) / len(ch)) / 32768.0
        out.append(round(20 * math.log10(rms), 2) if rms > 1e-9 else -90.0)
    return out


def pick_audio_format(formats, max_abr, allow_video=False):
    """yt-dlp formats -> the smallest audio-only format (abr <= max_abr preferred), or a video one only when allowed."""
    aud = [f for f in formats or [] if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none") and f.get("url")]
    if aud:
        under = [f for f in aud if (f.get("abr") or 0) and f["abr"] <= max_abr]
        return min(under or aud, key=lambda f: f.get("abr") or f.get("tbr") or 1e9), "audio-only"
    if allow_video:
        av = [f for f in formats or [] if f.get("acodec") not in (None, "none") and f.get("url")]
        if av: return min(av, key=lambda f: f.get("tbr") or 1e9), "video+audio (allow_video_fallback)"
    return None, "no audio-only format (allow_video_fallback is false)"


def _info(url, comments, max_comments):
    import yt_dlp
    o = {"skip_download": True, "quiet": True, "no_warnings": True}
    if comments:
        o["getcomments"] = True
        o["extractor_args"] = {"youtube": {"max_comments": [str(max_comments), str(max_comments), "0", "0"], "comment_sort": ["top"]}}
    with yt_dlp.YoutubeDL(o) as y: return y.extract_info(url, download=False)


def collect(url, out_dir, msp, dur=None):
    os.makedirs(out_dir, exist_ok=True)
    sig = msp.get("signals") or {}; on = lambda k: bool((sig.get(k) or {}).get("enabled")) and float((sig.get(k) or {}).get("weight", 0)) > 0
    plat = platform_of(url); rep = {"platform": plat, "inputs": {}}
    def step(name, fn):
        t = time.time()
        try: r = fn() or {}; r.setdefault("status", "ok")
        except Exception as ex: r = {"status": "failed", "why": f"{type(ex).__name__}: {str(ex)[:160]}"}
        r["secs"] = round(time.time() - t, 1); rep["inputs"][name] = r
    info = {}
    def meta():
        nonlocal info, dur
        want_c = on("comment_timestamps") and plat == "youtube"
        full = _info(url, want_c, int((sig.get("comment_timestamps") or {}).get("max_comments", 400)))
        dur = float(dur or full.get("duration") or 0)
        info = {"duration": dur, "platform": plat, "heatmap": full.get("heatmap") or [], "chapters": full.get("chapters") or [],
                "description": full.get("description") or "",
                "comments": [{"text": c.get("text", ""), "like_count": c.get("like_count") or 0} for c in (full.get("comments") or [])]}
        if on("youtube_heatmap") and plat == "youtube" and not info["heatmap"]:
            try:
                rq = urllib.request.Request(url, headers=dict(UA, Cookie="CONSENT=YES+1"))
                info["heatmap"] = SG.parse_heat_markers(urllib.request.urlopen(rq, timeout=30).read().decode("utf-8", "replace"))
            except Exception: pass
        info["_formats"] = full.get("formats") or []; info["_subs"] = {"subtitles": full.get("subtitles") or {}, "auto": full.get("automatic_captions") or {}}
        return {"duration": dur, "heat_segments": len(info["heatmap"]), "chapters": len(info["chapters"]), "comments": len(info["comments"])}
    step("metadata", meta)
    if on("transcript_keywords"):
        def caps():
            lang = (sig.get("transcript_keywords") or {}).get("lang", "en"); subs = info.get("_subs") or {}
            for pool in (subs.get("subtitles") or {}, subs.get("auto") or {}):
                for lk in (lang, f"{lang}-orig", f"{lang}-US", f"{lang}-GB"):
                    f = next((x for x in pool.get(lk) or [] if x.get("ext") == "json3"), None)
                    if f:
                        data = urllib.request.urlopen(urllib.request.Request(f["url"], headers=UA), timeout=60).read()
                        open(os.path.join(out_dir, "captions.json3"), "wb").write(data)
                        return {"lang": lk, "kind": "manual" if pool is subs.get("subtitles") else "auto", "bytes": len(data)}
            return {"status": "skipped", "why": f"no {lang} json3 captions on the platform"}
        step("captions", caps)
    if on("chat_velocity") and dur:
        def chat():
            msgs, inf = SG.chat_for(url, dur); dump_json([[round(t, 2), x] for t, x in msgs], os.path.join(out_dir, "chat.json"), indent=None)
            return {"messages": len(msgs), "platform": inf.get("platform"), "complete": inf.get("complete", True)}
        step("chat", chat)
    if on("viewer_clips") and plat in ("twitch", "kick") and dur:
        def clips():
            spans, inf = (SG.twitch_clips if plat == "twitch" else SG.kick_clips)(url, dur)
            dump_json([list(x) for x in spans], os.path.join(out_dir, "clip_spans.json"), indent=None)
            return {"clips": len(spans), "timing": inf.get("timing", "exact")}
        step("viewer_clips", clips)
    if on("audio_energy") and dur:
        def audio():
            c = sig.get("audio_energy") or {}
            f, how = pick_audio_format(info.get("_formats"), float(c.get("max_abr_kbps", 64)), bool(c.get("allow_video_fallback")))
            if not f: return {"status": "skipped", "why": how}
            hdr = "".join(f"{k}: {v}\r\n" for k, v in (f.get("http_headers") or {}).items())
            cmd = ["ffmpeg", "-v", "error"] + (["-headers", hdr] if hdr else []) + ["-i", f["url"], "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]
            raw = subprocess.run(cmd, capture_output=True, timeout=1800).stdout
            db = pcm_db(raw); dump_json(db, os.path.join(out_dir, "audio_db.json"), indent=None)
            return {"seconds": len(db), "format": how, "abr": f.get("abr")}
        step("audio", audio)
    info.pop("_formats", None); info.pop("_subs", None)
    dump_json(info, os.path.join(out_dir, "info.json"))
    dump_json(rep, os.path.join(out_dir, "collect.json"))
    return rep
