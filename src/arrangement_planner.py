"""Bounded, deterministic numeric packing of immutable visible regions.

The worker owns only numbers and a cancellation event. No wx, source pixels,
file access, rotation, crop editing, or grid fallback belongs here.
"""

from dataclasses import dataclass
import math
import threading

from .image_geometry import CropReference, project_crop


@dataclass(frozen=True)
class LayoutInput:
    regions: tuple[CropReference, ...]
    canvas_size: tuple[int, int]
    spacing: int
    margin: int
    mode: str = "visibility"


@dataclass(frozen=True)
class Placement:
    index: int
    x: int
    y: int
    width: int
    height: int
    zoom: float
    offset: tuple[int, int]

    @property
    def area(self):
        return self.width * self.height


@dataclass(frozen=True)
class LayoutResult:
    placements: tuple[Placement, ...] = ()
    status: str = "unavailable"
    exhausted: bool = False
    attempts: int = 0
    comparisons: int = 0


class SearchStopped(Exception):
    pass


class SearchCanceled(Exception):
    pass


class WorkBudget:
    def __init__(self, cancellation=None, *, placements=100_000,
                 comparisons=10_000_000, free_regions=256):
        self.cancellation = cancellation or threading.Event()
        self.placement_limit = min(100_000, max(0, placements))
        self.comparison_limit = min(10_000_000, max(0, comparisons))
        self.free_limit = min(256, max(0, free_regions))
        self.attempts = 0
        self.comparisons = 0
        self.exhausted = False

    def check(self, *, placements=0, comparisons=0):
        if self.cancellation.is_set():
            raise SearchCanceled
        if (self.attempts + placements > self.placement_limit
                or self.comparisons + comparisons > self.comparison_limit):
            self.exhausted = True
            raise SearchStopped
        self.attempts += placements
        self.comparisons += comparisons


def _inside(a, b):
    return (a[0] >= b[0] and a[1] >= b[1]
            and a[0] + a[2] <= b[0] + b[2]
            and a[1] + a[3] <= b[1] + b[3])


def _minimum(region):
    return max(1, min(32, math.floor(min(region.box[2:]))))


def _pack(request, scales, budget):
    budget.check()
    try:
        projected = [project_crop(r, z) for r, z in zip(request.regions, scales)]
    except ValueError:
        return None
    if any(min(w, h) < _minimum(r)
           for (w, h, _), r in zip(projected, request.regions)):
        return None
    gap, margin = request.spacing, request.margin
    cw, ch = request.canvas_size
    for order in range(4):
        def key(i):
            w, h, _ = projected[i]
            return ((-max(w, h), -min(w, h), i), (-h, -w, i),
                    (-w, -h, i), (i, 0, 0))[order]
        indices = sorted(range(len(projected)), key=key)
        free = [(margin, margin, cw - 2 * margin + gap,
                 ch - 2 * margin + gap)]
        placed = [None] * len(projected)
        for i in indices:
            budget.check(placements=1, comparisons=len(free))
            width, height, offset = projected[i]
            w, h = width + gap, height + gap
            choices = [(min(f[2] - w, f[3] - h), max(f[2] - w, f[3] - h),
                        f[1], f[0], j)
                       for j, f in enumerate(free) if w <= f[2] and h <= f[3]]
            if not choices:
                break
            x, y, _, _ = free[min(choices)[-1]]
            placed[i] = Placement(i, x, y, width, height, scales[i], offset)
            budget.check(comparisons=len(free))
            fragments = []
            for fx, fy, fw, fh in free:
                if x >= fx + fw or x + w <= fx or y >= fy + fh or y + h <= fy:
                    fragments.append((fx, fy, fw, fh))
                    continue
                if x > fx:
                    fragments.append((fx, fy, x - fx, fh))
                if x + w < fx + fw:
                    fragments.append((x + w, fy, fx + fw - x - w, fh))
                if y > fy:
                    fragments.append((fx, fy, fw, y - fy))
                if y + h < fy + fh:
                    fragments.append((fx, y + h, fw, fy + fh - y - h))
            unique = sorted(set(fragments))
            # Bound temporary as well as pruned free-space representations.
            if len(unique) > budget.free_limit:
                budget.exhausted = True
                break
            free = []
            for k, f in enumerate(unique):
                contained = False
                for j, g in enumerate(unique):
                    if k == j:
                        continue
                    budget.check(comparisons=1)
                    if _inside(f, g):
                        contained = True
                        break
                if not contained:
                    free.append(f)
        else:
            return tuple(placed)
    return None


def _rank(layout, mode):
    areas = tuple(sorted(p.area for p in layout))
    return (sum(areas), areas) if mode == "fill" else areas


def _search(request, cap, budget):
    best = None
    cw, ch = request.canvas_size
    uw, uh = cw - 2 * request.margin, ch - 2 * request.margin
    regions = request.regions
    ceiling = uw * uh / len(regions)
    try:
        for k in range(1, 33):
            target = ceiling * k / 32
            scales = [min(cap, math.sqrt(target / (r.box[2] * r.box[3])))
                      for r in regions]
            layout = _pack(request, scales, budget)
            if layout and (best is None or _rank(layout, "visibility") >
                           _rank(best, "visibility")):
                best = layout
        if best is None or request.mode == "visibility":
            return best
        balanced = best
        seeds = [balanced]
        for factor in (.7, .4):
            trial = _pack(request, [p.zoom * factor for p in balanced], budget)
            if trial:
                seeds.append(trial)
        for seed in seeds:
            current = seed
            for _ in range(2):
                indices = sorted(range(len(regions)), key=lambda i: (
                    -(regions[i].box[2] * regions[i].box[3] * cap * cap
                      - current[i].area), i))
                for i in indices:
                    initial = current[i].zoom
                    w, h = regions[i].box[2:]
                    fit_cap = min(cap, uw / w, uh / h)
                    if fit_cap <= initial:
                        continue
                    for step in (4, 3, 2, 1):
                        scales = [p.zoom for p in current]
                        scales[i] = initial + (fit_cap - initial) * step / 4
                        trial = _pack(request, scales, budget)
                        if trial and sum(p.area for p in trial) > sum(p.area for p in current):
                            current = trial
                            if _rank(current, "fill") > _rank(best, "fill"):
                                best = current
                            break
    except SearchStopped:
        pass  # Keep only complete incumbents from before exhaustion.
    return best


def choose_enlargement(baseline, enlarged, canvas_size):
    """Integer area arithmetic makes the ten-percentage-point gate inclusive."""
    if baseline is None:
        return None
    if (enlarged is not None
            and 10 * (sum(p.area for p in enlarged) - sum(p.area for p in baseline))
            >= canvas_size[0] * canvas_size[1]):
        return enlarged
    return baseline


def validate_layout(request, placements):
    if len(placements) != len(request.regions):
        raise ValueError("Incomplete arrangement")
    cw, ch = request.canvas_size
    for i, (region, p) in enumerate(zip(request.regions, placements)):
        if (p.index != i or not 0 < p.zoom <= 2
                or project_crop(region, p.zoom) != (p.width, p.height, p.offset)
                or min(p.width, p.height) < _minimum(region)
                or p.x < request.margin or p.y < request.margin
                or p.x + p.width > cw - request.margin
                or p.y + p.height > ch - request.margin):
            raise ValueError("Invalid arrangement geometry")
        for q in placements[:i]:
            if not (p.x + p.width + request.spacing <= q.x
                    or q.x + q.width + request.spacing <= p.x
                    or p.y + p.height + request.spacing <= q.y
                    or q.y + q.height + request.spacing <= p.y):
                raise ValueError("Arrangement overlaps")


def plan_layout(request, budget=None):
    budget = budget or WorkBudget()
    try:
        cw, ch = request.canvas_size
        if (any(type(v) is not int for v in (cw, ch, request.spacing, request.margin))
                or min(cw, ch) <= 0 or min(request.spacing, request.margin) < 0
                or min(cw, ch) <= 2 * request.margin
                or request.mode not in ("visibility", "fill")):
            raise ValueError("Invalid arrangement inputs")
        for region in request.regions:
            region.validate()
        budget.check()
        if not request.regions:
            return LayoutResult(status="success")
        baseline = _search(request, 1.0, budget)
        selected = baseline
        # Enlargement helps only if at least one source can grow beyond native.
        if baseline and any(r.box[2] < cw - 2 * request.margin
                            and r.box[3] < ch - 2 * request.margin
                            for r in request.regions):
            enlarged = _search(request, 2.0, budget)
            selected = choose_enlargement(baseline, enlarged, request.canvas_size)
        budget.check()
        if selected is not None:
            validate_layout(request, selected)
        return LayoutResult(selected or (), "success" if selected is not None else
                            "unavailable", budget.exhausted,
                            budget.attempts, budget.comparisons)
    except SearchCanceled:
        return LayoutResult(status="canceled", attempts=budget.attempts,
                            comparisons=budget.comparisons)
    except (ValueError, TypeError, OverflowError):
        return LayoutResult(status="invalid")


class LayoutTask:
    """Adapter to the bounded shared worker service."""

    def __init__(self, request):
        self.request = request
        self.cancellation = self
        self.event = threading.Event()

    def cancel(self):
        self.event.set()

    def cancel_before_start(self):
        self.cancel()

    def run(self):
        return plan_layout(self.request, WorkBudget(self.event))
