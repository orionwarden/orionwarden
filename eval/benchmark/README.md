# 基准任务集 v1.0.0（第 2 期 D3）

中文口语需求形态，代码/文档/数据各 2 个，共 6 任务。每任务含
`需求.md`（口语原文）、`inputs/` 夹具、`task.json`（机器验收 checks）。
任务集版本化：改任务须升 `scripts/eval_run.py` 的 BENCH_VERSION 并
`eval_run.py manifest --write` 重建哈希清单。

三臂管线：`scripts/eval_run.py pack|collect|blind|report`。
评测批次标 eval，与经验库/evolve 隔离。真实跑分需外部模型与成本拍板，
不在管线内自动执行。
