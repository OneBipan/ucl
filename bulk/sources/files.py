"""File-like sources: TikTok / Instagram / X single posts (yt-dlp), Google Drive file or folder (gdown, MIT), direct file
URLs and local files (the owner-upload path). Short posts are downloaded whole once (they ARE the span); direct URLs and
local files are read with ffmpeg seeks, so a span or the audio never needs the whole file when the server allows ranges."""
import glob, os, re, urllib.request

from .base import Source, Item, Unsupported, title_ok, newer_ok, ffmpeg_span, ffmpeg_audio, ffmpeg_proxy, probe_duration, run
from . import ytdl

MEDIA_EXT = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".ts")


class _LocalMedia(Source):
    """Shared: once self._path (local or http) is known, everything is an ffmpeg seek on it."""
    def _src(self): raise NotImplementedError

    def meta(self):
        if self._meta: return self._meta
        p = self._src(); dur = probe_duration(p)
        self._meta = {"id": self._id(), "url": self.url, "title": self._title(), "duration": dur, "platform": self.platform, "published": ""}
        return self._meta

    def _id(self): return re.sub(r"[^A-Za-z0-9_-]", "_", os.path.basename(self.url.split("?")[0]))[:60] or "file"
    def _title(self): return os.path.basename(self.url.split("?")[0])

    def fetch_span(self, a, b, out, height=720): return ffmpeg_span(self._src(), a, b, out, copy=False)
    def fetch_audio(self, out, a=None, b=None, sr=16000): return ffmpeg_audio(self._src(), out, a, b, sr)
    def fetch_proxy(self, out, height=144, fps=2, a=None, b=None): return ffmpeg_proxy(self._src(), out, height, fps, None, a, b)


class DirectFile(_LocalMedia):
    platform = "file"
    CAPS = {"meta": "yes (ffprobe)", "fetch_span": "yes (seek; http needs range support)", "fetch_audio": "yes", "fetch_proxy": "yes",
            "fetch_chat": "no", "fetch_heatmap": "no", "fetch_captions": "no (speech finder transcribes)"}

    @classmethod
    def match(cls, url):
        u = url.split("?")[0].lower()
        return os.path.exists(url) or url.startswith("file://") or (u.startswith("http") and u.endswith(MEDIA_EXT))

    def _src(self): return self.url[7:] if self.url.startswith("file://") else self.url

    def list_items(self, filt=None, limit=20):
        p = self._src()
        if os.path.isdir(p):
            fs = sorted(f for f in glob.glob(os.path.join(p, "*")) if f.lower().endswith(MEDIA_EXT))
            return [Item(id=os.path.basename(f), url=f, title=os.path.basename(f), platform="file") for f in fs if title_ok(os.path.basename(f), filt)][:limit]
        return super().list_items(filt, limit)


class SocialPost(_LocalMedia):
    """TikTok / Instagram / X (Twitter) single post through yt-dlp. The post is short: download it once (<= 720p)."""
    platform = "social"
    CAPS = {"meta": "yes (yt-dlp)", "fetch_span": "yes (whole post downloaded once, then cut)", "fetch_audio": "yes", "fetch_proxy": "yes",
            "fetch_chat": "no", "fetch_heatmap": "no", "fetch_captions": "no"}
    HOSTS = ("tiktok.com", "instagram.com", "x.com/", "twitter.com/")

    @classmethod
    def match(cls, url): return any(h in url for h in cls.HOSTS)

    def list_items(self, filt=None, limit=20):
        """A profile url lists its newest posts (yt-dlp flat); a post url lists itself."""
        inf = ytdl.flat(self.url, limit)
        if not inf.get("entries"): return super().list_items(filt, limit)
        out = []
        for e in inf["entries"]:
            it = Item(id=str(e.get("id")), url=e.get("url") or e.get("webpage_url") or "", title=e.get("title") or e.get("description") or "",
                      duration=float(e.get("duration") or 0), published=str(e.get("upload_date") or e.get("timestamp") or ""), platform=(inf.get("extractor_key") or "social").lower())
            if title_ok(it.title, filt) and newer_ok(it.published, filt): out.append(it)
        return out[:limit]

    def meta(self):
        if self._meta: return self._meta
        inf = ytdl.info(self.url); self._inf = inf
        self.platform = (inf.get("extractor_key") or "social").lower()
        self._meta = {"id": str(inf.get("id")), "url": self.url, "title": inf.get("title") or inf.get("description") or "", "duration": float(inf.get("duration") or 0),
                      "platform": self.platform, "published": str(inf.get("upload_date") or ""), "uploader": inf.get("uploader")}
        return self._meta

    def _src(self):
        m = self.meta(); out = self.cache(f"{self.platform}_{m['id']}.mp4")
        if not os.path.exists(out):
            run(["yt-dlp", "-q", "--no-progress", *ytdl.cli_args(), "-f", "b[height<=720]/bv*[height<=720]+ba/b", "--merge-output-format", "mp4", "-o", out, self.url], timeout=600)
        return out


DRIVE_FILE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:export=download&)?id=)([\w-]{20,})")
DRIVE_FOLDER = re.compile(r"drive\.google\.com/drive/(?:u/\d+/)?folders/([\w-]{20,})")


class DriveSource(_LocalMedia):
    """Google Drive public file / folder via gdown (MIT). A Drive file is downloaded once (Drive serves no ranges to
    ffmpeg reliably); a folder lists its files without downloading (gdown skip_download)."""
    platform = "drive"
    CAPS = {"meta": "yes (download once + ffprobe)", "list_items": "yes (folder, gdown skip_download, <= 50 files per folder)",
            "fetch_span": "yes (after one download)", "fetch_audio": "yes", "fetch_proxy": "yes", "fetch_chat": "no", "fetch_heatmap": "no", "fetch_captions": "no"}

    @classmethod
    def match(cls, url): return "drive.google.com" in url

    def list_items(self, filt=None, limit=50):
        m = DRIVE_FOLDER.search(self.url)
        if not m: return super().list_items(filt, limit)
        import gdown
        try: fs = gdown.download_folder(url=self.url, skip_download=True, quiet=True) or []
        except Exception as ex: raise Unsupported(f"gdown folder list failed: {str(ex).splitlines()[0][:200]}") from ex
        out = []
        for f in fs:
            name = getattr(f, "path", "") or getattr(f, "local_path", ""); fid = getattr(f, "id", "")
            it = Item(id=fid, url=f"https://drive.google.com/file/d/{fid}/view", title=os.path.basename(name), platform="drive")
            if title_ok(it.title, filt): out.append(it)
        return out[:limit]

    def _id(self):
        m = DRIVE_FILE.search(self.url)
        if not m: raise Unsupported("not a Drive file url")
        return m.group(1)

    def _title(self):
        """File name from the public view page's <title> ("NAME - Google Drive"); cached next to the download."""
        fid = self._id(); nf = self.cache(f"drive_{fid}.name")
        if os.path.exists(nf): return open(nf, encoding="utf-8").read().strip()
        try:
            req = urllib.request.Request(f"https://drive.google.com/file/d/{fid}/view", headers={"User-Agent": "Mozilla/5.0"})
            html = urllib.request.urlopen(req, timeout=20).read(400000).decode("utf-8", "replace")
            m = re.search(r"<title>(.*?) - Google Drive</title>", html, re.S)
            name = __import__("html").unescape(m.group(1)).strip() if m else fid
        except Exception: name = fid
        with open(nf, "w", encoding="utf-8") as f: f.write(name)
        return name

    def _src(self):
        fid = self._id(); hits = [h for h in glob.glob(self.cache(f"drive_{fid}") + ".*") if not h.endswith(".name")]
        if hits: return hits[0]
        import gdown
        tmp = self.cache(f"drive_{fid}.bin")
        try: got = gdown.download(id=fid, output=tmp, quiet=True)
        except Exception as ex: raise Unsupported(f"gdown failed: {str(ex).splitlines()[0][:200]}") from ex
        if not got or not os.path.exists(tmp): raise Unsupported("gdown returned nothing (private file, or quota)")
        return tmp
