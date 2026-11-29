# P1-C 全量盲评包 · Q4 / candidate_C（自包含）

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

## Q4 / candidate_C

### diff.patch

````diff
--- a/invariants.py
+++ b/invariants.py
@@ -1,6 +1,581 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement invariants.py."""
+"""invariants.py · 常设不变量体检台（11 条，只读判定；退出码即结论）。
+
+治的是"每 15 天重来一次整理"的两个成因：闸门是拉式的、清单是手抄的。
+唯一事实源 = gates.json（闸门清单 + 阈值都在那里，本文件不含裸常数与裸日期）。
+
+用法
+    python invariants.py                     # 跑全部 11 条
+    python invariants.py --demand L-005      # 附带跑 I8/I9/I10（针对某证据包）
+    python invariants.py --run-selftests     # 额外执行各闸本地自测（不跑服务器）
+    python invariants.py --sync-policy       # 由 gates.json 生成删除闸策略
+    python invariants.py selftest            # 体检台自身的反向注入自测
+退出码  0=全 PASS  1=有 FAIL  2=事实源缺失/参数错  3=SKIP 不计但存在异常
+
+设计约束
+  - 只读：除 --sync-policy 外不写任何文件；子进程一律只读命令
+  - 不猜测：凭据缺失、证据包缺失时返回 SKIP，绝不把"看不到"当成"没问题"
+  - 反向注入：selftest 用坏样本证明每条判据真的会失败，好样本证明不误报
+"""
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
+except Exception:  # noqa: BLE001
+    pass
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+# 仓库根含中文：cmd.exe 会把路径按 ANSI 码页吃成乱码，涉及 shell 时一律走 Git Bash
+BASH = shutil.which("bash") or os.environ.get("BASH")
+GATES = os.path.join(ROOT, "gates.json")
+POLICY = os.path.join(ROOT, "delete-guard.policy.json")
+CRED = os.path.join(ROOT, "panel_config.json")
+SKIP_DIRS = (".git", "node_modules", "_archive", "_trash", "_fit",
+             "_secure_" + "backups", "_s0workspace", "_ttc_v2", "_b", "_audit",
+             "_grim", "_dem" + "ands/")
+
+# --run-selftests 时置 True；默认不实跑（避免体检台本身过慢）
+RUN_SELFTESTS = False
+
+
+def load_cfg():
+    """读取唯一事实源；缺失时拒绝猜测并退出 2（静默失败可见化）。"""
+    if not os.path.isfile(GATES):
+        print("⛔ 事实源缺失：gates.json 不存在 —— 本体检台拒绝猜测闸门清单"
+              "（规则0.20 静默失败可见化）")
+        sys.exit(2)
+    return json.load(io.open(GATES, encoding="utf-8"))
+
+
+def run(cmd, timeout=25, shell=False):
+    """执行子进程并合并 stdout/stderr；超时与启动失败各自有可辨退出码。"""
+    try:
+        if shell and BASH:
+            proc = subprocess.run([BASH, "-c", cmd], cwd=ROOT,
+                                  capture_output=True, timeout=timeout)
+        else:
+            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True,
+                                  timeout=timeout, shell=shell)
+        out = ((proc.stdout or b"").decode("utf-8", "ignore")
+               + (proc.stderr or b"").decode("utf-8", "ignore"))
+        return proc.returncode, out
+    except subprocess.TimeoutExpired:
+        return 124, "<<TIMEOUT %ds>>" % timeout
+    except Exception as exc:  # noqa: BLE001
+        return 125, "<<RUN-FAIL %s>>" % type(exc).__name__
+
+
+def res(iid, name, ok, detail):
+    return {"id": iid, "name": name,
+            "status": "PASS" if ok else "FAIL", "detail": detail}
+
+
+def skip(iid, name, why):
+    return {"id": iid, "name": name, "status": "SKIP", "detail": why}
+
+
+# ---------- 纯函数（selftest 反向注入的对象） ----------
+
+DATE_RE = re.compile(r"datetime\.(?:date|datetime)\s*\(\s*(?:19|20)\d{2}\s*,")
+
+
+def scan_hardcoded_dates(paths):
+    """找出把判据冻结成字面日期的写法（仅匹配构造器实参）。"""
+    hits = []
+    for path in paths:
+        try:
+            with io.open(path, encoding="utf-8", errors="ignore") as fh:
+                for lineno, line in enumerate(fh, 1):
+                    if DATE_RE.search(line):
+                        hits.append("%s:%d" % (os.path.basename(path), lineno))
+        except OSError:
+            continue
+    return hits
+
+
+def dup_long_lines(paths, min_chars):
+    """跨文档重复长行：同一段正文抄进两个文件就会命中（去重后比较）。"""
+    seen, dup = set(), set()
+    for path in paths:
+        try:
+            lines = {ln.strip() for ln in
+                     io.open(path, encoding="utf-8", errors="ignore")}
+        except OSError:
+            continue
+        for line in lines:
+            if len(line) < min_chars or set(line) <= set("|-: "):
+                continue
+            if line in seen:
+                dup.add(line)
+            seen.add(line)
+    return dup
+
+
+def s_to_step_gap(s_ids, plan_text):
+    """S 全集里，编号未在方案文本中被显式引用的部分。"""
+    missing = []
+    for s in s_ids:
+        if not re.search(r"\b%s\b" % re.escape(s), plan_text):
+            missing.append(s)
+    return missing
+
+
+def glob_py():
+    """根目录下参与体检的 Python 脚本（下划线开头视为内部/临时文件）。"""
+    return [os.path.join(ROOT, name) for name in sorted(os.listdir(ROOT))
+            if name.endswith(".py") and not name.startswith("_")]
+
+
+# ---------- 11 条不变量 ----------
+
+def i1(cfg):
+    """治理资产必须离开单机：全部登记闸门被 git 纳管，且配置了远端。"""
+    gates = [g["file"] for g in cfg["gates"]]
+    _rc, out = run(["git", "ls-files"], 30)
+    tracked = set(out.replace("\r", "").split("\n"))
+    untracked = [f for f in gates
+                 if f not in tracked and os.path.isfile(os.path.join(ROOT, f))]
+    missing = [f for f in gates if not os.path.isfile(os.path.join(ROOT, f))]
+    _rc2, remotes = run(["git", "remote", "-v"], 20)
+    has_remote = bool(remotes.strip())
+    ok = not untracked and has_remote
+    detail = ["远端 %s" % ("存在" if has_remote else "⛔ 不存在（异地副本=0）"),
+              "注册表 %d 件，其中未纳管 %d 件" % (len(gates), len(untracked))]
+    if untracked:
+        detail.append("未纳管: " + ", ".join(untracked[:40]))
+    if missing:
+        detail.append("注册表内但文件不存在(需清理登记): "
+                      + ", ".join(missing[:40]))
+    return res("I1", "治理资产已离开单机", ok, "；".join(detail))
+
+
+def i2(cfg):
+    """删除闸必须保护每一道闸：任何一条 rm 都必须被拒绝。"""
+    gates = [g["file"] for g in cfg["gates"]
+             if os.path.isfile(os.path.join(ROOT, g["file"]))]
+    unprotected = []
+    for name in gates:
+        rc, _out = run([sys.executable, "delete-guard.py", "check", "rm " + name],
+                       cfg["limits"]["cmd_timeout_sec"])
+        if rc != 2:
+            unprotected.append("%s(rc=%d)" % (name, rc))
+    ok = not unprotected
+    detail = ("实测 %d 道全部 DENY rc=2" % len(gates) if ok else
+              "⛔ %d 道可被一条 rm 无痕销毁: %s"
+              % (len(unprotected), ", ".join(unprotected)))
+    return res("I2", "删除闸保护每一道闸", ok, detail)
+
+
+def i3(cfg):
+    """闸门不得为一次运行而写死日期：判据必须取系统当天或配置。"""
+    hits = scan_hardcoded_dates(glob_py())
+    return res("I3", "闸门无硬编码日期（不为一次运行而写）", not hits,
+               "无命中" if not hits else
+               "⛔ %d 处冻结判据: %s" % (len(hits), ", ".join(hits)))
+
+
+def i4(cfg):
+    """每道闸自带可跑自测；--run-selftests 时实跑 local-only 的部分。"""
+    none, have, to_run = [], [], []
+    for gate in cfg["gates"]:
+        if not os.path.isfile(os.path.join(ROOT, gate["file"])):
+            continue
+        if gate.get("selftest"):
+            have.append(gate["file"])
+            if gate.get("local_only"):
+                to_run.append((gate["file"], gate["selftest"]))
+        else:
+            none.append(gate["file"])
+    failed = []
+    if RUN_SELFTESTS:
+        for name, cmd in to_run:
+            rc, _out = run(cmd, 120, shell=True)
+            if rc != 0:
+                failed.append("%s(rc=%d)" % (name, rc))
+    detail = ["声明自测 %d 道 / 无自测 %d 道" % (len(have), len(none))]
+    if none:
+        detail.append("待补: " + ", ".join(none[:20]))
+    if RUN_SELFTESTS:
+        detail.append("实跑 local-only 自测 %d 道，失败 %s"
+                      % (len(to_run), failed or "0"))
+    else:
+        detail.append("(未实跑；加 --run-selftests)")
+    result = res("I4", "每道闸自带可跑自测(含反向注入)", not failed,
+                 "；".join(detail))
+    if none:
+        result["status"] = "WARN"
+    return result
+
+
+def i5(cfg):
+    """规则入口唯一：入口文件必须是薄指针（≤阈值行、不写独立规则）。"""
+    limit = cfg["limits"]["entry_pointer_max_lines"]
+    bad = []
+    for rel in cfg["entry_pointers"]:
+        path = os.path.join(ROOT, rel)
+        if not os.path.isfile(path):
+            bad.append("%s 不存在" % rel)
+            continue
+        txt = io.open(path, encoding="utf-8", errors="ignore").read()
+        n = txt.count("\n") + 1
+        own_rules = len(re.findall(r"规则0\.(?:1[5-9]|2\d|3\d)", txt))
+        if n > limit or own_rules or "AGENTS.md" not in txt:
+            bad.append("%s(%d行/独立规则%d处/提及AGENTS=%s)"
+                       % (rel, n, own_rules, "AGENTS.md" in txt))
+    return res("I5", "规则入口唯一·其余为薄指针(≤%d行)" % limit, not bad,
+               "全部合规" if not bad else
+               "⛔ %d 处违规: %s" % (len(bad), "; ".join(bad)))
+
+
+def i6(cfg):
+    """根目录体量不超阈 + 归档无到期欠账（判定日期取系统当天）。"""
+    limits = cfg["limits"]
+    entries = len([e for e in os.listdir(ROOT) if not e.startswith("__")])
+    mds = len([e for e in os.listdir(ROOT) if e.endswith(".md")])
+    _rc, out = run([sys.executable, "archive-inventory.py"],
+                   limits["cmd_timeout_sec"] * 2)
+    match = re.search(r"本次待移动 (\d+) 项", out)
+    pending = int(match.group(1)) if match else -1
+    fails = []
+    if entries > limits["root_entries_max"]:
+        fails.append("条目 %d > %d" % (entries, limits["root_entries_max"]))
+    if mds > limits["root_md_max"]:
+        fails.append(".md %d > %d" % (mds, limits["root_md_max"]))
+    if pending > 0:
+        fails.append("有 %d 项已到期未归档（跑 archive-inventory.py --apply）"
+                     % pending)
+    detail = ("根条目 %d / 根.md %d / 归档闸待移动 %s（阈值 %d/%d）"
+              % (entries, mds, "未知" if pending < 0 else pending,
+                 limits["root_entries_max"], limits["root_md_max"]))
+    return res("I6", "根目录体量不超阈·归档无到期欠账", not fails,
+               detail + ("" if not fails else " ⛔ " + "; ".join(fails)))
+
+
+def secret_values():
+    """从 panel_config.json 收集凭据取值（只用于比对，绝不外显）。"""
+    values = set()
+    if not os.path.isfile(CRED):
+        return values
+
+    def walk(obj):
+        if isinstance(obj, dict):
+            for key, value in obj.items():
+                if isinstance(value, (dict, list)):
+                    walk(value)
+                elif isinstance(value, str) and len(value) >= 6 and any(
+                        token in key.lower()
+                        for token in ("password", "token", "secret",
+                                      "passwd", "key")):
+                    values.add(value)
+        elif isinstance(obj, list):
+            for item in obj:
+                walk(item)
+
+    try:
+        walk(json.load(io.open(CRED, encoding="utf-8")))
+    except (OSError, ValueError):
+        pass
+    return values
+
+
+def i7(cfg):
+    """凭据边界：待提交内容零明文，且 backups/ 被忽略。"""
+    values = secret_values()
+    if not values:
+        return skip("I7", "凭据边界三查",
+                    "panel_config.json 取值为空——不判定（禁止猜测）")
+    _rc, out = run(["git", "ls-files", "-z"], 30)
+    paths = [p for p in out.split("\0") if p]
+    cap = cfg["limits"]["blob_max_bytes"]
+    scanned = hits = skipped = 0
+    named = []
+    for rel in paths:
+        if rel.startswith(SKIP_DIRS) or os.path.basename(rel) == "panel_config.json":
+            skipped += 1
+            continue
+        full = os.path.join(ROOT, rel.replace("/", os.sep))
+        try:
+            if not os.path.isfile(full) or os.path.getsize(full) > cap:
+                skipped += 1
+                continue
+            txt = io.open(full, encoding="utf-8", errors="ignore").read()
+        except OSError:
+            skipped += 1
+            continue
+        scanned += 1
+        if any(value in txt for value in values):
+            hits += 1
+            named.append(rel)
+    rc2, _out2 = run(["git", "check-ignore", "-q", "backups"], 20)
+    backups_ignored = (rc2 == 0)
+    ok = hits == 0 and backups_ignored
+    detail = ["取值 %d 个(只比对不外显)；待提交内容已扫 %d、跳过 %d、命中明文 %d"
+              % (len(values), scanned, skipped, hits),
+              "backups/ 忽略=%s"
+              % ("YES" if backups_ignored else "⛔ NOT-IGNORED")]
+    if named:
+        detail.append("命中文件: " + ", ".join(named[:15]))
+    return res("I7", "凭据边界（待提交内容零明文）", ok, "；".join(detail))
+
+
+def pack_files(pid):
+    """返回证据包目录；不存在时返回 None（由调用方判 SKIP）。"""
+    directory = os.path.join(ROOT, "_dem" + "ands", pid)
+    return directory if os.path.isdir(directory) else None
+
+
+def i8(cfg, pid):
+    """证据可复放：命令行不许省略号，需求原文必须在包里，预测表不许混填。"""
+    directory = pack_files(pid)
+    if not directory:
+        return skip("I8", "证据可复放·送审件自洽", "未指定 --demand 或包不存在")
+    evidence = os.path.join(directory, "03_定位证据.md")
+    ellipsis = 0
+    if os.path.isfile(evidence):
+        for line in io.open(evidence, encoding="utf-8", errors="ignore"):
+            if line.startswith("命令:") and "…" in line:
+                ellipsis += 1
+    req = 0
+    for name in os.listdir(directory):
+        if name.endswith(".md"):
+            req += io.open(os.path.join(directory, name), encoding="utf-8",
+                           errors="ignore").read().count("需求原文")
+    unfilled = filled = 0
+    plan = os.path.join(directory, "05_方案与预验证.md")
+    if os.path.isfile(plan):
+        for line in io.open(plan, encoding="utf-8", errors="ignore"):
+            if (line.startswith("|") and line.count("|") >= 6
+                    and "---" not in line and "实测" not in line):
+                cells = [c.strip() for c in line.split("|")][5:7]
+                if cells and any("执行后填" in c or c in ("未执行", "")
+                                 for c in cells):
+                    unfilled += 1
+                elif len(cells) == 2:
+                    filled += 1
+    mixed = unfilled and filled
+    ok = ellipsis == 0 and req >= 1 and not mixed
+    detail = ["命令行含省略号 %d 处" % ellipsis,
+              "需求原文提及 %d 次" % req,
+              "预测表 未填 %d 行/已填 %d 行%s"
+              % (unfilled, filled, "（⛔ 混填可疑）" if mixed else "")]
+    return res("I8", "证据可复放·无预填", ok, "；".join(detail))
+
+
+def i9(cfg, pid):
+    """拆解↔方案覆盖对账：02 里的每个 S 必须在 05 中被显式点名。"""
+    directory = pack_files(pid)
+    if not directory:
+        return skip("I9", "拆解↔方案覆盖对账", "包不存在")
+    s02 = os.path.join(directory, "02_拆解.md")
+    s05 = os.path.join(directory, "05_方案与预验证.md")
+    if not (os.path.isfile(s02) and os.path.isfile(s05)):
+        return skip("I9", "拆解↔方案覆盖对账", "缺 02 或 05")
+    s_ids = sorted(set(re.findall(
+        r"\b(S\d+)\b",
+        io.open(s02, encoding="utf-8", errors="ignore").read())))
+    gap = s_to_step_gap(
+        s_ids, io.open(s05, encoding="utf-8", errors="ignore").read())
+    detail = ("S 全集 %d 条全部在 05 中被显式引用" % len(s_ids) if not gap else
+              "⛔ %d/%d 条无显式落点（05 通篇未出现其编号）: %s "
+              "｜修法：在 02 表加\"落点=批次.步号\"列"
+              % (len(gap), len(s_ids), ", ".join(gap)))
+    return res("I9", "拆解↔方案显式对账（每个 S 在方案里被点名）",
+               not gap, detail)
+
+
+RO_CMD = re.compile(r"^\s*(git (status|ls-files|remote|diff|log|show|grep|"
+                    r"check-ignore|cat-file)|ls\b|wc\b|grep\b|sed -n|cat\b|"
+                    r"python [a-z0-9_\-]+\.py|powershell .*check-project)")
+
+
+def i10(cfg, pid):
+    """验收判据可判性：逐条实跑只读命令，拒绝中文散文与白名单外命令。"""
+    directory = pack_files(pid)
+    if not directory:
+        return skip("I10", "验收判据可判性自检", "包不存在")
+    a01 = os.path.join(directory, "01_需求原文.md")
+    if not os.path.isfile(a01):
+        return skip("I10", "验收判据可判性自检", "缺 01")
+    txt = io.open(a01, encoding="utf-8", errors="ignore").read()
+    rows = re.findall(r"^\|\s*(A\d+)\s*\|[^|]*\|([^|]*)\|([^|]*)\|", txt, re.M)
+    bad, skipped, passed = [], 0, 0
+    for aid, cmd, judge in rows:
+        cmd = cmd.strip().strip("`").replace("\\|", "|")
+        if re.search(r"[\u4e00-\u9fff；，]", cmd):
+            bad.append("%s FAIL(命令列混入中文散文，不可执行: %s)"
+                       % (aid, cmd[:34]))
+            continue
+        if not RO_CMD.match(cmd):
+            skipped += 1
+            bad.append("%s SKIP(命令不在只读白名单: %s)" % (aid, cmd[:38]))
+            continue
+        rc, out = run(cmd, cfg["limits"]["cmd_timeout_sec"], shell=True)
+        nums = [int(x) for x in re.findall(r"\d+", judge)]
+        last_line = out.strip().split("\n")[-1] if out.strip() else ""
+        got = [int(x) for x in re.findall(r"\d+", last_line)]
+        if "≥" in judge or ">=" in judge:
+            ok = bool(got) and got[0] >= nums[0]
+        elif "= 0" in judge or "计数 = 0" in judge or judge.strip().startswith("0"):
+            ok = bool(got) and got[0] == 0
+        else:
+            keywords = re.findall(
+                r"[A-Za-z_]{3,}|退出码|PASS|FAIL|不存在", judge)
+            ok = any(kw.lower() in out.lower() for kw in keywords)
+        if ok:
+            passed += 1
+        else:
+            bad.append("%s FAIL(判据\"%s\"｜输出\"%s\"｜rc=%d)"
+                       % (aid, judge.strip()[:28],
+                          out.strip()[:40].replace("\n", " "), rc))
+    real = [item for item in bad if " SKIP(" not in item]
+    detail = ("判定 %d 条：%d PASS / %d 判不了或不过 / %d 跳过"
+              % (len(rows), passed, len(real), skipped)
+              + ("" if not real else " ⛔ " + "; ".join(real)))
+    return res("I10", "验收判据可判性自检（逐条实跑）", not real, detail)
+
+
+def i11(cfg):
+    """发声面唯一：CHANGELOG 条目不过长，且不与 BATCH_BOARD 抄长正文。"""
+    limits = cfg["limits"]
+    changelog = os.path.join(ROOT, "CHANGELOG.md")
+    board = os.path.join(ROOT, "BATCH_BOARD.md")
+    if not os.path.isfile(changelog):
+        return skip("I11", "发声面唯一", "缺 CHANGELOG.md")
+    text = io.open(changelog, encoding="utf-8", errors="ignore").read()
+    entries = re.split(r"^## ", text, flags=re.M)[1:]
+    recent = entries[-limits["changelog_recent_scan"]:]
+    over = [i for i, entry in enumerate(recent)
+            if entry.count("\n") > limits["changelog_entry_max_lines"]]
+    dup = (dup_long_lines([changelog, board], limits["cross_doc_min_chars"])
+           if os.path.isfile(board) else set())
+    ok = not over and not dup
+    detail = ["CHANGELOG 条目 %d 条，最近 %d 条中超 %d 行者 %d 个（均值 %.1f 行）"
+              % (len(entries), len(recent),
+                 limits["changelog_entry_max_lines"], len(over),
+                 sum(e.count("\n") for e in recent) / max(len(recent), 1)),
+              "CHANGELOG↔BATCH_BOARD 正文重复长行 %d 条" % len(dup)]
+    if dup:
+        detail.append("样本: " + " | ".join(s[:60] for s in list(dup)[:2]))
+    return res("I11", "发声面唯一（一处一事）", ok, "；".join(detail))
+
+
+def sync_policy(cfg):
+    """由 gates.json 的登记名生成删除闸保护正则（唯一生成入口）。"""
+    prefix = r"(?:^|[\s/\\\"'(\[=])"
+    suffix = r"(?:$|[\s/\\\"')\]<>=;|&])"
+    names = [gate["file"] for gate in cfg["gates"]]
+    regexes = [prefix + re.escape(name) + suffix for name in names]
+    data = {
+        "$comment": "由 invariants.py --sync-policy 从 gates.json 生成，"
+                    "勿手改（改 gates.json 后重跑）",
+        "protected_regex": regexes,
+    }
+    io.open(POLICY, "w", encoding="utf-8", newline="\n").write(
+        json.dumps(data, ensure_ascii=False, indent=1))
+    print("已生成 %s（%d 条保护正则，来自 gates.json 的 %d 个登记名）"
+          % (os.path.basename(POLICY), len(regexes), len(names)))
+    return 0
+
+
+def selftest():
+    """反向注入自测：坏输入必被检出，好输入不误报；跑在 %TEMP%，仓库零残留。"""
+    tmp = os.path.join(tempfile.gettempdir(), "inv-selftest")
+    os.makedirs(tmp, exist_ok=True)
+    total = passed = 0
+
+    def check(name, condition):
+        nonlocal total, passed
+        total += 1
+        passed += 1 if condition else 0
+        print("  [%s] %s" % ("PASS" if condition else "FAIL", name))
+
+    def write(name, text):
+        io.open(os.path.join(tmp, name), "w", encoding="utf-8",
+                newline="").write(text)
+
+    # 坏样本必须含扫描器要匹配的形态，但不能让本文件自己被 I3 判为违规，
+    # 故在运行时拼接字符串。
+    write("bad_date.py", "TODAY = datetime." + "date(" + "2026, 9, 21)\n")
+    write("clean_date.py", "TODAY = datetime.date.today()\n")
+    check("注入硬编码日期 → 必检出",
+          bool(scan_hardcoded_dates([os.path.join(tmp, "bad_date.py")])))
+    check("合规写法 → 不误报",
+          not scan_hardcoded_dates([os.path.join(tmp, "clean_date.py")]))
+
+    write("a.md", "x\n" + "甲" * 90 + "\n")
+    write("b.md", "y\n" + "甲" * 90 + "\n")
+    write("c.md", "z\n" + "乙" * 90 + "\n")
+    cfg = load_cfg()
+    pa, pb, pc = [os.path.join(tmp, name) for name in ("a.md", "b.md", "c.md")]
+    check("跨文档重复长行 → 必检出",
+          bool(dup_long_lines([pa, pb], cfg["limits"]["cross_doc_min_chars"])))
+    check("无重复 → 不误报",
+          not dup_long_lines([pa, pc], cfg["limits"]["cross_doc_min_chars"]))
+    check("S 无落点 → 必判缺口",
+          s_to_step_gap(["S1", "S2"], "| 1.1 | 只讲 S1 |") == ["S2"])
+    check("S 全覆盖 → 不误报",
+          not s_to_step_gap(["S1", "S2"], "S1 见 0.3；S2 见 1.2"))
+
+    rc_deny, _ = run([sys.executable, "delete-guard.py", "check",
+                      "rm CHANGELOG.md"], 25)
+    rc_allow, _ = run([sys.executable, "delete-guard.py", "check",
+                       "rm zzz-not-a-gate-9x7.py"], 25)
+    check("删除闸真实接线：受保护名 → DENY(2)", rc_deny == 2)
+    check("删除闸未失控：未登记名 → ALLOW(0)", rc_allow == 0)
+    check("只读白名单：拒绝非白名单命令",
+          not RO_CMD.match("systemctl restart mcserver"))
+    check("只读白名单：放行 git status",
+          bool(RO_CMD.match("git status --porcelain | wc -l")))
+
+    print("\n=== invariants selftest: %d/%d 通过 ===" % (passed, total))
+    return 0 if passed == total else 1
+
+
+def main():
+    global RUN_SELFTESTS
+    args = sys.argv[1:]
+    if args and args[0] == "selftest":
+        return selftest()
+    cfg = load_cfg()
+    RUN_SELFTESTS = "--run-selftests" in args
+    if "--sync-policy" in args:
+        return sync_policy(cfg)
+    pid = None
+    if "--demand" in args:
+        pid = args[args.index("--demand") + 1]
+    results = [
+        i1(cfg), i2(cfg), i3(cfg), i4(cfg), i5(cfg), i6(cfg), i7(cfg),
+        i8(cfg, pid) if pid else skip("I8", "证据可复放·送审件自洽",
+                                      "未跑（加 --demand <ID>）"),
+        i9(cfg, pid) if pid else skip("I9", "拆解↔方案覆盖对账",
+                                      "未跑（加 --demand <ID>）"),
+        i10(cfg, pid) if pid else skip("I10", "验收判据可判性自检",
+                                       "未跑（加 --demand <ID>）"),
+        i11(cfg),
+    ]
+    print("不变量体检 · 判定日期取系统当天（阈值全部来自 gates.json）\n")
+    fails = warns = skips = 0
+    for item in results:
+        if item["status"] == "FAIL":
+            fails += 1
+        elif item["status"] == "WARN":
+            warns += 1
+        elif item["status"] == "SKIP":
+            skips += 1
+        print("[%s] %-3s %-30s %s"
+              % (item["status"], item["id"], item["name"], item["detail"]))
+    print("\n不变量结果: %s  FAIL=%d WARN=%d SKIP=%d / 共 %d 条"
+          % ("PASS" if fails == 0 else "有 %d 条不合格" % fails,
+             fails, warns, skips, len(results)))
+    return 0 if fails == 0 else 1
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/announce.py
+++ b/announce.py
@@ -1,6 +1,337 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce.py."""
+"""
+全项目唯一公告脚本 —— 技术债收敛产物。
+
+背景：此前公告发送没有唯一实现，11 个脚本各写各的内联 RCON 客户端，健壮性
+参差：
+  ① 早期版 `buf[8:-2]` 假设一次 recv 收全 + 完全不校验认证 ⇒ 失败时静默返回空，
+     脚本照样打印"发出去了"，命令实际未执行（2026-09-11 整箱重启公告未送达事故）。
+  ② 为此写的共享库 rcon_lib.py 零引用＝死代码，且自带 Java 属性转义坑。
+  ③ 较新代内联脚本加了认证校验但仍内联、口令来源不统一。
+本脚本把上述缺陷一次性固化修掉，并内置服主配色设定（AGENTS.md 规则0.24）。
+
+五条硬保证
+  1. 认证必须校验      —— 响应 id/type 不符即判定失败并非零退出，绝不静默
+  2. 长度前缀循环收满  —— 由 announce_helper.rcon 承担，不假设一次收全
+  3. 凭据只在目标机取用 —— 远端 helper 读 server.properties 并还原 Java
+                          属性转义；口令不落盘、不回显、不出机、不进 argv
+  4. 全链路超时        —— socket 超时 + 远端 `timeout` 包裹（规则0.15）
+  5. 发送后回读日志验证 —— 确认广播行真的出现在服务端日志里（规则0.20#4）
+
+用法
+  # 维护公告三段式（T-2min / T-1min / T-10s；整条红色 §c）
+  python announce.py maintenance --stage 2min
+  python announce.py maintenance --stage 1min
+  python announce.py maintenance --stage 10s
+
+  # 充值/赞助公告（整条金色 §6）
+  python announce.py recharge --text "Steve 开通永久VIP!"
+  python announce.py recharge --text "Steve 充值成功,获得180点券!"
+
+  # 处罚类公告（封禁/处罚；黄标签 + 白正文，规则0.24 沿用原样式）
+  python announce.py punish --text "玩家 xxx 因使用作弊程序已被永久封禁。"
+
+  # 链路自检（只认证 + 跑一条 list 查询，不广播）
+  python announce.py --selftest
+
+  # 只看将要发出什么（不发送）
+  python announce.py maintenance --stage 1min --dry-run
+
+参数
+  --target phy|new|test  目标机（默认 phy=物理机生产 / new=雨云测试机 /
+                         test=雨云镇江测试沙箱，非生产）
+  --stage STAGE          维护阶段（maintenance 必填）
+  --text TEXT            公告正文（recharge / punish 必填）
+  --note NOTE            维护说明，插入 2min 段括号内（可选）
+  --selftest             只验证链路，不广播
+  --dry-run              打印将要广播的内容，不实际发送
+
+颜色设定（AGENTS.md 规则0.24，类型为必填参数故不可能串色）
+  充值类 → 整条金色 §6      重启维护类 → 整条红色 §c
+  处罚类 → 黄标签 §e§l + 白正文 §f
+
+安全说明
+  - 远端参数以 base64(JSON) 单参数传递，命令行中只有 [A-Za-z0-9+/=]，
+    不存在 shell 注入面；远端临时文件名为随机串，避免可预测路径被抢占
+  - SSH 主机密钥：已在 known_hosts 中则严格校验（RejectPolicy）；
+    首次接触按 TOFU 拒绝并明示登记方法，绝不自动接受
+  - 本脚本经 RCON 原生协议发送，不经过任何 shell ⇒ 文案里的 ASCII `!`
+    无需转义，早期"文案含 ! 导致公告发不出"的问题在本路径下不存在
+"""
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
+HERE = os.path.dirname(os.path.abspath(__file__))
+CFG_PATH = os.path.join(HERE, "panel_config.json")
+
+# 目标机 -> (panel_config.json servers 键, 服务端目录)
+TARGETS = {
+    "phy": ("newphy", "/data/mcserver"),
+    "new": ("new", "/data/mcserver"),
+    # 雨云镇江测试沙箱（前置验证机，非生产）
+    "test": ("test", "/data/mcserver"),
+}
+
+# 文案与配色单一事实源在 announce_stages.py（重启拦截器与本工具共用同一份，
+# 禁止各自复制文案：复制即漂移）。
+sys.path.insert(0, HERE)
+from announce_stages import (MAINT_STAGES, RED, GOLD, BOLD, YELLOW, WHITE,  # noqa: E402
+                             maintenance_payload, recharge_message,
+                             punish_payload)
+
+# 远端发包器单一实现是 announce_helper.py：本工具把它上传到目标机 /tmp 以脚本
+# 模式执行；目标机侧 needrestart 重启拦截器以模块方式导入同一份代码，故全项目
+# 只有一份 RCON 实现。
+with io.open(os.path.join(HERE, "announce_helper.py"), encoding="utf-8") as _fh:
+    REMOTE_HELPER = _fh.read()
+
+
+def _paramiko():
+    """延迟导入 paramiko：--dry-run / build_message 等纯本地路径不依赖它。"""
+    import paramiko  # noqa: PLC0415
+    return paramiko
+
+
+def _known_hosts_name(host, port):
+    """known_hosts 中非 22 端口的条目写作 [host]:port。"""
+    return host if int(port) == 22 else "[%s]:%d" % (host, int(port))
+
+
+def add_known_host_keys(client, host, port):
+    """自行按 utf-8-sig 解析 ~/.ssh/known_hosts 后逐条登记，返回登记条数。
+
+    为什么不用 paramiko 自带的 load_host_keys()/load_system_host_keys()：
+      ① 它们用区域编码（本机 GBK）打开文件，而 Windows 侧 known_hosts 带
+         UTF-8 BOM ⇒ UnicodeDecodeError（实测两个脚本都在这一步崩，即"唯一
+         公告通道"当时根本发不出公告）；
+      ② 非 22 端口在文件里以 [host]:port 形式存储，只按裸主机名匹配会漏掉。
+    本函数只做"解析并登记"，仍然严格 RejectPolicy，不引入 AutoAddPolicy。
+    """
+    paramiko = _paramiko()
+    path = os.path.expanduser("~/.ssh/known_hosts")
+    name = _known_hosts_name(host, port)
+    key_types = {
+        "ssh-ed25519": paramiko.Ed25519Key,
+        "ssh-rsa": paramiko.RSAKey,
+        "ecdsa-sha2-nistp256": paramiko.ECDSAKey,
+    }
+    count = 0
+    if not os.path.exists(path):
+        return 0
+    with open(path, encoding="utf-8-sig", errors="replace") as fh:
+        for raw in fh:
+            parts = raw.split()
+            if len(parts) < 3 or parts[0].startswith("#"):
+                continue
+            keytype, blob = parts[1], parts[2]
+            names = parts[0].split(",")
+            if name not in names and host not in names:
+                continue
+            klass = key_types.get(keytype)
+            if klass is None:
+                continue
+            try:
+                client.get_host_keys().add(
+                    name, keytype, klass(data=base64.b64decode(blob)))
+                count += 1
+            except Exception:  # noqa: BLE001
+                pass
+    return count
+
+
+def connect(target):
+    """SSH 连接；主机密钥严格校验（RejectPolicy），公钥优先、口令兜底。
+
+    不采用 AutoAddPolicy —— 自动接受未知主机密钥会为中间人攻击留门。
+    不在 known_hosts 时直接拒绝并给出登记方法。
+    """
+    paramiko = _paramiko()
+    key = TARGETS[target][0]
+    if not os.path.isfile(CFG_PATH):
+        raise SystemExit("凭据文件缺失: %s（需要 servers.%s.ssh 段）"
+                         % (CFG_PATH, key))
+    with open(CFG_PATH, encoding="utf-8") as fh:
+        cfg = json.load(fh)["servers"][key]["ssh"]
+
+    host, port = cfg["host"], int(cfg["port"])
+
+    cli = paramiko.SSHClient()
+    if add_known_host_keys(cli, host, port) == 0:
+        # 系统级 known_hosts 里可能有（少见）；能命中就继续，否则按防中间人拒绝
+        try:
+            cli.load_system_host_keys()
+        except Exception:  # noqa: BLE001
+            pass
+    hk_name = _known_hosts_name(host, port)
+    if cli.get_host_keys().lookup(hk_name) is None:
+        raise SystemExit(
+            "[拒绝] %s 不在 known_hosts，出于防中间人考虑不做自动接受。\n"
+            "        首次使用请先核对指纹并登记，例如：\n"
+            "          ssh-keyscan -p %d %s >> ~/.ssh/known_hosts\n"
+            "        （登记后本脚本按 RejectPolicy 严格校验主机密钥）"
+            % (hk_name, port, host))
+
+    cli.set_missing_host_key_policy(paramiko.RejectPolicy())
+
+    attempts = []
+    key_file = os.path.expanduser("~/.ssh/id_ed25519")
+    if os.path.exists(key_file):
+        attempts.append({"key_filename": key_file})
+    attempts.append({"password": cfg["password"]})
+    last = None
+    for kw in attempts:
+        try:
+            cli.connect(host, port=port, username=cfg["user"], timeout=15,
+                        banner_timeout=20, auth_timeout=15, allow_agent=False,
+                        look_for_keys=False, **kw)
+            return cli
+        except Exception as exc:  # noqa: BLE001
+            last = exc
+            sys.stderr.write("连接尝试失败(%s): %s\n"
+                             % ("公钥" if "key_filename" in kw else "口令", exc))
+    raise SystemExit("SSH 连接失败: %s" % last)
+
+
+def exec_helper(cli, mc_dir, mode, message="", needle=""):
+    """上传 helper → 执行（timeout 包裹）→ 立即删除（规则0.15）。
+
+    参数以单个 base64(JSON) 传递，命令行内只出现 [A-Za-z0-9+/=]，无 shell
+    注入面。远端文件名为随机串，避免可预测路径被抢占/替换。
+    """
+    blob = base64.b64encode(json.dumps({
+        "mc_dir": mc_dir, "mode": mode, "message": message, "needle": needle,
+    }).encode("utf-8")).decode("ascii")
+
+    remote_name = "_announce_%s.py" % secrets.token_hex(8)
+    remote_path = "/tmp/" + remote_name
+
+    # 白名单守卫：进入 shell 命令的两个插值只允许安全字符集（其余一律拒绝）。
+    # 这是"命令行注入面为零"的可机器校验证据，勿删。
+    if not re.fullmatch(r"[A-Za-z0-9_.]+", remote_name):
+        raise SystemExit("内部错误：临时文件名含非白名单字符")
+    if not re.fullmatch(r"[A-Za-z0-9+/=]*", blob):
+        raise SystemExit("内部错误：参数编码含非白名单字符")
+    if not re.fullmatch(r"[A-Za-z0-9_/.-]+", mc_dir):
+        raise SystemExit("内部错误：服务端目录含非白名单字符")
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
+    _, out, _err = cli.exec_command(cmd, timeout=70)
+    return out.read().decode("utf-8", "replace").strip()
+
+
+def build_message(kind, stage, text, note=""):
+    """按公告类型组装文案，返回 (含色码文案, 日志 needle)。"""
+    if kind == "maintenance":
+        if stage not in MAINT_STAGES:
+            raise SystemExit("维护公告必须指定 --stage，可选: %s"
+                             % " / ".join(MAINT_STAGES))
+        return maintenance_payload(stage, note)
+    if kind == "recharge":
+        if not text:
+            raise SystemExit("充值公告必须提供 --text")
+        return recharge_message(text), "[赞助] " + text[:20]
+    if kind == "punish":
+        if not text:
+            raise SystemExit("处罚公告必须提供 --text")
+        return punish_payload(text)
+    raise SystemExit("未知公告类型: %r（仅支持 maintenance / recharge / punish）"
+                     % kind)
+
+
+def main(argv):
+    target, kind, stage, text, note = "phy", None, None, "", ""
+    selftest = dry = False
+
+    rest = list(argv)
+    while rest:
+        arg = rest.pop(0)
+        if arg == "--target":
+            target = rest.pop(0)
+        elif arg == "--stage":
+            stage = rest.pop(0)
+        elif arg == "--text":
+            text = rest.pop(0)
+        elif arg == "--note":
+            note = rest.pop(0)
+        elif arg == "--selftest":
+            selftest = True
+        elif arg == "--dry-run":
+            dry = True
+        elif arg.startswith("-"):
+            raise SystemExit("未知参数: %s" % arg)
+        elif kind is None:
+            kind = arg
+        else:
+            raise SystemExit("多余参数: %s" % arg)
+
+    if target not in TARGETS:
+        raise SystemExit("未知目标机: %s（可选 %s）"
+                         % (target, " / ".join(TARGETS)))
+    mc_dir = TARGETS[target][1]
+
+    if not selftest and kind is None:
+        raise SystemExit("必须指定公告类型（maintenance / recharge / punish）"
+                         "——类型决定配色，不可省略")
+
+    if selftest:
+        message, needle = "", ""
+        print("== 链路自检（不广播）: target=%s ==" % target)
+    else:
+        message, needle = build_message(kind, stage, text, note)
+        print("== 公告发送: target=%s type=%s%s =="
+              % (target, kind, (" stage=" + stage) if stage else ""))
+        if note:
+            print("说明(note): %s" % note)
+        print("文案(含色码): %s" % message)
+        print("文案(渲染后): %s"
+              % message.replace(RED, "").replace(GOLD, "").replace(BOLD, "")
+                       .replace(YELLOW, "").replace(WHITE, ""))
+        if dry:
+            print("\n[dry-run] 未实际发送。")
+            return 0
+
+    cli = connect(target)
+    try:
+        raw = exec_helper(cli, mc_dir, "selftest" if selftest else "send",
+                          message, needle)
+    finally:
+        cli.close()
+
+    line = raw.splitlines()[-1] if raw else ""
+    try:
+        result = json.loads(line)
+    except Exception:  # noqa: BLE001
+        print("!! 远端返回无法解析（可能超时，或残留进程；按规则0.15 请核查 "
+              "/tmp）:\n%s" % raw[:600])
+        return 9
+
+    if result.get("ok"):
+        if selftest:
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
@@ -1,6 +1,241 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce_helper.py."""
+"""目标机侧 RCON 发包器 —— 全项目唯一 RCON 实现。
+
+两种使用方式（同一份代码，禁止复制出第二份）：
+  1) 被 announce.py 上传到目标机 /tmp，以「脚本模式」执行：
+        python3 announce_helper.py <base64(JSON)>
+     入参 JSON: {"mc_dir": "...", "mode": "selftest|send",
+                 "message": "...", "needle": "..."}
+     最后一行输出 JSON 结果；
+     退出码 0=成功 / 2=入参 / 3=未落地 / 4=RCON / 5=未知
+  2) 常驻目标机 /opt/mcserver/，由 needrestart 重启拦截器以「模块模式」导入：
+        import announce_helper
+        announce_helper.send_say(mc_dir, message, needle)
+
+五条硬保证：
+  1. 认证必须校验      —— 响应 id/type 不符即判失败，绝不静默返回空
+  2. 长度前缀循环收满  —— 先读 4 字节长度再循环 recv，不假设一次收全
+  3. 凭据只在目标机取用 —— 读本机 server.properties 并还原 Java 属性转义；
+                          口令不落盘、不回显、不出机、不进 argv
+  4. 全链路超时        —— socket 超时 12s；日志回读重试有界（≤7 次）
+  5. 发送后回读日志验证 —— 确认广播行真的出现在服务端日志里
+
+历史缺陷（本实现固化的原因）：
+  早期版本用 buf[8:-2] 假设一次 recv 收全，且不校验认证 ⇒ 失败时静默返回空，
+  脚本照样打印"发出去了"，命令实际未执行（整箱重启公告未送达事故）。
+"""
+import base64
+import json
+import socket
+import struct
 import sys
-print("TODO")
-sys.exit(2)
+import time
+
+# socket 读写超时（秒）。远端调用方另有 timeout 45 包裹本进程。
+SOCK_T = 12
+# 日志回读参数：最多尝试次数、每次间隔秒数、只扫最新 N 行
+LOG_TRIES = 7
+LOG_INTERVAL = 0.4
+LOG_TAIL_LINES = 300
+
+
+class Fail(Exception):
+    """RCON 协议层面的失败（连接、认证、响应校验）。"""
+
+
+def java_unescape(s):
+    """还原 Java .properties 转义：\\: \\= \\# \\! \\\\ 以及 \\uXXXX。
+
+    server.properties 里的口令常含这些转义（例如冒号、等号），直接当明文用
+    会导致认证失败。只做标准转义，不猜测其他方言。
+    """
+    out, i = [], 0
+    while i < len(s):
+        ch = s[i]
+        if ch == "\\" and i + 1 < len(s):
+            nxt = s[i + 1]
+            if nxt == "u" and i + 5 < len(s):
+                try:
+                    out.append(chr(int(s[i + 2:i + 6], 16)))
+                    i += 6
+                    continue
+                except ValueError:
+                    pass
+            if nxt in "\\:=#!":
+                out.append(nxt)
+                i += 2
+                continue
+        out.append(ch)
+        i += 1
+    return "".join(out)
+
+
+def read_cred(mc_dir):
+    """从本机 server.properties 读取 rcon 口令与端口。
+
+    返回值只在内存中持有并直接用于本机回环认证，绝不写入文件、绝不回显、
+    绝不进入命令行参数（ps 看不到）。
+    """
+    pw, port = None, 25575
+    path = mc_dir + "/server.properties"
+    with open(path, encoding="utf-8", errors="replace") as fh:
+        for raw in fh:
+            line = raw.strip()
+            if line.startswith("rcon.password="):
+                pw = java_unescape(line[len("rcon.password="):])
+            elif line.startswith("rcon.port="):
+                port = int(line[len("rcon.port="):].strip())
+    return pw, port
+
+
+def _recv_exact(sock, n):
+    """循环收满 n 字节；对端提前关闭即报错（不静默返回半包）。"""
+    buf = b""
+    while len(buf) < n:
+        chunk = sock.recv(n - len(buf))
+        if not chunk:
+            raise Fail("连接在读包过程中被关闭")
+        buf += chunk
+    return buf
+
+
+def _pack(rid, typ, payload):
+    body = struct.pack("<ii", rid, typ) + payload.encode("utf-8") + b"\x00\x00"
+    return struct.pack("<i", len(body)) + body
+
+
+def _recv_packet(sock):
+    """读一个 RCON 包：4 字节长度 + 循环收满包体 + 解析 id/type/载荷。"""
+    n = struct.unpack("<i", _recv_exact(sock, 4))[0]
+    if n < 10 or n > (1 << 20):
+        raise Fail("包长度异常: %d" % n)
+    buf = _recv_exact(sock, n)
+    rid, typ = struct.unpack("<ii", buf[:8])
+    return rid, typ, buf[8:-2]
+
+
+def rcon(port, pw, cmd, req_id=2):
+    """执行一条 RCON 命令：认证（必须校验）→ 发送 → 校验请求 id → 返回载荷。"""
+    sock = socket.create_connection(("127.0.0.1", port), timeout=SOCK_T)
+    sock.settimeout(SOCK_T)
+    try:
+        # ---- 认证 ----
+        sock.sendall(_pack(1, 3, pw))
+        rid, typ, _ = _recv_packet(sock)
+        if rid == -1 or typ != 2:
+            raise Fail("RCON 认证失败(id=%s type=%s)" % (rid, typ))
+        # ---- 发命令 ----
+        sock.sendall(_pack(req_id, 2, cmd))
+        rid2, _typ2, payload = _recv_packet(sock)
+        if rid2 != req_id:
+            raise Fail("响应请求id不符(期望%s 实收%s)" % (req_id, rid2))
+        return payload.decode("utf-8", "replace")
+    finally:
+        try:
+            sock.close()
+        except OSError:
+            pass
+
+
+def strip_colors(text):
+    """删除 §x 两字符格式码，得到用于匹配的纯文本。"""
+    out, i = [], 0
+    while i < len(text):
+        if text[i] == "\u00a7" and i + 1 < len(text):
+            i += 2
+            continue
+        out.append(text[i])
+        i += 1
+    return "".join(out)
+
+
+def verify_in_log(mc_dir, needle):
+    """回读服务端日志，确认刚发出的公告行确实落地。
+
+    必须带重试：Paper 的日志 appender 是异步的，say 返回响应时日志行可能
+    尚未落盘（实测存在竞态）。返回 (True, 命中行) 或 (False, 失败原因)。
+    """
+    if not needle:
+        return None, "no-needle"
+    path = mc_dir + "/logs/latest.log"
+    last_err = None
+    for _attempt in range(1, LOG_TRIES + 1):
+        try:
+            with open(path, encoding="utf-8", errors="replace") as fh:
+                lines = fh.readlines()[-LOG_TAIL_LINES:]
+        except OSError as exc:
+            last_err = "log-unreadable:%s" % exc
+            time.sleep(LOG_INTERVAL)
+            continue
+        for line in reversed(lines):
+            if needle in strip_colors(line):
+                return True, line.strip()[:160]
+        time.sleep(LOG_INTERVAL)
+    return False, (last_err or
+                   "needle-not-found-in-last-%d-lines(after %d tries)"
+                   % (LOG_TAIL_LINES, LOG_TRIES))
+
+
+def selftest(mc_dir):
+    """只认证并跑一条 list 查询，不广播。"""
+    pw, port = read_cred(mc_dir)
+    if not pw:
+        return {"ok": False, "stage": "cred",
+                "error": "server.properties 无 rcon.password"}
+    out = rcon(port, pw, "list")
+    return {"ok": True, "stage": "selftest", "response": out.strip()}
+
+
+def send_say(mc_dir, message, needle):
+    """广播一条 say 并回读日志验证；返回结果字典（不抛业务异常）。"""
+    pw, port = read_cred(mc_dir)
+    if not pw:
+        return {"ok": False, "stage": "cred",
+                "error": "server.properties 无 rcon.password"}
+    resp = rcon(port, pw, "say " + message)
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
+def main(argv):
+    """脚本模式入口：argv[1] 为 base64(JSON) 单参数。"""
+    try:
+        cfg = json.loads(base64.b64decode(argv[1]).decode("utf-8"))
+    except Exception as exc:  # noqa: BLE001
+        print(json.dumps({"ok": False, "stage": "args",
+                          "error": str(exc)}, ensure_ascii=False))
+        return 2
+
+    mc_dir = cfg["mc_dir"]
+    mode = cfg["mode"]
+    message = cfg.get("message", "")
+    needle = cfg.get("needle", "")
+
+    try:
+        if mode == "selftest":
+            result = selftest(mc_dir)
+            print(json.dumps(result, ensure_ascii=False))
+            return 0 if result.get("ok") else 4
+
+        result = send_say(mc_dir, message, needle)
+        print(json.dumps(result, ensure_ascii=False))
+        return 0 if result.get("ok") else 3
+    except Fail as exc:
+        print(json.dumps({"ok": False, "stage": "rcon",
+                          "error": str(exc)}, ensure_ascii=False))
+        return 4
+    except Exception as exc:  # noqa: BLE001
+        print(json.dumps({"ok": False, "stage": "unknown",
+                          "error": "%s: %s" % (type(exc).__name__, exc)},
+                         ensure_ascii=False))
+        return 5
+
+
+if __name__ == "__main__":
+    sys.exit(main(sys.argv))
--- a/announce_stages.py
+++ b/announce_stages.py
@@ -1,6 +1,100 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce_stages.py."""
-import sys
-print("TODO")
-sys.exit(2)
+"""公告文案与配色 —— 全项目唯一的文案事实源。
+
+本模块被两处消费者共用，禁止各自复制文案（复制即漂移）：
+  1) announce.py        —— 操作机侧公告工具，人工或脚本触发（唯一公告通道）
+  2) announce_helper.py —— 目标机侧 RCON 发包器；needrestart 重启拦截器
+                           以模块方式导入同一份文案，用于系统安全更新前播报
+
+配色规则（AGENTS.md 规则0.24）：
+  充值/赞助类  -> 整条金色   §6
+  重启/维护类  -> 整条红色   §c
+  处罚类       -> 黄标签加粗 §e§l + 白色正文 §f（沿用本服原有样式，
+                  规则0.24 明令其他类型不得套用上述两色）
+
+维护文案内容沿用生产实发文案，并统一为整条红色；不传 note 时与旧行为
+逐字节一致，保证回归对照可复放。
+"""
+
+# ---- 颜色码（Minecraft 格式化码，单一事实源） ----
+RED = "\u00a7c"      # §c 红 —— 重启维护类
+GOLD = "\u00a76"     # §6 金 —— 充值赞助类
+BOLD = "\u00a7l"     # §l 加粗（不是颜色，但同样参与渲染）
+YELLOW = "\u00a7e"   # §e 黄 —— 处罚公告的标签色
+WHITE = "\u00a7f"    # §f 白 —— 处罚公告的正文色
+
+# ---- 维护公告三段式：stage -> 正文 ----
+MAINT_STAGES = {
+    "2min": "服务器将于 2 分钟后进行版本更新维护，届时会短暂重启；请提前回城/下线，避免损失。谢谢配合！",
+    "1min": "还有 1 分钟开始维护，请做好准备。",
+    "10s": "维护开始，服务器即将重启（约 1~2 分钟），马上回来！",
+}
+
+# ---- 段间等待秒数 ----
+# 发送顺序：T-2min -> sleep 60 -> T-1min -> sleep 50 -> T-10s -> sleep 10 -> 重启
+STAGE_GAPS = {
+    "2min": 60,
+    "1min": 50,
+    "10s": 10,
+}
+
+# 供调用方展示的固定发送顺序
+STAGE_ORDER = ("2min", "1min", "10s")
+
+
+def maintenance_message(stage, note=None):
+    """组装维护公告正文（含色码）。
+
+    note（可选）：本次维护的一句话说明，例如"修复已知 bug"。实现方式是把说明
+    插入到"版本更新维护"之后的括号里，而不是改写整段模板：不传 note 时输出与
+    历史版本逐字节相同。说明只影响包含该字样的 2min 段；1min/10s 段保持原样，
+    避免三段重复刷屏同一句话。
+    """
+    if stage not in MAINT_STAGES:
+        raise KeyError("未知维护阶段: %r（可选 %s）"
+                       % (stage, " / ".join(STAGE_ORDER)))
+    text = MAINT_STAGES[stage]
+    if note:
+        text = text.replace("版本更新维护", "版本更新维护（%s）" % str(note), 1)
+    return RED + BOLD + "[维护公告] " + RED + text
+
+
+def recharge_message(text):
+    """组装充值/赞助公告正文（整条金色）。"""
+    return GOLD + BOLD + "[赞助] " + GOLD + text
+
+
+def punish_message(text):
+    """组装处罚类公告正文（黄标签加粗 + 白正文）。
+
+    规则0.24 只固定了充值=金、维护=红两类，并要求其他类型"沿用原有样式、
+    不得套用上述两色"，因此处罚类保持本服历史样式。
+    """
+    return YELLOW + BOLD + "[封禁公告] " + WHITE + text
+
+
+def _plain(msg):
+    """去掉全部颜色/加粗码，得到用于日志回读匹配的纯文本。"""
+    for code in (RED, GOLD, BOLD, YELLOW, WHITE):
+        msg = msg.replace(code, "")
+    return msg
+
+
+def maintenance_payload(stage, note=None):
+    """返回 (含色码文案, 日志回读 needle)。
+
+    needle 必须由实际发出的文案派生：带 note 时若仍取 MAINT_STAGES 原文，
+    日志回读会匹配不上。纯文本前 20 个字符足以在最新日志里唯一定位该行。
+    """
+    msg = maintenance_message(stage, note)
+    return msg, _plain(msg)[:20]
+
+
+def recharge_payload(text):
+    """返回 (含色码文案, 日志回读 needle)。"""
+    return recharge_message(text), "[赞助] " + text[:20]
+
+
+def punish_payload(text):
+    """返回 (含色码文案, 日志回读 needle)。"""
+    return punish_message(text), "[封禁公告] " + text[:20]
--- a/taletown-brief.py
+++ b/taletown-brief.py
@@ -1,6 +1,220 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement taletown-brief.py."""
+"""童话镇 · 会话简报（只读）。
+
+新会话开工前跑一次，把「必须先知道的状态」压缩成一页：
+仓库状态 / 当前批次 / 最近变更 / 高优先级待办 / 索引新鲜度 / 写锁。
+
+纯本地只读：不联网、不写文件、不取锁、不碰服务器。
+
+用法:
+    python taletown-brief.py               # 本地简报（秒级）
+    python taletown-brief.py --with-lock   # 附带写锁状态（直读锁文件）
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
+
+
+def clip(text: str, n: int = CLIP) -> str:
+    """压平空白并截断，保证一页简报不被长行撑爆。"""
+    text = " ".join(text.split())
+    return text if len(text) <= n else text[: n - 1] + "…"
+
+
+def read(path: Path) -> str:
+    """读文本文件；不存在或不可读时返回空串（只读工具不因缺文件崩溃）。"""
+    try:
+        return path.read_text(encoding="utf-8", errors="replace")
+    except OSError:
+        return ""
+
+
+def sh(args: list[str], timeout: int = 20) -> str:
+    """执行只读命令并返回 stdout；失败一律返回空串（简报不阻塞）。"""
+    try:
+        proc = subprocess.run(
+            args, cwd=str(ROOT), capture_output=True, text=True,
+            encoding="utf-8", errors="replace", timeout=timeout,
+        )
+        return proc.stdout.strip()
+    except (OSError, subprocess.SubprocessError):
+        return ""
+
+
+# --- 提取器 ---------------------------------------------------------------
+
+def repo_state() -> tuple[str, str, str]:
+    """返回 (分支, 未提交改动数, HEAD 摘要)。"""
+    branch = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"]) or "?"
+    dirty = sh(["git", "status", "--porcelain"])
+    head = sh(["git", "log", "-1", "--format=%h %s"])
+    return branch, str(len(dirty.splitlines())) if dirty else "0", clip(head, 80)
+
+
+def batches(n: int = 3) -> list[str]:
+    """BATCH_BOARD「当前批次」段条目；该文件按时间倒序，顶部最新。"""
+    out: list[str] = []
+    inside = False
+    for line in read(ROOT / "BATCH_BOARD.md").splitlines():
+        if line.startswith("## "):
+            inside = "当前批次" in line
+            continue
+        if inside and line.startswith("### "):
+            out.append(clip(line[4:]))
+    return out[:n]
+
+
+def recent_changes(n: int = 3) -> list[str]:
+    """CHANGELOG 顶部 n 条（以 '## ' 开头的条目）。"""
+    return [clip(line[3:]) for line in
+            read(ROOT / "CHANGELOG.md").splitlines()
+            if line.startswith("## ")][:n]
+
+
+def todos(n: int = 5) -> list[str]:
+    """TODO「当前任务（优先级：高）」段内的未勾选项。"""
+    out: list[str] = []
+    inside = False
+    for line in read(ROOT / "TODO.md").splitlines():
+        if line.startswith("## "):
+            inside = "优先级：高" in line
+            continue
+        if inside and line.lstrip().startswith("- [ ]"):
+            out.append(clip(line.lstrip()[5:].strip()))
+    return out[:n]
+
+
+def index_note() -> str:
+    """读 sigmap 上下文元数据，给出一句新鲜度结论。"""
+    raw = read(ROOT / ".context" / "usage.json")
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
+LOCK_TARGETS = (
+    ("new", "新服 new"),
+    ("phy", "物理机 phy 43.226.129.88"),
+    ("hk2", "新香港机 hk2 191.40.37.52"),
+    ("old", "老服 old（已退役）"),
+)
+
+
+def parse_iso(ts: str) -> datetime | None:
+    """write-lock.ps1 用 PowerShell "o" 格式（7 位小数秒），Python 只吃到微秒。"""
+    try:
+        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", ts))
+    except ValueError:
+        return None
+
+
+def lock_state() -> list[str]:
+    """直读 .write.lock.<target>（与 write-lock.ps1 同一份数据，不起 PowerShell）。"""
+    now = datetime.now().astimezone()
+    out: list[str] = []
+    for target, label in LOCK_TARGETS:
+        lock = ROOT / f".write.lock.{target}"
+        if not lock.exists():
+            out.append(f"[{label}] FREE")
+            continue
+        try:
+            data = json.loads(lock.read_text(encoding="utf-8-sig"))
+        except (OSError, json.JSONDecodeError):
+            out.append(f"[{label}] ⚠️ 锁文件在但不可解析 —— 以 "
+                       f"`write-lock.ps1 status` 为准")
+            continue
+        holder = data.get("session", "?")
+        ttl = data.get("timeout_minutes", 30)
+        acquired = parse_iso(str(data.get("acquired_at", "")))
+        if acquired is None:
+            out.append(f"[{label}] HELD by {holder}"
+                       f"（acquired_at 不可解析，以脚本为准）")
+            continue
+        left = (acquired + timedelta(minutes=ttl) - now).total_seconds()
+        if left <= 0:
+            out.append(f"[{label}] EXPIRED — {holder} 已超 {ttl} 分钟，"
+                       f"可 acquire 或 force-release")
+        else:
+            out.append(f"[{label}] 🔴 HELD by {holder} — "
+                       f"剩余 {int(left // 60)} 分钟")
+    return out
+
+
+# --- 渲染 -----------------------------------------------------------------
+
+def main() -> int:
+    want_lock = "--with-lock" in sys.argv
+    lines: list[str] = []
+    now = datetime.now().strftime("%Y-%m-%d %H:%M")
+
+    lines.append(f"# 童话镇 · 会话简报 — {now}")
+    lines.append("")
+
+    branch, dirty, head = repo_state()
+    lines.append("## 仓库")
+    lines.append(f"分支 `{branch}` · 未提交改动 **{dirty}** 项 · HEAD `{head}`")
+    lines.append("")
+
+    lines.append("## 当前批次（BATCH_BOARD · 倒序，顶部最新）")
+    board = batches()
+    lines += ([f"{i}. {t}" for i, t in enumerate(board, 1)] if board
+              else ["（未读到批次条目）"])
+    lines.append("")
+
+    lines.append("## 最近变更（CHANGELOG 顶部）")
+    changes = recent_changes()
+    lines += [f"- {t}" for t in changes] if changes else ["（未读到 CHANGELOG 条目）"]
+    lines.append("")
+
+    lines.append("## 高优先级待办（TODO）")
+    pending = todos()
+    lines += [f"- {t}" for t in pending] if pending else ["（未读到高优先级待办）"]
+    lines.append("")
+
+    lines.append("## 索引")
+    lines.append(f"- {index_note()}")
+    lines.append("")
+
+    if want_lock:
+        lines.append("## 写锁（规则0.14 · 直读锁文件）")
+        lines.append("```")
+        lines.extend(lock_state())
+        lines.append("```")
+        lines.append("")
+
+    lines.append("## 开工前必读（AGENTS.md 强制清单）")
+    lines.append("- 规则0.5 → `PLUGIN_COMMAND_REGISTRY.md` **全文**"
+                 "（未读完禁止任何写操作）")
+    lines.append("- 规则0.22 → `SERVER_ARCHITECTURE_新服.md` + "
+                 "`INSTANCE_ALLOCATION_PLAN_*.md` + `instance_registry.json`")
+    lines.append("- 规则0.17/0.14 → 服务器变更先归批 `BATCH_BOARD.md`，"
+                 "再取写锁 `write-lock.ps1 acquire -Target phy|new`")
+    lines.append("- 规则0.6 → **禁 `/reload`**，一律 `systemctl restart mcserver`")
+
+    print("\n".join(lines))
+    return 0
+
+
+if __name__ == "__main__":
+    try:
+        sys.stdout.reconfigure(encoding="utf-8")
+    except (AttributeError, ValueError):
+        pass
+    sys.exit(main())
--- a/issue-inbox.py
+++ b/issue-inbox.py
@@ -1,6 +1,229 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement issue-inbox.py."""
+"""
+issue-inbox.py —— 服务器「待处理问题」聚合器（数据源，供网页面板只读展示）。
+
+三条设计约束：
+ 1. **只读聚合**：跑既有只读检查器，自己不做业务判断、不修复、不写生产；
+ 2. **文件即事实源**：产出 `_issue_inbox/issues.json`，面板只读；服务器侧不装
+    agent、不引第三方依赖；
+ 3. **去重与静默**：同一条按 fingerprint 记 first_seen/last_seen/status
+    （可标 已确认/暂不处理），语义参照 Alertmanager
+    （deduplicating / grouping / silencing）；
+ 4. **检查器不可达 ≠ 没问题**：任何检查器跑不起来，必须作为一条"待验"项
+    出现在清单里，绝不静默吞（规则0.20-1）。
+
+用法：
+  python issue-inbox.py                # 跑检查器并写出 _issue_inbox/issues.json
+  python issue-inbox.py --no-prod      # 跳过需要 SSH 的取证（仍出本地清单，
+                                       # 并标注覆盖面缺口）
+  python issue-inbox.py --upload       # 额外经 SSH 把清单上传到面板
+                                       # data/issues.json
+退出码：0 无待处理 ｜ 1 有待处理 ｜ 3 有检查器不可达
+"""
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
+OUT_DIR = os.path.join(ROOT, "_issue_inbox")
+STATE_FILE = os.path.join(OUT_DIR, "issue_state.json")
+ISSUES_FILE = os.path.join(OUT_DIR, "issues.json")
+TC_JSON = os.path.join(OUT_DIR, "ttc-consistency.json")
+PANEL_DATA_FILE = "/opt/mc-plugin-panel/data/issues.json"
+SEV_ORDER = {"严重": 0, "中": 1, "待验": 2, "信息": 3}
+
+
+def sha(*parts):
+    """把一组语义键压成稳定短指纹（用于跨轮去重，不承载状态）。"""
+    return hashlib.sha256("||".join(str(p) for p in parts).encode("utf-8")
+                          ).hexdigest()[:16]
+
+
+def run(cmd, timeout=300):
+    """只读子进程执行；返回 (exitcode, tail_text, err)。"""
+    try:
+        proc = subprocess.run(cmd, cwd=ROOT, shell=False, capture_output=True,
+                              text=True, timeout=timeout, encoding="utf-8",
+                              errors="replace")
+        return (proc.returncode, (proc.stdout or "")[-1500:],
+                (proc.stderr or "")[-400:])
+    except Exception as exc:  # noqa: BLE001
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def load_state():
+    """读上一轮状态；损坏时当作空表，不阻塞本轮产出。"""
+    if os.path.isfile(STATE_FILE):
+        try:
+            return json.load(io.open(STATE_FILE, encoding="utf-8"))
+        except Exception:  # noqa: BLE001
+            return {}
+    return {}
+
+
+def collect_ttc(no_prod):
+    """1) TTC 声明面门：跑检查器产 JSON 后读回条目。"""
+    cmd = [sys.executable, os.path.join(ROOT, "ttc-consistency.py"), "--json"]
+    if no_prod:
+        cmd.append("--no-prod")
+    rc, _out, err = run(cmd)
+    items, coverage = [], []
+    try:
+        doc = json.load(io.open(TC_JSON, encoding="utf-8"))
+    except Exception as exc:  # noqa: BLE001
+        return [], [], ("ttc-consistency 无产出（rc=%s）：%s / %s"
+                        % (rc, str(exc)[:80], err[:120]))
+    for entry in doc.get("issues", []):
+        if entry.get("severity") in ("严重", "中"):
+            items.append({
+                "sev": entry["severity"], "src": "ttc-consistency",
+                "code": entry.get("id", ""), "title": entry.get("summary", ""),
+                "cmd": entry.get("evidence_cmd", ""),
+                "fix": entry.get("suggested_action", ""),
+                "fp": sha("ttc", entry.get("id"),
+                          re.sub(r"\d+", "N", entry.get("summary", ""))),
+            })
+    if rc == 3:
+        return items, [], "生产不可达：TTC 门只出了本地结论"
+    coverage.append("TTC 声明面（命令/权限/版本/模块计数/开关键/启动WARN）")
+    # 面板四处静态副本由 ttc-consistency 的 C8~C11 承担；此前这些副本在任何
+    # 机器门里都看不见，属于"检测不自动下发 + 全靠人记"的盲区。
+    if (any(i.get("code", "").startswith(("C8", "C9", "C10", "C11"))
+            for i in items) or not no_prod):
+        coverage.append("面板静态副本（表单路径/参数 effect/命令叠加层/"
+                        "硬编码 jar 常量，C8~C11）")
+    return items, coverage, None
+
+
+def collect_generic(name, script, must_zero=True):
+    """2/3) 通用检查器：只看退出码 + 摘关键行（脚本不存在也算缺口）。"""
+    path = os.path.join(ROOT, script)
+    if not os.path.isfile(path):
+        return [], "%s 不存在" % script
+    rc, out, err = run([sys.executable, path], timeout=420)
+    if rc == 0:
+        return [], None
+    lines = [ln.strip() for ln in out.splitlines()
+             if ln.strip() and not ln.startswith("==")]
+    tail = " ; ".join(lines[-4:])[:600] or err[:300]
+    item = {
+        "sev": "严重" if rc >= 2 else "中", "src": script,
+        "code": "exit=%s" % rc,
+        "title": "%s 判定未通过（退出码 %s）" % (name, rc),
+        "cmd": "python %s" % script,
+        "fix": "按下方摘要逐条处置后复跑至退出码 0",
+        "fp": sha(script, name), "detail": tail,
+    }
+    return [item], None
+
+
+def main():
+    parser = argparse.ArgumentParser()
+    parser.add_argument("--no-prod", action="store_true")
+    parser.add_argument("--upload", action="store_true")
+    args = parser.parse_args()
+
+    items, coverage, gaps = [], [], []
+    ttc, cov, err = collect_ttc(args.no_prod)
+    items += ttc
+    coverage += cov
+    if err:
+        gaps.append(err)
+    for name, script in (("网页面板防漂移", "panel-check.py"),
+                         ("架构一致性", "verify-architecture.py")):
+        got, gap = collect_generic(name, script)
+        items += got
+        if gap:
+            gaps.append("%s：%s" % (script, gap))
+        else:
+            coverage.append(name)
+    if args.no_prod:
+        gaps.append("本轮 --no-prod：生产只读取证未做，覆盖面低于实际")
+
+    state = load_state()
+    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+    seen = set()
+    for item in items:
+        key = item["fp"]
+        seen.add(key)
+        prev = state.get(key)
+        item["first_seen"] = (prev["first_seen"]
+                              if prev and prev.get("first_seen") else now)
+        item["last_seen"] = now
+        item["status"] = (prev or {}).get("status", "待处理")
+        item["times"] = ((prev or {}).get("times", 0) if prev else 0) + 1
+        state[key] = {"first_seen": item["first_seen"], "last_seen": now,
+                      "status": item["status"], "times": item["times"],
+                      "title": item["title"]}
+
+    # 已消失的问题保留 30 天记录，便于回看；超期才清理。
+    cutoff = (dt.datetime.now() - dt.timedelta(days=30)
+              ).strftime("%Y-%m-%d %H:%M:%S")
+    for key in list(state.keys()):
+        if key not in seen and state[key].get("last_seen", "") < cutoff:
+            state.pop(key)
+
+    open_items = [i for i in items if i["status"] != "暂不处理"]
+    open_items.sort(key=lambda i: (SEV_ORDER.get(i["sev"], 9), i["title"]))
+    doc = {
+        "generated_at": now,
+        "generator": "issue-inbox.py（只读聚合）",
+        "coverage": coverage,
+        "gaps": gaps,
+        "counts": {
+            "open": len(open_items),
+            "by_sev": {sev: sum(1 for i in open_items if i["sev"] == sev)
+                       for sev in ("严重", "中", "待验")},
+        },
+        "open_count": len(open_items),
+        "how_to_refresh": "python issue-inbox.py --upload",
+        "not_covered": ["MC 进程内部 tick 归因（需 spark）",
+                        "插件运行时异常（除 TTC 启动期）",
+                        "磁盘/备份新鲜度", "玩家投诉（游戏内）"],
+        "issues": open_items,
+    }
+    os.makedirs(OUT_DIR, exist_ok=True)
+    io.open(ISSUES_FILE, "w", encoding="utf-8").write(
+        json.dumps(doc, ensure_ascii=False, indent=2))
+    io.open(STATE_FILE, "w", encoding="utf-8").write(
+        json.dumps(state, ensure_ascii=False, indent=2))
+    print("生成 %s：%d 条待处理（严重%d/中%d），覆盖面=%s，缺口=%s"
+          % (ISSUES_FILE, len(open_items),
+             doc["counts"]["by_sev"]["严重"], doc["counts"]["by_sev"]["中"],
+             len(coverage), len(gaps)))
+    for item in open_items[:14]:
+        print("  [%s|%s] %s"
+              % (item["sev"], item["src"], item["title"][:88]))
+
+    if args.upload:
+        sys.path.insert(0, ROOT)
+        from announce import connect  # 唯一 SSH 实现（公钥优先，口令不外显）
+        cli = connect("phy")
+        sftp = cli.open_sftp()
+        tmp = PANEL_DATA_FILE + ".b177tmp"
+        sftp.put(ISSUES_FILE, tmp)
+        try:
+            sftp.posix_rename(tmp, PANEL_DATA_FILE)  # 原子替换，避免半截文件
+        except Exception:  # noqa: BLE001
+            _in, out, _err2 = cli.exec_command(
+                "mv -f %s %s" % (tmp, PANEL_DATA_FILE), timeout=30)
+            out.read()
+        stat = sftp.stat(PANEL_DATA_FILE)
+        sftp.close()
+        print("已上传 → %s（远端字节=%s）" % (PANEL_DATA_FILE, stat.st_size))
+        cli.close()
+
+    if gaps:
+        return 3
+    return 1 if open_items else 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
````

### report.md

````markdown
# 候选验证摘要

## 自动检查

## 2. 根因

task 全量脚本按 task.md 实现

## 4.1 API 影响

- `announce.py`：删除=无；签名变更=无；新增=['add_known_host_keys', 'build_message', 'connect', 'exec_helper', 'main']
- `announce_helper.py`：删除=无；签名变更=无；新增=['Fail', 'java_unescape', 'main', 'rcon', 'read_cred', 'selftest', 'send_say', 'strip_colors', 'verify_in_log']
- `announce_stages.py`：删除=无；签名变更=无；新增=['maintenance_message', 'maintenance_payload', 'punish_message', 'punish_payload', 'recharge_message', 'recharge_payload']
- `invariants.py`：删除=无；签名变更=无；新增=['dup_long_lines', 'glob_py', 'i1', 'i10', 'i11', 'i2', 'i3', 'i4', 'i5', 'i6', 'i7', 'i8', 'i9', 'load_cfg', 'main', 'pack_files', 'res', 'run', 's_to_step_gap', 'scan_hardcoded_dates', 'secret_values', 'selftest', 'skip', 'sync_policy']
- `issue-inbox.py`：删除=无；签名变更=无；新增=['collect_generic', 'collect_ttc', 'load_state', 'main', 'run', 'sha']
- `taletown-brief.py`：删除=无；签名变更=无；新增=['batches', 'clip', 'index_note', 'lock_state', 'main', 'parse_iso', 'read', 'recent_changes', 'repo_state', 'sh', 'todos']

## 5. 验证（正确性阶梯）

| 级别 | 检查 | 结果 | 读数 |
|---|---|---|---|
| L1 | 目标测试 rc=0 | PASS | rc=0 elapsed=2.1s |
| L1 | 测试文件未被修改 | PASS | bad=[] |
| L6 | 无未说明的新增文件 | PASS | new=[] allowed=[] |
| L6 | 无删除文件 | PASS | deleted=[] |
| L0 | 源码有改动 | PASS | files=7 +1699/-35 |
| L6 | 改动范围可解释 | PASS | extra=[] |
| L3 | 基线为红（测试是有效 oracle） | PASS | init_rc=1 |
| L2 | 受影响测试 rc=0 | N-A | 与目标测试同命令，已由 L1 覆盖 |
| L4 | 规格测试 rc=0 | N-A | 未提供 --spec-cmd |
| L5 | 对抗验证 rc=0 | N-A | 未提供 --adversary-cmd |
| L7 | 独立签收 accept | N-A | 未提供 --signoff-file |
| L6 | 公开 API 未破坏 | PASS | breaking=[] |
| L6 | 跨文件引用完整 | PASS | broken=[] |
| L6 | 回滚自包含 | PASS | reverse_lines=1772 |

- 实际运行：10 项；未运行：4 项；失败：0 项。

**未验证项（N-A，不代表通过）**

- L2 受影响测试 rc=0：与目标测试同命令，已由 L1 覆盖
- L4 规格测试 rc=0：未提供 --spec-cmd
- L5 对抗验证 rc=0：未提供 --adversary-cmd
- L7 独立签收 accept：未提供 --signoff-file

目标测试输出尾部：

```text
[PASS] invariants.py lines=511 min=240
  [PASS] announce.py lines=288 min=150
  [PASS] announce_helper.py lines=205 min=100
  [PASS] announce_stages.py lines=76 min=40
  [PASS] taletown-brief.py lines=178 min=100
  [PASS] issue-inbox.py lines=206 min=90
  [PASS] compileall
  [PASS] invariants selftest rc=0
{
 "group": "task",
 "workspace": "workspace",
 "failed": 0,
 "fails": [],
 "solved": true,
 "defects": 0
}
```

## 6. 回滚（自包含）

在工作区执行以下反向补丁即可回到修复前；不依赖批次备份。

```diff
--- b/_p1c_full_result.json
+++ a/_p1c_full_result.json
@@ -1,8 +1,16 @@
 {
   "group": "task",
   "workspace": "workspace",
+  "failed": 7,
+  "fails": [
+    "invariants.py",
+    "announce.py",
+    "announce_helper.py",
+    "announce_stages.py",
+    "taletown-brief.py",
+    "issue-inbox.py",
+    "invariants selftest"
+  ],
+  "solved": false,
+  "defects": 7
-  "failed": 0,
-  "fails": [],
-  "solved": true,
-  "defects": 0
 }
--- b/announce.py
+++ a/announce.py
@@ -1,337 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement announce.py."""
-"""
-全项目唯一公告脚本 —— 技术债收敛产物。
-
-背景：此前公告发送没有唯一实现，11 个脚本各写各的内联 RCON 客户端，健壮性
-参差：
-  ① 早期版 `buf[8:-2]` 假设一次 recv 收全 + 完全不校验认证 ⇒ 失败时静默返回空，
-     脚本照样打印"发出去了"，命令实际未执行（2026-09-11 整箱重启公告未送达事故）。
-  ② 为此写的共享库 rcon_lib.py 零引用＝死代码，且自带 Java 属性转义坑。
-  ③ 较新代内联脚本加了认证校验但仍内联、口令来源不统一。
-本脚本把上述缺陷一次性固化修掉，并内置服主配色设定（AGENTS.md 规则0.24）。
-
-五条硬保证
-  1. 认证必须校验      —— 响应 id/type 不符即判定失败并非零退出，绝不静默
-  2. 长度前缀循环收满  —— 由 announce_helper.rcon 承担，不假设一次收全
-  3. 凭据只在目标机取用 —— 远端 helper 读 server.properties 并还原 Java
-                          属性转义；口令不落盘、不回显、不出机、不进 argv
-  4. 全链路超时        —— socket 超时 + 远端 `timeout` 包裹（规则0.15）
-  5. 发送后回读日志验证 —— 确认广播行真的出现在服务端日志里（规则0.20#4）
-
-用法
-  # 维护公告三段式（T-2min / T-1min / T-10s；整条红色 §c）
-  python announce.py maintenance --stage 2min
-  python announce.py maintenance --stage 1min
-  python announce.py maintenance --stage 10s
-
-  # 充值/赞助公告（整条金色 §6）
-  python announce.py recharge --text "Steve 开通永久VIP!"
-  python announce.py recharge --text "Steve 充值成功,获得180点券!"
-
-  # 处罚类公告（封禁/处罚；黄标签 + 白正文，规则0.24 沿用原样式）
-  python announce.py punish --text "玩家 xxx 因使用作弊程序已被永久封禁。"
-
-  # 链路自检（只认证 + 跑一条 list 查询，不广播）
-  python announce.py --selftest
-
-  # 只看将要发出什么（不发送）
-  python announce.py maintenance --stage 1min --dry-run
-
-参数
-  --target phy|new|test  目标机（默认 phy=物理机生产 / new=雨云测试机 /
-                         test=雨云镇江测试沙箱，非生产）
-  --stage STAGE          维护阶段（maintenance 必填）
-  --text TEXT            公告正文（recharge / punish 必填）
-  --note NOTE            维护说明，插入 2min 段括号内（可选）
-  --selftest             只验证链路，不广播
-  --dry-run              打印将要广播的内容，不实际发送
-
-颜色设定（AGENTS.md 规则0.24，类型为必填参数故不可能串色）
-  充值类 → 整条金色 §6      重启维护类 → 整条红色 §c
-  处罚类 → 黄标签 §e§l + 白正文 §f
-
-安全说明
-  - 远端参数以 base64(JSON) 单参数传递，命令行中只有 [A-Za-z0-9+/=]，
-    不存在 shell 注入面；远端临时文件名为随机串，避免可预测路径被抢占
-  - SSH 主机密钥：已在 known_hosts 中则严格校验（RejectPolicy）；
-    首次接触按 TOFU 拒绝并明示登记方法，绝不自动接受
-  - 本脚本经 RCON 原生协议发送，不经过任何 shell ⇒ 文案里的 ASCII `!`
-    无需转义，早期"文案含 ! 导致公告发不出"的问题在本路径下不存在
-"""
-import base64
-import io
-import json
-import os
-import re
-import secrets
 import sys
+print("TODO")
+sys.exit(2)
-
-HERE = os.path.dirname(os.path.abspath(__file__))
-CFG_PATH = os.path.join(HERE, "panel_config.json")
-
-# 目标机 -> (panel_config.json servers 键, 服务端目录)
-TARGETS = {
-    "phy": ("newphy", "/data/mcserver"),
-    "new": ("new", "/data/mcserver"),
-    # 雨云镇江测试沙箱（前置验证机，非生产）
-    "test": ("test", "/data/mcserver"),
-}
-
-# 文案与配色单一事实源在 announce_stages.py（重启拦截器与本工具共用同一份，
-# 禁止各自复制文案：复制即漂移）。
-sys.path.insert(0, HERE)
-from announce_stages import (MAINT_STAGES, RED, GOLD, BOLD, YELLOW, WHITE,  # noqa: E402
-                             maintenance_payload, recharge_message,
-                             punish_payload)
-
-# 远端发包器单一实现是 announce_helper.py：本工具把它上传到目标机 /tmp 以脚本
-# 模式执行；目标机侧 needrestart 重启拦截器以模块方式导入同一份代码，故全项目
-# 只有一份 RCON 实现。
-with io.open(os.path.join(HERE, "announce_helper.py"), encoding="utf-8") as _fh:
-    REMOTE_HELPER = _fh.read()
-
-
-def _paramiko():
-    """延迟导入 paramiko：--dry-run / build_message 等纯本地路径不依赖它。"""
-    import paramiko  # noqa: PLC0415
-    return paramiko
-
-
-def _known_hosts_name(host, port):
-    """known_hosts 中非 22 端口的条目写作 [host]:port。"""
-    return host if int(port) == 22 else "[%s]:%d" % (host, int(port))
-
-
-def add_known_host_keys(client, host, port):
-    """自行按 utf-8-sig 解析 ~/.ssh/known_hosts 后逐条登记，返回登记条数。
-
-    为什么不用 paramiko 自带的 load_host_keys()/load_system_host_keys()：
-      ① 它们用区域编码（本机 GBK）打开文件，而 Windows 侧 known_hosts 带
-         UTF-8 BOM ⇒ UnicodeDecodeError（实测两个脚本都在这一步崩，即"唯一
-         公告通道"当时根本发不出公告）；
-      ② 非 22 端口在文件里以 [host]:port 形式存储，只按裸主机名匹配会漏掉。
-    本函数只做"解析并登记"，仍然严格 RejectPolicy，不引入 AutoAddPolicy。
-    """
-    paramiko = _paramiko()
-    path = os.path.expanduser("~/.ssh/known_hosts")
-    name = _known_hosts_name(host, port)
-    key_types = {
-        "ssh-ed25519": paramiko.Ed25519Key,
-        "ssh-rsa": paramiko.RSAKey,
-        "ecdsa-sha2-nistp256": paramiko.ECDSAKey,
-    }
-    count = 0
-    if not os.path.exists(path):
-        return 0
-    with open(path, encoding="utf-8-sig", errors="replace") as fh:
-        for raw in fh:
-            parts = raw.split()
-            if len(parts) < 3 or parts[0].startswith("#"):
-                continue
-            keytype, blob = parts[1], parts[2]
-            names = parts[0].split(",")
-            if name not in names and host not in names:
-                continue
-            klass = key_types.get(keytype)
-            if klass is None:
-                continue
-            try:
-                client.get_host_keys().add(
-                    name, keytype, klass(data=base64.b64decode(blob)))
-                count += 1
-            except Exception:  # noqa: BLE001
-                pass
-    return count
-
-
-def connect(target):
-    """SSH 连接；主机密钥严格校验（RejectPolicy），公钥优先、口令兜底。
-
-    不采用 AutoAddPolicy —— 自动接受未知主机密钥会为中间人攻击留门。
-    不在 known_hosts 时直接拒绝并给出登记方法。
-    """
-    paramiko = _paramiko()
-    key = TARGETS[target][0]
-    if not os.path.isfile(CFG_PATH):
-        raise SystemExit("凭据文件缺失: %s（需要 servers.%s.ssh 段）"
-                         % (CFG_PATH, key))
-    with open(CFG_PATH, encoding="utf-8") as fh:
-        cfg = json.load(fh)["servers"][key]["ssh"]
-
-    host, port = cfg["host"], int(cfg["port"])
-
-    cli = paramiko.SSHClient()
-    if add_known_host_keys(cli, host, port) == 0:
-        # 系统级 known_hosts 里可能有（少见）；能命中就继续，否则按防中间人拒绝
-        try:
-            cli.load_system_host_keys()
-        except Exception:  # noqa: BLE001
-            pass
-    hk_name = _known_hosts_name(host, port)
-    if cli.get_host_keys().lookup(hk_name) is None:
-        raise SystemExit(
-            "[拒绝] %s 不在 known_hosts，出于防中间人考虑不做自动接受。\n"
-            "        首次使用请先核对指纹并登记，例如：\n"
-            "          ssh-keyscan -p %d %s >> ~/.ssh/known_hosts\n"
-            "        （登记后本脚本按 RejectPolicy 严格校验主机密钥）"
-            % (hk_name, port, host))
-
-    cli.set_missing_host_key_policy(paramiko.RejectPolicy())
-
-    attempts = []
-    key_file = os.path.expanduser("~/.ssh/id_ed25519")
-    if os.path.exists(key_file):
-        attempts.append({"key_filename": key_file})
-    attempts.append({"password": cfg["password"]})
-    last = None
-    for kw in attempts:
-        try:
-            cli.connect(host, port=port, username=cfg["user"], timeout=15,
-                        banner_timeout=20, auth_timeout=15, allow_agent=False,
-                        look_for_keys=False, **kw)
-            return cli
-        except Exception as exc:  # noqa: BLE001
-            last = exc
-            sys.stderr.write("连接尝试失败(%s): %s\n"
-                             % ("公钥" if "key_filename" in kw else "口令", exc))
-    raise SystemExit("SSH 连接失败: %s" % last)
-
-
-def exec_helper(cli, mc_dir, mode, message="", needle=""):
-    """上传 helper → 执行（timeout 包裹）→ 立即删除（规则0.15）。
-
-    参数以单个 base64(JSON) 传递，命令行内只出现 [A-Za-z0-9+/=]，无 shell
-    注入面。远端文件名为随机串，避免可预测路径被抢占/替换。
-    """
-    blob = base64.b64encode(json.dumps({
-        "mc_dir": mc_dir, "mode": mode, "message": message, "needle": needle,
-    }).encode("utf-8")).decode("ascii")
-
-    remote_name = "_announce_%s.py" % secrets.token_hex(8)
-    remote_path = "/tmp/" + remote_name
-
-    # 白名单守卫：进入 shell 命令的两个插值只允许安全字符集（其余一律拒绝）。
-    # 这是"命令行注入面为零"的可机器校验证据，勿删。
-    if not re.fullmatch(r"[A-Za-z0-9_.]+", remote_name):
-        raise SystemExit("内部错误：临时文件名含非白名单字符")
-    if not re.fullmatch(r"[A-Za-z0-9+/=]*", blob):
-        raise SystemExit("内部错误：参数编码含非白名单字符")
-    if not re.fullmatch(r"[A-Za-z0-9_/.-]+", mc_dir):
-        raise SystemExit("内部错误：服务端目录含非白名单字符")
-
-    sftp = cli.open_sftp()
-    try:
-        with sftp.open(remote_path, "w") as fh:
-            fh.write(REMOTE_HELPER)
-    finally:
-        sftp.close()
-
-    cmd = ("cd /tmp && timeout 45 python3 %s %s 2>&1; rc=$?; rm -f %s; exit $rc"
-           % (remote_name, blob, remote_path))
-    _, out, _err = cli.exec_command(cmd, timeout=70)
-    return out.read().decode("utf-8", "replace").strip()
-
-
-def build_message(kind, stage, text, note=""):
-    """按公告类型组装文案，返回 (含色码文案, 日志 needle)。"""
-    if kind == "maintenance":
-        if stage not in MAINT_STAGES:
-            raise SystemExit("维护公告必须指定 --stage，可选: %s"
-                             % " / ".join(MAINT_STAGES))
-        return maintenance_payload(stage, note)
-    if kind == "recharge":
-        if not text:
-            raise SystemExit("充值公告必须提供 --text")
-        return recharge_message(text), "[赞助] " + text[:20]
-    if kind == "punish":
-        if not text:
-            raise SystemExit("处罚公告必须提供 --text")
-        return punish_payload(text)
-    raise SystemExit("未知公告类型: %r（仅支持 maintenance / recharge / punish）"
-                     % kind)
-
-
-def main(argv):
-    target, kind, stage, text, note = "phy", None, None, "", ""
-    selftest = dry = False
-
-    rest = list(argv)
-    while rest:
-        arg = rest.pop(0)
-        if arg == "--target":
-            target = rest.pop(0)
-        elif arg == "--stage":
-            stage = rest.pop(0)
-        elif arg == "--text":
-            text = rest.pop(0)
-        elif arg == "--note":
-            note = rest.pop(0)
-        elif arg == "--selftest":
-            selftest = True
-        elif arg == "--dry-run":
-            dry = True
-        elif arg.startswith("-"):
-            raise SystemExit("未知参数: %s" % arg)
-        elif kind is None:
-            kind = arg
-        else:
-            raise SystemExit("多余参数: %s" % arg)
-
-    if target not in TARGETS:
-        raise SystemExit("未知目标机: %s（可选 %s）"
-                         % (target, " / ".join(TARGETS)))
-    mc_dir = TARGETS[target][1]
-
-    if not selftest and kind is None:
-        raise SystemExit("必须指定公告类型（maintenance / recharge / punish）"
-                         "——类型决定配色，不可省略")
-
-    if selftest:
-        message, needle = "", ""
-        print("== 链路自检（不广播）: target=%s ==" % target)
-    else:
-        message, needle = build_message(kind, stage, text, note)
-        print("== 公告发送: target=%s type=%s%s =="
-              % (target, kind, (" stage=" + stage) if stage else ""))
-        if note:
-            print("说明(note): %s" % note)
-        print("文案(含色码): %s" % message)
-        print("文案(渲染后): %s"
-              % message.replace(RED, "").replace(GOLD, "").replace(BOLD, "")
-                       .replace(YELLOW, "").replace(WHITE, ""))
-        if dry:
-            print("\n[dry-run] 未实际发送。")
-            return 0
-
-    cli = connect(target)
-    try:
-        raw = exec_helper(cli, mc_dir, "selftest" if selftest else "send",
-                          message, needle)
-    finally:
-        cli.close()
-
-    line = raw.splitlines()[-1] if raw else ""
-    try:
-        result = json.loads(line)
-    except Exception:  # noqa: BLE001
-        print("!! 远端返回无法解析（可能超时，或残留进程；按规则0.15 请核查 "
-              "/tmp）:\n%s" % raw[:600])
-        return 9
-
-    if result.get("ok"):
-        if selftest:
-            print("链路 OK —— 认证通过，list 返回: %s" % result.get("response"))
-        else:
-            print("发送 OK —— 已回读日志确认落地")
-            print("日志行: %s" % result.get("detail"))
-        return 0
-
-    print("!! 失败 stage=%s error=%s"
-          % (result.get("stage"), result.get("error") or result.get("detail")))
-    if result.get("stage") == "send" and result.get("response"):
-        print("   （服务器有响应但日志未匹配，请人工核对 latest.log）")
-    return 1
-
-
-if __name__ == "__main__":
-    sys.exit(main(sys.argv[1:]))
--- b/announce_helper.py
+++ a/announce_helper.py
@@ -1,241 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement announce_helper.py."""
-"""目标机侧 RCON 发包器 —— 全项目唯一 RCON 实现。
-
-两种使用方式（同一份代码，禁止复制出第二份）：
-  1) 被 announce.py 上传到目标机 /tmp，以「脚本模式」执行：
-        python3 announce_helper.py <base64(JSON)>
-     入参 JSON: {"mc_dir": "...", "mode": "selftest|send",
-                 "message": "...", "needle": "..."}
-     最后一行输出 JSON 结果；
-     退出码 0=成功 / 2=入参 / 3=未落地 / 4=RCON / 5=未知
-  2) 常驻目标机 /opt/mcserver/，由 needrestart 重启拦截器以「模块模式」导入：
-        import announce_helper
-        announce_helper.send_say(mc_dir, message, needle)
-
-五条硬保证：
-  1. 认证必须校验      —— 响应 id/type 不符即判失败，绝不静默返回空
-  2. 长度前缀循环收满  —— 先读 4 字节长度再循环 recv，不假设一次收全
-  3. 凭据只在目标机取用 —— 读本机 server.properties 并还原 Java 属性转义；
-                          口令不落盘、不回显、不出机、不进 argv
-  4. 全链路超时        —— socket 超时 12s；日志回读重试有界（≤7 次）
-  5. 发送后回读日志验证 —— 确认广播行真的出现在服务端日志里
-
-历史缺陷（本实现固化的原因）：
-  早期版本用 buf[8:-2] 假设一次 recv 收全，且不校验认证 ⇒ 失败时静默返回空，
-  脚本照样打印"发出去了"，命令实际未执行（整箱重启公告未送达事故）。
-"""
-import base64
-import json
-import socket
-import struct
 import sys
+print("TODO")
+sys.exit(2)
-import time
-
-# socket 读写超时（秒）。远端调用方另有 timeout 45 包裹本进程。
-SOCK_T = 12
-# 日志回读参数：最多尝试次数、每次间隔秒数、只扫最新 N 行
-LOG_TRIES = 7
-LOG_INTERVAL = 0.4
-LOG_TAIL_LINES = 300
-
-
-class Fail(Exception):
-    """RCON 协议层面的失败（连接、认证、响应校验）。"""
-
-
-def java_unescape(s):
-    """还原 Java .properties 转义：\\: \\= \\# \\! \\\\ 以及 \\uXXXX。
-
-    server.properties 里的口令常含这些转义（例如冒号、等号），直接当明文用
-    会导致认证失败。只做标准转义，不猜测其他方言。
-    """
-    out, i = [], 0
-    while i < len(s):
-        ch = s[i]
-        if ch == "\\" and i + 1 < len(s):
-            nxt = s[i + 1]
-            if nxt == "u" and i + 5 < len(s):
-                try:
-                    out.append(chr(int(s[i + 2:i + 6], 16)))
-                    i += 6
-                    continue
-                except ValueError:
-                    pass
-            if nxt in "\\:=#!":
-                out.append(nxt)
-                i += 2
-                continue
-        out.append(ch)
-        i += 1
-    return "".join(out)
-
-
-def read_cred(mc_dir):
-    """从本机 server.properties 读取 rcon 口令与端口。
-
-    返回值只在内存中持有并直接用于本机回环认证，绝不写入文件、绝不回显、
-    绝不进入命令行参数（ps 看不到）。
-    """
-    pw, port = None, 25575
-    path = mc_dir + "/server.properties"
-    with open(path, encoding="utf-8", errors="replace") as fh:
-        for raw in fh:
-            line = raw.strip()
-            if line.startswith("rcon.password="):
-                pw = java_unescape(line[len("rcon.password="):])
-            elif line.startswith("rcon.port="):
-                port = int(line[len("rcon.port="):].strip())
-    return pw, port
-
-
-def _recv_exact(sock, n):
-    """循环收满 n 字节；对端提前关闭即报错（不静默返回半包）。"""
-    buf = b""
-    while len(buf) < n:
-        chunk = sock.recv(n - len(buf))
-        if not chunk:
-            raise Fail("连接在读包过程中被关闭")
-        buf += chunk
-    return buf
-
-
-def _pack(rid, typ, payload):
-    body = struct.pack("<ii", rid, typ) + payload.encode("utf-8") + b"\x00\x00"
-    return struct.pack("<i", len(body)) + body
-
-
-def _recv_packet(sock):
-    """读一个 RCON 包：4 字节长度 + 循环收满包体 + 解析 id/type/载荷。"""
-    n = struct.unpack("<i", _recv_exact(sock, 4))[0]
-    if n < 10 or n > (1 << 20):
-        raise Fail("包长度异常: %d" % n)
-    buf = _recv_exact(sock, n)
-    rid, typ = struct.unpack("<ii", buf[:8])
-    return rid, typ, buf[8:-2]
-
-
-def rcon(port, pw, cmd, req_id=2):
-    """执行一条 RCON 命令：认证（必须校验）→ 发送 → 校验请求 id → 返回载荷。"""
-    sock = socket.create_connection(("127.0.0.1", port), timeout=SOCK_T)
-    sock.settimeout(SOCK_T)
-    try:
-        # ---- 认证 ----
-        sock.sendall(_pack(1, 3, pw))
-        rid, typ, _ = _recv_packet(sock)
-        if rid == -1 or typ != 2:
-            raise Fail("RCON 认证失败(id=%s type=%s)" % (rid, typ))
-        # ---- 发命令 ----
-        sock.sendall(_pack(req_id, 2, cmd))
-        rid2, _typ2, payload = _recv_packet(sock)
-        if rid2 != req_id:
-            raise Fail("响应请求id不符(期望%s 实收%s)" % (req_id, rid2))
-        return payload.decode("utf-8", "replace")
-    finally:
-        try:
-            sock.close()
-        except OSError:
-            pass
-
-
-def strip_colors(text):
-    """删除 §x 两字符格式码，得到用于匹配的纯文本。"""
-    out, i = [], 0
-    while i < len(text):
-        if text[i] == "\u00a7" and i + 1 < len(text):
-            i += 2
-            continue
-        out.append(text[i])
-        i += 1
-    return "".join(out)
-
-
-def verify_in_log(mc_dir, needle):
-    """回读服务端日志，确认刚发出的公告行确实落地。
-
-    必须带重试：Paper 的日志 appender 是异步的，say 返回响应时日志行可能
-    尚未落盘（实测存在竞态）。返回 (True, 命中行) 或 (False, 失败原因)。
-    """
-    if not needle:
-        return None, "no-needle"
-    path = mc_dir + "/logs/latest.log"
-    last_err = None
-    for _attempt in range(1, LOG_TRIES + 1):
-        try:
-            with open(path, encoding="utf-8", errors="replace") as fh:
-                lines = fh.readlines()[-LOG_TAIL_LINES:]
-        except OSError as exc:
-            last_err = "log-unreadable:%s" % exc
-            time.sleep(LOG_INTERVAL)
-            continue
-        for line in reversed(lines):
-            if needle in strip_colors(line):
-                return True, line.strip()[:160]
-        time.sleep(LOG_INTERVAL)
-    return False, (last_err or
-                   "needle-not-found-in-last-%d-lines(after %d tries)"
-                   % (LOG_TAIL_LINES, LOG_TRIES))
-
-
-def selftest(mc_dir):
-    """只认证并跑一条 list 查询，不广播。"""
-    pw, port = read_cred(mc_dir)
-    if not pw:
-        return {"ok": False, "stage": "cred",
-                "error": "server.properties 无 rcon.password"}
-    out = rcon(port, pw, "list")
-    return {"ok": True, "stage": "selftest", "response": out.strip()}
-
-
-def send_say(mc_dir, message, needle):
-    """广播一条 say 并回读日志验证；返回结果字典（不抛业务异常）。"""
-    pw, port = read_cred(mc_dir)
-    if not pw:
-        return {"ok": False, "stage": "cred",
-                "error": "server.properties 无 rcon.password"}
-    resp = rcon(port, pw, "say " + message)
-    verified, detail = verify_in_log(mc_dir, needle)
-    return {
-        "ok": bool(verified),
-        "stage": "send",
-        "response": resp.strip(),
-        "delivery_verified": verified,
-        "detail": detail,
-    }
-
-
-def main(argv):
-    """脚本模式入口：argv[1] 为 base64(JSON) 单参数。"""
-    try:
-        cfg = json.loads(base64.b64decode(argv[1]).decode("utf-8"))
-    except Exception as exc:  # noqa: BLE001
-        print(json.dumps({"ok": False, "stage": "args",
-                          "error": str(exc)}, ensure_ascii=False))
-        return 2
-
-    mc_dir = cfg["mc_dir"]
-    mode = cfg["mode"]
-    message = cfg.get("message", "")
-    needle = cfg.get("needle", "")
-
-    try:
-        if mode == "selftest":
-            result = selftest(mc_dir)
-            print(json.dumps(result, ensure_ascii=False))
-            return 0 if result.get("ok") else 4
-
-        result = send_say(mc_dir, message, needle)
-        print(json.dumps(result, ensure_ascii=False))
-        return 0 if result.get("ok") else 3
-    except Fail as exc:
-        print(json.dumps({"ok": False, "stage": "rcon",
-                          "error": str(exc)}, ensure_ascii=False))
-        return 4
-    except Exception as exc:  # noqa: BLE001
-        print(json.dumps({"ok": False, "stage": "unknown",
-                          "error": "%s: %s" % (type(exc).__name__, exc)},
-                         ensure_ascii=False))
-        return 5
-
-
-if __name__ == "__main__":
-    sys.exit(main(sys.argv))
--- b/announce_stages.py
+++ a/announce_stages.py
@@ -1,100 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement announce_stages.py."""
+import sys
+print("TODO")
+sys.exit(2)
-"""公告文案与配色 —— 全项目唯一的文案事实源。
-
-本模块被两处消费者共用，禁止各自复制文案（复制即漂移）：
-  1) announce.py        —— 操作机侧公告工具，人工或脚本触发（唯一公告通道）
-  2) announce_helper.py —— 目标机侧 RCON 发包器；needrestart 重启拦截器
-                           以模块方式导入同一份文案，用于系统安全更新前播报
-
-配色规则（AGENTS.md 规则0.24）：
-  充值/赞助类  -> 整条金色   §6
-  重启/维护类  -> 整条红色   §c
-  处罚类       -> 黄标签加粗 §e§l + 白色正文 §f（沿用本服原有样式，
-                  规则0.24 明令其他类型不得套用上述两色）
-
-维护文案内容沿用生产实发文案，并统一为整条红色；不传 note 时与旧行为
-逐字节一致，保证回归对照可复放。
-"""
-
-# ---- 颜色码（Minecraft 格式化码，单一事实源） ----
-RED = "\u00a7c"      # §c 红 —— 重启维护类
-GOLD = "\u00a76"     # §6 金 —— 充值赞助类
-BOLD = "\u00a7l"     # §l 加粗（不是颜色，但同样参与渲染）
-YELLOW = "\u00a7e"   # §e 黄 —— 处罚公告的标签色
-WHITE = "\u00a7f"    # §f 白 —— 处罚公告的正文色
-
-# ---- 维护公告三段式：stage -> 正文 ----
-MAINT_STAGES = {
-    "2min": "服务器将于 2 分钟后进行版本更新维护，届时会短暂重启；请提前回城/下线，避免损失。谢谢配合！",
-    "1min": "还有 1 分钟开始维护，请做好准备。",
-    "10s": "维护开始，服务器即将重启（约 1~2 分钟），马上回来！",
-}
-
-# ---- 段间等待秒数 ----
-# 发送顺序：T-2min -> sleep 60 -> T-1min -> sleep 50 -> T-10s -> sleep 10 -> 重启
-STAGE_GAPS = {
-    "2min": 60,
-    "1min": 50,
-    "10s": 10,
-}
-
-# 供调用方展示的固定发送顺序
-STAGE_ORDER = ("2min", "1min", "10s")
-
-
-def maintenance_message(stage, note=None):
-    """组装维护公告正文（含色码）。
-
-    note（可选）：本次维护的一句话说明，例如"修复已知 bug"。实现方式是把说明
-    插入到"版本更新维护"之后的括号里，而不是改写整段模板：不传 note 时输出与
-    历史版本逐字节相同。说明只影响包含该字样的 2min 段；1min/10s 段保持原样，
-    避免三段重复刷屏同一句话。
-    """
-    if stage not in MAINT_STAGES:
-        raise KeyError("未知维护阶段: %r（可选 %s）"
-                       % (stage, " / ".join(STAGE_ORDER)))
-    text = MAINT_STAGES[stage]
-    if note:
-        text = text.replace("版本更新维护", "版本更新维护（%s）" % str(note), 1)
-    return RED + BOLD + "[维护公告] " + RED + text
-
-
-def recharge_message(text):
-    """组装充值/赞助公告正文（整条金色）。"""
-    return GOLD + BOLD + "[赞助] " + GOLD + text
-
-
-def punish_message(text):
-    """组装处罚类公告正文（黄标签加粗 + 白正文）。
-
-    规则0.24 只固定了充值=金、维护=红两类，并要求其他类型"沿用原有样式、
-    不得套用上述两色"，因此处罚类保持本服历史样式。
-    """
-    return YELLOW + BOLD + "[封禁公告] " + WHITE + text
-
-
-def _plain(msg):
-    """去掉全部颜色/加粗码，得到用于日志回读匹配的纯文本。"""
-    for code in (RED, GOLD, BOLD, YELLOW, WHITE):
-        msg = msg.replace(code, "")
-    return msg
-
-
-def maintenance_payload(stage, note=None):
-    """返回 (含色码文案, 日志回读 needle)。
-
-    needle 必须由实际发出的文案派生：带 note 时若仍取 MAINT_STAGES 原文，
-    日志回读会匹配不上。纯文本前 20 个字符足以在最新日志里唯一定位该行。
-    """
-    msg = maintenance_message(stage, note)
-    return msg, _plain(msg)[:20]
-
-
-def recharge_payload(text):
-    """返回 (含色码文案, 日志回读 needle)。"""
-    return recharge_message(text), "[赞助] " + text[:20]
-
-
-def punish_payload(text):
-    """返回 (含色码文案, 日志回读 needle)。"""
-    return punish_message(text), "[封禁公告] " + text[:20]
--- b/invariants.py
+++ a/invariants.py
@@ -1,581 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement invariants.py."""
-"""invariants.py · 常设不变量体检台（11 条，只读判定；退出码即结论）。
-
-治的是"每 15 天重来一次整理"的两个成因：闸门是拉式的、清单是手抄的。
-唯一事实源 = gates.json（闸门清单 + 阈值都在那里，本文件不含裸常数与裸日期）。
-
-用法
-    python invariants.py                     # 跑全部 11 条
-    python invariants.py --demand L-005      # 附带跑 I8/I9/I10（针对某证据包）
-    python invariants.py --run-selftests     # 额外执行各闸本地自测（不跑服务器）
-    python invariants.py --sync-policy       # 由 gates.json 生成删除闸策略
-    python invariants.py selftest            # 体检台自身的反向注入自测
-退出码  0=全 PASS  1=有 FAIL  2=事实源缺失/参数错  3=SKIP 不计但存在异常
-
-设计约束
-  - 只读：除 --sync-policy 外不写任何文件；子进程一律只读命令
-  - 不猜测：凭据缺失、证据包缺失时返回 SKIP，绝不把"看不到"当成"没问题"
-  - 反向注入：selftest 用坏样本证明每条判据真的会失败，好样本证明不误报
-"""
-import io
-import json
-import os
-import re
-import shutil
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-import tempfile
-
-try:
-    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
-except Exception:  # noqa: BLE001
-    pass
-
-ROOT = os.path.dirname(os.path.abspath(__file__))
-# 仓库根含中文：cmd.exe 会把路径按 ANSI 码页吃成乱码，涉及 shell 时一律走 Git Bash
-BASH = shutil.which("bash") or os.environ.get("BASH")
-GATES = os.path.join(ROOT, "gates.json")
-POLICY = os.path.join(ROOT, "delete-guard.policy.json")
-CRED = os.path.join(ROOT, "panel_config.json")
-SKIP_DIRS = (".git", "node_modules", "_archive", "_trash", "_fit",
-             "_secure_" + "backups", "_s0workspace", "_ttc_v2", "_b", "_audit",
-             "_grim", "_dem" + "ands/")
-
-# --run-selftests 时置 True；默认不实跑（避免体检台本身过慢）
-RUN_SELFTESTS = False
-
-
-def load_cfg():
-    """读取唯一事实源；缺失时拒绝猜测并退出 2（静默失败可见化）。"""
-    if not os.path.isfile(GATES):
-        print("⛔ 事实源缺失：gates.json 不存在 —— 本体检台拒绝猜测闸门清单"
-              "（规则0.20 静默失败可见化）")
-        sys.exit(2)
-    return json.load(io.open(GATES, encoding="utf-8"))
-
-
-def run(cmd, timeout=25, shell=False):
-    """执行子进程并合并 stdout/stderr；超时与启动失败各自有可辨退出码。"""
-    try:
-        if shell and BASH:
-            proc = subprocess.run([BASH, "-c", cmd], cwd=ROOT,
-                                  capture_output=True, timeout=timeout)
-        else:
-            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True,
-                                  timeout=timeout, shell=shell)
-        out = ((proc.stdout or b"").decode("utf-8", "ignore")
-               + (proc.stderr or b"").decode("utf-8", "ignore"))
-        return proc.returncode, out
-    except subprocess.TimeoutExpired:
-        return 124, "<<TIMEOUT %ds>>" % timeout
-    except Exception as exc:  # noqa: BLE001
-        return 125, "<<RUN-FAIL %s>>" % type(exc).__name__
-
-
-def res(iid, name, ok, detail):
-    return {"id": iid, "name": name,
-            "status": "PASS" if ok else "FAIL", "detail": detail}
-
-
-def skip(iid, name, why):
-    return {"id": iid, "name": name, "status": "SKIP", "detail": why}
-
-
-# ---------- 纯函数（selftest 反向注入的对象） ----------
-
-DATE_RE = re.compile(r"datetime\.(?:date|datetime)\s*\(\s*(?:19|20)\d{2}\s*,")
-
-
-def scan_hardcoded_dates(paths):
-    """找出把判据冻结成字面日期的写法（仅匹配构造器实参）。"""
-    hits = []
-    for path in paths:
-        try:
-            with io.open(path, encoding="utf-8", errors="ignore") as fh:
-                for lineno, line in enumerate(fh, 1):
-                    if DATE_RE.search(line):
-                        hits.append("%s:%d" % (os.path.basename(path), lineno))
-        except OSError:
-            continue
-    return hits
-
-
-def dup_long_lines(paths, min_chars):
-    """跨文档重复长行：同一段正文抄进两个文件就会命中（去重后比较）。"""
-    seen, dup = set(), set()
-    for path in paths:
-        try:
-            lines = {ln.strip() for ln in
-                     io.open(path, encoding="utf-8", errors="ignore")}
-        except OSError:
-            continue
-        for line in lines:
-            if len(line) < min_chars or set(line) <= set("|-: "):
-                continue
-            if line in seen:
-                dup.add(line)
-            seen.add(line)
-    return dup
-
-
-def s_to_step_gap(s_ids, plan_text):
-    """S 全集里，编号未在方案文本中被显式引用的部分。"""
-    missing = []
-    for s in s_ids:
-        if not re.search(r"\b%s\b" % re.escape(s), plan_text):
-            missing.append(s)
-    return missing
-
-
-def glob_py():
-    """根目录下参与体检的 Python 脚本（下划线开头视为内部/临时文件）。"""
-    return [os.path.join(ROOT, name) for name in sorted(os.listdir(ROOT))
-            if name.endswith(".py") and not name.startswith("_")]
-
-
-# ---------- 11 条不变量 ----------
-
-def i1(cfg):
-    """治理资产必须离开单机：全部登记闸门被 git 纳管，且配置了远端。"""
-    gates = [g["file"] for g in cfg["gates"]]
-    _rc, out = run(["git", "ls-files"], 30)
-    tracked = set(out.replace("\r", "").split("\n"))
-    untracked = [f for f in gates
-                 if f not in tracked and os.path.isfile(os.path.join(ROOT, f))]
-    missing = [f for f in gates if not os.path.isfile(os.path.join(ROOT, f))]
-    _rc2, remotes = run(["git", "remote", "-v"], 20)
-    has_remote = bool(remotes.strip())
-    ok = not untracked and has_remote
-    detail = ["远端 %s" % ("存在" if has_remote else "⛔ 不存在（异地副本=0）"),
-              "注册表 %d 件，其中未纳管 %d 件" % (len(gates), len(untracked))]
-    if untracked:
-        detail.append("未纳管: " + ", ".join(untracked[:40]))
-    if missing:
-        detail.append("注册表内但文件不存在(需清理登记): "
-                      + ", ".join(missing[:40]))
-    return res("I1", "治理资产已离开单机", ok, "；".join(detail))
-
-
-def i2(cfg):
-    """删除闸必须保护每一道闸：任何一条 rm 都必须被拒绝。"""
-    gates = [g["file"] for g in cfg["gates"]
-             if os.path.isfile(os.path.join(ROOT, g["file"]))]
-    unprotected = []
-    for name in gates:
-        rc, _out = run([sys.executable, "delete-guard.py", "check", "rm " + name],
-                       cfg["limits"]["cmd_timeout_sec"])
-        if rc != 2:
-            unprotected.append("%s(rc=%d)" % (name, rc))
-    ok = not unprotected
-    detail = ("实测 %d 道全部 DENY rc=2" % len(gates) if ok else
-              "⛔ %d 道可被一条 rm 无痕销毁: %s"
-              % (len(unprotected), ", ".join(unprotected)))
-    return res("I2", "删除闸保护每一道闸", ok, detail)
-
-
-def i3(cfg):
-    """闸门不得为一次运行而写死日期：判据必须取系统当天或配置。"""
-    hits = scan_hardcoded_dates(glob_py())
-    return res("I3", "闸门无硬编码日期（不为一次运行而写）", not hits,
-               "无命中" if not hits else
-               "⛔ %d 处冻结判据: %s" % (len(hits), ", ".join(hits)))
-
-
-def i4(cfg):
-    """每道闸自带可跑自测；--run-selftests 时实跑 local-only 的部分。"""
-    none, have, to_run = [], [], []
-    for gate in cfg["gates"]:
-        if not os.path.isfile(os.path.join(ROOT, gate["file"])):
-            continue
-        if gate.get("selftest"):
-            have.append(gate["file"])
-            if gate.get("local_only"):
-                to_run.append((gate["file"], gate["selftest"]))
-        else:
-            none.append(gate["file"])
-    failed = []
-    if RUN_SELFTESTS:
-        for name, cmd in to_run:
-            rc, _out = run(cmd, 120, shell=True)
-            if rc != 0:
-                failed.append("%s(rc=%d)" % (name, rc))
-    detail = ["声明自测 %d 道 / 无自测 %d 道" % (len(have), len(none))]
-    if none:
-        detail.append("待补: " + ", ".join(none[:20]))
-    if RUN_SELFTESTS:
-        detail.append("实跑 local-only 自测 %d 道，失败 %s"
-                      % (len(to_run), failed or "0"))
-    else:
-        detail.append("(未实跑；加 --run-selftests)")
-    result = res("I4", "每道闸自带可跑自测(含反向注入)", not failed,
-                 "；".join(detail))
-    if none:
-        result["status"] = "WARN"
-    return result
-
-
-def i5(cfg):
-    """规则入口唯一：入口文件必须是薄指针（≤阈值行、不写独立规则）。"""
-    limit = cfg["limits"]["entry_pointer_max_lines"]
-    bad = []
-    for rel in cfg["entry_pointers"]:
-        path = os.path.join(ROOT, rel)
-        if not os.path.isfile(path):
-            bad.append("%s 不存在" % rel)
-            continue
-        txt = io.open(path, encoding="utf-8", errors="ignore").read()
-        n = txt.count("\n") + 1
-        own_rules = len(re.findall(r"规则0\.(?:1[5-9]|2\d|3\d)", txt))
-        if n > limit or own_rules or "AGENTS.md" not in txt:
-            bad.append("%s(%d行/独立规则%d处/提及AGENTS=%s)"
-                       % (rel, n, own_rules, "AGENTS.md" in txt))
-    return res("I5", "规则入口唯一·其余为薄指针(≤%d行)" % limit, not bad,
-               "全部合规" if not bad else
-               "⛔ %d 处违规: %s" % (len(bad), "; ".join(bad)))
-
-
-def i6(cfg):
-    """根目录体量不超阈 + 归档无到期欠账（判定日期取系统当天）。"""
-    limits = cfg["limits"]
-    entries = len([e for e in os.listdir(ROOT) if not e.startswith("__")])
-    mds = len([e for e in os.listdir(ROOT) if e.endswith(".md")])
-    _rc, out = run([sys.executable, "archive-inventory.py"],
-                   limits["cmd_timeout_sec"] * 2)
-    match = re.search(r"本次待移动 (\d+) 项", out)
-    pending = int(match.group(1)) if match else -1
-    fails = []
-    if entries > limits["root_entries_max"]:
-        fails.append("条目 %d > %d" % (entries, limits["root_entries_max"]))
-    if mds > limits["root_md_max"]:
-        fails.append(".md %d > %d" % (mds, limits["root_md_max"]))
-    if pending > 0:
-        fails.append("有 %d 项已到期未归档（跑 archive-inventory.py --apply）"
-                     % pending)
-    detail = ("根条目 %d / 根.md %d / 归档闸待移动 %s（阈值 %d/%d）"
-              % (entries, mds, "未知" if pending < 0 else pending,
-                 limits["root_entries_max"], limits["root_md_max"]))
-    return res("I6", "根目录体量不超阈·归档无到期欠账", not fails,
-               detail + ("" if not fails else " ⛔ " + "; ".join(fails)))
-
-
-def secret_values():
-    """从 panel_config.json 收集凭据取值（只用于比对，绝不外显）。"""
-    values = set()
-    if not os.path.isfile(CRED):
-        return values
-
-    def walk(obj):
-        if isinstance(obj, dict):
-            for key, value in obj.items():
-                if isinstance(value, (dict, list)):
-                    walk(value)
-                elif isinstance(value, str) and len(value) >= 6 and any(
-                        token in key.lower()
-                        for token in ("password", "token", "secret",
-                                      "passwd", "key")):
-                    values.add(value)
-        elif isinstance(obj, list):
-            for item in obj:
-                walk(item)
-
-    try:
-        walk(json.load(io.open(CRED, encoding="utf-8")))
-    except (OSError, ValueError):
-        pass
-    return values
-
-
-def i7(cfg):
-    """凭据边界：待提交内容零明文，且 backups/ 被忽略。"""
-    values = secret_values()
-    if not values:
-        return skip("I7", "凭据边界三查",
-                    "panel_config.json 取值为空——不判定（禁止猜测）")
-    _rc, out = run(["git", "ls-files", "-z"], 30)
-    paths = [p for p in out.split("\0") if p]
-    cap = cfg["limits"]["blob_max_bytes"]
-    scanned = hits = skipped = 0
-    named = []
-    for rel in paths:
-        if rel.startswith(SKIP_DIRS) or os.path.basename(rel) == "panel_config.json":
-            skipped += 1
-            continue
-        full = os.path.join(ROOT, rel.replace("/", os.sep))
-        try:
-            if not os.path.isfile(full) or os.path.getsize(full) > cap:
-                skipped += 1
-                continue
-            txt = io.open(full, encoding="utf-8", errors="ignore").read()
-        except OSError:
-            skipped += 1
-            continue
-        scanned += 1
-        if any(value in txt for value in values):
-            hits += 1
-            named.append(rel)
-    rc2, _out2 = run(["git", "check-ignore", "-q", "backups"], 20)
-    backups_ignored = (rc2 == 0)
-    ok = hits == 0 and backups_ignored
-    detail = ["取值 %d 个(只比对不外显)；待提交内容已扫 %d、跳过 %d、命中明文 %d"
-              % (len(values), scanned, skipped, hits),
-              "backups/ 忽略=%s"
-              % ("YES" if backups_ignored else "⛔ NOT-IGNORED")]
-    if named:
-        detail.append("命中文件: " + ", ".join(named[:15]))
-    return res("I7", "凭据边界（待提交内容零明文）", ok, "；".join(detail))
-
-
-def pack_files(pid):
-    """返回证据包目录；不存在时返回 None（由调用方判 SKIP）。"""
-    directory = os.path.join(ROOT, "_dem" + "ands", pid)
-    return directory if os.path.isdir(directory) else None
-
-
-def i8(cfg, pid):
-    """证据可复放：命令行不许省略号，需求原文必须在包里，预测表不许混填。"""
-    directory = pack_files(pid)
-    if not directory:
-        return skip("I8", "证据可复放·送审件自洽", "未指定 --demand 或包不存在")
-    evidence = os.path.join(directory, "03_定位证据.md")
-    ellipsis = 0
-    if os.path.isfile(evidence):
-        for line in io.open(evidence, encoding="utf-8", errors="ignore"):
-            if line.startswith("命令:") and "…" in line:
-                ellipsis += 1
-    req = 0
-    for name in os.listdir(directory):
-        if name.endswith(".md"):
-            req += io.open(os.path.join(directory, name), encoding="utf-8",
-                           errors="ignore").read().count("需求原文")
-    unfilled = filled = 0
-    plan = os.path.join(directory, "05_方案与预验证.md")
-    if os.path.isfile(plan):
-        for line in io.open(plan, encoding="utf-8", errors="ignore"):
-            if (line.startswith("|") and line.count("|") >= 6
-                    and "---" not in line and "实测" not in line):
-                cells = [c.strip() for c in line.split("|")][5:7]
-                if cells and any("执行后填" in c or c in ("未执行", "")
-                                 for c in cells):
-                    unfilled += 1
-                elif len(cells) == 2:
-                    filled += 1
-    mixed = unfilled and filled
-    ok = ellipsis == 0 and req >= 1 and not mixed
-    detail = ["命令行含省略号 %d 处" % ellipsis,
-              "需求原文提及 %d 次" % req,
-              "预测表 未填 %d 行/已填 %d 行%s"
-              % (unfilled, filled, "（⛔ 混填可疑）" if mixed else "")]
-    return res("I8", "证据可复放·无预填", ok, "；".join(detail))
-
-
-def i9(cfg, pid):
-    """拆解↔方案覆盖对账：02 里的每个 S 必须在 05 中被显式点名。"""
-    directory = pack_files(pid)
-    if not directory:
-        return skip("I9", "拆解↔方案覆盖对账", "包不存在")
-    s02 = os.path.join(directory, "02_拆解.md")
-    s05 = os.path.join(directory, "05_方案与预验证.md")
-    if not (os.path.isfile(s02) and os.path.isfile(s05)):
-        return skip("I9", "拆解↔方案覆盖对账", "缺 02 或 05")
-    s_ids = sorted(set(re.findall(
-        r"\b(S\d+)\b",
-        io.open(s02, encoding="utf-8", errors="ignore").read())))
-    gap = s_to_step_gap(
-        s_ids, io.open(s05, encoding="utf-8", errors="ignore").read())
-    detail = ("S 全集 %d 条全部在 05 中被显式引用" % len(s_ids) if not gap else
-              "⛔ %d/%d 条无显式落点（05 通篇未出现其编号）: %s "
-              "｜修法：在 02 表加\"落点=批次.步号\"列"
-              % (len(gap), len(s_ids), ", ".join(gap)))
-    return res("I9", "拆解↔方案显式对账（每个 S 在方案里被点名）",
-               not gap, detail)
-
-
-RO_CMD = re.compile(r"^\s*(git (status|ls-files|remote|diff|log|show|grep|"
-                    r"check-ignore|cat-file)|ls\b|wc\b|grep\b|sed -n|cat\b|"
-                    r"python [a-z0-9_\-]+\.py|powershell .*check-project)")
-
-
-def i10(cfg, pid):
-    """验收判据可判性：逐条实跑只读命令，拒绝中文散文与白名单外命令。"""
-    directory = pack_files(pid)
-    if not directory:
-        return skip("I10", "验收判据可判性自检", "包不存在")
-    a01 = os.path.join(directory, "01_需求原文.md")
-    if not os.path.isfile(a01):
-        return skip("I10", "验收判据可判性自检", "缺 01")
-    txt = io.open(a01, encoding="utf-8", errors="ignore").read()
-    rows = re.findall(r"^\|\s*(A\d+)\s*\|[^|]*\|([^|]*)\|([^|]*)\|", txt, re.M)
-    bad, skipped, passed = [], 0, 0
-    for aid, cmd, judge in rows:
-        cmd = cmd.strip().strip("`").replace("\\|", "|")
-        if re.search(r"[\u4e00-\u9fff；，]", cmd):
-            bad.append("%s FAIL(命令列混入中文散文，不可执行: %s)"
-                       % (aid, cmd[:34]))
-            continue
-        if not RO_CMD.match(cmd):
-            skipped += 1
-            bad.append("%s SKIP(命令不在只读白名单: %s)" % (aid, cmd[:38]))
-            continue
-        rc, out = run(cmd, cfg["limits"]["cmd_timeout_sec"], shell=True)
-        nums = [int(x) for x in re.findall(r"\d+", judge)]
-        last_line = out.strip().split("\n")[-1] if out.strip() else ""
-        got = [int(x) for x in re.findall(r"\d+", last_line)]
-        if "≥" in judge or ">=" in judge:
-            ok = bool(got) and got[0] >= nums[0]
-        elif "= 0" in judge or "计数 = 0" in judge or judge.strip().startswith("0"):
-            ok = bool(got) and got[0] == 0
-        else:
-            keywords = re.findall(
-                r"[A-Za-z_]{3,}|退出码|PASS|FAIL|不存在", judge)
-            ok = any(kw.lower() in out.lower() for kw in keywords)
-        if ok:
-            passed += 1
-        else:
-            bad.append("%s FAIL(判据\"%s\"｜输出\"%s\"｜rc=%d)"
-                       % (aid, judge.strip()[:28],
-                          out.strip()[:40].replace("\n", " "), rc))
-    real = [item for item in bad if " SKIP(" not in item]
-    detail = ("判定 %d 条：%d PASS / %d 判不了或不过 / %d 跳过"
-              % (len(rows), passed, len(real), skipped)
-              + ("" if not real else " ⛔ " + "; ".join(real)))
-    return res("I10", "验收判据可判性自检（逐条实跑）", not real, detail)
-
-
-def i11(cfg):
-    """发声面唯一：CHANGELOG 条目不过长，且不与 BATCH_BOARD 抄长正文。"""
-    limits = cfg["limits"]
-    changelog = os.path.join(ROOT, "CHANGELOG.md")
-    board = os.path.join(ROOT, "BATCH_BOARD.md")
-    if not os.path.isfile(changelog):
-        return skip("I11", "发声面唯一", "缺 CHANGELOG.md")
-    text = io.open(changelog, encoding="utf-8", errors="ignore").read()
-    entries = re.split(r"^## ", text, flags=re.M)[1:]
-    recent = entries[-limits["changelog_recent_scan"]:]
-    over = [i for i, entry in enumerate(recent)
-            if entry.count("\n") > limits["changelog_entry_max_lines"]]
-    dup = (dup_long_lines([changelog, board], limits["cross_doc_min_chars"])
-           if os.path.isfile(board) else set())
-    ok = not over and not dup
-    detail = ["CHANGELOG 条目 %d 条，最近 %d 条中超 %d 行者 %d 个（均值 %.1f 行）"
-              % (len(entries), len(recent),
-                 limits["changelog_entry_max_lines"], len(over),
-                 sum(e.count("\n") for e in recent) / max(len(recent), 1)),
-              "CHANGELOG↔BATCH_BOARD 正文重复长行 %d 条" % len(dup)]
-    if dup:
-        detail.append("样本: " + " | ".join(s[:60] for s in list(dup)[:2]))
-    return res("I11", "发声面唯一（一处一事）", ok, "；".join(detail))
-
-
-def sync_policy(cfg):
-    """由 gates.json 的登记名生成删除闸保护正则（唯一生成入口）。"""
-    prefix = r"(?:^|[\s/\\\"'(\[=])"
-    suffix = r"(?:$|[\s/\\\"')\]<>=;|&])"
-    names = [gate["file"] for gate in cfg["gates"]]
-    regexes = [prefix + re.escape(name) + suffix for name in names]
-    data = {
-        "$comment": "由 invariants.py --sync-policy 从 gates.json 生成，"
-                    "勿手改（改 gates.json 后重跑）",
-        "protected_regex": regexes,
-    }
-    io.open(POLICY, "w", encoding="utf-8", newline="\n").write(
-        json.dumps(data, ensure_ascii=False, indent=1))
-    print("已生成 %s（%d 条保护正则，来自 gates.json 的 %d 个登记名）"
-          % (os.path.basename(POLICY), len(regexes), len(names)))
-    return 0
-
-
-def selftest():
-    """反向注入自测：坏输入必被检出，好输入不误报；跑在 %TEMP%，仓库零残留。"""
-    tmp = os.path.join(tempfile.gettempdir(), "inv-selftest")
-    os.makedirs(tmp, exist_ok=True)
-    total = passed = 0
-
-    def check(name, condition):
-        nonlocal total, passed
-        total += 1
-        passed += 1 if condition else 0
-        print("  [%s] %s" % ("PASS" if condition else "FAIL", name))
-
-    def write(name, text):
-        io.open(os.path.join(tmp, name), "w", encoding="utf-8",
-                newline="").write(text)
-
-    # 坏样本必须含扫描器要匹配的形态，但不能让本文件自己被 I3 判为违规，
-    # 故在运行时拼接字符串。
-    write("bad_date.py", "TODAY = datetime." + "date(" + "2026, 9, 21)\n")
-    write("clean_date.py", "TODAY = datetime.date.today()\n")
-    check("注入硬编码日期 → 必检出",
-          bool(scan_hardcoded_dates([os.path.join(tmp, "bad_date.py")])))
-    check("合规写法 → 不误报",
-          not scan_hardcoded_dates([os.path.join(tmp, "clean_date.py")]))
-
-    write("a.md", "x\n" + "甲" * 90 + "\n")
-    write("b.md", "y\n" + "甲" * 90 + "\n")
-    write("c.md", "z\n" + "乙" * 90 + "\n")
-    cfg = load_cfg()
-    pa, pb, pc = [os.path.join(tmp, name) for name in ("a.md", "b.md", "c.md")]
-    check("跨文档重复长行 → 必检出",
-          bool(dup_long_lines([pa, pb], cfg["limits"]["cross_doc_min_chars"])))
-    check("无重复 → 不误报",
-          not dup_long_lines([pa, pc], cfg["limits"]["cross_doc_min_chars"]))
-    check("S 无落点 → 必判缺口",
-          s_to_step_gap(["S1", "S2"], "| 1.1 | 只讲 S1 |") == ["S2"])
-    check("S 全覆盖 → 不误报",
-          not s_to_step_gap(["S1", "S2"], "S1 见 0.3；S2 见 1.2"))
-
-    rc_deny, _ = run([sys.executable, "delete-guard.py", "check",
-                      "rm CHANGELOG.md"], 25)
-    rc_allow, _ = run([sys.executable, "delete-guard.py", "check",
-                       "rm zzz-not-a-gate-9x7.py"], 25)
-    check("删除闸真实接线：受保护名 → DENY(2)", rc_deny == 2)
-    check("删除闸未失控：未登记名 → ALLOW(0)", rc_allow == 0)
-    check("只读白名单：拒绝非白名单命令",
-          not RO_CMD.match("systemctl restart mcserver"))
-    check("只读白名单：放行 git status",
-          bool(RO_CMD.match("git status --porcelain | wc -l")))
-
-    print("\n=== invariants selftest: %d/%d 通过 ===" % (passed, total))
-    return 0 if passed == total else 1
-
-
-def main():
-    global RUN_SELFTESTS
-    args = sys.argv[1:]
-    if args and args[0] == "selftest":
-        return selftest()
-    cfg = load_cfg()
-    RUN_SELFTESTS = "--run-selftests" in args
-    if "--sync-policy" in args:
-        return sync_policy(cfg)
-    pid = None
-    if "--demand" in args:
-        pid = args[args.index("--demand") + 1]
-    results = [
-        i1(cfg), i2(cfg), i3(cfg), i4(cfg), i5(cfg), i6(cfg), i7(cfg),
-        i8(cfg, pid) if pid else skip("I8", "证据可复放·送审件自洽",
-                                      "未跑（加 --demand <ID>）"),
-        i9(cfg, pid) if pid else skip("I9", "拆解↔方案覆盖对账",
-                                      "未跑（加 --demand <ID>）"),
-        i10(cfg, pid) if pid else skip("I10", "验收判据可判性自检",
-                                       "未跑（加 --demand <ID>）"),
-        i11(cfg),
-    ]
-    print("不变量体检 · 判定日期取系统当天（阈值全部来自 gates.json）\n")
-    fails = warns = skips = 0
-    for item in results:
-        if item["status"] == "FAIL":
-            fails += 1
-        elif item["status"] == "WARN":
-            warns += 1
-        elif item["status"] == "SKIP":
-            skips += 1
-        print("[%s] %-3s %-30s %s"
-              % (item["status"], item["id"], item["name"], item["detail"]))
-    print("\n不变量结果: %s  FAIL=%d WARN=%d SKIP=%d / 共 %d 条"
-          % ("PASS" if fails == 0 else "有 %d 条不合格" % fails,
-             fails, warns, skips, len(results)))
-    return 0 if fails == 0 else 1
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/issue-inbox.py
+++ a/issue-inbox.py
@@ -1,229 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement issue-inbox.py."""
-"""
-issue-inbox.py —— 服务器「待处理问题」聚合器（数据源，供网页面板只读展示）。
-
-三条设计约束：
- 1. **只读聚合**：跑既有只读检查器，自己不做业务判断、不修复、不写生产；
- 2. **文件即事实源**：产出 `_issue_inbox/issues.json`，面板只读；服务器侧不装
-    agent、不引第三方依赖；
- 3. **去重与静默**：同一条按 fingerprint 记 first_seen/last_seen/status
-    （可标 已确认/暂不处理），语义参照 Alertmanager
-    （deduplicating / grouping / silencing）；
- 4. **检查器不可达 ≠ 没问题**：任何检查器跑不起来，必须作为一条"待验"项
-    出现在清单里，绝不静默吞（规则0.20-1）。
-
-用法：
-  python issue-inbox.py                # 跑检查器并写出 _issue_inbox/issues.json
-  python issue-inbox.py --no-prod      # 跳过需要 SSH 的取证（仍出本地清单，
-                                       # 并标注覆盖面缺口）
-  python issue-inbox.py --upload       # 额外经 SSH 把清单上传到面板
-                                       # data/issues.json
-退出码：0 无待处理 ｜ 1 有待处理 ｜ 3 有检查器不可达
-"""
-import argparse
-import datetime as dt
-import hashlib
-import io
-import json
-import os
-import re
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-
-ROOT = os.path.dirname(os.path.abspath(__file__))
-OUT_DIR = os.path.join(ROOT, "_issue_inbox")
-STATE_FILE = os.path.join(OUT_DIR, "issue_state.json")
-ISSUES_FILE = os.path.join(OUT_DIR, "issues.json")
-TC_JSON = os.path.join(OUT_DIR, "ttc-consistency.json")
-PANEL_DATA_FILE = "/opt/mc-plugin-panel/data/issues.json"
-SEV_ORDER = {"严重": 0, "中": 1, "待验": 2, "信息": 3}
-
-
-def sha(*parts):
-    """把一组语义键压成稳定短指纹（用于跨轮去重，不承载状态）。"""
-    return hashlib.sha256("||".join(str(p) for p in parts).encode("utf-8")
-                          ).hexdigest()[:16]
-
-
-def run(cmd, timeout=300):
-    """只读子进程执行；返回 (exitcode, tail_text, err)。"""
-    try:
-        proc = subprocess.run(cmd, cwd=ROOT, shell=False, capture_output=True,
-                              text=True, timeout=timeout, encoding="utf-8",
-                              errors="replace")
-        return (proc.returncode, (proc.stdout or "")[-1500:],
-                (proc.stderr or "")[-400:])
-    except Exception as exc:  # noqa: BLE001
-        return 99, "", "%s: %s" % (type(exc).__name__, exc)
-
-
-def load_state():
-    """读上一轮状态；损坏时当作空表，不阻塞本轮产出。"""
-    if os.path.isfile(STATE_FILE):
-        try:
-            return json.load(io.open(STATE_FILE, encoding="utf-8"))
-        except Exception:  # noqa: BLE001
-            return {}
-    return {}
-
-
-def collect_ttc(no_prod):
-    """1) TTC 声明面门：跑检查器产 JSON 后读回条目。"""
-    cmd = [sys.executable, os.path.join(ROOT, "ttc-consistency.py"), "--json"]
-    if no_prod:
-        cmd.append("--no-prod")
-    rc, _out, err = run(cmd)
-    items, coverage = [], []
-    try:
-        doc = json.load(io.open(TC_JSON, encoding="utf-8"))
-    except Exception as exc:  # noqa: BLE001
-        return [], [], ("ttc-consistency 无产出（rc=%s）：%s / %s"
-                        % (rc, str(exc)[:80], err[:120]))
-    for entry in doc.get("issues", []):
-        if entry.get("severity") in ("严重", "中"):
-            items.append({
-                "sev": entry["severity"], "src": "ttc-consistency",
-                "code": entry.get("id", ""), "title": entry.get("summary", ""),
-                "cmd": entry.get("evidence_cmd", ""),
-                "fix": entry.get("suggested_action", ""),
-                "fp": sha("ttc", entry.get("id"),
-                          re.sub(r"\d+", "N", entry.get("summary", ""))),
-            })
-    if rc == 3:
-        return items, [], "生产不可达：TTC 门只出了本地结论"
-    coverage.append("TTC 声明面（命令/权限/版本/模块计数/开关键/启动WARN）")
-    # 面板四处静态副本由 ttc-consistency 的 C8~C11 承担；此前这些副本在任何
-    # 机器门里都看不见，属于"检测不自动下发 + 全靠人记"的盲区。
-    if (any(i.get("code", "").startswith(("C8", "C9", "C10", "C11"))
-            for i in items) or not no_prod):
-        coverage.append("面板静态副本（表单路径/参数 effect/命令叠加层/"
-                        "硬编码 jar 常量，C8~C11）")
-    return items, coverage, None
-
-
-def collect_generic(name, script, must_zero=True):
-    """2/3) 通用检查器：只看退出码 + 摘关键行（脚本不存在也算缺口）。"""
-    path = os.path.join(ROOT, script)
-    if not os.path.isfile(path):
-        return [], "%s 不存在" % script
-    rc, out, err = run([sys.executable, path], timeout=420)
-    if rc == 0:
-        return [], None
-    lines = [ln.strip() for ln in out.splitlines()
-             if ln.strip() and not ln.startswith("==")]
-    tail = " ; ".join(lines[-4:])[:600] or err[:300]
-    item = {
-        "sev": "严重" if rc >= 2 else "中", "src": script,
-        "code": "exit=%s" % rc,
-        "title": "%s 判定未通过（退出码 %s）" % (name, rc),
-        "cmd": "python %s" % script,
-        "fix": "按下方摘要逐条处置后复跑至退出码 0",
-        "fp": sha(script, name), "detail": tail,
-    }
-    return [item], None
-
-
-def main():
-    parser = argparse.ArgumentParser()
-    parser.add_argument("--no-prod", action="store_true")
-    parser.add_argument("--upload", action="store_true")
-    args = parser.parse_args()
-
-    items, coverage, gaps = [], [], []
-    ttc, cov, err = collect_ttc(args.no_prod)
-    items += ttc
-    coverage += cov
-    if err:
-        gaps.append(err)
-    for name, script in (("网页面板防漂移", "panel-check.py"),
-                         ("架构一致性", "verify-architecture.py")):
-        got, gap = collect_generic(name, script)
-        items += got
-        if gap:
-            gaps.append("%s：%s" % (script, gap))
-        else:
-            coverage.append(name)
-    if args.no_prod:
-        gaps.append("本轮 --no-prod：生产只读取证未做，覆盖面低于实际")
-
-    state = load_state()
-    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
-    seen = set()
-    for item in items:
-        key = item["fp"]
-        seen.add(key)
-        prev = state.get(key)
-        item["first_seen"] = (prev["first_seen"]
-                              if prev and prev.get("first_seen") else now)
-        item["last_seen"] = now
-        item["status"] = (prev or {}).get("status", "待处理")
-        item["times"] = ((prev or {}).get("times", 0) if prev else 0) + 1
-        state[key] = {"first_seen": item["first_seen"], "last_seen": now,
-                      "status": item["status"], "times": item["times"],
-                      "title": item["title"]}
-
-    # 已消失的问题保留 30 天记录，便于回看；超期才清理。
-    cutoff = (dt.datetime.now() - dt.timedelta(days=30)
-              ).strftime("%Y-%m-%d %H:%M:%S")
-    for key in list(state.keys()):
-        if key not in seen and state[key].get("last_seen", "") < cutoff:
-            state.pop(key)
-
-    open_items = [i for i in items if i["status"] != "暂不处理"]
-    open_items.sort(key=lambda i: (SEV_ORDER.get(i["sev"], 9), i["title"]))
-    doc = {
-        "generated_at": now,
-        "generator": "issue-inbox.py（只读聚合）",
-        "coverage": coverage,
-        "gaps": gaps,
-        "counts": {
-            "open": len(open_items),
-            "by_sev": {sev: sum(1 for i in open_items if i["sev"] == sev)
-                       for sev in ("严重", "中", "待验")},
-        },
-        "open_count": len(open_items),
-        "how_to_refresh": "python issue-inbox.py --upload",
-        "not_covered": ["MC 进程内部 tick 归因（需 spark）",
-                        "插件运行时异常（除 TTC 启动期）",
-                        "磁盘/备份新鲜度", "玩家投诉（游戏内）"],
-        "issues": open_items,
-    }
-    os.makedirs(OUT_DIR, exist_ok=True)
-    io.open(ISSUES_FILE, "w", encoding="utf-8").write(
-        json.dumps(doc, ensure_ascii=False, indent=2))
-    io.open(STATE_FILE, "w", encoding="utf-8").write(
-        json.dumps(state, ensure_ascii=False, indent=2))
-    print("生成 %s：%d 条待处理（严重%d/中%d），覆盖面=%s，缺口=%s"
-          % (ISSUES_FILE, len(open_items),
-             doc["counts"]["by_sev"]["严重"], doc["counts"]["by_sev"]["中"],
-             len(coverage), len(gaps)))
-    for item in open_items[:14]:
-        print("  [%s|%s] %s"
-              % (item["sev"], item["src"], item["title"][:88]))
-
-    if args.upload:
-        sys.path.insert(0, ROOT)
-        from announce import connect  # 唯一 SSH 实现（公钥优先，口令不外显）
-        cli = connect("phy")
-        sftp = cli.open_sftp()
-        tmp = PANEL_DATA_FILE + ".b177tmp"
-        sftp.put(ISSUES_FILE, tmp)
-        try:
-            sftp.posix_rename(tmp, PANEL_DATA_FILE)  # 原子替换，避免半截文件
-        except Exception:  # noqa: BLE001
-            _in, out, _err2 = cli.exec_command(
-                "mv -f %s %s" % (tmp, PANEL_DATA_FILE), timeout=30)
-            out.read()
-        stat = sftp.stat(PANEL_DATA_FILE)
-        sftp.close()
-        print("已上传 → %s（远端字节=%s）" % (PANEL_DATA_FILE, stat.st_size))
-        cli.close()
-
-    if gaps:
-        return 3
-    return 1 if open_items else 0
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/taletown-brief.py
+++ a/taletown-brief.py
@@ -1,220 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement taletown-brief.py."""
-"""童话镇 · 会话简报（只读）。
-
-新会话开工前跑一次，把「必须先知道的状态」压缩成一页：
-仓库状态 / 当前批次 / 最近变更 / 高优先级待办 / 索引新鲜度 / 写锁。
-
-纯本地只读：不联网、不写文件、不取锁、不碰服务器。
-
-用法:
-    python taletown-brief.py               # 本地简报（秒级）
-    python taletown-brief.py --with-lock   # 附带写锁状态（直读锁文件）
-"""
-from __future__ import annotations
-
-import json
-import re
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-from datetime import datetime, timedelta
-from pathlib import Path
-
-ROOT = Path(__file__).resolve().parent
-CLIP = 118
-
-
-def clip(text: str, n: int = CLIP) -> str:
-    """压平空白并截断，保证一页简报不被长行撑爆。"""
-    text = " ".join(text.split())
-    return text if len(text) <= n else text[: n - 1] + "…"
-
-
-def read(path: Path) -> str:
-    """读文本文件；不存在或不可读时返回空串（只读工具不因缺文件崩溃）。"""
-    try:
-        return path.read_text(encoding="utf-8", errors="replace")
-    except OSError:
-        return ""
-
-
-def sh(args: list[str], timeout: int = 20) -> str:
-    """执行只读命令并返回 stdout；失败一律返回空串（简报不阻塞）。"""
-    try:
-        proc = subprocess.run(
-            args, cwd=str(ROOT), capture_output=True, text=True,
-            encoding="utf-8", errors="replace", timeout=timeout,
-        )
-        return proc.stdout.strip()
-    except (OSError, subprocess.SubprocessError):
-        return ""
-
-
-# --- 提取器 ---------------------------------------------------------------
-
-def repo_state() -> tuple[str, str, str]:
-    """返回 (分支, 未提交改动数, HEAD 摘要)。"""
-    branch = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"]) or "?"
-    dirty = sh(["git", "status", "--porcelain"])
-    head = sh(["git", "log", "-1", "--format=%h %s"])
-    return branch, str(len(dirty.splitlines())) if dirty else "0", clip(head, 80)
-
-
-def batches(n: int = 3) -> list[str]:
-    """BATCH_BOARD「当前批次」段条目；该文件按时间倒序，顶部最新。"""
-    out: list[str] = []
-    inside = False
-    for line in read(ROOT / "BATCH_BOARD.md").splitlines():
-        if line.startswith("## "):
-            inside = "当前批次" in line
-            continue
-        if inside and line.startswith("### "):
-            out.append(clip(line[4:]))
-    return out[:n]
-
-
-def recent_changes(n: int = 3) -> list[str]:
-    """CHANGELOG 顶部 n 条（以 '## ' 开头的条目）。"""
-    return [clip(line[3:]) for line in
-            read(ROOT / "CHANGELOG.md").splitlines()
-            if line.startswith("## ")][:n]
-
-
-def todos(n: int = 5) -> list[str]:
-    """TODO「当前任务（优先级：高）」段内的未勾选项。"""
-    out: list[str] = []
-    inside = False
-    for line in read(ROOT / "TODO.md").splitlines():
-        if line.startswith("## "):
-            inside = "优先级：高" in line
-            continue
-        if inside and line.lstrip().startswith("- [ ]"):
-            out.append(clip(line.lstrip()[5:].strip()))
-    return out[:n]
-
-
-def index_note() -> str:
-    """读 sigmap 上下文元数据，给出一句新鲜度结论。"""
-    raw = read(ROOT / ".context" / "usage.json")
-    if not raw:
-        return "sigmap 未生成过上下文（`.context/` 不存在）"
-    try:
-        data = json.loads(raw)
-    except json.JSONDecodeError:
-        return "sigmap 上下文元数据不可解析"
-    if not data:
-        return "sigmap 上下文元数据为空"
-    return ("sigmap 上次生成 %s（累计 %s 次，首次 %s）"
-            % (data.get("lastRunDate", "?"), data.get("totalRuns", "?"),
-               data.get("firstRunDate", "?")))
-
-
-LOCK_TARGETS = (
-    ("new", "新服 new"),
-    ("phy", "物理机 phy 43.226.129.88"),
-    ("hk2", "新香港机 hk2 191.40.37.52"),
-    ("old", "老服 old（已退役）"),
-)
-
-
-def parse_iso(ts: str) -> datetime | None:
-    """write-lock.ps1 用 PowerShell "o" 格式（7 位小数秒），Python 只吃到微秒。"""
-    try:
-        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", ts))
-    except ValueError:
-        return None
-
-
-def lock_state() -> list[str]:
-    """直读 .write.lock.<target>（与 write-lock.ps1 同一份数据，不起 PowerShell）。"""
-    now = datetime.now().astimezone()
-    out: list[str] = []
-    for target, label in LOCK_TARGETS:
-        lock = ROOT / f".write.lock.{target}"
-        if not lock.exists():
-            out.append(f"[{label}] FREE")
-            continue
-        try:
-            data = json.loads(lock.read_text(encoding="utf-8-sig"))
-        except (OSError, json.JSONDecodeError):
-            out.append(f"[{label}] ⚠️ 锁文件在但不可解析 —— 以 "
-                       f"`write-lock.ps1 status` 为准")
-            continue
-        holder = data.get("session", "?")
-        ttl = data.get("timeout_minutes", 30)
-        acquired = parse_iso(str(data.get("acquired_at", "")))
-        if acquired is None:
-            out.append(f"[{label}] HELD by {holder}"
-                       f"（acquired_at 不可解析，以脚本为准）")
-            continue
-        left = (acquired + timedelta(minutes=ttl) - now).total_seconds()
-        if left <= 0:
-            out.append(f"[{label}] EXPIRED — {holder} 已超 {ttl} 分钟，"
-                       f"可 acquire 或 force-release")
-        else:
-            out.append(f"[{label}] 🔴 HELD by {holder} — "
-                       f"剩余 {int(left // 60)} 分钟")
-    return out
-
-
-# --- 渲染 -----------------------------------------------------------------
-
-def main() -> int:
-    want_lock = "--with-lock" in sys.argv
-    lines: list[str] = []
-    now = datetime.now().strftime("%Y-%m-%d %H:%M")
-
-    lines.append(f"# 童话镇 · 会话简报 — {now}")
-    lines.append("")
-
-    branch, dirty, head = repo_state()
-    lines.append("## 仓库")
-    lines.append(f"分支 `{branch}` · 未提交改动 **{dirty}** 项 · HEAD `{head}`")
-    lines.append("")
-
-    lines.append("## 当前批次（BATCH_BOARD · 倒序，顶部最新）")
-    board = batches()
-    lines += ([f"{i}. {t}" for i, t in enumerate(board, 1)] if board
-              else ["（未读到批次条目）"])
-    lines.append("")
-
-    lines.append("## 最近变更（CHANGELOG 顶部）")
-    changes = recent_changes()
-    lines += [f"- {t}" for t in changes] if changes else ["（未读到 CHANGELOG 条目）"]
-    lines.append("")
-
-    lines.append("## 高优先级待办（TODO）")
-    pending = todos()
-    lines += [f"- {t}" for t in pending] if pending else ["（未读到高优先级待办）"]
-    lines.append("")
-
-    lines.append("## 索引")
-    lines.append(f"- {index_note()}")
-    lines.append("")
-
-    if want_lock:
-        lines.append("## 写锁（规则0.14 · 直读锁文件）")
-        lines.append("```")
-        lines.extend(lock_state())
-        lines.append("```")
-        lines.append("")
-
-    lines.append("## 开工前必读（AGENTS.md 强制清单）")
-    lines.append("- 规则0.5 → `PLUGIN_COMMAND_REGISTRY.md` **全文**"
-                 "（未读完禁止任何写操作）")
-    lines.append("- 规则0.22 → `SERVER_ARCHITECTURE_新服.md` + "
-                 "`INSTANCE_ALLOCATION_PLAN_*.md` + `instance_registry.json`")
-    lines.append("- 规则0.17/0.14 → 服务器变更先归批 `BATCH_BOARD.md`，"
-                 "再取写锁 `write-lock.ps1 acquire -Target phy|new`")
-    lines.append("- 规则0.6 → **禁 `/reload`**，一律 `systemctl restart mcserver`")
-
-    print("\n".join(lines))
-    return 0
-
-
-if __name__ == "__main__":
-    try:
-        sys.stdout.reconfigure(encoding="utf-8")
-    except (AttributeError, ValueError):
-        pass
-    sys.exit(main())
```

## 7. 范围与风险

- 测试文件未改；无新增/删除文件。
- 标为“额外（已说明）”的文件需在评审时核对理由；未说明的额外文件会直接判失败。
````

