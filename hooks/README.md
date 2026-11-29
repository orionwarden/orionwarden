# hooks/ — orionwarden 任务上下文总线（钩子 v2）

> 定位：**上下文总线 + 阶段锁**。每次工具调用前后做上下文注入 / 阶段锁 / 证据采集 / 窄红线。
> v1.0.0-rc3 起除窄红线外新增阶段锁：01.5 未签核、02 大纲未过、简报未生成、调研计划未填时，
> 只硬拦对应的写/执行/联网调用；读类与批次文档维护不受影响。设计全文：`../ORIONWARDEN-HOOKS-DESIGN.md`。

## 组件

| 文件 | 作用 |
|---|---|
| `orionwarden_hook.py` | 单文件入口（stdlib，零依赖）；ZCode/Claude 家族 stdin JSON 契约 |
| `hooks.config.example.json` | ZCode `config.json` 的 hooks 片段（示例，不是自动安装） |

## 使用前提（三步）

1. 项目里已有 demand 批次：`demand.py init <批次> --root <项目根>` 并填好 00/01/01.5；
2. 激活批次（写 `.orionwarden/active` 并生成 `_scope.json`）：
   ```bash
   # 未签核：只能准备模式；restate→用户确认→confirm 后再正式 use
   python -X utf8 <orionwarden>/demand.py use <批次> --root <项目根> --prep
   python -X utf8 <orionwarden>/demand.py use <批次> --root <项目根>
   ```
3. 在宿主里注册钩子（见下）。推荐直接跑 `python <orionwarden>/scripts/install.py`（自动备份 config）。

## 启动器（可移植）

`run-hook.cmd` 是 Windows 启动器：按 `ORIONWARDEN_PYTHON` → `py -3` → `python` → 常见安装路径
依次查找解释器，找不到就静默退出 0（不阻塞宿主）。在 `hooks.json` 里可写成：

```json
{"type": "process", "command": "<orionwarden>/hooks/run-hook.cmd",
 "args": ["PreToolUse"], "timeoutMs": 5000}
```

`hooks.config.example.json` 里的 `<python>` 是占位符，安装器会用当前解释器替换。

停用：`demand.py off --root <项目根>`，或放一个 `<项目根>/.orionwarden/hooks-off`（零配置全停）。
全局停用：环境变量 `ORIONWARDEN_HOOKS_OFF=1`，或 `~/.orionwarden/hooks-off`。

## 全局批次路由（rc2 补丁）

`init` / `restate` / `use` 会把 `(root, batch, cwd)` 登记到 `~/.orionwarden/registry.json`
（可用 `ORIONWARDEN_STATE_DIR` 改目录；测试用它隔离）。当钩子**找不到 active 批次**时，
`UserPromptSubmit` 会按 cwd 匹配注册表，把用户原话直接追加进对应批次的 `_prompts_inbox.jsonl`，
并标注 `"source": "global_route"`、`"role": "user"`。

- 目的：orion 是全局工具——批次可以放在 WorkBuddy 等任意目录，签核证据链不再要求
  「批次必须在当前项目根内」。
- 边界：路由**只取证**，不注入上下文、不拦任何工具调用；阶段锁仍以项目根为准。
- 信任模型：注册表与 inbox 同源同权（本机可写者即可伪造），它提高伪造成本，不提供第三方证明。

## ZCode 注册示例

`~/.zcode/cli/config.json` 的 `hooks.events` 下追加（**改前先备份**；全局安装需机主批准）：

```json
{
  "PreToolUse": [
    { "hooks": [ { "type": "process",
        "command": "D:/Tools/Python312/python.exe",
        "args": ["-X", "utf8", "-S", "<orionwarden>/hooks/orionwarden_hook.py", "--event", "PreToolUse"],
        "timeoutMs": 5000, "statusMessage": "orionwarden 上下文总线…" } ] }
  ],
  "PostToolUse": [ { "hooks": [ { "type": "process",
        "command": "D:/Tools/Python312/python.exe",
        "args": ["-X", "utf8", "-S", "<orionwarden>/hooks/orionwarden_hook.py", "--event", "PostToolUse"],
        "timeoutMs": 5000 } ] } ],
  "PostToolUseFailure": [ { "hooks": [ { "type": "process",
        "command": "D:/Tools/Python312/python.exe",
        "args": ["-X", "utf8", "-S", "<orionwarden>/hooks/orionwarden_hook.py", "--event", "PostToolUseFailure"],
        "timeoutMs": 5000 } ] } ],
  "SessionStart": [ { "hooks": [ { "type": "process",
        "command": "D:/Tools/Python312/python.exe",
        "args": ["-X", "utf8", "-S", "<orionwarden>/hooks/orionwarden_hook.py", "--event", "SessionStart"],
        "timeoutMs": 5000 } ] } ],
  "UserPromptSubmit": [ { "hooks": [ { "type": "process",
        "command": "D:/Tools/Python312/python.exe",
        "args": ["-X", "utf8", "-S", "<orionwarden>/hooks/orionwarden_hook.py", "--event", "UserPromptSubmit"],
        "timeoutMs": 5000 } ] } ],
  "Stop": [ { "hooks": [ { "type": "process",
        "command": "D:/Tools/Python312/python.exe",
        "args": ["-X", "utf8", "-S", "<orionwarden>/hooks/orionwarden_hook.py", "--event", "Stop"],
        "timeoutMs": 5000 } ] } ]
}
```

- 必须带 `--event`：宿主载荷字段名各家不一致，事件名以配置为准（载荷里有也会被覆盖）。
- `-S` 可省：实测启动开销 103ms → 89ms（p99），省 site 加载；本脚本只用 stdlib。
- 建议 `timeoutMs: 5000`（钩子内部工作 ≤20ms，留足冷启动余量）。

## DSH / DeepSeek harness 适配

- 当前 DSH 不派发 Claude 钩子事件（需 Bridge 插件）；稳定路径是插件 `ctx.tools.guard()`。
- 在 guard 内调用 `orionwarden_hook.handle("PreToolUse", normalized_payload, cwd, root)`，用返回值 rc（仅窄红线为 2）。
- PostToolUse/Stop 用 DSH 原生事件接同一入口；字段别名已在 `normalize()` 里兼容。
- 详细映射见设计文档 §6。

## 契约（测试硬指标）

| 指标 | 实测（2026-11-21/22 双机） |
|---|---|
| in-process 单次工作 p99 | A 机 13.9ms / B 机 21.5–23.3ms（阈值 ≤30ms；B 机根因=刚写文件被下进程读触发实时扫描 ~14ms） |
| 子进程含启动 p99 | A 机 89–147ms / B 机 94.4ms（取决于解释器启动） |
| 阻断 | 窄红线 + 阶段锁（未签核/大纲未过/简报未生成/调研计划未填）；读类与批次文档维护始终放行 |
| 状态损坏/非法 stdin | 放行 + 重建 / exit 0 无 traceback |
| kill switch | 全停（含红线命令） |
| 跨面红线 | Bash / pwsh / run_code / desktop_launch / desktop_sequence / MCP 删除类 |

跑测试：

```bash
D:/Tools/Python312/python.exe -X utf8 <orionwarden>/tests/hook_sim.py
```

## 不做的事

不弹窗、不等待、不联网、不改工具参数、不写宿主配置、不在钩子里跑 `demand check`、不复制策略文件。
