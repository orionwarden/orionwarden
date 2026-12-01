---
description: orionwarden 门禁交付入口。用户说 "用 orion 跑" / "orionwarden" / "帮我做这个任务" / "开始一个批次" 时使用：把需求说清就行，你只做两次决定（复述确认、终验收），其余由 AI 代跑、机器门禁逐条校验
argument-hint: [需求原文 | status | check | help]
---

# orionwarden（/orion）

用户请求：$ARGUMENTS

**你（用户）只需要**：把需求说清。全流程只做两次决定——
① **需求复述确认**（AI 用人话复述自己的理解给你核对，你回「确认」或改字）
② **终验收**（06 报告过不过）

**Agent**：动手前先完整阅读 `skills/orionwarden/SKILL.md`——「标准流程」（init/decode/restate/confirm/brief/verify/judge/evolve/close）、
澄清扫描与提问规范、证据引擎捷径（单测小修走 `evidence init/finish`）、子命令转发表、执行期纪律全在其中，按其执行。
用户说的往往不是术语表：先跑 `decode`，把省略/指代/黑话/隐含约束翻译成可验收需求原子，再复述。
红线：不许手写签核、不许代签；签核只由 `demand.py confirm` 依据本会话用户原话落盘。
简报红线：`brief` 生成的 5 段用户卡片必须整段原样贴到对话；只跑命令不贴 = 用户没看到简报。
