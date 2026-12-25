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
3. **中文口语解码（先翻译，再复述）**：用户说的往往不是术语表。建批次后先跑
   `demand.py decode <批次>`，把 01 原文里的省略/指代/黑话/隐含约束/模糊量词/委婉/歧义
   列成候选；逐条在 01.5 写〔中文口语解码〕表：原话|类型|字面|真实意图|**精准化表述**|依据|处理。
   精准化表述必须能直接验收，禁止把“优化一下/要快”原样抄回去。
4. **术语/效果词先搜后确认**：专有名词、英文短语、竞品名、"像 XX 那样"——agent 必须先搜索
   给出「权威解释+来源URL+效果规格」，再请用户确认"是这个意思吗"。**先例是 agent 替用户找的。**
5. 建批次 + 填 01.5：`demand.py init <批次> --root "<项目根>" --domain <code/docs/data>`（领域决定 domain scope 规则与上批经验注入），除四维复述外还要写
   〔需求原子〕表（每条：谁/场景/动作/对象/产出/验收/执行语义，≥3 条）和
   〔模型可执行性自检〕表（每个原子写“如果让我执行，我会怎么做”；读不懂的点转成
   `[待澄清]` 问题或显式假设）。**模型自己理解不了的需求，不许拿去让用户确认。**
6. **停手，跑 `demand.py restate <批次>`**：把 stdout 的**完整复述**原样贴到对话里，
   等用户回复「确认/改字」。用户没回确认 = 不许往下。
   `restate` 会把批次登记到 `~/.orionwarden/registry.json`，并把本批写成 active——
   **批次放在任意目录都行**（WorkBuddy 等），随后的「确认」会进本批 inbox，无需挪批次。
7. 用户确认后跑 `demand.py confirm <批次> --name <名字>`：工具只接受本会话里用户真实回复的
   “确认”（否定句/疑问句/犹豫句/过长讨论句一律不算），自动写签核行 + `_confirmation.json`
   证据链；**不许手写签核、不许代签**。然后 `demand.py use --prep` 补准备模式/范围文件。
8. **先列大纲/框架，再动手**：填 02（模块划分/文件结构/接口数据流/执行顺序/模块验收/失败止损/
   工具与命令计划），跑 `demand.py check <批次> --stage 03` 过门；02 未过，钩子会硬拦项目写入。
9. **先报调研计划，再联网**：填 04〔调研计划〕（查什么/为什么/去哪/预计几条），填完再检索；
   计划未填，钩子硬拦 WebSearch/WebFetch。
10. **先讲候选方案，再执行**：填 05〔候选方案对比〕（≥2 方案，逐个写选/否与理由；
    组装判定纪律：候选一致是支持不是独立证明，矛盾查证据不投票，任一候选产出
    为空默认不安全，KEEP_BASE 维持原方案是合法结论），
    然后跑 `demand.py brief <批次>`。**brief 的 stdout 是 5 段用户卡片，必须整段原样贴到对话**；
    只跑命令不贴卡片 = 用户没看到简报。卡片缺失/被改，`use` 会拒绝。
11. 然后才写代码/执行，按 03→05→06→07 推进（07 经验回流：教训四要素 + cue/lesson/evidence/confidence/领域五字段 + EX-<日期>-NN 条目，init 自动注入相关上批经验到 00，
    下批 00 引用上批 ID——`ex.consumed` 会校验）。
12. **执行完先验产物，再销账**：跑 `demand.py verify <批次>`（按交付形态；CLI/数据/服务需在
    `_demands/<批次>/_verify.json` 写 checks）；配置了独立裁判再跑 `demand.py judge <批次>`；
    最后 `demand.py close <批次> --rerun`（close 会自动先跑 verify）。`cl.verify` 是硬门。
13. **排障看账本**：`demand.py state <批次> verify` 校验事件链/计数/指纹；
    `demand.py state <批次> rebuild` 从 `_events.jsonl` 重建 `_state.json` 与产物登记。
    schema 3 批次自动生成 `_events.jsonl` / `_state.json` / `_artifacts.json`；不要手工编辑它们。
14. **跨批自我迭代**：`demand.py evolve --root "<项目根>"` 读跨批 gate report / events / 07，
    生成规则生命周期提案（demote/promote/retire 候选）；`--apply <id>` 只允许 level_change，
    会改 `gates/*.json`（带备份）并同步文档矩阵；退役/模板扩展只提案，人工改。
    误报/真命中用 `--mark-fp` / `--mark-tp` 留档（P1 有出处，P4 降级不删除）。
15. **轨迹与探针（按需）**：复盘跑 `demand.py trajectory export/compare <批次>`
    （五源日志一条时间线，分享加 `--redact`）。高不确定选型才开探针档
    （`init --probe`，默认关）：`_probe_plan.json` 先声明预算与预测，
    `probe-run` 隔离副本真跑，`probe-compose` 记录判定（keep_base 合法）。
16. **宿主与并行（第 3 期）**：装完先跑 `demand.py doctor` 自检；非 ZCode 宿主无钩子硬拦，如实告知用户。02 可标并行组/写文件供子代理并行，同组写冲突会被门禁 WARN。`evolve --semantic` 默认关，未配置不要假装已跑。

## 顺序硬约束（工具会拦，不靠自觉）

01.5 未签核 → 禁止写项目代码/执行；02 大纲未过 → 同样禁止；开工简报未生成/卡片未校验 →
禁止执行；调研计划未填 → 禁止联网。被拦时先补对应板块，不要绕过钩子。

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
| 简报命令跑过了，不用贴给用户 | 工具输出用户看不到；必须把 5 段卡片整段贴到对话，卡片缺失/被改 `use` 会拒绝 |
| 用户说“再改一下/要快/跟上次一样”，我直接照做 | 先跑 `decode` 拆省略/指代/黑话/隐含约束，翻译成可验收原子再复述 |

## 用户可用的极简交互（任何人不需要学板块结构）

- 多轮需求 → AI 复述 → 用户"确认/改字" → AI 出大纲/调研计划/方案对比 → 用户看 → AI 全流程代跑；
- 中途要进度：`demand.py status`（AI 转述为一句人话）；
- 交付时 AI 给可读摘要：做了什么 / 证据在哪 / 如何回滚 / 哪些要人工验。

## 执行期纪律

- 关键动作（写生产/删除/部署）前给用户一行摘要再动手；
- `demand.py check` 红项修完再继续，不带上红销账；
- 钩子的"范围外"提醒 = 自查是否在 02 范围内，不在就停下问用户；
- 旧 `/new-orion` 与 `legacy` skill 已归档，不再使用 D:/<旧项目> 旧流程。
