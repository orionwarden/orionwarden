#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden_hook.py — 任务上下文总线钩子（单文件，零第三方依赖）。

定位：上下文总线 + 阶段锁。每次工具调用前后做四件事：
  1) 上下文注入（当前板块/需求要点/子项归属；SessionStart / UserPromptSubmit / 锚点）
  2) 阶段锁（P0-1：01.5 未签核、02 大纲未过、开工简报未生成 → 硬拦写/执行；
      schema v2 调研计划未填 → 硬拦联网检索；其余调用放行）
  3) 证据采集（PostToolUse / PostToolUseFailure → _evidence_inbox.jsonl）
  4) 窄红线（删除生产/受保护路径 exit 2）

宿主约定（ZCode / Claude Code 家族）：
  python orionwarden_hook.py --event PreToolUse < payload.json
  - stdin: JSON（tool_name / tool_input / tool_response / prompt / cwd …）
  - 放行: exit 0；阻断: exit 2 + stderr 原因
  - 注入: stdout {"hookSpecificOutput": {"hookEventName": ..., "additionalContext": ...}}
          Stop 用 {"systemMessage": ...}

硬契约：任何异常 → 放行 + 写 .orionwarden/hooks.log；kill-switch: .orionwarden/hooks-off。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0-rc4"
MAX_UP = 8
MAX_EXCERPT = 8000
STATE_MAX_BYTES = 256 * 1024
TOOL_DIR = Path(__file__).resolve().parents[1]
SCOPE_DEFAULTS_FILE = TOOL_DIR / "scope_defaults.json"
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))
try:
    import ledger_core as ledger  # noqa: E402
except Exception:  # noqa: BLE001
    ledger = None

DEFAULT_DENY = [
    r"D:\<生产项目>",
    r"D:\<旧项目>",
    r"D:\<测试项目>",
]

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "ApplyPatch", "write_file", "edit_file", "str_replace_editor"}
READ_TOOLS = {"Read", "Glob", "Grep", "LS", "List", "read_file", "search_codebase", "list_files"}
BASH_TOOLS = {"Bash", "Shell", "terminal", "run_command", "exec", "PowerShell"}
WEB_TOOLS = {"WebFetch", "WebSearch", "web_fetch", "web_search"}
SENSITIVE_NAMES = {".env", "credentials", "id_rsa", "id_ed25519", "panel_config.json"}
SENSITIVE_SUFFIXES = (".pem", ".key", ".pfx", ".p12")
SECRET_PATTERNS = [
    (re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization|rcon)\b(\s*[:=]\s*)\S+"),
     r"\1\2***"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]+"), r"\1 ***"),
    (re.compile(r"-----BEGIN [^-]+-----.*?-----END [^-]+-----", re.S), "***PRIVATE KEY REDACTED***"),
]
DELETE_HINTS = [
    r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)+",
    r"\bRemove-Item\b[^\n]*-Recurse",
    r"\bdel\s+/[sq]",
    r"\brmdir\s+/s",
    r"\bgit\s+clean\s+-[a-z]*f",
    r"fs\.(rmSync|unlinkSync|rmdirSync)\b",
    r"\brimraf\b",
    r"\bremoveSync\b",
]

TOOL_ALIASES = {
    "pwsh": "Bash", "shell": "Bash", "terminal": "Bash",
    "write": "Write", "edit": "Edit",
    "read": "Read", "glob": "Glob", "grep": "Grep", "read_image": "Read",
    "web_fetch": "WebFetch", "web_search": "WebSearch",
}
RUN_CODE_TOOLS = {"run_code", "runcode"}
DESKTOP_TOOLS = {"desktop_launch", "desktop_sequence", "desktop_type"}


def tool_key(tool: str) -> str:
    """工具名归一：大小写与下划线/连字符不敏感（兼容 DSH 的 RunCode/DesktopLaunch）。"""
    return re.sub(r"[^a-z0-9]", "", str(tool or "").lower())


RUN_CODE_KEYS = {"runcode"}
DESKTOP_KEYS = {"desktoplaunch", "desktopsequence", "desktoptype"}


# ---------------------------------------------------------------------------
# 读写与规范化
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json_atomic(path: Path, data) -> None:
    """原子写：临时件 + os.replace（并发下不产生半截文件）。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, obj: dict) -> None:
    """best-effort 追加（证据/审计）；超过 4MB 自动轮转为 .1；失败不抛。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > 4 * 1024 * 1024:
            os.replace(path, path.with_name(path.name + ".1"))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def is_sensitive_target(value: str) -> bool:
    name = Path(str(value)).name.lower()
    if name in SENSITIVE_NAMES:
        return True
    if name.endswith(SENSITIVE_SUFFIXES):
        return True
    return any(word in str(value).lower() for word in ("secret", "password", "credential"))


def redact(text: str) -> str:
    for pattern, repl in SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def append_log(root: Path, message: str) -> None:
    """钩子自身错误日志（轮转，最多 256KB）。"""
    try:
        log = root / ".orionwarden" / "hooks.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.is_file() and log.stat().st_size > STATE_MAX_BYTES:
            log.write_text("", encoding="utf-8")
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"[{now_iso()}] {message}\n")
    except Exception:  # noqa: BLE001
        pass


def norm_path(p: str) -> str:
    s = str(p).replace("\\", "/").rstrip("/").lower()
    return re.sub(r"/+", "/", s)


# ---------------------------------------------------------------------------
# 全局批次注册表（P0 修复：批次不必在当前项目内也能收到用户原话）
# ---------------------------------------------------------------------------
# orion 是全局工具：CLI 用 --root，钩子按会话 cwd 找项目根。两者不一致时
# （批次在 WorkBuddy、会话在仓库），用户「确认」原话进不了批次 inbox，confirm 永远失败。
# init/restate/use 会把 (root, batch, cwd) 写进 ~/.orionwarden/registry.json；
# 钩子在找不到 active 批次时按 cwd 匹配，把原话直接追加进对应批次 inbox（只取证，不注入/不拦）。

def state_dir() -> Path:
    env = os.environ.get("ORIONWARDEN_STATE_DIR")
    return Path(env).expanduser() if env else (Path.home() / ".orionwarden")


def load_registry() -> list[dict]:
    try:
        data = json.loads((state_dir() / "registry.json").read_text(encoding="utf-8"))
        entries = (data or {}).get("entries") or []
        return [e for e in entries if isinstance(e, dict)]
    except Exception:  # noqa: BLE001
        return []


def _path_match(a: str, b: str) -> bool:
    na, nb = norm_path(a), norm_path(b)
    if not na or not nb:
        return False
    return na == nb or na.endswith("/" + nb) or nb.endswith("/" + na)


def inbox_sig(ts: str, text: str) -> str:
    """可选签核加固：配置 ORIONWARDEN_INBOX_KEY 时给 inbox 记录加 HMAC。"""
    key = (os.environ.get("ORIONWARDEN_INBOX_KEY") or "").encode("utf-8")
    if not key:
        return ""
    return hmac.new(key, f"{ts}\x00{text}".encode("utf-8"), hashlib.sha256).hexdigest()


def route_prompt(payload: dict, cwd: str, root: "Path | None") -> bool:
    """把本轮用户原话路由进注册表里 cwd 匹配的批次 inbox；返回是否写入。"""
    text = str(payload.get("prompt") or "")
    if not text:
        return False
    best: dict | None = None
    for e in load_registry():
        try:
            er = Path(str(e.get("root") or ""))
            eb = str(e.get("batch") or "")
            if not eb or not (er / "_demands" / eb).is_dir():
                continue
        except Exception:  # noqa: BLE001
            continue
        if not (_path_match(str(e.get("cwd") or ""), cwd) or _path_match(str(er), cwd)):
            continue
        if best is None or str(e.get("ts") or "") >= str(best.get("ts") or ""):
            best = e
    if best is None:
        return False
    bd = Path(str(best["root"])) / "_demands" / str(best["batch"])
    sid = str(payload.get("session_id") or "")
    bind_path = bd / "_route_session.json"
    bind = read_json(bind_path, {})
    bound = str((bind or {}).get("session_id") or "")
    if not bound:
        # 已签核的旧批次没有绑定文件：用 confirmation 记录的会话兜底，避免被别的会话抢先绑定
        conf = read_json(bd / "_confirmation.json", {})
        bound = str((conf or {}).get("session_id") or "")
    if bound and sid and sid != bound:
        return False  # 批次已绑定到另一个会话：不把别会话的原话塞进本批 inbox
    if sid and not bound:
        write_json_atomic(bind_path, {"session_id": sid, "cwd": cwd, "ts": now_iso()})
    elif not bind_path.is_file() and not bound:
        write_json_atomic(bind_path, {"session_id": sid, "cwd": cwd, "ts": now_iso()})
    ts = now_iso()
    append_jsonl(bd / "_prompts_inbox.jsonl", {
        "ts": ts,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "text": text, "role": "user",
        "session_id": sid,
        "source": "global_route",
        "sig": inbox_sig(ts, text),
    })
    return True


def global_off() -> bool:
    """全局 kill-switch：环境变量或 ~/.orionwarden/hooks-off。"""
    if os.environ.get("ORIONWARDEN_HOOKS_OFF"):
        return True
    try:
        return (state_dir() / "hooks-off").exists()
    except Exception:  # noqa: BLE001
        return False



def is_under(path: str, roots: list[str]) -> bool:
    target = norm_path(path)
    for root in roots or []:
        r = norm_path(root)
        if r and (target == r or target.startswith(r + "/")):
            return True
    return False


def find_project_root(start: str | None = None) -> Path | None:
    """从 cwd / ZCODE_PROJECT_DIR 向上找 .orionwarden 或 _demands。"""
    candidates: list[str] = []
    env_root = os.environ.get("ZCODE_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env_root:
        candidates.append(env_root)
    candidates.append(start or os.getcwd())
    for start_dir in candidates:
        try:
            cur = Path(start_dir).resolve()
        except Exception:  # noqa: BLE001
            continue
        for _ in range(MAX_UP):
            if (cur / ".orionwarden").is_dir() or (cur / "_demands").is_dir():
                return cur
            parent = cur.parent
            if parent == cur:
                break
            cur = parent
    return None


# ---------------------------------------------------------------------------
# 状态与上下文
# ---------------------------------------------------------------------------

def active_batch(root: Path) -> str | None:
    env_batch = os.environ.get("ORIONWARDEN_BATCH")
    if env_batch:
        return env_batch.strip() or None
    p = root / ".orionwarden" / "active"
    try:
        name = p.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        return name or None
    except Exception:  # noqa: BLE001
        return None


def default_deny_paths() -> list[str]:
    """生产红线：env ORIONWARDEN_DENY_PATHS > ~/.orionwarden/deny_paths.json > 内置默认。"""
    env = os.environ.get("ORIONWARDEN_DENY_PATHS")
    if env:
        return [p for p in env.split(os.pathsep) if p.strip()]
    cfg = read_json(state_dir() / "deny_paths.json", {})
    if isinstance(cfg, dict):
        paths = cfg.get("paths")
        if isinstance(paths, list) and paths:
            return [str(p) for p in paths if str(p).strip()]
    return list(DEFAULT_DENY)


def scope_defaults() -> dict:
    """与 demand.py 共用的默认 scope 参数（仓库根 scope_defaults.json）。"""
    data = read_json(SCOPE_DEFAULTS_FILE, {})
    return data if isinstance(data, dict) else {}


def default_scope(root: Path, batch: str) -> dict:
    d = scope_defaults()
    return {
        "batch": batch,
        "goal": "",
        "allow_paths": [str(root)],
        "neutral_paths": [str(Path.home() / ".zcode"), str(Path.home() / ".claude")],
        "deny_paths": default_deny_paths(),
        "allow_cmd_prefixes": [],
        "boards": list(d.get("boards") or ["00", "01", "01.5", "02", "03", "04", "05", "06", "07"]),
        "anchor_every": int(d.get("anchor_every", 8)),
        "unmapped_warn_ratio": float(d.get("unmapped_warn_ratio", 0.3)),
        "capture": str(d.get("capture", "commands")),
        "inject": str(d.get("inject", "auto")),
    }


def load_scope(root: Path, batch: str) -> dict:
    scope = default_scope(root, batch)
    data = read_json(root / "_demands" / batch / "_scope.json", {})
    if isinstance(data, dict):
        scope.update(data)
    return scope


def load_state(root: Path, batch: str) -> dict:
    default = {
        "batch": batch, "calls": 0, "mapped": 0, "unmapped": 0, "warned": 0,
        "blocked": 0, "anchor_last": 0, "last_event_at": "", "signature": None,
        "attributed": 0, "unattributed": 0, "stage_blocks": 0,
        "read_files": [],
    }
    path = root / ".orionwarden" / "_hook_state.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except Exception as exc:  # noqa: BLE001
        append_log(root, f"state corrupt: {type(exc).__name__}: {exc}")
        data = {}
    if not isinstance(data, dict):
        append_log(root, "state corrupt: not an object")
        data = {}
    for k, v in default.items():
        data.setdefault(k, v)
    return data


def save_state(root: Path, state: dict) -> None:
    try:
        (root / ".orionwarden").mkdir(parents=True, exist_ok=True)
        write_json_atomic(root / ".orionwarden" / "_hook_state.json", state)
    except Exception:  # noqa: BLE001
        pass


def board_line(root: Path, batch: str) -> str:
    """从 _gate_report.json 提炼当前状态（只读，不跑校验）。"""
    rep = read_json(root / "_demands" / batch / "_gate_report.json", {})
    gates = rep.get("gates") or []
    if not gates:
        return "未检查（无 _gate_report.json）"
    first_fail = next((g for g in gates if g.get("status") in ("FAIL", "MISSING")), None)
    if first_fail:
        return f"待修板块 {first_fail.get('board')}（{first_fail.get('status')}）"
    return f"全绿（{sum(1 for g in gates if g.get('status') == 'PASS')}/{len(gates)}）"


def signed(root: Path, batch: str) -> bool:
    path = root / "_demands" / batch / "01.5_需求对标.md"
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return False
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^[ \t]*确认[ \t]*[:：][ \t]*\S.*?\s+\S*\d\S*[ \t]*$", line):
            return True
    return False


_DEMAND_MOD = None
_GATE_CACHE: dict[tuple, tuple] = {}
_LAST_DEGRADED: str = ""


def _mark_degraded(reason: str) -> None:
    """记录「门禁不可判」的最近原因（供 fail-open 告警 / fail-closed 拒绝）。"""
    global _LAST_DEGRADED
    _LAST_DEGRADED = reason


def fail_closed() -> bool:
    """严格模式：环境变量 ORIONWARDEN_FAIL_CLOSED=1，或 ~/.orionwarden/policy.json {"fail_closed": true}。"""
    v = os.environ.get("ORIONWARDEN_FAIL_CLOSED", "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    try:
        pol = read_json(state_dir() / "policy.json", {})
        return bool((pol or {}).get("fail_closed"))
    except Exception:  # noqa: BLE001
        return False


def demand_mod():
    """懒加载 demand.py（同仓库）；失败则降级为 None，钩子绝不因导入失败而崩。"""
    global _DEMAND_MOD
    if _DEMAND_MOD is not None:
        return _DEMAND_MOD or None
    try:
        tool_dir = Path(__file__).resolve().parents[1]
        if str(tool_dir) not in sys.path:
            sys.path.insert(0, str(tool_dir))
        # 第 3 期 E1：钩子只需门禁评估，直连 demand_gates 省 CLI 导入开销；
        # 旧布局（无拆分模块）回退 demand 入口。
        try:
            import demand_gates as mod  # noqa: E402
        except Exception:  # noqa: BLE001
            import demand as mod  # noqa: E402
        _DEMAND_MOD = mod
    except Exception:  # noqa: BLE001
        _DEMAND_MOD = False
    return _DEMAND_MOD or None


def batch_schema(batch_dir: Path) -> int:
    meta = read_json(batch_dir / "_batch.json", {})
    try:
        return max(1, int((meta or {}).get("schema") or 1))
    except (TypeError, ValueError):
        return 1


def _stamp(paths: list[Path]) -> tuple:
    out = []
    for p in paths:
        try:
            out.append((str(p), p.stat().st_mtime_ns))
        except OSError:
            out.append((str(p), -1))
    return tuple(out)


def gate_fails(root: Path, batch: str, board: str) -> list[str]:
    """按 demand.py 同一套门禁算 FAIL 规则；按文件 mtime 缓存，读类调用不重复算。"""
    bd = root / "_demands" / batch
    mod = demand_mod()
    if mod is None:
        _mark_degraded(f"{board} 门禁不可判：demand 模块加载失败")
        if board == "01.5":
            return [] if signed(root, batch) else ["db.signature"]
        return []
    paths = [bd / "_batch.json", bd / "01.5_需求对标.md", bd / "02_拆解.md",
             bd / "04_外部先例.md", bd / "05_方案与预验证.md",
             bd / "_brief_event.json", bd / "_confirmation.json", bd / "_restate_event.json"]
    key = (str(root), batch, board)
    stamp = _stamp(paths)
    cached = _GATE_CACHE.get(key)
    if cached and cached[0] == stamp:
        return list(cached[1])
    try:
        fails = mod.quick_gate_fails(board, bd, root)
    except Exception as exc:  # noqa: BLE001
        append_log(root, f"gate_fails {board}: {type(exc).__name__}: {exc}")
        _mark_degraded(f"{board} 门禁异常：{type(exc).__name__}")
        fails = []
    _GATE_CACHE[key] = (stamp, list(fails))
    return fails


def _brief_ok(bd: Path) -> bool:
    """简报是否可执行：decode_v1 批次同时要求 _brief_card.md 与事件指纹一致。"""
    event = read_json(bd / "_brief_event.json", {})
    if not event:
        return False
    meta = read_json(bd / "_batch.json", {})
    feats = meta.get("features") if isinstance(meta, dict) else None
    if "decode_v1" not in (feats or []):
        return True  # 旧批次：保留“有事件即可”的既有口径
    card = bd / "_brief_card.md"
    if not card.is_file():
        return False
    want = str((event or {}).get("card_sha256") or "")
    if not want:
        return False
    try:
        got = hashlib.sha256(card.read_bytes()).hexdigest()
    except OSError:
        return False
    return want == got


def stage_lock(root: Path, batch: str) -> dict:
    """P0-1 阶段锁：01.5 签核 → 02 大纲 → 开工简报；不在锁内就硬拦写/执行。
    schema 3 快路径：读 `_state.json`（stage_fingerprint 匹配即用，不 import demand）；
    指纹失效或旧批次才回退到 demand 门禁。"""
    global _LAST_DEGRADED
    _LAST_DEGRADED = ""
    fast = state_stage_lock(root, batch)
    if fast is not None:
        return fast
    bd = root / "_demands" / batch
    schema = batch_schema(bd)
    fails15 = gate_fails(root, batch, "01.5")
    fails02 = gate_fails(root, batch, "02")
    brief = _brief_ok(bd)
    return {
        "schema": schema,
        "signed_ok": not fails15,
        "signed_fails": fails15,
        "outline_ok": not fails02,
        "outline_fails": fails02,
        "brief_ok": brief,
        "exec_ok": (not fails15) and (not fails02) and (schema < 2 or brief),
        "write_ok": (not fails15) and (not fails02),
        "degraded": _LAST_DEGRADED,
    }


def state_stage_lock(root: Path, batch: str) -> dict | None:
    """schema 3 快路径：状态缓存与指纹匹配时直接给出阶段锁结果。"""
    if ledger is None:
        return None
    bd = root / "_demands" / batch
    st = ledger.load_state(bd)
    if not isinstance(st, dict):
        return None
    if int(st.get("schema") or 0) < ledger.SCHEMA or st.get("legacy"):
        return None
    if str(st.get("stage_fingerprint") or "") != ledger.stage_fingerprint(bd, TOOL_DIR, state_dir()):
        return None
    sg = st.get("stage_gates") or {}
    if "01.5" not in sg or "02" not in sg:
        return None
    fails15 = list(sg.get("01.5") or [])
    fails02 = list(sg.get("02") or [])
    brief = bool(st.get("brief_at")) and _brief_ok(bd)
    return {
        "schema": ledger.SCHEMA,
        "signed_ok": not fails15,
        "signed_fails": fails15,
        "outline_ok": not fails02,
        "outline_fails": fails02,
        "brief_ok": brief,
        "exec_ok": (not fails15) and (not fails02) and brief,
        "write_ok": (not fails15) and (not fails02),
        "degraded": "",
    }


def maybe_ledger_exec(root: Path, batch: str, payload: dict, tool: str,
                      kind: str, value: str) -> None:
    """首次执行/写入时落 `exec_started` / `write_started` 事件（只落一次）。"""
    if ledger is None:
        return
    bd = root / "_demands" / batch
    try:
        st = ledger.load_state(bd)
        if not isinstance(st, dict) or int(st.get("schema") or 0) < ledger.SCHEMA or st.get("legacy"):
            return
        if st.get("exec_started_at"):
            return
        if str(st.get("stage") or "") not in ("briefed", "executing"):
            return
        if kind == "command":
            event = "exec_started"
        elif tool in WRITE_TOOLS:
            event = "write_started"
        else:
            return
        ledger.append_event(
            bd, event, {"tool": tool, "kind": kind, "target": str(value)[:200]},
            session=str(payload.get("session_id") or ""), source="hook",
            tool_dir=TOOL_DIR, state_dir=state_dir(), timeout=2.0)
    except Exception:  # noqa: BLE001
        pass


def _dims(root: Path, batch: str) -> dict[str, str]:
    text = read_text_file(root / "_demands" / batch / "01.5_需求对标.md")
    out: dict[str, str] = {}
    for key in ("我理解你要什么", "我理解你不想要什么", "验收标准"):
        m = re.search(r"(?ms)^##[ \t]+[^\n]*" + re.escape(key) + r"[^\n]*\n(.*?)(?=^##[ \t]+|\Z)", text)
        body = m.group(1) if m else ""
        line = next((x.strip().lstrip("-*").strip() for x in body.splitlines()
                     if x.strip().lstrip("-*").strip()), "")
        out[key] = line[:60]
    return out


def _subitems(root: Path, batch: str) -> list[tuple[str, str]]:
    text = read_text_file(root / "_demands" / batch / "02_拆解.md")
    mod = demand_mod()
    if mod is not None:
        try:
            for header, rows in mod.parse_tables(text):
                if not any("子项" in h for h in header):
                    continue
                i_s = mod._col(header, "子项")
                i_m = mod._col(header, "判定")
                out: list[tuple[str, str]] = []
                for row in rows:
                    sid = (row[i_s] if i_s is not None and i_s < len(row) else "").strip()
                    m = re.match(r"[A-Za-z]+-?\d+", sid)
                    if not m:
                        continue
                    method = (row[i_m] if i_m is not None and i_m < len(row) else "").strip()
                    out.append((m.group(0), method))
                if out:
                    return out[:8]
        except Exception:  # noqa: BLE001
            pass
    rows = []
    for m in re.finditer(r"(?m)^\|[ \t]*([A-Za-z]+-?\d+)", text):
        rows.append((m.group(1), ""))
    return rows[:8]


def _attribute(root: Path, batch: str, kind: str, value: str) -> str:
    """把一次工具调用归属到 02 子项；归不上就返回空串（不再用路径白名单冒充关联）。"""
    bd = root / "_demands" / batch
    subitems = _subitems(root, batch)
    text = value or ""
    low = text.lower()
    for sid, method in subitems:
        for token in re.findall(r"[A-Za-z0-9_.\\/-]{4,}", method):
            if token.lower() in low:
                return sid
        if sid.lower() in low:
            return sid
    if kind == "path":
        try:
            p = Path(text).resolve()
            if str(p).startswith(str(bd.resolve())):
                return "批次文档"
        except Exception:  # noqa: BLE001
            pass
    return ""


def _under_batch(batch_dir: Path, value: str) -> bool:
    try:
        return str(Path(value).resolve()).startswith(str(batch_dir.resolve()))
    except Exception:  # noqa: BLE001
        return False


def read_required_refs(root: Path, batch: str) -> list[str]:
    """解析 00 必读清单里的引用文件（相对项目根）。"""
    text = read_text_file(root / "_demands" / batch / "00_必读核销.md")
    out: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"(?m)^[ \t]*[-*][ \t]*必读[ \t]*[:：][ \t]*(.+?)[ \t]*@L\d+[ \t]*::", text):
        p = m.group(1).strip().strip("`").strip('"').strip("'")
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def has_prediction_table(batch_dir: Path) -> bool:
    text = read_text_file(batch_dir / "05_方案与预验证.md")
    for line in text.splitlines():
        if "|" in line and ("预测" in line or "预期" in line) and "实测" in line:
            return True
    return False


def close_ready(batch_dir: Path) -> tuple[bool, list[str]]:
    """06 轻量检查：验收表 + 回写清单 + 人工项（与 demand check 同口径，但不跑全量）。"""
    text = read_text_file(batch_dir / "06_验收与销账.md")
    missing = []
    has_table = any("|" in line and "验收项" in line and "实测" in line for line in text.splitlines())
    if not has_table:
        missing.append("验收表")
    if not re.search(r"(?m)^[ \t]*[-*][ \t]*\S", text.split("## 回写", 1)[-1] if "## 回写" in text else ""):
        missing.append("回写清单")
    if "人工" not in text:
        missing.append("人工验收项")
    return (not missing, missing)


def read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return ""


def looks_like_execution(command: str) -> bool:
    low = command.lower()
    # demand.py 自身命令是流程维护，不是任务执行——永远放行（否则无法 restate/confirm/brief）
    # 含探针通道 probe-run：探针只在批次 _probe_runs/<候选> 隔离副本内执行，
    # 预算/副作用静态检查在 demand 侧完成，阶段锁显式放行该通道。
    if "demand.py" in low:
        return False
    return bool(re.search(r"(?:^|[\\/ ])(python|py|powershell|pwsh|node|npm|bash|sh)(?:\.exe)?\b|\.ps1\b|--execute\b", low))


def stage_label(root: Path, batch: str) -> str:
    """当前该做什么：不是让 agent 自己猜，而是按门禁状态说清卡在哪一板。"""
    lock = stage_lock(root, batch)
    if not lock["signed_ok"]:
        rule = lock["signed_fails"][0] if lock["signed_fails"] else "db.signature"
        return f"01.5 需求对标（未签核/待修：{rule}）"
    if not lock["outline_ok"]:
        rule = lock["outline_fails"][0] if lock["outline_fails"] else "bd"
        return f"02 大纲（未过：{rule}）"
    if lock["schema"] >= 2 and not lock["brief_ok"]:
        return "05 开工简报（未生成）"
    return "执行期（06/07 收尾）"


def context_text(root: Path, batch: str, scope: dict, state: dict,
                 kind: str = "", value: str = "") -> str:
    goal = (scope.get("goal") or "").strip() or "（未登记目标）"
    sig = "已签核" if signed(root, batch) else "未签核（先 restate→用户确认→confirm）"
    calls = state.get("calls", 0)
    attributed = state.get("attributed", 0)
    unattributed = state.get("unattributed", 0)
    outside = state.get("unmapped", 0)
    refs = read_required_refs(root, batch)
    read_set = set(state.get("read_files") or [])
    unread = [r for r in refs if norm_path(str(root / r)) not in read_set]
    read_line = f" ｜ 00 未读 {len(unread)}/{len(refs)}" if refs else ""
    dims = _dims(root, batch)
    subs = _subitems(root, batch)
    sub_line = "；".join(f"{sid} {method[:24]}" for sid, method in subs[:5]) or "（02 未填）"
    attr = _attribute(root, batch, kind, value) if kind else ""
    attr_line = f" ｜ 本次归属：{attr}" if attr else (" ｜ 本次未归属任何子项" if kind else "")
    want = dims.get("我理解你要什么") or goal
    notwant = dims.get("我理解你不想要什么") or "（未填）"
    accept = dims.get("验收标准") or "（未填）"
    return (
        f"【orionwarden】批次 {batch} ｜ 阶段：{stage_label(root, batch)} ｜ 01.5：{sig}{read_line}\n"
        f"需求：想要 {want} ｜ 不要 {notwant} ｜ 验收 {accept}\n"
        f"大纲：{sub_line}{attr_line}\n"
        f"边界：不写生产（{'、'.join(scope.get('deny_paths') or [])}）；范围外只提醒不拦截\n"
        f"调用：{calls} 次（归属子项 {attributed} / 未归属 {unattributed} / 范围外 {outside}）"
    )


def write_context_file(root: Path, batch: str, text: str) -> None:
    try:
        path = root / "_demands" / batch / "_context.md"
        path.write_text(text + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# 工具调用解析
# ---------------------------------------------------------------------------

def payload_get(payload: dict, *keys: str, default=""):
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return default


def normalize(payload: dict, event_override: str | None) -> dict:
    event = event_override or payload_get(payload, "hook_event_name", "event", "event_name", default="")
    raw_tool = str(payload_get(payload, "tool_name", "toolName", "tool", "name", default="") or "")
    tool = TOOL_ALIASES.get(raw_tool.lower(), raw_tool)
    tool_input = payload_get(payload, "tool_input", "toolInput", "input", "arguments", default={})
    tool_response = payload_get(payload, "tool_response", "toolResponse", "tool_result", "result", default={})
    prompt = payload_get(payload, "prompt", "user_prompt", "message", default="")
    cwd = payload_get(payload, "cwd", "working_directory", "cwd_path", default=os.getcwd())
    return {
        "event": str(event), "tool": str(tool or ""), "tool_input": tool_input if isinstance(tool_input, dict) else {"value": tool_input},
        "tool_response": tool_response, "prompt": str(prompt or ""), "cwd": str(cwd or os.getcwd()),
        "session_id": str(payload_get(payload, "session_id", "sessionId", default="") or ""),
        "raw": payload,
    }


def extract_target(tool: str, tool_input: dict) -> tuple[str, str]:
    """返回 (kind, value)：path / command / url / mcp / other。"""
    # DSH run_code：代码即命令位（可执行任意 Node/TS，必须纳入红线扫描）
    if tool_key(tool) in RUN_CODE_KEYS:
        code = tool_input.get("code") or tool_input.get("script") or tool_input.get("source") or ""
        if isinstance(code, str) and code:
            return "command", code
    # DSH desktop_*：target+args / steps[] 合成一行命令，供删除/路径扫描
    if tool_key(tool) in DESKTOP_KEYS:
        parts: list[str] = []

        def walk(node) -> None:
            if isinstance(node, str):
                parts.append(node)
            elif isinstance(node, (list, tuple)):
                for item in node:
                    walk(item)
            elif isinstance(node, dict):
                for item in node.values():
                    walk(item)

        walk(tool_input)
        return "command", " ".join(parts)
    # MCP 工具先于路径判定：参数可能是 {path:...}，需保留工具名做删除类识别
    if tool.lower().startswith("mcp"):
        try:
            return "mcp", json.dumps(tool_input, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return "mcp", str(tool_input)
    for key in ("file_path", "path", "target_file", "filePath", "pathname"):
        v = tool_input.get(key)
        if isinstance(v, str) and v:
            return "path", v
    for key in ("command", "cmd", "script"):
        v = tool_input.get(key)
        if isinstance(v, str) and v:
            return "command", v
    for key in ("url", "uri", "query"):
        v = tool_input.get(key)
        if isinstance(v, str) and v:
            return "url", v
    return "other", ""


def response_text(resp) -> str:
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        for key in ("stdout", "output", "text", "content", "result", "error", "stderr", "message"):
            v = resp.get(key)
            if isinstance(v, str) and v:
                return v
        try:
            return json.dumps(resp, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return str(resp)
    return str(resp)


def response_exit_code(resp):
    if isinstance(resp, dict):
        for key in ("exit_code", "exitCode", "code", "status_code", "returncode"):
            if key in resp:
                return resp.get(key)
    return None


def is_delete_command(command: str) -> bool:
    return any(re.search(pat, command, re.IGNORECASE) for pat in DELETE_HINTS)


def mentions_deny(command: str, deny: list[str]) -> str | None:
    low = norm_path(command)
    for item in deny:
        if norm_path(item) in low:
            return item
    return None


def classify(target_kind: str, value: str, scope: dict, tool: str = "") -> dict:
    allow = scope.get("allow_paths") or []
    neutral = scope.get("neutral_paths") or []
    deny = scope.get("deny_paths") or []
    info = {"mapped": False, "deny_hit": None, "delete": False}
    if target_kind == "path":
        if tool in READ_TOOLS:
            info["mapped"] = True  # 只读访问不计跑偏（读文档/记忆不等于方向漂移）
        else:
            info["mapped"] = is_under(value, allow) or is_under(value, neutral)
        info["deny_hit"] = next((d for d in deny if is_under(value, [d])), None)
        info["delete"] = False
    elif target_kind == "command":
        low = norm_path(value)
        # 无路径引用的命令（echo/ls/pwd…）视为中性，不参与"跑偏"统计；
        # 只有显式引用路径、且不在 allow/neutral 内才算未映射。
        has_path = bool(re.search(r"[a-zA-Z]:/|(?:^|[ \t])/|(?:^|[ \t])\.{1,2}/|~/", low))
        if has_path:
            info["mapped"] = (
                is_under(value, allow)
                or is_under(value, neutral)
                or any(norm_path(a) in low for a in allow)
            )
        else:
            info["mapped"] = True
        info["deny_hit"] = mentions_deny(value, deny)
        info["delete"] = is_delete_command(value)
    elif target_kind == "url":
        info["mapped"] = True
    elif target_kind == "mcp":
        info["mapped"] = True
        info["deny_hit"] = mentions_deny(value, deny)
        # MCP 删除类工具：工具名含 remove/delete/rm/unlink/prune/drop 且参数含路径 → 纳入红线
        info["delete"] = bool(re.search(r"(?i)(remove|delete|unlink|prune|drop|\brm\b)", tool)) and bool(
            re.search(r"(?i)(path|file|target|dir)", value))
    else:
        # 无路径/命令语义的工具（TodoWrite 等）视为中性，不参与跑偏统计
        info["mapped"] = True
    return info


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------

def emit_inject(event: str, text: str) -> str:
    if event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"):
        return json.dumps({
            "hookSpecificOutput": {"hookEventName": event, "additionalContext": text}
        }, ensure_ascii=False)
    if event == "Stop":
        return json.dumps({"systemMessage": text}, ensure_ascii=False)
    return ""


# ---------------------------------------------------------------------------
# 全局方法论卡（效 superpowers 的 SessionStart bootstrap，2026-11-25）
# ---------------------------------------------------------------------------
# 无 active 批次时原实现直接 return 0：未激活态强制力为 0（第三轮评估指出）。
# 这里在 SessionStart 注入一段短方法论卡（不是门禁、不拦任何调用），
# 让「没有批次的任务」也知道该走 /orion；开关：ORIONWARDEN_BOOTSTRAP=0
# 或 ~/.orionwarden/no-bootstrap。

BOOTSTRAP_FILE = Path(__file__).resolve().parents[1] / "templates" / "_bootstrap.md"
_BOOTSTRAP_FALLBACK = (
    "【orionwarden 全局提醒】若当前请求是任务：先澄清→复述→用户确认→大纲→调研→"
    "方案→简报→执行→verify→销账；不许手写签核。闲聊/单点问答可忽略。")


def bootstrap_enabled() -> bool:
    v = os.environ.get("ORIONWARDEN_BOOTSTRAP", "").strip().lower()
    if v in ("0", "false", "off", "no"):
        return False
    try:
        return not (state_dir() / "no-bootstrap").exists()
    except Exception:  # noqa: BLE001
        return True


def bootstrap_text() -> str:
    try:
        text = BOOTSTRAP_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text
    except OSError:
        pass
    return _BOOTSTRAP_FALLBACK


# ---------------------------------------------------------------------------
# 事件处理（纯函数化，便于测试）
# ---------------------------------------------------------------------------

def handle(event: str, payload: dict, cwd: str | None = None, project_root: Path | None = None) -> tuple[int, str, str]:
    """返回 (exit_code, stdout, stderr)。除窄红线外永远 0。"""
    started = time.perf_counter()
    root = project_root or find_project_root(cwd)
    if root is not None and (root / ".orionwarden" / "hooks-off").exists():
        return 0, "", ""
    if global_off():
        return 0, "", ""

    batch = active_batch(root) if root is not None else None
    batch_dir = (root / "_demands" / batch) if (root is not None and batch) else None
    if root is None or not batch or not batch_dir.is_dir():
        # 没有 active 批次：仍为用户「确认」原话取证（全局路由），但不注入上下文、不拦任何调用。
        if event == "UserPromptSubmit":
            route_prompt(payload, str(cwd or os.getcwd()), root)
        elif event == "SessionStart" and bootstrap_enabled():
            return 0, emit_inject(event, bootstrap_text()), ""
        return 0, "", ""

    scope = load_scope(root, batch)
    state = load_state(root, batch)
    state["last_event_at"] = now_iso()
    out, err, rc = "", "", 0
    ctx = context_text(root, batch, scope, state)

    if event == "SessionStart":
        write_context_file(root, batch, ctx)
        if scope.get("inject", "auto") != "none":
            out = emit_inject(event, ctx)

    elif event == "UserPromptSubmit":
        prompt = payload.get("prompt") or ""
        if prompt:
            ts = now_iso()
            digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            append_jsonl(batch_dir / "_prompts_inbox.jsonl", {
                "ts": ts, "sha256": digest, "text": prompt,
                "role": "user",
                "session_id": str(payload.get("session_id") or ""),
                "source": "batch_inbox",
                "sig": inbox_sig(ts, prompt),
            })
        write_context_file(root, batch, ctx)
        if scope.get("inject", "auto") != "none":
            out = emit_inject(event, ctx + "\n（本轮原话已入 _prompts_inbox.jsonl，写 01 时逐字取用，不要改写。）")

    elif event == "PreToolUse":
        tool = payload.get("tool") or ""
        kind, value = extract_target(tool, payload.get("tool_input") or {})
        info = classify(kind, value, scope, tool)
        state["calls"] = int(state.get("calls", 0)) + 1
        if kind:
            if _attribute(root, batch, kind, value):
                state["attributed"] = int(state.get("attributed", 0)) + 1
            else:
                state["unattributed"] = int(state.get("unattributed", 0)) + 1
        ctx = context_text(root, batch, scope, state, kind, value)  # 用最新计数（含本次）
        write_context_file(root, batch, ctx)  # 降级通道始终反映最新阶段

        # 窄红线：仅删除生产/受保护路径
        if info["delete"] and info["deny_hit"]:
            state["blocked"] = int(state.get("blocked", 0)) + 1
            rc = 2
            err = (f"orionwarden 红线：拒绝对受保护路径执行删除（{info['deny_hit']}）。"
                   f"如确需删除，请由机主手工执行。")
            append_jsonl(batch_dir / "_hook_events.jsonl", {
                "ts": now_iso(), "event": event, "tool": tool, "kind": kind,
                "target": value[:500], "decision": "block", "reason": "delete-protected",
                "subitem": _attribute(root, batch, kind, value),
            })
        else:
            warn = ""
            hint = ""
            # P0-1 阶段锁（硬拦，不是提醒）：
            #   01.5 未签核 / 02 大纲未过 → 禁止写项目代码与执行命令；
            #   schema v2 开工简报未生成 → 禁止执行；
            #   schema v2 调研计划未填 → 禁止联网检索。
            lock = stage_lock(root, batch)
            stage_block = ""
            degraded = str(lock.get("degraded") or "")
            if degraded:
                # 门禁不可判：fail-open 默认放行但显式告警；fail-closed 拒绝写/执行/联网
                if fail_closed() and (tool in WRITE_TOOLS or kind == "command" or tool in WEB_TOOLS):
                    stage_block = (f"护栏失效（fail-closed）：{degraded}——"
                                   "无法判定阶段锁，拒绝写/执行/联网；修好 demand 模块或设 "
                                   "ORIONWARDEN_FAIL_CLOSED=0 恢复 fail-open。")
                else:
                    warn = (f"护栏失效：{degraded}（fail-open 已放行；设 ORIONWARDEN_FAIL_CLOSED=1 "
                            "可改为拒绝）")
            elif kind == "command" and looks_like_execution(value) and not lock["exec_ok"]:
                if not lock["signed_ok"]:
                    stage_block = ("01.5 未签核且无对话证据链：先 restate → 用户回「确认」→ confirm；"
                                   "在此之前禁止执行命令。")
                elif not lock["outline_ok"]:
                    rule = lock["outline_fails"][0] if lock["outline_fails"] else "bd"
                    stage_block = f"02 大纲未过（{rule}）：先补齐大纲，再执行命令。"
                else:
                    stage_block = ("开工简报未生成或卡片未校验：先跑 demand.py brief，"
                                   "把 5 段用户卡片原样贴到对话后再执行。")
            elif (tool in WRITE_TOOLS) and not _under_batch(batch_dir, value) and not lock["write_ok"]:
                if not lock["signed_ok"]:
                    stage_block = "01.5 未签核：禁止写项目代码；先 restate → 用户确认 → confirm。"
                else:
                    rule = lock["outline_fails"][0] if lock["outline_fails"] else "bd"
                    stage_block = f"02 大纲未过（{rule}）：先补齐大纲，再写项目代码。"
            elif tool in WEB_TOOLS and lock["schema"] >= 2 and "pr.plan" in gate_fails(root, batch, "04"):
                stage_block = "04 调研计划未填：先写清查什么/为什么/去哪/预计几条，再联网检索。"
            if not stage_block:
                maybe_ledger_exec(root, batch, payload, tool, kind, value)
            if stage_block:
                state["blocked"] = int(state.get("blocked", 0)) + 1
                state["stage_blocks"] = int(state.get("stage_blocks", 0)) + 1
                rc = 2
                err = f"orionwarden 阶段锁：{stage_block}"
                append_jsonl(batch_dir / "_hook_events.jsonl", {
                    "ts": now_iso(), "event": event, "tool": tool, "kind": kind,
                    "target": value[:500], "decision": "block", "reason": "stage-lock",
                    "stage": stage_label(root, batch),
                    "subitem": _attribute(root, batch, kind, value),
                })
            elif info["mapped"]:
                state["mapped"] = int(state.get("mapped", 0)) + 1
            else:
                state["unmapped"] = int(state.get("unmapped", 0)) + 1
                # P1-3 噪音收敛：范围外**读类**只计数不提醒；写/命令类提醒但 5 分钟冷却
                _read_like = tool in ("Read", "Glob", "Grep") or tool.lower().startswith("read")
                _cool = (time.time() - float(state.get("unmapped_warn_ts") or 0)) >= 300
                if (not _read_like) and _cool:
                    warn = "该调用不在任务声明范围（_scope.allow_paths）内——确认是否跑偏（不拦截）。"
                    state["unmapped_warn_ts"] = time.time()
            if (not stage_block) and info["deny_hit"] and (tool in WRITE_TOOLS or kind in ("path", "command")):
                state["warned"] = int(state.get("warned", 0)) + 1
                warn = (warn + "\n" if warn else "") + \
                    f"目标位于生产/受保护路径（{info['deny_hit']}）——Phase 4 前只读，写入需机主批准。"

            # 04 外部先例：联网工具前注入四要素
            if (not stage_block) and tool in WEB_TOOLS:
                hint = "【先例四要素】来源/URL + 原文要点 + 适配性 + 核验状态；本会话未取回不得写『已核验』。"
            # 05 方案与预验证：执行类命令前检查预测-实测表
            if (not stage_block) and kind == "command" and looks_like_execution(value) and not has_prediction_table(batch_dir):
                hint = (hint + "\n" if hint else "") + \
                    "【05 预验证】未检测到预测-实测表：先补预测列（预期/验证命令/特征）再执行；执行后回填实测。"
            # pl.time 快照：首次执行类命令前把 05 存一份（只存一次；供 check 比对
            # "预测列是否在执行后被改动"——回填只动实测列，不影响预测签名）
            if (not stage_block) and kind == "command" and looks_like_execution(value):
                snap = batch_dir / "_05_pre_exec.md"
                f05 = batch_dir / "05_方案与预验证.md"
                if f05.is_file() and not snap.exists():
                    try:
                        import shutil as _sh
                        _sh.copy2(f05, snap)
                    except OSError:
                        pass

            anchor = ""
            every = int(scope.get("anchor_every") or 8)
            if every > 0 and state["calls"] - int(state.get("anchor_last", 0)) >= every:
                state["anchor_last"] = state["calls"]
                anchor = "【方向锚点】\n" + ctx

            combined = "" if stage_block else "\n".join(x for x in (warn, hint, anchor) if x)
            decision = "block" if stage_block else ("warn" if (warn or anchor) else ("hint" if hint else "allow"))
            if not stage_block:
                append_jsonl(batch_dir / "_hook_events.jsonl", {
                    "ts": now_iso(), "event": event, "tool": tool, "kind": kind,
                    "target": value[:500], "decision": decision,
                    "mapped": info["mapped"],
                    "subitem": _attribute(root, batch, kind, value),
                })
                if combined and scope.get("inject", "auto") != "none":
                    out = emit_inject(event, combined)

    elif event in ("PostToolUse", "PostToolUseFailure"):
        tool = payload.get("tool") or ""
        kind, value = extract_target(tool, payload.get("tool_input") or {})
        info = classify(kind, value, scope, tool)
        capture = str(scope.get("capture") or "commands")
        text = response_text(payload.get("tool_response"))
        raw = text.encode("utf-8", errors="replace")
        digest = hashlib.sha256(raw).hexdigest()
        sensitive = (kind == "path") and is_sensitive_target(value)
        excerpt = ""
        redacted = False
        # 默认只收命令类输出；Read/Glob/Grep 只留元数据（路径+sha+大小），不收文件内容
        capture_allowed = (tool in BASH_TOOLS) or (tool_key(tool) in RUN_CODE_KEYS)
        if capture == "all" or (capture == "commands" and capture_allowed):
            if not sensitive:
                clipped = text[:MAX_EXCERPT]
                excerpt = redact(clipped)
                redacted = excerpt != clipped
        if capture != "off":
            append_jsonl(batch_dir / "_evidence_inbox.jsonl", {
                "ts": now_iso(), "event": event, "tool": tool, "kind": kind,
                "target": value[:1000], "mapped": info["mapped"],
                "exit_code": response_exit_code(payload.get("tool_response")),
                "output_sha256": digest, "output_bytes": len(raw),
                "output_excerpt": excerpt, "excerpt_redacted": redacted,
                "sensitive_target": sensitive, "batch": batch,
            })
        if event == "PostToolUseFailure":
            append_jsonl(batch_dir / "_hook_events.jsonl", {
                "ts": now_iso(), "event": event, "tool": tool, "kind": kind,
                "target": value[:500], "decision": "observe-failure",
            })
        if tool in READ_TOOLS and kind == "path" and value:
            read_files = state.setdefault("read_files", [])
            nv = norm_path(value)
            if nv not in read_files and len(read_files) < 200:
                read_files.append(nv)

    elif event == "PermissionRequest":
        append_jsonl(batch_dir / "_hook_events.jsonl", {
            "ts": now_iso(), "event": event, "tool": payload.get("tool") or "",
            "decision": "observe",
        })

    elif event == "Stop":
        sig = signed(root, batch)
        state["signature"] = sig
        calls = int(state.get("calls", 0))
        unmapped = int(state.get("unmapped", 0))
        refs = read_required_refs(root, batch)
        read_set = set(state.get("read_files") or [])
        missing_reads = [r for r in refs if norm_path(str(root / r)) not in read_set]
        ready6, missing6 = close_ready(batch_dir)
        summary = {
            "ts": now_iso(), "batch": batch, "calls": calls,
            "mapped": int(state.get("mapped", 0)), "unmapped": unmapped,
            "unmapped_ratio": round((unmapped / calls), 3) if calls else 0.0,
            "warned": int(state.get("warned", 0)), "blocked": int(state.get("blocked", 0)),
            "signed": sig, "board_state": board_line(root, batch),
            "board_00_unread": len(missing_reads), "board_00_total": len(refs),
            "board_00_missing_sample": missing_reads[:5],
            "prediction_table": has_prediction_table(batch_dir),
            "board_06_ready": ready6, "board_06_missing": missing6,
        }
        try:
            write_json_atomic(batch_dir / "_hook_closeout.json", summary)
        except Exception:  # noqa: BLE001
            pass
        append_jsonl(batch_dir / "_hook_events.jsonl", {"ts": now_iso(), "event": "Stop", **summary})
        if scope.get("inject", "auto") != "none":
            out = emit_inject(event, (
                f"【orionwarden 收尾】批次 {batch}｜调用 {calls}（未映射 {unmapped}）｜"
                f"告警 {summary['warned']}｜红线 {summary['blocked']}｜"
                f"01.5 {'已' if sig else '未'}签核｜00 未读 {len(missing_reads)}/{len(refs)}｜"
                f"预测表 {'有' if summary['prediction_table'] else '无'}｜"
                f"06 {'齐' if ready6 else '缺:' + '/'.join(missing6)}｜{summary['board_state']}"
            ))

    save_state(root, state)

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    if elapsed_ms > 200:
        append_log(root, f"slow event {event}: {elapsed_ms}ms")
    return rc, out, err


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    event = None
    i = 0
    while i < len(args):
        if args[i] == "--event" and i + 1 < len(args):
            event = args[i + 1]
            i += 2
            continue
        i += 1
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:  # noqa: BLE001
        payload = {}
    try:
        normalized = normalize(payload, event)
        rc, out, err = handle(normalized["event"], normalized, normalized.get("cwd"))
    except Exception as exc:  # noqa: BLE001
        # 钩子自身故障：默认静默放行，只留痕；fail-closed 时 PreToolUse 拒绝
        try:
            root = find_project_root()
            if root:
                append_log(root, f"hook exception: {type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            pass
        try:
            if fail_closed() and event == "PreToolUse":
                sys.stderr.write(
                    "orionwarden 护栏失效（fail-closed）：钩子自身异常，拒绝本次工具调用。\n")
                return 2
        except Exception:  # noqa: BLE001
            pass
        return 0
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return rc


if __name__ == "__main__":
    sys.exit(main())
