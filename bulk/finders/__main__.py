"""CLI: python -m bulk.finders run --url URL --out DIR [--card card.json] [--finders a,b] [--range A B]
                                  [--audio wav] [--proxy mp4] [--chat json] [--heatmap json] [--song wav] [--sheet N]
     python -m bulk.finders list --url CHANNEL [--must "GTA 6"] [--not "GTA 5"] [--limit 20]
     python -m bulk.finders recombine --out DIR [--card card.json] [--chat json] [--cfg json]   (re-rank a run offline: no fetch, no models)
     python -m bulk.finders caps

run writes DIR/moments.json (CARD_SCHEMA list), DIR/moments_dropped.json, DIR/candidates.json, DIR/report.json
(per finder: counts, wall / CPU seconds, CPU per source hour), DIR/series.json, and with --sheet N a contact sheet
DIR/contact_sheet.jpg of the top N moments (4 frames each from a small span fetch: start, peak-2 s, peak+1 s, end-1 s)."""
import argparse, json, os, subprocess, sys, time

from ..sources import open_source, capabilities
from . import Context, run_all


def contact_sheet(src, moments, out_dir, n=5, height=360, local_video=None, span_dir=None):
    from PIL import Image, ImageDraw
    rows, os_ = [], span_dir or os.path.join(out_dir, "spans"); os.makedirs(os_, exist_ok=True)
    for m in moments[:n]:
        a, b, p = m["start_s"], m["end_s"], m["peak_s"]
        span = os.path.join(os_, f"r{m['rank']:02d}_{a:.1f}_{b:.1f}.mp4")
        if not os.path.exists(span):
            if local_video: subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(a), "-i", local_video, "-t", str(b - a), "-vf", f"scale=-2:{height}", "-an", span], check=True)
            else: src.fetch_span(a, b, span, height)
        tiles = []
        for t in (a + 0.5, max(a, p - 2), min(b - 0.2, p + 1), b - 1):
            fn = span + f".{t:.1f}.jpg"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, t - a):.2f}", "-i", span, "-frames:v", "1", "-vf", "scale=320:-2", fn], check=False)
            if os.path.exists(fn): tiles.append((t, Image.open(fn).convert("RGB")))
        if not tiles: continue
        h = max(im.height for _t, im in tiles); row = Image.new("RGB", (320 * 4, h + 34), (20, 20, 20)); d = ImageDraw.Draw(row)
        for i, (t, im) in enumerate(tiles):
            row.paste(im, (320 * i, 34)); d.text((320 * i + 4, 36), f"{t:.1f}s", fill=(255, 255, 0))
        d.text((4, 2), f"#{m['rank']} {a:.1f}-{b:.1f}s peak {p:.1f} score {m['score']} [{m['kind']}]", fill=(255, 255, 255))
        d.text((4, 17), m["why"][:150], fill=(180, 220, 255))
        rows.append(row)
    if not rows: return None
    W = max(r.width for r in rows); H = sum(r.height for r in rows); sheet = Image.new("RGB", (W, H), (0, 0, 0)); y = 0
    for r in rows: sheet.paste(r, (0, y)); y += r.height
    p = os.path.join(out_dir, "contact_sheet.jpg"); sheet.save(p, quality=85); return p


def recombine(a, card):
    """candidates.json + words.json (+ chat) of an earlier run -> moments again with a new card / combine cfg."""
    from .combine import combine
    from .chat_heat import clean
    rd = lambda f: json.load(open(os.path.join(a.out, f))) if os.path.exists(os.path.join(a.out, f)) else None
    cands, words, rep = rd("candidates.json") or [], rd("words.json"), rd("report.json") or {}
    chat = []
    if a.chat:
        js = json.load(open(a.chat)); raw = js["messages"] if isinstance(js, dict) else js
        chat = [(t + a.chat_offset, u, x) for t, u, x in clean(raw)]
    src = rep.get("source") or {}
    cfg = json.loads(a.cfg) if a.cfg else {}
    moments, dropped = combine(cands, f"{src.get('platform', 'file')}:{src.get('id')}", float(src.get("duration") or 0), card, words, [],
                               cfg.get("_combine"), url=src.get("url"), chat=chat)
    suf = "_" + os.path.splitext(os.path.basename(a.card))[0] if a.card else ""
    json.dump(moments, open(os.path.join(a.out, f"moments_recombined{suf}.json"), "w"), indent=1)
    json.dump(dropped, open(os.path.join(a.out, f"moments_dropped_recombined{suf}.json"), "w"), indent=1)
    print(json.dumps({"moments": [(m["start_s"], m["end_s"], m["peak_s"], m["score"], m.get("flags")) for m in moments],
                      "banned": [(m["start_s"], m["dropped"][:120]) for m in dropped if m["dropped"].startswith("card bans")]}, indent=1))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m bulk.finders")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--url"); r.add_argument("--out", required=True); r.add_argument("--card")
    r.add_argument("--finders"); r.add_argument("--range", nargs=2, type=float); r.add_argument("--audio"); r.add_argument("--proxy"); r.add_argument("--chat")
    r.add_argument("--heatmap"); r.add_argument("--song"); r.add_argument("--sheet", type=int, default=0); r.add_argument("--sheet-video")
    r.add_argument("--cfg", help="json: {finder: cfg, '_combine': cfg}")
    r.add_argument("--cache", help="where fetched audio / proxy / spans go (default OUT/cache)")
    l = sub.add_parser("list"); l.add_argument("--url", required=True); l.add_argument("--must", action="append"); l.add_argument("--not", dest="not_", action="append")
    l.add_argument("--newer"); l.add_argument("--limit", type=int, default=20)
    rc = sub.add_parser("recombine"); rc.add_argument("--out", required=True); rc.add_argument("--card"); rc.add_argument("--chat"); rc.add_argument("--cfg")
    rc.add_argument("--chat-offset", type=float, default=0.0)
    sub.add_parser("caps")
    a = ap.parse_args(argv)
    if a.cmd == "caps": print(json.dumps(capabilities(), indent=1)); return 0
    if a.cmd == "list":
        src = open_source(a.url, ".src_cache")
        items = src.list_items({"must": a.must or [], "not": a.not_ or [], "newer_than": a.newer}, a.limit)
        print(json.dumps({"via": getattr(src, "list_via", src.platform), "items": [i.to_dict() for i in items]}, indent=1)); return 0
    card = json.load(open(a.card)) if a.card else {}
    if a.cmd == "recombine": return recombine(a, card)
    finders = a.finders.split(",") if a.finders else (card.get("finder") or ["chat_heat", "laughs", "screams", "speech", "replay_heat"])
    cfg = json.loads(a.cfg) if a.cfg else {}
    os.makedirs(a.out, exist_ok=True)
    cache = a.cache or os.path.join(a.out, "cache")
    src = open_source(a.url, cache) if a.url else None
    files = {k: v for k, v in (("audio", a.audio), ("proxy", a.proxy), ("chat", a.chat), ("heatmap", a.heatmap)) if v}
    t = time.time()
    ctx = Context(src, cache, *(a.range or (0, None)), card=card, files=files)
    moments, dropped, cands, series, rep = run_all(ctx, finders, {k: v for k, v in cfg.items() if not k.startswith("_")}, cfg.get("_combine"), a.song)
    rep["wall_s"] = round(time.time() - t, 1)
    dump = lambda o, f: json.dump(o, open(os.path.join(a.out, f), "w"), indent=1)
    dump(moments, "moments.json"); dump(dropped, "moments_dropped.json"); dump(cands, "candidates.json")
    if ctx.words: dump(ctx.words, "words.json")
    json.dump(series, open(os.path.join(a.out, "series.json"), "w"))
    if a.sheet and moments:
        t2 = time.time(); rep["contact_sheet"] = contact_sheet(src, moments, a.out, a.sheet, local_video=a.sheet_video, span_dir=os.path.join(cache, "spans"))
        rep["sheet_wall_s"] = round(time.time() - t2, 1)
    dump(rep, "report.json")
    print(json.dumps({"moments": len(moments), "candidates": len(cands), "finders": {k: {x: v[x] for x in ("candidates", "cpu_s", "wall_s") if x in v} | ({"skipped": v["skipped"]} if "skipped" in v else {}) | ({"error": v["error"]} if "error" in v else {})
                                                                               for k, v in rep["finders"].items()}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
