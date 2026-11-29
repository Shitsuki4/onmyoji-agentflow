"""Explicit, single-successful-call OAS RuleImage/RuleClick ADB contract."""
from __future__ import annotations

MAX_DELAY_MS = 2_147_483_647


def resolve_oas_source(source) -> str:
    if (type(source) is not dict or set(source) != {"backend", "target"}
            or type(source["backend"]) is not str or source["backend"] != "adb"
            or type(source["target"]) is not str
            or source["target"] not in ("rule_image", "rule_click")):
        raise ValueError("oas_source requires backend: adb and target: rule_image or rule_click only")
    return source["target"]


def validate_oas_delay(delay_ms) -> None:
    # The ordered comparison rejects NaN/infinity without coercion or overflow.
    if type(delay_ms) not in (int, float) or not 0 <= delay_ms <= MAX_DELAY_MS:
        raise ValueError("oas_source delay must be finite scalar milliseconds in 0..2147483647")


def validate_oas_rect(rect) -> None:
    if (type(rect) not in (list, tuple) or len(rect) != 4
            or any(type(value) is not int for value in rect)):
        raise ValueError("oas_source rect must contain four integers, not booleans or floats")
    x1, y1, x2, y2 = rect
    if not (0 <= x1 < x2 <= 1280 and 0 <= y1 < y2 <= 720):
        raise ValueError("oas_source rect must have positive width/height within native 1280x720")


def validate_oas_point(x, y) -> None:
    if type(x) is not int or type(y) is not int or not (0 <= x < 1280 and 0 <= y < 720):
        raise ValueError("oas_source point must be integers within native 1280x720")


def validate_oas_action(action) -> None:
    """Reject opt-in combinations before input; leave every legacy action alone."""
    resolve_oas_source(action["oas_source"])
    operations = set(action) & {"click", "click_found"}
    common = {"oas_source", "delay", "recheck", "recheck_retry", "first", "tap_id"}
    if len(operations) != 1:
        raise ValueError("oas_source is only valid on click or click_found")
    key = next(iter(operations))
    if key == "click" and isinstance(action[key], dict):
        raise ValueError("oas_source click only supports literal/resource rectangles; use click_found for dynamic targets")
    allowed = common | {key} | ({"attempt_var"} if key == "click" else {"use_match_size", "point_vars"})
    if set(action) - allowed:
        raise ValueError("oas_source action has unsupported keys (including press/duration/default delay)")
    validate_oas_delay(action.get("delay", 0))
    for flag in ("recheck", "recheck_retry", "first"):
        if flag in action and type(action[flag]) is not bool:
            raise ValueError("oas_source action flags must be booleans")
    if "recheck_retry" in action and (action.get("recheck") is not True or "attempt_var" in action):
        raise ValueError("oas_source recheck_retry requires recheck without attempt_var")
    if key == "click_found" and (action[key] is not True or action.get("recheck") is not True
            or ("use_match_size" in action and action["use_match_size"] is not True)):
        raise ValueError("oas_source click_found requires recheck: true and the full fresh match box")


def sample_oas_point(rect, target: str) -> tuple[int, int]:
    """U atom/image.py:453-454; atom/click.py:31-34. X then Y, n=3."""
    validate_oas_rect(rect)
    if target not in ("rule_image", "rule_click"):
        raise ValueError("unsupported oas_source target")
    # Lazy import avoids device.__init__ -> base -> source_click import cycles.
    from .device._oas.utils import random_normal_distribution_int as normal
    x1, y1, x2, y2 = rect
    if target == "rule_image":
        return x1 + normal(0, x2 - x1, n=3), y1 + normal(0, y2 - y1, n=3)
    return normal(x1, x2, n=3), normal(y1, y2, n=3)
