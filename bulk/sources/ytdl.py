"""yt-dlp helpers shared by the YouTube / Twitch / Kick / social adapters (python module yt_dlp, Unlicense).

YouTube on datacenter IPs (GitHub runners, this sandbox) often answers "Sign in to confirm you're not a bot". Mitigation
order (docs/sources.md): 1) newest yt-dlp every run + yt-dlp-ejs with deno on PATH (JS challenge solver);
2) bgutil PO-token provider (plugin + local server, GPL-3.0 as a separate process); 3) owner uploads the file
(Drive / direct / repo release) and the adapter reads it as a file source. Cookies are never stored by this code."""
import os, shutil

from .base import Unsupported, run


class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def opts(extra=None):
    o = {"quiet": True, "no_warnings": True, "skip_download": True, "noprogress": True, "logger": _Quiet()}
    if shutil.which("deno") is None and shutil.which("node"):
        o["js_runtimes"] = {"node": {}}
    pot = os.environ.get("UCL_POT_URL")              # bgutil http server, e.g. http://127.0.0.1:4416
    if pot: o.setdefault("extractor_args", {})["youtubepot-bgutilhttp"] = {"base_url": [pot]}
    ck = os.environ.get("UCL_YTDL_COOKIES")          # Netscape cookies.txt of a throwaway account (YouTube sign-in check, Instagram login wall)
    if ck and os.path.exists(ck): o["cookiefile"] = ck
    px = os.environ.get("UCL_YTDL_PROXY")            # e.g. a residential / home proxy when the runner IP is bot-checked
    if px: o["proxy"] = px
    o.update(extra or {})
    return o


def cli_args():
    """The same cookies / proxy for the yt-dlp command line."""
    a, ck, px = [], os.environ.get("UCL_YTDL_COOKIES"), os.environ.get("UCL_YTDL_PROXY")
    if ck and os.path.exists(ck): a += ["--cookies", ck]
    if px: a += ["--proxy", px]
    return a


def info(url, extra=None):
    try:
        import yt_dlp
    except ImportError as ex:
        raise Unsupported("yt_dlp not installed") from ex
    try:
        with yt_dlp.YoutubeDL(opts(extra)) as y: return y.extract_info(url, download=False)
    except Exception as ex:                      # DownloadError: keep the first useful line, never a cookie / token
        msg = str(ex).splitlines()[0][:300]
        if "confirm you" in msg and "bot" in msg: raise Unsupported(f"bot check (blocked IP): {msg}") from ex
        raise Unsupported(msg) from ex


def flat(url, limit=30):
    return info(url, {"extract_flat": "in_playlist", "playlistend": limit})


def pick(formats, kind="audio", max_abr=96, height=144):
    """formats -> one format dict. kind audio: smallest audio-only (<= max_abr preferred), else smallest muxed.
    kind proxy: smallest video with height >= the asked height (video-only first). kind span: best <= height muxed or
    video-only (+ audio separately)."""
    fs = [f for f in formats or [] if f.get("url") and f.get("protocol") not in ("mhtml",)]
    au = [f for f in fs if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    if kind == "audio":
        if au:
            under = [f for f in au if (f.get("abr") or f.get("tbr") or 999) <= max_abr]
            return min(under or au, key=lambda f: f.get("abr") or f.get("tbr") or 1e9)
        mux = [f for f in fs if f.get("acodec") not in (None, "none")]
        if mux: return min(mux, key=lambda f: f.get("tbr") or f.get("height") or 1e9)
        return None
    vid = [f for f in fs if f.get("vcodec") not in (None, "none") and f.get("height")]
    if kind == "proxy":
        ok = [f for f in vid if f["height"] >= height] or vid
        vo = [f for f in ok if f.get("acodec") in (None, "none")]
        return min(vo or ok, key=lambda f: (f["height"], f.get("tbr") or 1e9)) if ok else None
    ok = [f for f in vid if f["height"] <= height] or vid
    return max(ok, key=lambda f: (f["height"], f.get("acodec") not in (None, "none"), f.get("tbr") or 0)) if ok else None


def headers(f): return f.get("http_headers") or {}


def section(url, a, b, out, fmt="bv*[height<=720]+ba/b[height<=720]/b", extra_args=None):
    """yt-dlp --download-sections: only [a, b] is downloaded (HLS/DASH segments in range)."""
    if shutil.which("yt-dlp") is None: raise Unsupported("yt-dlp CLI not on PATH")
    cmd = ["yt-dlp", "--no-progress", "-q", *cli_args(), "-f", fmt, "--download-sections", f"*{a:.2f}-{b:.2f}", "--force-keyframes-at-cuts",
           "--merge-output-format", "mp4", "-o", out] + (extra_args or []) + [url]
    run(cmd, timeout=900)
    return out
