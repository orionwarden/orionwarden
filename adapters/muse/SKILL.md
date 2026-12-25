---
name: orionwarden
description: orionwarden 门禁交付入口。用户说 "用 orion 跑" / "orionwarden" / "开始一个批次" 时使用：复述确认与终验收由用户拍板，其余 AI 代跑、机器门禁逐条校验
---

## orionwarden 纪律（Muse 适配）

本体在克隆目录：`{{TOOL}}/demand.py`（把 {{TOOL}} 换成本体绝对路径）。
用户说「用 orion 跑」/「orionwarden」/「开始一个批次」时走门禁流程：

1. 先澄清扫描 + 复述核对（01.5），用户确认前不写项目代码、不执行；
2. 02 大纲、04 调研计划、05 候选对比齐了才出开工简报（brief 卡整段贴给用户）；
3. 执行后 verify + judge + close 销账，07 经验回流；
4. 单测小修走证据引擎：`python {{TOOL}}/demand.py evidence init/finish`；
5. 签核只由 `demand.py confirm` 依据用户原话落盘，不手写、不代签。

常用命令：`python {{TOOL}}/demand.py init|check|restate|confirm|brief|verify|judge|close <批次> --root <项目>`

## 能力降级声明（如实）

无钩子硬拦：阶段锁靠技能纪律 + demand.py 门禁校验，不是硬拦。门禁校验本身（demand.py check --strict）与 ZCode 版同一套
规则；差别只在阶段锁没有宿主钩子硬拦，靠你自觉先跑门禁再动手。
装完自检：`python {{TOOL}}/demand.py doctor`
