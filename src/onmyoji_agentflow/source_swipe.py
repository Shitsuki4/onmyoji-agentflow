"""Bounded opt-in contract for the reviewed assttyys Bezier-to-Shell branch."""
from __future__ import annotations

from random import randint

MAX_SOURCE_MS = 2_147_483_647
_REQUIRED = {"helper", "tap_type", "common_base_sleep_ms", "common_random_sleep_ms"}
_OPTIONAL = {"base_sleep_ms", "random_sleep_ms"}


def resolve_bezier_shell(source, duration_ms) -> tuple[int, int]:
    """Validate without sampling; apply the source's arg || common || 0 rule."""
    if (type(source) is not dict or not _REQUIRED <= source.keys()
            or not source.keys() <= (_REQUIRED | _OPTIONAL)):
        raise ValueError("assttyys_source requires explicit helper, tap_type and common delays")
    if type(source["helper"]) is not str or source["helper"] != "regionBezierSwipe":
        raise ValueError("assttyys_source only supports regionBezierSwipe")
    if type(source["tap_type"]) is not int or source["tap_type"] != 2:
        raise ValueError("assttyys_source requires explicitly selected tap_type 2 Shell")
    for name in ("base_sleep_ms", "random_sleep_ms", "common_base_sleep_ms", "common_random_sleep_ms"):
        value = source.get(name, 0)
        if type(value) is not int or not 0 <= value <= MAX_SOURCE_MS:
            raise ValueError("assttyys_source delay parameters must be bounded nonnegative integers")
    if (type(duration_ms) not in (list, tuple) or len(duration_ms) != 2
            or any(type(v) is not int or not 1 <= v <= MAX_SOURCE_MS for v in duration_ms)
            or duration_ms[0] > duration_ms[1]):
        raise ValueError("assttyys_source requires an ordered positive integer duration_ms range")
    base = source.get("base_sleep_ms", 0) or source["common_base_sleep_ms"] or 0
    jitter = source.get("random_sleep_ms", 0) or source["common_random_sleep_ms"] or 0
    if duration_ms[1] + 200 + jitter > MAX_SOURCE_MS:
        raise ValueError("assttyys_source maximum post-wait exceeds the supported bound")
    return base, jitter


def validate_source_rect(rect) -> None:
    """The opt-in domain is ordered integer rectangles in 1280x720 space."""
    if (type(rect) not in (list, tuple) or len(rect) != 4
            or any(type(v) is not int for v in rect)):
        raise ValueError("assttyys_source endpoints must be integer rectangles")
    left, top, right, bottom = rect
    if not (0 <= left <= right < 1280 and 0 <= top <= bottom < 720):
        raise ValueError("assttyys_source endpoints must be ordered and within 1280x720")


def sample_bezier_shell(start_rect, end_rect, duration_ms):
    """Internal sampler: caller validates metadata, duration, rectangles and seed first."""
    duration = randint(duration_ms[0], duration_ms[1])
    p1 = (randint(start_rect[0], start_rect[2]), randint(start_rect[1], start_rect[3]))
    p2 = (randint(end_rect[0], end_rect[2]), randint(end_rect[1], end_rect[3]))
    return p1, p2, duration


def bezier_shell_wait_ms(duration_ms: int, random_sleep_ms: int) -> int:
    """Call only after a successful backend return (or an observed no-op)."""
    return duration_ms + 200 + randint(0, random_sleep_ms)
