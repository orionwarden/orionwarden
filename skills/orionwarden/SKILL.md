---
name: orionwarden
description: orionwarden 门禁交付入口。用户说 "用 orion 跑" / "orionwarden" / "帮我做这个任务" / "开始一个批次" 时使用：把需求说清，你只做两次决定（复述确认、终验收），其余由 AI 代跑、机器门禁逐条校验
description_zh: "orionwarden：多轮需求 → AI 复述核对（01.5）→ 大纲/框架（02）→ 调研计划（04）→ 候选方案对比（05）→ 执行 → 可验收交付"
description_en: "orionwarden gated delivery: statement -> human-checked restatement -> 9-board gated workflow -> verifiable delivery"
allowed-tools: Read,Write,Bash,Grep,WebSearch,WebFetch
---

# orionwarden（/orion）

本体：`{{TOOL}}/demand.py`（可用环境变量 `ORIONWARDEN_HOME` 覆盖本体目录；9 板块门禁：00 必读核销 / 01 需求原文 /
01.5 需求对标 / 02 拆解 / 03 定位证据 / 04 外部先例 / 05 方案与预验证 / 06 验收销账 /
07 经验回流——新批次自动含 07；`_batch.json` 无 boards 字段的老批次按 8 板 schema 校验）。

## 默认执行核心：单测小修走证据引擎（2026-11-26 起）

单测失败/单文件小修，**不要再逐板写 02–07**，直接：

```bash
python {{TOOL}}/demand.py evidence init <批次> --root <项目> --test "<测试命令>" --test-file <测试文件>
# 读 _demands/<批次>/_context.md，只改源码
python {{TOOL}}/demand.py evidence finish <批次> --root <项目> --root-cause "<根因>" --impact-cmd "<测试命令>"
```

- 证据引擎负责复现/定位/diff/测试 sha/范围/回滚，9 板是 `_evidence.json` 的视图；
- 额外文件必须 `--allow-extra "文件:必要性"`；API 改名/删符号但调用方未同步会 FAIL，`--allow-api-break "符号:理由"` 才放行；
- L4/L5/L7 可选 `--spec-cmd/--adversary-cmd/--signoff-file`；
- 复杂/多文件/需求歧义任务仍按下面的 9 板流程；证据引擎的 `_context.md` 可作为 02/03 的输入。

**P0-C 执行纪律（小修/单文件）**

- 读 `_context.md` + 任务 → 只改源码 → `evidence finish` → 停；不写 TodoWrite。
- init 的失败读数即验收入口；不要单独跑 `run_acceptance.py`/`selftest`，finish 会跑目标测试。
- 命令路径用正斜杠（Git Bash 不认反斜杠转义）。
- finish 后只回一句：改了哪些文件、defects、报告路径；不复述整份报告。

## 触发后的第一条纪律：先澄清扫描 + 核对需求，不动手

1. **不要立刻拆解或写代码。**
2. **澄清扫描（9 类，效 spec-kit clarify）**：功能范围/领域数据/交互UX/非功能/集成依赖/
   边界失败/约束权衡/术语一致/完成信号——标 Clear|Partial|Missing，对非 Clear 项按
   (Impact×Uncertainty) 排序，**最多提 5 问**（一次一问、每问带推荐选项+理由）。
3. **术语/效果词先搜后确认**：专有名词、英文短语、竞品名、"像 XX 那样"——agent 必须先搜索
   给出「权威解释+来源URL+效果规格」，再请用户确认"是这个意思吗"。**先例是 agent 替用户找的。**
4. 然后建批次：`demand.py init <批次> --root "<项目根>"`，把四维复述写进
   `_demands/<批次>/01.5_需求对标.md`（含澄清扫描节+术语表）。
5. **停手，跑 `demand.py restate <批次>`**：把 stdout 的复述原样贴到对话里，
   等用户回复「确认/改字」。用户没回确认 = 不许往下。
   `restate` 会把批次登记到 `~/.orionwarden/registry.json`——**批次放在任意目录都行**
   （WorkBuddy 等），钩子会按会话 cwd 把用户原话路由进该批次 inbox，无需把批次挪进当前项目。
6. 用户确认后跑 `demand.py confirm <批次> --name <名字>`：工具只接受本会话里用户真实回复的
   “确认”（否定句/疑问句/犹豫句/过长讨论句一律不算），自动写签核行 + `_confirmation.json`
   证据链；**不许手写签核、不许代签**。然后 `demand.py use --prep` 激活准备模式。
7. **先列大纲/框架，再动手**：填 02（模块划分/文件结构/接口数据流/执行顺序/模块验收/失败止损/
   工具与命令计划），跑 `demand.py check <批次> --stage 03` 过门；02 未过，钩子会硬拦项目写入。
8. **先报调研计划，再联网**：填 04〔调研计划〕（查什么/为什么/去哪/预计几条），填完再检索；
   计划未填，钩子硬拦 WebSearch/WebFetch。
9. **先讲候选方案，再执行**：填 05〔候选方案对比〕（≥2 方案，逐个写选/否与理由），
   然后跑 `demand.py brief <批次>`，把「大纲+调研计划+方案对比」贴给用户；简报未生成，钩子硬拦执行。
10. 然后才写代码/执行，按 03→05→06→07 推进（07 经验回流：教训四要素 + EX-<日期>-NN 条目，
    下批 00 引用上批 ID——`ex.consumed` 会校验）。
11. **执行完先验产物，再销账**：跑 `demand.py verify <批次>`（按交付形态；CLI/数据/服务需在
    `_demands/<批次>/_verify.json` 写 checks）；配置了独立裁判再跑 `demand.py judge <批次>`；
    最后 `demand.py close <批次> --rerun`（close 会自动先跑 verify）。`cl.verify` 是硬门。
12. **排障看账本**：`demand.py state <批次> verify` 校验事件链/计数/指纹；
    `demand.py state <批次> rebuild` 从 `_events.jsonl` 重建 `_state.json` 与产物登记。
    schema 3 批次自动生成 `_events.jsonl` / `_state.json` / `_artifacts.json`；不要手工编辑它们。
13. **跨批自我迭代**：`demand.py evolve --root "<项目根>"` 读跨批 gate report / events / 07，
    生成规则生命周期提案（demote/promote/retire 候选）；`--apply <id>` 只允许 level_change，
    会改 `gates/*.json`（带备份）并同步文档矩阵；退役/模板扩展只提案，人工改。
    误报/真命中用 `--mark-fp` / `--mark-tp` 留档（P1 有出处，P4 降级不删除）。

## 顺序硬约束（工具会拦，不靠自觉）

01.5 未签核 → 禁止写项目代码/执行；02 大纲未过 → 同样禁止；开工简报未生成 → 禁止执行；
调研计划未填 → 禁止联网。被拦时先补对应板块，不要绕过钩子。

## 红旗（想跳过流程时的自检）

| 想法 | 现实 |
|---|---|
| 这个任务很简单，不用走 9 板 | 简单任务返工成本最高；02 大纲未过，钩子会硬拦写入 |
| 用户已经说清楚了，不用复述 | 复述是让用户确认「你理解对了」，不是让用户重新说 |
| 先写代码，边写边想 | 05 预测表必须先于执行；事后补写会被 `pl.time` 抓 |
| 我读过文档了，不用留痕 | 有钩子时 `bidu.read` 校验本会话真实 Read 记录 |
| 命令跑过了，写「通过」就行 | `cl.measured` 不认 OK/PASS，必须有数字/sha/状态读数 |
| 用户说了「确认」，我写进文件就行 | 签核只认 `confirm` 落盘的会话原话；手写 = 伪造 |
| 批次在别的目录，挪进来再签 | 不用挪；`restate` 登记全局注册表，按 cwd 路由原话 |
| verify 太麻烦，直接 close | `cl.verify` 是硬门；没有报告或报告陈旧都红 |

## 用户可用的极简交互（任何人不需要学板块结构）

- 多轮需求 → AI 复述 → 用户"确认/改字" → AI 出大纲/调研计划/方案对比 → 用户看 → AI 全流程代跑；
- 中途要进度：`demand.py status`（AI 转述为一句人话）；
- 交付时 AI 给可读摘要：做了什么 / 证据在哪 / 如何回滚 / 哪些要人工验。

## 执行期纪律

- 关键动作（写生产/删除/部署）前给用户一行摘要再动手；
- `demand.py check` 红项修完再继续，不带上红销账；
- 钩子的"范围外"提醒 = 自查是否在 02 范围内，不在就停下问用户；
- 旧 `/new-orion` 与 `legacy` skill 已归档，不再使用 D:/<旧项目> 旧流程。
