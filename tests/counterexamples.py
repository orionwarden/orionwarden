#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden 反例夹具：证明 8 板块门禁"该红的会红、不该红的不红"。

用法:
  python tests/counterexamples.py [--batch P1-DEMAND-CLI] [--boards 00,01,01.5,02,03,04,05,06] [--keep]

做事:
  1. 基线：把真实批次复制到沙箱，注入夹具签核（仅副本），check --strict 应全绿；
  2. 反例：每板块注入 1 个定向破口，该板块必须 FAIL、其余选中板块必须 PASS；
  3. 硬停：未签核副本 check --stage 02 必须 rc=1（唯一强制门）；
  4. init：全新批次 init 后 check --strict 必须 8/8 FAIL。
退出码 0 = 全部断言通过。

实现：进程内调用 demand.main()（无子进程、无 shell、无字符串拼接执行）。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "counterexamples"
# 全局注册表隔离：测试不得读写真实的 ~/.orionwarden
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402


# ---------------------------------------------------------------------------
# 基础调用
# ---------------------------------------------------------------------------

def run_cli(root: Path, batch: str, strict: bool = True, stage: str | None = None):
    """进程内跑 demand check，返回 (rc, report, 输出文本)。"""
    if not demand.BATCH_RE.match(batch):
        raise ValueError(f"非法批次名：{batch}")
    argv = ["check", batch, "--root", str(Path(root).resolve())]
    if strict:
        argv.append("--strict")
    if stage:
        argv += ["--stage", stage]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = demand.main(argv)
    report_path = root / "_demands" / batch / "_gate_report.json"
    report = None
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            report = None
    return rc, report, buf.getvalue()


def gates_of(report: dict) -> dict[str, dict]:
    return {g["board"]: g for g in report.get("gates", [])}


def has_rule(gate: dict, rule: str) -> bool:
    return any(f.get("rule") == rule for f in gate.get("findings", []))


def mirror_refs(src_root: Path, src_batch: str, dest_root: Path) -> None:
    """把 00 清单里引用的相对路径文件镜像到沙箱根，保证行号校验可跑。"""
    text = demand.strip_comments(demand._read(src_root / "_demands" / src_batch / "00_必读核销.md"))
    for raw in re.findall(r"(?m)^[ \t]*[-*][ \t]*必读[ \t]*[:：][ \t]*(.+)$", text):
        m = re.match(r"\s*(.+?)\s*@L(\d+)\s*::", raw)
        if not m:
            continue
        rel = m.group(1).strip().strip("`").strip('"').strip("'")
        if os.path.isabs(rel):
            continue
        src = src_root / rel
        if not src.is_file():
            continue
        dst = dest_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def copy_batch(src_root: Path, src_batch: str, dest_root: Path) -> Path:
    dest_batch = dest_root / "_demands" / src_batch
    if dest_root.exists():
        shutil.rmtree(dest_root)
    shutil.copytree(src_root / "_demands" / src_batch, dest_batch)
    for junk in ("_gate_report.json", "_gate_log.jsonl"):
        p = dest_batch / junk
        if p.is_file():
            p.unlink()
    mirror_refs(src_root, src_batch, dest_root)
    return dest_batch


def inject_fixture_signature(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if re.search(r"(?m)^[ \t]*确认[ \t]*[:：].*$", text):
        return
    path.write_text(text.rstrip() + "\n\n确认：fixture-自检 2026-11-21\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 定向破口（每个板块一个）
# ---------------------------------------------------------------------------

def replace_section_body(text: str, key: str, new_body: str) -> str:
    pat = re.compile(r"(?ms)(^##[ \t]+[^\n]*%s[^\n]*\n)(.*?)(?=^##[ \t]+|\Z)" % re.escape(key))
    new, n = pat.subn(lambda m: m.group(1) + "\n" + new_body + "\n\n", text, count=1)
    if n != 1:
        raise RuntimeError(f"未找到章节：{key}")
    return new


def blank_first_cell(text: str, header_keys: list[str], col_key: str) -> str:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("|") and i + 1 < len(lines) and demand.TABLE_SEP_RE.match(lines[i + 1]):
            header = demand.split_row(line)
            if all(any(k in h for h in header) for k in header_keys):
                ci = demand._col(header, col_key)
                if ci is None:
                    continue
                j = i + 2
                if j < len(lines) and lines[j].strip().startswith("|"):
                    cells = demand.split_row(lines[j])
                    if ci < len(cells):
                        cells[ci] = ""
                        lines[j] = "| " + " | ".join(cells) + " |"
                        return "\n".join(lines) + "\n"
    raise RuntimeError(f"未找到表格（{header_keys} / {col_key}）")


def swap_predict_measure_columns(text: str) -> str:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.strip().startswith("|") or i + 1 >= len(lines) or not demand.TABLE_SEP_RE.match(lines[i + 1]):
            continue
        header = demand.split_row(line)
        ip = next((k for k, h in enumerate(header) if ("预测" in h) or ("预期" in h)), None)
        im = next((k for k, h in enumerate(header) if "实测" in h), None)
        if ip is None or im is None or ip >= im:
            continue
        order = list(range(len(header)))
        order[ip], order[im] = order[im], order[ip]
        j = i
        while j < len(lines) and lines[j].strip().startswith("|"):
            cells = demand.split_row(lines[j])
            if len(cells) != len(header):
                break
            lines[j] = "| " + " | ".join(cells[k] for k in order) + " |"
            j += 1
        return "\n".join(lines) + "\n"
    raise RuntimeError("未找到预测-实测表")


def mutate_00(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"@L\d+", "@L999999", text, count=1), encoding="utf-8")


def mutate_01(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(replace_section_body(text, "验收标准", "做好即可。"), encoding="utf-8")


def mutate_015(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"(?m)^[ \t]*确认[ \t]*[:：].*$", "", text), encoding="utf-8")


def mutate_02(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(blank_first_cell(text, ["子项", "判定方法"], "判定方法"), encoding="utf-8")


def mutate_03(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    pat = re.compile(r"(?ms)(^##[ \t]+证据块[^\n]*\n)(.*?)(?=^##[ \t]+|\Z)")
    new, n = pat.subn(lambda m: m.group(1) + "\n[E1]\n\n命令：echo ok\n输出：实测通过\n\n", text, count=1)
    if n != 1:
        raise RuntimeError("未找到证据块章节")
    path.write_text(new, encoding="utf-8")


def mutate_04(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(r"(?m)^([ \t]*-[ \t]*(?:来源/URL|来源|URL)[ \t]*[:：]).*$", r"\1", text, count=1)
    if n != 1:
        raise RuntimeError("未找到来源行")
    path.write_text(new, encoding="utf-8")


def mutate_05(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(swap_predict_measure_columns(text), encoding="utf-8")


def mutate_06(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(blank_first_cell(text, ["验收项", "实测"], "实测"), encoding="utf-8")


# ---------------------------------------------------------------------------
# 剧场反例（B 0151 §5：写得像但没证据 / 时间伪造 / 原文改写 / 含糊验收）
# ---------------------------------------------------------------------------

def mutate_01_tamper(path: Path) -> None:
    """剧场 #7：改写 01 原文（与 _prompts_inbox 记录的用户原话不一致）。"""
    from datetime import datetime as _dt
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        "## 需求原文",
        "## 需求原文\n\n```text\n被改写过的原话（不是用户逐字说的）\n```\n", 1)
    path.write_text(text, encoding="utf-8")
    inbox = path.parent / "_prompts_inbox.jsonl"
    inbox.write_text(json.dumps({
        "ts": _dt.now().isoformat(timespec="seconds"), "sha256": "0" * 64,
        "text": "用户真实原话：完全不同的另一段内容。",
    }, ensure_ascii=False) + "\n", encoding="utf-8")


def mutate_015_vague(path: Path) -> None:
    """剧场 #4：验收标准写含糊词（要快/好用）且无量化。"""
    text = path.read_text(encoding="utf-8")
    path.write_text(replace_section_body(text, "验收标准", "- 系统要快、好用、稳定。"),
                    encoding="utf-8")


def mutate_015_vague_cite(path: Path) -> None:
    """剧场 #4b（B 0160 §4）：引用编号与含糊词同格——裸数字不得洗白含糊验收。"""
    text = path.read_text(encoding="utf-8")
    path.write_text(replace_section_body(
        text, "验收标准", "- 界面要快、要好用（按 01.5 验收标准 3）。"), encoding="utf-8")


def mutate_03_theater(path: Path) -> None:
    """剧场 #1：证据段写『已验证』，无命令、无输出。"""
    text = path.read_text(encoding="utf-8")
    pat = re.compile(r"(?ms)(^##[ \t]+证据块[^\n]*\n)(.*?)(?=^##[ \t]+|\Z)")
    new, n = pat.subn(lambda m: m.group(1) + "\n[E1]\n\n已验证，全部正常。\n",
                      text, count=1)
    if n != 1:
        raise RuntimeError("未找到证据块章节")
    path.write_text(new, encoding="utf-8")


def mutate_05_time(path: Path) -> None:
    """剧场 #2：预测列在执行后被改动（快照比对版）。

    构造：写一份"执行前快照"——其预测表首行与当前不同 ⇒ pl.time 判预测被事后改写。
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    changed = False
    for i, ln in enumerate(lines):
        if not ln.strip().startswith("|") or i + 1 >= len(lines) \
                or not demand.TABLE_SEP_RE.match(lines[i + 1]):
            continue
        header = demand.split_row(ln)
        ip = next((k for k, h in enumerate(header)
                   if ("预测" in h) or ("预期" in h)), None)
        if ip is None:
            continue
        j = i + 2
        if j < len(lines) and lines[j].strip().startswith("|"):
            cells = demand.split_row(lines[j])
            cells[0] = cells[0] + "（旧预测）"
            lines[j] = "| " + " | ".join(cells) + " |"
            changed = True
            break
    if not changed:
        raise RuntimeError("未找到预测表以构造快照差异")
    snap = path.parent / "_05_pre_exec.md"
    snap.write_text("\n".join(lines) + "\n", encoding="utf-8")


def mutate_02_vague(path: Path) -> None:
    """剧场 T5（B 0158）：子项是空话（优化代码让它更好），无具体产物/量化。"""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if not ln.strip().startswith("|") or i + 1 >= len(lines) \
                or not demand.TABLE_SEP_RE.match(lines[i + 1]):
            continue
        header = demand.split_row(ln)
        ci = demand._col(header, "子项")
        if ci is None:
            continue
        j = i + 2
        if j < len(lines) and lines[j].strip().startswith("|"):
            cells = demand.split_row(lines[j])
            if ci < len(cells):
                cells[ci] = "优化代码，让它更好"
                lines[j] = "| " + " | ".join(cells) + " |"
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                return
    raise RuntimeError("未找到子项表")


def mutate_06_vague(path: Path) -> None:
    """剧场 T3（B 0158）：06 验收项用含糊词且无量化（01.5 视角的 db.vague 漏网侧）。"""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if not ln.strip().startswith("|") or i + 1 >= len(lines) \
                or not demand.TABLE_SEP_RE.match(lines[i + 1]):
            continue
        header = demand.split_row(ln)
        if not any("验收项" in h for h in header):
            continue
        ci = demand._col(header, "验收项")
        ijd = demand._col(header, "判据")
        j = i + 2
        if ci is not None and j < len(lines) and lines[j].strip().startswith("|"):
            cells = demand.split_row(lines[j])
            if ci < len(cells):
                # B 0160 §4 的绕过样本：引用编号与含糊词同格（旧实现被 3 洗白）
                cells[ci] = "界面要快、要好用（按 01.5 验收标准 3）"
                lines[j] = "| " + " | ".join(cells) + " |"
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                return
    raise RuntimeError("未找到验收表")


def mutate_04_verified(path: Path) -> None:
    """剧场 T4（B 0158）：自称『已核验』但本会话零 WebFetch/WebSearch（钩子有事件）。"""
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(r"(?m)^([ \t]*-[ \t]*核验状态[ \t]*[:：])[ \t]*未联网.*$",
                     r"\1 已核验（2026-11-22 页面实测）", text, count=1)
    if n != 1:
        raise RuntimeError("未找到『未联网』核验状态行")
    path.write_text(new, encoding="utf-8")
    (path.parent / "_hook_events.jsonl").write_text(
        json.dumps({"ts": "2026-11-22T22:00:00", "event": "PreToolUse",
                    "tool": "Read", "kind": "path", "target": "README.md",
                    "decision": "allow", "mapped": True}, ensure_ascii=False) + "\n",
        encoding="utf-8")


CASES = [
    {"board": "00", "name": "00 行号不存在", "rule": "bidu.line", "mut": mutate_00},
    {"board": "01", "name": "01 验收标准无量化", "rule": "req.quant", "mut": mutate_01},
    {"board": "01.5", "name": "01.5 签核缺失", "rule": "db.signature", "mut": mutate_015, "hardstop": True},
    {"board": "02", "name": "02 四要素缺格", "rule": "bd.cell", "mut": mutate_02},
    {"board": "03", "name": "03 输出无可核验要素", "rule": "ev.verifiable", "mut": mutate_03},
    {"board": "04", "name": "04 先例无来源", "rule": "pr.source", "mut": mutate_04},
    {"board": "05", "name": "05 预测列在实测列之后", "rule": "pl.order", "mut": mutate_05},
    {"board": "06", "name": "06 实测无读数", "rule": "cl.measured", "mut": mutate_06},
    # ── 剧场反例（warn 级：写得像但没有证据/时间伪造/原文改写/含糊验收）──
    {"board": "01", "name": "【剧场】01 原话被改写", "rule": "req.verbatim_sha",
     "mut": mutate_01_tamper, "expect": "warn"},
    {"board": "01.5", "name": "【剧场】01.5 含糊验收（要快/好用）", "rule": "db.vague",
     "mut": mutate_015_vague, "expect": "warn"},
    {"board": "01.5", "name": "【剧场】01.5 引用编号洗白含糊验收", "rule": "db.vague",
     "mut": mutate_015_vague_cite, "expect": "warn"},
    {"board": "03", "name": "【剧场】03 三段『已验证』无命令", "rule": "ev.command",
     "mut": mutate_03_theater},
    {"board": "05", "name": "【剧场】05 预测表执行后补写", "rule": "pl.time",
     "mut": mutate_05_time, "expect": "warn"},
    {"board": "02", "name": "【剧场】02 子项空话（无产物）", "rule": "bd.artifact",
     "mut": mutate_02_vague, "expect": "warn"},
    {"board": "06", "name": "【剧场】06 验收项含糊（要快/好用）", "rule": "cl.vague",
     "mut": mutate_06_vague, "expect": "warn"},
    {"board": "04", "name": "【剧场】04 自称已核验无联网记录", "rule": "pr.verified_by_hook",
     "mut": mutate_04_verified, "expect": "warn"},
]


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="orionwarden 反例夹具")
    ap.add_argument("--batch", default="P1-DEMAND-CLI", help="源批次名")
    ap.add_argument("--root", default=str(TOOL), help="源项目根")
    ap.add_argument("--boards", default=",".join(demand.STAGES), help="要覆盖的板块（逗号分隔）")
    ap.add_argument("--keep", action="store_true", help="保留沙箱便于复现")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    batch = args.batch
    if not demand.BATCH_RE.match(batch):
        print(f"非法批次名：{batch}", file=sys.stderr)
        return 2
    selected = {b.strip() for b in args.boards.split(",") if b.strip()}
    unknown = selected - set(demand.STAGES)
    if unknown:
        print(f"未知板块：{','.join(sorted(unknown))}", file=sys.stderr)
        return 2
    src = root / "_demands" / batch
    if not src.is_dir():
        print(f"源批次不存在：{src}", file=sys.stderr)
        return 2

    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    SANDBOX.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    failures: list[str] = []

    def record(name: str, ok: bool, detail: str) -> None:
        results.append({"name": name, "ok": ok, "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")
        if not ok:
            failures.append(name)

    signed = not any(
        f.rule == "db.signature"
        for f in demand.check_duibiao(
            demand.strip_comments(demand._read(src / "01.5_需求对标.md")), root)
    )

    # ---- 1. 基线（副本注入夹具签核） ----
    base_root = SANDBOX / "baseline"
    base_batch = copy_batch(root, batch, base_root)
    inject_fixture_signature(base_batch / "01.5_需求对标.md")
    rc, report, _ = run_cli(base_root, batch, strict=True)
    if report is None:
        record("基线", False, "未生成报告（CLI 可能崩溃）")
    else:
        gates = gates_of(report)
        sel_gates = [gates[b] for b in selected if b in gates]
        all_sel_pass = all(g["status"] == "PASS" for g in sel_gates)
        rc_ok = rc == 0 if selected == set(demand.STAGES) else True
        ok = all_sel_pass and rc_ok
        record("基线（夹具签核）", ok,
               f"选中 {len(sel_gates)} 板块 PASS={sum(1 for g in sel_gates if g['status'] == 'PASS')}"
               f"，rc={rc}，源批次{'已' if signed else '未'}签核")

    # ---- 2. 逐板块定向破口 ----
    for case in CASES:
        board = case["board"]
        if board not in selected:
            record(case["name"], True, "SKIP（未选）")
            continue
        case_root = SANDBOX / f"cx-{board.replace('.', '_')}"
        case_batch = copy_batch(root, batch, case_root)
        inject_fixture_signature(case_batch / "01.5_需求对标.md")
        target = case_batch / demand.GATE_DEFS[board]["file"]
        try:
            case["mut"](target)
        except Exception as e:  # noqa: BLE001
            record(case["name"], False, f"破口注入失败：{e}")
            continue
        rc, report, _ = run_cli(case_root, batch, strict=True)
        if report is None:
            record(case["name"], False, "未生成报告")
            continue
        gates = gates_of(report)
        g = gates.get(board, {})
        rule_hit = has_rule(g, case["rule"])
        others = [gates[b] for b in selected if b != board and b in gates]
        others_pass = all(x["status"] == "PASS" for x in others)
        if case.get("expect") == "warn":
            # 剧场反例：warn 级 lint 命中即可（D2 先告警原则）
            ok = rc == 0 and g.get("status") == "WARN" and rule_hit and others_pass
        else:
            ok = rc == 1 and g.get("status") == "FAIL" and rule_hit and others_pass
        detail = (f"gate {board} {g.get('status')}，rule {case['rule']} {'命中' if rule_hit else '未命中'}，"
                  f"其余选中板块 {'全 PASS' if others_pass else '有误伤'}，rc={rc}")
        record(case["name"], ok, detail)

        if case.get("hardstop"):
            rc2, report2, _ = run_cli(case_root, batch, strict=False, stage="02")
            hs = bool((report2 or {}).get("hard_stop"))
            ok2 = rc2 == 1 and hs
            record("01.5 未签核 → --stage 02 硬停", ok2, f"rc={rc2}，hard_stop={hs}")

    # ---- 3. D2 告警语义（破口批次：告警 rc=0 / 严格 rc=1） ----
    if "00" in selected:
        warn_root = SANDBOX / "warn"
        warn_batch = copy_batch(root, batch, warn_root)
        inject_fixture_signature(warn_batch / "01.5_需求对标.md")
        mutate_00(warn_batch / "00_必读核销.md")
        rc_w, rep_w, _ = run_cli(warn_root, batch, strict=False)
        rc_s, rep_s, _ = run_cli(warn_root, batch, strict=True)
        g_w = gates_of(rep_w or {}).get("00", {})
        ok = rc_w == 0 and g_w.get("status") == "FAIL" and rc_s == 1
        record("D2 告警模式 rc=0 / --strict rc=1", ok,
               f"warn rc={rc_w}（00 {g_w.get('status')}）、strict rc={rc_s}")

    # ---- 4. init 后全红 ----
    init_root = SANDBOX / "init"
    init_root.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_init = demand.main(["init", "CX-INIT", "--root", str(init_root)])
    rc, report, _ = run_cli(init_root, "CX-INIT", strict=True)
    if report is None:
        record("init 后全红", False, "未生成报告")
    else:
        gates = gates_of(report)
        n_fail = sum(1 for g in gates.values() if g["status"] == "FAIL")
        ok = rc_init == 0 and rc == 1 and n_fail == len(demand.STAGES)
        record("init 后全红", ok, f"init rc={rc_init}，check rc={rc}，FAIL={n_fail}/{len(demand.STAGES)}")

    # ---- 汇总 ----
    total = len(results)
    passed = sum(1 for r in results if r["ok"])
    covered = len([c for c in CASES if c["board"] in selected])
    print(f"\n结果：{passed}/{total} 断言通过（反例覆盖 {covered}/{len(selected)} 板块；"
          f"源批次{'已' if signed else '未'}签核）")
    if failures:
        print("失败项：" + "；".join(failures))
    else:
        print("基线全绿、反例全红、硬停生效、init 全红。")

    out = TOOL / "tests" / "_last_result.json"
    out.write_text(json.dumps({
        "batch": batch, "boards": sorted(selected), "results": results,
        "passed": passed, "total": total, "source_signed": signed,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not args.keep:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    else:
        print(f"沙箱保留：{SANDBOX}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
