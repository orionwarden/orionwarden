#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布打包：干净 zip + SHA256SUMS + manifest（不建 remote/tag/不推送）。

公开范围（机主 2026-11-29 拍板）：代码 + 核心文档 + 盲测报告（eval/p1cf_blind）。
PLAN / CLOSURE / RELEASE-EVIDENCE / 内部评估报告 / dogfood 不入包。

用法：
  python -X utf8 scripts/package_release.py --out dist
  python -X utf8 scripts/package_release.py --out dist --allow-dirty
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
TOP_FILES = [
    "demand.py", "demand_common.py", "demand_gate_defs.py", "demand_boards.py",
    "demand_gates.py", "demand_cli.py", "demand_borrow.py",
    "ledger_core.py", "evolution_core.py", "corpus_core.py",
    "evidence_core.py", "trajectory_core.py", "corpus_templates.json",
    "host_surface.py",
    "scope_defaults.json", "README.md", "CHANGELOG.md", "LICENSE",
    "ORIONWARDEN-ARCHITECTURE.md", "ORIONWARDEN-HOOKS-DESIGN.md",
    ".github/workflows/ci.yml",
]
DIRS = ["templates", "gates", "hooks", "scripts", "tests", "skills", "commands",
        "hosts", "adapters", "docs"]
EXCLUDE_PARTS = {".git", "_sandbox", "_claim_runs", "__pycache__", "dist",
                 "_evidence", "_migration", ".mimosa", ".orionwarden",
                 "ab_runs", "blind_package", "p1b_blind",
                 "p1c_full", "p1c_tasks"}
EXCLUDE_FILES = {"hooks.log", "score_sheet.csv", "blind_mapping.json", "blind_package.zip",
                 "P1CF-BLIND-PROMPTS.md"}


def version() -> str:
    m = re.search(r'(?m)^VERSION\s*=\s*"([^"]+)"', (TOOL / "demand_common.py").read_text(encoding="utf-8"))
    return m.group(1) if m else "0.0.0"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def git_status() -> str:
    r = subprocess.run(["git", "-C", str(TOOL), "status", "--porcelain"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout.strip()


def collect() -> list[Path]:
    files: list[Path] = []
    for name in TOP_FILES:
        p = TOOL / name
        if p.is_file():
            files.append(p)
    for d in DIRS:
        base = TOOL / d
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(TOOL)
            if any(part in EXCLUDE_PARTS for part in rel.parts):
                continue
            if p.name in EXCLUDE_FILES or p.name.endswith(".pyc") or ".bak-" in p.name:
                continue
            if d == "eval" and p.name.startswith("_") and p.name != "_synthetic_fixture.csv":
                continue
            files.append(p)
    # 盲测报告（公开范围：仅 p1cf_blind）
    blind = TOOL / "eval" / "p1cf_blind"
    if blind.is_dir():
        for p in blind.rglob("*"):
            if p.is_file() and not p.name.endswith(".pyc") and ".bak-" not in p.name:
                files.append(p)
    # 只带 P1 历史夹具（隐藏目录/会话状态一律排除）
    p1 = TOOL / "_demands" / "P1-DEMAND-CLI"
    if p1.is_dir():
        for p in p1.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(TOOL)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if p.name in {"_gate_report.json", "_hook_events.jsonl"}:
                continue
            files.append(p)
    return sorted(set(files), key=lambda p: p.relative_to(TOOL).as_posix())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(TOOL / "dist"))
    ap.add_argument("--allow-dirty", action="store_true")
    args = ap.parse_args(argv)
    dirty = git_status()
    if dirty and not args.allow_dirty:
        print(f"FAIL 工作树不干净（{len(dirty.splitlines())} 条）；先提交或加 --allow-dirty", file=sys.stderr)
        return 2
    ver = version()
    root = f"orionwarden-{ver}"
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = collect()
    if not files:
        print("FAIL 没有可打包文件", file=sys.stderr)
        return 2
    zip_path = out / f"{root}.zip"
    manifest = {"version": ver, "generated_at": datetime.now().isoformat(timespec="seconds"),
                "git_dirty": bool(dirty), "git_dirty_lines": len(dirty.splitlines()) if dirty else 0,
                "root": root, "files": []}
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            rel = p.relative_to(TOOL).as_posix()
            arc = f"{root}/{rel}"
            z.write(p, arc)
            manifest["files"].append({"file": rel, "sha256": sha(p), "size": p.stat().st_size})
        z.writestr(f"{root}/SHA256SUMS",
                   "\n".join(f"{x['sha256']}  {x['file']}" for x in manifest["files"]) + "\n")
        z.writestr(f"{root}/manifest.json",
                   json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    zip_sha = sha(zip_path)
    (out / f"{zip_path.name}.sha256").write_text(f"{zip_sha}  {zip_path.name}\n", encoding="utf-8")
    print(f"PACK {zip_path}")
    print(f"  files={len(files)} version={ver} dirty={bool(dirty)}")
    print(f"  sha256={zip_sha}")
    print(f"  sums={out / (zip_path.name + '.sha256')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
