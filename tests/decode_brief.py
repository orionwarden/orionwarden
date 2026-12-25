# -*- coding: utf-8 -*-
"""decode_v1 + 简报卡片回归：口语候选 / 三表门禁 / 完整复述 / 卡片指纹 / quickstart。

用法: python tests/decode_brief.py [--keep]
退出码 0 = 全部断言通过；沙箱在 _sandbox/decode_brief，不碰真实批次。
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SANDBOX = TOOL / "_sandbox" / "decode_brief"
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "hooks"))
import demand  # noqa: E402
import orionwarden_hook as hook  # noqa: E402

RESULTS: list[dict] = []
NEW_RULES = {"db.decode", "db.cjk_scan", "db.cjk_scan_partial", "db.atoms", "db.model_ready"}


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = demand.main(argv)
    return rc, out.getvalue(), err.getvalue()


def hcall(root: Path, event: str, payload: dict) -> tuple[int, str, str]:
    norm = hook.normalize(payload, event)
    norm["cwd"] = str(root)
    return hook.handle(event, norm, str(root), root)


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


SAMPLE_01 = """# 01 需求原文（{batch}）

## 需求原文

```text
把客户名单去重，重复的手机号保留最新一条，顺便按地区分表，输出 Excel；每天跑批前用，别动原来的文件，快一点。
```

## 背景口径

演示用口语需求。

## 验收标准

1. 生成 Excel。
2. 重复手机号只保留最新一条。
"""

D015 = """# 01.5 需求对标（{batch}）

## 0. 澄清扫描（9 类，仅列非 Clear 项）

| 类别 | 状态 | 说明 |
|---|---|---|
| 功能范围与行为 | Partial | “最新”按哪列时间算 |

## 0.1 中文口语解码（先翻译，再复述）

| 原话片段 | 类型 | 字面意思 | 推断的真实意图 | 精准化表述（可验收） | 依据/置信度 | 处理 |
|---|---|---|---|---|---|---|
| 顺便按地区分表 | 隐含约束 | 顺带做 | 分表是交付的一部分 | 每个地区一个 sheet，空地区进未分类 | 原话“顺便”；中 | 写入 R2 |
| 每天跑批前用 | 黑话 | 每天批量任务前使用 | 要可重复运行 | 同一输入重复运行结果一致 | 行业惯例；中 | 写入 R3 |
| 别动原来的文件 | 指代 | 原来的文件 | 源文件只能读 | 源文件 sha 前后不变 | 原话；高 | 写入 R3 |
| 快一点 | 模糊量词 | 速度要快 | 没给阈值 | 默认 10 万行 ≤60 秒 | 推断；低 | [待澄清: R3 | “快一点”目标 | 默认 60 秒] |

## 0.2 需求原子表（R1..Rn）

| ID | 精准需求（谁/场景/动作/对象/产出） | 来源 | 验收判据 | 状态 | 执行语义（模型会怎么做） |
|---|---|---|---|---|---|
| R1 | 按手机号去重，保留最新一条，输出 Excel | 01 原文 | 重复手机号行数=0 | 已确认 | 读源表→分组→取最新→写 xlsx |
| R2 | 按地区分表，空地区进未分类 | 解码表第 1 行 | sheet 名与行数正确 | 假设 | 按地区拆 sheet→补未分类 |
| R3 | 可重复运行且不改源文件；10 万行 ≤60 秒 | 解码表第 2/3/4 行 | 源 sha 一致；二次输出一致 | 假设 | 只读源→写新文件→打印耗时 |

## 0.3 模型可执行性自检

| 原子ID | 如果让我执行，我会怎么做 | 还不确定/需要定义的词 | 结论 |
|---|---|---|---|
| R1 | 读源表，按手机号分组取时间最大行，写 out.xlsx | 无 | 可执行 |
| R2 | 按地区拆 sheet，空值写未分类，核对行数 | 无 | 可执行 |
| R3 | 先算源 sha，运行后复算；重复跑两次比对 | “快一点”目标 | 需定义（已写 [待澄清]） |

## 1. 我理解你要什么

第一部分：按手机号去重、保留最新一条、按地区分表输出 Excel。
第二段：每天跑批前可重复使用，不动源文件，速度要快。

## 2. 我理解你不想要什么

不覆盖源文件；不把不同地区混在一个表里；不为了快而丢数据。

## 3. 验收标准

1. 重复手机号只保留最新一条。
2. 每个地区一个 sheet，空地区进“未分类”。
3. 源文件运行前后 sha 一致。
4. 10 万行内耗时 ≤60 秒。

## 4. 疑点与我倾向的处理

- “最新”按哪列时间：默认按“更新时间”列；没有该列则询问。
- “快一点”：默认 10 万行 ≤60 秒，超过报告实际耗时。
"""

D015_BAD = """# 01.5 需求对标（{batch}）

## 1. 我理解你要什么

把客户名单去重，按地区分表。

## 2. 我理解你不想要什么

不动源文件。

## 3. 验收标准

1. 重复手机号行数=0。

## 4. 疑点与我倾向的处理

无未决疑点。
"""

D02 = """# 02 大纲与框架（{batch}）

交付形态: CLI

## 子项与判定方法

| 子项 | 判定方法 | 失败特征 | 依赖 |
|---|---|---|---|
| S1 生成卡片 | `python -c "print(1)"` | rc≠0 | 无 |
| S2 校验卡片 | `python -c "print(2)"` | rc≠0 | S1 |

## 模块划分

| 模块 | 职责 | 产物 | 对应子项 |
|---|---|---|---|
| M1 生成 | 产出卡片 | card.md | S1 |
| M2 校验 | 校验卡片 | rc=0 | S2 |

## 文件/目录结构

```text
build.py
check.py
out.txt
```

## 接口与数据流

| 接口/数据 | 从 | 到 | 格式或契约 |
|---|---|---|---|
| out.txt | build.py | check.py | UTF-8 |

## 执行顺序

1. S1 生成
2. S2 校验

## 模块验收

| 模块 | 验收判据 | 证据/命令 |
|---|---|---|
| M1 生成 | 文件存在 | `python build.py` |
| M2 校验 | rc=0 | `python check.py` |

## 失败与止损

- 生成失败 → 停手，修到 rc=0。

## 工具与命令计划

| 工具/命令 | 用途 | 所属模块 | 已告知用户 |
|---|---|---|---|
| python build.py | 生成 | M1 | 是 |
| python check.py | 校验 | M2 | 是 |
"""

D04 = """# 04 外部先例（{batch}）

## 调研计划

| 问题 | 为什么查 | 来源/工具 | 预计条数 | 状态 |
|---|---|---|---|---|
| 有没有现成做法 | 避免重复造轮子 | 本地文档 | 1 | 已查 |

> 核验口径：未联网，按本地文档。

### S1 本地文档

- 来源/URL: README.md
- 原文要点: 已有门禁结构。
- 适配性: 采用。
- 核验状态: 本会话实读

## 对本项目的综合判断

沿用现有结构。
"""

D05 = """# 05 方案与预验证（{batch}）

## 候选方案对比

| 方案 | 核心思路 | 预期效果 | 成本/风险 | 判定 | 理由 |
|---|---|---|---|---|---|
| A 自研 | 写两步脚本 | 可控 | 低 | 选 | 因为最简单且能逐步验收 |
| B 框架 | 装现成框架 | 功能多 | 高 | 否 | 因为过重，本任务用不上 |

## 方案

A：两个小脚本。

## 被否方案

- B：框架过重。

## 风险等级

- 等级: 低

## 影响面

仅沙箱。

## 回滚

```bash
rm -f out.txt
```

## 预测-实测对照表

| 动作 | 预期可观测结果 | 验证命令 | 预期输出特征 | 实测结果 | 偏差判定 |
|---|---|---|---|---|---|
| S1 | out.txt 存在 | `python build.py` | 含 OK | 待执行 | 待执行 |
| S2 | rc=0 | `python check.py` | rc=0 | 待执行 | 待执行 |

## 临时路径处置声明

| 序号 | 产生位置 | 路径 | 处置方式 | 验证证据 | 备注 |
|---|---|---|---|---|---|

## 回写记录（销账时逐项核对）
"""


def setup_batch(root: Path, batch: str, d015: str, full: bool = False) -> Path:
    rc, _, err = run(["init", batch, "--root", str(root)])
    if rc != 0:
        raise RuntimeError(f"init failed: {err}")
    bd = root / "_demands" / batch
    write(bd / "01_需求原文.md", SAMPLE_01.format(batch=batch))
    write(bd / "01.5_需求对标.md", d015.format(batch=batch))
    if full:
        write(bd / "02_拆解.md", D02.format(batch=batch))
        write(bd / "04_外部先例.md", D04.format(batch=batch))
        write(bd / "05_方案与预验证.md", D05.format(batch=batch))
    return bd


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    (root / "_demands").mkdir(parents=True)

    # 1) 新批次自动带 decode_v1；旧批次（无 features）不追溯
    bd = setup_batch(root, "GOOD", D015)
    meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
    record("init 带 features=decode_v1+experience_v1",
           meta.get("features") == ["decode_v1", "experience_v1"], str(meta.get("features")))

    # 2) decode 候选 ≥4 类
    rc, out, err = run(["decode", "GOOD", "--root", str(root), "--limit", "10"])
    types = [ln for ln in out.splitlines() if ln.startswith("types=")]
    count = [ln for ln in out.splitlines() if ln.startswith("candidate_count=")]
    record("decode 列出 ≥4 类口语候选",
           rc == 0 and count and int(count[0].split("=")[1]) >= 4
           and types and len(types[0].split("=")[1].split(",")) >= 4,
           f"rc={rc}, {count[0] if count else '?'}, {types[0] if types else '?'}")

    # 3) 新批次缺三表 → 新规则红
    bd_bad = setup_batch(root, "BAD", D015_BAD)
    fails = set(demand.quick_gate_fails("01.5", bd_bad, root))
    record("缺解码/原子/自检 → db.decode/db.atoms/db.model_ready",
           {"db.decode", "db.atoms", "db.model_ready"} <= fails, str(sorted(fails & NEW_RULES)))

    # 4) 完整三表 → 新规则不红
    fails_good = set(demand.quick_gate_fails("01.5", bd, root))
    record("完整三表 → 新规则全过", not (fails_good & NEW_RULES), str(sorted(fails_good & NEW_RULES)))

    # 5) 旧批次不触发新规则
    meta_path = bd_bad / "_batch.json"
    m = json.loads(meta_path.read_text(encoding="utf-8"))
    m.pop("features", None)
    write(meta_path, json.dumps(m, ensure_ascii=False, indent=2) + "\n")
    old_fails = set(demand.quick_gate_fails("01.5", bd_bad, root))
    record("旧批次不触发新规则", not (old_fails & NEW_RULES), str(sorted(old_fails & NEW_RULES)))

    # 6) restate 完整输出 + 激活批次
    rc, out, err = run(["restate", "GOOD", "--root", str(root)])
    record("restate 输出完整四维（不再只取第一行）",
           rc == 0 and "第二段" in out and "### 1. 我理解你要什么" in out,
           f"rc={rc}, chars={len(out)}")
    record("restate 输出解码/原子/自检摘要",
           all(k in out for k in ("中文口语解码", "需求原子", "模型可执行性")), "")
    active = (root / ".orionwarden" / "active").read_text(encoding="utf-8").strip() if (root / ".orionwarden" / "active").is_file() else ""
    record("restate 后 active=本批次", active == "GOOD", f"active={active}")

    # 7) 签核（钩子模拟用户原话）→ brief 卡片
    rc, _, err = run(["confirm", "GOOD", "--root", str(root)])
    record("confirm 前无原话 → 拒绝", rc == 2 and "没有用户" in err, f"rc={rc}")
    hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": "确认", "session_id": "sess_test"})
    rc, _, err = run(["confirm", "GOOD", "--root", str(root), "--name", "测试"])
    record("钩子原话 confirm 成功", rc == 0 and (bd / "_confirmation.json").is_file(), f"rc={rc}")

    # 8) brief 卡片 + 指纹
    bd_full = setup_batch(root, "FULL", D015, full=True)
    run(["restate", "FULL", "--root", str(root)])
    hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": "确认", "session_id": "sess_full"})
    rc, _, _ = run(["confirm", "FULL", "--root", str(root), "--name", "测试"])
    rc, out, err = run(["brief", "FULL", "--root", str(root)])
    card = bd_full / "_brief_card.md"
    event = json.loads((bd_full / "_brief_event.json").read_text(encoding="utf-8")) if (bd_full / "_brief_event.json").is_file() else {}
    headings = [ln for ln in (card.read_text(encoding="utf-8") if card.is_file() else "").splitlines() if ln.startswith("## ")]
    record("brief 生成 5 段用户卡片",
           rc == 0 and card.is_file() and len(headings) == 5,
           f"rc={rc}, headings={len(headings)}")
    record("卡片 sha 与事件一致",
           bool(event.get("card_sha256")) and event.get("card_sha256") == hashlib.sha256(card.read_bytes()).hexdigest(),
           str(event.get("card_sha256"))[:12])

    # 9) use 校验卡片：完整→放行；改/删→拒绝
    rc, _, err = run(["use", "FULL", "--root", str(root)])
    record("卡片完整 use 放行", rc == 0, f"rc={rc}")
    write(card, card.read_text(encoding="utf-8") + "\n篡改\n")
    rc, _, err = run(["use", "FULL", "--root", str(root)])
    record("卡片被改 use 拒绝", rc == 2 and "指纹" in err, f"rc={rc}, err={err[:50]}")
    card.unlink()
    rc, _, err = run(["use", "FULL", "--root", str(root)])
    record("卡片被删 use 拒绝", rc == 2 and "不存在" in err, f"rc={rc}, err={err[:50]}")

    # 10) quickstart 跑到 restate，不代签
    proc = subprocess.run([sys.executable, "-X", "utf8", str(TOOL / "scripts" / "quickstart.py"), "--demo", "--cleanup"],
                          cwd=str(TOOL), capture_output=True, text=True, env=dict(os.environ))
    record("quickstart 跑通并打印耗时",
           proc.returncode == 0 and "elapsed_s=" in proc.stdout and "NEXT=" in proc.stdout,
           f"rc={proc.returncode}")
    record("quickstart 不代签",
           "restatement_written=True" in proc.stdout and "confirmation_written=False" in proc.stdout,
           "restatement/confirmation 标志")

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    (TOOL / "tests" / "_decode_brief_result.json").write_text(
        json.dumps({"passed": passed, "total": total, "results": RESULTS}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    if not keep:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    else:
        print(f"沙箱保留：{SANDBOX}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
