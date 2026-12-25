# 探针试点夹具（第 2 期 A1）

真实小任务：统计 `input.txt` 词频写 `out.txt`。两候选：
A = Counter 一次遍历；B = 逐词 count 扫描。
`tests/phase2.py` 用本夹具跑通探针全流程（声明预算 → 隔离副本真跑 →
回填 05 → compose 判定），报告落在测试沙箱批次的 05 与
`_probe_compose.json`。本夹具不进默认路径。
