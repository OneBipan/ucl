"""Source adapters (finders-v2): one interface for every place footage comes from. See base.py for the calls.

  from bulk.sources import open_source
  src = open_source("https://kick.com/tjr/videos/<uuid>", workdir="cache/")
  src.meta(); src.fetch_chat(); src.fetch_audio("a.wav"); src.fetch_span(100, 160, "s.mp4")

Adapter order matters (first match wins): platform adapters, then Drive, then direct files / local paths."""
from .base import Source, Item, Unsupported, title_ok, newer_ok
from .kick import KickVOD
from .twitch import TwitchVOD
from .youtube import YouTube
from .files import SocialPost, DriveSource, DirectFile

ADAPTERS = [KickVOD, TwitchVOD, YouTube, SocialPost, DriveSource, DirectFile]


def adapter_for(url):
    for A in ADAPTERS:
        if A.match(url): return A
    raise Unsupported(f"no adapter for this url")


def open_source(url, workdir=None):
    return adapter_for(url)(url, workdir)


def capabilities():
    return {A.__name__: A.CAPS for A in ADAPTERS}
