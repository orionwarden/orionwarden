#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""首次价值点演示：从一段口语需求走到完整复述卡片，不代签。

用法:
  python scripts/quickstart.py --demo
  python scripts/quickstart.py --demo --keep      # 保留临时批次目录供查看

流程: init → 填示例 01/01.5 → decode → restate → 打印“请用户回复确认”。
红线: 不调用 confirm、不写 _confirmation.json；真实确认必须由用户在会话里回复。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import shutil
import sys
import tempfile
import time
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))
import demand  # noqa: E402

BATCH = "QUICKSTART-DEMO"
SAMPLE_REQUEST = (
    "把客户名单去重，重复的手机号保留最新一条，顺便按地区分表，输出 Excel；"
    "每天跑批前用，别动原来的文件，快一点。"
)

SAMPLE_01 = f"""# 01 需求原文（{BATCH}）

## 需求原文

```text
{SAMPLE_REQUEST}
```

## 背景口径

quickstart 示例：故意保留了省略、指代、黑话、隐含约束和模糊量词。

## 验收标准

1. 重复手机号只保留最新一条。
2. 每个地区一个 sheet，空地区进“未分类”。
3. 源文件运行前后 sha 一致。
"""

SAMPLE_015 = f"""# 01.5 需求对标（{BATCH}）

## 0. 澄清扫描（9 类，仅列非 Clear 项）

| 类别 | 状态 | 说明 |
|---|---|---|
| 功能范围与行为 | Partial | “最新一条”按哪列时间算 |
| 完成信号 | Partial | Excel 文件名/列名未定 |

## 术语与效果参照

| 词 | 搜到的权威解释 + 来源 | 效果规格（量化） | 用户确认 |
|---|---|---|---|
| Excel | 表格文件格式（示例） | 生成 1 个 .xlsx | 待确认 |

## 0.1 中文口语解码（先翻译，再复述）

| 原话片段 | 类型 | 字面意思 | 推断的真实意图 | 精准化表述（可验收） | 依据/置信度 | 处理 |
|---|---|---|---|---|---|---|
| 顺便按地区分表 | 隐含约束 | 顺带做 | 分表是交付的一部分，不是可选附加 | 生成按地区命名的 sheet，空地区进“未分类” | 原话“顺便”；中 | 写入 R2 |
| 每天跑批前用 | 黑话 | 每天批量任务前使用 | 要可重复运行，且不破坏当天数据 | 同一输入重复运行结果一致；输出名带日期 | 行业惯例；中 | 写入 R3 |
| 别动原来的文件 | 指代 | 原来的文件 | 源文件只能读，不能覆盖/删除 | 源文件 sha 运行前后不变 | 原话；高 | 写入 R3 |
| 快一点 | 模糊量词 | 速度要快 | 没给阈值，不能假装知道 | 先按 10 万行 ≤60 秒；超过报告实际耗时 | 推断；低 | [待澄清: R3 | “快一点”是否有秒数/行数目标 | 默认 60 秒] |

## 0.2 需求原子表（R1..Rn）

| ID | 精准需求（谁/场景/动作/对象/产出） | 来源 | 验收判据 | 状态 | 执行语义（模型会怎么做） |
|---|---|---|---|---|---|
| R1 | 对客户名单按手机号去重，只保留最新一条，输出 Excel | 01 原文 | 重复手机号行数=0；保留行时间最新 | 已确认 | 读源表→按手机号分组→按时间取最大→写新 xlsx |
| R2 | 按地区分表；地区为空的行进“未分类” | 解码表第 1 行 | sheet 名=地区集合+未分类；行数总和=去重后总行数 | 假设 | 生成 sheet 名→按地区写行→补未分类 |
| R3 | 可重复运行且不修改源文件；10 万行内 ≤60 秒 | 解码表第 2/3/4 行 | 源文件 sha 一致；二次运行输出一致；耗时 ≤60s | 假设 | 只读源文件→写带日期新文件→打印耗时 |

## 0.3 模型可执行性自检

| 原子ID | 如果让我执行，我会怎么做 | 还不确定/需要定义的词 | 结论 |
|---|---|---|---|
| R1 | 读源表，按手机号分组取时间最大行，写 out.xlsx | 无 | 可执行 |
| R2 | 按地区列拆 sheet，空值写“未分类”，核对行数总和 | 无 | 可执行 |
| R3 | 先算源文件 sha，运行后复算；重复跑两次比对；打印 elapsed_s | “快一点”目标 | 需定义（已写 [待澄清]） |

## 1. 我理解你要什么

把客户名单按手机号去重，保留最新一条，按地区分表输出 Excel；每天跑批前可重复使用，不动源文件，速度要快。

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


def _quiet_init(root: Path) -> int:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return demand.main(["init", BATCH, "--root", str(root)])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="orionwarden 首次价值点演示（不代签）")
    ap.add_argument("--demo", action="store_true", help="运行示例（默认动作）")
    ap.add_argument("--cleanup", action="store_true", help="结束后删除临时目录（默认保留，便于用户确认）")
    ap.add_argument("--time-file", default=str(TOOL / "_sandbox" / "quickstart_time.txt"),
                    help="耗时记录写到哪（默认 _sandbox/quickstart_time.txt）")
    args = ap.parse_args(argv)

    started = time.perf_counter()
    tmp = Path(tempfile.mkdtemp(prefix="orion-quickstart-"))
    try:
        rc = _quiet_init(tmp)
        if rc != 0:
            print(f"quickstart 失败：init rc={rc}", file=sys.stderr)
            return rc
        bd = tmp / "_demands" / BATCH
        (bd / "01_需求原文.md").write_text(SAMPLE_01, encoding="utf-8")
        (bd / "01.5_需求对标.md").write_text(SAMPLE_015, encoding="utf-8")

        print("== 第一步：从口语里找坑 ==")
        rc = demand.main(["decode", BATCH, "--root", str(tmp), "--limit", "10"])
        if rc != 0:
            return rc

        print("\n== 第二步：完整复述（把这一屏贴给用户） ==")
        rc = demand.main(["restate", BATCH, "--root", str(tmp)])
        if rc != 0:
            return rc

        # 第三步（LF-BORROW-001 R1）：真实脚本写报告 → 演示审批等待 → 产物。
        # 零阻塞：只演示「等待审批」状态，不真的等输入、不代签。
        print("\n== 第三步：脚本写报告 → 等待审批 → 产物 ==")
        import hashlib
        report = bd / "demo_report.md"
        report.write_text(
            "# demo 报告（脚本生成）\n\n"
            "- 去重规则：手机号分组保留最新一条\n"
            "- 分表：按地区，空地区进未分类\n"
            "- 源文件只读，sha 前后一致\n", encoding="utf-8")
        digest = hashlib.sha256(report.read_bytes()).hexdigest()
        print(f"脚本已写报告：{report}")
        print(f"artifact_sha256={digest}")
        print("状态：等待审批（演示）——真实流程在此停下等用户回复「确认」，不自动放行")

        elapsed = round(time.perf_counter() - started, 2)
        tf = Path(args.time_file)
        tf.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        tf.write_text(f"ts={stamp}\nelapsed_s={elapsed}\nmode=demo\n", encoding="utf-8")
        print(f"\nelapsed_s={elapsed}")
        print(f"time_file={tf}")
        print(f"NEXT=请用户回复「确认」；然后跑 python demand.py confirm {BATCH} --root {tmp}")
        print("NOTE=quickstart 不代签；用户不回复就不 confirm。")
        print(f"restatement_written={(bd / '_restatement.md').is_file()}")
        print(f"confirmation_written={(bd / '_confirmation.json').is_file()}")
        print(f"batch_dir={bd}")
        return 0
    finally:
        if args.cleanup:
            shutil.rmtree(tmp, ignore_errors=True)
            print(f"cleanup_tmp={tmp}")
        else:
            print(f"kept_tmp={tmp}（确认完成后可手工删除，或加 --cleanup）")


if __name__ == "__main__":
    raise SystemExit(main())
