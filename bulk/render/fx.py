"""Effects, graphics and SFX of the repo renderer (filter text only; stdlib).

Plan graphics the engine draws today and the repo renderer draws the same way:
  progress_bar (solid colour bar growing left to right; style cyan_yellow = gradient on a dark track), flash (white
  colour layer fading out), zoom_punch (whole frame scaled up and back by sin over its span), layer zoom / shake (the layout
  layer's keyframed zoom about the picture centre, PlanComp shake), emoji / title-emoji PNG overlays.
Edit effects (render.fx.*, default off; EDL `effects` ops; no trigger planner yet, so nothing places them unless an EDL
carries them): punch_in (scale + crop, eval=frame, ease), shake (decaying sin/cos crop offset), flash_fx (white flash),
grade (eq contrast / saturation / gamma over the whole clip), static_motion (render.static_motion: slow drift where a panel
stands still; spans found by bulk/render/avoid.static_spans on a probe of the layout, independent of render.fx.enabled).
SFX: EDL `audio.sfx` cues {file, t, len, gain_db}: each trimmed, faded out, delayed to t and mixed; the speech is ducked to
0.63 while a cue plays (engine rule). Library-picked SFX (render.sfx.*) are plumbing only: no assets in the repo yet."""

BAR_STYLES = {"cyan_yellow": ("2EE6FF", "FFE600", 0.85)}


def pw_expr(kf, tv):
    """piecewise-linear keyframes [[t, v], ...] -> expression in tv, clamped at both ends."""
    kf = sorted(kf)
    if len(kf) == 1: return f"{kf[0][1]}"
    e = f"{kf[-1][1]}"
    for (a, va), (b, vb) in reversed(list(zip(kf, kf[1:]))):
        seg = f"{va}" if b - a < 1e-6 else f"({va}+({vb}-({va}))*({tv}-{a})/{b - a:.4f})"
        e = f"if(lt({tv},{b}),{seg},{e})"
    return f"if(lt({tv},{kf[0][0]}),{kf[0][1]},{e})"


def shake_expr(sh, fps, tv, axis):
    ln = sh.get("len_frames", 12); amp = sh["amp"]; terms = []
    for at in sh["at"]:
        l = f"(round(({tv})*{fps})-{int(round(at * fps))})"
        f = f"sin({l}*2.7)" if axis == "x" else f"cos({l}*3.3)"
        terms.append(f"if(between({l},0,{ln - 1}),{f}*{amp}*(1-{l}/{ln}),0)")
    return "+".join(terms) or "0"


def zoom_region(base, R, A, B, zexpr, sx, sy, fps, lab):
    """Region R of [base] over A..B scaled about its centre by zexpr(TT) and shifted (sx, sy)(TT); outside A..B untouched."""
    T_ = f"(it+{A:.3f})"
    z = zexpr.replace("TT", T_); x = sx.replace("TT", T_); y = sy.replace("TT", T_)
    return [f"[{base}]split[{lab}m][{lab}c]",
            f"[{lab}c]trim=start={A:.3f}:end={B:.3f},setpts=PTS-STARTPTS,crop={R['w']}:{R['h']}:{R['x']}:{R['y']},"
            f"zoompan=z='max(1,{z})':x='iw/2-iw/zoom/2-({x})/zoom':y='ih/2-ih/zoom/2-({y})/zoom':d=1:s={R['w']}x{R['h']}:fps={fps},"
            f"setpts=PTS+{A:.3f}/TB[{lab}f]",
            f"[{lab}m][{lab}f]overlay=x={R['x']}:y={R['y']}:eof_action=pass:enable='between(t,{A:.3f},{B:.3f})'[{lab}o]"], f"{lab}o"


def layer_motion(last, op, W, H, D, fps, lab):
    """op {op: layer_zoom, zoom: [[t, z]...] | None, shake: {...} | None, region}."""
    R = op.get("region") or {"x": 0, "y": 0, "w": W, "h": H}; sh = op.get("shake"); kfz = op.get("zoom")
    z = pw_expr(kfz, "TT") if kfz else "1"
    if sh:
        need = 1 / (1 - 2 * sh["amp"] / min(R["w"], R["h"]))
        win = "+".join(f"between(TT,{a - 0.02:.3f},{a + sh.get('len_frames', 12) / fps + 0.02:.3f})" for a in sh["at"])
        z = f"if({win},max({z},{need:.4f}),{z})"
    A, B = (0.0, D) if kfz else (max(0, min(sh["at"]) - 0.05), min(D, max(sh["at"]) + sh.get("len_frames", 12) / fps + 0.05))
    sx = shake_expr(sh, fps, "TT", "x") if sh else "0"; sy = shake_expr(sh, fps, "TT", "y") if sh else "0"
    return zoom_region(last, R, A, B, z, sx, sy, fps, lab)


def progress_bar(last, g, W, D, fps, gi):
    p = g.get("params") or {}; t0, t1 = float(g.get("t0", 0.0)), float(g.get("t1", D)); f = []
    if p.get("style", "solid") != "solid":
        c0, c1, tr = BAR_STYLES[p["style"]]; h = p.get("h", 12); span = max(0.001, t1 - t0); tr = p.get("track", tr)
        en = f"enable='between(t,{t0:.3f},{t1:.3f})'"
        if tr: f.append(f"[{last}]drawbox=x=0:y={p['y']}:w={W}:h={h}:color=black@{tr}:t=fill:{en}[gt{gi}]"); last = f"gt{gi}"
        ww = f"({W}*min(1,max(0,(T-{t0:.3f})/{span:.3f})))"
        ch = lambda a, b: f"'if(lt(X,{ww}),{int(a, 16)}+({int(b, 16)}-{int(a, 16)})*(X+0.5)/max(1,{ww}),0)'"
        f.append(f"color=c=black:s={W}x{h}:r={fps}:d={D:.3f},format=rgba,geq=r={ch(c0[0:2], c1[0:2])}:g={ch(c0[2:4], c1[2:4])}:"
                 f"b={ch(c0[4:6], c1[4:6])}:a='if(lt(X,{ww}),255,0)'[g{gi}]")
        f.append(f"[{last}][g{gi}]overlay=x=0:y={p['y']}:shortest=1:{en}[go{gi}]"); return f, f"go{gi}"
    f.append(f"color=c={p.get('color', '0xFFD400')}:s={W}x{p.get('h', 12)}:r={fps}:d={D:.3f}[g{gi}]")
    if (t0, t1) != (0.0, D):
        f.append(f"[{last}][g{gi}]overlay=x='-overlay_w+overlay_w*(t-{t0:.3f})/{t1 - t0:.3f}':y={p['y']}:eval=frame:shortest=1:"
                 f"enable='between(t,{t0:.3f},{t1:.3f})'[go{gi}]")
    else:
        f.append(f"[{last}][g{gi}]overlay=x='-overlay_w+overlay_w*t/{D:.3f}':y={p['y']}:eval=frame:shortest=1[go{gi}]")
    return f, f"go{gi}"


def flash(last, g, W, H, fps, gi):
    p = g.get("params") or {}; t0 = float(g.get("t0", 0)); n = max(0.04, float(g.get("t1", t0 + 0.12)) - t0)
    return [f"color=c={p.get('color', 'white')}:s={W}x{H}:r={fps}:d={n:.3f},format=rgba,colorchannelmixer=aa={p.get('opacity', 0.85)},"
            f"fade=t=out:st=0:d={n:.3f}:alpha=1,setpts=PTS+{t0:.3f}/TB[fl{gi}]",
            f"[{last}][fl{gi}]overlay=0:0:eof_action=pass[flo{gi}]"], f"flo{gi}"


def zoom_punch(last, g, W, H, fps, gi):
    t0, t1 = float(g["t0"]), float(g["t1"]); a = (g.get("params") or {}).get("amount", 0.08)
    z = f"1+{a}*sin(PI*min(1,(TT-{t0:.3f})/{max(0.05, t1 - t0):.3f}))"
    return zoom_region(last, {"x": 0, "y": 0, "w": W, "h": H}, t0, t1, z, "0", "0", fps, f"zp{gi}")


def punch_in(last, op, W, H, k):
    """Scale to S over ease_ms at t0, hold to t1, snap back (scale + centre crop, eval=frame; cheap, no zoompan)."""
    t0, t1 = float(op["t0"]), float(op["t1"]); s = float(op.get("scale", 1.12)); e = max(0.01, float(op.get("ease_ms", 150)) / 1000)
    z = f"if(between(t,{t0:.3f},{t1:.3f}),1+({s - 1:.4f})*min(1,(t-{t0:.3f})/{e:.3f}),1)"
    return [f"[{last}]scale=w='2*trunc({W}*({z})/2)':h='2*trunc({H}*({z})/2)':eval=frame,crop={W}:{H}[pi{k}]"], f"pi{k}"


def shake(last, op, W, H, k):
    t0, t1 = float(op["t0"]), float(op["t1"]); amp = float(op.get("amp_px", 30)); fq = float(op.get("freq_hz", 18)); dk = float(op.get("decay", 6))
    on = f"between(t,{t0:.3f},{t1:.3f})"; m = int(amp) * 2 + 2
    dx = f"if({on},{amp}*exp(-{dk}*(t-{t0:.3f}))*sin(2*PI*{fq}*(t-{t0:.3f})),0)"
    dy = f"if({on},{amp}*exp(-{dk}*(t-{t0:.3f}))*cos(2*PI*{fq}*(t-{t0:.3f})),0)"
    return [f"[{last}]scale={W + m}:{H + m},crop={W}:{H}:x='{m // 2}+{dx}':y='{m // 2}+{dy}'[sh{k}]"], f"sh{k}"


def grade(last, op, k):
    return [f"[{last}]eq=contrast={op.get('contrast', 1.08)}:saturation={op.get('saturation', 1.15)}:gamma={op.get('gamma', 1.0)}[gr{k}]"], f"gr{k}"


def flash_fx(last, op, W, H, fps, k):
    return flash(last, {"t0": op["t0"], "t1": op.get("t1", float(op["t0"]) + float(op.get("dur_s", 0.12))), "params": op}, W, H, fps, f"x{k}")


def static_motion(last, op, W, H, fps, k):
    """render.static_motion (EDL effect {op: static_motion, t0, t1, region [x, y, w, h], zoom, speed_px_s, step_px}): over a
    span where the picture stands still, that region is shown at a small constant zoom and drifts slowly up and down
    (triangle wave of amplitude (zoom - 1) x h / 2 starting at the centre, speed_px_s output px/s), cross-faded in and out
    over 0.25 s so neither edge of the span pops. step_px (default 1): the drift moves in whole steps of that many px, so
    each step is a frame pair the freeze rule sees as motion (2026-12-26, run 51925749778 c2: 1-px steps of a sparse white
    chart page moved the whole-frame grid mean far less than 0.25, so the span stayed a freeze); the zoom is raised so the
    amplitude holds >= 2 steps and the speed so a step comes at least every 0.4 s. With step_px 1 the filter text is the
    same as before (whole pixels per frame)."""
    t0, t1 = float(op["t0"]), float(op["t1"]); n = max(0.1, t1 - t0)
    x, y, w, h = [int(v) for v in op["region"]]; z = float(op.get("zoom", 1.03)); v = float(op.get("speed_px_s", 16))
    st = max(1, int(op.get("step_px", 1) or 1))
    if st > 1:
        z = max(z, 1.0 + 4.0 * st / float(h)); v = max(v, st / 0.4)
    zw = max(w + 2, int(-(-w * z // 2)) * 2); zh = max(h + 2, int(-(-h * z // 2)) * 2); amp = max(1.0, (zh - h) / 2.0)
    if st > 1: amp = float(st * max(2, int(amp // st)))      # a whole number of steps: every region of a span steps together
    fd = min(0.25, n / 4)
    off = f"(if(lt(mod({v:.3f}*t+{amp:.3f},{4 * amp:.3f}),{2 * amp:.3f}),mod({v:.3f}*t+{amp:.3f},{4 * amp:.3f}),{4 * amp:.3f}-mod({v:.3f}*t+{amp:.3f},{4 * amp:.3f}))-{amp:.3f})"
    if st > 1: off = f"({st}*floor({off}/{st}))"
    lab = f"smo{k}"
    return [f"[{last}]split[{lab}m][{lab}c]",
            f"[{lab}c]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,crop={w}:{h}:{x}:{y},scale={zw}:{zh}:flags=bicubic,"
            f"crop={w}:{h}:x='(iw-ow)/2':y='(ih-oh)/2+{off}',format=yuva420p,fade=t=in:st=0:d={fd:.3f}:alpha=1,"
            f"fade=t=out:st={max(0.0, n - fd):.3f}:d={fd:.3f}:alpha=1,setpts=PTS+{t0:.3f}/TB[{lab}f]",
            f"[{lab}m][{lab}f]overlay=x={x}:y={y}:eof_action=pass:enable='between(t,{t0:.3f},{t1:.3f})'[{lab}o]"], f"{lab}o"


EFFECT_OPS = ("punch_in", "shake", "flash_fx", "grade", "static_motion")


def effect(last, op, W, H, fps, k):
    o = op["op"]
    if o == "punch_in": return punch_in(last, op, W, H, k)
    if o == "shake": return shake(last, op, W, H, k)
    if o == "grade": return grade(last, op, k)
    if o == "flash_fx": return flash_fx(last, op, W, H, fps, k)
    if o == "static_motion": return static_motion(last, op, W, H, fps, k)
    raise ValueError(f"effect op {o!r} unknown")


def overlays(last, ems, add_file):
    f = []
    for k, e in enumerate(ems):
        i = add_file(e["png"])
        f.append(f"[{i}:v]scale={e['size']}:{e['size']}:flags=lanczos,format=rgba[em{k}]")
        f.append(f"[{last}][em{k}]overlay=x={e['x']}:y={e['y']}:enable='between(t,{e['t0']:.3f},{e['t1']:.3f})'[emo{k}]"); last = f"emo{k}"
    return f, last


def sfx_mix(a_in, cues, add_file, out="acs"):
    """cues [{file, t, len, gain_db}] -> filter lines mixing them into [a_in] -> [out] (speech ducked to 0.63 under a cue)."""
    if not cues: return [], a_in
    duck = "+".join(f"between(t,{s['t']:.3f},{s['t'] + s['len']:.3f})" for s in cues)
    f = [f"[{a_in}]volume='if({duck},0.63,1)':eval=frame[{out}d]"]; labels = [f"[{out}d]"]
    for k, s in enumerate(cues):
        i = add_file(s["file"]); fo = max(0.05, min(0.15, s["len"] / 3)); ms = int(s["t"] * 1000)
        f.append(f"[{i}:a]atrim=0:{s['len']:.3f},afade=t=out:st={s['len'] - fo:.3f}:d={fo:.3f},volume={s.get('gain_db', -6):.1f}dB,"
                 f"aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[sx{k}]")
        labels.append(f"[sx{k}]")
    f.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=first[{out}]")
    return f, out
