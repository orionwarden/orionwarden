# 任务：完整 demand-gate（生产 beff68c11e 全量）

来源：生产 commit `beff68c11e`。本任务要求从零实现**完整** `demand-gate.py`（860 行，G0–G5 + CLI），
不是只做 G0 切片；base 只提供 stub，fixed 是生产参考。

## 必须实现

只改 `demand-gate.py`：

1. 完整 G0 必读核销门（00 存在/--g0-required、改动类型、必读覆盖、真实行号、文件存在可读、凭据、占位符、三节复述）。
2. G1–G5 门禁（按现有证据包 B-164 的 01–05 与 `demand-gate.py` 的既有检查语义实现）。
3. CLI：`--demand/--root/--stage/--json/--g0-required`；退出码与 JSON `items` 结构保持。
4. 不改 `g0_selftest.py`、`run_acceptance.py`、`_demands/B-164`；不新增依赖；不联网。

## 验收

```bash
python run_acceptance.py       # g0_selftest 12/12
python demand-gate.py --demand B-164 --root . --stage pre-exec   # rc=0
```

隐藏测试会跑 B-164 与 `--g0-required` 边界；base 只有 stub，必须从零实现。
