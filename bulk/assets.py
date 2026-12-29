"""Card assets fetched on the runner (core-v2, 2026-12-29): song snippets for the music modes (song_replace / music_bed /
music_edit), banned-logo pictures, logo files, filler clips. Stdlib only, free sources only.

Card `asset_urls`: {relative path used in the card: url | {"url": url, "sha256": hex}}
  url kinds:  Google Drive file (drive.google.com/file/d/<id>/..., open?id=, uc?id=, drive.usercontent.google.com) -> the
              public direct download (drive.usercontent.google.com/download?id=<id>&export=download&confirm=t);
              Dropbox share (dl=0 -> dl=1); any other http(s) URL as is (direct file).
  checksum:   sha256 of the file. When the card gives one, a download (or a file already in place / in the cache) that does
              not match is refused and removed. `--require-sha` (the queue workflow) refuses an entry without one, so a
              runner never renders with an unpinned file; `pin` downloads once here and writes the sha256 into the card.
  guards:     relative paths only, no '..'; an HTML page instead of a file (Drive "not public" / quota page) is refused;
              at most MAX_BYTES per file.
  cache:      $UCL_ASSET_CACHE/<sha256> (actions/cache on the runner): a pinned file already cached is copied, not fetched.

CLI (via bulk.card):
  python -m bulk.card assets <card> [--require-sha] [--dest DIR]   fetch missing / mismatching assets (default dest: repo root)
  python -m bulk.card asset-pin <card> [--dest DIR]                fetch, then write each sha256 into the card's asset_urls"""
import hashlib, json, os, re, shutil, urllib.parse, urllib.request

MAX_BYTES = 300 * 1024 * 1024
UA = "Mozilla/5.0 (X11; Linux x86_64) ucl-assets"


class AssetError(Exception):
    pass


def entry(v):
    """asset_urls value -> (url, sha256 or None)."""
    if isinstance(v, str): return v.strip(), None
    if isinstance(v, dict):
        s = (v.get("sha256") or "").strip().lower() or None
        if s and not re.fullmatch(r"[0-9a-f]{64}", s): raise AssetError(f"sha256 must be 64 hex characters: {s[:20]}...")
        return str(v.get("url") or "").strip(), s
    raise AssetError("asset_urls value must be a url or {url, sha256}")


def drive_id(url):
    u = urllib.parse.urlparse(url)
    if not u.netloc.endswith(("drive.google.com", "docs.google.com", "drive.usercontent.google.com")): return None
    m = re.search(r"/file/d/([A-Za-z0-9_-]{10,})", u.path)
    if m: return m.group(1)
    q = urllib.parse.parse_qs(u.query).get("id")
    return q[0] if q and re.fullmatch(r"[A-Za-z0-9_-]{10,}", q[0]) else None


def direct_url(url):
    """Share link -> a URL that returns the file bytes."""
    if not re.match(r"(?i)^https?://", url or ""): raise AssetError("asset url must be http(s)")
    fid = drive_id(url)
    if fid: return f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
    u = urllib.parse.urlparse(url)
    if u.netloc.endswith("dropbox.com"):
        q = dict(urllib.parse.parse_qsl(u.query)); q["dl"] = "1"
        return urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(q)))
    return url


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def safe_rel(rel):
    if not rel or os.path.isabs(rel) or ".." in rel.replace("\\", "/").split("/"): raise AssetError(f"asset path must be relative without '..': {rel}")
    return rel


def download(url, out, timeout=120):
    """url -> out (via out.part). Refuses an HTML page and files over MAX_BYTES. -> sha256."""
    req = urllib.request.Request(direct_url(url), headers={"User-Agent": UA})
    tmp = out + ".part"; h = hashlib.sha256(); n = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            ct = (r.headers.get("Content-Type") or "").lower()
            first = r.read(1 << 16)
            if "text/html" in ct or first.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
                raise AssetError("the link returned a web page, not a file (Drive: share 'anyone with the link', or quota / sign-in page)")
            while first:
                n += len(first)
                if n > MAX_BYTES: raise AssetError(f"file larger than {MAX_BYTES // (1024 * 1024)} MB")
                h.update(first); f.write(first); first = r.read(1 << 20)
        if n == 0: raise AssetError("empty download")
        os.replace(tmp, out)
        return h.hexdigest()
    except AssetError:
        if os.path.exists(tmp): os.remove(tmp)
        raise
    except Exception as ex:
        if os.path.exists(tmp): os.remove(tmp)
        raise AssetError(f"download failed: {type(ex).__name__} {getattr(ex, 'code', '') or ''}".strip()) from ex      # no url in the message (public logs)


def fetch_all(asset_urls, dest, require_sha=False, cache=None):
    """-> list of {path, status, sha256, error?}. status: present | cached | downloaded | error. Raises nothing per file."""
    cache = cache if cache is not None else os.environ.get("UCL_ASSET_CACHE")
    cache = os.path.expanduser(cache) if cache else None
    rows = []
    for rel, v in (asset_urls or {}).items():
        row = {"path": rel}
        try:
            safe_rel(rel); url, want = entry(v)
            if not url: raise AssetError("no url")
            if require_sha and not want: raise AssetError("no sha256 pinned in the card (run: python -m bulk.card asset-pin <card>)")
            p = os.path.join(dest, rel)
            if os.path.exists(p):
                got = sha256_file(p)
                if not want or got == want: rows.append(dict(row, status="present", sha256=got)); continue
                os.remove(p)                                          # wrong file in place: fetch the pinned one
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            cp = os.path.join(cache, want) if (cache and want) else None
            if cp and os.path.exists(cp) and sha256_file(cp) == want:
                shutil.copyfile(cp, p); rows.append(dict(row, status="cached", sha256=want)); continue
            got = download(url, p)
            if want and got != want:
                os.remove(p); raise AssetError(f"sha256 mismatch: got {got[:12]}..., card pins {want[:12]}...")
            if cache and want:
                os.makedirs(cache, exist_ok=True); shutil.copyfile(p, os.path.join(cache, want))
            rows.append(dict(row, status="downloaded", sha256=got) | ({} if want else {"warning": "no sha256 in the card: pin it"}))
        except AssetError as ex:
            rows.append(dict(row, status="error", error=str(ex)))
    return rows


def pin(card_path, dest):
    """Fetch every asset, then write {url, sha256} into the card file's asset_urls (json cards only)."""
    with open(card_path, encoding="utf-8") as f: raw = json.load(f)
    rows = fetch_all(raw.get("asset_urls") or {}, dest)
    for r in rows:
        if r["status"] != "error":
            url, _ = entry(raw["asset_urls"][r["path"]]); raw["asset_urls"][r["path"]] = {"url": url, "sha256": r["sha256"]}
    with open(card_path, "w", encoding="utf-8") as f: json.dump(raw, f, indent=1, ensure_ascii=False); f.write("\n")
    return rows
