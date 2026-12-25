# orionwarden

> **让普通人在普通大模型上，也能稳定拿到接近顶级的任务交付。**

orionwarden 是一套跑在 AI 编码助手里的**任务交付护栏**：你把需求说清（通常是中文口语），
中间的澄清、对标、拆解、调研、方案对比、取证、验证与经验沉淀由 AI 代跑、由机器门禁逐条校验，
**顺序也被工具锁死，不靠自觉**。

`v1.0.0-rc4` | MIT-FC 1.0 | Python 3.10+，零第三方依赖 ｜ Windows 实测；Linux 实测
（Docker `python:3.12-slim`，13 套件 rc=0）

[![MIT-FC 1.0](https://img.shields.io/badge/license-MIT--FC%201.0-C05F3C)](https://fuck-claude.vercel.app/license)

## 一分钟体验（免 key）

```bash
python scripts/quickstart.py --demo
```

不用 API key：脚本真实写一份报告、演示「等待审批」状态、给出产物指纹，
全程不代签——真实流程在此停下等你回复「确认」。公开验收记录见
[docs/validation.md](docs/validation.md)（含未覆盖声明）。

## 把它丢给你的 AI

不用自己装调试。把下面这句话复制给你的 AI，先让它分清自己是哪种宿主：

```
请把 https://github.com/orionwarden/orionwarden 装进你自己：
1) 先只读看 README、hosts/ 宿主规格和 scripts/install.py，
   告诉我你打算改什么，等我确认后再动手；
2) 如果你是 ZCode：克隆后运行 python scripts/install.py
   （装 skill/command + 6 个钩子，阶段锁硬拦；改全局配置前提醒我完全退出 ZCode）；
3) 如果你是 Codex / Cursor / Muse：不要跑默认安装（那只装进 ~/.zcode）。
   克隆后运行 python scripts/install.py --host <你的宿主> --home <项目根>，
   装 adapters/ 适配包；没有宿主钩子时如实告诉我：
   阶段锁靠纪律加 demand.py 门禁校验，不是硬拦；
4) 如果你是 DSH：按 dsh/README.md 走插件包（只公告安装位，不拦截）；
5) 装完跑 python demand.py doctor 自检，再跑 python scripts/quickstart.py --demo，
   把复述原样贴给我看，不要替我确认。
要求 Python 3.10+，零第三方依赖。
```

你只做两次决定：需求复述确认、终验收。中间 AI 代跑、机器门禁逐条校验。

---

## orionwarden 是什么

一个装进 ZCode / DSH 的任务交付护栏，三件套：

| 组成 | 说明 |
|---|---|
| `demand.py` | CLI 入口（实现分 demand_common/gate_defs/boards/gates/cli 五模块同目录分发）：9 板块门禁 + 统一证据引擎（stdlib 零第三方依赖） |
| 6 个钩子 | 上下文注入 / 证据采集 / 阶段锁硬拦 / 窄红线，安装脚本一键装进宿主 |
| `/orion` 入口 | 在 ZCode 对话里说需求即启动整套流程；不装 ZCode 时 CLI 可独立使用 |

**你只做两次决定**：需求复述确认和终验收；中间全部由 AI 代跑、机器门禁逐条校验。

---

## 它防的是三件事

大模型不缺"会做"，缺的是把任务**作对**的纪律：跳过澄清、事后补写预测、自称已核验、
拿"写得像"交差。orionwarden 和 superpowers 是同一类工具——**都用外部结构倒逼大模型把任务
作对**；区别在手段：superpowers 用技能和方法论逼，orionwarden 用机器门禁逼——每条规则都有
FAIL/WARN 判据、都能跑命令验证，逼不出来就亮红灯，不靠模型自觉。

具体防的是三件事：

1. **AI 执行任务时不管宿主死活**，直接操作导致宿主崩溃；
2. **执行的任务程序崩溃**；
3. **AI 写脚本手滑，散掉本来很重要的资料**。

护栏先长出来，随后才是任务编排、需求拆解、外部先例、事后验证等板块。
九块板合起来是一件事：**让交付可验证、可复跑、可回滚，让"写得像"过不了门。**

---

## 安装

要求：Python 3.10+（Windows 推荐 3.12），零第三方依赖。

```bash
# 1. 取代码
git clone https://github.com/orionwarden/orionwarden.git
cd orionwarden

# 2. 预览将装入的东西（skill/command + 6 钩子，自动备份，可放心试）
python scripts/install.py --dry-run

# 3. 正式安装（改全局配置前请完全退出 ZCode）
python scripts/install.py

# 只试 CLI 不装钩子 / 卸载
python scripts/install.py --no-hooks
python scripts/install.py --uninstall
```

装完重启 ZCode，`/orion` 即可用；钩子状态随时可校验：`python scripts/hooks_admin.py verify`。

### 插件方式安装（推荐）

orionwarden 已是标准 ZCode 插件（`.zcode-plugin/plugin.json`）：

1. **Settings → Plugin Management → Discover**，点 **`+`** 添加第三方市场：
   `https://github.com/orionwarden/orionwarden-marketplace`
2. 在市场里找到 **orionwarden**，点击安装；
3. 重启 ZCode，`/orion` 即可用。

> 克隆市场仓遇网络问题时，ZCode 走 `ZCODE_HTTP_PROXY` 环境变量；也可以退回上面的 clone + install.py 方式。

## 如何调用

**方式一（推荐日常）：ZCode 对话里直接说需求**

```
/orion 把客户名单去重：重复=手机号相同，保留最新一条，输出 Excel
```

AI 自动走完：澄清扫描 → 复述给你确认 → 大纲 → 调研计划 → 方案对比 → 执行 → 产物验证 → 销账；
你只在两个点上拍板：复述确认、终验收。

**方式二：不装 ZCode，命令行直接调**

```bash
python demand.py init MY-001 --root ./proj --title "客户名单去重"
python demand.py restate MY-001 --root ./proj    # 复述贴给用户，等「确认」
python demand.py confirm MY-001 --root ./proj --name Roger
python demand.py check MY-001 --root ./proj --strict   # 9 板全绿 rc=0
```

单测小修不必走全流程，走统一证据引擎（见下节）。

### 第一次使用：从口语到第一次确认（首个价值点）

首个价值点不是完整交付，而是**你第一次看到 AI 把你随口说的中文翻译成精准需求，并回复「确认」**。
不需要学九板块；路径就是：

```bash
# 已安装 orionwarden 后，直接看演示（不代签）：
python scripts/quickstart.py --demo
# 输出会包含 decode 候选 + 完整复述 + elapsed_s；最后一行 NEXT=请用户回复「确认」
# 用户回复确认后，才跑 demand.py confirm；quickstart 不会替你签。
```

在 ZCode 里更直接：`/orion 把客户名单去重，重复手机号保留最新一条，顺便按地区分表，输出 Excel；每天跑批前用，别动原来的文件，快一点。`
AI 会先 `decode` 出“顺便/跑批/原来/快一点”这些口语坑位，再翻译成原子需求，最后给你完整复述。
“10 分钟”是概念目标（首次需求对标 → 你打出确认），不是硬 SLA；实际耗时用 `quickstart` 记录。

---

## 核心功能

### 1. 中文需求对标语法（01.5 板）——本工具最不一样的地方

中文口语需求天然含糊："要快""好看""像 XX 那样""要炫"。orionwarden 把「把需求对齐」
做成一套**机器可查的语法**，每一步留痕、逐条可核验：

| 机制 | 做什么 |
|---|---|
| **中文口语解码** | `demand.py decode` 先把口语里的省略/指代/黑话/隐含约束/模糊量词/委婉/歧义列成候选；01.5 逐条写“原话→字面→真实意图→精准化表述→依据”，`db.decode` 校验，禁止把“优化一下/要快”原样抄回去 |
| **9 类澄清扫描** | 功能范围与行为 / 领域与数据模型 / 交互与 UX 流 / 非功能质量（性能·可靠·安全·合规）/ 集成与外部依赖 / 边界与失败处理 / 约束与权衡 / 术语与一致性 / 完成信号——逐类标 Clear / Partial / Missing，只把非 Clear 项摆上台面 |
| **最多 5 问规范** | 非 Clear 项按（影响 × 不确定度）排序；一次只问一个，每问附一句"为什么重要"，并给**推荐选项 + 理由**；你回字母或一句 "yes" 就能拍板，不空转提问 |
| **术语先搜后确认** | 专有名词、竞品名、效果词（"像 XX 那样"）由 agent **当场搜索**，给你权威解释 + 来源 URL + 量化效果规格，再确认"是这个意思吗"——先例是 agent 替你找的，不是让你自己找 |
| **需求原子 + 模型自检** | 解码结果必须落成 ≥3 条可验收原子（谁/场景/动作/对象/产出/验收/执行语义）；每个原子写“如果让我执行，我会怎么做”，模型读不懂的点必须变成 `[待澄清]` 或显式假设（`db.atoms`/`db.model_ready`） |
| **四维复述（完整不截断）** | ① 我理解你要什么 ② 我理解你不想要什么 ③ 验收标准 ④ 疑点与处理——整段输出，不再每维只取第一行；后面附解码/原子/模型自检摘要 |
| **开工简报卡片** | `brief` 生成 5 段用户卡片（要什么/不要什么/验收/怎么做+选哪个/风险回滚），必须整段贴到对话；`use` 校验卡片指纹，缺失/被改拒绝执行 |
| **原话锚定 + 签核证据链** | 你的原话逐字 + SHA 存档；签核由工具只认**本会话**里你真实回复的"确认"（否定句/疑问句/犹豫句一律不算），不许手写、不许代签 |
| **验收冻结** | 签核后验收标准冻结；之后任何改动必须新增「变更#N」留痕行，否则门禁告警 |

### 2. 九板块机器门禁（133 条规则，运行时实测 81 FAIL / 52 WARN）

| 板块 | 一句话判据 |
|---|---|
| 00 必读核销 | 文件@行号真实存在，且钩子证明 agent 真的读过 |
| 01 需求原文 | 你的原话逐字比对（SHA 锚定）；验收标准含量化 |
| 01.5 需求对标 | 中文口语解码 + 9 类澄清 + 术语先搜后确认 + 需求原子 + 模型自检 + 四维复述 + 签核（唯一硬停） |
| 02 拆解 | 子项四要素 + 依赖无环；空话子项告警 |
| 03 定位证据 | 每条断言带命令 + 原始输出，可核验 |
| 04 外部先例 | "已核验"必须有本会话联网记录，自称核验不算 |
| 05 方案与预验证 | 预测列先于实测列、先于执行（快照比对防事后补写）；成本列须含可解析量级；回滚可执行 |
| 06 验收销账 | 实测读数 + 产物级验证 + `close --rerun` fresh 重跑 |
| 07 经验回流 | 教训四要素 + cue/lesson/evidence/confidence/领域五字段；同项目经验索引，init 按领域/cue 注入新批次 00（上限 5 条） |

### 3. 阶段锁：顺序被工具锁死

- 01.5 未签核 → **禁止写项目代码、禁止执行**（唯一硬停，`check --stage 02` rc=1）；
- 02 大纲未过 → 禁止写；04 调研计划未填 → **禁止联网**（WebSearch/WebFetch 被钩子拦下）；
- 05 开工简报未生成 → 禁止执行。

默认 fail-open（钩子异常时放行 + 显式告警）；`ORIONWARDEN_FAIL_CLOSED=1` 时门禁不可判即拒绝。

### 4. 统一证据引擎（单测小修的默认通道）

小修不必逐板写 02–07：`evidence init` 复现 + 定位（抓 traceback、import 候选、快照基线）→
只改源码 → `evidence finish` 验证 + 渲染。一次取证，多处渲染：

```bash
python demand.py evidence init MY-002 --root <项目> --test "python run_test.py" --test-file test/test_x.py
# 读 _demands/MY-002/_context.md，只改源码
python demand.py evidence finish MY-002 --root <项目> --root-cause "<一句话根因>" --impact-cmd "python run_test.py"
```

- **反作弊**：测试文件 sha、无新增/删除文件硬拦；AST 比对公开 API + 仓内引用——函数改名而调用方未同步直接 FAIL；
- **回滚自包含**：由 diff 反向生成，不依赖批次备份；
- **正确性阶梯**：L0–L3/L6 默认；L4 规格测试、L5 对抗验证、L7 独立签收按风险开启。

V3 十题试点：模型调用 26.6（旧 148.8）、墙钟 105s（旧 843s）、defects 0/10。

### 5. 产物级验证 + 独立裁判（可选）

`demand.py verify` 按交付形态跑产物检查（CLI/数据/服务读命令与期望 rc，UI 验截图），
报告落 `_verify_report.json`；`demand.py judge` 调你配置的第二个模型只读关键材料给
accept/reject——未配置只告警，配置后 reject 即红，`policy {"require_judge": true}` 可升为硬门。

### 6. 状态账本（哈希链）

`_events.jsonl`（哈希链，唯一事实源）+ `_state.json`（物化视图）+ `_artifacts.json`（产物登记）；
`demand.py state <批次> verify/rebuild` 可校验、可从事件重建。状态与正文矛盾时门禁红。

### 7. 全局批次：批次放任意目录

批次可放在任何目录（不要求与当前项目同根），全局注册表登记；钩子按会话工作目录把你的
原话路由进对应批次。**签核不要求批次与项目同根，阶段锁仍按项目根生效。**

### 8. 自我迭代（evolve）

`demand.py evolve` 从真实批次语料生成规则升降级候选；候选必须过「≥3 个事故批 + ≥2 个干净批
零误伤」双向验证才能落地；签核/状态机/产物验证类受保护规则禁止自动降级。不调 LLM、
不为"有产出"硬凑规则——真实语料可以全部拒绝候选。

### 9. 窄红线

钩子只拦「删除受保护路径」类破坏性操作（含 run_code / desktop / mcp 跨面），其余操作不卡——
护栏管住最危险的一步，不接管你的全部工作流。

## 深度适配两个运行时

orionwarden 不是纸上设计：它在 **ZCode** 与 **DeepSeek Harness（DSH）** 两个真实 agent 运行时里
双机对抗着长出来——每一条门禁背后基本都对应一次真实事故或一次被抓住的"文字戏"。

### ZCode（A 侧主力，实机验证）

- 6 个钩子（SessionStart / UserPromptSubmit / PreToolUse / PostToolUse / PostToolUseFailure / Stop）
  + 2 个 delete-guard：上下文注入（当前阶段/需求要点/子项归属）、证据采集、阶段锁硬拦、
  窄红线、05 执行前快照，全部在钩子内完成、不阻塞交互。
- 安装（**改全局配置前请完全退出 ZCode**）：

  ```bash
  python scripts/hooks_admin.py install
  python scripts/hooks_admin.py verify     # 期望 orionwarden=6
  ```

- 钩子契约测试 `tests/hook_sim.py` 31/31；ZCode 实机在跑。

### DSH（B 侧，插件 guard）

- DSH/PTC 模式存在内层 `run_code` 工具调用，进程式钩子收不到——B 机实证唯一可行路径是
  **插件 guard**（`tools.guard` 能看到每次内层调用）。
- observe 插件已装（`observe-guard.jsonl` 记录内层调用）；B 机 DSH 回归 36/36、p99 ≈ 22ms。
- 内层拦截/红线 v1.1 补齐（当前外圈钩子 + observe 已覆盖大部分）。

#### DSH 安装（插件包 orionwarden-dsh）

DSH 的插件 = npm 包 + cordis bundle（`package.json` 声明 `dsh.bundle.patch`），安装器是 pnpm。
本仓 `dsh/` 即该包，已发布到独立仓库 `orionwarden/orionwarden-dsh`：

```bash
# 方式一：git spec（推荐，无需 registry）
dsh plugin add github:orionwarden/orionwarden-dsh

# 方式二：一键 tarball（Release 资产，带 sha256）
dsh plugin add https://github.com/orionwarden/orionwarden-dsh/releases/download/v1.0.0/orionwarden-dsh-1.0.0.tgz
```

装完重启 DSH，插件列表出现 **orionwarden-dsh**。工具根目录用插件 `config.home` 或环境变量
`ORIONWARDEN_HOME` 指向含 `demand.py` 的目录。

> v1 只提供安装位与环境公告（`ctx.get('orionwarden')`），不注入工具、不拦截调用；
> 工具/内层 guard 注入是 v1.1（见 `dsh/README.md` 已知限制）。
> 若自建 npm 源：DSH 市场的「自定义地址」接受私有 npm 源 URL（`http(s)://…`），凭据放 `~/.npmrc`。

## 命令

| 命令 | 作用 |
|---|---|
| `init <批次>` | 生成 9 板块骨架（新批次自动带 `features=decode_v1`） |
| `decode <批次> [--limit N]` | 从 01 原文列中文口语坑位候选，供 01.5 解码表 |
| `restate <批次>` | 输出完整四维+解码/原子/自检摘要；并激活本批，保证「确认」进对 inbox |
| `confirm <批次>` | 只接受本会话用户真实回复的「确认」，落签核证据链 |
| `brief <批次>` | 生成 5 段用户简报卡（`_brief_card.md`）并输出到 stdout |
| `check <批次> [--stage 02] [--strict]` | 门禁校验（默认告警；`--strict` rc=1；`--stage 02` 签核硬停） |
| `status` | 批次总览 |
| `use <批次>` / `off` | 激活/停用当前批次（钩子上下文总线） |
| `adopt <批次>` | 旧批次迁移：补 01.5（不伪造签核） |
| `abandon <批次> --reason` | 废弃批次：check/close 跳过，文件保留可溯源 |
| `probe <批次> --id E1 -- <命令>` | 固化命令 + 原始输出 + rc + sha + 耗时 |
| `table <批次> [--from-probes] [--write]` | 预测-实测对表 |
| `close <批次> [--rerun]` | 销账检查；`--rerun` fresh 重跑验收命令 |
| `verify <批次>` | 产物级验证（CLI/数据/服务/UI 分形态） |
| `judge <批次>` | 独立裁判（第二模型 accept/reject） |
| `evidence init/finish/status` | 统一证据引擎 |
| `state <批次> [show|verify|rebuild]` | 状态账本查看/校验/重建 |
| `evolve --root <项目根>` | 规则生命周期候选与升降级 |

## 测试

```bash
python tests/counterexamples.py     # 20/20（8 结构 + 8 剧场反例）
python tests/hook_sim.py            # 31/31（钩子契约、跨面红线、证据安全）
python tests/p0p1_fixes.py          # 78/78（阶段锁/大纲/签核/产物验证/独立裁判）
python tests/decode_brief.py        # 17/17（口语候选/三表门禁/完整复述/卡片指纹/quickstart）
python tests/ledger_state.py        # 20/20（事件链/状态机/重建）
python tests/meta_consistency.py    # 43/43（版本/规则矩阵/SKILL↔command/CI）
python tests/lf_borrow.py           # 22/22（LoopForge借鉴：rework/inbox/成本/预设/指纹/路由）
python demand.py check P1-DEMAND-CLI --root . --strict   # 夹具 8/8
```

20 套夹具 CI 串行全绿；发布证据为干净包复跑 13 套逐套 rc=0；CI：`.github/workflows/ci.yml`（Windows + Linux，Python 3.10/3.11/3.12 矩阵）。

## 盲测报告（本仓库公开的全部评测数据）

P1-C 全量盲评（2026-11-28）：18 个真实任务 × 三臂（orionwarden / superpowers / 裸模型），
三个外部模型独立评分，各 18 行，**全部 0 缺陷**。

- 全量总分（/450）：orion 423 / superpowers 226 / control 226 —— 差距主要来自
  "有无验证报告"这一结构性因素；
- **code-only 主表口径（correctness+minimality，/180）：orion 167 / superpowers 149 / control 148**；
- 报告原文与评分见 `eval/p1cf_blind/`。

对外引用一律以 code-only 为主表口径，不写成质量倍数。

## 目录（公开仓库范围）

```
demand.py / corpus_core.py / evidence_core.py / evolution_core.py / ledger_core.py / trajectory_core.py
                              # 单文件 CLI + 证据/语料/演化/账本核心（stdlib，零第三方依赖）
templates/                    # 9 板块模板（01.5 即中文需求对标语法全文）
gates/                        # 9 份门禁配置（fail/warn/off 可调）
hooks/                        # 任务上下文总线（单文件钩子 + run-hook）
scripts/                      # 安装器 / 钩子管理 / 发布打包与校验
tests/                        # 20 套夹具：反例/钩子/账本/证据引擎/元一致性
skills/ commands/             # ZCode 技能与 /orion 入口
.github/                      # CI（Windows+Linux，Python 3.10-3.12）
eval/p1cf_blind/              # P1-C 全量盲测报告包（三臂 × 6 题，候选报告 + 评分）
eval/benchmark/               # 可复跑基准任务集 v1.0.0（三臂管线 scripts/eval_run.py）
eval/probe_pilot/             # 探针档试点夹具（两候选真跑对比）
_demands/P1-DEMAND-CLI/       # 测试引用的公开夹具批次（历史 schema，8 板）
README / CHANGELOG / LICENSE / ORIONWARDEN-ARCHITECTURE.md / ORIONWARDEN-HOOKS-DESIGN.md
```

内部过程记录（内部批次、交接/复盘文档、带臂标签的评分数据、dogfood）不在公开仓库内。

## 已知限制

1. DSH/PTC **内层拦截未实现**：进程式 hook 收不到 `run_code` 内层调用；外圈钩子 + observe
   插件已覆盖大部分，内层拦截/红线 v1.1 用插件 guard 补齐；
2. MCP 无路径的破坏性工具不在窄红线覆盖内（纵深防御：钩子扫代码文本）；
3. `ex.consumed` 为文本级/同仓校验；`ex.actionable` 存在"点名式"软绕过（warn 级引导，登记不修）；
4. `pl.time` / `req.verbatim_sha` 依赖钩子产物，无钩子环境自动降级（不误伤）；
5. 平台：Windows 实测；Linux 实测（Docker python:3.12-slim，2026-11-28）；macOS 未测；
6. 全局注册表与批次 inbox 同一信任模型（本机可写者即可伪造）——它防误归属，不防伪造；
   签核另有正文/sha 自洽、来源、可选 HMAC；**自洽的本机伪造仍可绕过**，除非密钥不落在同机；
7. 独立裁判不内置：需自行配置第二个模型；裁判质量取决于该模型，不等价于人工验收；
8. 状态账本哈希链只防无意改动/低成本篡改；本机可写者仍可重写整条链——不宣称第三方证明；
9. 默认 fail-open；需要硬拒绝请设 `ORIONWARDEN_FAIL_CLOSED=1`；
10. 多文件命令不是跨文件事务：崩溃可能留下需 `state rebuild` 修复的状态（门禁会红，不静默通过）；
11. evolve 候选规则来自相关性不是因果；受保护规则禁止自动降级/退役；真实语料可以全部拒绝候选；
12. 盲评口径见上——code-only 为主表，不写质量倍数。

## 发布状态

v1.0.0-rc4（2026-11-28）：P1-C 全量 18/18 defects=0；三模型全盲已回（数字见上）。
工程状态：已 commit/tag（`4c680ec`），干净包 22/22，Linux 首跑通过。
公开范围：代码 + 文档 + 盲测报告；内部过程记录（内部批次/交接/评分原始数据）不公开。

## LICENSE

[MIT-FC 1.0](LICENSE) © 2026 Roger

基于 MIT，排除 Anthropic, PBC 及其关联方、爬虫与模型训练/蒸馏；属 source-available 协议，非 OSI 批准的开源协议。
