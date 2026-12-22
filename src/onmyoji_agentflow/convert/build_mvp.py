"""Build the three MVP workflows (御魂 / 个人结界突破 / 探索) from converted assttyys data.

The states below are a hand translation of assttyys funcs (operator arrays
are taken verbatim from the converted ``funcs/*.yaml``; the ``operatorFunc``
logic of each func is re-expressed with conditions and counters). Each state
records the func/operator it comes from in ``from``. Running this module
regenerates ``data/workflows/*.yaml`` deterministically.

assttyys_autojs: MIT License, Copyright (c) 2019 Chaos.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..yamlio import dump_yaml, load_yaml

HEADER = ("# 由 onmyoji_agentflow.convert.build_mvp 从 assttyys_autojs 的识别数据生成，请勿手改坐标；\n"
          "# 需要调整时改 build_mvp.py 或交给 agent 监管修复（会在 git 分支上提交）。\n"
          "# 识别数据来源 https://github.com/zzliux/assttyys_autojs  MIT License, Copyright (c) 2019 Chaos\n")


class Funcs:
    def __init__(self, conv_dir: Path):
        self.dir = conv_dir
        self.colors = load_yaml(conv_dir / "colors.yaml")["resources"]
        self.changed_color_names: set[str] = set()
        self._cache: dict[int, dict] = {}

    def f(self, fid: int) -> dict:
        if fid not in self._cache:
            self._cache[fid] = load_yaml(self.dir / "funcs" / f"{fid:03d}.yaml")
        return self._cache[fid]

    def op(self, fid: int, idx: int) -> dict:
        return self.f(fid)["operators"][idx]

    def when(self, fid: int, idx: int) -> dict:
        o = self.op(fid, idx)
        if o.get("detect"):
            return {"res": o["detect"]}
        if o.get("detect_points"):
            return {"colors": o["detect_points"]}
        raise KeyError(f"func {fid} operator {idx} has no detection")

    def color_changed(self, fid: int, idx: int) -> bool:
        operator = self.op(fid, idx)
        return operator.get("detect") in self.changed_color_names

    def rect(self, fid: int, idx: int, k: int = 0) -> list:
        return self.op(fid, idx)["oper"][k]["rect"]

    def click(self, fid: int, idx: int, k: int = 0, **extra) -> dict:
        o = self.op(fid, idx)["oper"][k]
        d = {"click": o["rect"], "delay": o["delay"]}
        if o.get("press_ms"):
            d["press_ms"] = o["press_ms"]
        d.update(extra)
        return d

    def click_random(self, fid: int, idx: int, step: int = 0) -> dict:
        steps = self.op(fid, idx)["oper_step_random"][step]
        return {"click_random": [s["rect"] for s in steps], "delay": steps[0]["delay"]}


# A battle is "pending" from the click that starts it until any result screen (or the screen it was
# started from) shows up again. Counting on the first result screen of *any* kind matters: on real
# MuMu 12 devices the victory drum (002 #6) is often skipped or missed and the run goes straight
# to the 统计 / 达摩 screens, so counting only on the drum left ``done`` at 0 forever.
# ``started`` is set once the fight is actually seen (准备 / 战斗 screens), so the start screen still
# showing for a tick right after the click does not count as "back from the battle".
SETTLE_COUNT = {"done": "done + pending", "pending": 0, "started": 0}
BACK_COUNT = {"done": "done + started", "pending": "pending * (1 - started)", "started": 0}
CLICKED = {"pending": 1, "started": 0}
SEEN_FIGHT = {"started": "pending"}


def common_battle_states(F: Funcs, on_settle: dict | None = None) -> list[dict]:
    """assttyys 001 准备 / 002 退出结算 (the operators that matter for solo battles)."""
    count = on_settle or SETTLE_COUNT
    out = [
        {"id": "stamina_empty", "desc": "体力不足，停止", "from": "assttyys 002 #19",
         "when": F.when(2, 19), "do": [{"stop": "体力不足"}]},
    ]
    settle = [(6, "单人胜利太鼓"), (0, "左上角贪吃鬼"), (1, "左上角贪吃鬼(MuMu)"), (2, "已打开的达摩 1"),
              (3, "已打开的达摩 2"), (4, "已打开的达摩 3"), (11, "左上角统计图标"), (14, "掉落物金框")]
    for idx, label in settle:
        # a battle counts as done on the first result screen of any kind (first tick of the visit)
        out.append({"id": f"settle_{idx}", "desc": f"结算界面：{label}，点击退出", "from": f"assttyys 002 #{idx}",
                    "when": F.when(2, idx), "do": [{"set": dict(count), "first": True}, F.click_random(2, idx)],
                    "max_repeat": 10, "progress": True})
    # 御魂 柒层 and up (seen on 拾层, 2026-11-17) and the 超鬼王 event put up a result panel of their own:
    # 「通关时间 00:35」 + 「今日已获得裂变之眼」 + 「点击屏幕继续」, none of the assttyys result colours match it.
    out.append({"id": "settle_continue", "desc": "结算界面：通关时间 / 活动结算面板（点击屏幕继续），点击继续",
                "from": "实机 MuMu 12 拾层截图",
                "when": {"text": "点击屏幕继续", "region": [480, 640, 320, 80]},
                "do": [{"set": dict(count), "first": True}, {"click": [540, 600, 740, 690], "delay": 1500}],
                "max_repeat": 10, "progress": True})
    lose_count = dict(count)
    if "pending" in lose_count:
        lose_count["losses"] = "losses + pending"
    else:
        lose_count["losses"] = "losses + 1"
    out += [
        {"id": "settle_lose", "desc": "单人失败太鼓，点击退出", "from": "assttyys 002 #9",
         "when": F.when(2, 9), "do": [{"set": lose_count, "first": True}, F.click_random(2, 9)],
         "max_repeat": 10, "progress": True},
        {"id": "settle_overflow", "desc": "御魂溢出确认框，点确认", "from": "assttyys 002 #13",
         "when": F.when(2, 13), "do": [F.click(2, 13)], "max_repeat": 5},
        {"id": "settle_cancel_box", "desc": "取消确认框，点确认", "from": "assttyys 002 #21",
         "when": F.when(2, 21), "do": [F.click(2, 21)], "max_repeat": 5},
        {"id": "battle_manual", "desc": "战斗中是手动状态，开启自动", "from": "assttyys 001 #1",
         "when": F.when(1, 1), "do": [{"set": SEEN_FIGHT, "first": True}, F.click(1, 1)], "max_repeat": 5},
        {"id": "prepare", "desc": "准备界面，点准备", "from": "assttyys 001 #0",
         "when": F.when(1, 0), "do": [{"set": SEEN_FIGHT, "first": True}, F.click(1, 0)], "max_repeat": 10},
        # A long fight (a weak team on 八岐大蛇 叁层 easily takes over a minute) must not trip the
        # 60 s unknown-screen limit: the in-battle screen is a known state that just waits.
        {"id": "in_battle", "desc": "战斗中（自动），等待", "from": "assttyys 资源 战斗界面",
         "when": {"res": "战斗界面"}, "do": [{"set": SEEN_FIGHT, "first": True}, {"wait": 1000}],
         "max_repeat": 3600},
    ]
    return out


LIMITS = {"timeout_s": 4 * 3600, "unknown_timeout_s": 60, "stuck_timeout_s": 120,
          "no_progress_timeout_s": 600, "max_repeat": 20}


# ---------------------------------------------------------------- navigation (OCR text conditions)
# Taken on a real Win10 + MuMu 12 (1280x720, 新版界面) account; see docs/玩法说明.md.
COURTYARD = {"all": [{"text": "式神录", "region": [1080, 640, 110, 55]},
                     {"text": "阴阳寮", "region": [515, 640, 120, 55]}]}
COURTYARD_EXPLORE = {"text": "探索", "region": [250, 120, 900, 230]}   # the 探索 lantern (skips the chat ticker)
EXPLORE_MAP_COMPAT = {
    "type": "colors",
    "points": [[36, 36, "#f7e3a5"], [117, 26, "#f7efb5"],
                 [1164, 25, "#d6b289"], [1223, 23, "#d6ad86"],
                 [1165, 157, "#c4ae89"]],
    "desc": "MuMu 12 1280x720 探索地图兼容标记，避开动态角色或引导覆盖的像素点",
}
# The same MuMu account can render the exploration map in two stable colour
# grades.  Keep separate anchors so a dark map does not force a global
# similarity reduction that would create false positives on other screens.
EXPLORE_MAP_COMPAT_DARK = {
    "type": "colors",
    "points": [[36, 36, "#b8a97a"], [117, 26, "#bbb289"],
               [1164, 25, "#a18566"], [1223, 23, "#9f8263"],
               [1165, 157, "#938363"]],
    "desc": "MuMu 12 1280x720 暗色探索地图兼容标记，来自稳定实机截图",
}
EXPLORE_MAP = {"any": [
    {"res": "探索地图界面"},
    {"res": "探索地图界面_实机兼容"},
    {"res": "探索地图界面_实机兼容_暗色"},
]}
CHAPTER_TITLE = {"any": [
    {"find": "探索_主线章节标题", "pick": "last"},
    {"text": "", "pattern": r"第[一二三四五六七八九十百零两0-9]+章",
     "region": [1040, 200, 240, 400], "pick": "last"},
]}
# 「确定要退出游戏？」 (a back press too many in the courtyard): always answer 取消
EXIT_DIALOG_STATE = {
    "id": "exit_dialog", "desc": "「确定要退出游戏？」弹框，点取消",
    "when": {"all": [{"text": "退出游戏", "region": [330, 315, 330, 60]}, {"text": "取消", "region": [740, 415, 130, 50]}]},
    "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}], "max_repeat": 3}


def nav_states(guard: str, target: str, target_rect: list, target_desc: str) -> list:
    """Courtyard -> 探索大地图 -> ``target`` (a bottom-bar entry of the big exploration map).

    Lowest priority: only used when no in-game state of the workflow matched, and only while
    ``guard`` (e.g. ``runs < max_runs``) holds, so a finished run never walks back in."""
    return [
        dict(EXIT_DIALOG_STATE),
        {"id": f"nav_{target}", "desc": f"探索大地图，点底部「{target_desc}」",
         "when": {"all": [{"expr": guard}, EXPLORE_MAP]},
         "do": [{"click": f"nav_{target}", "delay": 1500}], "max_repeat": 3},
        {"id": "nav_courtyard", "desc": "在庭院，点「探索」灯笼进探索大地图",
         "when": {"all": [{"expr": guard}, COURTYARD, COURTYARD_EXPLORE]},
         "do": [{"click_found": True, "offset": [-12, -8, 12, 8], "delay": 2500}], "max_repeat": 3},
    ], {f"nav_{target}": {"type": "click", "rect": target_rect,
                          "desc": f"探索大地图底部「{target_desc}」入口（新版界面实机坐标）"},
        "探索地图界面_实机兼容": EXPLORE_MAP_COMPAT,
        "探索地图界面_实机兼容_暗色": EXPLORE_MAP_COMPAT_DARK}


# 八岐大蛇 challenge screen: layer list on the left (壹..陆), text centres measured by OCR on the real device
OROCHI_LAYER_Y = [126, 231, 335, 438, 542, 645]


def build_orochi(F: Funcs) -> dict:
    nav, nav_inline = nav_states("runs < max_runs", "soul", [165, 676, 195, 704], "御魂")
    nav_inline["nav_orochi_card"] = {"type": "click", "rect": [105, 440, 145, 500],
                                     "desc": "御魂选择界面最左边的八岐大蛇卡片（实机坐标）"}
    layer_states = [
        {"id": f"layer_{n}", "desc": f"八岐大蛇挑战界面，先选第 {n} 层",
         "when": {"all": [{"expr": f"layer == {n} and layer_set == 0 and runs == 0"},
                          {"text": "岐大", "region": [0, 90, 100, 150]}]},
         "do": [{"click": [110, y - 12, 170, y + 12], "delay": 1000}, {"set": {"layer_set": 1}}], "max_repeat": 2}
        for n, y in enumerate(OROCHI_LAYER_Y, start=1)] + [
        # 柒..拾 层 sit lower in the scrolled list: find the layer name by OCR and click it
        {"id": f"layer_{n}", "desc": f"八岐大蛇挑战界面，先选第 {n} 层（按文字找）",
         "when": {"all": [{"expr": f"layer == {n} and layer_set == 0 and runs == 0"},
                          {"text": "岐大", "region": [0, 90, 100, 150]},
                          {"text": f"{cn}层", "region": [95, 90, 140, 620]}]},
         "do": [{"click_found": True, "offset": [-20, -10, 20, 10], "delay": 1000}, {"set": {"layer_set": 1}}],
         "max_repeat": 2}
        for n, cn in ((7, "柒"), (8, "捌"), (9, "玖"), (10, "拾"))]
    # A specified layer is a safety boundary.  The challenge button belongs to
    # whichever layer the game currently has selected, so it must stay
    # disabled until the requested layer has been positively selected.
    challenge_layer_ready = {"expr": "layer == 0 or layer_set == 1"}
    challenge_screen = {"any": [F.when(6, k) for k in range(len(F.f(6)["operators"]))]}
    layer_selection_required = {
        "id": "layer_selection_required",
        "desc": "指定御魂层未识别，阻止挑战当前选中层",
        "when": {"all": [challenge_screen, {"expr": "layer > 0 and layer_set == 0"}]},
        "do": [{"stop": {"reason": "未识别到指定御魂层，已阻止挑战当前选中层",
                               "result": "blocked", "verified": False}}],
        "max_repeat": 1,
    }
    return {
        "format": 1, "name": "orochi", "title": "御魂（个人）",
        "desc": "在御魂挑战界面反复挑战，达到次数或体力不足时停止。对应 assttyys 方案「个人御魂」里的 001 准备、002 退出结算、006 御魂/御灵/秘闻挑战。",
        "resources": ["assttyys/colors.yaml"],
        "similarity": 93,
        "params": {"max_runs": {"default": 30, "min": 1, "max": 999, "desc": "挑战次数"},
                   "layer": {"default": 0, "min": 0, "max": 10,
                             "desc": "八岐大蛇第几层（1-10；7-10 层按文字在列表里找；0 = 不动，用游戏里当前选中的层）"}},
        "vars": {"runs": 0, "done": 0, "losses": 0, "pending": 0, "started": 0, "layer_set": 0},
        "limits": dict(LIMITS),
        "inline_resources": nav_inline,
        # no stop_when: stop on the challenge / raid screen once the runs are used up, never on a result screen
        "counts": {"done": "max_runs"},
        "states": common_battle_states(F) + layer_states + [
            # back on the challenge screen with every run used: the last battle is over, stop
            {"id": f"challenge_done_{k}", "desc": "挑战界面，次数已打满，结束", "from": f"assttyys 006 #{k}",
             "when": {"all": [F.when(6, k), challenge_layer_ready,
                               {"expr": "runs >= max_runs and (pending == 0 or started == 1)"}]},
             "do": [{"set": BACK_COUNT, "first": True}, {"wait": 1500}],
             "max_repeat": 2, "on_repeat": "stop", "repeat_reason": "挑战次数已打满，停止"}
            for k in range(len(F.f(6)["operators"]))
        ] + [
            layer_selection_required,
        ] + [
            {"id": f"challenge_{k}", "desc": "挑战界面，点挑战", "from": f"assttyys 006 #{k}",
             # assttyys 006: if the challenge screen is still there after 3 clicks, stop
             # (the second half keeps retrying the last click while the battle has not started)
              "when": {"all": [F.when(6, k), challenge_layer_ready,
                               {"expr": "runs < max_runs or (pending == 1 and started == 0)"}]},
             "do": [{"set": BACK_COUNT, "first": True}, F.click(6, k),
                    {"inc": "runs", "first": True}, {"set": CLICKED, "first": True}],
             "max_repeat": 3, "on_repeat": "stop", "repeat_reason": "连续 3 次点挑战没反应（可能体力不足），停止",
             "progress": True}
            for k in range(len(F.f(6)["operators"]))
        ] + [
            {"id": "nav_orochi", "desc": "御魂选择界面（右下角「掉落日历」），点最左边的「八岐大蛇」",
             "when": {"all": [{"expr": "runs < max_runs"}, {"text": "御魂", "region": [140, 15, 100, 45]},
                              {"text": "掉落日历", "region": [1140, 665, 135, 50]}]},
             "do": [{"click": "nav_orochi_card", "delay": 2500}], "max_repeat": 3},
        ] + nav,
    }


MEDAL_ORDER = ["呱太", "4", "5", "3", "2", "1", "0"]  # assttyys 009 default priority
MEDAL_ORDER_WEAK = ["呱太", "0", "1", "2", "3", "4", "5"]  # fewest medals first


def build_realm_raid(F: Funcs) -> dict:
    attack_off = F.rect(8, 0, 0)        # [0, 0, 119, 49]
    medal_off = F.rect(9, 0, 0)         # [30, 10, 160, 80]
    states = common_battle_states(F) + [
        {"id": "attack", "desc": "已选中结界（界面变暗），点进攻", "from": "assttyys 008 #1 + 结界_进攻",
         "when": {"all": [F.when(8, 1), {"find": "结界_进攻", "region": F.rect(8, 0, 2)},
                          {"expr": "runs < max_runs or (pending == 1 and started == 0)"}]},
         "do": [{"click_found": True, "offset": attack_off, "delay": F.op(8, 0)["oper"][0]["delay"]},
                {"inc": "runs", "first": True}, {"set": CLICKED, "first": True}],
         # assttyys 008 counts the clicks and stops the script when attacking keeps failing
         "max_repeat": 3, "on_repeat": "stop", "repeat_reason": "连续 3 次点进攻没反应（可能突破券用完），停止",
         "progress": True},
    ]
    # weak_first=1: fewest medals first (fewer medals usually = weaker defence), the order the
    # 「挑最弱的 3 个打完就刷新」 strategy needs; weak_first=0 keeps the assttyys order.
    for order, flag in ((MEDAL_ORDER, 0), (MEDAL_ORDER_WEAK, 1)):
        for m in order:
            states.append({
                "id": f"medal_{m}" + ("_weak" if flag else ""), "desc": f"突破界面，选 {m} 勋章的结界",
                "from": "assttyys 009 #0",
                "when": {"all": [F.when(9, 0), {"find": f"结界_{m}勋章"},
                                 {"expr": f"runs < max_runs and weak_first == {flag}"}]},
                "do": [{"set": BACK_COUNT, "first": True},
                       {"click_found": True, "offset": medal_off, "delay": F.op(9, 0)["oper"][0]["delay"]}],
                "max_repeat": 6})
    states.insert(len(states) - 2 * len(MEDAL_ORDER), {
        "id": "raid_done", "desc": "回到突破界面，次数已打满，结束", "from": "assttyys 009 #0",
        "when": {"all": [F.when(9, 0), {"expr": "runs >= max_runs and (pending == 0 or started == 1)"}]},
        "do": [{"set": BACK_COUNT, "first": True}, {"wait": 1500}],
        "max_repeat": 2, "on_repeat": "stop", "repeat_reason": "进攻次数已打满，停止"})
    # every 结界 on the page broken (no medal left): refresh when allowed, or say the refresh is cooling down
    states += [
        {"id": "refresh_confirm", "desc": "「刷新后攻破记录进度将重置，确定吗？」点确定",
         "when": {"all": [{"text": "刷新后", "region": [400, 270, 480, 80]}, {"text": "确定", "region": [690, 410, 130, 55]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 2000}], "max_repeat": 2},
        {"id": "refresh_cooling", "desc": "本页都打过了，刷新按钮在冷却（显示倒计时），停止",
         "when": {"all": [F.when(9, 0), {"expr": "runs < max_runs"},
                          {"text": "", "pattern": r"刷新\d{1,2}[:：]\d{2}", "region": [990, 575, 130, 45]}]},
         "do": [{"wait": 1500}], "max_repeat": 2, "on_repeat": "stop",
         "repeat_reason": "本页结界都打过了，刷新还在冷却（5 分钟），停止"},
        {"id": "refresh", "desc": "本页都打过了，点「刷新」换一页（auto_refresh=1 时）",
         "when": {"all": [F.when(9, 0), {"expr": "runs < max_runs and auto_refresh == 1 and refreshes < max_refresh"},
                          {"text": "刷新", "region": [990, 575, 130, 45]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}, {"inc": "refreshes"},
                {"set": {"page_base": "done - losses"}}],
         "max_repeat": 2},
    ]
    states.append({"id": "all_broken", "desc": "突破界面上找不到可打的结界，停止", "from": "assttyys 009 #0",
                   "when": F.when(9, 0), "do": [{"wait": 1500}],
                   "max_repeat": 3, "on_repeat": "stop", "repeat_reason": "本页结界都打过了（没有开自动刷新，或刷新次数已用完）"})
    # a lost 结界 keeps its medal, so the medal states would attack the same one again and again:
    # after ``lose_limit`` losses in a row refresh the page (if allowed and not cooling down) or stop
    for st in states:
        if st["id"].startswith("settle_") and st["id"] not in ("settle_overflow", "settle_cancel_box"):
            val = "streak + 1" if st["id"] == "settle_lose" else "0"
            st["do"].insert(0, {"set": {"streak": val}, "first": True})
    lose = "streak >= lose_limit and runs < max_runs"
    lose_states = [
        {"id": "lose_cooling", "desc": f"连续打输，刷新还在冷却，停止",
         "when": {"all": [F.when(9, 0), {"expr": lose},
                          {"text": "", "pattern": r"刷新\d{1,2}[:：]\d{2}", "region": [990, 575, 130, 45]}]},
         "do": [{"wait": 1000}], "max_repeat": 2, "on_repeat": "stop",
         "repeat_reason": "连续打输，打不过本页剩下的结界，刷新还在冷却（5 分钟），停止"},
        {"id": "lose_refresh", "desc": "连续打输，点「刷新」换一页",
         "when": {"all": [F.when(9, 0), {"expr": lose + " and auto_refresh == 1 and refreshes < max_refresh"},
                          {"text": "刷新", "region": [990, 575, 130, 45]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}, {"inc": "refreshes"},
                {"set": {"streak": 0, "page_base": "done - losses"}}], "max_repeat": 2},
        {"id": "lose_stop", "desc": "连续打输，又不能刷新，停止",
         "when": {"all": [F.when(9, 0), {"expr": lose}]},
         "do": [{"stop": "连续打输，打不过本页剩下的结界（没开自动刷新，或刷新次数已用完），停止"}]},
    ]
    # 「挑最弱的 3 个，打完就刷新」: 3 breaks on a page already pay the 5 勾玉, so refresh instead of
    # fighting the harder rest (wins_per_page=0 turns it off). Low win rate this run -> stop and keep
    # the tickets (min_win_pct=0 turns it off; only judged after min_rate_n battles).
    quota = "wins_per_page > 0 and done - losses - page_base >= wins_per_page and runs < max_runs"
    rate = "min_win_pct > 0 and done >= min_rate_n and (done - losses) * 100 < min_win_pct * done"
    guard_states = [
        {"id": "win_rate_stop", "desc": "本轮胜率太低，停手留突破券",
         "when": {"all": [F.when(9, 0), {"expr": rate}]},
         "do": [{"stop": "本轮结界突破胜率低于下限，停手留券（胜率低）"}]},
        {"id": "page_quota_cooling", "desc": "本页已拿满 3 胜奖励，刷新还在冷却，停止",
         "when": {"all": [F.when(9, 0), {"expr": quota},
                          {"text": "", "pattern": r"刷新\d{1,2}[:：]\d{2}", "region": [990, 575, 130, 45]}]},
         "do": [{"wait": 1000}], "max_repeat": 2, "on_repeat": "stop",
         "repeat_reason": "本页已打下够数的结界，刷新还在冷却（5 分钟），停止"},
        {"id": "page_quota_refresh", "desc": "本页已打下够数的结界（拿到攻破 3 个的奖励），点「刷新」换一页",
         "when": {"all": [F.when(9, 0), {"expr": quota + " and auto_refresh == 1 and refreshes < max_refresh"},
                          {"text": "刷新", "region": [990, 575, 130, 45]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}, {"inc": "refreshes"},
                {"set": {"streak": 0, "page_base": "done - losses"}}], "max_repeat": 2},
        {"id": "page_quota_stop", "desc": "本页已打下够数的结界，又不能刷新，停止",
         "when": {"all": [F.when(9, 0), {"expr": quota}]},
         "do": [{"stop": "本页已打下够数的结界，刷新次数已用完（或没开自动刷新），停止"}]},
    ]
    first_medal = next(i for i, st in enumerate(states) if st["id"].startswith("medal_"))
    states[first_medal:first_medal] = guard_states + lose_states
    nav, nav_inline = nav_states("runs < max_runs", "raid", [266, 676, 296, 704], "结界突破")
    states += nav
    return {
        "format": 1, "name": "realm_raid", "title": "个人结界突破",
        "desc": ("在个人结界突破界面按「呱太->4->5->3->2->1->0」勋章顺序选结界并进攻，"
                 "进攻连续无反应（突破券用完）或达到次数后停止；本页打完会自动刷新（冷却中就停止）。"
                 "由 assttyys 008/009 翻译；「打九退四」、锁定阵容没有做。"),
        "requires": ["账号已加入阴阳寮（没入寮时进不了结界突破，会提示先加入阴阳寮）"],
        "resources": ["assttyys/colors.yaml"],
        "similarity": 93,
        "params": {"max_runs": {"default": 30, "min": 1, "max": 300, "desc": "进攻次数上限"},
                   "auto_refresh": {"default": 1, "min": 0, "max": 1, "desc": "本页打完自动刷新（1 开 / 0 关）"},
                   "max_refresh": {"default": 3, "min": 0, "max": 50, "desc": "一次运行最多刷新几次"},
                   "lose_limit": {"default": 2, "min": 1, "max": 30, "desc": "连续打输几次就换一页（或停止）"},
                   "weak_first": {"default": 0, "min": 0, "max": 1,
                                  "desc": "1 = 先打勋章最少的结界（通常最弱）；0 = assttyys 默认顺序"},
                   "wins_per_page": {"default": 0, "min": 0, "max": 9,
                                     "desc": "每页打下几个就刷新（3 = 拿到攻破 3 个的 5 勾玉就换页；0 关）"},
                   "min_win_pct": {"default": 0, "min": 0, "max": 100,
                                   "desc": "本轮胜率低于这个百分比就停手留券（0 关）"},
                   "min_rate_n": {"default": 4, "min": 1, "max": 50,
                                  "desc": "打满几场之后才按胜率判断"}},
        "vars": {"runs": 0, "done": 0, "losses": 0, "pending": 0, "started": 0, "refreshes": 0, "streak": 0,
                 "page_base": 0},
        "limits": dict(LIMITS),
        "inline_resources": nav_inline,
        # no stop_when: stop on the challenge / raid screen once the runs are used up, never on a result screen
        "counts": {"done": "max_runs"},
        "states": states,
        # The 「暂未加入任何阴阳寮，是否前往申请加入？」 prompt (no counterpart in assttyys/OAS).
        # Points taken by the agent on a real Win10 + MuMu 12 screenshot (1280x720, RGB hex) and
        # checked there: all match the prompt, none match the 御魂 / 探索 / 庭院 screens.
        "blockers": [{
            "id": "no_guild",
            "desc": ("点结界突破时弹出「暂未加入任何阴阳寮，是否前往申请加入？」，或加入后还没建自己的结界时弹出"
                     "「尚未创建阴阳寮结界，是否前往创建？」（两种弹框版式一样，实机截图都能认出）"),
            "when": {"colors": [
                [451, 428, "#da624a"], [481, 426, "#d9614a"],      # red 取消
                [679, 422, "#e9b05e"], [688, 452, "#e9b05e"],      # yellow 前往申请
                [450, 362, "#d9c5ae"], [490, 362, "#d9c5ae"], [530, 362, "#d9c5ae"],  # dialog
                [470, 240, "#c6b19c"], [700, 240, "#c6b29b"],      # title bar
                [1140, 627, "#4d472f"],                            # dimmed background
            ]},
            "message": ("进不了个人结界突破：账号还没加入阴阳寮，或加入后还没创建自己的阴阳寮结界。"
                        "请先在游戏里加入阴阳寮，并在寮里点「结界」创建结界后再运行"),
        }],
    }


EXPLORATION_EXIT_DIALOG = {"all": [
    {"colors": [[400, 300, "#cbb59c"], [850, 315, "#cbb59c"], [450, 416, "#f3b25e"], [821, 416, "#f3b25e"]]},
    {"text": "确认退出探索", "region": [475, 285, 320, 70]},
]}


def build_exploration(F: Funcs) -> dict:
    op0 = F.op(14, 0)["oper"]
    icon_off = op0[0]["rect"]           # [0, 0, 42, 51] added to the found icon
    swipe_from, swipe_to = op0[1]["rect"], op0[2]["rect"]
    explore_map = F.when(14, 0)
    leave = [F.click(14, 0, 3), {"set": {"exit_requested": 1}}]
    reset_visit = {"swipes": 0, "label_retries": 0, "exit_requested": 0}
    chapter_screen = {"any": [F.when(14, 4), F.when(14, 3), EXPLORE_MAP]}
    boss_icon = {"find": "探索_挑战BOSS"}
    challenge_icon = {"find": "探索_挑战"}
    challenge = {"click_found": True, "offset": icon_off, "delay": op0[0]["delay"]}
    search_retest_ms = 500
    label_height = op0[5]["rect"][2]
    labels = {"打经验": "探索_经验标识", "打掉落": "探索_掉落标识"}
    filter_states = []
    for mode, label in labels.items():
        mode_guard = {"expr": f"challenge_type == {mode!r}"}
        filter_states.extend([
            {"id": f"challenge_{mode}", "desc": f"挑战离{mode[1:]}标识最近的小怪",
             "from": f"assttyys 014 {label}",
             "when": {"all": [mode_guard, explore_map, {"not": F.when(14, 2)}, {"not": boss_icon},
                              {"find_near": {"target": "探索_挑战", "reference": label, "max_below": label_height,
                                             "max_distance": label_height * 15 * 1.414}}]},
             "do": [challenge, {"set": {"label_retries": 0}}], "retest_ms": search_retest_ms,
             "max_repeat": 4, "progress": True},
            {"id": f"wait_label_{mode}", "desc": f"等待{mode[1:]}标识出现",
             "from": f"assttyys 014 {label} keepScreen",
             "when": {"all": [mode_guard, explore_map, {"expr": "label_retries < 4"}, {"not": {"find": label}}]},
             "do": [{"wait": 400}, {"inc": "label_retries"}], "max_repeat": 4},
        ])
    swipe_states = [
        {"id": sid, "desc": "当前屏幕没有符合条件的挑战图标，向左划地图",
         "from": "assttyys 014 regionBezierSwipe",
         "when": {"all": [explore_map, {"expr": f"swipes < max_swipes and swipe_speed == {speed!r}"}]},
         "do": [{"swipe": {"from": swipe_from, "to": swipe_to}, "duration_ms": duration, "delay": 200},
                {"inc": "swipes"}, {"set": {"label_retries": 0}}], "max_repeat": 40}
        for sid, speed, duration in (("swipe_map", "慢", [800, 1200]), ("swipe_map_fast", "快", [200, 400]),
                                     ("swipe_map_medium", "中", [500, 700]))
    ]
    battle_states = common_battle_states(F, {"rounds": "rounds + boss", "boss": 0})
    next(state for state in battle_states if state["id"] == "stamina_empty")["do"] = [
        {"stop": {"reason": "体力不足", "result": "blocked", "verified": False}}]
    loss = next(state for state in battle_states if state["id"] == "settle_lose")
    loss["do"][0]["set"].pop("rounds")
    states = battle_states + [
        {"id": "confirm_leave_map", "desc": "确认退出探索地图", "from": "assttyys 014 #0 oper[4]，实机退出弹窗",
         "when": {"all": [{"expr": "exit_requested == 1"}, EXPLORATION_EXIT_DIALOG]},
         "do": [F.click(14, 0, 4, recheck=True), {"set": reset_visit}], "max_repeat": 3},
        {"id": "wait_leave_map", "desc": "已点返回，等待退出探索弹窗",
         "when": {"all": [{"expr": "exit_requested == 1"}, explore_map]},
         "do": [{"wait": 350}], "max_repeat": 5},
        # Rounds used up: do not stop on the result screen (「点击屏幕继续」) but leave the chapter
        # map and stop once the chapter / big exploration map is on screen.
        {"id": "rounds_done_leave", "desc": "轮数已打满，还在章节地图里：点左上角返回并确认退出",
         "from": "assttyys 014 #0 oper[3]/[4]",
         "when": {"all": [explore_map, {"expr": "rounds >= max_rounds"}]},
         "do": leave, "max_repeat": 4},
        {"id": "rounds_done", "desc": "轮数已打满，已回到章节界面或探索大地图，结束",
         "when": {"all": [chapter_screen, {"expr": "rounds >= max_rounds"}]},
         "do": [{"stop": {"reason": "探索轮数已打满，已回到章节界面", "result": "completed", "verified": True}}]},
        {"id": "boss_appeared", "desc": "首领出现，点首领", "from": "assttyys 014 #2",
         "when": F.when(14, 2), "do": [{"wait": 1000}, F.click(14, 2), {"set": {"boss": 1, "swipes": "max_swipes", "label_retries": 0}}], "max_repeat": 4, "progress": True},
        {"id": "challenge_boss", "desc": "地图里有首领挑战图标，点它", "from": "assttyys 014 探索_挑战BOSS",
         "when": {"all": [explore_map, boss_icon]},
         "do": [challenge, {"set": {"boss": 1, "swipes": "max_swipes", "label_retries": 0}}],
         "retest_ms": search_retest_ms, "max_repeat": 4, "progress": True},
        {"id": "challenge", "desc": "地图里有小怪挑战图标（无差别），点它", "from": "assttyys 014 探索_挑战",
         "when": {"all": [{"expr": "challenge_type == '无差别'"}, explore_map,
                          {"not": F.when(14, 2)}, {"not": boss_icon}, challenge_icon]},
         "do": [challenge, {"set": {"label_retries": 0}}],
         "retest_ms": search_retest_ms, "max_repeat": 4, "progress": True},
    ] + filter_states + swipe_states + [
        {"id": "leave_map", "desc": "划了 max_swipes 次还没怪，点左上角返回并确认退出", "from": "assttyys 014 #0 oper[3]/[4]",
         "when": explore_map,
         "do": leave, "max_repeat": 3},
        {"id": "chest", "desc": "章节界面有宝箱，先领宝箱", "from": "assttyys 014 #3/#4 + 探索_宝箱",
         "when": {"all": [{"any": [F.when(14, 4), F.when(14, 3)]}, {"find": "探索_宝箱"}]},
         "do": [{"click_found": True, "offset": [0, 0, 10, 10], "delay": 500}], "max_repeat": 4},
        {"id": "enter_normal", "desc": "章节界面（普通），点探索进入", "from": "assttyys 014 #4",
         "when": F.when(14, 4), "do": [F.click(14, 4), {"set": reset_visit}], "max_repeat": 5},
        {"id": "enter_hard", "desc": "章节界面（困难），点探索进入", "from": "assttyys 014 #3",
         "when": F.when(14, 3), "do": [F.click(14, 3), {"set": reset_visit}], "max_repeat": 5},
        {"id": "misc_5", "desc": "探索界面杂项弹窗", "from": "assttyys 014 #5",
         "when": F.when(14, 5), "do": [F.click(14, 5), F.click(14, 5, 1)], "max_repeat": 5},
        {"id": "misc_6", "desc": "探索界面杂项弹窗", "from": "assttyys 014 #6",
         "when": F.when(14, 6), "do": [F.click(14, 6)], "max_repeat": 5},
        # Big exploration map (新版界面): the chapters are listed on the right under the 「主线」 tab,
        # newest at the bottom. Pick the lowest chapter title found; if the list is not showing
        # (「玩法」 tab open), click 「主线」 first; the fixed chapter_xy is only the last resort.
        {"id": "chapter_configured", "desc": "探索大地图，点击配置中的章节坐标", "from": "assttyys 014 #1 xy",
         "when": {"all": [{"expr": "chapter_selection == '坐标'"}, EXPLORE_MAP]},
         "do": [{"click": {"x_param": "chapter_x", "y_param": "chapter_y"}, "delay": 1000, "recheck": True},
                {"set": {"tab_clicks": 0}}], "max_repeat": 5},
        {"id": "chapter_last", "desc": "探索大地图，点「主线」列表里最下面（最新）的一章", "from": "assttyys 014 #1（按新版界面改写）",
          "when": {"all": [EXPLORE_MAP, CHAPTER_TITLE]},
         "do": [{"click_found": True, "offset": [-12, 2, 10, 12], "delay": 1000}, {"set": {"tab_clicks": 0}}],
         "max_repeat": 5},
        {"id": "chapter_tab", "desc": "探索大地图，章节列表没显示：点右侧「主线」标签",
          "when": {"all": [EXPLORE_MAP, {"expr": "tab_clicks < 2"}]},
         "do": [{"click": "main_tab", "delay": 1000}, {"inc": "tab_clicks"}], "max_repeat": 3},
        {"id": "chapter_map", "desc": "探索大地图，认不出章节列表时按固定坐标点章节（可改 chapter_xy）",
          "when": EXPLORE_MAP,
         "do": [{"click": "chapter_xy", "delay": 1000}, {"set": {"tab_clicks": 0}}], "max_repeat": 5},
        dict(EXIT_DIALOG_STATE),
        {"id": "nav_courtyard", "desc": "在庭院，点「探索」灯笼进探索大地图",
         "when": {"all": [{"expr": "rounds < max_rounds"}, COURTYARD, COURTYARD_EXPLORE]},
         "do": [{"click_found": True, "offset": [-12, -8, 12, 8], "delay": 2500}], "max_repeat": 3},
        {"id": "nav_courtyard_sakura", "desc": "在樱花庭院，点「探索」灯笼进探索大地图",
         "from": "assttyys 029，新版实机庭院",
         # The normal courtyard can also display the small 「加成」 badge,
         # so the source-specific Sakura branch must exclude the normal
         # courtyard markers before it can own the click.
         "when": {"all": [{"expr": "rounds < max_rounds"},
                          {"not": {"any": COURTYARD["all"]}},
                          {"text": "加成", "region": [345, 15, 80, 80]},
                          {"text": "召唤", "region": [1000, 145, 150, 130]},
                          {"text": "探索", "region": [590, 120, 170, 135]}]},
         "do": [{"click_found": True, "offset": [-12, -8, 12, 8], "delay": 2500, "recheck": True}], "max_repeat": 3},
    ]
    return {
        "format": 1, "name": "exploration", "title": "探索（个人）",
        "desc": "探索时优先挑战首领，小怪可按经验或掉落筛选。找不到目标时滑动地图，达到上限后退出重进。",
        "resources": ["assttyys/colors.yaml"],
        "inline_resources": {
            "探索地图界面_实机兼容": EXPLORE_MAP_COMPAT,
            "探索地图界面_实机兼容_暗色": EXPLORE_MAP_COMPAT_DARK,
            "chapter_xy": {"type": "click", "rect": [1111, 464, 1131, 478],
                           "desc": "认不出章节列表时点的章节坐标，默认 1121,471（新版界面「主线」列表第三行）"},
            "main_tab": {"type": "click", "rect": [1096, 178, 1120, 194], "desc": "探索大地图右侧「主线」标签"},
            "探索_主线章节标题": {
                "type": "find_colors", "region": [1040, 200, 1240, 600], "similarity": 88, "pick": "last",
                "desc": ("探索大地图「主线」列表里的章节标题（用「第二十X章」里「二十」两个字的笔画定位；"
                         "在 MuMu 12 1280x720 实机截图上取点）"),
                "groups": [[[1120, 464, "#e2dbc8"], [1120, 474, "#e2dbc8"], [1114, 470, "#e8e3d0"],
                            [1096, 476, "#e6e0ca"], [1106, 476, "#dcd5c2"], [1110, 474, "#2d2622"],
                            [1115, 465, "#2d2622"], [1125, 475, "#2d2622"]]]},
        },
        "similarity": 93,
        "params": {"max_rounds": {"default": 20, "min": 1, "max": 500, "desc": "探索轮数（打完首领算一轮）"},
                   "max_swipes": {"default": 4, "min": 1, "max": 30, "desc": "没怪时最多滑动次数"},
                   "challenge_type": {"default": "无差别", "choices": ["无差别", *labels], "desc": "小怪挑战类型"},
                   "swipe_speed": {"default": "慢", "choices": ["快", "中", "慢"], "desc": "探索地图滑动速度"},
                   "chapter_selection": {"default": "最新", "choices": ["最新", "坐标"], "desc": "章节选择方式"},
                   "chapter_x": {"default": 1156, "min": 10, "max": 1269, "desc": "指定章节的横坐标"},
                   "chapter_y": {"default": 501, "min": 10, "max": 709, "desc": "指定章节的纵坐标"}},
        "vars": {"rounds": 0, "boss": 0, "losses": 0, "swipes": 0, "pending": 0, "started": 0,
                 "tab_clicks": 0, "label_retries": 0, "exit_requested": 0},
        "limits": dict(LIMITS),
        "counts": {"rounds": "max_rounds"},
        "states": states,
    }


MAIL_TITLE = {"text": "邮箱", "region": [580, 50, 120, 55]}
FRIEND_TITLE = {"text": "好友", "region": [580, 45, 120, 50]}
REWARD_POPUP = {"text": ["获得奖励", "获得物品"], "region": [440, 150, 400, 150]}


def build_daily_rewards(F: Funcs) -> dict:
    """Free daily supplies: claim all mail attachments and collect friendship points. OCR-driven
    (no counterpart colour script in assttyys for the new mail / friend screens)."""
    states = [
        dict(EXIT_DIALOG_STATE),
        {"id": "reward_popup", "desc": "「获得奖励」弹窗，点空白处关掉",
         "when": REWARD_POPUP, "do": [{"click": [540, 630, 740, 690], "delay": 1200}, {"inc": "claimed"}],
         "max_repeat": 5},
        {"id": "mail_confirm", "desc": "邮箱里领取时弹出的确认框，点确定",
         "when": {"all": [MAIL_TITLE, {"text": "确定", "region": [680, 540, 180, 70]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}], "max_repeat": 3},
        {"id": "mail_claim", "desc": "邮箱，点左下「一键领取」/「全部领取」",
         "when": {"all": [{"expr": "mail_clicks < 3"}, MAIL_TITLE,
                          {"text": ["一键领取", "全部领取"], "region": [20, 590, 440, 65]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}, {"inc": "mail_clicks"}],
         "max_repeat": 3},
        {"id": "mail_done", "desc": "邮箱里没有可领的了，返回庭院",
         "when": {"all": [{"expr": "mail_done == 0"}, MAIL_TITLE]},
         "do": [{"set": {"mail_done": 1}}, {"back": True, "delay": 2000}]},
        {"id": "mail_leaving", "desc": "已按过返回，邮箱还没关上，等一下（不再按返回，免得弹「退出游戏」）",
         "when": MAIL_TITLE, "do": [{"wait": 1500}], "max_repeat": 4},
        {"id": "friend_collect", "desc": "好友界面，点「一键收取」友情点",
         "when": {"all": [{"expr": "friend_clicks < 1"}, FRIEND_TITLE,
                          {"text": ["一键收取", "收取"], "region": [30, 530, 200, 65]}]},
         "do": [{"click_found": True, "offset": [-15, -8, 15, 8], "delay": 1500}, {"inc": "friend_clicks"}],
         "max_repeat": 2},
        {"id": "friend_done", "desc": "友情点收过了，返回庭院",
         "when": {"all": [{"expr": "friend_done == 0"}, FRIEND_TITLE]},
         "do": [{"set": {"friend_done": 1}}, {"back": True, "delay": 2000}]},
        {"id": "friend_leaving", "desc": "已按过返回，好友界面还没关上，等一下",
         "when": FRIEND_TITLE, "do": [{"wait": 1500}], "max_repeat": 4},
        {"id": "all_done", "desc": "庭院，邮件和友情点都领过了，结束",
         "when": {"all": [{"expr": "mail_done == 1 and friend_done == 1"}, COURTYARD]},
         "do": [{"stop": {"reason": "补给领取流程结束（邮件附件 + 好友友情点），需核对奖励回执",
                                "result": "unknown", "verified": False}}]},
        {"id": "open_mail", "desc": "庭院，点右上角邮箱",
         "when": {"all": [{"expr": "mail_done == 0"}, COURTYARD]},
         "do": [{"click": "mail_icon", "delay": 2000}], "max_repeat": 3},
        {"id": "open_friends", "desc": "庭院，点底部「好友」",
         "when": {"all": [{"expr": "mail_done == 1"}, {"expr": "friend_done == 0"}, COURTYARD]},
         "do": [{"click": "friend_icon", "delay": 2000}], "max_repeat": 3},
        {"id": "leave_explore_map", "desc": "在探索大地图，返回庭院",
         "when": EXPLORE_MAP, "do": [{"back": True, "delay": 2000}], "max_repeat": 3},
    ]
    return {
        "format": 1, "name": "daily_rewards", "title": "补给领取（邮件 + 好友友情点）",
        "desc": ("从庭院（或探索大地图）出发：打开邮箱一键领取所有附件，再到好友界面一键收取友情点，回到庭院停止。"
                 "画面用 OCR 认字（需要可选依赖 rapidocr），没有 OCR 时认不出画面会停下。"),
        "resources": ["assttyys/colors.yaml"],
        "similarity": 93,
        "params": {},
        "vars": {"mail_done": 0, "friend_done": 0, "mail_clicks": 0, "friend_clicks": 0, "claimed": 0},
        "limits": {**LIMITS, "unknown_timeout_s": 30},
        "inline_resources": {
            "探索地图界面_实机兼容": EXPLORE_MAP_COMPAT,
            "探索地图界面_实机兼容_暗色": EXPLORE_MAP_COMPAT_DARK,
            "mail_icon": {"type": "click", "rect": [1144, 35, 1164, 55], "desc": "庭院右上角邮箱"},
            "friend_icon": {"type": "click", "rect": [897, 640, 917, 660], "desc": "庭院底部「好友」"},
        },
        "states": states,
    }


def build_home(F: Funcs) -> dict:
    """Back to the courtyard from wherever the game is (used between workflows by ``oaf marathon``)."""
    settle = [s for s in common_battle_states(F) if s["id"].startswith("settle") or s["id"] in ("battle_manual", "in_battle")]
    leave = [F.click(14, 0, 3), F.click(14, 0, 4)]
    # Home only needs to confirm arrival. Keep its narrow MuMu lantern fallback
    # separate from the broad Explore target used to navigate other courtyard skins.
    courtyard = {"all": [
        {"any": [COURTYARD, {"all": [
            {"text": "探索", "region": [620, 90, 120, 110]},
            {"text": "召唤", "region": [1040, 150, 130, 100]}]}]},
        {"not": {"any": [
            {"text": "每日一签", "region": [450, 150, 380, 250]},
            {"text": "累计奖励", "region": [440, 470, 390, 100]},
            {"text": "获得奖励", "region": [400, 120, 480, 250]}]}},
    ]}
    states = [
        REWARD_HOME,
        {"id": "daily_sign_result",
         "when": {"all": [
             {"text": "", "pattern": r"第\s*\d+\s*签", "region": [440, 90, 230, 85]},
             {"text": "累计奖励", "region": [440, 470, 390, 100]}]},
         "do": [{"click": [858, 96, 885, 123], "delay": 1200}], "max_repeat": 2},
        {"id": "food_box_dialog",
         "when": {"all": [
             {"text": ["体力食盒", "体刀食盒", "经验酒壶"], "region": [450, 85, 380, 100]},
             {"text": "当前存储", "region": [490, 170, 330, 80]}]},
         "do": [{"click": [960, 150, 990, 180], "delay": 1000}], "max_repeat": 2},
        {"id": "guild_home",
         "when": {"all": [
             {"any": [{"text": "集体任务", "region": [0, 130, 200, 110]},
                      {"text": "装扮", "region": [1180, 210, 100, 100]}]},
             {"text": "寮信息", "region": [1130, 640, 150, 80]}]},
         "do": [{"click": [35, 25, 55, 50], "delay": 1600}], "max_repeat": 2},
        {"id": "known_task_or_realm_page",
         "when": {"any": [
             {"text": "花合战", "region": [90, 15, 150, 60]},
             {"text": "式神育成", "region": [80, 15, 180, 65]},
             {"text": "进入好友结界寄养式神", "region": [700, 95, 370, 60]}]},
         "do": [{"click": [30, 28, 55, 50], "delay": 1800}], "max_repeat": 4},
        {"id": "realm_home",
         "when": {"all": [
             {"text": "结界卡", "region": [875, 280, 80, 130]},
             {"any": [{"text": "式神育成", "region": [570, 280, 90, 140]},
                      {"text": "结界防守", "region": [270, 270, 110, 150]}]}]},
         "do": [{"click": [35, 25, 55, 50], "delay": 1600}], "max_repeat": 2},
        dict(EXIT_DIALOG_STATE),
        {"id": "courtyard", "desc": "已在庭院，结束", "when": courtyard, "do": [{"stop": "已回到庭院"}]},
    ] + settle + [
        {"id": "explore_chapter", "desc": "在探索章节地图或探索大地图里，点左上返回并确认退出",
         "when": {"any": [F.when(14, 0), EXPLORE_MAP]}, "do": leave, "max_repeat": 3},
        {"id": "event_pages",
         "desc": "活动总览 / 活动「祸至无日」主页 / 祸主降临页：返回键不管用（还会弹退出游戏），点左上角返回",
         "when": {"any": [
             {"text": ["祸主降临", "活动总览"], "region": [150, 18, 140, 42]},
             {"text": ["笼梦礼帖", "解厄商店"], "region": [980, 620, 260, 80]}]},
         "do": [{"click": [35, 30, 55, 50], "delay": 3000}], "max_repeat": 4},
    ]
    return {
        "format": 1, "name": "home", "title": "回到庭院",
        "desc": "只从识别过的页面回庭院；未知画面停输入并留图。",
        "resources": ["assttyys/colors.yaml"],
        "similarity": 93,
        "params": {},
        "vars": {"backs": 0, "runs": 0, "done": 0, "losses": 0, "pending": 0, "started": 0},
        "limits": {**LIMITS, "unknown_timeout_s": 20},
        "inline_resources": {
            "探索地图界面_实机兼容": EXPLORE_MAP_COMPAT,
            "探索地图界面_实机兼容_暗色": EXPLORE_MAP_COMPAT_DARK,
        },
        "states": states,
    }


def builder_color_dependencies(conv_dir: str | Path) -> dict[str, set[str]]:
    """Inspect builder outputs to find actual shared color names they reference."""
    F = Funcs(Path(conv_dir))
    names = set(F.colors)
    dependencies = {}

    def collect(value, found):
        if isinstance(value, str) and value in names:
            found.add(value)
        elif isinstance(value, dict):
            for child in value.values():
                collect(child, found)
        elif isinstance(value, (list, tuple)):
            for child in value:
                collect(child, found)

    for name, builder in BUILDERS.items():
        found = set()
        collect(builder(F), found)
        dependencies[name] = found
    return dependencies


REWARD_HOME = {"id": "reward_popup", "desc": "「获得奖励」弹窗，先关闭前景弹窗再导航", "when": REWARD_POPUP,
               "do": [{"click": [540, 630, 740, 690], "delay": 1200}], "max_repeat": 5}

BUILDERS = {"orochi": build_orochi, "realm_raid": build_realm_raid, "exploration": build_exploration,
            "daily_rewards": build_daily_rewards, "home": build_home}


GENERATED_BY_FUNC = {
    "orochi": {1, 2, 6},
    "realm_raid": {1, 2, 8, 9},
    "exploration": {1, 2, 14},
    "daily_rewards": set(),
    "home": {1, 2, 14},
}


def changed_generated_names(func_ids: set[int], changed_resources: set[str] | None = None) -> set[str]:
    selected = {name for name, dependencies in GENERATED_BY_FUNC.items() if dependencies & func_ids}
    if changed_resources:
        selected.update(BUILDERS)
    return selected


def builder_version_fingerprint() -> str:
    """Hash builder code and its task dependency declaration for catalog invalidation."""
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build_all(conv_dir: str | Path, out_dir: str | Path, *, names: list[str] | None = None,
              existing: bool = False) -> list[Path]:
    F = Funcs(Path(conv_dir))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    selected = set(BUILDERS) if names is None else set(names)
    unknown = selected - set(BUILDERS)
    if unknown:
        raise ValueError("unknown generated workflow(s): " + ", ".join(sorted(unknown)))
    for name, fn in BUILDERS.items():
        if name not in selected:
            continue
        p = out / f"{name}.yaml"
        p.write_text(HEADER + dump_yaml(fn(F)), encoding="utf-8")
        written.append(p)
    if not existing:
        for name in set(BUILDERS) - selected:
            p = out / f"{name}.yaml"
            if not p.is_file():
                raise ValueError(f"incremental workflow baseline missing: {p.name}")
    return written
