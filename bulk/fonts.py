#!/usr/bin/env python3
"""Install the open-licence font library (presets/_default/fonts.json, files vendored in fonts/) into a fonts dir (stdlib only).
On the runner the target is the engine's fonts dir, which the engine's libass pass reads (ass filter fontsdir=<engine>/fonts).
Each font: vendored repo file (repo_file, no network; the normal path since 2026-12-23) -> sha256 check -> copy; only an entry
whose repo file is missing AND that has an upstream url is downloaded. Any failure skips THAT font with a warning; styles using
it fall back (captions: engine font, title: DejaVu Sans bold) and the render lists it in spec_unhonoured. Never fails the job.

usage: python -m bulk.fonts <fonts_dir> <status.json> [--manifest presets/_default/fonts.json] [--cache ~/ucl-fonts]
"""
import hashlib, json, os, shutil, sys, urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(REPO, "presets", "_default", "fonts.json")


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""): h.update(b)
    return h.hexdigest()


def install(dest, manifest=MANIFEST, cache=None, fetch=None):
    """-> status {"fonts": [{family, file, status ok|skipped, why}]}. fetch(url, path) is injectable for tests."""
    fetch = fetch or (lambda url, p: urllib.request.urlretrieve(url, p))
    with open(manifest, encoding="utf-8") as fh: M = json.load(fh)
    os.makedirs(dest, exist_ok=True)
    cache = cache or os.path.join(os.path.dirname(os.path.abspath(dest)), ".ucl_fonts_dl")   # outside the fontsdir
    os.makedirs(cache, exist_ok=True); out = []
    for f in M.get("fonts", []):
        rec = {"id": f.get("id"), "family": f["family"], "file": f["file"], "licence": f.get("licence")}
        tmp = os.path.join(cache, f["file"])
        try:
            rf = os.path.join(REPO, f["repo_file"]) if f.get("repo_file") else None
            if rf and os.path.exists(rf) and (not f.get("sha256") or sha256(rf) == f["sha256"]):
                shutil.copyfile(rf, tmp); rec["from"] = "repo"
            elif not (os.path.exists(tmp) and sha256(tmp) == f.get("sha256")):
                if not f.get("url"): raise FileNotFoundError(f"{f.get('repo_file')} missing from the checkout and no upstream url (instanced font)")
                fetch(f["url"], tmp); rec["from"] = "download"
            else: rec["from"] = "cache"
            got = sha256(tmp)
            if f.get("sha256") and got != f["sha256"]:
                rec.update(status="skipped", why=f"sha256 {got[:12]} != pinned {f['sha256'][:12]}"); os.remove(tmp)
            else:
                shutil.copyfile(tmp, os.path.join(dest, f["file"])); rec.update(status="ok", sha256=got)
        except Exception as ex:
            rec.update(status="skipped", why=f"{type(ex).__name__}: {str(ex)[:120]}")
        if rec["status"] != "ok": print(f"::warning::font {f['family']} not installed ({rec['why']}); styles using it fall back to the engine font")
        out.append(rec)
    return {"dest": dest, "fonts": out}


def main(a):
    if len(a) < 2: print(__doc__); return 2
    man = a[a.index("--manifest") + 1] if "--manifest" in a else MANIFEST
    cache = os.path.expanduser(a[a.index("--cache") + 1]) if "--cache" in a else None
    try: st = install(a[0], man, cache)
    except Exception as ex:
        st = {"dest": a[0], "fonts": [], "error": f"{type(ex).__name__}: {ex}"}
        print(f"::warning::font install failed ({st['error']}); engine font only")
    json.dump(st, open(a[1], "w"), indent=1)
    ok = sum(x["status"] == "ok" for x in st["fonts"]); src = sorted({x.get("from", "-") for x in st["fonts"]})
    print(f"fonts: {ok}/{len(st['fonts'])} installed (from {','.join(src)})" + "".join(f"; {x['family']}={x['status']}" for x in st["fonts"] if x["status"] != "ok"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
