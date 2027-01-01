"""Moment finders v2: scored candidate spans from a source, through one context, then one combiner.

  ctx = Context(source, workdir, t0, t1, card, files)   # lazily fetches audio / proxy / chat / heatmap ONCE
  run_all(ctx, ["chat_heat", "laughs", "speech"]) -> moments, dropped, report

Finder names a card may list (CARD_SCHEMA `finder`): chat_heat, laughs, cheers, screams (= audio_tags with those kinds),
audio_transient (= impacts / crashes: sound hits + loudness vs the last 120 s, no model), speech, replay_heat,
visual_scenic, beats (helper: needs the card's song), whole_file, action_windows (loud + moving + few words; opt-in),
viewer_clips (Twitch / Kick clips viewers made on this VOD, weighted by views; opt-in, HTTP only).
Each finder's CPU seconds (self + children) and wall seconds are measured and reported per hour of analysed source."""
import json, os, resource, time

from . import chat_heat, audio_tags, audio_transient, speech, replay_heat, visual_scenic, whole_file, beats, voice_gate, action_windows, viewer_clips
from .combine import combine, card_length

FINDERS = {"chat_heat": chat_heat, "audio_tags": audio_tags, "audio_transient": audio_transient, "speech": speech, "replay_heat": replay_heat, "visual_scenic": visual_scenic,
           "whole_file": whole_file, "action_windows": action_windows, "viewer_clips": viewer_clips}
ALIASES = {"laughs": ("audio_tags", "laugh"), "cheers": ("audio_tags", "cheer"), "screams": ("audio_tags", "scream")}
ALIASES_MOD = {"impacts": "audio_transient", "crashes": "audio_transient"}      # card names for the sound-hit finder
ORDER = ["chat_heat", "viewer_clips", "replay_heat", "audio_tags", "audio_transient", "visual_scenic", "whole_file", "speech", "action_windows"]
# speech after the others: scope 'around' uses them; action_windows after speech: it reads the transcript's word rate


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
        self.words, self.cuts, self.prior, self.series = None, [], [], {}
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

    def audio_segments(self, scope="all", around_s=30, merge_gap=5):
        """[(abs_offset_s, wav)] to analyse. scope 'all' = the whole range (one fetch); 'around' = only +-around_s windows
        around earlier finders' candidates, each fetched on its own (moment-first: a 3 h stream costs minutes of audio).
        Falls back to 'all' when there is nothing earlier to look around."""
        if scope != "around" or not self.prior or self.files.get("audio"):
            if scope == "around" and self.files.get("audio") and self.prior:          # local file: cut windows from it, no fetch
                return [(a, w) for a, w in self._windows_from_file(around_s, merge_gap)]
            return [(self.t0, self.audio())]
        out = []
        for a, b in self._windows(around_s, merge_gap):
            p = os.path.join(self.workdir, f"audio_w_{int(a)}_{int(b)}.wav")
            if not os.path.exists(p): self._timed(f"audio_w_{int(a)}", lambda: self.src.fetch_audio(p, a, b))
            out.append((a, p))
        self.fetch["audio_windows_s"] = round(sum(b - a for a, b in self._windows(around_s, merge_gap)), 1)
        return out

    def _windows(self, around_s, merge_gap):
        # around the candidate's whole evidence (peak .. end of the chat burst / laugh), not only its peak: a reaction
        # that keeps going (a chat burst that runs on, a second punchline after the first) stays inside the window.
        # The window runs longer AFTER (1.5 x) than before: what is said right after the burst (the follow-up line, the
        # "oh my god") is part of the reaction.
        w = sorted((max(self.t0, min(c["peak_s"], c.get("start_s", c["peak_s"])) - around_s),
                    min(self.t1, max(c["peak_s"], min(c.get("end_s", c["peak_s"]), c["peak_s"] + 60)) + 1.5 * around_s)) for c in self.prior)
        m = []
        for a, b in w:
            if m and a <= m[-1][1] + merge_gap: m[-1][1] = max(m[-1][1], b)
            else: m.append([a, b])
        return [tuple(x) for x in m]

    def _windows_from_file(self, around_s, merge_gap):
        from ..sources.base import ffmpeg_audio
        for a, b in self._windows(around_s, merge_gap):
            p = os.path.join(self.workdir, f"audio_fw_{int(a)}_{int(b)}.wav")
            if not os.path.exists(p): ffmpeg_audio(self.files["audio"], p, a - self.t0, b - self.t0)
            yield a, p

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


def _wav(path, workdir):
    """Any audio file -> 22.05 kHz mono WAV (beats reads WAV)."""
    if path.lower().endswith(".wav"): return path
    from ..sources.base import ffmpeg_audio
    out = os.path.join(workdir, os.path.basename(path) + ".22k.wav")
    if not os.path.exists(out): ffmpeg_audio(path, out, sr=22050)
    return out


def plan(card_finders):
    """Card finder list -> [(module name, cfg)] (laughs/cheers/screams fold into one audio_tags run)."""
    out, kinds = {}, []
    for f in card_finders or []:
        if f in ALIASES: kinds.append(ALIASES[f][1]); out.setdefault("audio_tags", {})
        elif f in ALIASES_MOD: out.setdefault(ALIASES_MOD[f], {})
        elif f in FINDERS: out.setdefault(f, {})
    if "audio_tags" in out and kinds: out["audio_tags"]["kinds"] = sorted(set(kinds))
    return [(k, out[k]) for k in ORDER if k in out]


def run_all(ctx, card_finders, cfgs=None, combine_cfg=None, song=None):
    cfgs = cfgs or {}; report = {"finders": {}, "source": ctx.meta, "range": [ctx.t0, ctx.t1], "card_length": card_length(ctx.card)}
    cands, series = [], {}
    for name, base_cfg in plan(card_finders):
        cfg = dict(base_cfg, **(cfgs.get(name) or {}))
        t, c0 = time.time(), cpu()
        ctx.prior = list(cands); ctx.series = dict(series)          # later finders (speech) read earlier curves for agreement
        try: out = FINDERS[name].run(ctx, cfg)
        except Exception as ex: out = {"candidates": [], "series": {}, "info": {"error": f"{type(ex).__name__}: {str(ex)[:300]}"}}
        wall, cs = time.time() - t, cpu() - c0
        hours = max(ctx.dur / 3600.0, 1e-6)
        report["finders"][name] = dict(out.get("info") or {}, candidates=len(out["candidates"]), wall_s=round(wall, 1), cpu_s=round(cs, 1),
                                       cpu_s_per_source_hour=round(cs / hours, 1))
        cands += out["candidates"]; series.update(out.get("series") or {})
    vg = dict((ctx.card.get("voice_gate") or {}), **(cfgs.get("voice_gate") or {}))
    if "speech" in report["finders"] and vg.get("on", True):      # streamer vs game audio: re-weight laugh / cheer / speech
        t, c0 = time.time(), cpu()
        try: info = voice_gate.apply(ctx, cands, vg)
        except Exception as ex: info = {"error": f"{type(ex).__name__}: {str(ex)[:300]}"}
        cs = cpu() - c0
        report["voice_gate"] = dict(info, wall_s=round(time.time() - t, 1), cpu_s=round(cs, 1), cpu_s_per_source_hour=round(cs / max(ctx.dur / 3600.0, 1e-6), 1))
    bar_s = None
    if not song and "beats" in (card_finders or []):
        sf = ((ctx.card.get("audio") or {}).get("song_files") or [(ctx.card.get("audio") or {}).get("song_file")])
        song = next((f for f in sf if f and os.path.exists(f)), None)
        if not song: report["beats"] = {"skipped": "no song file on disk (card audio.song_files / --song)"}
    if song and "beats" in (card_finders or []):
        t, c0 = time.time(), cpu(); bt = beats.analyse(_wav(song, ctx.workdir)); bar_s = bt["bar_s"]
        report["beats"] = dict({k: v for k, v in bt.items() if k not in ("beats", "downbeats")}, n_beats=len(bt["beats"]), cpu_s=round(cpu() - c0, 1))
    report["fetch"] = ctx.fetch
    sid = f"{ctx.meta.get('platform', 'file')}:{ctx.meta.get('id')}"
    chat_abs = [(t + ctx.t0, u, x) for t, u, x in (ctx._chat or [])]
    moments, dropped = combine(cands, sid, ctx.total, ctx.card, ctx.words, ctx.cuts, combine_cfg, bar_s, url=ctx.meta.get("url"), chat=chat_abs)
    report["candidates"] = len(cands); report["moments"] = len(moments); report["dropped"] = len(dropped)
    return moments, dropped, cands, series, report
