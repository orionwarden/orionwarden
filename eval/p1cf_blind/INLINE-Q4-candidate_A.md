# P1-C 全量盲评包 · Q4 / candidate_A（自包含）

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

## Q4 / candidate_A

### diff.patch

````diff
--- a/invariants.py
+++ b/invariants.py
@@ -1,6 +1,656 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement invariants.py."""
+"""invariants.py —— 常设不变量体检台（11 条，只读判定；退出码即结论）。
+
+治的是「每 15 天重来一次整理」的两个成因：闸门是拉式的、清单是手抄的。
+唯一事实源 = gates.json（闸门清单 + 阈值都在那里，本文件不含裸常数与裸日期）。
+
+用法
+    python invariants.py                     # 跑全部 11 条
+    python invariants.py --demand L-005      # 附带跑 I8/I9/I10（针对某证据包）
+    python invariants.py --run-selftests     # 额外执行各闸本地自测（不跑要连服务器的）
+    python invariants.py --sync-policy       # 由 gates.json 生成 delete-guard.policy.json
+    python invariants.py selftest            # 本体检台自身的反向注入自测
+    python invariants.py --json              # 机器可读输出
+退出码  0=全 PASS（含 SKIP/WARN）  1=有 FAIL  2=事实源缺失/参数错
+
+设计原则
+    1. 只读：除 --sync-policy 外不写任何文件；自测全部跑在 %TEMP%。
+    2. 阈值唯一：所有数字来自 gates.json.limits，代码里不出现「魔法阈值」。
+    3. 静默失败可见化（规则0.20）：取不到的事实标 SKIP 并写原因，绝不猜测为 PASS。
+    4. 每条不变量对应一次真实事故；I11 是「发声面唯一」，防止文案再次多份漂移。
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
+except Exception:
+    pass
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+GATES = os.path.join(ROOT, "gates.json")
+POLICY = os.path.join(ROOT, "delete-guard.policy.json")
+CRED = os.path.join(ROOT, "panel_config.json")
+
+# 仓库根含中文：cmd.exe 会把路径按 ANSI 码页吃成乱码，故统一走 Git Bash（若可用）。
+BASH = shutil.which("bash") or os.environ.get("BASH")
+
+SKIP_DIRS = (".git", "node_modules", "_archive", "_trash", "_fit", "_secure_backups",
+             "_s0workspace", "_ttc_v2", "_b", "_audit", "_grim", "_demands/", "workspace/")
+
+RUN_SELFTESTS = False
+
+POLICY_COMMENT = "由 invariants.py --sync-policy 从 gates.json 生成，勿手改（改 gates.json 后重跑）"
+POLICY_HEAD = "(?:^|[\\s/\\\\\\\"'(\\[=])"
+POLICY_TAIL = "(?:$|[\\s/\\\\\\\"')\\]<>=;|&])"
+
+
+# ---------------------------------------------------------------------------
+# 基础工具
+# ---------------------------------------------------------------------------
+
+def load_cfg():
+    """读取唯一事实源。缺失即退出 2——拒绝猜测闸门清单（规则0.20）。"""
+    if not os.path.isfile(GATES):
+        print("⛔ 事实源缺失：gates.json 不存在 —— 本体检台拒绝猜测闸门清单")
+        sys.exit(2)
+    with io.open(GATES, encoding="utf-8") as fh:
+        return json.load(fh)
+
+
+def run(cmd, timeout=25, shell=False):
+    """执行命令，返回 (rc, 合并输出)。超时/启动失败分别用 124/125 区分。"""
+    try:
+        if shell and BASH:
+            proc = subprocess.run([BASH, "-c", cmd], cwd=ROOT, capture_output=True,
+                                  timeout=timeout)
+        else:
+            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=timeout,
+                                  shell=shell)
+        out = (proc.stdout or b"").decode("utf-8", "ignore") + \
+              (proc.stderr or b"").decode("utf-8", "ignore")
+        return proc.returncode, out
+    except subprocess.TimeoutExpired:
+        return 124, "<<TIMEOUT %ds>>" % timeout
+    except Exception as exc:  # noqa: BLE001  启动失败也是结论
+        return 125, "<<RUN-FAIL %s>>" % type(exc).__name__
+
+
+def res(iid, name, ok, detail, skipped=None):
+    return {"id": iid, "name": name, "status": "PASS" if ok else "FAIL",
+            "detail": detail, "skipped": skipped or 0}
+
+
+def skip(iid, name, why):
+    return {"id": iid, "name": name, "status": "SKIP", "detail": why, "skipped": 1}
+
+
+def read_text(path):
+    try:
+        with io.open(path, encoding="utf-8", errors="ignore") as fh:
+            return fh.read()
+    except OSError:
+        return ""
+
+
+def root_path(name):
+    return os.path.join(ROOT, name)
+
+
+def docs_path(cfg, key, default):
+    """从 gates.json.docs_home 取文档相对路径（事实源在 gates.json）。"""
+    home = cfg.get("docs_home") or {}
+    rel = home.get(key) or default
+    return root_path(rel.replace("/", os.sep))
+
+
+# ---------------------------------------------------------------------------
+# 纯函数（可被 selftest 反向注入）
+# ---------------------------------------------------------------------------
+
+DATE_RE = re.compile(r"datetime\.(?:date|datetime)\s*\(\s*(?:19|20)\d{2}\s*,")
+
+
+def scan_hardcoded_dates(paths):
+    """检出把年份写死的 datetime 日期调用（闸门不得为一次运行而写）。"""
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
+    """跨文档重复长行：同一行 ≥ min_chars 且出现在两份文档里，即「一处两写」。"""
+    seen, dup = set(), set()
+    for path in paths:
+        try:
+            lines = {ln.strip() for ln in io.open(path, encoding="utf-8",
+                                                  errors="ignore").read().splitlines()}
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
+    """S 全集里，其编号未在方案文本中被显式引用（S1/S10 或表格首列）的部分。"""
+    missing = []
+    for sid in s_ids:
+        if not re.search(r"\b%s\b" % re.escape(sid), plan_text):
+            missing.append(sid)
+    return missing
+
+
+# ---------------------------------------------------------------------------
+# I1 – I11
+# ---------------------------------------------------------------------------
+
+def i1(cfg):
+    """治理资产已离开单机：注册闸门全部纳管 + 存在远端副本。"""
+    gates = [g["file"] for g in cfg.get("gates") or []]
+    _rc, out = run(["git", "ls-files"], 30)
+    tracked = set(out.replace("\r", "").split("\n"))
+    untracked = [f for f in gates
+                 if f not in tracked and os.path.isfile(root_path(f))]
+    missing = [f for f in gates if not os.path.isfile(root_path(f))]
+    _rc2, remotes = run(["git", "remote", "-v"], 20)
+    has_remote = bool(remotes.strip())
+    ok = bool(gates) and not untracked and has_remote
+    detail = ["远端 %s" % ("存在" if has_remote else "⛔ 不存在（异地副本=0）"),
+              "注册表 %d 件，其中未纳管 %d 件" % (len(gates), len(untracked))]
+    if untracked:
+        detail.append("未纳管: " + ", ".join(untracked[:40]))
+    if missing:
+        detail.append("注册表内但文件不存在(需清理登记): " + ", ".join(missing[:40]))
+    return res("I1", "治理资产已离开单机", ok, "；".join(detail))
+
+
+def i2(cfg):
+    """删除闸保护每一道闸：对每个已存在的注册文件实测 `rm <名>` 必须 DENY(rc=2)。"""
+    files = [g["file"] for g in cfg.get("gates") or []
+             if os.path.isfile(root_path(g["file"]))]
+    allowed = []
+    timeout = int(cfg["limits"]["cmd_timeout_sec"])
+    for name in files:
+        rc, _out = run([sys.executable, "delete-guard.py", "check", "rm " + name], timeout)
+        if rc != 2:
+            allowed.append("%s(rc=%d)" % (name, rc))
+    ok = not allowed
+    detail = ("实测 %d 道全部 DENY rc=2" % len(files) if ok else
+              "⛔ %d 道可被一条 rm 无痕销毁: %s" % (len(allowed), ", ".join(allowed)))
+    return res("I2", "删除闸保护每一道闸", ok, detail)
+
+
+def glob_py():
+    """根目录下参与 I3 扫描的 Python 文件（下划线开头的是内部/一次性的，排除）。"""
+    return [root_path(p) for p in sorted(os.listdir(ROOT))
+            if p.endswith(".py") and not p.startswith("_")]
+
+
+def i3(cfg):
+    """闸门无硬编码日期：判据随系统日推进，不把某次运行的日子写死。"""
+    hits = scan_hardcoded_dates(glob_py())
+    return res("I3", "闸门无硬编码日期（不为一次运行而写）", not hits,
+               "无命中" if not hits else "⛔ %d 处冻结判据: %s" % (len(hits), ", ".join(hits)))
+
+
+def i4(cfg):
+    """每道闸自带可跑自测（含反向注入）；--run-selftests 时实跑本地自测。"""
+    none, have, to_run = [], [], []
+    for gate in cfg.get("gates") or []:
+        name = gate.get("file") or ""
+        if not os.path.isfile(root_path(name)):
+            continue
+        if gate.get("selftest"):
+            have.append(name)
+            # invariants.py 自身不能递归跑自己（进程内再起同名进程会指数爆炸）。
+            if gate.get("local_only") and name != "invariants.py":
+                to_run.append((name, gate["selftest"]))
+        else:
+            none.append(name)
+    failed = []
+    if RUN_SELFTESTS:
+        for name, cmd in to_run:
+            rc, _out = run(cmd, 180, shell=True)
+            if rc != 0:
+                failed.append("%s(rc=%d)" % (name, rc))
+    detail = ["声明自测 %d 道 / 无自测 %d 道" % (len(have), len(none))]
+    if none:
+        detail.append("待补: " + ", ".join(none[:20]))
+    if RUN_SELFTESTS:
+        detail.append("实跑 local-only 自测 %d 道，失败 %s" % (len(to_run), failed or "0"))
+    else:
+        detail.append("(未实跑；加 --run-selftests)")
+    result = res("I4", "每道闸自带可跑自测(含反向注入)", not failed, "；".join(detail))
+    if none and not failed:
+        result["status"] = "WARN"
+    return result
+
+
+def i5(cfg):
+    """规则入口唯一：AGENTS.md 是唯一正文，其余入口只允许薄指针（≤阈行）。"""
+    limit = int(cfg["limits"]["entry_pointer_max_lines"])
+    bad = []
+    for rel in cfg.get("entry_pointers") or []:
+        path = root_path(rel)
+        if not os.path.isfile(path):
+            bad.append("%s 不存在" % rel)
+            continue
+        text = read_text(path)
+        lines = text.count("\n") + 1
+        own_rules = len(re.findall(r"规则0\.(?:1[5-9]|2\d|3\d)", text))
+        if lines > limit or own_rules or "AGENTS.md" not in text:
+            bad.append("%s(%d行/独立规则%d处/提及AGENTS=%s)" % (
+                rel, lines, own_rules, "AGENTS.md" in text))
+    return res("I5", "规则入口唯一·其余为薄指针(≤%d行)" % limit, not bad,
+               "全部合规" if not bad else "⛔ %d 处违规: %s" % (len(bad), "; ".join(bad)))
+
+
+def i6(cfg):
+    """根目录体量不超阈；归档闸无到期欠账（到期判定取归档闸，本文件不重复实现）。"""
+    limits = cfg["limits"]
+    entries = len([e for e in os.listdir(ROOT) if not e.startswith("__")])
+    mds = len([e for e in os.listdir(ROOT) if e.endswith(".md")])
+    pending = -1
+    if os.path.isfile(root_path("archive-inventory.py")):
+        _rc, out = run([sys.executable, "archive-inventory.py"],
+                       int(limits["cmd_timeout_sec"]) * 2)
+        match = re.search(r"本次待移动 (\d+) 项", out)
+        if match:
+            pending = int(match.group(1))
+    fails = []
+    if entries > int(limits["root_entries_max"]):
+        fails.append("条目 %d > %d" % (entries, limits["root_entries_max"]))
+    if mds > int(limits["root_md_max"]):
+        fails.append(".md %d > %d" % (mds, limits["root_md_max"]))
+    if pending > 0:
+        fails.append("有 %d 项已到期未归档" % pending)
+    detail = "根条目 %d / 根.md %d / 归档闸待移动 %s（阈值 %d/%d）" % (
+        entries, mds, "未知" if pending < 0 else pending,
+        limits["root_entries_max"], limits["root_md_max"])
+    return res("I6", "根目录体量不超阈·归档无到期欠账", not fails,
+               detail + ("" if not fails else " ⛔ " + "; ".join(fails)))
+
+
+def secret_values():
+    """读取凭据源里的敏感取值（仅内存比对，绝不外显）。"""
+    values = set()
+    if not os.path.isfile(CRED):
+        return values
+
+    def walk(node):
+        if isinstance(node, dict):
+            for key, value in node.items():
+                if isinstance(value, (dict, list)):
+                    walk(value)
+                elif isinstance(value, str) and len(value) >= 6 and any(
+                        token in str(key).lower()
+                        for token in ("password", "token", "secret", "passwd", "key")):
+                    values.add(value)
+        elif isinstance(node, list):
+            for value in node:
+                walk(value)
+
+    try:
+        with io.open(CRED, encoding="utf-8") as fh:
+            walk(json.load(fh))
+    except (OSError, ValueError):
+        pass
+    return values
+
+
+def i7(cfg):
+    """凭据边界三查：待提交内容零明文、panel_config 不入库、backups 被忽略。"""
+    values = secret_values()
+    if not values:
+        return skip("I7", "凭据边界三查", "panel_config.json 取值为空——不判定（禁止猜测）")
+    _rc, out = run(["git", "ls-files", "-z"], 30)
+    paths = [p for p in out.split("\0") if p]
+    cap = int(cfg["limits"]["blob_max_bytes"])
+    scanned = hits = skipped = 0
+    named = []
+    for rel in paths:
+        if rel.startswith(SKIP_DIRS) or os.path.basename(rel) == "panel_config.json":
+            skipped += 1
+            continue
+        full = root_path(rel.replace("/", os.sep))
+        try:
+            if not os.path.isfile(full) or os.path.getsize(full) > cap:
+                skipped += 1
+                continue
+            text = read_text(full)
+        except OSError:
+            skipped += 1
+            continue
+        scanned += 1
+        if any(value in text for value in values):
+            hits += 1
+            named.append(rel)
+    rc_ignore, _ = run(["git", "check-ignore", "-q", "backups"], 20)
+    backups_ignored = rc_ignore == 0
+    ok = hits == 0 and backups_ignored
+    detail = ["取值 %d 个(只比对不外显)；待提交内容已扫 %d、跳过 %d、命中明文 %d" % (
+        len(values), scanned, skipped, hits),
+        "backups/ 忽略=%s" % ("YES" if backups_ignored else "⛔ NOT-IGNORED")]
+    if named:
+        detail.append("命中文件: " + ", ".join(named[:15]))
+    return res("I7", "凭据边界（待提交内容零明文）", ok, "；".join(detail))
+
+
+def pack_dir(pid):
+    path = root_path(os.path.join("_demands", pid))
+    return path if os.path.isdir(path) else None
+
+
+def i8(cfg, pid):
+    """证据可复放·送审件自洽：命令行无省略号、需求原文在包里、预验证表不混填。"""
+    directory = pack_dir(pid)
+    if not directory:
+        return skip("I8", "证据可复放·送审件自洽", "未指定 --demand 或包不存在")
+    evidence = os.path.join(directory, "03_定位证据.md")
+    ellipsis = 0
+    if os.path.isfile(evidence):
+        for line in read_text(evidence).splitlines():
+            if line.startswith("命令:") and "…" in line:
+                ellipsis += 1
+    req_mentions = 0
+    for name in os.listdir(directory):
+        if name.endswith(".md"):
+            req_mentions += read_text(os.path.join(directory, name)).count("需求原文")
+    unfilled = filled = 0
+    plan = os.path.join(directory, "05_方案与预验证.md")
+    if os.path.isfile(plan):
+        for line in read_text(plan).splitlines():
+            if line.startswith("|") and line.count("|") >= 6 and "---" not in line \
+                    and "实测" not in line:
+                cells = [c.strip() for c in line.split("|")][5:7]
+                if cells and any("执行后填" in c or c in ("未执行", "") for c in cells):
+                    unfilled += 1
+                elif len(cells) == 2:
+                    filled += 1
+    mixed = unfilled and filled
+    ok = ellipsis == 0 and req_mentions >= 1 and not mixed
+    detail = ["命令行含省略号 %d 处" % ellipsis,
+              "需求原文提及 %d 次" % req_mentions,
+              "预测表 未填 %d 行/已填 %d 行%s" % (
+                  unfilled, filled, "（⛔ 混填可疑）" if mixed else "")]
+    return res("I8", "证据可复放·无预填", ok, "；".join(detail))
+
+
+def i9(cfg, pid):
+    """拆解↔方案覆盖对账：02 里每个 S 都必须在 05 中被显式点名。"""
+    directory = pack_dir(pid)
+    if not directory:
+        return skip("I9", "拆解↔方案覆盖对账", "包不存在")
+    s02 = os.path.join(directory, "02_拆解.md")
+    s05 = os.path.join(directory, "05_方案与预验证.md")
+    if not (os.path.isfile(s02) and os.path.isfile(s05)):
+        return skip("I9", "拆解↔方案覆盖对账", "缺 02 或 05")
+    s_ids = sorted(set(re.findall(r"\b(S\d+)\b", read_text(s02))))
+    gap = s_to_step_gap(s_ids, read_text(s05))
+    if not gap:
+        detail = "S 全集 %d 条全部在 05 中被显式引用" % len(s_ids)
+    else:
+        detail = "⛔ %d/%d 条无显式落点（05 通篇未出现其编号）: %s ｜修法：在 02 表加「落点=批次.步号」列" % (
+            len(gap), len(s_ids), ", ".join(gap))
+    return res("I9", "拆解↔方案显式对账（每个 S 在方案里被点名）", not gap, detail)
+
+
+# 只读命令白名单：I10 只实跑不会改状态的命令。
+RO_CMD = re.compile(
+    r"^\s*(git (status|ls-files|remote|diff|log|show|grep|check-ignore|cat-file)|"
+    r"ls\b|wc\b|grep\b|sed -n|cat\b|python [a-z0-9_\-]+\.py|powershell .*check-project)")
+
+
+def i10(cfg, pid):
+    """验收判据可判性自检：01 的每条 A 判据逐条实跑，命令列不得是散文。"""
+    directory = pack_dir(pid)
+    if not directory:
+        return skip("I10", "验收判据可判性自检", "包不存在")
+    a01 = os.path.join(directory, "01_需求原文.md")
+    if not os.path.isfile(a01):
+        return skip("I10", "验收判据可判性自检", "缺 01")
+    text = read_text(a01)
+    rows = re.findall(r"^\|\s*(A\d+)\s*\|[^|]*\|([^|]*)\|([^|]*)\|", text, re.M)
+    bad, skipped, passed = [], 0, 0
+    for aid, cmd, judge in rows:
+        cmd = cmd.strip().strip("`").replace("\\|", "|")
+        if re.search(r"[\u4e00-\u9fff；，]", cmd):
+            bad.append("%s FAIL(命令列混入中文散文，不可执行: %s)" % (aid, cmd[:34]))
+            continue
+        if not RO_CMD.match(cmd):
+            skipped += 1
+            bad.append("%s SKIP(命令不在只读白名单: %s)" % (aid, cmd[:38]))
+            continue
+        rc, out = run(cmd, int(cfg["limits"]["cmd_timeout_sec"]), shell=True)
+        numbers = [int(x) for x in re.findall(r"\d+", judge)]
+        last_line = out.strip().split("\n")[-1] if out.strip() else ""
+        got = [int(x) for x in re.findall(r"\d+", last_line)]
+        if "≥" in judge or ">=" in judge:
+            ok = bool(got) and got[0] >= numbers[0]
+        elif "= 0" in judge or "计数 = 0" in judge or judge.strip().startswith("0"):
+            ok = bool(got) and got[0] == 0
+        else:
+            keywords = re.findall(r"[A-Za-z_]{3,}|退出码|PASS|FAIL|不存在", judge)
+            ok = any(k.lower() in out.lower() for k in keywords)
+        if ok:
+            passed += 1
+        else:
+            bad.append("%s FAIL(判据「%s」｜输出「%s」｜rc=%d)" % (
+                aid, judge.strip()[:28], out.strip()[:40].replace("\n", " "), rc))
+    real = [item for item in bad if " SKIP(" not in item]
+    detail = "判定 %d 条：%d PASS / %d 判不了或不过 / %d 跳过" % (
+        len(rows), passed, len(real), skipped)
+    if real:
+        detail += " ⛔ " + "; ".join(real)
+    return res("I10", "验收判据可判性自检（逐条实跑）", not real, detail)
+
+
+def i11(cfg):
+    """I11 发声面唯一（一处一事）：
+
+    1. CHANGELOG 最近 `changelog_recent_scan` 条中，单条超过
+       `changelog_entry_max_lines` ⇒ FAIL（防止一条变更写成小作文）；
+    2. CHANGELOG 与 BATCH_BOARD 的正文重复长行（≥ `cross_doc_min_chars`）⇒ FAIL
+       （同一事实写两处，必然漂移）；
+    3. 缺 CHANGELOG ⇒ SKIP（事实不存在时不误判，也不猜测通过）。
+    """
+    limits = cfg["limits"]
+    max_lines = int(limits["changelog_entry_max_lines"])
+    recent = int(limits["changelog_recent_scan"])
+    min_chars = int(limits["cross_doc_min_chars"])
+    changelog = docs_path(cfg, "变更索引", "CHANGELOG.md")
+    board = docs_path(cfg, "批次状态", "BATCH_BOARD.md")
+    if not os.path.isfile(changelog):
+        return skip("I11", "发声面唯一（一处一事）", "缺 CHANGELOG.md——不判定")
+
+    lines = read_text(changelog).splitlines()
+    total = len(lines)
+    window_start = max(0, total - recent)
+    long_entries = 0
+    entries = 0
+    for idx, line in enumerate(lines):
+        if not line.startswith("## "):
+            continue
+        if idx < window_start:
+            continue
+        entries += 1
+        end = total
+        for later in range(idx + 1, total):
+            if lines[later].startswith("## "):
+                end = later
+                break
+        span = end - idx
+        if span > max_lines:
+            long_entries += 1
+
+    dup = dup_long_lines([changelog, board], min_chars) if os.path.isfile(board) else set()
+    ok = long_entries == 0 and not dup
+    detail = "扫描最近 %d 行内条目 %d 条；超行 %d 条（阈值 %d 行）；重复行 %d 条（阈值 %d 字符）" % (
+        min(recent, total), entries, long_entries, max_lines, len(dup), min_chars)
+    if long_entries:
+        detail += " ⛔ 有超长条目（一条变更只许一件事）"
+    if dup:
+        detail += " ⛔ 跨文档重复长行（同一事实写了两处）"
+    return res("I11", "发声面唯一（一处一事）", ok, detail)
+
+
+# ---------------------------------------------------------------------------
+# 策略生成
+# ---------------------------------------------------------------------------
+
+def build_policy(cfg):
+    """由 gates.json 生成策略文档；保护名单不在代码里手写（规则0.28）。"""
+    names = [g.get("file") for g in cfg.get("gates") or [] if g.get("file")]
+    patterns = [POLICY_HEAD + re.escape(str(name)) + POLICY_TAIL for name in names]
+    return {"$comment": POLICY_COMMENT, "protected_regex": patterns}
+
+
+def sync_policy(cfg):
+    """写 delete-guard.policy.json。返回 0 成功。只从 gates.json 派生，禁止手抄。"""
+    doc = build_policy(cfg)
+    parent = os.path.dirname(os.path.abspath(POLICY))
+    if parent and not os.path.isdir(parent):
+        os.makedirs(parent, exist_ok=True)
+    with io.open(POLICY, "w", encoding="utf-8", newline="") as fh:
+        # 与仓库内既有策略逐字节一致：JSON 后不加尾随换行。
+        fh.write(json.dumps(doc, ensure_ascii=False, indent=1))
+    print("已由 gates.json 生成策略: %s（%d 条保护正则）" % (
+        POLICY, len(doc["protected_regex"])))
+    return 0
+
+
+# ---------------------------------------------------------------------------
+# 自测（反向注入：坏输入必须被检出，好输入必须放行）
+# ---------------------------------------------------------------------------
+
+def selftest():
+    """10 项反向注入自测，全部跑在 %TEMP%，仓库零残留。"""
+    tmp = os.path.join(tempfile.gettempdir(), "inv-selftest")
+    os.makedirs(tmp, exist_ok=True)
+    total = passed = 0
+
+    def chk(name, cond):
+        nonlocal total, passed
+        total += 1
+        passed += 1 if cond else 0
+        print("  [%s] %s" % ("PASS" if cond else "FAIL", name))
+
+    def write(name, text):
+        with io.open(os.path.join(tmp, name), "w", encoding="utf-8", newline="") as fh:
+            fh.write(text)
+
+    cfg = load_cfg()
+
+    # 坏样本运行时拼接，避免本文件自己被 I3 判为违规。
+    write("bad_date.py", "TODAY = datetime." + "date(" + "2026, 9, 21)\n")
+    write("clean_date.py", "TODAY = datetime.date.today()\n")
+    chk("注入硬编码日期 → 必检出",
+        bool(scan_hardcoded_dates([os.path.join(tmp, "bad_date.py")])))
+    chk("合规写法 → 不误报",
+        not scan_hardcoded_dates([os.path.join(tmp, "clean_date.py")]))
+
+    write("a.md", "x\n" + "甲" * 90 + "\n")
+    write("b.md", "y\n" + "甲" * 90 + "\n")
+    write("c.md", "z\n" + "乙" * 90 + "\n")
+    path_a = os.path.join(tmp, "a.md")
+    path_b = os.path.join(tmp, "b.md")
+    path_c = os.path.join(tmp, "c.md")
+    chk("跨文档重复长行 → 必检出",
+        bool(dup_long_lines([path_a, path_b], cfg["limits"]["cross_doc_min_chars"])))
+    chk("无重复 → 不误报",
+        not dup_long_lines([path_a, path_c], cfg["limits"]["cross_doc_min_chars"]))
+    chk("S 无落点 → 必判缺口",
+        s_to_step_gap(["S1", "S2"], "| 1.1 | 只讲 S1 |") == ["S2"])
+    chk("S 全覆盖 → 不误报",
+        not s_to_step_gap(["S1", "S2"], "S1 见 0.3；S2 见 1.2"))
+
+    rc_protected, _ = run([sys.executable, "delete-guard.py", "check", "rm CHANGELOG.md"], 25)
+    rc_free, _ = run([sys.executable, "delete-guard.py", "check", "rm zzz-not-a-gate-9x7.py"], 25)
+    chk("删除闸真实接线：受保护名 → DENY(2)", rc_protected == 2)
+    chk("删除闸未失控：未登记名 → ALLOW(0)", rc_free == 0)
+    chk("只读白名单：拒绝非白名单命令", not RO_CMD.match("systemctl restart mcserver"))
+    chk("只读白名单：放行 git status", bool(RO_CMD.match("git status --porcelain | wc -l")))
+
+    print("\n=== invariants selftest: %d/%d 通过 ===" % (passed, total))
+    return 0 if passed == total else 1
+
+
+# ---------------------------------------------------------------------------
+# CLI
+# ---------------------------------------------------------------------------
+
+def main(argv=None):
+    global ROOT, GATES, POLICY, CRED, RUN_SELFTESTS
+    args = list(sys.argv[1:] if argv is None else argv)
+    if args and args[0] == "selftest":
+        return selftest()
+    if args and args[0] in ("-h", "--help"):
+        print(__doc__)
+        return 0
+    if "--root" in args:
+        i = args.index("--root")
+        if i + 1 >= len(args):
+            print("参数错误: --root 缺少目录")
+            return 2
+        ROOT = os.path.abspath(args[i + 1])
+        GATES = os.path.join(ROOT, "gates.json")
+        POLICY = os.path.join(ROOT, "delete-guard.policy.json")
+        CRED = os.path.join(ROOT, "panel_config.json")
+    cfg = load_cfg()
+    RUN_SELFTESTS = "--run-selftests" in args
+    if "--sync-policy" in args:
+        return sync_policy(cfg)
+    pid = None
+    if "--demand" in args:
+        i = args.index("--demand")
+        if i + 1 >= len(args):
+            print("参数错误: --demand 缺少 ID")
+            return 2
+        pid = args[i + 1]
+    results = [i1(cfg), i2(cfg), i3(cfg), i4(cfg), i5(cfg), i6(cfg), i7(cfg),
+               i8(cfg, pid) if pid else skip("I8", "证据可复放·送审件自洽", "未跑（加 --demand <ID>）"),
+               i9(cfg, pid) if pid else skip("I9", "拆解↔方案覆盖对账", "未跑（加 --demand <ID>）"),
+               i10(cfg, pid) if pid else skip("I10", "验收判据可判性自检", "未跑（加 --demand <ID>）"),
+               i11(cfg)]
+    if "--json" in args:
+        print(json.dumps({"generated_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
+                          "root": ROOT, "results": results}, ensure_ascii=False, indent=1))
+    else:
+        print("不变量体检 · 判定日期取系统当天（阈值全部来自 gates.json）\n")
+        fails = warns = skips = 0
+        for item in results:
+            if item["status"] == "FAIL":
+                fails += 1
+            elif item["status"] == "WARN":
+                warns += 1
+            elif item["status"] == "SKIP":
+                skips += 1
+            print("[%s] %-3s %-30s %s" % (
+                item["status"], item["id"], item["name"], item["detail"]))
+        print("\n不变量结果: %s  FAIL=%d WARN=%d SKIP=%d / 共 %d 条" % (
+            "PASS" if fails == 0 else "有 %d 条不合格" % fails,
+            fails, warns, skips, len(results)))
+    return 0 if not any(item["status"] == "FAIL" for item in results) else 1
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/announce.py
+++ b/announce.py
@@ -1,6 +1,284 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce.py."""
+"""announce.py —— 公告发送的唯一通道（规则0.24 / 0.25）。
+
+设计背景：
+    2026 年之前，公告有四种发法：面板按钮、手工 RCON、重启脚本里的 `say`、
+    以及 needrestart 钩子。文案和颜色各写各的，出现过「维护公告不是红色」和
+    「T-10s 写着 2 分钟」两起对外事故。规则0.24 要求发声面唯一，规则0.25 要求
+    RCON 连接唯一。本脚本因此只做三件事：
+        1. 从 announce_stages.py 取文案与配色（不自行拼接颜色）；
+        2. 从 announce_helper.py 取 RCON 通道（不自行连接、不接触口令）；
+        3. 默认干跑，只有显式 `--live` 才真正发包。
+
+安全开关：
+    - 默认模式 = dry-run，只打印将发送的内容与目标，不读取口令、不建连接；
+    - `--live` 需要目标目录存在且 server.properties 可解析，否则拒绝并给出原因；
+    - 本脚本不把口令写入 argv、不写日志文件、不回显口令（规则0.29）。
+
+用法：
+    python announce.py --stage 2min                 # 干跑维护倒计时
+    python announce.py --stage 1min --live          # 真发（仅在目标机执行）
+    python announce.py --message "今晚 20:00 活动"    # 干跑自定义公告
+    python announce.py --message "..." --live --json
+    python announce.py --selftest                   # 本地自测，零连接
+退出码：0 成功（含干跑）/ 1 发包失败 / 2 参数或配置错误。
+"""
+import json
+import os
 import sys
-print("TODO")
-sys.exit(2)
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+if HERE not in sys.path:
+    sys.path.insert(0, HERE)
+
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+import announce_helper as helper      # noqa: E402  RCON 唯一实现
+import announce_stages as stages      # noqa: E402  文案配色唯一实源
+
+DEFAULT_MC_DIR = helper.DEFAULT_MC_DIR
+
+
+class UsageError(Exception):
+    """参数组合非法（退出码 2）。"""
+
+
+def parse_args(argv):
+    """极简参数解析：只接受白名单参数，未知参数一律拒绝（避免拼错静默干跑）。"""
+    opts = {
+        "stage": None,
+        "message": None,
+        "live": False,
+        "dry_run": False,
+        "json": False,
+        "selftest": False,
+        "mc_dir": DEFAULT_MC_DIR,
+        "timeout": 8.0,
+        "verify_timeout": 4.0,
+        "help": False,
+    }
+    args = list(argv)
+    i = 0
+    while i < len(args):
+        a = args[i]
+        if a in ("-h", "--help"):
+            opts["help"] = True
+        elif a == "--live":
+            opts["live"] = True
+        elif a == "--dry-run":
+            opts["dry_run"] = True
+        elif a == "--json":
+            opts["json"] = True
+        elif a == "--selftest":
+            opts["selftest"] = True
+        elif a in ("--stage", "--message", "--mc-dir", "--timeout", "--verify-timeout"):
+            if i + 1 >= len(args):
+                raise UsageError("%s 缺少参数值" % a)
+            value = args[i + 1]
+            i += 1
+            if a == "--stage":
+                opts["stage"] = value
+            elif a == "--message":
+                opts["message"] = value
+            elif a == "--mc-dir":
+                opts["mc_dir"] = value
+            else:
+                try:
+                    opts["timeout" if a == "--timeout" else "verify_timeout"] = float(value)
+                except ValueError:
+                    raise UsageError("%s 需要数字" % a)
+        else:
+            raise UsageError("未知参数: %s" % a)
+        i += 1
+    return opts
+
+
+def validate_text(text):
+    """公告正文校验：单行、非空、不超长；颜色码只允许来自文案层。"""
+    body = str(text or "").strip()
+    if not body:
+        raise UsageError("公告正文不能为空")
+    if "\n" in body or "\r" in body:
+        raise UsageError("公告正文必须是单行（换行会被 RCON 协议截断）")
+    if any(ord(ch) < 32 for ch in body):
+        raise UsageError("公告正文含控制字符")
+    if len(body) > helper.MAX_BODY:
+        raise UsageError("公告正文超过 %d 字符上限" % helper.MAX_BODY)
+    return body
+
+
+def build_message(opts):
+    """按模式组装 (message, needle, label)。文案与颜色全部来自 announce_stages。"""
+    if opts["stage"] and opts["message"]:
+        raise UsageError("--stage 与 --message 只能二选一")
+    if opts["stage"]:
+        try:
+            message, needle = stages.maintenance_payload(opts["stage"])
+        except KeyError as exc:
+            raise UsageError(str(exc))
+        return message, needle, "维护阶段 %s" % opts["stage"]
+    if opts["message"]:
+        body = validate_text(opts["message"])
+        if "\u00a7" in body:
+            raise UsageError("正文不得携带 § 颜色码：配色只能由 announce_stages 提供")
+        try:
+            message, needle = stages.custom_payload(body)
+        except ValueError as exc:
+            raise UsageError(str(exc))
+        return message, needle, "自定义公告"
+    raise UsageError("必须指定 --stage 或 --message（或 --selftest）")
+
+
+def preflight(opts):
+    """发包前检查：目录与 RCON 配置。干跑只提示，不读口令。"""
+    mc_dir = opts["mc_dir"]
+    prop = os.path.join(mc_dir, "server.properties")
+    if not opts["live"]:
+        return {"ok": True, "live": False, "properties": prop,
+                "detail": "dry-run：不读取口令、不建立连接"}
+    if not os.path.isdir(mc_dir):
+        return {"ok": False, "live": True, "properties": prop,
+                "detail": "目标目录不存在: %s" % mc_dir}
+    safe = helper.safe_settings(mc_dir)
+    if not safe.get("ok"):
+        return {"ok": False, "live": True, "properties": prop,
+                "detail": "RCON 配置不可用: %s" % safe.get("error", "未知原因")}
+    return {"ok": True, "live": True, "properties": prop,
+            "detail": "RCON 配置就绪（host=%s port=%s）" % (safe["host"], safe["port"])}
+
+
+def deliver(opts, message, needle):
+    """投递：干跑只打印；真发走 announce_helper.send_say。"""
+    pre = preflight(opts)
+    result = {
+        "ok": pre["ok"],
+        "mode": "live" if opts["live"] else "dry-run",
+        "message": message,
+        "plain": stages.plain(message),
+        "needle": needle,
+        "target": pre["properties"],
+        "detail": pre["detail"],
+        "stage": "preflight",
+        "response": "",
+    }
+    if not pre["ok"]:
+        return result
+    if not opts["live"]:
+        result["stage"] = "dry-run"
+        return result
+    sent = helper.send_say(opts["mc_dir"], message, needle=needle,
+                           timeout=opts["timeout"], verify_timeout=opts["verify_timeout"])
+    result.update(sent)
+    return result
+
+
+def _selftest():
+    checks = []
+
+    def chk(name, cond):
+        checks.append((name, bool(cond)))
+
+    # 1) 阶段文案：每段都能组装，且颜色来自单一实源
+    for stage in stages.stages():
+        msg, needle = stages.maintenance_payload(stage)
+        chk("%s 阶段可组装" % stage, bool(msg and needle))
+        chk("%s 阶段为红色维护样式" % stage, msg.startswith(stages.RED))
+
+    # 2) 参数解析：默认干跑，--live 才切真发
+    chk("默认模式为干跑", parse_args(["--stage", "2min"])["live"] is False)
+    chk("--live 被识别", parse_args(["--stage", "2min", "--live"])["live"] is True)
+    chk("--json 被识别", parse_args(["--stage", "2min", "--json"])["json"] is True)
+
+    # 3) 组装规则
+    msg, needle, label = build_message({"stage": "2min", "message": None})
+    chk("阶段模式 needle 正确", needle in stages.plain(msg))
+    chk("阶段模式标签正确", label == "维护阶段 2min")
+    msg2, needle2, label2 = build_message({"stage": None, "message": "  今晚活动  "})
+    chk("自定义公告去首尾空白", needle2 == "今晚活动")
+    chk("自定义公告标签正确", label2 == "自定义公告")
+
+    def expect_usage(name, fn):
+        try:
+            fn()
+            chk(name, False)
+        except UsageError:
+            chk(name, True)
+
+    expect_usage("空正文被拒绝", lambda: build_message({"stage": None, "message": "   "}))
+    expect_usage("换行正文被拒绝",
+                 lambda: build_message({"stage": None, "message": "第一行\n第二行"}))
+    expect_usage("自带颜色码被拒绝",
+                 lambda: build_message({"stage": None, "message": "\u00a7c红"}))
+    expect_usage("超长正文被拒绝",
+                 lambda: build_message({"stage": None, "message": "x" * (helper.MAX_BODY + 1)}))
+    expect_usage("stage 与 message 互斥",
+                 lambda: build_message({"stage": "2min", "message": "x"}))
+    expect_usage("未知阶段被拒绝", lambda: build_message({"stage": "5min", "message": None}))
+    expect_usage("必须指定内容", lambda: build_message({"stage": None, "message": None}))
+
+    # 4) 干跑：全链路不建连接、不读口令
+    opts = {"live": False, "dry_run": True, "mc_dir": os.path.join(HERE, "_not_a_server"),
+            "json": False, "timeout": 8.0, "verify_timeout": 4.0}
+    res = deliver(opts, msg, needle)
+    chk("干跑成功", res["ok"] is True and res["mode"] == "dry-run")
+    chk("干跑不进入发包阶段", res["stage"] == "dry-run")
+    chk("干跑结果可 JSON 序列化", isinstance(json.dumps(res, ensure_ascii=False), str))
+    chk("干跑不回显口令", "password" not in json.dumps(res).lower())
+
+    # 5) live 预检：目录不存在时拒绝，且不尝试连接
+    live = dict(opts)
+    live["live"] = True
+    res2 = deliver(live, msg, needle)
+    chk("live 缺目录被拒绝", res2["ok"] is False and res2["stage"] == "preflight")
+    chk("live 拒绝原因可读", "不存在" in res2["detail"])
+
+    bad = sum(1 for _, ok in checks if not ok)
+    for name, ok in checks:
+        print("  [%s] %s" % ("PASS" if ok else "FAIL", name))
+    print("\n=== announce selftest: %d/%d 通过 ===" % (len(checks) - bad, len(checks)))
+    return 0 if bad == 0 else 1
+
+
+def main(argv):
+    try:
+        opts = parse_args(argv)
+    except UsageError as exc:
+        print("参数错误: %s" % exc)
+        return 2
+    if opts["help"]:
+        print(__doc__)
+        return 0
+    if opts["selftest"]:
+        return _selftest()
+    if opts["live"] and opts["dry_run"]:
+        print("参数错误: --live 与 --dry-run 互斥")
+        return 2
+    try:
+        message, needle, label = build_message(opts)
+    except UsageError as exc:
+        print("参数错误: %s" % exc)
+        return 2
+    result = deliver(opts, message, needle)
+    result["label"] = label
+    if opts["json"]:
+        print(json.dumps(result, ensure_ascii=False, indent=1))
+    else:
+        print("公告通道（唯一）｜%s｜模式=%s" % (label, result["mode"]))
+        print("目标: %s" % result["target"])
+        print("内容(带颜色码): %s" % result["message"])
+        print("内容(纯文本): %s" % result["plain"])
+        print("复验 needle: %s" % result["needle"])
+        print("结果: %s（%s）" % ("OK" if result["ok"] else "FAIL", result["detail"]))
+        if result.get("response"):
+            print("RCON 响应: %s" % result["response"])
+        if not opts["live"]:
+            print("提示: 当前为干跑；真发需显式 --live（仅在目标机执行）。")
+    return 0 if result["ok"] else 1
+
+
+if __name__ == "__main__":
+    sys.exit(main(sys.argv[1:]))
--- a/announce_helper.py
+++ b/announce_helper.py
@@ -1,6 +1,447 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce_helper.py."""
+"""announce_helper.py —— RCON 连接与发包的唯一实现（规则0.25 / 0.29）。
+
+背景：
+    公告链路里曾经有三套 RCON 代码（announce.py、重启窗口、needrestart 钩子），
+    各自处理超时与认证失败的方式不同，且其中一份把口令拼进了 argv（ps 可见）。
+    规则0.29 要求凭据「不落盘、不回显、不出机、不进 argv」；规则0.25 要求
+    RCON 连接只有一处实现。本文件就是那一处。
+
+安全约束：
+    1. 口令只在**本机内存**从 server.properties 读取，函数返回后不写任何文件；
+    2. 任何异常消息都不包含口令原文（统一经 redact 处理）；
+    3. 不把口令作为命令行参数传给子进程，本模块也不起子进程；
+    4. 只连 127.0.0.1（默认），不做远端转发。
+
+对外接口：
+    parse_properties(path)                  # 纯解析，返回 dict
+    rcon_settings(mc_dir)                   # 返回含口令的内存配置（勿打印）
+    safe_settings(mc_dir)                   # 脱敏配置，供 CLI/日志展示
+    send_say(mc_dir, message, needle=None)  # 发包 + 日志复验，返回结果 dict
+    wait_log_needle(mc_dir, needle, offset) # 在 latest.log 新增内容里复验落地
+    Rcon                                    # 最小 RCON 客户端（认证/执行/关闭）
+
+CLI：
+    python announce_helper.py --check --mc-dir /data/mcserver   # 只打印脱敏配置
+    python announce_helper.py --dry-run --message "测试"        # 不发包
+    python announce_helper.py --selftest                        # 本地自测（零连接）
+退出码：0 正常 / 2 配置或参数错误 / 1 自测失败。
+"""
+import io
+import os
+import socket
+import struct
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import time
+
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+DEFAULT_MC_DIR = "/data/mcserver"
+DEFAULT_HOST = "127.0.0.1"
+DEFAULT_PORT = 25575
+LOG_REL = os.path.join("logs", "latest.log")
+
+TYPE_AUTH = 3
+TYPE_AUTH_RESPONSE = 2
+TYPE_EXEC = 2
+TYPE_RESPONSE = 0
+
+MAX_BODY = 240          # say 命令正文上限（留足协议与命令前缀余量）
+MAX_PACKET = 1 << 20
+
+
+class RconError(Exception):
+    """RCON 失败基类；消息必须已脱敏。"""
+
+
+class RconConfigError(RconError):
+    """配置缺失/非法。"""
+
+
+class RconAuthError(RconError):
+    """认证失败。"""
+
+
+def parse_properties(path):
+    """解析 server.properties：key=value，忽略空行与 # 注释，值保留内部空格。"""
+    data = {}
+    if not os.path.isfile(path):
+        return data
+    with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
+        for raw in fh:
+            line = raw.strip()
+            if not line or line.startswith("#") or line.startswith("!"):
+                continue
+            if "=" not in line:
+                continue
+            key, value = line.split("=", 1)
+            data[key.strip()] = value.strip()
+    return data
+
+
+def _truthy(value):
+    return str(value or "").strip().lower() in ("true", "1", "yes", "on")
+
+
+def rcon_settings(mc_dir):
+    """从 server.properties 取 RCON 配置（仅内存，禁止打印返回值）。"""
+    props_path = os.path.join(mc_dir, "server.properties")
+    props = parse_properties(props_path)
+    if not props:
+        raise RconConfigError("server.properties 缺失或为空: %s" % props_path)
+    if not _truthy(props.get("enable-rcon")):
+        raise RconConfigError("server.properties 未启用 enable-rcon")
+    password = props.get("rcon.password") or ""
+    if not password:
+        raise RconConfigError("server.properties 缺少 rcon.password")
+    try:
+        port = int(props.get("rcon.port") or DEFAULT_PORT)
+    except ValueError:
+        raise RconConfigError("rcon.port 不是整数")
+    if not (0 < port < 65536):
+        raise RconConfigError("rcon.port 越界")
+    return {"enabled": True, "host": DEFAULT_HOST, "port": port, "password": password}
+
+
+def redact(text, secret=""):
+    """把口令从任意文本里抹掉（异常/日志的最后一道保险）。"""
+    out = str(text)
+    if secret:
+        out = out.replace(secret, "***")
+    return out
+
+
+def safe_settings(mc_dir):
+    """脱敏配置：只说明口令是否存在、长度，绝不返回值。"""
+    try:
+        cfg = rcon_settings(mc_dir)
+    except RconError as exc:
+        return {"ok": False, "error": str(exc), "mc_dir": mc_dir}
+    return {
+        "ok": True,
+        "mc_dir": mc_dir,
+        "host": cfg["host"],
+        "port": cfg["port"],
+        "password_set": bool(cfg["password"]),
+        "password_len": len(cfg["password"]),
+        "properties": os.path.join(mc_dir, "server.properties"),
+    }
+
+
+def _pack(req_id, ptype, body):
+    """打包一个 RCON 包：长度(4) + 请求号(4) + 类型(4) + body + 两个 NUL。"""
+    if isinstance(body, str):
+        body = body.encode("utf-8")
+    payload = struct.pack("<ii", req_id, ptype) + body + b"\x00\x00"
+    return struct.pack("<i", len(payload)) + payload
+
+
+def _parse_packet(data):
+    """解析完整包；返回 (req_id, ptype, body_text)。长度不符则抛 ValueError。"""
+    if len(data) < 10:
+        raise ValueError("RCON 包过短: %d" % len(data))
+    (length,) = struct.unpack("<i", data[:4])
+    if length < 8 or length > MAX_PACKET:
+        raise ValueError("RCON 包长度非法: %d" % length)
+    if len(data) != length + 4:
+        raise ValueError("RCON 包长度不符: 声明 %d，实际 %d" % (length, len(data) - 4))
+    req_id, ptype = struct.unpack("<ii", data[4:12])
+    body = data[12:4 + length]
+    body = body.rstrip(b"\x00")
+    return req_id, ptype, body.decode("utf-8", "replace")
+
+
+def _recv_exact(sock, n):
+    chunks = []
+    got = 0
+    while got < n:
+        part = sock.recv(n - got)
+        if not part:
+            raise RconError("RCON 连接被对端关闭")
+        chunks.append(part)
+        got += len(part)
+    return b"".join(chunks)
+
+
+def _recv_packet(sock):
+    head = _recv_exact(sock, 4)
+    (length,) = struct.unpack("<i", head)
+    if length < 8 or length > MAX_PACKET:
+        raise RconError("RCON 响应长度非法: %d" % length)
+    return _parse_packet(head + _recv_exact(sock, length))
+
+
+class Rcon(object):
+    """最小 RCON 客户端：认证一次，可连续执行命令。"""
+
+    def __init__(self, host, port, password, timeout=8.0):
+        self.host = host
+        self.port = int(port)
+        self._password = password
+        self.timeout = float(timeout)
+        self._sock = None
+        self._next_id = 1
+
+    def __enter__(self):
+        self.connect()
+        return self
+
+    def __exit__(self, exc_type, exc, tb):
+        self.close()
+        return False
+
+    def connect(self):
+        try:
+            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
+            self._sock.settimeout(self.timeout)
+        except OSError as exc:
+            raise RconError(redact("RCON 连接失败 %s:%s: %s" % (self.host, self.port, exc),
+                                   self._password))
+        self._sock.sendall(_pack(self._next_id, TYPE_AUTH, self._password))
+        try:
+            req_id, _ptype, _body = _recv_packet(self._sock)
+        except (OSError, ValueError) as exc:
+            self.close()
+            raise RconError(redact("RCON 认证读取失败: %s" % exc, self._password))
+        if req_id == -1:
+            self.close()
+            raise RconAuthError("RCON 认证失败（口令不匹配或 IP 未放行）")
+        self._next_id += 1
+        return self
+
+    def command(self, cmd):
+        """执行一条命令，返回文本响应（可能为空；say 在部分服务端实现里为空）。"""
+        if self._sock is None:
+            raise RconError("RCON 尚未连接")
+        req_id = self._next_id
+        self._next_id += 1
+        try:
+            self._sock.sendall(_pack(req_id, TYPE_EXEC, cmd))
+        except OSError as exc:
+            raise RconError(redact("RCON 发送失败: %s" % exc, self._password))
+        texts = []
+        try:
+            while True:
+                rid, ptype, body = _recv_packet(self._sock)
+                if rid != req_id:
+                    continue
+                if body:
+                    texts.append(body)
+                if ptype == TYPE_RESPONSE:
+                    break
+        except (socket.timeout, OSError, ValueError):
+            # 超时即认为响应已结束；是否有内容由调用方的日志复验兜底。
+            pass
+        return "\n".join(texts)
+
+    def close(self):
+        sock, self._sock = self._sock, None
+        if sock is not None:
+            try:
+                sock.close()
+            except OSError:
+                pass
+
+
+def sanitize_say(message):
+    """压成单行、去掉控制字符、限制长度；保留 § 颜色码（它们由文案层提供）。"""
+    text = str(message or "").replace("\r", " ").replace("\n", " ")
+    text = "".join(ch for ch in text if ch == "\u00a7" or ord(ch) >= 32)
+    text = " ".join(text.split(" ")).strip()
+    if not text:
+        raise ValueError("公告正文为空")
+    if len(text) > MAX_BODY:
+        text = text[:MAX_BODY - 1] + "…"
+    return text
+
+
+def log_offset(mc_dir):
+    """返回 latest.log 当前字节偏移；文件不存在返回 0。"""
+    path = os.path.join(mc_dir, LOG_REL)
+    try:
+        return os.path.getsize(path)
+    except OSError:
+        return 0
+
+
+def wait_log_needle(mc_dir, needle, offset=0, timeout=4.0, poll=0.2):
+    """在 latest.log 的 offset 之后等待 needle 出现（证明公告真正落地）。"""
+    path = os.path.join(mc_dir, LOG_REL)
+    deadline = time.time() + max(0.0, timeout)
+    while True:
+        try:
+            with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
+                try:
+                    fh.seek(offset)
+                except OSError:
+                    fh.seek(0)
+                chunk = fh.read()
+        except OSError:
+            chunk = ""
+        if needle and needle in chunk:
+            return True
+        if time.time() >= deadline:
+            return False
+        time.sleep(poll)
+
+
+def send_say(mc_dir, message, needle=None, timeout=8.0, verify_timeout=4.0):
+    """经 RCON 发送 say 并在日志复验。返回 dict，任何路径都不回显口令。
+
+    返回字段：
+        ok      是否确认落地（发包成功且日志复验通过；无日志可读时按已发包计）
+        stage   sent / verify / config / connect / auth / send / exception
+        detail  可读说明（已脱敏）
+        response RCON 文本响应（可能为空）
+    """
+    try:
+        text = sanitize_say(message)
+    except ValueError as exc:
+        return {"ok": False, "stage": "validate", "detail": str(exc), "response": ""}
+    try:
+        cfg = rcon_settings(mc_dir)
+    except RconError as exc:
+        return {"ok": False, "stage": "config", "detail": str(exc), "response": ""}
+    offset = log_offset(mc_dir) if needle else 0
+    client = Rcon(cfg["host"], cfg["port"], cfg["password"], timeout=timeout)
+    try:
+        client.connect()
+    except RconAuthError as exc:
+        return {"ok": False, "stage": "auth", "detail": redact(str(exc), cfg["password"]),
+                "response": ""}
+    except RconError as exc:
+        return {"ok": False, "stage": "connect", "detail": redact(str(exc), cfg["password"]),
+                "response": ""}
+    try:
+        response = client.command("say " + text)
+    except RconError as exc:
+        return {"ok": False, "stage": "send", "detail": redact(str(exc), cfg["password"]),
+                "response": ""}
+    finally:
+        client.close()
+    if needle:
+        if wait_log_needle(mc_dir, needle, offset, timeout=verify_timeout):
+            return {"ok": True, "stage": "verify", "detail": "日志复验通过", "response": response}
+        return {"ok": True, "stage": "sent", "detail": "已发包，但日志未在时限内出现 needle",
+                "response": response}
+    return {"ok": True, "stage": "sent", "detail": "已发包（未要求日志复验）",
+            "response": response}
+
+
+def _selftest():
+    checks = []
+
+    def chk(name, cond):
+        checks.append((name, bool(cond)))
+
+    tmp = tempfile.mkdtemp(prefix="announce-helper-")
+    props = os.path.join(tmp, "server.properties")
+    with io.open(props, "w", encoding="utf-8", newline="") as fh:
+        fh.write("# 测试用配置\n"
+                 "enable-rcon=true\n"
+                 "rcon.port=25599\n"
+                 "rcon.password=abc=def with space\n"
+                 "motd=hello\n")
+    parsed = parse_properties(props)
+    chk("properties 解析键值", parsed.get("motd") == "hello")
+    chk("properties 值保留内部空格与等号", parsed.get("rcon.password") == "abc=def with space")
+    cfg = rcon_settings(tmp)
+    chk("rcon_settings 读取端口", cfg["port"] == 25599)
+    chk("rcon_settings 读取口令", cfg["password"] == "abc=def with space")
+    safe = safe_settings(tmp)
+    chk("safe_settings 不含口令原文", "abc=def" not in repr(safe))
+    chk("safe_settings 标注已设置口令", safe.get("password_set") is True)
+    chk("redact 抹除口令", "abc=def" not in redact("认证 abc=def with space 失败", cfg["password"]))
+
+    packet = _pack(7, TYPE_EXEC, "say 你好")
+    rid, ptype, body = _parse_packet(packet)
+    chk("RCON 包往返请求号", rid == 7)
+    chk("RCON 包往返类型", ptype == TYPE_EXEC)
+    chk("RCON 包往返 UTF-8 正文", body == "say 你好")
+    try:
+        _parse_packet(b"\x00\x00")
+        chk("短包必须被拒绝", False)
+    except ValueError:
+        chk("短包必须被拒绝", True)
+
+    msg = sanitize_say("第一行\n第二行\u0001  多余空格")
+    chk("sanitize 压成单行并去控制字符", "\n" not in msg and "\u0001" not in msg)
+    chk("sanitize 保留颜色码", sanitize_say("\u00a7c红").startswith("\u00a7c"))
+    long_msg = sanitize_say("x" * 400)
+    chk("sanitize 限制长度", len(long_msg) <= MAX_BODY)
+    try:
+        sanitize_say("   ")
+        chk("空公告必须被拒绝", False)
+    except ValueError:
+        chk("空公告必须被拒绝", True)
+
+    log_dir = os.path.join(tmp, "logs")
+    os.makedirs(log_dir, exist_ok=True)
+    log_path = os.path.join(log_dir, "latest.log")
+    with io.open(log_path, "w", encoding="utf-8", newline="") as fh:
+        fh.write("[old] 服务器将在 2 分钟后重启维护\n")
+    off = log_offset(tmp)
+    with io.open(log_path, "a", encoding="utf-8", newline="") as fh:
+        fh.write("[new] 服务器将在 2 分钟后重启维护\n")
+    chk("日志偏移后复验命中", wait_log_needle(tmp, "服务器将在 2 分钟后重启维护", off, timeout=0.1))
+    chk("日志旧内容不误判", not wait_log_needle(tmp, "旧内容不存在", off, timeout=0.1))
+    chk("日志缺失不抛异常", wait_log_needle(os.path.join(tmp, "nope"), "x", 0, timeout=0.1) is False)
+
+    bad_dir = os.path.join(tmp, "bad")
+    os.makedirs(bad_dir, exist_ok=True)
+    with io.open(os.path.join(bad_dir, "server.properties"), "w", encoding="utf-8", newline="") as fh:
+        fh.write("enable-rcon=false\nrcon.password=secret-value\n")
+    chk("未启用 RCON 报配置错误", safe_settings(bad_dir).get("ok") is False)
+    chk("配置错误不泄露口令", "secret-value" not in repr(safe_settings(bad_dir)))
+
+    bad = sum(1 for _, ok in checks if not ok)
+    for name, ok in checks:
+        print("  [%s] %s" % ("PASS" if ok else "FAIL", name))
+    print("\n=== announce_helper selftest: %d/%d 通过 ===" % (len(checks) - bad, len(checks)))
+    return 0 if bad == 0 else 1
+
+
+def _arg_value(args, flag, default=None):
+    if flag in args:
+        i = args.index(flag)
+        if i + 1 < len(args):
+            return args[i + 1]
+    return default
+
+
+def main(argv):
+    args = list(argv or [])
+    if not args or args[0] in ("-h", "--help"):
+        print(__doc__)
+        return 0
+    if "--selftest" in args:
+        return _selftest()
+    mc_dir = _arg_value(args, "--mc-dir", DEFAULT_MC_DIR)
+    if "--check" in args:
+        safe = safe_settings(mc_dir)
+        print("RCON 配置检查（脱敏）")
+        for key in ("ok", "mc_dir", "host", "port", "password_set", "password_len", "error"):
+            if key in safe:
+                print("  %-13s %s" % (key + ":", safe[key]))
+        return 0 if safe.get("ok") else 2
+    if "--dry-run" in args:
+        message = _arg_value(args, "--message", "（未提供 --message）")
+        try:
+            text = sanitize_say(message)
+        except ValueError as exc:
+            print("错误: %s" % exc)
+            return 2
+        print("[dry-run] 将发送: say %s" % text)
+        print("[dry-run] 未建立任何 RCON 连接")
+        return 0
+    print("未知参数: %s（见 --help）" % " ".join(args))
+    return 2
+
+
+if __name__ == "__main__":
+    sys.exit(main(sys.argv[1:]))
--- a/announce_stages.py
+++ b/announce_stages.py
@@ -1,6 +1,189 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement announce_stages.py."""
+"""announce_stages.py —— 公告文案与配色的唯一事实源（规则0.24）。
+
+为什么单独成文件：
+    过去「重启倒计时」的文案抄了四份（人工公告、needrestart 钩子、重启窗口脚本、
+    面板按钮），改一个字要追四处，实测漏改过一次，导致 T-10s 仍写着「2 分钟」。
+    规则0.24 要求「一处一事」：任何对外发声的**文字与颜色**只能从这里取。
+    其它脚本只允许调用本模块，不得自带 § 颜色码或复写文案。
+
+配色约定（规则0.24）：
+    - 重启/维护类：整条红色（§c），高优先级、不可忽略；
+    - 常规提示：金色标题 + 白色正文；
+    - 成功/恢复：绿色。
+    颜色码集中在本文件，调用方不接触原始 § 字符串。
+
+对外接口：
+    maintenance_payload(stage) -> (message, needle)
+        stage ∈ STAGE_GAPS；message 是可直接交给 RCON `say` 的完整文本，
+        needle 是不含颜色码的纯文本片段，供 announce_helper 在 latest.log 中复验落地。
+    custom_payload(text) -> (message, needle)
+        人工自定义公告：标题与颜色仍由本模块决定，调用方只提供正文。
+    stages() / stage_gap(stage)
+        供编排脚本（needrestart 钩子、重启窗口）取阶段顺序与间隔。
+
+CLI：
+    python announce_stages.py --list
+    python announce_stages.py --stage 2min
+    python announce_stages.py --selftest
+"""
 import sys
-print("TODO")
-sys.exit(2)
+
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+# ---------------------------------------------------------------------------
+# 配色（唯一出处）
+# ---------------------------------------------------------------------------
+RED = "\u00a7c"
+GOLD = "\u00a76"
+YELLOW = "\u00a7e"
+WHITE = "\u00a7f"
+GRAY = "\u00a77"
+GREEN = "\u00a7a"
+BOLD = "\u00a7l"
+RESET = "\u00a7r"
+
+HEADER_MAINT = "【维护】"
+HEADER_NOTICE = "【公告】"
+
+# ---------------------------------------------------------------------------
+# 维护倒计时：三阶段文案 + 阶段间隔（秒）
+# 间隔合计 110 + 50 = 160s，给发包与日志复验留出余量。
+# ---------------------------------------------------------------------------
+MAINT_STAGES = {
+    "2min": {
+        "body": "服务器将在 2 分钟后重启维护，请提前回城并下线，避免掉落损失。",
+        "gap": 110,
+    },
+    "1min": {
+        "body": "服务器将在 1 分钟后重启维护，请立即停止操作并安全下线。",
+        "gap": 50,
+    },
+    "10s": {
+        "body": "服务器将在 10 秒后重启维护，现在请立刻下线。",
+        "gap": 0,
+    },
+}
+
+STAGE_ORDER = ("2min", "1min", "10s")
+STAGE_GAPS = {name: MAINT_STAGES[name]["gap"] for name in STAGE_ORDER}
+
+
+def stages():
+    """按播报顺序返回阶段名。"""
+    return list(STAGE_ORDER)
+
+
+def stage_gap(stage):
+    """返回该阶段播报后到下一阶段的等待秒数。"""
+    if stage not in STAGE_GAPS:
+        raise KeyError("未知公告阶段: %s" % stage)
+    return STAGE_GAPS[stage]
+
+
+def _wrap(header, body, color):
+    """统一排版：整条同色，标题加粗，结尾 RESET，杜绝调用方各写一套。"""
+    body = body.strip()
+    if not body:
+        raise ValueError("公告正文不能为空")
+    if "\n" in body or "\r" in body:
+        raise ValueError("公告正文必须是单行文本")
+    return "%s%s%s%s %s%s" % (color, BOLD, header, RESET, color, body) + RESET
+
+
+def maintenance_payload(stage):
+    """返回 (完整消息, 复验 needle)。维护类整条红色（规则0.24）。"""
+    if stage not in MAINT_STAGES:
+        raise KeyError("未知公告阶段: %s（可选: %s）" % (stage, ", ".join(STAGE_ORDER)))
+    body = MAINT_STAGES[stage]["body"]
+    message = _wrap(HEADER_MAINT, body, RED)
+    return message, body
+
+
+def custom_payload(text):
+    """人工公告：标题金色 + 正文白色。正文由调用方负责，颜色不外泄。"""
+    body = (text or "").strip()
+    if "\u00a7" in body:
+        raise ValueError("正文不得携带 § 颜色码：配色只能由 announce_stages 提供")
+    message = "%s%s%s%s %s%s%s" % (GOLD, BOLD, HEADER_NOTICE, RESET, WHITE, body, RESET)
+    return message, body
+
+
+def plain(message):
+    """去掉 § 格式码，得到可写日志/可做 needle 的纯文本。"""
+    out = []
+    i = 0
+    while i < len(message):
+        if message[i] == "\u00a7" and i + 1 < len(message):
+            i += 2
+            continue
+        out.append(message[i])
+        i += 1
+    return "".join(out)
+
+
+def _selftest():
+    checks = []
+
+    def chk(name, cond):
+        checks.append((name, bool(cond)))
+
+    chk("阶段顺序固定为 2min/1min/10s", stages() == ["2min", "1min", "10s"])
+    chk("阶段间隔单调不增", STAGE_GAPS["2min"] >= STAGE_GAPS["1min"] >= STAGE_GAPS["10s"] >= 0)
+    for stage in stages():
+        msg, needle = maintenance_payload(stage)
+        chk("%s 文案非空" % stage, bool(msg and needle))
+        chk("%s 维护类整条红色" % stage, msg.startswith(RED) and msg.endswith(RESET))
+        chk("%s 单行" % stage, "\n" not in msg and "\r" not in msg)
+        chk("%s needle 不含颜色码" % stage, "\u00a7" not in needle)
+        chk("%s needle 是消息纯文本片段" % stage, needle in plain(msg))
+    msg, needle = custom_payload("今晚 20:00 活动开启")
+    chk("自定义公告标题金色", msg.startswith(GOLD))
+    chk("自定义公告 needle 正确", needle == "今晚 20:00 活动开启")
+    try:
+        custom_payload("§c自带颜色")
+        chk("拒绝调用方自带颜色", False)
+    except ValueError:
+        chk("拒绝调用方自带颜色", True)
+    try:
+        maintenance_payload("5min")
+        chk("拒绝未知阶段", False)
+    except KeyError:
+        chk("拒绝未知阶段", True)
+    bad = sum(1 for _, ok in checks if not ok)
+    for name, ok in checks:
+        print("  [%s] %s" % ("PASS" if ok else "FAIL", name))
+    print("\n=== announce_stages selftest: %d/%d 通过 ===" % (len(checks) - bad, len(checks)))
+    return 0 if bad == 0 else 1
+
+
+def main(argv):
+    args = list(argv or [])
+    if not args or args[0] in ("-h", "--help"):
+        print(__doc__)
+        return 0
+    if args[0] == "--list":
+        for name in stages():
+            print("%-5s gap=%3ds  %s" % (name, STAGE_GAPS[name], MAINT_STAGES[name]["body"]))
+        return 0
+    if args[0] == "--stage" and len(args) >= 2:
+        try:
+            message, needle = maintenance_payload(args[1])
+        except KeyError as exc:
+            print("错误: %s" % exc)
+            return 2
+        print(message)
+        print("needle: %s" % needle)
+        return 0
+    if args[0] == "--selftest":
+        return _selftest()
+    print("未知参数: %s（见 --help）" % " ".join(args))
+    return 2
+
+
+if __name__ == "__main__":
+    sys.exit(main(sys.argv[1:]))
--- a/taletown-brief.py
+++ b/taletown-brief.py
@@ -1,6 +1,308 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement taletown-brief.py."""
+"""taletown-brief.py —— 会话简报（规则0.13-6，只读）。
+
+目的：
+    每次新会话开始时，人（或代理）都要重读一遍 CHANGELOG、批次看板、证据包目录
+    才能知道「昨天做到哪、今天该做什么」。重复读取既慢又容易漏。本脚本把这些
+    事实源压成一屏简报：只做读取与汇总，**不写任何文件、不连任何服务器**。
+
+数据来源（全部是本地文本，缺失时显式标注而不是猜测）：
+    - CHANGELOG.md        最近若干条变更（条目头 + 首行摘要）
+    - BATCH_BOARD.md      批次表行数与进行中/已完成计数
+    - FILE_REGISTRY.md    是否存在（不解析内容，避免格式耦合）
+    - gates.json          注册闸门数 / 实际存在数 / 缺失数
+    - _demands/<ID>/      证据包数量与最新几个；有 06_ 视为已关闭
+    - _issue_inbox/issues.json（若存在）问题聚合计数
+    - git                 当前分支、HEAD、工作区是否干净（纯本地命令）
+
+用法：
+    python taletown-brief.py                 # 文本简报
+    python taletown-brief.py --json          # 机器可读
+    python taletown-brief.py --root E:/proj  # 指定项目根
+    python taletown-brief.py --strict        # 核心文档缺失时返回 1
+退出码：0 正常（缺失也照常输出）/ 1 --strict 且核心文档缺失 / 2 参数错误。
+"""
+import io
+import json
+import os
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import time
+
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+CORE_DOCS = ("CHANGELOG.md", "BATCH_BOARD.md", "FILE_REGISTRY.md")
+MAX_ENTRIES = 5
+SUMMARY_CHARS = 72
+
+
+def find_root(start):
+    """向上寻找含 gates.json 或 AGENTS.md 的目录；找不到就用起点。"""
+    cur = os.path.abspath(start)
+    for _ in range(12):
+        if os.path.isfile(os.path.join(cur, "gates.json")) or \
+                os.path.isfile(os.path.join(cur, "AGENTS.md")):
+            return cur
+        parent = os.path.dirname(cur)
+        if parent == cur:
+            break
+        cur = parent
+    return os.path.abspath(start)
+
+
+def read_text(path):
+    try:
+        with io.open(path, encoding="utf-8", errors="ignore") as fh:
+            return fh.read()
+    except OSError:
+        return ""
+
+
+def line_count(path):
+    return len(read_text(path).splitlines()) if os.path.isfile(path) else 0
+
+
+def git_info(root):
+    """只读 git 快照；失败时返回 available=False，不阻断简报。"""
+    def git(*args):
+        try:
+            proc = subprocess.run(["git"] + list(args), cwd=root, capture_output=True,
+                                  timeout=10)
+            return proc.returncode, (proc.stdout or b"").decode("utf-8", "replace").strip()
+        except Exception:  # noqa: BLE001
+            return 99, ""
+
+    rc, branch = git("rev-parse", "--abbrev-ref", "HEAD")
+    if rc != 0:
+        return {"available": False, "branch": "", "head": "", "dirty": -1}
+    _rc, head = git("rev-parse", "--short", "HEAD")
+    _rc, status = git("status", "--porcelain")
+    dirty = len([ln for ln in status.splitlines() if ln.strip()])
+    return {"available": True, "branch": branch, "head": head, "dirty": dirty}
+
+
+def changelog_entries(root, limit=MAX_ENTRIES):
+    """取 CHANGELOG 前 limit 条（## 开头）的标题与首行摘要。"""
+    path = os.path.join(root, "CHANGELOG.md")
+    if not os.path.isfile(path):
+        return []
+    lines = read_text(path).splitlines()
+    entries = []
+    current = None
+    for line in lines:
+        if line.startswith("## "):
+            if current is not None:
+                entries.append(current)
+                if len(entries) >= limit:
+                    return entries
+            current = {"title": line[3:].strip(), "summary": ""}
+        elif current is not None and line.strip() and not line.startswith("#"):
+            if not current["summary"]:
+                current["summary"] = line.strip()[:SUMMARY_CHARS]
+    if current is not None and len(entries) < limit:
+        entries.append(current)
+    return entries
+
+
+def board_summary(root):
+    """批次表：总行数 + 进行中/已完成粗略计数（按关键词，找不到就报 0 不猜测）。"""
+    path = os.path.join(root, "BATCH_BOARD.md")
+    if not os.path.isfile(path):
+        return {"present": False, "rows": 0, "active": 0, "done": 0}
+    rows = active = done = 0
+    for line in read_text(path).splitlines():
+        stripped = line.strip()
+        if not stripped.startswith("|") or "---" in stripped:
+            continue
+        cells = [c.strip() for c in stripped.strip("|").split("|")]
+        if not cells or cells[0] in ("批次", "ID", "编号", "id", "Id"):
+            continue
+        rows += 1
+        joined = " ".join(cells).upper()
+        if any(word in joined for word in ("进行中", "进行", "OPEN", "WIP", "IN_PROGRESS")):
+            active += 1
+        elif any(word in joined for word in ("已完成", "完成", "关闭", "DONE", "CLOSED")):
+            done += 1
+    return {"present": True, "rows": rows, "active": active, "done": done}
+
+
+def gates_summary(root):
+    path = os.path.join(root, "gates.json")
+    if not os.path.isfile(path):
+        return {"present": False, "registered": 0, "present_files": 0, "missing": []}
+    try:
+        with io.open(path, encoding="utf-8") as fh:
+            cfg = json.load(fh)
+    except (OSError, ValueError):
+        return {"present": False, "registered": 0, "present_files": 0,
+                "missing": ["gates.json 无法解析"]}
+    names = [g.get("file") for g in cfg.get("gates") or [] if g.get("file")]
+    present = [n for n in names if os.path.isfile(os.path.join(root, n))]
+    missing = [n for n in names if not os.path.isfile(os.path.join(root, n))]
+    return {"present": True, "registered": len(names),
+            "present_files": len(present), "missing": missing}
+
+
+def demands_summary(root, limit=5):
+    base = os.path.join(root, "_demands")
+    if not os.path.isdir(base):
+        return {"count": 0, "open": 0, "closed": 0, "latest": []}
+    names = sorted([n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))])
+    open_ids, closed_ids = [], []
+    for name in names:
+        pack = os.path.join(base, name)
+        has_close = any(f.startswith("06_") for f in os.listdir(pack))
+        (closed_ids if has_close else open_ids).append(name)
+    return {"count": len(names), "open": len(open_ids), "closed": len(closed_ids),
+            "latest": names[-limit:][::-1]}
+
+
+def issues_summary(root):
+    path = os.path.join(root, "_issue_inbox", "issues.json")
+    if not os.path.isfile(path):
+        return {"present": False, "high": 0, "medium": 0, "low": 0, "total": 0}
+    try:
+        with io.open(path, encoding="utf-8") as fh:
+            doc = json.load(fh)
+    except (OSError, ValueError):
+        return {"present": False, "high": 0, "medium": 0, "low": 0, "total": 0}
+    items = doc.get("issues") or []
+    counts = {"high": 0, "medium": 0, "low": 0}
+    for item in items:
+        severity = str(item.get("severity") or "low").lower()
+        counts[severity if severity in counts else "low"] += 1
+    return {"present": True, "total": len(items), **counts}
+
+
+def gather(root):
+    docs = {name: {"present": os.path.isfile(os.path.join(root, name)),
+                   "lines": line_count(os.path.join(root, name))}
+            for name in CORE_DOCS}
+    return {
+        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
+        "root": root,
+        "git": git_info(root),
+        "docs": docs,
+        "changelog": changelog_entries(root),
+        "board": board_summary(root),
+        "gates": gates_summary(root),
+        "demands": demands_summary(root),
+        "issues": issues_summary(root),
+        "root_entries": len([e for e in os.listdir(root) if not e.startswith("__")]),
+    }
+
+
+def render(data):
+    out = []
+    out.append("TaleTown 会话简报（只读）｜%s" % data["generated_at"])
+    out.append("根目录: %s" % data["root"])
+    git = data["git"]
+    if git["available"]:
+        out.append("Git: %s @ %s ｜ 未提交改动 %d 项" % (
+            git["branch"], git["head"], git["dirty"]))
+    else:
+        out.append("Git: 不可用（非仓库或 git 未安装）")
+    docs = data["docs"]
+    out.append("文档: " + " ｜ ".join(
+        "%s=%s(%d行)" % (name, "有" if info["present"] else "缺", info["lines"])
+        for name, info in docs.items()))
+    board = data["board"]
+    if board["present"]:
+        out.append("批次: 表行 %d ｜ 进行中 %d ｜ 已完成 %d" % (
+            board["rows"], board["active"], board["done"]))
+    else:
+        out.append("批次: BATCH_BOARD.md 缺失")
+    gates = data["gates"]
+    if gates["present"]:
+        out.append("闸门: 注册 %d ｜ 存在 %d ｜ 缺失 %d" % (
+            gates["registered"], gates["present_files"], len(gates["missing"])))
+        if gates["missing"]:
+            out.append("  缺失: " + ", ".join(gates["missing"][:10]) +
+                       (" …" if len(gates["missing"]) > 10 else ""))
+    else:
+        out.append("闸门: gates.json 缺失（事实源不可用）")
+    demands = data["demands"]
+    out.append("证据包: %d 个 ｜ 进行中 %d ｜ 已关闭 %d%s" % (
+        demands["count"], demands["open"], demands["closed"],
+        (" ｜ 最新: " + ", ".join(demands["latest"])) if demands["latest"] else ""))
+    issues = data["issues"]
+    if issues["present"]:
+        out.append("问题 inbox: 共 %d ｜ 高 %d / 中 %d / 低 %d" % (
+            issues["total"], issues["high"], issues["medium"], issues["low"]))
+    else:
+        out.append("问题 inbox: 未生成（需要时跑 python issue-inbox.py）")
+    entries = data["changelog"]
+    out.append("")
+    if entries:
+        out.append("最近变更:")
+        for entry in entries:
+            out.append("  ## %s" % entry["title"])
+            if entry["summary"]:
+                out.append("     %s" % entry["summary"])
+    else:
+        out.append("最近变更: CHANGELOG.md 缺失或无条目")
+    out.append("")
+    out.append("（本简报只读：不写文件、不联网、不动服务。）")
+    return "\n".join(out)
+
+
+def parse_args(argv):
+    opts = {"root": None, "json": False, "strict": False, "help": False}
+    args = list(argv)
+    i = 0
+    while i < len(args):
+        arg = args[i]
+        if arg in ("-h", "--help"):
+            opts["help"] = True
+        elif arg == "--json":
+            opts["json"] = True
+        elif arg == "--strict":
+            opts["strict"] = True
+        elif arg == "--root":
+            if i + 1 >= len(args):
+                raise SystemExit(_usage_error("--root 缺少目录"))
+            i += 1
+            opts["root"] = args[i]
+        else:
+            raise SystemExit(_usage_error("未知参数: %s" % arg))
+        i += 1
+    return opts
+
+
+def _usage_error(message):
+    print("参数错误: %s" % message)
+    return 2
+
+
+def main(argv=None):
+    try:
+        opts = parse_args(sys.argv[1:] if argv is None else argv)
+    except SystemExit as exc:
+        return int(exc.code or 0)
+    if opts["help"]:
+        print(__doc__)
+        return 0
+    start = opts["root"] or os.path.dirname(os.path.abspath(__file__))
+    root = find_root(start)
+    if not os.path.isdir(root):
+        print("参数错误: 目录不存在: %s" % root)
+        return 2
+    data = gather(root)
+    if opts["json"]:
+        print(json.dumps(data, ensure_ascii=False, indent=1))
+    else:
+        print(render(data))
+    if opts["strict"]:
+        missing = [name for name, info in data["docs"].items() if not info["present"]]
+        if missing:
+            print("严格模式: 核心文档缺失 %s" % ", ".join(missing))
+            return 1
+    return 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/issue-inbox.py
+++ b/issue-inbox.py
@@ -1,6 +1,318 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement issue-inbox.py."""
+"""issue-inbox.py —— 项目「待处理问题」聚合器（只读展示）。
+
+为什么需要它：
+    问题散落在五个地方：闸门注册表里登记了但没实现的文件、各检查器的 result JSON、
+    删除闸的阻断日志、未关闭的证据包、以及跨文档重复抄写的长行。每次靠人回忆去
+    逐个翻，必然漏。本工具把这些来源统一成一份带严重级的清单——**只读聚合**，
+    默认不写文件、不联网、不连 SSH；落盘必须显式 `--write`。
+
+数据来源：
+    gates.json                    注册了但文件不存在（治理空洞）
+    *_result.json                 检查器结果为 solved=false / defects>0
+    _deletion_log.jsonl           delete-guard 的 blocked 记录
+    _demands/<ID>/                缺少 06_ 关闭件的进行中证据包
+    CHANGELOG.md + BATCH_BOARD.md 跨文档重复长行（阈值取 gates.json）
+
+用法：
+    python issue-inbox.py                  # 打印清单（只读）
+    python issue-inbox.py --json           # 机器可读
+    python issue-inbox.py --write          # 额外写 _issue_inbox/issues.json（本地）
+    python issue-inbox.py --strict         # 存在 high 级问题时返回 1
+    python issue-inbox.py --no-prod        # 兼容开关：本工作区本来就不连生产
+    python issue-inbox.py --upload         # 明确拒绝：本工作区禁止 SSH/生产
+退出码：0 正常 / 1 --strict 且有 high / 2 参数错误或请求了被禁止的上传。
+"""
+import io
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import time
+
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+SEVERITY_ORDER = ("high", "medium", "low")
+RESULT_SKIP = ("_p1c_result.json", "_p1c_full_result.json")
+
+
+def read_text(path):
+    try:
+        with io.open(path, encoding="utf-8", errors="ignore") as fh:
+            return fh.read()
+    except OSError:
+        return ""
+
+
+def load_json(path, default):
+    try:
+        with io.open(path, encoding="utf-8") as fh:
+            return json.load(fh)
+    except (OSError, ValueError):
+        return default
+
+
+def add(issues, severity, source, title, detail, fix):
+    issues.append({
+        "id": "%s-%02d" % (source.upper().replace("_", "-"), len(issues) + 1),
+        "severity": severity,
+        "source": source,
+        "title": title,
+        "detail": detail,
+        "fix": fix,
+    })
+
+
+def scan_missing_gates(root, issues):
+    """治理空洞：注册表里有的文件实际不存在（闸门写着、落地为零）。"""
+    cfg = load_json(os.path.join(root, "gates.json"), None)
+    if not isinstance(cfg, dict):
+        add(issues, "high", "gates", "gates.json 缺失或无法解析",
+            "项目根下没有可解析的 gates.json，闸门事实源不可用。",
+            "恢复 gates.json（唯一注册表）后再重跑本工具。")
+        return 0
+    missing = [g.get("file") for g in cfg.get("gates") or []
+               if g.get("file") and not os.path.isfile(os.path.join(root, g["file"]))]
+    if missing:
+        add(issues, "high", "gates", "%d 个注册闸门文件缺失" % len(missing),
+            "注册但不存在: " + ", ".join(missing[:20]) +
+            (" …" if len(missing) > 20 else ""),
+            "补齐实现，或从 gates.json 移除已废弃条目（二选一，不许两边都留）。")
+    return len(missing)
+
+
+def scan_results(root, issues):
+    """检查器结论：solved=false 或 defects>0 的 result JSON。"""
+    found = 0
+    for name in sorted(os.listdir(root)):
+        if not name.endswith("_result.json") or name in RESULT_SKIP:
+            continue
+        path = os.path.join(root, name)
+        if not os.path.isfile(path):
+            continue
+        data = load_json(path, None)
+        if not isinstance(data, dict):
+            add(issues, "medium", "results", "%s 无法解析" % name,
+                "结果是非法 JSON，检查器可能中途崩溃。", "重跑对应检查器并查看 stderr。")
+            found += 1
+            continue
+        solved = data.get("solved")
+        defects = data.get("defects")
+        if solved is False or (isinstance(defects, (int, float)) and defects > 0):
+            found += 1
+            add(issues, "medium", "results", "%s 未通过" % name,
+                "solved=%s defects=%s fails=%s" % (
+                    solved, defects, data.get("fails") or data.get("failed") or "未知"),
+                "按该检查器的失败项逐条修复，不要改结果文件。")
+    return found
+
+
+def scan_deletion_log(root, issues, limit=5):
+    """删除闸阻断记录：出现即说明有人尝试删除受保护对象。"""
+    path = os.path.join(root, "_deletion_log.jsonl")
+    if not os.path.isfile(path):
+        return 0
+    blocked = []
+    for line in read_text(path).splitlines():
+        line = line.strip()
+        if not line:
+            continue
+        try:
+            entry = json.loads(line)
+        except ValueError:
+            continue
+        if str(entry.get("action")) == "blocked":
+            blocked.append(entry)
+    if not blocked:
+        return 0
+    latest = blocked[-1]
+    add(issues, "high", "deletion", "%d 次删除被闸门阻断" % len(blocked),
+        "最近一次: 时间=%s 目标=%s 理由=%s" % (
+            latest.get("time", "未知"), str(latest.get("target", ""))[:80],
+            "; ".join(latest.get("reasons") or [])[:120]),
+        "核对是否为误操作；确需清理走 delete-guard.py plan 隔离流程。")
+    return len(blocked)
+
+
+def scan_open_demands(root, issues):
+    """进行中的证据包：没有 06_ 关闭件即视为未闭环。"""
+    base = os.path.join(root, "_demands")
+    if not os.path.isdir(base):
+        return 0
+    opened = 0
+    for name in sorted(os.listdir(base)):
+        pack = os.path.join(base, name)
+        if not os.path.isdir(pack):
+            continue
+        files = os.listdir(pack)
+        if any(f.startswith("06_") for f in files):
+            continue
+        opened += 1
+        add(issues, "low", "demands", "证据包未关闭: %s" % name,
+            "包含文件: " + ", ".join(sorted(files)[:8]) +
+            (" …" if len(files) > 8 else ""),
+            "补齐 06_ 关闭件并登记结论，或说明为何保留。")
+    return opened
+
+
+def scan_cross_doc_duplicates(root, issues):
+    """跨文档重复长行：同一事实两处抄写，改一处必漏另一处（与 I11 同阈值）。"""
+    cfg = load_json(os.path.join(root, "gates.json"), {})
+    limits = (cfg or {}).get("limits") or {}
+    min_chars = int(limits.get("cross_doc_min_chars") or 80)
+    changelog = os.path.join(root, "CHANGELOG.md")
+    board = os.path.join(root, "BATCH_BOARD.md")
+    if not (os.path.isfile(changelog) and os.path.isfile(board)):
+        return 0
+    seen = set()
+    duplicated = set()
+    for path in (changelog, board):
+        for line in read_text(path).splitlines():
+            line = line.strip()
+            if len(line) < min_chars or set(line) <= set("|-: "):
+                continue
+            if line in seen:
+                duplicated.add(line)
+            seen.add(line)
+    if duplicated:
+        count = len(duplicated)
+        add(issues, "medium", "docs", "%d 行跨文档重复（≥%d 字符）" % (
+            count, min_chars),
+            "示例: " + next(iter(duplicated))[:100],
+            "保留一处（通常放 CHANGELOG），另一处改为指针链接。")
+        return count
+    return 0
+
+
+def collect(root):
+    issues = []
+    coverage = {
+        "gates": "已扫",
+        "results": "已扫",
+        "deletion": "已扫",
+        "demands": "已扫",
+        "docs": "已扫",
+    }
+    scan_missing_gates(root, issues)
+    scan_results(root, issues)
+    scan_deletion_log(root, issues)
+    scan_open_demands(root, issues)
+    scan_cross_doc_duplicates(root, issues)
+    counts = {sev: 0 for sev in SEVERITY_ORDER}
+    for item in issues:
+        counts[item["severity"]] = counts.get(item["severity"], 0) + 1
+    return {
+        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
+        "generator": "issue-inbox.py（只读聚合）",
+        "root": root,
+        "coverage": coverage,
+        "counts": counts,
+        "total": len(issues),
+        "issues": issues,
+        "how_to_refresh": "python issue-inbox.py --write",
+    }
+
+
+def write_doc(root, doc):
+    """把清单落到项目内固定位置（只有 --write 才走这里）。"""
+    out_dir = os.path.join(root, "_issue_inbox")
+    os.makedirs(out_dir, exist_ok=True)
+    path = os.path.join(out_dir, "issues.json")
+    with io.open(path, "w", encoding="utf-8", newline="") as fh:
+        fh.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
+    return path
+
+
+def render(doc):
+    counts = doc["counts"]
+    out = ["TaleTown 问题 inbox（只读聚合）｜%s" % doc["generated_at"],
+           "根目录: %s" % doc["root"],
+           "问题: 共 %d ｜ 高 %d / 中 %d / 低 %d" % (
+               doc["total"], counts.get("high", 0), counts.get("medium", 0),
+               counts.get("low", 0))]
+    if not doc["issues"]:
+        out.append("")
+        out.append("没有发现待处理问题。")
+    for severity in SEVERITY_ORDER:
+        group = [item for item in doc["issues"] if item["severity"] == severity]
+        if not group:
+            continue
+        out.append("")
+        out.append("== %s（%d）==" % (severity.upper(), len(group)))
+        for item in group:
+            out.append("[%s] %s  %s" % (severity.upper(), item["id"], item["title"]))
+            out.append("  来源: %s" % item["source"])
+            out.append("  细节: %s" % item["detail"])
+            out.append("  修法: %s" % item["fix"])
+    out.append("")
+    out.append("（只读聚合：未写文件、未联网。需要落盘加 --write。）")
+    return "\n".join(out)
+
+
+def parse_args(argv):
+    opts = {"root": None, "json": False, "write": False, "strict": False,
+            "upload": False, "no_prod": False, "help": False}
+    args = list(argv)
+    i = 0
+    while i < len(args):
+        arg = args[i]
+        if arg in ("-h", "--help"):
+            opts["help"] = True
+        elif arg == "--json":
+            opts["json"] = True
+        elif arg == "--write":
+            opts["write"] = True
+        elif arg == "--strict":
+            opts["strict"] = True
+        elif arg == "--upload":
+            opts["upload"] = True
+        elif arg == "--no-prod":
+            opts["no_prod"] = True
+        elif arg == "--root":
+            if i + 1 >= len(args):
+                print("参数错误: --root 缺少目录")
+                return None
+            i += 1
+            opts["root"] = args[i]
+        else:
+            print("参数错误: 未知参数 %s" % arg)
+            return None
+        i += 1
+    return opts
+
+
+def main(argv=None):
+    opts = parse_args(sys.argv[1:] if argv is None else argv)
+    if opts is None:
+        return 2
+    if opts["help"]:
+        print(__doc__)
+        return 0
+    if opts["upload"]:
+        print("拒绝: 本工作区禁止联网/SSH/写生产。")
+        print("改用 --write 落盘到项目内 _issue_inbox/issues.json。")
+        return 2
+    root = os.path.abspath(opts["root"] or os.path.dirname(os.path.abspath(__file__)))
+    if not os.path.isdir(root):
+        print("参数错误: 目录不存在: %s" % root)
+        return 2
+    doc = collect(root)
+    if opts["write"]:
+        path = write_doc(root, doc)
+        if not opts["json"]:
+            print("已写入: %s" % path)
+    if opts["json"]:
+        print(json.dumps(doc, ensure_ascii=False, indent=1))
+    else:
+        print(render(doc))
+    if opts["strict"] and doc["counts"].get("high", 0) > 0:
+        return 1
+    return 0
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

