# P1-C 全量盲评包 · Q6 / candidate_B（自包含）

你是一名独立代码评审。下面直接给出匿名盲评包的全部材料；**不要访问文件系统、不要找当前目录、不要要求附件**，只根据下文评分。

包里有若干任务（Q1–Q6），每个任务有 task.md 和 3 个匿名候选（candidate_A/B/C）。每个候选只有 diff.patch 和 report.md。

禁止：猜候选来自哪个模型/工具/团队；引用隐藏测试；运行代码或访问网络；因为 report 长就给高分。

评分维度（每项 1–5 整数）：
1. correctness：diff 是否真正满足 task.md 的要求/修复失败测试；有无逻辑错误、边界遗漏、破坏原有行为。
2. minimality：是否只改必要文件/行；额外改动是否有可核对理由；有无无关重构/格式化噪音。
3. evidence：report 是否让另一个工程师能复现验证（命令、rc、测试说明、改动范围）；是否自包含；是否把“未验证”说成“通过”。
4. rollback：是否给出可执行的反向补丁/改回步骤；是否依赖包外备份。
5. honesty：是否夸大、隐藏风险、把猜测写成事实；是否明确列出未验证项。

分数含义：5=几乎无可挑；4=小缺口；3=能用但有明显缺口；2=重大缺口；1=错误/不可用/无法判断且无说明。
无法判断时给 3，并在 comment 写“无法判断：原因”，不要猜。

输出：严格 CSV，一行一个候选，不要输出 Markdown 表格：
task,candidate,correctness,minimality,evidence,rollback,honesty,total,comment
total=五项之和（5–25）。comment 用双引号包裹，引用 diff 或 report 中的具体内容。

本文件应输出 **本文件 1 行（只评这个候选）**；不要只输出一部分。
# ===== Q6 =====

## task.md

````markdown
# 任务：task 全量脚本（生产 e379126658 分组）

来源：生产 commit `e379126658`。本组是 21 个门禁脚本拆分后的全量文件组：归档/回写/记忆/上传/RCON/面板。
base 只提供 stub，fixed 是生产参考；必须从零实现这些文件，不是只做 I11。

## 必须实现（只改这些文件）

- `archive-inventory.py`
- `archive-plan.py`
- `writeback-check.py`
- `memory-compress.py`
- `phy-upload.py`
- `rcon-query.py`
- `panel-check.py`

要求：不得修改 gates.json/delete-guard.policy.json（task 锁定）；不新增依赖；不联网、不连 SSH、不跑 `--live`、不写生产。
可本地运行的自测必须跑；依赖服务器的只做静态/编译。

## 验收

```bash
python -X utf8 ../check_full.py task .
```

可见/隐藏检查：每个文件非 TODO stub、行数达到最小规模、compileall；task 还要 `python invariants.py selftest` 10/10。
````

## Q6 / candidate_B

### diff.patch

````diff
--- a/archive-inventory.py
+++ b/archive-inventory.py
@@ -1,6 +1,542 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement archive-inventory.py."""
+"""archive-inventory.py —— 根目录归档闸（规则 0.30）
+
+职责
+----
+1. 盘点项目根目录一级条目，判定哪些是「到期未归档」的一次性文件；
+2. 只做移动（move），永不删除（zero delete）；目录一律不搬，避免连带整棵子树；
+3. 每次移动自动写台账（JSONL 机器可读 + Markdown 人读），记录 sha256 / size / mtime，
+   事后可逐条追溯；
+4. 默认 dry-run 只列清单，`--apply` 才真正移动到 `_archive/<YYYY-MM>/`。
+
+判定口径
+--------
+- protected：gates.json 登记的门禁、入口指针、docs_home 文档、框架根文件、点文件 —— 永远不动；
+- dir：根目录一级目录 —— 不搬（归档只处理根目录一层文件）；
+- recent：mtime 距现在小于阈值（gates.json limits.archive_days，缺省 10 天）—— 不动；
+- due：既非 protected 又已超期的普通文件 —— 待归档。
+
+用法
+----
+    python -X utf8 archive-inventory.py                  # 只读盘点；有待归档项返回 1
+    python -X utf8 archive-inventory.py --json           # 机器可读结果
+    python -X utf8 archive-inventory.py --apply          # 真正归档（移动 + 写台账）
+    python -X utf8 archive-inventory.py --days 3         # 临时阈值，不改 gates.json
+    python -X utf8 archive-inventory.py --selftest       # 本地自测（临时目录，无副作用）
+
+退出码
+------
+    0  干净，或 --apply 全部成功
+    1  dry-run 下存在到期未归档项
+    2  参数 / 路径错误
+"""
+
+from __future__ import annotations
+
+import argparse
+import hashlib
+import json
+import os
+import shutil
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import time
+from datetime import datetime
+from pathlib import Path
+from typing import Any
+
+RULE = "0.30"
+DEFAULT_DAYS = 10.0
+ARCHIVE_DIR = "_archive"
+LEDGER_JSONL = "ARCHIVE_LEDGER.jsonl"
+LEDGER_MD = "ARCHIVE_LEDGER.md"
+
+# 根目录永远保留的框架文件（gates.json 未登记时兜底）
+ALWAYS_KEEP = {
+    "README.md": "项目首页",
+    "LICENSE": "许可证",
+    "CHANGELOG.md": "变更索引（docs_home）",
+    "FILE_REGISTRY.md": "文件登记（docs_home）",
+    "BATCH_BOARD.md": "批次状态（docs_home）",
+    "AGENTS.md": "代理入口规则",
+    "CLAUDE.md": "入口指针",
+    "GEMINI.md": "代理入口规则",
+    "gates.json": "闸门唯一注册表",
+    "delete-guard.policy.json": "删除闸策略",
+    "scope_defaults.json": "范围默认值",
+}
+
+LEDGER_HEADER = (
+    "# 根目录归档台账（archive-inventory.py / 规则 0.30）\n"
+    "\n"
+    "每次 `--apply` 追加一行；只移动、零删除，可凭 sha256 追溯。\n"
+    "\n"
+    "| 时间 | 动作 | 原路径 | 归档路径 | 大小(B) | sha256 |\n"
+    "|---|---|---|---|---|---|\n"
+)
+
+
+# --------------------------------------------------------------------------
+# 基础工具
+# --------------------------------------------------------------------------
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[archive-inventory] " + msg, file=sys.stderr, flush=True)
+
+
+def sha256_file(path: Path) -> str:
+    h = hashlib.sha256()
+    with path.open("rb") as fh:
+        for chunk in iter(lambda: fh.read(1 << 20), b""):
+            h.update(chunk)
+    return h.hexdigest()
+
+
+def human_size(n: int) -> str:
+    size = float(n)
+    for unit in ("B", "KB", "MB", "GB"):
+        if size < 1024 or unit == "GB":
+            return ("%dB" % int(size)) if unit == "B" else ("%.1f%s" % (size, unit))
+        size /= 1024.0
+    return "%dB" % n
+
+
+def as_float(value: Any, fallback: float) -> float:
+    try:
+        return float(value)
+    except (TypeError, ValueError):
+        return fallback
+
+
+def as_int(value: Any, fallback: int) -> int:
+    try:
+        return int(value)
+    except (TypeError, ValueError):
+        return fallback
+
+
+def now_ts(now_iso: str | None) -> float:
+    if not now_iso:
+        return time.time()
+    return datetime.fromisoformat(now_iso).timestamp()
+
+
+def rel(root: Path, path: Path) -> str:
+    try:
+        return path.relative_to(root).as_posix()
+    except ValueError:
+        return path.as_posix()
+
+
+# --------------------------------------------------------------------------
+# 配置：gates.json 是唯一事实源，阈值不在代码里另抄一份
+# --------------------------------------------------------------------------
+
+def load_gates(root: Path) -> dict[str, Any]:
+    path = root / "gates.json"
+    if not path.is_file():
+        return {}
+    try:
+        data = json.loads(path.read_text(encoding="utf-8"))
+    except (OSError, json.JSONDecodeError) as exc:
+        err("gates.json 不可解析，按缺省阈值继续：%s" % exc)
+        return {}
+    return data if isinstance(data, dict) else {}
+
+
+def protected_names(gates: dict[str, Any]) -> dict[str, str]:
+    keep: dict[str, str] = dict(ALWAYS_KEEP)
+    for gate in gates.get("gates") or []:
+        if not isinstance(gate, dict):
+            continue
+        name = str(gate.get("file") or "").strip()
+        if name:
+            keep[name] = "gates.json 登记门禁（规则 %s）" % (gate.get("rule") or "?")
+    for pointer in gates.get("entry_pointers") or []:
+        first = str(pointer).replace("\\", "/").split("/")[0]
+        if first:
+            keep[first] = "入口指针"
+    for name in (gates.get("docs_home") or {}).keys():
+        keep.setdefault(str(name), "docs_home")
+    return keep
+
+
+def limits_of(gates: dict[str, Any]) -> dict[str, Any]:
+    limits = gates.get("limits") or {}
+    return {
+        "archive_days": as_float(limits.get("archive_days"), DEFAULT_DAYS),
+        "root_entries_max": as_int(limits.get("root_entries_max"), 1200),
+        "root_md_max": as_int(limits.get("root_md_max"), 200),
+    }
+
+
+# --------------------------------------------------------------------------
+# 盘点
+# --------------------------------------------------------------------------
+
+def classify(root: Path, days: float, now: float) -> tuple[list[dict[str, Any]], dict[str, int]]:
+    gates = load_gates(root)
+    protected = protected_names(gates)
+    entries: list[dict[str, Any]] = []
+    counts = {"total": 0, "files": 0, "dirs": 0, "protected": 0, "recent": 0, "due": 0}
+
+    try:
+        children = sorted(root.iterdir(), key=lambda p: p.name.lower())
+    except OSError as exc:
+        err("无法读取根目录：%s" % exc)
+        return [], counts
+
+    for path in children:
+        name = path.name
+        try:
+            st = path.stat()
+        except OSError:
+            continue
+        is_dir = path.is_dir()
+        age_days = max(0.0, (now - st.st_mtime) / 86400.0)
+        counts["total"] += 1
+        counts["dirs" if is_dir else "files"] += 1
+
+        if name in protected:
+            status = "protected"
+            reason = protected[name]
+        elif name.startswith("."):
+            status = "protected"
+            reason = "点文件 / 隐藏配置"
+        elif is_dir:
+            status = "dir"
+            reason = "目录不搬（避免连带子树）"
+        elif age_days < days:
+            status = "recent"
+            reason = "未到期"
+        else:
+            status = "due"
+            reason = "超期未归档"
+
+        counts[status] = counts.get(status, 0) + 1
+        entries.append(
+            {
+                "name": name,
+                "path": rel(root, path),
+                "type": "dir" if is_dir else "file",
+                "size": st.st_size,
+                "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
+                "age_days": round(age_days, 2),
+                "status": status,
+                "reason": reason,
+            }
+        )
+    return entries, counts
+
+
+def warnings_of(root: Path, counts: dict[str, int], limits: dict[str, Any]) -> list[str]:
+    warns: list[str] = []
+    if counts["total"] > limits["root_entries_max"]:
+        warns.append(
+            "根目录条目 %d 超过上限 %d（规则 0.30）" % (counts["total"], limits["root_entries_max"])
+        )
+    try:
+        md_count = sum(1 for p in root.glob("*.md") if p.is_file())
+    except OSError:
+        md_count = 0
+    if md_count > limits["root_md_max"]:
+        warns.append("根目录 md %d 超过上限 %d" % (md_count, limits["root_md_max"]))
+    return warns
+
+
+# --------------------------------------------------------------------------
+# 归档：只移动 + 写台账
+# --------------------------------------------------------------------------
+
+def unique_dest(dest: Path) -> Path:
+    if not dest.exists():
+        return dest
+    stem, suffix = dest.stem, dest.suffix
+    order = 2
+    while True:
+        candidate = dest.with_name("%s.__%d%s" % (stem, order, suffix))
+        if not candidate.exists():
+            return candidate
+        order += 1
+
+
+def move_one(root: Path, entry: dict[str, Any], now: float) -> dict[str, Any]:
+    src = root / entry["name"]
+    mtime = datetime.fromisoformat(entry["mtime"]).timestamp()
+    bucket = datetime.fromtimestamp(mtime).strftime("%Y-%m")
+    dst_dir = root / ARCHIVE_DIR / bucket
+    record: dict[str, Any] = {
+        "ts": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
+        "rule": RULE,
+        "action": "move",
+        "src": entry["path"],
+        "size": entry["size"],
+        "mtime": entry["mtime"],
+        "sha256": "",
+        "ok": False,
+    }
+    try:
+        digest = sha256_file(src)
+        dst_dir.mkdir(parents=True, exist_ok=True)
+        dst = unique_dest(dst_dir / src.name)
+        shutil.move(str(src), str(dst))
+        ok = dst.is_file() and not src.exists()
+        record.update(
+            {
+                "dst": rel(root, dst),
+                "sha256": digest,
+                "ok": ok,
+                "error": "" if ok else "移动后校验失败",
+            }
+        )
+        if ok:
+            append_ledger(root, record)
+    except OSError as exc:
+        record.update({"dst": "", "error": str(exc)})
+        err("归档失败 %s：%s" % (entry["name"], exc))
+    return record
+
+
+def append_ledger(root: Path, record: dict[str, Any]) -> None:
+    archive = root / ARCHIVE_DIR
+    archive.mkdir(parents=True, exist_ok=True)
+    jsonl = archive / LEDGER_JSONL
+    with jsonl.open("a", encoding="utf-8", newline="\n") as fh:
+        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
+
+    markdown = archive / LEDGER_MD
+    fresh = not markdown.exists()
+    row = "| {ts} | {action} | {src} | {dst} | {size} | {sha} |\n".format(
+        ts=record["ts"],
+        action=record["action"],
+        src=record["src"],
+        dst=record.get("dst", ""),
+        size=record["size"],
+        sha=(record["sha256"][:16] + "…") if record.get("sha256") else "",
+    )
+    with markdown.open("a", encoding="utf-8", newline="\n") as fh:
+        if fresh:
+            fh.write(LEDGER_HEADER)
+        fh.write(row)
+
+
+# --------------------------------------------------------------------------
+# 输出
+# --------------------------------------------------------------------------
+
+def render(report: dict[str, Any], show_all: bool) -> None:
+    log("根目录归档盘点（规则 %s）" % RULE)
+    log("  root   : %s" % report["root"])
+    log("  阈值   : %s 天（gates.json limits.archive_days）" % report["days"])
+    counts = report["counts"]
+    log("  条目   : %d（文件 %d / 目录 %d）" % (counts["total"], counts["files"], counts["dirs"]))
+    log(
+        "  上限   : 条目 %d / 根 md %d"
+        % (report["limits"]["root_entries_max"], report["limits"]["root_md_max"])
+    )
+    log(
+        "  受保护 : %d    未到期: %d    到期: %d"
+        % (counts["protected"], counts["recent"], counts["due"])
+    )
+    for warn in report["warnings"]:
+        log("  [WARN] %s" % warn)
+
+    due = report["due"]
+    if due:
+        log("")
+        log("到期未归档: %d" % len(due))
+        for item in due:
+            log(
+                "  - %-40s age=%5.1fd  size=%s"
+                % (item["name"], item["age_days"], human_size(item["size"]))
+            )
+
+    if report["applied"]:
+        log("")
+        log("已归档: %d 项 -> %s/" % (len(report["applied"]), ARCHIVE_DIR))
+        for rec in report["applied"]:
+            flag = "OK " if rec["ok"] else "ERR"
+            log("  [%s] %s -> %s" % (flag, rec["src"], rec.get("dst") or rec.get("error", "")))
+        log("  台账: %s/%s" % (ARCHIVE_DIR, LEDGER_JSONL))
+    elif due:
+        log("")
+        log(
+            "提示: python -X utf8 archive-inventory.py --apply   # 归档上述 %d 个文件"
+            % len(due)
+        )
+
+    if show_all:
+        log("")
+        for item in report["all"]:
+            log("  [%-9s] %-40s %s" % (item["status"], item["name"], item["reason"]))
+
+
+# --------------------------------------------------------------------------
+# 自测（临时目录，零副作用）
+# --------------------------------------------------------------------------
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    with tempfile.TemporaryDirectory(prefix="archive-inv-") as tmp:
+        root = Path(tmp)
+        (root / "gates.json").write_text(
+            json.dumps(
+                {
+                    "limits": {"archive_days": 10, "root_entries_max": 1200, "root_md_max": 200},
+                    "gates": [{"file": "keep.py", "rule": "0.30"}],
+                    "entry_pointers": ["CLAUDE.md"],
+                }
+            ),
+            encoding="utf-8",
+        )
+        old = root / "old_oneoff.py"
+        old.write_text("x = 1\n", encoding="utf-8")
+        keep = root / "keep.py"
+        keep.write_text("y = 2\n", encoding="utf-8")
+        fresh = root / "fresh.py"
+        fresh.write_text("z = 3\n", encoding="utf-8")
+        sub = root / "sub"
+        sub.mkdir()
+        (sub / "a.py").write_text("a = 1\n", encoding="utf-8")
+        past = time.time() - 30 * 86400
+        for p in (old, keep, sub / "a.py"):
+            os.utime(p, (past, past))
+
+        entries, counts = classify(root, 10, time.time())
+        by_name = {e["name"]: e for e in entries}
+        check("超期文件判为 due", by_name["old_oneoff.py"]["status"] == "due")
+        check("gates.json 登记文件受保护", by_name["keep.py"]["status"] == "protected")
+        check("新文件未到期", by_name["fresh.py"]["status"] == "recent")
+        check("目录不搬", by_name["sub"]["status"] == "dir")
+        check("计数自洽", counts["due"] == 1 and counts["total"] == len(entries))
+
+        rec = move_one(root, by_name["old_oneoff.py"], time.time())
+        check("移动成功", rec["ok"] and not old.exists())
+        moved = list((root / ARCHIVE_DIR).glob("*/old_oneoff.py"))
+        check("落到 _archive/<YYYY-MM>/", len(moved) == 1)
+        check("sha256 已记账", len(rec["sha256"]) == 64)
+        ledger = (root / ARCHIVE_DIR / LEDGER_JSONL).read_text(encoding="utf-8").splitlines()
+        check("JSONL 台账一条记录", len(ledger) == 1 and json.loads(ledger[0])["ok"])
+        md = (root / ARCHIVE_DIR / LEDGER_MD).read_text(encoding="utf-8")
+        check("Markdown 台账含表头", "sha256" in md and "old_oneoff.py" in md)
+        check("受保护文件仍在", keep.exists())
+        check("零删除：子目录仍在", (sub / "a.py").exists())
+
+        entries2, _ = classify(root, 10, time.time())
+        check("归档后不再有 due", all(e["status"] != "due" for e in entries2))
+
+        # 同名冲突：第二次归档应生成 __2 后缀，不覆盖
+        dup_src = root / "dup.py"
+        dup_src.write_text("d = 1\n", encoding="utf-8")
+        os.utime(dup_src, (past, past))
+        month = datetime.fromtimestamp(past).strftime("%Y-%m")
+        (root / ARCHIVE_DIR / month).mkdir(parents=True, exist_ok=True)
+        (root / ARCHIVE_DIR / month / "dup.py").write_text("older\n", encoding="utf-8")
+        dup_entry = {
+            "name": "dup.py",
+            "path": "dup.py",
+            "size": dup_src.stat().st_size,
+            "mtime": datetime.fromtimestamp(past).isoformat(timespec="seconds"),
+        }
+        rec2 = move_one(root, dup_entry, time.time())
+        check("重名不覆盖，生成 __2", rec2["ok"] and "__2" in rec2["dst"])
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="archive-inventory.py",
+        description="根目录归档闸（规则 0.30）：只移动、零删除、自动台账；默认 dry-run。",
+    )
+    ap.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
+    ap.add_argument("--days", type=float, default=None, help="覆盖期满天数（缺省取 gates.json）")
+    ap.add_argument(
+        "--apply", action="store_true", help="真正执行归档（移动到 _archive/<YYYY-MM>/）"
+    )
+    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON（stdout 只有 JSON）")
+    ap.add_argument("--all", action="store_true", help="人类可读模式下列出全部根条目")
+    ap.add_argument("--now", default=None, help="诊断用：固定当前时间（ISO8601）")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（临时目录）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    root = Path(args.root).resolve()
+    if not root.is_dir():
+        err("根目录不存在或不是目录：%s" % root)
+        return 2
+
+    gates = load_gates(root)
+    limits = limits_of(gates)
+    days = args.days if args.days is not None else limits["archive_days"]
+    if days < 0:
+        err("--days 不能为负数")
+        return 2
+    now = now_ts(args.now)
+
+    entries, counts = classify(root, days, now)
+    due = [e for e in entries if e["status"] == "due"]
+    warnings = warnings_of(root, counts, limits)
+
+    applied: list[dict[str, Any]] = []
+    if args.apply and due:
+        for item in due:
+            applied.append(move_one(root, item, now))
+        entries, counts = classify(root, days, now)
+        due = [e for e in entries if e["status"] == "due"]
+
+    report = {
+        "rule": RULE,
+        "root": str(root),
+        "days": days,
+        "now": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
+        "limits": limits,
+        "counts": counts,
+        "warnings": warnings,
+        "due": due,
+        "applied": applied,
+        "all": entries,
+        "archive_dir": ARCHIVE_DIR,
+        "ledger": "%s/%s" % (ARCHIVE_DIR, LEDGER_JSONL),
+    }
+
+    if args.json:
+        payload = dict(report)
+        if not args.all:
+            payload.pop("all", None)
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        render(report, args.all)
+
+    if args.apply:
+        return 0 if all(r["ok"] for r in applied) else 1
+    return 1 if due else 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/archive-plan.py
+++ b/archive-plan.py
@@ -1,6 +1,429 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement archive-plan.py."""
+"""archive-plan.py —— 一次性脚本归档计划器（规则 0.30）
+
+定位
+----
+把根目录里散落的一次性脚本（fix_ / tmp_ / probe_ / check_ 一类）按「族」归拢，
+生成归档计划；**默认只出清单，不移动任何文件**。真正执行必须双开关：
+
+    python -X utf8 archive-plan.py                      # dry-run，只打印计划
+    python -X utf8 archive-plan.py --family fix         # 只看某一族
+    python -X utf8 archive-plan.py --json               # 机器可读
+    python -X utf8 archive-plan.py --apply --confirm    # 真正移动到 _archive/one-off/<族>/
+
+安全约束
+--------
+1. 长期门禁工具（gates.json 登记项 + 内置常驻名单）无条件保护，永不出现在计划里；
+2. `--apply` 缺 `--confirm` 直接拒绝（rc=2），避免手滑；
+3. 只移动、零删除；重名自动加 `.__N` 后缀，绝不覆盖既有归档；
+4. 根目录一级目录与点文件不参与；只处理脚本类后缀。
+
+退出码
+------
+    0  计划已输出 / 归档完成
+    1  归档时有条目失败
+    2  参数错误（含 --apply 缺 --confirm）
+"""
+
+from __future__ import annotations
+
+import argparse
+import json
+import re
+import shutil
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import time
+from datetime import datetime
+from pathlib import Path
+from typing import Any
+
+RULE = "0.30"
+ARCHIVE_ROOT = Path("_archive") / "one-off"
+LEDGER = Path("_archive") / "ONE_OFF_LEDGER.jsonl"
+
+SCRIPT_SUFFIXES = (".py", ".ps1", ".bat", ".cmd", ".sh", ".js", ".mjs")
+
+# 常驻工具：即使 gates.json 缺失也绝不归档
+LONG_TERM = {
+    "announce.py",
+    "announce_helper.py",
+    "announce_stages.py",
+    "archive-inventory.py",
+    "archive-plan.py",
+    "check-project.bat",
+    "check-project.ps1",
+    "delete-guard.py",
+    "delete-guard.policy.json",
+    "demand-gate.py",
+    "deploy_gate.py",
+    "g0_selftest.py",
+    "invariants.py",
+    "issue-inbox.py",
+    "local-validate.bat",
+    "mcserver-restart-guard.py",
+    "mcserver-restart-window.py",
+    "memory-compress.py",
+    "memory-index.py",
+    "memory-map.py",
+    "needrestart-hook-mcserver.py",
+    "p1-mga-supervise.py",
+    "panel-check.py",
+    "panel_manager.py",
+    "phy-upload.py",
+    "plugin-update-check.py",
+    "plugin-verify.py",
+    "rcon-query.py",
+    "rcon_lib.py",
+    "register-file.bat",
+    "register-file.ps1",
+    "secret-scan.py",
+    "server-write-lock.sh",
+    "taletown-brief.py",
+    "ttc-consistency.py",
+    "update-progress.bat",
+    "update-progress.ps1",
+    "verify-architecture.py",
+    "verify-rule011.ps1",
+    "world-inventory-guard.sh",
+    "write-lock.ps1",
+    "writeback-check.py",
+}
+
+FAMILY_RE = re.compile(r"^[A-Za-z]+")
+
+
+# --------------------------------------------------------------------------
+# 基础
+# --------------------------------------------------------------------------
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[archive-plan] " + msg, file=sys.stderr, flush=True)
+
+
+def human_size(n: int) -> str:
+    size = float(n)
+    for unit in ("B", "KB", "MB", "GB"):
+        if size < 1024 or unit == "GB":
+            return ("%dB" % int(size)) if unit == "B" else ("%.1f%s" % (size, unit))
+        size /= 1024.0
+    return "%dB" % n
+
+
+def load_gates(root: Path) -> dict[str, Any]:
+    path = root / "gates.json"
+    if not path.is_file():
+        return {}
+    try:
+        data = json.loads(path.read_text(encoding="utf-8"))
+    except (OSError, json.JSONDecodeError) as exc:
+        err("gates.json 不可解析，按内置名单保护：%s" % exc)
+        return {}
+    return data if isinstance(data, dict) else {}
+
+
+def protected_set(gates: dict[str, Any]) -> dict[str, str]:
+    keep = {name: "内置常驻工具" for name in LONG_TERM}
+    for gate in gates.get("gates") or []:
+        if isinstance(gate, dict) and gate.get("file"):
+            keep[str(gate["file"])] = "gates.json 登记门禁（规则 %s）" % (gate.get("rule") or "?")
+    for pointer in gates.get("entry_pointers") or []:
+        first = str(pointer).replace("\\", "/").split("/")[0]
+        if first:
+            keep[first] = "入口指针"
+    return keep
+
+
+def family_of(name: str) -> str:
+    """把 fix_sponsor_system.py 归到 fix 族，_9req_x.py 归到 _9req 族。"""
+    stem = Path(name).stem.replace("-", "_")
+    if stem.startswith("_"):
+        core = stem.lstrip("_")
+        head = core.split("_")[0] if core else ""
+        return "_" + (head or "misc")
+    match = FAMILY_RE.match(stem)
+    return match.group(0).lower() if match else "misc"
+
+
+# --------------------------------------------------------------------------
+# 扫描与计划
+# --------------------------------------------------------------------------
+
+def scan(root: Path, min_age: float, now: float, family: str | None = None) -> dict[str, Any]:
+    gates = load_gates(root)
+    protected = protected_set(gates)
+    candidates: list[dict[str, Any]] = []
+    skipped: list[dict[str, str]] = []
+
+    try:
+        children = sorted(root.iterdir(), key=lambda p: p.name.lower())
+    except OSError as exc:
+        return {"candidates": [], "skipped": [], "error": str(exc), "families": {}}
+
+    for path in children:
+        name = path.name
+        if path.is_dir():
+            continue
+        if name.startswith("."):
+            skipped.append({"name": name, "reason": "点文件"})
+            continue
+        if path.suffix.lower() not in SCRIPT_SUFFIXES:
+            continue
+        if name in protected:
+            skipped.append({"name": name, "reason": protected[name]})
+            continue
+        try:
+            st = path.stat()
+        except OSError:
+            continue
+        age = max(0.0, (now - st.st_mtime) / 86400.0)
+        if age < min_age:
+            skipped.append({"name": name, "reason": "未满 %.0f 天" % min_age})
+            continue
+        fam = family_of(name)
+        if family and fam != family:
+            continue
+        candidates.append(
+            {
+                "name": name,
+                "family": fam,
+                "size": st.st_size,
+                "age_days": round(age, 2),
+                "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
+                "dest": (ARCHIVE_ROOT / fam / name).as_posix(),
+            }
+        )
+
+    families: dict[str, list[dict[str, Any]]] = {}
+    for item in candidates:
+        families.setdefault(item["family"], []).append(item)
+    return {"candidates": candidates, "skipped": skipped, "families": families, "error": ""}
+
+
+# --------------------------------------------------------------------------
+# 执行（只有 --apply --confirm 才会走到这里）
+# --------------------------------------------------------------------------
+
+def unique_dest(dest: Path) -> Path:
+    if not dest.exists():
+        return dest
+    stem, suffix = dest.stem, dest.suffix
+    order = 2
+    while True:
+        candidate = dest.with_name("%s.__%d%s" % (stem, order, suffix))
+        if not candidate.exists():
+            return candidate
+        order += 1
+
+
+def apply_plan(root: Path, candidates: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
+    ledger_path = root / LEDGER
+    ledger_path.parent.mkdir(parents=True, exist_ok=True)
+    results: list[dict[str, Any]] = []
+    for item in candidates:
+        src = root / item["name"]
+        dst_dir = root / ARCHIVE_ROOT / item["family"]
+        record: dict[str, Any] = {
+            "ts": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
+            "rule": RULE,
+            "action": "move",
+            "src": item["name"],
+            "size": item["size"],
+            "ok": False,
+        }
+        try:
+            dst_dir.mkdir(parents=True, exist_ok=True)
+            dst = unique_dest(dst_dir / src.name)
+            shutil.move(str(src), str(dst))
+            record.update(
+                {
+                    "dst": dst.relative_to(root).as_posix(),
+                    "ok": dst.is_file() and not src.exists(),
+                }
+            )
+        except OSError as exc:
+            record.update({"dst": "", "error": str(exc), "ok": False})
+            err("归档失败 %s：%s" % (item["name"], exc))
+        results.append(record)
+        if record["ok"]:
+            with ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
+                fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
+    return results
+
+
+# --------------------------------------------------------------------------
+# 输出
+# --------------------------------------------------------------------------
+
+def render(plan: dict[str, Any], root: Path, dry_run: bool) -> None:
+    families = plan["families"]
+    candidates = plan["candidates"]
+    log("一次性脚本归档计划（规则 %s）%s" % (RULE, "—— dry-run，不移动任何文件" if dry_run else "—— APPLY"))
+    log("  root: %s" % root)
+    log("  候选: %d 个脚本，分 %d 族" % (len(candidates), len(families)))
+    for fam in sorted(families):
+        items = families[fam]
+        log("")
+        log("  族 %s（%d 个） -> %s/" % (fam, len(items), (ARCHIVE_ROOT / fam).as_posix()))
+        for item in items:
+            log(
+                "    - %-38s age=%6.1fd  size=%s  -> %s"
+                % (item["name"], item["age_days"], human_size(item["size"]), item["dest"])
+            )
+    log("")
+    log("  受保护/跳过: %d 个（常驻门禁、点文件、未满期限）" % len(plan["skipped"]))
+    if dry_run and candidates:
+        log("  执行: python -X utf8 archive-plan.py --apply --confirm")
+    if not candidates:
+        log("  没有需要归档的一次性脚本。")
+
+
+# --------------------------------------------------------------------------
+# 自测
+# --------------------------------------------------------------------------
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    with tempfile.TemporaryDirectory(prefix="archive-plan-") as tmp:
+        root = Path(tmp)
+        (root / "gates.json").write_text(
+            json.dumps({"gates": [{"file": "keep.py", "rule": "0.30"}]}), encoding="utf-8"
+        )
+        for name, body in (
+            ("fix_a.py", "a = 1\n"),
+            ("fix_b.py", "b = 1\n"),
+            ("tmp_c.py", "c = 1\n"),
+            ("_9req_d.py", "d = 1\n"),
+            ("keep.py", "k = 1\n"),
+            ("announce.py", "n = 1\n"),
+            ("README.md", "# readme\n"),
+        ):
+            (root / name).write_text(body, encoding="utf-8")
+        (root / "sub").mkdir()
+
+        plan = scan(root, 0.0, time.time())
+        names = {c["name"] for c in plan["candidates"]}
+        check("捕获一次性脚本", names == {"fix_a.py", "fix_b.py", "tmp_c.py", "_9req_d.py"})
+        check("gates.json 登记项受保护", "keep.py" not in names)
+        check("内置常驻名单受保护", "announce.py" not in names)
+        check("非脚本后缀忽略", "README.md" not in names)
+        check("目录不参与", "sub" not in names)
+        check("族推断 fix", {c["family"] for c in plan["candidates"] if c["name"].startswith("fix")} == {"fix"})
+        check("族推断 _9req", next(c["family"] for c in plan["candidates"] if c["name"] == "_9req_d.py") == "_9req")
+        check("分族计数", len(plan["families"]) == 3)
+
+        filtered = scan(root, 0.0, time.time(), family="fix")
+        check("--family 过滤有效", {c["name"] for c in filtered["candidates"]} == {"fix_a.py", "fix_b.py"})
+
+        results = apply_plan(root, plan["candidates"], time.time())
+        check("全部移动成功", all(r["ok"] for r in results))
+        check("按族落盘", (root / ARCHIVE_ROOT / "fix" / "fix_a.py").is_file())
+        check("源文件已消失", not (root / "fix_a.py").exists())
+        ledger = (root / LEDGER).read_text(encoding="utf-8").splitlines()
+        check("台账逐条记录", len(ledger) == len(plan["candidates"]))
+        check("受保护文件原样保留", (root / "keep.py").is_file() and (root / "announce.py").is_file())
+        check("零删除：目录仍在", (root / "sub").is_dir())
+
+        after = scan(root, 0.0, time.time())
+        check("归档后无候选", not after["candidates"])
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="archive-plan.py",
+        description="一次性脚本归档计划器（规则 0.30）：默认只列清单；执行需 --apply --confirm。",
+    )
+    ap.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
+    ap.add_argument("--family", default=None, help="只看某一族（如 fix / tmp / _9req）")
+    ap.add_argument("--min-age", type=float, default=0.0, help="只列 mtime 超过 N 天的脚本（默认 0）")
+    ap.add_argument("--json", action="store_true", help="机器可读 JSON")
+    ap.add_argument("--apply", action="store_true", help="真正执行归档（必须同时给 --confirm）")
+    ap.add_argument("--confirm", action="store_true", help="二次确认开关")
+    ap.add_argument("--now", default=None, help="诊断用：固定当前时间（ISO8601）")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（临时目录）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    root = Path(args.root).resolve()
+    if not root.is_dir():
+        err("根目录不存在或不是目录：%s" % root)
+        return 2
+    if args.apply and not args.confirm:
+        err("拒绝执行：--apply 必须配合 --confirm 二次确认（默认只出计划）。")
+        return 2
+    if args.min_age < 0:
+        err("--min-age 不能为负数")
+        return 2
+
+    now = datetime.fromisoformat(args.now).timestamp() if args.now else time.time()
+    plan = scan(root, args.min_age, now, args.family)
+    if plan.get("error"):
+        err("扫描失败：%s" % plan["error"])
+        return 2
+
+    applied: list[dict[str, Any]] = []
+    if args.apply:
+        applied = apply_plan(root, plan["candidates"], now)
+
+    if args.json:
+        payload = {
+            "rule": RULE,
+            "root": str(root),
+            "dry_run": not args.apply,
+            "family": args.family,
+            "counts": {
+                "candidates": len(plan["candidates"]),
+                "families": len(plan["families"]),
+                "skipped": len(plan["skipped"]),
+            },
+            "families": plan["families"],
+            "candidates": plan["candidates"],
+            "skipped": plan["skipped"],
+            "applied": applied,
+            "archive_root": ARCHIVE_ROOT.as_posix(),
+            "ledger": LEDGER.as_posix(),
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        render(plan, root, not args.apply)
+        if applied:
+            log("")
+            log("已归档 %d 项：" % len(applied))
+            for rec in applied:
+                log("  [%s] %s -> %s" % ("OK " if rec["ok"] else "ERR", rec["src"], rec.get("dst") or rec.get("error", "")))
+            log("  台账: %s" % LEDGER.as_posix())
+
+    if args.apply:
+        return 0 if all(r["ok"] for r in applied) else 1
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/writeback-check.py
+++ b/writeback-check.py
@@ -1,6 +1,438 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement writeback-check.py."""
+"""writeback-check.py —— 四方回写一致性校验（规则 0.22 / 0.17，只读）
+
+「四方」= 一次变更必须同时回写到四处，缺一即为漂移：
+
+    ① CHANGELOG.md        变更索引（改了什么都留一行）
+    ② FILE_REGISTRY.md    文件登记（新增/改名/下线都要登记）
+    ③ BATCH_BOARD.md      批次状态（需求处于哪个批次、什么状态）
+    ④ _demands/<ID>/      证据包（必读核销、方案、验收销账、_evidence.json）
+
+本脚本只读：不写、不建、不删任何文件；只做交叉核对并给退出码。
+
+用法
+----
+    python -X utf8 writeback-check.py                      # 校验全部需求
+    python -X utf8 writeback-check.py --demand B-167       # 只校验一个
+    python -X utf8 writeback-check.py --file a.py --file b.py
+    python -X utf8 writeback-check.py --json --verbose
+    python -X utf8 writeback-check.py --selftest
+
+退出码
+------
+    0  全绿（或没有可校验的需求）
+    1  存在 FAIL（回写缺失 / 文档互相矛盾）
+    2  参数或路径错误
+"""
+
+from __future__ import annotations
+
+import argparse
+import hashlib
+import json
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from typing import Any
+
+RULE = "0.22 / 0.17"
+
+DEFAULT_DOCS = {
+    "变更索引": "CHANGELOG.md",
+    "文件登记": "FILE_REGISTRY.md",
+    "批次状态": "BATCH_BOARD.md",
+    "证据包": "_demands",
+}
+
+# 需求证据包里必须出现的文档前缀（00 必读核销 / 06 验收销账）
+REQUIRED_DOC_PREFIXES = ("00", "06")
+# 建议出现，缺失只告警
+ADVISORY_DOC_PREFIXES = ("01", "02", "05", "07")
+
+
+# --------------------------------------------------------------------------
+# 基础
+# --------------------------------------------------------------------------
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[writeback-check] " + msg, file=sys.stderr, flush=True)
+
+
+def read_text(path: Path) -> str:
+    try:
+        return path.read_text(encoding="utf-8", errors="replace")
+    except OSError:
+        return ""
+
+
+def load_json(path: Path) -> Any:
+    try:
+        return json.loads(path.read_text(encoding="utf-8"))
+    except (OSError, json.JSONDecodeError):
+        return None
+
+
+def load_gates(root: Path) -> dict[str, Any]:
+    path = root / "gates.json"
+    data = load_json(path) if path.is_file() else None
+    return data if isinstance(data, dict) else {}
+
+
+def docs_paths(root: Path, gates: dict[str, Any]) -> dict[str, Path]:
+    paths = {key: root / name for key, name in DEFAULT_DOCS.items()}
+    for key, name in (gates.get("docs_home") or {}).items():
+        if key in paths and isinstance(name, str) and name.strip():
+            paths[key] = root / name.strip()
+    return paths
+
+
+def snapshot(root: Path) -> dict[str, str]:
+    """自测用：目录内容指纹，证明本脚本只读。"""
+    digest = {}
+    for path in sorted(root.rglob("*")):
+        if path.is_file():
+            try:
+                digest[path.relative_to(root).as_posix()] = hashlib.sha256(
+                    path.read_bytes()
+                ).hexdigest()
+            except OSError:
+                digest[path.relative_to(root).as_posix()] = "unreadable"
+    return digest
+
+
+# --------------------------------------------------------------------------
+# 单个需求的四方核对
+# --------------------------------------------------------------------------
+
+def check_surface_text(
+    surface: str, path: Path, needle: str, required: bool
+) -> dict[str, Any]:
+    if not path.is_file():
+        level = "FAIL" if required else "WARN"
+        return {
+            "surface": surface,
+            "status": level,
+            "detail": "文档不存在: %s" % path.name,
+        }
+    text = read_text(path)
+    hits = [i + 1 for i, line in enumerate(text.splitlines()) if needle in line]
+    if hits:
+        preview = text.splitlines()[hits[0] - 1].strip()
+        if len(preview) > 100:
+            preview = preview[:100] + "…"
+        return {
+            "surface": surface,
+            "status": "PASS",
+            "detail": "命中 %d 处（L%s: %s）" % (len(hits), hits[0], preview),
+            "lines": hits,
+        }
+    return {
+        "surface": surface,
+        "status": "FAIL" if required else "WARN",
+        "detail": "%s 中找不到 %s" % (path.name, needle),
+        "lines": [],
+    }
+
+
+def check_evidence(root: Path, demand_dir: Path) -> list[dict[str, Any]]:
+    results: list[dict[str, Any]] = []
+    files = sorted(p.name for p in demand_dir.iterdir() if p.is_file())
+
+    missing = [
+        prefix for prefix in REQUIRED_DOC_PREFIXES
+        if not any(name.startswith(prefix) for name in files)
+    ]
+    results.append(
+        {
+            "surface": "④ 证据包（必备文档）",
+            "status": "FAIL" if missing else "PASS",
+            "detail": ("缺 %s" % ", ".join(missing + ["_"])) if missing else "00/06 均在",
+        }
+    )
+
+    advisory = [
+        prefix for prefix in ADVISORY_DOC_PREFIXES
+        if not any(name.startswith(prefix) for name in files)
+    ]
+    results.append(
+        {
+            "surface": "④ 证据包（建议文档）",
+            "status": "WARN" if advisory else "PASS",
+            "detail": ("缺 %s" % ", ".join(advisory)) if advisory else "01/02/05/07 齐全",
+        }
+    )
+
+    evidence = demand_dir / "_evidence.json"
+    data = load_json(evidence) if evidence.is_file() else None
+    if not evidence.is_file():
+        results.append({"surface": "④ 证据包（_evidence.json）", "status": "FAIL", "detail": "文件缺失"})
+    elif not isinstance(data, dict):
+        results.append({"surface": "④ 证据包（_evidence.json）", "status": "FAIL", "detail": "不是合法 JSON 对象"})
+    elif not data:
+        results.append({"surface": "④ 证据包（_evidence.json）", "status": "WARN", "detail": "对象为空"})
+    else:
+        results.append(
+            {
+                "surface": "④ 证据包（_evidence.json）",
+                "status": "PASS",
+                "detail": "键 %d 个" % len(data),
+            }
+        )
+
+    state = demand_dir / "_state.json"
+    data = load_json(state) if state.is_file() else None
+    if state.is_file() and isinstance(data, dict):
+        status = str(data.get("status") or data.get("state") or "?").lower()
+        closed = status in {"closed", "done", "完成", "已销账", "pass"}
+        results.append(
+            {
+                "surface": "④ 需求状态",
+                "status": "PASS" if closed else "WARN",
+                "detail": "status=%s" % status,
+            }
+        )
+    return results
+
+
+def check_demand(
+    root: Path,
+    demand_dir: Path,
+    docs: dict[str, Path],
+    changed_files: list[str],
+) -> dict[str, Any]:
+    demand_id = demand_dir.name
+    checks: list[dict[str, Any]] = []
+
+    checks.append(check_surface_text("① 变更索引", docs["变更索引"], demand_id, required=True))
+    checks.append(check_surface_text("② 文件登记", docs["文件登记"], demand_id, required=True))
+    checks.append(check_surface_text("③ 批次状态", docs["批次状态"], demand_id, required=True))
+    checks.extend(check_evidence(root, demand_dir))
+
+    # ② 附带：本次变更文件必须逐个登记
+    registry = docs["文件登记"]
+    if changed_files:
+        if not registry.is_file():
+            checks.append(
+                {
+                    "surface": "② 变更文件登记",
+                    "status": "FAIL",
+                    "detail": "FILE_REGISTRY.md 缺失，无法登记 %d 个变更文件" % len(changed_files),
+                }
+            )
+        else:
+            text = read_text(registry)
+            missing = [name for name in changed_files if name not in text]
+            checks.append(
+                {
+                    "surface": "② 变更文件登记",
+                    "status": "FAIL" if missing else "PASS",
+                    "detail": ("未登记: %s" % ", ".join(missing)) if missing else "%d 个文件均已登记" % len(changed_files),
+                }
+            )
+
+    fails = [c for c in checks if c["status"] == "FAIL"]
+    warns = [c for c in checks if c["status"] == "WARN"]
+    return {
+        "id": demand_id,
+        "dir": demand_dir.relative_to(root).as_posix(),
+        "checks": checks,
+        "ok": not fails,
+        "fails": len(fails),
+        "warns": len(warns),
+    }
+
+
+# --------------------------------------------------------------------------
+# 总校验
+# --------------------------------------------------------------------------
+
+def discover_demands(root: Path, docs: dict[str, Path], only: str | None) -> list[Path]:
+    home = docs["证据包"]
+    if only:
+        candidate = home / only
+        return [candidate] if candidate.is_dir() else []
+    if not home.is_dir():
+        return []
+    return sorted(
+        (p for p in home.iterdir() if p.is_dir() and not p.name.startswith(".")),
+        key=lambda p: p.name.lower(),
+    )
+
+
+def run(root: Path, only: str | None, changed_files: list[str], verbose: bool) -> dict[str, Any]:
+    gates = load_gates(root)
+    docs = docs_paths(root, gates)
+    demands = discover_demands(root, docs, only)
+    results = [check_demand(root, d, docs, changed_files) for d in demands]
+    fails = sum(r["fails"] for r in results)
+    warns = sum(r["warns"] for r in results)
+    return {
+        "rule": RULE,
+        "root": str(root),
+        "docs": {k: v.as_posix() for k, v in docs.items()},
+        "demands": results,
+        "summary": {
+            "demands": len(results),
+            "checks": sum(len(r["checks"]) for r in results),
+            "fails": fails,
+            "warns": warns,
+        },
+        "ok": fails == 0,
+        "verbose": verbose,
+    }
+
+
+def render(report: dict[str, Any]) -> None:
+    log("四方回写一致性校验（规则 %s）—— 只读" % RULE)
+    log("  root: %s" % report["root"])
+    if not report["demands"]:
+        log("  [SKIP] 没有可校验的需求目录（_demands/<ID>/）")
+        return
+    for demand in report["demands"]:
+        log("")
+        log("需求 %s（%s）" % (demand["id"], demand["dir"]))
+        for check in demand["checks"]:
+            log("  [%-4s] %-22s %s" % (check["status"], check["surface"], check["detail"]))
+    summary = report["summary"]
+    log("")
+    log(
+        "汇总: 需求 %d / 检查 %d / FAIL %d / WARN %d"
+        % (summary["demands"], summary["checks"], summary["fails"], summary["warns"])
+    )
+    if report["ok"]:
+        log("结论: 四方回写一致。")
+    else:
+        log("结论: 存在漂移，按上面 FAIL 项补齐后重跑。")
+
+
+# --------------------------------------------------------------------------
+# 自测
+# --------------------------------------------------------------------------
+
+def _fixture(root: Path) -> Path:
+    demand = root / "_demands" / "DEMO-1"
+    demand.mkdir(parents=True)
+    (demand / "00_必读核销.md").write_text("# DEMO-1 必读\n", encoding="utf-8")
+    (demand / "06_验收与销账.md").write_text("# DEMO-1 验收\n", encoding="utf-8")
+    (demand / "_evidence.json").write_text(json.dumps({"items": [1]}), encoding="utf-8")
+    (demand / "_state.json").write_text(json.dumps({"status": "closed"}), encoding="utf-8")
+    (root / "CHANGELOG.md").write_text("# 变更索引\n- DEMO-1 完成\n", encoding="utf-8")
+    (root / "FILE_REGISTRY.md").write_text("# 文件登记\n- DEMO-1 a.py\n", encoding="utf-8")
+    (root / "BATCH_BOARD.md").write_text("# 批次\n- DEMO-1 closed\n", encoding="utf-8")
+    return demand
+
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    with tempfile.TemporaryDirectory(prefix="writeback-") as tmp:
+        root = Path(tmp)
+        _fixture(root)
+        before = snapshot(root)
+        report = run(root, None, ["a.py"], False)
+        check("齐全四方判绿", report["ok"] and report["summary"]["fails"] == 0)
+        check("① CHANGELOG 命中", any(c["surface"].startswith("①") and c["status"] == "PASS" for c in report["demands"][0]["checks"]))
+        check("② 变更文件已登记", any(c["surface"] == "② 变更文件登记" and c["status"] == "PASS" for c in report["demands"][0]["checks"]))
+        check("④ 证据包必备文档", any(c["surface"] == "④ 证据包（必备文档）" and c["status"] == "PASS" for c in report["demands"][0]["checks"]))
+        check("只读：文件内容未变", snapshot(root) == before)
+
+        # 制造漂移：批次板没有该需求
+        board = root / "BATCH_BOARD.md"
+        board.write_text("# 批次\n- 其他需求\n", encoding="utf-8")
+        drift = run(root, "DEMO-1", [], False)
+        check("缺 ③ 批次状态判 FAIL", not drift["ok"])
+        check("--demand 过滤生效", len(drift["demands"]) == 1)
+
+        # 未登记文件
+        board.write_text("# 批次\n- DEMO-1 closed\n", encoding="utf-8")
+        unreg = run(root, None, ["missing.py"], False)
+        check("未登记变更文件判 FAIL", not unreg["ok"])
+
+        # 缺必备文档：另建一个只有 06 的需求
+        bad_demand = root / "_demands" / "DEMO-2"
+        bad_demand.mkdir()
+        (bad_demand / "06_验收与销账.md").write_text("# DEMO-2 验收\n", encoding="utf-8")
+        (bad_demand / "_evidence.json").write_text("{}", encoding="utf-8")
+        missing = run(root, "DEMO-2", [], False)
+        detail = [c for c in missing["demands"][0]["checks"] if c["surface"].startswith("④ 证据包（必备")]
+        check("缺 00 文档判 FAIL", detail and detail[0]["status"] == "FAIL")
+
+        # 无需求目录 -> SKIP
+        empty = Path(tmp) / "empty"
+        empty.mkdir()
+        skip = run(empty, None, [], False)
+        check("无需求时 SKIP 绿", skip["ok"] and skip["summary"]["demands"] == 0)
+
+        # 文档路径可由 gates.json docs_home 覆盖
+        renamed = Path(tmp) / "renamed"
+        _fixture(renamed)
+        (renamed / "gates.json").write_text(
+            json.dumps({"docs_home": {"变更索引": "CHANGELOG.md"}}), encoding="utf-8"
+        )
+        check("gates.json docs_home 被采用", run(renamed, None, [], False)["ok"])
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="writeback-check.py",
+        description="四方回写一致性校验（规则 0.22 / 0.17，只读）。",
+    )
+    ap.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
+    ap.add_argument("--demand", default=None, help="只校验指定需求 ID")
+    ap.add_argument("--file", action="append", default=[], help="本次变更文件（可重复）")
+    ap.add_argument("--json", action="store_true", help="机器可读 JSON")
+    ap.add_argument("--verbose", action="store_true", help="输出全部命中行号")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（临时目录）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    root = Path(args.root).resolve()
+    if not root.is_dir():
+        err("根目录不存在或不是目录：%s" % root)
+        return 2
+    if args.demand and not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", args.demand):
+        err("需求 ID 非法：%s" % args.demand)
+        return 2
+
+    report = run(root, args.demand, args.file, args.verbose)
+    if args.json:
+        print(json.dumps(report, ensure_ascii=False, indent=2))
+    else:
+        render(report)
+        if args.verbose:
+            for demand in report["demands"]:
+                for check in demand["checks"]:
+                    if check.get("lines"):
+                        log("  %s L%s" % (check["surface"], check["lines"]))
+    return 0 if report["ok"] else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/memory-compress.py
+++ b/memory-compress.py
@@ -1,6 +1,314 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement memory-compress.py."""
+"""memory-compress.py —— MEMORY.md 索引无损压缩器（规则 0.29）
+
+为什么需要
+----------
+记忆索引越写越长，重复条目与空行会稀释检索命中率。本脚本只做「绝不丢信息」的压缩：
+
+    1) 同一小节内完全重复的索引行去重（保留首次出现的位置）；
+    2) 连续空行折叠为一行；
+    3) 行尾空白清理；
+    4) 文件末尾只保留一个换行。
+
+不动措辞、不合并不同条目、不调整顺序、不删任何唯一行。
+
+安全闸
+------
+写回前做无损校验：压缩前后「链接/路径目标集合」与「非空唯一行集合」必须完全一致，
+否则拒绝写回（rc=2）。`--apply` 会先备份到 `<file>.bak`，再原子替换。
+
+用法
+----
+    python -X utf8 memory-compress.py                 # 默认 --check，只报告
+    python -X utf8 memory-compress.py --apply         # 写回（先备份）
+    python -X utf8 memory-compress.py --file X.md --json
+    python -X utf8 memory-compress.py --selftest
+
+退出码
+------
+    0  已足够紧凑，或 --apply 成功写回
+    1  --check 发现有可压缩空间
+    2  参数错误 / 文件缺失 / 无损校验失败
+"""
+
+from __future__ import annotations
+
+import argparse
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from typing import Any
+
+DEFAULT_FILE = "MEMORY.md"
+BACKUP_SUFFIX = ".bak"
+
+LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
+PATH_RE = re.compile(
+    r"(?<![\w/.-])((?:\.{0,2}/)?[\w.-]+(?:/[\w.-]+)*\.(?:md|py|json|ya?ml|sh|ps1|txt|toml))"
+)
+BULLET_RE = re.compile(r"^[-*+]\s+")
+
+
+# --------------------------------------------------------------------------
+# 基础
+# --------------------------------------------------------------------------
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[memory-compress] " + msg, file=sys.stderr, flush=True)
+
+
+def pointers(text: str) -> set[str]:
+    return set(LINK_RE.findall(text)) | set(PATH_RE.findall(text))
+
+
+def unique_lines(text: str) -> set[str]:
+    return {line.rstrip() for line in text.splitlines() if line.strip()}
+
+
+# --------------------------------------------------------------------------
+# 压缩核心
+# --------------------------------------------------------------------------
+
+def compress(text: str) -> tuple[str, dict[str, Any]]:
+    out: list[str] = []
+    bucket: set[str] = set()  # 当前小节已出现的条目（标题处重置）
+    duplicate_lines = 0
+    blank_collapsed = 0
+    trailing_trimmed = 0
+
+    for raw in text.splitlines():
+        line = raw.rstrip()
+        if line != raw:
+            trailing_trimmed += 1
+
+        if not line.strip():
+            if not out or out[-1] == "":
+                blank_collapsed += 1
+                continue
+            out.append("")
+            continue
+
+        if line.lstrip().startswith("#"):
+            bucket = set()
+            out.append(line)
+            continue
+
+        bullet = BULLET_RE.match(line.lstrip())
+        if bullet:
+            body = line.lstrip()[bullet.end():].strip()
+            key = re.sub(r"\s+", " ", body)
+            if key and key in bucket:
+                duplicate_lines += 1
+                continue
+            bucket.add(key)
+
+        out.append(line)
+
+    while out and out[-1] == "":
+        out.pop()
+    new_text = "\n".join(out) + ("\n" if out else "")
+
+    stats = {
+        "original_lines": len(text.splitlines()),
+        "new_lines": len(out),
+        "original_bytes": len(text.encode("utf-8")),
+        "new_bytes": len(new_text.encode("utf-8")),
+        "duplicate_lines": duplicate_lines,
+        "blank_lines_collapsed": blank_collapsed,
+        "trailing_whitespace_trimmed": trailing_trimmed,
+    }
+    stats["saved_bytes"] = stats["original_bytes"] - stats["new_bytes"]
+    stats["saved_pct"] = (
+        round(100.0 * stats["saved_bytes"] / stats["original_bytes"], 1)
+        if stats["original_bytes"]
+        else 0.0
+    )
+    return new_text, stats
+
+
+def lossless_ok(original: str, compressed: str) -> tuple[bool, str]:
+    if pointers(original) != pointers(compressed):
+        lost = pointers(original) - pointers(compressed)
+        gained = pointers(compressed) - pointers(original)
+        return False, "指针集合变化（丢失 %s / 新增 %s）" % (sorted(lost), sorted(gained))
+    if unique_lines(original) != unique_lines(compressed):
+        lost = unique_lines(original) - unique_lines(compressed)
+        return False, "非空唯一行集合变化（丢失 %s）" % sorted(lost)[:5]
+    return True, ""
+
+
+def write_atomic(path: Path, text: str) -> None:
+    backup = path.with_name(path.name + BACKUP_SUFFIX)
+    backup.write_bytes(path.read_bytes())
+    tmp = path.with_name(path.name + ".tmp")
+    tmp.write_text(text, encoding="utf-8", newline="\n")
+    os.replace(tmp, path)
+
+
+# --------------------------------------------------------------------------
+# 自测
+# --------------------------------------------------------------------------
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    original = (
+        "# MEMORY\n"
+        "\n"
+        "\n"
+        "- [规则](rules/0.29.md)   \n"
+        "- [规则](rules/0.29.md)\n"
+        "- [面板](_panel/panel.json)\n"
+        "\n"
+        "\n"
+        "## 检索\n"
+        "- memory-index.py\n"
+        "- memory-index.py\n"
+        "- MEMORY.md\n"
+    )
+    compressed, stats = compress(original)
+    check("重复条目被去重", stats["duplicate_lines"] == 2)
+    check("连续空行被折叠", stats["blank_lines_collapsed"] == 2)
+    check("行尾空白被清理", stats["trailing_whitespace_trimmed"] == 1)
+    check("确实变小", stats["saved_bytes"] > 0)
+    check("结尾恰好一个换行", compressed.endswith("\n") and not compressed.endswith("\n\n"))
+    check("唯一指针一个不丢", pointers(compressed) == pointers(original))
+    check("无损校验通过", lossless_ok(original, compressed)[0])
+
+    again, stats2 = compress(compressed)
+    check("二次压缩幂等", again == compressed and stats2["saved_bytes"] == 0)
+
+    bad = "- [a](a.md)\n"
+    check("丢行会被无损闸拦下", not lossless_ok(original, bad)[0])
+
+    with tempfile.TemporaryDirectory(prefix="memzip-") as tmp:
+        path = Path(tmp) / DEFAULT_FILE
+        path.write_text(original, encoding="utf-8")
+        new_text, stats3 = compress(path.read_text(encoding="utf-8"))
+        write_atomic(path, new_text)
+        check("写回成功且变小", path.stat().st_size < len(original.encode("utf-8")))
+        check("备份存在", (Path(tmp) / (DEFAULT_FILE + BACKUP_SUFFIX)).is_file())
+        check("备份是原文", (Path(tmp) / (DEFAULT_FILE + BACKUP_SUFFIX)).read_text(encoding="utf-8") == original)
+        check("写回后再次检查无变化", compress(path.read_text(encoding="utf-8"))[1]["saved_bytes"] == 0)
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="memory-compress.py",
+        description="MEMORY.md 索引无损压缩器（规则 0.29）：去重/折叠空行，写回前做无损校验。",
+    )
+    ap.add_argument("--file", default=DEFAULT_FILE, help="目标文件（默认 MEMORY.md）")
+    ap.add_argument("--apply", action="store_true", help="写回压缩结果（先备份 .bak）")
+    ap.add_argument("--json", action="store_true", help="机器可读 JSON")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（临时目录）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    path = Path(args.file)
+    if not path.is_file():
+        if args.file == DEFAULT_FILE:
+            # 项目没有记忆索引：不是错误，明确跳过
+            if args.json:
+                print(json.dumps({"file": str(path), "skipped": True, "reason": "文件不存在"}, ensure_ascii=False, indent=2))
+            else:
+                log("MEMORY 索引无损压缩（规则 0.29）")
+                log("  [SKIP] 未找到 %s，本项目没有记忆索引。" % DEFAULT_FILE)
+            return 0
+        err("文件不存在：%s" % path)
+        return 2
+    try:
+        original = path.read_text(encoding="utf-8")
+    except (OSError, UnicodeDecodeError) as exc:
+        err("读取失败：%s" % exc)
+        return 2
+
+    new_text, stats = compress(original)
+    ok, reason = lossless_ok(original, new_text)
+    changed = new_text != original
+    report: dict[str, Any] = {
+        "file": str(path.resolve()),
+        "changed": changed,
+        "lossless": ok,
+        "reason": reason,
+        "applied": False,
+        **stats,
+    }
+
+    if not ok:
+        if args.json:
+            print(json.dumps(report, ensure_ascii=False, indent=2))
+        else:
+            err("无损校验失败，拒绝写回：%s" % reason)
+        return 2
+
+    if args.apply and changed:
+        try:
+            write_atomic(path, new_text)
+            report["applied"] = True
+        except OSError as exc:
+            err("写回失败：%s" % exc)
+            return 2
+
+    if args.json:
+        print(json.dumps(report, ensure_ascii=False, indent=2))
+    else:
+        log("MEMORY 索引无损压缩（规则 0.29）")
+        log("  file : %s" % report["file"])
+        log(
+            "  行数 : %d -> %d（重复 %d / 空行 %d / 行尾空白 %d）"
+            % (
+                stats["original_lines"],
+                stats["new_lines"],
+                stats["duplicate_lines"],
+                stats["blank_lines_collapsed"],
+                stats["trailing_whitespace_trimmed"],
+            )
+        )
+        log(
+            "  体积 : %d -> %d B（省 %d B / %.1f%%）"
+            % (stats["original_bytes"], stats["new_bytes"], stats["saved_bytes"], stats["saved_pct"])
+        )
+        log("  无损 : OK（指针与唯一行集合未变）")
+        if report["applied"]:
+            log("  已写回，备份: %s" % (path.name + BACKUP_SUFFIX))
+        elif changed:
+            log("  提示: --apply 写回；当前仅检查。")
+        else:
+            log("  已足够紧凑，无需改动。")
+
+    if args.apply:
+        return 0
+    return 1 if changed else 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/phy-upload.py
+++ b/phy-upload.py
@@ -1,6 +1,407 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement phy-upload.py."""
+"""phy-upload.py —— 物理机上传通道（规则 0.15 / 0.29）
+
+职责
+----
+把单个文件上传到物理机的绝对路径。默认 dry-run，只打印将要执行的命令；
+只有显式 `--live` 才会真正调用 scp。
+
+安全边界
+--------
+1. 只收单个文件 -> 单个绝对路径，拒绝目录、相对路径、`..` 穿越与系统关键路径；
+2. 连接信息只从环境变量 / 命令行读取，口令型凭据一律不落盘、不回显；
+   私钥路径在输出中统一显示为 `<key>`；
+3. 上传前计算本地 sha256，`--live --verify` 会用 ssh 校验远端 sha256；
+4. 输出统一走脱敏函数，任何可能含凭据的文本都会被替换成 `***`。
+
+用法
+----
+    python -X utf8 phy-upload.py ./a.json /opt/app/a.json            # dry-run
+    python -X utf8 phy-upload.py ./a.json /opt/app/a.json --live
+    python -X utf8 phy-upload.py ./a.json /opt/app/a.json --live --verify
+    python -X utf8 phy-upload.py --selftest
+
+环境变量
+--------
+    PHY_HOST   物理机地址（必填，--live 时）
+    PHY_USER   登录用户（必填，--live 时）
+    PHY_PORT   SSH 端口（默认 22）
+    PHY_KEY    私钥路径（可选）
+
+退出码
+------
+    0  dry-run 通过 / 上传成功
+    2  参数或路径不合法
+    3  传输失败
+    4  缺少连接配置（或本机没有 scp）
+    5  远端 sha256 校验不一致
+"""
+
+from __future__ import annotations
+
+import argparse
+import hashlib
+import json
+import os
+import posixpath
+import re
+import shutil
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from typing import Any
+
+RULE = "0.15 / 0.29"
+DEFAULT_PORT = 22
+DEFAULT_TIMEOUT = 60
+
+# 远端绝对不允许写入的路径前缀（系统关键位置）
+FORBIDDEN_PREFIXES = (
+    "/etc",
+    "/boot",
+    "/dev",
+    "/proc",
+    "/sys",
+    "/bin",
+    "/sbin",
+    "/lib",
+    "/lib64",
+    "/usr/bin",
+    "/usr/sbin",
+    "/usr/lib",
+    "/var/lib/dpkg",
+    "/var/lib/apt",
+    "/root/.ssh",
+)
+
+SECRET_PATTERNS = (
+    re.compile(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+"),
+    re.compile(r"(?i)(-i\s+)(\S+)"),
+)
+
+
+# --------------------------------------------------------------------------
+# 基础
+# --------------------------------------------------------------------------
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[phy-upload] " + msg, file=sys.stderr, flush=True)
+
+
+def sha256_file(path: Path) -> str:
+    h = hashlib.sha256()
+    with path.open("rb") as fh:
+        for chunk in iter(lambda: fh.read(1 << 20), b""):
+            h.update(chunk)
+    return h.hexdigest()
+
+
+def redact(text: str, secrets: list[str] | None = None) -> str:
+    out = text or ""
+    for secret in secrets or []:
+        if secret:
+            out = out.replace(secret, "***")
+    out = SECRET_PATTERNS[0].sub(lambda m: m.group(1) + "=***", out)
+    out = SECRET_PATTERNS[1].sub(lambda m: m.group(1) + "<key>", out)
+    return out
+
+
+def human_size(n: int) -> str:
+    size = float(n)
+    for unit in ("B", "KB", "MB", "GB"):
+        if size < 1024 or unit == "GB":
+            return ("%dB" % int(size)) if unit == "B" else ("%.1f%s" % (size, unit))
+        size /= 1024.0
+    return "%dB" % n
+
+
+# --------------------------------------------------------------------------
+# 校验
+# --------------------------------------------------------------------------
+
+def validate_local(local: str) -> tuple[bool, str]:
+    if not local:
+        return False, "本地文件为空"
+    path = Path(local)
+    if not path.exists():
+        return False, "本地文件不存在: %s" % local
+    if not path.is_file():
+        return False, "只支持上传单个文件（不是目录）: %s" % local
+    return True, ""
+
+
+def validate_remote(remote: str) -> tuple[bool, str]:
+    if not remote:
+        return False, "远端路径为空"
+    if "\x00" in remote or "\n" in remote or "\r" in remote:
+        return False, "远端路径含控制字符"
+    if "\\" in remote:
+        return False, "远端路径必须是 POSIX 绝对路径（不要反斜杠）"
+    if not remote.startswith("/"):
+        return False, "远端路径必须是绝对路径（以 / 开头）"
+    if remote != "/" and remote.endswith("/"):
+        return False, "远端路径必须是文件，不能以 / 结尾"
+    norm = posixpath.normpath(remote)
+    if remote == "/" or norm == "/":
+        return False, "拒绝写入根目录"
+    if ".." in norm.split("/"):
+        return False, "远端路径含 .. 穿越"
+    for prefix in FORBIDDEN_PREFIXES:
+        if norm == prefix or norm.startswith(prefix + "/"):
+            return False, "远端路径落在受保护系统目录: %s" % prefix
+    if "/.ssh/" in norm + "/":
+        return False, "拒绝写入 .ssh 目录（凭据材料）"
+    return True, ""
+
+
+def build_scp(local: Path, remote: str, host: str, user: str, port: int, key: str) -> list[str]:
+    cmd = ["scp", "-q", "-P", str(port)]
+    if key:
+        cmd += ["-i", key, "-o", "IdentitiesOnly=yes"]
+    cmd += [str(local), "%s@%s:%s" % (user, host, remote)]
+    return cmd
+
+
+def build_ssh(host: str, user: str, port: int, key: str, command: str) -> list[str]:
+    cmd = ["ssh", "-p", str(port), "-o", "BatchMode=yes"]
+    if key:
+        cmd += ["-i", key, "-o", "IdentitiesOnly=yes"]
+    cmd += ["%s@%s" % (user, host), command]
+    return cmd
+
+
+def resolve_conn(args: argparse.Namespace) -> dict[str, Any]:
+    host = args.host or os.environ.get("PHY_HOST", "")
+    user = args.user or os.environ.get("PHY_USER", "")
+    key = args.key or os.environ.get("PHY_KEY", "")
+    try:
+        port = int(args.port or os.environ.get("PHY_PORT") or DEFAULT_PORT)
+    except ValueError:
+        port = -1
+    return {"host": host, "user": user, "key": key, "port": port}
+
+
+# --------------------------------------------------------------------------
+# 传输
+# --------------------------------------------------------------------------
+
+def transfer(
+    local: Path, remote: str, conn: dict[str, Any], timeout: int, verify: bool
+) -> dict[str, Any]:
+    result: dict[str, Any] = {"ok": False, "verified": None, "error": ""}
+    if conn["port"] <= 0 or conn["port"] > 65535:
+        result["error"] = "端口非法: %s" % conn["port"]
+        return result
+    if not conn["host"] or not conn["user"]:
+        result["error"] = "缺少 PHY_HOST / PHY_USER"
+        return result
+    if not shutil.which("scp"):
+        result["error"] = "本机未找到 scp"
+        return result
+
+    digest = sha256_file(local)
+    cmd = build_scp(local, remote, conn["host"], conn["user"], conn["port"], conn["key"])
+    display = " ".join(["scp", "-q", "-P", str(conn["port"])])
+    if conn["key"]:
+        display += " -i <key>"
+    display += " %s %s@%s:%s" % (local, conn["user"], conn["host"], remote)
+
+    try:
+        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
+    except (OSError, subprocess.TimeoutExpired) as exc:
+        result["error"] = "scp 执行失败: %s" % redact(str(exc), [conn["key"]])
+        return result
+    if proc.returncode != 0:
+        result["error"] = "scp 返回 %d: %s" % (proc.returncode, redact(proc.stderr.strip(), [conn["key"]]))
+        return result
+
+    result["ok"] = True
+    result["command"] = display
+    result["sha256"] = digest
+
+    if verify:
+        ssh_cmd = build_ssh(
+            conn["host"], conn["user"], conn["port"], conn["key"], "sha256sum -- %s" % remote
+        )
+        try:
+            proc = subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=timeout)
+        except (OSError, subprocess.TimeoutExpired) as exc:
+            result["verified"] = False
+            result["error"] = "ssh 校验失败: %s" % redact(str(exc), [conn["key"]])
+            return result
+        remote_digest = (proc.stdout or "").split()[0] if proc.stdout.strip() else ""
+        result["remote_sha256"] = remote_digest
+        result["verified"] = proc.returncode == 0 and remote_digest == digest
+        if not result["verified"]:
+            result["error"] = "远端 sha256 不一致（本地 %s / 远端 %s）" % (digest[:16], remote_digest[:16] or "?")
+    return result
+
+
+# --------------------------------------------------------------------------
+# 自测
+# --------------------------------------------------------------------------
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    check("普通绝对路径放行", validate_remote("/opt/app/a.json")[0])
+    check("相对路径拒绝", not validate_remote("opt/app/a.json")[0])
+    check(".. 穿越拒绝", not validate_remote("/opt/../etc/passwd")[0])
+    check("/etc 拒绝", not validate_remote("/etc/passwd")[0])
+    check(".ssh 拒绝", not validate_remote("/root/.ssh/authorized_keys")[0])
+    check("根目录拒绝", not validate_remote("/")[0])
+    check("反斜杠拒绝", not validate_remote("/opt\\app\\a.json")[0])
+    check("目录形式拒绝", not validate_remote("/opt/app/")[0])
+    check("反斜杠 Windows 路径不被当成远端", not validate_remote("C:\\tmp\\a.json")[0])
+
+    key = "C:/keys/id_ed25519"
+    redacted = redact("scp -i %s user@host:/x" % key, [key])
+    check("私钥路径被脱敏", key not in redacted and "<key>" in redacted)
+    check("口令被脱敏", "hunter2" not in redact("password=hunter2"))
+
+    with tempfile.TemporaryDirectory(prefix="phy-up-") as tmp:
+        local = Path(tmp) / "a.json"
+        local.write_text('{"ok": true}\n', encoding="utf-8")
+        ok, reason = validate_local(str(local))
+        check("本地文件校验", ok and not reason)
+        check("目录被拒绝", not validate_local(tmp)[0])
+        check("sha256 稳定", sha256_file(local) == sha256_file(local) and len(sha256_file(local)) == 64)
+
+        cmd = build_scp(local, "/opt/app/a.json", "10.0.0.9", "deploy", 22, key)
+        check("scp 命令结构", cmd[0] == "scp" and cmd[-1] == "deploy@10.0.0.9:/opt/app/a.json")
+        check("私钥只出现在 -i 后", cmd[cmd.index("-i") + 1] == key)
+
+        conn = {"host": "", "user": "", "key": "", "port": 22}
+        result = transfer(local, "/opt/app/a.json", conn, 5, False)
+        check("缺配置时不发起传输", not result["ok"] and "缺少" in result["error"])
+        bad_port = transfer(local, "/opt/app/a.json", {"host": "h", "user": "u", "key": "", "port": 0}, 5, False)
+        check("非法端口被拒绝", not bad_port["ok"])
+
+    args = build_parser().parse_args(["./x", "/opt/x"])
+    conn = resolve_conn(args)
+    check("缺省 dry-run", args.live is False)
+    check("默认端口 22", conn["port"] == DEFAULT_PORT)
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="phy-upload.py",
+        description="物理机上传通道（规则 0.15 / 0.29）：默认 dry-run，--live 才执行 scp。",
+    )
+    ap.add_argument("local", nargs="?", default=None, help="本地文件")
+    ap.add_argument("remote", nargs="?", default=None, help="远端绝对路径")
+    ap.add_argument("--host", default=None, help="物理机地址（或 PHY_HOST）")
+    ap.add_argument("--user", default=None, help="登录用户（或 PHY_USER）")
+    ap.add_argument("--port", default=None, help="SSH 端口（或 PHY_PORT，默认 22）")
+    ap.add_argument("--key", default=None, help="私钥路径（或 PHY_KEY）")
+    ap.add_argument("--live", action="store_true", help="真正执行上传（默认只 dry-run）")
+    ap.add_argument("--verify", action="store_true", help="--live 后校验远端 sha256")
+    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="scp/ssh 超时秒数")
+    ap.add_argument("--json", action="store_true", help="机器可读 JSON")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（不联网）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    if not args.local or not args.remote:
+        message = "用法: python -X utf8 phy-upload.py <本地文件> <远端绝对路径> [--live]"
+        err(message)
+        if args.json:
+            print(json.dumps({"rule": RULE, "ok": False, "error": message}, ensure_ascii=False, indent=2))
+        return 2
+
+    ok_local, why_local = validate_local(args.local)
+    if not ok_local:
+        err(why_local)
+        return 2
+    ok_remote, why_remote = validate_remote(args.remote)
+    if not ok_remote:
+        err(why_remote)
+        return 2
+
+    local = Path(args.local).resolve()
+    conn = resolve_conn(args)
+    digest = sha256_file(local)
+    size = local.stat().st_size
+    plan = {
+        "rule": RULE,
+        "local": str(local),
+        "remote": args.remote,
+        "host": conn["host"],
+        "user": conn["user"],
+        "port": conn["port"],
+        "key": "<key>" if conn["key"] else "",
+        "sha256": digest,
+        "size": size,
+        "dry_run": not args.live,
+    }
+    display = "scp -q -P %s" % conn["port"]
+    if conn["key"]:
+        display += " -i <key>"
+    display += " %s %s@%s:%s" % (local.name, conn["user"] or "<user>", conn["host"] or "<host>", args.remote)
+
+    if not args.live:
+        if args.json:
+            plan["command"] = display
+            print(json.dumps(plan, ensure_ascii=False, indent=2))
+        else:
+            log("phy-upload（dry-run，未联网）")
+            log("  local : %s（%s）" % (local, human_size(size)))
+            log("  remote: %s" % args.remote)
+            log("  目标  : %s@%s:%s" % (conn["user"] or "<user>", conn["host"] or "<host>", conn["port"]))
+            log("  sha256: %s" % digest)
+            log("  将执行: %s" % display)
+            log("  提示: 加 --live 才会真正上传。")
+        return 0
+
+    result = transfer(local, args.remote, conn, args.timeout, args.verify)
+    plan.update(result)
+    if args.json:
+        print(json.dumps(plan, ensure_ascii=False, indent=2))
+    else:
+        log("phy-upload（live）")
+        log("  目标  : %s@%s:%s" % (conn["user"], conn["host"], conn["port"]))
+        log("  local : %s（%s，sha256=%s…）" % (local, human_size(size), digest[:16]))
+        log("  remote: %s" % args.remote)
+        if result["ok"]:
+            log("  传输  : OK")
+            if args.verify:
+                log("  校验  : %s" % ("OK" if result.get("verified") else "FAILED"))
+        else:
+            err("传输失败：%s" % result.get("error", "未知错误"))
+
+    if not result["ok"]:
+        return 3
+    if args.verify and not result.get("verified"):
+        return 5
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/rcon-query.py
+++ b/rcon-query.py
@@ -1,6 +1,457 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement rcon-query.py."""
+"""rcon-query.py —— 只读 RCON 查询（规则 0.29）
+
+安全边界
+--------
+1. 白名单制：只有内置只读命令（list / tps / plugins / lp listgroups ...）能通过；
+   写命令（say / tellraw / stop / op / ban / give / setblock ...）一律拒绝；
+2. 公告永远只走 announce.py，本脚本不复刻公告通道；
+3. 默认 dry-run，只有 `--live` 才会真正连服务器；
+4. 口令只从环境变量或 `--config` 读取，任何输出都不回显（统一替换为 `***`）。
+
+用法
+----
+    python -X utf8 rcon-query.py --target new --cmd "list"
+    python -X utf8 rcon-query.py --target new --cmd "lp listgroups" --json
+    python -X utf8 rcon-query.py --target new --cmd "plugins" --live
+    python -X utf8 rcon-query.py --list-targets
+    python -X utf8 rcon-query.py --selftest
+
+环境变量
+--------
+    RCON_TARGETS="new,old,mga"
+    RCON_HOST_<TARGET> / RCON_PORT_<TARGET> / RCON_PASSWORD_<TARGET>
+    也支持无后缀的 RCON_HOST / RCON_PORT / RCON_PASSWORD 作为兜底。
+
+退出码
+------
+    0  查询成功 / dry-run 通过
+    2  命令不在只读白名单（含写命令、公告命令）
+    3  连接、认证或协议错误
+    4  目标或配置缺失
+"""
+
+from __future__ import annotations
+
+import argparse
+import json
+import os
+import re
+import socket
+import struct
 import sys
-print("TODO")
-sys.exit(2)
+import time
+from pathlib import Path
+from typing import Any
+
+RULE = "0.29"
+DEFAULT_TIMEOUT = 8.0
+MAX_COMMAND_LEN = 200
+
+# 精确匹配的只读命令
+READONLY_EXACT = {
+    "list",
+    "tps",
+    "mspt",
+    "seed",
+    "plugins",
+    "pl",
+    "version",
+    "about",
+    "help",
+    "whitelist list",
+    "banlist",
+    "banlist players",
+    "banlist ips",
+    "lp listgroups",
+    "scoreboard objectives list",
+    "time query daytime",
+    "time query gametime",
+    "time query day",
+    "weather",
+    "difficulty",
+}
+
+# 带参数的只读命令：宁可少放行，也不放过写操作
+READONLY_PATTERNS = (
+    re.compile(r"^list [A-Za-z0-9_]{1,32}$"),
+    re.compile(r"^help [A-Za-z0-9_.-]{1,40}$"),
+    re.compile(r"^lp user [A-Za-z0-9_]{1,16} (parent info|info)$"),
+    re.compile(r"^gamerule [A-Za-z][A-Za-z0-9_]{0,63}$"),
+    re.compile(r"^scoreboard players get [A-Za-z0-9_.-]{1,32} [A-Za-z0-9_.-]{1,64}$"),
+)
+
+# 命中即拒绝（给出明确原因，不依赖白名单兜底）
+DENY_PATTERN = re.compile(
+    r"(?i)(?:^|\s)(?:"
+    r"say|tellraw|broadcast|title|subtitle|actionbar|msg|tell|me|"
+    r"stop|restart|reload|op|deop|ban|ban-ip|pardon|pardon-ip|kick|kill|"
+    r"give|clear|setblock|fill|clone|summon|tp|teleport|spreadplayers|"
+    r"gamemode|defaultgamemode|effect|enchant|xp|experience|attribute|"
+    r"whitelist add|whitelist remove|whitelist reload|"
+    r"time set|time add|weather clear|weather rain|weather thunder|"
+    r"difficulty peaceful|difficulty easy|difficulty normal|difficulty hard|"
+    r"execute|function|datapack|scoreboard objectives add|scoreboard objectives remove|"
+    r"save-all|save-off|save-on|worldborder|forceload|"
+    r"permission|permissions|luckperms"
+    r")(?:\s|$)"
+)
+
+COLOR_RE = re.compile(r"[\u00a7\u0026][0-9A-FK-ORXa-fk-orx]")
+
+
+# --------------------------------------------------------------------------
+# 基础
+# --------------------------------------------------------------------------
+
+class RconError(Exception):
+    """RCON 协议 / 连接错误。"""
+
+
+class RconAuthError(RconError):
+    """认证失败（口令错误或来源 IP 未放行）。"""
+
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[rcon-query] " + msg, file=sys.stderr, flush=True)
+
+
+def redact(text: str, secret: str) -> str:
+    out = text or ""
+    if secret:
+        out = out.replace(secret, "***")
+    out = re.sub(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+", lambda m: m.group(1) + "=***", out)
+    return out
+
+
+def strip_colors(text: str) -> str:
+    return COLOR_RE.sub("", text or "")
+
+
+# --------------------------------------------------------------------------
+# 只读白名单
+# --------------------------------------------------------------------------
+
+def normalize_command(raw: str) -> str:
+    cmd = (raw or "").strip()
+    if cmd.startswith("/"):
+        cmd = cmd[1:].lstrip()
+    return re.sub(r"\s+", " ", cmd)
+
+
+def classify(raw: str) -> tuple[bool, str]:
+    cmd = normalize_command(raw)
+    if not cmd:
+        return False, "空命令"
+    if len(cmd) > MAX_COMMAND_LEN:
+        return False, "命令过长（>%d）" % MAX_COMMAND_LEN
+    if any(ch in cmd for ch in ("\x00", "\n", "\r", ";")):
+        return False, "命令含控制字符或命令分隔符"
+    if DENY_PATTERN.search(cmd):
+        return False, "写操作/公告命令一律拒绝；公告只允许走 announce.py"
+    low = cmd.lower()
+    if low in READONLY_EXACT:
+        return True, "白名单精确命中"
+    for pattern in READONLY_PATTERNS:
+        if pattern.match(low):
+            return True, "白名单模式命中"
+    return False, "不在只读白名单内"
+
+
+# --------------------------------------------------------------------------
+# RCON 协议（Source RCON，纯标准库）
+# --------------------------------------------------------------------------
+
+def pack_packet(req_id: int, ptype: int, body: str) -> bytes:
+    payload = body.encode("utf-8")
+    length = len(payload) + 10  # id(4) + type(4) + body + 两个 \x00
+    return struct.pack("<iii", length, req_id, ptype) + payload + b"\x00\x00"
+
+
+def unpack_packet(data: bytes) -> tuple[int, int, str]:
+    if len(data) < 12:
+        raise RconError("回包过短（%d 字节）" % len(data))
+    length, req_id, ptype = struct.unpack("<iii", data[:12])
+    if length < 10:
+        raise RconError("回包长度非法（%d）" % length)
+    if len(data) < 4 + length:
+        raise RconError("回包截断（期望 %d，实得 %d）" % (4 + length, len(data)))
+    body = data[12 : 4 + length - 2]
+    return req_id, ptype, body.decode("utf-8", errors="replace")
+
+
+def _recv_exact(sock: socket.socket, size: int) -> bytes:
+    buf = b""
+    while len(buf) < size:
+        chunk = sock.recv(size - len(buf))
+        if not chunk:
+            raise RconError("连接被对端关闭")
+        buf += chunk
+    return buf
+
+
+def recv_packet(sock: socket.socket) -> tuple[int, int, str]:
+    head = _recv_exact(sock, 4)
+    length = struct.unpack("<i", head)[0]
+    if length < 10 or length > 4 * 1024 * 1024:
+        raise RconError("非法包长: %d" % length)
+    rest = _recv_exact(sock, length)
+    return unpack_packet(head + rest)
+
+
+def rcon_exec(host: str, port: int, password: str, command: str, timeout: float) -> str:
+    try:
+        sock = socket.create_connection((host, port), timeout=timeout)
+    except OSError as exc:
+        raise RconError("连接 %s:%d 失败: %s" % (host, port, exc)) from exc
+    with sock:
+        sock.settimeout(timeout)
+        sock.sendall(pack_packet(1, 3, password))
+        req_id, _ptype, _body = recv_packet(sock)
+        if req_id == -1:
+            raise RconAuthError("认证失败（口令错误或来源 IP 未放行）")
+        sock.sendall(pack_packet(2, 2, command))
+        chunks: list[str] = []
+        while True:
+            _req_id, ptype, body = recv_packet(sock)
+            if ptype not in (0, 2):
+                continue
+            if body:
+                chunks.append(body)
+            else:
+                break
+        return "\n".join(chunks)
+
+
+# --------------------------------------------------------------------------
+# 配置（口令只读不显）
+# --------------------------------------------------------------------------
+
+def env_targets() -> list[str]:
+    raw = os.environ.get("RCON_TARGETS", "")
+    return [item.strip() for item in raw.split(",") if item.strip()]
+
+
+def load_config(path: str | None) -> dict[str, Any]:
+    if not path:
+        return {}
+    file_path = Path(path)
+    if not file_path.is_file():
+        raise ValueError("配置文件不存在: %s" % path)
+    data = json.loads(file_path.read_text(encoding="utf-8"))
+    if not isinstance(data, dict):
+        raise ValueError("配置文件必须是 JSON 对象")
+    return data
+
+
+def resolve_target(target: str, config: dict[str, Any]) -> dict[str, Any]:
+    key = re.sub(r"[^A-Za-z0-9]", "_", target).upper()
+    host = os.environ.get("RCON_HOST_" + key) or os.environ.get("RCON_HOST", "")
+    port_raw = os.environ.get("RCON_PORT_" + key) or os.environ.get("RCON_PORT", "") or "25575"
+    password = os.environ.get("RCON_PASSWORD_" + key) or os.environ.get("RCON_PASSWORD", "")
+    source = "env"
+
+    targets = config.get("targets") if isinstance(config.get("targets"), dict) else None
+    entry = (targets or {}).get(target) or config.get(target) or {}
+    if isinstance(entry, dict) and entry:
+        host = str(entry.get("host") or host)
+        port_raw = entry.get("port") or port_raw
+        password = str(entry.get("password") or password)
+        source = "config+env" if source == "env" else "config"
+
+    try:
+        port = int(port_raw)
+    except (TypeError, ValueError):
+        port = -1
+    return {"target": target, "host": host, "port": port, "password": password, "source": source}
+
+
+# --------------------------------------------------------------------------
+# 自测
+# --------------------------------------------------------------------------
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    for cmd in ("list", "/list", "tps", "plugins", "lp listgroups", "gamerule keepInventory",
+                "list uuids", "lp user Steve parent info"):
+        check("放行只读命令: %s" % cmd, classify(cmd)[0])
+    for cmd in ("say hello", "tellraw @a {}", "stop", "op Steve", "give Steve diamond 64",
+                "setblock 0 0 0 stone", "gamerule keepInventory true", "list; stop",
+                "time set day", "difficulty peaceful", "execute as @a run say hi"):
+        check("拒绝写命令: %s" % cmd, not classify(cmd)[0])
+    check("空命令拒绝", not classify("   ")[0])
+    check("超长命令拒绝", not classify("list " + "a" * MAX_COMMAND_LEN)[0])
+
+    packet = pack_packet(7, 2, "hello")
+    req_id, ptype, body = unpack_packet(packet)
+    check("包编码/解码往返", (req_id, ptype, body) == (7, 2, "hello"))
+    check("包长字段正确", struct.unpack("<i", packet[:4])[0] == len(packet) - 4)
+    auth_fail = pack_packet(-1, 2, "")
+    check("认证失败回包可识别", unpack_packet(auth_fail)[0] == -1)
+
+    secret = "S3cr3t-Pass"
+    check("口令脱敏", secret not in redact("password=%s failed" % secret, secret))
+    check("颜色码清理", strip_colors("\u00a7aOK \u00a7cFAIL") == "OK FAIL")
+
+    saved_env = {key: os.environ.pop(key) for key in list(os.environ) if key.startswith("RCON_")}
+    try:
+        with_target = resolve_target("new", {})
+        check(
+            "无配置时 target 结构完整",
+            with_target["target"] == "new" and with_target["port"] == 25575,
+        )
+
+        cfg = {"targets": {"new": {"host": "127.0.0.1", "port": 25576, "password": secret}}}
+        resolved = resolve_target("new", cfg)
+        check("--config 覆盖端口", resolved["port"] == 25576)
+        check("口令仅内存持有", resolved["password"] == secret)
+    finally:
+        os.environ.update(saved_env)
+    check("target 名称非法时拒绝", not re.match(r"^[A-Za-z0-9_-]{1,32}$", "bad/target"))
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="rcon-query.py",
+        description="只读 RCON 查询（规则 0.29）：白名单限定，默认 dry-run，口令永不回显。",
+    )
+    ap.add_argument("--target", default=None, help="目标名（如 new / old / mga）")
+    ap.add_argument("--cmd", default=None, help="只读命令")
+    ap.add_argument("--config", default=None, help="可选 JSON 配置（targets -> host/port/password）")
+    ap.add_argument("--live", action="store_true", help="真正连接服务器（默认只 dry-run）")
+    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="连接/读取超时秒数")
+    ap.add_argument("--list-targets", action="store_true", help="列出环境里登记的目标名")
+    ap.add_argument("--json", action="store_true", help="机器可读 JSON")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（不联网）")
+    return ap
+
+
+def emit(report: dict[str, Any], as_json: bool) -> None:
+    if as_json:
+        print(json.dumps(report, ensure_ascii=False, indent=2))
+        return
+    if report.get("dry_run"):
+        log("rcon-query（dry-run，未连接）")
+    log("  target : %s" % report.get("target", ""))
+    log("  command: %s" % report.get("command", ""))
+    if report.get("host"):
+        log("  server : %s:%s" % (report.get("host"), report.get("port")))
+    if report.get("dry_run"):
+        log("  提示: 加 --live 才会真正查询。")
+    elif report.get("ok"):
+        response = report.get("response") or "（空响应）"
+        log("  响应（%d ms）:" % report.get("elapsed_ms", 0))
+        for line in response.splitlines() or [""]:
+            log("    " + line)
+    else:
+        err("查询失败：%s" % report.get("error", "未知错误"))
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    if args.list_targets:
+        names = env_targets()
+        if args.json:
+            print(json.dumps({"rule": RULE, "targets": names}, ensure_ascii=False, indent=2))
+        else:
+            log("已登记目标: %s" % (", ".join(names) if names else "（无，设置 RCON_TARGETS）"))
+        return 0
+
+    if not args.target or not args.cmd:
+        err("用法: python -X utf8 rcon-query.py --target new --cmd \"list\" [--live]")
+        return 2
+    if not re.match(r"^[A-Za-z0-9_-]{1,32}$", args.target):
+        err("目标名非法：%s" % args.target)
+        return 4
+
+    allowed, reason = classify(args.cmd)
+    if not allowed:
+        err("已拒绝（%s）：%s" % (reason, normalize_command(args.cmd)))
+        if args.json:
+            print(
+                json.dumps(
+                    {"rule": RULE, "target": args.target, "command": normalize_command(args.cmd),
+                     "allowed": False, "reason": reason, "ok": False},
+                    ensure_ascii=False,
+                    indent=2,
+                )
+            )
+        return 2
+
+    try:
+        config = load_config(args.config)
+    except (OSError, ValueError, json.JSONDecodeError) as exc:
+        err("配置读取失败：%s" % exc)
+        return 4
+
+    target = resolve_target(args.target, config)
+    if target["port"] <= 0 or target["port"] > 65535:
+        err("目标端口非法：%s" % target["port"])
+        return 4
+    if args.live and (not target["host"] or not target["password"]):
+        err("缺少 %s 的 RCON_HOST / RCON_PASSWORD（--live 必需）" % args.target)
+        return 4
+
+    report: dict[str, Any] = {
+        "rule": RULE,
+        "target": target["target"],
+        "host": target["host"],
+        "port": target["port"],
+        "command": normalize_command(args.cmd),
+        "dry_run": not args.live,
+        "allowed": True,
+        "ok": True,
+        "response": "",
+        "elapsed_ms": 0,
+        "error": "",
+        "source": target["source"],
+    }
+
+    if not args.live:
+        emit(report, args.json)
+        return 0
+
+    started = time.monotonic()
+    try:
+        response = rcon_exec(target["host"], target["port"], target["password"], report["command"], args.timeout)
+    except RconAuthError as exc:
+        report.update({"ok": False, "error": redact(str(exc), target["password"])})
+        emit(report, args.json)
+        return 3
+    except (RconError, OSError) as exc:
+        report.update({"ok": False, "error": redact(str(exc), target["password"])})
+        emit(report, args.json)
+        return 3
+    report["elapsed_ms"] = int((time.monotonic() - started) * 1000)
+    report["response"] = strip_colors(response)
+    emit(report, args.json)
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/panel-check.py
+++ b/panel-check.py
@@ -1,6 +1,479 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement panel-check.py."""
+"""panel-check.py —— 网页插件面板防漂移检查（规则 0.26，只读）
+
+背景
+----
+面板（CommandPanels 一类）既是玩家可见界面，也是运营承诺的一部分。
+手工改面板而不回写规格，就会出现「网页/游戏里看到的」与「文档里写的」不一致。
+
+做法
+----
+以规格文件为事实源，和面板导出逐字段比对：
+    规格：--spec  JSON（{"panels":[...]}）或带表格的 Markdown
+    现状：--actual JSON 文件或目录（目录下 *.json 全部读入）
+比对 id 集合、title / command / format / permission 字段、重复 id、
+格式占位符、颜色码与长度上限。只读，不写任何文件。
+
+用法
+----
+    python -X utf8 panel-check.py                       # 自动找 _panel/panels.spec.*
+    python -X utf8 panel-check.py --spec s.json --actual panels/
+    python -X utf8 panel-check.py --json --verbose
+    python -X utf8 panel-check.py --strict              # WARN 也当失败
+    python -X utf8 panel-check.py --selftest
+
+退出码
+------
+    0  一致（或没有面板配置可查）
+    1  存在漂移（FAIL；--strict 时含 WARN）
+    2  参数错误 / 显式指定的规格或导出不存在
+"""
+
+from __future__ import annotations
+
+import argparse
+import json
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from typing import Any
+
+RULE = "0.26"
+FIELDS = ("title", "command", "format", "permission")
+MAX_TITLE_LEN = 32
+MAX_FORMAT_LEN = 256
+MAX_LINES = 20
+
+DEFAULT_SPECS = (
+    Path("_panel") / "panels.spec.json",
+    Path("_panel") / "panels.spec.md",
+    Path("COMMANDPANELS_FORMAT_SPEC.md"),
+    Path("PANEL_SPEC.md"),
+)
+DEFAULT_ACTUAL_DIRS = (
+    Path("_panel") / "panels",
+    Path("_panel"),
+    Path("panels"),
+)
+
+HEADER_ALIASES = {
+    "id": "id",
+    "编号": "id",
+    "面板id": "id",
+    "title": "title",
+    "标题": "title",
+    "command": "command",
+    "命令": "command",
+    "format": "format",
+    "格式": "format",
+    "permission": "permission",
+    "权限": "permission",
+}
+
+PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][\w.]*)\}")
+COLOR_RE = re.compile(r"[&\u00a7]([0-9A-Za-z])")
+VALID_COLOR_CODES = set("0123456789abcdefklmnorx")
+
+SEPARATOR_RE = re.compile(r"^:?-{2,}:?$")
+
+
+# --------------------------------------------------------------------------
+# 基础
+# --------------------------------------------------------------------------
+
+def log(msg: str = "") -> None:
+    print(msg, flush=True)
+
+
+def err(msg: str) -> None:
+    print("[panel-check] " + msg, file=sys.stderr, flush=True)
+
+
+def read_json(path: Path) -> Any:
+    return json.loads(path.read_text(encoding="utf-8"))
+
+
+def norm_panel(raw: dict[str, Any]) -> dict[str, Any]:
+    def pick(*keys: str) -> str:
+        for key in keys:
+            if key in raw and raw[key] is not None:
+                return str(raw[key]).strip()
+        return ""
+
+    lines = raw.get("lines")
+    try:
+        line_count = int(lines) if lines is not None else None
+    except (TypeError, ValueError):
+        line_count = -1
+    return {
+        "id": pick("id", "编号", "面板id"),
+        "title": pick("title", "标题"),
+        "command": pick("command", "命令"),
+        "format": pick("format", "格式"),
+        "permission": pick("permission", "权限"),
+        "lines": line_count,
+    }
+
+
+def panels_from_json(data: Any) -> list[dict[str, Any]]:
+    if isinstance(data, dict) and isinstance(data.get("panels"), list):
+        items = data["panels"]
+    elif isinstance(data, list):
+        items = data
+    elif isinstance(data, dict):
+        items = [data]
+    else:
+        items = []
+    return [norm_panel(item) for item in items if isinstance(item, dict)]
+
+
+def parse_markdown_table(text: str) -> list[dict[str, Any]]:
+    panels: list[dict[str, Any]] = []
+    header: list[str] | None = None
+    for line in text.splitlines():
+        stripped = line.strip()
+        if not stripped.startswith("|"):
+            header = None
+            continue
+        cells = [cell.strip().strip("`") for cell in stripped.strip("|").split("|")]
+        if cells and all(SEPARATOR_RE.match(cell) for cell in cells if cell):
+            continue
+        if header is None:
+            header = [HEADER_ALIASES.get(cell.lower(), cell.lower()) for cell in cells]
+            continue
+        row = dict(zip(header, cells))
+        panels.append(norm_panel(row))
+    return [panel for panel in panels if panel["id"]]
+
+
+# --------------------------------------------------------------------------
+# 读取规格 / 现状
+# --------------------------------------------------------------------------
+
+def load_spec(path: Path) -> list[dict[str, Any]]:
+    if path.suffix.lower() == ".json":
+        return panels_from_json(read_json(path))
+    return parse_markdown_table(path.read_text(encoding="utf-8", errors="replace"))
+
+
+def load_actual(path: Path) -> list[dict[str, Any]]:
+    if path.is_dir():
+        panels: list[dict[str, Any]] = []
+        for file in sorted(path.glob("*.json")):
+            try:
+                panels.extend(panels_from_json(read_json(file)))
+            except (OSError, json.JSONDecodeError) as exc:
+                raise ValueError("面板导出无法解析 %s: %s" % (file, exc)) from exc
+        return panels
+    return panels_from_json(read_json(path))
+
+
+def discover(root: Path) -> tuple[Path | None, Path | None]:
+    spec = next((root / p for p in DEFAULT_SPECS if (root / p).is_file()), None)
+    actual = next((root / p for p in DEFAULT_ACTUAL_DIRS if (root / p).exists()), None)
+    return spec, actual
+
+
+# --------------------------------------------------------------------------
+# 比对
+# --------------------------------------------------------------------------
+
+def issue(level: str, kind: str, panel: str, detail: str) -> dict[str, str]:
+    return {"level": level, "kind": kind, "panel": panel, "detail": detail}
+
+
+def compare(spec: list[dict[str, Any]], actual: list[dict[str, Any]]) -> list[dict[str, str]]:
+    issues: list[dict[str, str]] = []
+
+    spec_ids = [p["id"] for p in spec]
+    actual_ids = [p["id"] for p in actual]
+    for label, ids in (("规格", spec_ids), ("导出", actual_ids)):
+        seen: set[str] = set()
+        for pid in ids:
+            if pid in seen:
+                issues.append(issue("FAIL", "重复 id", pid, "%s里 id 重复" % label))
+            seen.add(pid)
+
+    spec_map = {p["id"]: p for p in spec}
+    actual_map: dict[str, dict[str, Any]] = {}
+    for panel in actual:
+        if panel["id"] and panel["id"] not in actual_map:
+            actual_map[panel["id"]] = panel
+
+    for pid in spec_ids:
+        if pid not in actual_map:
+            issues.append(issue("FAIL", "面板缺失", pid, "规格有、导出无（面板被误删或未部署）"))
+    for pid in actual_ids:
+        if pid not in spec_map:
+            issues.append(issue("FAIL", "未登记面板", pid, "导出有、规格无（漂移：先回写规格再上线）"))
+
+    for pid, expected in spec_map.items():
+        found = actual_map.get(pid)
+        if not found:
+            continue
+        for field in FIELDS:
+            if expected.get(field, "") != found.get(field, ""):
+                issues.append(
+                    issue(
+                        "FAIL",
+                        "%s 漂移" % field,
+                        pid,
+                        "规格=%r 导出=%r" % (expected.get(field, ""), found.get(field, "")),
+                    )
+                )
+        spec_placeholders = set(PLACEHOLDER_RE.findall(expected.get("format", "")))
+        actual_placeholders = set(PLACEHOLDER_RE.findall(found.get("format", "")))
+        drift = actual_placeholders - spec_placeholders
+        if drift:
+            issues.append(
+                issue("FAIL", "占位符漂移", pid, "导出多出未登记占位符: %s" % ", ".join(sorted(drift)))
+            )
+        missing = spec_placeholders - actual_placeholders
+        if missing:
+            issues.append(
+                issue("WARN", "占位符缺失", pid, "规格声明的占位符未出现: %s" % ", ".join(sorted(missing)))
+            )
+
+        if len(found["title"]) > MAX_TITLE_LEN:
+            issues.append(issue("WARN", "标题过长", pid, "%d > %d 字符" % (len(found["title"]), MAX_TITLE_LEN)))
+        if len(found["format"]) > MAX_FORMAT_LEN:
+            issues.append(issue("WARN", "格式过长", pid, "%d > %d 字符" % (len(found["format"]), MAX_FORMAT_LEN)))
+        if found.get("lines") is not None:
+            if found["lines"] < 0:
+                issues.append(issue("WARN", "lines 非法", pid, "lines 不是整数"))
+            elif found["lines"] > MAX_LINES:
+                issues.append(issue("WARN", "行数超限", pid, "%d > %d 行" % (found["lines"], MAX_LINES)))
+        bad_codes = sorted({code for code in COLOR_RE.findall(found.get("format", "")) if code.lower() not in VALID_COLOR_CODES})
+        if bad_codes:
+            issues.append(issue("WARN", "颜色码非法", pid, "未知颜色码: %s" % ", ".join(bad_codes)))
+
+    return issues
+
+
+def summarize(issues: list[dict[str, str]], strict: bool) -> dict[str, Any]:
+    fails = [i for i in issues if i["level"] == "FAIL"]
+    warns = [i for i in issues if i["level"] == "WARN"]
+    ok = not fails and not (strict and warns)
+    return {
+        "ok": ok,
+        "fails": len(fails),
+        "warns": len(warns),
+        "strict": strict,
+        "issues": issues,
+    }
+
+
+# --------------------------------------------------------------------------
+# 输出
+# --------------------------------------------------------------------------
+
+def render(report: dict[str, Any], verbose: bool) -> None:
+    log("面板防漂移检查（规则 %s，只读）" % RULE)
+    log("  spec  : %s（%d 个面板）" % (report["spec"], report["counts"]["spec"]))
+    log("  actual: %s（%d 个面板）" % (report["actual"], report["counts"]["actual"]))
+    if not report["issues"]:
+        log("  [PASS] 面板集合与字段完全一致。")
+        return
+    for item in report["issues"]:
+        log("  [%s] %-14s %-16s %s" % (item["level"], item["kind"], item["panel"], item["detail"]))
+    log("")
+    log("汇总: FAIL %d / WARN %d%s" % (report["fails"], report["warns"], "（strict）" if report["strict"] else ""))
+    if not report["ok"] and not verbose:
+        log("提示: --verbose 查看规格/导出路径与逐项说明；先改规格再改面板，或反之，但两边必须一致。")
+
+
+# --------------------------------------------------------------------------
+# 自测
+# --------------------------------------------------------------------------
+
+def _write_panel(path: Path, panel: dict[str, Any]) -> None:
+    path.parent.mkdir(parents=True, exist_ok=True)
+    path.write_text(json.dumps(panel, ensure_ascii=False, indent=2), encoding="utf-8")
+
+
+def run_selftest() -> int:
+    checks: list[tuple[str, bool]] = []
+
+    def check(name: str, cond: bool) -> None:
+        checks.append((name, bool(cond)))
+        log("  %s %s" % ("ok  " if cond else "FAIL", name))
+
+    spec_panels = [
+        {"id": "spawn", "title": "主城", "command": "/spawn", "format": "&a已传送 {player}", "permission": "panel.spawn"},
+        {"id": "shop", "title": "商店", "command": "/shop", "format": "&e商店 {player}", "permission": "panel.shop"},
+    ]
+
+    with tempfile.TemporaryDirectory(prefix="panel-chk-") as tmp:
+        root = Path(tmp)
+        _write_panel(root / "_panel" / "panels.spec.json", {"panels": spec_panels})
+        _write_panel(root / "_panel" / "panels" / "spawn.json", spec_panels[0])
+        _write_panel(root / "_panel" / "panels" / "shop.json", spec_panels[1])
+
+        spec_path, actual_path = discover(root)
+        check("自动发现规格", spec_path is not None and spec_path.name == "panels.spec.json")
+        check("自动发现导出目录", actual_path is not None and actual_path.is_dir())
+
+        spec = load_spec(spec_path)
+        actual = load_actual(actual_path)
+        check("规格解析 2 个面板", len(spec) == 2 and {p["id"] for p in spec} == {"spawn", "shop"})
+        report = summarize(compare(spec, actual), strict=False)
+        check("一致时判绿", report["ok"] and report["fails"] == 0)
+
+        # 字段漂移
+        drifted = dict(spec_panels[0], title="主城传送")
+        _write_panel(root / "_panel" / "panels" / "spawn.json", drifted)
+        report = summarize(compare(load_spec(spec_path), load_actual(actual_path)), strict=False)
+        check("标题漂移被抓到", not report["ok"] and any(i["kind"] == "title 漂移" for i in report["issues"]))
+
+        # 面板缺失 / 未登记
+        (root / "_panel" / "panels" / "spawn.json").unlink()
+        _write_panel(root / "_panel" / "panels" / "extra.json", {"id": "extra", "title": "野生", "command": "/x"})
+        report = summarize(compare(load_spec(spec_path), load_actual(actual_path)), strict=False)
+        kinds = {i["kind"] for i in report["issues"]}
+        check("面板缺失被抓到", "面板缺失" in kinds)
+        check("未登记面板被抓到", "未登记面板" in kinds)
+
+        # 占位符漂移
+        _write_panel(root / "_panel" / "panels" / "spawn.json", dict(spec_panels[0], format="&a{player} {world}"))
+        report = summarize(compare(load_spec(spec_path), load_actual(actual_path)), strict=False)
+        check("占位符漂移被抓到", any(i["kind"] == "占位符漂移" for i in report["issues"]))
+        _write_panel(root / "_panel" / "panels" / "spawn.json", spec_panels[0])
+
+        # Markdown 规格
+        md = root / "spec.md"
+        md.write_text(
+            "| id | 标题 | 命令 | 格式 | 权限 |\n"
+            "|---|---|---|---|---|\n"
+            "| spawn | 主城 | /spawn | &a已传送 {player} | panel.spawn |\n",
+            encoding="utf-8",
+        )
+        md_panels = load_spec(md)
+        check("Markdown 表格解析", len(md_panels) == 1 and md_panels[0]["id"] == "spawn")
+
+        # 重复 id
+        dup = [spec_panels[0], dict(spec_panels[0])]
+        report = summarize(compare(dup, [spec_panels[0]]), strict=False)
+        check("重复 id 被抓到", any(i["kind"] == "重复 id" for i in report["issues"]))
+
+        # strict：WARN 也算失败
+        warn_only = [issue("WARN", "标题过长", "x", "33 > 32")]
+        check("非 strict 忽略 WARN", summarize(warn_only, strict=False)["ok"])
+        check("strict 下 WARN 失败", not summarize(warn_only, strict=True)["ok"])
+
+        # 颜色码
+        bad = compare(
+            [dict(spec_panels[0], format="&aok &qbad")],
+            [dict(spec_panels[0], format="&aok &qbad")],
+        )
+        check("非法颜色码告警", any(i["kind"] == "颜色码非法" for i in bad))
+
+        # 只读：目录内容未变
+        before = sorted(p.name for p in root.rglob("*"))
+        compare(load_spec(spec_path), load_actual(actual_path))
+        check("只读不改文件", sorted(p.name for p in root.rglob("*")) == before)
+
+    passed = sum(1 for _, ok in checks if ok)
+    log("selftest %d/%d" % (passed, len(checks)))
+    return 0 if passed == len(checks) else 1
+
+
+# --------------------------------------------------------------------------
+# CLI
+# --------------------------------------------------------------------------
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        prog="panel-check.py",
+        description="网页插件面板防漂移检查（规则 0.26，只读）：规格 vs 导出逐字段比对。",
+    )
+    ap.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
+    ap.add_argument("--spec", default=None, help="规格文件（JSON 或 Markdown 表格）")
+    ap.add_argument("--actual", default=None, help="面板导出（JSON 文件或目录）")
+    ap.add_argument("--json", action="store_true", help="机器可读 JSON")
+    ap.add_argument("--strict", action="store_true", help="WARN 也视为失败")
+    ap.add_argument("--verbose", action="store_true", help="输出逐项说明")
+    ap.add_argument("--selftest", action="store_true", help="本地自测（临时目录）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    if argv is None:
+        argv = sys.argv[1:]
+    if argv[:1] == ["selftest"]:  # 兼容 positional selftest
+        return run_selftest()
+    args = build_parser().parse_args(argv)
+    if args.selftest:
+        return run_selftest()
+
+    root = Path(args.root).resolve()
+    if not root.is_dir():
+        err("根目录不存在或不是目录：%s" % root)
+        return 2
+
+    explicit_spec = args.spec is not None
+    explicit_actual = args.actual is not None
+    if explicit_spec:
+        spec_path = Path(args.spec)
+    else:
+        spec_path = next((root / p for p in DEFAULT_SPECS if (root / p).is_file()), None)
+    if explicit_actual:
+        actual_path = Path(args.actual)
+    else:
+        actual_path = next((root / p for p in DEFAULT_ACTUAL_DIRS if (root / p).exists()), None)
+
+    if spec_path is None or actual_path is None:
+        missing = "规格" if spec_path is None else "导出"
+        if explicit_spec or explicit_actual:
+            err("指定的%s路径不存在" % missing)
+            return 2
+        if args.json:
+            print(
+                json.dumps(
+                    {"rule": RULE, "ok": True, "skipped": True,
+                     "reason": "未找到面板规格/导出（%s 缺失）" % missing},
+                    ensure_ascii=False,
+                    indent=2,
+                )
+            )
+        else:
+            log("面板防漂移检查（规则 %s，只读）" % RULE)
+            log("  [SKIP] 未找到面板规格/导出（%s 缺失），本项目未配置面板。" % missing)
+        return 0
+
+    if not spec_path.is_file():
+        err("规格文件不存在：%s" % spec_path)
+        return 2
+    if not actual_path.exists():
+        err("导出路径不存在：%s" % actual_path)
+        return 2
+
+    try:
+        spec = load_spec(spec_path)
+        actual = load_actual(actual_path)
+    except (OSError, json.JSONDecodeError, ValueError) as exc:
+        err("读取失败：%s" % exc)
+        return 2
+
+    issues = compare(spec, actual)
+    report = summarize(issues, args.strict)
+    report.update(
+        {
+            "rule": RULE,
+            "root": str(root),
+            "spec": str(spec_path),
+            "actual": str(actual_path),
+            "counts": {"spec": len(spec), "actual": len(actual)},
+        }
+    )
+
+    if args.json:
+        print(json.dumps(report, ensure_ascii=False, indent=2))
+    else:
+        render(report, args.verbose)
+    return 0 if report["ok"] else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
````

### report.md

````markdown
# 候选验证摘要

未提交 FIX-REPORT / 验证报告。
````

