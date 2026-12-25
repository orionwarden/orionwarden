#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden 自我迭代（规则生命周期引擎）。

来源与原则（复刻旧项目 B-392 EvolutionEngine，并适配 9 板门禁）：
    事故/误报 → 候选提案 → 双向验证 → 生效 → 效果追踪 → 降级/退役
P1 无出处不生效：每个提案必须引用批次/事件/07 证据；
P2 无验证不生效：apply 只能改「已验证过存在」的规则级别，且要求回归套件全绿（由调用方保证）；
P3 双向验证：提案必须同时给出「命中批次」与「无缺陷批次」，只证明会抓不够，还要证明不误伤；
P4 降级不等于删除：只改 level（fail↔warn），保留 history 与 incident 记录。

本模块只读批次证据、生成提案、按白名单应用级别变更；不调用 LLM、不自由改代码。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

try:
    import ledger_core  # noqa: E402
except Exception:  # noqa: BLE001
    ledger_core = None

try:
    import corpus_core  # noqa: E402
except Exception:  # noqa: BLE001
    corpus_core = None

EVOLUTION_DIR = "_evolution"
REGISTRY_FILE = "registry.json"
PROPOSALS_FILE = "proposals.json"
LEDGER_FILE = "ledger.jsonl"
REPORTS_DIR = "reports"

# 安全关键规则：允许 promote（warn→fail），禁止 demote/retire
PROTECTED_RULES = {
    "db.signature", "db.confirm_evidence", "db.confirm_integrity", "db.confirm_sig",
    "db.state_order", "pl.exec_order", "cl.state_order", "cl.verify_matches_state",
    "cl.artifacts", "cl.judge_required", "bidu.read",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _date() -> str:
    return datetime.now().strftime("%Y%m%d")


def _read_json(path: Path, default=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_json(path: Path, data: dict) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def _evo_dir(root: Path) -> Path:
    path = root / "_demands" / EVOLUTION_DIR
    path.mkdir(parents=True, exist_ok=True)
    (path / REPORTS_DIR).mkdir(parents=True, exist_ok=True)
    return path


def _batch_dirs(root: Path) -> list[Path]:
    base = root / "_demands"
    if not base.is_dir():
        return []
    return sorted(
        (d for d in base.iterdir() if d.is_dir() and not d.name.startswith("_")),
        key=lambda p: p.name,
    )


def _batch_events(bd: Path) -> list[dict]:
    if ledger_core is None:
        return []
    try:
        return ledger_core.read_events(bd)
    except Exception:  # noqa: BLE001
        return []


def _verify_failed(bd: Path, events: list[dict]) -> bool:
    last = None
    for ev in events:
        if ev.get("event") == "verify":
            last = ev
    if last is not None:
        return not bool((last.get("payload") or {}).get("all_pass"))
    rep = _read_json(bd / "_verify_report.json", {}) or {}
    return rep.get("all_pass") is False


def _batch_defects(bd: Path) -> list[str]:
    flags: list[str] = []
    events = _batch_events(bd)
    if _verify_failed(bd, events):
        flags.append("verify_fail")
    verdict = _read_json(bd / "_judge_verdict.json", {}) or {}
    if str(verdict.get("verdict") or "").lower() == "reject":
        flags.append("judge_reject")
    confirmed = False
    exec_started = False
    for ev in events:
        et = str(ev.get("event") or "")
        if et == "confirm":
            confirmed = True
        elif et == "restate" and confirmed:
            flags.append("restate_after_confirm")
        elif et in ("exec_started", "write_started"):
            exec_started = True
        elif et == "brief" and exec_started:
            flags.append("brief_after_exec")
    if (bd / "_abandoned.md").is_file():
        flags.append("abandoned")
    return sorted(set(flags))


def _gate_hits(report: dict) -> dict[str, str]:
    """从最新 _gate_report.json 取 rule → 最坏 level（fail > warn）。"""
    hits: dict[str, str] = {}
    for gate in (report.get("gates") or []):
        for f in (gate.get("findings") or []):
            rid = str(f.get("rule") or "")
            lv = str(f.get("level") or "")
            if not rid or lv not in ("fail", "warn"):
                continue
            if hits.get(rid) != "fail":
                hits[rid] = lv
    return hits


def _rules_index(tool_dir: Path) -> dict[str, dict]:
    """读 gates/*.json，返回 rule → {board, level, desc}。"""
    index: dict[str, dict] = {}
    gates_dir = tool_dir / "gates"
    if not gates_dir.is_dir():
        return index
    for p in sorted(gates_dir.glob("*.json")):
        data = _read_json(p, {}) or {}
        board = str(data.get("board") or "")
        for rid, cfg in (data.get("rules") or {}).items():
            if isinstance(cfg, dict):
                scope = str(cfg.get("scope") or "global")
                if str(rid) in PROTECTED_RULES:
                    scope = "global"  # 受保护规则永远 global
                index[str(rid)] = {"board": board, "level": str(cfg.get("level") or "warn"),
                                   "desc": str(cfg.get("desc") or ""), "file": p.name,
                                   "evolved": bool(cfg.get("evolved")),
                                   "detector": cfg.get("detector"), "scope": scope,
                                   "protected": bool(cfg.get("protected")) or str(rid) in PROTECTED_RULES}
    return index


def _counts(tool_dir: Path) -> tuple[dict[str, tuple[int, int]], tuple[int, int]]:
    per: dict[str, tuple[int, int]] = {}
    gates_dir = tool_dir / "gates"
    for p in sorted(gates_dir.glob("*.json")):
        data = _read_json(p, {}) or {}
        board = str(data.get("board") or "")
        if not board:
            continue
        fail = sum(1 for c in (data.get("rules") or {}).values()
                   if isinstance(c, dict) and c.get("level") == "fail" and not c.get("evolved"))
        warn = sum(1 for c in (data.get("rules") or {}).values()
                   if isinstance(c, dict) and c.get("level") == "warn" and not c.get("evolved"))
        per[board] = (fail, warn)
    total = (sum(v[0] for v in per.values()), sum(v[1] for v in per.values()))
    return per, total


def _seed_registry(root: Path, tool_dir: Path) -> dict:
    evo = _evo_dir(root)
    path = evo / REGISTRY_FILE
    reg = _read_json(path, {}) or {}
    reg.setdefault("schema", 1)
    rules = dict(reg.get("rules") or {})
    for rid, info in _rules_index(tool_dir).items():
        entry = rules.get(rid) or {
            "rule": rid, "board": info["board"], "origin": "builtin",
            "state": "active", "created_at": _now(), "hits": 0,
            "false_hits": 0, "true_hits": 0, "level": info["level"],
            "last_hit": "", "history": [], "incidents": [],
        }
        entry["board"] = info["board"]
        entry["level"] = info["level"]
        entry["scope"] = info.get("scope") or "global"
        entry["protected"] = bool(info.get("protected") or entry.get("protected"))
        entry["evolved"] = bool(info.get("evolved") or entry.get("evolved"))
        if info.get("detector"):
            entry["detector"] = info["detector"]
        rules[rid] = entry
    reg["rules"] = rules
    _write_json(path, reg)
    return reg


def classify(root: Path, tool_dir: Path, since: int = 20,
             corpus_roots: list[Path] | None = None) -> dict:
    """采集证据并分类：hits / defect correlation / proposals / 外部真实语料候选。"""
    batches = _batch_dirs(root)[-since:]
    index = _rules_index(tool_dir)
    stats = {
        rid: {"rule": rid, "board": info["board"], "level": info["level"],
              "scope": info.get("scope") or "global",
              "fail_batches": [], "warn_batches": [], "defect_batches": [],
              "last_seen": ""}
        for rid, info in index.items()
    }
    health = {"restate_after_confirm": 0, "brief_after_exec": 0,
              "verify_fail": 0, "judge_reject": 0, "abandoned": 0}
    lessons: list[dict] = []
    for bd in batches:
        report = _read_json(bd / "_gate_report.json", {}) or {}
        hits = _gate_hits(report)
        defects = _batch_defects(bd)
        for d in defects:
            if d in health:
                health[d] += 1
        for rid, lv in hits.items():
            if rid not in stats:
                continue
            bucket = "fail_batches" if lv == "fail" else "warn_batches"
            stats[rid][bucket].append(bd.name)
            if defects:
                stats[rid]["defect_batches"].append(bd.name)
            stats[rid]["last_seen"] = bd.name
        text07 = _read_text(bd / "07_经验回流.md")
        ids = re.findall(r"EX-\d{8}-\d{2}", text07)
        if ids:
            texts = []
            if corpus_core is not None:
                texts = [str(x.get("lesson") or x.get("text") or "")[:300]
                         for x in corpus_core.extract_lessons(bd, "local")]
            lessons.append({"batch": bd.name, "ex_ids": sorted(set(ids)),
                            "texts": texts})
    n = len(batches)
    reg = _seed_registry(root, tool_dir)
    rules = reg["rules"]
    for rid, entry in rules.items():
        if rid in stats:
            entry["hits"] = len(stats[rid]["fail_batches"]) + len(stats[rid]["warn_batches"])
            if stats[rid]["last_seen"]:
                entry["last_hit"] = stats[rid]["last_seen"]

    proposals: list[dict] = []
    for rid, s in sorted(stats.items()):
        entry = rules.get(rid) or {}
        state = str(entry.get("state") or "active")
        if state != "active":
            continue
        fail_n = len(s["fail_batches"])
        warn_n = len(s["warn_batches"])
        defect_n = len(s["defect_batches"])
        level = s["level"]
        false_hits = int(entry.get("false_hits") or 0)
        true_hits = int(entry.get("true_hits") or 0)
        s["false_hits"] = false_hits
        s["true_hits"] = true_hits
        protected = bool(entry.get("protected")) or rid in PROTECTED_RULES
        if level == "fail" and fail_n >= 3:
            rate = defect_n / fail_n
            if rate <= 0.33 and (false_hits >= 1 or defect_n == 0):
                p = _proposal(rid, s, "demote", "fail", "warn",
                              f"命中 {fail_n} 批，相关缺陷仅 {defect_n} 批（{rate:.0%}）；"
                              f"误报标记 {false_hits} 次——疑似过拦")
                if protected:
                    p["status"] = "rejected_protected"
                    p["reason"] = "受保护规则禁止降级：" + p["reason"]
                proposals.append(p)
        elif level == "warn" and warn_n >= 2:
            rate = defect_n / warn_n
            if rate >= 0.6 and (true_hits >= 1 or defect_n >= 2):
                proposals.append(_proposal(
                    rid, s, "promote", "warn", "fail",
                    f"命中 {warn_n} 批，相关缺陷 {defect_n} 批（{rate:.0%}）；"
                    f"真命中标记 {true_hits} 次——证据足够升硬门"))
        elif fail_n + warn_n == 0 and n >= 5 and str(entry.get("origin") or "") == "evolved":
            proposals.append(_proposal(rid, s, "retire_candidate", level, level,
                                       f"{n} 批零命中——候选退役（需人工确认，不自动改）"))
    corpus = _scan_corpus(tool_dir, corpus_roots)
    proposals.extend(_candidate_proposals(corpus, index))
    return {"batches": [b.name for b in batches], "n_batches": n,
            "stats": stats, "health": health, "lessons": lessons,
            "proposals": proposals, "registry": reg, "corpus": corpus}


def _scan_corpus(tool_dir: Path, roots: list[Path] | None) -> dict:
    out = {"roots": [], "batches": [], "incidents": [], "clean_batches": [], "errors": []}
    if not roots:
        return out
    if corpus_core is None:
        out["errors"].append("corpus_core 不可用")
        return out
    seen_inc = set()
    for r in roots:
        c = corpus_core.scan(Path(r).expanduser().resolve(), tool_dir)
        out["roots"].append(c.get("root"))
        out["batches"].extend(c.get("batches") or [])
        out["clean_batches"].extend(c.get("clean_batches") or [])
        out["errors"].extend(c.get("errors") or [])
        for inc in c.get("incidents") or []:
            key = (inc.get("batch"), inc.get("file"), inc.get("line"), str(inc.get("text"))[:80])
            if key in seen_inc:
                continue
            seen_inc.add(key)
            out["incidents"].append(inc)
    out["clean_batches"] = sorted(set(out["clean_batches"]))
    return out


def _candidate_proposals(corpus: dict, index: dict[str, dict]) -> list[dict]:
    """从真实语料生成候选规则：≥3 独立批次、≥2 干净批、检测器零误伤才 pending。"""
    if corpus_core is None:
        return []
    out: list[dict] = []
    for cat, tpl in corpus_core.candidate_rules().items():
        rid = tpl["rule"]
        if rid in index:
            continue
        inc = [x for x in (corpus.get("incidents") or [])
               if cat in (x.get("categories") or []) and x.get("kind") != "lesson"]
        batch_ids = sorted({str(x.get("batch")) for x in inc})
        clean = list(corpus.get("clean_batches") or [])
        if len(batch_ids) < 3 or len(clean) < 2:
            continue
        det = {"type": tpl["type"], "file": tpl["file"],
               "keywords": list(tpl["keywords"]), "absent": list(tpl["absent"])}
        val = corpus_core.validate_detector(corpus, det)
        status = "pending" if val["clean_hit_count"] == 0 and val["hit_count"] >= 3 \
            else "rejected_validation"
        proposal = {
            "type": "create_rule", "rule": rid, "board": tpl["board"],
            "from": "none", "to": "warn", "detector": det,
            "scope": str(tpl.get("scope") or "global"),
            "desc": tpl["desc"],
            "evidence": {
                "category": cat,
                "incident_batches": batch_ids,
                "clean_batches": clean[:20],
                "validation": val,
                "samples": [
                    {"batch": x.get("batch"), "file": x.get("file"),
                     "line": x.get("line"), "text": str(x.get("text"))[:220]}
                    for x in inc[:6]
                ],
            },
            "reason": (f"真实语料 {len(batch_ids)} 批出现『{cat}』；干净批 {len(clean)} 批；"
                       f"检测器 cleanup_hits={val['clean_hit_count']}"),
            "status": status,
        }
        if status != "pending":
            proposal["reject_reason"] = (
                f"检测器在 {val['clean_hit_count']} 个干净批误命中——候选不生效")
        out.append(proposal)
    return out


def _proposal(rid: str, stat: dict, kind: str, from_level: str, to_level: str,
              reason: str) -> dict:
    return {
        "type": kind, "rule": rid, "board": stat["board"],
        "from": from_level, "to": to_level,
        "scope": str(stat.get("scope") or "global"),
        "evidence": {
            "fail_batches": stat["fail_batches"],
            "warn_batches": stat["warn_batches"],
            "defect_batches": stat["defect_batches"],
            "false_hits": stat.get("false_hits", 0),
            "true_hits": stat.get("true_hits", 0),
            "last_seen": stat["last_seen"],
        },
        "reason": reason, "status": "pending", "requires": "level_change 才能 apply；其余仅提案",
    }


def _next_id(existing: list[dict]) -> str:
    prefix = f"EV-{_date()}-"
    used = [int(str(p.get("id") or "")[-2:]) for p in existing
            if str(p.get("id") or "").startswith(prefix) and str(p.get("id"))[-2:].isdigit()]
    return prefix + f"{max(used, default=0) + 1:02d}"


def analyze(root: Path, tool_dir: Path, since: int = 20,
            corpus_roots: list[Path] | None = None) -> dict:
    """生成报告与提案（不改 gates、不改代码）。"""
    result = classify(root, tool_dir, since, corpus_roots)
    evo = _evo_dir(root)
    existing = (_read_json(evo / PROPOSALS_FILE, {}) or {}).get("proposals") or []
    merged: list[dict] = []
    by_key = {(p.get("rule"), p.get("type")): p for p in existing}
    for p in result["proposals"]:
        key = (p["rule"], p["type"])
        old = by_key.get(key)
        if old and old.get("status") == "pending":
            merged.append(old)
            continue
        if old and old.get("status") == "applied":
            merged.append(old)
            continue
        p["id"] = _next_id(merged + existing)
        p["created_at"] = _now()
        merged.append(p)
    for old in existing:
        if old.get("status") == "applied":
            merged.append(old)
    _write_json(evo / PROPOSALS_FILE, {"schema": 1, "updated_at": _now(),
                                       "proposals": merged})
    report_path = evo / REPORTS_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    _write_text_atomic(report_path, render_report(result, merged))
    return {**result, "proposals_all": merged, "report": str(report_path)}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def render_report(result: dict, proposals: list[dict]) -> str:
    lines = ["# orionwarden 自我迭代报告（规则生命周期）", "",
             f"生成：{_now()}｜本地样本批次 {result['n_batches']}：{', '.join(result['batches']) or '无'}", ""]
    corpus = result.get("corpus") or {}
    if corpus.get("roots"):
        lines += ["## 外部真实语料（只读）", "",
                  f"- 根：{', '.join(corpus.get('roots') or [])}",
                  f"- 批次：{len(corpus.get('batches') or [])}（干净批 {len(corpus.get('clean_batches') or [])}）",
                  f"- 真事故/教训条目：{len(corpus.get('incidents') or [])}", ""]
    lines += ["## 流程健康", "",
              f"- restate after confirm：{result['health']['restate_after_confirm']}",
              f"- brief after exec：{result['health']['brief_after_exec']}",
              f"- verify fail：{result['health']['verify_fail']}",
              f"- judge reject：{result['health']['judge_reject']}",
              f"- abandoned：{result['health']['abandoned']}", ""]
    lines += ["## 规则命中与缺陷相关性", "",
              "| 规则 | 板 | 级别 | fail 批 | warn 批 | 有缺陷批 | 最近 |",
              "|---|---|---|---|---|---|---|"]
    for rid, s in sorted(result["stats"].items()):
        if not (s["fail_batches"] or s["warn_batches"]):
            continue
        lines.append(f"| `{rid}` | {s['board']} | {s['level']} | {len(s['fail_batches'])} | "
                     f"{len(s['warn_batches'])} | {len(s['defect_batches'])} | {s['last_seen'] or '-'} |")
    lines += ["", "## 提案", ""]
    if not proposals:
        lines.append("（本次无提案）")
    for p in proposals:
        if p.get("type") == "create_rule":
            lines.append(f"- `{p.get('id')}` **create_rule** `{p.get('rule')}` "
                         f"none→warn — {p.get('desc')}（状态：{p.get('status')}）")
            ev = p.get("evidence") or {}
            val = ev.get("validation") or {}
            lines.append(f"  - 真实事故批次：{ev.get('incident_batches')}")
            lines.append(f"  - 干净批反证：{len(ev.get('clean_batches') or [])} 批")
            lines.append(f"  - 双向验证：hits={val.get('hit_count')} "
                         f"clean_hits={val.get('clean_hit_count')} "
                         f"clean_batches={val.get('clean_hits')}")
            if p.get("reject_reason"):
                lines.append(f"  - 拒绝原因：{p.get('reject_reason')}")
            for s in (ev.get("samples") or [])[:3]:
                lines.append(f"  - 样本：{s.get('batch')} {s.get('file')}:{s.get('line')} "
                             f"{str(s.get('text'))[:120]}")
            continue
        lines.append(f"- `{p.get('id')}` **{p.get('type')}** `{p.get('rule')}` "
                     f"{p.get('from')}→{p.get('to')} — {p.get('reason')}")
        ev = p.get("evidence") or {}
        lines.append(f"  - 证据：fail={ev.get('fail_batches')} warn={ev.get('warn_batches')} "
                     f"defect={ev.get('defect_batches')}")
    lines += ["", "## 07 经验回流", ""]
    if result["lessons"]:
        for item in result["lessons"]:
            lines.append(f"- {item['batch']}：{', '.join(item['ex_ids'])}")
    else:
        lines.append("（样本内无 EX ID）")
    lines += ["", "## 边界（必须知道）", "",
              "- 本报告是**相关性**，不是因果；缺陷信号来自 verify/judge/rework/abandon。",
              "- 只生成提案；`evolve --apply <id>` 仅允许 `level_change`，且要求人工先跑回归。",
              "- 降级只改 level（fail↔warn），不改判据、不删除规则。",
              "- 无 LLM 参与；所有数字可从 `_gate_report.json` / `_events.jsonl` 复核。", ""]
    return "\n".join(lines)


def _apply_ledger(evo: Path, event: dict) -> None:
    rows = _read_jsonl(evo / LEDGER_FILE)
    prev = str(rows[-1].get("sha")) if rows else "genesis"
    event = dict(event)
    event["prev"] = prev
    body = {k: v for k, v in event.items() if k != "sha"}
    event["sha"] = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":")).encode()).hexdigest()
    with (evo / LEDGER_FILE).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def mark(root: Path, rule: str, batch: str, reason: str, kind: str = "false_positive") -> bool:
    tool_dir = Path(__file__).resolve().parent
    reg = _seed_registry(root, tool_dir)
    entry = (reg["rules"] or {}).get(rule)
    if not entry:
        return False
    if kind == "false_positive":
        entry["false_hits"] = int(entry.get("false_hits") or 0) + 1
    else:
        entry["true_hits"] = int(entry.get("true_hits") or 0) + 1
    entry.setdefault("incidents", []).append(
        {"kind": kind, "batch": batch, "reason": reason, "ts": _now()})
    entry.setdefault("history", []).append(
        {"ts": _now(), "action": "mark", "kind": kind, "batch": batch, "reason": reason})
    _write_json(_evo_dir(root) / REGISTRY_FILE, reg)
    _apply_ledger(_evo_dir(root), {"ts": _now(), "event": "mark", "rule": rule,
                                   "batch": batch, "kind": kind, "reason": reason})
    return True


def _rewrite_matrix(tool_dir: Path) -> None:
    per, total = _counts(tool_dir)
    closure = tool_dir / "V1.0-CLOSURE-CHECKLIST.md"
    if closure.is_file():
        text = closure.read_text(encoding="utf-8")

        def row(m):
            board = m.group(1)
            f, w = per.get(board, (0, 0))
            return f"| {board} | {m.group(2)} | {f} | {w} |"
        text = re.sub(r"(?m)^\| (0[0-7](?:\.5)?) \| ([^|]+) \| (\d+) \| (\d+) \|", row, text)
        text = re.sub(r"（\d+ FAIL / \d+ WARN）", f"（{total[0]} FAIL / {total[1]} WARN）", text)
        _write_text_atomic(closure, text)
    arch = tool_dir / "ORIONWARDEN-ARCHITECTURE.md"
    if arch.is_file():
        text = arch.read_text(encoding="utf-8")

        def arow(m):
            board = m.group(1)
            f, w = per.get(board, (0, 0))
            return f"| {board} {m.group(2)} | {f} | {w} |"
        text = re.sub(r"(?m)^\| (0[0-7](?:\.5)?) ([^|]+) \| (\d+) \| (\d+) \|", arow, text)
        text = re.sub(r"\| \*\*合计\*\* \| \*\*\d+\*\* \| \*\*\d+\*\* \| 共 \d+ 条 \|",
                      f"| **合计** | **{total[0]}** | **{total[1]}** | 共 {sum(total)} 条 |", text)
        text = re.sub(r"\d+ FAIL/\d+ WARN", f"{total[0]} FAIL/{total[1]} WARN", text)
        _write_text_atomic(arch, text)


def _gate_path_for_board(tool_dir: Path, board: str) -> Path | None:
    for p in sorted((tool_dir / "gates").glob("*.json")):
        data = _read_json(p, {}) or {}
        if str(data.get("board") or "") == str(board):
            return p
    return None


def apply(root: Path, tool_dir: Path, proposal_id: str) -> tuple[bool, str]:
    """应用提案：level_change / create_rule / retire_candidate。

    - level_change（demote/promote）：改已有规则 level；
    - create_rule：写入带 detector 的 evolved 规则（warn），必须已通过双向验证；
    - retire_candidate：只对 evolved 规则，level→off、state=retired（P4：不删除）。
    受保护规则禁止 demote/retire；所有改动先备份 gates 文件并写迭代账本。
    """
    evo = _evo_dir(root)
    data = _read_json(evo / PROPOSALS_FILE, {}) or {}
    proposals = data.get("proposals") or []
    target = next((p for p in proposals if p.get("id") == proposal_id), None)
    if not target:
        return False, f"提案不存在：{proposal_id}"
    if target.get("status") != "pending":
        return False, f"提案状态不是 pending：{target.get('status')}"
    ptype = str(target.get("type") or "")
    rid = str(target.get("rule") or "")
    index = _rules_index(tool_dir)

    want_scope = str(target.get("scope") or "global")
    if want_scope != "global" and (rid in PROTECTED_RULES
                                   or bool((index.get(rid) or {}).get("protected"))):
        _apply_ledger(evo, {"ts": _now(), "event": "scope_rejected",
                            "proposal": proposal_id, "rule": rid,
                            "scope": want_scope,
                            "reason": "受保护规则永远 global，拒绝 domain scope"})
        return False, f"受保护规则永远 global，拒绝给 {rid} 设置 scope={want_scope}（已留痕）"

    if ptype == "create_rule":
        if index.get(rid):
            return False, f"规则已存在，create_rule 拒绝覆盖：{rid}"
        board = str(target.get("board") or "")
        gate_path = _gate_path_for_board(tool_dir, board)
        if gate_path is None:
            return False, f"找不到 board={board} 的 gates 文件"
        det = target.get("detector") or {}
        val = (target.get("evidence") or {}).get("validation") or {}
        if int(val.get("clean_hit_count") or 0) != 0 or int(val.get("hit_count") or 0) < 3:
            return False, (f"候选未通过双向验证：hits={val.get('hit_count')} "
                           f"clean_hits={val.get('clean_hit_count')}")
        backup = gate_path.with_name(gate_path.name + f".bak-evolve-{datetime.now().strftime('%Y%m%d%H%M%S')}")
        backup.write_text(gate_path.read_text(encoding="utf-8"), encoding="utf-8")
        gate = _read_json(gate_path, {}) or {}
        rules = gate.get("rules") or {}
        rules[rid] = {"level": "warn", "desc": str(target.get("desc") or ""),
                      "evolved": True, "detector": det}
        if want_scope != "global":
            rules[rid]["scope"] = want_scope
        gate["rules"] = rules
        _write_json(gate_path, gate)
        target["status"] = "applied"
        target["applied_at"] = _now()
        target["backup"] = backup.name
        data["proposals"] = proposals
        data["updated_at"] = _now()
        _write_json(evo / PROPOSALS_FILE, data)
        reg = _seed_registry(root, tool_dir)
        entry = (reg.get("rules") or {}).get(rid)
        if entry:
            entry["origin"] = "evolved"
            entry["state"] = "active"
            entry["level"] = "warn"
            entry["detector"] = det
            entry["protected"] = False
            entry.setdefault("history", []).append({
                "ts": _now(), "action": "create_rule", "proposal": proposal_id,
                "reason": target.get("reason")})
            _write_json(evo / REGISTRY_FILE, reg)
        _rewrite_matrix(tool_dir)
        _apply_ledger(evo, {"ts": _now(), "event": "create_rule", "proposal": proposal_id,
                            "rule": rid, "board": board, "backup": backup.name})
        return True, f"APPLIED {proposal_id}：CREATE {rid} board={board} warn（备份 {backup.name}）"

    info = index.get(rid)
    if not info:
        return False, f"规则不存在：{rid}"
    protected = bool(info.get("protected")) or rid in PROTECTED_RULES

    if ptype == "retire_candidate":
        if not info.get("evolved"):
            return False, f"只能退役 evolved 规则：{rid}"
        if protected:
            return False, f"受保护规则禁止退役：{rid}"
        if str(info["level"]) != str(target.get("from")):
            return False, f"规则当前 level={info['level']} 与提案 from={target.get('from')} 不一致"
        gate_path = tool_dir / "gates" / info["file"]
        gate = _read_json(gate_path, {}) or {}
        rules = gate.get("rules") or {}
        backup = gate_path.with_name(gate_path.name + f".bak-evolve-{datetime.now().strftime('%Y%m%d%H%M%S')}")
        backup.write_text(gate_path.read_text(encoding="utf-8"), encoding="utf-8")
        rules[rid]["level"] = "off"
        gate["rules"] = rules
        _write_json(gate_path, gate)
        target["status"] = "applied"
        target["applied_at"] = _now()
        data["proposals"] = proposals
        data["updated_at"] = _now()
        _write_json(evo / PROPOSALS_FILE, data)
        reg = _seed_registry(root, tool_dir)
        entry = (reg.get("rules") or {}).get(rid)
        if entry:
            entry["level"] = "off"
            entry["state"] = "retired"
            entry.setdefault("history", []).append({
                "ts": _now(), "action": "retire", "proposal": proposal_id,
                "reason": target.get("reason")})
            _write_json(evo / REGISTRY_FILE, reg)
        _rewrite_matrix(tool_dir)
        _apply_ledger(evo, {"ts": _now(), "event": "retire", "proposal": proposal_id,
                            "rule": rid, "backup": backup.name})
        return True, f"APPLIED {proposal_id}：RETIRE {rid}（level=off，保留规则与历史）"

    if ptype not in ("demote", "promote", "level_change"):
        return False, (f"不支持的提案类型：{ptype}（level_change/create_rule/retire_candidate）")
    if protected and str(target.get("to")) == "warn":
        return False, f"受保护规则禁止降级：{rid}（只能人工改，或 promote 到 fail）"
    if str(info["level"]) != str(target.get("from")):
        return False, f"规则当前 level={info['level']} 与提案 from={target.get('from')} 不一致（已被改过）"
    gate_path = tool_dir / "gates" / info["file"]
    gate = _read_json(gate_path, {}) or {}
    rules = gate.get("rules") or {}
    if rid not in rules:
        return False, f"gates 文件里找不到规则：{rid}"
    backup = gate_path.with_name(gate_path.name + f".bak-evolve-{datetime.now().strftime('%Y%m%d%H%M%S')}")
    backup.write_text(gate_path.read_text(encoding="utf-8"), encoding="utf-8")
    rules[rid]["level"] = str(target.get("to"))
    if want_scope != "global":
        rules[rid]["scope"] = want_scope
    gate["rules"] = rules
    _write_json(gate_path, gate)
    target["status"] = "applied"
    target["applied_at"] = _now()
    data["proposals"] = proposals
    data["updated_at"] = _now()
    _write_json(evo / PROPOSALS_FILE, data)
    reg = _seed_registry(root, tool_dir)
    entry = (reg.get("rules") or {}).get(rid)
    if entry:
        entry["level"] = str(target.get("to"))
        entry["scope"] = want_scope
        entry["state"] = "active"
        entry.setdefault("history", []).append({
            "ts": _now(), "action": "apply", "proposal": proposal_id,
            "from": target.get("from"), "to": target.get("to"),
            "reason": target.get("reason"),
        })
        _write_json(evo / REGISTRY_FILE, reg)
    _rewrite_matrix(tool_dir)
    _apply_ledger(evo, {"ts": _now(), "event": "apply", "proposal": proposal_id,
                        "rule": rid, "from": target.get("from"),
                        "to": target.get("to"), "backup": backup.name})
    return True, f"APPLIED {proposal_id}：{rid} {target.get('from')}→{target.get('to')}（备份 {backup.name}）"
