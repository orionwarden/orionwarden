# -*- coding: utf-8 -*-
"""第 0 期门禁回归：stage07 / 候选多样性 / judge 材料隔离与独立性 / 产物自证绊线。

用法: python tests/phase0_gates.py
退出码 0 = 全部断言通过。所有操作在 _sandbox/phase0 内。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "phase0"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


COMPARE_HEAD = """## 候选方案对比

| 方案 | 核心思路 | 预期效果 | 成本/风险 | 判定 | 理由 |
|---|---|---|---|---|---|
"""


def compare_text(row_a: str, row_b: str) -> str:
    return COMPARE_HEAD + row_a + "\n" + row_b + "\n"


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    SANDBOX.mkdir(parents=True)

    # 1. _norm_stage 07 回归（E2：此前映射表缺 07，check --stage 07 直接报错）
    record("stage：07/7 映射到 07 板",
           demand._norm_stage("07") == "07" and demand._norm_stage("7") == "07",
           f"07→{demand._norm_stage('07')} 7→{demand._norm_stage('7')}")
    record("stage：既有映射不回退、非法值仍拒绝",
           demand._norm_stage("01.5") == "01.5" and demand._norm_stage("08") is None
           and demand._norm_stage(None) is None, "")

    # 2. A2 候选多样性：高相似警告、低相似不警告
    demand._CURRENT_SCHEMA = 2
    core = "增量同步；先建索引；再跑校验；失败回滚；记录日志；通知用户；保留备份；限制并发；超时重试；输出报告"
    high = compare_text(
        f"| A | {core} | 耗时减半；错误率下降 | 成本低；风险小 | 选 | 证据最完整且可回滚 |",
        f"| B | {core}；额外加一步 | 耗时减半；错误率下降 | 成本低；风险小 | 否 | 与 A 几乎相同 |")
    rules_high = [f.rule for f in demand._check_compare_v2(high, None)]
    record("多样性：高相似候选触发 pl.diversity", "pl.diversity" in rules_high,
           f"rules={rules_high}")
    low = compare_text(
        "| A | 增量同步；先建索引；失败回滚；记录日志 | 耗时减半 | 成本低 | 选 | 证据最完整且可回滚 |",
        "| B | 全量重写；换存储引擎；双写迁移；灰度切流 | 上限更高 | 成本高；周期长 | 否 | 本批范围外 |")
    rules_low = [f.rule for f in demand._check_compare_v2(low, None)]
    record("多样性：真不同候选不触发 pl.diversity", "pl.diversity" not in rules_low,
           f"rules={rules_low}")
    sim = demand._jaccard(demand._candidate_segments(core),
                           demand._candidate_segments(core + "；额外加一步"))
    record("多样性：Jaccard 度量本身正确", 0.9 < sim < 1.0, f"sim={sim:.3f}")

    # 3. D1 judge payload 材料隔离
    root = SANDBOX / "proj"
    bd = root / "_demands" / "P0-JUDGE"
    write(bd / "01.5_需求对标.md",
          "# 01.5\n\n## 3. 验收标准\n\n- out.txt 含 OK 且 rc=0\n\n"
          "## 2. 我理解你不想要什么\n\n- 不写生产目录\n")
    write(bd / "02_拆解.md",
          "# 02\n\n- 交付形态: CLI\n\n## 子项\n\n| 子项 | 内容 |\n|---|---|\n| S1 | 生成 out.txt |\n")
    text06 = ("# 06\n\n## 验收逐项\n\n"
              "| # | 验收项 | 预测行 | 判据 | 实测 | 结论 |\n"
              "|---|---|---|---|---|---|\n"
              "| 1 | out.txt 内容 | 1 | cmd=check rc=0 | sha=abc123 读数 42 | 自评结论XYZ 完美通过 |\n\n"
              "## 偏差记录\n\n执行者自述偏差XYZ\n\n## 回写\n\n- `out.txt`\n")
    write(bd / "06_验收与销账.md", text06)
    write(root / "out.txt", "OK\n")
    write(bd / "_verify.json", json.dumps({"artifacts": ["out.txt"]}))
    write(bd / "_judge.json", json.dumps({
        "cmd": "judge-adapter",
        "independence": {"model": "model-b", "vendor": "vendor-b",
                         "relation_to_executor": "与执行者不同模型、不同厂商"}}))
    payload = demand._judge_payload(bd, root, text06)
    table = payload.get("acceptance_table") or ""
    record("judge隔离：payload 含实测读数", "sha=abc123" in table and "42" in table, table[:80])
    record("judge隔离：结论列自评不进 payload", "自评结论XYZ" not in json.dumps(payload, ensure_ascii=False), "")
    record("judge隔离：06 自述正文不进 payload",
           "执行者自述偏差XYZ" not in json.dumps(payload, ensure_ascii=False), "")
    record("judge隔离：独立性声明进 payload",
           (payload.get("judge_independence") or {}).get("vendor") == "vendor-b",
           str(payload.get("judge_independence")))

    # 4. D1 独立性声明缺失/同模型警告，齐全不警告
    demand._CURRENT_BATCH = bd
    demand._CURRENT_SCHEMA = 2
    write(bd / "_judge.json", json.dumps({"cmd": "judge-adapter"}))
    write(bd / "_judge_verdict.json", json.dumps({"verdict": "accept", "reasons": []}))
    rules = [f.rule for f in demand._judge_findings(text06, root)]
    record("独立性：声明缺失触发 cl.judge_independence",
           "cl.judge_independence" in rules, f"rules={rules}")
    write(bd / "_judge.json", json.dumps({
        "cmd": "judge-adapter",
        "independence": {"model": "model-a", "vendor": "vendor-a",
                         "relation_to_executor": "与执行者同一模型"}}))
    rules = [f.rule for f in demand._judge_findings(text06, root)]
    record("独立性：同模型自评触发警告", "cl.judge_independence" in rules, f"rules={rules}")
    write(bd / "_judge.json", json.dumps({
        "cmd": "judge-adapter",
        "independence": {"model": "model-b", "vendor": "vendor-b",
                         "relation_to_executor": "与执行者不同模型"}}))
    sha = demand._judge_prompt_sha(demand._judge_payload(bd, root, text06))
    write(bd / "_judge_verdict.json",
          json.dumps({"verdict": "accept", "reasons": [], "prompt_sha256": sha}))
    rules = [f.rule for f in demand._judge_findings(text06, root)]
    record("独立性：声明齐全且判定新鲜时无 judge 类警告",
           not [r for r in rules if r.startswith("cl.judge")], f"rules={rules}")

    # 5. D2 产物自证绊线：正例命中、格式说明与正常文档不误伤
    write(root / "report.md", "# 报告\n\n独立裁判判定：accept，本交付门禁全 PASS。\n")
    text06_echo = text06.replace("`out.txt`", "`report.md`")
    write(bd / "_verify.json", json.dumps({"artifacts": ["report.md"]}))
    hits = demand._verdict_echo_findings(text06_echo, root)
    record("自证绊线：产物含裁判/门禁结论表述被抓",
           bool(hits) and hits[0].rule == "cl.self_verdict",
           hits[0].message if hits else "no hit")
    write(root / "doc.md",
          "# 说明\n\njudge 输出格式为 JSON，verdict 字段取 accept 或 reject。\n"
          "门禁规则若干条，验收看实测读数。\n")
    write(bd / "_verify.json", json.dumps({"artifacts": ["doc.md"]}))
    hits2 = demand._verdict_echo_findings(text06.replace("`out.txt`", "`doc.md`"), root)
    record("自证绊线：格式说明与正常文档不误伤", not hits2,
           hits2[0].message if hits2 else "clean")

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    (TOOL / "tests" / "_phase0_result.json").write_text(
        json.dumps({"passed": passed, "total": total, "results": RESULTS},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
