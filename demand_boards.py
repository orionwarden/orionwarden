#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand_boards — 九板块检查函数（第 3 期 E1 自 demand.py 拆出）。

check_* 只读批次文件产 Finding；当前批次/schema 经 demand_common 的
CheckContext（contextvars）显式传入，可重入。零第三方依赖。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from demand_common import *  # noqa: F401,F403
from demand_common import (  # noqa: F401
    _batch_dir, _batch_features, _deny_paths, _has_hook_artifacts,
    _hook_read_files, _hook_web_targets, _is_quantified, _norm_sha, _read,
    _read_batch_file, _read_batch_meta, _read_json_file, _read_jsonl,
    _same_path, _state_dir, _val_ok, _write_json, _write_text_atomic,
    current_batch, current_schema, ledger, trajectory,
)
from demand_gate_defs import GATE_DEFS_DATA, load_gate_specs  # noqa: F401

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
    if current_schema() >= 2:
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
                    if current_schema() >= 3 and str(rec.get("source") or "") not in (
                            "batch_inbox", "global_route"):
                        out.append(Finding(
                            "db.confirm_source",
                            f"inbox 记录来源不是钩子（source={rec.get('source')!r}）", "warn"))
                    if key and not _sig_ok(rec, key):
                        out.append(Finding(
                            "db.confirm_sig",
                            "已配置 ORIONWARDEN_INBOX_KEY，但签核原话无有效 HMAC 签名"))
            if current_schema() >= 3:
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
    if current_schema() >= 2:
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
    # 第 3 期 A3：并行语义（可选列「并行组」「写文件」；无此列的旧批次不判）。
    # orion 只记账校验、不建调度器：同组并行项写同一文件=冲突；
    # 同组之间存在依赖边=假并行。均为 WARN，调度由宿主子代理负责。
    pidx = {k: _col(header, k) for k in ("并行组", "写文件")}
    if pidx["并行组"] is not None:
        groups: dict[str, list[tuple[str, set[str]]]] = {}
        for row in rows:
            node_m = NODE_RE.match(row[0] if row else "")
            if not node_m:
                continue
            grp = row[pidx["并行组"]].strip() if pidx["并行组"] < len(row) else ""
            if not grp or grp in ("-", "—", "无", "串行"):
                continue
            writes: set[str] = set()
            if pidx["写文件"] is not None and pidx["写文件"] < len(row):
                writes = {w.strip().strip("`") for w in
                          re.split(r"[,，、;；\s]+", row[pidx["写文件"]]) if w.strip()}
            groups.setdefault(grp, []).append((node_m.group(1), writes))
        for grp, members in sorted(groups.items()):
            if len(members) < 2:
                continue
            names = {m[0] for m in members}
            for name, _w in members:
                dep_in = [d for d in nodes.get(name, []) if d in names]
                if dep_in:
                    out.append(Finding(
                        "bd.parallel_dep",
                        f"并行组 {grp} 内 {name} 依赖同组 {'、'.join(dep_in)}"
                        "——有依赖就不是并行，改串行或拆组", "warn"))
            seen: dict[str, str] = {}
            for name, writes in members:
                for w in sorted(writes):
                    if w in seen:
                        out.append(Finding(
                            "bd.parallel_conflict",
                            f"并行组 {grp} 写冲突：{seen[w]} 与 {name} 都写 {w}"
                            "——并行写同一文件必冲突，拆文件或改串行", "warn"))
                    else:
                        seen[w] = name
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
    if current_schema() >= 2:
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

    if current_schema() >= 2 and batch_dir is not None:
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
    out.extend(_check_probe_plan(text, _batch_dir()))
    if current_schema() >= 2:
        out.extend(_check_compare_v2(text, _batch_dir()))
    if current_schema() >= 3:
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
        if c.get("skip"):
            # LF-BORROW-001 R8：skipped 检查不执行，join 判据单独处理
            rows.append({"name": name, "cmd": cmd, "rc": None, "expect_rc": 0,
                         "sha256": "", "tail": "", "error": "skipped",
                         "skipped": True, "duration_ms": 0})
            continue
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

    # LF-BORROW-001 R8 join 汇合判据：_verify.json join 优先，其次 brief 的 _routing.json
    join_mode = str(cfg.get("join") or "")
    if join_mode not in ("all_success", "min_one_success"):
        join_mode = str(_read_json_file(batch_dir / "_routing.json").get("join") or "")
    if join_mode not in ("all_success", "min_one_success"):
        join_mode = "all_success"
    _results = [None if r.get("skipped") else (r.get("rc") == r.get("expect_rc"))
                for r in rows]
    if join_mode == "min_one_success":
        _done = [r for r in _results if r is not None]
        checks_ok = bool(_done) and all(_done)
    else:
        checks_ok = bool(_results) and all(r is True for r in _results) if rows else True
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
        "join": join_mode,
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
    if current_schema() >= 2:
        out.extend(_verify_findings(text, root))
        out.extend(_judge_findings(text, root))
        out.extend(_verdict_echo_findings(text, root))
    if current_schema() >= 3:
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
            if bd.name.startswith("EVAL-") or _read_batch_meta(bd).get("eval"):
                continue  # D3 隔离：评测批次不进经验索引，防基准泄漏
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



def _check_probe_plan(text: str, batch_dir: "Path | None") -> list[Finding]:
    """探针档门禁（WARN 起步）：只对 init --probe 的批次生效，默认关不扰标准档。"""
    out: list[Finding] = []
    if batch_dir is None or not _probe_enabled(batch_dir):
        return out
    plan = _probe_plan(batch_dir)
    budget = plan.get("budget")
    if not isinstance(budget, dict) or not budget:
        out.append(Finding(
            "pl.probe_budget",
            "探针档已开启但无预算声明（_probe_plan.json.budget）——先声明后跑",
            "warn"))
        return out
    for cand in plan.get("candidates") or []:
        if isinstance(cand, dict) and \
                not _val_ok(str(cand.get("prediction") or "")):
            out.append(Finding(
                "pl.probe_prediction",
                f"探针候选 {cand.get('name', '?')} 无预测——预测必须先于探针落盘",
                "warn"))
    runs = batch_dir / "_probe_runs"
    has_results = runs.is_dir() and any(
        (d / "_probes.jsonl").is_file() for d in runs.iterdir() if d.is_dir())
    if has_results and not (batch_dir / "_probe_compose.json").is_file():
        out.append(Finding(
            "pl.probe_compose",
            "探针已跑但无组装判定记录——跑 probe-compose（merge/take/keep_base）",
            "warn"))
    return out


def _probe_enabled(batch_dir: Path) -> bool:
    meta = _read_batch_meta(batch_dir)
    probe = meta.get("probe")
    return bool(isinstance(probe, dict) and probe.get("enabled"))


def _probe_plan(batch_dir: Path) -> dict:
    data = _read_json_file(batch_dir / PROBE_PLAN_FILE)
    return data if isinstance(data, dict) else {}

PROBE_PLAN_FILE = "_probe_plan.json"
