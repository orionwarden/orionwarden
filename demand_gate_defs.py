#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand_gate_defs — 门禁定义单一事实源（第 3 期 E1）。

GATE_DEFS_DATA 是规则的唯一手写定义（板块/文件/前缀/规则默认级别/check 函数名）。
gates/*.json 是其生成物（desc/scope/evolved 等运行时覆盖除外）：
- `sync_gate_json()` 由本定义生成/校验 gates/*.json 的结构字段；
- meta_consistency 断言两者一致，漂移即红，不再靠人肉同步两份清单。
check 只存函数名，demand_gates 运行时按名解析，避免数据层依赖 boards 层。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from demand_common import GATES_DIR

GATE_DEFS_DATA: dict[str, dict] = {
    "00": {
        "file": "00_必读核销.md", "title": "必读核销（G0 事前门）", "prefix": "bidu",
        "check": "check_bidu",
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
        "check": "check_req",
        "rules": {"req.file": "fail", "req.verbatim": "fail", "req.background": "fail",
                  "req.quant": "fail", "req.verbatim_sha": "warn", "req.secret_hint": "warn"},
    },
    "01.5": {
        "file": "01.5_需求对标.md", "title": "需求对标", "prefix": "db",
        "check": "check_duibiao",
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
        "file": "02_拆解.md", "title": "拆解与大纲", "prefix": "bd",
        "check": "check_breakdown",
        "rules": {"bd.file": "fail", "bd.table": "fail", "bd.cell": "fail",
                  "bd.cycle": "fail", "bd.cycle_unknown": "warn", "bd.artifact": "warn",
                  # schema v2 / P0-2：02 必须是“大纲与框架”，七项缺一即红
                  "bd.outline.modules": "fail", "bd.outline.files": "fail",
                  "bd.outline.iface": "fail", "bd.outline.order": "fail",
                  "bd.outline.accept": "fail", "bd.outline.failfast": "fail",
                  "bd.tools_plan": "fail", "bd.tools_announced": "fail",
                  # 第 3 期 A3：并行语义（可选列，WARN）
                  "bd.parallel_conflict": "warn", "bd.parallel_dep": "warn"},
    },
    "03": {
        "file": "03_定位证据.md", "title": "定位证据", "prefix": "ev",
        "check": "check_evidence",
        "rules": {
            "ev.file": "fail", "ev.assertions": "fail", "ev.assertion_text": "fail",
            "ev.blocks": "fail", "ev.block_missing": "fail", "ev.command": "fail",
            "ev.output": "fail", "ev.verifiable": "fail", "ev.lock": "warn",
        },
    },
    "04": {
        "file": "04_外部先例.md", "title": "外部先例", "prefix": "pr",
        "check": "check_precedent",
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
        "check": "check_plan",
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
            # 第 2 期 A1：探针档（默认关，只对 init --probe 批次生效）
            "pl.probe_budget": "warn", "pl.probe_prediction": "warn",
            "pl.probe_compose": "warn",
        },
    },
    "06": {
        "file": "06_验收与销账.md", "title": "验收销账", "prefix": "cl",
        "check": "check_close",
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
        "check": "check_jingyan",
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
        if board in GATE_DEFS_DATA:
            specs[board] = data
        else:
            print(f"[warn] 门禁配置 board={board!r} 未知，已忽略：{p.name}", file=sys.stderr)
    for board, data in specs.items():
        for rid, cfg in (data.get("rules") or {}).items():
            if rid not in GATE_DEFS_DATA[board]["rules"]:
                if isinstance(cfg, dict) and (cfg.get("evolved") or cfg.get("detector")):
                    continue  # evolve 生成的动态规则：允许
                print(f"[warn] gates/{board}: 未知规则 id {rid!r}（忽略）", file=sys.stderr)
    return specs


def gate_json_payload(board: str) -> dict:
    """由单一事实源生成某板块 gates JSON 的结构部分（不含 desc/scope 覆盖）。"""
    meta = GATE_DEFS_DATA[board]
    return {"board": board, "file": meta["file"], "title": meta["title"],
            "rules": {rid: {"level": lv} for rid, lv in meta["rules"].items()}}


def gate_json_drift(gates_dir: Path | None = None) -> list[str]:
    """校验 gates/*.json 与单一事实源是否漂移；返回问题清单（空=一致）。

    允许 JSON 侧多出 desc/scope/evolved/detector 等覆盖字段与 evolved 动态规则；
    不允许：板块缺文件、file/title 不符、手写规则缺失或级别被改（级别调整
    应改 GATE_DEFS_DATA 后重新生成，或经 evolve apply 留痕——evolved 标记除外）。
    """
    gdir = gates_dir or GATES_DIR
    problems: list[str] = []
    specs = load_gate_specs() if gdir == GATES_DIR else {}
    if gdir != GATES_DIR:
        for p in sorted(gdir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:  # noqa: BLE001
                problems.append(f"{p.name}: JSON 解析失败 {e}")
                continue
            if data.get("board") in GATE_DEFS_DATA:
                specs[data["board"]] = data
    for board, meta in GATE_DEFS_DATA.items():
        data = specs.get(board)
        if data is None:
            problems.append(f"gates/{board}: 缺 JSON 文件")
            continue
        if data.get("file") != meta["file"] or data.get("title") != meta["title"]:
            problems.append(f"gates/{board}: file/title 与 GATE_DEFS_DATA 不符")
        rules = data.get("rules") or {}
        for rid, lv in meta["rules"].items():
            cfg = rules.get(rid)
            if not isinstance(cfg, dict):
                problems.append(f"gates/{board}: 缺规则 {rid}")
            elif cfg.get("level") != lv and not cfg.get("evolved"):
                problems.append(
                    f"gates/{board}: 规则 {rid} 级别 {cfg.get('level')} != 定义 {lv}"
                    "（改级别请改 GATE_DEFS_DATA 或经 evolve apply）")
    return problems


def sync_gate_json(gates_dir: Path | None = None) -> list[str]:
    """把 gates/*.json 结构字段同步回单一事实源，保留 desc/scope/evolved 覆盖。

    返回被改写的文件名清单。供维护者改完 GATE_DEFS_DATA 后一键生成，
    不在运行时自动执行（避免静默改写用户配置）。
    """
    gdir = gates_dir or GATES_DIR
    changed: list[str] = []
    existing = {}
    for p in sorted(gdir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if data.get("board") in GATE_DEFS_DATA:
            existing[data["board"]] = (p, data)
    for board, meta in GATE_DEFS_DATA.items():
        payload = gate_json_payload(board)
        if board in existing:
            p, data = existing[board]
            for rid, cfg in (data.get("rules") or {}).items():
                if isinstance(cfg, dict) and (cfg.get("evolved") or cfg.get("detector")):
                    payload["rules"][rid] = cfg  # evolve 动态规则原样保留
                elif rid in payload["rules"] and isinstance(cfg, dict):
                    for k in ("desc", "scope"):
                        if k in cfg:
                            payload["rules"][rid][k] = cfg[k]
            for k, v in data.items():
                if k not in payload:
                    payload[k] = v
        else:
            p = gdir / f"{board}.json"
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if not p.is_file() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8")
            changed.append(p.name)
    return changed
