# orionwarden 架构图谱

版本 v1.0.0-rc4（2026-11-28 更新）｜ 配套：`ORIONWARDEN-PLAN.md`、`ORIONWARDEN-HOOKS-DESIGN.md`

> 本文以**运行时实测**为准：板块数、规则数、目录树都取自当前工作区，
> 不再保留已不存在的历史目录（probes/、preflight/、delete_guard/、skills/）。

---

## 一、总体分层

```
┌─────────────────────────────────────────────────────────────────┐
│ L1 用户层（机主）                                                 │
│   说需求(自然语言)    签核 01.5（回「确认」）    终验收 / 裁定        │
└───────────────┬─────────────────────────────────────────────────┘
                │  对话原话 · 零弹窗
┌───────────────┴─────────────────────────────────────────────────┐
│ L2 门禁层   demand CLI（单文件 python3，stdlib 零依赖）             │
│   init → restate → confirm → brief → check → verify → judge      │
│        → state → probe → table → close → status                  │
│   产出/校验 _demands/<批次>/ 的 00–07 证据包（9 板块）               │
└───────────────┬─────────────────────────────────────────────────┘
                │  调用 / 读文件
┌───────────────┴─────────────────────────────────────────────────┐
│ L3 校验与能力层                                                   │
│   gates/      9 份板块门禁配置（fail/warn/off 可调，81 FAIL/52 WARN）│
│   hooks/      上下文总线 + 阶段锁 + 证据采集 + 全局批次路由           │
│   templates/  9 份板块模板                                        │
│   tests/      19 套夹具（bootstrap/元一致性/A-B 统计/迁移/断言复现/证据引擎，反例驱动）      │
└───────────────┬─────────────────────────────────────────────────┘
                │  只读优先
┌───────────────┴─────────────────────────────────────────────────┐
│ L4 项目侧（既有资产，不改造）                                       │
│   项目源码 / 数据 / 部署脚本；批次目录可位于任意位置（WorkBuddy 等）    │
└─────────────────────────────────────────────────────────────────┘
```

## 二、任务生命周期（一个批次的完整数据流）

```
用户下达需求
   │
   ▼
[00] 必读核销 ───── check: 文件@行号 存在；有钩子时校验本会话真读过
   │
   ▼
[01] 需求原文 ───── check: 逐字粘贴 + 量化验收
   │
   ▼
[01.5] 需求对标 ◀─── agent 人话复述（四维 + 疑点倾向）★唯一强制门
   │                  restate → 用户回「确认」→ confirm 落证据链
   │                  （init/restate/use 登记全局注册表；批次可跨根）
   ▼
[02] 拆解与大纲 ──── check: 子项四要素 + 模块/文件/接口/顺序/验收/止损/工具计划
   │
   ▼
[03] 定位证据 ────── probe: 命令 + 原始输出 + sha256（可复跑）
   │
   ▼
[04] 外部先例 ────── check: 四要素 + 调研计划；已核验须有联网记录
   │
   ▼
[05] 方案与预验证 ── check: 预测列先于实测列；≥2 候选、恰好 1 选中、≥1 否决
   │
   ▼
开工简报 ────────── brief: 大纲 + 调研计划 + 方案对比 → 用户可见
   │
   ▼
执行（人机协同；钩子阶段锁按项目根拦截写/执行/联网）
   │
   ▼
[06] 验收销账 ────── check: 实测读数；cl.verify 产物级验证（verify 报告）
   │                  cl.judge 独立裁判（配置后硬门，未配置 WARN）
   ▼
[07] 经验回流 ────── check: 教训四要素 + EX-<日期>-NN；下批 00 消费
   │
   ▼
close ───────────── 自动先跑 verify；四方回写 + 人工验收项；--rerun 重跑 cmd=
```

**签核点（用户只需出现两次）**：① 01.5 对标签核；② 06 验收/裁定。其余环节 agent 自治，校验器兜底。

## 三、目录结构（当前工作区实测）

```
E:\orionwarden\
├── demand.py                   # 单文件 CLI：门禁 + 证据 + verify/judge + 注册表
├── ledger_core.py              # schema 3 状态账本（事件链/物化 state/产物/锁）
├── evolution_core.py           # 自我迭代（规则生命周期/提案/apply 白名单）
├── templates/                  # 9 份板块模板（00–07）
├── gates/                      # 9 份门禁配置（json，可调 fail/warn/off）
├── hooks/
│   ├── orionwarden_hook.py      # 单文件钩子：上下文/阶段锁/证据/全局路由
│   ├── hooks.config.example.json
│   └── README.md
├── scripts/hooks_admin.py      # 钩子安装/卸载/校验
├── tests/                      # 19 套夹具（含元一致性/状态账本/自我迭代/迁移/断言复现/证据引擎）
├── skills/orionwarden/SKILL.md # 技能仓库内副本
├── commands/orion.md           # /orion 入口仓库内副本
├── eval/                       # A/B 评估协议 + 合成夹具
├── scripts/                    # hooks_admin.py / ab_stats.py
├── _demands/P1-DEMAND-CLI/     # 公开夹具批次（schema 1，8 板）
├── dogfood/                    # 脱密狗粮批次
├── _sandbox/                   # 测试沙箱（gitignore）
├── .github/workflows/ci.yml    # Windows+Linux，Python 3.10/3.11/3.12，公开套件全跑（thirdparty_claims 除外，缺内部输入）
├── README.md / CHANGELOG.md / V1.0-CLOSURE-CHECKLIST.md
└── ORIONWARDEN-PLAN.md / -ARCHITECTURE.md / -HOOKS-DESIGN.md
```

## 四、门禁口径（运行时实测）

| 板块 | FAIL | WARN | 关键规则 |
|---|---|---|---|
| 00 必读核销 | 10 | 1 | 行号存在；有钩子时 `bidu.read` 校验真读过 |
| 01 需求原文 | 4 | 2 | 逐字粘贴；`req.verbatim_sha` 与 inbox 比对 |
| 01.5 需求对标 | 14 | 9 | 四维 + 签核 + `db.decode/db.atoms/db.model_ready`（中文口语解码/原子/模型自检，decode_v1）+ `db.cjk_scan` + `db.confirm_evidence` + `db.confirm_integrity/source/sig` |
| 02 拆解 | 12 | 4 | 子项四要素 + 大纲七项 + 工具计划已告知 |
| 03 定位证据 | 8 | 1 | 命令 + 原始输出 + 可核验要素 |
| 04 外部先例 | 7 | 3 | 四要素 + 调研计划 + `pr.verified_by_hook` |
| 05 方案与预验证 | 12 | 12 | 预测列序 + 候选对比 + 简报指纹 + 防事后改预测 |
| 06 验收销账 | 12 | 13 | 实测读数 + `cl.verify`（产物级）+ `cl.judge`（独立裁判）+ `cl.judge_required`（策略强制）+ `cl.rollback_self`（回滚自包含） |
| 07 经验回流 | 2 | 7 | 真教训 + 可执行修正 + 下批消费 |
| **合计** | **81** | **52** | 共 133 条 |

**默认语义**：FAIL 不置 rc=1；`--strict` 才 rc=1。**唯一硬停**：01.5 未签核进 02。
旧批次（schema 1）不追溯 v2 规则（含 `cl.verify` / `cl.judge`）。

## 五、部件职责矩阵

| 部件 | 做什么 | 不做什么 | 失败模式与兜底 |
|---|---|---|---|
| demand CLI | 模板/校验/采集/对表/销账/产物验证 | 不自动执行任务动作 | 校验失败→列缺失项，rc=1，不阻塞文件 |
| gates/ | 每板块机械判据 + 可调级别 | 不做语义判断（人在 01.5 确认） | 误报：先告警模式（D2） |
| hooks/ | 上下文注入、阶段锁、证据采集、全局路由 | 不做语义判断；跨根只取证不拦截 | 钩子异常→静默放行并留痕（宿主存活优先） |
| verify | 按交付形态跑产物检查 | 不替你写检查命令 | 未配置 checks→`cl.verify` 红 |
| judge | 调外部第二个模型给 accept/reject | 不内置厂商、不假装独立 | 未配置→`cl.judge_missing` WARN |
| registry | 全局批次 → cwd 路由 | 不做第三方证明 | 丢失/损坏→退回本地 inbox |
| probe / close --rerun | 命令 + 原始输出 + sha；重跑 cmd= | 不美化输出 | 命令失败→原样记录 rc |

## 六、失败模式设计

```
校验失败    → 列缺失项清单（agent 自己能修）+ rc=1（不锁文件）
钩子异常    → 静默放行 + hooks.log 留痕（不阻断宿主）
delete 红线 → 仅拒绝该次删除 + 给出恢复命令
签核缺失    → 仅阻止进入 02（其余仍可写；签核文件可随时改）
verify 陈旧 → cl.verify 红，要求重跑（不自动执行）
judge 未配  → WARN；配置后 reject/材料变更 → 红
```

## 七、性能基线（2026-11-24 实测）

- `demand check` 单批次：15–19ms（纯文件校验，无网络）；
- 钩子 in-process：p50 8.12ms / p99 14.83ms（n=200）；
- 钩子子进程（Windows 每次起解释器）：绝对 p50 ~100ms；同机裸解释器基线 p50 ~21ms，
  **钩子额外开销 p50 ~80ms**（n=100；C: 副本复测 102.9 / 21.0ms → 81.9ms）。
- 无常驻服务；钩子按事件调用，超时 5s（配置里声明）。

## 八、schema 3 状态账本（2026-11-25）

先例：ADK（event history + state + artifacts）、A2A（TaskState + Artifacts）、
Fowler Event Sourcing（日志可作事实源，但不做 replay）、LangGraph（物化快照）。

**文件（每批次，`ledger_core.py` 统一管理）**

| 文件 | 角色 | 说明 |
|---|---|---|
| `_events.jsonl` | 事实源 | append-only；每行 `prev` + `sha` 哈希链；8 类生命周期事件 |
| `_state.json` | 物化视图 | stage / 签名 / brief / exec / verify / artifacts / gates / 指纹；可由事件重建 |
| `_artifacts.json` | 产物登记 | `path → sha256/size/producer`，由 verify 事件更新 |

**状态机**：`draft → restated → signed → prep → briefed → executing → verified → judged → closed`（`abandoned` 旁支）。
非法转换由 `ledger_core.can_append()` 在动文件前拒绝（CLI）或在钩子里静默跳过（hook 不阻塞宿主）。

**事件**：`init / restate / confirm / activate / brief / exec_started / write_started / verify / judge / close / abandon / migrate / probe / table`。
`check` 不写事件，只刷新 `_state.gates` 与 `stage_gates`。

**顺序硬门（仅 schema 3）**：
`db.state_order`（签核/restate/confirmation 互证）、`pl.exec_order`（执行晚于 brief 且组件未变）、
`cl.state_order`（verify 后才可销账）、`cl.verify_matches_state`（报告 sha 与 state 一致）、
`cl.artifacts`（06 回写产物已登记且 sha 未变）。

**钩子快路径**：`stage_lock` 先读 `_state.json`，`stage_fingerprint`（板文件 + 批次元数据 + 签核/复述/inbox + gates json + demand/ledger 源文件）
匹配则直接使用 `stage_gates`，不 import demand；指纹失效回退到全量门禁。
首次执行/写入落一次 `exec_started` / `write_started`。

**可靠性**：状态/报告/签核全部原子写（temp + `os.replace`）；批次跨进程锁（Windows `msvcrt` / Unix `flock`）；
`state verify` 校验链、计数、last_sha、full_fingerprint；`state rebuild` 从事件重建并重算 gates。
旧批次（schema 1/2）不追溯；`upgrade` 升 v3 时发 `migrate` 事件并把历史事实标记 `legacy`。

## 九、自我迭代（规则生命周期，2026-11-26 补全）

来源：旧项目 B-392 EvolutionEngine + OPA 的“策略即代码/测试/留痕”；原则原样保留：

```
事故/误报 → 候选提案 → 双向验证 → 生效 → 效果追踪 → 降级/退役
P1 无出处不生效（提案必须引用批次/事件/07）
P2 无验证不生效（apply 前必须回归全绿）
P3 双向验证（命中批次 + 干净批次，证明会抓且不误伤）
P4 降级不等于删除（level→off/state=retired，保留 history/incident）
```

**命令**：`demand.py evolve --root <项目根> [--corpus-root <外部根>]... [--since N] [--json] [--apply <id>] [--mark-fp RULE --batch B --reason R] [--mark-tp ...]`。

**真实语料**（`corpus_core.py`，只读）：扫描外部 `_demands` 的 05 预测-实测偏差（排除无偏差/预期内/已解释）、
06 失败/缺陷、07 EX ID；每条 incident 带 `batch/file/line/text/categories`。本会话实测：
`D:/<生产项目>` **312 批 / 136 干净批 / 433 条事故**。

**候选规则**：按类别聚类（cwd_path / old_log_line / count_mismatch / tool_noise 等），
必须满足 **≥3 个独立事故批 + ≥2 个干净批**；候选检测器（keyword/table_row）在干净批
**零误命中**才进入 `pending`，否则标 `rejected_validation` 并留证据。真实语料本次 3 个候选
全部被拒绝——工具不为“有产出”硬凑规则。

**apply 生命周期**（`evolution_core.apply`）：
- `level_change`：demote/promote 已有规则；
- `create_rule`：把通过的候选写成 `evolved:true` + `detector` 的 warn 规则，`demand.py` 的
  `eval_gate` 会执行通用 detector；必须已有双向验证证据；
- `retire_candidate`：只对 `origin=evolved` 且非受保护规则，改成 `level=off`/`state=retired`
  （规则与历史保留，P4 不删除）。
所有 apply 先备份 `gates/*.json`，写 `_evolution/ledger.jsonl`（prev/sha）。

**受保护规则**（禁止自动 demote/retire）：`db.signature`、`db.confirm_evidence`、
`db.confirm_integrity`、`db.confirm_sig`、`db.state_order`、`pl.exec_order`、`cl.state_order`、
`cl.verify_matches_state`、`cl.artifacts`、`cl.judge_required`、`bidu.read`。
受保护规则只允许人工改或 promote（warn→fail）。

**误报/真命中参与判定**：`--mark-fp/--mark-tp` 写入 `false_hits/true_hits`；
demote 需要“缺陷率低 + 误报标记（或零缺陷）”，promote 需要“缺陷率高 + 真命中标记（或 ≥2 缺陷批）”。

**输出**：`_demands/_evolution/`
- `registry.json`：origin/state/level/hits/false_hits/true_hits/protected/history/incidents；
- `proposals.json`：create_rule / demote / promote / retire 候选 + 证据 + status；
- `reports/<ts>.md`：外部语料规模、规则命中、候选双向验证、边界；
- `ledger.jsonl`：mark/apply 的哈希链留档。

不调用 LLM；候选是相关性不是因果；真实语料可以全部拒绝，发布不以“提案数”论成败。

