"""Kick VOD adapter: metadata + HLS formats via yt-dlp (kick:vod), chat replay via web.kick.com chat history (5 s pages,
the method bulk/signals.py proved on the runner), now with the sender so finders can count UNIQUE chatters.
Channel listing: web.kick.com /api/v1/channels/<id>/videos (newest first, ~15)."""
import re, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .base import Source, Item, Unsupported, title_ok, newer_ok, ffmpeg_span, ffmpeg_audio, ffmpeg_proxy, hls_or_direct
from . import ytdl

VOD = re.compile(r"kick\.com/([^/?#]+)/videos/([0-9a-f-]{36})")
CHAN = re.compile(r"kick\.com/([^/?#]+)/?(?:videos)?/?$")


def iso(s): return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)


def chat_page(js, t0):
    """One chat-history page -> [(t, user, text)] (t = seconds from VOD start)."""
    out = []
    for x in ((js or {}).get("data") or {}).get("messages") or []:
        snd = x.get("sender") or {}
        out.append(((iso(x["created_at"]) - t0).total_seconds(), str(snd.get("username") or snd.get("id") or x.get("user_id") or "?"), x.get("content") or ""))
    return out


class KickVOD(Source):
    platform = "kick"
    CAPS = {"meta": "yes", "list_items": "yes (channel url)", "fetch_span": "yes (HLS seek)", "fetch_audio": "yes (lowest HLS variant, audio kept)",
            "fetch_proxy": "yes (160p variant)", "fetch_chat": "yes (web.kick.com history, unique senders)", "fetch_heatmap": "no (platform has none)",
            "fetch_captions": "untested (HLS subtitle tracks exist; yt-dlp ignores them)"}

    @classmethod
    def match(cls, url): return "kick.com/" in url

    def _sess(self):
        from curl_cffi import requests as R
        return R.Session(impersonate="chrome")

    def _channel(self, slug):
        s = self._sess(); return s, s.get(f"https://kick.com/api/v2/channels/{slug}", timeout=30).json()["id"]

    def list_items(self, filt=None, limit=20):
        m = VOD.search(self.url)
        if m: return super().list_items(filt, limit)
        slug = CHAN.search(self.url).group(1); s, cid = self._channel(slug)
        out = []
        for v in s.get(f"https://web.kick.com/api/v1/channels/{cid}/videos", timeout=30).json().get("data", [])[:limit]:
            it = Item(id=v["id"], url=f"https://kick.com/{slug}/videos/{v['id']}", title=v.get("title", ""), duration=float(v.get("duration") or 0),
                      published=str(v.get("start_time", ""))[:19], platform="kick")
            if title_ok(it.title, filt) and newer_ok(it.published, filt): out.append(it)
        return out

    def meta(self):
        if self._meta: return self._meta
        m = VOD.search(self.url)
        if not m: raise Unsupported("not a Kick VOD url (kick.com/<channel>/videos/<uuid>)")
        slug, uuid = m.groups()
        inf = ytdl.info(self.url)
        self._fmts = inf.get("formats") or []
        self._meta = {"id": uuid, "url": self.url, "title": inf.get("title", ""), "duration": float(inf.get("duration") or 0), "platform": "kick",
                      "channel": slug, "published": str(inf.get("timestamp") or ""), "start_epoch": inf.get("timestamp")}
        return self._meta

    def _fmt(self, kind, height=720):
        self.meta(); f = ytdl.pick(self._fmts, "span" if kind == "span" else "proxy", height=height)
        if not f: raise Unsupported("no HLS format")
        return f

    def fetch_span(self, a, b, out, height=720):
        f = self._fmt("span", height); return self._via_hls(f, a, b, lambda s_, a_, b_, h_: ffmpeg_span(s_, a_, b_, out, h_))

    def fetch_audio(self, out, a=None, b=None, sr=16000):
        f = self._fmt("proxy", 160); return self._via_hls(f, a, b, lambda s_, a_, b_, h_: ffmpeg_audio(s_, out, a_, b_, sr, h_))

    def fetch_proxy(self, out, height=144, fps=2, a=None, b=None):
        f = self._fmt("proxy", 160); return self._via_hls(f, a, b, lambda s_, a_, b_, h_: ffmpeg_proxy(s_, out, height, fps, h_, a_, b_))

    def fetch_chat(self, budget_s=900, workers=8, a=None, b=None):
        m = self.meta(); s, cid = self._channel(m["channel"])
        v = next((x for x in s.get(f"https://web.kick.com/api/v1/channels/{cid}/videos", timeout=30).json().get("data", []) if x.get("id") == m["id"]), None)
        if v: t0 = iso(v["start_time"])                      # the proven anchor (bulk/signals.py kick_chat)
        elif m.get("start_epoch"): t0 = datetime.fromtimestamp(float(m["start_epoch"]), timezone.utc)
        else: raise Unsupported("VOD start time unknown (not in the channel's recent list, no timestamp)")
        from curl_cffi import requests as R
        lo, hi = int((a or 0) // 5), int(((b if b is not None else m["duration"])) // 5) + 1
        t_start, fails = time.time(), [0]
        def page(k):
            if time.time() - t_start > budget_s: fails[0] += 1; return []
            st = (t0 + timedelta(seconds=5 * k)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            for att in range(4):
                try:
                    r = R.get(f"https://web.kick.com/api/v1/chat/{cid}/history", params={"start_time": st}, impersonate="chrome", timeout=20)
                    if r.status_code == 429: time.sleep(2 + 2 * att); continue
                    return chat_page(r.json(), t0)
                except Exception: time.sleep(1 + att)
            fails[0] += 1; return []
        msgs = []
        with ThreadPoolExecutor(workers) as ex:
            for ms in ex.map(page, range(lo, hi)): msgs += ms
        uniq = sorted({(round(t, 2), u, x) for t, u, x in msgs})
        self.chat_info = {"pages": hi - lo, "failed_pages": fails[0], "messages": len(uniq), "secs": round(time.time() - t_start, 1)}
        return [list(x) for x in uniq]
