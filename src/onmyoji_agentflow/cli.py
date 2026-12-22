"""Command line interface: ``oaf <command>``."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from . import __version__
from .launcher import maybe_use_project_runtime
from .log import setup_logging


def _app(args, interactive=False):
    from .app import App
    return App(args.home, interactive=interactive)


def cmd_init(args):
    from .config import Config
    from .supervisor import Workspace
    cfg = Config(args.home)
    if not cfg.path.exists():
        cfg.save()
        print(f"已生成配置：{cfg.path}")
    else:
        print(f"配置已存在：{cfg.path}")
    Workspace(cfg.workspace).ensure()
    print(f"工作区（git 仓库）：{cfg.workspace}")
    return 0


def cmd_devices(args):
    from .device import discover, find_ipc_dll, find_manager, find_mumu_roots
    from .device.adb import AdbDevice, find_adb, list_adb_devices
    roots = find_mumu_roots(args.mumu_root)
    if not roots:
        print("没找到 MuMu 12 安装目录，可以用 --mumu-root 指定（比如 C:\\Program Files\\Netease\\MuMu）")
    for r in roots:
        print(f"MuMu 12: {r}")
        print(f"  MuMuManager: {find_manager(r) or '没找到'}")
        dll = find_ipc_dll(r)
        print(f"  截图通道: {'nemu_ipc（' + dll + '）' if dll else '没找到 external_renderer_ipc.dll，用 adb'}")
    instances = discover(args.mumu_root)
    for inst in instances:
        print(f"  实例 {inst.instance_id}: {inst.name}  {inst.serial}")
    try:
        adb = find_adb(getattr(args, "adb", None), roots[0] if roots else None)
    except Exception as e:  # noqa: BLE001
        print(f"adb: {e}")
        return 0
    print(f"adb: {adb}")
    try:
        online = list_adb_devices(adb)
    except Exception as e:  # noqa: BLE001
        print(f"  adb devices 失败：{e}")
        return 0
    print(f"  在线（只列 IP:端口，emulator-XXXX 是同一实例的另一个名字，已忽略）：{'、'.join(online) or '无'}")
    for serial in online:
        try:
            d = AdbDevice(serial, adb).display()
        except Exception:  # noqa: BLE001
            continue
        size, land = d["wm_size"], d["landscape"]
        if size:
            note = "（横屏 1280x720，推荐）" if land == (1280, 720) else "（推荐把 MuMu 设成 1280x720；其他 16:9 会缩放）"
            print(f"  {serial}: wm size {size[0]}x{size[1]} → 游戏横屏 {land[0]}x{land[1]}{note}，density {d['density']}")
    return 0


def _parse_params(items):
    out = {}
    for it in items or []:
        k, _, v = it.partition("=")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def cmd_list(args):
    app = _app(args)
    from .activity import activity_status
    for name in app.workflows():
        wf = app.supervisor.load(name)
        params = ", ".join(f"{k}={v}" for k, v in wf.param_defaults().items())
        status = activity_status(wf.raw)
        suffix = f"  【不可运行：{status['reason']}】" if not status.get("available", True) else ""
        print(f"{name:14s} {wf.title}  ({params}){suffix}")
        if wf.requires:
            print(f"{'':14s} 前置条件：{'、'.join(wf.requires)}")
    return 0


def cmd_validate(args):
    from .supervisor.replay import load_cases, run_cases
    from .workflow.schema import load_workflow
    p = Path(args.workflow)
    if p.exists():
        wf = load_workflow(p)
        cases_dir = p.parent.parent / "tests" / wf.name
    else:
        app = _app(args)
        wf = app.supervisor.load(args.workflow)
        cases_dir = app.ws.path / "tests" / wf.name
    print(f"格式正确：{wf.name}，{len(wf.states)} 个状态，{len(wf.resources)} 个资源")
    if wf.requires:
        print("前置条件：" + "、".join(wf.requires))
    results = run_cases(wf, load_cases(cases_dir))
    bad = [r for r in results if not r.ok]
    if results:
        print(f"回放测试：{len(results) - len(bad)}/{len(results)} 通过")
    else:
        print(f"回放测试：没有回放样本（{cases_dir} 下没有截图），跳过")
    for r in bad:
        print(f"  {r.case}: 期望 {r.expected}，实际 {r.got}")
    if not results and getattr(args, "strict", False):
        print("严格校验失败：没有回放样本，不能宣称识别已验证", file=sys.stderr)
        return 1
    return 1 if bad else 0


def cmd_run(args):
    app = _app(args, interactive=True)
    params = _parse_params(args.param)
    if args.observe or args.trial:
        wf = app.supervisor.load(args.workflow)
        res = app.supervisor._run_once(
            wf, args.instance, {**wf.param_defaults(), **params}, mode="observe" if args.observe else "trial",
            max_seconds=args.seconds if args.observe else None,
            max_actions=args.trial if args.trial else None, observe=args.observe)
        print(json.dumps(res.summary(), ensure_ascii=False, indent=2, default=str))
        return 0 if res.ok else 1
    out = app.supervisor.run(args.workflow, args.instance, params, repair=not args.no_repair)
    print(json.dumps(out.result.summary(), ensure_ascii=False, indent=2, default=str))
    for n in out.notes:
        print("-", n)
    return 0 if out.result.ok else 1


def cmd_resume_scheme(args):
    result = _app(args, interactive=True).supervisor.resume_scheme(args.run_id)
    print(json.dumps(result.summary(), ensure_ascii=False, indent=2, default=str))
    return 0 if result.ok else 1


def cmd_diagnose(args):
    import cv2
    import numpy as np

    from .workflow.engine import Runner
    report = {
        "workflow": args.workflow, "image_size": None, "params": {},
        "first_match": None, "states": [],
    }
    json_output = getattr(args, "json", False)

    class _O:
        observe = True

        def sleep(self, s):
            pass

    try:
        items = getattr(args, "param", None) or []
        for item in items:
            name, separator, _ = item.partition("=")
            if not separator or not name.strip():
                raise ValueError(f"诊断参数应为 名称=值：{item}")
        app = _app(args)
        wf = app.supervisor.load(args.workflow)
        runner = Runner(wf, _O(), params=_parse_params(items))
        report["workflow"] = wf.name
        report["params"] = dict(runner.params)
        if args.image:
            try:
                data = np.fromfile(args.image, np.uint8)
            except OSError as error:
                raise ValueError(f"无法读取图片：{args.image}（{error.strerror or str(error)}）") from error
            try:
                img = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
            except cv2.error as error:
                raise ValueError(f"无法解码图片：{args.image}") from error
        else:
            img = app.controller(args.instance, observe=True).screenshot()
        if img is None or not isinstance(img, np.ndarray) or img.size == 0 or img.ndim != 3:
            raise ValueError(f"无法读取有效图片：{args.image or '设备截图'}")
        report["image_size"] = [int(img.shape[1]), int(img.shape[0])]
        rows = runner.diagnose_frame(img)
        report["states"] = rows
        # Selection and action evidence belong to the engine. Keep its order
        # and fields without replaying actions or deriving click coordinates.
        report["first_match"] = next((row["id"] for row in rows if row.get("selected")), None)
        has_errors = any(
            row.get("error") is not None
            or any(action.get("error") is not None for action in row.get("action_preview", []))
            for row in rows
        )
        exit_code = 2 if has_errors else 0 if any(row["match"] for row in rows) else 1
    except Exception as error:  # noqa: BLE001 - recognition backends can raise native/runtime errors
        report["error"] = str(error) or type(error).__name__
        exit_code = 2

    if json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        for row in report["states"]:
            mark = "✓" if row["match"] else " "
            extra = f" score={row['score']}" if "score" in row else ""
            extra += f" error={row['error']}" if "error" in row else ""
            for field in ("selected", "shadowed", "eligible", "found", "found_box",
                          "click_targets", "action_preview"):
                if field in row:
                    extra += f" {field}=" + json.dumps(row[field], ensure_ascii=False, default=str)
            print(f"[{mark}] {row['id']}{extra}")
        if any("selected" in row for row in report["states"]):
            print(f"first_match={report['first_match']}")
        if "error" in report:
            print(f"错误：{report['error']}", file=sys.stderr)
        elif exit_code == 2:
            print("诊断发生识别错误或动作预览错误，结果不完整", file=sys.stderr)
        elif exit_code == 1:
            print("没有匹配到任何工作流状态", file=sys.stderr)
    return exit_code


def cmd_screenshot(args):
    import cv2
    app = _app(args)
    img = app.controller(args.instance, observe=True).screenshot()
    cv2.imencode(".png", img)[1].tofile(args.output)
    print(f"已保存 {args.output}  {img.shape[1]}x{img.shape[0]}")
    return 0


def cmd_convert(args):
    if args.all:
        local = args.path or args.source
        return _run_sync(args, fetch=not local, local=local, force=True, only=None)
    if args.source not in ("oas", "assttyys", "mvp") or not args.path or not args.out:
        print("用法：oaf convert {oas,assttyys,mvp} <上游仓库目录> <输出目录>，或 oaf convert --all [本地目录]",
              file=sys.stderr)
        return 2
    if args.source == "oas":
        from .convert import oas
        r = oas.convert(args.path, args.out, args.task or None)
        n = sum(t["resources"] for t in r["tasks"].values())
        print(f"OAS：{len(r['tasks'])} 个任务，{n} 个资源，导航 {r['navigation']}")
    elif args.source == "assttyys":
        from .convert import assttyys
        r = assttyys.convert(args.path, args.out)
        print(f"assttyys：{r['colors']} 个比色资源，{r['funcs']} 个功能，"
              f"{len(r['needs_translation'])} 个含自定义逻辑（需要翻译），{r['schemes']} 个方案")
    elif args.source == "mvp":
        from .convert.build_mvp import build_all
        for p in build_all(args.path, args.out):
            print(f"已生成 {p}")
    return 0


def cmd_key(args):
    from . import credentials
    if args.action == "set":
        secret = getpass.getpass(f"输入 {args.name} 的 API key（不显示）：")
        if not secret.strip():
            print("没有输入，取消")
            return 1
        credentials.set_key(args.name, secret.strip())
        print(f"已保存到系统凭据管理器（{credentials.SERVICE} / llm:{args.name}）")
    elif args.action == "delete":
        print("已删除" if credentials.delete_key(args.name) else "没有找到")
    else:
        print("已保存" if credentials.has_key(args.name) else "未保存")
    return 0


def cmd_status(args):
    app = _app(args)
    for instance in app.instance_names():
        lease = app.supervisor.runtime_status(instance)
        if lease:
            print(f"设备 {instance} {lease.get('identity')} {lease.get('status')} "
                  f"pid={lease.get('pid', '-')} 工作流={lease.get('workflow', '-')} "
                  f"心跳={lease.get('heartbeat', '-')}")
    for r in app.store.recent_runs(limit=args.n, mode=None):
        print(f"#{r['id']} {r['workflow']}@{r['instance']} {r['mode']} {r['status']} {r['failure_kind'] or ''} {r['reason']}")
    if app.llm:
        snap = app.llm.budget.snapshot()
        lim = snap["limits"]
        lim_txt = "不限" if lim == "不限" else "，".join(f"{k}={v}" for k, v in lim.items())
        print(f"大模型今日 {snap['day']['tokens']} token / {snap['day']['calls']} 次，30 天 {snap['month']['tokens']} token"
              f"（上限：{lim_txt}）")
    pend = app.broker.pending()
    for c in pend:
        print(f"待确认 #{c['id']}: {c['category']} - {c['detail']}")
    for ch in app.store.query("SELECT * FROM changes ORDER BY id DESC LIMIT 10"):
        print(f"改动 #{ch['id']} {ch['workflow']} {ch['kind']} {ch['status']} {ch['branch']}")
    for task in app.ledger.snapshot():
        print(f"任务 {task['scope']} {task['task_key']} {task.get('status') or 'unknown'} "
              f"{task.get('current') or '-'} / {task.get('target') or '-'} {'已核验' if task.get('verified') else '未核验'}")
    return 0


def cmd_tasks(args):
    app = _app(args)
    if args.action == "scan":
        outcome = app.supervisor.run("task_scan", args.instance or app.instance_names()[0], repair=False)
        print(json.dumps(outcome.result.summary(), ensure_ascii=False, indent=2))
        return 0 if outcome.result.execution_ok else 1
    if args.action == "list":
        print(json.dumps({"daily": app.ledger.snapshot("daily"), "weekly": app.ledger.snapshot("weekly")},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.action == "record":
        evidence = json.loads(args.evidence) if args.evidence else {"source": "cli"}
        if not args.task:
            print("record 需要 --task", file=sys.stderr)
            return 2
        app.ledger.record_task(args.scope, args.task, args.current, args.target, args.claimed,
                               verified=args.verified, evidence=evidence)
        print(f"已记录 {args.scope}/{args.task}")
        return 0
    return 2


def cmd_report(args):
    app = _app(args)
    from .report import write_daily_report
    path = Path(args.output) if args.output else app.cfg.home / "reports" / f"{app.ledger.periods()[0]}.md"
    print(write_daily_report(app, path, args.instance))
    return 0


def cmd_doctor(args):
    from .doctor import inspect
    result = inspect(home=args.home, check_device=args.device, plan_path=args.plan)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result["ok"] else 1


def cmd_stats(args):
    app = _app(args)
    from .account import check_team, compare, record
    if args.action == "list":
        print(json.dumps(app.store.account_stats(app.ledger.account, args.team), ensure_ascii=False, indent=2, default=str))
        return 0
    if args.action == "record":
        if not args.team or not args.member:
            print("record 需要 --team 和 --member", file=sys.stderr)
            return 2
        values = json.loads(args.values) if args.values else {}
        evidence = json.loads(args.evidence) if args.evidence else {"source": "cli"}
        record(app, args.team, args.member, args.speed, args.crit, args.order, values, evidence, args.source)
        print(f"已记录 {args.team}/{args.member}，只读档案未修改游戏")
        return 0
    if args.action == "check":
        print(json.dumps(check_team(app, args.team), ensure_ascii=False, indent=2))
        return 0
    if args.action == "compare":
        print(json.dumps(compare(app, args.team, args.member), ensure_ascii=False, indent=2))
        return 0
    return 2


def cmd_confirm(args):
    app = _app(args)
    ok = app.broker.decide(args.id, args.answer == "yes")
    print("已记录" if ok else "没有这个待确认项")
    return 0 if ok else 1


def cmd_approve(args):
    app = _app(args)
    commit = app.supervisor.approve_change(args.id)
    print(f"已合并，提交 {commit[:8]}")
    return 0


def cmd_reject(args):
    app = _app(args)
    app.supervisor.reject_change(args.id)
    print(f"已拒绝改动 #{args.id}，没有合并")
    return 0


def cmd_revert(args):
    app = _app(args)
    commit = app.supervisor.rollback_change(args.id)
    print(f"已回滚改动 #{args.id}，提交 {commit[:8]}")
    return 0


def cmd_config(args):
    import json as _json

    from .config import Config, get_path, parse_value, set_path, validate_setting
    cfg = Config(args.home)
    if args.action == "path":
        print(cfg.path)
        return 0
    if args.action == "get":
        value = get_path(cfg.data, args.key) if args.key else cfg.data
        print(_json.dumps(value, ensure_ascii=False, indent=2, default=str))
        return 0
    if not args.key or args.value is None:
        print("用法：oaf config set <路径> <值>，比如 oaf config set llm.budget.daily_tokens 200000"
              "（null 表示不限）", file=sys.stderr)
        return 2
    value = parse_value(args.value)
    validate_setting(args.key, value)
    old = set_path(cfg.data, args.key, value)
    cfg.save()
    print(f"{args.key}：{_json.dumps(old, ensure_ascii=False, default=str)} → "
          f"{_json.dumps(get_path(cfg.data, args.key), ensure_ascii=False, default=str)}")
    return 0


def cmd_mcp(args):
    from .app import App
    from .mcp_server import MCPServer, serve_http, serve_stdio
    if args.http:
        app = App(args.home)
        mcfg = (app.cfg.get("mcp") or {}).get("http") or {}
        host = args.host or mcfg.get("host", "127.0.0.1")
        port = args.port if args.port is not None else int(mcfg.get("port", 8766))
        token = args.token or os.environ.get("OAF_MCP_TOKEN") or None
        serve_http(MCPServer(app), host, port, token)
        return 0
    # stdio: stdout carries the protocol only; anything else printed goes to stderr
    proto_out = sys.stdout.buffer
    sys.stdout = sys.stderr
    app = App(args.home)
    serve_stdio(MCPServer(app), sys.stdin.buffer, proto_out)
    return 0


def _print_sync(r) -> None:
    print(f"同步 #{r.id}：{r.status} - {r.message}")
    d = r.details or {}
    for name, u in (d.get("upstream") or {}).items():
        if isinstance(u, dict):
            print(f"  {name}: {u.get('commit', '')[:12]} {u.get('url', '')}")
    diff = d.get("diff")
    if diff:
        f = diff["files"]
        print(f"  差异：新增 {len(f['added'])}，删除 {len(f['removed'])}，修改 {len(f['modified'])} 个文件")
    if d.get("affected"):
        print(f"  影响工作流：{'、'.join(d['affected'])}")
    for e in d.get("errors") or []:
        print(f"  错误：{e}")
    if r.report_path:
        print(f"  报告：{r.report_path}")


def _run_sync(args, fetch=True, local=None, force=False, only=None):
    app = _app(args)
    r = app.sync.sync(force=force, only=only, local=local, instance=getattr(args, "validate_on", None),
                      translate=not getattr(args, "no_translate", False), fetch=fetch)
    _print_sync(r)
    return 1 if r.status in ("failed", "broken") else 0


def cmd_sync(args):
    action = args.action or "run"
    if action == "run":
        if args.loop:
            import threading
            from .sync import schedule_loop
            app = _app(args)
            if not (app.cfg["upstream"].get("schedule") or {}).get("enabled"):
                print("config.yaml 里 upstream.schedule.enabled 没打开，--loop 按 interval_hours 定时同步", file=sys.stderr)
                app.cfg["upstream"].setdefault("schedule", {})["enabled"] = True
            print(f"定时同步：每 {app.cfg['upstream']['schedule'].get('interval_hours', 24)} 小时一次，Ctrl+C 退出")
            schedule_loop(app.sync, threading.Event())
            return 0
        return _run_sync(args, fetch=not args.offline, local=args.source_dir, force=args.force, only=args.only)
    app = _app(args)
    if action == "check":
        from .sync import remote_head
        last = app.sync.last_processed()
        prev = (last or {}).get("upstream") or {}
        for name, spec in (app.cfg["upstream"].get("sources") or {}).items():
            head, url = remote_head(spec)
            old = (prev.get(name) or {}).get("commit")
            state = "拉不到" if not head else ("没有更新" if head == old else "有更新")
            print(f"{name}: {state}  上游 {head[:12] if head else '-'}  上次 {old[:12] if old else '-'}  {url or ''}")
        return 0
    if action == "status":
        rows = app.sync.history(args.n)
        if not rows:
            print("还没有同步过，运行 oaf sync")
        import time as _t
        for s in rows:
            up = "，".join(f"{k} {v.get('commit', '')[:7]}" for k, v in (s["upstream"] or {}).items()
                          if isinstance(v, dict))
            print(f"#{s['id']} {_t.strftime('%m-%d %H:%M', _t.localtime(s['started']))} {s['status']:<14} "
                  f"{up}  改动 {s['change_ids']}  {s['summary'] or ''}")
        return 0
    if action == "show":
        s = app.sync.get(args.id) if args.id else (app.sync.history(1) or [None])[0]
        if not s or not s.get("report_path"):
            print("没有这次同步的报告")
            return 1
        print(Path(s["report_path"]).read_text(encoding="utf-8"))
        return 0
    if action == "rollback":
        commit = app.sync.rollback(args.id)
        print(f"已回滚到上一版转换结果，提交 {commit[:8]}。同样的上游提交以后会跳过，要重新套用：oaf sync --force")
        return 0
    return 2


def cmd_web(args):
    from .web import serve
    app = _app(args)
    host = args.host or app.cfg["web"]["host"]
    port = args.port or app.cfg["web"]["port"]
    try:
        serve(app, host, port)
    except OSError as error:
        raise ValueError(f"网页面板无法监听 {host}:{port}，请检查地址和端口是否被占用：{error}") from error
    return 0


def cmd_marathon(args):
    import time as _time

    from .marathon import Marathon, load_plan, parse_deadline, plan_yaml
    if args.print_plan:
        print(plan_yaml(load_plan(args.plan)))
        return 0
    app = _app(args)
    if args.resume is not None:
        if args.plan or args.preview or args.until:
            raise ValueError("--resume 使用原计划，不能同时传 --plan/--preview/--until")
        result = app.plans.resume(args.resume, background=False, rounds=args.rounds,
                                  hours=args.hours, repair=args.repair)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result["status"] == "error" else 0
    inst = args.instance or app.instance_names()[0]
    if args.preview:
        print(json.dumps(app.plans.preview(inst, args.plan), ensure_ascii=False, indent=2, default=str))
        return 0
    plan = load_plan(args.plan)
    missing = [it["workflow"] for it in plan["items"] if not it.get("program") and it["workflow"] not in app.workflows()]
    if plan.get("home_between", True) and "home" not in app.workflows():
        missing.append("home")
    if missing:
        print(f"工作区里没有这些工作流：{', '.join(missing)}（先跑 oaf sync）", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else app.cfg.home / "marathon" / _time.strftime("%Y%m%d-%H%M%S")
    deadline = parse_deadline(args.hours, args.until)
    hours = (deadline - _time.time()) / 3600 if deadline else None
    print(f"连续日常开始：实例 {inst}，记录在 {out}")
    print(f"停止：Ctrl+C，或在该目录里新建一个名为 STOP 的文件")
    result = app.plans.start(inst, args.plan, args.rounds, hours, str(out), background=False, repair=args.repair)
    reason = result.get("reason")
    print(f"已停止：{reason}。汇总见 {out / 'summary.md'}")
    if (out / "summary.md").is_file():
        print((out / "summary.md").read_text(encoding="utf-8"))
    return 1 if result["status"] == "error" else 0


def cmd_stop(args):
    app = _app(args)
    print(json.dumps(app.plans.stop(args.instance, args.mode), ensure_ascii=False))
    return 0


def cmd_samples(args):
    app = _app(args)
    if args.action == "list":
        result = app.samples.list(args.workflow)
    elif args.action == "annotate":
        if args.id is None or not args.annotation:
            raise ValueError("需要 --id 和 --annotation JSON")
        result = app.samples.annotate(args.id, json.loads(args.annotation))
    else:
        result = app.samples.replay(app.supervisor.load(args.workflow))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if isinstance(result, dict) and result.get("ok") is False else 0


def cmd_programs(args):
    app = _app(args)
    if args.action == "list":
        result = app.programs.list(args.source, args.status)
    elif args.action == "audit":
        result = app.programs.audit(args.source)
        if args.output:
            path = Path(args.output).resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            result = {**result["summary"], "report": str(path)}
    elif args.action == "compile":
        limit = args.limit if args.limit is not None else app.cfg["upstream"]["translate"].get("max_per_sync")
        result = app.programs.compile(args.id, limit, args.retry,
                                      include_components=args.include_components, source=args.source)
    else:
        if args.id is None:
            raise ValueError("需要 --id 指定脚本转换任务")
        if args.action == "source":
            result = app.programs.source(args.id, args.path, args.offset, args.chars)
        else:
            if not args.proposal:
                raise ValueError("需要 --proposal 转换结果.json")
            result = app.programs.propose(args.id, json.loads(Path(args.proposal).read_text(encoding="utf-8")),
                                          replace_pending=args.replace_pending)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_handoffs(args):
    app = _app(args)
    if args.action == "list":
        result = app.handoffs.list()
    else:
        if args.id is None:
            raise ValueError("需要 --id 指定 agent 接管任务")
        if args.action == "show":
            result = app.handoffs.get(args.id)
        else:
            proposal = None
            if args.action == "propose":
                if not args.proposal:
                    raise ValueError("需要 --proposal 修复提案.json")
                proposal = json.loads(Path(args.proposal).read_text(encoding="utf-8"))
            result = app.handoffs.diagnose(args.id, proposal)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="oaf", description="阴阳师 YAML 工作流引擎 + Agent 自动监管")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--home", help="数据目录（默认 %%LOCALAPPDATA%%\\onmyoji-agentflow）")
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="生成配置和工作区").set_defaults(func=cmd_init)
    s = sub.add_parser("devices", help="查找 MuMu 12 和它的多开实例")
    s.add_argument("--mumu-root")
    s.set_defaults(func=cmd_devices)
    sub.add_parser("list", help="列出工作流").set_defaults(func=cmd_list)
    s = sub.add_parser("programs", help="上游脚本目录、完整源码、可续传转换与提案（不会自动批准）")
    s.add_argument("action", choices=["list", "source", "audit", "compile", "propose"], nargs="?", default="list")
    s.add_argument("--id", type=int, help="programs list 中的脚本转换任务编号")
    s.add_argument("--source", choices=["oas", "assttyys"])
    s.add_argument("--status")
    s.add_argument("--path", help="源码相对路径，须来自该任务的源码清单")
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("--chars", type=int, default=12000)
    s.add_argument("--limit", type=int, help="本批最多转换数，不填按配置（null 表示不限）")
    s.add_argument("--retry", action="store_true", help="显式重试失败、过大或不完整的转换")
    s.add_argument("--include-components", action="store_true", help="全量转换时也处理所有功能组件")
    s.add_argument("--output", help="audit 的完整 JSON 报告路径；标准输出只显示统计")
    s.add_argument("--proposal", help="agent 完整转换结果 JSON 文件；只产生待审提案")
    s.add_argument("--replace-pending", action="store_true", help="修订未批准的候选；旧草稿作废，新草稿重新等待审批")
    s.set_defaults(func=cmd_programs)
    s = sub.add_parser("handoffs", help="查看或诊断持久化的 agent 故障接管任务")
    s.add_argument("action", choices=["list", "show", "diagnose", "propose"], nargs="?", default="list")
    s.add_argument("--id", type=int)
    s.add_argument("--proposal", help="修复 ops JSON 文件；沿用既有验证和用户审批")
    s.set_defaults(func=cmd_handoffs)
    s = sub.add_parser("validate", help="检查工作流格式并跑回放测试")
    s.add_argument("workflow")
    s.add_argument("--strict", action="store_true", help="没有样本时也判定为未验证")
    s.set_defaults(func=cmd_validate)
    s = sub.add_parser("run", help="运行工作流（带监管）")
    s.add_argument("workflow")
    s.add_argument("-i", "--instance", default=None)
    s.add_argument("-p", "--param", action="append", help="参数，如 -p max_runs=10")
    s.add_argument("--observe", action="store_true", help="观察模式：只识别不点击")
    s.add_argument("--seconds", type=float, default=60, help="观察模式时长")
    s.add_argument("--trial", type=int, default=0, help="限次试跑：最多执行这么多次操作")
    s.add_argument("--no-repair", action="store_true", help="失败时不自动修复")
    s.set_defaults(func=cmd_run)
    s = sub.add_parser("resume-scheme", help="恢复通过上游暂停分支保存的方案")
    s.add_argument("run_id", type=int, help="处于暂停状态的运行编号")
    s.set_defaults(func=cmd_resume_scheme)
    s = sub.add_parser("marathon", help="连续日常：按计划循环跑多个工作流（补给、结界突破、御魂、探索），记日志、统计、留样本")
    s.add_argument("-i", "--instance", default=None)
    s.add_argument("--plan", help="计划文件（YAML）或 daily/weekly/all；不给就用默认计划")
    s.add_argument("--resume", type=int, help="从指定历史计划恢复；不重试结果不确定的步骤")
    s.add_argument("--hours", type=float, help="跑多少小时后停")
    s.add_argument("--until", help="跑到几点停，如 23:30")
    s.add_argument("--rounds", type=int, help="最多跑几轮")
    s.add_argument("--out", help="记录目录（默认 <数据目录>/marathon/<开始时间>）")
    s.add_argument("--repair", action="store_true", default=True, help="失败时让 agent 诊断修复（默认开启）")
    s.add_argument("--no-repair", dest="repair", action="store_false", help="只保存接管证据，不调用大模型")
    s.add_argument("--print-plan", action="store_true", help="打印计划后退出")
    s.add_argument("--preview", action="store_true", help="按任务账本预览缺口与阻塞原因，不点击")
    s.set_defaults(func=cmd_marathon)
    s = sub.add_parser("diagnose", help="看当前画面（或一张截图）匹配哪些状态")
    s.add_argument("workflow")
    s.add_argument("-i", "--instance", default=None)
    s.add_argument("--image", help="读取本地截图，不操作设备")
    s.add_argument("--json", action="store_true", help="输出 JSON 诊断结果")
    s.add_argument("-p", "--param", action="append", metavar="NAME=VALUE",
                   help="工作流参数，可重复使用，如 --param max_runs=5")
    s.set_defaults(func=cmd_diagnose)
    s = sub.add_parser("screenshot", help="保存一张截图")
    s.add_argument("output")
    s.add_argument("-i", "--instance", default=None)
    s.set_defaults(func=cmd_screenshot)
    s = sub.add_parser("convert", help="从 OAS / assttyys 仓库转换识别数据")
    s.add_argument("source", nargs="?", help="oas / assttyys / mvp（--all 时可以直接写放两个仓库的目录）")
    s.add_argument("path", nargs="?", help="上游仓库根目录（mvp: assttyys 转换结果目录；--all: 放两个仓库的目录）")
    s.add_argument("out", nargs="?")
    s.add_argument("--task", action="append", help="只转换这些 OAS 任务")
    s.add_argument("--all", action="store_true",
                   help="拉取（或用本地目录里的）两个上游，全部转换进工作区，等同 oaf sync --force")
    s.add_argument("--validate-on", metavar="INSTANCE", help="验证时也在这个实例上跑观察模式和限次试跑")
    s.add_argument("--no-translate", action="store_true", help="这次不让大模型翻译新方案")
    s.set_defaults(func=cmd_convert)
    s = sub.add_parser("sync", help="自动拉取 assttyys / OAS 最新代码，转换、验证、合并或等你批准")
    s.add_argument("action", nargs="?", choices=["run", "check", "status", "show", "rollback"],
                   help="run（默认）拉取并转换；check 只看上游有没有更新；status 同步记录；"
                        "show 看报告；rollback 回到上一版转换结果")
    s.add_argument("id", nargs="?", type=int, help="show / rollback 的同步编号（默认最近一次）")
    s.add_argument("--force", action="store_true", help="上游没变也重新转换（也会重新套用回滚过的版本）")
    s.add_argument("--only", action="append", choices=["assttyys", "oas"], help="只同步这个上游")
    s.add_argument("--from", dest="source_dir", metavar="DIR", help="不联网，用本地已有的上游仓库")
    s.add_argument("--offline", action="store_true", help="不联网，用上次拉下来的缓存")
    s.add_argument("--validate-on", metavar="INSTANCE", help="验证时也在这个实例上跑观察模式和限次试跑")
    s.add_argument("--no-translate", action="store_true", help="这次不让大模型翻译新方案")
    s.add_argument("--loop", action="store_true", help="一直运行，按 upstream.schedule.interval_hours 定时同步")
    s.add_argument("-n", type=int, default=15, help="status 显示几条")
    s.set_defaults(func=cmd_sync)
    s = sub.add_parser("key", help="管理大模型 API key（Windows 凭据管理器）")
    s.add_argument("action", choices=["set", "delete", "check"])
    s.add_argument("name", help="供应商名，对应 config.yaml 里 llm.providers[].name")
    s.set_defaults(func=cmd_key)
    s = sub.add_parser("status", help="最近运行、待确认项、改动")
    s.add_argument("-n", type=int, default=15)
    s.set_defaults(func=cmd_status)
    s = sub.add_parser("tasks", help="查看或记录按游戏日/周持久化的任务账本")
    s.add_argument("action", choices=["list", "record", "scan"])
    s.add_argument("-i", "--instance", default=None)
    s.add_argument("--scope", choices=["daily", "weekly"], default="daily")
    s.add_argument("--task", default="")
    s.add_argument("--current", type=int)
    s.add_argument("--target", type=int)
    s.add_argument("--claimed", action="store_true")
    s.add_argument("--verified", action="store_true")
    s.add_argument("--evidence", help="JSON 证据")
    s.set_defaults(func=cmd_tasks)
    s = sub.add_parser("stop", help="跨 CLI/面板/MCP 停止同一设备上的工作流或计划")
    s.add_argument("-i", "--instance")
    s.add_argument("--mode", choices=["immediate", "after_battle"], default="immediate")
    s.set_defaults(func=cmd_stop)
    s = sub.add_parser("samples", help="列出、标注或回放未知界面样本")
    s.add_argument("action", choices=["list", "annotate", "replay"])
    s.add_argument("--workflow")
    s.add_argument("--id", type=int)
    s.add_argument("--annotation")
    s.set_defaults(func=cmd_samples)
    s = sub.add_parser("report", help="生成本地日常完成与资源报告")
    s.add_argument("--output")
    s.add_argument("-i", "--instance", default=None)
    s.set_defaults(func=cmd_report)
    s = sub.add_parser("doctor", help="只读检查环境、设备、工作流和 marathon 计划")
    s.add_argument("--device", action="store_true", help="额外截一张只读设备截图检查尺寸")
    s.add_argument("--plan")
    s.set_defaults(func=cmd_doctor)
    s = sub.add_parser("stats", help="查看或记录只读阵容/速度/暴击档案")
    s.add_argument("action", choices=["list", "record", "check", "compare"])
    s.add_argument("--team", default="")
    s.add_argument("--member", default="")
    s.add_argument("--speed", type=float)
    s.add_argument("--crit", type=float)
    s.add_argument("--order", type=int)
    s.add_argument("--source", default="manual")
    s.add_argument("--values")
    s.add_argument("--evidence")
    s.set_defaults(func=cmd_stats)
    s = sub.add_parser("confirm", help="回答待确认项")
    s.add_argument("id", type=int)
    s.add_argument("answer", choices=["yes", "no"])
    s.set_defaults(func=cmd_confirm)
    s = sub.add_parser("approve", help="批准一个已通过验证、等你确认的改动")
    s.add_argument("id", type=int)
    s.set_defaults(func=cmd_approve)
    s = sub.add_parser("reject", help="拒绝一个等你确认的改动（不合并）")
    s.add_argument("id", type=int)
    s.set_defaults(func=cmd_reject)
    s = sub.add_parser("revert", help="撤销一个已经合并的改动（新提交，历史保留）")
    s.add_argument("id", type=int)
    s.set_defaults(func=cmd_revert)
    s = sub.add_parser("config", help="读写 config.yaml 的设置，如 oaf config set llm.budget.daily_tokens null")
    s.add_argument("action", choices=["get", "set", "path"])
    s.add_argument("key", nargs="?", help="用点分隔的路径，如 llm.budget.daily_tokens")
    s.add_argument("value", nargs="?", help="新值，按 YAML 解析：123、true、null（不限）、[a, b]")
    s.set_defaults(func=cmd_config)
    s = sub.add_parser("mcp", help="启动 MCP 服务，给 Codex、Claude Code 等 agent 调用（默认 stdio）")
    s.add_argument("--http", action="store_true", help="改用 HTTP（Streamable HTTP），只监听本机")
    s.add_argument("--host", help="HTTP 监听地址，只能是 127.0.0.1 / localhost / ::1（默认 mcp.http.host）")
    s.add_argument("--port", type=int, help="HTTP 端口（默认 mcp.http.port，8766）")
    s.add_argument("--token", help="HTTP 访问令牌，客户端要带 Authorization: Bearer <token>；也可以用环境变量 OAF_MCP_TOKEN")
    s.set_defaults(func=cmd_mcp)
    s = sub.add_parser("web", help="启动本机网页面板")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.set_defaults(func=cmd_web)
    return p


def _utf8_console() -> None:
    """Chinese output must not crash when Windows redirects stdout to a GBK/cp1252 pipe or file."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv=None) -> int:
    if (runtime_exit := maybe_use_project_runtime(argv)) is not None:
        return runtime_exit
    _utf8_console()
    if argv is None:
        # the real `oaf` command: text native dlls print (MuMu's ipc dll) goes to stderr,
        # so JSON output and the MCP stdio stream stay parseable
        from .stdio import isolate_stdout
        isolate_stdout()
    args = build_parser().parse_args(argv)
    setup_logging(args.log_level)
    if getattr(args, "instance", "x") is None:
        from .config import Config
        args.instance = Config(args.home).instance(None).get("name") or "main"
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001
        from .errors import AgentflowError
        if isinstance(e, AgentflowError) or isinstance(e, (FileNotFoundError, KeyError, ValueError)):
            print(f"错误：{e}", file=sys.stderr)
            return 2
        raise
