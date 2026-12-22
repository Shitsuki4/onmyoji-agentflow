"""Activity calendar and expiry guards; dates are metadata, never inferred from a button click."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from .ledger import _zone
from .errors import WorkflowError


@dataclass(frozen=True)
class ActivityWindow:
    name: str
    battle_start: str
    battle_end: str
    shop_end: str | None = None
    timezone: str = "Asia/Shanghai"

    def __post_init__(self):
        try:
            start, end = self._parse(self.battle_start), self._parse(self.battle_end)
            if start > end or (self.shop_end and self._parse(self.shop_end) < end):
                raise ValueError("活动日期顺序无效")
        except (ValueError, TypeError) as error:
            raise WorkflowError(f"活动「{self.name}」元数据无效：{error}") from error

    def _parse(self, value: str | dt.datetime) -> dt.datetime:
        if isinstance(value, dt.datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=_zone(self.timezone))
            return value.astimezone(_zone(self.timezone))
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_zone(self.timezone))
        return parsed.astimezone(_zone(self.timezone))

    def battle_open(self, now: dt.datetime | None = None) -> bool:
        now = now or dt.datetime.now(_zone(self.timezone))
        if now.tzinfo is None:
            now = now.replace(tzinfo=_zone(self.timezone))
        now = now.astimezone(_zone(self.timezone))
        return self._parse(self.battle_start) <= now <= self._parse(self.battle_end)

    def shop_open(self, now: dt.datetime | None = None) -> bool:
        if not self.shop_end:
            return False
        now = now or dt.datetime.now(_zone(self.timezone))
        if now.tzinfo is None:
            now = now.replace(tzinfo=_zone(self.timezone))
        return self._parse(self.battle_start) <= now.astimezone(_zone(self.timezone)) <= self._parse(self.shop_end)

    def state(self, now: dt.datetime | None = None) -> str:
        """Return a stable calendar state for display clients."""
        current = now or dt.datetime.now(_zone(self.timezone))
        if current.tzinfo is None:
            current = current.replace(tzinfo=_zone(self.timezone))
        current = current.astimezone(_zone(self.timezone))
        start = self._parse(self.battle_start)
        end = self._parse(self.battle_end)
        if current < start:
            return "upcoming"
        if current <= end:
            return "active"
        if self.shop_end and current <= self._parse(self.shop_end):
            return "battle_ended_shop_open"
        return "ended"

    def assert_battle_open(self, now=None):
        if not self.battle_open(now):
            raise WorkflowError(f"活动「{self.name}」已不在战斗期；只允许查看/兑换到期前商店，不会开打旧 Boss")


def workflow_activity(raw: dict) -> ActivityWindow | None:
    data = raw.get("activity")
    if not data:
        return None
    required = ("name", "battle_start", "battle_end")
    if any(k not in data for k in required):
        raise WorkflowError("activity 需要 name、battle_start、battle_end")
    return ActivityWindow(**{k: data[k] for k in ("name", "battle_start", "battle_end", "shop_end", "timezone")
                             if k in data})


def activity_status(raw: dict, now=None) -> dict:
    """Return display metadata for a workflow activity without authorizing a run."""
    activity = workflow_activity(raw)
    if activity is None:
        return {"has_activity": False, "available": True, "expired": False,
                "state": "none", "battle_open": None, "shop_open": None, "reason": ""}
    battle_open = activity.battle_open(now)
    shop_open = activity.shop_open(now)
    state = activity.state(now)
    reason = {
        "upcoming": "活动尚未开始",
        "active": "",
        "battle_ended_shop_open": "活动战斗期已结束，商店仍开放",
        "ended": "活动已结束",
    }[state]
    return {"has_activity": True, "name": activity.name, "state": state,
            "available": battle_open, "expired": state in ("battle_ended_shop_open", "ended"),
            "battle_open": battle_open,
            "shop_open": shop_open, "reason": reason,
            "battle_start": activity.battle_start, "battle_end": activity.battle_end,
            "shop_end": activity.shop_end}
