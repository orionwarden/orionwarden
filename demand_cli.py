#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand_cli — 命令实现与 argparse 入口（第 3 期 E1 自 demand.py 拆出）。

命令面与拆分前完全一致；demand.py 只做兼容入口与再导出。
"""
from __future__ import annotations

import argparse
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

from demand_boards import *  # noqa: F401,F403
from demand_boards import (  # noqa: F401
    _COST_QUANT_RE, _brief_components, _col, _delivery_form, _decode_candidates,
    _inbox_key, _judge_config, _judge_independence, _judge_payload,
    _judge_prompt_sha, _section_table, _section_text, _sha_file, _sig_ok,
    _verify_run, check_close, check_duibiao, cmd_experience,
    PROBE_PLAN_FILE, _SHELL_META, _probe_enabled, _probe_plan, retrieve_experience,
)
from demand_common import *  # noqa: F401,F403
from demand_common import (  # noqa: F401
    _DOMAIN_RE, _append_jsonl_rotating, _batch_features, _deny_paths, _mark_active, _norm_sha, _read,
    _read_batch_meta, _read_json_file, _read_jsonl, _register_batch, _scope_defaults, _setup_stdio,
    _state_dir, _val_ok, _write_json, _write_text_atomic, current_schema,
    evolution, ledger, set_check_context, trajectory,
)
from demand_gates import *  # noqa: F401,F403
from demand_gates import (  # noqa: F401
    _freeze_ac_if_signed, _norm_stage, eval_gate, load_gate_specs,
    print_report, write_report,
)

def cmd_init(args) -> int:
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    if not BATCH_RE.match(batch):
        print(f"init 失败：批次名非法（只允许字母/数字/._-，且不以符号开头）：{batch}", file=sys.stderr)
        return 2

    domain = str(getattr(args, "domain", "") or "").strip()
    preset = str(getattr(args, "preset", "") or "").strip()
    if preset:
        import demand_borrow as _borrow
        if preset not in _borrow.PRESETS:
            print(f"init 失败：--preset 非法：{preset}（可选 {'/'.join(_borrow.PRESETS)}）",
                  file=sys.stderr)
            return 2
        domain = domain or _borrow.PRESETS[preset]["domain"]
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
    if preset:
        import demand_borrow as _borrow
        meta["preset"] = preset
        # 只读蓝本复制进批次（副本可改，原版在代码内）
        _write_text_atomic(batch_dir / "_preset.md", _borrow.preset_text(preset, batch))
        created.append("_preset.md")
        routing = _borrow.PRESETS[preset].get("routing") or ""
        if routing:
            p05 = batch_dir / GATE_DEFS["05"]["file"]
            _write_text_atomic(p05, p05.read_text(encoding="utf-8").rstrip()
                               + f"\n\n## 条件跳板\n\n- {routing}\n")
    depends = [x.strip() for x in str(getattr(args, "depends", "") or "").split(",")
               if x.strip()]
    if depends:
        meta["depends_on"] = depends
    if getattr(args, "probe", False):
        meta["probe"] = {"enabled": True}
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
    # LF-BORROW-001 R8：brief 求值的条件跳板（核心板永不跳，borrow 侧已过滤）
    _routing = _read_json_file(batch_dir / "_routing.json")
    _skip = [b for b in (_routing.get("skip_boards") or []) if b in boards]
    if _skip:
        boards = [b for b in boards if b not in _skip]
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
    if current_schema() >= 3 and ledger is not None:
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
    # LF-BORROW-001 R2/R7/R8：冷路径提示（不改门禁判定，WARN 口径）
    if _skip:
        print(f"  条件跳板：{','.join(_skip)}（brief 求值，标签={_routing.get('label') or '-'}）")
    try:
        import demand_borrow as _borrow
        _fp, _src = _borrow.recorded_fingerprint(batch_dir)
        if _fp and _fp != _borrow.config_fingerprint():
            print(f"  ⚠ 配置指纹漂移：{_src} 时 {_fp}，当前 "
                  f"{_borrow.config_fingerprint()}（规则/模板在签核后被改，请核对）")
        _stale = _borrow.stale_verify(batch_dir)
        if _stale:
            print(f"  ⚠ 验收 stale：{_stale.get('ts')} 打回 {_stale.get('to')} 板"
                  f"（{_stale.get('reason')}），旧验收不进销账，重跑 verify 后解除")
    except Exception:  # noqa: BLE001 提示失败不影响门禁结果
        pass
    return rc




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
        "config_fingerprint": _config_fingerprint(),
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


def _config_fingerprint() -> str:
    """签核配置指纹（R7）：懒加载冷路径模块，失败返回空不阻塞签核。"""
    try:
        import demand_borrow as _borrow
        return _borrow.config_fingerprint()
    except Exception:  # noqa: BLE001
        return ""


def _brief_precondition_fails(batch_dir: Path, root: Path) -> list[str]:
    """brief 前置：01.5 签核证据、02 大纲、04 调研计划、05 方案对比（不含 pl.brief 自身）。"""
    set_check_context(batch_dir)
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
    # LF-BORROW-001 R8：条件跳板+汇合判据在 brief 时求值一次并落盘
    routing = {}
    try:
        import demand_borrow as _borrow
        routing = _borrow.parse_routing(
            text05, text02, str(_read_batch_meta(batch_dir).get("domain") or ""))
        _write_json(batch_dir / "_routing.json", routing)
        if routing.get("skip_boards"):
            print(f"条件跳板：{','.join(routing['skip_boards'])}"
                  f"（标签={routing.get('label')}，核心板不跳）")
        if routing.get("join") != "all_success":
            print(f"汇合判据：{routing['join']}")
    except Exception:  # noqa: BLE001 路由求值失败不阻塞 brief
        routing = {}
    card_path = batch_dir / "_brief_card.md"
    _write_text_atomic(card_path, card)
    _write_json(batch_dir / "_brief_event.json", {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "batch": batch,
        "text_sha256": _norm_sha(brief),
        "card_sha256": _sha_file(card_path),
        "components": components,
        "preflight": preflight,
        "config_fingerprint": _config_fingerprint(),
        "routing": routing,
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


# ---------------------------------------------------------------------------
# 第 2 期 A1：05 探针真跑（探针档，默认关、逐任务显式开启）
#
# 声明：批次 _probe_plan.json
#   {"budget": {"max_candidates": 2, "max_steps_per_candidate": 3,
#               "max_timeout_s": 30, "total_timeout_s": 120},
#    "candidates": [{"name": "A", "prediction": "先写预测…",
#                    "inputs": ["src/x.py"],
#                    "steps": [{"argv": ["python", "run.py"],
#                               "timeout_s": 10,
#                               "expect_artifacts": ["out.txt"]}]}]}
# 边界：静态检查不是沙箱。防线 = 声明式 argv（拒 shell 元字符/解释器/
# 删除与网络命令/URL/副本外绝对路径）+ 隔离副本目录（只复制声明输入）
# + 环境变量清洗 + 超时。探针绝不执行带真实副作用的动作；拿不准就不用探针档。
# ---------------------------------------------------------------------------

PROBE_CAPS = {"max_candidates": 4, "max_steps_per_candidate": 5,
              "max_timeout_s": 60, "total_timeout_s": 600}
_PROBE_DENY_PROGRAMS = {
    "rm", "del", "erase", "rmdir", "rd", "format", "mkfs", "shutdown",
    "reboot", "curl", "wget", "ssh", "scp", "sftp", "ftp", "telnet",
    "nc", "netcat", "ncat", "ping", "nslookup", "dig",
    "sh", "bash", "zsh", "fish", "cmd", "powershell", "pwsh",
    "kill", "taskkill", "chmod", "chown", "sudo", "su",
}
_PROBE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")






def _probe_argv_errors(argv, copy_dir: Path) -> list[str]:
    """探针 argv 静态检查：返回拒绝理由清单（空 = 通过）。"""
    errs: list[str] = []
    if not isinstance(argv, list) or not argv or \
            not all(isinstance(x, str) and x for x in argv):
        return ["argv 必须是非空字符串列表"]
    prog = Path(argv[0]).name.lower()
    if prog.endswith(".exe"):
        prog = prog[:-4]
    if prog in _PROBE_DENY_PROGRAMS:
        errs.append(f"程序 {prog} 在探针禁名单（删除/网络/shell 解释器类）")
    for tok in argv:
        if any(ch in tok for ch in _SHELL_META):
            errs.append(f"含 shell 元字符：{tok[:40]}")
        if "://" in tok:
            errs.append(f"含 URL（探针禁网络）：{tok[:60]}")
        if tok in ("..",) or tok.startswith("../") or tok.startswith("..\\") \
                or "/../" in tok or "\\..\\" in tok:
            errs.append(f"路径逃逸副本：{tok[:60]}")
    for tok in argv[1:]:
        expanded = tok.replace("{copy}", str(copy_dir))
        if os.path.isabs(expanded):
            try:
                Path(expanded).resolve().relative_to(copy_dir.resolve())
            except ValueError:
                errs.append(f"绝对路径指向副本外：{tok[:60]}")
    return errs


def _probe_validate(plan: dict, batch_dir: Path) -> list[str]:
    """预算与声明校验。超预算/无预测/副作用命令一律拒绝（执行前）。"""
    errs: list[str] = []
    budget = plan.get("budget")
    if not isinstance(budget, dict) or not budget:
        return ["无预算声明（budget 必填：先声明后跑）"]
    for key, cap in PROBE_CAPS.items():
        val = budget.get(key)
        if not isinstance(val, (int, float)) or val <= 0:
            errs.append(f"budget.{key} 缺失或非正数")
        elif val > cap:
            errs.append(f"budget.{key}={val} 超硬上限 {cap}")
    candidates = plan.get("candidates")
    if not isinstance(candidates, list) or len(candidates) < 2:
        errs.append("候选少于 2 个——探针档是候选对比，单候选不用探针")
        candidates = candidates if isinstance(candidates, list) else []
    if isinstance(budget.get("max_candidates"), (int, float)) and \
            len(candidates) > budget["max_candidates"]:
        errs.append(f"候选数 {len(candidates)} 超预算 max_candidates="
                    f"{budget['max_candidates']}")
    total_timeout = 0
    names: set[str] = set()
    for cand in candidates:
        if not isinstance(cand, dict):
            errs.append("候选条目不是对象")
            continue
        name = str(cand.get("name") or "")
        if not _PROBE_NAME_RE.match(name) or name in names:
            errs.append(f"候选名非法或重复：{name!r}")
        names.add(name)
        if not _val_ok(str(cand.get("prediction") or "")):
            errs.append(f"候选 {name} 无预测——预测必须先于探针落盘")
        steps = cand.get("steps")
        if not isinstance(steps, list) or not steps:
            errs.append(f"候选 {name} 无探针步骤")
            steps = []
        if isinstance(budget.get("max_steps_per_candidate"), (int, float)) and \
                len(steps) > budget["max_steps_per_candidate"]:
            errs.append(f"候选 {name} 步数 {len(steps)} 超预算 "
                        f"max_steps_per_candidate={budget['max_steps_per_candidate']}")
        copy_dir = batch_dir / "_probe_runs" / (name or "_")
        for step in steps:
            if not isinstance(step, dict):
                errs.append(f"候选 {name} 步骤不是对象")
                continue
            timeout = step.get("timeout_s", 30)
            if not isinstance(timeout, (int, float)) or timeout <= 0:
                errs.append(f"候选 {name} timeout_s 非正数")
                timeout = 30
            if isinstance(budget.get("max_timeout_s"), (int, float)) and \
                    timeout > budget["max_timeout_s"]:
                errs.append(f"候选 {name} 单步超时 {timeout}s 超预算 "
                            f"max_timeout_s={budget['max_timeout_s']}")
            total_timeout += timeout
            errs.extend(f"候选 {name}：{e}"
                        for e in _probe_argv_errors(step.get("argv"), copy_dir))
        for rel in cand.get("inputs") or []:
            rel_s = str(rel)
            if os.path.isabs(rel_s) or ".." in Path(rel_s).parts:
                errs.append(f"候选 {name} 输入路径非法（须项目内相对路径）：{rel_s}")
    if isinstance(budget.get("total_timeout_s"), (int, float)) and \
            total_timeout > budget["total_timeout_s"]:
        errs.append(f"总超时 {total_timeout}s 超预算 total_timeout_s="
                    f"{budget['total_timeout_s']}")
    return errs


def _probe_reject(batch_dir: Path, errs: list[str]) -> None:
    runs = batch_dir / "_probe_runs"
    runs.mkdir(parents=True, exist_ok=True)
    _append_jsonl_rotating(runs / "_rejected.jsonl", json.dumps(
        {"ts": datetime.now().isoformat(timespec="seconds"), "errors": errs},
        ensure_ascii=False))


def cmd_probe_run(args) -> int:
    """探针档执行：候选在隔离副本里跑有界步骤，结果回填 05。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"probe-run 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    if not _probe_enabled(batch_dir):
        print("probe-run 拒绝：探针档未开启（init --probe 显式开启；"
              "标准档默认关，行为不变）", file=sys.stderr)
        return 2
    plan = _probe_plan(batch_dir)
    errs = _probe_validate(plan, batch_dir)
    if errs:
        _probe_reject(batch_dir, errs)
        print("probe-run 拒绝执行（已留痕 _probe_runs/_rejected.jsonl）：",
              file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 2
    env = {k: os.environ[k] for k in
           ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "LANG")
           if k in os.environ}
    env["PYTHONUTF8"] = "1"
    results: list[dict] = []
    for cand in plan["candidates"]:
        name = str(cand["name"])
        copy_dir = batch_dir / "_probe_runs" / name
        if copy_dir.exists():
            shutil.rmtree(copy_dir)
        copy_dir.mkdir(parents=True)
        for rel in cand.get("inputs") or []:
            src = root / str(rel)
            if not src.is_file():
                print(f"probe-run 失败：候选 {name} 输入不存在：{rel}",
                      file=sys.stderr)
                return 2
            dst = copy_dir / str(rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        step_rows = []
        for i, step in enumerate(cand["steps"], 1):
            argv = [tok.replace("{copy}", str(copy_dir))
                    .replace("{python}", sys.executable)
                    for tok in step["argv"]]
            timeout = int(step.get("timeout_s", 30))
            started = time.perf_counter()
            try:
                proc = subprocess.run(argv, cwd=str(copy_dir), env=env,
                                      capture_output=True, text=True,
                                      encoding="utf-8", errors="replace",
                                      timeout=timeout)
                stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
            except subprocess.TimeoutExpired:
                stdout, stderr, rc = "", f"TIMEOUT after {timeout}s", 124
            except Exception as e:  # noqa: BLE001
                stdout, stderr, rc = "", f"{type(e).__name__}: {e}", 125
            elapsed = int((time.perf_counter() - started) * 1000)
            artifacts = {str(a): (copy_dir / str(a)).is_file()
                         for a in step.get("expect_artifacts") or []}
            record = {"ts": datetime.now().isoformat(timespec="seconds"),
                      "id": f"{name}-S{i}", "command": argv,
                      "cwd": str(copy_dir), "exit_code": rc,
                      "duration_ms": elapsed,
                      "output_sha256": hashlib.sha256(
                          (stdout + stderr).encode("utf-8", "replace")).hexdigest(),
                      "stdout": _truncate_output(stdout)[0],
                      "stderr": _truncate_output(stderr)[0],
                      "artifacts": artifacts}
            _append_jsonl_rotating(
                copy_dir / "_probes.jsonl",
                json.dumps(record, ensure_ascii=False))
            step_rows.append(record)
        measured = "; ".join(
            f"S{i} rc={r['exit_code']} {r['duration_ms']}ms"
            + (f" 产物{sum(r['artifacts'].values())}/{len(r['artifacts'])}"
               if r["artifacts"] else "")
            for i, r in enumerate(step_rows, 1))
        results.append({"candidate": name,
                        "prediction": str(cand.get("prediction") or ""),
                        "measured": measured,
                        "all_ok": all(r["exit_code"] == 0 for r in step_rows)})
    # 回填 05 实测段 + 偏差语料（偏差判定留 compose 人工写，机器只记事实）
    text05_path = batch_dir / GATE_DEFS["05"]["file"]
    text05 = _read(text05_path)
    section = ["## 探针实测（自动回填）", "",
               "| 候选 | 预测 | 实测 |", "|---|---|---|"]
    for r in results:
        section.append(f"| {r['candidate']} | {r['prediction'][:80]} "
                       f"| {r['measured']} |")
    section += ["", "<!-- compose 判定走 demand.py probe-compose；"
                "一致≠证明，单次缺陷可能是噪声，空产出默认不安全 -->", ""]
    marker = "## 探针实测（自动回填）"
    if marker in text05:
        head, _, tail = text05.partition(marker)
        rest = tail.split("\n## ", 1)
        text05 = head + "\n".join(section) + \
            (("\n## " + rest[1]) if len(rest) > 1 else "")
    else:
        text05 = text05.rstrip() + "\n\n" + "\n".join(section)
    _write_text_atomic(text05_path, text05)
    for r in results:
        _append_jsonl_rotating(batch_dir / "_probe_deviations.jsonl", json.dumps(
            {"ts": datetime.now().isoformat(timespec="seconds"),
             "candidate": r["candidate"], "prediction": r["prediction"],
             "measured": r["measured"],
             "deviation": "" if r["all_ok"] else "探针步骤未全过，见实测列"},
            ensure_ascii=False))
    _ledger_emit(batch_dir, "probe", {
        "probe_id": "probe-run", "candidates": [r["candidate"] for r in results],
        "all_ok": all(r["all_ok"] for r in results)})
    for r in results:
        print(f"PROBE_RUN {r['candidate']}: {r['measured']}")
    print("下一步：demand.py probe-compose <批次> --decision merge|take:<候选>|keep_base "
          "--moment <决定性轨迹时刻>")
    return 0


def cmd_probe_compose(args) -> int:
    """组装判定记录：合并 / 整取 / KEEP_BASE（维持原方案是合法结论）。"""
    root = Path(args.root).expanduser().resolve()
    batch_dir = root / "_demands" / args.batch
    if not batch_dir.is_dir():
        print(f"probe-compose 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    decision = str(args.decision or "").strip()
    plan = _probe_plan(batch_dir)
    names = [str(c.get("name")) for c in plan.get("candidates") or []
             if isinstance(c, dict)]
    if decision == "merge" or decision == "keep_base":
        pass
    elif decision.startswith("take:") and decision[5:] in names:
        pass
    else:
        print(f"probe-compose 失败：decision 须为 merge / take:<候选{names}> / "
              "keep_base", file=sys.stderr)
        return 2
    moment = str(args.moment or "").strip()
    if len(moment) < 8:
        print("probe-compose 失败：--moment 须写决定性轨迹时刻（≥8 字，"
              "矛盾查轨迹不投票）", file=sys.stderr)
        return 2
    record = {"ts": datetime.now().isoformat(timespec="seconds"),
              "decision": decision, "moment": moment, "candidates": names}
    _write_json(batch_dir / "_probe_compose.json", record)
    text05_path = batch_dir / GATE_DEFS["05"]["file"]
    text05 = _read(text05_path)
    line = f"- compose 判定：{decision}（决定性时刻：{moment}）"
    if "## 探针组装判定" in text05:
        text05 = text05.rstrip() + "\n" + line + "\n"
    else:
        text05 = text05.rstrip() + "\n\n## 探针组装判定\n\n" + line + "\n"
    _write_text_atomic(text05_path, text05)
    print(f"PROBE_COMPOSE decision={decision}")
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



def _truncate_output(text: str, cap: int = PROBE_OUTPUT_CAP) -> tuple[str, bool]:
    """头尾保留截断并显式标记（截断不是执行失败，读者不许据此诊断）。"""
    if len(text) <= cap:
        return text, False
    half = cap // 2
    omitted = len(text) - cap
    return (text[:half] + f"\n…[orionwarden 截断 {omitted} 字符，"
            f"原文 sha256 见 output_sha256]…\n" + text[-half:]), True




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
        # LF-BORROW-001 R5：成本口径（上报优先/覆盖率/未知≠免费），close 时聚合
        "accounting": _cost_accounting(root, batch_dir),
    }


def _cost_accounting(root: Path, batch_dir: Path) -> dict:
    try:
        import demand_borrow as _borrow
        records = _read_jsonl(batch_dir / "_usage.jsonl")
        return _borrow.cost_accounting(records, _borrow.load_price_table(root))
    except Exception as e:  # noqa: BLE001
        return {"records": 0, "total_usd": None, "coverage_pct": None,
                "unknown": [f"成本核算不可用：{e}"]}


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
    set_check_context(batch_dir)
    try:
        import demand_borrow as _borrow0
        _stale0 = _borrow0.stale_verify(batch_dir)
        if _stale0 and getattr(args, "no_verify", False):
            print(f"close：验收 stale（{_stale0.get('ts')} 打回 {_stale0.get('to')} 板："
                  f"{_stale0.get('reason')}），旧验收不进销账，重跑 verify 后再 close。")
            return 1
    except Exception:  # noqa: BLE001
        pass
    if not _ledger_precheck(batch_dir, "close"):
        return 2
    if not getattr(args, "no_verify", False) and current_schema() >= 2:
        rep = _verify_run(root, batch_dir)
        ok = bool(rep.get("all_pass"))
        print(f"verify（P0-2）：{rep.get('form') or '未声明形态'} · "
              f"{'通过' if ok else '未通过'} · checks={len(rep.get('checks') or [])}")
        if not ok:
            print(f"  ⚠ {rep.get('reason') or '见 _verify_report.json'}")
        if ok and current_schema() >= 3:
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

    # LF-BORROW-001 R2/R7：stale 验收不进销账；未推送告警（冷路径一次 git 检查）
    try:
        import demand_borrow as _borrow
        _stale = _borrow.stale_verify(batch_dir)
        if _stale:
            failures.append(
                f"验收 stale：{_stale.get('ts')} 打回 {_stale.get('to')} 板"
                f"（{_stale.get('reason')}），须重跑 verify 后再销账")
        _git = _borrow.git_unpushed(root)
        if _git.get("git") and (_git.get("dirty_files") or _git.get("unpushed_commits")):
            print(f"  ⚠ 未推送告警：工作区改动 {_git.get('dirty_files')} 文件 · "
                  f"未推送提交 {_git.get('unpushed_commits')}（销账不等于已交付远程）")
    except Exception:  # noqa: BLE001
        pass
    cost = _cost_summary(root, batch_dir)
    cost["budget_table"] = _budget_table(batch_dir)
    _write_json(batch_dir / "_cost.json", cost)
    bt = cost["budget_table"]
    print(f"  成本：probe {cost['probes']['count']} 次/{cost['probes']['duration_ms']}ms · "
          f"verify {cost['verify']['checks']} 项/{cost['verify']['duration_ms']}ms · "
          f"门禁检查 {cost['gate_checks']['count']} 次/{cost['gate_checks']['duration_ms']}ms · "
          f"钩子事件 {cost['hook']['events']}（_cost.json）")
    _acct = cost.get("accounting") or {}
    if _acct.get("records"):
        _total = _acct.get("total_usd")
        print(f"  成本核算：记录 {_acct['records']} 条 · 覆盖率 "
              f"{_acct.get('coverage_pct')}% · 总额 "
              f"{('$' + format(_total, '.4f')) if _total is not None else '未知（未知≠免费）'}"
              f"（价表 {_acct.get('price_table_version')}，估算非结算）")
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
    set_check_context(batch_dir)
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
    set_check_context(batch_dir)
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
    if getattr(args, "semantic", False):
        ok, msg, proposals = evolution.semantic_propose(
            root, TOOL_DIR, since=int(getattr(args, "since", 20) or 20),
            corpus_roots=corpus_roots)
        print(("evolve：" if ok else "evolve 失败：") + msg,
              file=sys.stdout if ok else sys.stderr)
        for p in proposals:
            print(f"    - {p.get('id')} {p.get('type')} {p.get('rule')} [{p.get('status')}]"
                  + (f" {p.get('reject_reason')}" if p.get("reject_reason") else ""))
        return 0 if ok else 2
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
            set_check_context(batch_dir)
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


def cmd_rework(args) -> int:
    """人工打回指定板（R2）：账本留痕 + _rework.jsonl，旧验收标 stale。"""
    root = Path(args.root).expanduser().resolve()
    batch = args.batch
    batch_dir = root / "_demands" / batch
    if not batch_dir.is_dir():
        print(f"rework 失败：批次不存在：{batch_dir}", file=sys.stderr)
        return 2
    to = _norm_stage(args.to) or str(args.to).strip()
    if to not in STAGES:
        print(f"rework 失败：--to 非法：{args.to}（可选 {'/'.join(STAGES)}）",
              file=sys.stderr)
        return 2
    reason = str(args.reason or "").strip()
    if len(reason) < 4:
        print("rework 失败：--reason 必填且 ≥4 字（打回原因要能追溯）", file=sys.stderr)
        return 2
    if not _ledger_precheck(batch_dir, "rework"):
        return 2
    rec = {"ts": datetime.now().isoformat(timespec="seconds"),
           "batch": batch, "to": to, "reason": reason}
    _append_jsonl_rotating(batch_dir / "_rework.jsonl",
                           json.dumps(rec, ensure_ascii=False))
    if not _ledger_emit(batch_dir, "rework", {"to": to, "reason": reason}):
        return 2
    print(f"rework：{batch} 打回 {to} 板（{reason}）；旧验收已标 stale，"
          "重跑 verify 前 close 将拒绝销账。")
    return 0


def cmd_inbox(args) -> int:
    """待审批收件箱（R3）：按需扫描各批次，禁止挂钩子自动跑。"""
    import demand_borrow as _borrow
    root = Path(args.root).expanduser().resolve()
    rows = _borrow.inbox(root)
    if getattr(args, "json", False):
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    order = ["待签核", "阻塞", "可开工", "待验收", "已销账", "已废弃"]
    print(f"inbox · {root / '_demands'}（{len(rows)} 批次）")
    for cat in order:
        items = [r for r in rows if r["category"] == cat]
        if not items and cat in ("已销账", "已废弃") and not getattr(args, "all", False):
            continue
        print(f"[{cat}] {len(items)}")
        for r in items:
            extra = (f" 等依赖：{','.join(r['depends_open'])}"
                     if r["depends_open"] else "")
            print(f"  {r['batch']} · {r['title'] or '-'}{extra}")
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


def _trajectory_dir(root: Path, name: str) -> Path | None:
    """轨迹目标解析：批次名 → _demands/<批次>；含路径分隔符则按目录
    （探针候选副本 _probe_runs/<候选> 同样可比）。"""
    p = Path(name).expanduser()
    if "/" in name or "\\" in name:
        p = p if p.is_absolute() else (root / p)
        return p if p.is_dir() else None
    bd = root / "_demands" / name
    return bd if bd.is_dir() else None


def cmd_trajectory(args) -> int:
    """统一轨迹（第 2 期 B4）：export 导出单批次时间线 / compare 两轨迹对比。"""
    if trajectory is None:
        print("trajectory 失败：trajectory_core 不可用", file=sys.stderr)
        return 2
    root = Path(args.root).expanduser().resolve()
    if args.action == "export":
        bd = _trajectory_dir(root, args.batch)
        if bd is None:
            print(f"trajectory 失败：批次/目录不存在：{args.batch}", file=sys.stderr)
            return 2
        events, missing = trajectory.collect(bd, root)
        redact = bool(getattr(args, "redact", False))
        if redact:
            for e in events:
                e["summary"] = trajectory.redact_text(e["summary"])
                e["detail_ref"] = trajectory.redact_text(e["detail_ref"])
        out_jsonl = bd / "_trajectory.jsonl"
        out_md = bd / "_trajectory.md"
        _write_text_atomic(out_jsonl, "".join(
            json.dumps(e, ensure_ascii=False) + "\n" for e in events))
        header = (f"# 统一轨迹 {bd.name}（{len(events)} 事件"
                  + (f"，缺源：{','.join(missing)}" if missing else "")
                  + ("，已脱敏" if redact else "") + "）\n\n")
        _write_text_atomic(out_md, header + trajectory.render(events))
        print(f"trajectory export：{bd.name} {len(events)} 事件"
              + (f"（缺源 {','.join(missing)}，已降级）" if missing else ""))
        print(f"  {out_jsonl}\n  {out_md}")
        if getattr(args, "stdout", False):
            print(trajectory.render(events), end="")
        return 0
    # compare
    other = str(getattr(args, "other", "") or "")
    if not other:
        print("trajectory compare 失败：需第二个批次/目录", file=sys.stderr)
        return 2
    da, db = _trajectory_dir(root, args.batch), _trajectory_dir(root, other)
    if da is None or db is None:
        print(f"trajectory compare 失败：目标不存在：{args.batch} / {other}",
              file=sys.stderr)
        return 2
    ea, _ = trajectory.collect(da, root)
    eb, _ = trajectory.collect(db, root)
    result = trajectory.compare(ea, eb, da.name, db.name)
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"trajectory compare：{da.name}（{result['a']['total']} 事件，"
          f"失败 {len(result['a']['failures'])}）vs {db.name}"
          f"（{result['b']['total']} 事件，失败 {len(result['b']['failures'])}）")
    if result["diffs"]:
        for d in result["diffs"]:
            print(f"  ≠ {d}")
    else:
        print("  无差异（计数/耗时/门禁/探针一致）")
    print("  注：差异只陈述事实；单次运行差异含采样噪声，不判优劣。")
    return 0


def cmd_doctor(args) -> int:
    """安装自检（第 3 期 C1）：宿主规格/接线/触发行/引用/预算，只读。"""
    try:
        import host_surface
    except Exception as e:  # noqa: BLE001
        print(f"doctor 失败：host_surface 不可用（{e}）", file=sys.stderr)
        return 2
    checks = host_surface.doctor(TOOL_DIR)
    if getattr(args, "json", False):
        print(json.dumps(checks, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            mark = "✅" if c["ok"] else "❌"
            print(f"{mark} {c['name']}" + (f" — {c['detail']}" if c["detail"] else ""))
            if not c["ok"] and c["fix"]:
                print(f"   修复：{c['fix']}")
        bad = [c for c in checks if not c["ok"]]
        print(f"doctor：{len(checks) - len(bad)}/{len(checks)} 通过"
              + (f"，{len(bad)} 项待修复" if bad else "，接线完整"))
    return 0 if all(c["ok"] for c in checks) else 1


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
    p_init.add_argument("--probe", action="store_true",
                        help="开启探针档（默认关）：05 候选先预测后在隔离副本真跑对比")
    p_init.add_argument("--preset", default=None,
                        help="模板预设只读蓝本：bugfix / feature / docs（复制进批次可改）")
    p_init.add_argument("--depends", default=None,
                        help="依赖批次（逗号分隔）：inbox 按依赖判阻塞/可开工")
    p_init.set_defaults(func=cmd_init)

    p_rework = sub.add_parser("rework", help="人工打回指定板（旧验收标 stale，不进销账）")
    p_rework.add_argument("batch", help="批次名")
    p_rework.add_argument("--root", default=".", help="项目根目录")
    p_rework.add_argument("--to", required=True, help="打回目标板（00/01/01.5/02/03/04/05/06/07）")
    p_rework.add_argument("--reason", required=True, help="打回原因（≥4 字）")
    p_rework.set_defaults(func=cmd_rework)

    p_inbox = sub.add_parser("inbox", help="待审批收件箱（待签核/阻塞/可开工/待验收，按需扫描）")
    p_inbox.add_argument("--root", default=".", help="项目根目录")
    p_inbox.add_argument("--json", action="store_true", help="输出 JSON")
    p_inbox.add_argument("--all", action="store_true", help="含已销账/已废弃")
    p_inbox.set_defaults(func=cmd_inbox)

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

    p_prun = sub.add_parser("probe-run", help="探针档：候选在隔离副本跑有界步骤（须 init --probe + _probe_plan.json）")
    p_prun.add_argument("batch", help="批次名")
    p_prun.add_argument("--root", default=".", help="项目根目录")
    p_prun.set_defaults(func=cmd_probe_run)

    p_pcomp = sub.add_parser("probe-compose", help="探针组装判定：merge / take:<候选> / keep_base")
    p_pcomp.add_argument("batch", help="批次名")
    p_pcomp.add_argument("--root", default=".", help="项目根目录")
    p_pcomp.add_argument("--decision", required=True,
                         help="merge / take:<候选名> / keep_base（维持原方案合法）")
    p_pcomp.add_argument("--moment", required=True, help="决定性轨迹时刻（≥8 字）")
    p_pcomp.set_defaults(func=cmd_probe_compose)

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
    p_evolve.add_argument("--semantic", action="store_true",
                          help="语义提案通道（默认关，须先配置 _evolution/semantic.json）")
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

    p_traj = sub.add_parser("trajectory", help="统一轨迹：export 导出时间线 / compare 两轨迹对比")
    p_traj.add_argument("action", choices=["export", "compare"])
    p_traj.add_argument("batch", help="批次名（或含日志的目录，如探针候选副本）")
    p_traj.add_argument("other", nargs="?", default=None, help="compare 的第二个批次/目录")
    p_traj.add_argument("--root", default=".", help="项目根目录")
    p_traj.add_argument("--redact", action="store_true",
                        help="导出脱敏（窄规则：绝对路径/密钥样式；分享前仍须人工过目）")
    p_traj.add_argument("--stdout", action="store_true", help="export 时同时打印人读渲染")
    p_traj.add_argument("--json", action="store_true", help="compare 输出 JSON")
    p_traj.set_defaults(func=cmd_trajectory)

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

    p_doc = sub.add_parser("doctor", help="安装自检：宿主规格/接线/触发行/引用/预算（只读）")
    p_doc.add_argument("--json", action="store_true", help="输出 JSON")
    p_doc.set_defaults(func=cmd_doctor)

    args = parser.parse_args(argv)
    # LF-BORROW-001 R7 批次锁：写批次的命令互斥（账本锁，冷路径）；
    # 只读命令（status/inbox/doctor/decode/restate）不加锁。
    _lock_cmds = {"confirm", "brief", "rework", "close", "verify", "judge",
                  "check", "use", "abandon", "table", "probe", "probe-run",
                  "probe-compose"}
    _batch = getattr(args, "batch", None)
    if args.cmd in _lock_cmds and _batch and ledger is not None:
        _bd = Path(getattr(args, "root", ".")).expanduser().resolve() / "_demands" / _batch
        if _bd.is_dir():
            try:
                with ledger.batch_lock(_bd, timeout=5.0):
                    return args.func(args)
            except Exception as e:  # noqa: BLE001 锁超时如实报，不硬闯
                print(f"{args.cmd} 失败：批次锁冲突（{e}）", file=sys.stderr)
                return 2
    return args.func(args)

