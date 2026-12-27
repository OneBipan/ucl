"""Moment finders v2: scored candidate spans from a source, through one context, then one combiner.

  ctx = Context(source, workdir, t0, t1, card, files)   # lazily fetches audio / proxy / chat / heatmap ONCE
  run_all(ctx, ["chat_heat", "laughs", "speech"]) -> moments, dropped, report

Finder names a card may list (CARD_SCHEMA `finder`): chat_heat, laughs, cheers, screams (= audio_tags with those kinds),
speech, replay_heat, visual_scenic, beats (helper: needs the card's song), whole_file.
Each finder's CPU seconds (self + children) and wall seconds are measured and reported per hour of analysed source."""
import json, os, resource, time

from . import chat_heat, audio_tags, speech, replay_heat, visual_scenic, whole_file, beats
from .combine import combine, card_length

FINDERS = {"chat_heat": chat_heat, "audio_tags": audio_tags, "speech": speech, "replay_heat": replay_heat, "visual_scenic": visual_scenic,
           "whole_file": whole_file}
ALIASES = {"laughs": ("audio_tags", "laugh"), "cheers": ("audio_tags", "cheer"), "screams": ("audio_tags", "scream")}
ORDER = ["chat_heat", "replay_heat", "audio_tags", "visual_scenic", "whole_file", "speech"]     # speech last: scope 'around' uses the others


def cpu():
    a = resource.getrusage(resource.RUSAGE_SELF); b = resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


class Context:
    def __init__(self, source, workdir, t0=0.0, t1=None, card=None, files=None):
        self.src = source; self.workdir = workdir; os.makedirs(workdir, exist_ok=True)
        self.card = card or {}; self.files = files or {}
        m = source.meta() if source else {"duration": float(self.files.get("duration") or 0), "id": "local"}
        self.meta = m; self.total = float(m.get("duration") or 0)
        if not self.total and self.files.get("heatmap"):           # duration from a provided heatmap (last segment end)
            try: self.total = float(json.load(open(self.files["heatmap"]))[-1]["end_time"]); self.meta = dict(m, duration=self.total)
            except Exception: pass
        if not self.total and self.files.get("audio"):
            from ..sources.base import probe_duration
            self.total = probe_duration(self.files["audio"]); self.meta = dict(m, duration=self.total)
        self.t0 = float(t0 or 0.0); self.t1 = float(t1) if t1 else self.total
        self.dur = max(0.0, self.t1 - self.t0)
        self.words, self.cuts, self.prior = None, [], []
        self._audio = self._proxy = self._chat = self._heat = None
        self.fetch = {}

    def rng(self):
        """(a, b) for a partial range, (None, None) for the whole item."""
        return (self.t0, self.t1) if (self.t0 > 0 or (self.total and self.t1 < self.total - 0.5)) else (None, None)

    def _timed(self, name, fn):
        t, c0 = time.time(), cpu(); r = fn(); self.fetch[name] = {"wall_s": round(time.time() - t, 1), "cpu_s": round(cpu() - c0, 1)}; return r

    def audio(self):
        if self._audio is None:
            p = self.files.get("audio")
            if not p:
                p = os.path.join(self.workdir, f"audio_{int(self.t0)}_{int(self.t1)}.wav")
                if not os.path.exists(p): self._timed("audio", lambda: self.src.fetch_audio(p, *self.rng()))
            self._audio = p
        return self._audio

    def proxy(self, fps=4):
        if self._proxy is None:
            p = self.files.get("proxy")
            if not p:
                p = os.path.join(self.workdir, f"proxy_{int(self.t0)}_{int(self.t1)}_{fps}fps.mp4")
                if not os.path.exists(p): self._timed("proxy", lambda: self.src.fetch_proxy(p, 144, fps, *self.rng()))
            self._proxy = p
        return self._proxy

    def chat(self):
        if self._chat is None:
            p = self.files.get("chat")
            if p:
                with open(p, encoding="utf-8") as f: js = json.load(f)
                raw = js["messages"] if isinstance(js, dict) else js
            else:
                raw = self._timed("chat", lambda: self.src.fetch_chat(a=self.t0, b=self.t1) if self.src.platform in ("kick", "twitch") else self.src.fetch_chat())
            self._chat = [(t - self.t0, u, x) for t, u, x in raw if self.t0 <= t < self.t1]
        return self._chat

    def heatmap(self):
        if self._heat is None:
            p = self.files.get("heatmap")
            if p:
                with open(p) as f: self._heat = json.load(f)
            else: self._heat = self._timed("heatmap", self.src.fetch_heatmap)
        return self._heat


def plan(card_finders):
    """Card finder list -> [(module name, cfg)] (laughs/cheers/screams fold into one audio_tags run)."""
    out, kinds = {}, []
    for f in card_finders or []:
        if f in ALIASES: kinds.append(ALIASES[f][1]); out.setdefault("audio_tags", {})
        elif f in FINDERS: out.setdefault(f, {})
    if "audio_tags" in out and kinds: out["audio_tags"]["kinds"] = sorted(set(kinds))
    return [(k, out[k]) for k in ORDER if k in out]


def run_all(ctx, card_finders, cfgs=None, combine_cfg=None, song=None):
    cfgs = cfgs or {}; report = {"finders": {}, "source": ctx.meta, "range": [ctx.t0, ctx.t1], "card_length": card_length(ctx.card)}
    cands, series = [], {}
    for name, base_cfg in plan(card_finders):
        cfg = dict(base_cfg, **(cfgs.get(name) or {}))
        t, c0 = time.time(), cpu()
        ctx.prior = list(cands)
        try: out = FINDERS[name].run(ctx, cfg)
        except Exception as ex: out = {"candidates": [], "series": {}, "info": {"error": f"{type(ex).__name__}: {str(ex)[:300]}"}}
        wall, cs = time.time() - t, cpu() - c0
        hours = max(ctx.dur / 3600.0, 1e-6)
        report["finders"][name] = dict(out.get("info") or {}, candidates=len(out["candidates"]), wall_s=round(wall, 1), cpu_s=round(cs, 1),
                                       cpu_s_per_source_hour=round(cs / hours, 1))
        cands += out["candidates"]; series.update(out.get("series") or {})
    bar_s = None
    if song and "beats" in (card_finders or []):
        t, c0 = time.time(), cpu(); bt = beats.analyse(song); bar_s = bt["bar_s"]
        report["beats"] = dict({k: v for k, v in bt.items() if k not in ("beats", "downbeats")}, n_beats=len(bt["beats"]), cpu_s=round(cpu() - c0, 1))
    report["fetch"] = ctx.fetch
    sid = f"{ctx.meta.get('platform', 'file')}:{ctx.meta.get('id')}"
    moments, dropped = combine(cands, sid, ctx.total, ctx.card, ctx.words, ctx.cuts, combine_cfg, bar_s)
    report["candidates"] = len(cands); report["moments"] = len(moments); report["dropped"] = len(dropped)
    return moments, dropped, cands, series, report
