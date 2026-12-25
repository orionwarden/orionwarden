#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand_common — orionwarden 共享基础设施（第 3 期 E1 自 demand.py 拆出）。

版本/路径/文本解析/检查上下文/受保护规则。boards/gates/cli 三层共用，
不依赖任何一层，避免循环导入。零第三方依赖。
"""

from __future__ import annotations

import argparse
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

try:  # schema 3 状态账本（同仓库单文件模块；缺失时退化为 legacy）
    import ledger_core as ledger  # noqa: E402
except Exception:  # noqa: BLE001
    ledger = None
try:  # 自我迭代（规则生命周期）
    import evolution_core as evolution  # noqa: E402
except Exception:  # noqa: BLE001
    evolution = None
try:  # 第 2 期 B4：统一轨迹
    import trajectory_core as trajectory  # noqa: E402
except Exception:  # noqa: BLE001
    trajectory = None

VERSION = "1.0.0-rc4"
TOOL_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = TOOL_DIR / "templates"
GATES_DIR = TOOL_DIR / "gates"

STAGES = ["00", "01", "01.5", "02", "03", "04", "05", "06", "07"]
# 07（经验回流）是新增板块：只有 _batch.json 的 boards 明确含 "07" 的批次才校验。
# 老批次不是"豁免"，而是 schema 里根本没有这块板（机主 2026-11-22 拍板，口径与 B 0161 §2.3 一致）。
LEGACY_STAGES = STAGES[:-1]

BATCH_RE = re.compile(r"(?i)^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _read_batch_meta(batch_dir: Path) -> dict:
    meta_path = batch_dir / "_batch.json"
    try:
        if meta_path.is_file():
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def batch_schema(batch_dir: Path) -> int:
    """批次 schema：2 = 新流程（大纲/调研计划/方案对比/对话签核），缺省 1 = 老 8 板。

    schema 只影响**新板块规则**，不改变老批次已有的门禁；adopt 的迁移批次保持 1。
    """
    meta = _read_batch_meta(batch_dir)
    try:
        return max(1, int(meta.get("schema") or 1))
    except (TypeError, ValueError):
        return 1


def batch_boards(batch_dir: Path) -> list[str]:
    """该批次应校验的板块清单（以 _batch.json.boards 为准；缺省=8 板老 schema）。"""
    raw: list[str] = []
    meta = _read_batch_meta(batch_dir)
    value = meta.get("boards") if isinstance(meta, dict) else None
    if isinstance(value, list):
        raw = [b for b in value if isinstance(b, str) and b in STAGES]
    if not raw:
        raw = list(LEGACY_STAGES)
    return [b for b in STAGES if b in raw]

PLACEHOLDERS = {
    "", "无", "n/a", "N/A", "NA", "待补", "待填", "待填写",
    "（待填写）", "(待填写)", "tbd", "TBD", "todo", "TODO", "…", "...",
}


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------

def _setup_stdio() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _read(path: Path) -> str:
    """读取文本：utf-8(-sig) → gbk → utf-8 兜底替换。"""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _read_json_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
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


def _norm_sha(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 全局批次注册表（P0 修复：orion 是全局工具，批次不必挪进当前项目也能取证）
# ---------------------------------------------------------------------------
# 背景：钩子按「会话 cwd 向上找 .orionwarden/_demands」判定项目根，而 CLI 用 --root。
# 两者不一致时（批次在 WorkBuddy、会话在别处），用户原话进不了批次 inbox，confirm 永远失败。
# 修复：init/restate/use 把 (root, batch, cwd) 登记到全局注册表；钩子在找不到 active 批次时，
# 按 cwd 匹配把 UserPromptSubmit 原话直接路由进对应批次 inbox。

def _state_dir() -> Path:
    """全局状态目录；ORIONWARDEN_STATE_DIR 可覆盖（测试隔离用）。"""
    env = os.environ.get("ORIONWARDEN_STATE_DIR")
    return Path(env).expanduser() if env else (Path.home() / ".orionwarden")


def _registry_path() -> Path:
    return _state_dir() / "registry.json"


def _scope_defaults() -> dict:
    """钩子/批次的默认 scope 参数单一来源（仓库根 scope_defaults.json）。"""
    data = _read_json_file(TOOL_DIR / "scope_defaults.json")
    return data if isinstance(data, dict) else {}


def _deny_paths() -> list[str]:
    """生产红线路径：env ORIONWARDEN_DENY_PATHS（os.pathsep 分隔）> ~/.orionwarden/deny_paths.json > 内置默认。"""
    env = os.environ.get("ORIONWARDEN_DENY_PATHS")
    if env:
        return [p for p in env.split(os.pathsep) if p.strip()]
    cfg = _read_json_file(_state_dir() / "deny_paths.json")
    if isinstance(cfg, dict):
        paths = cfg.get("paths")
        if isinstance(paths, list) and paths:
            return [str(p) for p in paths if str(p).strip()]
    return list(DEFAULT_DENY_PATHS)


def _register_batch(root: Path, batch: str) -> None:
    """登记/刷新批次 → cwd 的映射；死条目（批次目录已不存在）自动清理。失败不阻断主流程。"""
    try:
        p = _registry_path()
        entries: list[dict] = []
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            entries = list((data or {}).get("entries") or [])
        keep: list[dict] = []
        for e in entries:
            try:
                er = Path(str(e.get("root") or ""))
                eb = str(e.get("batch") or "")
                if not eb or not (er / "_demands" / eb).is_dir():
                    continue
            except Exception:  # noqa: BLE001
                continue
            if (str(e.get("root")), str(e.get("batch"))) != (str(root), batch):
                keep.append(e)
        keep.append({"root": str(root), "batch": batch, "cwd": os.getcwd(),
                     "ts": datetime.now().isoformat(timespec="seconds")})
        keep = keep[-50:]
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"entries": keep}, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass


def _mark_active(root: Path, batch: str) -> None:
    """把批次写成 .orionwarden/active（钩子按 active 批次接收用户原话）。

    restate 后立即调用：否则旧 active 批次会把用户的「确认」截走（E5）。
    这里不写 activate 账本事件；正式执行仍由 use 负责状态迁移。
    """
    try:
        ori = root / ".orionwarden"
        ori.mkdir(parents=True, exist_ok=True)
        _write_text_atomic(ori / "active", batch + "\n")
    except OSError:
        pass


def strip_comments(text: str) -> str:
    """去掉 HTML 注释（模板内的填写说明不计入判据）。"""
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def h2_sections(text: str) -> list[tuple[str, str]]:
    """按二级标题切分：返回 [(标题, 正文)]；H1 之前的内容忽略。"""
    out: list[tuple[str, str]] = []
    cur: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if cur is not None:
                out.append((cur, "\n".join(buf)))
            cur = m.group(1)
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out.append((cur, "\n".join(buf)))
    return out


def sec(sections: list[tuple[str, str]], *keys: str, exclude: tuple[str, ...] = ()) -> str | None:
    """取第一个标题包含任一 key（且不含 exclude 任一词）的二级节正文。"""
    for title, body in sections:
        if any(k in title for k in keys) and not any(x in title for x in exclude):
            return body
    return None


FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def fences(text: str) -> list[str]:
    return FENCE_RE.findall(text or "")


def lines_outside_fences(text: str) -> list[str]:
    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return out


def split_row(row: str) -> list[str]:
    """切表格行：支持代码内 \\| 转义，不按转义管道切分。"""
    s = row.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells = re.split(r"(?<!\\)\|", s)
    return [c.replace("\\|", "|").strip() for c in cells]


TABLE_SEP_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def parse_tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """解析 markdown 表格，返回 [(表头, 数据行)]。"""
    lines = text.splitlines()
    res: list[tuple[list[str], list[list[str]]]] = []
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|") and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1]):
            header = split_row(lines[i])
            rows: list[list[str]] = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(split_row(lines[j]))
                j += 1
            res.append((header, rows))
            i = j
        else:
            i += 1
    return res


def kv(block: str, key: str) -> str | None:
    """取『键：值』的值；值留空时只接受紧随其后的 fenced code 块（不吞下一行键名）。"""
    m = re.search(r"(?m)^[ \t]*(?:[-*][ \t]*)?%s[ \t]*[:：]+[ \t]*(.*)$" % re.escape(key), block)
    if not m:
        return None
    val = m.group(1).strip()
    if val:
        return val
    rest = block[m.end():].splitlines()
    i = 0
    while i < len(rest) and not rest[i].strip():
        i += 1
    if i >= len(rest) or not rest[i].strip().startswith("```"):
        return None
    buf: list[str] = []
    for line in rest[i + 1:]:
        if line.strip().startswith("```"):
            break
        buf.append(line)
    body = "\n".join(buf).strip()
    return body or None


def kv_any(block: str, keys: list[str]) -> str | None:
    for k in keys:
        v = kv(block, k)
        if v is not None:
            return v
    return None


def _val_ok(v: str | None) -> bool:
    return bool(v) and v.strip() not in PLACEHOLDERS


class Finding:
    __slots__ = ("rule", "message", "level")

    def __init__(self, rule: str, message: str, level: str = "fail"):
        self.rule = rule
        self.message = message
        self.level = level

    def to_dict(self) -> dict:
        return {"rule": self.rule, "level": self.level, "message": self.message}


# 第 3 期 E1：检查上下文显式化。跨板块校验通过 CheckContext 取同批次文件，
# 用 contextvars 承载（可重入、线程/异步隔离），不再用模块级可变全局。
@dataclass(frozen=True)
class CheckContext:
    batch_dir: "Path | None" = None
    schema: int = 1


_CTX: "contextvars.ContextVar[CheckContext]" = contextvars.ContextVar(
    "orionwarden_check_context", default=CheckContext())


def current_context() -> CheckContext:
    return _CTX.get()


def current_batch() -> "Path | None":
    return _CTX.get().batch_dir


def current_schema() -> int:
    return _CTX.get().schema


@contextmanager
def check_context(batch_dir: "Path | None", schema: int | None = None):
    """显式设置检查上下文；退出恢复上一层（嵌套 eval_gate 不串扰）。"""
    if schema is None:
        schema = batch_schema(batch_dir) if batch_dir is not None else 1
    token = _CTX.set(CheckContext(batch_dir=batch_dir, schema=schema))
    try:
        yield _CTX.get()
    finally:
        _CTX.reset(token)


def set_check_context(batch_dir: "Path | None", schema: int | None = None):
    """命令层设置上下文并返回 token（调用方负责 reset 或进程结束即弃）。"""
    if schema is None:
        schema = batch_schema(batch_dir) if batch_dir is not None else 1
    return _CTX.set(CheckContext(batch_dir=batch_dir, schema=schema))


def _batch_dir() -> "Path | None":
    return current_batch()


# schema 3 后新增能力用 features 开关：只影响新批次，旧批次不追溯。
DECODE_FEATURE = "decode_v1"
# 第 1 期 B1：结构化经验五字段只对带此 feature 的新批次校验，旧批次不追溯。
EXPERIENCE_FEATURE = "experience_v1"

# 受保护规则（与 evolution_core.PROTECTED_RULES 同步，meta_consistency 断言一致）：
# 永远 global 作用域、禁止降级/退役；gates 里给它写 domain scope 也会被忽略。
PROTECTED_RULES = frozenset({
    "db.signature", "db.confirm_evidence", "db.confirm_integrity", "db.confirm_sig",
    "db.state_order", "pl.exec_order", "cl.state_order", "cl.verify_matches_state",
    "cl.artifacts", "cl.judge_required", "bidu.read",
})

_DOMAIN_RE = re.compile(r"^[^\s:]{1,32}$")


def batch_domain(batch_dir: "Path | None" = None) -> str:
    """批次领域（_batch.json.domain，init --domain 写入）；旧批次无此字段返回 ""。"""
    bd = batch_dir or current_batch()
    if bd is None:
        return ""
    return str(_read_batch_meta(bd).get("domain") or "").strip()


def _rule_scope(rid: str, cfg) -> str:
    """规则作用域：global（缺省）或 domain:<类型>。受保护规则强制 global；
    非法 scope 值按 global 处理（不静默放宽到不校验）。"""
    if rid in PROTECTED_RULES or not isinstance(cfg, dict):
        return "global"
    raw = str(cfg.get("scope") or "global").strip()
    if raw.startswith("domain:") and _DOMAIN_RE.match(raw[7:]):
        return raw
    return "global"


def _batch_features(batch_dir: "Path | None" = None) -> set[str]:
    """读取 _batch.json.features；旧批次没有该字段时返回空集（不追溯）。"""
    bd = batch_dir or current_batch()
    if bd is None:
        return set()
    try:
        meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    feats = meta.get("features") if isinstance(meta, dict) else None
    return {str(x) for x in feats} if isinstance(feats, list) else set()


# 含糊验收词（01.5 与 06 共用；B 0158 剧场 T3：06 侧也曾漏判）
VAGUE_WORDS = ("要快", "好用", "稳定", "美观", "炫", "流畅", "符合最佳实践",
               "健壮", "高大上", "酷")
# 引用模式（B 0160 §4：『按 01.5 验收标准 3』里的 3 曾把含糊词洗白）
_CITE_RE = re.compile(
    r"01\.5|验收标准\s*#?\s*\d*|AC\d+|按[^，。；、]{0,20}验收标准[^，。；、]{0,12}"
    r"|见[^，。；、]{0,20}")
# 量化标记：带单位的数字或比较符；裸数字（编号/引用）不算量化
_QUANT_RE = re.compile(
    r"[≤≥<>]\s*\d|\d+\s*(?:ms|s|秒|%|次|行|个|pt|px|MiB|MB|KB|GB|条|项|张|处|万|k)\b"
    r"|p\d{2}\b|\d+\s*/\s*\d+", re.I)


def _is_quantified(cell: str) -> bool:
    """先剥离对 01.5/AC 的引用，再判量化（B 0160 §4 修法 ①+②）。"""
    return bool(_QUANT_RE.search(_CITE_RE.sub("", cell)))
# 空话子项动词（02 侧；标题含这些词且无具体产物标记 ⇒ bd.artifact）
SUBTASK_VAGUE = ("优化", "改进", "完善", "提升", "增强", "打磨", "梳理",
                 "更好", "好用", "搞定", "处理一下")


def _hook_web_targets() -> "list[str] | None":
    """钩子记录的联网目标（WebFetch/WebSearch 的 target）。
    返回 None = 无钩子数据（不可判，不报）；[] = 钩子在但本会话零联网。"""
    bd = _batch_dir()
    if bd is None:
        return None
    ev = bd / "_hook_events.jsonl"
    if not ev.is_file():
        return None
    targets: list[str] = []
    try:
        for line in ev.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            tool = str(item.get("tool"))
            t = str(item.get("target") or "")
            if not t:
                continue
            if tool in ("WebFetch", "WebSearch", "web_fetch", "web_search"):
                targets.append(t)
            elif tool == "Bash" and "curl" in t:
                # curl 也算联网取证（含 SSH 远端 curl：URL 在命令文本里）
                targets.extend(re.findall(r"https?://[^\s\"'`)]+", t))
    except OSError:
        return None
    return targets


def _read_batch_file(name: str) -> str:
    """读当前批次下的某板块文件（去注释、去空）；不存在返回空串。"""
    bd = _batch_dir()
    if bd is None:
        return ""
    p = bd / name
    if not p.is_file():
        return ""
    try:
        return strip_comments(_read(p))
    except OSError:
        return ""


def _hook_read_files() -> "list[str]":
    """从钩子产物里汇总"本会话读过的文件路径"（归一化）。

    来源优先级：_hook_closeout.json 的 read_files（显式列表），
    其次 _evidence_inbox.jsonl 里 event=PreToolUse 且 tool=Read 的 target。
    没有任何钩子数据 ⇒ 返回空列表（调用方按"无钩子数据"降级处理）。
    """
    bd = _batch_dir()
    if bd is None:
        return []
    paths: list[str] = []

    closeout = bd / "_hook_closeout.json"
    if closeout.is_file():
        try:
            data = json.loads(closeout.read_text(encoding="utf-8"))
            for key in ("read_files", "board_00_read", "read_paths"):
                v = data.get(key)
                if isinstance(v, list):
                    paths.extend(str(x) for x in v)
        except (ValueError, OSError):
            pass

    inbox = bd / "_evidence_inbox.jsonl"
    if inbox.is_file():
        try:
            for line in inbox.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if (ev.get("tool") == "Read" and ev.get("target")
                        and ev.get("event") in ("PreToolUse", "PostToolUse")):
                    paths.append(str(ev["target"]))
        except OSError:
            pass

    norm: list[str] = []
    for p in paths:
        s = p.replace("\\", "/").strip()
        if s:
            norm.append(s)
    return norm


def _same_path(a: str, b: str) -> bool:
    """宽松同路径判定：去引号/反斜杠归一/大小写不敏感/尾部匹配。"""
    na = a.replace("\\", "/").strip().strip("`'\"").lower()
    nb = b.replace("\\", "/").strip().strip("`'\"").lower()
    if not na or not nb:
        return False
    if na == nb:
        return True
    # 一方是另一方的后缀（read 目标常是绝对路径，必读清单常是相对路径）
    return na.endswith("/" + nb) or nb.endswith("/" + na)


def _has_hook_artifacts() -> bool:
    """当前批次是否有钩子产物（决定 00 真读校验是 FAIL 还是降级 WARN）。"""
    bd = _batch_dir()
    if bd is None:
        return False
    return ((bd / "_hook_closeout.json").is_file()
            or (bd / "_evidence_inbox.jsonl").is_file())



# ---------------------------------------------------------------------------
# 00 必读核销
# ---------------------------------------------------------------------------



def _write_text_atomic(path: Path, text: str) -> None:
    """原子写：临时文件 + os.replace，避免崩溃/断电留下半截状态。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_json(path: Path, data: dict) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _append_jsonl_rotating(path: Path, line: str) -> None:
    """追加一行 JSONL；文件超上限先轮转为 .1（只留一份旧档，防无界增长）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_file() and path.stat().st_size > JSONL_ROTATE_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


DEFAULT_DENY_PATHS = [
    r"D:\<生产项目>",
    r"D:\<旧项目>",
    r"D:\<测试项目>",
]

PROBE_OUTPUT_CAP = 20000  # _probes.jsonl 单条 stdout/stderr 存储上限（字符，头尾保留）
JSONL_ROTATE_BYTES = 4 * 1024 * 1024  # 与钩子 append_jsonl 同口径：超限轮转为 .1
