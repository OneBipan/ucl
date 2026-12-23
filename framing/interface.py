"""Common framing interface (docs: framing/README.md). Pure Python, no third-party imports.
Coordinates: source pixels of the shot's frame (W x H). Times: seconds on the shot's clip clock."""
from dataclasses import dataclass, field, asdict
from typing import Optional

TYPES = ("facecam_screen", "talking_head", "podcast_multi", "gameplay", "irl", "vertical", "slides", "unknown")
HANDOFF_BELOW = 0.6     # confidence under this -> agent handoff (framing/handoff.py)
OUT_W, OUT_H = 1080, 1920


@dataclass
class Box:
    x1: float; y1: float; x2: float; y2: float
    label: str = ""; conf: float = 1.0
    @property
    def w(self): return self.x2 - self.x1
    @property
    def h(self): return self.y2 - self.y1
    @property
    def cx(self): return (self.x1 + self.x2) / 2
    @property
    def cy(self): return (self.y1 + self.y2) / 2
    def contains(self, x, y): return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2
    def area(self): return max(0.0, self.w) * max(0.0, self.h)


@dataclass
class Sample:
    """What is known at one moment of a shot (one beat still, or one sampled frame)."""
    t: float
    regions: list = field(default_factory=list)     # Box list from ScreenParser (Video/Image/Text/Side Bar/...)
    faces: list = field(default_factory=list)       # Box list of LIVE faces (static/looping faces already removed)
    pix: object = None                              # optional grey frame (numpy uint8, source size) for framing/focus.py
    pix_next: object = None                         # optional grey frame ~0.4 s later (motion: playing video vs still)
    activity: list = field(default_factory=list)    # optional [(x, y)] activity / cursor points (source px)


@dataclass
class Shot:
    shot_id: str
    start: float; end: float                        # clip clock
    W: int; H: int
    samples: list = field(default_factory=list)     # Sample list, time-ordered
    words: list = field(default_factory=list)       # [{"w","s","e"}] on the clip clock
    hints: dict = field(default_factory=dict)       # optional outside signals, e.g. {"reelsaw_layout": "stack"}


@dataclass
class Keyframe:
    t: float
    x: int; y: int                                  # top-left of the source window (native scale, no zoom)


@dataclass
class FramingResult:
    method: str                                     # registry key that produced it
    footage_type: str
    layout: str                                     # e.g. "cam_top_window", "reelsaw:stack", "existing:auto"
    confidence: float
    cam: Optional[Box] = None                       # fixed top panel source box (facecam_screen)
    cam_h: int = 0                                  # output height of the cam panel
    window: Optional[dict] = None                   # {"w","h"} source window px; + panel_h, scale, zoom (fit_content: scale > 1)
    path: list = field(default_factory=list)        # Keyframe list, piecewise smooth (ease) between keys
    targets: list = field(default_factory=list)     # [{"t","box","why"}] what the window keeps whole
    fallback: bool = False                          # True = not a proper method for this type yet
    reasons: list = field(default_factory=list)
    handoff: Optional[dict] = None                  # filled by registry.route when confidence < HANDOFF_BELOW

    def to_json(self):
        d = asdict(self)
        return d
