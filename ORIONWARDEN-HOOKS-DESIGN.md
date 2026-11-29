# orionwarden 钩子 v2 设计：任务上下文总线

版本 v1.0 ｜ 2026-11-21 ｜ 作者 Roger ｜ 工具 orionwarden
状态：设计已获机主确认方向（2026-11-21），ZCode 原型待落地；DSH 由 B 机适配。

---

## 0. 一句话

钩子不再是"拦截器"，而是**任务上下文总线**：在每次工具调用前后，自动完成
**上下文注入 / 方向对齐 / 证据采集 / 窄红线** 四件事，并且**不改写工具调用**。

> **v1.0.0-rc2 阶段锁补丁**：从"全放行"改为"顺序硬拦"——01.5 未签核、02 大纲未过、
> 开工简报未生成、调研计划未填时，钩子只硬拦对应的写/执行/联网调用；读类、批次文档维护、
> `demand.py` 自身命令始终放行。原"不阻塞"只适用于安全软告警，不再适用于流程顺序。

> 原计划 D1「只保留 delete-guard 薄层」据此修订：不是拆除钩子，而是把钩子从"安全判定"升级为"任务总线 + 窄红线"。

## 1. 问题背景（为什么要改，而不是拆）

早期钩子时代已验证的价值：它是唯一能在**每一次**工具调用上自动运行、不依赖模型记性的层。
三族事故的根因不是"有钩子"，而是**钩子运行时契约缺失**：

| 故障族 | 现象 | 根因 |
|---|---|---|
| 宿主崩溃（HUD/DSH） | 装 HUD 被拦到宿主崩溃 | 钩子异常/超时未隔离，把宿主带崩 |
| anchor_missing | 任意目录无策略 → 会话全锁 | 把「策略缺失」当「策略拒绝」，fail-closed 面过大 |
| proc.exec 全阻 | 任务执行全部人肉 | 按能力一刀切，良性执行也被当危险动作 |

因此 v2 的底线：**钩子自身任何故障都不得影响工具调用与宿主存活**；拦截只保留极窄红线。

## 2. 设计原则（硬契约）

1. **透明**：除窄红线外，钩子一律 exit 0；不修改工具参数、不修改工具结果、不重定向。
2. **快**：单次钩子工作 ≤20ms（含解释器启动目标 p99 ≤120ms）；无网络、无交互、无长任务。
3. **不崩**：钩子内任何异常/状态损坏/超时 → 静默放行 + 本地留痕；绝不向宿主抛错。
4. **单一事实源**：任务状态只存放在 `_demands/<批次>/`；钩子不复制策略、不维护第二份真相。
5. **可关**：项目级 kill-switch 文件 `.orionwarden/hooks-off`，无需改宿主配置即可停用。
6. **可观测**：钩子每个决策都落 `_hook_events.jsonl`；Stop 时给出可量化摘要。

## 3. 架构与数据流

```
工具调用
  │
  ├─ PreToolUse ──▶ 载入批次上下文 → 方向/边界比对 → 锚点注入（非阻塞）→ 窄红线（仅危险类 exit 2）
  │
  ├─ [工具执行]  ← 钩子不参与、不等待、不改变
  │
  ├─ PostToolUse ─▶ 证据收件箱（命令+原始输出+rc+时间戳+sha）→ 计数（映射/未映射）
  │
  └─ Stop ────────▶ 收尾摘要（调用映射率、未映射数、板块状态、待签核/待回写项）
```

层级：

- **L0 运行时契约**：超时、异常隔离、kill-switch、熔断、无 stdout 噪音。
- **L1 上下文总线**：SessionStart / UserPromptSubmit / PreToolUse 注入当前批次与方向锚点。
- **L2 证据采集**：PostToolUse / PostToolUseFailure 落原始证据，供 03/05/06 使用。
- **L3 窄红线**：仅删除生产/受保护路径等极窄集合 fail-closed；其余全部软告警。

## 4. 状态模型（单一事实源）

```
<项目根>/
├── .orionwarden/
│   ├── active              # 文本：当前批次名（一条）
│   ├── hooks-off           # 存在即全停（kill switch）
│   ├── hooks.log           # 钩子自身错误（轮转，最多 256KB）
│   └── _hook_state.json    # 计数/最近事件/签核缓存/当前子项（原子写）
└── _demands/<批次>/
    ├── _scope.json         # 任务方向与边界（demand use 生成，可手改）
    ├── _hook_events.jsonl  # 每次钩子事件一行（审计）
    ├── _evidence_inbox.jsonl  # 每次工具调用一行（证据）
    ├── _prompts_inbox.jsonl   # 用户原话逐字副本（01 的事实源）
    ├── _context.md         # 最近一次注入的上下文（不支持注入的宿主降级读取）
    └── _hook_closeout.json # Stop 摘要
```

`_scope.json` schema：

```json
{
  "batch": "P4-HOOKS",
  "goal": "一句话任务方向（来自 01.5 第 1 节）",
  "allow_paths": ["E:/orionwarden"],
  "deny_paths": ["D:/<生产项目>", "D:/<旧项目>", "D:/<测试项目>"],
  "allow_cmd_prefixes": ["python"],
  "boards": ["00", "01", "01.5", "02", "03", "04", "05", "06"],
  "anchor_every": 8,
  "unmapped_warn_ratio": 0.3
}
```

- `allow_paths`：本任务允许读写的范围；范围外的写/执行计为「未映射调用」。
- `deny_paths`：软告警区（写入→告警；删除→红线）。
- 未映射调用只做统计与提醒，**不拦截**。语义漂移无法机器判定，由「方向锚点」周期性注入兜底。

## 5. 8 板块 × 钩子映射

| 板块 | 钩子点 | 钩子做什么（全部非阻塞） | 机器产物 |
|---|---|---|---|
| 00 必读核销 | SessionStart / 首次 PreToolUse | 注入项目规则摘要；未核销项提醒（从 00 的 `文件@L行` 解析） | `_hook_state.json` 核销状态 |
| 01 需求原文 | UserPromptSubmit | 用户原话**逐字**追加到 `_prompts_inbox.jsonl`（带时间戳+sha256） | 原文副本（写 01 时逐字取用） |
| 01.5 需求对标 | Stop / 进入 02 前 | 未签核 → 下一步动作前注入「待签核」提醒；检测签核行后解除 | 签核状态缓存 |
| 02 拆解 | PreToolUse | 注入当前子项与边界；写入范围外 → 软告警；依赖序提醒 | 调用→子项映射（粗粒度） |
| 03 定位证据 | PostToolUse | 命令/参数/原始输出/rc/时间戳入证据收件箱（截断 8KB，全文 sha） | `_evidence_inbox.jsonl` |
| 04 外部先例 | WebFetch/搜索前后 | 注入四要素清单；本会话无取回却声称「已核验」→ 提醒 | 先例台账（提醒记录） |
| 05 方案与预验证 | 执行类调用前后 | 预测表缺失 → 软告警；实测结果自动追加到结果日志 | 预测-实测草稿 |
| 06 验收销账 | Stop | 调用映射率/未映射数/未回写项/人工项汇总 | `_hook_closeout.json` |
| 横切 | 所有调用 | delete-guard 窄红线；方向锚点每 N 次注入；kill-switch | `_hook_events.jsonl` |

## 6. 宿主适配

### ZCode（本次原型宿主，契约已实测）

- 配置：`~/.zcode/cli/config.json` → `hooks.events.<Event>[]`；`type=process`，`command`+`args`，`timeoutMs`。
- 事件：`SessionStart / UserPromptSubmit / PreToolUse / PermissionRequest / PostToolUse / PostToolUseFailure / Stop`。
- 载荷：stdin JSON（`tool_name`、`tool_input`、`cwd` 等，Claude Code 家族形态）；`PreToolUse` 可返回 `hookSpecificOutput.permissionDecision`（allow/ask/deny），阻断协议 `exit 2`。
- 注入：`hookSpecificOutput.additionalContext`（SessionStart/UserPromptSubmit 优先）；不支持时降级写 `_context.md`。
- 安装：项目级 `.zcode/settings.json`（若宿主支持）优先；全局安装需机主批准（本项目纪律：不擅自改机主既有配置）。

### DSH / DeepSeek harness（B 机适配）

- 事件齐备（含 `SessionStart / UserPromptSubmit / PreToolUse / PostToolUse / PostToolUseFailure / Stop / PreCompact / SubagentStop / Notification`）。
- 注意：当前 DSH 版本不派发 Claude 钩子事件（`.claude/hooks.json` 需 Bridge 插件）；
  稳定路径是观察插件的 `ctx.tools.guard()`——宿主对**每次**工具调用都会询问，单调 guard。
- 适配做法（二选一）：
  1. **插件路径（推荐）**：在 guard 内调用 `orionwarden_hook.py --event PreToolUse` 的 `handle()`，不阻塞返回；PostToolUse 用 DSH 事件接证据。
  2. **Bridge 路径**：装 `@deepseek-ai/dsh-hooks-claude-code`，用 `.claude/hooks.json` 注册同一脚本。
- 载荷归一化：事件名/字段大小写各家不同，钩子入口统一做别名解析（见 `hooks/orionwarden_hook.py` 的 `normalize()`）。

### 其它宿主（WorkBuddy/Qoder）

- 降级模式：只做 `SessionStart` 上下文文件 + `PostToolUse` 证据采集（若事件可用）；
  无注入能力时以 `_context.md` 为事实源，由 agent 在关键节点读取。

## 7. 非阻塞 / 透明契约（验收硬指标）

| 指标 | 阈值 | 验证方式 |
|---|---|---|
| 钩子工作时间 | ≤30ms（p99） | `tests/hook_sim.py` n=200（A 机 p99 13.9ms；B 机 21.5–23.3ms） |
| 含解释器启动 | ≤250ms（p99，冷启动）；`-S` 下目标 ≤120ms | 子进程实测（A 机 89–147ms；B 机 94.4ms） |
| 对工具调用的改变 | 0（除窄红线） | 测试断言 exit 0 + 无 stdout 决策字段 |
| 宿主存活 | 100%（含异常/损坏/kill switch） | 故障注入用例 |
| stdout 噪音 | 仅允许的 JSON；其余为空 | 测试断言 |
| 状态损坏 | 放行 + 日志 + 自动重建 | 损坏 `_hook_state.json` 用例 |

> 延迟说明（B 机受控实验）：瓶颈是 `_hook_state.json` 的「读—改—写」——刚写的文件被下一个进程读会在 B 机触发实时扫描 ~14ms。
> 当前以阈值 30ms + 双机实测记录；状态双缓冲（a/b 轮换）列为优化项，不阻塞 v1.0。
> 窄红线跨面：`Bash/pwsh`、`run_code`（JS 删除 API）、`desktop_launch/sequence`（合成命令）、
> `mcp__*` 删除类工具（工具名 + path 参数 + deny 路径）均纳入同一红线判定。

**窄红线（唯一允许 exit 2 的集合）**：删除 `deny_paths` 下的内容（含 `D:/<生产项目>`、
`D:/<旧项目>`、`D:/<测试项目>` 与项目 `.git`）、批量递归删除根目录。其余一切（读、写、执行、
网络）最多软告警。

**证据采集策略（默认 `capture=commands`）**：只收命令类输出；`Read/Glob/Grep` 只留
路径 + sha + 大小，不收文件内容；密钥/私钥模式自动脱敏；敏感文件名（`.env`/`credentials`/
`*.pem` 等）不落内容；单文件超过 4MB 自动轮转为 `.1`。`capture=all` 可开全量（自担风险），
`capture=off` 关闭采集。

## 8. 跑偏检测（可机器化部分）

1. **范围**：`allow_paths` 内的调用 = 映射；显式引用范围外路径 = 未映射（计数）；
   **无路径引用的命令（echo/ls/pwd…）视为中性**，不参与跑偏统计（避免误报，2026-11-21 实机修正）。
   **只读工具（Read/Glob/Grep）与 `neutral_paths`（`~/.zcode`、`~/.claude` 等 agent 基础设施）
   同样视为中性**——读文档/读记忆不等于方向漂移，只有写/执行越界才告警。
2. **锚点**：每 `anchor_every` 次调用注入一次「批次 + 目标 + 边界 + 未映射率」。
3. **收尾**：Stop 报告 `unmapped_ratio`；≥阈值只提醒，不判罪、不拦截。
4. **语义层**：不做机器判定（避免误杀）；由 01.5 签核 + 人工验收承担。

## 9. 与 demand CLI 的关系

- `demand use <批次>`：写 `.orionwarden/active` 并生成 `_scope.json`（goal 取 01.5 第 1 节，allow=项目根，deny=生产红线）。
- `demand check`：质量门（事实源）；钩子**不重复实现**门禁判定，只读 `_gate_report.json` 做提醒。
- 钩子永远不调用 `demand check`（避免每次工具调用都跑校验，违反性能契约）。

## 10. 回归门（Phase 4 验收）

1. 10 个模拟事件用例（SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/Failure/Stop/异常/损坏/kill switch/窄红线）。
2. 宿主存活：钩子抛异常、状态损坏、超时注入 → 宿主调用仍正常返回。
3. 非阻塞：良性调用 exit 0、无决策字段、延迟达标。
4. 证据：PostToolUse 落盘含命令/输出/rc/时间戳/sha。
5. 跑偏：范围外写操作只软告警；未映射率进入 Stop 摘要。
6. 安装回归：ZCode 7 事件真实喂载荷（B 机的 DSH 对应 guard 路径），任一 host 非零退出即红。

## 11. 分阶段落地

- **P4.1（本机，已完成原型）**：设计 + 钩子脚本 + 模拟测试；不改全局配置。
- **P4.2（B 机）**：按本文档适配 DSH；事件/字段差异回传 A。
- **P4.3（需机主批准）**：ZCode 全局安装（config 合并、备份、可一键回滚）。
- **P4.4**：真实任务连续跑 2-3 批，观测误报与延迟，再决定是否扩大红线集。

## 12. 风险与不做的事

- 不做：全局默认拦截、弹窗/确认、语义判定、网络调用、修改工具参数、写宿主配置。
- 风险：钩子每调用一次启动解释器的固定开销（Windows ~50-100ms）→ 若实测算力敏感，可换常驻小进程（另案）。
- 风险：多进程并发写 jsonl 的丢行 → 证据为 best-effort；关键数据以 demand check 落盘为准。
- 风险：锚点注入可能被宿主忽略 → 降级 `_context.md` 兜底，不假设注入成功。
- 残余风险（v1.0 已登记）：①`run_code` 内部 `tools.*` 是否经过宿主 guard 由 DSH 决定，钩子本体已做代码级删除扫描作为纵深；
  ②MCP 删除类工具若工具名不含 delete 语义或参数不带路径，无法静态判定 → 需审批/登记，不做默认拦截。
