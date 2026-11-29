#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布包校验：解包到干净树 → 校验 SHA256SUMS → 跑套件/夹具/安装器 dry-run。

用法：
  python -X utf8 scripts/verify_release.py --zip dist/orionwarden-1.0.0-rc2.zip
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SUITES = ["counterexamples", "jingyan_07", "hook_sim", "probe_table_close",
          "legacy_adopt", "abandon_provenance", "hooks_admin_sim", "p0p1_fixes",
          "ledger_state"]
# 公开范围（机主 2026-11-29 拍板）后，meta/evolution/thirdparty_claims/evidence_engine
# 依赖仓内内部文件（CLOSURE/PLAN/内部评估/语料/p1b_blind 夹具），只在 A 侧全仓跑
# （发布前 A 侧 13 套全绿见 RELEASE-EVIDENCE.md）；干净解包树跑上述 9 套公开子集。
# migration 套件只在“已迁移的本机”有意义；干净解包树不跑（否则会拿旧根对比新树）
CONTENT_FORBIDDEN = ["ORIONWARDEN-PLAN.md", "V1.0-CLOSURE-CHECKLIST.md",
                     "RELEASE-EVIDENCE.md", "dogfood"]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def safe_extract(z: zipfile.ZipFile, dest: Path) -> Path:
    names = z.namelist()
    roots = {n.split("/", 1)[0] for n in names if n}
    if len(roots) != 1:
        raise SystemExit(f"zip 顶层不唯一：{roots}")
    root = roots.pop()
    dest_res = dest.resolve()
    for n in names:
        if ".." in Path(n).parts or Path(n).is_absolute():
            raise SystemExit(f"zip 非法路径：{n}")
        p = (dest / n).resolve()
        if not p.is_relative_to(dest_res):
            raise SystemExit(f"zip 路径越界：{n}")
    z.extractall(dest)
    return dest / root


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--workdir", default=str(TOOL / "_sandbox" /
                                             ("release-verify-" + datetime.now().strftime("%Y%m%d-%H%M%S"))))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    zpath = Path(args.zip).resolve()
    work = Path(args.workdir).resolve()
    allowed = (TOOL / "_sandbox").resolve()
    if not work.is_relative_to(allowed):
        print(f"FAIL workdir 必须在 {allowed} 下：{work}", file=sys.stderr)
        return 2
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    with zipfile.ZipFile(zpath) as z:
        root = safe_extract(z, work)
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(("[PASS] " if ok else "[FAIL] ") + name + (" — " + detail if detail else ""))

    sums = root / "SHA256SUMS"
    bad = []
    if sums.is_file():
        for line in sums.read_text(encoding="utf-8").splitlines():
            parts = line.split("  ", 1)
            if len(parts) != 2:
                continue
            want, rel = parts
            p = root / rel
            if not p.is_file() or sha(p) != want:
                bad.append(rel)
    add("SHA256SUMS 全匹配", sums.is_file() and not bad, f"bad={bad[:5]}")

    for forbidden in (".git", "_sandbox", "_claim_runs"):
        add(f"不含 {forbidden}", not (root / forbidden).exists(), str(root / forbidden))
    add("不含内部 eval 目录", not (root / "eval" / "ab_runs").exists() and not (root / "eval" / "blind_package").exists(),
        "eval/ab_runs, eval/blind_package")
    for forbidden in CONTENT_FORBIDDEN:
        add(f"不含内部 {forbidden}", not (root / forbidden).exists(), str(root / forbidden))
    add("含盲测报告 eval/p1cf_blind", (root / "eval" / "p1cf_blind").is_dir(), "scores+报告包")
    old_root_needle = "E:" + chr(92) + "\u4E71\u4E03\u516B\u7CDF" + chr(92) + "orionwarden"
    add("不含旧根硬编码", old_root_needle not in (root / "commands" / "orion.md").read_text(encoding="utf-8"),
        "commands/orion.md")

    for suite in SUITES:
        p = root / "tests" / f"{suite}.py"
        r = subprocess.run([sys.executable, "-X", "utf8", "-I", str(p)], cwd=str(root),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=600)
        tail = (r.stdout or r.stderr).strip().splitlines()
        add(f"套件 {suite} rc=0", r.returncode == 0,
            f"rc={r.returncode} {tail[-1][:120] if tail else ''}")

    r = subprocess.run([sys.executable, "-X", "utf8", "demand.py", "check",
                        "P1-DEMAND-CLI", "--root", ".", "--strict"], cwd=str(root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [x for x in (r.stdout or "").splitlines() if "汇总" in x]
    add("P1 夹具 strict 8/8", r.returncode == 0 and tail and "PASS 8" in tail[-1],
        tail[-1] if tail else f"rc={r.returncode}")

    home = work / "install-home"
    r = subprocess.run([sys.executable, "-X", "utf8", "scripts/install.py",
                        "--home", str(home), "--no-hooks", "--dry-run"], cwd=str(root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    add("install dry-run rc=0", r.returncode == 0, f"rc={r.returncode}")

    report = {"zip": str(zpath), "zip_sha256": sha(zpath), "root": str(root),
              "generated_at": datetime.now().isoformat(timespec="seconds"),
              "checks": checks, "passed": sum(1 for c in checks if c["ok"]), "total": len(checks)}
    out = work / "report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n发布包校验：PASS {report['passed']}/{report['total']}")
    print(f"报告：{out}")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
