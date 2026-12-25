# Changelog

## 未发布（2026-12-25，LF-BORROW-001：LoopForge 借鉴八项，全部冷路径）

借腾讯 LoopForge 机制不借平台形态；新逻辑集中 `demand_borrow.py`
冷路径模块，`demand_cli` 函数内懒加载，**钩子零改动、热路径零增量**：

- **R1 免 key demo 闭环**：quickstart 真实脚本写报告→演示等待审批→
  产物指纹，不代签；README 顶部一分钟体验段。
- **R2 rework + stale**：`demand.py rework --to <板> --reason` 账本留痕，
  旧验收标 stale 不进销账（close 拒绝），重跑 verify 解除。
- **R3 inbox + 依赖**：`demand.py inbox` 按待签核/阻塞/可开工/待验收
  分组；`init --depends A,B` 声明批次依赖。按需扫描，不挂钩子。
- **R4 公开验收页**：`docs/validation.md` 验收矩阵+已知边界+未覆盖
  声明，三臂真实跑分如实标未跑。
- **R5 成本口径全套**：上报优先、占位 0 归一、token 分项、覆盖率、
  未知≠免费、价表版本+核价日期（`_usage.jsonl` → `_cost.json`）。
- **R6 模板预设**：`init --preset bugfix|feature|docs` 只读蓝本复制
  进批次 `_preset.md` 可改。
- **R7 安全三件**：签核配置指纹（confirm/brief 记录、check 比对 WARN）、
  close 未推送告警、命令级批次锁（账本锁可重入）。
- **R8 条件跳板 + join**：05 声明标签跳板、brief 求值落 `_routing.json`
  （核心板永不跳）；verify 汇合判据 all_success/min_one_success。
- 新增 tests/lf_borrow.py（22 断言）进 CI，套件数 19 → 20；规则数不变。

## 未发布（2026-12-25，第 3 期：demand 拆分、多宿主适配、并行语义与演化语义通道）

四期路线最后一期。默认路径行为不变，旧批次不追溯：

- **E1 demand 拆分/去全局/单一事实源**：`demand.py` 拆为同目录五模块
  （demand_common 基础设施与 CheckContext、demand_gate_defs 门禁定义
  单一事实源、demand_boards 九板块检查、demand_gates 评估/报告、
  demand_cli 命令/argparse），`demand.py` 保留入口并再导出全部旧名字，
  命令面与安装路径不变（--help 与拆分前逐字一致，新增 doctor 除外）。
  `_CURRENT_BATCH/_CURRENT_SCHEMA` 可变全局改为 contextvars
  CheckContext 显式传递，可重入。`GATE_DEFS_DATA` 为规则唯一手写定义，
  gates/*.json 为生成物，`gate_json_drift()` 校验、meta 断言防漂移。
  分发形态：仓库克隆整目录（install 只装 skill/command/钩子并引用
  本体目录），发布打包清单已含五模块。
- **C1 HostSurface + 多宿主适配 + doctor**：`hosts/*.json` 宿主规格
  单一事实源（配置根/目录/钩子事件/工具名/常驻上限/静默失效/能力等级），
  install/hooks_admin/doctor 共用。新增 adapters/codex、adapters/cursor、
  adapters/muse 适配包（scripts/gen_adapters.py 生成），能力如实分级：
  ZCode hook 硬拦，Codex/Cursor/Muse 纪律档（无钩子硬拦，不宣称等效），
  DSH announce。`install.py --host codex|cursor|muse` 分流安装，
  不再误写 ~/.zcode；README 一键安装段宿主分流与实际路径对齐。
  新增 `demand.py doctor` 只读自检（规格/接线/触发行/引用/预算，
  失败给可操作修复建议）。
- **A3 02 并行语义**：子项表可选「并行组」「写文件」列；同组写同一
  文件 `bd.parallel_conflict`、组内依赖假并行 `bd.parallel_dep`
  （均 WARN，无此列旧批次不判）；钩子事件子项归因补齐。
  orion 只记账校验、不建调度器，调度由宿主子代理负责。
- **B3 evolve 语义提案通道**：`evolve --semantic` 可选 LLM 编辑器，
  默认关、未配置明确提示不静默降级；配置
  `_demands/_evolution/semantic.json`（editor_cmd argv 不经 shell），
  默认排除 MIT-FC 排除方（anthropic/claude 标识命中即拒绝）；
  材料（incident 样本+经验教训）脱敏后外送、敏感代码不外送；
  提案与统计提案同构，仍双向验证 + 人工 apply，受保护规则不变，
  无证据提案自动拒绝。真实模型调用不在本期执行，假编辑器冒烟。
- 规则总数 131 → 133（81 FAIL / 52 WARN）；新增 tests/phase3.py
  （24 断言）进 CI，套件数 18 → 19；meta_consistency 58 → 61 断言。

## 未发布（2026-12-25，第 2 期：统一轨迹、探针真跑与评测管线）

默认路径（标准档）成本与行为不变，探针档默认关、逐任务显式开启：

- **B4 统一轨迹**：新增 `trajectory_core.py`，五源日志（账本/钩子/
  证据/探针/门禁）归一为统一事件（ts/source/kind/actor/summary）；
  `demand.py trajectory export` 导出 JSONL + 人读渲染
  （[ACTION]/[OBSERVATION]/[ERROR]，截断显式标记），`--redact`
  窄规则脱敏（绝对路径/密钥样式，分享前仍须人工过目）；
  `trajectory compare` 两批次/两候选对比（计数/耗时/门禁/探针差异，
  只陈述事实不判优劣）。corpus/evolve 消费轨迹摘要与失败事件。
- **A1 探针真跑（试点）**：`init --probe` 显式开启；`_probe_plan.json`
  声明预算（硬上限候选 4/步数 5/单步 60s/总 600s，先声明后跑，
  超预算拒绝并留痕）与每候选预测/输入/argv 步骤；`probe-run` 在
  `_probe_runs/<候选>/` 隔离副本执行（只复制声明输入，环境清洗），
  静态检查拒 shell 元字符/解释器/删除与网络命令/URL/副本外绝对路径
  ——静态检查不是沙箱，边界靠声明+检查+副本隔离，探针绝不执行带
  真实副作用的动作；结果回填 05 实测段，偏差进 corpus；
  `probe-compose` 记录 merge/take/keep_base 判定与决定性轨迹时刻。
  新增 WARN 规则 `pl.probe_budget/pl.probe_prediction/pl.probe_compose`
  （只对探针档批次）。试点夹具 `eval/probe_pilot/` 两候选全流程留痕。
- **D3 评测管线**：`eval/benchmark/` 基准任务集 v1.0.0（中文口语
  需求，代码/文档/数据各 2，机器验收，哈希清单版本化）；
  `scripts/eval_run.py pack|collect|blind|report` 三臂
  （no-orion/base-skill/full-orion）发包、机器回收、匿名盲评
  （保留弃权）、配对统计报告（带版本/模型/样本/置信说明，
  不引用外部论文数字）。评测批次标 eval，与经验索引/corpus/evolve
  隔离防基准泄漏。真实跑分需外部模型与成本拍板，本期假产物冒烟。
- 规则总数 128 → 131（81 FAIL / 50 WARN）；新增 tests/phase2.py
  （39 断言）进 CI，套件数 17 → 18。

## 未发布（2026-12-25，第 1 期：经验复利、规则 scope 与成本治理）

在第 0 期分支上继续，默认路径成本不变，旧批次不追溯：

- **B2 规则 scope 二分**：gates 规则可选 `scope: global|domain:<类型>`
  （缺省 global）；`init --domain` 写批次领域元数据，异领域 domain 规则
  记 skipped 并在报告可见，不静默消失；受保护规则永远 global，
  evolve 给它设 domain scope 直接拒绝并留痕；evolve 提案带 scope、
  apply 按 scope 落盘；corpus 类别/候选模板外置 `corpus_templates.json`
  数据文件，损坏时降级回内置定义。
- **B1 结构化经验库**：07 条目升级 cue/lesson/evidence/confidence/领域
  五字段 + 归因口径（含 confounded，多因素同改优先选它），只对带
  `experience_v1` feature 的新批次校验；同项目经验索引
  `_demands/_experience/INDEX.json/.md` 存全文与配置快照，init 按
  领域/cue 检索注入新批次 00（上限 5 条，无命中不留空段）；
  新增 `ex.relevance` WARN 查凑引用；`demand.py experience index/mark`
  做索引重建与误报/退役治理。跨项目边界默认：不自动注入原文，
  只经 evolve 语料通道以脱敏规则级条目进入提案。
  corpus 教训提取改取正文与五字段，不再只取 EX ID。
- **E3 成本计量与数据治理**：新增 `pl.cost` WARN（成本列须含时长/
  轮次/金额量级）；close 汇总 probe/verify/门禁/钩子已有计数落
  `_cost.json`（缺数据源显式记 gaps 不造假）并做预期 vs ledger
  实际事件预算对表；brief 附预检清单（judge/verify/预算声明，
  缺项提示不阻塞）；`_probes.jsonl` 单条输出 20,000 字头尾截断
  并标记，gate/probe 日志 4MB 轮转（钩子日志原本已轮转）；
  版本统一以 `demand.VERSION` 为单一事实源（ledger/evidence 对齐，
  dsh 为独立发布包除外），meta 断言版本/受保护规则/发布快照一致性，
  快照与当前树差异显式报告、发布前重打包不手改。
- 规则总数 126 → 128（81 FAIL / 47 WARN）；新增 tests/phase1.py
  （37 断言），套件数 16 → 17；meta_consistency 51 → 58 断言。

## 未发布（2026-12-25，第 0 期：安全网与零成本纪律）

借鉴 Harness² 的证据隔离/预算/静默失效纪律，不改默认路径行为与成本：

- **E2 CI 补全**：evidence_engine/evolution/meta_consistency 三套进 CI
  （公开仓缺内部文件时跳过对应断言而非崩溃）；Linux compileall 补
  evidence_core.py；Windows/Linux 均跑 Python 3.10/3.11/3.12 矩阵；
  修 `check --stage 07` 报错（_norm_stage 缺 07 映射）。
  thirdparty_claims 仍不进 CI：依赖 eval/claims/claims.json，公开仓无此输入。
- **A2 组装判定纪律 + 候选多样性**：05 模板与 SKILL 写入四条口径
  （一致≠独立证明、矛盾查证据不投票、空产出默认不安全、KEEP_BASE 合法）；
  新增 `pl.diversity` WARN：候选方案两两段级 Jaccard > 0.9 疑似假多样性。
- **C2 上下文预算 + 静默失效校验**：meta_consistency 新增预算断言
  （SKILL ≤11000B、bootstrap ≤1600B、模板单份 ≤8000B/总 ≤20000B、
  钩子摘录 ≤8000 字、简报分段 ≤12 行）与静默失效最小集
  （frontmatter name 与目录一致、description 含触发词、引用脚本存在）。
- **D1/D2 防自证**：judge payload 只给实测表（剔除 06 结论列与自述正文），
  新增 `cl.judge_independence` WARN（独立性声明 model/vendor/关系缺失或同模型自评）；
  新增 `cl.self_verdict` WARN（交付产物含裁判/门禁结论式自证表述）。
  注意：payload 结构变化会使既有 _judge_verdict.json 的 prompt sha 失效，
  已配置裁判的批次需重跑一次 judge（预期行为）。
- 规则总数 123 → 126（81 FAIL / 45 WARN）；新增 tests/phase0_gates.py（14 断言），
  套件数 15 → 16。

## 未发布（2026-12-20）

- **协议变更**：由 MIT 改为 [MIT-FC 1.0](LICENSE)（`LicenseRef-MIT-FC-1.0`）。
  基于 MIT，排除 Anthropic, PBC 及其关联方、爬虫与模型训练/蒸馏；
  属 source-available 协议，非 OSI 批准的开源协议。此前已按 MIT 取得的副本，
  其既有授权不受本次变更影响。

## v1.0.0-rc4 — 2026-11-28（发布脱敏更新 2026-11-29）

P1-C 全量与盲评回流；2026-11-29 发布前脱敏与文档产品化后重打包发布。

- **发布前脱敏（2026-11-29）**：默认保护路径占位符化（`demand.py` `DEFAULT_DENY_PATHS`
  不再内置任何机器的本地目录；真实边界由每批次 `_scope.json` 或本机配置提供）；
  文档与公开夹具中的本地路径/项目名替换为占位符（`E:\orionwarden`、`D:/<生产项目>` 等），
  夹具 01 附脱敏声明。
- **README 产品化重写**：新增「是什么 / 安装 / 如何调用」三节；突出中文需求对标语法
  与 ZCode/DSH 深度适配；措辞统一为「门禁交付流程」（不再使用"流水线"表述）。
- **署名**：LICENSE/README 统一为 `Roger`。
- **P1-C 全量**：C1F 完整 `demand-gate.py`（860 行）、C2F 6 个 Python 文件、C3F-1..4 共 21 个门禁脚本 + `invariants.py`；三臂 18/18 defects=0。
- **P1-C 全盲**：WorkBuddy/豆包/Qoder 各 18 行；orion 423 / superpowers 226 / control 226（/450）。
- **诚实口径**：总分差距主要来自“有无验证报告”；code-only（correctness+minimality）orion 167 / superpowers 149 / control 148（/180），orion 领先约 11–13%，不能写 1.9 倍。
- **证据**：`eval/P1C-FULL-20261128.md`、`eval/p1cf_blind/SCORES-20261128.md`（私有分析在 `~/.orionwarden/p1cf_private/`）。
- **注意**：`dist/orionwarden-1.0.0-rc3.zip` 已过期；rc4 重新打包前不得发布。

- **P1-C 全量**：C1F 完整 `demand-gate.py`（860 行）、C2F 6 个 Python 文件、C3F-1..4 共 21 个门禁脚本 + `invariants.py`；三臂 18/18 defects=0。
- **P1-C 全盲**：WorkBuddy/豆包/Qoder 各 18 行；orion 423 / superpowers 226 / control 226（/450）。
- **诚实口径**：总分差距主要来自“有无验证报告”；code-only（correctness+minimality）orion 167 / superpowers 149 / control 148（/180），orion 领先约 11–13%，不能写 1.9 倍。
- **证据**：`eval/P1C-FULL-20261128.md`、`eval/p1cf_blind/SCORES-20261128.md`（私有分析在 `~/.orionwarden/p1cf_private/`）。
- **注意**：`dist/orionwarden-1.0.0-rc3.zip` 已过期；rc4 重新打包前不得发布。

## 未发布（2026-12-02，批次 ORION-DECODE-BRIEF-20261202）

中文口语→精准需求解码层 + 首次价值点路径 + 开工简报显化。

- **decode_v1**：新批次 `_batch.json.features=["decode_v1"]`；`demand.py decode` 从 01 原文列
  省略/指代/黑话/隐含约束/模糊量词/委婉/歧义候选；01.5 新增〔中文口语解码〕〔需求原子〕
  〔模型可执行性自检〕三表，`db.decode`/`db.atoms`/`db.model_ready`/`db.cjk_scan` 校验；旧批次不追溯。
- **完整复述**：`restate` 不再每维只取第一行，输出四维全文 + 解码/原子/自检摘要；
  `restate` 同时把批次设为 active，修复「确认」被旧 active 批次截走（E5）。
- **首次价值点**：`scripts/quickstart.py --demo` 从口语需求走到完整复述并记录耗时；
  不代签，真实确认仍走 `confirm` 证据链。
- **简报显化**：`brief` 生成 5 段用户卡片 `_brief_card.md`；`use` 与钩子校验卡片指纹，
  卡片缺失/被改拒绝执行；不加第三次确认。
- **测试**：新增 `tests/decode_brief.py`（17/17）；p0p1 78/78；meta 43/43；规则矩阵 123 条（81 FAIL/42 WARN）。

## 未发布（rc3 之后，2026-11-26）

V3 外部真实 bug 盲评回流后的交付质量修复；发布仍 **HOLD**。

- **V3 结果**：10 对 BugsInPy/QuixBugs 真实 bug，两臂客观均 0 defects；orion 中位耗时 6.5×
  （**优化前历史数据**——同日 P0-C 优化后同题受控复测：orion 13 轮/85.48s，快于 fresh control
  17 轮/129.13s；**十题集未在优化后重测，6.5× 不代表现状**）；
  盲评（Doubao/GLM 5.4 + WorkBuddy/Kimi K3.1 Pro）control 均分 4.85 vs orion 4.45，
  control 胜 8 / orion 胜 1 / 平 1。详见 `eval/V3-RESULTS-20261126.md`、`eval/P0C-TURN-REDUCE-20261126.md`、
  `eval/V3-BLIND-RESULTS-20261126.md`。
- **回滚自包含**：orion 报告 8/10 把 `_demands/_backup` 当唯一回滚，交付后不可执行；
  新增 `cl.rollback_self`（WARN）与 05/06/07 模板约束：回滚必须给反向补丁或逐行删除/改回。
- **改动-测试映射**：05 影响面新增表，要求每个改动文件/行 → 失败测试或直接调用方 → 必要性证据。
- **规则数**：77F/40W（117 条）→ **77F/41W（118 条）**；`tests/p0p1_fixes.py` 77/77。
- **注意**：`dist/orionwarden-1.0.0-rc3.zip` 早于本改动，发布前必须重新打包并重跑 `verify_release.py`。

## v1.0.0-rc3 — 2026-11-26（批次 ORION-V1-GRADE-20261125）

工程级加固与独立验证（发布仍 **HOLD**：真实 A/B 外部测评未回、未建 remote/tag）。

- **迁移**：项目根迁至 `E:\orionwarden`；hooks/skill/command/registry 全部重接；旧根保留；
  `tests/migration.py` 16/16。
- **独立验证**：13 套逐套实跑全绿；第三方 16 条断言矩阵 **12 复现 / 4 未复现 / 0 无法判定**；
  WB-3 自洽伪造可复现（如实登记，不冒充已根治）。
- **签核完整性**：新增 `db.confirm_integrity`（正文/sha 自洽）、`db.confirm_source`（来源）、
  `db.confirm_sig`（可选 `ORIONWARDEN_INBOX_KEY` HMAC）；自洽本机伪造仍需外部锚点。
- **evolve 生命周期**：真实语料 312 批 / 136 干净批 / 433 事故；候选 `create_rule`、双向验证、
  `retire_candidate`、受保护规则禁降级；`tests/evolution.py` 19/19。
- **发布工程**：`scripts/package_release.py` + `verify_release.py`（干净树 21/21）、Linux CI、
  `install.py` 的 `{{TOOL}}` 渲染；规则 75F/39W → **77F/40W（117 条）**。

## v1.0.0-rc2 — 2026-11-24

发布按住期间的 P0/P1 流程修复：把“复述→确认→大纲→调研计划→方案对比→简报→执行”从**提示词自觉**改为**工具强制**。

### P0（不修不建议再跑真实任务）

- **阶段锁**：01.5 未签核、02 大纲未过 → 钩子硬拦项目写入/执行；schema v2 开工简报未生成 → 禁止执行；
  调研计划未填 → 禁止联网。`use` 默认拒绝未签核批次，准备阶段用 `use --prep`。
- **02 大纲与框架**：新增 `bd.outline.modules/files/iface/order/accept/failfast` + `bd.tools_plan` +
  `bd.tools_announced`（模块、文件树、接口数据流、执行顺序、模块验收、止损、工具计划与“已告知用户”）。
- **对话签核证据链**：新增 `restate`（复述落盘 `_restate_event.json`）与 `confirm`（只接受本会话用户原话
  “确认”，写 `_confirmation.json`）；`db.confirm_evidence` 校验 prompt sha + restate sha + 签核行一致。
- **05 候选方案对比**：`pl.compare`（≥2 方案）/`pl.select`（恰好 1 选中 + ≥1 否决）/`pl.reasons`（选中理由 ≥8 字）。
- **04 调研计划**：`pr.plan`（问题/为什么查/来源工具/预计条数/状态），未填禁止联网。
- **开工简报**：新增 `brief` 命令 + `pl.brief` 门禁（组件指纹：大纲/调研计划/方案对比在简报后被改即红）。
- **签核两处补丁（2026-11-24 晚，第三方复核后）**：
  - `confirm` 增加否定/疑问/犹豫过滤：`不确认`、`不同意`、`不可以`、`没确认`、`尚未确认`、
    `我确认一下`、`确认吗？`、`不 OK`、`先别按你说的做` 一律不落签核；长句（>20 字）与
    「确认的…」话题句不算。11 条反例已进 `tests/p0p1_fixes.py`。
  - **全局批次注册表**：`init/restate/use` 把 `(root, batch, cwd)` 写进 `~/.orionwarden/registry.json`；
    钩子在找不到 active 批次时按 cwd 把 `UserPromptSubmit` 原话路由进批次 `_prompts_inbox.jsonl`。
    → orion 作为全局工具，批次可放在任意目录，签核不再要求「批次与当前项目同根」。
  - 钩子 `VERSION` 与 CLI 对齐（`1.0.0-rc2`）；测试 110 → **225** 断言（新增 11 条否定反例、
    1 条后置否定、2 条跨根签核、9 条产物验证/独立裁判、13 条二轮回归）。
### 二轮复核补丁（2026-11-24 晚，第二轮对抗评估后）：

- `confirm` 再收紧：保留意见（但/不过/先别/不要/暂缓/取消/改…）、追加内容（另外/补充/还要/记得…）、
  口语否定后缀（个屁/才怪/个鬼）一律不算；长度上限 20 → 60（减少长确认误伤）。
- `verify` 禁止「全 `expect_rc≠0`」绕过：CLI/数据/服务形态至少要有 1 条 `expect_rc=0` 的实质检查。
- **签核会话绑定**：钩子路由写 `_route_session.json`（`restate` 重置），`confirm` 拒绝异会话原话，
  `db.confirm_evidence` 校验绑定；无 `session_id` 给 `db.session_unverified` WARN。
- `tests/hook_sim.py` 延迟改为 **100 次采样 + 同机裸解释器基线**：断言「钩子额外开销 p50 ≤ 120ms」，
  绝对 p50 仅诊断。原实现是 8 次采样的 max 冒充 p99（会偶发红）；第三轮复核在慢 host 上
  p50 243–251ms，而同机 C: 副本实测 102.9ms，说明是 host 启动成本而非仓库/路径问题。
- 同步 `/orion` 入口（`commands/orion.md`：restate→confirm→brief→verify→judge→close）与
  SKILL 的联网工具面（`allowed-tools` 补 WebSearch/WebFetch）。

### 借鉴 superpowers（2026-11-25，第三轮深度对标后）：

- **SessionStart 全局方法论卡**：无 active 批次时也注入 `templates/_bootstrap.md`（约 500 字），
  让「没有批次的任务」知道该走 `/orion`；`ORIONWARDEN_BOOTSTRAP=0` 或 `~/.orionwarden/no-bootstrap` 可关。
- **元一致性套件** `tests/meta_consistency.py`：版本 / 9 板块 / gates 与模板 / 规则矩阵（CLOSURE+ARCH 分板与总数）/
  SKILL↔command↔仓库副本 / CI 套件清单 / bootstrap / A-B 统计，全部变成 CI 断言。
- **仓库内 SKILL 与 command 副本**：`skills/orionwarden/SKILL.md`、`commands/orion.md`，
  元测试校验与家目录副本一致（解决「仓库没有接入层可复现」）。
- **A/B 效果协议**：`eval/AB-PROTOCOL.md` + `scripts/ab_stats.py`（两臂配对、盲评指标、符号检验；
  只算数不造数据；`eval/_synthetic_fixture.csv` 仅验证算法，不作效果证据）。
- **SKILL 红旗自检表**：把「这任务很简单/先写代码/用户已说清」等 8 条自我合理化逐条对到机器约束
  （效 superpowers 的 anti-rationalization 表）。
- **未照搬**（明确取舍）：多 agent 分派、TDD 写测试、git worktree 分支隔离、15 宿主矩阵——
  它们是另一类能力，不是当前短板；orionwarden 的隔离是批次/状态/沙箱级，不冒充分支级。
- **收尾工程（2026-11-25）**：
  - **fail-open 策略化**：默认放行但显式告警；`ORIONWARDEN_FAIL_CLOSED=1` 或 policy `{"fail_closed": true}`
    时，门禁不可判（模块加载失败/异常）则拒绝写/执行/联网；钩子顶层异常在 fail-closed 下 PreToolUse 返回 2。
  - **require_judge 策略**：policy `{"require_judge": true}` 把「未配置独立裁判」从 WARN 升为 `cl.judge_required` 硬门。
  - **可移植**：`hooks/run-hook.cmd`（ORIONWARDEN_PYTHON / py -3 / python 自动查找）；
    `scripts/install.py`（skill/command + hooks，备份/幂等/卸载）；`demand.py` 去掉硬编码解释器，
    红线路径与命令前缀支持 `ORIONWARDEN_DENY_PATHS` / `ORIONWARDEN_ALLOW_CMDS` 覆盖。
  - **CI**：新增 `python -m compileall` 全量语法检查。
- **自我迭代（规则生命周期，2026-11-25）**：新增 `evolve` 命令 + `evolution_core.py`：
  读跨批 gate report/events/07，生成 demote/promote/retire 候选；`--apply` 仅 level_change
  （改 gates json + 备份 + 同步文档矩阵）；`--mark-fp/--mark-tp` 留档。P1 有出处、P2 可验证、
  P3 双向、P4 降级不删除；不调用 LLM。测试新增 `tests/evolution.py` **11/11**；总 **11 套 225/225**。
- **schema 3 状态账本（2026-11-25，工程级）**：
  - `init` 默认 schema 3；`_events.jsonl`（append-only + `prev/sha` 哈希链，8 类生命周期事件）是事实源，
    `_state.json` 是物化视图，`_artifacts.json` 登记产物；三者由 `ledger_core.py` 统一管理。
  - 新命令 `state <批次> [show|verify|rebuild]`：校验链/计数/指纹、从事件重建并重算 gates。
  - 顺序硬门（仅 schema 3）：`db.state_order`（签核/restate/confirmation 互证）、
    `pl.exec_order`（执行晚于 brief 且组件未变）、`cl.state_order`（verify 后才可销账）、
    `cl.verify_matches_state`（报告 sha 与 state 一致）、`cl.artifacts`（回写产物已登记且未变）。
  - 钩子快路径：`stage_lock` 优先读 `_state.json`（`stage_fingerprint` 匹配则不 import demand）；
    首次执行/写入落 `exec_started`/`write_started` 事件（只落一次）。
  - 可靠性：所有状态文件原子写（temp + `os.replace`）；`_gate_log` 含 `report_sha256`；
    批次级跨进程锁（Windows `msvcrt` / Unix `flock`）。
  - 迁移：`upgrade` 升 v3 并发 `migrate` 事件（历史事实标 legacy，不追溯顺序）；schema 1/2 不受影响。
  - 测试：新增 `tests/ledger_state.py` **20/20**；总 **10 套 212/212**；规则 **75 FAIL / 39 WARN / 114 条**。
- **P0-2 产物级验证**：新增 `verify` 命令 + `cl.verify` 硬门（schema v2）。按 02 交付形态跑可配置检查——
  CLI/数据/服务读 `_verify.json` 的 checks（命令 + 期望 rc，`shlex` + `shell=False`，拒绝 shell 元字符）；
  文档校验回写/产物存在性与 sha256；UI 校验截图存在性。报告落 `_verify_report.json`，
  必须晚于 06 修改、且 `_verify.json` 在 verify 后未被改。`close` 自动先跑 verify（`--no-verify` 可跳过）。
- **P1-7 独立裁判**：新增 `judge` 命令 + `cl.judge`（配置后硬门）/`cl.judge_missing`（未配置 WARN）。
  裁判命令由 `~/.orionwarden/judge.json` 或批次 `_judge.json` 配置，**不内置任何厂商**；
  裁判只看 01.5/02/06/产物哈希/verify 报告，输出 accept/reject；材料变更（prompt sha 不一致）必须重跑。

### P1

- **钩子上下文升级**：注入当前阶段（卡在哪一板）、01.5 需求要点、02 子项清单、本次调用归属子项；
  事件日志记录 `subitem`；“未映射”改为“归属子项/未归属/范围外”三项，不再用路径白名单冒充关联。
- **叙事修正**：删除“一句话需求”卖点；改为“多轮需求 → 复述 → 大纲 → 调研计划 → 方案对比 → 执行”。

### 兼容

- 新批次 `_batch.json.schema = 2`；老批次保持 schema 1，旧门禁不变。
- `upgrade <批次>` 可把老批次升到 v2（只追加缺失骨架，不代填、不代签）。

## v1.0.0-rc1 — 2026-11-23

首个发布候选：九板块门禁闭环 + 钩子契约 + 8 套夹具全绿（发布门槛见 `V1.0-CLOSURE-CHECKLIST.md`，A/B 双方已签字）。

### 板块（9）

- 00 必读核销 / 01 需求原文 / 01.5 需求对标 / 02 拆解 / 03 定位证据 / 04 外部先例 /
  05 方案与预验证 / 06 验收销账 / **07 经验回流（新增）**。
- **07 经验回流**：教训四要素（现象/根因/修正/归属）+ 可复用先例 + 反例 + 下批承诺 `EX-<日期>-NN`；
  规则 `ex.entries`（FAIL）/`ex.entry_fields`/`ex.actionable`/`ex.linked`/`ex.no_copy`/`ex.reuse_ids`/`ex.consumed`。
- **Schema 口径**：`_batch.json.boards` 含 07 的新批次校验 9 板；老批次按 8 板（schema 事实，非豁免）。

### 新增/强化门禁（P0/P1）

- 00：`bidu.read`（钩子证明必读文件真实读过；无钩子降级可声明）。
- 01：`req.verbatim_sha`（与钩子原话逐字比对，支持「来源：<批次>/_prompts_inbox.jsonl」跨批次溯源）；`req.secret_hint`。
- 01.5：`db.clarify`（9 类歧义扫描）/`db.term_anchor`（专有词先搜后确认）/`db.vague`（含糊词+量化判据，
  引用编号不再洗白）/`db.ac_frozen`（签核冻结验收）。
- 02：`bd.artifact`（空话子项——无具体产物即告警）。
- 04：`pr.verified_by_hook`（标「已核验」的 URL 须有本会话 WebFetch/WebSearch/curl 记录）。
- 05：`pl.time`（快照比对，防预测表事后补写）/`pl.effect`/`pl.filled`；`table --from-probes` 自动回填实测列。
- 06：`cl.cmd`（CLI/数据/服务挂 cmd=/rc）/`cl.cross_015`（回指 01.5 或带命令）/`cl.vague`（逐格判含糊词）/
  `cl.shot`/`visual_gap`；`close --rerun`（fresh verifier，安全版：shlex + shell=False + 元字符拒执）。

### 命令

- 新增 `abandon <批次> --reason`：废弃批次（`_abandoned.md`；check/close 跳过、status 标注，文件保留可溯源）。
- `adopt` 修复：重建 01.5 时清除旧 `ac_sha256`，避免 `db.ac_frozen` 误报。

### 钩子

- 读类调用静默、写/命令类范围外提醒 5 分钟冷却（计数不冷却）。
- 首次执行类命令前自动落 `_05_pre_exec.md` 快照（供 `pl.time` 比对）。
- 证据安全：默认只收命令输出、Read 只留路径+sha、密钥脱敏、4MB 轮转；窄红线仅拦删除受保护路径（exit 2）。

### 测试（CI：`.github/workflows/ci.yml`，Windows + Python 3.12）

| 套件 | 结果 |
|---|---|
| `tests/counterexamples.py` | 20/20（8 结构 + 8 剧场 + 基线/硬停/init） |
| `tests/jingyan_07.py` | 10/10（T7a-T7e + schema + 老批兼容） |
| `tests/hook_sim.py` | 27/27（含跨面红线、证据安全、延迟） |
| `tests/probe_table_close.py` | 4/4 |
| `tests/legacy_adopt.py` | 4/4 |
| `tests/abandon_provenance.py` | 7/7 |
| `tests/hooks_admin_sim.py` | 3/3 |
| 夹具 `P1-DEMAND-CLI` | 8/8 PASS |

### 已知限制（如实）

1. DSH/PTC 适配未实现：进程式 hook 收不到 `run_code` 内层调用，唯一可行形态是插件 guard（v1.1）；
2. MCP 无路径的破坏性工具不在窄红线覆盖内（纵深防御：钩子扫代码文本）；
3. `ex.consumed` 为文本级/同仓校验；`ex.actionable` 存在"点名式"软绕过（登记不修，warn 级引导）；
4. `pl.time`/`req.verbatim_sha` 依赖钩子产物，无钩子环境自动降级（不误伤）；
5. 平台仅 Windows 验证；Linux/macOS 未测。

### 发布信息

- LICENSE：MIT；
- 仓库：先私有，v1.0.0 正式版再公开；
- 发布前置：真实任务 ≥1 批 00→07 `--strict` 0 FAIL 且机主判定"比手工省事"。
