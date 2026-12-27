"""Source adapter interface (finders-v2). One class per platform; every adapter answers the same calls:

  list_items(filt, limit)        -> [Item]      items of a channel / folder / list (a single video lists itself)
  meta()                         -> dict        {id, url, title, duration, platform, published, ...} (no media download)
  fetch_span(a, b, out, height)  -> path        video+audio of [a, b] ONLY (section fetch, never the whole item)
  fetch_audio(out, a, b, sr)     -> path        mono 16 kHz WAV of the audio only (whole item or [a, b])
  fetch_proxy(out, height, fps)  -> path        tiny low-res video-only proxy for visual finders (no audio)
  fetch_chat()                   -> [(t, user, text)]   chat replay, t = seconds from item start
  fetch_heatmap()                -> [{start_time, end_time, value}]   audience replay heat (YouTube "Most replayed")
  fetch_captions(lang)           -> [{w, s, e}]  platform captions as timed words
  capabilities()                 -> {call: "yes" | "no" | "untested" | reason}

An adapter that cannot do a call raises Unsupported(reason): callers record the reason and keep going.
Rules (00_START_HERE.md): fetch only what a finder needs; never print or store tokens / cookies; zero paid services."""
import json, os, re, shutil, subprocess, time
from dataclasses import dataclass, field, asdict


class Unsupported(Exception):
    """This adapter cannot do this call (platform has no such data, or it is blocked from here)."""


@dataclass
class Item:
    id: str
    url: str
    title: str = ""
    duration: float = 0.0
    published: str = ""
    platform: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self): return asdict(self)


def title_ok(title, filt):
    """Card source.filter: must = every phrase present (case-insensitive, word boundary), not = none present.
    'GTA 6' does not match 'GTA 5' and 'GTA 6' does not match 'GTA 60'; 'GTA VI' counts as 'GTA 6' via `aliases`."""
    t = " " + re.sub(r"\s+", " ", (title or "").lower()) + " "
    def has(p):
        p = re.sub(r"\s+", " ", p.lower().strip())
        return re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", t) is not None
    filt = filt or {}
    alias = {k.lower(): [x.lower() for x in v] for k, v in (filt.get("aliases") or {}).items()}
    for p in filt.get("must") or []:
        if not (has(p) or any(has(a) for a in alias.get(p.lower(), []))): return False
    for p in filt.get("not") or []:
        if has(p) or any(has(a) for a in alias.get(p.lower(), [])): return False
    return True


def newer_ok(published, filt):
    nt = (filt or {}).get("newer_than")
    if not nt or not published: return True
    return str(published)[:10].replace("-", "") >= str(nt)[:10].replace("-", "")


def run(cmd, timeout=600, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        tail = (r.stderr or "").strip().splitlines()[-3:]
        raise RuntimeError(f"{os.path.basename(cmd[0])} rc={r.returncode}: {' | '.join(tail)[:400]}")
    return r


def parse_m3u8(text):
    """Media playlist -> (init_uri | None, [(t_start, dur, uri)]). A master playlist returns ([], variants) via `variants`."""
    init, segs, t, dur = None, [], 0.0, None
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', ln); init = m.group(1) if m else None
        elif ln.startswith("#EXTINF:"): dur = float(ln[8:].split(",")[0])
        elif ln and not ln.startswith("#") and dur is not None:
            segs.append((t, dur, ln)); t += dur; dur = None
    return init, segs


def hls_section(m3u8_url, a, b, workdir, headers=None, threads=6):
    """Download ONLY the HLS segments that cover [a, b] (+ the fMP4 init segment) and join them into one local file.
    -> (path, t_of_file_start). Works for TS and fMP4 (EXT-X-MAP) playlists; ffmpeg's own HLS seek fails on some Twitch
    fMP4 VODs ("Invalid NAL unit size"), this does not."""
    import urllib.request, urllib.parse
    from concurrent.futures import ThreadPoolExecutor
    H = dict(headers or {}); H.setdefault("User-Agent", "Mozilla/5.0")
    get = lambda u: urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=60).read()
    init, segs = parse_m3u8(get(m3u8_url).decode("utf-8", "replace"))
    if not segs: raise RuntimeError("empty or master playlist")
    pick = [x for x in segs if x[0] + x[1] > a and x[0] < b] or segs[-1:]
    urls = [urllib.parse.urljoin(m3u8_url, u) for _t, _d, u in pick]
    os.makedirs(workdir, exist_ok=True)
    ext = ".mp4" if init or urls[0].split("?")[0].endswith((".mp4", ".m4s")) else ".ts"
    out = os.path.join(workdir, f"hls_{int(a)}_{int(b)}_{abs(hash(m3u8_url)) % 10**8}{ext}")
    def fetch(u):
        for k in range(4):
            try: return get(u)
            except Exception:
                if k == 3: raise
                time.sleep(1 + k)
    with open(out, "wb") as f, ThreadPoolExecutor(threads) as ex:
        if init: f.write(get(urllib.parse.urljoin(m3u8_url, init)))
        for part in ex.map(fetch, urls): f.write(part)          # in order, streamed to disk
    return out, pick[0][0]


def hls_or_direct(url, a, b, workdir, headers=None):
    """For an .m3u8 url: fetch the covering segments, return (local_path, a_local, b_local); else the url itself."""
    if ".m3u8" in url.split("?")[0] or "/manifest/" in url:
        a0 = a if a is not None else 0.0
        b0 = b if b is not None else 1e12
        path, t0 = hls_section(url, a0, b0, workdir, headers)
        return path, (a0 - t0 if a is not None else None), (b0 - t0 if b is not None else None)
    return url, a, b


def ffmpeg_span(src, a, b, out, headers=None, copy=True, extra_in=None):
    """Cut [a, b] from a seekable input (local file, http mp4 with range support, or HLS playlist): ffmpeg seeks with -ss
    before -i, so only the needed bytes / segments are read."""
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if headers: cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += (extra_in or []) + ["-ss", f"{max(0.0, a):.3f}", "-i", src, "-t", f"{max(0.1, b - a):.3f}"]
    cmd += (["-c", "copy", "-avoid_negative_ts", "make_zero"] if copy else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac"])
    run(cmd + [out], timeout=900)
    return out


def ffmpeg_audio(src, out, a=None, b=None, sr=16000, headers=None, extra_in=None):
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if headers: cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += extra_in or []
    if a is not None: cmd += ["-ss", f"{max(0.0, a):.3f}"]
    cmd += ["-i", src]
    if a is not None and b is not None: cmd += ["-t", f"{max(0.1, b - a):.3f}"]
    run(cmd + ["-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le", out], timeout=3600)
    return out


def ffmpeg_proxy(src, out, height=144, fps=2, headers=None, a=None, b=None, extra_in=None):
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if headers: cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += extra_in or []
    if a is not None: cmd += ["-ss", f"{a:.3f}"]
    cmd += ["-i", src]
    if a is not None and b is not None: cmd += ["-t", f"{b - a:.3f}"]
    run(cmd + ["-an", "-vf", f"fps={fps},scale=-2:{height}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", out], timeout=3600)
    return out


def probe_duration(path_or_url, headers=None):
    cmd = ["ffprobe", "-v", "error"]
    if headers: cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    r = run(cmd + ["-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path_or_url], timeout=120, check=False)
    try: return float((r.stdout or "").strip().splitlines()[0])
    except Exception: return 0.0


class Source:
    platform = "generic"
    CAPS = {}

    def __init__(self, url, workdir=None):
        self.url = url
        self.workdir = workdir or os.path.join(os.getcwd(), ".src_cache")
        os.makedirs(self.workdir, exist_ok=True)
        self._meta = None

    @classmethod
    def match(cls, url): return False

    def capabilities(self): return dict(self.CAPS)

    def list_items(self, filt=None, limit=20):
        m = self.meta()
        it = Item(id=m["id"], url=self.url, title=m.get("title", ""), duration=m.get("duration", 0), published=m.get("published", ""), platform=self.platform)
        return [it] if title_ok(it.title, filt) and newer_ok(it.published, filt) else []

    def meta(self): raise Unsupported("meta not implemented")
    def fetch_span(self, a, b, out, height=720): raise Unsupported("span fetch not implemented")
    def fetch_audio(self, out, a=None, b=None, sr=16000): raise Unsupported("audio fetch not implemented")
    def fetch_proxy(self, out, height=144, fps=2, a=None, b=None): raise Unsupported("proxy fetch not implemented")
    def fetch_chat(self): raise Unsupported(f"no chat replay on {self.platform}")
    def fetch_heatmap(self): raise Unsupported(f"no replay heatmap on {self.platform}")
    def fetch_captions(self, lang="en"): raise Unsupported(f"no platform captions on {self.platform}")

    def _via_hls(self, fmt, a, b, fn):
        """Run fn(local_src, a_local, b_local, headers) on only the HLS segments covering [a, b]; temp file removed."""
        src, la, lb = hls_or_direct(fmt["url"], a, b, self.workdir, fmt.get("http_headers"))
        try: return fn(src, la, lb, None if src != fmt["url"] else fmt.get("http_headers"))
        finally:
            if src != fmt["url"] and os.path.exists(src): os.remove(src)

    def cache(self, name): return os.path.join(self.workdir, re.sub(r"[^A-Za-z0-9_.-]", "_", name))

    def source_id(self):
        m = self.meta(); return f"{self.platform}:{m['id']}"
