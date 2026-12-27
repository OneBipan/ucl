"""Fetch only a section of a public video (owner rule 6: never the whole stream).

  section(url, start_s, len_s, out, quality="1080p60") -> out
    Twitch VOD: the HLS playlist is read and only the segments covering [start, start+len] are downloaded (yt-dlp
    --download-sections reads every segment before the start on Twitch; measured 2026-12-28: minutes for a 2 h offset).
    Anything else (YouTube, Kick, direct files): yt-dlp --download-sections "*a-b" (YouTube may ask for sign-in on
    datacenter IPs: the error is raised, never retried in a loop).
CLI: python -m bulk.fetch <url> <start_s> <len_s> <out.mp4> [--quality 1080p60]"""
import os, shutil, subprocess, sys, tempfile, urllib.request

YTDLP = os.environ.get("YTDLP") or shutil.which("yt-dlp") or os.path.expanduser("~/.local/bin/yt-dlp")


def _twitch(url, a, n, out, q):
    r = subprocess.run([YTDLP, "-f", q, "-g", url], capture_output=True, text=True)
    if r.returncode or not r.stdout.strip(): raise RuntimeError(f"yt-dlp could not resolve {url} ({q}): {r.stderr[-300:]}")
    m3u = r.stdout.strip().splitlines()[0]; base = m3u.rsplit("/", 1)[0] + "/"
    txt = urllib.request.urlopen(m3u, timeout=30).read().decode()
    t, segs, init, dur = 0.0, [], None, 0.0
    for ln in txt.splitlines():
        if ln.startswith("#EXT-X-MAP:URI="): init = ln.split('"')[1]
        elif ln.startswith("#EXTINF:"): dur = float(ln[8:].split(",")[0])
        elif ln and not ln.startswith("#"):
            if t + dur > a and t < a + n: segs.append((t, ln))
            t += dur
    if not segs: raise RuntimeError(f"section {a}-{a + n} s is outside the VOD ({t:.0f} s)")
    d = tempfile.mkdtemp(prefix="ucl_fetch_"); cat = os.path.join(d, "cat.ts" if not init else "cat.mp4")
    with open(cat, "wb") as f:
        if init: f.write(urllib.request.urlopen(base + init, timeout=60).read())
        for _, s in segs: f.write(urllib.request.urlopen(base + s, timeout=60).read())
    tmp = os.path.join(d, "out.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a - segs[0][0]:.3f}", "-i", cat, "-t", f"{n:.3f}", "-c", "copy", "-movflags", "+faststart", tmp], check=True)
    shutil.move(tmp, out); shutil.rmtree(d, ignore_errors=True)
    return out


def section(url, a, n, out, quality="1080p60"):
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    if "twitch.tv/videos/" in url: return _twitch(url, float(a), float(n), out, quality)
    res = "".join(ch for ch in quality if ch.isdigit())[:4] or "1080"
    r = subprocess.run([YTDLP, "-f", f"bv*[height<={res}]+ba/b[height<={res}]", "--download-sections", f"*{float(a):.2f}-{float(a) + float(n):.2f}",
                        "--force-keyframes-at-cuts", "--merge-output-format", "mp4", "-o", out, url], capture_output=True, text=True)
    if r.returncode or not os.path.exists(out): raise RuntimeError(f"yt-dlp section failed for {url}: {r.stderr[-400:]}")
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) < 4: print(__doc__); sys.exit(2)
    q = a[a.index("--quality") + 1] if "--quality" in a else "1080p60"
    print(section(a[0], a[1], a[2], a[3], q))
