# -*- coding: utf-8 -*-
"""旧批次迁移测试：adopt 补 01.5 → 未签核硬停 → 签核后放行。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "legacy_adopt"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "tests"))
import demand  # noqa: E402
from counterexamples import inject_fixture_signature, mirror_refs, replace_section_body  # noqa: E402

RESULTS = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def run(argv: list[str]) -> tuple[int, dict | None]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = demand.main(argv)
    report = None
    if argv and argv[0] == "check":
        p = Path(argv[3]) / "_demands" / argv[1] / "_gate_report.json" if len(argv) > 3 else None
        if p and p.is_file():
            report = json.loads(p.read_text(encoding="utf-8"))
    return rc, report


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    batch = "LEGACY-001"
    dest = root / "_demands" / batch
    shutil.copytree(TOOL / "_demands" / "P1-DEMAND-CLI", dest)


    def section_block(text: str, title: str) -> str:
        m = re.search(rf"^## {re.escape(title)}\s*$.*?(?=^## |\Z)", text, re.S | re.M)
        return m.group(0) if m else ""

    # 责任 agent 迁移时应把已知术语表一并带入（db.term_anchor 要求 01 术语有覆盖）
    term_block = section_block(
        (dest / "01.5_需求对标.md").read_text(encoding="utf-8"), "术语与效果参照")
    (dest / "01.5_需求对标.md").unlink()
    (dest / "_gate_report.json").unlink(missing_ok=True)
    mirror_refs(TOOL, "P1-DEMAND-CLI", root)

    rc, report = run(["check", batch, "--root", str(root), "--stage", "02"])
    gates = {g["board"]: g for g in (report or {}).get("gates", [])}
    record("迁移前：01.5 缺失且硬停", rc == 1 and gates.get("01.5", {}).get("status") in ("MISSING", "FAIL"),
           f"rc={rc}，01.5={gates.get('01.5', {}).get('status')}")

    rc, _ = run(["adopt", batch, "--root", str(root)])
    meta = json.loads((dest / "_batch.json").read_text(encoding="utf-8"))
    record("adopt 补齐 01.5 + legacy 标记", rc == 0 and (dest / "01.5_需求对标.md").is_file() and meta.get("legacy") is True,
           f"rc={rc}，legacy={meta.get('legacy')}")

    if term_block:
        adopted = (dest / "01.5_需求对标.md").read_text(encoding="utf-8")
        adopted = adopted.replace(section_block(adopted, "术语与效果参照"), term_block)
        (dest / "01.5_需求对标.md").write_text(adopted, encoding="utf-8")

    rc, report = run(["check", batch, "--root", str(root), "--stage", "02"])
    gates = {g["board"]: g for g in (report or {}).get("gates", [])}
    record("迁移后未签核：仍硬停", rc == 1 and (report or {}).get("hard_stop") is True,
           f"rc={rc}，hard_stop={(report or {}).get('hard_stop')}")

    before = (dest / "01.5_需求对标.md").read_text(encoding="utf-8")
    for key in ("我理解你要什么", "我理解你不想要什么", "验收标准", "疑点"):
        before = replace_section_body(before, key, "迁移夹具：该维度已由责任 agent 补齐。")
    (dest / "01.5_需求对标.md").write_text(before, encoding="utf-8")
    inject_fixture_signature(dest / "01.5_需求对标.md")
    rc, report = run(["check", batch, "--root", str(root), "--stage", "02"])
    gates = {g["board"]: g for g in (report or {}).get("gates", [])}
    ok = rc == 0 and all(gates.get(b, {}).get("status") == "PASS" for b in ("00", "01", "01.5"))
    record("签核后阶段门放行", ok, f"rc={rc}，gates={[(b, gates.get(b, {}).get('status')) for b in ('00','01','01.5')]}")

    passed = sum(1 for x in RESULTS if x)
    print(f"\n结果：{passed}/{len(RESULTS)} 断言通过")
    if "--keep" not in sys.argv:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
