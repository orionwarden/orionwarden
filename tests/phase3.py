# -*- coding: utf-8 -*-
"""第 3 期回归：E1 demand 拆分 / C1 多宿主 / A3 并行语义 / B3 语义提案。

用法: python tests/phase3.py
退出码 0 = 全部断言通过。所有操作在 _sandbox/phase3 内。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "phase3"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "scripts"))
import demand  # noqa: E402
import evolution_core  # noqa: E402
import host_surface  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run_main(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            rc = demand.main(argv)
        except SystemExit as e:  # --help
            rc = int(e.code or 0)
    return rc, buf.getvalue()


def test_e1() -> None:
    mods = ["demand_common.py", "demand_gate_defs.py", "demand_boards.py",
            "demand_gates.py", "demand_cli.py"]
    record("E1 拆分模块齐全", all((TOOL / m).is_file() for m in mods), "、".join(mods))
    record("E1 demand 再导出旧名字",
           callable(demand.check_breakdown) and callable(demand.eval_gate)
           and callable(demand.cmd_check) and demand.GATE_DEFS["02"]["check"]
           is demand.check_breakdown, "")
    record("E1 门禁单一事实源无漂移", demand.gate_json_drift() == [],
           str(demand.gate_json_drift()[:2]))
    src = "".join((TOOL / m).read_text(encoding="utf-8") for m in mods + ["demand.py"])
    record("E1 无可变全局上下文",
           "_CURRENT_BATCH" not in src and "_CURRENT_SCHEMA" not in src, "")
    # 上下文可重入：嵌套 check_context 退出恢复外层
    outer, inner = SANDBOX / "outer", SANDBOX / "inner"
    outer.mkdir(parents=True, exist_ok=True)
    inner.mkdir(parents=True, exist_ok=True)
    with demand.check_context(outer, 2):
        with demand.check_context(inner, 3):
            nested_ok = demand.current_batch() == inner and demand.current_schema() == 3
        restored = demand.current_batch() == outer and demand.current_schema() == 2
    record("E1 CheckContext 嵌套可重入", nested_ok and restored, "")
    rc, out = run_main(["--help"])
    record("E1 命令面含 doctor 且旧命令齐全",
           rc == 0 and "doctor" in out and "probe-run" in out and "evolve" in out, "")


def test_c1() -> None:
    specs = host_surface.load_host_specs()
    record("C1 五宿主规格齐全",
           set(specs) == {"zcode", "codex", "cursor", "muse", "dsh"}, str(sorted(specs)))
    record("C1 规格校验通过", host_surface.validate_host_specs() == [],
           str(host_surface.validate_host_specs()[:2]))
    record("C1 能力分级如实",
           specs["zcode"]["capability"] == "hook"
           and specs["codex"]["capability"] == "discipline"
           and "不是硬拦" in specs["codex"]["degradation"]
           and specs["dsh"]["capability"] == "announce", "")
    import gen_adapters
    record("C1 适配包与生成器一致", gen_adapters.main(["--check"]) == 0, "")
    checks = host_surface.doctor()
    record("C1 doctor 全过", all(c["ok"] for c in checks),
           f"{sum(c['ok'] for c in checks)}/{len(checks)}")
    rc, out = run_main(["doctor"])
    record("C1 doctor 命令 rc=0", rc == 0 and "接线完整" in out, out.strip().splitlines()[-1])
    # doctor 反例：空目录应报缺失且给修复建议
    empty = SANDBOX / "empty_tool"
    empty.mkdir(parents=True, exist_ok=True)
    bad = host_surface.doctor(empty)
    record("C1 doctor 反例给修复建议",
           any(not c["ok"] and c["fix"] for c in bad),
           f"bad={sum(not c['ok'] for c in bad)}")
    # install --host 分流（dry-run，不写真实目录）
    import subprocess
    proc = subprocess.run(
        [sys.executable, str(TOOL / "scripts" / "install.py"),
         "--host", "codex", "--home", str(SANDBOX / "proj"), "--dry-run"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    record("C1 install --host codex 分流",
           proc.returncode == 0 and ".agents" in proc.stdout
           and "不是硬拦" in proc.stdout, proc.stdout.strip().splitlines()[-1:])


def test_a3() -> None:
    tpl = ("## 子项与判定方法\n"
           "| 子项 | 判定方法 | 失败特征 | 依赖 | 并行组 | 写文件 |\n"
           "|---|---|---|---|---|---|\n"
           "| S1 甲 a.py | 跑测试 | 红 | 无 | G1 | a.py |\n"
           "| S2 乙 b.py | 跑测试 | 红 | S1 | G1 | a.py |\n")
    rules = [f.rule for f in demand.check_breakdown(tpl, SANDBOX)]
    record("A3 并行写冲突检出", "bd.parallel_conflict" in rules, str(rules))
    record("A3 组内依赖假并行检出", "bd.parallel_dep" in rules, str(rules))
    serial = ("## 子项与判定方法\n"
              "| 子项 | 判定方法 | 失败特征 | 依赖 |\n|---|---|---|---|\n"
              "| S1 甲 a.py | 跑测试 | 红 | 无 |\n"
              "| S2 乙 b.py | 跑测试 | 红 | S1 |\n")
    rules2 = [f.rule for f in demand.check_breakdown(serial, SANDBOX)]
    record("A3 串行旧表行为不变",
           "bd.parallel_conflict" not in rules2 and "bd.parallel_dep" not in rules2,
           str(rules2))
    hook_src = (TOOL / "hooks" / "orionwarden_hook.py").read_text(encoding="utf-8")
    record("A3 钩子事件子项归因", hook_src.count('"subitem"') >= 3,
           f"subitem 写入点 {hook_src.count(chr(34)+'subitem'+chr(34))} 处")


def test_b3() -> None:
    root = SANDBOX / "evo"
    (root / "_demands").mkdir(parents=True, exist_ok=True)
    ok, msg, props = evolution_core.semantic_propose(root, TOOL)
    record("B3 默认关明确提示", not ok and "默认关" in msg and props == [], msg[:40])
    bad = {"enabled": True, "editor_cmd": ["fake-editor"],
           "model": "claude-opus", "vendor": "anthropic"}
    problems = evolution_core.validate_editor_config(bad)
    record("B3 排除方配置拒绝", any("MIT-FC" in p for p in problems), str(problems))
    # 假编辑器：读 stdin 材料，输出一条无证据 + 一条 level_change 提案
    editor = SANDBOX / "fake_editor.py"
    write(editor, (
        "import json, sys\n"
        "material = json.load(sys.stdin)\n"
        "assert material['kind'] == 'orionwarden-semantic-propose-v1'\n"
        "print(json.dumps([\n"
        "  {'type': 'create_rule', 'rule': 'cl.semantic_x', 'board': '06',\n"
        "   'evidence': {'incident_batches': []}, 'reason': '猜的'},\n"
        "  {'type': 'level_change', 'rule': 'cl.deviation', 'board': '06',\n"
        "   'from': 'warn', 'to': 'fail',\n"
        "   'evidence': {'incident_batches': ['B-1', 'B-2']}, 'reason': '多次漏报'},\n"
        "], ensure_ascii=False))\n"))
    cfg_dir = root / "_demands" / "_evolution"
    write(cfg_dir / "semantic.json", json.dumps({
        "enabled": True, "editor_cmd": [sys.executable, str(editor)],
        "model": "fake-model", "vendor": "fake-vendor"}))
    ok, msg, props = evolution_core.semantic_propose(root, TOOL)
    by_rule = {p["rule"]: p for p in props}
    record("B3 假编辑器冒烟", ok and len(props) == 2, msg[:60])
    record("B3 无证据提案自动拒绝",
           by_rule.get("cl.semantic_x", {}).get("status") == "rejected_no_evidence",
           str(by_rule.get("cl.semantic_x", {}).get("status")))
    record("B3 有证据 level_change pending 且同构",
           by_rule.get("cl.deviation", {}).get("status") == "pending"
           and by_rule["cl.deviation"].get("source") == "semantic"
           and "scope" in by_rule["cl.deviation"], "")
    material = evolution_core.semantic_material(root, TOOL)
    blob = json.dumps(material, ensure_ascii=False)
    record("B3 材料脱敏口径",
           evolution_core._redact_material("api_key=sk-secret123 路径 /home/x/y.py")
           .find("sk-secret123") == -1 and "existing_rules" in blob, "")


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    SANDBOX.mkdir(parents=True)
    test_e1()
    test_c1()
    test_a3()
    test_b3()
    ok = sum(1 for r in RESULTS if r["ok"])
    write(TOOL / "tests" / "_phase3_result.json",
          json.dumps({"suite": "phase3", "passed": ok, "total": len(RESULTS),
                      "results": RESULTS}, ensure_ascii=False, indent=2))
    print(f"\n结果：{ok}/{len(RESULTS)} 断言通过")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
