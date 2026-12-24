"""Shared helpers (stdlib only), one copy each: robust z-score and smoothing of per-second series (discovery and moments),
platform of a source url, timestamp parsing, the footage segment cache key (bulk.yml seg-v1), JSON io."""
import hashlib, json, math, os, re


def robust_z(xs, cap=4.0):
    """(x - median) / (1.4826 * MAD), clipped to [0, cap]; a flat or missing series is all zero."""
    v = sorted(x for x in xs if x is not None and math.isfinite(x))
    if len(v) < 10: return [0.0] * len(xs)
    med = v[len(v) // 2]; mad = sorted(abs(x - med) for x in v)[len(v) // 2] * 1.4826
    if mad <= 1e-9:
        mad = (v[int(len(v) * 0.98)] - med) / 3 or 0
        if mad <= 1e-9:                    # sparse series (viewer clips, rare tags): mostly zero, a few hot seconds
            top = v[-1] - med
            if top <= 1e-9: return [0.0] * len(xs)
            mad = top / cap
    return [0.0 if x is None or not math.isfinite(x) else max(0.0, min(cap, (x - med) / mad)) for x in xs]


def smooth(xs, r=2):
    n = len(xs); pre = [0.0]
    for x in xs: pre.append(pre[-1] + x)
    return [(pre[min(n, i + r + 1)] - pre[max(0, i - r)]) / (min(n, i + r + 1) - max(0, i - r)) for i in range(n)]


def platform_of(url):
    u = (url or "").lower()
    if "youtube.com/" in u or "youtu.be/" in u: return "youtube"
    if "twitch.tv/" in u: return "twitch"
    if "kick.com/" in u: return "kick"
    if u.startswith(("http://", "https://")): return "web"
    return "file"


TS = re.compile(r"(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])")


def parse_ts(s):
    """'1:02:03' / '02:03' -> seconds (int), else None."""
    m = TS.fullmatch(str(s).strip())
    if not m: return None
    h, mi, se = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
    return None if se >= 60 or (m.group(1) and mi >= 60) else h * 3600 + mi * 60 + se


def find_ts(text):
    """Every timestamp in a text -> [seconds] (mm:ss, h:mm:ss; seconds must be < 60)."""
    out = []
    for m in TS.finditer(text or ""):
        v = parse_ts(m.group(0))
        if v is not None: out.append(v)
    return out


def seg_key(source, a, b):
    """Footage segment cache key, same formula as bulk.yml's matrix job: seg-v1-<this>."""
    return hashlib.sha1(f"{source}:{a:.2f}-{b:.2f}".encode()).hexdigest()[:12]


def load_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except FileNotFoundError: return default


def dump_json(obj, p, indent=1):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f: json.dump(obj, f, indent=indent, ensure_ascii=False)
    return p
