"""Twitch VOD adapter: metadata + HLS formats via yt-dlp (incl. Twitch's own 'Audio_Only' rendition, so audio needs no
video bytes), spans by HLS seek, chat replay via TwitchDownloaderCLI (MIT, lay295/TwitchDownloader; yt-dlp dropped Twitch
rechat). Channel listing: Twitch public GQL (web client id), newest archives first.
TwitchDownloaderCLI path: $UCL_TWITCHDL or `TwitchDownloaderCLI` on PATH."""
import json, os, re, shutil, subprocess, time, urllib.request

from .base import Source, Item, Unsupported, title_ok, newer_ok, ffmpeg_span, ffmpeg_audio, ffmpeg_proxy, hls_or_direct, run
from . import ytdl

VOD = re.compile(r"twitch\.tv/videos/(\d+)")
GQL, CID = "https://gql.twitch.tv/gql", "kimne78kx3ncx6brgo4mv6wki5h1ko"


def gql(q):
    rq = urllib.request.Request(GQL, json.dumps({"query": q}).encode(), {"Client-Id": CID, "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(rq, timeout=30))["data"]


def chat_json(js):
    """TwitchDownloader chat JSON -> [(t, user, text)]."""
    out = []
    for c in (js or {}).get("comments") or []:
        u = (c.get("commenter") or {}); msg = c.get("message") or {}
        txt = msg.get("body") or "".join(f.get("text", "") for f in msg.get("fragments") or [])
        out.append([float(c.get("content_offset_seconds") or 0), str(u.get("name") or u.get("_id") or "?"), txt])
    return sorted(out)


class TwitchVOD(Source):
    platform = "twitch"
    CAPS = {"meta": "yes", "list_items": "yes (channel url, GQL)", "fetch_span": "yes (HLS seek)", "fetch_audio": "yes (Audio_Only rendition)",
            "fetch_proxy": "yes (160p rendition)", "fetch_chat": "yes (TwitchDownloaderCLI)", "fetch_heatmap": "no (viewer clips: bulk.signals.twitch_clips)",
            "fetch_captions": "no"}

    @classmethod
    def match(cls, url): return "twitch.tv/" in url

    def list_items(self, filt=None, limit=20):
        if VOD.search(self.url): return super().list_items(filt, limit)
        login = re.search(r"twitch\.tv/([A-Za-z0-9_]+)", self.url).group(1)
        d = gql(f'query{{user(login:"{login}"){{videos(first:{min(100, limit * 3)},type:ARCHIVE,sort:TIME){{edges{{node{{id title lengthSeconds createdAt}}}}}}}}}}')
        out = []
        for e in ((d.get("user") or {}).get("videos") or {}).get("edges") or []:
            n = e["node"]; it = Item(id=n["id"], url=f"https://www.twitch.tv/videos/{n['id']}", title=n.get("title") or "", duration=float(n.get("lengthSeconds") or 0),
                                     published=(n.get("createdAt") or "")[:19], platform="twitch")
            if title_ok(it.title, filt) and newer_ok(it.published, filt): out.append(it)
        return out[:limit]

    def meta(self):
        if self._meta: return self._meta
        m = VOD.search(self.url)
        if not m: raise Unsupported("not a Twitch VOD url")
        inf = ytdl.info(self.url); self._fmts = inf.get("formats") or []
        self._meta = {"id": m.group(1), "url": self.url, "title": inf.get("title", ""), "duration": float(inf.get("duration") or 0), "platform": "twitch",
                      "published": str(inf.get("upload_date") or ""), "channel": inf.get("uploader_id")}
        return self._meta

    def _f(self, kind, height=720):
        self.meta()
        if kind == "audio":
            f = next((x for x in self._fmts if "audio" in (x.get("format_id") or "").lower() and x.get("vcodec") in (None, "none")), None)
            return f or ytdl.pick(self._fmts, "audio")
        return ytdl.pick(self._fmts, kind, height=height)

    def fetch_span(self, a, b, out, height=720):
        f = self._f("span", height); return self._via_hls(f, a, b, lambda s_, a_, b_, h_: ffmpeg_span(s_, a_, b_, out, h_))

    def fetch_audio(self, out, a=None, b=None, sr=16000):
        f = self._f("audio"); return self._via_hls(f, a, b, lambda s_, a_, b_, h_: ffmpeg_audio(s_, out, a_, b_, sr, h_))

    def fetch_proxy(self, out, height=144, fps=2, a=None, b=None):
        f = self._f("proxy", 160); return self._via_hls(f, a, b, lambda s_, a_, b_, h_: ffmpeg_proxy(s_, out, height, fps, h_, a_, b_))

    def fetch_chat(self, a=None, b=None):
        exe = os.environ.get("UCL_TWITCHDL") or shutil.which("TwitchDownloaderCLI")
        if not exe: raise Unsupported("TwitchDownloaderCLI not installed (github.com/lay295/TwitchDownloader releases, MIT)")
        m = self.meta(); out = self.cache(f"twitch_chat_{m['id']}_{a}_{b}.json")
        cmd = [exe, "chatdownload", "--id", m["id"], "-o", out, "--collision", "Overwrite", "-t", "4"]
        if a is not None: cmd += ["-b", str(int(a))]
        if b is not None: cmd += ["-e", str(int(b))]
        t = time.time(); run(cmd, timeout=3600, check=True)
        msgs = chat_json(json.load(open(out, encoding="utf-8")))
        self.chat_info = {"messages": len(msgs), "secs": round(time.time() - t, 1), "via": "TwitchDownloaderCLI"}
        return msgs
