# -*- coding: utf-8 -*-
"""probe / table / close 三个 Phase 2 命令的夹具测试。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "probe_table_close"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "tests"))
import demand  # noqa: E402
from counterexamples import mirror_refs  # noqa: E402

RESULTS = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def run(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = demand.main(argv)
    return rc, buf.getvalue()


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    batch = "P1-DEMAND-CLI"
    shutil.copytree(TOOL / "_demands" / batch, root / "_demands" / batch)
    (root / "_demands" / batch / "_gate_report.json").unlink(missing_ok=True)
    mirror_refs(TOOL, batch, root)

    # 1. probe
    rc, out = run(["probe", batch, "--root", str(root), "--id", "E9", "--", sys.executable, "--version"])
    probes = root / "_demands" / batch / "_probes.jsonl"
    rec = json.loads(probes.read_text(encoding="utf-8").splitlines()[-1]) if probes.is_file() else {}
    ok = (rc == 0 and rec.get("id") == "E9" and rec.get("exit_code") == 0
          and "Python" in rec.get("stdout", "") and len(rec.get("output_sha256", "")) == 64)
    record("probe 固化命令+原始输出+sha", ok,
           f"rc={rc}，exit={rec.get('exit_code')}，sha={str(rec.get('output_sha256'))[:8]}")

    # 2. table --measure --write
    measure = SANDBOX / "rows.json"
    measure.write_text(json.dumps({"rows": [
        {"match": "S1", "measured": "夹具回填 S1", "deviation": "无偏差"},
        {"match": "S2", "measured": "夹具回填 S2", "deviation": "无偏差"},
    ]}, ensure_ascii=False), encoding="utf-8")
    p05 = root / "_demands" / batch / "05_方案与预验证.md"
    rc, out = run(["table", batch, "--root", str(root), "--measure", str(measure), "--write"])
    text05 = p05.read_text(encoding="utf-8")
    backups = list(p05.parent.glob("05_方案与预验证.md.bak-*"))
    ok = rc == 0 and "夹具回填 S1" in text05 and "夹具回填 S2" in text05 and bool(backups)
    record("table 回填实测列 + 备份", ok, f"rc={rc}，备份={len(backups)}")

    # 3. close on real P1（只读检查）——先跑 check 生成 _gate_report.json
    #    （B 0153 §2：close 依赖 check 的生成物；干净树必须按 check→close 顺序，
    #    旧测试在 zip 新解包树上必红 3/4，A 机历史残留才会 4/4）
    run(["check", "P1-DEMAND-CLI", "--root", str(TOOL), "--strict"])
    rc, out = run(["close", "P1-DEMAND-CLI", "--root", str(TOOL), "--strict"])
    ok = rc == 0 and "回写目标" in out and "全部通过" in out
    record("close 真实批次全通过", ok, f"rc={rc}，含全部通过={'全部通过' in out}")

    # 4. close 缺回写目标 → strict rc=1
    p06 = root / "_demands" / batch / "06_验收与销账.md"
    p06.write_text(p06.read_text(encoding="utf-8").replace(
        "## 人工验收项", "- `missing-target.txt`：不存在\n\n## 人工验收项"), encoding="utf-8")
    rc, out = run(["close", batch, "--root", str(root), "--strict"])
    ok = rc == 1 and "missing-target.txt" in out
    record("close 缺目标 strict rc=1", ok, f"rc={rc}")

    passed = sum(1 for x in RESULTS if x)
    print(f"\n结果：{passed}/{len(RESULTS)} 断言通过")
    if "--keep" not in sys.argv:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
