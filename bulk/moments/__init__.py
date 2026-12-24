"""Moment-first ingest (stdlib only): find the moments people want from signals that need NO full download, then fetch
only those windows. Spec section `moments` (presets/_default/campaign.json, docs/CAMPAIGN_SPEC.md, docs/ARCHITECTURE.md).

  collect   (runner, network)  bulk/moments/collect.py  url -> inputs/ (metadata, chat, viewer clips, captions, audio dB)
  series    (pure)             bulk/moments/series.py   inputs -> one 0..1 strength series per signal (each switchable)
  score     (pure)             bulk/moments/score.py    weighted fusion -> peaks -> scored moments -> fetch budget
  plan      (pure)             bulk/moments/fetchplan.py moments -> merged windows (+padding), seg-v1 keys, the input
                                                        `ucl/sections.py fetch` accepts, yt-dlp --download-sections lines,
                                                        candidates.json in the format bulk/plan.py reads
CLI: python -m bulk.moments signals|run|collect|summary (bulk/moments/__main__.py).

SIGNALS is the one list of moment signals: spec key, family (bulk/discover.py families), platforms, what it needs, status.
Add a signal: a builder in series.py (inputs -> per-second 0..1 list), an entry here, a section
`moments.signals.<name>` {enabled, weight, ...} in presets/_default/campaign.json, a fixture test."""

VERSION = "ucl-moments-1"

SIGNALS = {
    "viewer_clips": {"family": "audience", "platforms": ("twitch", "kick"), "needs": "platform clip list (bulk.signals twitch_clips / kick_clips)",
                     "status": "real (Kick timing approximate: created_at - duration)",
                     "doc": "seconds covered by clips viewers cut from this VOD, weighted log10(1 + views)"},
    "youtube_heatmap": {"family": "audience", "platforms": ("youtube",), "needs": "yt-dlp metadata 'heatmap' (Most replayed)",
                        "status": "real (videos with enough views only)",
                        "doc": "YouTube Most replayed heat; only the top `top_share` of the curve counts"},
    "chat_velocity": {"family": "chat", "platforms": ("kick", "youtube", "twitch"), "needs": "chat replay (bulk.signals chat_for)",
                      "status": "real (Kick proven; YouTube / Twitch replay untested on a real source)",
                      "doc": "messages per second, shifted back by lag_s (chat reacts after the moment), robust z"},
    "comment_timestamps": {"family": "audience", "platforms": ("youtube",), "needs": "yt-dlp comments + description",
                           "status": "real parser; comment download untested on the runner",
                           "doc": "timestamps viewers write in comments (and loose ones in the description), spread +-spread_s"},
    "chapters": {"family": "structure", "platforms": ("youtube",), "needs": "yt-dlp metadata 'chapters' (or a description chapter list)",
                 "status": "real (weak signal: a topic start, not a peak)", "doc": "chapter starts, spread +-spread_s"},
    "transcript_keywords": {"family": "transcript", "platforms": ("youtube", "twitch", "kick", "file"),
                            "needs": "platform captions (YouTube json3 / vtt) or a words list", "status": "real (YouTube captions; others need a words file)",
                            "doc": "cue-word density from bulk/discover.py CUES (+ spec discovery.extra_cues)"},
    "audio_energy": {"family": "audio", "platforms": ("youtube", "twitch", "kick", "file"), "needs": "audio-only stream (no video) decoded to 8 kHz mono",
                     "status": "real decoder; off by default (downloads the whole audio track)",
                     "doc": "per-second loudness, robust z; refuses a video download unless allow_video_fallback"},
}

FAMILY = {k: v["family"] for k, v in SIGNALS.items()}
