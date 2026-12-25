#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden 状态账本核心（schema 3，工程级）。

设计先例（2026-11-25 核查）：
- ADK：Session = 有序 event history + state dict；artifacts 独立（Google adk-python docs）。
- A2A：类型化 TaskState + TaskStatusUpdateEvent + Artifacts（a2a-protocol.org spec）。
- Fowler Event Sourcing：事件日志可作 system of record，状态可推导；不采用 replay/多时间线。
- LangGraph：物化状态快照 + 保留策略。

本模块只做「事实与顺序」，不 import demand（避免钩子为两个判定拖进整个 CLI）：
- `_events.jsonl`：append-only，每条带 prev/sha 哈希链；**唯一事实源**。
- `_state.json`：物化视图（stage/签名/简报/执行/验收/产物），可由事件重建。
- `_artifacts.json`：产物登记（path → sha256/size/producer），由 verify 事件更新。
- `state rebuild`：从事件重放并重算 gates。
- `stage_lock` 快路径：读 state + `stage_fingerprint`，指纹匹配就不 import demand。

纪律：state 与文档矛盾时门禁红；哈希链只防无意改动/低成本篡改，不宣称第三方证明。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0-rc4"  # 与 demand.VERSION 单一事实源对齐（meta 断言）
SCHEMA = 3

BOARD_FILES = [
    "00_必读核销.md", "01_需求原文.md", "01.5_需求对标.md", "02_拆解.md",
    "03_定位证据.md", "04_外部先例.md", "05_方案与预验证.md",
    "06_验收与销账.md", "07_经验回流.md",
]
STAGE_BOARD_FILES = ["01.5_需求对标.md", "02_拆解.md", "04_外部先例.md"]
STAGE_SIDE_FILES = [
    "_batch.json", "_confirmation.json", "_restate_event.json",
    "_prompts_inbox.jsonl", "_route_session.json",
]
FULL_SIDE_FILES = STAGE_SIDE_FILES + [
    "_brief_event.json", "_verify.json", "_verify_report.json",
    "_judge.json", "_judge_verdict.json", "_probes.jsonl",
    "_gate_report.json", "_prompts_inbox.jsonl",
]

STATE_FILE = "_state.json"
EVENTS_FILE = "_events.jsonl"
ARTIFACTS_FILE = "_artifacts.json"
LOCK_FILE = ".ledger.lock"

STAGES = ("draft", "restated", "signed", "prep", "briefed",
          "executing", "verified", "judged", "closed", "abandoned")

# 事件 → 允许的当前状态（"" = 无状态，仅 init）
ALLOWED: dict[str, set[str]] = {
    "init": {""},
    "migrate": set(STAGES) | {""},
    "restate": {"draft", "restated", "signed", "prep", "briefed", "executing", "verified", "judged"},
    "confirm": {"restated", "signed", "prep", "briefed"},
    "activate": set(STAGES) - {"closed", "abandoned"},
    "brief": {"signed", "prep", "briefed"},
    "exec_started": {"briefed", "executing"},
    "write_started": {"briefed", "executing"},
    "verify": {"briefed", "executing", "verified"},
    "judge": {"verified", "judged"},
    "close": {"verified", "judged"},
    "abandon": set(STAGES),
    "probe": set(STAGES) - {"closed", "abandoned"},
    "table": set(STAGES) - {"closed", "abandoned"},
    # LF-BORROW-001 R2：人工打回指定板，旧验收标 stale 不进销账
    "rework": {"signed", "prep", "briefed", "executing", "verified", "judged"},
}


class LedgerError(Exception):
    """账本拒绝：状态机非法、链损坏、锁超时。"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _canon(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def event_digest(ev: dict) -> str:
    body = {k: v for k, v in ev.items() if k != "sha"}
    return hashlib.sha256(_canon(body).encode("utf-8")).hexdigest()


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_json_atomic(path: Path, obj: dict) -> None:
    _write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path, default=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def read_events(bd: Path) -> list[dict]:
    path = bd / EVENTS_FILE
    rows: list[dict] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError as exc:
            raise LedgerError(f"事件行无法解析：{exc}") from exc
        if isinstance(ev, dict):
            rows.append(ev)
    return rows


def verify_chain(bd: Path) -> tuple[bool, str]:
    prev = "genesis"
    for i, ev in enumerate(read_events(bd), 1):
        if str(ev.get("prev") or "") != prev:
            return False, f"第 {i} 条事件 prev 不匹配（期望 {prev[:8]}，实际 {str(ev.get('prev'))[:8]}）"
        if str(ev.get("sha") or "") != event_digest(ev):
            return False, f"第 {i} 条事件 sha 校验失败（{ev.get('id')}）"
        prev = str(ev["sha"])
    return True, ""


def base_state(bd: Path) -> dict:
    return {
        "schema": SCHEMA,
        "batch": bd.name,
        "stage": "",
        "legacy": False,
        "event_count": 0,
        "last_event": "",
        "last_event_sha": "genesis",
        "restate_sha": "",
        "signed_at": "",
        "signature": {},
        "brief_at": "",
        "brief_components": {},
        "exec_started_at": "",
        "exec_first": "",
        "verify_at": "",
        "verify_report_sha": "",
        "verify_all_pass": False,
        "judge_at": "",
        "judge_verdict": "",
        "close_at": "",
        "closed": False,
        "artifacts": {},
        "gates": {},
        "gates_at": "",
        "stage_gates": {},
        "fingerprint": "",
        "stage_fingerprint": "",
        "updated_at": "",
    }


def _apply(state: dict, ev: dict) -> dict:
    et = str(ev.get("event") or "")
    payload = ev.get("payload") or {}
    ts = str(ev.get("ts") or "")
    if et == "init":
        state["stage"] = "draft"
    elif et == "migrate":
        state["legacy"] = True
        state["stage"] = str(payload.get("stage") or "draft")
        state["migrated_at"] = ts
    elif et == "restate":
        state.update({"stage": "restated", "restate_sha": str(payload.get("restate_sha") or ""),
                      "signed_at": "", "signature": {}, "brief_at": "", "brief_components": {},
                      "exec_started_at": "", "exec_first": "", "verify_at": "",
                      "verify_report_sha": "", "verify_all_pass": False, "judge_at": "",
                      "judge_verdict": "", "close_at": "", "closed": False})
    elif et == "confirm":
        if state["stage"] in ("restated", "signed", "prep"):
            state["stage"] = "signed"
        # 已在 briefed/executing 时重复签核：保留当前 stage，只刷新签名
        state.update({"signed_at": ts, "signature": {
            "name": payload.get("name"), "date": payload.get("date"),
            "prompt_sha256": payload.get("prompt_sha256"),
            "session_id": payload.get("session_id"),
            "source": payload.get("source"),
        }})
    elif et == "activate":
        if payload.get("prep") and state["stage"] in ("draft", "restated", "signed"):
            state["stage"] = "prep"
    elif et == "brief":
        state.update({"stage": "briefed", "brief_at": ts,
                      "brief_components": dict(payload.get("components") or {})})
    elif et in ("exec_started", "write_started"):
        state["stage"] = "executing"
        if not state.get("exec_started_at"):
            state["exec_started_at"] = ts
            state["exec_first"] = str(payload.get("tool") or payload.get("kind") or "")
    elif et == "verify":
        state.update({"stage": "verified", "verify_at": ts,
                      "verify_report_sha": str(payload.get("report_sha") or ""),
                      "verify_all_pass": bool(payload.get("all_pass")),
                      "verify_stale": False})
        for a in payload.get("artifacts") or []:
            p = str(a.get("path") or "")
            if p:
                state["artifacts"][p] = {
                    "sha256": str(a.get("sha256") or ""),
                    "size": int(a.get("size") or 0),
                    "producer": str(ev.get("id") or ""),
                    "ts": ts,
                }
    elif et == "judge":
        state.update({"stage": "judged", "judge_at": ts,
                      "judge_verdict": str(payload.get("verdict") or "")})
    elif et == "close":
        state.update({"stage": "closed", "close_at": ts, "closed": True})
    elif et == "rework":
        state["rework_count"] = int(state.get("rework_count") or 0) + 1
        state["last_rework"] = {"to": str(payload.get("to") or ""),
                                "reason": str(payload.get("reason") or ""), "ts": ts}
        state["verify_stale"] = True
        state["verify_all_pass"] = False
        if state["stage"] in ("verified", "judged"):
            state["stage"] = "executing"
    elif et == "abandon":
        state["stage"] = "abandoned"
    state["event_count"] = int(str(ev.get("id") or "E0")[1:] or 0) or state.get("event_count", 0)
    state["last_event"] = str(ev.get("id") or "")
    state["last_event_sha"] = str(ev.get("sha") or "")
    state["updated_at"] = ts
    return state


def _fingerprint_items(bd: Path, tool_dir: Path, state_dir: Path, names: list[str]) -> list[list]:
    items: list[list] = []
    for name in names:
        p = bd / name
        try:
            st = p.stat()
            items.append([name, st.st_mtime_ns, st.st_size])
        except OSError:
            items.append([name, -1, 0])
    for p in [tool_dir / "demand.py", tool_dir / "ledger_core.py"]:
        try:
            st = p.stat()
            items.append([str(p.name), st.st_mtime_ns, st.st_size])
        except OSError:
            items.append([str(p.name), -1, 0])
    gates = sorted((tool_dir / "gates").glob("*.json"))
    for p in gates:
        try:
            st = p.stat()
            items.append([p.name, st.st_mtime_ns, st.st_size])
        except OSError:
            items.append([p.name, -1, 0])
    for p in [state_dir / "policy.json", state_dir / "deny_paths.json"]:
        try:
            st = p.stat()
            items.append([f"state:{p.name}", st.st_mtime_ns, st.st_size])
        except OSError:
            items.append([f"state:{p.name}", -1, 0])
    return items


def full_fingerprint(bd: Path, tool_dir: Path, state_dir: Path) -> str:
    names = BOARD_FILES + FULL_SIDE_FILES
    return hashlib.sha256(_canon(_fingerprint_items(bd, tool_dir, state_dir, names)).encode()).hexdigest()


def stage_fingerprint(bd: Path, tool_dir: Path, state_dir: Path) -> str:
    names = STAGE_BOARD_FILES + STAGE_SIDE_FILES
    return hashlib.sha256(_canon(_fingerprint_items(bd, tool_dir, state_dir, names)).encode()).hexdigest()


def write_state(bd: Path, state: dict, tool_dir: Path, state_dir: Path) -> dict:
    state["full_fingerprint"] = full_fingerprint(bd, tool_dir, state_dir)
    state["stage_fingerprint"] = stage_fingerprint(bd, tool_dir, state_dir)
    state["updated_at"] = state.get("updated_at") or now_iso()
    _write_json_atomic(bd / STATE_FILE, state)
    _write_json_atomic(bd / ARTIFACTS_FILE, {
        "schema": SCHEMA, "batch": bd.name,
        "last_event": state.get("last_event"), "last_event_sha": state.get("last_event_sha"),
        "artifacts": state.get("artifacts") or {},
    })
    return state


def load_state(bd: Path) -> dict | None:
    st = _read_json(bd / STATE_FILE)
    return st if isinstance(st, dict) else None


_LOCK_LOCAL = threading.local()


@contextmanager
def batch_lock(bd: Path, timeout: float = 10.0):
    """跨进程批次锁：Windows msvcrt / Unix flock；超时抛 LedgerError。
    同进程同批次可重入（LF-BORROW-001 R7：CLI 命令级锁内再 append_event）。"""
    held = getattr(_LOCK_LOCAL, "held", None)
    if held is None:
        held = _LOCK_LOCAL.held = {}
    key = str(Path(bd).resolve())
    if held.get(key):
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    path = bd / LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR)
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"0")
    except OSError:
        pass
    locked = False
    start = time.time()
    while not locked:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            if time.time() - start > timeout:
                os.close(fd)
                raise LedgerError(f"批次被其他进程锁定超过 {timeout}s：{bd.name}")
            time.sleep(0.05)
    held[key] = 1
    try:
        yield
    finally:
        held.pop(key, None)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def can_append(bd: Path, event: str) -> tuple[bool, str]:
    """只校验状态机是否允许该事件，不写入（供 CLI 在动文件前预检）。"""
    if event not in ALLOWED:
        return False, f"未知事件：{event}"
    st = load_state(bd) or base_state(bd)
    current = str(st.get("stage") or "")
    if current in ALLOWED[event] or (event == "migrate"):
        return True, ""
    return False, (f"状态机拒绝：{event} 不允许在 stage={current or '(none)'} 执行"
                   f"（允许：{'/'.join(sorted(ALLOWED[event])) or '无'}）")


def append_event(bd: Path, event: str, payload: dict | None = None,
                 session: str = "", source: str = "cli",
                 tool_dir: Path | None = None, state_dir: Path | None = None,
                 timeout: float = 10.0) -> dict:
    """追加事件并更新物化状态。调用方负责 batch_lock（本函数也加锁，可重入由调用方避免）。"""
    if event not in ALLOWED:
        raise LedgerError(f"未知事件：{event}")
    with batch_lock(bd, timeout=timeout):
        events = read_events(bd)
        state = load_state(bd) or base_state(bd)
        current = str(state.get("stage") or "")
        if current not in ALLOWED[event] and not (event == "migrate"):
            raise LedgerError(
                f"状态机拒绝：{event} 不允许在 stage={current or '(none)'} 执行"
                f"（允许：{'/'.join(sorted(ALLOWED[event])) or '无'}）")
        ev = {
            "id": f"E{len(events) + 1:04d}",
            "ts": now_iso(),
            "event": event,
            "batch": bd.name,
            "session": session,
            "source": source,
            "payload": payload or {},
            "prev": str(events[-1]["sha"]) if events else "genesis",
        }
        ev["sha"] = event_digest(ev)
        path = bd / EVENTS_FILE
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        state = _apply(state, ev)
        if tool_dir and state_dir:
            write_state(bd, state, tool_dir, state_dir)
        return ev


def rebuild_state(bd: Path, tool_dir: Path, state_dir: Path) -> dict:
    """从事件重放重建 state/artifacts；不重算 gates（由 CLI 追加）。"""
    ok, err = verify_chain(bd)
    if not ok:
        raise LedgerError(f"事件链损坏：{err}")
    state = base_state(bd)
    for ev in read_events(bd):
        state = _apply(state, ev)
    state["gates"] = {}
    state["stage_gates"] = {}
    state["gates_at"] = ""
    write_state(bd, state, tool_dir, state_dir)
    return state
