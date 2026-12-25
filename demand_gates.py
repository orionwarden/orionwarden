#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand_gates — 门禁评估/报告（第 3 期 E1 自 demand.py 拆出）。

GATE_DEFS 在此把 demand_gate_defs 的数据定义与 demand_boards 的 check
函数按名组装（兼容旧引用）；eval_gate 显式 CheckContext，可重入。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import demand_boards as _boards
from demand_common import *  # noqa: F401,F403
from demand_common import (  # noqa: F401
    CheckContext, _append_jsonl_rotating, _read, _rule_scope, _write_json,
    _write_text_atomic, batch_domain, batch_schema, check_context, ledger,
)
from demand_gate_defs import GATE_DEFS_DATA, load_gate_specs  # noqa: F401

# 钩子直连本模块时靠 parse_tables/_col 解析 02 子项表（子项归因）；缺 _col 会静默降级丢归属
_col = _boards._col

# 组装兼容视图：数据（单一事实源）+ check 可调用对象
GATE_DEFS: dict[str, dict] = {
    board: {**meta, "check": getattr(_boards, meta["check"])}
    for board, meta in GATE_DEFS_DATA.items()
}

class GateResult:
    __slots__ = ("board", "title", "file", "status", "findings", "skipped")

    def __init__(self, board: str, title: str, file: str, status: str,
                 findings: list[Finding], skipped: "list[dict] | None" = None):
        self.board = board
        self.title = title
        self.file = file
        self.status = status
        self.findings = findings
        # 第 1 期 B2：因 domain scope 不适用于本批而跳过的规则，必须可见不静默消失
        self.skipped = skipped or []

    def to_dict(self) -> dict:
        return {
            "board": self.board, "title": self.title, "file": self.file,
            "status": self.status, "findings": [f.to_dict() for f in self.findings],
            "skipped": self.skipped,
        }


def _detector_findings(board: str, batch_dir: Path, spec: dict,
                       existing: set[str]) -> list[Finding]:
    """执行 evolved 规则里的通用 detector：keyword（全文）/ table_row（表格行）。"""
    out: list[Finding] = []
    for rid, cfg in (spec.get("rules") or {}).items():
        if not isinstance(cfg, dict):
            continue
        det = cfg.get("detector")
        if not isinstance(det, dict) or rid in existing:
            continue
        fname = str(det.get("file") or "")
        path = batch_dir / fname
        if not fname or not path.is_file():
            continue
        text = strip_comments(_read(path))
        kws = [str(k) for k in (det.get("keywords") or [])]
        absent = [str(a) for a in (det.get("absent") or [])]
        if not kws:
            continue
        hit = False
        if str(det.get("type") or "") == "table_row":
            for line in text.splitlines():
                s = line.strip()
                if not s.startswith("|"):
                    continue
                joined = " | ".join(c.strip() for c in s.strip("|").split("|"))
                if any(k.lower() in joined.lower() for k in kws) and \
                        not any(a.lower() in joined.lower() for a in absent):
                    hit = True
                    break
        else:
            low = text.lower()
            hit = any(k.lower() in low for k in kws) and \
                not any(a.lower() in low for a in absent)
        if hit:
            out.append(Finding(rid, str(cfg.get("desc") or "evolved 规则命中"),
                               str(cfg.get("level") or "warn")))
            existing.add(rid)
    return out


def eval_gate(board: str, batch_dir: Path, root: Path, spec: dict,
              ctx: CheckContext | None = None) -> GateResult:
    """评估单板块。ctx 显式给定时以它为准（可重入）；缺省按 batch_dir 建。"""
    if ctx is None:
        ctx = CheckContext(batch_dir=batch_dir, schema=batch_schema(batch_dir))
    with check_context(ctx.batch_dir, ctx.schema):
        return _eval_gate_inner(board, batch_dir, root, spec)


def _eval_gate_inner(board: str, batch_dir: Path, root: Path, spec: dict) -> GateResult:
    meta = GATE_DEFS[board]
    fname = spec.get("file") or meta["file"]
    title = spec.get("title") or meta["title"]
    path = batch_dir / fname
    if not path.is_file():
        return GateResult(board, title, fname, "MISSING",
                          [Finding(f"{meta['prefix']}.file", f"板块文件不存在：{fname}")])

    text = strip_comments(_read(path))
    findings = meta["check"](text, root)
    existing_rules = {f.rule for f in findings}
    findings.extend(_detector_findings(board, batch_dir, spec, existing_rules))

    levels = dict(meta["rules"])
    scopes: dict[str, str] = {}
    for rid, cfg in (spec.get("rules") or {}).items():
        if isinstance(cfg, dict) and cfg.get("level") in ("fail", "warn", "off"):
            levels[rid] = cfg["level"]
        scopes[rid] = _rule_scope(rid, cfg)
    domain = batch_domain(batch_dir)
    skipped: list[dict] = []
    for rid, scope in sorted(scopes.items()):
        if scope != "global" and scope[7:] != domain:
            skipped.append({"rule": rid, "scope": scope,
                            "reason": f"批次领域={domain or '(未声明)'}，规则仅适用于 {scope}"})
    skipped_ids = {s["rule"] for s in skipped}
    kept: list[Finding] = []
    for f in findings:
        if f.rule in skipped_ids:
            continue  # 已记入 skipped，报告可见
        lv = levels.get(f.rule, f.level)
        if lv == "off":
            continue
        f.level = lv
        kept.append(f)

    if any(f.level == "fail" for f in kept):
        status = "FAIL"
    elif kept:
        status = "WARN"
    else:
        status = "PASS"
    return GateResult(board, title, fname, status, kept, skipped)


def quick_gate_fails(board: str, batch_dir: Path, root: Path) -> list[str]:
    """钩子硬拦用的轻量查询：只返回 FAIL 级规则 id（不写报告、不打印）。"""
    g = eval_gate(board, batch_dir, root, load_gate_specs().get(board, {}))
    return [f.rule for f in g.findings if f.level == "fail"]


def _freeze_ac_if_signed(batch_dir: Path) -> None:
    """P1-2 / 效 proof-loop freeze AC：01.5 首次检测到签核时冻结验收标准摘要。

    已有 ac_sha256 时**不覆盖**（执行中改写验收标准不会被"重新冻结"掩盖，
    只能通过 01.5 的变更行留痕，check 的 db.ac_frozen 负责比对告警）。
    """
    db = batch_dir / "01.5_需求对标.md"
    if not db.is_file():
        return
    text = strip_comments(_read(db))
    if not any(re.match(r"^[ \t]*确认[ \t]*[:：]", ln)
               for ln in lines_outside_fences(text)):
        return
    ac = sec(h2_sections(text), "验收标准") or ""
    digest = hashlib.sha256(
        re.sub(r"\s+", " ", ac).strip().encode("utf-8")).hexdigest()[:16]
    meta_path = batch_dir / "_batch.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    except ValueError:
        meta = {}
    if meta.get("ac_sha256"):
        return
    meta["ac_sha256"] = digest
    meta["ac_frozen_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(meta_path, meta)
    print(f"AC 冻结：验收标准摘要 {digest} 已登记（后续变更须走『变更#N』行）")


def write_report(root: Path, batch: str, batch_dir: Path, results: list[GateResult],
                 stage: str | None, strict: bool, hard_stop: bool, rc: int, elapsed_ms: int) -> Path:
    summary = {"pass": 0, "warn": 0, "fail": 0, "missing": 0,
               "skipped": sum(len(g.skipped) for g in results)}
    key = {"PASS": "pass", "WARN": "warn", "FAIL": "fail", "MISSING": "missing"}
    for g in results:
        summary[key[g.status]] += 1
    report = {
        "tool": "demand.py", "version": VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "root": str(root), "batch": batch, "stage": stage, "strict": strict,
        "hard_stop": hard_stop, "exit_code": rc, "duration_ms": elapsed_ms,
        "gates": [g.to_dict() for g in results],
        "summary": summary,
    }
    path = batch_dir / "_gate_report.json"
    blob = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    _write_text_atomic(path, blob)
    report_sha = hashlib.sha256(blob.encode("utf-8")).hexdigest()

    log_dir = root / "_demands"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_line = json.dumps({
        "ts": report["generated_at"], "batch": batch, "stage": stage, "strict": strict,
        "hard_stop": hard_stop, "exit_code": rc, "summary": summary,
        "duration_ms": elapsed_ms,
        "report_sha256": report_sha,
        "fail_rules": sorted({f.rule for g in results for f in g.findings if f.level == "fail"}),
        "warn_rules": sorted({f.rule for g in results for f in g.findings if f.level == "warn"}),
    }, ensure_ascii=False)
    _append_jsonl_rotating(log_dir / "_gate_log.jsonl", log_line)
    return path


def print_report(results: list[GateResult], summary: dict, elapsed_ms: int,
                 stage: str | None, strict: bool, hard_stop: bool, report_path: Path) -> None:
    icons = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌", "MISSING": "❌"}
    mode = "严格模式" if strict else "告警模式（--strict 才 rc=1）"
    head = f"demand check · 阶段门 {stage}" if stage else "demand check · 全板块"
    print(f"{head} · {mode}")
    for g in results:
        print(f"{icons[g.status]} [{g.status:7s}] {g.board:4s} {g.title}（{g.file}）")
        for f in g.findings:
            flag = "FAIL" if f.level == "fail" else "WARN"
            print(f"    └ [{flag}] {f.rule}: {f.message}")
        for s in g.skipped:
            print(f"    └ [SKIP] {s['rule']}: scope={s['scope']}（{s['reason']}）")
    print(f"汇总：PASS {summary['pass']} / WARN {summary['warn']} / FAIL {summary['fail']} / "
          f"MISSING {summary['missing']} · 耗时 {elapsed_ms}ms")
    if hard_stop:
        print("⛔ 硬停：01.5 需求对标未签核，禁止进入 02（唯一强制门）")
    print(f"报告：{report_path}")


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------


def _norm_stage(value: str | None) -> str | None:
    if value is None:
        return None
    raw = value.strip()
    table = {
        "0": "00", "00": "00", "1": "01", "01": "01",
        "1.5": "01.5", "01.5": "01.5",
        "2": "02", "02": "02", "3": "03", "03": "03",
        "4": "04", "04": "04", "5": "05", "05": "05", "6": "06", "06": "06",
        "7": "07", "07": "07",
    }
    return table.get(raw)
