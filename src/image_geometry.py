"""Shared geometry for whole-image fitting and scaled pixel dimensions."""

import math
from dataclasses import dataclass

from PIL import Image


@dataclass(frozen=True)
class CropReference:
    """Unrounded visible region in the decoded source's coordinate system."""

    source_size: tuple[int, int]
    box: tuple[float, float, float, float]

    def validate(self):
        if (len(self.source_size) != 2
                or any(type(v) is not int or v <= 0 for v in self.source_size)
                or len(self.box) != 4
                or any(type(v) not in (int, float) or not math.isfinite(v)
                       for v in self.box)):
            raise ValueError("Invalid crop reference")
        x, y, w, h = self.box
        if (min(x, y) < 0 or min(w, h) <= 0
                or x + w > self.source_size[0]
                or y + h > self.source_size[1]):
            raise ValueError("Crop reference is outside its source")
        return self

    def record(self):
        return {"source_size": list(self.source_size), "box": list(self.box)}

    @classmethod
    def from_record(cls, value):
        if (not isinstance(value, dict) or set(value) != {"source_size", "box"}
                or not isinstance(value["source_size"], (list, tuple))
                or not isinstance(value["box"], (list, tuple))):
            raise ValueError("Invalid crop reference record")
        return cls(tuple(value["source_size"]), tuple(value["box"])).validate()


def project_crop(reference, zoom):
    """Single floor projection for planning, persistence and GUI commits.

    nextafter absorbs the one-ULP error of dividing and multiplying an exact
    pixel by zoom when a legacy transform first establishes its reference.
    """
    if type(zoom) not in (int, float) or not math.isfinite(zoom) or zoom <= 0:
        raise ValueError("Invalid crop zoom")
    x, y, w, h = reference.box
    vx, vy, width, height = (_pixel_floor(v * zoom) for v in (x, y, w, h))
    width, height = max(1, width), max(1, height)
    sw, sh = scaled_size(reference.source_size, zoom)
    if min(vx, vy) < 0 or vx + width > sw or vy + height > sh:
        raise ValueError("Projected crop is outside its source")
    return width, height, (vx, vy)


def crop_matches(reference, source_size, zoom, frame_size, offset):
    return (tuple(source_size) == reference.source_size
            and project_crop(reference, zoom) == (*frame_size, tuple(offset)))


def capture_crop(source_size, zoom, frame_size, offset):
    """Derive once from a valid legacy/manual transform, without pixel I/O."""
    if (type(zoom) not in (int, float) or not math.isfinite(zoom) or zoom <= 0
            or any(type(v) is not int for v in (*frame_size, *offset))
            or min(frame_size) < 1 or min(offset) < 0):
        raise ValueError("Invalid image transform")
    content = scaled_size(source_size, zoom)
    if any(v + f > c for v, f, c in zip(offset, frame_size, content)):
        raise ValueError("Frame is outside image content; use Reset Frame Size")
    if tuple(offset) == (0, 0) and tuple(frame_size) == content:
        box = (0.0, 0.0, float(source_size[0]), float(source_size[1]))
    else:
        box = (*[v / zoom for v in offset], *[v / zoom for v in frame_size])
    reference = CropReference(tuple(source_size), box).validate()
    if not crop_matches(reference, source_size, zoom, frame_size, offset):
        raise ValueError("Crop cannot be projected consistently")
    return reference


def _pixel_floor(value):
    """Floor pixels, correcting a single floating-point ULP at integer edges."""
    return math.floor(math.nextafter(value, math.inf))


def scaled_size(source_size, scale):
    """Use the same pixel rounding for geometry, preview, and export."""
    return tuple(max(1, _pixel_floor(length * scale)) for length in source_size)


def fit_geometry(source_size, bounds):
    """Return (scale, width, height), or None while bounds are unavailable.

    Fit without enlargement. Subpixel dimensions round to one pixel so very
    thin images remain drawable; the source is always resized in its entirety.
    """
    if any(type(value) is not int or value <= 0 for value in (*source_size, *bounds)):
        return None
    scale = min(1.0, bounds[0] / source_size[0], bounds[1] / source_size[1])
    width, height = scaled_size(source_size, scale)
    return scale, width, height


def render_pil_crop(source_pixels, zoom_factor, frame_size, viewport_offset,
                    *, resample=Image.Resampling.LANCZOS, resize_source=None):
    """Render the shared display/export crop from detached source pixels."""
    if source_pixels is None:
        raise ValueError("source pixels are unavailable")
    try:
        zoom = float(zoom_factor)
        frame_w, frame_h = frame_size
        vx, vy = viewport_offset
    except (TypeError, ValueError) as exc:
        raise ValueError("image transform is incomplete") from exc
    numeric = (zoom, frame_w, frame_h, vx, vy)
    if (not all(isinstance(value, (int, float)) and math.isfinite(value)
                for value in numeric)
            or zoom <= 0 or frame_w <= 0 or frame_h <= 0
            or vx < 0 or vy < 0):
        raise ValueError("image transform is invalid")

    scaled_w, scaled_h = scaled_size(source_pixels.size, zoom)
    right = min(int(vx) + int(frame_w), scaled_w)
    bottom = min(int(vy) + int(frame_h), scaled_h)
    if right <= int(vx) or bottom <= int(vy):
        raise ValueError("image crop is outside its scaled source")
    resize = resize_source or (
        lambda size: source_pixels.resize(size, resample))
    scaled = resize((scaled_w, scaled_h))
    try:
        return scaled.crop((int(vx), int(vy), right, bottom))
    finally:
        scaled.close()
