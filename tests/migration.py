#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""迁移回归：新根完整性 + git 工作树一致 + 宿主接线全部指向新根。

用法：
  python -I tests/migration.py
  python -I tests/migration.py --old "E:/<旧根>/orionwarden" --new "E:/orionwarden"
退出码 0 = 全部通过。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

RESULTS: list[dict] = []

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("[PASS] " if ok else "[FAIL] ") + name + " — " + detail)


def git_status(root: Path) -> list[str]:
    r = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return [x.rstrip("\r") for x in r.stdout.splitlines() if x.strip()]


def count_text(path: Path, needles: list[str]) -> int:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return 0
    return sum(text.count(n) for n in needles)


def count_obj(o, needles: list[str]) -> int:
    if isinstance(o, str):
        return sum(o.count(n) for n in needles)
    if isinstance(o, list):
        return sum(count_obj(x, needles) for x in o)
    if isinstance(o, dict):
        return sum(count_obj(v, needles) for v in o.values())
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default=r"E:\<旧根>\orionwarden")
    ap.add_argument("--new", default=r"E:\orionwarden")
    ap.add_argument("--home", default=str(Path.home() / ".zcode"))
    ap.add_argument("--registry", default=str(Path.home() / ".orionwarden" / "registry.json"))
    args = ap.parse_args(argv)

    old = Path(args.old).expanduser().resolve()
    new = Path(args.new).expanduser().resolve()
    home = Path(args.home).expanduser().resolve()
    registry = Path(args.registry).expanduser().resolve()
    if not old.is_dir() and not (home / ".orionwarden" / "migrations").is_dir():
        print("SKIP 迁移回归：本机无旧根/迁移报告（CI 干净树正常）")
        return 0
    olds = sorted({str(old), str(old).replace("\\", "/"), str(old).replace("/", "\\")},
                  key=len, reverse=True)

    record("旧根仍存在（未删除）", old.is_dir(), str(old))
    record("新根存在", new.is_dir(), str(new))
    record("新根 .git 存在", (new / ".git").is_dir(), str(new / ".git"))

    old_status = set(git_status(old))
    new_status = set(git_status(new))
    only_old = old_status - new_status
    only_new = new_status - old_status
    # 迁移后的 T1/T2 新文件会出现在 only_new；旧根的变更一条都不许丢
    record("迁移后旧工作树变更未丢失", not only_old,
           f"old={len(old_status)} new={len(new_status)} only_old={len(only_old)} "
           f"only_new={len(only_new)}")
    reports = sorted((Path.home() / ".orionwarden" / "migrations").glob("*/report.json"))
    if reports:
        rep = json.loads(reports[-1].read_text(encoding="utf-8"))
        record("迁移时 git 工作树一致（复制报告）",
               rep.get("git_status_equal") is True and rep.get("manifest_mismatch_count") == 0,
               f"report={reports[-1]} equal={rep.get('git_status_equal')} "
               f"mismatch={rep.get('manifest_mismatch_count')}")
    else:
        record("迁移复制报告存在", False, "~/.orionwarden/migrations/*/report.json 缺失")

    cfg_path = home / "cli" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    record("config 旧路径 0 命中", count_obj(cfg, olds) == 0,
           f"old_hits={count_obj(cfg, olds)}")
    events = (cfg.get("hooks") or {}).get("events") or {}
    hook_events = 0
    for ev, blocks in events.items():
        for block in blocks if isinstance(blocks, list) else []:
            for h in (block.get("hooks") or []) if isinstance(block, dict) else []:
                args_s = " ".join(map(str, (h.get("args") or [])))
                if str(new) in args_s and "orionwarden_hook.py" in args_s:
                    hook_events += 1
                    break
    record("hooks 指向新根 ≥6", hook_events >= 6, f"events={hook_events}")

    for label, path, is_repo in (
        ("skill", home / "skills" / "orionwarden" / "SKILL.md", False),
        ("command", home / "commands" / "orion.md", False),
        ("repo skill", new / "skills" / "orionwarden" / "SKILL.md", True),
        ("repo command", new / "commands" / "orion.md", True),
    ):
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        old_hits = count_text(path, olds)
        new_hits = count_text(path, [str(new)])
        templated = "{{TOOL}}" in text
        ok = old_hits == 0 and (new_hits > 0 or (is_repo and templated))
        record(f"{label} 指向新根/模板", ok,
               f"old={old_hits} new={new_hits} templated={templated} path={path}")

    old_reg = count_text(registry, olds)
    record("registry 旧根 0 命中", old_reg == 0, f"old_hits={old_reg}")
    ent = []
    if registry.is_file():
        data = json.loads(registry.read_text(encoding="utf-8"))
        ent = data.get("entries") or []
    batch = "ORION-V1-GRADE-20261125"
    roots = [e.get("root") for e in ent if isinstance(e, dict) and e.get("batch") == batch]
    record("registry 本批次根=新根", bool(roots) and all(str(r).lower() == str(new).lower() for r in roots),
           f"roots={roots}")

    active = (new / ".orionwarden" / "active")
    record("新根 active=本批次", active.is_file() and active.read_text(encoding="utf-8").strip() == batch,
           f"active={active.read_text(encoding='utf-8').strip() if active.is_file() else 'MISSING'}")

    for label, cmd in (
        ("meta_consistency", [sys.executable, "-X", "utf8", "-I", "tests/meta_consistency.py"]),
        ("P1 夹具 strict", [sys.executable, "-X", "utf8", "demand.py", "check", "P1-DEMAND-CLI", "--root", ".", "--strict"]),
    ):
        r = subprocess.run(cmd, cwd=str(new), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        tail = (r.stdout or r.stderr).strip().splitlines()
        tail = tail[-1] if tail else ""
        tail = tail.replace("\ufffd", "?")[:160]
        record(f"新根 {label} rc=0", r.returncode == 0, f"rc={r.returncode} tail={tail}")

    passed = sum(1 for r in RESULTS if r["ok"])
    total = len(RESULTS)
    print(f"\n迁移回归：PASS {passed}/{total}")
    print("RESULT", "OK" if passed == total else "FAILED")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
