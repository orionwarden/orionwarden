#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""demand.py — orionwarden 门禁交付流程 CLI 入口（零第三方依赖）。

第 3 期 E1 拆分：实现分 demand_common（基础设施/检查上下文）、
demand_gate_defs（门禁定义单一事实源）、demand_boards（九板块检查）、
demand_gates（评估/报告）、demand_cli（命令/argparse）五模块，
与本文件同目录分发；`python demand.py ...` 入口与命令面不变，
`import demand` 再导出全部旧名字（钩子/测试兼容）。

用法:
  python demand.py init   <批次> [--root 项目根] [--title 标题] [--domain 领域] [--force]
  python demand.py check  <批次> [--root 项目根] [--stage 02] [--strict]
  python demand.py status [--root 项目根]
  python demand.py decode <批次> [--root 项目根]  # 列中文口语坑位候选（供 01.5 解码表）
  python demand.py use    <批次> [--root 项目根] [--prep]   # 激活批次（--prep=未签核准备模式）
  python demand.py off    [--root 项目根]          # 停用当前批次
  python demand.py adopt  <批次> [--root 项目根]   # 旧批次迁移：补 01.5 骨架
  python demand.py upgrade <批次> [--root 项目根]  # 旧批次升到 schema v2（追加新板块骨架）
  python demand.py restate <批次> [--root 项目根]  # 在对话里输出 01.5 复述（复述证据落盘）
  python demand.py confirm <批次> [--root 项目根] [--name 名字]  # 用户对话里说“确认”后落签核
  python demand.py brief  <批次> [--root 项目根]   # 开工简报（大纲+调研计划+方案对比）
  python demand.py probe  <批次> [--root 项目根] [--id E1] -- <命令...>   # 固化命令+原始输出
  python demand.py table  <批次> [--root 项目根] [--measure rows.json] [--write]  # 预测-实测对表
  python demand.py close  <批次> [--root 项目根] [--strict]                # 销账检查（回写目标）

纪律（见 ORIONWARDEN-PLAN.md / ORIONWARDEN-ARCHITECTURE.md）:
  - 门禁默认告警：FAIL 只报告，不置 rc=1；--strict 才 rc=1（D2 先告警后强制）。
  - 硬停序列（schema v2）：01.5 未签核 → 禁止写项目代码/执行；02 大纲未过 → 同样禁止；
    开工简报未生成 → 禁止执行。钩子按同一口径硬拦，不只是提醒。
  - 零弹窗、零阻塞：只读写文件，不等待任何交互。
  - 校验结果落 <批次>/_gate_report.json，并在 _demands/_gate_log.jsonl 追加一行审计。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 同目录模块优先（钩子以文件路径加载 demand.py 时 sys.path 未必含工具根）
sys.path.insert(0, str(Path(__file__).resolve().parent))

import demand_boards as _boards  # noqa: E402
import demand_cli as _cli  # noqa: E402
import demand_common as _common  # noqa: E402
import demand_gate_defs as _gate_defs  # noqa: E402
import demand_gates as _gates  # noqa: E402

# 兼容再导出：旧代码/测试 demand.<name> 全部可用（含下划线内部名）
for _mod in (_common, _gate_defs, _boards, _gates, _cli):
    for _name, _value in vars(_mod).items():
        if not _name.startswith("__"):
            globals()[_name] = _value
del _mod, _name, _value

if __name__ == "__main__":
    sys.exit(main())
