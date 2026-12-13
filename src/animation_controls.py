"""Canvas-only layout and fade state for compact GIF controls."""

from dataclasses import dataclass


ACTIVATION_PADDING_DIP = 32
FADE_DURATION_MS = 1000
FADE_TICK_MS = 16
PANEL_INSET_DIP = 8
PANEL_GAP_DIP = 6
PANEL_HEIGHT_DIP = 40
COMPACT_PANEL_HEIGHT_DIP = 86
BUTTON_SIZE_DIP = 28
BUTTON_GAP_DIP = 3
PANEL_PADDING_DIP = 5
TIMELINE_PREFERRED_WIDTH_DIP = 300
TIMELINE_MIN_WIDTH_DIP = 240
TIMELINE_PREVIEW_DELAY_MS = 100

CONTROL_NAMES = ("previous", "play_pause", "stop", "next", "pin", "hide")
FOCUS_NAMES = (*CONTROL_NAMES[:4], "timeline", *CONTROL_NAMES[4:])
CONTROL_LABELS = {
    "previous": "Previous frame (,)",
    "play_pause": "Play or pause (Space)",
    "stop": "Stop and return to the first frame",
    "next": "Next frame (.)",
    "pin": "Pin animation controls",
    "timeline": "Choose an exact GIF frame",
    "hide": "Hide animation controls",
}


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self):
        return self.x + self.width

    @property
    def bottom(self):
        return self.y + self.height

    def contains(self, x, y):
        return self.x <= x < self.right and self.y <= y < self.bottom


@dataclass(frozen=True)
class ControlButton:
    name: str
    rect: Rect


@dataclass(frozen=True)
class AnimationControlLayout:
    object_id: str
    panel: Rect
    activation: Rect
    buttons: tuple
    position_rect: object = None
    timeline_rect: object = None
    timeline_track: object = None
    compact: bool = False

    def button_at(self, x, y):
        return next((button for button in self.buttons
                     if button.rect.contains(x, y)), None)

    def timeline_at(self, x, y):
        return (self.timeline_rect is not None
                and self.timeline_rect.contains(x, y))


@dataclass(frozen=True)
class AnimationControlPresentation:
    frame_label: str
    pending_label: object
    playing: bool
    previous_enabled: bool
    next_enabled: bool
    displayed_index: int
    requested_index: int
    time_label: str


def format_gif_time(milliseconds):
    """GIF delays are expressed in hundredths of a second."""
    minutes, remainder = divmod(milliseconds, 60000)
    seconds, ms = divmod(remainder, 1000)
    if minutes >= 60:
        return f"{minutes // 60}:{minutes % 60:02}:{seconds:02}.{ms // 10:02}"
    return f"{minutes}:{seconds:02}.{ms // 10:02}"


def animation_control_presentation(descriptor):
    """Keep committed display and pending seek intent visibly distinct."""
    displayed = int(descriptor.displayed_index)
    requested = int(descriptor.requested_index)
    count = int(descriptor.frame_count)
    times = getattr(descriptor, "frame_times_ms", ())
    time_label = "--:--.-- / --:--.--"
    if len(times) == count + 1:
        time_label = f"{format_gif_time(times[displayed])} / {format_gif_time(times[-1])}"
    return AnimationControlPresentation(
        f"{displayed + 1} / {count}",
        (f"Seeking {requested + 1}" if requested != displayed else None),
        bool(descriptor.playing), requested > 0, requested < count - 1,
        displayed, requested, time_label)


def timeline_frame_at(track, pointer_x, frame_count):
    """Map a track pixel to a clamped frame using deterministic half-up rounding."""
    count = max(1, int(frame_count))
    if count == 1:
        return 0
    span = max(1, int(track.width) - 1)
    offset = min(span, max(0, int(pointer_x) - int(track.x)))
    return min(count - 1, (offset * (count - 1) + span // 2) // span)


def timeline_thumb_x(track, frame_index, frame_count):
    """Return the clamped track pixel for a zero-based frame index."""
    count = max(1, int(frame_count))
    span = max(1, int(track.width) - 1)
    index = min(count - 1, max(0, int(frame_index)))
    if count == 1:
        return int(track.x)
    return int(track.x) + (index * span + (count - 1) // 2) // (count - 1)


def _scaled(value, scale):
    return max(1, int(round(value * max(0.25, float(scale)))))


def layout_animation_controls(object_id, object_rect, canvas_size, scale=1.0,
                              *, cancel_rects=()):
    """Return a clamped panel near the visible bottom of an object."""
    canvas_w, canvas_h = (max(0, int(canvas_size[0])),
                          max(0, int(canvas_size[1])))
    ox, oy, ow, oh = object_rect
    visible_left = max(0, int(ox))
    visible_top = max(0, int(oy))
    visible_right = min(canvas_w, int(ox + ow))
    visible_bottom = min(canvas_h, int(oy + oh))
    if (canvas_w <= 0 or canvas_h <= 0
            or visible_right <= visible_left or visible_bottom <= visible_top):
        return None

    inset = min(_scaled(PANEL_INSET_DIP, scale), canvas_w // 2, canvas_h // 2)
    max_panel_width = max(1, canvas_w - 2 * inset)
    count = len(CONTROL_NAMES)
    padding = min(_scaled(PANEL_PADDING_DIP, scale), max_panel_width // 20)
    gap = min(_scaled(BUTTON_GAP_DIP, scale), max_panel_width // 40)
    preferred_button = _scaled(BUTTON_SIZE_DIP, scale)
    fixed_width = 2 * padding + count * (preferred_button + gap)
    use_compact = max_panel_width < fixed_width + _scaled(TIMELINE_MIN_WIDTH_DIP, scale)
    requested_height = COMPACT_PANEL_HEIGHT_DIP if use_compact else PANEL_HEIGHT_DIP
    height = min(_scaled(requested_height, scale), max(1, canvas_h - 2 * inset))
    if use_compact:
        panel_w = min(max_panel_width, _scaled(TIMELINE_PREFERRED_WIDTH_DIP, scale))
        available = panel_w - 2 * padding - (count - 1) * gap
        button_size = max(1, min(preferred_button, available // count, height // 3))
    else:
        panel_w = min(max_panel_width, fixed_width + _scaled(TIMELINE_PREFERRED_WIDTH_DIP, scale))
        button_size = max(1, min(preferred_button, height - 2 * padding))

    center_x = (visible_left + visible_right) // 2
    panel_x = min(max(inset, center_x - panel_w // 2),
                  max(inset, canvas_w - inset - panel_w))
    outside_y = visible_bottom + _scaled(PANEL_GAP_DIP, scale)
    if outside_y + height <= canvas_h - inset:
        panel_y = outside_y
    else:
        panel_y = visible_bottom - height - _scaled(PANEL_GAP_DIP, scale)
    panel_y = min(max(inset, panel_y), max(inset, canvas_h - inset - height))
    # Keep active Cancel targets reachable without moving the cards.
    obstacles = [(y, y + h) for x, y, w, h in cancel_rects
                 if x < panel_x + panel_w and x + w > panel_x]
    if obstacles:
        candidates = [panel_y]
        for top, bottom in obstacles:
            candidates.extend((top - height - gap, bottom + gap))
        panel_y = min(
            (y for y in candidates if inset <= y <= canvas_h - inset - height
             and all(y + height <= top or y >= bottom for top, bottom in obstacles)),
            key=lambda y: abs(y - panel_y), default=panel_y)
    panel = Rect(panel_x, panel_y, panel_w, height)

    control_y = panel_y + (padding if use_compact else (height - button_size) // 2)
    buttons = []
    for index, name in enumerate(CONTROL_NAMES):
        if index < 4:
            x = panel.x + padding + index * (button_size + gap)
        else:
            x = panel.right - padding - (count - index) * (button_size + gap) + gap
        buttons.append(ControlButton(name, Rect(x, control_y, button_size, button_size)))

    if use_compact:
        timeline_y = control_y + button_size + gap
        timeline_rect = Rect(panel.x + padding, timeline_y,
                             max(2, panel.width - 2 * padding),
                             max(1, panel.bottom - padding - timeline_y))
    else:
        start = buttons[3].rect.right + gap
        timeline_rect = Rect(start, control_y, buttons[4].rect.x - gap - start, button_size)
    label_height = max(1, timeline_rect.height - _scaled(10, scale))
    track_y = timeline_rect.y + label_height
    track_height = max(2, timeline_rect.bottom - track_y)
    track_inset = min(_scaled(5, scale), max(0, (timeline_rect.width - 2) // 4))
    timeline_track = Rect(
        timeline_rect.x + track_inset,
        track_y,
        max(2, timeline_rect.width - 2 * track_inset),
        track_height,
    )

    activation_padding = _scaled(ACTIVATION_PADDING_DIP, scale)
    ax = max(0, panel.x - activation_padding)
    ay = max(0, panel.y - activation_padding)
    ar = min(canvas_w, panel.right + activation_padding)
    ab = min(canvas_h, panel.bottom + activation_padding)
    return AnimationControlLayout(
        str(object_id), panel, Rect(ax, ay, ar - ax, ab - ay),
        tuple(buttons), None, timeline_rect, timeline_track, use_compact)


class AnimationControlState:
    """Runtime-only target, focus, suppression and reversible fade state."""

    def __init__(self, clock):
        self._clock = clock
        self.target_id = None
        self.pinned = False
        self.opacity = 0.0
        self.visible_goal = False
        self.last_update = float(clock())
        self.focus_index = None
        self.hover_name = None
        self.pressed_name = None
        self.suppressed_id = None
        self.timeline_dragging = False
        self.timeline_layout = None
        self.timeline_desired_index = None

    @property
    def transitioning(self):
        goal = 1.0 if self.visible_goal else 0.0
        return abs(self.opacity - goal) > 1e-9

    @property
    def retaining(self):
        return (self.focus_index is not None or self.pressed_name is not None
                or self.timeline_dragging)

    def clear_timeline_drag(self):
        self.timeline_dragging = False
        self.timeline_layout = None
        self.timeline_desired_index = None

    def advance(self, now=None):
        now = float(self._clock() if now is None else now)
        elapsed = max(0.0, now - self.last_update)
        self.last_update = now
        amount = elapsed / (FADE_DURATION_MS / 1000.0)
        previous = self.opacity
        if self.visible_goal:
            self.opacity = min(1.0, self.opacity + amount)
        else:
            self.opacity = max(0.0, self.opacity - amount)
        return self.opacity != previous
