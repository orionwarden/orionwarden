# -*- coding: utf-8 -*-
"""第 2 期回归：B4 统一轨迹 / A1 探针真跑 / D3 评测管线。

用法: python tests/phase2.py
退出码 0 = 全部断言通过。所有操作在 _sandbox/phase2 内。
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
SANDBOX = TOOL / "_sandbox" / "phase2"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "scripts"))
import corpus_core  # noqa: E402
import demand  # noqa: E402
import trajectory_core as traj  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def run_main(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = demand.main(argv)
    return rc, buf.getvalue()


def make_batch(root: Path, name: str, meta_extra: dict | None = None) -> Path:
    bd = root / "_demands" / name
    bd.mkdir(parents=True, exist_ok=True)
    meta = {"batch": name, "schema": 3, "boards": list(demand.STAGES),
            "features": [demand.DECODE_FEATURE]}
    if meta_extra:
        meta.update(meta_extra)
    write(bd / "_batch.json", json.dumps(meta, ensure_ascii=False))
    return bd


def test_b4() -> None:
    root = SANDBOX / "b4"
    bd = make_batch(root, "B-TRAJ")
    write_jsonl(bd / "_events.jsonl", [
        {"id": "E0001", "ts": "2026-12-25T10:00:00", "event": "init",
         "source": "cli", "payload": {}},
        {"id": "E0002", "ts": "2026-12-25T10:05:00", "event": "brief",
         "source": "cli", "payload": {}},
    ])
    write_jsonl(bd / "_hook_events.jsonl", [
        {"ts": "2026-12-25T10:02:00", "event": "PreToolUse", "tool": "Bash",
         "decision": "block", "reason": "stage-lock", "target": "rm x"},
        {"ts": "2026-12-25T10:09:00", "event": "Stop", "calls": 5},
    ])
    write_jsonl(bd / "_evidence_inbox.jsonl", [
        {"ts": "2026-12-25T10:03:00", "event": "PostToolUse", "tool": "Bash",
         "kind": "command", "target": "pytest", "exit_code": 1},
        {"ts": "2026-12-25T10:04:00", "event": "PostToolUse", "tool": "Read",
         "kind": "path", "target": "/home/roger/secret.py", "exit_code": 0},
    ])
    write_jsonl(bd / "_probes.jsonl", [
        {"ts": "2026-12-25T10:06:00", "id": "P1", "command": ["python", "-c", "pass"],
         "exit_code": 0, "duration_ms": 42, "output_sha256": "abc"},
    ])
    write_jsonl(root / "_demands" / "_gate_log.jsonl", [
        {"ts": "2026-12-25T10:07:00", "batch": "B-TRAJ", "stage": None,
         "exit_code": 0, "summary": {"pass": 8, "warn": 1, "fail": 0},
         "fail_rules": [], "warn_rules": ["pl.risk"]},
        {"ts": "2026-12-25T10:08:00", "batch": "OTHER", "stage": None,
         "exit_code": 0, "summary": {"pass": 8, "warn": 0, "fail": 0}},
    ])
    events, missing = traj.collect(bd, root)
    record("B4 归一：五源合并排序且 gate 按批次过滤",
           len(events) == 8 and not missing
           and [e["ts"] for e in events] == sorted(e["ts"] for e in events),
           f"n={len(events)} missing={missing}")
    kinds = {(e["source"], e["kind"]) for e in events}
    record("B4 归一：block/失败归 error，账本归 action",
           ("hook", "error") in kinds and ("evidence", "error") in kinds
           and ("ledger", "action") in kinds, f"{sorted(kinds)}")
    rendered = traj.render(events)
    record("B4 渲染：[ACTION]/[OBSERVATION]/[ERROR] 语法",
           "[ACTION]" in rendered and "[ERROR]" in rendered
           and "[OBSERVATION]" in rendered, "")
    long_ev = [dict(events[0], summary="x" * 900)]
    record("B4 渲染：超长截断显式标记",
           "渲染截断 400 字" in traj.render(long_ev), "")
    red = traj.redact_text("读 /home/roger/secret.py 与 C:\\Users\\roger\\a.txt，"
                           "key=sk-abcdefgh12345678，token: ghp_abcdefgh12345678")
    record("B4 脱敏：绝对路径与密钥样式抹除",
           "/home/roger" not in red and "C:\\Users" not in red
           and "sk-abcdefgh" not in red and "ghp_abcdefgh" not in red, red)
    # 缺源降级
    bd2 = make_batch(root, "B-EMPTY")
    ev2, miss2 = traj.collect(bd2, root)
    record("B4 缺源：优雅降级记录 missing 不造假",
           ev2 == [] and set(miss2) == {"ledger", "hook", "evidence", "probe", "gate"},
           f"missing={miss2}")
    # compare 差异检出
    result = traj.compare(events, ev2, "B-TRAJ", "B-EMPTY")
    record("B4 compare：计数/失败/门禁/探针差异检出",
           len(result["diffs"]) >= 5
           and any("探针[P1]" in d for d in result["diffs"])
           and any("门禁" in d for d in result["diffs"]),
           f"diffs={result['diffs']}")
    same = traj.compare(events, events, "A", "A2")
    record("B4 compare：相同轨迹无差异", same["diffs"] == [], "")
    # CLI export/compare
    rc, out = run_main(["trajectory", "export", "B-TRAJ", "--root", str(root),
                        "--redact"])
    exported = (bd / "_trajectory.jsonl").read_text(encoding="utf-8")
    record("B4 CLI：export 落盘且脱敏",
           rc == 0 and "/home/roger" not in exported
           and (bd / "_trajectory.md").is_file(), out.strip().splitlines()[0])
    rc, out = run_main(["trajectory", "compare", "B-TRAJ", "B-EMPTY",
                        "--root", str(root)])
    record("B4 CLI：compare 输出差异", rc == 0 and "≠" in out, "")
    # corpus 消费
    summary = corpus_core.trajectory_summary(bd)
    record("B4 corpus：轨迹摘要含计数与失败事件",
           summary.get("total") == 8 and len(summary.get("failures") or []) == 2,
           f"{summary.get('by_source')}")


def _probe_plan(cands: list[dict], budget: dict | None = None) -> dict:
    return {"budget": budget or {"max_candidates": 2,
                                  "max_steps_per_candidate": 2,
                                  "max_timeout_s": 10, "total_timeout_s": 30},
            "candidates": cands}


def test_a1() -> None:
    root = SANDBOX / "a1"
    pilot = TOOL / "eval" / "probe_pilot"
    for name in ("input.txt", "cand_a.py", "cand_b.py"):
        write(root / name, (pilot / name).read_text(encoding="utf-8"))
    # 默认关：未开启探针档拒绝，且标准档 check 无探针规则
    rc, _ = run_main(["init", "B-STD", "--root", str(root)])
    rc_run, out = run_main(["probe-run", "B-STD", "--root", str(root)])
    record("A1 默认关：未开启 probe-run 拒绝", rc == 0 and rc_run == 2
           and "未开启" in out, out.strip()[:60])
    bd_std = root / "_demands" / "B-STD"
    demand.set_check_context(bd_std, 3)
    findings = demand._check_probe_plan("", bd_std)
    record("A1 默认关：标准档无探针门禁 finding", findings == [], "")
    # 开启 + 试点全流程
    rc, _ = run_main(["init", "B-PROBE", "--root", str(root), "--probe"])
    bd = root / "_demands" / "B-PROBE"
    meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
    record("A1 init --probe 写元数据", rc == 0
           and meta.get("probe") == {"enabled": True}, f"{meta.get('probe')}")
    demand.set_check_context(bd)
    f_no_budget = demand._check_probe_plan("", bd)
    record("A1 门禁：开启无预算声明 WARN",
           [f.rule for f in f_no_budget] == ["pl.probe_budget"], "")
    plan = _probe_plan([
        {"name": "A", "prediction": "Counter 一次遍历，rc=0 且 out.txt 三行",
         "inputs": ["input.txt", "cand_a.py"],
         "steps": [{"argv": ["{python}", "cand_a.py"], "timeout_s": 10,
                    "expect_artifacts": ["out.txt"]}]},
        {"name": "B", "prediction": "逐词扫描，rc=0 且 out.txt 三行但更慢",
         "inputs": ["input.txt", "cand_b.py"],
         "steps": [{"argv": ["{python}", "cand_b.py"], "timeout_s": 10,
                    "expect_artifacts": ["out.txt"]}]},
    ])
    write(bd / "_probe_plan.json", json.dumps(plan, ensure_ascii=False))
    rc, out = run_main(["probe-run", "B-PROBE", "--root", str(root)])
    out_a = (bd / "_probe_runs" / "A" / "out.txt").read_text(encoding="utf-8")
    out_b = (bd / "_probe_runs" / "B" / "out.txt").read_text(encoding="utf-8")
    text05 = (bd / "05_方案与预验证.md").read_text(encoding="utf-8")
    record("A1 试点：两候选副本真跑产物一致",
           rc == 0 and out_a == out_b == "alpha=3\nbeta=2\ngamma=1\n", out[:80])
    record("A1 回填：05 实测段含两候选",
           "探针实测（自动回填）" in text05 and "| A |" in text05
           and "| B |" in text05, "")
    record("A1 隔离：项目根未被探针写产物",
           not (root / "out.txt").exists(), "")
    f_no_compose = demand._check_probe_plan("", bd)
    record("A1 门禁：跑完无 compose WARN",
           [f.rule for f in f_no_compose] == ["pl.probe_compose"], "")
    rc, _ = run_main(["probe-compose", "B-PROBE", "--root", str(root),
                      "--decision", "keep_base",
                      "--moment", "两候选产物一致且耗时同量级，维持原方案"])
    compose = json.loads((bd / "_probe_compose.json").read_text(encoding="utf-8"))
    record("A1 compose：KEEP_BASE 合法路径",
           rc == 0 and compose["decision"] == "keep_base"
           and demand._check_probe_plan("", bd) == [], "")
    # 轨迹对比两候选副本
    rc, out = run_main(["trajectory", "compare",
                        "_demands/B-PROBE/_probe_runs/A",
                        "_demands/B-PROBE/_probe_runs/B",
                        "--root", str(root)])
    record("A1+B4：候选副本轨迹可比", rc == 0 and "trajectory compare" in out, "")
    # 预算超限拒绝 + 留痕
    bad_budget = _probe_plan(plan["candidates"],
                             {"max_candidates": 1, "max_steps_per_candidate": 2,
                              "max_timeout_s": 10, "total_timeout_s": 30})
    write(bd / "_probe_plan.json", json.dumps(bad_budget, ensure_ascii=False))
    rc, out = run_main(["probe-run", "B-PROBE", "--root", str(root)])
    rejected = (bd / "_probe_runs" / "_rejected.jsonl").read_text(encoding="utf-8")
    record("A1 预算：候选数超预算拒绝并留痕",
           rc == 2 and "超预算" in out and "超预算" in rejected, "")
    over_cap = _probe_plan(plan["candidates"],
                           {"max_candidates": 99, "max_steps_per_candidate": 2,
                            "max_timeout_s": 10, "total_timeout_s": 30})
    errs = demand._probe_validate(over_cap, bd)
    record("A1 预算：声明超硬上限拒绝",
           any("硬上限" in e for e in errs), f"{errs}")
    # 副作用命令拒绝
    for label, argv in (
            ("删除命令", ["rm", "-rf", "x"]),
            ("网络命令", ["curl", "https://example.com/x"]),
            ("shell 解释器", ["bash", "-c", "echo hi"]),
            ("shell 元字符", ["python", "a.py;rm x"]),
            ("副本外绝对路径", ["python", "/etc/passwd"]),
            ("路径逃逸", ["python", "../evil.py"])):
        errs = demand._probe_argv_errors(argv, bd / "_probe_runs" / "A")
        record(f"A1 副作用静态检查拒绝：{label}", bool(errs), f"{errs}")
    ok_errs = demand._probe_argv_errors(
        ["{python}", "cand_a.py"], bd / "_probe_runs" / "A")
    record("A1 副作用静态检查放行：副本内相对路径", ok_errs == [], f"{ok_errs}")
    # 无预测拒绝
    no_pred = _probe_plan([dict(plan["candidates"][0], prediction=""),
                           plan["candidates"][1]])
    errs = demand._probe_validate(no_pred, bd)
    record("A1 预测先行：无预测候选拒绝",
           any("无预测" in e for e in errs), f"{errs}")


def test_d3() -> None:
    import eval_run
    record("D3 任务集：6 任务三领域齐全且 manifest 校验过",
           len(eval_run.load_tasks()) == 6
           and {t["domain"] for t in eval_run.load_tasks()}
           == {"code", "docs", "data"}
           and eval_run.verify_manifest() == [], "")
    root = SANDBOX / "d3"
    packs = root / "packs"
    rc = eval_run.main(["pack", "--out", str(packs)])
    pkg = packs / "full-orion" / "T01-code-fix"
    meta = json.loads((pkg / "_eval_meta.json").read_text(encoding="utf-8"))
    record("D3 pack：三臂任务包生成且标 eval",
           rc == 0 and meta.get("eval") is True
           and (packs / "no-orion" / "T06-data-json" / "需求.md").is_file()
           and not (packs / "no-orion" / "T01-code-fix" / "SKILL.md").exists()
           and (packs / "base-skill" / "T01-code-fix" / "SKILL.md").is_file(), "")
    # 假产物冒烟：full-orion 全对，no-orion 半对
    fake = {
        "T01-code-fix": {"calc.py": "scores=[80,90,100]\nprint(sum(scores)/len(scores))\n"},
        "T02-code-csv": {"summarize.py": "# x\n",
                         "summary.txt": "北京=12.0\n上海=20\n"},
        "T03-docs-meeting": {"meeting.md": "## 结论\n上线\n## 待办\n小李发版\n## 未决\n搜索慢\n"},
        "T04-docs-readme": {"README.md": "tool.py 把每行倒序输出\n"},
        "T05-data-clean": {"clean.csv": "name,email\n张三,a@example.com\n",
                           "report.txt": "清掉 2 行\n"},
        "T06-data-json": {"summary.json": '{"total": 3, "done": 2, "done_amount": 12.0}'},
    }
    for arm in eval_run.ARMS:
        for tid, files in fake.items():
            if arm == "no-orion" and tid in ("T03-docs-meeting", "T05-data-clean"):
                continue  # 裸臂缺两任务产物
            for name, text in files.items():
                write(packs / arm / tid / name, text)
    rc = eval_run.main(["collect", "--results", str(packs)])
    scores = json.loads((packs / "scores.json").read_text(encoding="utf-8"))
    full_avg = sum(t["score"] for t in
                   scores["arms"]["full-orion"].values()) / 6
    bare_avg = sum(t["score"] for t in
                   scores["arms"]["no-orion"].values()) / 6
    record("D3 collect：机器验收打分区分三臂",
           rc == 0 and full_avg == 1.0 and bare_avg < 1.0,
           f"full={full_avg} bare={bare_avg:.3f}")
    blind = root / "blind"
    rc = eval_run.main(["blind", "--results", str(packs),
                        "--out", str(blind), "--salt", "test"])
    blind_text = ""
    for p in blind.rglob("*"):
        if p.is_file():
            blind_text += p.read_text(encoding="utf-8", errors="replace")
    key = json.loads((root / "blind_key.json").read_text(encoding="utf-8"))
    record("D3 blind：材料匿名无臂信息，映射表在目录外",
           rc == 0 and "full-orion" not in blind_text
           and "no-orion" not in blind_text and len(key) == 18
           and "弃权" in blind_text, f"key={len(key)}")
    report = root / "report.md"
    rc = eval_run.main(["report", "--scores", str(packs / "scores.json"),
                        "--model", "fake-smoke", "--out", str(report)])
    text = report.read_text(encoding="utf-8")
    record("D3 report：带版本/模型/样本/置信且不引用外部数字",
           rc == 0 and "v1.0.0" in text and "fake-smoke" in text
           and "置信说明" in text and "不引用" in text
           and "11.5" not in text, "")
    # 隔离：eval 批次不进经验索引、不喂 corpus/evolve
    iso = SANDBOX / "d3-iso"
    bd_eval = make_batch(iso, "EVAL-T01", {"eval": True})
    write(bd_eval / "07_经验回流.md",
          "# 07\n\n## 本批教训\n\n- EX-20261225-01 现象：相对路径跑脚本失败 | 根因：cwd 不对 | 修正：用绝对路径 | 验证：重跑通过\n")
    bd_real = make_batch(iso, "B-REAL")
    write(bd_real / "07_经验回流.md",
          "# 07\n\n## 本批教训\n\n- EX-20261225-02 现象：相对路径跑脚本失败 | 根因：cwd 不对 | 修正：用绝对路径 | 验证：重跑通过\n")
    entries = demand.build_experience_index(iso)
    record("D3 隔离：eval 批次不进经验索引",
           [e["source_batch"] for e in entries] == ["B-REAL"],
           f"{[e['source_batch'] for e in entries]}")
    corpus = corpus_core.scan(iso)
    record("D3 隔离：eval 批次不进 corpus 语料",
           [b["batch"] for b in corpus["batches"]] == ["B-REAL"]
           and corpus["batches"][0].get("trajectory") is not None,
           f"{[b['batch'] for b in corpus['batches']]}")
    import evolution_core
    record("D3 隔离：evolve 批次清单排除 eval",
           [d.name for d in evolution_core._batch_dirs(iso)] == ["B-REAL"], "")


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    SANDBOX.mkdir(parents=True)
    test_b4()
    if "test_a1" in globals():
        test_a1()  # noqa: F821
    if "test_d3" in globals():
        test_d3()  # noqa: F821
    ok = sum(1 for r in RESULTS if r["ok"])
    write(TOOL / "tests" / "_phase2_result.json",
          json.dumps({"suite": "phase2", "passed": ok, "total": len(RESULTS),
                      "results": RESULTS}, ensure_ascii=False, indent=2))
    print(f"\n结果：{ok}/{len(RESULTS)} 断言通过")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
