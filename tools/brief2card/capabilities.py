"""Capability codes a clip needs, and how far the core engine (ucl-v1 @ f1764f7, AGENT.md / docs) reaches each.

STATUS values
  built  the core renders / writes it today (engine or repo renderer; some repo-path parts not yet run on GitHub)
  S      small addition: one switch/op in an existing stage (an overlay, an ingest kind, an audio op)
  M      new block inside the engine (a new finder, a montage cutter, a slide renderer) - days, not hours
  cant   outside the engine: needs a person / a phone / the platform app (film yourself, native photo-mode post,
         attaching a sound inside TikTok/IG, recording an app or game on a device)
Change STATUS here when the core gains a block; the coverage report is recomputed from it.
"""
import re

STATUS = {
    # built today
    "reframe_9_16": "built", "moments_long_source": "built", "word_captions": "built", "hook_text": "built",
    "post_caption_text": "built", "source_ytdlp": "built", "layout_facecam_screen": "built", "layout_two_speaker": "built",
    "layout_subject_track": "built", "passthrough_as_is": "built", "length_window": "built",
    # small additions
    "source_folder_ingest": "S", "layout_black_bars": "S", "logo_overlay": "S", "logo_midroll_freeze": "S",
    "logo_notification_anim": "S", "end_card_cta": "S", "fixed_text_lines": "S", "audio_mute_export": "S",
    "song_replace": "S", "music_bed_ducked": "S", "ad_insert": "S",
    # medium (new engine block)
    "beat_sync_montage": "M", "visual_moment_finder": "M", "footage_search": "M", "lyrics_on_screen": "M",
    "slideshow_images": "M", "blur_terms_on_screen": "M", "ai_image_gen": "M",
    # outside the engine
    "film_yourself": "cant", "app_screen_capture": "cant", "native_photo_post": "cant", "in_app_sound_attach": "cant",
    "own_gameplay_capture": "cant", "ai_video_gen": "cant",
}
LABEL = {
    "source_folder_ingest": "Ingest a footage folder (Drive / Dropbox / Frame.io / CR content bank)",
    "layout_black_bars": "Black-bars layout (fit whole frame, no blur)",
    "logo_overlay": "Logo / watermark overlay (PNG/GIF, placed, whole clip)",
    "logo_midroll_freeze": "Mid-roll logo with freeze frame",
    "logo_notification_anim": "Notification-style animated logo",
    "end_card_cta": "End card / CTA card at the end",
    "fixed_text_lines": "Required fixed on-screen text line(s)",
    "audio_mute_export": "Export with source audio muted for an in-app sound",
    "song_replace": "Replace audio with a provided song file at an offset",
    "music_bed_ducked": "Low music bed under dialogue (ducked)",
    "ad_insert": "Insert the brand's ad clip whole inside the post",
    "beat_sync_montage": "Beat-synced multi-clip montage on a song",
    "visual_moment_finder": "Visual moment finder (no-speech footage: gameplay, action, scenic)",
    "footage_search": "Find footage by niche (clipper-sourced; rights risk)",
    "lyrics_on_screen": "Lyrics on screen timed to the song",
    "slideshow_images": "Render photo slides (1080x1920 images + text)",
    "blur_terms_on_screen": "Find and blur named terms on screen",
    "ai_image_gen": "AI image generation (consistent persona)",
    "film_yourself": "Film yourself (face/body on camera)",
    "app_screen_capture": "Screen-record an app on a device",
    "native_photo_post": "Post natively in TikTok photo mode",
    "in_app_sound_attach": "Attach the official sound inside TikTok/IG at posting",
    "own_gameplay_capture": "Capture own gameplay",
    "ai_video_gen": "Generate original AI videos (not clipping)",
}
# Same map after the work in progress seen on 2026-12-27 ~23:50 NPT (uncommitted, NOT verified by me):
#   core-engine card-1 path, branch core-v2 @ 750bbd7 (bulk/card.py, card_edl.py, render/cardtext.py): layouts incl. bars,
#   logo corner / bottom / template / midroll_freeze, fixed lines + CTA text, lyrics from given lines, song_replace,
#   music_bed with duck, export_mute_copy, edit.beat_cuts (beats from librosa);
#   finders worktree ucl_finders (bulk/finders/visual_scenic.py, beats.py, ...).
STATUS_WIP = dict(STATUS, layout_black_bars="built", logo_overlay="built", logo_midroll_freeze="built",
                  fixed_text_lines="built", end_card_cta="built", song_replace="built", music_bed_ducked="built",
                  audio_mute_export="built", lyrics_on_screen="built", beat_sync_montage="S", visual_moment_finder="S")
ORDER = {"built": 0, "S": 1, "M": 2, "cant": 3}
BUCKET = {0: "full", 1: "small", 2: "medium", 3: "cant"}


def needs(card, brief=None):
    """Derive capability codes from a card (+ the raw brief text for a few signals the card does not hold)."""
    text = (brief.text if brief is not None else "") or ""
    blob = (brief.blob if brief is not None else "") or ""
    n = []

    def add(*k):
        for x in k:
            if x not in n:
                n.append(x)
    t = card.get("type")
    src = (card.get("source") or {}).get("kind")
    out = (card.get("output") or {}).get("kind", "video")
    acct = card.get("account") or {}
    audio = card.get("audio") or {}
    text_ = card.get("text") or {}
    post = card.get("posting") or {}
    brand = card.get("brand") or {}
    frame = card.get("frame") or {}

    faceless = acct.get("face_on_camera") == "faceless_ok"
    face = (t == "ugc" or acct.get("face_on_camera") == "required" or src == "own_footage") and not faceless
    if face:
        add("film_yourself")
    elif src == "own_footage":
        # own footage without a face: game capture for game campaigns, screen recording otherwise
        if t == "gaming":
            add("own_gameplay_capture")
        elif re.search(r"(your own|funny) ai videos?|ai video generation", blob, re.I) and not re.search(r"ai video generator", blob, re.I):
            add("ai_video_gen")
        else:
            add("app_screen_capture")
        face = True       # nothing for the engine to cut from: same downstream effect as filming
    if src == "app_capture" and not (card.get("source") or {}).get("outside_footage_allowed") is False:
        add("app_screen_capture")
    if re.search(r"own gameplay|record (your own )?gameplay|play the game yourself|your own (game )?capture", blob, re.I) and src not in ("drive", "frame_io", "provided_files", "vod_list", "channel"):
        add("own_gameplay_capture")
    if out == "photo_carousel":
        add("slideshow_images")
        if post.get("native_photo_mode") or "tiktok" in (card.get("post_to") or []):
            add("native_photo_post")
        if re.search(r"ai slideshows|ai images|ai creator|reuse one reference photo|ai-generated images", blob, re.I):
            add("ai_image_gen")
    else:
        add("reframe_9_16", "length_window", "post_caption_text")
    if audio.get("in_app_sound_required") or re.search(r"(sounds?|music) from the platform's own library", blob, re.I):
        add("in_app_sound_attach")
        if out != "photo_carousel":
            add("audio_mute_export")
    if audio.get("mode") == "song_replace":
        add("song_replace")
    if audio.get("added_music") == "platform_trending_low" and "in_app_sound_attach" not in n:
        add("music_bed_ducked")
    if src in ("drive", "frame_io", "provided_files"):
        add("source_folder_ingest")
    elif src in ("channel", "vod_list"):
        add("source_ytdlp")
    elif src in ("any_own_rights", "search") or (t in ("music_edit", "logo_overlay") and src is None):
        add("footage_search")
    if t in ("creator_clips", "podcast", "gaming", "movie_tv", "sports") and out != "photo_carousel" and not face:
        add("moments_long_source")
    if t == "podcast":
        add("layout_two_speaker")
    if frame.get("layout") == "facecam_screen":
        add("layout_facecam_screen")
    if frame.get("layout") == "bars" or frame.get("blur_fill_allowed") is False:
        add("layout_black_bars")
    if frame.get("layout") == "as_is" or t == "repost":
        add("passthrough_as_is")
    if text_.get("captions", {}).get("on") and out != "photo_carousel":
        add("word_captions")
    if text_.get("hook", {}).get("on") and out != "photo_carousel":
        add("hook_text")
    if text_.get("lyrics", {}).get("on"):
        add("lyrics_on_screen")
    cta = text_.get("cta") or {}
    if cta.get("where") == "video_end" and out != "photo_carousel":
        add("end_card_cta")
    if text_.get("fixed_lines") or re.search(r"on-screen text: a provided line|use the words", blob, re.I):
        add("fixed_text_lines")
    logo = brand.get("logo") or {}
    if logo.get("required") or logo.get("file"):
        place = logo.get("place")
        add({"midroll_freeze": "logo_midroll_freeze", "notification": "logo_notification_anim",
             "full_screen_card": "end_card_cta"}.get(place, "logo_overlay"))
    if (card.get("source") or {}).get("ad_insert"):
        add("ad_insert")
    if frame.get("blur_on_screen"):
        add("blur_terms_on_screen")
    if audio.get("beat_sync") or t == "music_edit":
        if out != "photo_carousel" and not face:
            add("beat_sync_montage")
    # no-speech footage: music edits, sports/gaming action, logo-on-niche content, or analysed sources mostly silent
    silent = re.findall(r"(\d+) of (\d+)\s*have no speech", text)
    mostly_silent = bool(silent) and int(silent[0][0]) * 2 >= int(silent[0][1])
    if out != "photo_carousel" and not face and (t in ("music_edit", "sports", "logo_overlay") or
                                                 (t in ("gaming", "brand_footage", "movie_tv") and mostly_silent)):
        add("visual_moment_finder")
    return n


def bucket(need_list, status=STATUS):
    worst = max([ORDER[status.get(k, "M")] for k in need_list] or [0])
    return BUCKET[worst]


def missing(need_list, status=STATUS):
    return [k for k in need_list if status.get(k, "M") != "built"]
