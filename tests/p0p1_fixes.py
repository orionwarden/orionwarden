# -*- coding: utf-8 -*-
"""P0/P1 修复验收夹具：阶段锁 / 02 大纲 / 对话签核 / 04 调研计划 / 05 方案对比 / 钩子上下文。

用法: python tests/p0p1_fixes.py [--keep]
退出码 0 = 全部断言通过。所有操作在 _sandbox/p0p1 内，不碰真实批次。
"""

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
SANDBOX = TOOL / "_sandbox" / "p0p1"
# 全局注册表隔离：测试不得读写真实的 ~/.orionwarden
os.environ["ORIONWARDEN_STATE_DIR"] = str(SANDBOX / "state")
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "hooks"))
import demand  # noqa: E402
import orionwarden_hook as hook  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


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


D015 = """# 01.5 需求对标（E2E-1）

## 0.1 中文口语解码（先翻译，再复述）

| 原话片段 | 类型 | 字面意思 | 推断的真实意图 | 精准化表述（可验收） | 依据/置信度 | 处理 |
|---|---|---|---|---|---|---|
| 不写生产目录 | 隐含约束 | 不写生产 | 所有写入限制在沙箱 | 所有文件都写 sandbox 路径 | 原文；高 | 写入 R3 |
| 未命中其他口语坑位 | 无 | 01 原文已是具体需求 | 按 build/check 两步执行 | 生成 out.txt 并校验 rc=0 | 原文；高 | 写入 R1-R3 |

## 0.2 需求原子表（R1..Rn）

| ID | 精准需求（谁/场景/动作/对象/产出） | 来源 | 验收判据 | 状态 | 执行语义（模型会怎么做） |
|---|---|---|---|---|---|
| R1 | 生成 out.txt 且内容含 OK | 01 原文 | out.txt 存在且含 OK | 已确认 | 写 build.py 并运行 |
| R2 | check.py 校验返回 rc=0 | 01 原文 | rc=0 | 已确认 | 写 check.py 并运行 |
| R3 | 不写生产目录 | 01 原文 | 所有写入都在沙箱 | 已确认 | 只写 sandbox 路径 |

## 0.3 模型可执行性自检

| 原子ID | 如果让我执行，我会怎么做 | 还不确定/需要定义的词 | 结论 |
|---|---|---|---|
| R1 | 在沙箱写 build.py，运行生成 out.txt | 无 | 可执行 |
| R2 | 在沙箱写 check.py，运行返回 rc=0 | 无 | 可执行 |
| R3 | 所有路径限制在 sandbox | 无 | 可执行 |

## 1. 我理解你要什么

做一个可验收的示例任务：生成 out.txt 并校验内容。

## 2. 我理解你不想要什么

不写生产目录，不装新依赖。

## 3. 验收标准

- 运行 `python build.py` 后 out.txt 存在且含 OK。
- 运行 `python check.py` 返回 rc=0。

## 4. 疑点与我倾向的处理

无未决疑点；按最小可验证方案做。

## 签核区
"""

D02 = """# 02 大纲与框架（E2E-1）

交付形态: CLI

## 子项与判定方法

| 子项 | 判定方法 | 失败特征 | 依赖 |
|---|---|---|---|
| S1 生成文件 | `python build.py` 生成 out.txt | 无 out.txt | 无 |
| S2 校验内容 | `python check.py` rc=0 | rc≠0 | S1 |

## 模块划分

| 模块 | 职责 | 产物 | 对应子项 |
|---|---|---|---|
| M1 构建 | 生成 out.txt | out.txt | S1 |
| M2 校验 | 校验 OK | rc=0 | S2 |

## 文件/目录结构

```text
build.py
check.py
out.txt
```

## 接口与数据流

| 接口/数据 | 从 | 到 | 格式或契约 |
|---|---|---|---|
| out.txt | build.py | check.py | UTF-8 文本 |

## 执行顺序

1. S1 生成文件
2. S2 校验内容

## 模块验收

| 模块 | 验收判据 | 证据/命令 |
|---|---|---|
| M1 构建 | out.txt 存在且含 OK | `python build.py` |
| M2 校验 | rc=0 | `python check.py` |

## 失败与止损

- 无 out.txt → 停，先修 build.py。

## 工具与命令计划

| 工具/命令 | 用途 | 所属模块 | 已告知用户 |
|---|---|---|---|
| python build.py | 生成文件 | M1 | 是 |
| python check.py | 校验 | M2 | 是 |
"""

D04 = """# 04 外部先例（E2E-1）

## 调研计划

| 问题 | 为什么查 | 来源/工具 | 预计条数 | 状态 |
|---|---|---|---|---|
| 有没有现成工具 | 避免重复造轮子 | WebSearch | 3 | 已查 |

> 核验口径：未联网，按文档使用。

### S1 现成工具

- 来源/URL: https://example.com/tool
- 原文要点: 该工具提供 build/check 两步。
- 适配性: 部分采用（本任务只要两步脚本）
- 核验状态: 未联网（按文档使用）

## 对本项目的综合判断

两步脚本比引框架更轻，先用自研。
"""

D05 = """# 05 方案与预验证（E2E-1）

## 候选方案对比

| 方案 | 核心思路 | 预期效果 | 成本/风险 | 判定 | 理由 |
|---|---|---|---|---|---|
| A 自研两步脚本 | 写 build.py/check.py | 可控可验证 | 低 | 选 | 因为最简单，且能逐步验收 |
| B 引大框架 | 安装现成框架 | 功能多 | 高 | 否 | 因为过重，本任务用不上 |

## 方案

A：两个小脚本，先 build 再 check。

## 被否方案

- B：框架过重，学习成本大于收益。

## 风险等级

- 等级: 低

## 影响面

仅临时沙箱目录。

## 回滚

```bash
rm -f out.txt
```

## 预测-实测对照表

| 动作 | 预期可观测结果 | 验证命令 | 预期输出特征 | 实测结果 | 偏差判定 |
|---|---|---|---|---|---|
| S1 生成文件 | out.txt 存在 | `python build.py` | 含 OK | 待执行 | 待执行 |
| S2 校验 | rc=0 | `python check.py` | rc=0 | 待执行 | 待执行 |

## 效果自检表

| 指标 | 参照值 | 实现值 | 差距 | 处置 |
|---|---|---|---|---|
| 可验收 | 两步 rc=0 | 待执行 | 待执行 | 执行后回填 |

## 临时路径处置声明

| 序号 | 产生位置 | 路径 | 处置方式 | 验证证据 | 备注 |
|---|---|---|---|---|---|

## 回写记录（销账时逐项核对）
"""


D00 = """# 00 阅读核销（E2E-1）

改动类型: 执行

## 清单（文件@行号 :: 规则要点）

- 必读: README.md @L3 :: 示例任务规则

## 我要做什么

生成 out.txt 并校验内容。

## 我不做什么（边界）

不写生产目录。
"""

D01 = """# 01 需求原文（E2E-1）

## 需求原文

```text
做一个示例任务，生成 out.txt 并校验，不写生产目录。
```

## 背景口径

这是流程验收用的最小批，只验证 build/check 两步。

## 验收标准

- `python build.py` 生成 out.txt；`python check.py` 返回 rc=0。
"""

D03 = """# 03 定位证据（E2E-1）

## 断言

- [E1] build.py 能生成 out.txt
- [E2] check.py 返回 rc=0

## 证据块

[E1]
命令：python build.py
输出：rc=0，out.txt 102 bytes

[E2]
命令：python check.py
输出：rc=0，OK

## 锁态

无锁态；只在沙箱目录执行。
"""

D06 = """# 06 验收与销账（E2E-1）

| # | 验收项 | 预测行 | 判据 | 实测 | 结论 |
|---|---|---|---|---|---|
| 1 | 生成 out.txt | 行1 | 文件存在 | out.txt 102 bytes，rc=0 | 通过 |
| 2 | 校验内容 | 行2 | rc=0 | rc=0，输出 OK | 通过 |

## 偏差记录

无。

## 回写（四方）

- `README.md`（E2E-1 验收通过）

## 人工验收项

无

## 回滚

```bash
rm -f out.txt
```

## 有效期

本批有效。
"""

D07 = """# 07 经验回流（E2E-1）

## 本批教训

- 现象：执行前没列大纲，导致反复返工。 | 根因：流程只靠自觉，没有硬拦。 | 修正：`demand.py brief`。 | 归属：board=02

## 可复用先例

无

## 反例

- 先写代码后补大纲 → 阶段锁直接拒绝。

## 下批承诺

- EX-20261124-01：下批 00 引用本批经验。
"""


def setup() -> Path:
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    root = SANDBOX / "proj"
    (root / "_demands").mkdir(parents=True)
    rc, _, _ = run(["init", "E2E-1", "--root", str(root), "--title", "P0P1 验收"])
    if rc != 0:
        raise RuntimeError("init 失败")
    return root


def main() -> int:
    keep = "--keep" in sys.argv[1:]
    root = setup()
    bd = root / "_demands" / "E2E-1"

    # 1. schema v2 + 9 板
    meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
    record("init 生成 schema v3 + 9 板", meta.get("schema") == 3 and len(meta.get("boards", [])) == 9,
           f"schema={meta.get('schema')}，boards={len(meta.get('boards', []))}")

    # 2. use 拒绝未签核；--prep 可激活
    rc, _, err = run(["use", "E2E-1", "--root", str(root)])
    record("use 拒绝未签核", rc == 2 and "未签核" in err, f"rc={rc}")
    rc, _, _ = run(["use", "E2E-1", "--root", str(root), "--prep"])
    record("use --prep 激活准备模式", rc == 0, f"rc={rc}")

    # 3. 未签核写项目代码 → 阶段锁硬拦；写批次文档放行
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": str(root / "build.py")}})
    record("未签核写项目代码 → 阶段锁", rc == 2 and "阶段锁" in err, f"rc={rc}，err={err[:40]}")
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": "python build.py"}})
    record("未签核执行命令 → 阶段锁", rc == 2 and "阶段锁" in err, f"rc={rc}")
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": str(bd / "01.5_需求对标.md")}})
    record("未签核写 01.5 放行（允许补文档）", rc == 0 and not err, f"rc={rc}")

    # 4. 复述 / 确认 证据链
    write(bd / "01.5_需求对标.md", D015)
    rc, _, _ = run(["restate", "E2E-1", "--root", str(root)])
    record("restate 生成复述证据", rc == 0 and (bd / "_restate_event.json").is_file(), f"rc={rc}")
    rc, _, err = run(["confirm", "E2E-1", "--root", str(root), "--name", "Roger"])
    record("confirm 拒绝无用户原话", rc == 2 and "确认" in err, f"rc={rc}")

    # 4a. 否定 / 疑问 / 犹豫 / 讨论式原话不得落签核（评估 2026-11-24 实测反例）
    for bad in ["不确认，改一下", "不同意，这里不对", "不可以，重来", "没确认",
                "尚未确认", "我确认一下", "确认吗？", "不 OK", "先别按你说的做",
                "确认的问题要修复",
                "首先确认的问题，你得修复。然后 orion 应该是全局，并不是单一的项目"]:
        hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": bad})
        rc, _, _ = run(["confirm", "E2E-1", "--root", str(root), "--name", "Roger"])
        record(f"否定/疑问不落签核：{bad[:12]}", rc == 2, f"rc={rc}")

    # 4a2. 二轮评估反例：保留意见 / 追加内容 / 口语否定 / 正例
    for bad in ["确认，但有个问题", "确认，但请先别动手", "确认个屁",
                "我确认这个需求，另外补充一条边界"]:
        record(f"确认过滤拒绝：{bad[:12]}", not demand._is_confirmation(bad), "reject")
    for good in ["确认", "确认：Roger", "好的，确认", "可以，就按你说的", "确认，请开始"]:
        record(f"确认正例接受：{good}", demand._is_confirmation(good), "accept")

    rc, _, _ = hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": "确认：Roger"})
    rc, _, err = run(["confirm", "E2E-1", "--root", str(root), "--name", "Roger"])
    text015 = (bd / "01.5_需求对标.md").read_text(encoding="utf-8")
    conf = json.loads((bd / "_confirmation.json").read_text(encoding="utf-8")) if (bd / "_confirmation.json").is_file() else {}
    record("confirm 落签核 + 证据链", rc == 0 and "确认：Roger" in text015
           and conf.get("prompt_sha256") and conf.get("restate_sha256"), f"rc={rc}，name={conf.get('name')}")
    hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": "不确认，再改一下"})
    rc, _, _ = run(["confirm", "E2E-1", "--root", str(root), "--name", "Roger"])
    conf = json.loads((bd / "_confirmation.json").read_text(encoding="utf-8")) if (bd / "_confirmation.json").is_file() else {}
    record("后置否定句不覆盖已确认原话", rc == 0 and conf.get("prompt_text") == "确认：Roger",
           f"rc={rc}，pick={str(conf.get('prompt_text'))[:20]}")
    fails = demand.quick_gate_fails("01.5", bd, root)
    record("01.5 门禁：签核证据通过", "db.confirm_evidence" not in fails and "db.signature" not in fails,
           f"fails={fails}")
    tampered = text015.replace("确认：Roger", "确认：攻击者")
    write(bd / "01.5_需求对标.md", tampered)
    fails = demand.quick_gate_fails("01.5", bd, root)
    record("签核行被篡改 → db.confirm_evidence", "db.confirm_evidence" in fails, f"fails={fails}")
    write(bd / "01.5_需求对标.md", text015)
    # 4a2. 签核记录完整性：confirmation 正文与 sha 不一致 / inbox 正文与 sha 不一致
    conf_path = bd / "_confirmation.json"
    conf_orig = conf_path.read_text(encoding="utf-8") if conf_path.is_file() else ""
    if conf_orig:
        conf_obj = json.loads(conf_orig)
        conf_obj["prompt_text"] = "不确认"
        conf_path.write_text(json.dumps(conf_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        fails = demand.quick_gate_fails("01.5", bd, root)
        record("confirmation 正文与 sha 不一致 → db.confirm_integrity",
               "db.confirm_integrity" in fails, f"fails={fails}")
        conf_path.write_text(conf_orig, encoding="utf-8")
    box_path = bd / "_prompts_inbox.jsonl"
    box_orig = box_path.read_text(encoding="utf-8") if box_path.is_file() else ""
    if box_orig and conf_orig:
        conf_obj = json.loads(conf_orig)
        rows = [json.loads(x) for x in box_orig.splitlines() if x.strip()]
        hit = False
        for row in rows:
            if str(row.get("sha256") or "") == str(conf_obj.get("prompt_sha256") or ""):
                row["text"] = "不确认"
                hit = True
                break
        if hit:
            box_path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n",
                                encoding="utf-8")
            fails = demand.quick_gate_fails("01.5", bd, root)
            record("inbox 正文与 sha 不一致 → db.confirm_integrity",
                   "db.confirm_integrity" in fails, f"fails={fails}")
            box_path.write_text(box_orig, encoding="utf-8")
    rc, _, _ = run(["confirm", "E2E-1", "--root", str(root), "--name", "Roger"])
    fails = demand.quick_gate_fails("01.5", bd, root)
    record("多词签名不被误判", rc == 0 and "db.confirm_evidence" not in fails, f"rc={rc}，fails={fails}")

    # 4b. 全局路由：批次在别的根、会话 cwd 不在该根时，用户原话仍进批次 inbox（orion 是全局工具）
    # 注意：cwd 必须选一个“没有 active 批次”的中性目录——工具仓库本身现在可能有本批次
    # （ORION-V1-GRADE-20261125），直接用 TOOL 会被 active_batch 抢先路由。
    groot = SANDBOX / "globalroute"
    neutral = SANDBOX / "neutral_cwd"
    neutral.mkdir(parents=True, exist_ok=True)
    if groot.exists():
        shutil.rmtree(groot)
    prev_cwd = os.getcwd()
    try:
        os.chdir(neutral)
        run(["init", "GR-1", "--root", str(groot)])
        write(groot / "_demands" / "GR-1" / "01.5_需求对标.md", D015.replace("E2E-1", "GR-1"))
        run(["restate", "GR-1", "--root", str(groot)])
    finally:
        os.chdir(prev_cwd)
    hcall(neutral, "UserPromptSubmit", {"cwd": str(neutral), "prompt": "确认：Roger"})
    gbd = groot / "_demands" / "GR-1"
    box = gbd / "_prompts_inbox.jsonl"
    rows = [json.loads(x) for x in box.read_text(encoding="utf-8").splitlines() if x.strip()] if box.is_file() else []
    record("跨根原话路由进批次 inbox",
           bool(rows) and rows[-1].get("source") == "global_route", f"entries={len(rows)}")
    rc, _, err = run(["confirm", "GR-1", "--root", str(groot), "--name", "Roger"])
    record("跨根批次可签核（无需挪进当前项目）",
           rc == 0 and (gbd / "_confirmation.json").is_file(), f"rc={rc}，err={err[:40]}")

    # 4c. 会话绑定：批次绑定 sess_A 后，别的会话的「确认」不可路由/不可签核
    g2 = SANDBOX / "globalroute2"
    neutral2 = SANDBOX / "neutral_cwd2"
    neutral2.mkdir(parents=True, exist_ok=True)
    if g2.exists():
        shutil.rmtree(g2)
    prev_cwd = os.getcwd()
    try:
        os.chdir(neutral2)
        run(["init", "GR-2", "--root", str(g2)])
        write(g2 / "_demands" / "GR-2" / "01.5_需求对标.md", D015.replace("E2E-1", "GR-2"))
        run(["restate", "GR-2", "--root", str(g2)])
    finally:
        os.chdir(prev_cwd)
    hcall(neutral2, "UserPromptSubmit", {"cwd": str(neutral2), "prompt": "确认：Roger", "session_id": "sess_A"})
    b2 = g2 / "_demands" / "GR-2"
    box2 = b2 / "_prompts_inbox.jsonl"
    n_before = len(box2.read_text(encoding="utf-8").splitlines()) if box2.is_file() else 0
    hcall(neutral2, "UserPromptSubmit", {"cwd": str(neutral2), "prompt": "确认：Roger", "session_id": "sess_B"})
    n_after = len(box2.read_text(encoding="utf-8").splitlines()) if box2.is_file() else 0
    bind = json.loads((b2 / "_route_session.json").read_text(encoding="utf-8")) if (b2 / "_route_session.json").is_file() else {}
    record("绑定会话后，别会话原话不路由",
           n_after == n_before and bind.get("session_id") == "sess_A",
           f"{n_before}→{n_after}，bind={bind.get('session_id')}")
    # 模拟别的宿主直接把原话写进 inbox（绕过钩子路由）
    import hashlib as _h
    ts_other = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    with box2.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": ts_other, "sha256": _h.sha256(b"\xe7\xa1\xae\xe8\xae\xa4").hexdigest(),
                             "text": "确认", "role": "user", "session_id": "sess_B",
                             "source": "global_route"}, ensure_ascii=False) + "\n")
    rc, _, err = run(["confirm", "GR-2", "--root", str(g2), "--name", "别的会话"])
    record("别会话原话不能签核本批次", rc == 2 and "会话" in err, f"rc={rc}，err={err[:50]}")
    hcall(neutral2, "UserPromptSubmit", {"cwd": str(neutral2), "prompt": "确认：Roger", "session_id": "sess_A"})
    rc, _, _ = run(["confirm", "GR-2", "--root", str(g2), "--name", "本会话"])
    record("本会话原话可签核", rc == 0, f"rc={rc}")

    # 5. 签核后但 02 未过：写项目代码仍被拦
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": str(root / "build.py")}})
    record("02 未过写项目代码 → 阶段锁", rc == 2 and "02 大纲" in err, f"rc={rc}，err={err[:50]}")

    rc, _, err = run(["use", "E2E-1", "--root", str(root)])
    record("签核后未 brief 的 use 拒绝（卡片门）", rc == 2 and "简报" in err, f"rc={rc}，err={err[:50]}")
    rc, _, _ = run(["use", "E2E-1", "--root", str(root), "--prep"])
    record("签核后 use --prep 激活准备模式", rc == 0, f"rc={rc}")

    # 6. 02 大纲门禁：空/缺模块都红；完整后通过
    fails = demand.quick_gate_fails("02", bd, root)
    record("空 02 大纲 → bd.outline.modules", "bd.outline.modules" in fails, f"fails={sorted(set(fails))}")
    write(bd / "02_拆解.md", D02)
    fails = demand.quick_gate_fails("02", bd, root)
    record("完整 02 大纲通过", not fails, f"fails={fails}")

    # 7. 02 过后：写项目代码放行；执行仍被 brief 拦
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Write",
        "tool_input": {"file_path": str(root / "build.py")}})
    record("02 过后写项目代码放行", rc == 0 and not err, f"rc={rc}")
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": "python build.py"}})
    record("简报未生成执行 → 阶段锁", rc == 2 and "简报" in err, f"rc={rc}，err={err[:50]}")

    # 8. 04 调研计划：未填 → 联网硬拦；填完 → 放行
    fails = demand.quick_gate_fails("04", bd, root)
    record("空 04 → pr.plan", "pr.plan" in fails, f"fails={fails}")
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "WebSearch",
        "tool_input": {"query": "example tool"}})
    record("调研计划未填 → 联网硬拦", rc == 2 and "调研计划" in err, f"rc={rc}，err={err[:40]}")
    write(bd / "04_外部先例.md", D04)
    rc, out, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "WebSearch",
        "tool_input": {"query": "example tool"}})
    record("调研计划填完 → 联网放行 + 四要素提示", rc == 0 and "先例四要素" in out, f"rc={rc}")

    # 9. 05 方案对比：单方案红；两方案+理由通过；brief 后执行放行
    write(bd / "05_方案与预验证.md", D05)
    fails = demand.quick_gate_fails("05", bd, root)
    record("05 方案对比完整（仅差 brief）", fails == ["pl.brief"], f"fails={fails}")
    text = (bd / "05_方案与预验证.md").read_text(encoding="utf-8")
    text = text.replace("| B 引大框架 | 安装现成框架 | 功能多 | 高 | 否 | 因为过重，本任务用不上 |\n", "")
    write(bd / "05_方案与预验证.md", text)
    fails = demand.quick_gate_fails("05", bd, root)
    record("05 单方案 → pl.compare", "pl.compare" in fails, f"fails={fails}")
    write(bd / "05_方案与预验证.md", D05.replace("| 高 | 否 |", "| 高 | 不选 |"))
    fails = demand.quick_gate_fails("05", bd, root)
    record("『不选』不被误算成选中", "pl.select" not in fails and "pl.reasons" not in fails,
           f"fails={fails}")
    write(bd / "05_方案与预验证.md", D05)
    text = D05.replace("因为最简单，且能逐步验收", "好")
    write(bd / "05_方案与预验证.md", text)
    fails = demand.quick_gate_fails("05", bd, root)
    record("05 选中理由过短 → pl.reasons", "pl.reasons" in fails, f"fails={fails}")
    write(bd / "05_方案与预验证.md", D05)

    rc, _, err = run(["brief", "E2E-1", "--root", str(root)])
    record("brief 生成开工简报", rc == 0 and (bd / "_brief_event.json").is_file(), f"rc={rc}")
    fails = demand.quick_gate_fails("05", bd, root)
    record("brief 后 05 门禁通过", not fails, f"fails={fails}")
    write(bd / "05_方案与预验证.md", D05.replace("因为最简单，且能逐步验收", "因为最省成本且可控"))
    fails = demand.quick_gate_fails("05", bd, root)
    record("brief 后改方案表 → pl.brief", "pl.brief" in fails, f"fails={fails}")
    write(bd / "05_方案与预验证.md", D05)
    rc, _, err = run(["brief", "E2E-1", "--root", str(root)])
    record("重跑 brief 恢复一致", rc == 0 and not demand.quick_gate_fails("05", bd, root), "rc=%s" % rc)
    rc, _, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": "python build.py"}})
    record("brief 后执行放行", rc == 0 and not err, f"rc={rc}")

    # 10. 钩子上下文：阶段 + 需求 + 子项归属
    rc, out, err = hcall(root, "PreToolUse", {
        "cwd": str(root), "tool_name": "Bash",
        "tool_input": {"command": "python build.py"}})
    # 非锚点轮不注入正文；改看 _context.md 与事件归属
    ctx = (bd / "_context.md").read_text(encoding="utf-8") if (bd / "_context.md").is_file() else ""
    record("上下文含阶段/需求/子项", "阶段：" in ctx and "需求：想要" in ctx and "S1" in ctx,
           f"context={ctx[:80]!r}")
    ev = [json.loads(x) for x in (bd / "_hook_events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    last = ev[-1] if ev else {}
    record("事件记录本次归属 S1", last.get("subitem") == "S1", f"subitem={last.get('subitem')}")

    # 11. 工具计划未告知 → 红
    write(bd / "02_拆解.md", D02.replace("| python check.py | 校验 | M2 | 是 |",
                                          "| python check.py | 校验 | M2 | 否 |"))
    fails = demand.quick_gate_fails("02", bd, root)
    record("工具计划未告知 → bd.tools_announced", "bd.tools_announced" in fails, f"fails={fails}")
    write(bd / "02_拆解.md", D02)

    # 12. 叙事：仓库与技能不得再把“一句话需求”当卖点
    skill = Path.home() / ".zcode" / "skills" / "orionwarden" / "SKILL.md"
    banned = "一句话需求"
    hits = []
    for p in (TOOL / "README.md", skill):
        if p.is_file() and banned in p.read_text(encoding="utf-8"):
            hits.append(str(p))
    record("删除『一句话需求』叙事", not hits, f"命中={hits}")

    # 13. 端到端：补齐其余板块，check --strict 必须 rc=0（schema v2 可满足）
    req_text = "做一个示例任务，生成 out.txt 并校验，不写生产目录。"
    hcall(root, "UserPromptSubmit", {"cwd": str(root), "prompt": req_text})
    write(root / "README.md", "# E2E\n\n示例任务规则：生成 out.txt 并校验。\n")
    hcall(root, "PostToolUse", {
        "cwd": str(root), "tool_name": "Read",
        "tool_input": {"file_path": str(root / "README.md")},
        "tool_response": {"content": "示例任务规则"}})
    write(bd / "00_必读核销.md", D00)
    write(bd / "01_需求原文.md", D01)
    write(bd / "03_定位证据.md", D03)
    write(bd / "06_验收与销账.md", D06)
    write(bd / "07_经验回流.md", D07)

    # 13b. P0-2 产物级验证：按交付形态跑 _verify.json 的 checks
    write(root / "build.py", "from pathlib import Path\nPath('out.txt').write_text('OK'*34, encoding='utf-8')\n")
    write(root / "check.py", "import sys\nprint('OK')\nsys.exit(0)\n")
    write(root / "fail.py", "import sys\nsys.exit(1)\n")
    vcfg = {"checks": [
        {"name": "build", "cmd": f'"{sys.executable}" build.py'},
        {"name": "check", "cmd": f'"{sys.executable}" check.py'}]}
    write(bd / "_verify.json", json.dumps(vcfg, ensure_ascii=False))
    rc, out, err = run(["verify", "E2E-1", "--root", str(root)])
    rep = json.loads((bd / "_verify_report.json").read_text(encoding="utf-8")) if (bd / "_verify_report.json").is_file() else {}
    record("verify 产物命令全通过", rc == 0 and rep.get("all_pass") is True,
           f"rc={rc}，checks={len(rep.get('checks') or [])}")
    fails = demand.quick_gate_fails("06", bd, root)
    record("06 门禁：cl.verify 通过", "cl.verify" not in fails, f"fails={sorted(set(fails))}")
    vcfg["checks"][1] = {"name": "check", "cmd": f'"{sys.executable}" fail.py'}
    write(bd / "_verify.json", json.dumps(vcfg, ensure_ascii=False))
    rc, _, _ = run(["verify", "E2E-1", "--root", str(root)])
    fails = demand.quick_gate_fails("06", bd, root)
    record("产物命令 rc≠0 → cl.verify 红", rc == 1 and "cl.verify" in fails, f"rc={rc}，fails={sorted(set(fails))}")
    vcfg["checks"][1] = {"name": "check", "cmd": f'"{sys.executable}" check.py'}
    write(bd / "_verify.json", json.dumps(vcfg, ensure_ascii=False))
    run(["verify", "E2E-1", "--root", str(root)])
    fails = demand.quick_gate_fails("06", bd, root)
    record("恢复后 cl.verify 绿", "cl.verify" not in fails, f"fails={sorted(set(fails))}")
    vcfg["checks"] = [{"name": "only-nonzero", "cmd": f'"{sys.executable}" fail.py', "expect_rc": 1}]
    write(bd / "_verify.json", json.dumps(vcfg, ensure_ascii=False))
    rc, _, _ = run(["verify", "E2E-1", "--root", str(root)])
    fails = demand.quick_gate_fails("06", bd, root)
    record("全 expect_rc≠0 → cl.verify 红（一行配置不能架空）",
           rc == 1 and "cl.verify" in fails, f"rc={rc}，fails={sorted(set(fails))}")
    vcfg = {"checks": [
        {"name": "build", "cmd": f'"{sys.executable}" build.py'},
        {"name": "check", "cmd": f'"{sys.executable}" check.py'}]}
    write(bd / "_verify.json", json.dumps(vcfg, ensure_ascii=False))
    run(["verify", "E2E-1", "--root", str(root)])
    m06 = (bd / "06_验收与销账.md").stat().st_mtime
    os.utime(bd / "_verify_report.json", (m06 - 30, m06 - 30))
    fails = demand.quick_gate_fails("06", bd, root)
    record("verify 早于 06 → cl.verify 红（验收不新鲜）",
           any("不新鲜" in f or "cl.verify" in f for f in fails), f"fails={sorted(set(fails))}")
    run(["verify", "E2E-1", "--root", str(root)])
    readme_text = (root / "README.md").read_text(encoding="utf-8")
    write(root / "README.md", readme_text + "\n篡改\n")
    fails = demand.quick_gate_fails("06", bd, root)
    record("产物在 verify 后变更 → cl.verify 红",
           "cl.verify" in fails, f"fails={sorted(set(fails))}")
    write(root / "README.md", readme_text)
    run(["verify", "E2E-1", "--root", str(root)])

    # 13c. P1-7 独立裁判：配置后成为硬门；未配置是 WARN
    mock = SANDBOX / "judge_mock.py"
    write(mock, (
        "import json, sys, pathlib\n"
        "p = pathlib.Path(sys.argv[1]); out = sys.argv[2]\n"
        "mode = p.with_name('_judge_mode.txt')\n"
        "m = mode.read_text(encoding='utf-8').strip() if mode.is_file() else 'accept'\n"
        "pathlib.Path(out).write_text(json.dumps({'verdict': m, 'reasons': ['mock ' + m],"
        " 'model': 'mock-judge'}, ensure_ascii=False), encoding='utf-8')\n"))
    jcfg = {"cmd": f'"{sys.executable}" "{mock}"', "model": "mock-judge", "timeout_s": 60}
    write(bd / "_judge.json", json.dumps(jcfg, ensure_ascii=False))
    write(bd / "_judge_mode.txt", "accept")
    rc, out, err = run(["judge", "E2E-1", "--root", str(root)])
    fails = demand.quick_gate_fails("06", bd, root)
    record("独立裁判 accept → cl.judge 通过",
           rc == 0 and "cl.judge" not in fails and (bd / "_judge_verdict.json").is_file(), f"rc={rc}")
    write(bd / "_judge_mode.txt", "reject")
    rc, _, _ = run(["judge", "E2E-1", "--root", str(root)])
    fails = demand.quick_gate_fails("06", bd, root)
    record("独立裁判 reject → cl.judge 红", rc == 1 and "cl.judge" in fails, f"rc={rc}，fails={sorted(set(fails))}")
    write(bd / "_judge_mode.txt", "accept")
    run(["judge", "E2E-1", "--root", str(root)])
    (bd / "_judge.json").unlink()
    fails = demand.quick_gate_fails("06", bd, root)
    record("未配置裁判 → 只有 WARN，cl.judge 不红",
           "cl.judge" not in fails, f"fails={sorted(set(fails))}")
    pol = Path(os.environ["ORIONWARDEN_STATE_DIR"]) / "policy.json"
    pol.parent.mkdir(parents=True, exist_ok=True)
    write(pol, json.dumps({"require_judge": True}))
    fails = demand.quick_gate_fails("06", bd, root)
    record("policy.require_judge → cl.judge_required 红",
           "cl.judge_required" in fails, f"fails={sorted(set(fails))}")
    pol.unlink()
    # 重新配置 accept，端到端 check 需同时在位
    write(bd / "_judge.json", json.dumps(jcfg, ensure_ascii=False))
    rc, _, _ = run(["judge", "E2E-1", "--root", str(root)])

    rc, out, err = run(["check", "E2E-1", "--root", str(root), "--strict"])
    report = json.loads((bd / "_gate_report.json").read_text(encoding="utf-8"))
    fails = [(g["board"], f["rule"]) for g in report.get("gates", [])
             for f in g.get("findings", []) if f.get("level") == "fail"]
    record("schema v3 全流程 check --strict rc=0", rc == 0 and not fails,
           f"rc={rc}，fail={fails[:8]}")

    # check 必须先落 _gate_report.json，再写 _state.json；否则 state verify 的 full_fingerprint 会误报
    rc_state, out_state, err_state = run(["state", "E2E-1", "verify", "--root", str(root)])
    record("check 后 state verify full_fingerprint 不误报",
           rc_state == 0 and "✗" not in (out_state + err_state)
           and "FAIL" not in (out_state + err_state),
           f"rc={rc_state} tail={(out_state + err_state).strip().splitlines()[-1][:120] if (out_state + err_state).strip() else ''}")

    # 回滚自包含：只引用批次备份必须 WARN；同时给反向操作则不报
    rb = D06.replace("rm -f out.txt",
                     "cp _demands/E2E-1/_backup/out.txt out.txt")
    fs = {f.rule for f in demand.check_close(rb, root)}
    record("回滚只引用批次备份 → cl.rollback_self WARN",
           "cl.rollback_self" in fs, f"rules={sorted(fs)}")
    rb2 = D06.replace("rm -f out.txt",
                      "rm -f out.txt  # 反向删除新增文件")
    fs2 = {f.rule for f in demand.check_close(rb2, root)}
    record("回滚给反向操作 → 不报 cl.rollback_self",
           "cl.rollback_self" not in fs2, f"rules={sorted(fs2)}")

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total} 断言通过")
    (TOOL / "tests" / "_p0p1_result.json").write_text(
        json.dumps({"passed": passed, "total": total, "results": RESULTS}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    if not keep:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    else:
        print(f"沙箱保留：{SANDBOX}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
