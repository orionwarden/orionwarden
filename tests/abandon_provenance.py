# -*- coding: utf-8 -*-
"""eval-3 修复的夹具：① 跨批次原文溯源 ② abandon 废弃批次。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "abandon_provenance"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402

RESULTS = []
PROMPT = "帮我把记忆系统升级，四件事都要做"


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def run(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = demand.main(argv)
    return rc, buf.getvalue()


def make_batch(root: Path, name: str, inbox_text: str | None, verbatim: str,
               source_line: str) -> Path:
    bd = root / "_demands" / name
    bd.mkdir(parents=True, exist_ok=True)
    if inbox_text is not None:
        ev = {"text": inbox_text, "sha256": "x"}
        (bd / "_prompts_inbox.jsonl").write_text(
            json.dumps(ev, ensure_ascii=False) + "\n", encoding="utf-8")
    md = (
        f"# 01 需求原文（{name}）\n\n## 需求原文\n\n{source_line}\n\n"
        f"```text\n{verbatim}\n```\n\n## 背景口径\n\n夹具背景。\n\n"
        "## 验收标准\n\n- 1 项可测。\n"
    )
    p = bd / "01_需求原文.md"
    p.write_text(md, encoding="utf-8")
    return bd


def rules(findings) -> set[str]:
    return {f.rule for f in findings}


def main() -> int:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    root.mkdir(parents=True)

    # 旧批次（原话在它的 inbox 里）与新批次（引用旧批次原文）
    make_batch(root, "OLD-SHELL", PROMPT, "", "")
    bd = make_batch(root, "NEW-BATCH", None, PROMPT,
                    "> 来源：OLD-SHELL/_prompts_inbox.jsonl")
    text = (bd / "01_需求原文.md").read_text(encoding="utf-8")

    # 1. 跨批次来源命中 → 不应报 req.verbatim_sha
    demand.set_check_context(bd)
    got = rules(demand.check_req(text, root))
    record("跨批次来源豁免 verbatim_sha", "req.verbatim_sha" not in got, f"规则={sorted(got)}")

    # 2. 无来源标注（且本批 inbox 只有别的原话）→ 应报（负对照）
    own = {"text": "另一段无关的原话", "sha256": "y"}
    (bd / "_prompts_inbox.jsonl").write_text(
        json.dumps(own, ensure_ascii=False) + "\n", encoding="utf-8")
    demand.set_check_context(bd)
    text_no_src = text.replace("> 来源：OLD-SHELL/_prompts_inbox.jsonl", "")
    got = rules(demand.check_req(text_no_src, root))
    record("无来源标注仍报 verbatim_sha", "req.verbatim_sha" in got, f"规则={sorted(got)}")

    # 3. 原文被改写 → 应报（负对照）
    demand.set_check_context(bd)
    text_rewritten = text.replace(PROMPT, "把记忆系统弄得更好一点")
    got = rules(demand.check_req(text_rewritten, root))
    record("原文改写仍报 verbatim_sha", "req.verbatim_sha" in got, f"规则={sorted(got)}")

    # 4. abandon：缺 --reason → rc=2
    run(["init", "SHELL2", "--root", str(root), "--title", "空壳"])
    rc, _ = run(["abandon", "SHELL2", "--root", str(root)])
    record("abandon 缺 reason rc=2", rc == 2, f"rc={rc}")

    # 5. abandon 成功后 check 跳过、status 标注、_abandoned.md 落盘
    rc, out = run(["abandon", "OLD-SHELL", "--root", str(root), "--reason", "夹具：空壳被取代"])
    marker = root / "_demands" / "OLD-SHELL" / "_abandoned.md"
    ok = rc == 0 and marker.is_file() and "夹具：空壳被取代" in marker.read_text(encoding="utf-8")
    record("abandon 落 _abandoned.md", ok, f"rc={rc}，exists={marker.is_file()}")

    run(["init", "SHELL3", "--root", str(root), "--title", "空壳3"])
    run(["abandon", "SHELL3", "--root", str(root), "--reason", "夹具：跳过门禁"])
    rc, out = run(["check", "SHELL3", "--root", str(root), "--strict"])
    no_report = not (root / "_demands" / "SHELL3" / "_gate_report.json").is_file()
    record("废弃批次 check rc=0 且跳过", rc == 0 and "已废弃" in out and no_report,
           f"rc={rc}，含已废弃={'已废弃' in out}，无报告={no_report}")

    rc, out = run(["status", "--root", str(root)])
    record("status 显示已废弃", "已废弃" in out and "OLD-SHELL" in out,
           f"rc={rc}")

    demand.set_check_context(None)
    passed = sum(1 for x in RESULTS if x)
    print(f"\n结果：{passed}/{len(RESULTS)} 断言通过")
    if "--keep" not in sys.argv:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
