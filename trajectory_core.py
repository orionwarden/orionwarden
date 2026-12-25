# -*- coding: utf-8 -*-
"""trajectory_core — 统一轨迹格式与回放对比（第 2 期 B4）。

把批次的五份日志归一为一条时间线，供探针组装、evolve 分析与复盘消费：
  _events.jsonl         状态账本事件（ledger）
  _hook_events.jsonl    钩子决策（block/observe/Stop）
  _evidence_inbox.jsonl 钩子证据采集（工具调用结果）
  _probes.jsonl         demand probe / probe-run 固化命令
  _demands/_gate_log.jsonl 门禁检查审计（按 batch 过滤）

统一事件：{ts, source, kind, actor, summary, detail_ref, ok, duration_ms, stage}
kind ∈ action / observation / error。渲染语法 [ACTION]/[OBSERVATION]/[ERROR]，
截断显式标记（截断是渲染器的，不是执行失败，禁止据此诊断）。

脱敏（--redact）是窄规则：抹绝对路径与密钥样式字符串。它不是合规级
脱敏——自由文本里的人名/业务数据不在覆盖内，导出分享前仍须人工过目。
零第三方依赖；缺源优雅降级（记录 missing，不造假事件）。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

SOURCES = ("ledger", "hook", "evidence", "probe", "gate")
_FILES = {
    "ledger": "_events.jsonl",
    "hook": "_hook_events.jsonl",
    "evidence": "_evidence_inbox.jsonl",
    "probe": "_probes.jsonl",
}
RENDER_CAP = 500  # 单条 summary 渲染上限（字）

_SECRET_RES = [
    re.compile(r"(?i)\b(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}"
               r"|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{8,})"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|passwd|token)"
               r"(\s*[:=]\s*)\S+"),
]
_PATH_RES = [
    re.compile(r"(?<![\w.-])/(?:home|Users|root|tmp|var|etc|opt|usr)/[^\s\"'<>|]+"),
    re.compile(r"(?<![\w.-])[A-Za-z]:\\[^\s\"'<>|]+"),
]


def redact_text(text: str) -> str:
    """窄规则脱敏：密钥样式 → [REDACTED]，绝对路径 → [PATH]。"""
    out = str(text or "")
    for rx in _SECRET_RES:
        out = rx.sub(lambda m: (m.group(1) + m.group(2) + "[REDACTED]")
                     if m.lastindex and m.lastindex >= 2 else "[REDACTED]", out)
    for rx in _PATH_RES:
        out = rx.sub("[PATH]", out)
    return out


def _read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    except OSError:
        pass
    return rows


def _ev(ts, source, kind, actor, summary, detail_ref="", ok=None,
        duration_ms=None, stage="") -> dict:
    return {"ts": str(ts or ""), "source": source, "kind": kind,
            "actor": str(actor or ""), "summary": str(summary or ""),
            "detail_ref": str(detail_ref or ""), "ok": ok,
            "duration_ms": duration_ms, "stage": str(stage or "")}


def _norm_ledger(r: dict) -> dict:
    payload = r.get("payload") or {}
    detail = ""
    if isinstance(payload, dict) and payload:
        detail = json.dumps(payload, ensure_ascii=False)[:300]
    return _ev(r.get("ts"), "ledger", "action", r.get("source") or "cli",
               f"{r.get('event', '?')}", r.get("id") or "", True,
               payload.get("duration_ms") if isinstance(payload, dict) else None,
               detail)


def _norm_hook(r: dict) -> dict:
    decision = str(r.get("decision") or "")
    event = str(r.get("event") or "")
    if decision == "block" or event == "PostToolUseFailure":
        kind, ok = "error", False
    elif event == "Stop":
        kind, ok = "observation", True
    else:
        kind, ok = "observation", None
    summary = " ".join(x for x in (event, str(r.get("tool") or ""),
                                    decision, str(r.get("reason") or "")) if x)
    return _ev(r.get("ts"), "hook", kind, "hook", summary,
               str(r.get("target") or "")[:200], ok, None,
               str(r.get("stage") or ""))


def _norm_evidence(r: dict) -> dict:
    rc = r.get("exit_code")
    ok = None if rc is None else (rc == 0)
    kind = "error" if ok is False else "observation"
    summary = " ".join(x for x in (str(r.get("tool") or ""), str(r.get("kind") or ""),
                                    f"rc={rc}" if rc is not None else "") if x)
    return _ev(r.get("ts"), "evidence", kind, "executor", summary,
               str(r.get("target") or "")[:200], ok)


def _norm_probe(r: dict) -> dict:
    rc = r.get("exit_code")
    ok = None if rc is None else (rc == 0)
    cmd = r.get("command")
    cmd_s = " ".join(str(x) for x in cmd) if isinstance(cmd, list) else str(cmd or "")
    kind = "error" if ok is False else "action"
    return _ev(r.get("ts"), "probe", kind, "probe",
               f"{r.get('id', '?')} {cmd_s} rc={rc}",
               str(r.get("output_sha256") or "")[:16], ok,
               r.get("duration_ms"))


def _norm_gate(r: dict) -> dict:
    s = r.get("summary") or {}
    fails = int(s.get("fail") or 0) if isinstance(s, dict) else 0
    kind = "error" if fails else "observation"
    summary = (f"check stage={r.get('stage')} P{s.get('pass', 0)}/"
               f"W{s.get('warn', 0)}/F{fails} rc={r.get('exit_code')}")
    detail = ",".join((r.get("fail_rules") or []) + (r.get("warn_rules") or []))
    return _ev(r.get("ts"), "gate", kind, "gate", summary, detail[:300],
               fails == 0)


_NORMALIZERS = {"ledger": _norm_ledger, "hook": _norm_hook,
                "evidence": _norm_evidence, "probe": _norm_probe,
                "gate": _norm_gate}


def collect(batch_dir: Path, root: Path | None = None) -> tuple[list[dict], list[str]]:
    """归一单批次五源日志。返回 (按 ts 排序事件, 缺失源清单)。"""
    batch_dir = Path(batch_dir)
    events: list[dict] = []
    missing: list[str] = []
    for source, fname in _FILES.items():
        path = batch_dir / fname
        if not path.is_file():
            missing.append(source)
            continue
        events.extend(_NORMALIZERS[source](r) for r in _read_jsonl(path))
    gate_log = (root / "_demands" / "_gate_log.jsonl") if root else \
        (batch_dir.parent / "_gate_log.jsonl")
    if gate_log.is_file():
        rows = [r for r in _read_jsonl(gate_log)
                if str(r.get("batch") or "") == batch_dir.name]
        events.extend(_norm_gate(r) for r in rows)
        if not rows:
            missing.append("gate")
    else:
        missing.append("gate")
    events.sort(key=lambda e: (e["ts"], e["source"]))
    return events, missing


def render(events: list[dict], cap: int = RENDER_CAP, redact: bool = False) -> str:
    """人读渲染：[ACTION]/[OBSERVATION]/[ERROR]，截断显式标记。"""
    lines = []
    for e in events:
        summary = e["summary"]
        if redact:
            summary = redact_text(summary)
        if len(summary) > cap:
            summary = summary[:cap] + f"…[渲染截断 {len(summary) - cap} 字]"
        dur = f" ({e['duration_ms']}ms)" if e.get("duration_ms") is not None else ""
        lines.append(f"{e['ts']} [{e['kind'].upper()}] {e['source']}/{e['actor']} "
                     f"{summary}{dur}")
    return "\n".join(lines) + ("\n" if lines else "")


def summarize(events: list[dict]) -> dict:
    """供 corpus/evolve 消费的最小摘要：计数 + 失败事件。"""
    by_source = Counter(e["source"] for e in events)
    by_kind = Counter(e["kind"] for e in events)
    failures = [{"ts": e["ts"], "source": e["source"], "summary": e["summary"][:200]}
                for e in events if e["kind"] == "error"]
    return {"total": len(events), "by_source": dict(by_source),
            "by_kind": dict(by_kind), "failures": failures,
            "duration_ms_total": sum(int(e["duration_ms"]) for e in events
                                     if e.get("duration_ms") is not None)}


def _gate_snapshot(events: list[dict]) -> dict:
    gates = [e for e in events if e["source"] == "gate"]
    return {"checks": len(gates),
            "last": gates[-1]["summary"] if gates else "",
            "last_rules": gates[-1]["detail_ref"] if gates else ""}


def _probe_snapshot(events: list[dict]) -> dict:
    out: dict[str, str] = {}
    for e in events:
        if e["source"] == "probe":
            pid = e["summary"].split(" ", 1)[0]
            out[pid] = "ok" if e["ok"] else ("fail" if e["ok"] is False else "?")
    return out


def _span_ms(events: list[dict]) -> int | None:
    from datetime import datetime
    stamps = []
    for e in events:
        try:
            stamps.append(datetime.fromisoformat(e["ts"]))
        except (ValueError, TypeError):
            continue
    if len(stamps) < 2:
        return None
    return int((max(stamps) - min(stamps)).total_seconds() * 1000)


def compare(a: list[dict], b: list[dict],
            label_a: str = "A", label_b: str = "B") -> dict:
    """两轨迹对比：计数/耗时/门禁/探针差异。差异只陈述事实，不判优劣。"""
    sa, sb = summarize(a), summarize(b)
    diffs: list[str] = []
    for key in ("total", "duration_ms_total"):
        if sa[key] != sb[key]:
            diffs.append(f"{key}: {label_a}={sa[key]} vs {label_b}={sb[key]}")
    for src in SOURCES:
        ca, cb = sa["by_source"].get(src, 0), sb["by_source"].get(src, 0)
        if ca != cb:
            diffs.append(f"事件[{src}]: {label_a}={ca} vs {label_b}={cb}")
    fa, fb = len(sa["failures"]), len(sb["failures"])
    if fa != fb:
        diffs.append(f"失败事件: {label_a}={fa} vs {label_b}={fb}")
    ga, gb = _gate_snapshot(a), _gate_snapshot(b)
    if ga != gb:
        diffs.append(f"门禁: {label_a} 检查{ga['checks']}次 末次[{ga['last']}] "
                     f"vs {label_b} 检查{gb['checks']}次 末次[{gb['last']}]")
    pa, pb = _probe_snapshot(a), _probe_snapshot(b)
    for pid in sorted(set(pa) | set(pb)):
        if pa.get(pid) != pb.get(pid):
            diffs.append(f"探针[{pid}]: {label_a}={pa.get(pid, '无')} "
                         f"vs {label_b}={pb.get(pid, '无')}")
    return {"a": {**sa, "gate": ga, "probes": pa, "span_ms": _span_ms(a)},
            "b": {**sb, "gate": gb, "probes": pb, "span_ms": _span_ms(b)},
            "diffs": diffs}
