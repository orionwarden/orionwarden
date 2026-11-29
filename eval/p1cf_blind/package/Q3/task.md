# 任务：完整 2ecbd1d788 Python 文件集（6 个）

来源：生产 commit `2ecbd1d788`。本任务要求实现该 commit 的 6 个 Python 文件，不是只做 check-mirror 切片。

## 必须实现（只改这 6 个文件）

- `check-mirror-gateway.py`：静态 jar 判据（B-382 标记）。
- `code-health-scan.py`：代码健康扫描工具。
- `hk3_connect.py`：连接工具（不连生产；实现 CLI/函数）。
- `offline-whitelist-gate.py`、`offline_whitelist_add.py`：离线白名单闸门/添加工具。
- `_verify_3010/run_probe.py`：探针脚本。

要求：不修改 `run_acceptance.py`；不新增依赖；不联网；不跑 `--live`/SSH/生产。base 是 stub，fixed 是生产参考。

## 验收

```bash
python run_acceptance.py   # check-mirror 静态 jar 3 例
python check.py .          # 6 文件非空/非 TODO + compile
```

隐藏测试检查每个文件不是 TODO stub、行数达到最小规模，并 compileall 全通过。
