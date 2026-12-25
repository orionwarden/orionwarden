#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand_borrow — LF-BORROW-001 冷路径借鉴逻辑（LoopForge 对标）。

纪律：本模块只被 demand_cli 在命令函数内懒加载；钩子热路径禁止导入。
全部机制落在 init/brief/check/close/inbox/rework 等冷路径，速度代价为零热路径增量。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
CORE_BOARDS = ("01.5", "02", "05", "06")  # 条件跳板永不跳核心板
SKIPPABLE_BOARDS = ("00", "01", "03", "04", "07")
JOIN_MODES = ("all_success", "min_one_success")

# ---------------------------------------------------------------- 预设蓝本
# 只读蓝本：init 时复制进批次 _preset.md（副本可改，原版在代码内不可改）。
PRESETS: dict[str, dict] = {
    "bugfix": {
        "domain": "code",
        "title_hint": "缺陷修复",
        "points": [
            "先复现：失败测试/最小复现命令写进 03 定位证据，复现不了不修",
            "根因一句话写进 01.5 疑点，修法只动根因所在模块",
            "回归：原失败命令转绿 + 相邻套件 rc=0，证据进 06",
            "防复发：同类入口扫一遍，结论写 07 经验回流",
        ],
        "routing": "",
    },
    "feature": {
        "domain": "code",
        "title_hint": "新功能",
        "points": [
            "接口先行：02 写清新接口/数据契约与兼容边界再动手",
            "候选至少两案真对比（05），选中理由写可测判据",
            "新行为必有新测试，旧行为回归套件全绿",
            "文档同步：README/CHANGELOG 与实现同批交付",
        ],
        "routing": "",
    },
    "docs": {
        "domain": "docs",
        "title_hint": "文档交付",
        "points": [
            "产物即文档：06 回写清单列全目标文件与锚点",
            "事实逐条可溯源，未核验如实标注，不编造数字",
            "链接与计数与仓库现状一致，meta 断言兜底",
        ],
        "routing": "标签: docs 跳过: 03",
    },
}


def preset_text(name: str, batch: str) -> str:
    p = PRESETS[name]
    lines = [f"# 预设蓝本副本（{name} · {batch}）", "",
             "> 蓝本原版在 demand_borrow.PRESETS 只读；本文件是复制进批次的副本，可改。", ""]
    lines += [f"- {x}" for x in p["points"]]
    if p["routing"]:
        lines += ["", "## 条件跳板", "", f"- {p['routing']}"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 成本口径
# 价表：版本+核价日期随表走；内置为示例价目（结算以供应商账单为准），
# 项目可在 <root>/_demands/_pricing.json 覆盖（同构：version/checked_at/models）。
PRICE_TABLE: dict = {
    "version": "2026-12-25-v1",
    "checked_at": "2026-12-25",
    "source": "内置示例价目（USD/1M tokens），结算以供应商账单为准；可用 _demands/_pricing.json 覆盖",
    "models": {
        # model: [input, output, cache_read, cache_write] USD per 1M tokens
        "example-large": [3.0, 15.0, 0.3, 3.75],
        "example-small": [0.25, 1.25, 0.03, 0.3],
    },
}


def load_price_table(root: Path) -> dict:
    p = root / "_demands" / "_pricing.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("models"), dict):
            return data
    except (OSError, ValueError):
        pass
    return PRICE_TABLE


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cost_accounting(records: list[dict], table: dict) -> dict:
    """成本口径（借 LoopForge）：上报优先、占位 0 归一为未上报、
    输入/输出/缓存分项、覆盖率显式、未知≠免费（无可计价记录时 total=None）。"""
    models = table.get("models") or {}
    breakdown = {"input_tokens": 0, "output_tokens": 0,
                 "cache_read_tokens": 0, "cache_write_tokens": 0}
    reported_total = 0.0
    estimated_total = 0.0
    priced = 0
    unknown: list[str] = []
    for i, r in enumerate(records):
        if not isinstance(r, dict):
            unknown.append(f"#{i} 非对象记录")
            continue
        toks = {}
        for k in breakdown:
            v = _num(r.get(k))
            toks[k] = int(v) if v is not None and v > 0 else 0
            breakdown[k] += toks[k]
        reported = _num(r.get("reported_cost_usd"))
        if reported is not None and reported > 0:
            reported_total += reported
            priced += 1
            continue
        # reported 缺失或占位 0 → 按价表估算；无价/无 token → 未知（不显示成免费）
        price = models.get(str(r.get("model") or ""))
        if not price or not any(toks.values()):
            unknown.append(f"#{i} model={r.get('model') or '?'} 无价目或无 token 分项")
            continue
        est = (toks["input_tokens"] * price[0] + toks["output_tokens"] * price[1]
               + toks["cache_read_tokens"] * price[2]
               + toks["cache_write_tokens"] * price[3]) / 1_000_000
        estimated_total += est
        priced += 1
    total_records = len(records)
    return {
        "price_table_version": table.get("version"),
        "price_checked_at": table.get("checked_at"),
        "price_source": table.get("source"),
        "records": total_records,
        "priced_records": priced,
        "coverage_pct": (round(priced * 100 / total_records, 1)
                         if total_records else None),
        "breakdown_tokens": breakdown,
        "reported_usd": round(reported_total, 6) if reported_total else None,
        "estimated_usd": round(estimated_total, 6) if estimated_total else None,
        # 未知≠免费：一条都计不了价时 total 为 None，绝不显示 0 元
        "total_usd": (round(reported_total + estimated_total, 6)
                      if priced else None),
        "unknown": unknown,
        "note": "上报费用优先；占位 0 归一为未上报后按价表估算；估算非结算账单",
    }


# ---------------------------------------------------------------- 配置指纹
def config_fingerprint(tool_dir: Path = TOOL_DIR) -> str:
    """规则+模板内容指纹：confirm/brief 时记录，check 时比对（防签核后悄悄改规则）。"""
    h = hashlib.sha256()
    for sub in ("gates", "templates"):
        d = tool_dir / sub
        if d.is_dir():
            for p in sorted(d.rglob("*")):
                if p.is_file():
                    h.update(p.relative_to(tool_dir).as_posix().encode("utf-8"))
                    h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def recorded_fingerprint(batch_dir: Path) -> tuple[str, str]:
    """返回 (指纹, 来源)：brief 优先，其次 confirm。"""
    for fname, src in (("_brief_event.json", "brief"),
                       ("_confirmation.json", "confirm")):
        try:
            data = json.loads((batch_dir / fname).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        fp = str((data or {}).get("config_fingerprint") or "")
        if fp:
            return fp, src
    return "", ""


# ---------------------------------------------------------------- rework/stale
def read_reworks(batch_dir: Path) -> list[dict]:
    rows = []
    p = batch_dir / "_rework.jsonl"
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except OSError:
        pass
    return rows


def stale_verify(batch_dir: Path) -> dict | None:
    """最后一次打回晚于 verify 报告 → 旧验收 stale，不进销账。"""
    reworks = read_reworks(batch_dir)
    if not reworks:
        return None
    last = reworks[-1]
    try:
        rep = json.loads((batch_dir / "_verify_report.json").read_text(encoding="utf-8"))
        rep_ts = str(rep.get("ts") or "")
    except (OSError, ValueError):
        rep_ts = ""
    if str(last.get("ts") or "") > rep_ts:
        return last
    return None


# ---------------------------------------------------------------- inbox
def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def batch_state(root: Path, batch_dir: Path) -> dict:
    meta = _read_json(batch_dir / "_batch.json")
    state = _read_json(batch_dir / "_state.json")
    stage = str(state.get("stage") or "")
    closed = stage == "closed" or bool(state.get("closed"))
    abandoned = (batch_dir / "_abandoned.md").is_file() or stage == "abandoned"
    signed = (batch_dir / "_confirmation.json").is_file()
    briefed = (batch_dir / "_brief_event.json").is_file()
    deps = [str(x) for x in (meta.get("depends_on") or []) if str(x).strip()]
    dep_open = []
    for d in deps:
        dd = root / "_demands" / d
        ds = _read_json(dd / "_state.json")
        if not (str(ds.get("stage") or "") == "closed" or ds.get("closed")):
            dep_open.append(d)
    if abandoned:
        cat = "已废弃"
    elif closed:
        cat = "已销账"
    elif dep_open:
        cat = "阻塞"
    elif not signed:
        cat = "待签核"
    elif not briefed:
        cat = "可开工"
    else:
        cat = "待验收"
    return {"batch": batch_dir.name, "category": cat, "stage": stage,
            "signed": signed, "briefed": briefed,
            "depends_on": deps, "depends_open": dep_open,
            "title": str(meta.get("title") or "")}


def inbox(root: Path) -> list[dict]:
    base = root / "_demands"
    if not base.is_dir():
        return []
    out = []
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        if not (d / "_batch.json").is_file() and not list(d.glob("0*.md")):
            continue  # _experience/_evolution 等非批次目录
        out.append(batch_state(root, d))
    return out


# ---------------------------------------------------------------- 路由/join
_ROUTE_RE = re.compile(r"标签\s*[:：]\s*([A-Za-z0-9._-]+)\s+跳过\s*[:：]\s*([0-9.,，\s]+)")
_JOIN_RE = re.compile(r"汇合判据\s*[:：]\s*(all_success|min_one_success)")


def parse_routing(text05: str, text02: str, domain: str) -> dict:
    """brief 时求值一次：05「条件跳板」声明按批次 domain/标签匹配；
    02「汇合判据」声明 join 模式。核心板永不跳。"""
    skip: list[str] = []
    matched = ""
    for label, boards in _ROUTE_RE.findall(text05 or ""):
        if domain and label == domain:
            matched = label
            for b in re.split(r"[.,，\s]+", boards.strip()):
                b = b.strip()
                if b in SKIPPABLE_BOARDS and b not in skip:
                    skip.append(b)
    m = _JOIN_RE.search(text02 or "") or _JOIN_RE.search(text05 or "")
    return {"label": matched, "domain": domain, "skip_boards": skip,
            "join": m.group(1) if m else "all_success",
            "evaluated_at": datetime.now().isoformat(timespec="seconds")}


def join_ok(results: list[bool | None], mode: str) -> bool:
    """汇合判据：None=skipped。all_success 全过；min_one_success
    = none_failed_min_one_success（无失败且至少一过，skipped 不算失败）。"""
    done = [r for r in results if r is not None]
    if mode == "min_one_success":
        return bool(done) and all(done)
    return bool(results) and all(r is True for r in results)


# ---------------------------------------------------------------- close 告警
def git_unpushed(root: Path) -> dict:
    """close 冷路径一次 git 检查：未提交/未推送如实报告；非 git 仓如实标注。"""
    def run(*a: str) -> tuple[int, str]:
        try:
            p = subprocess.run(["git", *a], cwd=str(root), capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=15)
            return p.returncode, (p.stdout or "").strip()
        except Exception:  # noqa: BLE001
            return 125, ""
    rc, _ = run("rev-parse", "--is-inside-work-tree")
    if rc != 0:
        return {"git": False, "note": "非 git 工作区，未推送检查不适用"}
    _, dirty = run("status", "--porcelain")
    rc2, ahead = run("rev-list", "--count", "@{upstream}..HEAD")
    return {"git": True,
            "dirty_files": len([x for x in dirty.splitlines() if x.strip()]),
            "unpushed_commits": int(ahead) if rc2 == 0 and ahead.isdigit() else None,
            "note": "" if rc2 == 0 else "无 upstream，未推送数未知"}
