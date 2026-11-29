#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden 项目迁移：复制仓库到新根，保留 .git 与未提交工作树，绝不删除旧根。

设计纪律：
- 目标已存在且非空 → 立即拒绝（不覆盖、不合并）；
- 只复制，不移动；旧根保留为回滚点；
- 复制前后分别算 manifest（sha256）与 git status，逐项比对；
- 报告与 manifest 写到 ~/.orionwarden/migrations/<ts>/，不污染新根工作树。

用法：
  python scripts/migrate_project.py --src "E:/<旧根>/orionwarden" --dst "E:/orionwarden" --dry-run
  python scripts/migrate_project.py --src "E:/<旧根>/orionwarden" --dst "E:/orionwarden" --apply
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

IGNORE_DIRS = {"_sandbox", "__pycache__"}
IGNORE_SUFFIXES = {".pyc"}


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def manifest(root: Path) -> dict:
    entries: dict[str, dict] = {}
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel.startswith(".git/"):
            continue
        parts = rel.split("/")
        if any(part in IGNORE_DIRS for part in parts):
            continue
        if p.suffix in IGNORE_SUFFIXES:
            continue
        entries[rel] = {"size": p.stat().st_size, "sha256": sha256_file(p)}
    return entries


def git_status(root: Path) -> list[str]:
    r = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return [line.rstrip("\r") for line in r.stdout.splitlines() if line.strip()]


def diff_sets(a: set[str], b: set[str]) -> dict:
    return {"only_src": sorted(a - b), "only_dst": sorted(b - a)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="orionwarden 项目迁移（复制，不删旧根）")
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--apply", action="store_true", help="真正复制；缺省为 dry-run")
    ap.add_argument("--dry-run", action="store_true", help="显式 dry-run（与缺省相同）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    src = Path(args.src).expanduser().resolve()
    dst = Path(args.dst).expanduser().resolve()
    if not src.is_dir():
        print(f"FAIL src 不存在：{src}", file=sys.stderr)
        return 2
    if dst.exists():
        if any(dst.iterdir()):
            print(f"FAIL dst 已存在且非空：{dst}（拒绝覆盖/合并；先由机主决定改名或清空）", file=sys.stderr)
            return 2
        print(f"NOTE dst 存在但为空，继续：{dst}")
    if src == dst:
        print("FAIL src 与 dst 相同", file=sys.stderr)
        return 2

    src_manifest = manifest(src)
    src_status = git_status(src)
    total_bytes = sum(v["size"] for v in src_manifest.values())
    do_apply = bool(args.apply and not args.dry_run)
    summary = {
        "src": str(src), "dst": str(dst),
        "files": len(src_manifest), "bytes": total_bytes,
        "git_status_lines": len(src_status),
        "excluded_dirs": sorted(IGNORE_DIRS), "excluded_suffixes": sorted(IGNORE_SUFFIXES),
        "apply": do_apply,
    }

    if not do_apply:
        print(f"DRY-RUN src={src}")
        print(f"  dst={dst} 状态={('ABSENT' if not dst.exists() else 'EMPTY')}")
        print(f"  files={len(src_manifest)} bytes={total_bytes} git_status_lines={len(src_status)}")
        print(f"  排除目录={sorted(IGNORE_DIRS)} 排除后缀={sorted(IGNORE_SUFFIXES)}")
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    print(f"APPLY 复制 {src} -> {dst}")
    shutil.copytree(
        src, dst,
        ignore=shutil.ignore_patterns(*sorted(IGNORE_DIRS), *[f"*{s}" for s in IGNORE_SUFFIXES]),
        copy_function=shutil.copy2,
    )
    dst_manifest = manifest(dst)
    only_src = {k: v for k, v in src_manifest.items() if dst_manifest.get(k) != v}
    only_dst = {k: v for k, v in dst_manifest.items() if src_manifest.get(k) != v}
    dst_status = git_status(dst)
    status_diff = diff_sets(set(src_status), set(dst_status))

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path.home() / ".orionwarden" / "migrations" / ts
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(
        json.dumps({"src": str(src), "dst": str(dst), "entries": src_manifest},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    report = {
        **summary,
        "files_copied": len(dst_manifest),
        "manifest_mismatch_src": sorted(only_src)[:50],
        "manifest_mismatch_dst": sorted(only_dst)[:50],
        "manifest_mismatch_count": len(only_src) + len(only_dst),
        "git_status_equal": not status_diff["only_src"] and not status_diff["only_dst"],
        "status_diff": {k: v[:50] for k, v in status_diff.items()},
        "report_dir": str(out_dir),
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"  files_copied={len(dst_manifest)} manifest_mismatch={report['manifest_mismatch_count']}")
    print(f"  git_status_equal={report['git_status_equal']}")
    if not report["git_status_equal"]:
        print(f"  only_src={status_diff['only_src'][:5]}")
        print(f"  only_dst={status_diff['only_dst'][:5]}")
    print(f"  报告={out_dir}")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = report["manifest_mismatch_count"] == 0 and report["git_status_equal"]
    print("RESULT", "OK" if ok else "FAILED（旧根保留，新根保留；不删任何东西）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
