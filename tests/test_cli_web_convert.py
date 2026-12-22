import json
import os
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import cv2
import numpy as np
import yaml

from helpers import frame_for
from onmyoji_agentflow.cli import main
from onmyoji_agentflow.convert import assttyys as conv_ass
from onmyoji_agentflow.convert import oas as conv_oas
from onmyoji_agentflow.device.mumu import default_serial, list_instances, mumu12_id, root_from_path

UPSTREAM = os.environ.get("OAF_UPSTREAM")  # optional: folder with OnmyojiAutoScript/ and assttyys_autojs/


def test_mumu_helpers(tmp_path):
    assert mumu12_id("MuMuPlayer-12.0-3") == 3 and mumu12_id("foo") is None
    assert default_serial(0) == "127.0.0.1:16384" and default_serial(2) == "127.0.0.1:16448"
    root = tmp_path / "MuMuPlayer-12.0"
    (root / "shell").mkdir(parents=True)
    (root / "vms" / "MuMuPlayer-12.0-0").mkdir(parents=True)
    (root / "vms" / "MuMuPlayer-12.0-1").mkdir(parents=True)
    (root / "vms" / "MuMuPlayer-12.0-1" / "x.nemu").write_text(
        '<Forwarding name="adb" proto="1" hostip="127.0.0.1" hostport="16416" guestport="5555"/>')
    assert root_from_path(str(root / "shell")) == str(root)
    inst = list_instances(str(root))
    assert [(i.instance_id, i.serial) for i in inst] == [(0, "127.0.0.1:16384"), (1, "127.0.0.1:16416")]


def _mini_oas(tmp_path: Path) -> Path:
    t = tmp_path / "oas" / "tasks" / "Demo" / "res"
    t.mkdir(parents=True)
    import cv2
    import numpy as np
    cv2.imwrite(str(t / "btn.png"), np.zeros((10, 10, 3), np.uint8))
    (t / "image.json").write_text(json.dumps([{"itemName": "btn", "imageName": "btn.png", "roiFront": "1,2,10,10",
                                               "roiBack": "0,0,100,100", "method": "Template matching",
                                               "threshold": 0.8, "description": "按钮"}]))
    (t / "click.json").write_text(json.dumps([{"itemName": "go", "roiFront": "10,20,30,40", "roiBack": "0,0,1,1",
                                               "description": ""}]))
    (t / "swipe.json").write_text(json.dumps([{"itemName": "s", "roiFront": "0,0,10,10", "roiBack": "100,0,10,10",
                                               "mode": "default", "description": ""}]))
    g = tmp_path / "oas" / "tasks" / "GameUi"
    g.mkdir(parents=True)
    (g / "assets.py").write_text("class GameUiAssets:\n    pass\n")
    (g / "default_pages.py").write_text(
        "page_main = Page(GameUiAssets.I_CHECK_MAIN)\npage_x = Page(GameUiAssets.I_X)\n"
        "page_main.connect(page_x, GameUiAssets.I_GO_X)\n")
    return tmp_path / "oas"


def test_convert_oas_minimal(tmp_path):
    root = _mini_oas(tmp_path)
    r = conv_oas.convert(root, tmp_path / "out")
    assert r["tasks"]["Demo"]["resources"] == 3 and r["tasks"]["Demo"]["images"] == 1
    import yaml
    doc = yaml.safe_load((tmp_path / "out" / "Demo.yaml").read_text(encoding="utf-8"))
    assert doc["resources"]["C_GO"]["rect"] == [10, 20, 40, 60]
    assert doc["resources"]["S_S"]["to"] == [100, 0, 110, 10]
    assert (tmp_path / "out" / doc["resources"]["I_BTN"]["file"]).exists()
    assert r["navigation"] == {"pages": 2, "links": 1}


@pytest.mark.parametrize("image_name", ["../../outside.png", "../../../outside.png", "C:/outside.png"])
def test_convert_oas_rejects_image_path_escape(tmp_path, image_name):
    import cv2
    import numpy as np

    root = tmp_path / "oas" / "tasks" / "Demo" / "res"
    root.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    cv2.imwrite(str(outside), np.zeros((2, 2, 3), np.uint8))
    (root / "image.json").write_text(json.dumps([{
        "itemName": "escape", "imageName": image_name,
        "roiFront": [0, 0, 1, 1], "roiBack": [0, 0, 2, 2],
    }]), encoding="utf-8")

    with pytest.raises(ValueError, match="escapes allowed directory"):
        conv_oas.convert_task(root.parent, tmp_path / "out")
    assert outside.is_file()
    assert not (tmp_path / "out" / "outside.png").exists()


def test_convert_oas_rejects_symlink_escape_and_reports_missing_images(tmp_path):
    import cv2
    import numpy as np

    task = tmp_path / "task"
    task.mkdir()
    outside = tmp_path / "outside.png"
    cv2.imwrite(str(outside), np.zeros((2, 2, 3), np.uint8))
    (task / "escape.png").symlink_to(outside)
    (task / "image.json").write_text(json.dumps([{
        "itemName": "escape", "imageName": "escape.png",
        "roiFront": [0, 0, 1, 1], "roiBack": [0, 0, 2, 2],
    }]), encoding="utf-8")
    with pytest.raises(ValueError, match="escapes allowed directory"):
        conv_oas.convert_task(task, tmp_path / "out")

    task2 = tmp_path / "task_missing"
    task2.mkdir()
    (task2 / "image.json").write_text(json.dumps([{
        "itemName": "missing", "imageName": "gone.png",
        "roiFront": [0, 0, 1, 1], "roiBack": [0, 0, 2, 2],
    }]), encoding="utf-8")
    result = conv_oas.convert_task(task2, tmp_path / "out_missing")
    assert result["complete"] is False
    assert result["missing"] and "gone.png" in result["error"]


def test_convert_oas_reports_missing_mask_as_incomplete(tmp_path):
    task = tmp_path / "task_mask"
    task.mkdir()
    image = np.zeros((8, 8, 3), np.uint8)
    assert cv2.imwrite(str(task / "button.png"), image)
    (task / "image.json").write_text(json.dumps([{
        "itemName": "masked", "imageName": "button.png",
        "method": "Masked template matching",
        "roiFront": [0, 0, 8, 8], "roiBack": [0, 0, 20, 20],
    }]), encoding="utf-8")

    result = conv_oas.convert_task(task, tmp_path / "out_mask")

    assert result["complete"] is False
    assert result["missing"] and "button_mask.png" in result["error"]
    resource = yaml.safe_load((tmp_path / "out_mask/task_mask.yaml").read_text(encoding="utf-8"))
    assert "mask_file" not in resource["resources"]["I_MASKED"]


def test_convert_oas_reports_malformed_task_json(tmp_path):
    task = tmp_path / "task"
    task.mkdir()
    (task / "image.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid OAS resource JSON"):
        conv_oas.convert_task(task, tmp_path / "out")


def test_convert_oas_isolates_bad_task_and_reports_complete_status(tmp_path):
    root = tmp_path / "oas"
    good = root / "tasks" / "Good"
    good.mkdir(parents=True)
    (good / "click.json").write_text(json.dumps([{
        "itemName": "go", "roiFront": [0, 0, 2, 2], "roiBack": [0, 0, 10, 10],
    }]), encoding="utf-8")
    bad = root / "tasks" / "Bad"
    bad.mkdir()
    (bad / "image.json").write_text("{broken", encoding="utf-8")

    result = conv_oas.convert(root, tmp_path / "out", navigation=False)
    assert result["tasks"]["Good"]["status"] == "complete"
    assert result["tasks"]["Bad"]["status"] == "failed"
    assert "invalid OAS resource JSON" in result["tasks"]["Bad"]["error"]


def test_convert_assttyys_minimal(tmp_path):
    c = tmp_path / "ass" / "src" / "common"
    (c / "funcList").mkdir(parents=True)
    (c / "multiDetectColors.ts").write_text(
        "const left = 0;\nexport const multiDetectColors: IMultiDetectColors = {\n"
        "  '界面A': { desc: [1280, 720, [[left, 1, 2, 0x112233], [left, 3, 4, 0xffffff]]] },\n};\n", encoding="utf-8")
    (c / "multiFindColors.ts").write_text(
        "export const multiFindColors: IMultiFindColors = {\n"
        "  '找色B': { similar: 98, region: [0, 1280, 720, 10, 20, 300, 400], desc: [[[0, 5, 5, 0x010203], [0, 6, 6, 0x040506]]] },\n};\n",
        encoding="utf-8")
    (c / "funcList" / "F001.ts").write_text(
        "export class Func001 implements IFuncOrigin {\n id = 1;\n name = '测试';\n desc = 'd';\n"
        " operator: IFuncOperatorOrigin[] = [{ desc: '界面A', oper: [[0, 1280, 720, 1, 2, 3, 4, 500]] }];\n"
        " operatorFunc(thisScript, thisOperator) { return false; }\n}\n", encoding="utf-8")
    (c / "schemeList.ts").write_text("[{ id: 1, schemeName: '方案', list: [0, 1, 2] }]", encoding="utf-8")
    r = conv_ass.convert(tmp_path / "ass", tmp_path / "out")
    assert r["colors"] == 2 and r["funcs"] == 1 and r["needs_translation"] == ["001 测试"]
    import yaml
    colors = yaml.safe_load((tmp_path / "out" / "colors.yaml").read_text(encoding="utf-8"))["resources"]
    assert colors["界面A"]["points"] == [[1, 2, "#112233"], [3, 4, "#ffffff"]]
    assert colors["找色B"]["region"] == [10, 20, 300, 400]
    assert colors["找色B"]["similarity"] == 98
    f = yaml.safe_load((tmp_path / "out" / "funcs" / "001.yaml").read_text(encoding="utf-8"))
    assert f["operators"][0]["detect"] == "界面A" and f["operators"][0]["oper"][0]["rect"] == [1, 2, 3, 4]


@pytest.mark.skipif(not UPSTREAM, reason="set OAF_UPSTREAM to test against real upstream checkouts")
def test_convert_real_upstream(tmp_path):
    r = conv_ass.convert(Path(UPSTREAM) / "assttyys_autojs", tmp_path / "ass")
    assert r["colors"] > 100 and r["funcs"] > 100 and not r["parse_errors"]
    r = conv_oas.convert(Path(UPSTREAM) / "OnmyojiAutoScript", tmp_path / "oas")
    assert len(r["tasks"]) > 30


@pytest.mark.skipif(shutil.which("git") is None, reason="git required")
def test_cli_init_list_validate(tmp_path, capsys):
    home = str(tmp_path / "home")
    assert main(["--home", home, "init"]) == 0
    assert main(["--home", home, "list"]) == 0
    out = capsys.readouterr().out
    assert "orochi" in out and "realm_raid" in out and "exploration" in out
    assert main(["--home", home, "validate", "orochi"]) == 0


@pytest.mark.skipif(shutil.which("git") is None, reason="git required")
def test_cli_diagnose_image(tmp_path, capsys):
    import cv2
    from onmyoji_agentflow.workflow.schema import bundled_dir, load_workflow
    home = str(tmp_path / "home")
    wf = load_workflow(bundled_dir() / "workflows" / "orochi.yaml")
    p = tmp_path / "f.png"
    cv2.imwrite(str(p), frame_for(wf, "prepare"))
    assert main(["--home", home, "diagnose", "orochi", "--image", str(p)]) == 0
    assert "[✓] prepare" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("git") is None, reason="git required")
def test_web_panel_requires_token(tmp_path):
    from http.server import ThreadingHTTPServer

    from onmyoji_agentflow.app import App
    from onmyoji_agentflow.web import Panel, make_handler
    app = App(tmp_path / "home", device_factory=lambda inst: None)
    panel = Panel(app)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(panel))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        html = urllib.request.urlopen(base + "/").read().decode()
        assert panel.token in html
        meta_request = urllib.request.Request(base + "/api/meta", headers={"X-OAF-Token": panel.token})
        meta = json.loads(urllib.request.urlopen(meta_request).read())
        assert "orochi" in meta["workflows"]
        assert meta["plans"] == ["daily", "weekly", "all"]
        forged_host = urllib.request.Request(base + "/api/status", headers={"Host": "attacker.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(forged_host)
        assert e.value.code == 403
        req = urllib.request.Request(base + "/api/confirm", data=b'{"id": 1, "approve": true}', method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
        cid = app.broker.request("购买", "测试")
        req = urllib.request.Request(base + "/api/confirm", data=json.dumps({"id": cid, "approve": False}).encode(),
                                     method="POST", headers={"X-OAF-Token": panel.token})
        assert json.loads(urllib.request.urlopen(req).read())["ok"] is True
        assert app.broker.status(cid) == "denied"
    finally:
        httpd.shutdown()


def test_mobile_pwa_routes_auth_and_static_cache_policy(tmp_path):
    from http.server import ThreadingHTTPServer

    from onmyoji_agentflow.app import App
    from onmyoji_agentflow.web import Panel, make_handler

    panel = Panel(App(tmp_path / "home", device_factory=lambda inst: None))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(panel))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        page = urllib.request.urlopen(base + "/mobile").read().decode()
        assert "OAF 本机控制" in page and panel.token in page
        manifest = urllib.request.urlopen(base + "/static/manifest.webmanifest")
        assert manifest.headers["Cache-Control"] == "public, max-age=3600"
        assert json.loads(manifest.read())["start_url"] == "/mobile"
        manifest_data = json.loads(urllib.request.urlopen(base + "/static/manifest.webmanifest").read())
        assert manifest_data["icons"][0]["src"] == "/static/oaf-icon.svg"
        icon = urllib.request.urlopen(base + "/static/oaf-icon.svg")
        assert icon.status == 200 and icon.headers["Content-Type"].startswith("image/svg+xml")
        sw = urllib.request.urlopen(base + "/static/mobile-sw.js").read().decode()
        assert "/api/" in sw and "/static/mobile.css" in sw and 'SHELL.includes(u.pathname)' in sw
        assert "u.pathname==='/mobile'" not in sw
        assert sw.startswith("const CACHE='oaf-mobile-shell-v2'")
        assert urllib.request.urlopen(base + "/static/mobile-sw.js").headers["Service-Worker-Allowed"] == "/"
        assert "navigator.serviceWorker.register('/static/mobile-sw.js',{scope:'/'})" in urllib.request.urlopen(
            base + "/static/mobile.js").read().decode()

        for path in ("/api/mobile/status", "/api/screenshot?instance=default"):
            req = urllib.request.Request(base + path)
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(req)
            assert error.value.code == 403

        public_api = urllib.request.Request(base + "/api/status")
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(public_api)
        assert error.value.code == 403

        req = urllib.request.Request(base + "/api/mobile/status", headers={"X-OAF-Token": panel.token})
        status = json.loads(urllib.request.urlopen(req).read())
        assert {"devices", "running", "runs"} <= status.keys()
        meta_request = urllib.request.Request(base + "/api/meta", headers={"X-OAF-Token": panel.token})
        meta = json.loads(urllib.request.urlopen(meta_request).read())
        assert "orochi" in meta["workflows"]
        assert meta["workflow_details"]["orochi"]["title"] == panel.app.supervisor.load("orochi").title
        assert meta["parameters"]["orochi"]["max_runs"]["default"] == 30
        page_script = urllib.request.urlopen(base + "/static/mobile.js").read().decode()
        page = urllib.request.urlopen(base + "/mobile").read().decode()
        assert "id=params" in page and "已安装工作流" in page
        assert "function renderParams()" in page_script and "function readParams()" in page_script
        assert "mode,params" in page_script

        # Mobile controls only allow bounded observe/trial execution. Reject a
        # full run, and expose an explicit stop endpoint for the mobile UI.
        body = json.dumps({"workflow": "orochi", "instance": "default", "mode": "run"}).encode()
        req = urllib.request.Request(base + "/api/mobile/run", data=body, method="POST",
                                     headers={"X-OAF-Token": panel.token, "Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        assert error.value.code == 400

        panel.app.plans.stop = lambda instance, mode: {"instance": instance, "stopping": True, "mode": mode}
        instance = panel.app.instance_names()[0]
        panel.app.supervisor.runtime_status = lambda instance: {"status": "running", "instance": instance}
        body = json.dumps({"instance": instance}).encode()
        req = urllib.request.Request(base + "/api/mobile/stop", data=body, method="POST",
                                     headers={"X-OAF-Token": panel.token, "Content-Type": "application/json"})
        stopped = json.loads(urllib.request.urlopen(req).read())
        assert stopped["stopping"] and stopped["mode"] == "immediate"
        assert stopped["stop_requested"] is True and stopped["stop_confirmed"] is False
        req = urllib.request.Request(base + "/api/mobile/status", headers={"X-OAF-Token": panel.token})
        status = json.loads(urllib.request.urlopen(req).read())
        assert status["stop_requests"][instance] == {"state": "requested", "mode": "immediate"}
        panel.app.supervisor.runtime_status = lambda instance: {"status": "finished", "instance": instance}
        req = urllib.request.Request(base + "/api/mobile/status", headers={"X-OAF-Token": panel.token})
        status = json.loads(urllib.request.urlopen(req).read())
        assert status["stop_requests"][instance]["state"] == "confirmed"

        panel.start_run = lambda *args, **kwargs: {"error": "instance busy"}
        body = json.dumps({"workflow": "orochi", "instance": "default", "mode": "trial"}).encode()
        req = urllib.request.Request(base + "/api/mobile/run", data=body, method="POST",
                                     headers={"X-OAF-Token": panel.token, "Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        assert error.value.code == 409
        captured = {}
        panel.start_run = lambda workflow, instance, mode, params, action_limit=30: captured.update(
            workflow=workflow, instance=instance, mode=mode, params=params, action_limit=action_limit) or {"ok": True}
        body = json.dumps({"workflow": "orochi", "instance": "default", "mode": "trial",
                           "params": {"max_runs": 7, "layer": 4}}).encode()
        req = urllib.request.Request(base + "/api/mobile/run", data=body, method="POST",
                                     headers={"X-OAF-Token": panel.token, "Content-Type": "application/json"})
        assert json.loads(urllib.request.urlopen(req).read())["ok"]
        assert captured == {"workflow": "orochi", "instance": "default", "mode": "trial",
                            "params": {"max_runs": 7, "layer": 4}, "action_limit": 10}

        req = urllib.request.Request(base + "/static/mobile-sw.js", headers={"Host": "attacker.example"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        assert error.value.code == 403
    finally:
        httpd.shutdown()


def test_web_server_rejects_non_loopback_binding(tmp_path):
    from onmyoji_agentflow.app import App
    from onmyoji_agentflow.web import serve

    app = App(tmp_path / "home", device_factory=lambda inst: None)
    with pytest.raises(ValueError, match="只允许绑定本机地址"):
        serve(app, "0.0.0.0", 8765)


def test_web_cli_reports_port_conflicts_actionably(tmp_path, monkeypatch, capsys):
    from onmyoji_agentflow.app import App
    from onmyoji_agentflow import web

    class Args:
        home = str(tmp_path / "home")
        host = "127.0.0.1"
        port = 8765

    monkeypatch.setattr(web, "serve", lambda *args: (_ for _ in ()).throw(OSError("address in use")))
    assert main(["--home", Args.home, "web", "--host", Args.host, "--port", str(Args.port)]) == 2
    assert "端口是否被占用" in capsys.readouterr().err


def test_diagnose_frame_seeds_vars():
    """Real Win10 report: `oaf diagnose` showed "名字 'runs' 未定义" on every guarded state."""
    import numpy as np
    from onmyoji_agentflow.workflow.engine import Runner
    from onmyoji_agentflow.workflow.schema import bundled_dir, load_workflow

    class _O:
        def sleep(self, s):
            pass
    for name in ("orochi", "realm_raid", "exploration"):
        wf = load_workflow(bundled_dir() / "workflows" / f"{name}.yaml")
        rows = Runner(wf, _O()).diagnose_frame(np.zeros((720, 1280, 3), np.uint8))
        assert rows and not [r for r in rows if "error" in r], (name, rows)


def test_realm_raid_no_guild_blocker():
    """The 未入寮 prompt seen on a real Win10 + MuMu 12 stops realm_raid as a prerequisite."""
    import numpy as np
    from onmyoji_agentflow.vision.colors import compare_colors
    from onmyoji_agentflow.workflow.schema import bundled_dir, load_workflow
    wf = load_workflow(bundled_dir() / "workflows" / "realm_raid.yaml")
    b = [x for x in wf.blockers if x["id"] == "no_guild"][0]
    img = np.zeros((720, 1280, 3), np.uint8)
    for x, y, hx in b["when"]["colors"]:
        r, g, bl = int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)
        img[y, x] = (bl, g, r)                                  # screenshots are BGR
    assert compare_colors(img, b["when"]["colors"], 93)
    assert not compare_colors(np.zeros((720, 1280, 3), np.uint8), b["when"]["colors"], 93)


def test_realm_raid_no_barrier_prompt_on_real_frame():
    """Real MuMu 12 screenshot (2026-11-16): joined a guild but no own 寮结界 yet ->「尚未创建阴阳寮结界，是否前往创建」.
    Same dialog layout as the 未入寮 prompt, so the same blocker stops the run instead of waiting for a timeout."""
    from pathlib import Path

    import cv2
    from onmyoji_agentflow.vision.colors import compare_colors
    from onmyoji_agentflow.workflow.schema import bundled_dir, load_workflow
    wf = load_workflow(bundled_dir() / "workflows" / "realm_raid.yaml")
    b = [x for x in wf.blockers if x["id"] == "no_guild"][0]
    img = cv2.imread(str(Path(__file__).parent / "data" / "frames" / "realm_raid_no_guild_barrier.jpg"))
    assert compare_colors(img, b["when"]["colors"], 93)
    other = cv2.imread(str(Path(__file__).parent / "data" / "frames" / "explore_map_mainline.png"))
    assert not compare_colors(other, b["when"]["colors"], 93)
