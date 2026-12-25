# -*- coding: utf-8 -*-
"""自我迭代（规则生命周期）验收夹具：证据采集 / 提案 / 误报标记 / level_change 应用。

用法: python tests/evolution.py [--keep]
退出码 0 = 全部断言通过。所有操作在 _sandbox/evolution 内；apply 用沙箱工具副本，
不改真实 gates/文档。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "evolution"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402
import evolution_core as evolution  # noqa: E402

RESULTS: list[dict] = []
RULE_BOARD = {"cl.vague": "06", "pr.source": "04", "pl.effect": "05",
              "bd.artifact": "02", "cl.verify_matches_state": "06"}


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = demand.main(argv)
    return rc, out.getvalue(), err.getvalue()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_batch(root: Path, name: str, rule: str | None, level: str,
               verify_pass: bool, events: list[dict] | None = None,
               lesson: str = "") -> Path:
    bd = root / "_demands" / name
    bd.mkdir(parents=True, exist_ok=True)
    gates = []
    if rule:
        gates.append({"board": RULE_BOARD.get(rule, "06"),
                      "findings": [{"rule": rule, "level": level, "message": "synthetic"}]})
    write(bd / "_gate_report.json", json.dumps({"gates": gates}, ensure_ascii=False))
    write(bd / "_verify_report.json", json.dumps({"all_pass": verify_pass}, ensure_ascii=False))
    if events:
        write(bd / "_events.jsonl", "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n")
    if lesson:
        write(bd / "07_经验回流.md", f"# 07\n\n## 本批教训\n\n- 现象：{lesson}\n  根因：synthetic\n"
                                     "  修正：`gates/06_close.json` 调 level\n  归属：board=06 rule=cl.vague\n")
    return bd


def make_corpus_batch(corpus: Path, name: str, row: str) -> Path:
    bd = corpus / "_demands" / name
    bd.mkdir(parents=True, exist_ok=True)
    write(bd / "05_方案与预验证.md",
          "# 05\n\n## 预测-实测对照表\n\n"
          "| 动作 | 预期可观测结果 | 验证命令 | 预期输出特征 | 实测结果 | 偏差判定 |\n"
          "|---|---|---|---|---|---|\n" + row + "\n")
    return bd


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    shutil.rmtree(SANDBOX, ignore_errors=True)
    root = SANDBOX / "root"
    root.mkdir(parents=True)
    # B1-B3：pr.source fail，无缺陷（应 demote）
    for i in (1, 2, 3):
        make_batch(root, f"B{i}", "pr.source", "fail", True,
                   lesson=("EX-20261125-01 先例未锚定" if i == 1 else ""))
    # B4-B5：pl.effect warn，verify 失败（应 promote）
    make_batch(root, "B4", "pl.effect", "warn", False)
    make_batch(root, "B5", "pl.effect", "warn", False, events=[
        {"event": "confirm", "payload": {}},
        {"event": "restate", "payload": {}},
        {"event": "brief", "payload": {}},
        {"event": "exec_started", "payload": {}},
    ])

    rc, out, err = run(["evolve", "--root", str(root), "--json"])
    summary = json.loads(out) if rc == 0 and out.strip().startswith("{") else {}
    proposals = (read_json(root / "_demands" / "_evolution" / "proposals.json", {}) or {}).get("proposals") or []
    by_rule = {p.get("rule"): p for p in proposals if p.get("status") == "pending"}
    record("evolve：样本 5 批 + 报告落盘",
           rc == 0 and summary.get("n_batches") == 5 and Path(summary.get("report", "")).is_file(),
           f"rc={rc} n={summary.get('n_batches')}")
    record("提案：pr.source 疑似过拦 → demote",
           by_rule.get("pr.source", {}).get("type") == "demote"
           and by_rule["pr.source"].get("to") == "warn",
           str(by_rule.get("pr.source")))
    record("提案：pl.effect 相关缺陷 → promote",
           by_rule.get("pl.effect", {}).get("type") == "promote"
           and by_rule["pl.effect"].get("to") == "fail",
           str(by_rule.get("pl.effect")))
    record("提案：builtin 零命中不生成退役（防噪音）",
           "bd.artifact" not in by_rule, f"rules={sorted(by_rule)}")
    record("健康：restate after confirm 计数",
           summary.get("health", {}).get("restate_after_confirm") == 1,
           str(summary.get("health")))
    record("07：EX ID 被采集",
           any("EX-20261125-01" in (x.get("ex_ids") or [])
               for x in summary.get("lessons") or []), "EX-20261125-01")

    rc, out, err = run(["evolve", "--root", str(root),
                        "--mark-fp", "pr.source", "--batch", "B1", "--reason", "synthetic FP"])
    reg = read_json(root / "_demands" / "_evolution" / "registry.json", {}) or {}
    entry = (reg.get("rules") or {}).get("pr.source") or {}
    record("mark-fp：误报计数 + incident",
           rc == 0 and int(entry.get("false_hits") or 0) == 1
           and bool(entry.get("incidents")), f"rc={rc} fp={entry.get('false_hits')}")

    # 把 bd.artifact 标成 evolved 后再跑：零命中 → 退役候选
    entry2 = (reg.get("rules") or {}).get("bd.artifact") or {}
    entry2["origin"] = "evolved"
    write(root / "_demands" / "_evolution" / "registry.json",
          json.dumps(reg, ensure_ascii=False, indent=2))
    run(["evolve", "--root", str(root), "--json"])
    proposals = (read_json(root / "_demands" / "_evolution" / "proposals.json", {}) or {}).get("proposals") or []
    rec = next((p for p in proposals if p.get("rule") == "bd.artifact"
                and p.get("type") == "retire_candidate"), None)
    record("提案：evolved 规则零命中 → retire 候选",
           bool(rec), str(rec and rec.get("id")))

    # apply：只允许 level_change；用沙箱工具副本，不动真实 gates/文档
    sandbox_tool = SANDBOX / "tool"
    shutil.copytree(TOOL / "gates", sandbox_tool / "gates")
    closure_src = TOOL / "V1.0-CLOSURE-CHECKLIST.md"
    if closure_src.is_file():
        shutil.copy2(closure_src, sandbox_tool / "V1.0-CLOSURE-CHECKLIST.md")
    else:
        # 公开仓无 CLOSURE 清单（内部文件）：按 gates 运行时计数生成等价矩阵桩，
        # apply 的矩阵同步逻辑照常被校验。
        specs = demand.load_gate_specs()
        rows = []
        for board in demand.STAGES:
            rules = (specs.get(board) or {}).get("rules") or {}
            nf = sum(1 for r in rules.values() if r.get("level") == "fail" and not r.get("evolved"))
            nw = sum(1 for r in rules.values() if r.get("level") == "warn" and not r.get("evolved"))
            rows.append(f"| {board} | 板块 | {nf} | {nw} |")
        write(sandbox_tool / "V1.0-CLOSURE-CHECKLIST.md",
              "# 矩阵桩（公开仓生成）\n\n" + "\n".join(rows) + "\n")
    shutil.copy2(TOOL / "ORIONWARDEN-ARCHITECTURE.md", sandbox_tool / "ORIONWARDEN-ARCHITECTURE.md")
    demote_id = (by_rule.get("pr.source") or {}).get("id")
    closure_before = (sandbox_tool / "V1.0-CLOSURE-CHECKLIST.md").read_text(encoding="utf-8")
    ok, msg = evolution.apply(root, sandbox_tool, demote_id)
    gate04 = read_json(sandbox_tool / "gates" / "04_precedent.json", {}) or {}
    level_after = ((gate04.get("rules") or {}).get("pr.source") or {}).get("level")
    closure_after = (sandbox_tool / "V1.0-CLOSURE-CHECKLIST.md").read_text(encoding="utf-8")
    row04_before = re.search(r"(?m)^\|\s*04\s*\|[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s*\|", closure_before)
    row04_after = re.search(r"(?m)^\|\s*04\s*\|[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s*\|", closure_after)
    record("apply：level_change 改 gates + 备份 + 矩阵同步",
           ok and level_after == "warn" and row04_before and row04_after
           and int(row04_after.group(1)) == int(row04_before.group(1)) - 1,
           f"ok={ok} level={level_after} row={row04_before.groups() if row04_before else '?'}→"
           f"{row04_after.groups() if row04_after else '?'}")
    ledger = root / "_demands" / "_evolution" / "ledger.jsonl"
    line = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1]) if ledger.is_file() else {}
    record("apply：迭代账本留档（prev/sha）",
           line.get("event") == "apply" and bool(line.get("prev")) and bool(line.get("sha")),
           f"event={line.get('event')}")

    ok2, msg2 = evolution.apply(root, sandbox_tool, (rec or {}).get("id") or "")
    record("apply：builtin 规则退役被拒（只能退役 evolved）",
           ok2 is False and "evolved" in msg2, msg2[:100])

    # ---- T3：真实语料候选 → 双向验证 → create_rule → detector → retire ----
    corpus = SANDBOX / "corpus"
    inc_row = ("| S1 执行 | 脚本跑通 | `python x.py` | 成功 | 相对路径找不到脚本 | "
               "偏差：相对路径失败 |")
    clean_row = ("| S1 执行 | 脚本跑通 | `python /abs/x.py` | 成功 | 用绝对路径成功 | 无偏差 |")
    for i in (1, 2, 3):
        make_corpus_batch(corpus, f"C{i}", inc_row)
    for i in (4, 5):
        make_corpus_batch(corpus, f"C{i}", clean_row)
    rc, out, err = run(["evolve", "--root", str(root), "--corpus-root", str(corpus),
                        "--since", "20", "--json"])
    summary2 = json.loads(out) if rc == 0 and out.strip().startswith("{") else {}
    proposals2 = (read_json(root / "_demands" / "_evolution" / "proposals.json", {}) or {}).get("proposals") or []
    create = next((p for p in proposals2
                   if p.get("type") == "create_rule"
                   and p.get("rule") == "pl.incident.cwd_path"), None)
    val = ((create or {}).get("evidence") or {}).get("validation") or {}
    record("真实语料：≥3 事故批 + ≥2 干净批 → create_rule pending",
           bool(create) and create.get("status") == "pending"
           and int(val.get("clean_hit_count") or 0) == 0
           and int(val.get("hit_count") or 0) >= 3,
           f"status={create and create.get('status')} val={val}")

    ok3, msg3 = evolution.apply(root, sandbox_tool, (create or {}).get("id") or "")
    gate05 = read_json(sandbox_tool / "gates" / "05_plan.json", {}) or {}
    cfg = ((gate05.get("rules") or {}).get("pl.incident.cwd_path") or {})
    record("apply：create_rule 写入 evolved detector（warn）",
           ok3 and cfg.get("evolved") is True and cfg.get("level") == "warn"
           and bool(cfg.get("detector")), f"ok={ok3} cfg={cfg}")

    dbatch = root / "_demands" / "D1"
    write(dbatch / "05_方案与预验证.md",
          "# 05\n\n## 预测-实测对照表\n\n"
          "| 动作 | 预期可观测结果 | 验证命令 | 预期输出特征 | 实测结果 | 偏差判定 |\n"
          "|---|---|---|---|---|---|\n" + inc_row + "\n")
    spec = {"rules": {"pl.incident.cwd_path": cfg}}
    findings = demand._detector_findings("05", dbatch, spec, set())
    record("evolved detector：命中 05 相对路径行",
           any(f.rule == "pl.incident.cwd_path" for f in findings),
           f"findings={[f.rule for f in findings]}")

    evolution.analyze(root, sandbox_tool, since=20)
    proposals3 = (read_json(root / "_demands" / "_evolution" / "proposals.json", {}) or {}).get("proposals") or []
    ret = next((p for p in proposals3
                if p.get("rule") == "pl.incident.cwd_path"
                and p.get("type") == "retire_candidate"), None)
    record("提案：evolved 规则零命中 → retire_candidate", bool(ret),
           str(ret and ret.get("id")))

    ok4, msg4 = evolution.apply(root, sandbox_tool, (ret or {}).get("id") or "")
    gate05b = read_json(sandbox_tool / "gates" / "05_plan.json", {}) or {}
    lvl = ((gate05b.get("rules") or {}).get("pl.incident.cwd_path") or {}).get("level")
    reg2 = read_json(root / "_demands" / "_evolution" / "registry.json", {}) or {}
    ent2 = ((reg2.get("rules") or {}).get("pl.incident.cwd_path") or {})
    record("apply：retire 改成 off/retired，规则保留",
           ok4 and lvl == "off" and ent2.get("state") == "retired"
           and "pl.incident.cwd_path" in (gate05b.get("rules") or {}),
           f"ok={ok4} level={lvl} state={ent2.get('state')}")

    # ---- 受保护规则：生成即拒 + apply 再拒（纵深防御） ----
    for n in (10, 11, 12):
        make_batch(root, f"B{n}", "cl.verify_matches_state", "fail", True)
    run(["evolve", "--root", str(root), "--mark-fp", "cl.verify_matches_state",
         "--batch", "B10", "--reason", "synthetic protected FP"])
    rc, out, err = run(["evolve", "--root", str(root), "--since", "20", "--json"])
    proposals4 = (read_json(root / "_demands" / "_evolution" / "proposals.json", {}) or {}).get("proposals") or []
    prot = next((p for p in proposals4 if p.get("rule") == "cl.verify_matches_state"), None)
    record("受保护规则：demote 提案被标记 rejected_protected",
           bool(prot) and prot.get("status") == "rejected_protected",
           f"status={prot and prot.get('status')}")

    if prot:
        prot["status"] = "pending"
        write(root / "_demands" / "_evolution" / "proposals.json",
              json.dumps({"schema": 1, "proposals": proposals4}, ensure_ascii=False, indent=2))
    ok5, msg5 = evolution.apply(root, sandbox_tool, (prot or {}).get("id") or "")
    record("apply：受保护规则降级被拒（纵深防御）",
           ok5 is False and "受保护" in msg5, msg5[:100])

    # ---- 真命中标记参与判定 ----
    rc, _, _ = run(["evolve", "--root", str(root), "--mark-tp", "pl.effect",
                    "--batch", "B4", "--reason", "synthetic TP"])
    reg3 = read_json(root / "_demands" / "_evolution" / "registry.json", {}) or {}
    ent3 = ((reg3.get("rules") or {}).get("pl.effect") or {})
    record("mark-tp：真命中计数 + incident",
           rc == 0 and int(ent3.get("true_hits") or 0) >= 1 and bool(ent3.get("incidents")),
           f"true_hits={ent3.get('true_hits')}")

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    if not keep:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
