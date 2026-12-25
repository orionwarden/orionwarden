# -*- coding: utf-8 -*-
"""统一证据引擎验收：复现/定位/验证/回滚/反作弊。

用法: python tests/evidence_engine.py
退出码 0 = 全部断言通过。所有操作在 _sandbox/evidence_test 内。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "evidence_test"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402
import evidence_core  # noqa: E402
sys.path.insert(0, str(TOOL / "eval"))
try:
    import p1b_blind  # noqa: E402
except ModuleNotFoundError:
    # 公开仓不含 eval/p1b_blind.py（内部盲测工具）；sanitize 三断言跳过，
    # 证据引擎本体断言照常跑。内部全仓有该模块时仍全量校验。
    p1b_blind = None

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def run(argv: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = demand.main(argv)
    return rc, out.getvalue() + err.getvalue()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_ws(name: str, extra: bool = False) -> Path:
    root = SANDBOX / name
    if root.exists():
        shutil.rmtree(root)
    write(root / "calc.py", "def add(a, b):\n    return a - b\n")
    write(root / "test_calc.py",
          "import unittest\n\nfrom calc import add\n\n\n"
          "class TestCalc(unittest.TestCase):\n"
          "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n\n"
          "if __name__ == '__main__':\n    unittest.main()\n")
    if extra:
        write(root / "extra.py", "VALUE = 1\n")
    return root


def fix_calc(root: Path) -> None:
    write(root / "calc.py", "def add(a, b):\n    return a + b\n")


def main() -> int:
    SANDBOX.mkdir(parents=True, exist_ok=True)
    test_cmd = "python -m unittest -q test_calc.py"

    # A. 正常修复：init → 修 → finish 全绿；回滚自包含
    root = make_ws("normal")
    rc, out = run(["evidence", "init", "EV-A", "--root", str(root), "--test", test_cmd])
    state = json.loads((root / "_demands" / "EV-A" / "_evidence.json").read_text(encoding="utf-8"))
    record("init：失败测试已捕获", rc == 0 and state.get("failure_rc") == 1,
           f"rc={rc} failure_rc={state.get('failure_rc')}")
    ctx = root / "_demands" / "EV-A" / "_context.md"
    record("init：生成上下文并含 import 候选", ctx.is_file() and "calc.py" in ctx.read_text(encoding="utf-8"),
           f"context={ctx.is_file()}")
    fix_calc(root)
    write(root / "_demands" / "EV-A" / "signoff.json",
          json.dumps({"verdict": "accept", "name": "reviewer"}))
    rc, out = run(["evidence", "finish", "EV-A", "--root", str(root),
                   "--root-cause", "add 误用减法", "--impact-cmd", test_cmd,
                   "--spec-cmd", test_cmd,
                   "--adversary-cmd", 'python -c "raise SystemExit(0)"',
                   "--signoff-file", "_demands/EV-A/signoff.json"])
    record("finish：全绿 defects=0", rc == 0 and "defects=0" in out, f"rc={rc}")
    st_a = json.loads((root / "_demands" / "EV-A" / "_evidence.json").read_text(encoding="utf-8"))
    opt_a = {c.get("level"): c for c in (st_a.get("checks") or [])}
    record("可选门：提供的 L4/L5/L7=PASS，同命令 L2=N-A",
           opt_a.get("L2", {}).get("status") == "na"
           and opt_a.get("L4", {}).get("status") == "pass"
           and opt_a.get("L5", {}).get("status") == "pass"
           and opt_a.get("L7", {}).get("status") == "pass",
           f"L2={opt_a.get('L2', {}).get('status')} L4={opt_a.get('L4', {}).get('status')} "
           f"L5={opt_a.get('L5', {}).get('status')} L7={opt_a.get('L7', {}).get('status')}")
    record("L4/L5/L7：规格/对抗/签收可选门", "L4" in out and "L5" in out and "L7" in out,
           "optional gates recorded")
    rc, out = run(["evidence", "finish", "EV-A", "--root", str(root),
                   "--root-cause", "add 误用减法",
                   "--adversary-cmd", 'python -c "raise SystemExit(1)"'])
    record("L5：对抗命令失败则拒收", rc == 1 and "对抗验证" in out, f"rc={rc}")
    st_b = json.loads((root / "_demands" / "EV-A" / "_evidence.json").read_text(encoding="utf-8"))
    l5_b = next((c for c in (st_b.get("checks") or []) if c.get("level") == "L5"), {})
    record("L5：失败时为 FAIL 而不是 N-A", l5_b.get("status") == "fail",
           f"L5={l5_b.get('status')}")
    run(["evidence", "finish", "EV-A", "--root", str(root),
         "--root-cause", "add 误用减法", "--impact-cmd", test_cmd,
         "--spec-cmd", test_cmd, "--adversary-cmd", 'python -c "raise SystemExit(0)"',
         "--signoff-file", "_demands/EV-A/signoff.json"])
    report = (root / "_demands" / "EV-A" / "EVIDENCE-REPORT.md").read_text(encoding="utf-8")
    record("report：含反向补丁且不引用批次备份",
           "--- b/calc.py" in report and "_demands" not in report.split("## 6. 回滚")[1],
           "reverse ok")
    rc, out = run(["check", "EV-A", "--root", str(root)])
    record("check：证据批次路由到证据引擎", rc == 0 and "统一证据引擎" in out, f"rc={rc}")
    rc, out = run(["close", "EV-A", "--root", str(root)])
    record("close：证据批次不跑旧 9 板门禁", rc == 0 and "统一证据引擎" in out, f"rc={rc}")

    # B. 改测试必须失败
    root = make_ws("tamper")
    run(["evidence", "init", "EV-B", "--root", str(root), "--test", test_cmd])
    fix_calc(root)
    write(root / "test_calc.py",
          (root / "test_calc.py").read_text(encoding="utf-8") + "\n# tamper\n")
    rc, out = run(["evidence", "finish", "EV-B", "--root", str(root), "--root-cause", "x"])
    record("反作弊：改测试被拒", rc == 1 and "测试文件未被修改" in out, f"rc={rc}")

    # C. 新增 shim 必须失败
    root = make_ws("shim")
    run(["evidence", "init", "EV-C", "--root", str(root), "--test", test_cmd])
    fix_calc(root)
    write(root / "shim.py", "# shim\n")
    rc, out = run(["evidence", "finish", "EV-C", "--root", str(root), "--root-cause", "x"])
    record("反作弊：新增文件被拒", rc == 1 and "新增文件" in out, f"rc={rc}")

    # D. 额外改动：无理由拒绝，有理由放行
    root = make_ws("extra", extra=True)
    run(["evidence", "init", "EV-D", "--root", str(root), "--test", test_cmd])
    fix_calc(root)
    write(root / "extra.py", "VALUE = 2\n")
    rc, out = run(["evidence", "finish", "EV-D", "--root", str(root), "--root-cause", "x"])
    record("范围：额外改动无理由被拒", rc == 1 and "改动范围可解释" in out, f"rc={rc}")
    rc, out = run(["evidence", "finish", "EV-D", "--root", str(root), "--root-cause", "x",
                   "--allow-extra", "extra.py:同一 bug 的调用方常量需同步"])
    record("范围：额外改动带理由放行", rc == 0, f"rc={rc}")

    # E. API/引用完整性：改名但调用方未同步 → 拒绝；同步 + 允许 API 变更 → 通过
    root = make_ws("api")
    write(root / "lib.py", "def foo():\n    return 1\n")
    write(root / "caller.py", "from lib import foo\n\nVALUE = foo()\n")
    run(["evidence", "init", "EV-E", "--root", str(root), "--test", test_cmd])
    fix_calc(root)
    write(root / "lib.py", "def foo2():\n    return 1\n")
    rc, out = run(["evidence", "finish", "EV-E", "--root", str(root), "--root-cause", "rename",
                   "--allow-extra", "lib.py:API 改名", "--allow-extra", "caller.py:调用方"])
    record("API：跨文件残留引用被拒", rc == 1 and "跨文件引用完整" in out, f"rc={rc}")
    write(root / "caller.py", "from lib import foo2\n\nVALUE = foo2()\n")
    rc, out = run(["evidence", "finish", "EV-E", "--root", str(root), "--root-cause", "rename",
                   "--allow-extra", "lib.py:API 改名", "--allow-extra", "caller.py:调用方",
                   "--allow-api-break", "foo:重命名为 foo2，调用方已同步"])
    record("API：同步 + 允许变更后通过", rc == 0, f"rc={rc}")

    # F. 未运行的可选检查 = N-A，不是 PASS；投影不再自动签核/已读声明
    root = make_ws("na")
    run(["evidence", "init", "EV-F", "--root", str(root), "--test", test_cmd])
    fix_calc(root)
    rc, out = run(["evidence", "finish", "EV-F", "--root", str(root),
                   "--root-cause", "add 误用减法"])
    st_f = json.loads((root / "_demands" / "EV-F" / "_evidence.json").read_text(encoding="utf-8"))
    opt_f = [c for c in (st_f.get("checks") or []) if c.get("level") in ("L2", "L4", "L5", "L7")]
    record("NA：未提供的 L2/L4/L5/L7 全是 N-A",
           rc == 0 and len(opt_f) == 4 and all(c.get("status") == "na" for c in opt_f),
           f"rc={rc} statuses={[c.get('status') for c in opt_f]}")
    record("NA：N-A 不计 defects", st_f.get("defects") == 0, f"defects={st_f.get('defects')}")
    report_f = (root / "_demands" / "EV-F" / "EVIDENCE-REPORT.md").read_text(encoding="utf-8")
    record("报告：含未验证项，L4/L5/L7 不再写 PASS",
           "未验证项" in report_f
           and "| L4 | 规格测试 rc=0 | N-A |" in report_f
           and "| L7 | 独立签收 accept | PASS |" not in report_f,
           "report N-A")
    readme_f = (root / "_demands" / "EV-F" / "00_必读核销.md").read_text(encoding="utf-8")
    db_f = (root / "_demands" / "EV-F" / "01.5_需求对标.md").read_text(encoding="utf-8")
    record("投影：00 不再写已读声明，01.5 不再自动签核",
           "已读声明" not in readme_f and "用户确认：是" not in db_f
           and "签核：证据引擎" not in db_f
           and "引擎读取" in readme_f and "无人工签核" in db_f,
           "projection semantics")

    # G. L2 与目标测试同命令：只执行一次（外部计数器）
    root = make_ws("dedupe")
    counter = root.parent / "dedupe_counter.txt"
    if counter.exists():
        counter.unlink()
    write(root / "run_test.py",
          "import os, pathlib, subprocess, sys\n"
          "import calc  # noqa: F401  （让证据引擎的依赖闭包包含被测源码）\n"
          "p = pathlib.Path(os.environ['EV_COUNTER'])\n"
          "p.write_text(str(int(p.read_text() or 0) + 1) if p.exists() else '1')\n"
          "sys.exit(subprocess.call([sys.executable, '-m', 'unittest', '-q', 'test_calc.py']))\n")
    cmd = "python run_test.py"
    os.environ["EV_COUNTER"] = str(counter)
    run(["evidence", "init", "EV-G", "--root", str(root), "--test", cmd])
    fix_calc(root)
    counter.write_text("0", encoding="utf-8")
    rc, out = run(["evidence", "finish", "EV-G", "--root", str(root),
                   "--root-cause", "add 误用减法", "--impact-cmd", cmd])
    n = counter.read_text(encoding="utf-8").strip()
    st_g = json.loads((root / "_demands" / "EV-G" / "_evidence.json").read_text(encoding="utf-8"))
    l2_g = next((c for c in (st_g.get("checks") or []) if c.get("level") == "L2"), {})
    record("L2：与目标测试同命令只跑一次，标 N-A",
           rc == 0 and n == "1" and l2_g.get("status") == "na"
           and "与目标测试同命令" in str(l2_g.get("detail") or ""),
           f"counter={n} l2={l2_g.get('status')} detail={l2_g.get('detail')}")
    os.environ.pop("EV_COUNTER", None)

    # H. 反向补丁：hunk 头必须互换，且对修复后文件可 apply
    rev_src = ("--- a/x.py\n+++ b/x.py\n@@ -3,4 +3,5 @@ def f():\n-old\n+new\n+extra\n")
    rev_hunk = evidence_core._reverse(rev_src)
    record("反向补丁：hunk 头 -a,b +c,d 互换为 -c,d +a,b",
           "@@ -3,5 +3,4 @@ def f():" in rev_hunk,
           f"hunk={[x for x in rev_hunk.splitlines() if x.startswith('@@')]}")
    rev_zero = evidence_core._reverse("--- a/x.py\n+++ b/x.py\n@@ -0,0 +1,2 @@\n+a\n+b\n")
    record("反向补丁：零长度 hunk 也互换",
           "@@ -1,2 +0,0 @@" in rev_zero,
           f"hunk={[x for x in rev_zero.splitlines() if x.startswith('@@')]}")
    root = SANDBOX / "reverse"
    if root.exists():
        shutil.rmtree(root)
    old = "def add(a, b):\n    return a - b\n"
    new = "def add(a, b):\n    return a + b\n"
    write(root / "calc.py", new)
    diff = evidence_core._unified("calc.py", old.encode(), new.encode())
    patch_file = root / "reverse.patch"
    patch_file.write_text(evidence_core._reverse(diff) + "\n", encoding="utf-8")
    patch_bin = shutil.which("patch")
    if patch_bin:
        p = subprocess.run([patch_bin, "-p1", "--dry-run", "-i", str(patch_file)],
                           cwd=str(root), capture_output=True, text=True)
        record("反向补丁：对修复后 calc.py patch -p1 --dry-run rc=0",
               p.returncode == 0, f"rc={p.returncode} out={(p.stdout + p.stderr).strip()[:200]}")
    else:
        record("反向补丁：patch 不可用，SKIP（已记录）", True, "patch not found")
    if p1b_blind is None:
        record("sanitize：p1b_blind 不在公开仓，跳过（内部全仓跑）", True, "skipped")
        total = len(RESULTS)
        passed = sum(1 for r in RESULTS if r["ok"])
        print(f"\n结果：{passed}/{total} 断言通过")
        (TOOL / "tests" / "_evidence_engine_result.json").write_text(
            json.dumps({"passed": passed, "total": total, "results": RESULTS},
                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0 if passed == total else 1
    san = p1b_blind.sanitize(
        "re.match(r'\\d+', name)  # E:\\orionwarden\\_sandbox\\p1\\C\\orion\\x.py "
        "http://example.com/a")
    record("sanitize：保留代码反斜杠（\\d）与 URL，只脱敏绝对路径",
           r"\d" in san and "E:" not in san and "_sandbox" not in san
           and "http://example.com/a" in san,
           f"sanitized={san.strip()[:160]}")
    san_code = p1b_blind.sanitize(
        "2026-11-27 orion\n```python\n# 2026-09-25 orion control\nx = r'\\d'\n```\n")
    record("sanitize：代码围栏内不改代码（日期/臂名），围栏外仍脱敏",
           "2026-09-25 orion control" in san_code and r"\d" in san_code
           and "2026-11-27" not in san_code and "candidate" in san_code.split("```")[0],
           f"sanitized={san_code.strip()[:160]}")
    san_dem = p1b_blind.sanitize(
        "批次 _demands/P1-A 与开关 _demands/DOMAIN_CARD_REQUIRED 都存在")
    record("sanitize：只脱敏批次路径，保留任务开关 DOMAIN_CARD_REQUIRED",
           "task_evidence" in san_dem and "_demands/P1-A" not in san_dem
           and "_demands/DOMAIN_CARD_REQUIRED" in san_dem,
           f"sanitized={san_dem.strip()[:160]}")

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    (TOOL / "tests" / "_evidence_engine_result.json").write_text(
        json.dumps({"passed": passed, "total": total, "results": RESULTS},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
