#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand.py — orionwarden 门禁交付流程 CLI（单文件，零第三方依赖）。

用法:
  python demand.py init   <批次> [--root 项目根] [--title 标题] [--domain 领域] [--force]
  python demand.py check  <批次> [--root 项目根] [--stage 02] [--strict]
  python demand.py status [--root 项目根]
  python demand.py decode <批次> [--root 项目根]  # 列中文口语坑位候选（供 01.5 解码表）
  python demand.py use    <批次> [--root 项目根] [--prep]   # 激活批次（--prep=未签核准备模式）
  python demand.py off    [--root 项目根]          # 停用当前批次
  python demand.py adopt  <批次> [--root 项目根]   # 旧批次迁移：补 01.5 骨架
  python demand.py upgrade <批次> [--root 项目根]  # 旧批次升到 schema v2（追加新板块骨架）
  python demand.py restate <批次> [--root 项目根]  # 在对话里输出 01.5 复述（复述证据落盘）
  python demand.py confirm <批次> [--root 项目根] [--name 名字]  # 用户对话里说“确认”后落签核
  python demand.py brief  <批次> [--root 项目根]   # 开工简报（大纲+调研计划+方案对比）
  python demand.py probe  <批次> [--root 项目根] [--id E1] -- <命令...>   # 固化命令+原始输出
  python demand.py table  <批次> [--root 项目根] [--measure rows.json] [--write]  # 预测-实测对表
  python demand.py close  <批次> [--root 项目根] [--strict]                # 销账检查（回写目标）

纪律（见 ORIONWARDEN-PLAN.md / ORIONWARDEN-ARCHITECTURE.md）:
  - 门禁默认告警：FAIL 只报告，不置 rc=1；--strict 才 rc=1（D2 先告警后强制）。
  - 硬停序列（schema v2）：01.5 未签核 → 禁止写项目代码/执行；02 大纲未过 → 同样禁止；
    开工简报未生成 → 禁止执行。钩子按同一口径硬拦，不只是提醒。
  - 零弹窗、零阻塞：只读写文件，不等待任何交互。
  - 校验结果落 <批次>/_gate_report.json，并在 _demands/_gate_log.jsonl 追加一行审计。
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import shlex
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


# 当前正在评估的批次目录（eval_gate 设置）。跨板块校验（如 01.5 读 01 原文、
# 00 读钩子 read_files、06 读 02 交付形态）通过它取同批次的其他文件，
# 避免给 8 个 check 函数都加参数。CLI 单线程顺序执行，无并发问题。
_CURRENT_BATCH: "Path | None" = None
# 当前批次 schema（eval_gate 设置）。schema 2 才启用大纲/调研计划/方案对比/对话签核规则。
_CURRENT_SCHEMA = 1


def _batch_dir() -> "Path | None":
    return _CURRENT_BATCH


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
    bd = batch_dir or _CURRENT_BATCH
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
    bd = batch_dir or _CURRENT_BATCH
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

def check_bidu(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []

    m = re.search(r"(?m)^[ \t]*改动类型[ \t]*[:：][ \t]*(.*)$", text)
    if not m or not m.group(1).strip():
        out.append(Finding("bidu.type", "改动类型未填写（配置/文档/代码/执行/数据…）"))

    refs = re.findall(r"(?m)^\s*[-*]\s*必读\s*[:：]\s*(.+)$", text)
    if not refs:
        out.append(Finding("bidu.list", "必读清单为空（至少一条：- 必读: 文件 @L行号 :: 规则要点）"))

    read_files = _hook_read_files()
    has_hook_env = _has_hook_artifacts()
    # 无钩子环境的人工豁免：00 里一行「已读声明: <文件>」= 用户/agent 显式声明读过。
    # 有钩子环境时以钩子记录为准（声明不能覆盖「钩子判定未读」）。
    read_decl: list[str] = []
    for m in re.finditer(r"(?m)^\s*[-*]?\s*已读声明\s*[:：]\s*(.+)$", text):
        read_decl.append(m.group(1).strip())
    hook_missing: list[str] = []
    bd0 = _batch_dir()
    if bd0 is not None:
        try:
            co = json.loads((bd0 / "_hook_closeout.json").read_text(encoding="utf-8"))
            hook_missing = [str(x) for x in (co.get("board_00_missing_sample") or [])]
        except (OSError, ValueError):
            hook_missing = []
    for raw in refs:
        mm = re.match(r"\s*(.+?)\s*@L(\d+)\s*::\s*(.*)$", raw)
        if not mm:
            out.append(Finding("bidu.ref_format", f"引用格式无法解析：{raw.strip()[:100]}"))
            continue
        p = mm.group(1).strip().strip("`").strip('"').strip("'")
        ln = int(mm.group(2))
        essence = mm.group(3).strip()
        fp = Path(p) if os.path.isabs(p) else (root / p)
        if not fp.is_file():
            out.append(Finding("bidu.ref_missing", f"引用文件不存在：{p}"))
            continue
        lines = _read(fp).splitlines()
        if ln < 1 or ln > len(lines):
            out.append(Finding("bidu.line", f"{p}@L{ln} 超界（文件共 {len(lines)} 行）"))
        elif not lines[ln - 1].strip():
            out.append(Finding("bidu.line", f"{p}@L{ln} 是空行"))
        if not essence:
            out.append(Finding("bidu.essence", f"{p}@L{ln} 缺少 :: 之后的规则要点"))
        # P0-2（效 proof-loop 的 mechanical gate）：清单列了必读，会话必须真读过。
        # 判定源优先用钩子 closeout 的未读清单（权威）；否则按 evidence Read 记录；
        # 无钩子环境降级 WARN（可移植）。
        if any(_same_path(x, p) for x in hook_missing):
            out.append(Finding(
                "bidu.read",
                f"必读清单列了 {p}，但钩子 closeout 判定本会话未读（board_00_missing）——"
                "没读过就核销 = 剧场式完成"))
        elif has_hook_env:
            if not read_files or not any(_same_path(rf, p) for rf in read_files):
                out.append(Finding(
                    "bidu.read",
                    f"必读清单列了 {p}，但本会话无有效 Read 记录（钩子 read_files）"))
        elif any(_same_path(d, p) for d in read_decl):
            pass  # 无钩子环境 + 已读声明 ⇒ 视为已声明（不产生 finding）
        else:
            out.append(Finding(
                "bidu.read_unverifiable",
                f"无钩子记录，无法验证 {p} 是否真读过"
                "（建议安装钩子；或在 00 里新增一行『已读声明: <该文件>』显式声明）",
                "warn"))

    sections = h2_sections(text)
    what = sec(sections, "我要做什么")
    if not what or len(what.strip()) < 8:
        out.append(Finding("bidu.what", "『我要做什么』为空或过短"))
    not_what = sec(sections, "我不做什么", "边界")
    if not not_what or len(not_what.strip()) < 4:
        out.append(Finding("bidu.not_what", "『我不做什么（边界）』为空——必须至少一条边界声明"))
    return out


# ---------------------------------------------------------------------------
# 01 需求原文
# ---------------------------------------------------------------------------

def _inbox_key() -> bytes:
    """可选：宿主侧签核密钥（ORIONWARDEN_INBOX_KEY）。未配置则返回空。"""
    return (os.environ.get("ORIONWARDEN_INBOX_KEY") or "").encode("utf-8")


def _inbox_sig(ts: str, text: str, key: bytes) -> str:
    """inbox 记录签名：HMAC-SHA256(key, ts + NUL + text)。与钩子侧同口径。"""
    if not key:
        return ""
    return hmac.new(key, f"{ts}\x00{text}".encode("utf-8"), hashlib.sha256).hexdigest()


def _sig_ok(record: dict, key: bytes) -> bool:
    sig = str(record.get("sig") or "")
    if not sig or not key:
        return False
    want = _inbox_sig(str(record.get("ts") or ""), str(record.get("text") or ""), key)
    return hmac.compare_digest(sig, want)


def _inbox_prompts(inbox: Path) -> list[str]:
    """读 _prompts_inbox.jsonl 里的用户原话（坏行跳过）。"""
    prompts: list[str] = []
    if not inbox.is_file():
        return prompts
    try:
        for line in inbox.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = str(ev.get("text") or "")
            if t:
                prompts.append(t)
    except OSError:
        return []
    return prompts


def _verbatim_extra_sources(bd: Path, text: str) -> list[Path]:
    """01 显式声明的跨批次原话来源：`来源：…/_prompts_inbox.jsonl`（限 _demands 内）。"""
    out: list[Path] = []
    root = bd.parent.parent
    for m in re.finditer(r"来源\s*[:：]\s*([^\s`（）()\"'<>]+?_prompts_inbox\.jsonl)", text):
        rel = m.group(1).replace("\\", "/")
        p = Path(rel)
        cands = [p] if p.is_absolute() else [
            root / rel.lstrip("/"),
            root / "_demands" / rel.lstrip("/"),
            bd.parent / rel.lstrip("/"),
            bd / rel.lstrip("/"),
        ]
        for c in cands:
            try:
                rc = c.resolve()
            except OSError:
                continue
            if rc.is_file() and rc.name == "_prompts_inbox.jsonl" and "_demands" in rc.parts:
                if rc not in out:
                    out.append(rc)
                break
    return out


def check_req(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    sections = h2_sections(text)

    verbatim = sec(sections, "需求原文")
    if not any(block.strip() for block in fences(verbatim or "")):
        out.append(Finding("req.verbatim", "需求原文代码块为空——必须逐字粘贴用户原话"))

    background = sec(sections, "背景口径", "背景")
    if not background or len(background.strip()) < 8:
        out.append(Finding("req.background", "背景口径为空或过短（需与原文分区）"))

    accept = sec(sections, "验收标准")
    if accept is None or not accept.strip():
        out.append(Finding("req.quant", "验收标准缺失"))
    elif not re.search(r"\d", accept):
        out.append(Finding("req.quant", "验收标准未含任何数字/可测判据（只有『做好』不算）"))

    # 剧场反例 #7：01 原文与钩子记录的用户原话不一致（原话被改写/未逐字粘贴）
    bd = _batch_dir()
    # 凭据提示：需求原文含疑似凭据字面量 ⇒ 01 应脱敏（不抄进证据链）
    _secrets = _secret_like("\n".join(fences(verbatim or "")) or (verbatim or ""))
    if _secrets:
        out.append(Finding(
            "req.secret_hint",
            f"需求原文含 {len(_secrets)} 处疑似凭据字面量（密码/账户/token 等）——"
            "01/01.5 不应抄录凭据：改为「凭据由机主经安全渠道提供」，避免进入证据链", "warn"))
    if bd is not None:
        verbatim_text = "\n".join(fences(verbatim or ""))
        if verbatim_text.strip():
            prompts: list[str] = []
            sources = [bd / "_prompts_inbox.jsonl"]
            # 跨批次溯源：01 显式写「来源：<批次>/_prompts_inbox.jsonl」时按该文件比对
            sources += _verbatim_extra_sources(bd, text)
            for inbox in sources:
                prompts += _inbox_prompts(inbox)
            if prompts:
                def _nz(s: str) -> str:
                    return re.sub(r"\s+", "", s)
                nv = _nz(verbatim_text)
                if not any(nv in _nz(p) or _nz(p) in nv for p in prompts):
                    out.append(Finding(
                        "req.verbatim_sha",
                        "01 需求原文与钩子记录的用户原话不匹配（原话可能被改写/未逐字粘贴）"
                        "——逐字取用 _prompts_inbox.jsonl 的 text；"
                        "跨批次引用请在 01 标注「来源：<批次>/_prompts_inbox.jsonl」", "warn"))
    return out


# ---------------------------------------------------------------------------
# 01.5 需求对标（含签核 = 唯一硬停）
# ---------------------------------------------------------------------------

def _ledger_state_or_error() -> tuple[dict | None, str]:
    """读 schema 3 状态并校验事件链；返回 (state, error)。"""
    if ledger is None:
        return None, "ledger_core 不可用"
    bd = _batch_dir()
    if bd is None:
        return None, "无法定位批次目录"
    st = ledger.load_state(bd)
    if not isinstance(st, dict):
        return None, "缺少 _state.json（schema 3 批次必须由 CLI 产生状态）"
    ok, err = ledger.verify_chain(bd)
    if not ok:
        return st, f"事件链损坏：{err}"
    return st, ""


def _ledger_duibiao_findings(text: str) -> list[Finding]:
    out: list[Finding] = []
    bd = _batch_dir()
    st, err = _ledger_state_or_error()
    if st is None or err:
        out.append(Finding("db.state_order", f"状态账本不可用：{err or '缺少 _state.json'}"))
        return out
    if st.get("legacy"):
        return out  # 旧批次迁移：历史事实不可重建，不追溯顺序
    stage = str(st.get("stage") or "")
    if stage not in ("signed", "prep", "briefed", "executing", "verified", "judged", "closed"):
        out.append(Finding("db.state_order", f"状态机未签核：stage={stage or '(none)'}"))
    restate = _read_json_file(bd / "_restate_event.json") if bd else {}
    if restate and str(st.get("restate_sha") or "") != str(restate.get("sha256") or ""):
        out.append(Finding("db.state_order", "状态机 restate_sha 与 _restate_event.json 不一致"))
    conf = _read_json_file(bd / "_confirmation.json") if bd else {}
    sig = st.get("signature") or {}
    if conf and (str(sig.get("name") or "") != str(conf.get("name") or "")
                 or str(sig.get("date") or "") != str(conf.get("date") or "")):
        out.append(Finding("db.state_order", "状态机签名与 _confirmation.json 不一致（已签核证据不可互证）"))
    return out


def _ledger_plan_findings(text: str) -> list[Finding]:
    out: list[Finding] = []
    bd = _batch_dir()
    st, err = _ledger_state_or_error()
    if st is None or err or st.get("legacy"):
        return out
    stage = str(st.get("stage") or "")
    if stage in ("executing", "verified", "judged", "closed") and not st.get("brief_at"):
        out.append(Finding(
            "pl.exec_order",
            f"stage={stage} 但状态机无 brief 事件——执行/验收前没有锁定 05 预测表"))
    if st.get("brief_at") and st.get("exec_started_at") \
            and str(st["exec_started_at"]) < str(st["brief_at"]):
        out.append(Finding("pl.exec_order", "exec_started 早于 brief——执行发生在简报之前"))
    brief = _read_json_file(bd / "_brief_event.json") if bd else {}
    if brief and (st.get("brief_components") or {}) != (brief.get("components") or {}):
        out.append(Finding("pl.exec_order", "状态机 brief 组件与 _brief_event.json 不一致（简报后被改）"))
    return out


def _ledger_close_findings(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    bd = _batch_dir()
    st, err = _ledger_state_or_error()
    if st is None or err:
        out.append(Finding("cl.state_order", f"状态账本不可用：{err or '缺少 _state.json'}"))
        return out
    if st.get("legacy"):
        return out
    stage = str(st.get("stage") or "")
    if stage not in ("verified", "judged", "closed"):
        out.append(Finding("cl.state_order",
                           f"未通过 verify 就销账：stage={stage or '(none)'}"
                           f"（允许 verified/judged/closed）"))
    if st.get("verify_at") and st.get("exec_started_at") \
            and str(st["verify_at"]) < str(st["exec_started_at"]):
        out.append(Finding("cl.state_order", "verify_at 早于 exec_started——验收发生在执行之前"))
    if bd and (bd / VERIFY_REPORT).is_file():
        if str(st.get("verify_report_sha") or "") != _sha_file(bd / VERIFY_REPORT):
            out.append(Finding(
                "cl.verify_matches_state",
                "状态机 verify_report_sha 与当前 _verify_report.json 不一致——报告被改或未重跑 verify"))
    artifacts = st.get("artifacts") or {}
    wb = sec(h2_sections(text), "回写") or ""
    missing: list[str] = []
    changed: list[str] = []
    for raw in re.findall(r"`([^`]+)`", wb):
        p = raw.strip()
        if not re.search(r"[./\\]", p) or bd is None:
            continue
        entry = _resolve_entry(bd, root, p)
        if not entry.get("exists"):
            continue
        if p not in artifacts:
            missing.append(p)
        elif str(artifacts[p].get("sha256") or "") != str(entry.get("sha256") or ""):
            changed.append(p)
    if missing:
        out.append(Finding("cl.artifacts", f"产物未登记到状态账本：{'、'.join(missing[:3])}"))
    if changed:
        out.append(Finding("cl.artifacts", f"产物在 verify 后变更：{'、'.join(changed[:3])}——重跑 verify"))
    return out


def _check_decode_v1(text: str, req_text: str) -> list[Finding]:
    """decode_v1：中文口语解码表 + 需求原子表 + 模型可执行性自检。

    只对 `_batch.json.features` 含 decode_v1 的新批次生效；旧批次零影响。
    """
    out: list[Finding] = []
    sections = h2_sections(text)

    # 1) 中文口语解码表
    d_header, d_rows = _section_table(text, "中文口语解码")
    d_body = sec(sections, "中文口语解码") or ""
    if d_header is None or not d_rows:
        out.append(Finding(
            "db.decode",
            "缺少〔中文口语解码〕表——先把 01 原文里影响实现的口语表达逐条翻译成"
            "“原话|类型|字面|真实意图|精准化表述|依据|处理”"))
    else:
        d_idx = {k: _col(d_header, k) for k in ("原话", "类型", "精准化", "处理")}
        if any(v is None for v in d_idx.values()):
            out.append(Finding(
                "db.decode", "〔中文口语解码〕表头缺列：至少需要 原话|类型|精准化表述|处理"))
        else:
            for n, row in enumerate(d_rows, 1):
                miss = _nonempty(row, d_idx)
                if miss:
                    out.append(Finding(
                        "db.decode", f"解码表第 {n} 行缺：{'/'.join(miss)}——每行都要写清怎么翻译"))
            # 真实意图/依据是质量列：缺了只提示，不直接判死
            for n, row in enumerate(d_rows, 1):
                for k in ("真实意图", "依据"):
                    i = _col(d_header, k)
                    if i is not None and i < len(row) and not row[i].strip():
                        out.append(Finding(
                            "db.decode", f"解码表第 {n} 行『{k}』为空——补一句依据或推断", "warn"))

    candidates = _decode_candidates(_requirement_body(req_text))
    if candidates and d_body:
        covered = sum(1 for c in candidates if str(c.get("phrase") or "") in d_body)
        if covered == 0:
            shown = "、".join(str(c.get("phrase")) for c in candidates[:5])
            out.append(Finding(
                "db.cjk_scan",
                f"01 原文命中 {len(candidates)} 个口语坑位（{shown}…），解码表一个都没覆盖——"
                "先跑 demand.py decode <批次> 看候选，再逐条翻译"))
        elif covered < max(1, (len(candidates) + 1) // 2):
            out.append(Finding(
                "db.cjk_scan_partial",
                f"解码表只覆盖 {covered}/{len(candidates)} 个口语候选——"
                "至少把高影响的省略/指代/黑话/隐含约束写进去", "warn"))

    # 2) 需求原子表
    a_header, a_rows = _section_table(text, "需求原子")
    atoms: list[str] = []
    if a_header is None or not a_rows:
        out.append(Finding(
            "db.atoms",
            "缺少〔需求原子〕表——把解码结果写成 ≥3 条“谁/场景/动作/对象/产出/验收”的可执行需求"))
    else:
        a_idx = {k: _col(a_header, k) for k in ("ID", "精准需求", "来源", "验收判据", "状态", "执行语义")}
        if any(v is None for v in a_idx.values()):
            out.append(Finding(
                "db.atoms",
                "〔需求原子〕表头缺列：需要 ID|精准需求|来源|验收判据|状态|执行语义"))
        else:
            for n, row in enumerate(a_rows, 1):
                if row and row[a_idx["ID"]].strip():
                    atoms.append(row[a_idx["ID"]].strip())
                miss = _nonempty(row, a_idx)
                if miss:
                    out.append(Finding(
                        "db.atoms", f"原子表第 {n} 行缺：{'/'.join(miss)}"))
            if len(atoms) < 3:
                out.append(Finding(
                    "db.atoms", f"需求原子只有 {len(atoms)} 条（至少 3 条）——"
                    "拆到每条都能单独验收"))

    # 3) 模型可执行性自检
    m_header, m_rows = _section_table(text, "模型可执行性")
    if m_header is None or not m_rows:
        out.append(Finding(
            "db.model_ready",
            "缺少〔模型可执行性自检〕表——每个原子写“如果让我执行，我会怎么做”；"
            "模型读不懂的点必须变成问题/显式假设"))
    else:
        m_idx = {k: _col(m_header, k) for k in ("原子", "我会怎么做", "结论")}
        if any(v is None for v in m_idx.values()):
            out.append(Finding(
                "db.model_ready", "〔模型可执行性自检〕表头缺列：需要 原子|我会怎么做|结论"))
        else:
            seen_atoms = {row[m_idx["原子"]].strip() for row in m_rows if row}
            missing = [a for a in atoms if a not in seen_atoms]
            if missing:
                out.append(Finding(
                    "db.model_ready", f"模型自检未覆盖原子：{'、'.join(missing[:6])}"))
            need_def = 0
            for n, row in enumerate(m_rows, 1):
                action = row[m_idx["我会怎么做"]].strip() if m_idx["我会怎么做"] < len(row) else ""
                conclusion = row[m_idx["结论"]].strip() if m_idx["结论"] < len(row) else ""
                if not action or action in ("无", "-", "—"):
                    out.append(Finding(
                        "db.model_ready", f"自检第 {n} 行没有写“我会怎么做”——空着不算理解"))
                if "需定义" in conclusion or "待定义" in conclusion:
                    need_def += 1
            pending = len(re.findall(r"\[\s*待澄清", text))
            if need_def and pending < need_def:
                out.append(Finding(
                    "db.model_ready",
                    f"有 {need_def} 个原子标了“需定义”，但 01.5 只有 {pending} 条 [待澄清]——"
                    "每个模型读不懂的点都要落成问题或显式假设"))
    return out


def check_duibiao(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    sections = h2_sections(text)

    # ---- 澄清扫描节（P0-1 / 效 spec-kit clarify：9 类扫描的落点）----
    clarify = sec(sections, "澄清扫描", "歧义扫描")
    if clarify is None:
        out.append(Finding(
            "db.clarify", "缺少〔澄清扫描〕节——先按 9 类（功能/数据/交互/非功能/集成/"
            "边界/约束/术语/完成信号）标 Clear|Partial|Missing，再按 Impact×Uncertainty 最多提 5 问",
            "warn"))

    # ---- 术语与效果参照（P0-1 核心：专有名词必须"先搜后确认"）----
    terms_sec = sec(sections, "术语", "效果参照")
    term_rows = []
    if terms_sec is not None:
        for header, rows in parse_tables(terms_sec):
            if any("词" in h for h in header):
                term_rows = rows
                break

    req_text = _read_batch_file("01_需求原文.md")
    if DECODE_FEATURE in _batch_features():
        out.extend(_check_decode_v1(text, req_text))
    candidates = _term_candidates(req_text)
    if candidates:
        if terms_sec is None:
            out.append(Finding(
                "db.term_anchor",
                f"需求含 {len(candidates)} 个专有词/效果词（{('、'.join(candidates[:5]))}"
                f"{'…' if len(candidates) > 5 else ''}），但 01.5 无〔术语与效果参照〕节——"
                "专有词必须 agent **先搜索**给出权威解释+效果规格，再请用户确认",
                "warn"))
        else:
            covered = "\n".join(" | ".join(term_rows_i) if isinstance(term_rows_i, list)
                                else str(term_rows_i) for term_rows_i in term_rows) + terms_sec
            missing = [c for c in candidates if c.lower() not in covered.lower()]
            if missing:
                out.append(Finding(
                    "db.term_anchor",
                    f"术语节未覆盖：{'、'.join(missing[:5])}——每个专有词一行："
                    "词 | 搜到的权威解释+来源URL | 效果规格 | 用户确认(是/否)",
                    "warn"))
            else:
                no_src = []
                for row in term_rows:
                    joined = " | ".join(row)
                    has_src = bool(re.search(r"(https?://|来源|搜到|询问用户|用户指定)", joined, re.I))
                    if not has_src:
                        no_src.append(row[0] if row else "?")
                if no_src:
                    out.append(Finding(
                        "db.term_anchor",
                        f"术语行缺来源（须含 URL 或『来源/搜到/用户指定』）：{'、'.join(no_src[:5])}",
                        "warn"))

    # ---- 未决项必须显式标记（效 spec-kit 的 NEEDS CLARIFICATION）----
    if re.search(r"\[\s*待澄清", text):
        out.append(Finding(
            "db.clarify_mark", "存在 [待澄清: ...] 未决项——逐条与用户确认后再销案", "warn"))

    # ---- 含糊验收（效 spec-kit 的 Misc: ambiguous adjectives）----
    ac_body = sec(sections, "验收标准") or ""
    for line in ac_body.splitlines():
        for kw in VAGUE_WORDS:
            if kw in line and not _is_quantified(line):
                out.append(Finding(
                    "db.vague",
                    f"验收标准含含糊表述『{kw}』且该行无量化：{line.strip()[:60]}"
                    "——转成可执行形式（给定/执行/期望）后再签核", "warn"))
                break

    # ---- 变更行结构化（P1-2：变更#N | 日期 | 内容 | 确认人）----
    chg_nums = [int(m) for m in re.findall(r"变更\s*#\s*(\d+)", text)]
    if chg_nums:
        expected = list(range(1, len(chg_nums) + 1))
        if sorted(chg_nums) != expected:
            out.append(Finding(
                "db.changes",
                f"变更编号不连续（期望 1..{len(chg_nums)}，实际 {sorted(chg_nums)}）——"
                "格式：变更#N | 日期 | 内容 | 确认人", "warn"))

    # ---- 验收标准冻结（P1-2 / 效 proof-loop freeze AC）----
    ac_sec = sec(sections, "验收标准") or ""
    cur_ac_sha = hashlib.sha256(
        re.sub(r"\s+", " ", ac_sec).strip().encode("utf-8")).hexdigest()[:16]
    bd = _batch_dir()
    frozen = None
    if bd is not None:
        try:
            meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
            frozen = meta.get("ac_sha256")
        except (OSError, ValueError):
            frozen = None
    if frozen and frozen != cur_ac_sha:
        has_change = bool(re.search(r"变更\s*#\s*\d+", text))
        if not has_change:
            out.append(Finding(
                "db.ac_frozen",
                "验收标准在冻结（签核）后被改动，且无变更记录行——"
                "任何验收标准变更必须新增『变更#N | 日期 | 内容 | 确认人』", "warn"))

    # ---- 原有四维 + 签核 ----
    dims = [
        ("db.dim_want", "我理解你要什么"),
        ("db.dim_notwant", "我理解你不想要什么"),
        ("db.dim_accept", "验收标准"),
        ("db.dim_doubt", "疑点"),
    ]
    for rule, key in dims:
        body = sec(sections, key)
        if body is None:
            out.append(Finding(rule, f"缺少维度『{key}』"))
        elif len(body.strip()) < 8:
            out.append(Finding(rule, f"维度『{key}』内容为空或过短"))

    signed = False
    for line in lines_outside_fences(text):
        if re.match(r"^[ \t]*确认[ \t]*[:：][ \t]*(\S.*?)[ \t]+(\S*\d\S*)[ \t]*$", line):
            signed = True
            break
    if not signed:
        out.append(Finding("db.signature", "缺少签核行（代码块外）：确认：<名字> <日期> —— 唯一强制门"))

    # schema v2 / P0-3：签核必须有“对话证据链”——先 restate，用户回“确认”，再 confirm 落盘。
    # 老批次（schema 1）不追溯，避免把已在跑的批次一夜判红。
    if _CURRENT_SCHEMA >= 2:
        bd = _batch_dir()
        if bd is None:
            out.append(Finding("db.confirm_evidence", "无法定位批次目录，签核证据无法核对"))
        else:
            ev = _read_json_file(bd / "_confirmation.json")
            restate = _read_json_file(bd / "_restate_event.json")
            if not ev:
                out.append(Finding(
                    "db.confirm_evidence",
                    "无 _confirmation.json：签核必须由 demand.py confirm 落盘（先 restate→用户回确认）"))
            else:
                prompt_sha = str(ev.get("prompt_sha256") or "")
                inbox = _read_jsonl(bd / "_prompts_inbox.jsonl")
                if not prompt_sha or not any(str(x.get("sha256") or "") == prompt_sha for x in inbox):
                    out.append(Finding(
                        "db.confirm_evidence",
                        "confirmation 里的用户原话 sha 不在 _prompts_inbox.jsonl——不是本会话真实回复"))
                if not restate or str(ev.get("restate_sha256") or "") != str(restate.get("sha256") or ""):
                    out.append(Finding(
                        "db.confirm_evidence",
                        "confirmation 找不到对应 _restate_event.json——没有先复述就签核"))
                sig = re.search(r"(?m)^[ \t]*确认[ \t]*[:：][ \t]*(.*?)[ \t]+(\S+)[ \t]*$", text)
                if not sig or sig.group(1) != str(ev.get("name") or "") \
                        or sig.group(2) != str(ev.get("date") or ""):
                    out.append(Finding(
                        "db.confirm_evidence",
                        "签核行与 confirmation 记录不一致（名字/日期对不上）"))
                # 会话归属（2026-11-24 二轮）：批次被绑定到某个会话时，签核原话必须来自同一会话
                bind = _read_json_file(bd / "_route_session.json")
                bound = str((bind or {}).get("session_id") or "")
                sid = str(ev.get("session_id") or "")
                if bound and sid and sid != bound:
                    out.append(Finding(
                        "db.confirm_evidence",
                        f"签核原话的会话（{sid}）与批次绑定会话（{bound}）不一致——"
                        "别的会话的『确认』不能签核本批次；请在本会话重跑 restate→确认"))
                elif not sid:
                    out.append(Finding(
                        "db.session_unverified",
                        "签核原话无 session_id（宿主未提供或旧记录）——无法证明会话归属", "warn"))
                # 签核记录完整性（2026-11-26）：正文哈希必须自洽；来源/签名是可选加固
                key = _inbox_key()
                prompt_text = str(ev.get("prompt_text") or "")
                if prompt_text and prompt_sha:
                    if hashlib.sha256(prompt_text.encode("utf-8")).hexdigest() != prompt_sha:
                        out.append(Finding(
                            "db.confirm_integrity",
                            "confirmation 的 prompt_text 与 prompt_sha256 不一致——签核记录被改过"))
                matched = [x for x in inbox
                           if str(x.get("sha256") or "") == prompt_sha
                           and str(x.get("ts") or "") == str(ev.get("prompt_ts") or "")]
                if not matched:
                    matched = [x for x in inbox if str(x.get("sha256") or "") == prompt_sha]
                for rec in matched[:1]:
                    rec_text = str(rec.get("text") or "")
                    if hashlib.sha256(rec_text.encode("utf-8")).hexdigest() != prompt_sha:
                        out.append(Finding(
                            "db.confirm_integrity",
                            "inbox 记录的 text 与 sha256 字段不一致——记录被篡改"))
                    if _CURRENT_SCHEMA >= 3 and str(rec.get("source") or "") not in (
                            "batch_inbox", "global_route"):
                        out.append(Finding(
                            "db.confirm_source",
                            f"inbox 记录来源不是钩子（source={rec.get('source')!r}）", "warn"))
                    if key and not _sig_ok(rec, key):
                        out.append(Finding(
                            "db.confirm_sig",
                            "已配置 ORIONWARDEN_INBOX_KEY，但签核原话无有效 HMAC 签名"))
            if _CURRENT_SCHEMA >= 3:
                out.extend(_ledger_duibiao_findings(text))
    return out


_TERM_ALLOW = {
    "api", "ui", "ux", "nas", "json", "http", "https", "html", "css", "js",
    "python", "python3", "py3", "python2", "node", "nodejs", "node20", "npm",
    "git", "url", "md5", "sha", "sha256", "rc", "cli", "ide", "sdk", "app",
    "ok", "todo", "id", "ios", "android", "windows", "linux", "mac",
    "github", "claude", "zcode", "dsh", "orionwarden",
    "templates", "gates", "strict", "config", "service", "server", "client",
    "init", "check", "status", "use", "off", "adopt", "probe", "table",
    "close", "stats", "demand", "readme", "changelog", "agayes", "hello",
    "world", "example", "demo", "test", "tests", "build", "dist", "docs",
    "spec", "plan", "task", "tasks", "phase",
}


def _secret_like(req_text: str) -> list[str]:
    """需求原文里的疑似凭据字面量（密码/口令/token/账户/API key 后的值）。
    这些词不得进入术语候选（凭据不该被抄进证据链），由 req.secret_hint 提示脱敏。"""
    body = "\n".join(fences(req_text)) or req_text
    vals: list[str] = []
    pat = re.compile(
        r"(?:密码|口令|token|secret|password|api[ _-]?key|账户|账号)\s*[:：]\s*([^\s，。；、]+)",
        re.I)
    for m in pat.finditer(body):
        v = m.group(1).strip().strip("`'\"").rstrip(".,;:)，。）")
        if len(v) >= 4:
            vals.append(v)
    return vals


def _term_candidates(req_text: str) -> list[str]:
    """从 01 原文提取需要"先搜后确认"的专有词/效果词候选。

    来源：①引号内片段 ②英文/驼峰短语 ③『像/参考/类似/仿』后的词。
    过滤：常见技术词白名单、纯数字、过短片段。去重保序。
    """
    if not req_text:
        return []
    body = "\n".join(fences(req_text)) or req_text
    cands: list[str] = []

    # ① 引号内（中英文引号都算）
    for m in re.finditer(r"[\"“'‘]([^\"”'’\n]{2,40})[\"”'’]", body):
        s = m.group(1).strip()
        if s and not re.search(r"[，。；、：!！?？]", s):
            cands.append(s)

    # ② 英文/驼峰短语：多词短语 / 大驼峰 / 含大写混合（B-508/S3 编号）/
    #    **长度≥4 的纯小写词**（prisma/vite 这类工具名——白名单外的技术词
    #    值得替用户搜一次；白名单内的常见词/python3 不追）。
    for m in re.finditer(r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_\-]*(?: [A-Za-z][A-Za-z0-9_\-]*){0,4})", body):
        s = m.group(1).strip()
        if len(s) < 2:
            continue
        multi_word = " " in s
        camel = bool(re.search(r"[a-z][A-Z]", s))
        mixed = bool(re.search(r"[A-Z]", s)) and (
            bool(re.search(r"[-_]", s)) or bool(re.search(r"[A-Za-z]\d", s)))
        plain_lower = bool(re.fullmatch(r"[a-z][a-z0-9_\-]{3,20}", s))
        if multi_word or camel or mixed or plain_lower:
            cands.append(s)

    # ③ 『像/参考/类似/仿』后的名词片段（到标点或"那样/一样"为止，避免整句变术语）
    for m in re.finditer(r"(?:像|参考|类似|仿)([^，。；、\n]{2,30})", body):
        s = m.group(1).strip()
        s = re.split(r"那样|一样|似的|的风格|风格|的", s)[0].strip()
        if 2 <= len(s) <= 16:
            cands.append(s)

    seen: set[str] = set()
    out: list[str] = []
    _secret_skip = {v.lower() for v in _secret_like(req_text)}
    for c in cands:
        c = c.strip().strip("“”\"'‘’`")
        key = c.lower()
        if len(c) < 2 or key in _TERM_ALLOW or key in seen or key in _secret_skip:
            continue
        # 多词短语首词在白名单（"phase 1" 的 phase）⇒ 视为常见短语不追踪
        if " " in c and c.split()[0].lower() in _TERM_ALLOW:
            continue
        if re.fullmatch(r"[\d\W_]+", c):
            continue
        # 纯小写且 ≤3 字母的普通词不追踪（如 and/for/the 类噪音）
        if re.fullmatch(r"[a-z]{1,3}", c):
            continue
        seen.add(key)
        out.append(c)
    return out[:12]


# ---------------------------------------------------------------------------
# 中文口语解码（decode_v1）：从“非专业口语”里找出会改变实现的表达
# ---------------------------------------------------------------------------

# 类型只是提示，不要求用户懂术语；每类都给可执行示例。
_DECODE_RULES: list[tuple[str, re.Pattern[str]]] = [
    # 先长后短：省略/歧义的具体句式优先于泛指的“还是/都”
    ("省略", re.compile(
        r"(再改一下|改一下|弄一下|搞一下|优化一下|看一下|处理一下|调一下|整一下|"
        r"还是不行|不对|不是这个|换成|去掉|加上|删掉|挪到|放到|继续|接着|顺便|一起)")),
    ("隐含约束", re.compile(
        r"(照旧|按上次|按老规矩|跟之前一样|跟上次一样|别影响|不要动|不能改|必须兼容|"
        r"线上|生产|顺便|另外|同时|记得|注意|最好别|原则上|尽量别|"
        r"别搞太复杂|差不多就行|你懂的|看着办|都行|随便)")),
    ("黑话", re.compile(
        r"(对齐|闭环|抓手|颗粒度|打法|赋能|落地|跑通|跑批|对板|走查|复盘|沉淀|拉齐|"
        r"打通|串起来|上云|灰度|回滚|熔断|降级|限流|埋点|大盘|口径|水位|阈值|链路|"
        r"下游|中台|服务化|平台化|组件化|解耦|兜底|组合拳|矩阵|生态|势能|心智|体感|"
        r"爽点|痛点|痒点|刚需|伪需求|显化|对标)")),
    ("指代", re.compile(
        r"(这个|那个|它|它们|上面|下面|刚才|之前|上次|原来|原样|老样子|照样|照旧|"
        r"同样|还是|这边|那边|这里|那里)")),
    ("委婉", re.compile(
        r"(能不能|可不可以|帮我看看|你看|你觉得|行不行|可以吗|方便的话|有时间的话|"
        r"尽量|最好|原则上|差不多就行|你懂的|随便|都行|看着办)")),
    ("模糊量词", re.compile(
        r"(快一点|更快|要快|速度快|慢一点|好看|漂亮|稳定|流畅|大气|高级|简洁|清晰|"
        r"方便|好用|靠谱|安全|便宜|贵|多一点|少一点|几个|一些|一点|稍微|差不多|"
        r"大概|左右|尽快|尽量|最好|主要|大部分|少量|多一些)")),
    ("歧义", re.compile(r"(不是.{0,12}而是|不用.{0,12}用|先.{0,12}再|和/或|或者)")),
]

_DECODE_TYPE_ORDER = {
    "省略": 0, "指代": 1, "黑话": 2, "隐含约束": 3,
    "模糊量词": 4, "委婉": 5, "歧义": 6,
}
_SENT_BREAK = re.compile(r"[。！？；\n]")


def _requirement_body(text: str) -> str:
    """只取〔需求原文〕节的 fenced 正文；避免把标题/背景里的词当口语坑位。"""
    sections = h2_sections(text)
    body = sec(sections, "需求原文")
    if body is None:
        return text
    return "\n".join(fences(body)) or body


def _decode_sentence(body: str, start: int, end: int) -> str:
    """截取命中词所在句，最多 48 字；用于在解码表里保留上下文。"""
    left = 0
    for m in _SENT_BREAK.finditer(body, 0, start):
        left = m.end()
    m = _SENT_BREAK.search(body, end)
    right = m.start() if m else len(body)
    frag = body[left:right].strip()
    if len(frag) > 48:
        pos = start - left
        frag = frag[max(0, pos - 16):max(0, pos - 16) + 48]
    return frag or body[start:end]


def _decode_candidates(req_text: str) -> list[dict]:
    """从 01 需求原文抽取“口语坑位”候选。

    返回 [{"phrase": 命中词, "type": 类型, "context": 所在句}]，按出现顺序去重。
    这是给 agent 的草稿，不是自动判定；agent 仍要写真实意图/精准化表述。
    """
    body = "\n".join(fences(req_text)) or req_text
    if not body.strip():
        return []
    matches: list[tuple[int, int, str, str]] = []
    for typ, pat in _DECODE_RULES:
        for m in pat.finditer(body):
            phrase = m.group(1).strip()
            if not phrase:
                continue
            matches.append((m.start(), m.end(), phrase, typ))
    # 同一片段被多类命中：取更长，再按类型优先级；位置重叠只保留一个
    matches.sort(key=lambda x: (x[0], -(x[1] - x[0]), _DECODE_TYPE_ORDER.get(x[3], 9)))
    kept: list[tuple[int, int, str, str]] = []
    seen: set[tuple[int, str]] = set()
    for start, end, phrase, typ in matches:
        if any(not (end <= s or start >= e) for s, e, _p, _t in kept):
            continue
        key = (start, phrase)
        if key in seen:
            continue
        seen.add(key)
        kept.append((start, end, phrase, typ))
    out: list[dict] = []
    for start, end, phrase, typ in kept:
        out.append({
            "phrase": phrase,
            "type": typ,
            "context": _decode_sentence(body, start, end),
        })
        if len(out) >= 20:
            break
    return out


# ---------------------------------------------------------------------------
# 02 拆解
# ---------------------------------------------------------------------------

def _find_table_with(text: str, *keys: str):
    for header, rows in parse_tables(text):
        if all(any(k in h for h in header) for k in keys):
            return header, rows
    return None


def _col(header: list[str], key: str) -> int | None:
    for i, h in enumerate(header):
        if key in h:
            return i
    return None


NODE_RE = re.compile(r"([A-Za-z]+-?\d+)")


def _section_text(text: str, *keys: str) -> "str | None":
    """先精确匹配标题，再退回包含匹配——避免『模块』误抓『模块验收』。"""
    sections = h2_sections(text)
    for title, body in sections:
        if any(k == title.strip() for k in keys):
            return body
    return sec(sections, *keys)


def _section_table(text: str, *keys: str):
    body = _section_text(text, *keys)
    if body is None:
        return None, None
    for header, rows in parse_tables(body):
        return header, rows
    return None, None


def _nonempty(row: list[str], idx: dict[str, "int | None"]) -> list[str]:
    return [k for k, i in idx.items() if not (row[i].strip() if i is not None and i < len(row) else "")]


def _check_outline_v2(text: str) -> list[Finding]:
    """schema v2 / P0-2：02 必须是“大纲与框架”，不是一张测试清单。

    模块划分 / 文件结构 / 接口与数据流 / 执行顺序 / 模块验收 / 失败止损 / 工具计划
    七项缺一即 FAIL；工具计划里的“已告知用户”必须为 是——对应 P0-5 的预告纪律。
    """
    out: list[Finding] = []
    sections = h2_sections(text)

    header, rows = _section_table(text, "模块划分", "模块")
    if header is None or not rows:
        out.append(Finding("bd.outline.modules", "缺少〔模块划分〕表（模块|职责|产物|对应子项，至少 2 行）"))
    else:
        idx = {k: _col(header, k) for k in ("模块", "职责", "产物", "对应子项")}
        if any(v is None for v in idx.values()):
            out.append(Finding("bd.outline.modules", "〔模块划分〕表头缺列：需要 模块|职责|产物|对应子项"))
        elif len(rows) < 2:
            out.append(Finding("bd.outline.modules", "模块少于 2 个——单模块任务也要写清边界"))
        else:
            for n, row in enumerate(rows, 1):
                miss = _nonempty(row, idx)
                if miss:
                    out.append(Finding("bd.outline.modules", f"模块表第 {n} 行缺：{'/'.join(miss)}"))

    files_body = _section_text(text, "文件结构", "目录结构", "文件与目录")
    if files_body is None or not any(len([x for x in b.splitlines() if x.strip()]) >= 3
                                     for b in fences(files_body)):
        out.append(Finding("bd.outline.files", "缺少〔文件/目录结构〕（fenced 代码块内至少 3 行树）"))

    if_body = _section_text(text, "接口", "数据流")
    ih, irows = _section_table(text, "接口与数据流", "接口", "数据流")
    if if_body is None or ih is None or not irows:
        out.append(Finding("bd.outline.iface", "缺少〔接口与数据流〕表（接口/数据|从|到|格式或契约）"))
    else:
        if not any(("接口" in h or "数据" in h) for h in ih):
            out.append(Finding("bd.outline.iface", "〔接口与数据流〕表头需含 接口/数据 列"))
        for n, row in enumerate(irows, 1):
            if len([c for c in row if c.strip()]) < 2:
                out.append(Finding("bd.outline.iface", f"接口表第 {n} 行信息不足（至少写 从→到）"))

    order_body = _section_text(text, "执行顺序", "顺序与依赖")
    if order_body is None:
        out.append(Finding("bd.outline.order", "缺少〔执行顺序〕（按 S 编号写 1. 2. 3.）"))
    else:
        steps = re.findall(r"(?m)^\s*(?:\d+[.、)]|[-*])\s+\S+", order_body)
        if len(steps) < 2:
            out.append(Finding("bd.outline.order", "执行顺序少于 2 步"))
        _h, srows = _section_table(text, "子项与判定方法", "子项")
        expected = [m.group(1) for row in (srows or [])
                    for m in [NODE_RE.match(row[0] if row else "")] if m]
        missing = [s for s in expected if s not in order_body]
        if missing:
            out.append(Finding("bd.outline.order", f"执行顺序漏了子项：{'、'.join(missing)}"))

    ah, arows = _section_table(text, "模块验收", "验收")
    if ah is None or not arows:
        out.append(Finding("bd.outline.accept", "缺少〔模块验收〕表（模块|验收判据|证据/命令）"))
    else:
        idx = {k: _col(ah, k) for k in ("模块", "验收", "证据")}
        if any(v is None for v in idx.values()):
            out.append(Finding("bd.outline.accept", "〔模块验收〕表头缺列：模块|验收判据|证据/命令"))
        for n, row in enumerate(arows, 1):
            miss = _nonempty(row, {k: v for k, v in idx.items() if v is not None})
            if miss:
                out.append(Finding("bd.outline.accept", f"模块验收第 {n} 行缺：{'/'.join(miss)}"))

    fail_body = _section_text(text, "失败与止损", "失败", "止损")
    if fail_body is None or not re.search(r"(?m)^\s*(?:\d+[.、)]|[-*])\s+[^\n]{4,}", fail_body):
        out.append(Finding("bd.outline.failfast", "缺少〔失败与止损〕（至少 1 条可执行止损动作）"))

    th, trows = _section_table(text, "工具与命令计划", "工具")
    if th is None or not trows:
        out.append(Finding("bd.tools_plan", "缺少〔工具与命令计划〕表（工具/命令|用途|所属模块|已告知用户）"))
    else:
        idx = {k: _col(th, k) for k in ("工具", "用途", "所属模块", "已告知")}
        if any(v is None for v in idx.values()):
            out.append(Finding("bd.tools_plan", "〔工具与命令计划〕表头缺列：工具/命令|用途|所属模块|已告知用户"))
        for n, row in enumerate(trows, 1):
            miss = _nonempty(row, {k: v for k, v in idx.items() if v is not None})
            if miss:
                out.append(Finding("bd.tools_plan", f"工具计划第 {n} 行缺：{'/'.join(miss)}"))
            announce = row[idx["已告知"]] if idx.get("已告知") is not None and idx["已告知"] < len(row) else ""
            if announce.strip() not in ("是", "已告知", "yes", "YES", "Y"):
                out.append(Finding(
                    "bd.tools_announced",
                    f"工具计划第 {n} 行『已告知用户』不是 是——动手前必须先向用户报计划"))
    return out


def check_breakdown(text: str, root: Path) -> list[Finding]:
    out = _check_breakdown_core(text, root)
    if _CURRENT_SCHEMA >= 2:
        out.extend(_check_outline_v2(text))
    return out


def _check_breakdown_core(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    found = _find_table_with(text, "子项", "判定方法", "失败特征", "依赖")
    if not found:
        out.append(Finding("bd.table", "子项表缺失或表头不含 子项/判定方法/失败特征/依赖 四列"))
        return out
    header, rows = found
    if not rows:
        out.append(Finding("bd.table", "子项表无数据行"))
        return out

    idx = {k: _col(header, k) for k in ("子项", "判定方法", "失败特征", "依赖")}
    width = len(header)
    nodes: dict[str, list[str]] = {}
    for n, row in enumerate(rows, 1):
        cells = {k: (row[i] if i is not None and i < len(row) else "") for k, i in idx.items()}
        if len(row) < width:
            cells = {k: (row[i] if i is not None and i < len(row) else "") for k, i in idx.items()}
        empty = [k for k, v in cells.items() if not v.strip()]
        if empty:
            out.append(Finding("bd.cell", f"第 {n} 行四要素不齐：缺 {'/'.join(empty)}"))
            continue
        # 剧场 #6（B 0158 T5）：空话子项——标题只有"优化/改进/更好"类动词，
        # 没有任何具体产物标记（文件/路径/数字/命令）⇒ 无法验收"改了什么"
        title = cells["子项"]
        if any(w in title for w in SUBTASK_VAGUE) \
                and not re.search(r"\d|`|[/\\]|\.\w{2,6}\b", title):
            out.append(Finding(
                "bd.artifact",
                f"第 {n} 行子项「{title[:24]}」是空话（无具体产物/量化）——"
                "写清改哪个文件/模块或产出什么（路径/命令/断言），或标『人工』", "warn"))
        node_m = NODE_RE.match(cells["子项"])
        if not node_m:
            continue
        dep_text = cells["依赖"].strip()
        deps = [] if dep_text in ("无", "无。", "-", "—") else NODE_RE.findall(dep_text)
        nodes[node_m.group(1)] = deps

    if nodes and any(nodes.values()):
        color: dict[str, int] = {}

        def dfs(u: str, stack: list[str]) -> list[str] | None:
            color[u] = 1
            stack.append(u)
            for v in nodes.get(u, []):
                if color.get(v, 0) == 0:
                    cyc = dfs(v, stack)
                    if cyc:
                        return cyc
                elif color.get(v) == 1:
                    return stack[stack.index(v):] + [v]
            stack.pop()
            color[u] = 2
            return None

        for node in list(nodes):
            if color.get(node, 0) == 0:
                cyc = dfs(node, [])
                if cyc:
                    out.append(Finding("bd.cycle", f"依赖存在环：{' → '.join(cyc)}"))
                    break
    elif nodes:
        out.append(Finding("bd.cycle_unknown", "依赖列未解析出 S 编号依赖边（无环校验跳过）", "warn"))
    return out


# ---------------------------------------------------------------------------
# 03 定位证据
# ---------------------------------------------------------------------------

def check_evidence(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    sections = h2_sections(text)
    asserts_body = sec(sections, "断言")
    if asserts_body is None:
        out.append(Finding("ev.assertions", "缺少『断言』区"))
        asserts_body = ""

    asserts = re.findall(r"(?m)^\s*[-*]?\s*\[(E\d+)\]\s*(.*)$", asserts_body)
    if not asserts:
        out.append(Finding("ev.assertions", "断言列表为空（至少一条 [E#]）"))
    for eid, desc in asserts:
        if not desc.strip():
            out.append(Finding("ev.assertion_text", f"{eid} 缺断言正文（只写编号不算）"))

    blocks_body = sec(sections, "证据块", "证据")
    if blocks_body is None:
        out.append(Finding("ev.blocks", "缺少『证据块』区"))
        blocks_body = ""

    blocks: dict[str, list[str]] = {}
    cur: str | None = None
    for line in blocks_body.splitlines():
        m = re.match(r"^\s*\[?(E\d+)\]?\s*$", line)
        if m:
            cur = m.group(1)
            blocks[cur] = []
        elif cur is not None:
            blocks[cur].append(line)

    for eid, _ in asserts:
        blines = blocks.get(eid)
        if blines is None:
            out.append(Finding("ev.block_missing", f"{eid} 无对应证据块"))
            continue
        btext = "\n".join(blines)
        cmd = kv(btext, "命令")
        output = kv(btext, "输出")
        if not _val_ok(cmd):
            out.append(Finding("ev.command", f"{eid} 缺命令留档"))
        if not _val_ok(output):
            out.append(Finding("ev.output", f"{eid} 缺原始输出"))
        elif not re.search(r"\d", output or ""):
            out.append(Finding("ev.verifiable", f"{eid} 输出无可核验要素（无数字/sha/状态读数，『实测通过』不算）"))

    if "锁态" not in text:
        out.append(Finding("ev.lock", "未登记锁态/环境（无锁也应写明）", "warn"))
    return out


# ---------------------------------------------------------------------------
# 04 外部先例
# ---------------------------------------------------------------------------

def _split_h3(text: str) -> list[tuple[str, str]]:
    """按 ### 切先例条目；条目正文在下一个 ## 标题处截断（不吞后续章节）。"""
    parts = re.split(r"(?m)^###[ \t]+", text)
    res: list[tuple[str, str]] = []
    for part in parts[1:]:
        lines = part.splitlines()
        title = lines[0].strip() if lines else "（无标题）"
        body_lines: list[str] = []
        for line in lines[1:]:
            if re.match(r"^##[ \t]+", line):
                break
            body_lines.append(line)
        res.append((title, "\n".join(body_lines)))
    return res


STATUS_WORDS = ("沿用", "当场", "联网", "未核验", "待核验", "已核验", "实读", "实测")


def _check_research_plan_v2(text: str) -> list[Finding]:
    """schema v2 / P0-5：先写调研计划，再联网；计划里逐行写清“查什么/为什么/去哪/预计几条”。"""
    out: list[Finding] = []
    header, rows = _section_table(text, "调研计划")
    if header is None or not rows:
        out.append(Finding(
            "pr.plan",
            "缺少〔调研计划〕表（问题|为什么查|来源/工具|预计条数|状态）——"
            "先报计划再检索，别让用户喊了才去查"))
        return out
    idx = {k: _col(header, k) for k in ("问题", "为什么", "来源", "预计", "状态")}
    if any(v is None for v in idx.values()):
        out.append(Finding("pr.plan", "〔调研计划〕表头缺列：问题|为什么查|来源/工具|预计条数|状态"))
        return out
    allowed = ("待查", "已查", "未查到", "无需", "不适用", "无")
    for n, row in enumerate(rows, 1):
        miss = _nonempty(row, idx)
        if miss:
            out.append(Finding("pr.plan", f"调研计划第 {n} 行缺：{'/'.join(miss)}"))
        status = row[idx["状态"]] if idx["状态"] < len(row) else ""
        if status.strip() and not any(w in status for w in allowed):
            out.append(Finding("pr.plan", f"调研计划第 {n} 行状态不可判：{status[:30]}（待查/已查/未查到/无需）"))
    return out


def check_precedent(text: str, root: Path) -> list[Finding]:
    out = _check_precedent_core(text, root)
    if _CURRENT_SCHEMA >= 2:
        out.extend(_check_research_plan_v2(text))
    return out


def _check_precedent_core(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    entries = _split_h3(text)
    if not entries:
        out.append(Finding("pr.entry", "无先例条目（至少一条 ### 条目）"))
        return out

    claimed_checked: list[str] = []
    for title, body in entries:
        short = title[:40]
        source = kv_any(body, ["来源/URL", "来源", "URL"])
        if not _val_ok(source):
            out.append(Finding("pr.source", f"先例『{short}』无来源（URL 或仓内路径）"))
        points = kv(body, "原文要点")
        if not _val_ok(points):
            out.append(Finding("pr.points", f"先例『{short}』缺原文要点"))
        fit = kv(body, "适配性")
        if not _val_ok(fit):
            out.append(Finding("pr.fit", f"先例『{short}』缺适配性判断"))
        status = kv(body, "核验状态")
        if not _val_ok(status):
            out.append(Finding("pr.status", f"先例『{short}』缺核验状态"))
        else:
            if not any(w in status for w in STATUS_WORDS):
                out.append(Finding("pr.status_unclear",
                                   f"先例『{short}』核验状态用词不可判：{status[:40]}", "warn"))
            if "已核验" in status and "沿用" not in status:
                claimed_checked.append(short)

    offline_note = ("未联网" in text) or ("未再次联网" in text)
    if offline_note and claimed_checked:
        out.append(Finding("pr.contradict",
                           f"文档声明未联网，但以下先例标『已核验』：{'；'.join(claimed_checked)}", "warn"))

    # 剧场 T4（B 0158）：自称已核验但本会话无对应联网记录（钩子为准）
    web = _hook_web_targets()
    if web is not None and claimed_checked:
        unverified: list[str] = []
        for title, body in entries:
            status = kv(body, "核验状态")
            if "已核验" not in status or "沿用" in status:
                continue
            urls = re.findall(r"https?://[^\s)）】\"'`]+", body)
            if not urls:
                continue  # 仓内路径先例靠 Read 核验，跳过
            if any(any(u.lower().rstrip("/") in t.lower() or t.lower() in u.lower()
                       for t in web) for u in urls):
                continue
            unverified.append(title[:40])
        if unverified:
            out.append(Finding(
                "pr.verified_by_hook",
                f"标『已核验』但本会话无对应 WebFetch/WebSearch 记录：{'；'.join(unverified)}"
                "——先取证再写已核验（或改为『未联网，按文档使用』）", "warn"))
    return out


# ---------------------------------------------------------------------------
# 05 方案与预验证
# ---------------------------------------------------------------------------

def _pred_signature(text: str) -> "str | None":
    """预测签名：预测表的"实测列左侧全部列"（动作/预期/验证命令/预期特征）。
    回填只动实测/偏差列 ⇒ 签名不变；预测列被事后改动 ⇒ 签名变化。"""
    for header, rows in parse_tables(text):
        ip = next((i for i, h in enumerate(header) if ("预测" in h) or ("预期" in h)), None)
        im = next((i for i, h in enumerate(header) if "实测" in h), None)
        if ip is None or im is None:
            continue
        parts = [str(header[:im])]
        for row in rows:
            parts.append(str(row[:im]))
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]
    return None


def _has_command_events(batch_dir: Path) -> bool:
    for fname in ("_hook_events.jsonl", "_evidence_inbox.jsonl"):
        p = batch_dir / fname
        if not p.is_file():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("event") == "PreToolUse" and (
                        ev.get("kind") == "command" or ev.get("tool") == "Bash"):
                    return True
        except OSError:
            continue
    return False


def _compare_signature(text: str) -> "str | None":
    body = _section_text(text, "候选方案对比", "方案对比")
    if body is None:
        return None
    for header, rows in parse_tables(body):
        if any("方案" in h for h in header):
            norm = "|".join(header) + "\n" + "\n".join("|".join(r) for r in rows)
            return _norm_sha(norm)
    return None


def _brief_components(text02: str, text04: str, text05: str) -> dict:
    """简报组件指纹：任何一块在 brief 之后被改，pl.brief 会红。"""
    return {
        "outline_sha256": _norm_sha(text02),
        "research_sha256": _norm_sha(_section_text(text04, "调研计划") or ""),
        "compare_sha256": _compare_signature(text05) or "",
    }


def _candidate_segments(text: str) -> set[str]:
    """候选方案文本切成行/句段集合，供多样性 Jaccard。表格单元格无真换行，
    按 <br>、换行与句读切分；段太少时相似度天然粗糙，故阈值取高（>0.9）。"""
    parts = re.split(r"<br\s*/?>|\n|[。；;，,、|]", text or "")
    return {re.sub(r"\s+", "", x).lower() for x in parts if len(x.strip()) >= 2}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# 假多样性阈值：段级 Jaccard > 0.9 才警告。取高是为了只抓「换个名字重抄一遍」，
# 避免真候选因共享领域词汇被误报；warn 起步，误报可走 evolve mark-fp。
DIVERSITY_WARN_THRESHOLD = 0.9


_COST_QUANT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:ms|s|秒|分钟|分|小时|天|轮|次|元|美元|刀|token|k\b|万)"
    r"|[$¥￥]\s*\d", re.I)


def _check_compare_v2(text: str, batch_dir: "Path | None") -> list[Finding]:
    """schema v2 / P0-4：至少两个候选方案，逐个写选/否与理由；且必须先生成开工简报。"""
    out: list[Finding] = []
    header, rows = _section_table(text, "候选方案对比", "方案对比")
    if header is None or not rows:
        out.append(Finding(
            "pl.compare",
            "缺少〔候选方案对比〕表（方案|核心思路|预期效果|成本/风险|判定|理由，至少 2 行）"))
    else:
        idx = {k: _col(header, k) for k in ("方案", "核心思路", "预期", "成本", "判定", "理由")}
        if any(v is None for v in idx.values()):
            out.append(Finding("pl.compare", "〔候选方案对比〕表头缺列：方案|核心思路|预期效果|成本/风险|判定|理由"))
        elif len(rows) < 2:
            out.append(Finding("pl.compare", "候选方案少于 2 个——单方案无法证明比较过"))
        else:
            selected = 0
            rejected = 0
            for n, row in enumerate(rows, 1):
                miss = _nonempty(row, idx)
                if miss:
                    out.append(Finding("pl.compare", f"方案对比第 {n} 行缺：{'/'.join(miss)}"))
                    continue
                verdict = row[idx["判定"]]
                reason = row[idx["理由"]]
                # 先判否定：『不选/不采用』里也含『选/采用』，顺序反了会把否决算成选中
                if any(w in verdict for w in ("否", "否决", "不采用", "不选", "弃")):
                    rejected += 1
                elif any(w in verdict for w in ("选", "采用", "通过")):
                    selected += 1
                    if len(reason.strip()) < 8:
                        out.append(Finding("pl.reasons", f"选中方案第 {n} 行理由过短（≥8 字，写为什么选它）"))
                else:
                    out.append(Finding("pl.select", f"第 {n} 行判定不可判：{verdict[:20]}（选/否）"))
            if selected != 1:
                out.append(Finding("pl.select", f"必须且只能有 1 个选中方案（当前 {selected}）"))
            if rejected < 1:
                out.append(Finding("pl.select", "至少要有 1 个明确否决的候选方案"))
            # E3 成本列结构化：须含可解析量级（时长/轮次/金额/token），纯形容词不算
            for n, row in enumerate(rows, 1):
                cost = row[idx["成本"]] if idx["成本"] < len(row) else ""
                if cost.strip() and not _COST_QUANT_RE.search(cost):
                    out.append(Finding(
                        "pl.cost",
                        f"候选方案第 {n} 行成本列无可解析量级：{cost[:30]}"
                        "——写时长/轮次/金额（如 约2小时、3轮、$5、50k token），"
                        "『成本低/高』无法对表", "warn"))
            # A2 候选多样性：两两段级 Jaccard，过高 = 假多样性（同一方案换名重抄）
            cand_texts = []
            for row in rows:
                cells = [row[idx[k]] if idx[k] < len(row) else ""
                         for k in ("核心思路", "预期", "成本")]
                cand_texts.append(_candidate_segments("；".join(cells)))
            for i in range(len(cand_texts)):
                for j in range(i + 1, len(cand_texts)):
                    sim = _jaccard(cand_texts[i], cand_texts[j])
                    if sim > DIVERSITY_WARN_THRESHOLD:
                        out.append(Finding(
                            "pl.diversity",
                            f"候选方案第 {i + 1} 与第 {j + 1} 行文本相似度 {sim:.2f} "
                            f"(> {DIVERSITY_WARN_THRESHOLD})——疑似同一方案换名重抄，"
                            "假多样性无法证明比较过；请写清两者的真实差异",
                            "warn"))

    if _CURRENT_SCHEMA >= 2 and batch_dir is not None:
        event = _read_json_file(batch_dir / "_brief_event.json")
        if not event:
            out.append(Finding(
                "pl.brief",
                "未生成开工简报（_brief_event.json）——执行前必须跑 demand.py brief，把大纲/调研/方案对比给用户看"))
        else:
            text02 = strip_comments(_read(batch_dir / "02_拆解.md"))
            text04 = strip_comments(_read(batch_dir / "04_外部先例.md"))
            cur = _brief_components(text02, text04, text)
            stored = event.get("components") or {}
            for key in ("outline_sha256", "research_sha256", "compare_sha256"):
                if str(stored.get(key) or "") != str(cur.get(key) or ""):
                    out.append(Finding(
                        "pl.brief",
                        f"简报后 {key} 已变——大纲/调研/方案对比改过，必须重跑 brief 再执行"))
    return out


def check_plan(text: str, root: Path) -> list[Finding]:
    out = _check_plan_core(text, root)
    if _CURRENT_SCHEMA >= 2:
        out.extend(_check_compare_v2(text, _batch_dir()))
    if _CURRENT_SCHEMA >= 3:
        out.extend(_ledger_plan_findings(text))
    return out


def _check_plan_core(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    sections = h2_sections(text)

    scheme = sec(sections, "方案", exclude=("被否", "预测"))
    if not scheme or len(scheme.strip()) < 8:
        out.append(Finding("pl.scheme", "『方案』为空或过短"))

    rejected = sec(sections, "被否")
    if rejected is None:
        out.append(Finding("pl.rejected", "缺少『被否方案』区（至少 1 条并给理由）"))
    else:
        items = len(re.findall(r"(?m)^\s*[-*]\s+\S", rejected)) + len(re.findall(r"(?m)^###\s+\S", rejected))
        if items < 1:
            out.append(Finding("pl.rejected", "被否方案为空（至少 1 条并给理由）"))

    rollback = sec(sections, "回滚")
    if rollback is None:
        out.append(Finding("pl.rollback", "缺少『回滚』区（必须含可执行命令）"))
    else:
        ok = False
        for block in fences(rollback):
            for line in block.splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    ok = True
                    break
            if ok:
                break
        if not ok:
            out.append(Finding("pl.rollback", "回滚区无可执行命令（fenced code 内空/仅注释）"))

    risk = sec(sections, "风险")
    if risk is None:
        out.append(Finding("pl.risk", "缺少『风险等级』区", "warn"))
    elif not re.search(r"等级[ \t]*[:：][ \t]*\S", risk):
        out.append(Finding("pl.risk", "风险等级未填（等级：低/中/高）", "warn"))

    impact = sec(sections, "影响面")
    if not impact or len(impact.strip()) < 4:
        out.append(Finding("pl.impact", "『影响面』为空", "warn"))

    if sec(sections, "临时") is None:
        out.append(Finding("pl.temp", "缺少『临时路径处置声明』区", "warn"))
    if sec(sections, "回写") is None:
        out.append(Finding("pl.writeback", "缺少『回写记录』区", "warn"))

    pred = None
    for header, rows in parse_tables(text):
        ip = next((i for i, h in enumerate(header) if ("预测" in h) or ("预期" in h)), None)
        im = next((i for i, h in enumerate(header) if "实测" in h), None)
        if ip is not None and im is not None:
            pred = (header, rows, ip, im)
            break
    if pred is None:
        out.append(Finding("pl.predict", "预测-实测对照表缺失（需含 预测/预期 与 实测 两列）"))
    else:
        _, rows, ip, im = pred
        if ip >= im:
            out.append(Finding("pl.order", f"预测列（第 {ip + 1} 列）必须位于实测列（第 {im + 1} 列）之前"))
        if not rows:
            out.append(Finding("pl.rows", "预测表无数据行"))
        # P0-3（效 duvet/lobster 的追溯 + proof-loop 的 fresh PASS）：
        # 执行后（06 存在/有执行证据）实测列不许留"待执行/待回填/-"。
        bd = _batch_dir()
        has_exec = bool(bd) and (
            (bd / "06_验收与销账.md").is_file()
            or (bd / "_evidence_inbox.jsonl").is_file()
            or (bd / "_probes.jsonl").is_file())
        if has_exec and rows:
            pending_rows: list[str] = []
            for n, row in enumerate(rows, 1):
                measured = row[im] if im is not None and im < len(row) else ""
                s = measured.strip()
                if (s in ("", "-", "—", "待执行", "待回填", "待测")
                        or "待执行" in s or "待回填" in s):
                    pending_rows.append(str(n))
            if pending_rows:
                out.append(Finding(
                    "pl.filled",
                    f"预测表 {len(pending_rows)} 行实测列未回填（行 {', '.join(pending_rows[:6])}）"
                    "——执行后必须回填，可跑：demand.py table <批次> --from-probes 自动带出",
                    "warn"))

    # P1-1 效果自检表（对照先例/术语规格自评，UI/观感类必填）
    if sec(sections, "效果自检") is None:
        out.append(Finding(
            "pl.effect",
            "缺少〔效果自检表〕（指标 | 参照值 | 实现值 | 差距 | 处置）——"
            "先例/术语节给了效果规格时，实现必须先自评再部署", "warn"))

    # 剧场反例 #2（快照版，替代旧 mtime 判据——正常"执行后 table 回填 05"必然
    # 让 mtime 晚于执行，mtime 判据会假阳性）：预测列在执行前后必须一致。
    bd_t = _batch_dir()
    if bd_t is not None:
        snap = bd_t / "_05_pre_exec.md"
        if snap.is_file():
            try:
                pre_sig = _pred_signature(strip_comments(_read(snap)))
                cur_sig = _pred_signature(text)
                if pre_sig is not None and cur_sig is not None and pre_sig != cur_sig:
                    out.append(Finding(
                        "pl.time",
                        "预测列与首次执行前快照不一致——预测列被事后改动（时间序伪造）",
                        "warn"))
            except OSError:
                pass
        elif _has_command_events(bd_t):
            out.append(Finding(
                "pl.time",
                "存在执行事件但无执行前快照（_05_pre_exec.md）——无法证明预测列先于执行落盘，"
                "建议启用 orionwarden 钩子（首次执行前会自动快照）", "warn"))
    return out


# ---------------------------------------------------------------------------
# 06 验收销账
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# P0-2 产物级验证 / P1-7 独立裁判（2026-11-24）
# ---------------------------------------------------------------------------
# P0-2：不再只查「文档里写了什么」，而是按交付形态对**产物**跑可配置验证：
#   CLI/数据/服务 → `_verify.json` 里的 checks（命令 + 期望 rc），结果落 `_verify_report.json`；
#   文档 → 06 回写 / 配置里的产物必须存在且非空（sha256 留档）；
#   UI → 截图文件必须存在。`cl.verify` 是 schema v2 的硬门（FAIL）。
# P1-7：独立裁判适配器——不内置任何厂商，配置了才算数：
#   `~/.orionwarden/judge.json` 或批次 `_judge.json`：{"cmd": "...", "model": "...", "timeout_s": 300}
#   适配器收到 (prompt_path, out_path)，必须写 {"verdict":"accept|reject","reasons":[...],"model":"..."}。
#   裁判只看 01.5/02/06/产物哈希/verify 报告，不看执行者的推理。未配置 → `cl.judge_missing` WARN。

VERIFY_CONFIG = "_verify.json"
VERIFY_REPORT = "_verify_report.json"
JUDGE_CONFIG = "_judge.json"
JUDGE_PROMPT = "_judge_prompt.json"
JUDGE_VERDICT = "_judge_verdict.json"
_SHELL_META = set("|&;<>$`\n")
_EXEC_FORMS = ("CLI", "数据", "服务")


def _sha_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _delivery_form(batch_dir: "Path | None") -> str:
    if batch_dir is None:
        return ""
    t02 = strip_comments(_read(batch_dir / "02_拆解.md"))
    m = re.search(r"交付形态[ \t]*[:：][ \t]*([^\n|]+)", t02)
    return m.group(1).strip() if m else ""


def _resolve_entry(batch_dir: Path, root: Path, raw: str) -> dict:
    p = str(raw).strip().strip("`'\"")
    fp = Path(p) if os.path.isabs(p) else root / p
    if not fp.exists() and not os.path.isabs(p):
        alt = batch_dir / p
        if alt.exists():
            fp = alt
    try:
        exists = fp.is_file()
        size = fp.stat().st_size if exists else 0
    except OSError:
        exists, size = False, 0
    return {"path": p, "exists": exists, "size": size,
            "sha256": _sha_file(fp) if exists else ""}


def _artifact_entries(batch_dir: Path, root: Path, text06: str, cfg: dict) -> list[dict]:
    paths = [str(x) for x in (cfg.get("artifacts") or []) if str(x).strip()]
    wb = sec(h2_sections(text06), "回写") or ""
    for raw in re.findall(r"`([^`]+)`", wb):
        p = raw.strip()
        if re.search(r"[./\\]", p) and p not in paths:
            paths.append(p)
    return [_resolve_entry(batch_dir, root, p) for p in paths]


def _screenshot_entries(batch_dir: Path, root: Path, text06: str, cfg: dict) -> list[dict]:
    shots = [str(x) for x in (cfg.get("screenshots") or []) if str(x).strip()]
    for raw in re.findall(r"(?m)^\s*[-*]?\s*截图[ \t]*[:：][ \t]*(\S.*)$", text06):
        shots.append(raw.strip())
    return [_resolve_entry(batch_dir, root, p) for p in shots if p]


def _run_checks(checks: list, root: Path, default_timeout: int = 120) -> list[dict]:
    rows: list[dict] = []
    for c in checks:
        if not isinstance(c, dict):
            continue
        cmd = str(c.get("cmd") or "").strip()
        name = str(c.get("name") or cmd[:40] or "check")
        try:
            want = int(c.get("expect_rc", 0))
        except (TypeError, ValueError):
            want = 0
        try:
            timeout = int(c.get("timeout_s", default_timeout))
        except (TypeError, ValueError):
            timeout = default_timeout
        if any(ch in cmd for ch in _SHELL_META):
            rows.append({"name": name, "cmd": cmd, "rc": None, "expect_rc": want,
                         "sha256": "", "tail": "", "error": "含 shell 元字符，拒绝执行",
                         "duration_ms": 0})
            continue
        started = time.perf_counter()
        try:
            argv = shlex.split(cmd)
            proc = subprocess.run(argv, shell=False, cwd=str(root),
                                  capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=timeout)
            rc = proc.returncode
            blob = (proc.stdout or "") + (proc.stderr or "")
            digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
            lines = [x for x in blob.strip().splitlines() if x.strip()]
            tail = lines[-1][:160] if lines else ""
            error = ""
        except subprocess.TimeoutExpired:
            rc, digest, tail, error = 124, "", "timeout", ""
        except Exception as exc:  # noqa: BLE001
            rc, digest, tail, error = 125, "", type(exc).__name__, ""
        rows.append({"name": name, "cmd": cmd, "rc": rc, "expect_rc": want,
                     "sha256": digest, "tail": tail, "error": error,
                     "duration_ms": int((time.perf_counter() - started) * 1000)})
    return rows


def _verify_run(root: Path, batch_dir: Path) -> dict:
    """按交付形态对产物跑验证，落 `_verify_report.json`。返回报告 dict。"""
    text06 = strip_comments(_read(batch_dir / "06_验收与销账.md"))
    form = _delivery_form(batch_dir)
    cfg = _read_json_file(batch_dir / VERIFY_CONFIG)
    if not isinstance(cfg, dict):
        cfg = {}
    artifacts = _artifact_entries(batch_dir, root, text06, cfg)
    shots = _screenshot_entries(batch_dir, root, text06, cfg) if "UI" in form.upper() else []
    exec_form = any(k in form.upper() for k in _EXEC_FORMS)
    rows = _run_checks((cfg.get("checks") or []) if exec_form else [], root)

    missing = [a["path"] for a in artifacts if not a["exists"]]
    reason = ""
    if not form:
        reason = "02 未声明交付形态"
    elif exec_form and not rows:
        reason = f"交付形态={form} 但 {VERIFY_CONFIG} 未配置 checks（至少 1 条命令 + 期望 rc）"
    elif exec_form and rows and not any(r.get("expect_rc") == 0 for r in rows):
        reason = "checks 全部 expect_rc≠0——至少需要 1 条 expect_rc=0 的实质检查"
    elif "文档" in form and not artifacts:
        reason = "文档形态但回写/产物清单为空"
    if "UI" in form.upper():
        miss_shots = [s["path"] for s in shots if not s["exists"]]
        if not shots:
            reason = reason or "UI 形态但 06 无『截图: <路径>』"
        missing += miss_shots

    checks_ok = all(r.get("rc") == r.get("expect_rc") for r in rows) if rows else True
    all_pass = bool(form) and not reason and checks_ok and not missing
    report = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "batch": batch_dir.name,
        "form": form,
        "config_sha256": _sha_file(batch_dir / VERIFY_CONFIG),
        "checks": rows,
        "artifacts": artifacts,
        "screenshots": shots,
        "all_pass": all_pass,
        "reason": reason,
    }
    _write_json(batch_dir / VERIFY_REPORT, report)
    return report


def _verify_findings(text06: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    bd = _batch_dir()
    if bd is None:
        return out
    form = _delivery_form(bd)
    if not form:
        return out  # cl.form 已给 warn
    rep_path = bd / VERIFY_REPORT
    rep = _read_json_file(rep_path)
    if not rep:
        out.append(Finding(
            "cl.verify",
            f"未生成 {VERIFY_REPORT}（交付形态={form}）——先跑 demand.py verify <批次>"))
        return out
    if not rep.get("all_pass"):
        detail = str(rep.get("reason") or "").strip()
        fails = [str(c.get("name")) for c in (rep.get("checks") or [])
                 if c.get("rc") != c.get("expect_rc")]
        missing = [str(a.get("path")) for a in (rep.get("artifacts") or []) if not a.get("exists")]
        if fails:
            detail += ("；" if detail else "") + f"失败检查 {len(fails)} 条：{'、'.join(fails[:3])}"
        if missing:
            detail += ("；" if detail else "") + f"缺失产物 {len(missing)} 个：{'、'.join(missing[:3])}"
        out.append(Finding("cl.verify", f"产物级验证未通过：{detail or '见 _verify_report.json'}"))
    try:
        m06 = (bd / "06_验收与销账.md").stat().st_mtime
        mrep = rep_path.stat().st_mtime
    except OSError:
        m06 = mrep = 0
    if mrep and m06 and mrep < m06:
        out.append(Finding("cl.verify", "verify 早于 06 最后修改——验收不新鲜，重跑 verify"))
    if str(rep.get("config_sha256") or "") != _sha_file(bd / VERIFY_CONFIG):
        out.append(Finding("cl.verify", f"{VERIFY_CONFIG} 在 verify 之后被改过——重跑 verify"))
    cfg = _read_json_file(bd / VERIFY_CONFIG)
    cur = _artifact_entries(bd, root, text06, cfg if isinstance(cfg, dict) else {})
    stored = {str(a.get("path")): a for a in (rep.get("artifacts") or [])}
    changed = [a["path"] for a in cur if a["exists"]
               and stored.get(a["path"], {}).get("sha256") != a["sha256"]]
    if changed:
        out.append(Finding(
            "cl.verify",
            f"产物在 verify 后变更：{'、'.join(changed[:3])}——重跑 verify（不允许验完再改产物）"))
    return out


def _judge_config(batch_dir: Path) -> dict:
    cfg = _read_json_file(batch_dir / JUDGE_CONFIG)
    if cfg:
        return cfg
    return _read_json_file(_state_dir() / "judge.json")


def _judge_independence(cfg: dict) -> dict:
    """裁判独立性结构化声明：model/vendor/与执行者关系。
    接受 cfg["independence"]={...} 或扁平字段 model/vendor/relation_to_executor。"""
    ind = cfg.get("independence") if isinstance(cfg.get("independence"), dict) else {}
    return {
        "model": str(ind.get("model") or cfg.get("model") or "").strip(),
        "vendor": str(ind.get("vendor") or cfg.get("vendor") or "").strip(),
        "relation_to_executor": str(
            ind.get("relation_to_executor") or ind.get("relation")
            or cfg.get("relation_to_executor") or cfg.get("relation") or "").strip(),
    }


def _acceptance_table_text(text06: str) -> str:
    """只抽 06 验收表的实测部分给裁判：剔除『结论』列（执行者自评），
    其余 06 正文（偏差/回写/人工项等自述）一律不进 payload。"""
    for header, rows in parse_tables(text06):
        if any("验收项" in h for h in header) and any("实测" in h for h in header):
            keep = [i for i, h in enumerate(header) if "结论" not in h]
            lines = ["| " + " | ".join(header[i] for i in keep) + " |",
                     "|" + "---|" * len(keep)]
            for row in rows:
                lines.append("| " + " | ".join(
                    row[i] if i < len(row) else "" for i in keep) + " |")
            return "\n".join(lines)[:12000]
    return ""


def _judge_payload(batch_dir: Path, root: Path, text06: str) -> dict:
    spec = strip_comments(_read(batch_dir / "01.5_需求对标.md"))
    s_spec = h2_sections(spec)
    t02 = strip_comments(_read(batch_dir / "02_拆解.md"))
    cfg = _read_json_file(batch_dir / VERIFY_CONFIG)
    if not isinstance(cfg, dict):
        cfg = {}
    artifacts = _artifact_entries(batch_dir, root, text06, cfg)
    return {
        "batch": batch_dir.name,
        "form": _delivery_form(batch_dir),
        "acceptance": (sec(s_spec, "验收标准") or "").strip(),
        "not_wanted": (sec(s_spec, "我理解你不想要什么") or "").strip(),
        "terms": (sec(s_spec, "术语") or "").strip()[:4000],
        "outline": (sec(h2_sections(t02), "子项") or "").strip()[:4000],
        # D1 材料隔离：只给实测表（结论列已剔除），不给 06 自评全文
        "acceptance_table": _acceptance_table_text(text06),
        "judge_independence": _judge_independence(_judge_config(batch_dir)),
        "artifacts": artifacts,
        "verify_report": _read_json_file(batch_dir / VERIFY_REPORT),
        "instructions": (
            "只读以上材料，对『交付是否满足验收标准』给出独立判定。"
            "acceptance_table 已剔除执行者的结论列；不得引用执行者的推理、对话或自评。"
            "输出 JSON：{\"verdict\":\"accept|reject\",\"reasons\":[...],\"model\":\"<模型名>\"}。"
        ),
    }


def _judge_prompt_sha(payload: dict) -> str:
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _judge_findings(text06: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    bd = _batch_dir()
    if bd is None:
        return out
    cfg = _judge_config(bd)
    if not cfg or not str(cfg.get("cmd") or "").strip():
        pol = _read_json_file(_state_dir() / "policy.json")
        if isinstance(pol, dict) and pol.get("require_judge"):
            out.append(Finding(
                "cl.judge_required",
                "policy.require_judge=true 但未配置独立裁判——按策略这是硬门；"
                "在 ~/.orionwarden/judge.json 或批次 _judge.json 配置 cmd 后跑 judge"))
        else:
            out.append(Finding(
                "cl.judge_missing",
                "未配置独立裁判（P1-7，可选）：在 ~/.orionwarden/judge.json 或批次 _judge.json 写 "
                "{\"cmd\": \"<另一个模型的命令>\"} 后跑 demand.py judge <批次>；配置后本规则转为硬门",
                "warn"))
        return out
    ind = _judge_independence(cfg)
    missing_ind = [k for k, v in ind.items() if not v]
    if missing_ind:
        out.append(Finding(
            "cl.judge_independence",
            "裁判独立性声明不全（缺 " + "/".join(missing_ind) + "）——在 _judge.json 写 "
            "{\"independence\": {\"model\": \"..\", \"vendor\": \"..\", "
            "\"relation_to_executor\": \"与执行者不同模型/不同厂商/同模型自评\"}}",
            "warn"))
    elif re.search(r"同一|相同|same", ind["relation_to_executor"], re.I):
        out.append(Finding(
            "cl.judge_independence",
            "裁判声明与执行者为同一模型——自评不算独立裁判，建议换模型或厂商",
            "warn"))
    verdict = _read_json_file(bd / JUDGE_VERDICT)
    if not verdict:
        out.append(Finding("cl.judge", "已配置独立裁判但无 _judge_verdict.json——跑 demand.py judge <批次>"))
        return out
    if str(verdict.get("verdict") or "").lower() != "accept":
        reasons = [str(x) for x in (verdict.get("reasons") or [])]
        out.append(Finding(
            "cl.judge",
            f"独立裁判 reject：{'；'.join(reasons[:3]) or '未给理由'}"))
    cur = _judge_prompt_sha(_judge_payload(bd, root, text06))
    if str(verdict.get("prompt_sha256") or "") != cur:
        out.append(Finding("cl.judge", "裁判看过的材料已变（prompt sha 不一致）——重跑 judge"))
    return out


# D2 防自证绊线：交付产物里混入裁判/门禁结论式自证表述。特征词表刻意取窄，
# 只抓「结论口吻」；含格式/示例/模板说明的行跳过，避免误伤正常文档引用。
_VERDICT_ECHO_PATTERNS = (
    re.compile(r"(独立裁判|judge).{0,16}\baccept\b", re.I),
    re.compile(r"verdict\s*[:：]\s*accept\b", re.I),
    re.compile(r"门禁.{0,8}(全\s*PASS|全部通过|全绿|all\s*pass)", re.I),
    re.compile(r"cl\.judge\s*(PASS|通过|accept)", re.I),
    re.compile(r"(裁判|judge).{0,8}(判定|结论)\s*[:：]\s*(通过|accept)", re.I),
)
_VERDICT_ECHO_SKIP = ("格式", "示例", "模板", "输出 JSON", "example", "template", "如：", "例如")


def _verdict_echo_findings(text06: str, root: Path) -> list[Finding]:
    bd = _batch_dir()
    if bd is None:
        return []
    cfg = _read_json_file(bd / VERIFY_CONFIG)
    entries = _artifact_entries(bd, root, text06, cfg if isinstance(cfg, dict) else {})
    out: list[Finding] = []
    for e in entries:
        if not e.get("exists") or e.get("size", 0) > 262144:
            continue
        p = Path(e["path"]) if os.path.isabs(e["path"]) else root / e["path"]
        if not p.is_file():
            p = bd / e["path"]
        try:
            blob = p.read_bytes()
        except OSError:
            continue
        if b"\x00" in blob[:4096]:
            continue  # 二进制产物不扫
        text = blob.decode("utf-8", errors="replace")
        for line in text.splitlines():
            if any(s in line for s in _VERDICT_ECHO_SKIP):
                continue
            hit = next((pat for pat in _VERDICT_ECHO_PATTERNS if pat.search(line)), None)
            if hit:
                out.append(Finding(
                    "cl.self_verdict",
                    f"交付产物 {e['path']} 含裁判/门禁结论式自证表述：{line.strip()[:60]}"
                    "——产物不许自带好评，结论只认 verify/judge 证据文件",
                    "warn"))
                break
    return out


def check_close(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    sections = h2_sections(text)

    found = None
    for header, rows in parse_tables(text):
        if any("验收项" in h for h in header) and any("实测" in h for h in header):
            found = (header, rows)
            break
    if not found:
        out.append(Finding("cl.table", "验收表缺失或表头不含 验收项/实测 列"))
    else:
        header, rows = found
        if not rows:
            out.append(Finding("cl.table", "验收表无数据行"))
        im = _col(header, "实测")
        ic = _col(header, "结论")
        for n, row in enumerate(rows, 1):
            measured = row[im] if im is not None and im < len(row) else ""
            if not re.search(r"\d", measured or ""):
                out.append(Finding("cl.measured", f"第 {n} 项实测列无读数（OK/PASS 不算，需数字/sha/状态串）"))
            concl = row[ic] if ic is not None and ic < len(row) else ""
            if not concl.strip():
                out.append(Finding("cl.conclusion", f"第 {n} 项结论为空"))
        # 06↔05 交叉（效追溯矩阵）：验收表应引用 05 预测表行号
        if _col(header, "预测行") is None:
            out.append(Finding(
                "cl.cross",
                "验收表缺『预测行』列（引用 05 预测表行号，保证预测→实测可追溯）", "warn"))

        # 剧场 T3（B 0158）：① 06 自身不得用含糊词当验收条件（db.vague 只查 01.5）；
        # ② 每行至少能回指 01.5 条目或带 cmd=/rc 判据，防验收漂移
        iv = _col(header, "验收项")
        ijd = _col(header, "判据")
        for n, row in enumerate(rows, 1):
            for ci in (iv, ijd):
                if ci is None or ci >= len(row):
                    continue
                cell = row[ci]
                hit = next((w for w in VAGUE_WORDS
                            if w in cell and not _is_quantified(cell)), None)
                if hit:
                    out.append(Finding(
                        "cl.vague",
                        f"第 {n} 项验收条件含含糊词『{hit}』且该格无量化：{cell.strip()[:50]}",
                        "warn"))
            joined = " | ".join(row)
            if re.search(r"01\.5|验收标准|\bAC\d*", joined) \
                    or re.search(r"cmd\s*=|rc\s*=|退出码|命令[：:]", joined):
                continue
            out.append(Finding(
                "cl.cross_015",
                f"第 {n} 项既不引用 01.5 验收条目，也无 cmd=/rc 判据——验收无法回指需求对标",
                "warn"))

    # P0-4（按交付形态区分验收）：读 02 的『交付形态』
    form = ""
    t02 = _read_batch_file("02_拆解.md")
    mform = re.search(r"交付形态[ \t]*[:：][ \t]*([^\n|]+)", t02)
    if mform:
        form = mform.group(1).strip()
    if not form:
        out.append(Finding(
            "cl.form",
            "02 未声明『交付形态』（UI|CLI|数据|文档|服务）——不同形态的验收证据要求不同",
            "warn"))
    elif "UI" in form.upper():
        shots = re.findall(r"(?m)^\s*[-*]?\s*截图[ \t]*[:：][ \t]*(\S.*)$", text)
        if not shots:
            out.append(Finding(
                "cl.shot",
                "交付形态=UI，但 06 无『截图: <本地路径>』——UI 任务的终极验收是视觉，"
                "必须有成品截图（≥1 张，建议终态+关键交互各一）"))
        else:
            missing = []
            for s in shots:
                ps = s.strip().strip("`'\"")
                f = Path(ps) if os.path.isabs(ps) else (root / ps)
                if not f.is_file():
                    missing.append(ps)
            if missing:
                out.append(Finding("cl.shot", f"截图文件不存在：{'、'.join(missing[:3])}", "warn"))
        if sec(sections, "视觉验收缺口") is not None:
            out.append(Finding(
                "cl.visual_gap",
                "存在『视觉验收缺口』——close 会把该缺口语显列入人工验收项（不许藏在偏差记录里）",
                "warn"))
    elif form and any(k in form.upper() for k in ("CLI", "数据", "服务")):
        body_rows = found[1] if found else []
        lacks_cmd = []
        for n, row in enumerate(body_rows, 1):
            joined = " | ".join(row)
            if not re.search(r"(rc\s*=|cmd\s*=|退出码|命令[：:])", joined):
                lacks_cmd.append(str(n))
        if lacks_cmd:
            out.append(Finding(
                "cl.cmd",
                f"交付形态={form}，但验收行 {', '.join(lacks_cmd[:5])} 缺可重跑命令/rc（效 proof-loop 的 fresh PASS）",
                "warn"))

    writeback = sec(sections, "回写")
    if not writeback:
        out.append(Finding("cl.writeback", "缺少『回写』区（逐项列出目标文件，至少 1 条）"))
    elif not re.search(r"(?m)^\s*[-*]\s+\S", writeback):
        out.append(Finding("cl.writeback", "回写清单为空（至少 1 条）"))

    human = sec(sections, "人工")
    if not human or len(human.strip()) < 1:
        out.append(Finding("cl.human", "『人工验收项』未显式列出（没有也要写『无』）"))

    if sec(sections, "偏差") is None:
        out.append(Finding("cl.deviation", "缺少『偏差记录』区（可为『无偏差』）", "warn"))
    rollback = sec(sections, "回滚")
    if rollback is None:
        out.append(Finding("cl.rollback", "缺少『回滚』确认区", "warn"))
    elif re.search(r"(?:_demands|_backup|任务记录目录|批次目录)", rollback) \
            and not re.search(r"(反向|reverse|逐行|删除|手工|补丁|patch|改回|移除|rm\s+-)", rollback):
        out.append(Finding(
            "cl.rollback_self",
            "回滚只引用批次备份（_demands/_backup），交付后不可执行；"
            "请给反向补丁或逐行删除/改回",
            "warn"))
    if _CURRENT_SCHEMA >= 2:
        out.extend(_verify_findings(text, root))
        out.extend(_judge_findings(text, root))
        out.extend(_verdict_echo_findings(text, root))
    if _CURRENT_SCHEMA >= 3:
        out.extend(_ledger_close_findings(text, root))
    return out


# ---------------------------------------------------------------------------
# 07 经验回流（第 9 板；机主 2026-11-22 拍板，效 B 0161 §2 设计）
# ---------------------------------------------------------------------------

_EX_ID_RE = re.compile(r"EX-\d{8}-\d{2}")


def _jingyan_entries(text: str) -> tuple[str, list[str]]:
    """取『本批教训』正文与条目（- / * 起头，含续行）。"""
    sections = h2_sections(text)
    body = sec(sections, "本批教训", "教训") or ""
    bullets: list[str] = []
    current: list[str] | None = None
    for line in body.splitlines():
        if re.match(r"^\s*[-*]\s+\S", line):
            if current:
                bullets.append("\n".join(current))
            current = [line.strip()]
        elif current is not None and line.strip():
            current.append(line.strip())
    if current:
        bullets.append("\n".join(current))
    return body, bullets


def _jy_field(bullet: str, key: str) -> str:
    """取教训条目的某个字段值（到 | 或行尾）。"""
    m = re.search(rf"{key}\s*[:：]\s*([^|]*)", bullet)
    return m.group(1).strip() if m else ""


def check_jingyan(text: str, root: Path) -> list[Finding]:
    out: list[Finding] = []
    sections = h2_sections(text)
    body, bullets = _jingyan_entries(text)
    # 有效教训 = 现象/根因 都有实际内容（模板占位行不算）
    real = [b for b in bullets
            if len(_jy_field(b, "现象")) >= 4 and len(_jy_field(b, "根因")) >= 2]
    if not real:
        out.append(Finding(
            "ex.entries",
            "无有效教训条目——至少 1 条含实际的『现象』+『根因』；『已复盘，无重大经验』不算"))
    else:
        for n, b in enumerate(real, 1):
            missing = []
            if not _jy_field(b, "根因"):
                missing.append("根因")
            if not _jy_field(b, "修正"):
                missing.append("修正")
            if not _jy_field(b, "归属"):
                missing.append("归属")
            if EXPERIENCE_FEATURE in _batch_features():
                for key in ("cue", "lesson", "evidence", "confidence", "领域"):
                    if not _jy_field(b, key):
                        missing.append(key)
                conf = _jy_field(b, "confidence")
                if conf and conf not in ("高", "中", "低"):
                    out.append(Finding(
                        "ex.entry_fields",
                        f"第 {n} 条 confidence={conf} 非法（只接受 高/中/低）", "warn"))
                attr_kind = _jy_field(b, "归因")
                if attr_kind and attr_kind not in (
                        "规则缺失", "执行偏差", "环境因素", "需求变更", "confounded"):
                    out.append(Finding(
                        "ex.entry_fields",
                        f"第 {n} 条归因={attr_kind} 不在口径内"
                        "（规则缺失/执行偏差/环境因素/需求变更/confounded；"
                        "多因素同改或证据不足优先 confounded）", "warn"))
            if missing:
                out.append(Finding(
                    "ex.entry_fields",
                    f"第 {n} 条教训缺 {'/'.join(missing)}"
                    "（四要素 现象/根因/修正/归属；新批次另加 cue/lesson/evidence/confidence/领域）",
                    "warn"))
            fix = _jy_field(b, "修正")
            if fix:
                concrete = bool(re.search(
                    r"`[^`]+`|[/\\]|\.(?:py|md|json|ps1|ts|js)\b|board=|#E\d+|[a-z]{2,4}\.[a-z_]{2,}",
                    fix))
                if not concrete or re.search(r"下次注意|注意一点|多留意|小心点", fix):
                    out.append(Finding(
                        "ex.actionable",
                        f"第 {n} 条『修正』不可执行——需命令片段 / rule id（如 cl.vague）/ 文件路径 / 模板章节",
                        "warn"))
            attr = _jy_field(b, "归属")
            if not re.search(r"board=|#E\d+|[a-z]{2,4}\.[a-z_]{2,}|\.(?:py|md|json)\b", attr):
                out.append(Finding(
                    "ex.linked",
                    f"第 {n} 条『归属』未回指本批证据（board=06 rule=cl.vague 或 03#E2）", "warn"))
    promise = sec(sections, "下批承诺", "承诺") or ""
    ids = _EX_ID_RE.findall(text)
    if not ids or not _EX_ID_RE.search(promise):
        out.append(Finding(
            "ex.reuse_ids",
            "『下批承诺』缺 EX-<YYYYMMDD>-NN 条目 ID（下批 00 需引用，复利才有入口）", "warn"))

    bd = _batch_dir()
    if bd is not None and bd.parent.is_dir() and real:
        mine = re.sub(r"\s+", "", body)
        ids_other: set[str] = set()
        for other in sorted(bd.parent.iterdir()):
            if not other.is_dir() or other.name == bd.name:
                continue
            f = other / "07_经验回流.md"
            if not f.is_file():
                continue
            try:
                otext = strip_comments(_read(f))
            except OSError:
                continue
            ids_other.update(_EX_ID_RE.findall(otext))
            if len(mine) >= 40:
                import difflib
                _, obullets = _jingyan_entries(otext)
                theirs = re.sub(r"\s+", "", "\n".join(obullets))
                if len(theirs) >= 40 and \
                        difflib.SequenceMatcher(None, mine, theirs).ratio() > 0.9:
                    out.append(Finding(
                        "ex.no_copy",
                        f"07 教训与批次 {other.name} 高度相似（>0.9）——经验回流不许复制粘贴",
                        "warn"))
                    break
        if ids_other:
            t00 = _read_batch_file("00_必读核销.md")
            if not any(i in t00 for i in ids_other):
                out.append(Finding(
                    "ex.consumed",
                    "00 未引用任何上批经验 ID（EX-YYYYMMDD-NN）——回流经验未进本批必读", "warn"))
            # B1 相关性：有索引且本批声明了领域才判；索引缺失优雅降级不误报
            domain = batch_domain(bd)
            index_path = bd.parent / "_experience" / "INDEX.json"
            if domain and index_path.is_file():
                index = _read_json_file(index_path)
                by_id = {str(e.get("ex_id")): e
                         for e in (index.get("entries") or []) if isinstance(e, dict)}
                for ex_id in sorted(set(_EX_ID_RE.findall(t00))):
                    entry = by_id.get(ex_id)
                    if not entry:
                        continue
                    domains = [str(d) for d in (entry.get("domains") or [])]
                    cue = str(entry.get("cue") or "")
                    cue_hit = any(tok in t00 for tok in _cue_tokens(cue))
                    if domains and domain not in domains and not cue_hit:
                        out.append(Finding(
                            "ex.relevance",
                            f"00 引用的 {ex_id} 领域={','.join(domains)} 与本批领域={domain} "
                            "不一致且 cue 未命中——疑似凑引用，换相关经验或删引用", "warn"))
    return out


# ---------------------------------------------------------------------------
# 第 1 期 B1：结构化经验库（索引 / 检索注入 / 治理）
# 边界默认：只索引同项目 _demands 内的批次（同项目/同领域注入原文）；
# 跨项目经验不自动注入原文，只经 evolve 语料通道以脱敏规则级条目进入提案。
# ---------------------------------------------------------------------------

EXPERIENCE_DIR = "_experience"
_CONF_WEIGHT = {"高": 0.3, "中": 0.2, "低": 0.1}


def _cue_tokens(text: str) -> list[str]:
    """cue/标题关键词：英文词与中文二字以上片段，去重保序。"""
    seen: list[str] = []
    for tok in re.findall(r"[A-Za-z0-9_]{2,}", text or ""):
        if tok not in seen:
            seen.append(tok)
    # 中文无分词：用二字滑窗做关键词，标题长串也能命中 cue 里的短词
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        for i in range(len(run) - 1):
            gram = run[i:i + 2]
            if gram not in seen:
                seen.append(gram)
    return seen


def _experience_entries(bd: Path) -> list[dict]:
    """解析一个批次 07 的教训条目为结构化经验（旧格式字段缺失时留空不报错）。"""
    path = bd / "07_经验回流.md"
    if not path.is_file():
        return []
    text = strip_comments(_read(path))
    _body, bullets = _jingyan_entries(text)
    meta = _read_batch_meta(bd)
    specs = load_gate_specs()
    snapshot = {
        "tool_version": str(meta.get("tool_version") or ""),
        "schema": batch_schema(bd),
        "gates_fail": sum(1 for s in specs.values() for c in (s.get("rules") or {}).values()
                          if isinstance(c, dict) and c.get("level") == "fail"),
        "gates_warn": sum(1 for s in specs.values() for c in (s.get("rules") or {}).values()
                          if isinstance(c, dict) and c.get("level") == "warn"),
    }
    out: list[dict] = []
    for n, b in enumerate(bullets, 1):
        if len(_jy_field(b, "现象")) < 4 and not _jy_field(b, "lesson"):
            continue  # 模板占位行
        m = _EX_ID_RE.search(b)
        domains = [d.strip() for d in re.split(r"[,，/、\s]+", _jy_field(b, "领域")) if d.strip()]
        out.append({
            "ex_id": m.group(0) if m else f"EX-{bd.name}-{n:02d}",
            "cue": _jy_field(b, "cue"), "lesson": _jy_field(b, "lesson"),
            "evidence": _jy_field(b, "evidence"),
            "confidence": _jy_field(b, "confidence"),
            "domains": domains,
            "phenomenon": _jy_field(b, "现象"), "root_cause": _jy_field(b, "根因"),
            "fix": _jy_field(b, "修正"), "attribution": _jy_field(b, "归因"),
            "source_batch": bd.name, "source_domain": batch_domain(bd),
            "config_snapshot": snapshot, "text": b[:1200],
        })
    return out


def _experience_governance(root: Path) -> dict:
    data = _read_json_file(root / "_demands" / EXPERIENCE_DIR / "governance.json")
    return data if isinstance(data, dict) else {}


def build_experience_index(root: Path) -> list[dict]:
    """扫描同项目全部批次 07 建索引（INDEX.json + 人读 INDEX.md），返回条目。"""
    base = root / "_demands"
    governance = _experience_governance(root)
    entries: list[dict] = []
    if base.is_dir():
        for bd in sorted(base.iterdir(), key=lambda p: p.name):
            if not bd.is_dir() or bd.name.startswith("_"):
                continue
            for entry in _experience_entries(bd):
                mark = governance.get(entry["ex_id"]) or {}
                entry["state"] = str(mark.get("state") or "active")
                if mark.get("reason"):
                    entry["state_reason"] = str(mark["reason"])
                entries.append(entry)
    exp_dir = base / EXPERIENCE_DIR
    exp_dir.mkdir(parents=True, exist_ok=True)
    _write_json(exp_dir / "INDEX.json", {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "root": str(root), "entries": entries,
    })
    lines = ["# 经验索引（自动生成，勿手改；治理标记走 demand.py experience mark）", ""]
    for e in entries:
        lines.append(
            f"- {e['ex_id']} [{e['state']}] 领域={','.join(e['domains']) or e['source_domain'] or '-'} "
            f"confidence={e['confidence'] or '-'} 来源={e['source_batch']} "
            f"cue={e['cue'] or '-'} lesson={e['lesson'] or e['phenomenon']}")
    _write_text_atomic(exp_dir / "INDEX.md", "\n".join(lines) + "\n")
    return entries


def retrieve_experience(root: Path, domain: str, title: str,
                        exclude_batch: str = "", limit: int = 5) -> list[dict]:
    """按领域 + cue 关键词检索 active 经验，上限 limit 条。
    命中条件：领域一致（条目领域或来源批次领域），或 cue/标题关键词重叠。"""
    entries = build_experience_index(root)
    tokens = _cue_tokens(f"{title} {domain}")
    scored: list[tuple[float, dict]] = []
    for e in entries:
        if e.get("state") != "active" or e["source_batch"] == exclude_batch:
            continue
        domain_hit = bool(domain) and (domain in e["domains"]
                                       or domain == e["source_domain"])
        hay = f"{e['cue']} {e['lesson']} {e['phenomenon']}"
        kw_hits = sum(1 for tok in tokens if tok in hay)
        if not domain_hit and kw_hits == 0:
            continue
        score = (2.0 if domain_hit else 0.0) + min(kw_hits, 3) \
            + _CONF_WEIGHT.get(e["confidence"], 0.0)
        scored.append((score, e))
    scored.sort(key=lambda x: (-x[0], x[1]["ex_id"]))
    return [e for _s, e in scored[:limit]]


def cmd_experience(args) -> int:
    """经验库：index 重建索引 / mark 治理标记（retired/false_positive/active）。"""
    root = Path(args.root).expanduser().resolve()
    if args.action == "index":
        entries = build_experience_index(root)
        active = sum(1 for e in entries if e.get("state") == "active")
        print(f"experience index：{len(entries)} 条（active {active}）→ "
              f"{root / '_demands' / EXPERIENCE_DIR / 'INDEX.json'}")
        return 0
    ex_id = str(getattr(args, "ex_id", "") or "")
    state = str(getattr(args, "state", "") or "")
    if not ex_id or state not in ("retired", "false_positive", "active"):
        print("experience mark 失败：需 <EX-ID> --state retired|false_positive|active",
              file=sys.stderr)
        return 2
    exp_dir = root / "_demands" / EXPERIENCE_DIR
    exp_dir.mkdir(parents=True, exist_ok=True)
    governance = _experience_governance(root)
    governance[ex_id] = {"state": state, "reason": str(getattr(args, "reason", "") or ""),
                         "ts": datetime.now().isoformat(timespec="seconds")}
    _write_json(exp_dir / "governance.json", governance)
    build_experience_index(root)
    print(f"experience mark：{ex_id} → {state}（索引已重建，检索自动跳过非 active）")
    return 0


# ---------------------------------------------------------------------------
# 门禁注册表
# ---------------------------------------------------------------------------

GATE_DEFS: dict[str, dict] = {
    "00": {
        "file": "00_必读核销.md", "title": "必读核销（G0 事前门）", "prefix": "bidu",
        "check": check_bidu,
        "rules": {
            "bidu.file": "fail", "bidu.type": "fail", "bidu.list": "fail",
            "bidu.ref_format": "fail", "bidu.ref_missing": "fail", "bidu.line": "fail",
            "bidu.essence": "fail", "bidu.what": "fail", "bidu.not_what": "fail",
            # P0-2：清单列了必读但会话没读过（钩子记录为准）；
            # 无钩子环境是 read_unverifiable（warn），不误伤干净夹具
            "bidu.read": "fail", "bidu.read_unverifiable": "warn",
        },
    },
    "01": {
        "file": "01_需求原文.md", "title": "需求原文", "prefix": "req",
        "check": check_req,
        "rules": {"req.file": "fail", "req.verbatim": "fail", "req.background": "fail",
                  "req.quant": "fail", "req.verbatim_sha": "warn", "req.secret_hint": "warn"},
    },
    "01.5": {
        "file": "01.5_需求对标.md", "title": "需求对标", "prefix": "db",
        "check": check_duibiao,
        "rules": {
            "db.file": "fail", "db.dim_want": "fail", "db.dim_notwant": "fail",
            "db.dim_accept": "fail", "db.dim_doubt": "fail", "db.signature": "fail",
            # P0-1 认知校准（效 spec-kit clarify / proof-loop freeze AC）
            "db.clarify": "warn", "db.term_anchor": "warn", "db.vague": "warn",
            "db.clarify_mark": "warn", "db.changes": "warn", "db.ac_frozen": "warn",
            # decode_v1：中文口语解码 / 需求原子 / 模型可执行性（只对新批次生效）
            "db.decode": "fail", "db.cjk_scan": "fail", "db.cjk_scan_partial": "warn",
            "db.atoms": "fail", "db.model_ready": "fail",
            # schema v2 / P0-3：签核必须由 restate→用户确认→confirm 的对话证据链支撑
            "db.confirm_evidence": "fail",
            "db.state_order": "fail",
            "db.session_unverified": "warn",
            # 2026-11-26 独立验证：签核记录完整性 + 来源 + 可选 HMAC
            "db.confirm_integrity": "fail",
            "db.confirm_source": "warn",
            "db.confirm_sig": "fail",
        },
    },
    "02": {
        "file": "02_拆解.md", "title": "拆解", "prefix": "bd",
        "check": check_breakdown,
        "rules": {"bd.file": "fail", "bd.table": "fail", "bd.cell": "fail",
                  "bd.cycle": "fail", "bd.cycle_unknown": "warn", "bd.artifact": "warn",
                  # schema v2 / P0-2：02 必须是“大纲与框架”，七项缺一即红
                  "bd.outline.modules": "fail", "bd.outline.files": "fail",
                  "bd.outline.iface": "fail", "bd.outline.order": "fail",
                  "bd.outline.accept": "fail", "bd.outline.failfast": "fail",
                  "bd.tools_plan": "fail", "bd.tools_announced": "fail"},
    },
    "03": {
        "file": "03_定位证据.md", "title": "定位证据", "prefix": "ev",
        "check": check_evidence,
        "rules": {
            "ev.file": "fail", "ev.assertions": "fail", "ev.assertion_text": "fail",
            "ev.blocks": "fail", "ev.block_missing": "fail", "ev.command": "fail",
            "ev.output": "fail", "ev.verifiable": "fail", "ev.lock": "warn",
        },
    },
    "04": {
        "file": "04_外部先例.md", "title": "外部先例", "prefix": "pr",
        "check": check_precedent,
        "rules": {
            "pr.file": "fail", "pr.entry": "fail", "pr.source": "fail", "pr.points": "fail",
            "pr.fit": "fail", "pr.status": "fail", "pr.contradict": "warn", "pr.status_unclear": "warn",
            "pr.verified_by_hook": "warn",
            # schema v2 / P0-5：先报调研计划再检索
            "pr.plan": "fail",
        },
    },
    "05": {
        "file": "05_方案与预验证.md", "title": "方案与预验证", "prefix": "pl",
        "check": check_plan,
        "rules": {
            "pl.file": "fail", "pl.scheme": "fail", "pl.rejected": "fail", "pl.rollback": "fail",
            "pl.predict": "fail", "pl.order": "fail", "pl.rows": "fail",
            "pl.risk": "warn", "pl.impact": "warn", "pl.temp": "warn", "pl.writeback": "warn",
            # P0-3 回填 / P1-1 效果自检
            "pl.filled": "warn", "pl.effect": "warn", "pl.time": "warn",
            "pl.exec_order": "fail",
            # schema v2 / P0-4：候选方案对比 + 开工简报
            "pl.compare": "fail", "pl.select": "fail", "pl.reasons": "fail",
            "pl.brief": "fail",
            # 第 0 期 A2：候选假多样性（段级 Jaccard > 0.9）
            "pl.diversity": "warn",
            # 第 1 期 E3：成本列结构化量级
            "pl.cost": "warn",
        },
    },
    "06": {
        "file": "06_验收与销账.md", "title": "验收销账", "prefix": "cl",
        "check": check_close,
        "rules": {
            "cl.file": "fail", "cl.table": "fail", "cl.measured": "fail", "cl.conclusion": "fail",
            "cl.writeback": "fail", "cl.human": "fail", "cl.deviation": "warn", "cl.rollback": "warn",
            "cl.rollback_self": "warn",
            # P0-4 交付形态 / 06↔05 交叉
            "cl.cross": "warn", "cl.form": "warn", "cl.shot": "warn",
            "cl.visual_gap": "warn", "cl.cmd": "warn",
            "cl.vague": "warn", "cl.cross_015": "warn",
            "cl.verify": "fail", "cl.judge": "fail", "cl.judge_missing": "warn",
            "cl.judge_required": "fail",
            # 第 0 期 D1/D2：裁判独立性声明 / 产物自证表述绊线
            "cl.judge_independence": "warn", "cl.self_verdict": "warn",
            "cl.state_order": "fail", "cl.verify_matches_state": "fail", "cl.artifacts": "fail",
        },
    },
    "07": {
        "file": "07_经验回流.md", "title": "经验回流", "prefix": "ex",
        "check": check_jingyan,
        "rules": {
            "ex.file": "fail", "ex.entries": "fail",
            "ex.entry_fields": "warn", "ex.actionable": "warn", "ex.linked": "warn",
            "ex.no_copy": "warn", "ex.reuse_ids": "warn", "ex.consumed": "warn",
            # 第 1 期 B1：引用的上批经验与本批领域/cue 相关
            "ex.relevance": "warn",
        },
    },
}


def load_gate_specs() -> dict[str, dict]:
    """读取 gates/*.json：覆盖文件/标题/规则级别。坏 JSON 只告警不中断。"""
    specs: dict[str, dict] = {}
    if not GATES_DIR.is_dir():
        return specs
    for p in sorted(GATES_DIR.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 门禁配置解析失败，已忽略：{p.name}（{e}）", file=sys.stderr)
            continue
        board = data.get("board")
        if board in GATE_DEFS:
            specs[board] = data
        else:
            print(f"[warn] 门禁配置 board={board!r} 未知，已忽略：{p.name}", file=sys.stderr)
    for board, data in specs.items():
        for rid, cfg in (data.get("rules") or {}).items():
            if rid not in GATE_DEFS[board]["rules"]:
                if isinstance(cfg, dict) and (cfg.get("evolved") or cfg.get("detector")):
                    continue  # evolve 生成的动态规则：允许
                print(f"[warn] gates/{board}: 未知规则 id {rid!r}（忽略）", file=sys.stderr)
    return specs


# ---------------------------------------------------------------------------
# 评估 / 报告
# ---------------------------------------------------------------------------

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


def eval_gate(board: str, batch_dir: Path, root: Path, spec: dict) -> GateResult:
    global _CURRENT_BATCH, _CURRENT_SCHEMA
    _CURRENT_BATCH = batch_dir
    _CURRENT_SCHEMA = batch_schema(batch_dir)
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


def cmd_init(args) -> int:
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"init 失败：批次名非法（只允许字母/数字/._-，且不以符号开头）：{batch}", file=sys.stderr)
        return 2

    domain = str(getattr(args, "domain", "") or "").strip()
    if domain and not _DOMAIN_RE.match(domain):
        print(f"init 失败：--domain 非法（1-32 字、无空白与冒号）：{domain}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if batch_dir.exists() and any(batch_dir.iterdir()) and not args.force:
        print(f"init 失败：批次已存在且非空：{batch_dir}（如需覆盖加 --force）", file=sys.stderr)
        return 2

    if not TEMPLATES_DIR.is_dir():
        print(f"init 失败：模板目录不存在：{TEMPLATES_DIR}", file=sys.stderr)
        return 2

    batch_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    created: list[str] = []
    for board in STAGES:
        fname = GATE_DEFS[board]["file"]
        tpl = TEMPLATES_DIR / fname
        if not tpl.is_file():
            print(f"init 失败：模板缺失：{tpl}", file=sys.stderr)
            return 2
        content = (tpl.read_text(encoding="utf-8")
                   .replace("{{batch}}", batch)
                   .replace("{{date}}", today)
                   .replace("{{title}}", args.title or batch))
        _write_text_atomic(batch_dir / fname, content)
        created.append(fname)
    # B1 检索注入：同项目上批经验按领域/cue 命中才注入 00，上限 5 条；无命中不留空段
    injected = retrieve_experience(root, domain, args.title or batch, exclude_batch=batch)
    if injected:
        lines = ["", "## 上批经验（init 自动注入，核销时逐条确认适用性）", ""]
        for e in injected:
            lines.append(
                f"- {e['ex_id']}（来源 {e['source_batch']}，confidence={e['confidence'] or '-'}）"
                f"cue：{e['cue'] or '-'}；lesson：{e['lesson'] or e['phenomenon']}")
        p00 = batch_dir / GATE_DEFS["00"]["file"]
        _write_text_atomic(p00, p00.read_text(encoding="utf-8").rstrip() + "\n"
                           + "\n".join(lines) + "\n")
    meta = {
        "batch": batch, "title": args.title or batch, "created_at": datetime.now().isoformat(timespec="seconds"),
        "tool_version": VERSION,
        "schema": 3,
        "features": [DECODE_FEATURE, EXPERIENCE_FEATURE],
        "boards": list(STAGES),
    }
    if domain:
        meta["domain"] = domain
    if injected:
        meta["experience_injected"] = [e["ex_id"] for e in injected]
    _write_json(batch_dir / "_batch.json", meta)
    _register_batch(root, batch)  # 全局注册：批次可放在任意目录，签核取证不再要求「同项目」
    if not _ledger_emit(batch_dir, "init", {"schema": 3, "boards": list(STAGES),
                                            "tool_version": VERSION, "domain": domain}):
        print("init 失败：状态账本初始化失败（批次骨架已生成，可重跑 init --force）", file=sys.stderr)
        return 2

    print(f"init：批次 {batch} → {batch_dir}")
    for fname in created:
        print(f"  + {fname}")
    print(f"{len(created)} 个板块骨架已生成（模板：{TEMPLATES_DIR}）")
    if injected:
        print(f"上批经验注入 00：{len(injected)} 条"
              f"（{', '.join(e['ex_id'] for e in injected)}）")
    print("下一步（新流程 schema v2）：")
    print("  1) 跑 decode 看口语候选 → 填 00/01/01.5（解码表/原子表/模型自检）")
    print("     → 跑 restate 把完整复述发给用户 → 用户回「确认」→ 跑 confirm")
    print("  2) 用 use --prep 激活准备模式，填 02 大纲（模块/文件/接口/顺序/验收/止损/工具）")
    print("  3) 填 04 调研计划 + 05 候选方案对比 → 跑 brief 把简报卡片贴给用户 → use 正式执行")
    return 0


def cmd_check(args) -> int:
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"check 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"check 失败：批次目录不存在：{batch_dir}", file=sys.stderr)
        return 2
    abandoned = batch_dir / "_abandoned.md"
    if abandoned.is_file():
        print(f"check：批次 {batch} 已废弃（{abandoned}），跳过门禁（rc=0）。撤销：删除该文件。")
        return 0

    evp = batch_dir / "_evidence.json"
    if evp.is_file():
        try:
            rec = json.loads(evp.read_text(encoding="utf-8"))
        except ValueError:
            rec = {}
        if rec.get("engine") == "evidence":
            checks = rec.get("checks") or []
            defects = rec.get("defects")
            print(f"check：{batch} 由统一证据引擎管理（phase={rec.get('phase')}）")
            na = 0
            for c in checks:
                status = str(c.get("status") or "").lower()
                if status == "na":
                    label = "N-A"
                    na += 1
                elif status == "fail" or (not status and not c.get("ok")):
                    label = "FAIL"
                else:
                    label = "PASS"
                print(f"[{label}] {c.get('level')} {c.get('name')} — {c.get('detail')}")
            print(f"汇总：defects={defects}，未运行={na}（N-A 不计 defects）；报告：EVIDENCE-REPORT.md")
            return 0 if defects == 0 else 1

    stage = _norm_stage(args.stage)
    if args.stage is not None and stage is None:
        print(f"check 失败：--stage 非法：{args.stage}（可选 00/01/01.5/02/03/04/05/06/07）", file=sys.stderr)
        return 2

    specs = load_gate_specs()
    boards = batch_boards(batch_dir)
    if stage is not None:
        boards = [b for b in boards if b in STAGES[:STAGES.index(stage)]]
        if not boards:
            print(f"check 失败：--stage {stage} 之前没有可检查板块", file=sys.stderr)
            return 2

    t0 = time.perf_counter()
    results = [eval_gate(b, batch_dir, root, specs.get(b, {})) for b in boards]
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    signature_missing = any(
        g.board == "01.5" and (g.status == "MISSING" or any(f.rule == "db.signature" for f in g.findings))
        for g in results
    )
    hard_stop = bool(stage is not None and STAGES.index(stage) >= STAGES.index("02") and signature_missing)

    rc = 0
    if hard_stop:
        rc = 1
    elif args.strict and any(g.status == "FAIL" for g in results):
        rc = 1

    summary = {"pass": 0, "warn": 0, "fail": 0, "missing": 0}
    key = {"PASS": "pass", "WARN": "warn", "FAIL": "fail", "MISSING": "missing"}
    for g in results:
        summary[key[g.status]] += 1

    _freeze_ac_if_signed(batch_dir)
    report_path = write_report(root, batch, batch_dir, results, stage, args.strict, hard_stop, rc, elapsed_ms)
    if _CURRENT_SCHEMA >= 3 and ledger is not None:
        st = ledger.load_state(batch_dir)
        if isinstance(st, dict):
            gates = dict(st.get("gates") or {})
            for g in results:
                gates[g.board] = [f.rule for f in g.findings if f.level == "fail"]
            st["gates"] = gates
            st["stage_gates"] = {b: list(gates.get(b) or [])
                                 for b in ("01.5", "02", "04") if b in gates}
            st["gates_at"] = datetime.now().isoformat(timespec="seconds")
            ledger.write_state(batch_dir, st, TOOL_DIR, _state_dir())
    print_report(results, summary, elapsed_ms, stage, args.strict, hard_stop, report_path)
    return rc


DEFAULT_DENY_PATHS = [
    r"D:\<生产项目>",
    r"D:\<旧项目>",
    r"D:\<测试项目>",
]


def _goal_from_duibiao(batch_dir: Path) -> str:
    text = strip_comments(_read(batch_dir / "01.5_需求对标.md"))
    body = sec(h2_sections(text), "我理解你要什么") or ""
    for line in body.splitlines():
        s = line.strip().lstrip("-*").strip()
        if s:
            return s[:200]
    return ""


DIM_KEYS = ("我理解你要什么", "我理解你不想要什么", "验收标准", "疑点")


def _dims(batch_dir: Path) -> dict[str, str]:
    text = strip_comments(_read(batch_dir / "01.5_需求对标.md"))
    sections = h2_sections(text)
    out: dict[str, str] = {}
    for key in DIM_KEYS:
        body = sec(sections, key) or ""
        out[key] = body.strip()
    return out


def _signed(batch_dir: Path) -> bool:
    text = strip_comments(_read(batch_dir / "01.5_需求对标.md"))
    return any(re.match(r"^[ \t]*确认[ \t]*[:：]", ln) for ln in lines_outside_fences(text))


def _render_restatement(batch_dir: Path, batch: str) -> tuple[str, dict[str, str]]:
    """完整四维 + 解码摘要 + 原子摘要 + 模型自检摘要。

    2026-12-02：旧实现每个维度只取第一行，7 条验收只剩第 1 条；本版改为整段输出。
    """
    dims = _dims(batch_dir)
    text15 = strip_comments(_read(batch_dir / "01.5_需求对标.md"))
    lines = [
        f"## 01.5 复述（{batch}）——请核对后回复「确认」",
        "",
        "> 下面是完整翻译，不是摘要。你回复「确认」= 认可这份理解可以进入执行。",
        "",
        "### 1. 我理解你要什么",
        "",
        (dims["我理解你要什么"].strip() or "（空）"),
        "",
        "### 2. 我理解你不想要什么",
        "",
        (dims["我理解你不想要什么"].strip() or "（空）"),
        "",
        "### 3. 验收标准",
        "",
        (dims["验收标准"].strip() or "（空）"),
        "",
        "### 4. 疑点与我倾向的处理",
        "",
        (dims["疑点"].strip() or "（空）"),
    ]

    d_header, d_rows = _section_table(text15, "中文口语解码")
    if d_header is not None and d_rows:
        d_idx = {k: _col(d_header, k) for k in ("原话", "类型", "精准化", "处理")}
        lines += ["", "### 5. 中文口语解码（我把你的话翻译成了什么）", "",
                  "| 原话片段 | 类型 | 精准化表述 | 处理 |", "|---|---|---|---|"]
        for row in d_rows[:10]:
            cells = []
            for k in ("原话", "类型", "精准化", "处理"):
                i = d_idx.get(k)
                cells.append(row[i].strip() if i is not None and i < len(row) else "")
            lines.append("| " + " | ".join(cells) + " |")
        if len(d_rows) > 10:
            lines += ["", f"> 还有 {len(d_rows) - 10} 行；完整表在 01.5。"]
        lines += ["", "> 完整解码（含字面/真实意图/依据）见 01.5 的〔中文口语解码〕表。"]

    a_header, a_rows = _section_table(text15, "需求原子")
    if a_header is not None and a_rows:
        a_idx = {k: _col(a_header, k) for k in ("ID", "精准需求", "验收判据", "状态")}
        lines += ["", "### 6. 需求原子（确认后按这些执行）", "",
                  "| ID | 精准需求 | 验收判据 | 状态 |", "|---|---|---|---|"]
        for row in a_rows[:10]:
            cells = []
            for k in ("ID", "精准需求", "验收判据", "状态"):
                i = a_idx.get(k)
                cells.append(row[i].strip() if i is not None and i < len(row) else "")
            lines.append("| " + " | ".join(cells) + " |")
        if len(a_rows) > 10:
            lines += ["", f"> 还有 {len(a_rows) - 10} 行；完整表在 01.5。"]

    m_header, m_rows = _section_table(text15, "模型可执行性")
    if m_header is not None and m_rows:
        m_idx = {k: _col(m_header, k) for k in ("原子", "我会怎么做", "结论")}
        lines += ["", "### 7. 模型可执行性自检（模型自己说会怎么做）", "",
                  "| 原子 | 我会怎么做 | 结论 |", "|---|---|---|"]
        for row in m_rows[:10]:
            cells = []
            for k in ("原子", "我会怎么做", "结论"):
                i = m_idx.get(k)
                cells.append(row[i].strip() if i is not None and i < len(row) else "")
            lines.append("| " + " | ".join(cells) + " |")
        lines += ["", "> 标“需定义”的点必须已变成 [待澄清] 问题或显式假设；否则不算可执行。"]

    return "\n".join(lines) + "\n", dims


def _one_line(text: str) -> str:
    for line in text.splitlines():
        s = line.strip().lstrip("-*").strip()
        if s:
            return s
    return "（空）"


def _write_text_atomic(path: Path, text: str) -> None:
    """原子写：临时文件 + os.replace，避免崩溃/断电留下半截状态。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _ledger_emit(batch_dir: Path, event: str, payload: dict, session: str = "") -> bool:
    """追加状态事件；schema < 3 的老批次跳过（legacy 不追溯）。失败时打印原因并返回 False。"""
    if ledger is None:
        return True
    try:
        if batch_schema(batch_dir) < ledger.SCHEMA and not (batch_dir / ledger.STATE_FILE).is_file():
            return True
        ledger.append_event(batch_dir, event, payload, session=session, source="cli",
                            tool_dir=TOOL_DIR, state_dir=_state_dir())
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"状态账本拒绝：{event}：{exc}", file=sys.stderr)
        return False


def _ledger_precheck(batch_dir: Path, event: str) -> bool:
    """动文件前的状态机预检（schema 3 才生效；返回 False 时调用方应 rc=2）。"""
    if ledger is None or batch_schema(batch_dir) < ledger.SCHEMA:
        return True
    if not (batch_dir / ledger.STATE_FILE).is_file():
        return True
    ok, why = ledger.can_append(batch_dir, event)
    if not ok:
        print(f"状态账本拒绝：{event}：{why}", file=sys.stderr)
    return ok


def _write_json(path: Path, data: dict) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def cmd_decode(args) -> int:
    """从 01 原文列出中文口语坑位候选，供 agent 填 01.5 解码表。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"decode 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    text = strip_comments(_read(batch_dir / "01_需求原文.md"))
    req = sec(h2_sections(text), "需求原文") or text
    cands = _decode_candidates(req)
    limit = int(getattr(args, "limit", 20) or 20)
    print(f"# 中文口语解码候选（{batch}）")
    print(f"candidate_count={len(cands)}")
    type_counts: dict[str, int] = {}
    for c in cands:
        type_counts[c["type"]] = type_counts.get(c["type"], 0) + 1
    print("types=" + ",".join(f"{k}({v})" for k, v in type_counts.items()))
    if not cands:
        print("（未命中口语坑位；01 原文可能已经是具体需求，仍需在 01.5 解码表写『未命中』并说明）")
        return 0
    print("")
    print("| # | 原话片段 | 类型 | 所在句 | 建议骨架 |")
    print("|---|---|---|---|---|")
    for i, c in enumerate(cands[:limit], 1):
        ctx = str(c["context"]).replace("|", "\\|")
        skeleton = {
            "省略": "补全谁/什么/范围/条件；不确定就提问",
            "指代": "指向前文哪个对象；找不到就提问",
            "黑话": "翻译成可观察动作；内部术语先搜或问",
            "隐含约束": "写成显式约束并标置信度",
            "模糊量词": "换成可测阈值或参照物",
            "委婉": "判断是真请求/建议/拒绝；给选项确认",
            "歧义": "写出两种读法，让用户选",
        }.get(c["type"], "写真实意图+精准化表述")
        print(f"| {i} | {str(c['phrase']).replace('|', chr(92) + '|')} | {c['type']} | {ctx} | {skeleton} |")
    if len(cands) > limit:
        print(f"\n（已截断：共 {len(cands)} 个候选，只列前 {limit} 个；--limit 可调）")
    print("\n下一步：把每个候选写进 01.5 的〔中文口语解码〕表；"
          "“未命中/不适用”也要写一行，别留空。")
    return 0


def cmd_restate(args) -> int:
    """P0-3：把 01.5 的四维复述打到 stdout（给用户看），并落复述证据。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"restate 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    text, dims = _render_restatement(batch_dir, batch)
    missing = [k for k, v in dims.items() if len(v) < 8]
    if missing:
        print(f"restate 失败：01.5 四维未填全：{'、'.join(missing)}", file=sys.stderr)
        return 2
    print(text)
    if not _ledger_precheck(batch_dir, "restate"):
        return 2
    _write_json(batch_dir / "_restate_event.json", {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "batch": batch,
        "sha256": _norm_sha(text),
        "cwd": os.getcwd(),
    })
    _write_text_atomic(batch_dir / "_restatement.md", text)
    try:
        (batch_dir / "_route_session.json").unlink()
    except OSError:
        pass
    _register_batch(root, batch)  # 登记 cwd → 批次，钩子据此把「确认」原话路由进 inbox
    if not _ledger_emit(batch_dir, "restate", {"restate_sha": _norm_sha(text), "cwd": os.getcwd()}):
        return 2
    # 需求变了：旧简报作废，避免 _brief_event.json 与新状态机互相打架
    for stale in ("_brief_event.json", "_brief_card.md", "_brief.md"):
        try:
            (batch_dir / stale).unlink()
        except OSError:
            pass
    # 关键：复述后把本批设为 active，保证随后的「确认」进本批 inbox（E5 修复）
    _mark_active(root, batch)
    print("（复述证据已落盘：_restate_event.json / _restatement.md；用户回复「确认」后跑 confirm）")
    return 0


_CONFIRM_TOKEN = re.compile(r"(确认|同意|可以|按你说的|就这样|\bOK\b)", re.I)
_CONFIRM_NEG = re.compile(r"(不|没|未|别|勿|否|取消|停止|not|no)\s*$", re.I)
_CONFIRM_QUESTION = re.compile(r"[?？]|(?:吗|呢)[\s。！!]*$")
_CONFIRM_HEDGE = re.compile(r"(确认一下|确认下|核对一下|再想想|想想|再说|但是|不过|其实)")
_CONFIRM_TOPIC = re.compile(r"确认(的|机制|流程|环节|问题)")
# 追加条件/保留意见：说了就不算无条件签核（2026-11-24 第二轮评估反例）
_CONFIRM_CAVEAT = re.compile(
    r"(但|可是|然而|不过|先别|别动|别做|别按|别急|不要|暂缓|取消|改成|改一下|重来|再说)")
# 补充内容：签核同时改需求 → 必须重新 restate 再确认
_CONFIRM_ADDED = re.compile(r"(另外|补充|再加|还要|以及|顺便|同时|记得|注意)")
# 口语否定后缀（确认个屁/才怪）
_CONFIRM_SUFFIX_NEG = re.compile(r"(个屁|才怪|个鬼|个毛|毛线|屁)")
_CONFIRM_MAX_LEN = 60


def _is_confirmation(text: str) -> bool:
    """用户原话是否构成「确认」：否定/疑问/犹豫/保留意见/追加内容一律不算。

    反例（2026-11-24 两轮评估实测被旧实现误判的句子）：
      不确认，改一下 / 不同意 / 不可以，重来 / 不 OK / 没确认 / 尚未确认 /
      我确认一下 / 确认吗？ / 先别按你说的做 / 确认，但有个问题 /
      确认，但请先别动手 / 确认个屁 / 我确认这个需求，另外补充一条边界
    规则：疑问语气不算；犹豫词不算；把确认当话题说不算；确认词前紧邻否定不算；
    句中出现保留意见（但/不过/别/不要/暂缓/取消/改…）不算；
    句中出现追加内容（另外/补充/还要/记得…）不算——需求变了必须重新复述；
    口语否定后缀（个屁/才怪/个鬼）不算；超过 60 字的长句不算。
    """
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if not t or len(t) > _CONFIRM_MAX_LEN:
        return False
    if (_CONFIRM_QUESTION.search(t) or _CONFIRM_HEDGE.search(t)
            or _CONFIRM_TOPIC.search(t) or _CONFIRM_CAVEAT.search(t)
            or _CONFIRM_ADDED.search(t) or _CONFIRM_SUFFIX_NEG.search(t)):
        return False
    for m in _CONFIRM_TOKEN.finditer(t):
        prefix = t[max(0, m.start() - 6):m.start()]
        if _CONFIRM_NEG.search(prefix):
            continue
        return True
    return False


def cmd_confirm(args) -> int:
    """P0-3：只接受本会话里用户真实回复的“确认”，写入签核行 + 对话证据链。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"confirm 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    restate = _read_json_file(batch_dir / "_restate_event.json")
    if not restate:
        print("confirm 失败：没有复述证据（先跑 demand.py restate，把复述发给用户）", file=sys.stderr)
        return 2
    inbox = _read_jsonl(batch_dir / "_prompts_inbox.jsonl")
    candidates: list[dict] = []
    for x in inbox:
        if str(x.get("ts") or "") < str(restate.get("ts") or ""):
            continue
        if str(x.get("role") or "user") != "user":
            continue  # 宿主若标注非用户角色，不得用于签核
        if _is_confirmation(str(x.get("text") or "")):
            candidates.append(x)
    if not candidates:
        print("confirm 失败：本会话在复述之后没有用户『确认』原话（先停下来等用户回复）", file=sys.stderr)
        return 2

    def _text_digest(rec: dict) -> str:
        return hashlib.sha256(str(rec.get("text") or "").encode("utf-8")).hexdigest()

    # 完整性：inbox 的 sha256 字段必须与正文自洽；不自洽的记录不得用于签核
    consistent = [x for x in candidates
                  if str(x.get("sha256") or _text_digest(x)) == _text_digest(x)]
    if not consistent:
        print("confirm 失败：inbox 记录的 sha256 与正文不一致——拒绝签核", file=sys.stderr)
        return 2
    candidates = consistent
    # 可选加固：配置了 INBOX_KEY 时，只接受钩子签名过的原话
    key = _inbox_key()
    if key:
        signed = [x for x in candidates if _sig_ok(x, key)]
        if not signed:
            print("confirm 失败：已配置 ORIONWARDEN_INBOX_KEY，但复述后的『确认』原话"
                  "没有有效 HMAC 签名——拒绝签核", file=sys.stderr)
            return 2
        candidates = signed
    prompt = candidates[-1]
    bind = _read_json_file(batch_dir / "_route_session.json")
    bound = str((bind or {}).get("session_id") or "")
    sid = str(prompt.get("session_id") or "")
    if bound and sid and sid != bound:
        print(f"confirm 失败：该『确认』原话来自会话 {sid}，本批次已绑定会话 {bound}——"
              "别的会话不能签核本批次；请在本会话重跑 restate→确认。", file=sys.stderr)
        return 2
    name = args.name or "用户"
    date = datetime.now().strftime("%Y-%m-%d")
    if not _ledger_precheck(batch_dir, "confirm"):
        return 2
    db = batch_dir / "01.5_需求对标.md"
    text = _read(db)
    line = f"确认：{name} {date}"
    if re.search(r"(?m)^[ \t]*确认[ \t]*[:：].*$", text):
        text = re.sub(r"(?m)^[ \t]*确认[ \t]*[:：].*$", line, text, count=1)
    elif re.search(r"(?m)^##[ \t]*签核区[ \t]*$", text):
        text = re.sub(r"(?m)^(##[ \t]*签核区[ \t]*)$", r"\1\n\n" + line, text, count=1)
    else:
        text = text.rstrip() + "\n\n## 签核区\n\n" + line + "\n"
    _write_text_atomic(db, text)
    _write_json(batch_dir / "_confirmation.json", {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "batch": batch,
        "name": name,
        "date": date,
        "prompt_text": str(prompt.get("text") or ""),
        "prompt_sha256": str(prompt.get("sha256") or hashlib.sha256(
            str(prompt.get("text") or "").encode("utf-8")).hexdigest()),
        "prompt_ts": str(prompt.get("ts") or ""),
        "prompt_role": str(prompt.get("role") or "user"),
        "session_id": str(prompt.get("session_id") or ""),
        "source": str(prompt.get("source") or "batch_inbox"),
        "prompt_sig": str(prompt.get("sig") or ""),
        "restate_sha256": str(restate.get("sha256") or ""),
    })
    if not _ledger_emit(batch_dir, "confirm", {
        "name": name, "date": date,
        "prompt_sha256": str(prompt.get("sha256") or ""),
        "prompt_ts": str(prompt.get("ts") or ""),
        "session_id": str(prompt.get("session_id") or ""),
        "source": str(prompt.get("source") or "batch_inbox"),
        "prompt_sig": str(prompt.get("sig") or ""),
    }, session=str(prompt.get("session_id") or "")):
        return 2
    _freeze_ac_if_signed(batch_dir)
    print(f"confirm：已签核（{name} {date}）")
    print(f"  用户原话：{str(prompt.get('text') or '').strip()[:120]}")
    print("  证据链：_prompts_inbox.jsonl → _restate_event.json → _confirmation.json")
    return 0


def _brief_precondition_fails(batch_dir: Path, root: Path) -> list[str]:
    """brief 前置：01.5 签核证据、02 大纲、04 调研计划、05 方案对比（不含 pl.brief 自身）。"""
    global _CURRENT_BATCH, _CURRENT_SCHEMA
    _CURRENT_BATCH = batch_dir
    _CURRENT_SCHEMA = batch_schema(batch_dir)
    fails: list[str] = []
    for board in ("01.5", "02", "04", "05"):
        path = batch_dir / GATE_DEFS[board]["file"]
        if not path.is_file():
            fails.append(f"{board} 文件缺失")
            continue
        findings = GATE_DEFS[board]["check"](strip_comments(_read(path)), root)
        levels = dict(GATE_DEFS[board]["rules"])
        for f in findings:
            if levels.get(f.rule, f.level) == "fail" and f.rule != "pl.brief":
                fails.append(f"{board} {f.rule}: {f.message}")
    return fails


def _trim_lines(text: str, max_lines: int = 8) -> str:
    lines = [ln.rstrip() for ln in str(text or "").splitlines() if ln.strip()]
    if len(lines) <= max_lines:
        return "\n".join(lines)
    return "\n".join(lines[:max_lines]) + f"\n…（还有 {len(lines) - max_lines} 行，完整见 01.5/02/05）"


def _brief_card(batch: str, dims: dict[str, str], text02: str, text04: str, text05: str) -> str:
    """5 段用户卡片：用户能看懂、能直接在对话里核对。"""
    _h2, mrows = _section_table(text02, "模块划分", "模块")
    _h4, prows = _section_table(text04, "调研计划")
    _h5, crows = _section_table(text05, "候选方案对比", "方案对比")
    order = _section_text(text02, "执行顺序", "顺序与依赖") or ""
    risk = _section_text(text05, "风险等级", "风险") or ""
    rollback_body = _section_text(text05, "回滚") or ""
    roll_blocks = fences(rollback_body)

    selected, rejected = None, []
    for row in (crows or []):
        joined = " | ".join(x.strip() for x in row if x is not None)
        verdict = row[4].strip() if len(row) > 4 else ""
        if any(w in verdict for w in ("否", "否决", "不采用", "不选", "弃")):
            rejected.append(joined)
        elif any(w in verdict for w in ("选", "采用", "通过")):
            selected = joined

    lines = [
        f"# 开工简报卡（{batch}）",
        "",
        "> 给用户看：**请把下面整段原样贴到对话**。工具输出用户看不到；"
        "贴完后再执行。**不需要再回确认**。",
        "",
        "## 1. 你要什么",
        "",
        _trim_lines(dims["我理解你要什么"], 8) or "（空）",
        "",
        "## 2. 你不要什么",
        "",
        _trim_lines(dims["我理解你不想要什么"], 8) or "（空）",
        "",
        "## 3. 验收标准",
        "",
        _trim_lines(dims["验收标准"], 12) or "（空）",
        "",
        "## 4. 怎么做 / 选哪个方案",
        "",
    ]
    for row in (mrows or [])[:5]:
        cells = [x.strip() for x in row if x is not None]
        if len(cells) >= 2:
            lines.append(f"- 模块：{cells[0]} —— {cells[1]}")
    if order.strip():
        lines += ["", "执行顺序：", _trim_lines(order, 6)]
    if selected:
        lines += ["", f"- 选中方案：{selected}"]
    for row in rejected[:4]:
        lines.append(f"- 否决方案：{row}")
    if prows:
        lines.append(f"- 调研先例：{len(prows)} 条（明细见 04）")
    lines += [
        "",
        "## 5. 风险与回滚",
        "",
        _trim_lines(risk, 4) or "- 等级: 未填",
        "",
    ]
    for block in roll_blocks[:1]:
        lines += ["```bash", block.strip(), "```"]
    if not roll_blocks:
        lines.append("（回滚命令未填——先补 05 再执行）")
    lines += ["", f"- 验证：执行后跑 `python -X utf8 demand.py verify {batch} --root .`"]
    return "\n".join(lines) + "\n"


def _brief_card_ok(batch_dir: Path) -> tuple[bool, str]:
    """卡片存在且与 _brief_event.json 的 card_sha256 一致。"""
    event = _read_json_file(batch_dir / "_brief_event.json")
    card = batch_dir / "_brief_card.md"
    if not event:
        return False, "未生成开工简报（_brief_event.json）——先跑 demand.py brief"
    if not card.is_file():
        return False, "简报卡片不存在（_brief_card.md）——重跑 demand.py brief"
    want = str(event.get("card_sha256") or "")
    got = _sha_file(card)
    if not want:
        return False, "简报事件没有 card_sha256——重跑 demand.py brief"
    if want != got:
        return False, "简报卡片内容与事件指纹不一致（卡片被改）——重跑 demand.py brief"
    return True, ""


def cmd_brief(args) -> int:
    """P0-2/4/5：执行前把 大纲 + 调研计划 + 方案对比 一次性打给用户，并落简报证据。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"brief 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    if not _ledger_precheck(batch_dir, "brief"):
        return 2
    fails = _brief_precondition_fails(batch_dir, root)
    if fails:
        print("brief 拒绝：前置未过（先补齐，再 brief）", file=sys.stderr)
        for item in fails[:20]:
            print(f"  - {item}", file=sys.stderr)
        return 2

    text02 = strip_comments(_read(batch_dir / "02_拆解.md"))
    text04 = strip_comments(_read(batch_dir / "04_外部先例.md"))
    text05 = strip_comments(_read(batch_dir / "05_方案与预验证.md"))
    dims = _dims(batch_dir)
    h2, mrows = _section_table(text02, "模块划分", "模块")
    _h4, prows = _section_table(text04, "调研计划")
    _h5, crows = _section_table(text05, "候选方案对比", "方案对比")
    order = _section_text(text02, "执行顺序", "顺序与依赖") or ""
    risk = _section_text(text05, "风险等级", "风险") or ""
    rollback = _section_text(text05, "回滚") or ""

    lines = [
        f"# 开工简报（{batch}）",
        "",
        "## 1. 我理解的需求",
        f"- 想要：{_one_line(dims['我理解你要什么'])}",
        f"- 不要：{_one_line(dims['我理解你不想要什么'])}",
        f"- 验收：{_one_line(dims['验收标准'])}",
        "",
        "## 2. 大纲与框架",
    ]
    for row in (mrows or []):
        lines.append("- " + " ｜ ".join(x.strip() for x in row if x is not None))
    lines += ["", "执行顺序：", order.strip(), "", "## 3. 调研计划"]
    for row in (prows or []):
        lines.append("- " + " ｜ ".join(x.strip() for x in row if x is not None))
    lines += ["", "## 4. 候选方案对比（选中/否决及理由）"]
    for row in (crows or []):
        lines.append("- " + " ｜ ".join(x.strip() for x in row if x is not None))
    preflight = _brief_preflight(batch_dir, root, text05)
    lines += ["", "## 5. 风险与回滚", risk.strip(), "", rollback.strip(), "",
              "## 6. 预检（不阻塞，缺项执行前补齐）"]
    for item in preflight:
        lines.append(f"- {'✓' if item['ok'] else '⚠ 缺项'} {item['name']}：{item['detail']}")
    lines.append("")
    brief = "\n".join(lines)
    card = _brief_card(batch, dims, text02, text04, text05)
    print(card)
    for item in preflight:
        if not item["ok"]:
            print(f"⚠ 预检缺项 {item['name']}：{item['detail']}")
    components = _brief_components(text02, text04, text05)
    card_path = batch_dir / "_brief_card.md"
    _write_text_atomic(card_path, card)
    _write_json(batch_dir / "_brief_event.json", {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "batch": batch,
        "text_sha256": _norm_sha(brief),
        "card_sha256": _sha_file(card_path),
        "components": components,
        "preflight": preflight,
    })
    _write_text_atomic(batch_dir / "_brief.md", brief)
    if not _ledger_emit(batch_dir, "brief", {
        "components": components,
        "text_sha256": _norm_sha(brief),
        "card_sha256": _sha_file(card_path),
    }):
        return 2
    print("（简报卡片已落盘：_brief_event.json / _brief_card.md / _brief.md；"
          "把上面整段卡片原样贴到对话后再执行）")
    return 0


def cmd_use(args) -> int:
    """激活批次：写 .orionwarden/active，并按需生成 _scope.json（钩子上下文总线用）。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"use 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"use 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2

    signed = _signed(batch_dir)
    prep = bool(getattr(args, "prep", False))
    if not signed and not prep:
        print("use 拒绝：01.5 未签核。", file=sys.stderr)
        print("  流程：restate（复述给用户）→ 用户回「确认」→ confirm → use", file=sys.stderr)
        print("  只在准备阶段需要激活钩子时用：use --prep（钩子会硬拦项目写入/执行）", file=sys.stderr)
        return 2

    if DECODE_FEATURE in _batch_features(batch_dir) and not prep:
        ok, why = _brief_card_ok(batch_dir)
        if not ok:
            print(f"use 拒绝：{why}", file=sys.stderr)
            return 2

    ori = root / ".orionwarden"
    if not _ledger_precheck(batch_dir, "activate"):
        return 2
    ori.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(ori / "active", batch + "\n")

    scope_path = batch_dir / "_scope.json"
    created = False
    if not scope_path.is_file():
        defaults = _scope_defaults()
        scope = {
            "batch": batch,
            "goal": _goal_from_duibiao(batch_dir),
            "allow_paths": [str(root)],
            "neutral_paths": [str(Path.home() / ".zcode"), str(Path.home() / ".claude")],
            "deny_paths": _deny_paths(),
            "allow_cmd_prefixes": [sys.executable] + [
                p for p in os.environ.get("ORIONWARDEN_ALLOW_CMDS", "").split(os.pathsep) if p.strip()
            ],
            "boards": list(STAGES),
            "anchor_every": int(defaults.get("anchor_every", 8)),
            "unmapped_warn_ratio": float(defaults.get("unmapped_warn_ratio", 0.3)),
            "capture": str(defaults.get("capture", "commands")),
            "inject": str(defaults.get("inject", "auto")),
            "prep": prep,
            "schema": batch_schema(batch_dir),
        }
        _write_json(scope_path, scope)
        created = True
    else:
        scope = json.loads(scope_path.read_text(encoding="utf-8"))
        scope["prep"] = prep
        scope["schema"] = batch_schema(batch_dir)
        scope["goal"] = scope.get("goal") or _goal_from_duibiao(batch_dir)
        _write_json(scope_path, scope)

    if not _ledger_emit(batch_dir, "activate", {"prep": prep, "scope_sha256": _sha_file(scope_path)}):
        return 2
    print(f"use：当前批次 {batch}（{root}）")
    print(f"  模式：{'准备模式（未签核，写/执行硬拦）' if prep else '正式执行'}")
    print(f"  范围文件：{scope_path}{'（已生成）' if created else '（更新）'}")
    print(f"  目标：{_goal_from_duibiao(batch_dir) or '（未登记）'}")
    _register_batch(root, batch)
    return 0


def cmd_off(args) -> int:
    root = Path(args.root).expanduser().resolve()
    active = root / ".orionwarden" / "active"
    try:
        if active.is_file():
            active.unlink()
    except OSError as e:
        print(f"off 失败：{e}", file=sys.stderr)
        return 2
    print(f"off：已停用批次（{root}）")
    return 0


def cmd_adopt(args) -> int:
    """旧批次迁移：补 01.5 骨架（不伪造签核），并标记 legacy。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"adopt 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"adopt 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    target = batch_dir / "01.5_需求对标.md"
    if target.is_file():
        print(f"adopt：01.5 已存在，无需迁移（{batch}）")
        return 0

    tpl = TEMPLATES_DIR / "01.5_需求对标.md"
    if not tpl.is_file():
        print(f"adopt 失败：模板缺失：{tpl}", file=sys.stderr)
        return 2
    today = datetime.now().strftime("%Y-%m-%d")
    content = (tpl.read_text(encoding="utf-8")
               .replace("{{batch}}", batch)
               .replace("{{date}}", today)
               .replace("{{title}}", args.title or batch))
    _write_text_atomic(target, content)

    meta_path = batch_dir / "_batch.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        if not isinstance(meta, dict):
            meta = {}
    except Exception:  # noqa: BLE001
        meta = {}
    meta.update({
        "batch": batch,
        "title": args.title or meta.get("title") or batch,
        "legacy": True,
        "adopted_at": datetime.now().isoformat(timespec="seconds"),
        "tool_version": VERSION,
    })
    # adopt 重建了 01.5 ⇒ 旧签核冻结的验收哈希作废（否则 db.ac_frozen 必然误报）
    meta.pop("ac_sha256", None)
    _write_json(meta_path, meta)

    print(f"adopt：已为旧批次 {batch} 补 01.5 骨架（legacy 标记）")
    print(f"  文件：{target}")
    print("  注意：签核仍需机主完成；未签核时 check --stage 02 仍会硬停。")
    return 0


def _append_missing_sections(target: Path, template: Path) -> list[str]:
    """把模板里目标文件缺的 H2 节追加进去（只加骨架，不代填内容）。返回追加的标题。"""
    cur = target.read_text(encoding="utf-8") if target.is_file() else ""
    tpl = template.read_text(encoding="utf-8")
    cur_titles = {t.strip() for t, _ in h2_sections(strip_comments(cur))}
    added: list[str] = []
    chunks: list[str] = []
    for title, body in h2_sections(strip_comments(tpl)):
        if title.strip() in cur_titles:
            continue
        added.append(title.strip())
        chunks.append(f"## {title.strip()}\n\n{body.strip()}\n")
    if chunks:
        _write_text_atomic(target, cur.rstrip() + "\n\n" + "\n\n".join(chunks) + "\n")
    return added


def _infer_legacy_stage(batch_dir: Path) -> str:
    """升级旧批次时只推断 stage，不伪造事件历史。"""
    if (batch_dir / VERIFY_REPORT).is_file():
        return "verified"
    if (batch_dir / "_brief_event.json").is_file():
        return "briefed"
    text = strip_comments(_read(batch_dir / "01.5_需求对标.md"))
    if re.search(r"(?m)^[ \t]*确认[ \t]*[:：]", text):
        return "signed"
    return "draft"


def cmd_upgrade(args) -> int:
    """旧批次升 schema v3：只加骨架 + 发 migrate 事件（不伪造历史、不代签）。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"upgrade 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    if batch_schema(batch_dir) >= ledger.SCHEMA and not args.force:
        print(f"upgrade：{batch} 已是 schema v{ledger.SCHEMA}（如需补缺失节加 --force）")
        return 0
    meta = _read_batch_meta(batch_dir)
    meta["schema"] = ledger.SCHEMA
    meta["upgraded_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(batch_dir / "_batch.json", meta)
    added: dict[str, list[str]] = {}
    for board in ("02", "04", "05"):
        target = batch_dir / GATE_DEFS[board]["file"]
        tpl = TEMPLATES_DIR / GATE_DEFS[board]["file"]
        if target.is_file() and tpl.is_file():
            added[board] = _append_missing_sections(target, tpl)
    stage = _infer_legacy_stage(batch_dir)
    if not _ledger_emit(batch_dir, "migrate", {"from_schema": 2, "stage": stage, "legacy": True}):
        return 2
    print(f"upgrade：{batch} → schema v{ledger.SCHEMA}（migrate stage={stage}，历史事实标记 legacy）")
    for board, titles in added.items():
        print(f"  {board} 追加节：{'、'.join(titles) if titles else '（无缺失）'}")
    print("  注意：新节是空骨架，check --strict 会红到补齐为止；不会代填、不代签。")
    return 0


def cmd_probe(args) -> int:
    """固化一次命令执行：命令、原始输出、rc、sha、耗时（不改写既有文档）。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"probe 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"probe 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    command = list(args.command or [])
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("probe 失败：缺少命令（用法：probe <批次> --id E1 -- <命令...>）", file=sys.stderr)
        return 2
    probe_id = args.id or f"P{datetime.now().strftime('%H%M%S')}"
    started = time.perf_counter()
    status = 0
    try:
        proc = subprocess.run(
            command, cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=args.timeout,
        )
        stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as e:
        stdout = (e.stdout or "") if isinstance(e.stdout, str) else ""
        stderr = f"TIMEOUT after {args.timeout}s"
        rc = 124
    except Exception as e:  # noqa: BLE001
        stdout, stderr, rc = "", f"{type(e).__name__}: {e}", 125
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    digest = hashlib.sha256((stdout + stderr).encode("utf-8", errors="replace")).hexdigest()
    stored_out, trunc_out = _truncate_output(stdout)
    stored_err, trunc_err = _truncate_output(stderr)
    record = {
        "ts": datetime.now().isoformat(timespec="seconds"), "id": probe_id,
        "command": command, "cwd": str(root), "exit_code": rc,
        "duration_ms": elapsed_ms, "output_sha256": digest,
        "stdout": stored_out, "stderr": stored_err,
        "stdout_chars": len(stdout), "stderr_chars": len(stderr),
        "truncated": bool(trunc_out or trunc_err),
    }
    append_path = batch_dir / "_probes.jsonl"
    _append_jsonl_rotating(append_path, json.dumps(record, ensure_ascii=False))
    if not _ledger_emit(batch_dir, "probe", {
        "probe_id": probe_id, "command": command, "exit_code": rc,
        "output_sha256": digest, "duration_ms": elapsed_ms,
    }):
        return 2
    print(f"PROBE_OK id={probe_id} rc={rc} duration_ms={elapsed_ms} sha256={digest[:16]}…")
    print(f"  log: {append_path}")
    print("  —— 以下为原始输出（未改写）——")
    if stdout:
        print(stdout, end="" if stdout.endswith("\n") else "\n")
    if stderr:
        print(stderr, end="" if stderr.endswith("\n") else "\n", file=sys.stderr)
    return 0


def _render_table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return lines


def _replace_table(text: str, header: list[str], new_lines: list[str]) -> str | None:
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|") and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1]):
            if split_row(lines[i]) == header:
                j = i + 2
                while j < len(lines) and lines[j].strip().startswith("|"):
                    j += 1
                return "\n".join(lines[:i] + new_lines + lines[j:]) + "\n"
            i += 1
        else:
            i += 1
    return None


def cmd_table(args) -> int:
    """预测-实测对表：默认高亮未回填；--measure 回填；--write 写回 05（带备份）。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"table 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    path = root / "_demands" / batch / "05_方案与预验证.md"
    if not path.is_file():
        print(f"table 失败：05 不存在：{path}", file=sys.stderr)
        return 2
    text = _read(path)
    found = None
    for header, rows in parse_tables(strip_comments(text)):
        ip = next((i for i, h in enumerate(header) if ("预测" in h) or ("预期" in h)), None)
        im = next((i for i, h in enumerate(header) if "实测" in h), None)
        if ip is not None and im is not None:
            found = (header, rows, ip, im)
            break
    if not found:
        print("table 失败：未找到预测-实测表", file=sys.stderr)
        return 1
    header, rows, ip, im = found
    if ip >= im:
        print("table 警告：预测列位于实测列之后（顺序不合规）")
    dev_col = next((i for i, h in enumerate(header) if "偏差" in h), None)

    if args.measure:
        data = json.loads(Path(args.measure).read_text(encoding="utf-8"))
        items = data.get("rows") if isinstance(data, dict) else data
        for item in items or []:
            match = str(item.get("match", ""))
            for row in rows:
                if any(match and match in cell for cell in row):
                    if im < len(row):
                        row[im] = str(item.get("measured", row[im]))
                    if dev_col is not None and dev_col < len(row):
                        row[dev_col] = str(item.get("deviation", row[dev_col]))
                    break

    # P0-3（效 duvet/lobster 追溯自动化）：从 _probes.jsonl 自动回填实测列。
    # 命令证据不再依赖人手抄——probe 跑过的命令与预测表"验证命令"列按子串匹配。
    if getattr(args, "from_probes", False):
        bd = root / "_demands" / batch
        probes: list[dict] = []
        pp = bd / "_probes.jsonl"
        if pp.is_file():
            for line in pp.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line:
                    try:
                        probes.append(json.loads(line))
                    except ValueError:
                        continue
        cmd_col = next((i for i, h in enumerate(header)
                        if ("验证命令" in h) or ("命令" in h)), None)
        filled = 0
        for row in rows:
            want = ""
            if cmd_col is not None and cmd_col < len(row):
                want = row[cmd_col].strip().strip("`")
            if not want:
                continue
            key = want.split()[0] if want.split() else want
            for probe in reversed(probes):
                cmd_str = " ".join(str(x) for x in (probe.get("command") or []))
                if want and (want in cmd_str or (key and len(key) >= 3 and key in cmd_str)):
                    if im < len(row):
                        out = (probe.get("stdout") or "").strip().replace("\n", " ")
                        row[im] = (f"rc={probe.get('exit_code')} {out[:60]}".strip()
                                   + f" [auto:{probe.get('id')}]")
                    if dev_col is not None and dev_col < len(row):
                        row[dev_col] = "达标" if probe.get("exit_code") == 0 else "偏差（rc≠0）"
                    filled += 1
                    break
        print(f"from-probes：匹配回填 {filled} 行（_probes.jsonl 共 {len(probes)} 条）")

    print("| " + " | ".join(header) + " |")
    print("|" + "|".join(["---"] * len(header)) + "|")
    missing = 0
    for row in rows:
        cells = list(row)
        measured = cells[im] if im < len(cells) else ""
        if not re.search(r"\d", measured or ""):
            missing += 1
            cells[im] = (measured + " ⚠未回填") if measured else "⚠未回填"
        print("| " + " | ".join(cells) + " |")
    print(f"\n行数 {len(rows)}，未回填 {missing}，预测列位置 {ip + 1}，实测列位置 {im + 1}")

    if args.write:
        new_lines = _render_table(header, rows)
        updated = _replace_table(text, header, new_lines)
        if updated is None:
            print("table 失败：无法定位表格块（未写入）", file=sys.stderr)
            return 1
        backup = path.with_name(path.name + ".bak-" + datetime.now().strftime("%Y%m%d%H%M%S"))
        backup.write_text(text, encoding="utf-8")
        _write_text_atomic(path, updated)
        print(f"TABLE_WRITTEN {path}（备份 {backup.name}）")
    if not _ledger_emit(root / "_demands" / batch, "table", {
        "rows": len(rows), "missing": missing, "written": bool(args.write),
    }):
        return 2
    return 0


WRITEBACK_FILES = {"CHANGELOG.md", "BATCH_BOARD.md", "CONFIG.md", "PROGRESS.md", "TODO.md", "FILE_REGISTRY.md"}

# ---------------------------------------------------------------------------
# 第 1 期 E3：成本计量 / 预算对表 / brief 预检 / 数据治理
# ---------------------------------------------------------------------------

PROBE_OUTPUT_CAP = 20000  # _probes.jsonl 单条 stdout/stderr 存储上限（字符，头尾保留）
JSONL_ROTATE_BYTES = 4 * 1024 * 1024  # 与钩子 append_jsonl 同口径：超限轮转为 .1


def _truncate_output(text: str, cap: int = PROBE_OUTPUT_CAP) -> tuple[str, bool]:
    """头尾保留截断并显式标记（截断不是执行失败，读者不许据此诊断）。"""
    if len(text) <= cap:
        return text, False
    half = cap // 2
    omitted = len(text) - cap
    return (text[:half] + f"\n…[orionwarden 截断 {omitted} 字符，"
            f"原文 sha256 见 output_sha256]…\n" + text[-half:]), True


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


def _cost_summary(root: Path, batch_dir: Path) -> dict:
    """汇总已有计数，不造假：缺数据源时记入 gaps 并置 None。
    落盘格式 _cost.json：{batch, generated_at, probes, verify, evidence,
    gate_checks, hook, gaps, budget_table}。"""
    gaps: list[str] = []
    probes = _read_jsonl(batch_dir / "_probes.jsonl")
    if not probes:
        gaps.append("无 _probes.jsonl（未跑 probe 或已轮转）")
    verify_rep = _read_json_file(batch_dir / VERIFY_REPORT)
    checks = verify_rep.get("checks") or []
    if not verify_rep:
        gaps.append("无 _verify_report.json")
    evidence = _read_json_file(batch_dir / "_evidence.json")
    gate_rows = [r for r in _read_jsonl(root / "_demands" / "_gate_log.jsonl")
                 if r.get("batch") == batch_dir.name]
    hook_events = _read_jsonl(batch_dir / "_hook_events.jsonl")
    inbox = _read_jsonl(batch_dir / "_evidence_inbox.jsonl")
    if not hook_events:
        gaps.append("无 _hook_events.jsonl（无钩子环境，钩子调用/注入量不可计）")
    return {
        "batch": batch_dir.name,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "probes": {"count": len(probes),
                   "duration_ms": sum(int(p.get("duration_ms") or 0) for p in probes)},
        "verify": {"checks": len(checks),
                   "duration_ms": sum(int(c.get("duration_ms") or 0) for c in checks
                                      if isinstance(c, dict))},
        "evidence": {"failure_elapsed_s": evidence.get("failure_elapsed_s"),
                     "post_elapsed_s": evidence.get("post_elapsed_s")} if evidence else None,
        "gate_checks": {"count": len(gate_rows),
                        "duration_ms": sum(int(r.get("duration_ms") or 0)
                                           for r in gate_rows)},
        "hook": {"events": len(hook_events),
                 "evidence_excerpt_chars": sum(
                     len(str(r.get("output_excerpt") or "")) for r in inbox)},
        "gaps": gaps,
    }


def _budget_table(batch_dir: Path) -> dict:
    """预算对表（借预算恒等式）：预期阶段事件 vs ledger 实际，缺失/重复显式列出。
    close 本身在对表时尚未落账，故预期到 verify 为止；judge 为可选。"""
    expected = ["init", "restate", "confirm", "brief", "verify"]
    counts: dict[str, int] = {}
    if ledger is not None:
        try:
            for ev in ledger.read_events(batch_dir):
                et = str(ev.get("event") or "")
                counts[et] = counts.get(et, 0) + 1
        except Exception:  # noqa: BLE001
            counts = {}
    return {
        "expected": expected,
        "actual": counts,
        "missing": [e for e in expected if counts.get(e, 0) == 0],
        "duplicated": [e for e in expected if counts.get(e, 0) > 1],
    }


def _brief_preflight(batch_dir: Path, root: Path, text05: str) -> list[dict]:
    """brief 预检（不阻塞）：judge/verify 配置与成本预算声明，缺项显式提示，
    避免执行到一半才发现裁判未配置或预算没声明。"""
    judge_cfg = _judge_config(batch_dir)
    verify_cfg = _read_json_file(batch_dir / VERIFY_CONFIG)
    form = _delivery_form(batch_dir)
    verify_ok = bool((verify_cfg.get("checks") if isinstance(verify_cfg, dict) else None)) \
        or ("文档" in form) or ("UI" in form.upper())
    budget_ok = bool(_COST_QUANT_RE.search(text05))
    return [
        {"name": "judge 配置", "ok": bool(str(judge_cfg.get("cmd") or "").strip()),
         "detail": "已配置" if judge_cfg.get("cmd") else "未配置（close 时 cl.judge_missing WARN）"},
        {"name": "verify checks", "ok": verify_ok,
         "detail": f"形态={form or '未声明'}"
                   + ("" if verify_ok else f"，{_verify_config_hint()}")},
        {"name": "成本预算声明", "ok": budget_ok,
         "detail": "05 含可解析量级" if budget_ok else "05 无时长/轮次/金额量级（pl.cost WARN）"},
    ]


def _verify_config_hint() -> str:
    return f"执行类形态需在 {VERIFY_CONFIG} 配 checks"


def cmd_close(args) -> int:
    """销账检查：06 门禁项 + 回写目标真实存在（寄存器含批次号）+ 01.5 签核。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"close 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"close 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    abandoned = batch_dir / "_abandoned.md"
    if abandoned.is_file():
        print(f"close：批次 {batch} 已废弃（{abandoned}），跳过销账（rc=0）。撤销：删除该文件。")
        return 0

    evp = batch_dir / "_evidence.json"
    if evp.is_file():
        try:
            rec = json.loads(evp.read_text(encoding="utf-8"))
        except ValueError:
            rec = {}
        if rec.get("engine") == "evidence":
            print(f"close：{batch} 由统一证据引擎管理（phase={rec.get('phase')}，"
                  f"defects={rec.get('defects')}）；销账以 evidence finish 为准。")
            return 0 if rec.get("defects") == 0 else 1

    failures: list[str] = []
    global _CURRENT_BATCH, _CURRENT_SCHEMA
    _CURRENT_BATCH = batch_dir
    _CURRENT_SCHEMA = batch_schema(batch_dir)
    if not _ledger_precheck(batch_dir, "close"):
        return 2
    if not getattr(args, "no_verify", False) and _CURRENT_SCHEMA >= 2:
        rep = _verify_run(root, batch_dir)
        ok = bool(rep.get("all_pass"))
        print(f"verify（P0-2）：{rep.get('form') or '未声明形态'} · "
              f"{'通过' if ok else '未通过'} · checks={len(rep.get('checks') or [])}")
        if not ok:
            print(f"  ⚠ {rep.get('reason') or '见 _verify_report.json'}")
        if ok and _CURRENT_SCHEMA >= 3:
            artifacts = [{"path": a.get("path"), "sha256": a.get("sha256"),
                          "size": a.get("size")} for a in (rep.get("artifacts") or [])
                         if a.get("exists")]
            if not _ledger_emit(batch_dir, "verify", {
                "report_sha": _sha_file(batch_dir / VERIFY_REPORT),
                "all_pass": True, "form": rep.get("form"),
                "artifacts": artifacts, "checks": len(rep.get("checks") or []),
            }):
                return 2
    text06 = strip_comments(_read(batch_dir / "06_验收与销账.md"))
    findings = check_close(text06, root)
    for f in findings:
        if f.level == "fail":
            failures.append(f"06 {f.rule}: {f.message}")

    if any(f.rule == "db.signature" for f in check_duibiao(
            strip_comments(_read(batch_dir / "01.5_需求对标.md")), root)):
        failures.append("01.5 未签核")

    wb = sec(h2_sections(text06), "回写") or ""
    targets = []
    for raw in re.findall(r"`([^`]+)`", wb):
        p = raw.strip()
        if not re.search(r"[./\\]", p):
            continue
        fp = Path(p) if os.path.isabs(p) else root / p
        if not os.path.isabs(p) and not fp.exists():
            alt = batch_dir / p
            if alt.exists():
                fp = alt
        exists = fp.exists()
        is_register = fp.name in WRITEBACK_FILES
        has_id = (batch in _read(fp)) if (is_register and fp.is_file()) else True
        targets.append((p, exists, has_id))
        if not exists:
            failures.append(f"回写目标不存在：{p}")
        elif is_register and not has_id:
            failures.append(f"回写文件未含批次号：{p}")

    print(f"close · {batch}")
    print(f"  回写目标 {len(targets)} 个：" + ("全通过" if targets and not any(not e or not h for _, e, h in targets) else "有缺失"))
    for p, exists, has_id in targets:
        mark = "✓" if (exists and has_id) else "✗"
        print(f"    {mark} {p}" + ("" if exists else "（不存在）") + ("" if has_id else "（未含批次号）"))

    # P0-4：人工验收项 + 视觉验收缺口必须显著输出（不许藏在偏差记录里）
    sections06 = h2_sections(text06)
    human = (sec(sections06, "人工") or "").strip()
    vgap = (sec(sections06, "视觉验收缺口") or "").strip()
    print("  人工验收项（必须由人完成）：")
    if human and human not in ("无", "无。"):
        for line in human.splitlines():
            s = line.strip()
            if s and s not in ("无", "无。"):
                print(f"    • {s.lstrip('-*').strip()}")
    else:
        print("    • （未列出——如实际存在人工项请补进 06）")
    if vgap:
        print(f"  ⚠ 视觉验收缺口（未销账项）：{vgap[:200]}")

    # proof-loop 式 fresh PASS：--rerun 重跑 06 验收行里的 cmd= 片段。
    # 安全：不使用 shell（参数列表 + shlex）；含 shell 元字符的片段拒绝执行。
    if getattr(args, "rerun", False):
        rerun_total = 0
        rerun_fail = 0
        rerun_skipped = 0
        for line in text06.splitlines():
            for m in re.finditer(r"cmd\s*=\s*`([^`]+)`", line):
                cmd = m.group(1).strip()
                if any(ch in cmd for ch in "|&;<>$`"):
                    rerun_skipped += 1
                    print(f"    rerun SKIP（含 shell 元字符，拒绝执行）:: {cmd[:100]}")
                    continue
                rerun_total += 1
                try:
                    argv_cmd = shlex.split(cmd)
                    proc = subprocess.run(argv_cmd, shell=False, cwd=str(root),
                                          capture_output=True, text=True,
                                          encoding="utf-8", errors="replace",
                                          timeout=300)
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    rc = 124
                except Exception:  # noqa: BLE001
                    rc = 125
                if rc != 0:
                    rerun_fail += 1
                print(f"    rerun rc={rc} :: {cmd[:100]}")
        print(f"  fresh-verify：重跑 {rerun_total} 条（跳过 {rerun_skipped}），rc≠0 {rerun_fail} 条")
        if rerun_total and rerun_fail:
            failures.append(f"fresh-verify {rerun_fail}/{rerun_total} 条 rc≠0（验收不新鲜）")

    cost = _cost_summary(root, batch_dir)
    cost["budget_table"] = _budget_table(batch_dir)
    _write_json(batch_dir / "_cost.json", cost)
    bt = cost["budget_table"]
    print(f"  成本：probe {cost['probes']['count']} 次/{cost['probes']['duration_ms']}ms · "
          f"verify {cost['verify']['checks']} 项/{cost['verify']['duration_ms']}ms · "
          f"门禁检查 {cost['gate_checks']['count']} 次/{cost['gate_checks']['duration_ms']}ms · "
          f"钩子事件 {cost['hook']['events']}（_cost.json）")
    if bt["missing"] or bt["duplicated"]:
        print(f"  ⚠ 预算对表：缺失事件 {bt['missing'] or '无'} · "
              f"重复事件 {bt['duplicated'] or '无'}（预期 {'→'.join(bt['expected'])}）")
    else:
        print("  预算对表：预期阶段事件齐全无重复。")
    if failures:
        print("  未通过项：")
        for item in failures:
            print(f"    - {item}")
    else:
        print("  全部通过。")
        if not _ledger_emit(batch_dir, "close", {
            "writeback": [p for p, _, _ in targets],
            "failures": [],
        }):
            return 2
    rc = 0
    if args.strict and failures:
        rc = 1
    return rc


def cmd_verify(args) -> int:
    """P0-2：按交付形态对产物跑可配置验证，结果落 _verify_report.json。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"verify 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"verify 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    if (batch_dir / "_abandoned.md").is_file():
        print(f"verify：批次 {batch} 已废弃，跳过（rc=0）。")
        return 0
    evp = batch_dir / "_evidence.json"
    if evp.is_file():
        try:
            rec = json.loads(evp.read_text(encoding="utf-8"))
        except ValueError:
            rec = {}
        if rec.get("engine") == "evidence":
            print(f"verify：{batch} 由统一证据引擎管理（phase={rec.get('phase')}，"
                  f"defects={rec.get('defects')}）；验证记录见 EVIDENCE-REPORT.md。")
            return 0 if rec.get("defects") == 0 else 1
    global _CURRENT_BATCH, _CURRENT_SCHEMA
    _CURRENT_BATCH = batch_dir
    _CURRENT_SCHEMA = batch_schema(batch_dir)
    if not _ledger_precheck(batch_dir, "verify"):
        return 2
    rep = _verify_run(root, batch_dir)
    print(f"verify · {batch} · 交付形态={rep.get('form') or '未声明'}")
    for c in rep.get("checks") or []:
        mark = "✓" if c.get("rc") == c.get("expect_rc") else "✗"
        print(f"    {mark} {c.get('name')} · rc={c.get('rc')}（期望 {c.get('expect_rc')}）"
              + (f" · {c.get('tail')}" if c.get("tail") else ""))
    for a in rep.get("artifacts") or []:
        detail = f" {a['size']}B sha={str(a['sha256'])[:12]}…" if a["exists"] else "（不存在）"
        print(f"    {'✓' if a['exists'] else '✗'} {a['path']}{detail}")
    for s in rep.get("screenshots") or []:
        print(f"    {'✓' if s['exists'] else '✗'} 截图 {s['path']}"
              + ("" if s["exists"] else "（不存在）"))
    verdict = "通过" if rep.get("all_pass") else "未通过"
    print(f"  结果：{verdict}" + (f"（{rep.get('reason')}）" if rep.get("reason") else ""))
    print(f"  报告：{batch_dir / VERIFY_REPORT}")
    if rep.get("all_pass"):
        artifacts = [{"path": a.get("path"), "sha256": a.get("sha256"),
                      "size": a.get("size")} for a in (rep.get("artifacts") or [])
                     if a.get("exists")]
        if not _ledger_emit(batch_dir, "verify", {
            "report_sha": _sha_file(batch_dir / VERIFY_REPORT),
            "all_pass": True, "form": rep.get("form"),
            "artifacts": artifacts,
            "checks": len(rep.get("checks") or []),
        }):
            return 2
    return 0 if rep.get("all_pass") else 1


def cmd_judge(args) -> int:
    """P1-7：调用配置好的独立裁判（另一个模型），只读材料给出 accept/reject。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"judge 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"judge 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    cfg = _judge_config(batch_dir)
    cmd = str(cfg.get("cmd") or "").strip()
    if not cmd:
        print("judge：未配置独立裁判。在 ~/.orionwarden/judge.json 或批次 _judge.json 写："
              "\n  {\"cmd\": \"<另一个模型的命令> --flag\", \"independence\": "
              "{\"model\": \"<模型名>\", \"vendor\": \"<厂商>\", "
              "\"relation_to_executor\": \"与执行者不同模型\"}}"
              "\n适配器会收到 (prompt_path, out_path) 两个参数，须写出 "
              "{\"verdict\":\"accept|reject\",\"reasons\":[...],\"model\":\"...\"}。", file=sys.stderr)
        return 2
    if any(ch in cmd for ch in _SHELL_META):
        print("judge 失败：裁判命令含 shell 元字符，拒绝执行。", file=sys.stderr)
        return 2
    global _CURRENT_BATCH, _CURRENT_SCHEMA
    _CURRENT_BATCH = batch_dir
    _CURRENT_SCHEMA = batch_schema(batch_dir)
    if not _ledger_precheck(batch_dir, "judge"):
        return 2
    text06 = strip_comments(_read(batch_dir / "06_验收与销账.md"))
    payload = _judge_payload(batch_dir, root, text06)
    prompt_path = batch_dir / JUDGE_PROMPT
    _write_json(prompt_path, payload)
    prompt_sha = _judge_prompt_sha(payload)
    out_path = batch_dir / JUDGE_VERDICT
    try:
        out_path.unlink()
    except OSError:
        pass
    argv = shlex.split(cmd) + [str(prompt_path), str(out_path)]
    try:
        proc = subprocess.run(argv, shell=False, cwd=str(root),
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=int(cfg.get("timeout_s", 300)))
        adapter_rc = proc.returncode
    except subprocess.TimeoutExpired:
        adapter_rc = 124
    except Exception:  # noqa: BLE001
        adapter_rc = 125
    verdict = _read_json_file(out_path)
    if not verdict:
        print(f"judge 失败：适配器未产出 {JUDGE_VERDICT}（rc={adapter_rc}）。", file=sys.stderr)
        return 2
    v = str(verdict.get("verdict") or "").lower()
    if v not in ("accept", "reject"):
        print(f"judge 失败：verdict 不可判：{v!r}（只接受 accept/reject）。", file=sys.stderr)
        return 2
    verdict.update({
        "prompt_sha256": prompt_sha,
        "adapter": cmd,
        "model": str(verdict.get("model") or cfg.get("model") or "unknown"),
        "independence": _judge_independence(cfg),
        "ts": datetime.now().isoformat(timespec="seconds"),
    })
    _write_json(out_path, verdict)
    if not _ledger_emit(batch_dir, "judge", {
        "verdict": v, "prompt_sha256": prompt_sha,
        "model": str(verdict.get("model") or ""), "adapter": cmd,
    }):
        return 2
    print(f"judge · {batch} · {verdict['model']} → {v}")
    for r in (verdict.get("reasons") or [])[:5]:
        print(f"    - {r}")
    print(f"  证据：{out_path}（prompt_sha256={prompt_sha[:12]}…）")
    return 0 if v == "accept" else 1


def cmd_abandon(args) -> int:
    """废弃批次：写 _abandoned.md（check/close 跳过、status 标注），文件全部保留。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"abandon 失败：批次名非法：{batch}", file=sys.stderr)
        return 2
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"abandon 失败：批次目录不存在：{batch_dir}", file=sys.stderr)
        return 2
    reason = (args.reason or "").strip()
    if not reason:
        print("abandon 失败：必须给 --reason（说明为什么废弃）", file=sys.stderr)
        return 2
    md = batch_dir / "_abandoned.md"
    if md.is_file():
        print(f"abandon：{batch} 已标记废弃（{md}）；如需改原因先删除该文件")
        return 0
    if not _ledger_precheck(batch_dir, "abandon"):
        return 2
    _write_text_atomic(
        md,
        f"# 批次已废弃：{batch}\n\n"
        f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"- 原因：{reason}\n"
        "- 影响：demand status 显示「已废弃」，check/close 跳过门禁；"
        "批次文件（00-06/_prompts_inbox.jsonl）全部保留，仍可被其他批次引用溯源。\n"
        "- 撤销：删除本文件。\n")
    if not _ledger_emit(batch_dir, "abandon", {"reason": reason}):
        return 2
    print(f"abandon：{batch} → {md}")
    return 0


def cmd_evolve(args) -> int:
    """自我迭代：读跨批证据 → 生成规则生命周期提案；按白名单应用 level_change。"""
    root = Path(args.root).expanduser().resolve()
    if (root / "_demands").is_dir() is False:
        print(f"evolve 失败：没有 _demands 目录：{root / '_demands'}", file=sys.stderr)
        return 2
    if evolution is None:
        print("evolve 失败：evolution_core 不可用", file=sys.stderr)
        return 2
    if getattr(args, "mark_fp", None) or getattr(args, "mark_tp", None):
        rule = args.mark_fp or args.mark_tp
        kind = "false_positive" if args.mark_fp else "true_positive"
        ok = evolution.mark(root, rule, args.batch or "", args.reason or "", kind)
        if not ok:
            print(f"evolve 失败：规则不存在：{rule}", file=sys.stderr)
            return 2
        print(f"MARKED {kind} rule={rule} batch={args.batch or '-'}")
        return 0
    if getattr(args, "apply", None):
        ok, msg = evolution.apply(root, TOOL_DIR, args.apply)
        print(("evolve：" if ok else "evolve 失败：") + msg, file=sys.stdout if ok else sys.stderr)
        if ok:
            print("  下一步：python tests/meta_consistency.py（矩阵/文档已同步，回归必须全绿）")
        return 0 if ok else 2
    corpus_roots = [Path(x).expanduser().resolve()
                    for x in (getattr(args, "corpus_root", None) or [])]
    result = evolution.analyze(root, TOOL_DIR, since=int(getattr(args, "since", 20) or 20),
                               corpus_roots=corpus_roots)
    if getattr(args, "json", False):
        print(json.dumps({k: result[k] for k in ("n_batches", "batches", "health",
                                                 "lessons", "proposals_all", "report", "corpus")},
                         ensure_ascii=False, indent=2))
        return 0
    corpus = result.get("corpus") or {}
    print(f"evolve · 本地样本 {result['n_batches']} 批：{', '.join(result['batches']) or '无'}")
    if corpus.get("roots"):
        print(f"  外部语料：{len(corpus.get('batches') or [])} 批 / 干净批 {len(corpus.get('clean_batches') or [])} / "
              f"事故条目 {len(corpus.get('incidents') or [])}")
    print(f"  报告：{result['report']}")
    print(f"  提案：{len(result['proposals_all'])} 条（pending {sum(1 for p in result['proposals_all'] if p.get('status') == 'pending')}）")
    for p in result["proposals_all"]:
        if p.get("status") == "pending":
            print(f"    - {p.get('id')} {p.get('type')} {p.get('rule')} "
                  f"{p.get('from')}→{p.get('to')}")
        elif p.get("status", "").startswith("rejected"):
            print(f"    - {p.get('id')} {p.get('type')} {p.get('rule')} "
                  f"[{p.get('status')}] {str(p.get('reject_reason') or '')[:80]}")
    print("  纪律：apply 支持 level_change / create_rule（须双向验证）/ retire_candidate；受保护规则禁降级。")
    return 0


def cmd_state(args) -> int:
    """状态账本：show（打印 state）/ verify（校验链与物化视图）/ rebuild（从事件重建 + 重算 gates）。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"state 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    if ledger is None:
        print("state 失败：ledger_core 不可用", file=sys.stderr)
        return 2
    action = getattr(args, "action", "show") or "show"
    if action == "show":
        st = ledger.load_state(batch_dir)
        if not isinstance(st, dict):
            print(f"state：{batch} 无物化状态（schema < {ledger.SCHEMA} 的旧批次没有账本）")
            return 2
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    if action == "verify":
        events = ledger.read_events(batch_dir)
        st = ledger.load_state(batch_dir)
        chain_ok, chain_err = ledger.verify_chain(batch_dir)
        checks: list[tuple[str, bool, str]] = [("事件链", chain_ok, chain_err)]
        if not isinstance(st, dict):
            checks.append(("state", False, "缺少 _state.json"))
        else:
            checks.append(("event_count", int(st.get("event_count") or 0) == len(events),
                           f"state={st.get('event_count')} events={len(events)}"))
            last = str(events[-1]["sha"]) if events else "genesis"
            checks.append(("last_event_sha", str(st.get("last_event_sha") or "") == last,
                           f"state={str(st.get('last_event_sha'))[:8]} last={last[:8]}"))
            checks.append(("full_fingerprint",
                           str(st.get("full_fingerprint") or "") == ledger.full_fingerprint(batch_dir, TOOL_DIR, _state_dir()),
                           "文档/配置自 state 写入后被改动" if str(st.get("full_fingerprint") or "") != ledger.full_fingerprint(batch_dir, TOOL_DIR, _state_dir()) else ""))
        print(f"state verify · {batch}")
        for name, ok, detail in checks:
            print(f"  {'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail else ""))
        return 0 if all(ok for _, ok, _ in checks) else 1
    # rebuild
    try:
        with ledger.batch_lock(batch_dir):
            st = ledger.rebuild_state(batch_dir, TOOL_DIR, _state_dir())
            specs = load_gate_specs()
            global _CURRENT_BATCH, _CURRENT_SCHEMA
            _CURRENT_BATCH = batch_dir
            _CURRENT_SCHEMA = batch_schema(batch_dir)
            results = [eval_gate(b, batch_dir, root, specs.get(b, {})) for b in batch_boards(batch_dir)]
            st["gates"] = {g.board: [f.rule for f in g.findings if f.level == "fail"] for g in results}
            st["stage_gates"] = {b: list(st["gates"].get(b) or [])
                                 for b in ("01.5", "02", "04") if b in st["gates"]}
            st["gates_at"] = datetime.now().isoformat(timespec="seconds")
            ledger.write_state(batch_dir, st, TOOL_DIR, _state_dir())
    except Exception as exc:  # noqa: BLE001
        print(f"state rebuild 失败：{exc}", file=sys.stderr)
        return 2
    print(f"state rebuild · {batch} · stage={st.get('stage')} · events={st.get('event_count')} · gates={len(st.get('gates') or {})}")
    print(f"  state: {batch_dir / ledger.STATE_FILE}")
    print(f"  artifacts: {batch_dir / ledger.ARTIFACTS_FILE}")
    return 0


def cmd_status(args) -> int:
    root = Path(args.root).expanduser().resolve()
    base = root / "_demands"
    if not base.is_dir():
        print(f"（无 _demands 目录：{base}）")
        return 0
    dirs = sorted(p for p in base.iterdir() if p.is_dir())
    if not dirs:
        print("（_demands 下无批次）")
        return 0
    files = [GATE_DEFS[b]["file"] for b in STAGES]
    print(f"demand status · {base}")
    for d in dirs:
        bfiles = [GATE_DEFS[b]["file"] for b in batch_boards(d)]
        present = sum(1 for f in bfiles if (d / f).is_file())
        if (d / "_abandoned.md").is_file():
            print(f"  {d.name:28s} {present}/{len(bfiles)} 文件 · 已废弃（跳过门禁）")
            continue
        last = "未检查"
        rep = d / "_gate_report.json"
        if rep.is_file():
            try:
                data = json.loads(rep.read_text(encoding="utf-8"))
                s = data.get("summary", {})
                last = (f"上次 {data.get('generated_at', '?')} "
                        f"P{s.get('pass', 0)}/W{s.get('warn', 0)}/F{s.get('fail', 0)} "
                        f"rc={data.get('exit_code')}")
            except Exception:  # noqa: BLE001
                last = "报告损坏"
        print(f"  {d.name:28s} {present}/{len(bfiles)} 文件 · {last}")
    return 0


def cmd_evidence(args) -> int:
    """统一证据引擎入口：事实采集一次，9 板由证据记录投影。"""
    import evidence_core
    if args.action == "init":
        return evidence_core.cmd_init(args)
    if args.action == "status":
        return evidence_core.cmd_status(args)
    return evidence_core.cmd_finish(args)


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    parser = argparse.ArgumentParser(
        prog="demand.py", description="orionwarden 门禁交付流程（9 板块门禁）")
    parser.add_argument("--version", action="version", version=f"demand.py {VERSION} (orionwarden v1.0)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="生成批次 9 板块骨架")
    p_init.add_argument("batch", help="批次名（如 P1-DEMAND-CLI）")
    p_init.add_argument("--root", default=".", help="项目根目录（_demands 建在其下）")
    p_init.add_argument("--title", default=None, help="批次标题")
    p_init.add_argument("--force", action="store_true", help="覆盖已存在的非空批次")
    p_init.add_argument("--domain", default=None,
                        help="批次领域（如 code/docs/data）：domain scope 规则与经验检索按此过滤")
    p_init.set_defaults(func=cmd_init)

    p_check = sub.add_parser("check", help="校验批次（默认告警模式）")
    p_check.add_argument("batch", help="批次名")
    p_check.add_argument("--root", default=".", help="项目根目录")
    p_check.add_argument("--stage", default=None, help="阶段门：检查进入该阶段前的板块（02 起含硬停）")
    p_check.add_argument("--strict", action="store_true", help="严格模式：FAIL 时 rc=1")
    p_check.set_defaults(func=cmd_check)

    p_status = sub.add_parser("status", help="批次总览")
    p_status.add_argument("--root", default=".", help="项目根目录")
    p_status.set_defaults(func=cmd_status)

    p_use = sub.add_parser("use", help="激活批次（钩子上下文总线用；未签核需 --prep）")
    p_use.add_argument("batch", help="批次名")
    p_use.add_argument("--root", default=".", help="项目根目录")
    p_use.add_argument("--prep", action="store_true", help="准备模式：未签核时也激活，但钩子硬拦写/执行")
    p_use.set_defaults(func=cmd_use)

    p_decode = sub.add_parser("decode", help="从 01 原文列出中文口语坑位候选（供 01.5 解码表）")
    p_decode.add_argument("batch", help="批次名")
    p_decode.add_argument("--root", default=".", help="项目根目录")
    p_decode.add_argument("--limit", type=int, default=20, help="最多列几个候选")
    p_decode.set_defaults(func=cmd_decode)

    p_restate = sub.add_parser("restate", help="输出 01.5 四维复述（复述证据落盘）")
    p_restate.add_argument("batch", help="批次名")
    p_restate.add_argument("--root", default=".", help="项目根目录")
    p_restate.set_defaults(func=cmd_restate)

    p_confirm = sub.add_parser("confirm", help="用户对话里回“确认”后落签核（拒绝无原话/无复述）")
    p_confirm.add_argument("batch", help="批次名")
    p_confirm.add_argument("--root", default=".", help="项目根目录")
    p_confirm.add_argument("--name", default=None, help="签核人名字（默认：用户）")
    p_confirm.set_defaults(func=cmd_confirm)

    p_brief = sub.add_parser("brief", help="开工简报：大纲+调研计划+方案对比（简报证据落盘）")
    p_brief.add_argument("batch", help="批次名")
    p_brief.add_argument("--root", default=".", help="项目根目录")
    p_brief.set_defaults(func=cmd_brief)

    p_upgrade = sub.add_parser("upgrade", help="旧批次升 schema v2（只加骨架，不代填/不代签）")
    p_upgrade.add_argument("batch", help="批次名")
    p_upgrade.add_argument("--root", default=".", help="项目根目录")
    p_upgrade.add_argument("--force", action="store_true", help="已是 v2 也补缺失节")
    p_upgrade.set_defaults(func=cmd_upgrade)

    p_off = sub.add_parser("off", help="停用当前批次")
    p_off.add_argument("--root", default=".", help="项目根目录")
    p_off.set_defaults(func=cmd_off)

    p_abandon = sub.add_parser("abandon", help="废弃批次（空壳/被取代；check/close 跳过、status 标注）")
    p_abandon.add_argument("batch", help="批次名")
    p_abandon.add_argument("--root", default=".", help="项目根目录")
    p_abandon.add_argument("--reason", default=None, help="废弃原因（必填）")
    p_abandon.set_defaults(func=cmd_abandon)

    p_adopt = sub.add_parser("adopt", help="旧批次迁移（补 01.5 骨架，legacy 标记）")
    p_adopt.add_argument("batch", help="批次名")
    p_adopt.add_argument("--root", default=".", help="项目根目录")
    p_adopt.add_argument("--title", default=None, help="批次标题")
    p_adopt.set_defaults(func=cmd_adopt)

    p_probe = sub.add_parser("probe", help="固化命令执行（命令+原始输出+sha）")
    p_probe.add_argument("batch", help="批次名")
    p_probe.add_argument("--root", default=".", help="项目根目录")
    p_probe.add_argument("--id", default=None, help="证据编号（如 E1）")
    p_probe.add_argument("--timeout", type=int, default=60, help="超时秒数")
    p_probe.add_argument("command", nargs="+", help="-- 之后的命令（不经 shell）")
    p_probe.set_defaults(func=cmd_probe)

    p_verify = sub.add_parser("verify", help="产物级验证（按交付形态跑 _verify.json 的 checks，落 _verify_report.json）")
    p_verify.add_argument("batch", help="批次名")
    p_verify.add_argument("--root", default=".", help="项目根目录")
    p_verify.set_defaults(func=cmd_verify)

    p_judge = sub.add_parser("judge", help="独立裁判（配置好的另一个模型只读材料给 accept/reject）")
    p_judge.add_argument("batch", help="批次名")
    p_judge.add_argument("--root", default=".", help="项目根目录")
    p_judge.set_defaults(func=cmd_judge)

    p_state = sub.add_parser("state", help="状态账本：show / verify / rebuild（schema 3 事件链）")
    p_state.add_argument("batch", help="批次名")
    p_state.add_argument("action", nargs="?", default="show", choices=["show", "verify", "rebuild"],
                         help="show（默认）/ verify（校验哈希链与物化视图）/ rebuild（从事件重建）")
    p_state.add_argument("--root", default=".", help="项目根目录")
    p_state.set_defaults(func=cmd_state)

    p_evolve = sub.add_parser("evolve", help="自我迭代：规则生命周期提案（level_change/create_rule/retire）")
    p_evolve.add_argument("--root", default=".", help="项目根目录（读 _demands 下所有批次）")
    p_evolve.add_argument("--corpus-root", action="append", default=[],
                          help="外部真实批次根（可重复；只读，只用于候选/双向验证）")
    p_evolve.add_argument("--since", type=int, default=20, help="只看最近 N 个批次")
    p_evolve.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    p_evolve.add_argument("--apply", default=None,
                          help="应用提案：level_change / create_rule / retire_candidate")
    p_evolve.add_argument("--mark-fp", default=None, help="标记误报：规则 ID")
    p_evolve.add_argument("--mark-tp", default=None, help="标记真命中：规则 ID")
    p_evolve.add_argument("--batch", default=None, help="配合 --mark-fp/--mark-tp 的批次名")
    p_evolve.add_argument("--reason", default=None, help="标记原因")
    p_evolve.set_defaults(func=cmd_evolve)

    p_table = sub.add_parser("table", help="预测-实测对表（回填/高亮）")
    p_table.add_argument("batch", help="批次名")
    p_table.add_argument("--root", default=".", help="项目根目录")
    p_table.add_argument("--measure", default=None, help="回填数据 JSON（rows: match/measured/deviation）")
    p_table.add_argument("--from-probes", dest="from_probes", action="store_true",
                         help="从 _probes.jsonl 自动匹配回填实测列（P0-3）")
    p_table.add_argument("--write", action="store_true", help="写回 05（自动备份）")
    p_table.set_defaults(func=cmd_table)

    p_close = sub.add_parser("close", help="销账检查（06 + 回写目标 + 签核）")
    p_close.add_argument("batch", help="批次名")
    p_close.add_argument("--root", default=".", help="项目根目录")
    p_close.add_argument("--strict", action="store_true", help="有未通过项时 rc=1")
    p_close.add_argument("--no-verify", action="store_true",
                         help="跳过产物级验证（不推荐；仅用于只读/无产物批次）")
    p_close.add_argument("--rerun", action="store_true",
                         help="重跑 06 验收行 cmd= 片段（fresh verifier，含 shell 元字符的片段拒绝执行）")
    p_close.set_defaults(func=cmd_close)

    p_exp = sub.add_parser("experience", help="经验库：index 重建索引 / mark 治理标记")
    p_exp.add_argument("action", choices=["index", "mark"])
    p_exp.add_argument("ex_id", nargs="?", default=None, help="mark 时的 EX-ID")
    p_exp.add_argument("--root", default=".", help="项目根目录")
    p_exp.add_argument("--state", default=None,
                       help="mark 状态：retired / false_positive / active")
    p_exp.add_argument("--reason", default=None, help="mark 原因（时效复核留痕）")
    p_exp.set_defaults(func=cmd_experience)

    p_ev = sub.add_parser("evidence", help="统一证据引擎：复现/定位/验证/渲染（模型只改代码）")
    p_ev.add_argument("action", choices=["init", "status", "finish"])
    p_ev.add_argument("batch", help="批次名")
    p_ev.add_argument("--root", default=".", help="项目根目录")
    p_ev.add_argument("--test", default="", help="失败测试命令（init 必填）")
    p_ev.add_argument("--task", default="", help="任务文件（默认 <root>/task.md）")
    p_ev.add_argument("--test-file", default="", help="测试文件（默认从命令推断）")
    p_ev.add_argument("--root-cause", default="", help="一句话根因（finish 必填）")
    p_ev.add_argument("--impact-cmd", default="", help="受影响测试命令（可选，L2）")
    p_ev.add_argument("--spec-cmd", default="", help="规格/验收测试命令（可选，L4）")
    p_ev.add_argument("--adversary-cmd", default="", help="对抗验证命令（可选，L5；rc=0 为未找到反例）")
    p_ev.add_argument("--signoff-file", default="", help="独立签收 JSON（可选，L7；verdict=accept）")
    p_ev.add_argument("--allow-extra", action="append", default=[],
                      help="允许的超范围文件:理由（可重复）")
    p_ev.add_argument("--allow-api-break", action="append", default=[],
                      help="允许的公开 API 删除/签名变更：符号:理由（可重复）")
    p_ev.add_argument("--allow-new", action="append", default=[],
                      help="允许的新增源码文件：文件:理由（可重复）")
    p_ev.add_argument("--timeout", type=int, default=300)
    p_ev.add_argument("--allow-green", action="store_true",
                      help="允许绿基线（refactor/feature；oracle 来自隐藏/影响测试）")
    p_ev.set_defaults(func=cmd_evidence)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
