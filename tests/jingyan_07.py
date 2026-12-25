# -*- coding: utf-8 -*-
"""07 经验回流板测试：T7a-T7e 反例 + init schema + 老批次向后兼容。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "jingyan07"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "tests"))
import demand  # noqa: E402
from counterexamples import copy_batch, inject_fixture_signature  # noqa: E402

RESULTS = []

VALID = """# 07 经验回流（T7）

## 本批教训

- 现象：epoch 秒被当毫秒用 | 根因：时间戳单位未校验 | 修正：`demand.py check` 增加 pl.time 快照比对 | 归属：board=05 rule=pl.time

## 可复用先例

- 无

## 反例

- 无

## 下批承诺

- EX-20261123-01：把快照机制迁到 06 复查
"""


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def run(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = demand.main(argv)
    return rc, buf.getvalue()


def rules(text: str, bd: Path) -> set[str]:
    demand.set_check_context(bd)
    return {f.rule for f in demand.check_jingyan(text, bd.parent.parent)}


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    bd = root / "_demands" / "T7-BATCH"
    bd.mkdir(parents=True)

    # 1. 基线：四要素齐全 → 无 fail / 无关键 warn
    got = rules(VALID, bd)
    ok = "ex.entries" not in got and "ex.entry_fields" not in got \
        and "ex.actionable" not in got and "ex.linked" not in got \
        and "ex.reuse_ids" not in got
    record("07 基线（四要素齐全）不报", ok, f"规则={sorted(got)}")

    # 2. T7a：『已复盘，无重大经验』→ ex.entries
    got = rules("## 本批教训\n\n- 已复盘，无重大经验。\n", bd)
    record("T7a 无有效教训 ex.entries", "ex.entries" in got, f"规则={sorted(got)}")

    # 3. T7b：修正=下次注意 → ex.actionable
    got = rules(VALID.replace("`demand.py check` 增加 pl.time 快照比对", "下次注意点"), bd)
    record("T7b 修正不可执行 ex.actionable", "ex.actionable" in got, f"规则={sorted(got)}")

    # 4. T7c：复制上批 07 → ex.no_copy
    other = root / "_demands" / "T7-OLD"
    other.mkdir(parents=True)
    (other / "07_经验回流.md").write_text(VALID, encoding="utf-8")
    got = rules(VALID, bd)
    record("T7c 复制粘贴 ex.no_copy", "ex.no_copy" in got, f"规则={sorted(got)}")
    # 同时触发 ex.consumed（上批有 EX ID，本批 00 不存在/未引用）
    record("T7 跨批消费 ex.consumed", "ex.consumed" in got, f"规则={sorted(got)}")
    shutil.rmtree(other)

    # 5. T7d：归属无证据回指 → ex.linked
    got = rules(VALID.replace("board=05 rule=pl.time", "05 板块"), bd)
    record("T7d 无回指 ex.linked", "ex.linked" in got, f"规则={sorted(got)}")
    # 6. T7e：承诺无 EX ID → ex.reuse_ids
    got = rules(VALID.replace("- EX-20261123-01：把快照机制迁到 06 复查", "- 无"), bd)
    record("T7e 无经验 ID ex.reuse_ids", "ex.reuse_ids" in got, f"规则={sorted(got)}")

    # 7. init 新批次：boards 含 07 且生成文件；check 9 板全红
    run(["init", "NEW07", "--root", str(root)])
    meta = json.loads((root / "_demands" / "NEW07" / "_batch.json").read_text(encoding="utf-8"))
    has_file = (root / "_demands" / "NEW07" / "07_经验回流.md").is_file()
    record("init 新批次含 07", "07" in meta.get("boards", []) and has_file,
           f"boards={meta.get('boards')}，file={has_file}")
    rc, out = run(["check", "NEW07", "--root", str(root), "--strict"])
    report = json.loads((root / "_demands" / "NEW07" / "_gate_report.json").read_text(encoding="utf-8"))
    g07 = next((g for g in report["gates"] if g["board"] == "07"), None)
    record("新批次 check 含 07 门禁", rc == 1 and g07 is not None and g07["status"] == "FAIL",
           f"rc={rc}，07={g07 and g07['status']}")

    # 8. 老批次（无 boards 字段）→ 不校验 07，仍 8/8
    old_root = SANDBOX / "legacy"
    copy_batch(TOOL, "P1-DEMAND-CLI", old_root)
    inject_fixture_signature(old_root / "_demands" / "P1-DEMAND-CLI" / "01.5_需求对标.md")
    rc, out = run(["check", "P1-DEMAND-CLI", "--root", str(old_root), "--strict"])
    report = json.loads((old_root / "_demands" / "P1-DEMAND-CLI" / "_gate_report.json")
                        .read_text(encoding="utf-8"))
    boards = [g["board"] for g in report["gates"]]
    record("老批次跳过 07（8 板）", rc == 0 and "07" not in boards and len(boards) == 8,
           f"rc={rc}，boards={len(boards)}，含07={'07' in boards}")

    demand.set_check_context(None)
    passed = sum(1 for x in RESULTS if x)
    print(f"\n结果：{passed}/{len(RESULTS)} 断言通过")
    if "--keep" not in sys.argv:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
