# -*- coding: utf-8 -*-
"""第 1 期回归：B2 规则 scope / B1 经验库 / E3 成本与数据治理。

用法: python tests/phase1.py
退出码 0 = 全部断言通过。所有操作在 _sandbox/phase1 内。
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
SANDBOX = TOOL / "_sandbox" / "phase1"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import corpus_core  # noqa: E402
import demand  # noqa: E402
import evolution_core as evolution  # noqa: E402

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
        rc = demand.main(argv)
    return rc, buf.getvalue()


def make_batch(root: Path, name: str, domain: str = "") -> Path:
    bd = root / "_demands" / name
    bd.mkdir(parents=True, exist_ok=True)
    meta = {"batch": name, "schema": 3, "boards": list(demand.STAGES),
            "features": [demand.DECODE_FEATURE]}
    if domain:
        meta["domain"] = domain
    write(bd / "_batch.json", json.dumps(meta, ensure_ascii=False))
    return bd


def test_b2() -> None:
    root = SANDBOX / "b2"
    spec = {"board": "05", "file": "05_方案与预验证.md", "title": "方案", "rules": {
        "pl.risk": {"level": "warn", "desc": "风险", "scope": "domain:code"},
        "pl.impact": {"level": "warn", "desc": "影响面"},
        "pl.exec_order": {"level": "fail", "desc": "受保护", "scope": "domain:code"},
        "pl.incident.x": {"level": "warn", "desc": "evolved", "evolved": True,
                          "scope": "domain:docs",
                          "detector": {"type": "keyword", "file": "05_方案与预验证.md",
                                       "keywords": ["相对路径"], "absent": []}},
    }}
    body = "# 05\n\n## 方案\n\n用相对路径跑脚本完成全部工作并记录结果。\n"
    # 异领域：domain 规则 skipped 且可见，global 规则照常
    bd_docs = make_batch(root, "B-DOCS", "docs")
    write(bd_docs / "05_方案与预验证.md", body)
    g = demand.eval_gate("05", bd_docs, root, spec)
    skipped = {s["rule"] for s in g.skipped}
    record("B2 scope：异领域 domain 规则记 skipped 可见",
           "pl.risk" in skipped and g.to_dict()["skipped"], f"skipped={sorted(skipped)}")
    record("B2 scope：同领域 evolved detector 生效",
           any(f.rule == "pl.incident.x" for f in g.findings),
           f"findings={[f.rule for f in g.findings]}")
    record("B2 scope：受保护规则忽略 domain scope（不进 skipped）",
           "pl.exec_order" not in skipped, f"skipped={sorted(skipped)}")
    # 同领域：pl.risk 生效（缺风险等级区 → warn finding），detector 异领域 skipped
    bd_code = make_batch(root, "B-CODE", "code")
    write(bd_code / "05_方案与预验证.md", body)
    g2 = demand.eval_gate("05", bd_code, root, spec)
    record("B2 scope：同领域 domain 规则生效",
           any(f.rule == "pl.risk" for f in g2.findings)
           and "pl.risk" not in {s["rule"] for s in g2.skipped},
           f"findings={[f.rule for f in g2.findings]}")
    record("B2 scope：异领域 detector 记 skipped 不静默",
           "pl.incident.x" in {s["rule"] for s in g2.skipped}
           and not any(f.rule == "pl.incident.x" for f in g2.findings), "")
    # 旧批次无 domain：domain 规则 skipped，global 照常
    bd_old = make_batch(root, "B-OLD")
    write(bd_old / "05_方案与预验证.md", body)
    g3 = demand.eval_gate("05", bd_old, root, spec)
    record("B2 scope：旧批次无 domain 时 domain 规则 skipped",
           {"pl.risk", "pl.incident.x"} <= {s["rule"] for s in g3.skipped}, "")
    record("B2 scope：非法 scope 值按 global 不放宽",
           demand._rule_scope("pl.risk", {"scope": "domain:"}) == "global"
           and demand._rule_scope("pl.risk", {"scope": "weird"}) == "global"
           and demand._rule_scope("db.signature", {"scope": "domain:code"}) == "global", "")

    # init --domain 落元数据；非法 domain 拒绝
    rc, _ = run_main(["init", "B-INIT", "--root", str(root), "--domain", "code"])
    meta = json.loads((root / "_demands" / "B-INIT" / "_batch.json").read_text(encoding="utf-8"))
    record("B2 init：--domain 写入批次元数据", rc == 0 and meta.get("domain") == "code",
           f"rc={rc} domain={meta.get('domain')}")
    rc_bad, _ = run_main(["init", "B-BAD", "--root", str(root), "--domain", "a:b"])
    record("B2 init：非法 domain 拒绝", rc_bad == 2, f"rc={rc_bad}")

    # corpus 模板数据文件：与内置一致 + 损坏降级
    record("B2 corpus：数据文件模板与内置行为一致",
           corpus_core.candidate_rules() == corpus_core.CANDIDATE_RULES
           and corpus_core.categories() == list(corpus_core.CATEGORIES), "")
    bad = SANDBOX / "bad_templates.json"
    write(bad, "{not json")
    record("B2 corpus：模板文件损坏降级回内置",
           corpus_core.candidate_rules(bad) == corpus_core.CANDIDATE_RULES
           and corpus_core.categories(bad) == list(corpus_core.CATEGORIES), "")
    custom = SANDBOX / "custom_templates.json"
    write(custom, json.dumps({
        "categories": [{"name": "x", "keywords": ["甲"], "absent": []}],
        "candidate_rules": {"x": {"rule": "pl.incident.x", "board": "05",
                                  "file": "05_方案与预验证.md", "type": "keyword",
                                  "keywords": ["甲"], "absent": [], "desc": "d",
                                  "scope": "domain:code"}}}))
    record("B2 corpus：自定义模板可扩展且带 scope",
           corpus_core.candidate_rules(custom)["x"]["scope"] == "domain:code", "")

    # evolve 提案 scope 透传 + 受保护拒绝留痕
    p = evolution._proposal("pl.risk", {"board": "05", "scope": "domain:code",
                                        "fail_batches": [], "warn_batches": ["A", "B"],
                                        "defect_batches": ["A", "B"], "last_seen": "B"},
                            "promote", "warn", "fail", "r")
    record("B2 evolve：提案带 scope", p.get("scope") == "domain:code", str(p.get("scope")))
    evo_root = SANDBOX / "evo"
    evo = evo_root / "_demands" / "_evolution"
    write(evo / "proposals.json", json.dumps({"schema": 1, "proposals": [
        {"id": "EV-TEST-01", "type": "promote", "rule": "db.signature",
         "board": "01.5", "from": "fail", "to": "fail",
         "scope": "domain:code", "status": "pending"}]}, ensure_ascii=False))
    ok, msg = evolution.apply(evo_root, TOOL, "EV-TEST-01")
    ledger = (evo / "ledger.jsonl").read_text(encoding="utf-8") if (evo / "ledger.jsonl").is_file() else ""
    record("B2 evolve：受保护规则 domain scope 拒绝并留痕",
           not ok and "scope_rejected" in ledger, msg)


LESSON = """# 07 经验回流

## 本批教训

- {ex} | cue：{cue} | lesson：{lesson} | evidence：{batch} 06 实测 | confidence：{conf} | 领域：{domain} | 现象：{phen} | 根因：{cause} | 修正：demand.py check 校验 | 归属：board=06 rule=cl.vague | 归因：confounded

## 下批承诺

- {ex}：下批引用
"""


def lesson_batch(root: Path, name: str, domain: str, ex: str, cue: str,
                 lesson: str, conf: str = "中", phen: str = "相对路径找不到脚本导致失败",
                 cause: str = "命令依赖 cwd") -> Path:
    bd = make_batch(root, name, domain)
    write(bd / "07_经验回流.md", LESSON.format(
        ex=ex, cue=cue, lesson=lesson, batch=name, conf=conf,
        domain=domain, phen=phen, cause=cause))
    return bd


def test_b1() -> None:
    root = SANDBOX / "b1"
    lesson_batch(root, "L-CODE-1", "code", "EX-20261220-01",
                 "跑脚本命令时", "验证命令一律用绝对路径")
    lesson_batch(root, "L-DOCS-1", "docs", "EX-20261220-02",
                 "写发布说明时", "文档先写结论再写细节",
                 phen="发布说明埋没关键变更读者找不到", cause="结构倒置")
    for i in range(3, 9):  # 再补 6 条 code 经验验注入上限
        lesson_batch(root, f"L-CODE-{i}", "code", f"EX-20261220-{i:02d}",
                     f"场景{i}触发时", f"code 经验第{i}条结论")
    entries = demand.build_experience_index(root)
    idx = json.loads((root / "_demands" / "_experience" / "INDEX.json")
                     .read_text(encoding="utf-8"))
    record("B1 索引：多批次 07 全文建索引含五字段与配置快照",
           len(entries) == 8 and len(idx["entries"]) == 8
           and entries[0]["cue"] and entries[0]["lesson"]
           and entries[0]["config_snapshot"]["gates_fail"] > 0
           and (root / "_demands" / "_experience" / "INDEX.md").is_file(),
           f"entries={len(entries)}")
    hits = demand.retrieve_experience(root, "code", "新批次")
    record("B1 检索：领域命中且上限 5 条",
           len(hits) == 5 and all("code" in e["domains"] for e in hits),
           f"hits={[e['ex_id'] for e in hits]}")
    record("B1 检索：无命中返回空（不注入空段）",
           demand.retrieve_experience(root, "data", "无关标题xyz") == [], "")
    kw = demand.retrieve_experience(root, "", "发布说明怎么写")
    record("B1 检索：cue 关键词命中跨领域条目",
           any(e["ex_id"] == "EX-20261220-02" for e in kw),
           f"kw={[e['ex_id'] for e in kw]}")

    # init 注入：同领域注入 00 且带 EX ID；无领域无命中不注入
    rc, out = run_main(["init", "L-NEW", "--root", str(root), "--domain", "code",
                        "--title", "新代码批次"])
    t00 = (root / "_demands" / "L-NEW" / "00_必读核销.md").read_text(encoding="utf-8")
    meta = json.loads((root / "_demands" / "L-NEW" / "_batch.json").read_text(encoding="utf-8"))
    record("B1 注入：init 把命中经验注入 00 并登记元数据",
           rc == 0 and "上批经验" in t00 and "EX-20261220-" in t00
           and len(meta.get("experience_injected") or []) == 5, f"rc={rc}")
    rc2, _ = run_main(["init", "L-NONE", "--root", str(root), "--domain", "data",
                       "--title", "无关xyz"])
    t00b = (root / "_demands" / "L-NONE" / "00_必读核销.md").read_text(encoding="utf-8")
    record("B1 注入：无命中不留空段", rc2 == 0 and "上批经验" not in t00b, "")

    # 治理标记：retired 后检索跳过
    rc3, _ = run_main(["experience", "mark", "EX-20261220-01", "--root", str(root),
                       "--state", "retired", "--reason", "已过时"])
    hits2 = demand.retrieve_experience(root, "code", "新批次")
    record("B1 治理：retired 条目检索跳过",
           rc3 == 0 and all(e["ex_id"] != "EX-20261220-01" for e in hits2), "")

    # check_jingyan 五字段：新 feature 缺字段 WARN，旧批次不追溯
    bd_new = make_batch(root, "L-CHECK", "code")
    meta_new = json.loads((bd_new / "_batch.json").read_text(encoding="utf-8"))
    meta_new["features"] = [demand.DECODE_FEATURE, demand.EXPERIENCE_FEATURE]
    write(bd_new / "_batch.json", json.dumps(meta_new, ensure_ascii=False))
    old_style = ("# 07\n\n## 本批教训\n\n- 现象：脚本失败找不到文件 | 根因：相对路径 "
                 "| 修正：demand.py check | 归属：board=06 rule=cl.vague\n\n"
                 "## 下批承诺\n\n- EX-20261221-01：\n")
    demand._CURRENT_BATCH, demand._CURRENT_SCHEMA = bd_new, 3
    rules_new = [f.rule for f in demand.check_jingyan(old_style, root)]
    bd_old = make_batch(root, "L-CHECK-OLD", "code")
    demand._CURRENT_BATCH = bd_old
    rules_old = [f.rule for f in demand.check_jingyan(old_style, root)]
    record("B1 校验：新批次缺五字段 WARN",
           rules_new.count("ex.entry_fields") >= 1, f"rules={rules_new}")
    record("B1 校验：旧批次不追溯五字段",
           "ex.entry_fields" not in rules_old, f"rules={rules_old}")
    bad_conf = LESSON.format(ex="EX-20261221-02", cue="场景", lesson="结论",
                             batch="L-CHECK", conf="很高", domain="code",
                             phen="现象足够长的问题描述", cause="根因")
    demand._CURRENT_BATCH = bd_new
    msgs = [f.message for f in demand.check_jingyan(bad_conf, root)
            if f.rule == "ex.entry_fields"]
    record("B1 校验：confidence 非法值 WARN",
           any("confidence" in m for m in msgs), f"msgs={msgs}")

    # ex.relevance：引用异领域经验 WARN；同领域不报；无索引不误报
    demand.build_experience_index(root)
    bd_rel = make_batch(root, "L-REL", "code")
    write(bd_rel / "00_必读核销.md", "# 00\n\n引用 EX-20261220-02 凑数。\n")
    write(bd_rel / "07_经验回流.md", LESSON.format(
        ex="EX-20261221-03", cue="跑命令时", lesson="用绝对路径", batch="L-REL",
        conf="中", domain="code", phen="相对路径失败现象描述", cause="cwd"))
    demand._CURRENT_BATCH, demand._CURRENT_SCHEMA = bd_rel, 3
    text07 = (bd_rel / "07_经验回流.md").read_text(encoding="utf-8")
    rules_rel = [f.rule for f in demand.check_jingyan(text07, root)]
    record("B1 相关性：引用异领域经验触发 ex.relevance",
           "ex.relevance" in rules_rel, f"rules={rules_rel}")
    write(bd_rel / "00_必读核销.md", "# 00\n\n引用 EX-20261220-03 相关经验。\n")
    rules_ok = [f.rule for f in demand.check_jingyan(text07, root)]
    record("B1 相关性：同领域引用不报", "ex.relevance" not in rules_ok,
           f"rules={rules_ok}")

    # corpus 教训正文
    lessons = corpus_core.extract_lessons(root / "_demands" / "L-CODE-1", "external")
    record("B1 corpus：提取教训正文与五字段（不再只取 ID）",
           bool(lessons) and lessons[0]["lesson"] == "验证命令一律用绝对路径"
           and lessons[0]["cue"] and lessons[0]["ex_ids"] == ["EX-20261220-01"],
           f"lessons={lessons[:1]}")


def test_e3() -> None:
    root = SANDBOX / "e3"
    # pl.cost 正反例
    demand._CURRENT_SCHEMA = 2
    head = ("## 候选方案对比\n\n| 方案 | 核心思路 | 预期效果 | 成本/风险 | 判定 | 理由 |\n"
            "|---|---|---|---|---|---|\n")
    vague = head + ("| A | 增量同步建索引 | 耗时减半 | 成本低；风险小 | 选 | 证据完整可回滚 |\n"
                    "| B | 全量重写换引擎 | 上限更高 | 约3轮迭代 | 否 | 本批范围外 |\n")
    rules_vague = [f.rule for f in demand._check_compare_v2(vague, None)]
    record("E3 成本列：纯形容词触发 pl.cost、量级行不触发",
           rules_vague.count("pl.cost") == 1, f"rules={rules_vague}")
    quantified = head + ("| A | 增量同步建索引 | 耗时减半 | 约2小时，1轮 | 选 | 证据完整可回滚 |\n"
                         "| B | 全量重写换引擎 | 上限更高 | $5 与 50k token | 否 | 本批范围外 |\n")
    rules_q = [f.rule for f in demand._check_compare_v2(quantified, None)]
    record("E3 成本列：时长/轮次/金额量级不触发 pl.cost",
           "pl.cost" not in rules_q, f"rules={rules_q}")

    # 成本汇总 + 预算对表
    bd = make_batch(root, "C-1", "code")
    write(bd / "_probes.jsonl",
          json.dumps({"id": "P1", "duration_ms": 120}) + "\n"
          + json.dumps({"id": "P2", "duration_ms": 80}) + "\n")
    write(bd / "_verify_report.json", json.dumps(
        {"all_pass": True, "checks": [{"name": "t", "duration_ms": 50}]}))
    write(root / "_demands" / "_gate_log.jsonl",
          json.dumps({"batch": "C-1", "duration_ms": 30}) + "\n"
          + json.dumps({"batch": "OTHER", "duration_ms": 999}) + "\n")
    cost = demand._cost_summary(root, bd)
    record("E3 成本汇总：probe/verify/门禁耗时正确且缺口显式",
           cost["probes"] == {"count": 2, "duration_ms": 200}
           and cost["verify"]["duration_ms"] == 50
           and cost["gate_checks"] == {"count": 1, "duration_ms": 30}
           and any("hook" in g for g in cost["gaps"]), f"cost={cost}")
    bt = demand._budget_table(bd)
    record("E3 预算对表：无 ledger 时缺失事件全列出",
           bt["missing"] == bt["expected"] and bt["duplicated"] == [], f"bt={bt}")

    # brief 预检缺项提示（不阻塞）
    pre = demand._brief_preflight(bd, root, "## 方案\n\n成本低。\n")
    by_name = {i["name"]: i["ok"] for i in pre}
    record("E3 预检：judge/verify/预算缺项显式标记",
           by_name == {"judge 配置": False, "verify checks": False,
                       "成本预算声明": False}, f"pre={pre}")
    write(bd / "_judge.json", json.dumps({"cmd": "judge-adapter"}))
    write(bd / "_verify.json", json.dumps({"checks": [{"cmd": "python -V"}]}))
    pre2 = demand._brief_preflight(bd, root, "预算约2小时。\n")
    record("E3 预检：配置齐全时全过",
           all(i["ok"] for i in pre2), f"pre={pre2}")

    # 截断与轮转
    big = "头" * 30000 + "尾" * 30000
    stored, truncated = demand._truncate_output(big)
    record("E3 截断：超上限头尾保留并标记",
           truncated and len(stored) < len(big)
           and stored.startswith("头") and stored.endswith("尾")
           and "截断" in stored, f"len={len(stored)}")
    small, trunc_small = demand._truncate_output("短输出")
    record("E3 截断：未超上限原样保留", not trunc_small and small == "短输出", "")
    log = root / "rot.jsonl"
    write(log, "x" * (demand.JSONL_ROTATE_BYTES + 10))
    demand._append_jsonl_rotating(log, '{"a":1}')
    record("E3 轮转：超上限轮转为 .1 且新行落盘",
           (root / "rot.jsonl.1").is_file()
           and log.read_text(encoding="utf-8").strip() == '{"a":1}', "")

    # probe 落盘截断（真实命令输出超上限）
    run_main(["init", "C-PROBE", "--root", str(root), "--domain", "code"])
    bd2 = root / "_demands" / "C-PROBE"
    rc, _out = run_main(["probe", "C-PROBE", "--root", str(root), "--id", "BIG",
                         "--", sys.executable, "-c", "print('x'*60000)"])
    rows = [json.loads(x) for x in (bd2 / "_probes.jsonl")
            .read_text(encoding="utf-8").splitlines() if x.strip()]
    record("E3 probe：大输出落盘截断且原长/sha 留痕",
           rc == 0 and rows and rows[0]["truncated"]
           and rows[0]["stdout_chars"] > 60000
           and len(rows[0]["stdout"]) < rows[0]["stdout_chars"]
           and rows[0]["output_sha256"], f"rc={rc}")


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    SANDBOX.mkdir(parents=True)
    test_b2()
    test_b1()
    test_e3()
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{len(RESULTS)} 断言通过")
    out = TOOL / "tests" / "_phase1_result.json"
    out.write_text(json.dumps({"passed": passed, "total": len(RESULTS),
                               "results": RESULTS}, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
