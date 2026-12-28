"""EDL -> ffmpeg argv (one pass: video graph + audio graph + encode) and the audio-only loudness measurement pass.

Video: each source span opened once (-ss in -t len -i src; a freeze span = one decoded frame looped to its length) ->
setpts -> concat -> optional source crop / prescale -> layout (bulk/render/layouts.py, canvas W x H of the EDL: 9:16,
16:9, 1:1, 4:5) -> static_motion (still spans drift) -> layer zoom / shake -> plan
graphics (progress bar, flash) -> zoom_punch -> edit effects (render.fx) -> ASS (title, captions, text graphics) -> emoji
PNG overlays -> [vo] (+ video fade of the ending).
Audio: source spans (concat when back to back, else delayed + mixed) -> gain -> mutes -> SFX cues (ducked) -> music ->
bleeps -> loudness master -> [ao] (+ audio fade of the ending). Loudness two-pass: pass 1 measures the mixed audio
(-vn, loudnorm print_format=json), pass 2 applies loudnorm with the measured values (linear) then the limiter.
Encode: libx264 veryfast crf 20 yuv420p, the plan fps, AAC 160k, +faststart, -t duration; all cores (threads)."""
import os

from . import fx as FX, layouts as LY


class Inputs:
    def __init__(self): self.args, self.keys = [], {}

    def span(self, path, a, dur, still=False):
        k = (path, round(a, 3), round(dur, 3), still, len(self.keys) if still else 0)
        if k not in self.keys:
            self.keys[k] = len(self.keys)
            self.args += (["-ss", f"{a:.3f}", "-i", path] if still else ["-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", path])
        return self.keys[k]

    def file(self, path, loop=False, stream_loop=False, ignore_loop=False):
        """loop: a still image looped; stream_loop: a clip looped forever (filler); ignore_loop: an animated GIF looped."""
        k = (path, "file", loop, stream_loop, ignore_loop)
        if k not in self.keys:
            self.keys[k] = len(self.keys)
            pre = ["-loop", "1"] if loop else (["-stream_loop", "-1"] if stream_loop else (["-ignore_loop", "0"] if ignore_loop else []))
            self.args += pre + ["-i", path]
        return self.keys[k]


def _len(c): return round(float(c["out"]) - float(c["in"]), 3)


def contiguous(spans):
    t = 0.0
    for c in spans:
        if abs(float(c["at"]) - t) > 0.002: return False
        t += _len(c)
    return True


def video_graph(edl, I, ass_path=None, ems=()):
    cv = edl["canvas"]; W, H, fps = cv["w"], cv["h"], cv["fps"]; D = float(edl["duration"]); V = edl["video"]; src = edl["source"]["path"]
    if not contiguous(V["spans"]): raise ValueError("video spans must be back to back from 0 (layout layer)")
    f = []
    norm = ""                                                  # card path: spans from several files -> one size / fps / sar
    if V.get("normalize") or any(c.get("src") for c in V["spans"]):
        sw, sh = int(edl["source"]["w"]), int(edl["source"]["h"])
        norm = f",scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=bicubic,crop={sw}:{sh},fps={fps},setsar=1"
    for k, c in enumerate(V["spans"]):
        n = _len(c); sp = c.get("src") or src
        if c.get("freeze"):
            i = I.span(sp, float(c["in"]), n, still=True); nf = max(1, int(round(n * fps)))
            # loop first, then size: fps= on a lone frame emits nothing (O03 2026-12-28: the 1.5 s freeze vanished, video 1.5 s short)
            nz = norm.replace(f",fps={fps}", "")
            f.append(f"[{i}:v]trim=end_frame=1,setpts=PTS-STARTPTS,loop=loop={nf - 1}:size=1:start=0,setpts=N/({fps}*TB){nz}[v{k}]")
        else:
            i = I.span(sp, float(c["in"]), n); f.append(f"[{i}:v]setpts=PTS-STARTPTS{norm}[v{k}]")
    lc, ps = V.get("crop"), V.get("prescale")
    f.append("".join(f"[v{k}]" for k in range(len(V["spans"]))) + f"concat=n={len(V['spans'])}:v=1:a=0"
             + (f",crop={lc[2]}:{lc[3]}:{lc[0]}:{lc[1]}" if lc else "") + (f",scale={ps[0]}:{ps[1]}:flags=lanczos" if ps else "") + "[vc]")
    f += LY.build(edl["layout"], fps, "vc", "st", W, H, add_file=lambda p, stream_loop=False: I.file(p, stream_loop=stream_loop)); last = "st"
    for k, op in enumerate(o for o in edl.get("effects") or [] if o["op"] == "static_motion"):   # on the picture, under every graphic
        ch, last = FX.static_motion(last, op, W, H, fps, k); f += ch
    for k, op in enumerate(o for o in edl.get("effects") or [] if o["op"] == "layer_zoom"):
        ch, last = FX.layer_motion(last, op, W, H, D, fps, f"lz{k}"); f += ch
    gs = edl.get("graphics") or []
    for gi, g in enumerate(gs):
        if g["id"] == "progress_bar": ch, last = FX.progress_bar(last, g, W, D, fps, gi); f += ch
        elif g["id"] == "flash": ch, last = FX.flash(last, g, W, H, fps, gi); f += ch
    for gi, g in enumerate(gs):
        if g["id"] == "zoom_punch": ch, last = FX.zoom_punch(last, g, W, H, fps, gi); f += ch
    for k, op in enumerate(o for o in edl.get("effects") or [] if o["op"] in FX.EFFECT_OPS and o["op"] != "static_motion"):
        ch, last = FX.effect(last, op, W, H, fps, k); f += ch
    if ass_path:
        fd = edl.get("fonts_dir")
        f.append(f"[{last}]ass='{ass_path}'" + (f":fontsdir='{fd}'" if fd else "") + "[txt]"); last = "txt"
    em = [{"png": g["params"]["png"], "x": g["params"]["x"], "y": g["params"]["y"], "size": g["params"]["size"], "t0": g["t0"], "t1": g["t1"]}
          for g in gs if g["id"] == "emoji_inline"] + list(ems)
    ch, last = FX.overlays(last, em, I.file); f += ch
    for k, lg in enumerate(edl.get("logos") or []):           # brand logos (card brand.logo): PNG, or a looping GIF / clip
        anim = str(lg["file"]).lower().endswith((".gif", ".webm", ".mov", ".apng"))
        i = I.file(lg["file"], ignore_loop=anim and str(lg["file"]).lower().endswith(".gif"), stream_loop=anim and not str(lg["file"]).lower().endswith(".gif"))
        op = float(lg.get("opacity", 1.0)); en = f":enable='between(t,{float(lg['t0']):.3f},{float(lg['t1']):.3f})'" if lg.get("t0") is not None else ""
        f.append(f"[{i}:v]fps={fps},scale={int(lg['w'])}:-2:flags=lanczos,format=rgba" + (f",colorchannelmixer=aa={op:.2f}" if op < 1 else "") + f",setpts=PTS-STARTPTS[lg{k}]")
        f.append(f"[{last}][lg{k}]overlay=x={int(lg['x'])}:y={int(lg['y'])}:shortest=0:eof_action=repeat{en}[lgo{k}]"); last = f"lgo{k}"
    fade = float(((edl.get("audio") or {}).get("fade") or {}).get("video_s") or 0)
    f.append(f"[{last}]null[vo]")
    return f, fade


# each source span's audio is laid on its own timestamps: a source whose audio packets carry more (or fewer) samples than
# their timestamps span (overlapping / gapped packet times, seen in a cut segment of the sim source 2026-12-25: 19.06 s of
# samples in an 18.54 s span) otherwise reaches the mux with extra samples: audio runs late against the video, the clip's
# audio outlasts its duration and the ending fade lands on the wrong sound. async=1 pads / drops to the timestamps (a
# clean source is unchanged: its samples already match).
A_SYNC = "aresample=48000:async=1:first_pts=0"


def song_chain(A, I, D, out="song"):
    """audio.song {file, offset, gain_db, fade_in, fade_out} -> filter line [out] (stereo 48 k, exactly D s)."""
    sg = A["song"]; off = float(sg.get("offset") or 0); i = I.span(sg["file"], off, D + 0.05)
    fo = float(sg.get("fade_out", 0.3)); fi = float(sg.get("fade_in", 0.03))
    return [f"[{i}:a]asetpts=PTS-STARTPTS,{A_SYNC},aformat=channel_layouts=stereo,volume={float(sg.get('gain_db') or 0):.2f}dB,"
            f"afade=t=in:d={fi:.3f},afade=t=out:st={max(0.0, D - fo):.3f}:d={fo:.3f},apad=whole_dur={D:.3f},atrim=0:{D:.3f}[{out}]"]


def audio_graph(edl, I):
    """-> (filter lines ending in [am] = the mixed, unmastered audio, D). audio.mode: original (source spans), song_replace
    (the song snippet only; the edit is cut to it), music_bed (source + song under it, ducked by the speech with
    sidechaincompress when audio.song.duck), mute (a silent stereo track: the posting app adds the official sound)."""
    A = edl["audio"]; D = float(edl["duration"]); src = edl["source"]["path"]; f = []
    mode = A.get("mode") or "original"
    if mode == "mute":
        return [f"anullsrc=r=48000:cl=stereo,atrim=0:{D:.3f}[am]"], D
    if mode == "song_replace":
        f += song_chain(A, I, D, "a0m"); cur = "a0m"
        f.append(f"[{cur}]anull[am]"); return f, D
    spans = A["spans"]
    if not spans: raise ValueError("no audio spans (silent clips are not supported)")
    idx = [I.span(c.get("src") or src, float(c["in"]), _len(c)) for c in spans]
    if contiguous(spans):
        for k, i in enumerate(idx): f.append(f"[{i}:a]asetpts=PTS-STARTPTS,{A_SYNC}[a{k}]")
        f.append("".join(f"[a{k}]" for k in range(len(idx))) + f"concat=n={len(idx)}:v=0:a=1,apad=whole_dur={D:.3f}[a0m]")
    else:
        for k, (i, c) in enumerate(zip(idx, spans)):
            ms = int(round(float(c["at"]) * 1000)); n = _len(c)
            f.append(f"[{i}:a]asetpts=PTS-STARTPTS,{A_SYNC},aformat=channel_layouts=stereo,afade=t=in:d=0.01,"
                     f"afade=t=out:st={max(0, n - 0.01):.3f}:d=0.01,adelay={ms}|{ms}[a{k}]")
        f.append("".join(f"[a{k}]" for k in range(len(idx))) + f"amix=inputs={len(idx)}:normalize=0:duration=longest,apad=whole_dur={D:.3f}[a0m]")
    cur = "a0m"
    if A.get("gain_db"): f.append(f"[{cur}]volume={float(A['gain_db']):.2f}dB[ag]"); cur = "ag"
    if A.get("mutes"):
        en = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in A["mutes"]); f.append(f"[{cur}]volume=0:enable='{en}'[amu]"); cur = "amu"
    ch, cur = FX.sfx_mix(cur, A.get("sfx") or [], I.file); f += ch
    if mode == "music_bed":
        f += song_chain(A, I, D, "bed")
        if (A.get("song") or {}).get("duck", True):
            f.append(f"[{cur}]aformat=channel_layouts=stereo,asplit[bvoice][bkey]")     # ([vo] is the video output label)
            f.append("[bed][bkey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[bedd]")
            f.append("[bvoice][bedd]amix=inputs=2:normalize=0:duration=first[abed]")
        else: f.append(f"[{cur}]aformat=channel_layouts=stereo[bvoice]"); f.append("[bvoice][bed]amix=inputs=2:normalize=0:duration=first[abed]")
        cur = "abed"
    m = A.get("music")
    if m:
        i = I.file(m["file"])
        f.append(f"[{i}:a]atrim=0:{D:.3f},aresample=48000,aformat=channel_layouts=stereo,volume={m.get('gain_db', -18):.1f}dB[mus]")
        f.append(f"[{cur}][mus]amix=inputs=2:normalize=0:duration=first[amx]"); cur = "amx"
    if A.get("bleeps"):
        en = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in A["bleeps"])
        f.append(f"[{cur}]volume=0:enable='{en}'[abm]")
        f.append(f"sine=frequency=1000:sample_rate=48000:duration={D:.3f},volume=2,volume='{en}':eval=frame[abp]")
        f.append("[abm][abp]amix=inputs=2:normalize=0:duration=first[abx]"); cur = "abx"
    f.append(f"[{cur}]anull[am]")
    return f, D


def master_filter(T, measured=None):
    """Loudness master [am] -> [ao]. measured (pass 1 loudnorm json) -> linear second pass with those values."""
    I, tp = float(T.get("lufs", -14)), float(T.get("tp", -1.5))
    ln = f"loudnorm=I={I:g}:TP={tp:g}:LRA=11"
    if measured:
        ln += (f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}"
               f":measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true")
    tail = ln + ",aresample=48000" + (f",volume={float(T['post_gain_db']):.2f}dB" if T.get("post_gain_db") else "")
    return f"[am]{tail},alimiter=limit={T.get('limit', 0.75)}:level=false[ao]"


def measure_cmd(edl):
    """Pass 1: audio only, loudnorm analysis (json on stderr)."""
    I = Inputs(); af, D = audio_graph(edl, I); T = (edl["audio"].get("target") or {})
    af.append(f"[am]loudnorm=I={float(T.get('lufs', -14)):g}:TP={float(T.get('tp', -1.5)):g}:LRA=11:print_format=json[ao]")
    vargs = []
    for a in I.args: vargs.append(a)
    return ["ffmpeg", "-hide_banner", "-nostats", "-y"] + vargs + ["-filter_complex", ";".join(af), "-map", "[ao]", "-t", f"{D:.3f}", "-vn", "-f", "null", "-"]


def render_cmd(edl, out, threads, ass_path=None, ems=(), measured=None):
    I = Inputs()
    vf, vfade = video_graph(edl, I, ass_path, ems)
    af, D = audio_graph(edl, I)
    if (edl["audio"].get("mode") or "original") == "mute": af.append("[am]anull[ao]")
    else: af.append(master_filter(edl["audio"].get("target") or {}, measured))
    fps = edl["canvas"]["fps"]; th = str(int(threads))
    cmd = ["ffmpeg", "-v", "error", "-y"] + I.args + ["-filter_complex", ";".join(vf + af), "-filter_complex_threads", th, "-threads", th,
           "-map", "[vo]", "-map", "[ao]", "-t", f"{D:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-r", str(fps), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out]
    fd = (edl.get("audio") or {}).get("fade") or {}
    if float(fd.get("audio_s") or 0) > 0 or vfade > 0:
        from .. import endings as EN
        cmd, rep = EN.add_fades(cmd, D, float(fd.get("audio_s") or 0), vfade)
    else: rep = {}
    return cmd, rep


def parse_loudnorm(stderr):
    """Last JSON block of a loudnorm print_format=json run -> dict, or None."""
    import json
    k = stderr.rfind("{"); j = stderr.rfind("}")
    if k < 0 or j < k: return None
    try:
        d = json.loads(stderr[k:j + 1])
        return d if "input_i" in d else None
    except ValueError: return None
