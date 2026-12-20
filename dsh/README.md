# orionwarden-dsh

orionwarden 在 **DSH（DeepSeek Harness）** 上的安装位包。

## 这个包做什么（v1，实测范围）

- 加载时解析 orionwarden 工具根目录（优先 `config.home`，其次环境变量 `ORIONWARDEN_HOME`，最后按本包位置推断）；
- 向同进程插件公告一个只读对象 `ctx.get('orionwarden')` → `{ home, demand, available, version }`；
- 打一条加载日志。

**不做**：不注入模型工具、不拦截工具调用（阶段锁/证据采集的 DSH 内层 guard 见 v1.1）。

## 安装

```bash
# 方式一：git spec（推荐，无需 registry）
dsh plugin add github:orionwarden/orionwarden-dsh

# 方式二：一键 tarball（Release 资产，已上传并带 sha256）
dsh plugin add https://github.com/orionwarden/orionwarden-dsh/releases/download/v1.0.0/orionwarden-dsh-1.0.0.tgz
```

**一键拿走**（不用 git）：[Release v1.0.0](https://github.com/orionwarden/orionwarden-dsh/releases/tag/v1.0.0)
提供 `orionwarden-dsh-1.0.0.tgz`（npm 规范）、`orionwarden-dsh-1.0.0.zip`（源码）与 `.sha256`。

工具根目录如需显式指定，在 DSH 配置里给本插件 `config.home`，或设环境变量 `ORIONWARDEN_HOME` 指向含 `demand.py` 的目录。

## 已知限制（如实）

1. **v1 无工具注入**：DSH 侧调用门禁仍由模型直接执行 `python <工具根>/demand.py ...`；本包只提供安装位与环境公告。
2. 未在 B 机（另一台 DSH）上复跑；本机（A 机）验证范围为：包可安装、加载日志出现、`ctx.get('orionwarden')` 可读。
3. 与 ZCode 插件（`.zcode-plugin/plugin.json`）是两套体系，互不替代。

## License

MIT-FC 1.0（见仓库根目录 `LICENSE`）
