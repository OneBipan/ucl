"""YouTube adapter: single video or channel (@handle / channel url) via yt-dlp, with a watch-page fallback for what the
page gives without the player (title, heatmap, channel id) when yt-dlp hits the bot check.

  list_items: newest uploads of a channel (yt-dlp flat /videos; fallback RSS feed videos.xml?channel_id=, 15 newest),
              filtered by card source.filter (must 'GTA 6', not 'GTA 5', newer_than) -- see base.title_ok.
  heatmap:    yt-dlp 'heatmap' or the watch page's Most-replayed markers (works even when the player is bot-blocked).
  captions:   yt-dlp subtitles / automatic_captions (json3) -> timed words; needs the player (blocked IP = Unsupported).
  audio/span/proxy: yt-dlp formats (audio-only smallest; --download-sections for spans)."""
import json, os, re, urllib.request
from xml.etree import ElementTree as ET

from .base import Source, Item, Unsupported, title_ok, newer_ok, ffmpeg_audio, ffmpeg_proxy, ffmpeg_span
from . import ytdl

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36", "Accept-Language": "en",
      "Cookie": "CONSENT=YES+1"}
VID = re.compile(r"(?:v=|youtu\.be/|shorts/|live/)([A-Za-z0-9_-]{11})")


def parse_heat_markers(html):
    out = []
    for m in re.finditer(r'"startMillis":"?(\d+)"?,"durationMillis":"?(\d+)"?,"intensityScoreNormalized":([0-9.eE-]+)', html):
        a, d = int(m.group(1)) / 1000, int(m.group(2)) / 1000; out.append({"start_time": a, "end_time": a + d, "value": float(m.group(3))})
    if not out:
        for m in re.finditer(r'"timeRangeStartMillis":"?(\d+)"?,"markerDurationMillis":"?(\d+)"?,"heatMarkerIntensityScoreNormalized":([0-9.eE-]+)', html):
            a, d = int(m.group(1)) / 1000, int(m.group(2)) / 1000; out.append({"start_time": a, "end_time": a + d, "value": float(m.group(3))})
    seen, uniq = set(), []
    for h in out:                                   # the page repeats the marker list
        k = round(h["start_time"], 2)
        if k not in seen: seen.add(k); uniq.append(h)
    return sorted(uniq, key=lambda h: h["start_time"])


def parse_watch_page(html):
    """What a watch page gives without the player: title, channel id, date text, heatmap, length guess."""
    title = (re.findall(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', html) or [""])[0]
    try: title = json.loads(f'"{title}"')
    except Exception: pass
    hm = parse_heat_markers(html)
    ln = re.findall(r'"lengthSeconds":"(\d+)"', html)
    return {"title": title, "channel_id": (re.findall(r'"channelId":"(UC[\w-]{22})"', html) or [""])[0],
            "date_text": (re.findall(r'"dateText":\{"simpleText":"([^"]+)"', html) or [""])[0],
            "playability": (re.findall(r'"playabilityStatus":\{"status":"(\w+)"', html) or [""])[0],
            "heatmap": hm, "duration": float(ln[0]) if ln else (hm[-1]["end_time"] if hm else 0.0)}


def parse_rss(xml):
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    root = ET.fromstring(xml); out = []
    for e in root.findall("a:entry", ns):
        vid = e.find("yt:videoId", ns).text
        out.append(Item(id=vid, url=f"https://www.youtube.com/watch?v={vid}", title=e.find("a:title", ns).text or "",
                        published=(e.find("a:published", ns).text or "")[:19], platform="youtube"))
    return out


def json3_words(js):
    out = []
    for ev in (js or {}).get("events") or []:
        segs = ev.get("segs") or []; a = ev.get("tStartMs", 0) / 1000; d = ev.get("dDurationMs", 0) / 1000
        toks = [(a + sg["tOffsetMs"] / 1000 if "tOffsetMs" in sg else None, w) for sg in segs for w in (sg.get("utf8") or "").split()]
        for i, (t, w) in enumerate(toks):
            s = t if t is not None else a + d * i / max(1, len(toks))
            out.append({"w": w, "s": round(s, 3), "e": round(s + max(0.15, d / max(1, len(toks))), 3)})
    for i in range(len(out) - 1): out[i]["e"] = round(max(out[i]["s"] + 0.05, min(out[i]["e"], out[i + 1]["s"])), 3)
    return out


def get(url, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read().decode("utf-8", "replace")


class YouTube(Source):
    platform = "youtube"
    CAPS = {"meta": "yes (yt-dlp; watch-page fallback when bot-checked)", "list_items": "yes (yt-dlp flat; RSS fallback)",
            "fetch_heatmap": "yes (yt-dlp or watch page)", "fetch_captions": "needs player (bot check blocks it)",
            "fetch_audio": "needs player", "fetch_span": "needs player", "fetch_proxy": "needs player", "fetch_chat": "live replays only (yt-dlp live_chat)"}

    @classmethod
    def match(cls, url): return "youtube.com/" in url or "youtu.be/" in url

    def is_video(self): return VID.search(self.url) is not None

    def list_items(self, filt=None, limit=20):
        if self.is_video(): return super().list_items(filt, limit)
        base = self.url.rstrip("/")
        base = base if base.endswith("/videos") or base.endswith("/streams") else base + "/videos"
        items, why = [], None
        try:
            inf = ytdl.flat(base, limit)
            for e in inf.get("entries") or []:
                items.append(Item(id=e["id"], url=f"https://www.youtube.com/watch?v={e['id']}", title=e.get("title") or "", duration=float(e.get("duration") or 0),
                                  published=str(e.get("upload_date") or e.get("timestamp") or ""), platform="youtube"))
        except Unsupported as ex: why = str(ex)
        if not items:                                 # RSS feed: no bot check, 15 newest
            html = get(base); cid = (re.findall(r'"externalId":"(UC[\w-]{22})"', html) or re.findall(r'"channelId":"(UC[\w-]{22})"', html) or [""])[0]
            if not cid: raise Unsupported(f"channel id not found ({why})")
            items = parse_rss(get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
            self.list_via = "rss"
        else:
            self.list_via = "yt-dlp"
            if (filt or {}).get("newer_than") and not any(i.published for i in items):   # flat listing has no dates: RSS has the 15 newest
                try:
                    cid = inf.get("channel_id") or ""
                    dates = {r.id: r.published for r in parse_rss(get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))} if cid else {}
                    oldest = min(dates.values()) if dates else ""
                    for it in items:                  # not in the 15 newest -> older than the oldest of them
                        it.published = dates.get(it.id) or ("0000-00-00" if oldest and not newer_ok(oldest, filt) else "")
                    self.list_via = "yt-dlp + rss dates (older than the 15 newest: date unknown)"
                except Exception: pass
        return [it for it in items if title_ok(it.title, filt) and newer_ok(it.published, filt)][:limit]

    def meta(self):
        if self._meta: return self._meta
        m = VID.search(self.url)
        if not m: raise Unsupported("not a YouTube video url")
        vid = m.group(1); self._fmts, self._inf, self.player_block = [], {}, None
        try:
            self._inf = ytdl.info(f"https://www.youtube.com/watch?v={vid}"); self._fmts = self._inf.get("formats") or []
            self._meta = {"id": vid, "url": self.url, "title": self._inf.get("title", ""), "duration": float(self._inf.get("duration") or 0), "platform": "youtube",
                          "published": str(self._inf.get("upload_date") or ""), "channel": self._inf.get("channel_id"), "via": "yt-dlp"}
        except Unsupported as ex:
            self.player_block = str(ex)
            try: wp = parse_watch_page(get(f"https://www.youtube.com/watch?v={vid}"))
            except Exception as ex2:                  # 429 / network: keep going with what the caller can give (files)
                wp = {"title": "", "duration": 0.0, "date_text": "", "channel_id": "", "heatmap": [], "watch_error": f"{type(ex2).__name__}: {str(ex2)[:120]}"}
            self._wp = wp
            self._meta = {"id": vid, "url": self.url, "title": wp["title"], "duration": wp["duration"], "platform": "youtube",
                          "published": wp["date_text"], "channel": wp["channel_id"], "via": "watch page (player blocked)", "player_block": str(ex)[:200],
                          **({"watch_error": wp["watch_error"]} if "watch_error" in wp else {})}
        return self._meta

    def _need_player(self):
        self.meta()
        if not self._fmts: raise Unsupported(f"YouTube player blocked here: {self.player_block}")

    def fetch_heatmap(self):
        self.meta()
        hm = (self._inf or {}).get("heatmap") or []
        if not hm:
            wp = getattr(self, "_wp", None)
            if wp is None or "watch_error" in wp:
                try: wp = parse_watch_page(get(f"https://www.youtube.com/watch?v={self._meta['id']}"))
                except Exception as ex: raise Unsupported(f"watch page unavailable: {type(ex).__name__}: {str(ex)[:120]}") from ex
            hm = wp["heatmap"]
        if not hm: raise Unsupported("no Most replayed data (too few views, or not shown)")
        return hm

    def fetch_captions(self, lang="en"):
        self._need_player()
        for pool in (self._inf.get("subtitles") or {}, self._inf.get("automatic_captions") or {}):
            for lk in (lang, f"{lang}-orig", f"{lang}-US", f"{lang}-GB"):
                f = next((x for x in pool.get(lk) or [] if x.get("ext") == "json3"), None)
                if f: return json3_words(json.loads(get(f["url"], 60)))
        raise Unsupported(f"no {lang} captions")

    def fetch_audio(self, out, a=None, b=None, sr=16000):
        self._need_player(); f = ytdl.pick(self._fmts, "audio")
        return ffmpeg_audio(f["url"], out, a, b, sr, ytdl.headers(f))

    def fetch_proxy(self, out, height=144, fps=2, a=None, b=None):
        self._need_player(); f = ytdl.pick(self._fmts, "proxy", height=height)
        return ffmpeg_proxy(f["url"], out, height, fps, ytdl.headers(f), a, b)

    def fetch_span(self, a, b, out, height=720):
        self._need_player()
        return ytdl.section(self.url, a, b, out, f"bv*[height<={height}]+ba/b[height<={height}]/b")

    def fetch_chat(self):
        self._need_player()
        if not (self._inf.get("subtitles") or {}).get("live_chat"): raise Unsupported("no live chat replay (not a past live stream)")
        import tempfile, glob, yt_dlp
        d = tempfile.mkdtemp(dir=self.workdir)
        with yt_dlp.YoutubeDL(ytdl.opts({"writesubtitles": True, "subtitleslangs": ["live_chat"], "outtmpl": f"{d}/c"})) as y: y.download([self.url])
        out = []
        for fn in glob.glob(f"{d}/*.json"):
            for ln in open(fn, encoding="utf-8"):
                try:
                    a = json.loads(ln)["replayChatItemAction"]; t = int(a["videoOffsetTimeMsec"]) / 1000
                    for it in a["actions"]:
                        r = it.get("addChatItemAction", {}).get("item", {}).get("liveChatTextMessageRenderer")
                        if r: out.append([t, (r.get("authorName") or {}).get("simpleText", "?"),
                                          "".join(x.get("text", ":" + x.get("emoji", {}).get("emojiId", "e") + ":") for x in r["message"]["runs"])])
                except Exception: continue
        return sorted(out)
