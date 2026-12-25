# -*- coding: utf-8 -*-
"""LF-BORROW-001 回归：LoopForge 借鉴八项（全部冷路径，钩子零改动）。

用法: python tests/lf_borrow.py
退出码 0 = 全部断言通过。所有操作在 _sandbox/lf_borrow 内。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "lf_borrow"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402
import demand_borrow as borrow  # noqa: E402
import ledger_core as ledger  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def run_main(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            rc = demand.main(argv)
        except SystemExit as e:
            rc = int(e.code or 0)
    return rc, buf.getvalue()


def bd(root: Path, batch: str) -> Path:
    return root / "_demands" / batch


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    root.mkdir(parents=True)

    # R6 预设蓝本
    for preset, domain in (("bugfix", "code"), ("feature", "code"), ("docs", "docs")):
        rc, _ = run_main(["init", f"P-{preset.upper()}", "--root", str(root),
                          "--preset", preset])
        meta = json.loads((bd(root, f"P-{preset.upper()}") / "_batch.json")
                          .read_text(encoding="utf-8"))
        record(f"R6 preset {preset} 蓝本副本+领域",
               rc == 0 and (bd(root, f"P-{preset.upper()}") / "_preset.md").is_file()
               and meta.get("domain") == domain and meta.get("preset") == preset)
    rc, out = run_main(["init", "P-BAD", "--root", str(root), "--preset", "nope"])
    record("R6 非法 preset 拒绝", rc == 2 and "preset" in out)

    # R3 inbox 分组与依赖
    run_main(["init", "A-UNSIGNED", "--root", str(root)])
    run_main(["init", "B-DEP", "--root", str(root), "--depends", "A-UNSIGNED"])
    run_main(["init", "C-SIGNED", "--root", str(root)])
    (bd(root, "C-SIGNED") / "_confirmation.json").write_text("{}", encoding="utf-8")
    run_main(["init", "D-BRIEFED", "--root", str(root)])
    (bd(root, "D-BRIEFED") / "_confirmation.json").write_text("{}", encoding="utf-8")
    (bd(root, "D-BRIEFED") / "_brief_event.json").write_text("{}", encoding="utf-8")
    rows = {r["batch"]: r for r in borrow.inbox(root)}
    record("R3 inbox 待签核/阻塞/可开工/待验收",
           rows["A-UNSIGNED"]["category"] == "待签核"
           and rows["B-DEP"]["category"] == "阻塞"
           and rows["B-DEP"]["depends_open"] == ["A-UNSIGNED"]
           and rows["C-SIGNED"]["category"] == "可开工"
           and rows["D-BRIEFED"]["category"] == "待验收")
    rc, out = run_main(["inbox", "--root", str(root)])
    record("R3 inbox 命令输出分组", rc == 0 and "[待签核]" in out and "[阻塞]" in out)

    # R2 rework + stale
    run_main(["init", "RW-1", "--root", str(root)])
    ledger.append_event(bd(root, "RW-1"), "migrate", {"stage": "verified"},
                        tool_dir=TOOL, state_dir=SANDBOX / "state")
    (bd(root, "RW-1") / "_verify_report.json").write_text(
        json.dumps({"ts": "2020-01-01T00:00:00", "all_pass": True}), encoding="utf-8")
    rc, out = run_main(["rework", "RW-1", "--root", str(root),
                        "--to", "02", "--reason", "验收发现范围遗漏"])
    stale = borrow.stale_verify(bd(root, "RW-1"))
    record("R2 rework 留痕+stale 标记",
           rc == 0 and stale is not None and stale["to"] == "02"
           and (bd(root, "RW-1") / "_rework.jsonl").is_file())
    rc, out = run_main(["close", "RW-1", "--root", str(root), "--no-verify"])
    record("R2 stale 验收不进销账", "验收 stale" in out)
    (bd(root, "RW-1") / "_verify_report.json").write_text(
        json.dumps({"ts": "2999-01-01T00:00:00", "all_pass": True}), encoding="utf-8")
    record("R2 重跑 verify 后 stale 解除", borrow.stale_verify(bd(root, "RW-1")) is None)
    rc, _ = run_main(["rework", "RW-1", "--root", str(root),
                      "--to", "99", "--reason", "非法目标板测试"])
    record("R2 非法目标板拒绝", rc == 2)

    # R5 成本口径
    table = borrow.PRICE_TABLE
    acct = borrow.cost_accounting([
        {"model": "example-large", "input_tokens": 1_000_000,
         "output_tokens": 100_000, "reported_cost_usd": 9.9},
        {"model": "example-small", "input_tokens": 1_000_000,
         "output_tokens": 0, "reported_cost_usd": 0},
        {"model": "unknown-model", "input_tokens": 500},
    ], table)
    record("R5 上报优先+占位0估算+覆盖率",
           acct["reported_usd"] == 9.9 and acct["estimated_usd"] == 0.25
           and acct["coverage_pct"] == 66.7 and len(acct["unknown"]) == 1)
    acct2 = borrow.cost_accounting([{"model": "unknown-model", "input_tokens": 5}], table)
    record("R5 未知≠免费（total=None）",
           acct2["total_usd"] is None and acct2["coverage_pct"] == 0.0)
    record("R5 价表版本与核价日期", bool(acct["price_table_version"])
           and bool(acct["price_checked_at"]))

    # R7 指纹/锁/未推送
    fp = borrow.config_fingerprint()
    (bd(root, "C-SIGNED") / "_brief_event.json").write_text(
        json.dumps({"config_fingerprint": "deadbeefdeadbeef"}), encoding="utf-8")
    rc, out = run_main(["check", "C-SIGNED", "--root", str(root)])
    record("R7 配置指纹漂移 WARN", "配置指纹漂移" in out and fp != "deadbeefdeadbeef")
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        record("R7 非 git 仓未推送检查如实标注",
               borrow.git_unpushed(Path(_td))["git"] is False)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys,time; sys.path.insert(0, sys.argv[1]);"
         "import ledger_core as l; from pathlib import Path;"
         "ctx=l.batch_lock(Path(sys.argv[2]), timeout=5); ctx.__enter__();"
         "print('locked', flush=True); time.sleep(8)",
         str(TOOL), str(bd(root, "A-UNSIGNED"))],
        stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert holder.stdout is not None
        holder.stdout.readline()
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, str(TOOL / "demand.py"), "check", "A-UNSIGNED",
             "--root", str(root)], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30)
        record("R7 批次锁互斥（他进程持锁时拒绝）",
               proc.returncode == 2 and "批次锁冲突" in (proc.stdout + proc.stderr),
               f"elapsed={time.perf_counter() - t0:.1f}s")
    finally:
        holder.kill()
        holder.wait(timeout=10)

    # R8 路由与 join
    routing = borrow.parse_routing("## 条件跳板\n- 标签: docs 跳过: 02, 03, 06\n",
                                   "汇合判据: min_one_success", "docs")
    record("R8 条件跳板只跳非核心板",
           routing["skip_boards"] == ["03"] and routing["join"] == "min_one_success")
    record("R8 join 判据语义",
           borrow.join_ok([True, None], "min_one_success")
           and not borrow.join_ok([True, None], "all_success")
           and not borrow.join_ok([False, True], "min_one_success")
           and borrow.join_ok([True, True], "all_success"))
    run_main(["init", "J-1", "--root", str(root)])
    (bd(root, "J-1") / "02_拆解.md").write_text(
        "# 02\n\n交付形态: CLI\n", encoding="utf-8")
    (bd(root, "J-1") / "_verify.json").write_text(json.dumps({
        "join": "min_one_success",
        "checks": [{"name": "skipped-one", "cmd": "python -c pass", "skip": True},
                   {"name": "real", "cmd": f"{Path(sys.executable).name} -c \"pass\"",
                    "expect_rc": 0}],
    }), encoding="utf-8")
    rep = demand._verify_run(root, bd(root, "J-1"))
    record("R8 verify join=min_one_success 跳过不算失败",
           rep["all_pass"] is True and rep["join"] == "min_one_success",
           f"reason={rep.get('reason')}")

    # R1 demo 闭环 / R4 验收页 / 钩子零改动
    proc = subprocess.run(
        [sys.executable, str(TOOL / "scripts" / "quickstart.py"),
         "--demo", "--cleanup"], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60)
    record("R1 demo 闭环不代签",
           proc.returncode == 0 and "等待审批" in proc.stdout
           and "artifact_sha256=" in proc.stdout
           and "confirmation_written=False" in proc.stdout)
    val = (TOOL / "docs" / "validation.md").read_text(encoding="utf-8")
    record("R4 公开验收页矩阵/边界/未跑声明",
           "验收矩阵" in val and "已知边界" in val and "未跑" in val)
    hook_text = "".join(p.read_text(encoding="utf-8", errors="replace")
                        for p in (TOOL / "hooks").glob("*.py"))
    record("钩子零改动（不导入 demand_borrow）", "demand_borrow" not in hook_text)

    ok = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{ok}/{len(RESULTS)} 断言通过")
    (TOOL / "tests" / "_lf_borrow_result.json").write_text(json.dumps(
        {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "ok": ok,
         "total": len(RESULTS), "results": RESULTS},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
