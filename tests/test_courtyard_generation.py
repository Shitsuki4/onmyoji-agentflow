"""Local builder regressions using bundled YAML and synthetic OCR frames."""
from copy import deepcopy

import pytest
import yaml

from helpers import FakeClock, blank, fake_text_reader, register_texts
from onmyoji_agentflow.convert import build_mvp
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import bundled_dir, load_workflow
from onmyoji_agentflow.yamlio import dump_yaml, load_yaml


TOOLBAR = [("式神录", 1135, 667), ("阴阳寮", 575, 667)]
LANTERNS = [("探索", 680, 145), ("召唤", 1105, 200)]
HOME_COURTYARD = {
    "all": [
        {"any": [
            {"all": [
                {"text": "式神录", "region": [1080, 640, 110, 55]},
                {"text": "阴阳寮", "region": [515, 640, 120, 55]},
            ]},
            {"all": [
                {"text": "探索", "region": [620, 90, 120, 110]},
                {"text": "召唤", "region": [1040, 150, 130, 100]},
            ]},
        ]},
        {"not": {"any": [
            {"text": "每日一签", "region": [450, 150, 380, 250]},
            {"text": "累计奖励", "region": [440, 470, 390, 100]},
            {"text": "获得奖励", "region": [400, 120, 480, 250]},
        ]}},
    ],
}
HOME_STATIC_STATES = [
    "reward_popup", "daily_sign_result", "food_box_dialog", "guild_home",
    "known_task_or_realm_page", "realm_home", "exit_dialog", "courtyard",
]


@pytest.fixture
def local_funcs():
    # Exercise the real Funcs accessors without a checkout or a directory conversion.
    funcs = object.__new__(build_mvp.Funcs)
    funcs.colors = {}
    funcs.changed_color_names = set()
    funcs._cache = {
        fid: {"operators": [
            {
                "detect_points": [[10 + fid, 10 + index, "#ffeedd"]],
                "oper": [{"rect": [20, 20, 40, 40], "delay": 100} for _ in range(6)],
                "oper_step_random": [[{"rect": [20, 20, 40, 40], "delay": 100}]],
            }
            for index in range(count)
        ]}
        for fid, count in {1: 2, 2: 22, 6: 3, 8: 2, 9: 1, 14: 7}.items()
    }
    return funcs


def bundled(name):
    return load_yaml(bundled_dir() / "workflows" / f"{name}.yaml")


def state(raw, name):
    return next(item for item in raw["states"] if item["id"] == name)


def runner_for(raw, texts, initial_vars=None):
    frame = register_texts(blank(), texts)
    device = ReplayDevice([frame], advance_on_input=False)
    runner = Runner(
        load_workflow(raw), Controller(device, sleep=lambda _: None),
        text_reader=fake_text_reader, clock=FakeClock(), initial_vars=initial_vars,
    )
    runner.vars = {**raw.get("vars", {}), "elapsed_s": 0, "elapsed_ms": 0,
                   **(initial_vars or {})}
    return runner, frame, device


def test_home_courtyard_generation_matches_bundled_exactly(local_funcs):
    generated = state(build_mvp.build_home(local_funcs), "courtyard")
    assert generated["when"] == HOME_COURTYARD
    assert generated == state(bundled("home"), "courtyard")


def test_home_preserves_bundled_state_order(local_funcs):
    generated = build_mvp.build_home(local_funcs)
    assert [item["id"] for item in generated["states"]] == [
        item["id"] for item in bundled("home")["states"]
    ]


@pytest.mark.parametrize("name", [*HOME_STATIC_STATES, "event_pages"])
def test_home_preserves_existing_ocr_states_and_actions(local_funcs, name):
    assert state(build_mvp.build_home(local_funcs), name) == state(bundled("home"), name)


@pytest.mark.parametrize("name", ["home", "daily_rewards", "exploration"])
def test_generated_conditions_survive_yaml_round_trip(local_funcs, name):
    generated = build_mvp.BUILDERS[name](local_funcs)
    restored = yaml.safe_load(build_mvp.HEADER + dump_yaml(generated))
    assert restored == generated
    assert [item["id"] for item in load_workflow(restored).states] == [
        item["id"] for item in generated["states"]
    ]


@pytest.mark.parametrize("texts", [TOOLBAR, LANTERNS], ids=["toolbar", "lantern_fallback"])
def test_generated_home_stops_without_input_in_courtyard(local_funcs, texts):
    runner, _, device = runner_for(build_mvp.build_home(local_funcs), texts)
    result = runner.run()
    assert result.status == "success", result.summary()
    assert result.reason == "已回到庭院"
    assert result.history[0][1] == "courtyard"
    assert not device.inputs


@pytest.mark.parametrize("texts", [
    [], TOOLBAR[:1], TOOLBAR[1:], LANTERNS[:1], LANTERNS[1:],
    [("探索", 619, 145), LANTERNS[1]],
    [("探索", 680, 200), LANTERNS[1]],
    [LANTERNS[0], ("召唤", 1039, 200)],
    [LANTERNS[0], ("召唤", 1105, 250)],
])
def test_generated_home_requires_both_anchors_inside_their_regions(local_funcs, texts):
    raw = build_mvp.build_home(local_funcs)
    runner, frame, _ = runner_for(raw, texts)
    assert not runner._match(state(raw, "courtyard")["when"], frame)


@pytest.mark.parametrize("anchors", [TOOLBAR, LANTERNS], ids=["toolbar", "lantern_fallback"])
@pytest.mark.parametrize("popup", [
    ("每日一签", 600, 250), ("累计奖励", 600, 520), ("获得奖励", 600, 220),
])
def test_generated_home_rejects_courtyard_behind_popup(local_funcs, anchors, popup):
    raw = build_mvp.build_home(local_funcs)
    runner, frame, _ = runner_for(raw, [*anchors, popup])
    assert not runner._match(state(raw, "courtyard")["when"], frame)


@pytest.mark.parametrize("name,texts", [
    ("reward_popup", [("获得奖励", 600, 220)]),
    ("daily_sign_result", [("第208签", 550, 130), ("累计奖励", 600, 520)]),
    ("food_box_dialog", [("体力食盒", 600, 130), ("当前存储", 600, 210)]),
    ("guild_home", [("集体任务", 100, 180), ("寮信息", 1200, 680)]),
    ("known_task_or_realm_page", [("花合战", 165, 45)]),
    ("realm_home", [("结界卡", 915, 345), ("式神育成", 615, 350)]),
    ("exit_dialog", [("退出游戏", 495, 345), ("取消", 805, 440)]),
])
def test_generated_home_handles_foreground_before_background_courtyard(local_funcs, name, texts):
    raw = build_mvp.build_home(local_funcs)
    runner, frame, _ = runner_for(raw, [*LANTERNS, *texts])
    first = next(item["id"] for item in raw["states"] if runner._match(item["when"], frame))
    assert first == name


def test_daily_rewards_keeps_bundled_conditions_and_mail_first(local_funcs):
    generated = build_mvp.build_daily_rewards(local_funcs)
    assert {item["id"]: item["when"] for item in generated["states"]} == {
        item["id"]: item["when"] for item in bundled("daily_rewards")["states"]
    }
    friends = state(generated, "open_friends")["when"]
    runner, frame, _ = runner_for(generated, TOOLBAR)
    assert not runner._match(friends, frame)
    runner.vars["mail_done"] = 1
    assert runner._match(friends, frame)
    runner.vars["friend_done"] = 1
    assert not runner._match(friends, frame)


@pytest.mark.parametrize("name", ["orochi", "realm_raid", "exploration"])
def test_navigation_keeps_bundled_broad_explore_region(local_funcs, name):
    generated = build_mvp.BUILDERS[name](local_funcs)
    navigation = state(generated, "nav_courtyard")
    assert navigation == state(bundled(name), "nav_courtyard")
    assert navigation["when"]["all"][-1] == {"text": "探索", "region": [250, 120, 900, 230]}
    # An alternate skin may place Explore outside home's narrow fallback.
    runner, frame, _ = runner_for(generated, [*TOOLBAR, ("探索", 400, 300)])
    assert runner._match(navigation["when"], frame)
    assert runner._found == (400, 300)


@pytest.mark.parametrize("anchors", [[], TOOLBAR[:1], TOOLBAR[1:], TOOLBAR])
def test_exploration_keeps_bundled_sakura_exclusion_and_click_target(local_funcs, anchors):
    generated = build_mvp.build_exploration(local_funcs)
    sakura = state(generated, "nav_courtyard_sakura")
    assert sakura == state(bundled("exploration"), "nav_courtyard_sakura")
    texts = [("加成", 385, 55), ("召唤", 1075, 210), ("探索", 675, 180)]
    runner, frame, _ = runner_for(generated, [*texts, *anchors])
    assert runner._match(sakura["when"], frame) == (not anchors)
    if not anchors:
        assert runner._found == (675, 180)


def test_building_home_does_not_change_shared_navigation_conditions(local_funcs):
    courtyard = deepcopy(build_mvp.COURTYARD)
    explore = deepcopy(build_mvp.COURTYARD_EXPLORE)
    build_mvp.build_home(local_funcs)
    assert build_mvp.COURTYARD == courtyard
    assert build_mvp.COURTYARD_EXPLORE == explore
