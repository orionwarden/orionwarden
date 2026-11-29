# -*- coding: utf-8 -*-
"""schema 3 状态账本验收夹具：事件链 / 状态机 / 迁移 / 产物 / 快路径 / 重建。

用法: python tests/ledger_state.py [--keep]
退出码 0 = 全部断言通过。所有操作在 _sandbox/ledger 内。
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "ledger"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "hooks"))
import demand  # noqa: E402
import ledger_core as ledger  # noqa: E402
import orionwarden_hook as hook  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = demand.main(argv)
    return rc, out.getvalue(), err.getvalue()


def hcall(root: Path, event: str, payload: dict) -> tuple[int, str, str]:
    norm = hook.normalize(payload, event)
    norm["cwd"] = str(root)
    return hook.handle(event, norm, str(root), root)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def fixtures() -> dict[str, str]:
    """从 p0p1 夹具里安全提取文档字面量（不执行模块，避免其 env 副作用）。"""
    src = (TOOL / "tests" / "p0p1_fixes.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("D015", "D02", "D04", "D05", "D06"):
                try:
                    out[name] = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    pass
    return out


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    shutil.rmtree(SANDBOX, ignore_errors=True)
    root = SANDBOX / "proj"
    root.mkdir(parents=True)
    write(root / "README.md", "# L-1 demo\n")
    fx = fixtures()
    batch = "L-1"
    bd = root / "_demands" / batch
    run(["init", batch, "--root", str(root)])
    meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
    st = ledger.load_state(bd) or {}
    evs = ledger.read_events(bd)
    record("init：schema 3 + 物化 state + init 事件",
           meta.get("schema") == 3 and st.get("stage") == "draft" and len(evs) == 1,
           f"schema={meta.get('schema')} stage={st.get('stage')} events={len(evs)}")
    ok, err = ledger.verify_chain(bd)
    record("init：事件链完整", ok, err)

    base = fx.get("D015", "").replace("E2E-1", batch)
    d02 = fx.get("D02", "").replace("E2E-1", batch).replace("交付形态: CLI", "交付形态: 文档")
    d04 = fx.get("D04", "").replace("E2E-1", batch)
    d05 = fx.get("D05", "").replace("E2E-1", batch)
    d06 = fx.get("D06", "").replace("E2E-1", batch)
    write(bd / "01.5_需求对标.md", base)
    write(bd / "02_拆解.md", d02)
    write(bd / "04_外部先例.md", d04)
    write(bd / "05_方案与预验证.md", d05)
    write(bd / "06_验收与销账.md", d06)

    rc, _, err = run(["use", batch, "--root", str(root), "--prep"])
    record("use --prep：激活钩子上下文（activate 事件）",
           rc == 0 and (ledger.load_state(bd) or {}).get("stage") == "prep", f"rc={rc}")

    rc, _, err = run(["restate", batch, "--root", str(root)])
    st = ledger.load_state(bd) or {}
    record("restate：stage=restated + restate_sha 落账",
           rc == 0 and st.get("stage") == "restated"
           and st.get("restate_sha") == json.loads((bd / "_restate_event.json").read_text(encoding="utf-8"))["sha256"],
           f"rc={rc} stage={st.get('stage')}")

    hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": "确认：Roger", "session_id": "sess_L"})
    rc, _, err = run(["confirm", batch, "--name", "Roger", "--root", str(root)])
    st = ledger.load_state(bd) or {}
    record("confirm：stage=signed + 签名字段入账",
           rc == 0 and st.get("stage") == "signed"
           and (st.get("signature") or {}).get("name") == "Roger",
           f"rc={rc} stage={st.get('stage')}")

    # 状态机拒绝：verify 不能早于 brief
    n_before = len(ledger.read_events(bd))
    rc, _, err = run(["verify", batch, "--root", str(root)])
    n_after = len(ledger.read_events(bd))
    record("状态机拒绝：verify 早于 brief",
           rc == 2 and "状态机拒绝" in err and n_after == n_before,
           f"rc={rc} events={n_before}→{n_after}")

    rc, _, err = run(["brief", batch, "--root", str(root)])
    st = ledger.load_state(bd) or {}
    record("brief：stage=briefed + 组件指纹入账",
           rc == 0 and st.get("stage") == "briefed"
           and bool(st.get("brief_components")),
           f"rc={rc} stage={st.get('stage')}")

    rc, out, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": "python check.py"}, "session_id": "sess_L"})
    st = ledger.load_state(bd) or {}
    ev_names = [e.get("event") for e in ledger.read_events(bd)]
    record("钩子：首次执行落 exec_started",
           rc == 0 and st.get("stage") == "executing" and "exec_started" in ev_names,
           f"rc={rc} stage={st.get('stage')} events={ev_names[-2:]}")

    rc, _, err = run(["verify", batch, "--root", str(root)])
    st = ledger.load_state(bd) or {}
    arts = st.get("artifacts") or {}
    record("verify：stage=verified + 产物登记",
           rc == 0 and st.get("stage") == "verified" and "README.md" in arts
           and bool(st.get("verify_report_sha")),
           f"rc={rc} stage={st.get('stage')} artifacts={list(arts)}")

    readme = (root / "README.md").read_text(encoding="utf-8")
    write(root / "README.md", readme + "\nmodified\n")
    fails = demand.quick_gate_fails("06", bd, root)
    record("产物在 verify 后变更 → cl.artifacts 红", "cl.artifacts" in fails, f"fails={sorted(set(fails))}")
    write(root / "README.md", readme)

    run(["check", batch, "--root", str(root)])  # 写入 stage_gates 供钩子快路径
    record("check：stage_gates 覆盖 01.5/02/04",
           all(b in (ledger.load_state(bd) or {}).get("stage_gates", {}) for b in ("01.5", "02", "04")),
           str((ledger.load_state(bd) or {}).get("stage_gates", {}).keys()))

    # 快路径：门禁模块不可用，仍凭 state 判定
    hook._DEMAND_MOD = False
    hook._GATE_CACHE.clear()
    rc, out, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": str(root / "ok.py")}, "session_id": "sess_L"})
    record("快路径：state 指纹匹配时无需 import demand",
           rc == 0 and "护栏失效" not in out, f"rc={rc}")
    board_text = (bd / "01.5_需求对标.md").read_text(encoding="utf-8")
    write(bd / "01.5_需求对标.md", board_text + "\n<!-- fingerprint drift -->\n")
    rc, out, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": str(root / "ok.py")}, "session_id": "sess_L"})
    record("快路径：板文件变更 → 指纹失效 → 回退并告警",
           rc == 0 and "护栏失效" in out, f"rc={rc}")
    write(bd / "01.5_需求对标.md", board_text)
    hook._DEMAND_MOD = None
    hook._GATE_CACHE.clear()

    rc, out, err = run(["close", batch, "--root", str(root), "--rerun"])
    st = ledger.load_state(bd) or {}
    record("close：stage=closed（先 verify 再销账）",
           rc == 0 and st.get("stage") == "closed" and st.get("closed") is True,
           f"rc={rc} stage={st.get('stage')}")

    # 关闭后不允许 restate
    rc, _, err = run(["restate", batch, "--root", str(root)])
    record("状态机拒绝：closed 后 restate", rc == 2 and "状态机拒绝" in err, f"rc={rc}")

    rc, out, err = run(["state", batch, "verify", "--root", str(root)])
    record("state verify：链/计数/last_sha/指纹一致", rc == 0, f"rc={rc}")

    rc, out, err = run(["state", batch, "rebuild", "--root", str(root)])
    st = ledger.load_state(bd) or {}
    record("state rebuild：从事件重建 closed + gates",
           rc == 0 and st.get("stage") == "closed" and bool(st.get("gates")),
           f"rc={rc} stage={st.get('stage')}")

    # 篡改事件链 → verify/rebuild 拒绝
    with (bd / "_events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": "E999", "event": "fake", "prev": "x", "sha": "y"}) + "\n")
    rc, out, err = run(["state", batch, "verify", "--root", str(root)])
    record("事件链篡改 → state verify 红", rc == 1, f"rc={rc}")
    rc, out, err = run(["state", batch, "rebuild", "--root", str(root)])
    record("事件链篡改 → rebuild 拒绝", rc == 2, f"rc={rc}")

    with ledger.batch_lock(bd):
        lock_exists = (bd / ledger.LOCK_FILE).is_file()
    record("批次锁：可获取且落锁文件", lock_exists, ledger.LOCK_FILE)

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    if not keep:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
