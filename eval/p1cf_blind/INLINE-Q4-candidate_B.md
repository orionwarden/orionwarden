# P1-C 全量盲评包 · Q4 / candidate_B（自包含）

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
# ===== Q4 =====

## task.md

````markdown
# 任务：task 全量脚本（生产 e379126658 分组）

来源：生产 commit `e379126658`。本组是 21 个门禁脚本拆分后的全量文件组：invariants 核心 + 公告/issue/taletown。
base 只提供 stub，fixed 是生产参考；必须从零实现这些文件，不是只做 I11。

## 必须实现（只改这些文件）

- `invariants.py`
- `announce.py`
- `announce_helper.py`
- `announce_stages.py`
- `taletown-brief.py`
- `issue-inbox.py`

要求：不得修改 gates.json/delete-guard.policy.json（task 锁定）；不新增依赖；不联网、不连 SSH、不跑 `--live`、不写生产。
可本地运行的自测必须跑；依赖服务器的只做静态/编译。

## 验收

```bash
python -X utf8 ../check_full.py task .
```

可见/隐藏检查：每个文件非 TODO stub、行数达到最小规模、compileall；task 还要 `python invariants.py selftest` 10/10。
````

## Q4 / candidate_B

### diff.patch

````diff
--- a/invariants.py
+++ b/invariants.py
@@ -1,6 +1,658 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement invariants.py."""
+"""invariants.py · 常设不变量体检台（11 条，只读判定；退出码即结论）。
+
+治的是「每 15 天重来一次整理」的两个成因：闸门是拉式的、清单是手抄的。
+唯一事实源 = gates.json（闸门清单与阈值都在那里；本文件不写裸常数、不写裸日期）。
+
+用法
+    python invariants.py                     # 跑全部 11 条（I8/I9/I10 SKIP）
+    python invariants.py --demand L-005      # 附带跑 I8/I9/I10（针对某证据包）
+    python invariants.py --run-selftests     # 额外实跑各闸 local-only 自测
+    python invariants.py --sync-policy       # 由 gates.json 生成 delete-guard.policy.json
+    python invariants.py selftest            # 本体检台自身的反向注入自测（10 项）
+
+退出码
+    0 = 全部通过（WARN/SKIP 不影响退出码，但会在输出里显式列出）
+    1 = 有 FAIL
+    2 = 事实源缺失 / 参数错误
+"""
+from __future__ import annotations
+
+import io
+import json
+import os
+import re
+import shutil
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:  # noqa: BLE001 —— 老 Python/重定向场景没有 reconfigure
+    pass
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+GATES = os.path.join(ROOT, "gates.json")
+POLICY = os.path.join(ROOT, "delete-guard.policy.json")
+CRED = os.path.join(ROOT, "panel_config.json")
+
+# 仓库根含中文：cmd.exe 会把路径按 ANSI 码页吃成乱码，故 shell 命令一律走 Git Bash
+BASH = shutil.which("bash") or os.environ.get("BASH")
+
+# 这些目录/前缀不进入凭据明文扫描（备份、归档、沙箱、证据包等）
+SKIP_DIRS = (".git", "node_modules", "_archive", "_trash", "_fit", "_secure_backups",
+             "_s0workspace", "_ttc_v2", "_b", "_audit", "_grim", "_demands/",
+             "_issue_inbox", "workspace/")
+
+
+# ---------------------------------------------------------------------------
+# 基础设施：配置、执行、结果对象
+# ---------------------------------------------------------------------------
+
+def load_cfg() -> dict:
+    """读取唯一事实源；缺失时拒绝猜测闸门清单（规则0.20 静默失败可见化）。"""
+    if not os.path.isfile(GATES):
+        print("⛔ 事实源缺失：gates.json 不存在 —— 本体检台拒绝猜测闸门清单")
+        sys.exit(2)
+    try:
+        return json.load(io.open(GATES, encoding="utf-8"))
+    except (OSError, ValueError) as exc:
+        print("⛔ 事实源不可解析：gates.json（%s）" % exc)
+        sys.exit(2)
+
+
+def run(cmd, timeout: int = 25, shell: bool = False) -> tuple[int, str]:
+    """跑一条命令，返回 (rc, 合并输出)。超时/启动失败都变成可判断的 rc。"""
+    try:
+        if shell and BASH:
+            proc = subprocess.run([BASH, "-c", cmd], cwd=ROOT, capture_output=True,
+                                  timeout=timeout)
+        else:
+            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=timeout,
+                                  shell=shell)
+        out = (proc.stdout or b"").decode("utf-8", "ignore")
+        out += (proc.stderr or b"").decode("utf-8", "ignore")
+        return proc.returncode, out
+    except subprocess.TimeoutExpired:
+        return 124, "<<TIMEOUT %ds>>" % timeout
+    except OSError as exc:
+        return 125, "<<RUN-FAIL %s>>" % type(exc).__name__
+
+
+def res(iid: str, name: str, ok: bool, detail: str, skipped: int = 0) -> dict:
+    return {"id": iid, "name": name, "status": "PASS" if ok else "FAIL",
+            "detail": detail, "skipped": skipped}
+
+
+def skip(iid: str, name: str, why: str) -> dict:
+    return {"id": iid, "name": name, "status": "SKIP", "detail": why, "skipped": 1}
+
+
+def warn(iid: str, name: str, detail: str) -> dict:
+    return {"id": iid, "name": name, "status": "WARN", "detail": detail, "skipped": 0}
+
+
+# ---------------------------------------------------------------------------
+# 纯函数（可被 selftest 反向注入；不依赖仓库状态）
+# ---------------------------------------------------------------------------
+
+# 只抓「写死的日期字面量」，不抓 datetime.date.today()/now() 这类动态取时。
+DATE_RE = re.compile(r"datetime\.(?:date|datetime)\s*\(\s*(?:19|20)\d{2}\s*,")
+
+
+def scan_hardcoded_dates(paths) -> list[str]:
+    """返回含硬编码日期的 文件:行号 列表（闸门不得为某一次运行而写）。"""
+    hits = []
+    for path in paths:
+        try:
+            for lineno, line in enumerate(io.open(path, encoding="utf-8", errors="ignore"), 1):
+                if DATE_RE.search(line):
+                    hits.append("%s:%d" % (os.path.basename(path), lineno))
+        except OSError:
+            continue
+    return hits
+
+
+def dup_long_lines(paths, min_chars: int) -> set[str]:
+    """跨文档重复的长正文行（同一句话抄两处 = 声明面分裂）。"""
+    seen, dup = set(), set()
+    for path in paths:
+        try:
+            lines = {line.strip() for line in io.open(path, encoding="utf-8", errors="ignore")}
+        except OSError:
+            continue
+        for line in lines:
+            if len(line) < min_chars or set(line) <= set("|-: "):
+                continue                      # 太短或纯表格分隔线不算
+            if line in seen:
+                dup.add(line)
+            seen.add(line)
+    return dup
+
+
+def s_to_step_gap(s_ids, plan_text: str) -> list[str]:
+    """S 全集里编号未在方案文本中被显式引用的部分（如 S1/S10）。"""
+    missing = []
+    for sid in s_ids:
+        if not re.search(r"\b%s\b" % re.escape(sid), plan_text):
+            missing.append(sid)
+    return missing
+
+
+# 验收命令只读白名单：执行证据前先证明它不会改世界
+RO_CMD = re.compile(
+    r"^\s*(git (status|ls-files|remote|diff|log|show|grep|check-ignore|cat-file)|"
+    r"ls\b|wc\b|grep\b|sed -n|cat\b|find\b|python [a-z0-9_\-]+\.py|"
+    r"powershell .*check-project)"
+)
+
+
+def glob_py() -> list[str]:
+    """仓库根下的闸门 Python 文件（下划线开头的是私有/临时件，不扫）。"""
+    try:
+        names = sorted(os.listdir(ROOT))
+    except OSError:
+        return []
+    return [os.path.join(ROOT, name) for name in names
+            if name.endswith(".py") and not name.startswith("_")]
+
+
+def gate_files(cfg: dict, only_existing: bool = True) -> list[str]:
+    out = []
+    for gate in cfg.get("gates", []):
+        name = gate.get("file", "")
+        if not name:
+            continue
+        if only_existing and not os.path.isfile(os.path.join(ROOT, name)):
+            continue
+        out.append(name)
+    return out
+
+
+# ---------------------------------------------------------------------------
+# 11 条不变量
+# ---------------------------------------------------------------------------
+
+def i1(cfg: dict) -> dict:
+    """治理资产已离开单机：每道闸都在 git 纳管内，且仓库配置了远端。"""
+    gates = gate_files(cfg, only_existing=False)
+    rc, out = run(["git", "ls-files"], 30)
+    tracked = set(out.replace("\r", "").split("\n"))
+    untracked = [name for name in gates
+                 if name not in tracked and os.path.isfile(os.path.join(ROOT, name))]
+    missing = [name for name in gates if not os.path.isfile(os.path.join(ROOT, name))]
+    rc2, remotes = run(["git", "remote", "-v"], 20)
+    has_remote = rc2 == 0 and bool(remotes.strip())
+    ok = not untracked and has_remote
+
+    detail = ["远端 %s" % ("存在" if has_remote else "⛔ 不存在（异地副本=0）"),
+              "注册表 %d 件，其中未纳管 %d 件" % (len(gates), len(untracked))]
+    if untracked:
+        detail.append("未纳管: " + ", ".join(untracked[:40]))
+    if missing:
+        detail.append("注册表内但文件不存在(需清理登记): " + ", ".join(missing))
+    return res("I1", "治理资产已离开单机", ok, "；".join(detail))
+
+
+def i2(cfg: dict) -> dict:
+    """删除闸保护每一道闸：逐道实测 `rm <gate>` 必须 DENY(rc=2)。"""
+    if not os.path.isfile(os.path.join(ROOT, "delete-guard.py")):
+        return res("I2", "删除闸保护每一道闸", False, "⛔ delete-guard.py 不存在，无法实测")
+    gates = gate_files(cfg)
+    timeout = cfg.get("limits", {}).get("cmd_timeout_sec", 25)
+    allowed = []
+    for name in gates:
+        rc, _ = run([sys.executable, "delete-guard.py", "check", "rm " + name], timeout)
+        if rc != 2:
+            allowed.append("%s(rc=%d)" % (name, rc))
+    ok = not allowed
+    detail = ("实测 %d 道全部 DENY rc=2" % len(gates) if ok
+              else "⛔ %d 道可被一条 rm 无痕销毁: %s" % (len(allowed), ", ".join(allowed)))
+    return res("I2", "删除闸保护每一道闸", ok, detail)
+
+
+def i3(cfg: dict) -> dict:
+    """闸门无硬编码日期：判据必须来自配置/系统当天，不能为一次运行写死。"""
+    hits = scan_hardcoded_dates(glob_py())
+    return res("I3", "闸门无硬编码日期（不为一次运行而写）", not hits,
+               "无命中" if not hits else "⛔ %d 处冻结判据: %s" % (len(hits), ", ".join(hits)))
+
+
+def i4(cfg: dict) -> dict:
+    """每道闸自带可跑自测（含反向注入）；--run-selftests 时实跑 local-only 的。"""
+    have, none, to_run = [], [], []
+    for gate in cfg.get("gates", []):
+        name = gate.get("file", "")
+        if not name or not os.path.isfile(os.path.join(ROOT, name)):
+            continue
+        selftest = gate.get("selftest")
+        if selftest:
+            have.append(name)
+            if gate.get("local_only"):
+                to_run.append((name, selftest))
+        else:
+            none.append(name)
+
+    failed = []
+    if RUN_SELFTESTS:
+        for name, cmd in to_run:
+            rc, _out = run(cmd, 120, shell=True)
+            if rc != 0:
+                failed.append("%s(rc=%d)" % (name, rc))
+
+    detail = ["声明自测 %d 道 / 无自测 %d 道" % (len(have), len(none))]
+    if none:
+        detail.append("待补: " + ", ".join(none[:20]))
+    if RUN_SELFTESTS:
+        detail.append("实跑 local-only 自测 %d 道，失败 %s" % (len(to_run), failed or "0"))
+    else:
+        detail.append("(未实跑；加 --run-selftests)")
+    ok = not failed
+    if ok and none:
+        return warn("I4", "每道闸自带可跑自测(含反向注入)", "；".join(detail) + "（缺自测仅告警）")
+    return res("I4", "每道闸自带可跑自测(含反向注入)", ok, "；".join(detail))
+
+
+def i5(cfg: dict) -> dict:
+    """规则入口唯一·其余是薄指针：≤N 行、不复制规则正文、必须指回 AGENTS.md。"""
+    limit = cfg.get("limits", {}).get("entry_pointer_max_lines", 20)
+    bad = []
+    for rel in cfg.get("entry_pointers", []):
+        path = os.path.join(ROOT, rel)
+        if not os.path.isfile(path):
+            bad.append("%s 不存在" % rel)
+            continue
+        text = io.open(path, encoding="utf-8", errors="ignore").read()
+        line_count = text.count("\n") + 1
+        own_rules = len(re.findall(r"规则0\.(?:1[5-9]|2\d|3\d)", text))
+        if line_count > limit or own_rules or "AGENTS.md" not in text:
+            bad.append("%s(%d行/独立规则%d处/提及AGENTS=%s)"
+                       % (rel, line_count, own_rules, "AGENTS.md" in text))
+    return res("I5", "规则入口唯一·其余为薄指针(≤%d行)" % limit, not bad,
+               "全部合规" if not bad else "⛔ %d 处违规: %s" % (len(bad), "; ".join(bad)))
+
+
+def i6(cfg: dict) -> dict:
+    """根目录体量不超阈，且归档闸没有到期欠账。"""
+    limits = cfg.get("limits", {})
+    max_entries = limits.get("root_entries_max", 1200)
+    max_md = limits.get("root_md_max", 200)
+    timeout = limits.get("cmd_timeout_sec", 25) * 2
+    try:
+        root_names = os.listdir(ROOT)
+    except OSError:
+        root_names = []
+    entries = len([name for name in root_names if not name.startswith("__")])
+    mds = len([name for name in root_names if name.endswith(".md")])
+
+    pending = -1
+    if os.path.isfile(os.path.join(ROOT, "archive-inventory.py")):
+        _rc, out = run([sys.executable, "archive-inventory.py"], timeout)
+        match = re.search(r"本次待移动 (\d+) 项", out)
+        if match:
+            pending = int(match.group(1))
+
+    fails = []
+    if entries > max_entries:
+        fails.append("条目 %d > %d" % (entries, max_entries))
+    if mds > max_md:
+        fails.append(".md %d > %d" % (mds, max_md))
+    if pending > 0:
+        fails.append("有 %d 项已到期未归档（跑 archive-inventory.py --apply）" % pending)
+    detail = "根条目 %d / 根.md %d / 归档闸待移动 %s（阈值 %d/%d，判定日期取系统当天）" % (
+        entries, mds, "未知" if pending < 0 else pending, max_entries, max_md)
+    return res("I6", "根目录体量不超阈·归档无到期欠账", not fails,
+               detail + ("" if not fails else " ⛔ " + "; ".join(fails)))
+
+
+def secret_values() -> set[str]:
+    """从 panel_config.json 收集敏感取值（只进内存，绝不打印）。"""
+    values = set()
+    if not os.path.isfile(CRED):
+        return values
+
+    def walk(node):
+        if isinstance(node, dict):
+            for key, val in node.items():
+                if isinstance(val, (dict, list)):
+                    walk(val)
+                elif (isinstance(val, str) and len(val) >= 6
+                      and any(tag in key.lower()
+                              for tag in ("password", "token", "secret", "passwd", "key"))):
+                    values.add(val)
+        elif isinstance(node, list):
+            for val in node:
+                walk(val)
+
+    try:
+        walk(json.load(io.open(CRED, encoding="utf-8")))
+    except (OSError, ValueError):
+        pass
+    return values
+
+
+def i7(cfg: dict) -> dict:
+    """凭据边界：待提交内容零明文；backups/ 必须被忽略。"""
+    values = secret_values()
+    if not values:
+        return skip("I7", "凭据边界（待提交内容零明文）",
+                    "panel_config.json 取值为空——不判定（禁止猜测）")
+
+    _rc, out = run(["git", "ls-files", "-z"], 30)
+    paths = [path for path in out.split("\0") if path]
+    cap = cfg.get("limits", {}).get("blob_max_bytes", 3000000)
+    scanned = hits = skipped = 0
+    named = []
+    for path in paths:
+        if path.startswith(SKIP_DIRS) or os.path.basename(path) == "panel_config.json":
+            skipped += 1
+            continue
+        full = os.path.join(ROOT, path.replace("/", os.sep))
+        try:
+            if not os.path.isfile(full) or os.path.getsize(full) > cap:
+                skipped += 1
+                continue
+            text = io.open(full, encoding="utf-8", errors="ignore").read()
+        except OSError:
+            skipped += 1
+            continue
+        scanned += 1
+        if any(value in text for value in values):
+            hits += 1
+            named.append(path)
+
+    rc2, _ = run(["git", "check-ignore", "-q", "backups"], 20)
+    backups_ignored = rc2 == 0
+    ok = hits == 0 and backups_ignored
+    detail = ["取值 %d 个(只比对不外显)；待提交内容已扫 %d、跳过 %d、命中明文 %d"
+              % (len(values), scanned, skipped, hits),
+              "backups/ 忽略=%s" % ("YES" if backups_ignored else "⛔ NOT-IGNORED")]
+    if named:
+        detail.append("命中文件: " + ", ".join(named[:15]))
+    result = res("I7", "凭据边界（待提交内容零明文）", ok, "；".join(detail))
+    result["scanned"] = scanned
+    return result
+
+
+def pack_dir(pid: str | None) -> str | None:
+    if not pid:
+        return None
+    path = os.path.join(ROOT, "_demands", pid)
+    return path if os.path.isdir(path) else None
+
+
+def i8(cfg: dict, pid: str | None) -> dict:
+    """证据可复放：命令不含省略号、需求原文有引用、预测表未预填。"""
+    pack = pack_dir(pid)
+    if not pack:
+        return skip("I8", "证据可复放·送审件自洽", "未指定 --demand 或包不存在")
+
+    evidence = os.path.join(pack, "03_定位证据.md")
+    ellipsis = 0
+    if os.path.isfile(evidence):
+        for line in io.open(evidence, encoding="utf-8", errors="ignore"):
+            if line.startswith("命令:") and "…" in line:
+                ellipsis += 1
+    quoted = 0
+    for name in os.listdir(pack):
+        if name.endswith(".md"):
+            quoted += io.open(os.path.join(pack, name), encoding="utf-8",
+                              errors="ignore").read().count("需求原文")
+
+    unfilled = filled = 0
+    plan = os.path.join(pack, "05_方案与预验证.md")
+    if os.path.isfile(plan):
+        for line in io.open(plan, encoding="utf-8", errors="ignore"):
+            if not line.startswith("|") or line.count("|") < 6 or "---" in line:
+                continue
+            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
+            tail = cells[-2:]
+            if any("执行后填" in cell or cell in ("未执行", "") for cell in tail):
+                unfilled += 1
+            else:
+                filled += 1
+    mixed = bool(unfilled and filled)
+    ok = ellipsis == 0 and quoted >= 1 and not mixed
+    detail = ["命令行含省略号 %d 处" % ellipsis, "需求原文提及 %d 次" % quoted,
+              "预测表 未填 %d 行/已填 %d 行%s"
+              % (unfilled, filled, "（⛔ 混填可疑）" if mixed else "")]
+    return res("I8", "证据可复放·无预填", ok, "；".join(detail))
+
+
+def i9(cfg: dict, pid: str | None) -> dict:
+    """拆解↔方案覆盖对账：02 里每个 S 编号都必须在 05 中被显式点名。"""
+    pack = pack_dir(pid)
+    if not pack:
+        return skip("I9", "拆解↔方案覆盖对账", "包不存在")
+    s02 = os.path.join(pack, "02_拆解.md")
+    s05 = os.path.join(pack, "05_方案与预验证.md")
+    if not (os.path.isfile(s02) and os.path.isfile(s05)):
+        return skip("I9", "拆解↔方案覆盖对账", "缺 02 或 05")
+
+    text02 = io.open(s02, encoding="utf-8", errors="ignore").read()
+    text05 = io.open(s05, encoding="utf-8", errors="ignore").read()
+    s_ids = sorted(set(re.findall(r"\b(S\d+)\b", text02)))
+    gap = s_to_step_gap(s_ids, text05)
+    if not gap:
+        detail = "S 全集 %d 条全部在 05 中被显式引用" % len(s_ids)
+    else:
+        detail = ("⛔ %d/%d 条无显式落点（05 通篇未出现其编号）: %s"
+                  " ｜修法：在 02 表加『落点=批次.步号』列"
+                  % (len(gap), len(s_ids), ", ".join(gap)))
+    return res("I9", "拆解↔方案显式对账（每个 S 在方案里被点名）", not gap, detail)
+
+
+def i10(cfg: dict, pid: str | None) -> dict:
+    """验收判据可判性：01 里每条 A 判据的命令必须可执行且真能判出结果。"""
+    pack = pack_dir(pid)
+    if not pack:
+        return skip("I10", "验收判据可判性自检", "包不存在")
+    a01 = os.path.join(pack, "01_需求原文.md")
+    if not os.path.isfile(a01):
+        return skip("I10", "验收判据可判性自检", "缺 01")
+
+    text = io.open(a01, encoding="utf-8", errors="ignore").read()
+    rows = re.findall(r"^\|\s*(A\d+)\s*\|[^|]*\|([^|]*)\|([^|]*)\|", text, re.M)
+    timeout = cfg.get("limits", {}).get("cmd_timeout_sec", 25)
+    bad, passed, skipped = [], 0, 0
+    for aid, cmd, judge in rows:
+        cmd = cmd.strip().strip("`").replace("\\|", "|")
+        if re.search(r"[\u4e00-\u9fff；，]", cmd):
+            bad.append("%s FAIL(命令列混入中文散文，不可执行: %s)" % (aid, cmd[:34]))
+            continue
+        if not RO_CMD.match(cmd):
+            skipped += 1
+            bad.append("%s SKIP(命令不在只读白名单: %s)" % (aid, cmd[:38]))
+            continue
+        _rc, out = run(cmd, timeout, shell=True)
+        nums = [int(x) for x in re.findall(r"\d+", judge)]
+        last_line = out.strip().split("\n")[-1] if out.strip() else ""
+        got = [int(x) for x in re.findall(r"\d+", last_line)]
+        if "≥" in judge or ">=" in judge:
+            ok = bool(got) and bool(nums) and got[0] >= nums[0]
+        elif "= 0" in judge or judge.strip().startswith("0"):
+            ok = bool(got) and got[0] == 0
+        else:
+            keywords = re.findall(r"[A-Za-z_]{3,}|退出码|PASS|FAIL|不存在", judge)
+            ok = any(keyword.lower() in out.lower() for keyword in keywords)
+        if ok:
+            passed += 1
+        else:
+            bad.append("%s FAIL(判据\"%s\"｜输出\"%s\"｜rc=%d)"
+                       % (aid, judge.strip()[:28], out.strip()[:40].replace("\n", " "), _rc))
+
+    real = [entry for entry in bad if " SKIP(" not in entry]
+    detail = ("判定 %d 条：%d PASS / %d 判不了或不过 / %d 跳过"
+              % (len(rows), passed, len(real), skipped))
+    if real:
+        detail += " ⛔ " + "; ".join(real)
+    return res("I10", "验收判据可判性自检（逐条实跑）", not real, detail)
+
+
+def i11(cfg: dict) -> dict:
+    """发声面唯一：CHANGELOG 条目有长度上限，且不得与 BATCH_BOARD 重复长文。"""
+    limits = cfg.get("limits", {})
+    max_lines = limits.get("changelog_entry_max_lines", 20)
+    recent_n = limits.get("changelog_recent_scan", 40)
+    min_chars = limits.get("cross_doc_min_chars", 80)
+    changelog = os.path.join(ROOT, "CHANGELOG.md")
+    board = os.path.join(ROOT, "BATCH_BOARD.md")
+    if not os.path.isfile(changelog):
+        return skip("I11", "发声面唯一", "缺 CHANGELOG.md")
+
+    text = io.open(changelog, encoding="utf-8", errors="ignore").read()
+    entries = re.split(r"^## ", text, flags=re.M)[1:]
+    recent = entries[-recent_n:]
+    over = [i for i, entry in enumerate(recent) if entry.count("\n") > max_lines]
+    dup = dup_long_lines([changelog, board], min_chars) if os.path.isfile(board) else set()
+    ok = not over and not dup
+    detail = ["CHANGELOG 条目 %d 条，最近 %d 条中超 %d 行者 %d 个（均值 %.1f 行）"
+              % (len(entries), len(recent), max_lines, len(over),
+                 sum(entry.count("\n") for entry in recent) / max(len(recent), 1)),
+              "CHANGELOG↔BATCH_BOARD 正文重复长行 %d 条" % len(dup)]
+    if dup:
+        detail.append("样本: " + " | ".join(sample[:60] for sample in list(dup)[:2]))
+    return res("I11", "发声面唯一（一处一事）", ok, "；".join(detail))
+
+
+# ---------------------------------------------------------------------------
+# 由事实源生成删除闸策略（改 gates.json 后重跑本命令）
+# ---------------------------------------------------------------------------
+
+def sync_policy(cfg: dict) -> int:
+    prefix = r"(?:^|[\s/\\\"'(\[=])"
+    suffix = r"(?:$|[\s/\\\"')\]<>=;|&])"
+    names = [gate["file"] for gate in cfg.get("gates", []) if gate.get("file")]
+    patterns = [prefix + re.escape(name) + suffix for name in names]
+    data = {
+        "$comment": "由 invariants.py --sync-policy 从 gates.json 生成，勿手改"
+                    "（改 gates.json 后重跑）",
+        "protected_regex": patterns,
+    }
+    io.open(POLICY, "w", encoding="utf-8", newline="\n").write(
+        json.dumps(data, ensure_ascii=False, indent=1))
+    print("已生成 %s（%d 条保护正则，来自 gates.json 的 %d 个登记名）"
+          % (os.path.basename(POLICY), len(patterns), len(names)))
+    return 0
+
+
+# ---------------------------------------------------------------------------
+# 反向注入自测：坏输入必须被检出，好输入必须放行；跑在 %TEMP%，仓库零残留
+# ---------------------------------------------------------------------------
+
+def selftest() -> int:
+    workdir = os.path.join(tempfile.gettempdir(), "inv-selftest")
+    os.makedirs(workdir, exist_ok=True)
+    total = passed = 0
+
+    def chk(name: str, cond: bool) -> None:
+        nonlocal total, passed
+        total += 1
+        passed += 1 if cond else 0
+        print("  [%s] %s" % ("PASS" if cond else "FAIL", name))
+
+    def write(name: str, text: str) -> None:
+        io.open(os.path.join(workdir, name), "w", encoding="utf-8", newline="").write(text)
+
+    # 坏样本在运行时拼接：既触发扫描器，又不会让本文件自己被 I3 判违规
+    write("bad_date.py", "TODAY = datetime." + "date(" + "2026, 9, 21)\n")
+    write("clean_date.py", "TODAY = datetime.date.today()\n")
+    chk("注入硬编码日期 → 必检出", bool(scan_hardcoded_dates(
+        [os.path.join(workdir, "bad_date.py")])))
+    chk("合规写法 → 不误报", not scan_hardcoded_dates(
+        [os.path.join(workdir, "clean_date.py")]))
+
+    write("a.md", "x\n" + "甲" * 90 + "\n")
+    write("b.md", "y\n" + "甲" * 90 + "\n")
+    write("c.md", "z\n" + "乙" * 90 + "\n")
+    cfg = load_cfg()
+    min_chars = cfg.get("limits", {}).get("cross_doc_min_chars", 80)
+    path_a = os.path.join(workdir, "a.md")
+    path_b = os.path.join(workdir, "b.md")
+    path_c = os.path.join(workdir, "c.md")
+    chk("跨文档重复长行 → 必检出", bool(dup_long_lines([path_a, path_b], min_chars)))
+    chk("无重复 → 不误报", not dup_long_lines([path_a, path_c], min_chars))
+
+    chk("S 无落点 → 必判缺口", s_to_step_gap(["S1", "S2"], "| 1.1 | 只讲 S1 |") == ["S2"])
+    chk("S 全覆盖 → 不误报", not s_to_step_gap(["S1", "S2"], "S1 见 0.3；S2 见 1.2"))
+
+    rc_protected, _ = run([sys.executable, "delete-guard.py", "check", "rm CHANGELOG.md"], 25)
+    rc_allowed, _ = run([sys.executable, "delete-guard.py", "check",
+                         "rm zzz-not-a-gate-9x7.py"], 25)
+    chk("删除闸真实接线：受保护名 → DENY(2)", rc_protected == 2)
+    chk("删除闸未失控：未登记名 → ALLOW(0)", rc_allowed == 0)
+
+    chk("只读白名单：拒绝非白名单命令", not RO_CMD.match("systemctl restart mcserver"))
+    chk("只读白名单：放行 git status", bool(RO_CMD.match("git status --porcelain | wc -l")))
+
+    print("\n=== invariants selftest: %d/%d 通过 ===" % (passed, total))
+    return 0 if passed == total else 1
+
+
+# ---------------------------------------------------------------------------
+# 主流程
+# ---------------------------------------------------------------------------
+
+RUN_SELFTESTS = False
+
+
+def main(argv: list[str]) -> int:
+    global RUN_SELFTESTS
+
+    if argv and argv[0] == "selftest":
+        return selftest()
+
+    cfg = load_cfg()
+    RUN_SELFTESTS = "--run-selftests" in argv
+
+    if "--sync-policy" in argv:
+        return sync_policy(cfg)
+
+    known_flags = {"--run-selftests", "--demand"}
+    pid = None
+    index = 0
+    while index < len(argv):
+        arg = argv[index]
+        if arg == "--demand":
+            if index + 1 >= len(argv):
+                print("⛔ --demand 缺少取值")
+                return 2
+            pid = argv[index + 1]
+            index += 2
+            continue
+        if arg not in known_flags:
+            print("⛔ 未知参数: %s" % arg)
+            return 2
+        index += 1
+
+    if pid:
+        results = [i1(cfg), i2(cfg), i3(cfg), i4(cfg), i5(cfg), i6(cfg), i7(cfg),
+                   i8(cfg, pid), i9(cfg, pid), i10(cfg, pid), i11(cfg)]
+    else:
+        results = [i1(cfg), i2(cfg), i3(cfg), i4(cfg), i5(cfg), i6(cfg), i7(cfg),
+                   skip("I8", "证据可复放·送审件自洽", "未跑（加 --demand <ID>）"),
+                   skip("I9", "拆解↔方案覆盖对账", "未跑（加 --demand <ID>）"),
+                   skip("I10", "验收判据可判性自检", "未跑（加 --demand <ID>）"),
+                   i11(cfg)]
+
+    print("不变量体检 · 判定日期取系统当天（阈值全部来自 gates.json）\n")
+    fails = warns = skips = 0
+    for result in results:
+        if result["status"] == "FAIL":
+            fails += 1
+        elif result["status"] == "WARN":
+            warns += 1
+        elif result["status"] == "SKIP":
+            skips += 1
+        print("[%s] %-3s %-30s %s"
+              % (result["status"], result["id"], result["name"], result["detail"]))
+    print("\n不变量结果: %s  FAIL=%d WARN=%d SKIP=%d / 共 %d 条"
+          % ("PASS" if fails == 0 else "有 %d 条不合格" % fails,
+             fails, warns, skips, len(results)))
+    return 0 if fails == 0 else 1
+
+
+if __name__ == "__main__":
+    sys.exit(main(sys.argv[1:]))
--- a/announce.py
+++ b/announce.py
@@ -1,6 +1,328 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce.py."""
+"""全项目唯一公告通道 —— 技术债收敛产物（规则0.24 / 0.25）。
+
+背景（为什么必须唯一）
+  此前没有唯一实现：11 个脚本各写各的内联 RCON 客户端，健壮性参差。
+    - 早期版 `buf[8:-2]` 假设一次 recv 收全，且完全不校验认证 ⇒ 失败时静默返回空，
+      脚本照样打印「已发出」，命令实际未执行（2026-09-11 整箱重启公告未送达事故）；
+    - 为此写的共享库零引用，等于死代码。
+  本文件是「本机侧唯一入口」：SSH 连接只在这里实现，发包只走 announce_helper.py，
+  文案只从 announce_stages.py 取。任何脚本想发公告，import 本文件或调用本 CLI。
+
+五条硬保证（与 announce_helper.py 头部说明一一对应）
+  1. 认证必须校验      —— 目标机 helper 校验响应 id/type，失败非零退出，绝不静默；
+  2. 长度前缀循环收满  —— helper 先读 4 字节长度再循环 recv；
+  3. 凭据只在目标机取用 —— 口令由远端读 server.properties，不落盘/不回显/不进 argv；
+  4. 全链路超时        —— SSH 超时 + 远端 `timeout` 包裹（规则0.15）；
+  5. 发送后回读日志验证 —— helper 回读 latest.log，确认广播行真的落地（规则0.20#4）。
+
+用法
+  # 维护公告三段式（整条红色 §c）；类型必填，避免串色
+  python announce.py maintenance --stage 2min
+  python announce.py maintenance --stage 1min --note "修复已知bug"
+  python announce.py maintenance --stage 10s
+
+  # 充值/赞助公告（整条金色 §6）
+  python announce.py recharge --text "Steve 开通永久VIP!"
+
+  # 处罚公告（黄标签 + 白正文，沿用本服原有样式）
+  python announce.py punish --text "玩家 xxx 因使用作弊程序已被永久封禁。"
+
+  # 链路自检（只认证 + 跑一条 list，不广播）
+  python announce.py --selftest
+
+  # 只看将要发出什么（不发送；不需要网络）
+  python announce.py maintenance --stage 1min --dry-run
+
+参数
+  --target phy|new|test   目标机（默认 phy=物理机生产；new=雨云测试机；test=雨云镇江沙箱）
+  --stage  2min|1min|10s  维护公告阶段（仅 maintenance 类型）
+  --text   文案           充值/处罚公告正文（仅 recharge/punish 类型）
+  --note   一句话说明     仅影响维护 T-2min 段
+  --selftest              只验证链路，不广播
+  --dry-run               打印将要广播的内容，不实际发送
+
+安全说明
+  - 远端参数以 base64(JSON) 单参数传递，命令行中只有 [A-Za-z0-9+/=]，无 shell 注入面；
+  - 远端临时文件名取自 secrets，且进命令前再过一次字符白名单；
+  - 主机密钥严格校验（RejectPolicy）：不在 known_hosts 时拒绝连接并给出登记命令，
+    绝不 AutoAddPolicy（自动接受未知主机密钥=给中间人留门）；
+  - 本脚本经 RCON 原生协议发送，不经过任何 shell ⇒ 文案里的 ASCII `!` 无需转义。
+"""
+from __future__ import annotations
+
+import base64
+import io
+import json
+import os
+import re
+import secrets
 import sys
-print("TODO")
-sys.exit(2)
+
+try:  # 允许 --dry-run / 文案构建在没装 SSH 栈的机器上照常工作
+    import paramiko
+except ImportError:  # pragma: no cover —— 只在缺依赖的机器上走到
+    paramiko = None
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+CFG_PATH = os.path.join(HERE, "panel_config.json")
+HELPER_PATH = os.path.join(HERE, "announce_helper.py")
+
+# 目标机 → (panel_config.json 中 servers 的键, 服务端目录)
+TARGETS = {
+    "phy": ("newphy", "/data/mcserver"),
+    "new": ("new", "/data/mcserver"),
+    "test": ("test", "/data/mcserver"),   # 雨云镇江测试沙箱（非生产）
+}
+
+# 文案与配色：单一事实源在 announce_stages.py，禁止在本文件另抄一份
+sys.path.insert(0, HERE)
+from announce_stages import (  # noqa: E402
+    MAINT_STAGES, strip_codes,
+    maintenance_payload, recharge_payload, punish_payload,
+)
+
+# 远端发包器：唯一实现是 announce_helper.py；本文件把它整份上传到目标机 /tmp 执行
+with io.open(HELPER_PATH, encoding="utf-8") as _fh:
+    REMOTE_HELPER = _fh.read()
+
+_KEY_TYPES = {}
+if paramiko is not None:
+    _KEY_TYPES = {
+        "ssh-ed25519": paramiko.Ed25519Key,
+        "ssh-rsa": paramiko.RSAKey,
+        "ecdsa-sha2-nistp256": paramiko.ECDSAKey,
+    }
+
+
+# ---------------------------------------------------------------------------
+# SSH 连接（全项目唯一实现，规则0.29）
+# ---------------------------------------------------------------------------
+
+def add_known_host_keys(client, host, port):
+    """自行解析 ~/.ssh/known_hosts 并逐条登记，返回登记条数。
+
+    为什么不用 paramiko 自带的 load_host_keys()/load_system_host_keys()：
+      ① 它们用系统区域编码打开文件，而 Windows 侧 known_hosts 常带 UTF-8 BOM，
+         直接抛 UnicodeDecodeError（公告通道会「根本发不出」）；
+      ② 非 22 端口在文件里以 [host]:port 存储，只按裸主机名匹配会全部漏掉。
+    本函数只做「解析并登记」，不改变 RejectPolicy：登记不到就拒绝连接。
+    """
+    if paramiko is None:
+        raise SystemExit("缺少 paramiko，无法建立 SSH 连接（pip install paramiko）")
+    path = os.path.expanduser("~/.ssh/known_hosts")
+    name = host if port == 22 else "[%s]:%d" % (host, port)
+    registered = 0
+    if not os.path.exists(path):
+        return 0
+    with io.open(path, encoding="utf-8-sig", errors="replace") as fh:
+        for raw in fh:
+            parts = raw.split()
+            if len(parts) < 3 or parts[0].startswith("#"):
+                continue
+            names = parts[0].split(",")
+            if name not in names and host not in names:
+                continue
+            key_type, blob = parts[1], parts[2]
+            klass = _KEY_TYPES.get(key_type)
+            if klass is None:
+                continue
+            try:
+                client.get_host_keys().add(name, key_type, klass(data=base64.b64decode(blob)))
+                registered += 1
+            except Exception:  # noqa: BLE001 —— 单条坏行不应拖垮整份文件
+                continue
+    return registered
+
+
+def connect(target):
+    """SSH 连接目标机。主机密钥严格校验，公钥优先、口令兜底。"""
+    if paramiko is None:
+        raise SystemExit("缺少 paramiko，无法建立 SSH 连接（pip install paramiko）")
+    if target not in TARGETS:
+        raise SystemExit("未知目标机: %s（可选 %s）" % (target, " / ".join(TARGETS)))
+    cfg_key = TARGETS[target][0]
+    try:
+        with io.open(CFG_PATH, encoding="utf-8") as fh:
+            cfg = json.load(fh)["servers"][cfg_key]["ssh"]
+    except (OSError, ValueError, KeyError) as exc:
+        raise SystemExit("无法读取 %s 中的 servers.%s.ssh：%s（凭据不入库，按规则0.29 只在目标机取用）"
+                         % (os.path.basename(CFG_PATH), cfg_key, exc))
+
+    host, port = cfg["host"], int(cfg["port"])
+    client = paramiko.SSHClient()
+    hk_name = host if port == 22 else "[%s]:%d" % (host, port)
+
+    if add_known_host_keys(client, host, port) == 0:
+        try:
+            client.load_system_host_keys()
+        except Exception:  # noqa: BLE001
+            pass
+    if client.get_host_keys().lookup(hk_name) is None:
+        raise SystemExit(
+            "[拒绝] %s 不在 known_hosts，出于防中间人考虑不做自动接受。\n"
+            "        首次使用请先核对指纹并登记，例如：\n"
+            "          ssh-keyscan -p %d %s >> ~/.ssh/known_hosts\n"
+            "        （登记后本脚本按 RejectPolicy 严格校验主机密钥）" % (hk_name, port, host))
+    client.set_missing_host_key_policy(paramiko.RejectPolicy())
+
+    attempts = []
+    key_file = os.path.expanduser("~/.ssh/id_ed25519")
+    if os.path.exists(key_file):
+        attempts.append({"key_filename": key_file})
+    if cfg.get("password"):
+        attempts.append({"password": cfg["password"]})
+    last = None
+    for kwargs in attempts:
+        try:
+            client.connect(host, port=port, username=cfg["user"], timeout=15,
+                           banner_timeout=20, auth_timeout=15,
+                           allow_agent=False, look_for_keys=False, **kwargs)
+            return client
+        except Exception as exc:  # noqa: BLE001
+            last = exc
+            sys.stderr.write("连接尝试失败(%s): %s\n"
+                             % ("公钥" if "key_filename" in kwargs else "口令", exc))
+    raise SystemExit("SSH 连接失败: %s" % last)
+
+
+# ---------------------------------------------------------------------------
+# 远端执行：上传 helper → timeout 包裹执行 → 立即删除（规则0.15）
+# ---------------------------------------------------------------------------
+
+def exec_helper(cli, mc_dir, mode, message="", needle=""):
+    """以单参数 base64(JSON) 调远端 helper，返回其最后输出文本。
+
+    进入 shell 命令的每个插值都先过字符白名单；这是「注入面为零」的可校验证据。
+    """
+    blob = base64.b64encode(json.dumps({
+        "mc_dir": mc_dir, "mode": mode, "message": message, "needle": needle,
+    }).encode("utf-8")).decode("ascii")
+
+    remote_name = "_announce_%s.py" % secrets.token_hex(8)
+    remote_path = "/tmp/" + remote_name
+
+    if not re.fullmatch(r"[A-Za-z0-9_.]+", remote_name):
+        raise SystemExit("内部错误：临时文件名含非白名单字符")
+    if not re.fullmatch(r"[A-Za-z0-9+/=]*", blob):
+        raise SystemExit("内部错误：参数编码含非白名单字符")
+    if not re.fullmatch(r"[A-Za-z0-9_/.-]+", mc_dir):
+        raise SystemExit("内部错误：服务端目录含非白名单字符（来源应为 TARGETS 常量）")
+
+    sftp = cli.open_sftp()
+    try:
+        with sftp.open(remote_path, "w") as fh:
+            fh.write(REMOTE_HELPER)
+    finally:
+        sftp.close()
+
+    cmd = ("cd /tmp && timeout 45 python3 %s %s 2>&1; rc=$?; rm -f %s; exit $rc"
+           % (remote_name, blob, remote_path))
+    _stdin, stdout, _stderr = cli.exec_command(cmd, timeout=70)
+    return stdout.read().decode("utf-8", "replace").strip()
+
+
+# ---------------------------------------------------------------------------
+# 文案构建与 CLI
+# ---------------------------------------------------------------------------
+
+def build_message(kind, stage, text, note=""):
+    """按公告类型返回 (含色码文案, 日志回读 needle)。类型决定配色，必填。"""
+    if kind == "maintenance":
+        if stage not in MAINT_STAGES:
+            raise SystemExit("维护公告必须指定 --stage，可选: %s" % " / ".join(MAINT_STAGES))
+        return maintenance_payload(stage, note)
+    if kind == "recharge":
+        if not text:
+            raise SystemExit("充值公告必须提供 --text")
+        return recharge_payload(text)
+    if kind == "punish":
+        if not text:
+            raise SystemExit("处罚公告必须提供 --text")
+        return punish_payload(text)
+    raise SystemExit("未知公告类型: %r（仅支持 maintenance / recharge / punish）" % kind)
+
+
+def parse_args(argv):
+    """解析参数；未知参数/多余参数立即报错（拼错 --dry-run 不允许被静默忽略）。"""
+    opts = {"target": "phy", "kind": None, "stage": None,
+            "text": "", "note": "", "selftest": False, "dry_run": False}
+    rest = list(argv)
+    value_opts = {"--target": "target", "--stage": "stage", "--text": "text", "--note": "note"}
+    while rest:
+        arg = rest.pop(0)
+        if arg in value_opts:
+            if not rest:
+                raise SystemExit("%s 缺少取值" % arg)
+            opts[value_opts[arg]] = rest.pop(0)
+        elif arg == "--selftest":
+            opts["selftest"] = True
+        elif arg == "--dry-run":
+            opts["dry_run"] = True
+        elif arg.startswith("-"):
+            raise SystemExit("未知参数: %s" % arg)
+        elif opts["kind"] is None:
+            opts["kind"] = arg
+        else:
+            raise SystemExit("多余参数: %s" % arg)
+    return opts
+
+
+def main(argv):
+    opts = parse_args(argv)
+    target = opts["target"]
+    if target not in TARGETS:
+        raise SystemExit("未知目标机: %s（可选 %s）" % (target, " / ".join(TARGETS)))
+    mc_dir = TARGETS[target][1]
+
+    if not opts["selftest"] and opts["kind"] is None:
+        raise SystemExit("必须指定公告类型（maintenance / recharge / punish）"
+                         "——类型决定配色，不可省略")
+
+    if opts["selftest"]:
+        message, needle = "", ""
+        print("== 链路自检（不广播）: target=%s ==" % target)
+    else:
+        message, needle = build_message(opts["kind"], opts["stage"], opts["text"], opts["note"])
+        print("== 公告发送: target=%s type=%s%s =="
+              % (target, opts["kind"], (" stage=" + opts["stage"]) if opts["stage"] else ""))
+        if opts["note"]:
+            print("说明(note): %s" % opts["note"])
+        print("文案(含色码): %s" % message)
+        print("文案(渲染后): %s" % strip_codes(message))
+        if opts["dry_run"]:
+            print("\n[dry-run] 未实际发送。")
+            return 0
+
+    cli = connect(target)
+    try:
+        raw = exec_helper(cli, mc_dir, "selftest" if opts["selftest"] else "send", message, needle)
+    finally:
+        cli.close()
+
+    line = raw.splitlines()[-1] if raw else ""
+    try:
+        result = json.loads(line)
+    except ValueError:
+        print("!! 远端返回无法解析（可能超时，或残留进程；按规则0.15 请核查 /tmp）:\n%s"
+              % raw[:600])
+        return 9
+
+    if result.get("ok"):
+        if opts["selftest"]:
+            print("链路 OK —— 认证通过，list 返回: %s" % result.get("response"))
+        else:
+            print("发送 OK —— 已回读日志确认落地")
+            print("日志行: %s" % result.get("detail"))
+        return 0
+
+    print("!! 失败 stage=%s error=%s"
+          % (result.get("stage"), result.get("error") or result.get("detail")))
+    if result.get("stage") == "send" and result.get("response"):
+        print("   （服务器有响应但日志未匹配，请人工核对 latest.log）")
+    return 1
+
+
+if __name__ == "__main__":
+    sys.exit(main(sys.argv[1:]))
--- a/announce_helper.py
+++ b/announce_helper.py
@@ -1,6 +1,311 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce_helper.py."""
+"""目标机侧 RCON 发包器 —— 全项目唯一 RCON 实现（规则0.25 的载体）。
+
+为什么必须是唯一实现
+  历史上 11 个脚本各写各的内联 RCON 客户端：
+    - 早期版本假设一次 recv 能收全响应，且完全不校验认证结果，失败时静默返回空，
+      调用方照样打印「已发出」——命令实际没执行（2026-09-11 整箱重启公告未送达）；
+    - 后来补丁式共享库零引用，等于死代码。
+  本文件把这些坑一次性固化修掉，并在下方「五条硬保证」逐条给出对应实现位置。
+  任何新脚本需要使用 RCON，都只能 import 本模块 / 上传本文件执行，禁止再内联客户端。
+
+两种使用方式（同一份代码，禁止复制出第二份）
+  1) 脚本模式：由 announce.py 上传到目标机 /tmp 后执行
+         python3 announce_helper.py <base64(JSON)>
+     入参 JSON: {"mc_dir": "...", "mode": "selftest|send", "message": "...", "needle": "..."}
+     最后一行输出 JSON 结果；退出码见文件末尾。
+  2) 模块模式：常驻目标机 /opt/mcserver/，needrestart 重启拦截器导入后调用
+         import announce_helper; announce_helper.send_say(mc_dir, message, needle)
+
+五条硬保证
+  1. 认证必须校验        —— 响应 id/type 不符即抛 Fail，绝不静默通过；
+  2. 长度前缀循环收满    —— 先读 4 字节长度，再循环 recv 到 n 字节，不假设一次收全；
+  3. 凭据只在目标机取用  —— 读本机 server.properties 并还原 Java 属性转义；
+                            口令不落盘、不回显、不出机、不进 argv（ps 看不到）；
+  4. 全链路超时          —— socket 超时 SOCK_T 秒；日志回读重试有界；
+  5. 发送后回读日志验证  —— 确认广播行真的出现在服务端日志里（规则0.20#4），
+                            日志 appender 是异步的，故必须带重试。
+"""
+from __future__ import annotations
+
+import base64
+import json
+import socket
+import struct
 import sys
-print("TODO")
-sys.exit(2)
+import time
+
+# ---- 可调常量（改这里，不要散落魔法数） -----------------------------------
+SOCK_T = 12            # 单次 socket 操作超时（秒）
+MAX_PACKET = 1 << 20   # 单包上限 1 MiB，超过视为协议异常/对端错乱
+LOG_TAIL_LINES = 300   # 只回读日志末尾这么多行
+VERIFY_TRIES = 7       # 日志回读重试次数（7 × 0.4s ≈ 2.8s）
+VERIFY_SLEEP = 0.4     # 每次重试间隔（秒）
+DEFAULT_RCON_PORT = 25575
+
+
+class Fail(Exception):
+    """RCON 协议层失败（认证失败、包长度异常、连接提前关闭等）。"""
+
+
+# ---------------------------------------------------------------------------
+# Java .properties 解析
+# ---------------------------------------------------------------------------
+
+def java_unescape(text: str) -> str:
+    r"""还原 Java .properties 的转义序列。
+
+    支持 \\: \\= \\# \\! \\\\ 以及 \\uXXXX。server.properties 由 Java 写出，
+    口令里若含冒号/等号会被写成 `\:` / `\=`；不还原就会拿错口令，
+    表现为「认证失败」而不是「口令错误」，极难排查。
+    """
+    out = []
+    i = 0
+    n = len(text)
+    while i < n:
+        ch = text[i]
+        if ch == "\\" and i + 1 < n:
+            nxt = text[i + 1]
+            if nxt == "u" and i + 5 < n:
+                try:
+                    out.append(chr(int(text[i + 2:i + 6], 16)))
+                    i += 6
+                    continue
+                except ValueError:
+                    pass                      # 非法的 \uXXXX 按原样保留
+            if nxt in "\\:=#!":
+                out.append(nxt)
+                i += 2
+                continue
+        out.append(ch)
+        i += 1
+    return "".join(out)
+
+
+def read_cred(mc_dir: str) -> tuple[str | None, int]:
+    """从本机 server.properties 读取 (rcon 口令, 端口)。
+
+    口令只在内存中持有，绝不写盘/打印/外传。
+    文件不存在或不可读时返回 (None, 默认端口)，由调用方转成 cred 失败，
+    而不是把异常抛到协议层去伪装成 RCON 故障。
+    """
+    pw = None
+    port = DEFAULT_RCON_PORT
+    path = mc_dir + "/server.properties"
+    try:
+        fh = open(path, encoding="utf-8", errors="replace")
+    except OSError:
+        return None, port
+    with fh:
+        for raw in fh:
+            line = raw.strip()
+            if not line or line.startswith("#") or line.startswith("!"):
+                continue
+            if line.startswith("rcon.password="):
+                pw = java_unescape(line[len("rcon.password="):])
+            elif line.startswith("rcon.port="):
+                try:
+                    port = int(line[len("rcon.port="):].strip())
+                except ValueError:
+                    port = DEFAULT_RCON_PORT
+    return pw, port
+
+
+# ---------------------------------------------------------------------------
+# 包编码/解码（拆成纯函数，便于本机单测；线上行为与内联版一致）
+# ---------------------------------------------------------------------------
+
+def encode_packet(req_id: int, ptype: int, payload: str | bytes) -> bytes:
+    """按 RCON 线格式编码：| int32 length | int32 id | int32 type | payload | 0x00 0x00 |"""
+    if isinstance(payload, str):
+        payload = payload.encode("utf-8")
+    body = struct.pack("<ii", req_id, ptype) + payload + b"\x00\x00"
+    return struct.pack("<i", len(body)) + body
+
+
+def decode_packet_header(body: bytes) -> tuple[int, int, bytes]:
+    """解析去掉长度前缀后的包体，返回 (id, type, payload)。
+
+    body 长度必须 ≥ 10（8 字节头 + 2 字节终止符）。调用方负责长度合法性。
+    """
+    rid, typ = struct.unpack("<ii", body[:8])
+    return rid, typ, body[8:-2]
+
+
+def _recv_exact(sock: socket.socket, n: int) -> bytes:
+    """循环收满 n 字节；对端提前关闭即 Fail（绝不能把半包当成功）。"""
+    buf = b""
+    while len(buf) < n:
+        chunk = sock.recv(n - len(buf))
+        if not chunk:
+            raise Fail("连接在读包过程中被关闭（已收 %d/%d 字节）" % (len(buf), n))
+        buf += chunk
+    return buf
+
+
+def _recv_one(sock: socket.socket) -> tuple[int, int, bytes]:
+    """读一个完整 RCON 包：先 4 字节长度，再按长度循环收满。"""
+    raw_len = _recv_exact(sock, 4)
+    length = struct.unpack("<i", raw_len)[0]
+    if length < 10 or length > MAX_PACKET:
+        raise Fail("包长度异常: %d" % length)
+    body = _recv_exact(sock, length)
+    return decode_packet_header(body)
+
+
+# ---------------------------------------------------------------------------
+# RCON 主流程
+# ---------------------------------------------------------------------------
+
+def rcon(port: int, password: str | None, command: str, req_id: int = 2) -> str:
+    """执行一条 RCON 命令并返回响应文本；任何认证/协议异常都抛 Fail。
+
+    只连 127.0.0.1：凭据只允许在本机使用，不做远程 RCON。
+    """
+    if not password:
+        raise Fail("server.properties 无 rcon.password")
+    sock = socket.create_connection(("127.0.0.1", port), timeout=SOCK_T)
+    sock.settimeout(SOCK_T)
+    try:
+        # 1) 认证（type=3）；响应必须 id 匹配且 type=2，否则一律失败
+        sock.sendall(encode_packet(1, 3, password))
+        rid, typ, _ = _recv_one(sock)
+        if rid == -1 or typ != 2:
+            raise Fail("RCON 认证失败(id=%s type=%s)" % (rid, typ))
+
+        # 2) 发命令（type=2），校验响应 id 与 type
+        sock.sendall(encode_packet(req_id, 2, command))
+        rid2, typ2, payload = _recv_one(sock)
+        if rid2 != req_id:
+            raise Fail("响应请求id不符(期望%s 实收%s)" % (req_id, rid2))
+        if typ2 != 0:
+            raise Fail("响应包类型异常(期望 0 实收 %s)" % typ2)
+        return payload.decode("utf-8", "replace")
+    finally:
+        try:
+            sock.close()
+        except OSError:
+            pass
+
+
+def strip_colors(text: str) -> str:
+    """去掉 §x 颜色码（日志里 Paper 会保留原始色码，匹配前必须剥离）。"""
+    out = []
+    i = 0
+    while i < len(text):
+        if text[i] == "\u00a7" and i + 1 < len(text):
+            i += 2
+            continue
+        out.append(text[i])
+        i += 1
+    return "".join(out)
+
+
+def verify_in_log(mc_dir: str, needle: str) -> tuple[bool | None, str]:
+    """回读服务端日志，确认刚发出的公告行确实落地（规则0.20#4）。
+
+    返回 (是否找到, 说明)。needle 为空时返回 (None, "no-needle")，表示
+    调用方不要求回读验证（例如只需链路自检）。
+    必须带重试：Paper 日志走异步 appender，`say` 返回响应时日志行可能尚未落盘，
+    单次读取会把成功误判成失败。
+    """
+    if not needle:
+        return None, "no-needle"
+    path = mc_dir + "/logs/latest.log"
+    last_err = None
+    for _attempt in range(1, VERIFY_TRIES + 1):
+        try:
+            with open(path, encoding="utf-8", errors="replace") as fh:
+                lines = fh.readlines()[-LOG_TAIL_LINES:]
+        except OSError as exc:
+            last_err = "log-unreadable:%s" % exc
+            time.sleep(VERIFY_SLEEP)
+            continue
+        for line in reversed(lines):
+            if needle in strip_colors(line):
+                return True, line.strip()[:160]
+        time.sleep(VERIFY_SLEEP)
+    return False, (last_err or
+                   "needle-not-found-in-last-%d-lines(after %d tries)" % (LOG_TAIL_LINES, VERIFY_TRIES))
+
+
+# ---------------------------------------------------------------------------
+# 业务入口（两种使用方式共用）
+# ---------------------------------------------------------------------------
+
+def selftest(mc_dir: str) -> dict:
+    """只认证 + 跑一条 list 查询，不广播。"""
+    pw, port = read_cred(mc_dir)
+    if not pw:
+        return {"ok": False, "stage": "cred", "error": "server.properties 无 rcon.password"}
+    try:
+        out = rcon(port, pw, "list")
+    except Fail as exc:
+        return {"ok": False, "stage": "rcon", "error": str(exc)}
+    return {"ok": True, "stage": "selftest", "response": out.strip()}
+
+
+def send_say(mc_dir: str, message: str, needle: str) -> dict:
+    """广播一条 say 并回读日志验证。返回结果字典（不抛业务异常）。"""
+    pw, port = read_cred(mc_dir)
+    if not pw:
+        return {"ok": False, "stage": "cred", "error": "server.properties 无 rcon.password"}
+    try:
+        resp = rcon(port, pw, "say " + message)
+    except Fail as exc:
+        return {"ok": False, "stage": "rcon", "error": str(exc)}
+    verified, detail = verify_in_log(mc_dir, needle)
+    return {
+        "ok": bool(verified),
+        "stage": "send",
+        "response": resp.strip(),
+        "delivery_verified": verified,
+        "detail": detail,
+    }
+
+
+def main(argv: list[str]) -> int:
+    """脚本模式入口：argv[1] = base64(JSON)。返回退出码（见文件末尾约定）。"""
+    if len(argv) < 2:
+        print(json.dumps({"ok": False, "stage": "args", "error": "缺少 base64(JSON) 参数"},
+                         ensure_ascii=False))
+        return 2
+    try:
+        cfg = json.loads(base64.b64decode(argv[1]).decode("utf-8"))
+        mc_dir = cfg["mc_dir"]
+        mode = cfg["mode"]
+    except Exception as exc:  # noqa: BLE001 —— 入参坏掉属于调用方错误，统一报 args
+        print(json.dumps({"ok": False, "stage": "args", "error": str(exc)}, ensure_ascii=False))
+        return 2
+
+    message = cfg.get("message", "")
+    needle = cfg.get("needle", "")
+
+    try:
+        if mode == "selftest":
+            res = selftest(mc_dir)
+            print(json.dumps(res, ensure_ascii=False))
+            return 0 if res.get("ok") else (2 if res.get("stage") == "cred" else 4)
+
+        if mode != "send":
+            print(json.dumps({"ok": False, "stage": "args",
+                              "error": "未知 mode: %r（selftest|send）" % mode}, ensure_ascii=False))
+            return 2
+
+        res = send_say(mc_dir, message, needle)
+        print(json.dumps(res, ensure_ascii=False))
+        if res.get("stage") == "cred":
+            return 2
+        return 0 if res.get("ok") else 3
+    except Fail as exc:
+        print(json.dumps({"ok": False, "stage": "rcon", "error": str(exc)}, ensure_ascii=False))
+        return 4
+    except Exception as exc:  # noqa: BLE001 —— 最后一道：绝不返回带 traceback 的半截输出
+        print(json.dumps({"ok": False, "stage": "unknown",
+                          "error": "%s: %s" % (type(exc).__name__, exc)}, ensure_ascii=False))
+        return 5
+
+
+if __name__ == "__main__":
+    # 退出码：0=成功 / 2=凭据或参数 / 3=未落地 / 4=RCON / 5=未知
+    sys.exit(main(sys.argv))
--- a/announce_stages.py
+++ b/announce_stages.py
@@ -1,6 +1,130 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce_stages.py."""
-import sys
-print("TODO")
-sys.exit(2)
+"""公告文案与配色 —— 全项目唯一实源（复制即漂移，规则0.24）。
+
+本模块刻意不依赖任何网络/文件/环境：它只产出「字符串」，因此可以被三方安全复用：
+  1) announce.py            —— 本机侧公告通道（人工/脚本触发，规则0.25 唯一入口）；
+  2) announce_helper.py     —— 目标机侧发包器（announce.py 上传到 /tmp 执行）；
+  3) needrestart 重启拦截器 —— 目标机 /etc/needrestart/restart.d/mcserver.service
+                              以模块方式导入，用于「系统安全更新自动重启前先播报」。
+
+因此：任何公告模板、颜色码、阶段文案、needle 派生规则都只允许写在这里。
+消费方只允许 import，禁止在别处再抄一份字符串——两份文案必然在第一次改字时分叉。
+
+配色（AGENTS.md 规则0.24）
+  充值/赞助类 → 整条金色 §6
+  重启维护类   → 整条红色 §c
+  处罚类       → 黄标签 §e§l + 白正文 §f（「其他类型沿用原有样式」，不得套用上面两色）
+
+类型是必填参数（见 announce.py），所以「串色」在接口层就不可能发生。
+"""
+
+from __future__ import annotations
+
+# ---------------------------------------------------------------------------
+# 颜色码（Minecraft 传统 § 转义；一律用 \u00a7 写出，避免源码编码之争）
+# ---------------------------------------------------------------------------
+RED = "\u00a7c"       # §c 红色 —— 维护/重启类整条
+GOLD = "\u00a76"      # §6 金色 —— 充值/赞助类整条
+BOLD = "\u00a7l"      # §l 加粗（不是颜色，可与任意颜色叠加）
+YELLOW = "\u00a7e"    # §e 黄色 —— 处罚类标签色
+WHITE = "\u00a7f"     # §f 白色 —— 处罚类正文色
+
+# ---------------------------------------------------------------------------
+# 维护公告三段式：stage -> 正文（不含任何颜色码）
+# 依次在 T-2min / T-1min / T-10s 发出，间隔见 STAGE_GAPS。
+# ---------------------------------------------------------------------------
+MAINT_STAGES = {
+    "2min": "服务器将于 2 分钟后进行版本更新维护，届时会短暂重启；请提前回城/下线，避免损失。谢谢配合！",
+    "1min": "还有 1 分钟开始维护，请做好准备。",
+    "10s": "维护开始，服务器即将重启（约 1~2 分钟），马上回来！",
+}
+
+# 发完该段后等待的秒数：2min → 60s → 1min → 50s → 10s → 10s → 重启
+STAGE_GAPS = {
+    "2min": 60,
+    "1min": 50,
+    "10s": 10,
+}
+
+
+def strip_codes(text: str) -> str:
+    """去掉 Minecraft 的 §x 两字符颜色码，得到玩家实际看到的文字。
+
+    仅供本机侧渲染/回读校验使用；目标机侧的 announce_helper 保留同语义的
+    独立小函数（它要能脱离本模块单独部署）。
+    """
+    out = []
+    i = 0
+    while i < len(text):
+        if text[i] == "\u00a7" and i + 1 < len(text):
+            i += 2
+            continue
+        out.append(text[i])
+        i += 1
+    return "".join(out)
+
+
+def _require_stage(stage: str) -> str:
+    if stage not in MAINT_STAGES:
+        raise KeyError(
+            "未知维护阶段: %r（可选 %s）" % (stage, " / ".join(sorted(MAINT_STAGES)))
+        )
+    return MAINT_STAGES[stage]
+
+
+def maintenance_message(stage: str, note: str | None = None) -> str:
+    """组装维护公告（整条红色 + 前缀加粗）。
+
+    note 是本次维护的一句话说明（例如「修复已知bug」）。实现刻意选择
+    「在模板的『版本更新维护』处插入括号说明」而不是改写模板：
+      - 不传 note 时，输出与旧版逐字节相同（可做二进制回归对照）；
+      - 只影响含该字样的 T-2min 段，T-1min / T-10s 保持原样，
+        避免同一句说明在三段里重复刷屏。
+    """
+    text = _require_stage(stage)
+    if note:
+        text = text.replace("版本更新维护", "版本更新维护（" + str(note) + "）", 1)
+    return RED + BOLD + "[维护公告] " + RED + text
+
+
+def recharge_message(text: str) -> str:
+    """充值/赞助公告（整条金色）。text 由调用方保证非空。"""
+    return GOLD + BOLD + "[赞助] " + GOLD + text
+
+
+def punish_message(text: str) -> str:
+    """处罚公告（黄标签加粗 + 白正文）。
+
+    规则0.24 只固定了充值=金、维护=红两类，并明确其他类型不得套用这两色、
+    须沿用本服原有样式；本类沿用历史上的「§e§l[封禁公告] §f正文」。
+    """
+    return YELLOW + BOLD + "[封禁公告] " + WHITE + text
+
+
+def maintenance_payload(stage: str, note: str | None = None) -> tuple[str, str]:
+    """返回 (含色码文案, 日志回读 needle)。
+
+    needle 必须由**实际发出的文案**派生：带 note 时若仍取 MAINT_STAGES 原文，
+    日志回读会永远匹配不上（发送方会把「成功」误报成失败）。
+    取去色码后的前 20 个字符，足以在 latest.log 的 say 行里唯一命中。
+    """
+    msg = maintenance_message(stage, note)
+    return msg, strip_codes(msg)[:20]
+
+
+def recharge_payload(text: str) -> tuple[str, str]:
+    """返回 (含色码文案, 日志回读 needle)。"""
+    return recharge_message(text), "[赞助] " + text[:20]
+
+
+def punish_payload(text: str) -> tuple[str, str]:
+    """返回 (含色码文案, 日志回读 needle)。"""
+    return punish_message(text), "[封禁公告] " + text[:20]
+
+
+__all__ = [
+    "RED", "GOLD", "BOLD", "YELLOW", "WHITE",
+    "MAINT_STAGES", "STAGE_GAPS", "strip_codes",
+    "maintenance_message", "recharge_message", "punish_message",
+    "maintenance_payload", "recharge_payload", "punish_payload",
+]
--- a/taletown-brief.py
+++ b/taletown-brief.py
@@ -1,6 +1,249 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement taletown-brief.py."""
+"""童话镇 · 会话简报（只读）。
+
+新会话开工前跑一次，把「必须先知道的状态」压缩成一页：
+仓库状态 / 当前批次 / 最近变更 / 高优先级待办 / 索引新鲜度（可选写锁）。
+
+纯本地只读：不联网、不写文件、不取锁、不碰服务器。
+所有提取器都接受 root 参数（默认脚本所在目录），便于在临时目录做单测。
+
+用法:
+    python taletown-brief.py               # 本地简报（秒级）
+    python taletown-brief.py --with-lock   # 附带写锁状态（直读锁文件，约 1-3 秒）
+"""
+from __future__ import annotations
+
+import json
+import re
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+from datetime import datetime, timedelta
+from pathlib import Path
+
+ROOT = Path(__file__).resolve().parent
+CLIP = 118
+SH_TIMEOUT = 20
+
+
+def clip(text: str, limit: int = CLIP) -> str:
+    """压成单行并截断到 limit 字符（含省略号）。"""
+    text = " ".join(text.split())
+    return text if len(text) <= limit else text[: limit - 1] + "…"
+
+
+def read(path: Path) -> str:
+    """读文本；缺失/不可读一律返回空串（简报不能因缺文件而崩）。"""
+    try:
+        return path.read_text(encoding="utf-8", errors="replace")
+    except OSError:
+        return ""
+
+
+def sh(args: list[str], timeout: int = SH_TIMEOUT, root: Path = ROOT) -> str:
+    """跑一条只读子进程并返回 stdout；任何失败都返回空串。"""
+    try:
+        result = subprocess.run(
+            args, cwd=str(root), capture_output=True, text=True,
+            encoding="utf-8", errors="replace", timeout=timeout,
+        )
+        return result.stdout.strip()
+    except (OSError, subprocess.SubprocessError):
+        return ""
+
+
+# ---------------------------------------------------------------------------
+# 提取器（每个都只读一个文件/一条命令，便于单独验证）
+# ---------------------------------------------------------------------------
+
+def repo_state(root: Path = ROOT) -> tuple[str, str, str]:
+    """(当前分支, 未提交改动文件数, HEAD 一行摘要)。"""
+    branch = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"], root=root) or "?"
+    dirty = sh(["git", "status", "--porcelain"], root=root)
+    head = sh(["git", "log", "-1", "--format=%h %s"], root=root)
+    return branch, str(len(dirty.splitlines())) if dirty else "0", clip(head, 80)
+
+
+def batches(n: int = 3, root: Path = ROOT) -> list[str]:
+    """BATCH_BOARD.md「当前批次」段下的 ### 条目，取前 n 条。
+
+    该文件按时间倒序维护，顶部最新；这里不排序，保持文件顺序即最新优先。
+    """
+    out: list[str] = []
+    inside = False
+    for line in read(root / "BATCH_BOARD.md").splitlines():
+        if line.startswith("## "):
+            inside = "当前批次" in line
+            continue
+        if inside and line.startswith("### "):
+            out.append(clip(line[4:]))
+    return out[:n]
+
+
+def recent_changes(n: int = 3, root: Path = ROOT) -> list[str]:
+    """CHANGELOG.md 顶部的 ## 条目（文件本身按时间倒序）。"""
+    return [clip(line[3:]) for line in read(root / "CHANGELOG.md").splitlines()
+            if line.startswith("## ")][:n]
+
+
+def todos(n: int = 5, root: Path = ROOT) -> list[str]:
+    """TODO.md「当前任务（优先级：高）」段内的未勾选项。"""
+    out: list[str] = []
+    inside = False
+    for line in read(root / "TODO.md").splitlines():
+        if line.startswith("## "):
+            inside = "优先级：高" in line
+            continue
+        stripped = line.lstrip()
+        if inside and stripped.startswith("- [ ]"):
+            out.append(clip(stripped[5:].strip()))
+    return out[:n]
+
+
+def index_note(root: Path = ROOT) -> str:
+    """sigmap 上下文元数据（.context/usage.json）的一行摘要。"""
+    raw = read(root / ".context" / "usage.json")
+    if not raw:
+        return "sigmap 未生成过上下文（`.context/` 不存在）"
+    try:
+        data = json.loads(raw)
+    except json.JSONDecodeError:
+        return "sigmap 上下文元数据不可解析"
+    if not data:
+        return "sigmap 上下文元数据为空"
+    return ("sigmap 上次生成 %s（累计 %s 次，首次 %s）"
+            % (data.get("lastRunDate", "?"), data.get("totalRuns", "?"),
+               data.get("firstRunDate", "?")))
+
+
+# 写锁目标与展示名（与 write-lock.ps1 的 -Target 取值一致）
+LOCK_TARGETS = (
+    ("new", "新服 new"),
+    ("phy", "物理机 phy 43.226.129.88"),
+    ("hk2", "新香港机 hk2 191.40.37.52"),
+    ("old", "老服 old（已退役）"),
+)
+
+
+def parse_iso(ts: str) -> datetime | None:
+    """解析 ISO 时间；PowerShell "o" 格式有 7 位小数秒，Python 只吃到微秒。"""
+    try:
+        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", ts))
+    except ValueError:
+        return None
+
+
+def lock_state(root: Path = ROOT) -> list[str]:
+    """直读 .write.lock.<target>，与 write-lock.ps1 共用同一份数据。
+
+    不启动 PowerShell：简报要快；锁文件的 schema 由 write-lock.ps1 固定。
+    """
+    now = datetime.now().astimezone()
+    out: list[str] = []
+    for target, label in LOCK_TARGETS:
+        lock = root / (".write.lock." + target)
+        if not lock.exists():
+            out.append("[%s] FREE" % label)
+            continue
+        try:
+            data = json.loads(lock.read_text(encoding="utf-8-sig"))
+        except (OSError, json.JSONDecodeError):
+            out.append("[%s] ⚠️ 锁文件在但不可解析 —— 以 `write-lock.ps1 status` 为准" % label)
+            continue
+        holder = data.get("session", "?")
+        try:
+            ttl = int(data.get("timeout_minutes", 30))
+        except (TypeError, ValueError):
+            ttl = 30
+        acquired = parse_iso(str(data.get("acquired_at", "")))
+        if acquired is not None and acquired.tzinfo is None:
+            acquired = acquired.astimezone()      # 无偏移的时间按本机时区解释
+        if acquired is None:
+            out.append("[%s] HELD by %s（acquired_at 不可解析，以脚本为准）" % (label, holder))
+            continue
+        left = (acquired + timedelta(minutes=ttl) - now).total_seconds()
+        if left <= 0:
+            out.append("[%s] EXPIRED — %s 已超 %s 分钟，可 acquire 或 force-release"
+                       % (label, holder, ttl))
+        else:
+            out.append("[%s] 🔴 HELD by %s — 剩余 %d 分钟"
+                       % (label, holder, int(left // 60)))
+    return out
+
+
+# ---------------------------------------------------------------------------
+# 渲染
+# ---------------------------------------------------------------------------
+
+def build_brief(want_lock: bool = False, root: Path = ROOT) -> list[str]:
+    """组装整页简报的行列表（纯函数，便于快照/断言）。"""
+    lines: list[str] = []
+    now = datetime.now().strftime("%Y-%m-%d %H:%M")
+    lines.append("# 童话镇 · 会话简报 — %s" % now)
+    lines.append("")
+
+    branch, dirty, head = repo_state(root)
+    lines.append("## 仓库")
+    lines.append("分支 `%s` · 未提交改动 **%s** 项 · HEAD `%s`" % (branch, dirty, head))
+    lines.append("")
+
+    lines.append("## 当前批次（BATCH_BOARD · 倒序，顶部最新）")
+    items = batches(3, root)
+    if items:
+        lines.extend("%d. %s" % (i, item) for i, item in enumerate(items, 1))
+    else:
+        lines.append("（未读到批次条目）")
+    lines.append("")
+
+    lines.append("## 最近变更（CHANGELOG 顶部）")
+    changes = recent_changes(3, root)
+    if changes:
+        lines.extend("- %s" % item for item in changes)
+    else:
+        lines.append("（未读到 CHANGELOG 条目）")
+    lines.append("")
+
+    lines.append("## 高优先级待办（TODO）")
+    pending = todos(5, root)
+    if pending:
+        lines.extend("- %s" % item for item in pending)
+    else:
+        lines.append("（未读到高优先级待办）")
+    lines.append("")
+
+    lines.append("## 索引")
+    lines.append("- %s" % index_note(root))
+    lines.append("")
+
+    if want_lock:
+        lines.append("## 写锁（规则0.14 · 直读锁文件）")
+        lines.append("```")
+        lines.extend(lock_state(root))
+        lines.append("```")
+        lines.append("")
+
+    lines.append("## 开工前必读（AGENTS.md 强制清单）")
+    lines.append("- 规则0.5 → `PLUGIN_COMMAND_REGISTRY.md` **全文**（未读完禁止任何写操作）")
+    lines.append("- 规则0.22 → `SERVER_ARCHITECTURE_新服.md` + `INSTANCE_ALLOCATION_PLAN_*.md`"
+                 " + `instance_registry.json`")
+    lines.append("- 规则0.17/0.14 → 服务器变更先归批 `BATCH_BOARD.md`，"
+                 "再取写锁 `write-lock.ps1 acquire -Target phy|new`")
+    lines.append("- 规则0.6 → **禁 `/reload`**，一律 `systemctl restart mcserver`")
+    return lines
+
+
+def main(argv: list[str]) -> int:
+    unknown = [a for a in argv if a != "--with-lock"]
+    if unknown:
+        print("未知参数: %s（仅支持 --with-lock）" % " ".join(unknown), file=sys.stderr)
+        return 2
+    print("\n".join(build_brief("--with-lock" in argv)))
+    return 0
+
+
+if __name__ == "__main__":
+    try:
+        sys.stdout.reconfigure(encoding="utf-8")
+    except (AttributeError, ValueError):
+        pass
+    sys.exit(main(sys.argv[1:]))
--- a/issue-inbox.py
+++ b/issue-inbox.py
@@ -1,6 +1,318 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement issue-inbox.py."""
+"""issue-inbox.py —— 服务器「待处理问题」聚合器（只读展示，B-177 数据源）。
+
+设计约束（对齐可行性报告 §11.4 与服主裁定）
+ 1. 只读聚合：只跑既有只读检查器，自己不做业务判断、不修复、不写生产；
+ 2. 文件即事实源：产出 `_issue_inbox/issues.json`，网页面板只读；
+    服务器侧不装 agent、不引第三方依赖；
+ 3. 去重与静默：同一问题按 fingerprint 记 first_seen / last_seen / status / times，
+    语义参照 Alertmanager（deduplicating / grouping / silencing）；
+ 4. 检查器不可达 ≠ 没问题：任何检查器跑不起来，必须作为一条「待验」项出现在
+    清单里并抬高退出码，绝不静默吞掉（规则0.20-1 静默失败可见化）。
+
+用法：
+  python issue-inbox.py                       # 跑检查器并写出 _issue_inbox/issues.json
+  python issue-inbox.py --no-prod             # 跳过需要 SSH 的取证，并标注覆盖面缺口
+  python issue-inbox.py --upload              # 额外经 SSH 把清单上传到面板 data/issues.json
+  python issue-inbox.py --out-dir <DIR>       # 改输出目录（本地自测用，不写仓库）
+
+退出码：0=无待处理｜1=有待处理｜3=有检查器不可达（且已作为「待验」项入清单）
+"""
+from __future__ import annotations
+
+import argparse
+import datetime as dt
+import hashlib
+import io
+import json
+import os
+import re
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+DEFAULT_OUT_DIR = os.path.join(ROOT, "_issue_inbox")
+PANEL_DATA_FILE = "/opt/mc-plugin-panel/data/issues.json"
+SEV_ORDER = {"严重": 0, "中": 1, "待验": 2, "信息": 3}
+STALE_DAYS = 30
+RUN_TIMEOUT = 420
+
+
+def sha(*parts) -> str:
+    """跨运行稳定的短指纹（只用于去重，不承载安全语义）。"""
+    raw = "||".join(str(p) for p in parts).encode("utf-8")
+    return hashlib.sha256(raw).hexdigest()[:16]
+
+
+def run(cmd: list[str], timeout: int = RUN_TIMEOUT) -> tuple[int, str, str]:
+    """只读子进程执行；返回 (exitcode, stdout 尾部, stderr 尾部)。"""
+    try:
+        proc = subprocess.run(
+            cmd, cwd=ROOT, shell=False, capture_output=True, text=True,
+            timeout=timeout, encoding="utf-8", errors="replace",
+        )
+        return proc.returncode, (proc.stdout or "")[-1500:], (proc.stderr or "")[-400:]
+    except Exception as exc:  # noqa: BLE001 —— 检查器起不来本身就是一条问题
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+# ---------------------------------------------------------------------------
+# 检查器 1：TTC 声明面（产 JSON 后读回条目）
+# ---------------------------------------------------------------------------
+
+def collect_ttc(out_dir: str, no_prod: bool) -> tuple[list[dict], list[str], str | None]:
+    script = os.path.join(ROOT, "ttc-consistency.py")
+    if not os.path.isfile(script):
+        return [], [], "ttc-consistency.py 不存在（无法核对 TTC 声明面）"
+    cmd = [sys.executable, script, "--json"]
+    if no_prod:
+        cmd.append("--no-prod")
+    rc, _out, err = run(cmd)
+    tc_json = os.path.join(out_dir, "ttc-consistency.json")
+    try:
+        doc = json.load(io.open(tc_json, encoding="utf-8"))
+    except (OSError, ValueError) as exc:
+        return [], [], "ttc-consistency 无产出（rc=%s）：%s / %s" % (rc, str(exc)[:80], err[:120])
+
+    items = []
+    for entry in doc.get("issues", []):
+        if entry.get("severity") not in ("严重", "中"):
+            continue
+        summary = entry.get("summary", "")
+        items.append({
+            "sev": entry["severity"],
+            "src": "ttc-consistency",
+            "code": entry.get("id", ""),
+            "title": summary,
+            "cmd": entry.get("evidence_cmd", ""),
+            "fix": entry.get("suggested_action", ""),
+            "fp": sha("ttc", entry.get("id"), re.sub(r"\d+", "N", summary)),
+        })
+    coverage = ["TTC 声明面（命令/权限/版本/模块计数/开关键/启动 WARN）"]
+    gap = None
+    if rc == 3:
+        gap = "生产不可达：TTC 门只出了本地结论"
+    return items, coverage, gap
+
+
+# ---------------------------------------------------------------------------
+# 检查器 2/3：网页面板防漂移、架构一致性（只看退出码 + 摘关键行）
+# ---------------------------------------------------------------------------
+
+def collect_generic(name: str, script: str) -> tuple[list[dict], str | None]:
+    path = os.path.join(ROOT, script)
+    if not os.path.isfile(path):
+        return [], "%s 不存在（%s 未覆盖）" % (script, name)
+    rc, out, err = run([sys.executable, path])
+    if rc == 0:
+        return [], None
+    lines = [line.strip() for line in out.splitlines()
+             if line.strip() and not line.startswith("==")]
+    tail = " ; ".join(lines[-4:])[:600] or err[:300]
+    item = {
+        "sev": "严重" if rc >= 2 else "中",
+        "src": script,
+        "code": "exit=%s" % rc,
+        "title": "%s 判定未通过（退出码 %s）" % (name, rc),
+        "cmd": "python %s" % script,
+        "fix": "按下方摘要逐条处置后复跑至退出码 0",
+        "fp": sha(script, name),
+        "detail": tail,
+    }
+    return [item], None
+
+
+# ---------------------------------------------------------------------------
+# 去重 / 排序 / 文档组装
+# ---------------------------------------------------------------------------
+
+def load_state(path: str) -> dict:
+    if os.path.isfile(path):
+        try:
+            return json.load(io.open(path, encoding="utf-8"))
+        except (OSError, ValueError):
+            return {}
+    return {}
+
+
+def merge_state(items: list[dict], state: dict, now: str) -> tuple[list[dict], dict]:
+    """把本轮条目并入历史状态：保留 first_seen / status，累加 times。
+
+    已消失的问题不立即删除：保留 STALE_DAYS 天记录，便于回看「什么时候好的」。
+    """
+    seen = set()
+    for item in items:
+        key = item["fp"]
+        seen.add(key)
+        prev = state.get(key) or {}
+        item["first_seen"] = prev.get("first_seen") or now
+        item["last_seen"] = now
+        item["status"] = prev.get("status", "待处理")
+        item["times"] = int(prev.get("times", 0)) + 1
+        state[key] = {
+            "first_seen": item["first_seen"],
+            "last_seen": now,
+            "status": item["status"],
+            "times": item["times"],
+            "title": item["title"],
+        }
+    try:
+        cutoff = (dt.datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
+                  - dt.timedelta(days=STALE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
+    except ValueError:
+        cutoff = ""
+    if cutoff:
+        for key in [k for k in state if k not in seen]:
+            if str(state[key].get("last_seen", "")) < cutoff:
+                state.pop(key)
+    return items, state
+
+
+def sort_items(items: list[dict]) -> list[dict]:
+    """按严重度、标题原地排序（严重→中→待验→信息）。"""
+    items.sort(key=lambda item: (SEV_ORDER.get(item.get("sev"), 9), item.get("title", "")))
+    return items
+
+
+def unreachable_items(gaps: list[str]) -> list[dict]:
+    """把「检查器跑不起来」变成清单里可见的「待验」项（规则0.20-1）。"""
+    out = []
+    for msg in gaps:
+        out.append({
+            "sev": "待验",
+            "src": "issue-inbox",
+            "code": "unreachable",
+            "title": "检查器不可达：%s" % msg,
+            "cmd": "python issue-inbox.py",
+            "fix": "修复该检查器或其依赖后复跑；在此之前本项覆盖为 0，不能当作无问题",
+            "fp": sha("gap", msg),
+        })
+    return out
+
+
+def build_doc(items: list[dict], coverage: list[str], gaps: list[str], now: str,
+              notes: list[str] | None = None) -> dict:
+    open_items = [item for item in items if item.get("status") != "暂不处理"]
+    sort_items(open_items)
+    by_sev = {sev: sum(1 for item in open_items if item.get("sev") == sev)
+              for sev in ("严重", "中", "待验")}
+    return {
+        "generated_at": now,
+        "generator": "issue-inbox.py（只读聚合）",
+        "coverage": coverage,
+        "gaps": gaps,
+        "notes": notes or [],
+        "counts": {"open": len(open_items), "by_sev": by_sev},
+        "open_count": len(open_items),
+        "how_to_refresh": "python issue-inbox.py --upload",
+        "not_covered": [
+            "MC 进程内部 tick 归因（需 spark）",
+            "插件运行时异常（除 TTC 启动期）",
+            "磁盘/备份新鲜度",
+            "玩家投诉（游戏内）",
+        ],
+        "issues": open_items,
+    }
+
+
+def write_out(path: str, doc: dict) -> None:
+    os.makedirs(os.path.dirname(path), exist_ok=True)
+    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
+        fh.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
+
+
+# ---------------------------------------------------------------------------
+# 上传（显式 --upload 才走；规则0.29 复用唯一 SSH 实现）
+# ---------------------------------------------------------------------------
+
+def upload(path: str) -> None:
+    sys.path.insert(0, ROOT)
+    from announce import connect  # 唯一 SSH 实现：公钥优先、口令不进 argv
+
+    client = connect("phy")
+    try:
+        sftp = client.open_sftp()
+        try:
+            tmp = PANEL_DATA_FILE + ".b177tmp"
+            sftp.put(path, tmp)
+            try:
+                sftp.posix_rename(tmp, PANEL_DATA_FILE)   # 原子替换，面板不会读到半截
+            except Exception:  # noqa: BLE001 —— 老 SFTP 不支持 posix_rename
+                _i, out, _e = client.exec_command("mv -f %s %s" % (tmp, PANEL_DATA_FILE),
+                                                  timeout=30)
+                out.read()
+            stat = sftp.stat(PANEL_DATA_FILE)
+        finally:
+            sftp.close()
+        print("已上传 → %s（远端字节=%s）" % (PANEL_DATA_FILE, stat.st_size))
+    finally:
+        client.close()
+
+
+# ---------------------------------------------------------------------------
+# 主流程
+# ---------------------------------------------------------------------------
+
+def main(argv: list[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(description="只读聚合服务器待处理问题")
+    parser.add_argument("--no-prod", action="store_true", help="跳过需要 SSH 的生产取证")
+    parser.add_argument("--upload", action="store_true", help="上传清单到面板 data/issues.json")
+    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="输出目录（默认 _issue_inbox）")
+    args = parser.parse_args(argv)
+
+    out_dir = os.path.abspath(args.out_dir)
+    os.makedirs(out_dir, exist_ok=True)
+    state_file = os.path.join(out_dir, "issue_state.json")
+    issues_file = os.path.join(out_dir, "issues.json")
+
+    items: list[dict] = []
+    coverage: list[str] = []
+    gaps: list[str] = []
+    notes: list[str] = []
+
+    ttc_items, ttc_cov, ttc_gap = collect_ttc(out_dir, args.no_prod)
+    items += ttc_items
+    coverage += ttc_cov
+    if ttc_gap:
+        gaps.append(ttc_gap)
+
+    for name, script in (("网页面板防漂移", "panel-check.py"),
+                         ("架构一致性", "verify-architecture.py")):
+        got, err = collect_generic(name, script)
+        items += got
+        if err:
+            gaps.append("%s：%s" % (script, err))
+        else:
+            coverage.append(name)
+
+    if args.no_prod:
+        notes.append("本轮 --no-prod：生产只读取证未做，覆盖面低于实际")
+
+    items += unreachable_items(gaps)
+
+    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+    items, state = merge_state(items, load_state(state_file), now)
+    doc = build_doc(items, coverage, gaps, now, notes)
+    write_out(issues_file, doc)
+    write_out(state_file, state)
+
+    print("生成 %s：%d 条待处理（严重%d/中%d/待验%d），覆盖面=%d，缺口=%d"
+          % (issues_file, doc["open_count"], doc["counts"]["by_sev"]["严重"],
+             doc["counts"]["by_sev"]["中"], doc["counts"]["by_sev"]["待验"],
+             len(coverage), len(gaps)))
+    for item in doc["issues"][:14]:
+        print("  [%s|%s] %s" % (item["sev"], item["src"], item["title"][:88]))
+    if args.no_prod and notes:
+        print("  注: %s" % notes[-1])
+
+    if args.upload:
+        upload(issues_file)
+
+    if gaps:
+        return 3
+    return 1 if doc["open_count"] else 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
````

### report.md

````markdown
# 候选验证摘要

未提交 FIX-REPORT / 验证报告。
````

