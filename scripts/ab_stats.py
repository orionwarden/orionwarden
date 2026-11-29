#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A/B 效果统计（任务级对照，不做伪结论）。

输入 CSV 列：pair_id, arm, rounds, minutes, defects, blind_score
- arm 只接受 control / orion；
- 每个 pair_id 必须两臂齐全，否则该对被丢弃；
- 指标方向：rounds/minutes/defects 越低越好，blind_score 越高越好；
- 输出每臂 mean/median、orion 相对 control 的平均改善、配对符号检验 p 值。

纪律：本脚本只做统计，不产生数据。没有真实盲评样本时，禁止把
`eval/_synthetic_fixture.csv` 当效果证据（文件名已标 synthetic）。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys

ARMS = ("control", "orion")
METRICS = ("rounds", "minutes", "defects", "blind_score")
LOWER_IS_BETTER = {"rounds": True, "minutes": True, "defects": True, "blind_score": False}


def load(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return [row for row in csv.DictReader(fh) if row]


def _sign_p(better: int, worse: int) -> float:
    """两配对符号检验（精确二项，双侧）；忽略相等对。"""
    n = better + worse
    if n == 0:
        return 1.0
    probs = [math.comb(n, i) / (2 ** n) for i in range(n + 1)]
    observed = probs[better]
    return min(1.0, sum(p for p in probs if p <= observed + 1e-12))


def analyze(rows: list[dict], min_pairs: int = 3) -> dict:
    pairs: dict[str, dict[str, dict[str, float]]] = {}
    for row in rows:
        pid = str(row.get("pair_id") or "").strip()
        arm = str(row.get("arm") or "").strip().lower()
        if not pid or arm not in ARMS:
            continue
        try:
            pairs.setdefault(pid, {})[arm] = {m: float(row[m]) for m in METRICS}
        except (KeyError, TypeError, ValueError):
            continue
    complete = {k: v for k, v in pairs.items() if all(a in v for a in ARMS)}
    if len(complete) < min_pairs:
        raise ValueError(f"有效配对数 {len(complete)} < 最小 {min_pairs}——样本不足，不下结论")

    out: dict = {"n_pairs": len(complete), "arms": {}, "delta": {}}
    for arm in ARMS:
        out["arms"][arm] = {
            m: {
                "mean": round(statistics.mean([v[arm][m] for v in complete.values()]), 3),
                "median": round(statistics.median([v[arm][m] for v in complete.values()]), 3),
            }
            for m in METRICS
        }
    for m in METRICS:
        diffs = []
        for v in complete.values():
            d = v["control"][m] - v["orion"][m]
            diffs.append(-d if m == "blind_score" else d)  # 统一为「orion 改善为正」
        better = sum(1 for d in diffs if d > 0)
        worse = sum(1 for d in diffs if d < 0)
        out["delta"][m] = {
            "mean_improvement": round(statistics.mean(diffs), 3),
            "better": better,
            "worse": worse,
            "p_two_sided": round(_sign_p(better, worse), 4),
        }
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="orionwarden A/B 统计（只算数，不造数据）")
    ap.add_argument("csv", help="评分表 CSV")
    ap.add_argument("--min-pairs", type=int, default=3, help="最少有效配对（默认 3；正式实验建议 ≥10）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)
    try:
        result = analyze(load(args.csv), args.min_pairs)
    except (OSError, ValueError) as exc:
        print(f"ab_stats 失败：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"A/B 统计 · 有效配对 {result['n_pairs']}")
    for arm in ARMS:
        stats = result["arms"][arm]
        print(f"  {arm:8s} " + " | ".join(
            f"{m}={stats[m]['mean']}(中位 {stats[m]['median']})" for m in METRICS))
    print("  orion 相对 control（改善为正）：")
    for m in METRICS:
        d = result["delta"][m]
        print(f"    {m:12s} +{d['mean_improvement']}（更好 {d['better']} / 更差 {d['worse']}，"
              f"符号检验 p={d['p_two_sided']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
