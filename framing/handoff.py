"""Agent handoff for low-confidence framing: a self-contained question any agent can answer (AGENT.md convention:
files in, files out). The answer is {"shot_id", "choice", "window_x"?, "window_y"?, "cam"?: [x1,y1,x2,y2]}."""


def request(shot, res):
    return {
        "kind": "framing_review",
        "shot_id": shot.shot_id,
        "span": [shot.start, shot.end],
        "footage_type": res.footage_type,
        "method": res.method,
        "fallback": res.fallback,
        "confidence": res.confidence,
        "reasons": res.reasons,
        "proposal": {"layout": res.layout, "cam": res.cam and [res.cam.x1, res.cam.y1, res.cam.x2, res.cam.y2],
                     "path": [[k.t, k.x, k.y] for k in res.path], "window": res.window},
        "question": "Look at the beat stills of this shot. Is the proposed cam panel the streamer's camera, and does the "
                    "window keep whole what they watch or talk about? Answer accept, or give cam and window_x/window_y.",
        "choices": ["accept", "fix_cam", "fix_window", "reject_shot"],
    }
