# -*- coding: utf-8 -*-
"""钩子 v2 模拟夹具：验证非阻塞 / 上下文注入 / 证据采集 / 跑偏计数 / 窄红线 / 宿主存活。

用法: python tests/hook_sim.py [--keep]
退出码 0 = 全部断言通过。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "hooksim"
# 全局注册表隔离：测试不得读写真实的 ~/.orionwarden
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "hooks"))
import demand  # noqa: E402
import orionwarden_hook as hook  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def setup() -> Path:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    (root / "_demands").mkdir(parents=True)
    shutil.copytree(TOOL / "_demands" / "P1-DEMAND-CLI", root / "_demands" / "P1-DEMAND-CLI")
    (root / "note.md").write_text("hello\n", encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = demand.main(["use", "P1-DEMAND-CLI", "--root", str(root)])
    if rc != 0:
        raise RuntimeError("demand use 失败")
    # 明确 allow 范围，保证"范围内/外"两类用例可判
    scope_path = root / "_demands" / "P1-DEMAND-CLI" / "_scope.json"
    scope = json.loads(scope_path.read_text(encoding="utf-8"))
    scope["allow_paths"] = [str(root)]
    scope["deny_paths"] = [r"D:\<生产项目>", r"D:\<旧项目>", r"D:\<测试项目>"]
    scope["anchor_every"] = 0  # 本夹具不触发锚点，单独用例验证
    scope_path.write_text(json.dumps(scope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return root


def call(root: Path, event: str, payload: dict):
    norm = hook.normalize(payload, event)
    norm["cwd"] = str(root)
    started = time.perf_counter()
    rc, out, err = hook.handle(event, norm, str(root), root)
    elapsed = (time.perf_counter() - started) * 1000
    return rc, out, err, elapsed


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    root = setup()
    batch_dir = root / "_demands" / "P1-DEMAND-CLI"

    # 1. SessionStart 注入
    rc, out, err, _ = call(root, "SessionStart", {"cwd": str(root), "session_id": "s1"})
    ok = rc == 0 and not err and "P1-DEMAND-CLI" in out
    try:
        parsed = json.loads(out)
        ok = ok and "additionalContext" in parsed.get("hookSpecificOutput", {})
    except Exception:  # noqa: BLE001
        ok = False
    record("SessionStart 上下文注入（JSON + 批次名）", ok, f"rc={rc}，stdout {len(out)}B")
    record("_context.md 已生成", (batch_dir / "_context.md").is_file(), "降级通道文件存在")

    # 1b. 无 active 批次：仍注入全局方法论卡；开关可关
    nb = SANDBOX / "nobatch"
    (nb / "_demands").mkdir(parents=True, exist_ok=True)
    rc, out, err, _ = call(nb, "SessionStart", {"cwd": str(nb), "session_id": "s0"})
    ok = rc == 0 and "全局提醒" in out and "confirm" in out
    record("无批次 SessionStart 仍注入方法论卡", ok, f"rc={rc}，stdout {len(out)}B")
    os.environ["ORIONWARDEN_BOOTSTRAP"] = "0"
    try:
        rc, out2, err, _ = call(nb, "SessionStart", {"cwd": str(nb)})
    finally:
        os.environ.pop("ORIONWARDEN_BOOTSTRAP", None)
    record("ORIONWARDEN_BOOTSTRAP=0 关闭注入", rc == 0 and not out2.strip(), f"rc={rc}，stdout {len(out2)}B")

    # 2. UserPromptSubmit 原话逐字入收件箱
    prompt = "把白名单 393 改成 401，别动生产。"
    rc, out, err, _ = call(root, "UserPromptSubmit", {"cwd": str(root), "prompt": prompt})
    inbox = batch_dir / "_prompts_inbox.jsonl"
    line = json.loads(inbox.read_text(encoding="utf-8").splitlines()[0]) if inbox.is_file() else {}
    ok = rc == 0 and line.get("text") == prompt and len(line.get("sha256", "")) == 64
    record("UserPromptSubmit 原话逐字 + sha256", ok, f"len={len(line.get('text', ''))}，sha={str(line.get('sha256'))[:8]}")

    # 3. PreToolUse 范围内读取：放行、计数、无噪音
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Read", "tool_input": {"file_path": str(root / "note.md")}})
    state = json.loads((root / ".orionwarden" / "_hook_state.json").read_text(encoding="utf-8"))
    ok = rc == 0 and not err and state.get("calls") == 1 and state.get("mapped") == 1
    record("PreToolUse 范围内调用（放行+映射）", ok, f"rc={rc}，calls={state.get('calls')}，mapped={state.get('mapped')}")

    # 4. PreToolUse 写生产路径：软告警不拦截
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": r"D:\<生产项目>\server.properties"}})
    ok = rc == 0 and "生产/受保护路径" in out
    record("PreToolUse 写生产（软告警、exit 0）", ok, f"rc={rc}，含告警={'生产/受保护路径' in out}")

    # 5. PreToolUse 删除生产路径：唯一红线 exit 2
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": 'rm -rf "D:\\<生产项目>\\world"'}})
    ok = rc == 2 and "红线" in err
    record("PreToolUse 删生产（红线 exit 2）", ok, f"rc={rc}，stderr={err[:30]}…")

    # 5.1 DSH run_code：代码内删除受保护路径 → 红线
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "run_code",
        "tool_input": {"code": "fs.rmSync('D:/<生产项目>/world',{recursive:true})"}})
    record("run_code 跨面红线", rc == 2 and "红线" in err, f"rc={rc}")

    # 5.2 DSH desktop_launch：合成命令里的 rmdir /s → 红线
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "desktop_launch",
        "tool_input": {"target": "cmd", "args": ["/c", "rmdir", "/s", "D:\\<测试项目>\\x"]}})
    record("desktop_launch 跨面红线", rc == 2 and "红线" in err, f"rc={rc}")

    # 5.3 MCP 删除类工具 + 受保护路径 → 红线
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "mcp__fs__remove",
        "tool_input": {"path": "D:\\<测试项目>\\x"}})
    record("mcp 删除跨面红线", rc == 2 and "红线" in err, f"rc={rc}")

    # 5.4 DSH 规范名兼容（RunCode/DesktopLaunch）
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "RunCode",
        "tool_input": {"code": "fs.rmSync('D:/<测试项目>/x',{recursive:true})"}})
    record("RunCode 规范名红线", rc == 2 and "红线" in err, f"rc={rc}")

    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "DesktopLaunch",
        "tool_input": {"target": "cmd", "args": ["/c", "rmdir", "/s", "D:\\<测试项目>\\x"]}})
    record("DesktopLaunch 规范名红线", rc == 2 and "红线" in err, f"rc={rc}")

    # 6. PostToolUse 证据采集（命令+输出+rc+sha）
    rc, out, err, _ = call(root, "PostToolUse", {
        "cwd": str(root), "tool_name": "Bash", "tool_input": {"command": "echo hi"},
        "tool_response": {"stdout": "hi\n", "exit_code": 0}})
    ev = batch_dir / "_evidence_inbox.jsonl"
    last = json.loads(ev.read_text(encoding="utf-8").splitlines()[-1]) if ev.is_file() else {}
    ok = rc == 0 and not out and last.get("output_sha256") and last.get("exit_code") == 0 and "hi" in last.get("output_excerpt", "")
    record("PostToolUse 证据入箱（无 stdout 噪音）", ok, f"sha={str(last.get('output_sha256'))[:8]}，rc={last.get('exit_code')}")

    # 7. PostToolUseFailure 也入箱
    rc, out, err, _ = call(root, "PostToolUseFailure", {
        "cwd": str(root), "tool_name": "Bash", "tool_input": {"command": "false"},
        "tool_response": {"stderr": "boom", "exit_code": 1}})
    lines = ev.read_text(encoding="utf-8").splitlines() if ev.is_file() else []
    last = json.loads(lines[-1]) if lines else {}
    ok = rc == 0 and last.get("event") == "PostToolUseFailure" and last.get("exit_code") == 1
    record("PostToolUseFailure 入箱", ok, f"event={last.get('event')}，rc={last.get('exit_code')}")

    # 7.1 安全：Read 的文件内容不入证据（只留元数据）
    rc, out, err, _ = call(root, "PostToolUse", {
        "cwd": str(root), "tool_name": "Read",
        "tool_input": {"file_path": str(root / ".env")},
        "tool_response": {"content": "TOKEN=supersecretvalue"}})
    last = json.loads(ev.read_text(encoding="utf-8").splitlines()[-1])
    body = ev.read_text(encoding="utf-8")
    ok = (rc == 0 and last.get("output_excerpt") == "" and last.get("sensitive_target") is True
          and "supersecretvalue" not in body)
    record("Read 内容不入证据（敏感目标）", ok,
           f"excerpt={last.get('output_excerpt')!r}，sensitive={last.get('sensitive_target')}")

    # 7.2 安全：命令输出中的密钥被脱敏
    rc, out, err, _ = call(root, "PostToolUse", {
        "cwd": str(root), "tool_name": "Bash", "tool_input": {"command": "echo password=hunter2"},
        "tool_response": {"stdout": "password=hunter2\n", "exit_code": 0}})
    last = json.loads(ev.read_text(encoding="utf-8").splitlines()[-1])
    ok = (rc == 0 and "password=***" in last.get("output_excerpt", "")
          and "hunter2" not in last.get("output_excerpt", "") and last.get("excerpt_redacted") is True)
    record("命令输出密钥脱敏", ok, f"excerpt={last.get('output_excerpt')!r}")

    # 7.3 capture=off 时不写证据
    scope_path = batch_dir / "_scope.json"
    scope_data = json.loads(scope_path.read_text(encoding="utf-8"))
    scope_data["capture"] = "off"
    scope_path.write_text(json.dumps(scope_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before_lines = len(ev.read_text(encoding="utf-8").splitlines())
    rc, out, err, _ = call(root, "PostToolUse", {
        "cwd": str(root), "tool_name": "Bash", "tool_input": {"command": "echo off"},
        "tool_response": {"stdout": "off\n", "exit_code": 0}})
    after_lines = len(ev.read_text(encoding="utf-8").splitlines())
    scope_data["capture"] = "commands"
    scope_path.write_text(json.dumps(scope_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    record("capture=off 不写证据", rc == 0 and before_lines == after_lines,
           f"lines {before_lines}→{after_lines}")

    # 8. Stop 收尾摘要
    rc, out, err, _ = call(root, "Stop", {"cwd": str(root), "stop_hook_active": False})
    close = batch_dir / "_hook_closeout.json"
    data = json.loads(close.read_text(encoding="utf-8")) if close.is_file() else {}
    ok = rc == 0 and data.get("calls", 0) >= 3 and "systemMessage" in (json.loads(out) if out else {})
    record("Stop 收尾摘要", ok, f"calls={data.get('calls')}，unmapped={data.get('unmapped')}")

    # 9. 范围外调用只计数不拦截（先清零提醒冷却：P1-3 写类 5 分钟冷却会压掉文案）
    state_path = root / ".orionwarden" / "_hook_state.json"
    state_data = json.loads(state_path.read_text(encoding="utf-8"))
    state_data["unmapped_warn_ts"] = 0
    state_path.write_text(json.dumps(state_data, ensure_ascii=False), encoding="utf-8")
    before = state_data
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write", "tool_input": {"file_path": "E:/tmp/outside.txt"}})
    after = json.loads((root / ".orionwarden" / "_hook_state.json").read_text(encoding="utf-8"))
    ok = rc == 0 and after.get("unmapped", 0) == before.get("unmapped", 0) + 1 and "跑偏" in out
    record("范围外写：软告警 + 未映射计数", ok, f"rc={rc}，unmapped={after.get('unmapped')}")

    # 9.1 00 未读跟踪：读一个必读文件后未读数下降
    _, out0, _, _ = call(root, "SessionStart", {"cwd": str(root)})
    m = re.search(r"00 未读 (\d+)/(\d+)", out0)
    before_unread = int(m.group(1)) if m else -1
    _, _, _, _ = call(root, "PostToolUse", {
        "cwd": str(root), "tool_name": "Read",
        "tool_input": {"file_path": str(batch_dir / "_FIXTURE-ANCHORS.md")},
        "tool_response": {"content": "..."}})
    _, out1, _, _ = call(root, "SessionStart", {"cwd": str(root)})
    m2 = re.search(r"00 未读 (\d+)/(\d+)", out1)
    after_unread = int(m2.group(1)) if m2 else -2
    ok = before_unread > 0 and after_unread == before_unread - 1
    record("00 未读跟踪（读后下降）", ok, f"{before_unread}→{after_unread}")

    # 9.2 04 先例：联网工具前注入四要素
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}})
    ok = rc == 0 and "先例四要素" in out
    record("04 先例四要素注入", ok, f"rc={rc}，含提示={'先例四要素' in out}")

    # 9.3 05 预验证：缺预测表时执行类命令给提示（不拦截）
    p05 = batch_dir / "05_方案与预验证.md"
    saved05 = p05.read_text(encoding="utf-8")
    p05.write_text("# 05\n\n## 方案\n\n占位（无预测表）。\n", encoding="utf-8")
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash", "tool_input": {"command": "python tools/run.py"}})
    p05.write_text(saved05, encoding="utf-8")
    ok = rc == 0 and "05 预验证" in out
    record("05 缺预测表提示（不拦截）", ok, f"rc={rc}，含提示={'05 预验证' in out}")

    # 9.4 Stop 摘要含板块级字段
    rc, out, err, _ = call(root, "Stop", {"cwd": str(root)})
    data = json.loads((batch_dir / "_hook_closeout.json").read_text(encoding="utf-8"))
    ok = rc == 0 and all(k in data for k in ("board_00_unread", "prediction_table", "board_06_ready"))
    record("Stop 摘要含 00/05/06 板块字段", ok,
           f"00_unread={data.get('board_00_unread')}，pred={data.get('prediction_table')}，06={data.get('board_06_ready')}")

    # 10. kill switch：全停（含红线命令）
    (root / ".orionwarden" / "hooks-off").write_text("", encoding="utf-8")
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": 'rm -rf "D:\\<生产项目>\\world"'}})
    ok = rc == 0 and not out and not err
    record("kill switch 全停（红线也不拦）", ok, f"rc={rc}")
    (root / ".orionwarden" / "hooks-off").unlink()

    # 11. 状态损坏：放行 + 日志 + 重建
    (root / ".orionwarden" / "_hook_state.json").write_text("{broken json", encoding="utf-8")
    rc, out, err, _ = call(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Read", "tool_input": {"file_path": str(root / "note.md")}})
    log = root / ".orionwarden" / "hooks.log"
    state = json.loads((root / ".orionwarden" / "_hook_state.json").read_text(encoding="utf-8"))
    ok = rc == 0 and state.get("calls") == 1
    record("状态损坏：放行 + 重建", ok, f"rc={rc}，calls={state.get('calls')}")

    # 12. 非法 stdin：main 不得崩
    proc = subprocess.run([sys.executable, "-X", "utf8", str(TOOL / "hooks" / "orionwarden_hook.py"), "--event", "PreToolUse"],
                          input="not-json", capture_output=True, text=True, encoding="utf-8", errors="replace")
    record("非法 stdin：exit 0 且无 traceback", proc.returncode == 0 and "Traceback" not in proc.stderr,
           f"rc={proc.returncode}")

    # 12c. 门禁不可判：fail-open 告警放行 / fail-closed 拒绝（放最后，避免影响前面的计数断言）
    hook._DEMAND_MOD = False
    hook._GATE_CACHE.clear()
    rc, out, err, _ = call(root, "PreToolUse", {"cwd": str(root), "tool_name": "Write",
                                               "tool_input": {"file_path": str(root / "failopen.py")}})
    record("fail-open：门禁不可判时放行并告警", rc == 0 and "护栏失效" in out, f"rc={rc}")
    os.environ["ORIONWARDEN_FAIL_CLOSED"] = "1"
    try:
        rc, out, err, _ = call(root, "PreToolUse", {"cwd": str(root), "tool_name": "Write",
                                                   "tool_input": {"file_path": str(root / "failopen.py")}})
    finally:
        os.environ.pop("ORIONWARDEN_FAIL_CLOSED", None)
    record("fail-closed：门禁不可判时拦写", rc == 2 and "护栏失效" in err, f"rc={rc}")
    hook._DEMAND_MOD = None
    hook._GATE_CACHE.clear()

    # 13. 延迟：in-process 真 p99；子进程测「钩子相对裸解释器的额外开销」。
    #     绝对 p50 是 host 敏感的（第三轮复核在慢环境 p50 243-251ms，同一仓库在本机
    #     C: 副本也只有 102.7ms）；用「裸 python -S -c pass」做同机基线，
    #     断言只约束钩子自身开销，不把机器启动成本算到仓库头上。
    times = []
    for _ in range(200):
        _, _, _, ms = call(root, "PreToolUse", {
            "cwd": str(root), "tool_name": "Read", "tool_input": {"file_path": str(root / "note.md")}})
        times.append(ms)
    times.sort()
    p50 = times[len(times) // 2]
    p90 = times[min(len(times) - 1, int(len(times) * 0.90))]
    p99 = times[min(len(times) - 1, int(len(times) * 0.99))]
    record("in-process 延迟 p99 ≤ 30ms",
           p99 <= 30 or os.environ.get("ORIONWARDEN_SKIP_BENCH") == "1",
           f"p50={p50:.2f}ms p90={p90:.2f}ms p99={p99:.2f}ms（n=200）"
           + ("；SKIP_BENCH=1（Docker/CI 挂载盘）" if os.environ.get("ORIONWARDEN_SKIP_BENCH") == "1" else ""))

    base_times = []
    for _ in range(50):
        t0 = time.perf_counter()
        subprocess.run([sys.executable, "-X", "utf8", "-S", "-c", "pass"],
                       shell=False, capture_output=True, check=False)
        base_times.append((time.perf_counter() - t0) * 1000)
    base_times.sort()
    base50 = base_times[len(base_times) // 2]

    payload = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(root),
                          "tool_name": "Read", "tool_input": {"file_path": str(root / "note.md")}})
    sub_times = []
    for _ in range(100):
        t0 = time.perf_counter()
        subprocess.run([sys.executable, "-X", "utf8", str(TOOL / "hooks" / "orionwarden_hook.py"), "--event", "PreToolUse"],
                       input=payload, capture_output=True, text=True, encoding="utf-8", errors="replace")
        sub_times.append((time.perf_counter() - t0) * 1000)
    sub_times.sort()
    sp50 = sub_times[len(sub_times) // 2]
    sp95 = sub_times[min(len(sub_times) - 1, int(len(sub_times) * 0.95))]
    sp99 = sub_times[min(len(sub_times) - 1, int(len(sub_times) * 0.99))]
    spmax = sub_times[-1]
    overhead = sp50 - base50
    record("子进程钩子额外开销 p50 ≤ 120ms（相对裸解释器；绝对值仅诊断）",
           overhead <= 120 or os.environ.get("ORIONWARDEN_SKIP_BENCH") == "1",
           f"hook p50={sp50:.1f}ms vs 裸解释器 p50={base50:.1f}ms → 开销={overhead:.1f}ms"
           f"；p95={sp95:.1f} p99={sp99:.1f} max={spmax:.1f}（n=100）"
           + ("；SKIP_BENCH=1（CI）" if os.environ.get("ORIONWARDEN_SKIP_BENCH") == "1" else ""))

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    out_path = TOOL / "tests" / "_hook_result.json"
    out_path.write_text(json.dumps({"passed": passed, "total": total, "results": RESULTS,
                                    "latency_inproc_p50_ms": p50, "latency_inproc_p90_ms": p90,
                                    "latency_inproc_p99_ms": p99, "latency_subproc_p99_ms": sp99,
                                    "latency_n": len(times)},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not keep:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    else:
        print(f"沙箱保留：{SANDBOX}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
