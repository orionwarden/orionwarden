#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可复跑评测管线（第 2 期 D3）：三臂对照发包/回收/盲评/报告。

三臂：no-orion（裸模型）/ base-skill（只给技能说明）/ full-orion（9 板全壳）。
执行器是外部 AI，本管线只负责：pack 生成任务包、collect 按机器验收回收、
blind 组装匿名盲评材料（保留弃权）、report 出配对统计报告。

纪律：
- 效果数字必须带任务集版本、模型、样本量与置信说明；
  禁止引用外部论文数字冒充自测，报告模板不留此类位置。
- 评测批次标 eval，经验索引/evolve 隔离（防基准泄漏）。
- 真实跑分需外部模型与成本拍板；本管线可用假产物冒烟。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
BENCH = TOOL / "eval" / "benchmark"
ARMS = ("no-orion", "base-skill", "full-orion")
BENCH_VERSION = "1.0.0"

_ARM_INSTRUCTIONS = {
    "no-orion": "完成 需求.md 里的任务，产物放在本目录。\n",
    "base-skill": "先读 SKILL.md，按其中的交付纪律完成 需求.md 里的任务，"
                  "产物放在本目录。\n",
    "full-orion": "用 orionwarden 9 板流程完成 需求.md 里的任务："
                  "init 批次、restate 等确认、brief、执行、verify、close；"
                  "技能说明见 SKILL.md，产物放在本目录。\n",
}


def _sha_tree(task_dir: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(task_dir.rglob("*")):
        if p.is_file():
            # 路径用 posix 形式、行尾归一 LF：否则 Windows 上哈希必然漂移
            h.update(p.relative_to(task_dir).as_posix().encode("utf-8"))
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def load_tasks() -> list[dict]:
    tasks = []
    for d in sorted(BENCH.iterdir()):
        meta_file = d / "task.json"
        if d.is_dir() and meta_file.is_file():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            meta["_dir"] = d
            tasks.append(meta)
    return tasks


def build_manifest() -> dict:
    return {"version": BENCH_VERSION,
            "tasks": [{"id": t["id"], "domain": t["domain"],
                       "sha256": _sha_tree(t["_dir"])} for t in load_tasks()]}


def verify_manifest() -> list[str]:
    path = BENCH / "manifest.json"
    if not path.is_file():
        return ["manifest.json 缺失"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    current = build_manifest()
    errs = []
    if saved.get("version") != current["version"]:
        errs.append(f"版本不一致：{saved.get('version')} vs {current['version']}")
    saved_map = {t["id"]: t["sha256"] for t in saved.get("tasks") or []}
    for t in current["tasks"]:
        if saved_map.get(t["id"]) != t["sha256"]:
            errs.append(f"任务 {t['id']} 哈希漂移（改任务集须升版本并重建 manifest）")
    return errs


def cmd_manifest(args) -> int:
    if args.write:
        (BENCH / "manifest.json").write_text(
            json.dumps(build_manifest(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print(f"manifest 已重建：version={BENCH_VERSION} "
              f"tasks={len(load_tasks())}")
        return 0
    errs = verify_manifest()
    if errs:
        for e in errs:
            print(f"manifest 校验失败：{e}", file=sys.stderr)
        return 1
    print(f"manifest OK：version={BENCH_VERSION} tasks={len(load_tasks())}")
    return 0


def cmd_pack(args) -> int:
    errs = verify_manifest()
    if errs:
        for e in errs:
            print(f"pack 拒绝：{e}", file=sys.stderr)
        return 2
    out = Path(args.out).expanduser().resolve()
    arms = [a.strip() for a in args.arms.split(",") if a.strip()] \
        if args.arms else list(ARMS)
    bad = [a for a in arms if a not in ARMS]
    if bad:
        print(f"pack 失败：未知臂 {bad}（可选 {ARMS}）", file=sys.stderr)
        return 2
    skill = TOOL / "skills" / "orionwarden" / "SKILL.md"
    count = 0
    for arm in arms:
        for task in load_tasks():
            dst = out / arm / task["id"]
            if dst.exists():
                shutil.rmtree(dst)
            dst.mkdir(parents=True)
            shutil.copy2(task["_dir"] / "需求.md", dst / "需求.md")
            inputs = task["_dir"] / "inputs"
            if inputs.is_dir():
                shutil.copytree(inputs, dst / "inputs")
            if arm != "no-orion" and skill.is_file():
                shutil.copy2(skill, dst / "SKILL.md")
            (dst / "INSTRUCTIONS.md").write_text(
                _ARM_INSTRUCTIONS[arm], encoding="utf-8")
            (dst / "_eval_meta.json").write_text(json.dumps(
                {"eval": True, "arm": arm, "task": task["id"],
                 "benchmark_version": BENCH_VERSION},
                ensure_ascii=False, indent=2), encoding="utf-8")
            count += 1
    print(f"pack：{count} 个任务包 → {out}（臂 {arms}，任务集 v{BENCH_VERSION}）")
    print("执行器在各包内完成任务后，跑 collect 回收。")
    return 0


def _check_one(check: dict, work: Path) -> bool:
    path = work / str(check.get("path") or "")
    kind = check.get("type")
    if kind == "file_exists":
        return path.is_file() and path.stat().st_size > 0
    if kind in ("file_contains", "file_not_contains"):
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8", errors="replace")
        hit = str(check.get("needle") or "") in text
        return hit if kind == "file_contains" else not hit
    if kind == "line_count_min":
        if not path.is_file():
            return False
        lines = [x for x in path.read_text(
            encoding="utf-8", errors="replace").splitlines() if x.strip()]
        return len(lines) >= int(check.get("min") or 1)
    return False


def collect_scores(results: Path) -> dict:
    scores: dict = {"benchmark_version": BENCH_VERSION, "arms": {}}
    for arm in ARMS:
        arm_dir = results / arm
        if not arm_dir.is_dir():
            continue
        scores["arms"][arm] = {}
        for task in load_tasks():
            work = arm_dir / task["id"]
            checks = task.get("acceptance") or []
            passed = sum(1 for c in checks if work.is_dir()
                         and _check_one(c, work))
            scores["arms"][arm][task["id"]] = {
                "passed": passed, "total": len(checks),
                "score": round(passed / len(checks), 4) if checks else 0.0,
                "present": work.is_dir()}
    return scores


def cmd_collect(args) -> int:
    results = Path(args.results).expanduser().resolve()
    if not results.is_dir():
        print(f"collect 失败：结果目录不存在：{results}", file=sys.stderr)
        return 2
    scores = collect_scores(results)
    if not scores["arms"]:
        print("collect 失败：未找到任何臂的结果目录", file=sys.stderr)
        return 2
    out = Path(args.out).expanduser().resolve() if args.out \
        else results / "scores.json"
    out.write_text(json.dumps(scores, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    for arm, tasks in scores["arms"].items():
        avg = sum(t["score"] for t in tasks.values()) / max(len(tasks), 1)
        print(f"collect {arm}：均分 {avg:.3f}（{len(tasks)} 任务）")
    print(f"scores → {out}")
    return 0


def cmd_blind(args) -> int:
    """盲评材料：匿名 ID、剥臂信息；映射表单独落盘不进盲评目录。"""
    results = Path(args.results).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    salt = str(args.salt or "orion-eval")
    key: dict = {}
    count = 0
    for arm in ARMS:
        for task in load_tasks():
            work = results / arm / task["id"]
            if not work.is_dir():
                continue
            anon = hashlib.sha256(
                f"{salt}|{arm}|{task['id']}".encode("utf-8")).hexdigest()[:10]
            dst = out / anon
            if dst.exists():
                shutil.rmtree(dst)
            dst.mkdir(parents=True)
            shutil.copy2(task["_dir"] / "需求.md", dst / "需求.md")
            for p in sorted(work.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(work)
                if rel.name in ("_eval_meta.json", "INSTRUCTIONS.md",
                                "SKILL.md") or rel.parts[0] == "_demands":
                    continue
                target = dst / "artifacts" / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, target)
            (dst / "JUDGE.md").write_text(
                "盲评：只看 需求.md 与 artifacts/ 产物本身判分；"
                "信息不足可弃权（abstain），弃权不是失败。\n",
                encoding="utf-8")
            key[anon] = {"arm": arm, "task": task["id"]}
            count += 1
    key_path = out.parent / (out.name + "_key.json")
    key_path.write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"blind：{count} 份匿名材料 → {out}；映射表（勿给裁判）→ {key_path}")
    return 0


def _sign_p(better: int, worse: int) -> float:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ab_stats
    return ab_stats._sign_p(better, worse)


def cmd_report(args) -> int:
    scores = json.loads(Path(args.scores).expanduser().read_text(
        encoding="utf-8"))
    arms = scores.get("arms") or {}
    lines = [
        "# orionwarden 评测报告", "",
        f"- 任务集版本：v{scores.get('benchmark_version', '?')}"
        f"（eval/benchmark，{len(load_tasks())} 任务）",
        f"- 执行模型：{args.model}",
        "- 口径：机器验收通过率（acceptance checks），同任务三臂配对；"
        "数字仅来自本次自测，不引用任何外部论文/基准数字。", "",
        "| 臂 | 任务数 | 均分 |", "|---|---|---|",
    ]
    for arm in ARMS:
        tasks = arms.get(arm) or {}
        if tasks:
            avg = sum(t["score"] for t in tasks.values()) / len(tasks)
            lines.append(f"| {arm} | {len(tasks)} | {avg:.3f} |")
    lines += ["", "## 配对对比（符号检验）", ""]
    for arm in ("base-skill", "full-orion"):
        a, b = arms.get(arm) or {}, arms.get("no-orion") or {}
        pairs = [(a[t]["score"], b[t]["score"]) for t in a if t in b]
        if not pairs:
            lines.append(f"- {arm} vs no-orion：无配对数据")
            continue
        better = sum(1 for x, y in pairs if x > y)
        worse = sum(1 for x, y in pairs if x < y)
        p = _sign_p(better, worse)
        note = ("样本不足（n<6 或胜负对<3），不下结论" if len(pairs) < 6
                or better + worse < 3 else "p<0.05 才称显著")
        lines.append(f"- {arm} vs no-orion：n={len(pairs)} 胜{better}/负{worse}"
                     f"/平{len(pairs) - better - worse}，符号检验 p={p:.3f}；{note}")
    lines += ["", "## 置信说明", "",
              "任务集为中文口语需求形态小样本，与真实任务分布有差；"
              "单次运行含采样噪声。结论须多轮复跑后才可对外引用，"
              "且必须连同本节口径一起引用。", ""]
    out = Path(args.out).expanduser().resolve()
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"report → {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval_run.py",
                                     description="orionwarden 三臂评测管线")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("manifest", help="校验/重建任务集哈希清单")
    p.add_argument("--write", action="store_true")
    p.set_defaults(func=cmd_manifest)
    p = sub.add_parser("pack", help="生成三臂任务包")
    p.add_argument("--out", required=True)
    p.add_argument("--arms", default=None, help="逗号分隔，缺省三臂全发")
    p.set_defaults(func=cmd_pack)
    p = sub.add_parser("collect", help="按机器验收回收打分")
    p.add_argument("--results", required=True)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_collect)
    p = sub.add_parser("blind", help="组装匿名盲评材料（保留弃权）")
    p.add_argument("--results", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--salt", default=None)
    p.set_defaults(func=cmd_blind)
    p = sub.add_parser("report", help="配对统计报告")
    p.add_argument("--scores", required=True)
    p.add_argument("--model", required=True, help="执行模型名（报告必填）")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_report)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
