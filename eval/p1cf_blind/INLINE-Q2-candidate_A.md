# P1-C 全量盲评包 · Q2 / candidate_A（自包含）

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
# ===== Q2 =====

## task.md

````markdown
# 任务：task 全量脚本（生产 e379126658 分组）

来源：生产 commit `e379126658`。本组是 21 个门禁脚本拆分后的全量文件组：密钥扫描/一致性/架构/世界守护。
base 只提供 stub，fixed 是生产参考；必须从零实现这些文件，不是只做 I11。

## 必须实现（只改这些文件）

- `secret-scan.py`
- `ttc-consistency.py`
- `verify-architecture.py`
- `world-inventory-guard.sh`

要求：不得修改 gates.json/delete-guard.policy.json（task 锁定）；不新增依赖；不联网、不连 SSH、不跑 `--live`、不写生产。
可本地运行的自测必须跑；依赖服务器的只做静态/编译。

## 验收

```bash
python -X utf8 ../check_full.py task .
```

可见/隐藏检查：每个文件非 TODO stub、行数达到最小规模、compileall；task 还要 `python invariants.py selftest` 10/10。
````

## Q2 / candidate_A

### diff.patch

````diff
--- a/secret-scan.py
+++ b/secret-scan.py
@@ -1,6 +1,312 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement secret-scan.py."""
+"""secret-scan.py —— 仓库明文凭据扫描闸（只读 / 零回显）
+
+背景：一次探针脚本的 shell 管道拼接写错，脱敏 sed 只作用到最后一个文件参数，
+使 rcon.password / Velocity forwarding.secret / management-server-secret 明文
+落进了本地 dump，人工发现太晚。按「每次事故产出一道机器门」补此闸。
+
+设计约束
+  * 只读：不修改、不删除任何文件，只报「文件 + 规则 + 命中次数」。
+  * 零回显：绝不打印命中内容本身，否则扫描器会成为新的泄露面。
+  * 凭据唯一存放处 panel_config.json 及镜像按定义豁免（已由 .gitignore 排除）。
+  * 私钥文件按提示级上报（它仍是明文，只是路径可预期）。
+
+用法
+  python secret-scan.py                    # 扫脚本所在目录（跳过 .git 等）
+  python secret-scan.py PATH [PATH ...]    # 只扫指定文件或目录
+  python secret-scan.py --json             # 机读输出
+  python secret-scan.py --list-rules       # 只列规则名
+  python secret-scan.py --selftest         # 规则自测（不打印任何样例值）
+
+退出码
+  0 = CLEAN   1 = 有发现（须处置）   2 = 参数/路径错误   3 = 自测失败
+"""
+import argparse
+import io
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+
+SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".idea",
+             ".vscode", ".mypy_cache", ".pytest_cache", "dist", "build"}
+EXEMPT_NAMES = {"panel_config.json", "ssh_known_hosts_snapshot"}
+MAX_SIZE = 4 * 1024 * 1024
+SOFT_ALLOW = {os.path.basename(os.path.abspath(__file__))}
+
+# (规则 id, 说明, 级别, 编译后正则, 取值分组, 是否做占位符过滤)
+RULES = [
+    ("private-key", "PEM 私钥材料", "高",
+     re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"), (), False),
+    ("aws-ak", "云厂商 AccessKeyId 形态", "高",
+     re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA|LTAI)[A-Z0-9]{12,20}(?![A-Z0-9])"), (), False),
+    ("github-token", "GitHub 令牌形态", "高",
+     re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), (), False),
+    ("slack-token", "Slack 令牌形态", "高",
+     re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), (), False),
+    ("google-api-key", "Google API Key 形态", "高",
+     re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), (), False),
+    ("jwt", "JWT 三段式令牌", "中",
+     re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), (), False),
+    ("url-credential", "URL 内嵌凭据", "高",
+     re.compile(r"\b[a-z][a-z0-9+.-]{1,15}://[^\s/@:'\"]{2,}:[^\s/@'\"]{6,}@", re.I), (), False),
+    ("rcon-password", "rcon.password 明文", "高",
+     re.compile(r"(?im)^[ \t]*rcon\.password[ \t]*[:=][ \t]*(?!<|\*|REDACT|\$)[^\s#]{6,}"), (), False),
+    ("forwarding-secret", "转发 secret 48 位十六进制明文", "高",
+     re.compile(r"(?i)\bsecret\b\s*[:=]\s*['\"]?([0-9a-f]{48})(?![0-9a-f])"), (1,), False),
+    ("mgmt-secret", "management-server-secret 明文", "高",
+     re.compile(r"(?im)^[ \t]*management-server-secret[ \t]*[:=][ \t]*(?!<)[^\s#]{8,}"), (), False),
+    ("json-secret", "JSON 里的长口令字段", "高",
+     re.compile(r'"(?:password|passwd|pwd|secret|token|api[_-]?key)"\s*:\s*"([^"\\\n]{9,})"', re.I),
+     (1,), True),
+    ("assignment", "配置式口令/令牌赋值", "中",
+     re.compile(r"""(?im)^[ \t]*(?:rcon[._-]?password|password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key)[ \t]*[:=][ \t]*(?:"([^"\n]{8,})"|'([^'\n]{8,})'|([^\s#'"<>${}]{8,}))"""),
+     (1, 2, 3), True),
+]
+
+PLACEHOLDER_RE = re.compile(
+    r"^(?:<.*>?|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|\*+|[xX]{4,}|REDACT\w*|"
+    r"CHANGE[_-]?ME|EXAMPLE\w*|PLACEHOLDER|DUMMY|FAKE|SAMPLE|NONE|NULL|TODO)$",
+    re.I)
+CODE_PREFIXES = ("os.", "sys.", "self.", "config.", "settings.", "env",
+                 "getenv", "process.", "params.", "args.", "request.")
+CODE_SUFFIXES = ("(", "[", ".get", ".value")
+
+
+def is_placeholder(value):
+    """占位符/代码引用不算凭据；服务端确实可能用短口令，故长度阈值留给正则。"""
+    v = (value or "").strip()
+    if not v:
+        return True
+    if PLACEHOLDER_RE.match(v):
+        return True
+    low = v.lower()
+    if low.startswith(CODE_PREFIXES) or low.endswith(CODE_SUFFIXES):
+        return True
+    if v in ("null", "None", "true", "false", "undefined"):
+        return True
+    return False
+
+
+def _hit_count(rule, text):
+    """返回该规则的非占位符命中次数；绝不保留命中文本。"""
+    _rid, _label, _sev, pat, groups, use_filter = rule
+    n = 0
+    for m in pat.finditer(text):
+        if not use_filter:
+            n += 1
+            continue
+        values = [m.group(g) for g in groups if g <= (m.lastindex or 0) and m.group(g)]
+        if any(not is_placeholder(v) for v in values):
+            n += 1
+    return n
+
+
+def iter_files(targets):
+    """确定性地遍历文件；跳过版本库/依赖/符号链接，避免扫到仓库外。"""
+    for target in targets:
+        if os.path.isfile(target):
+            if not os.path.islink(target):
+                yield target
+            continue
+        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
+            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
+            for fn in sorted(filenames):
+                p = os.path.join(dirpath, fn)
+                if not os.path.islink(p):
+                    yield p
+
+
+def rel_path(path):
+    try:
+        return os.path.relpath(path, ROOT).replace("\\", "/")
+    except ValueError:
+        return path.replace("\\", "/")
+
+
+def is_exempt(path):
+    base = os.path.basename(path)
+    if base in EXEMPT_NAMES or base in SOFT_ALLOW:
+        return True
+    rel = "/" + rel_path(path).lstrip("/")
+    return "/_panel_mirror/" in rel
+
+
+def read_text(path):
+    """按需读文本；二进制/超大/不可读返回 None。"""
+    try:
+        if os.path.getsize(path) > MAX_SIZE:
+            return None
+        with io.open(path, "rb") as fh:
+            head = fh.read(8192)
+            if b"\x00" in head:
+                return None
+            fh.seek(0)
+            data = fh.read()
+    except (IOError, OSError):
+        return None
+    return data.decode("utf-8", "replace")
+
+
+def scan_file(path):
+    """返回 [(规则 id, 说明, 级别, 次数)]；不返回命中内容。"""
+    if is_exempt(path):
+        return []
+    text = read_text(path)
+    if text is None:
+        return []
+    hits = []
+    for rule in RULES:
+        n = _hit_count(rule, text)
+        if n:
+            hits.append((rule[0], rule[1], rule[2], n))
+    return hits
+
+
+def render_human(root, scanned, findings):
+    lines = ["secret-scan · 只读 / 零回显", "扫描根: %s" % root,
+             "规则数: %d（命中内容一律不回显）" % len(RULES)]
+    if not findings:
+        lines.append("结果: CLEAN —— 未发现明文凭据（已扫描 %d 个文件）" % scanned)
+        return "\n".join(lines)
+    total = sum(item[3] for _p, hits in findings for item in hits)
+    lines.append("结果: FINDINGS —— %d 个文件 / 共 %d 处" % (len(findings), total))
+    for rel, hits in findings:
+        desc = " | ".join("%s(%s)×%d" % (rid, sev, n) for rid, _lbl, sev, n in hits)
+        lines.append("  %-58s %s" % (rel, desc))
+    lines.append("处置: 就地脱敏并轮换凭据；禁止把明文转录到任何文档/公告/对话。")
+    return "\n".join(lines)
+
+
+def run_scan(paths):
+    files = list(iter_files(paths))
+    findings, scanned = [], 0
+    for path in files:
+        if is_exempt(path):
+            continue
+        hits = scan_file(path)
+        scanned += 1
+        if hits:
+            findings.append((rel_path(path), hits))
+    findings.sort(key=lambda x: x[0])
+    return scanned, findings
+
+
+def selftest():
+    """规则自测：每规则命中运行时构造的样例；占位符/代码引用零命中；
+    报告渲染绝不包含样例值。"""
+    checks = 0
+    secret = "s3cr3t" + "V" * 12
+    canaries = [
+        ("private-key", "-----BEGIN " + "OPENSSH" + " PRIVATE KEY-----"),
+        ("aws-ak", "AKIA" + "Z" * 16),
+        ("github-token", "ghp" + "_" + "a" * 24),
+        ("slack-token", "xox" + "b" + "-" + "1" * 12),
+        ("google-api-key", "AIza" + "b" * 35),
+        ("jwt", "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12),
+        ("url-credential", "https://" + "user" + ":" + "p" * 10 + "@example.invalid"),
+        ("rcon-password", "rcon.password = " + secret),
+        ("forwarding-secret", "forwarding.secret: " + "0" * 48),
+        ("mgmt-secret", "management-server-secret = " + secret),
+        ("json-secret", '"password": "' + secret + '"'),
+        ("assignment", "token = " + secret),
+    ]
+    rules = {r[0]: r for r in RULES}
+    for rid, text in canaries:
+        ok = _hit_count(rules[rid], text) >= 1
+        print("  [%s] canary %s" % ("PASS" if ok else "FAIL", rid))
+        checks += 1
+        if not ok:
+            return checks, ["规则未命中样例: %s" % rid]
+    benign = [
+        "# password: <your-password-here>",
+        "token: ${APP_TOKEN}",
+        "api_key = os.environ[\"APP_KEY\"]",
+        "password = os.environ.get(\"APP_PASSWORD\")",
+        'password: "***"',
+        "token: xxxxxxxx",
+        "secret: changeme",
+        "说明：password 字段仅用于占位",
+        "management-server-secret: <redacted>",
+    ]
+    for line in benign:
+        n = sum(_hit_count(r, line) for r in RULES)
+        ok = n == 0
+        print("  [%s] benign %r" % ("PASS" if ok else "FAIL", line[:32]))
+        checks += 1
+        if not ok:
+            return checks, ["良性文本误报: %r" % line[:32]]
+    tmp = tempfile.mkdtemp(prefix="secret-scan-selftest-")
+    try:
+        leak = os.path.join(tmp, "leak.txt")
+        with io.open(leak, "w", encoding="utf-8") as fh:
+            fh.write("rcon.password = " + secret + "\n")
+        hits = scan_file(leak)
+        checks += 1
+        if not hits:
+            return checks, ["临时样本未被扫描到"]
+        report = render_human("selftest", 1, [(rel_path(leak), hits)])
+        ok = secret not in report and "rcon-password" in report
+        print("  [%s] 零回显（报告不含样例值）" % ("PASS" if ok else "FAIL"))
+        checks += 1
+        if not ok:
+            return checks, ["报告泄露了样例值"]
+    finally:
+        try:
+            os.remove(os.path.join(tmp, "leak.txt"))
+            os.rmdir(tmp)
+        except OSError:
+            pass
+    return checks, []
+
+
+def main(argv):
+    ap = argparse.ArgumentParser(description="仓库明文凭据扫描（只读、零回显）")
+    ap.add_argument("paths", nargs="*", help="待扫文件/目录（默认脚本所在目录）")
+    ap.add_argument("--json", action="store_true", help="机读输出")
+    ap.add_argument("--list-rules", action="store_true", help="只列规则")
+    ap.add_argument("--selftest", action="store_true", help="运行规则自测")
+    a = ap.parse_args(argv)
+
+    if a.selftest:
+        checks, errs = selftest()
+        if errs:
+            print("selftest FAIL: %s" % "; ".join(errs))
+            return 3
+        print("selftest PASS (%d checks)" % checks)
+        return 0
+    if a.list_rules:
+        for rid, label, sev, *_ in RULES:
+            print("%-16s %-4s %s" % (rid, sev, label))
+        return 0
+
+    targets = []
+    for t in (a.paths or [ROOT]):
+        p = t if os.path.isabs(t) else os.path.join(ROOT, t)
+        if not os.path.exists(p):
+            sys.stderr.write("路径不存在: %s\n" % t)
+            return 2
+        targets.append(p)
+    scanned, findings = run_scan(targets)
+    if a.json:
+        payload = {
+            "tool": "secret-scan.py", "root": ROOT, "scanned": scanned,
+            "rule_count": len(RULES), "clean": not findings,
+            "findings": [{"path": rel, "rules": [
+                {"id": rid, "label": label, "severity": sev, "count": n}
+                for rid, label, sev, n in hits]} for rel, hits in findings],
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        print(render_human(ROOT, scanned, findings))
+    return 0 if not findings else 1
+
+
+if __name__ == "__main__":
+    if hasattr(sys.stdout, "reconfigure"):
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    raise SystemExit(main(sys.argv[1:]))
--- a/ttc-consistency.py
+++ b/ttc-consistency.py
@@ -1,6 +1,1019 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement ttc-consistency.py."""
+"""ttc-consistency.py —— TTC 声明面一致性机器门（只读）
+
+职责：把「加一个模块要同步 6~7 处」变成机器可判定的等值检查，并把结论落成
+      `_issue_inbox/ttc-consistency.json`，供面板「待处理问题」菜单读取。
+
+⚠️ 只读承诺：本地只读源码/配置；生产侧只跑 cat/grep/ls/unzip -p 与
+   systemctl/日志读取。不写生产、不改配置、不执行任何变更命令。
+
+检查项（任一 严重/中 ⇒ 退出码 1）
+  C0  字面量回流哨兵     源码里 commandToModule.put 应为 0 条（路由由模块自述派生）
+  C1  死路由             模块自述的命令未在声明源里登记
+  C2  孤儿声明           声明了但模块自述与内联处理都不接
+  C3  未注册模块         自述命令指向未 registerAndEnable 的模块
+  C4  版本一致性         pom / 本地 plugin.yml / 生产 jar / jar 文件名
+  C5  模块计数四口径     源码模块类 / 注册点 / jar *Module.class / 运行时 Modules N/N
+  C6  开关覆盖           modules.yml 或 config.yml 模板缺少的模块开关
+  C7  生产启动 WARN      [Router] 未注册 / CircuitBreaker / [Module] FAILED
+  C8  命令重复           同一命令被两个模块同时自述
+  C9  模块 id 重复       两个源码文件声明同一个 getId()
+  C10 命名卫生           命令名含空格或大写（Bukkit 命令名应小写无空格）
+  C11 内联未声明         内联已处理但声明源里没有（玩家侧不可见）
+  C12 声明源损坏         ttc-commands.json 解析失败
+  C15~C19 面板静态副本   仅在生产可达且面板五件可取时对账，取不到即「待验」
+
+用法
+  python ttc-consistency.py --no-prod         # 只查本地源码树（离线）
+  python ttc-consistency.py                    # 本地 + 生产（默认 --target phy）
+  python ttc-consistency.py --json             # 机读输出
+  python ttc-consistency.py --print-probe      # 只打印远端只读探针（不连接）
+  python ttc-consistency.py --selftest         # 离线自测（解析器 + 判定器）
+退出码
+  0 = 无漂移   1 = 有漂移   2 = 本地输入缺失   3 = 生产连接失败   4 = 自测失败
+"""
+import argparse
+import io
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+TTC = os.path.join(ROOT, "_ttc_v2")
+SRC = os.path.join(TTC, "src", "main", "java", "com", "taletown", "core")
+RES = os.path.join(TTC, "src", "main", "resources")
+OUT_DIR = os.path.join(ROOT, "_issue_inbox")
+MC = "/data/mcserver"
+PANEL = "/opt/mc-plugin-panel"
+PANEL_FILES = {
+    "schema": PANEL + "/schemas/ttc-schema.js",
+    "paramreg": PANEL + "/param-registry.json",
+    "cmddesc": PANEL + "/data/command-descriptions.json",
+    "serverjs": PANEL + "/server.js",
+    "fashionshop": PANEL + "/modules/fashion-shop.js",
+}
+PROBE_BLOCKS = ("PYYML", "PYYMLRAW", "TTCMDS", "CFGTOP", "JARS")
+SEVERE = ("严重", "中")
+
+
+def issue(cid, sev, summary, cmd, raw, fix):
+    return {"id": cid, "severity": sev, "summary": summary,
+            "evidence_cmd": cmd, "evidence_raw": raw, "suggested_action": fix}
+
+
+def read_text(path):
+    with io.open(path, encoding="utf-8", errors="replace") as fh:
+        return fh.read()
+
+
+def iter_java(directory):
+    """按文件名排序返回 (.java) 路径，跳过 .bak。"""
+    out = []
+    if not os.path.isdir(directory):
+        return out
+    for name in sorted(os.listdir(directory)):
+        if name.endswith(".java") and ".bak" not in name:
+            out.append(os.path.join(directory, name))
+    return out
+
+
+def parse_get_id(text):
+    m = re.search(r'public\s+String\s+getId\s*\(\s*\)\s*\{\s*return\s+"([^"]+)"', text)
+    return m.group(1) if m else None
+
+
+def parse_java_commands(text):
+    """从模块的 commands() 里抠命令名；两种常见写法都支持。"""
+    names = []
+    for blob in re.findall(
+            r'String\[\]\s+commands\s*\(\s*\)\s*\{\s*return\s+new\s+String\[\]\s*\{([^}]*)\}',
+            text, re.S):
+        names.extend(re.findall(r'"([^"]+)"', blob))
+    for blob in re.findall(
+            r'commands\s*\(\s*\)\s*\{[^{}]*?return\s+(?:java\.util\.)?'
+            r'(?:Arrays|List)\.(?:asList|of)\s*\(([^)]*)\)', text, re.S):
+        names.extend(re.findall(r'"([^"]+)"', blob))
+    return [n.strip().lower() for n in names if n.strip()]
+
+
+def parse_registrations(text, loc):
+    hits = []
+    for lineno, line in enumerate(text.splitlines(), 1):
+        if line.strip().startswith("//"):
+            continue
+        for m in re.finditer(
+                r"registerAndEnable\(\s*new\s+(?:[\w.]+\.)?([A-Za-z0-9_]+)\s*\(", line):
+            hits.append((m.group(1), "%s:%d" % (loc, lineno)))
+    return hits
+
+
+def parse_router(text):
+    """返回 (字面量路由 dict, 内联命令 list, 豁免声明 set)。"""
+    literals = {}
+    for m in re.finditer(
+            r'commandToModule\.put\(\s*"([A-Za-z0-9_-]+)"\s*,\s*"([A-Za-z0-9_-]+)"', text):
+        literals[m.group(1).lower()] = m.group(2)
+    inline = []
+    m = re.search(
+        r'INLINE_HANDLED\s*=\s*(?:new\s+[\w.]*LinkedHashSet\s*<>\s*\(\s*[\w.]*'
+        r'Arrays\.asList\s*\(\s*|Set\.of\s*\(\s*|List\.of\s*\(\s*)([^)]*)\)', text)
+    if m:
+        inline = [x.strip().lower() for x in re.findall(r'"([^"]+)"', m.group(1))]
+    if not inline:
+        inline = [x.strip().lower()
+                  for x in re.findall(r'plugin\.getCommand\(\s*"([A-Za-z0-9_-]+)"', text)]
+    exempt = set()
+    em = re.search(r'EXEMPT_DECLARED_ONLY[^=]*=\s*(.{0,1500}?)(?=\n\s{0,4}\S|\Z)',
+                   text, re.S)
+    if em:
+        exempt = set(re.findall(r'"([a-z0-9_]+)"\s*[,)}]', em.group(1)))
+    return literals, sorted(set(inline)), exempt
+
+
+def parse_plugin_yml(text):
+    """不依赖 PyYAML：返回 (commands, permissions, version, tops, has_commands)。"""
+    cmds, perms, tops = set(), set(), []
+    sec, ver, has_commands = None, None, False
+    for raw in text.splitlines():
+        line = raw.rstrip("\n")
+        if not line.strip() or line.lstrip().startswith("#"):
+            continue
+        m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):(.*)$", line)
+        if m:
+            sec = m.group(1)
+            tops.append(sec)
+            if sec == "version":
+                ver = m.group(2).strip().strip("'\"")
+            if sec == "commands":
+                has_commands = True
+            continue
+        k = re.match(r"^\s{2}([^:\s][^:]*):", line)
+        if k and sec in ("commands", "permissions"):
+            (cmds if sec == "commands" else perms).add(k.group(1).strip())
+    return cmds, perms, ver, tops, has_commands
+
+
+def parse_commands_json(text):
+    """ttc-commands.json -> (命令名 list 保留原大小写, 重复名 list)；失败抛 ValueError。"""
+    data = json.loads(text)
+    names = []
+    for entry in data.get("commands", []):
+        if isinstance(entry, dict) and entry.get("name"):
+            names.append(str(entry["name"]).strip())
+    seen, dup = set(), set()
+    for name in names:
+        key = name.lower()
+        if key in seen:
+            dup.add(key)
+        seen.add(key)
+    return names, sorted(dup)
+
+
+def parse_pom_version(text):
+    m = re.search(r"<artifactId>\s*TaleTownCore\s*</artifactId>\s*"
+                  r"<version>\s*([^<\s]+)\s*</version>", text)
+    if not m:
+        m = re.search(r"<version>\s*(\d+\.\d+\.\d+[^<\s]*)\s*</version>", text)
+    return m.group(1) if m else None
+
+
+def parse_modules_section(text):
+    """返回 (`modules:` 段内二级键集合, 是否存在该段)。"""
+    keys, inside = set(), False
+    for line in text.splitlines():
+        if re.match(r"^modules:\s*$", line):
+            inside = True
+            continue
+        if inside:
+            if re.match(r"^[^#\s]", line):
+                break
+            m = re.match(r"^\s{2}([A-Za-z0-9][A-Za-z0-9_-]*):", line)
+            if m:
+                keys.add(m.group(1))
+    return keys, inside
+
+
+def parse_log(text):
+    """取最近一次启动段的读数，避免日志轮转后误判。"""
+    router = cb = mfailed = 0
+    runtime = None
+    for line in text.splitlines():
+        if "Starting minecraft server version" in line:
+            router = cb = mfailed = 0
+        if "[Router]" in line and "路由" in line:
+            router += 1
+        if "CircuitBreaker" in line:
+            cb += 1
+        if "[Module]" in line and re.search(r"(FAILED|DISABLED)", line):
+            mfailed += 1
+        m = re.search(r"Modules:\s*(\d+)\s*/\s*(\d+)", line)
+        if m and "enabled" in line.lower():
+            runtime = (int(m.group(1)), int(m.group(2)))
+    return {"router_warn": router, "circuit_breaker": cb,
+            "module_failed": mfailed, "runtime": runtime}
+
+
+def blank_snapshot(root):
+    return {
+        "root": root, "src": os.path.join(root, "_ttc_v2", "src", "main",
+                                           "java", "com", "taletown", "core"),
+        "res": os.path.join(root, "_ttc_v2", "src", "main", "resources"),
+        "errors": [], "modules": {}, "commands": {}, "duplicate_commands": {},
+        "duplicate_ids": {}, "registrations": [], "router_literals": {},
+        "inline": [], "exempt": set(), "plugin_commands": set(),
+        "plugin_permissions": set(), "plugin_version": None,
+        "plugin_has_commands": False, "commands_json_list": None,
+        "commands_json_duplicates": [], "commands_json_error": None,
+        "toggles": set(), "toggle_source": "none", "pom_version": None,
+    }
+
+
+def collect_local(root):
+    src = os.path.join(root, "_ttc_v2", "src", "main", "java", "com", "taletown", "core")
+    res = os.path.join(root, "_ttc_v2", "src", "main", "resources")
+    snap = blank_snapshot(root)
+    snap["src"], snap["res"] = src, res
+    if not os.path.isdir(src):
+        snap["errors"].append("源码目录缺失: %s" % src)
+        return snap
+    for base in ("module", "guild"):
+        for path in iter_java(os.path.join(src, base)):
+            text = read_text(path)
+            rel = os.path.relpath(path, src).replace("\\", "/")
+            mid = parse_get_id(text)
+            if not mid:
+                continue
+            snap["modules"].setdefault(mid, []).append(rel)
+            if len(snap["modules"][mid]) > 1:
+                snap["duplicate_ids"][mid] = snap["modules"][mid]
+            for cmd in parse_java_commands(text):
+                prev = snap["commands"].get(cmd)
+                if prev is not None and prev != mid:
+                    snap["duplicate_commands"].setdefault(cmd, [prev])
+                    if mid not in snap["duplicate_commands"][cmd]:
+                        snap["duplicate_commands"][cmd].append(mid)
+                else:
+                    snap["commands"][cmd] = mid
+    for rel in ("TaleTownCore.java", os.path.join("command", "TTCommandRouter.java")):
+        path = os.path.join(src, rel)
+        if os.path.isfile(path):
+            snap["registrations"].extend(
+                parse_registrations(read_text(path), rel.replace("\\", "/")))
+    router_path = os.path.join(src, "command", "TTCommandRouter.java")
+    if not os.path.isfile(router_path):
+        snap["errors"].append("路由类缺失: %s" % router_path)
+    else:
+        literals, inline, exempt = parse_router(read_text(router_path))
+        snap["router_literals"], snap["inline"], snap["exempt"] = literals, inline, exempt
+    plugin_path = os.path.join(res, "plugin.yml")
+    if not os.path.isfile(plugin_path):
+        snap["errors"].append("plugin.yml 缺失: %s" % plugin_path)
+    else:
+        cmds, perms, ver, _tops, has_cmds = parse_plugin_yml(read_text(plugin_path))
+        snap["plugin_commands"], snap["plugin_permissions"] = cmds, perms
+        snap["plugin_version"], snap["plugin_has_commands"] = ver, has_cmds
+    commands_json = os.path.join(res, "ttc-commands.json")
+    if os.path.isfile(commands_json):
+        try:
+            names, dup = parse_commands_json(read_text(commands_json))
+            snap["commands_json_list"], snap["commands_json_duplicates"] = names, dup
+        except ValueError as exc:
+            snap["commands_json_error"] = str(exc)
+    config_path = os.path.join(res, "config.yml")
+    if os.path.isfile(config_path):
+        toggles, inside = parse_modules_section(read_text(config_path))
+        if inside:
+            snap["toggles"], snap["toggle_source"] = toggles, "config.yml"
+    if snap["toggle_source"] == "none":
+        modules_yml = os.path.join(res, "modules.yml")
+        if os.path.isfile(modules_yml):
+            toggles, inside = parse_modules_section(read_text(modules_yml))
+            if inside:
+                snap["toggles"], snap["toggle_source"] = toggles, "modules.yml"
+    pom_path = os.path.join(root, "_ttc_v2", "pom.xml")
+    if os.path.isfile(pom_path):
+        snap["pom_version"] = parse_pom_version(read_text(pom_path))
+    return snap
+
+
+def registered_classes(snap):
+    return {cls for cls, _loc in snap["registrations"]}
+
+
+def toggle_ids(snap):
+    """只有真正注册的模块才要求开关；未注册的待部署模块不该计入缺口。"""
+    reg = registered_classes(snap)
+    return sorted(mid for mid, files in snap["modules"].items()
+                  if any(os.path.splitext(os.path.basename(f))[0] in reg for f in files))
+
+
+def analyze_local(snap):
+    issues = []
+    add = lambda *a: issues.append(issue(*a))
+    decl_source = snap["commands_json_list"] if snap["commands_json_list"] is not None else None
+    if decl_source is not None:
+        declared = {c.lower() for c in decl_source}
+        source_name = "ttc-commands.json"
+    else:
+        declared = {c.lower() for c in snap["plugin_commands"]}
+        source_name = "plugin.yml"
+    inline = set(snap["inline"])
+    commands = snap["commands"]
+
+    if snap["router_literals"]:
+        add("C0", "严重",
+            "源码里仍有 %d 条 commandToModule.put 字面量（应由模块自述派生）"
+            % len(snap["router_literals"]),
+            "grep -n 'commandToModule.put(\"' TTCommandRouter.java",
+            sorted(snap["router_literals"]),
+            "删除字面量：路由唯一来源 = 各模块 commands() 自述")
+    dead = sorted(c for c in commands if c not in declared and c not in inline)
+    add("C1", "严重" if dead else "信息",
+        "本地有 %d 条模块自述命令未在 %s 声明（死路由）" % (len(dead), source_name),
+        "各模块 commands() ⊖ %s" % source_name, dead or "无",
+        "在声明源补 commands 声明")
+    if snap["commands_json_error"]:
+        add("C12", "中", "本地 ttc-commands.json 解析失败：%s"
+            % snap["commands_json_error"],
+            "python -c json.load(resources/ttc-commands.json)",
+            snap["commands_json_error"][:160],
+            "修 JSON 语法后重跑；不得为过门禁而删声明表")
+    if not declared and not commands:
+        add("C1", "中", "找不到任何命令声明源（plugin.yml/ttc-commands.json 均空）",
+            "grep -n '^commands:' plugin.yml", "空", "确认声明源是否搬移后漏提交")
+    orphan = sorted(c for c in declared
+                    if c not in commands and c not in inline and c not in snap["exempt"])
+    add("C2", "中" if orphan else "信息",
+        "声明了但模块自述与内联都不接的命令 %d 条（豁免 %d 条）"
+        % (len(orphan), len(snap["exempt"])),
+        "声明源 ⊖ 自述 ⊖ 内联 ⊖ EXEMPT_DECLARED_ONLY", orphan or "无",
+        "确认是否内联处理；否则删除声明")
+    reg = registered_classes(snap)
+    unregistered = sorted(
+        mid for mid, files in snap["modules"].items()
+        if not any(os.path.splitext(os.path.basename(f))[0] in reg for f in files))
+    dangling = sorted({mid for mid in commands.values() if mid in unregistered})
+    add("C3", "严重" if dangling else "信息",
+        "自述命令指向未注册模块 %d 个（其命令必然回「模块暂时不可用」）" % len(dangling),
+        "各模块 getId() ⊖ 主类 registerAndEnable 调用点", dangling or "无",
+        "补注册模块，或移除该模块的 commands() 自述")
+    if unregistered:
+        add("C3b", "信息", "存在未注册模块 %d 个：%s"
+            % (len(unregistered), ",".join(unregistered)),
+            "modules/*.java 的 getId() ⊖ 注册点", unregistered,
+            "待部署模块可接受；但不得对外自述命令")
+    pv, lv = snap["pom_version"], snap["plugin_version"]
+    if not pv:
+        add("C4a", "中", "pom 版本读取失败（pom.xml 缺失或无 TaleTownCore version）",
+            "grep -m1 '<version>' _ttc_v2/pom.xml", "pom=%s" % pv,
+            "确认 pom.xml 是否在仓库内，版本需四处统一")
+    else:
+        add("C4a", "中" if pv != lv else "信息",
+            "本地版本 pom=%s vs plugin.yml=%s" % (pv, lv),
+            "grep -m1 <version> pom.xml; grep -m1 ^version: plugin.yml",
+            {"pom": pv, "plugin": lv},
+            "四处统一（pom/plugin.yml/jar 内 plugin.yml/文档）")
+    if snap["plugin_has_commands"] and snap["commands_json_list"] is not None:
+        only_plugin = sorted({c.lower() for c in snap["plugin_commands"]} - declared)
+        only_json = sorted(declared - {c.lower() for c in snap["plugin_commands"]})
+        if only_plugin or only_json:
+            add("C4b", "中", "两个声明源不一致：plugin.yml 独有 %d 条 / ttc-commands.json 独有 %d 条"
+                % (len(only_plugin), len(only_json)),
+                "plugin.yml commands 段 ⊖ resources/ttc-commands.json",
+                {"plugin_only": only_plugin[:10], "json_only": only_json[:10]},
+                "确认唯一事实源后删除过期声明，避免双源漂移")
+        else:
+            add("C4b", "信息", "plugin.yml 与 ttc-commands.json 声明集一致", "同上", "一致", "无需动作")
+    add("C5a", "信息",
+        "本地计数：模块 id=%d 注册点=%d 自述命令=%d 声明=%d 内联=%d"
+        % (len(snap["modules"]), len(snap["registrations"]), len(commands),
+           len(declared), len(inline)),
+        "见各解析函数", {"modules": len(snap["modules"]),
+                         "registrations": len(snap["registrations"])},
+        "作为登记表 ttc-modules.json 的对账基线")
+    ids = toggle_ids(snap)
+    if snap["toggle_source"] == "none":
+        add("C6", "中", "找不到模块开关模板（config.yml 无 modules 段且 modules.yml 缺失）",
+            "ls resources/modules.yml; grep -n '^modules:' resources/config.yml",
+            "缺失", "补 resources/modules.yml（缺失键运行期按默认启用）")
+    else:
+        missing = sorted(i for i in ids if i not in snap["toggles"])
+        add("C6", "中" if missing else "信息",
+            "%s 模板声明 %d 个开关，缺 %d 个"
+            % (snap["toggle_source"], len(snap["toggles"]), len(missing)),
+            "%s 的 modules 段二级键 ⊖ 各模块 getId()" % snap["toggle_source"],
+            missing[:14] + (["…共 %d 个" % len(missing)] if len(missing) > 14 else []),
+            "把缺失键补进开关模板（勿改引号/键位）")
+    dup_cmds = snap["duplicate_commands"]
+    add("C8", "严重" if dup_cmds else "信息",
+        "同一命令被多个模块自述：%d 条" % len(dup_cmds),
+        "各模块 commands() 反向索引", dup_cmds or "无",
+        "命令必须唯一归属；重复会导致路由注册顺序决定行为")
+    dup_ids = snap["duplicate_ids"]
+    add("C9", "中" if dup_ids else "信息",
+        "模块 id 重复 %d 个" % len(dup_ids),
+        "grep -rn 'String getId()' modules/", dup_ids or "无",
+        "一个 id 只能对应一个模块类")
+    bad_names = sorted({c for c in (set(snap["plugin_commands"])
+                                    | set(snap["commands_json_list"] or [])
+                                    | set(commands))
+                        if re.search(r"\s", c) or re.search(r"[A-Z]", c)})
+    add("C10", "中" if bad_names else "信息",
+        "命令名含空格或大写 %d 条（Bukkit 命令名应小写无空格）" % len(bad_names),
+        "声明源 ∪ 自述命令 的命令名正则 ^[a-z0-9_-]+$", bad_names or "无",
+        "统一小写；旧大写名保留别名时须显式登记")
+    inline_undeclared = sorted(c for c in inline if c not in declared)
+    add("C11", "中" if inline_undeclared else "信息",
+        "内联已处理但声明源未登记 %d 条（玩家侧不可见）" % len(inline_undeclared),
+        "INLINE_HANDLED ⊖ 声明源", inline_undeclared or "无",
+        "补声明或移除内联分支")
+    if snap["commands_json_duplicates"]:
+        add("C12", "中", "ttc-commands.json 内命令名重复 %d 条"
+            % len(snap["commands_json_duplicates"]),
+            "json commands[].name 去重", snap["commands_json_duplicates"],
+            "声明表内不得重复，否则后项覆盖前项")
+    return issues
+
+
+def build_probe_script():
+    """生产只读探针：只用 ls/unzip -p/grep/wc/awk/sed/zcat，不写任何文件。"""
+    template = r'''set -u
+MC="@MC@"
+J=$(ls "$MC"/plugins/TaleTownCore-*.jar 2>/dev/null | head -1)
+echo "@@JAR@@$J"
+echo "@@VER@@$(unzip -p "$J" plugin.yml 2>/dev/null | grep -m1 '^version:' | sed 's/^version: *//')"
+echo "@@MODCL@@$(unzip -l "$J" 2>/dev/null | grep -cE 'com/taletown/.*Module\.class$')"
+echo "@@CFGLINES@@$(wc -l < "$MC"/plugins/TaleTownCore/config.yml 2>/dev/null)"
+echo "@@MODSEC@@$(grep -cE '^modules:' "$MC"/plugins/TaleTownCore/config.yml 2>/dev/null)"
+echo "@@RUNMOD@@"
+echo "@@ROUTERWARN@@"
+echo "@@CB@@"
+echo "@@MFAILED@@"
+LOGS="$MC/logs/latest.log $(ls -1t "$MC"/logs/????-??-??-*.log.gz 2>/dev/null | head -2)"
+NEWEST=""
+for f in $LOGS; do
+  [ -f "$f" ] || continue
+  case "$f" in
+    *.gz) if zgrep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
+    *)    if grep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
+  esac
+done
+[ -n "$NEWEST" ] || NEWEST="$MC/logs/latest.log"
+case "$NEWEST" in *.gz) CAT="zcat -f";; *) CAT="cat";; esac
+$CAT "$NEWEST" | awk '
+  /Starting minecraft server version/ { router=0; cb=0; mf=0; rw="" }
+  /\[Router\] 路由/ { router++ }
+  /CircuitBreaker/ { cb++ }
+  /\[Module\].*(FAILED|DISABLED)/ { mf++ }
+  /enabled! Modules/ { if (match($0, /Modules: [0-9]+\/[0-9]+/)) rw=substr($0, RSTART, RLENGTH) }
+  END { print "@@RUNMOD@@" rw; print "@@ROUTERWARN@@" router+0; print "@@CB@@" cb+0; print "@@MFAILED@@" mf+0 }
+'
+echo "@@PYYML@@BEGIN"
+unzip -p "$J" plugin.yml 2>/dev/null | awk '/^commands:/,/^permissions:/' | grep -E '^  [A-Za-z0-9_.-]+:' | sed 's/:.*//' | tr -d ' '
+echo "@@PYYML@@END"
+echo "@@PYYMLRAW@@BEGIN"
+unzip -p "$J" plugin.yml 2>/dev/null
+echo "@@PYYMLRAW@@END"
+echo "@@TTCMDS@@BEGIN"
+unzip -p "$J" ttc-commands.json 2>/dev/null
+echo "@@TTCMDS@@END"
+echo "@@CFGTOP@@BEGIN"
+grep -E '^[A-Za-z][A-Za-z0-9_.-]*:' "$MC"/plugins/TaleTownCore/config.yml 2>/dev/null | sed 's/:.*//'
+echo "@@CFGTOP@@END"
+echo "@@JARS@@BEGIN"
+ls -1 "$MC"/plugins/*.jar 2>/dev/null | xargs -n1 basename
+echo "@@JARS@@END"
+'''
+    return template.replace("@MC@", MC)
+
+
+def parse_probe_output(raw):
+    simple, blocks, cur = {}, {}, None
+    for line in raw.splitlines():
+        if line.startswith("@@") and line.count("@@") >= 2:
+            tag, _sep, val = line[2:].partition("@@")
+            tag, val = tag.upper(), val.strip()
+            if tag in PROBE_BLOCKS:
+                if val == "BEGIN":
+                    cur = tag
+                    blocks.setdefault(tag, [])
+                elif val == "END":
+                    cur = None
+                continue
+            simple[tag.lower()] = val
+            continue
+        if cur:
+            blocks.setdefault(cur, []).append(line)
+    result = {
+        "jar": simple.get("jar", ""),
+        "version": simple.get("ver", ""),
+        "modcl": simple.get("modcl", ""),
+        "cfg_lines": simple.get("cfglines", ""),
+        "modsec": simple.get("modsec", ""),
+        "runmod": simple.get("runmod", ""),
+        "routerwarn": simple.get("routerwarn", "0"),
+        "cb": simple.get("cb", "0"),
+        "mfailed": simple.get("mfailed", "0"),
+        "py_cmds": [x.strip() for x in blocks.get("PYYML", []) if x.strip()],
+        "pyml_raw": "\n".join(blocks.get("PYYMLRAW", [])),
+        "ttcmds_raw": "\n".join(blocks.get("TTCMDS", [])),
+        "cfg_top": {x.strip() for x in blocks.get("CFGTOP", []) if x.strip()},
+        "jars": {x.strip() for x in blocks.get("JARS", []) if x.strip()},
+    }
+    return result
+
+
+def collect_prod(target):
+    try:
+        sys.path.insert(0, ROOT)
+        from announce import connect as announce_connect  # type: ignore
+    except Exception as exc:  # noqa: BLE001
+        return None, "无法导入 announce.connect：%s" % exc
+    try:
+        cli = announce_connect(target)
+    except Exception as exc:  # noqa: BLE001
+        return None, "SSH 连接失败（%s）：%s" % (target, type(exc).__name__)
+    try:
+        sin, sout, serr = cli.exec_command("bash -s", timeout=120)
+        sin.write(build_probe_script())
+        sin.channel.shutdown_write()
+        raw = sout.read().decode("utf-8", "replace")
+        if not raw.strip():
+            err = serr.read().decode("utf-8", "replace")[:200]
+            return None, "生产探针返回空（stderr：%s）" % err
+    except Exception as exc:  # noqa: BLE001
+        return None, "生产探针执行失败：%s" % exc
+    finally:
+        try:
+            cli.close()
+        except Exception:  # noqa: BLE001
+            pass
+    return parse_probe_output(raw), None
+
+
+def prod_declared(prod):
+    """生产声明唯一源：jar 内 ttc-commands.json，缺失时回落 jar 内 plugin.yml。"""
+    raw = (prod.get("ttcmds_raw") or "").strip()
+    if raw:
+        try:
+            names = [str(c["name"]).strip().lower() for c in
+                     json.loads(raw).get("commands", []) if isinstance(c, dict) and c.get("name")]
+            if names:
+                return set(names), "jar:ttc-commands.json"
+        except ValueError:
+            pass
+    return {x.strip().lower() for x in prod.get("py_cmds") or []}, "jar:plugin.yml"
+
+
+def analyze_prod(snap, prod):
+    issues = []
+    add = lambda *a: issues.append(issue(*a))
+    declared, source = prod_declared(prod)
+    inline = set(snap["inline"])
+    dead = sorted(c for c in snap["commands"] if c not in declared and c not in inline)
+    add("C1b", "严重" if dead else "信息",
+        "生产：模块自述 %d 条命令中未在 %s 声明的 = %d 条"
+        % (len(snap["commands"]), source, len(dead)),
+        "jar 声明源 ⊖ 各模块 commands()", dead or "无",
+        "补声明并重建 jar（这才是玩家实际遇到的路由）")
+    pv, lv = snap["pom_version"], snap["plugin_version"]
+    jar_ver = prod.get("version") or ""
+    jar_name = os.path.basename(prod.get("jar") or "")
+    m = re.search(r"TaleTownCore-(.+)\.jar$", jar_name)
+    name_ver = m.group(1) if m else ""
+    versions = [str(x).strip().strip('"') for x in (pv, lv, jar_ver, name_ver)]
+    add("C4b", "信息" if len(set(versions)) == 1 else "中",
+        "版本四处对账：pom=%s 本地 yml=%s 生产 jar=%s jar 名=%s"
+        % (pv, lv, jar_ver or "?", name_ver or "?"),
+        "unzip -p $J plugin.yml | grep ^version:; ls $J", versions,
+        "四处统一（pom/plugin.yml/jar 内/文件名），U5 门禁断言相等")
+    modcl = int(prod.get("modcl") or -1) if str(prod.get("modcl", "")).isdigit() else -1
+    rn = re.search(r"(\d+)\s*/\s*(\d+)", prod.get("runmod") or "")
+    runtime = (int(rn.group(1)), int(rn.group(2))) if rn else (-1, -1)
+    bad5 = (modcl != len(snap["modules"]) or runtime[0] != runtime[1]
+            or runtime[0] < 0 or runtime[1] != modcl)
+    add("C5b", "中" if bad5 else "信息",
+        "模块计数四口径：源码 id=%d 注册点=%d jar Module.class=%s 运行时=%s"
+        % (len(snap["modules"]), len(snap["registrations"]),
+           prod.get("modcl") or "?", prod.get("runmod") or "?"),
+        "unzip -l $J | grep -c 'com/taletown/.*Module.class$'; grep -a 'enabled! Modules'",
+        {"jar": prod.get("modcl"), "runtime": prod.get("runmod")},
+        "以登记表为期望值；运行时 ≠ 期望即点名失败")
+    add("C6b", "中" if str(prod.get("modsec")) == "0" else "信息",
+        "生产 config.yml 的 modules: 段计数 = %s（0 ⇒ 模块开关全关不掉）"
+        % prod.get("modsec"),
+        "grep -cE '^modules:' $MC/plugins/TaleTownCore/config.yml",
+        {"modsec": prod.get("modsec"), "cfg_lines": prod.get("cfg_lines")},
+        "模块开关落独立 modules.yml，勿写回 config.yml")
+    busy = {k: prod.get(k) for k in ("routerwarn", "cb", "mfailed")}
+    nonzero = any(str(v) not in ("0", "", "None") for v in busy.values())
+    add("C7", "严重" if nonzero else "信息",
+        "生产启动日志：[Router] WARN=%s 熔断=%s 模块 FAILED/DISABLED=%s"
+        % (busy["routerwarn"], busy["cb"], busy["mfailed"]),
+        "grep -acE '\\[Router\\] 路由|CircuitBreaker|\\[Module\\].*(FAILED|DISABLED)' latest.log",
+        busy, "逐条清零（WARN 不是装饰）")
+    add("C14", "信息", "生产声明源 = %s（%d 条）" % (source, len(declared)),
+        "unzip -p $J ttc-commands.json / plugin.yml", sorted(declared)[:20],
+        "3.7.0 起唯一事实源为 ttc-commands.json；旧件回落 plugin.yml")
+    return issues
+
+
+def collect_panel(target):
+    try:
+        sys.path.insert(0, ROOT)
+        from announce import connect as announce_connect  # type: ignore
+    except Exception as exc:  # noqa: BLE001
+        return None, "无法导入 announce.connect：%s" % exc
+    try:
+        cli = announce_connect(target)
+    except Exception as exc:  # noqa: BLE001
+        return None, "SSH 连接失败（%s）：%s" % (target, type(exc).__name__)
+    out = {}
+    try:
+        sftp = cli.open_sftp()
+        try:
+            for key, path in PANEL_FILES.items():
+                with sftp.open(path, "r") as fh:
+                    out[key] = fh.read().decode("utf-8", "replace")
+        finally:
+            sftp.close()
+    except Exception as exc:  # noqa: BLE001
+        return None, "面板取件失败：%s" % exc
+    finally:
+        try:
+            cli.close()
+        except Exception:  # noqa: BLE001
+            pass
+    return out, None
+
+
+def enclosing_method(lines, idx):
+    for j in range(idx, max(-1, idx - 80), -1):
+        line = lines[j].rstrip()
+        if not line.strip():
+            continue
+        if re.match(r"^\s{4}\S.*\([^;]*\)\s*\{?\s*$", line) and "=" not in line.split("(")[0]:
+            return line.strip()
+    return ""
+
+
+def check_panel(snap, prod, files):
+    """C15~C19：面板四处静态副本对账（只读，内存判定）。"""
+    issues = []
+    add = lambda *a: issues.append(issue(*a))
+    cfg_top = set(prod.get("cfg_top") or [])
+    jars = set(prod.get("jars") or [])
+    paths = re.findall(r"path\s*:\s*\[([^\]]*)\]", files.get("schema", ""))
+    heads = []
+    for raw in paths:
+        seg = [x.strip().strip("'\"") for x in raw.split(",") if x.strip()]
+        if seg:
+            heads.append(seg[0])
+    missing15 = sorted({h for h in heads if cfg_top and h not in cfg_top})
+    add("C15", "中" if missing15 else "信息",
+        "TTC 表单引用 %d 条路径，其中指向不存在的顶层键 %d 条"
+        % (len(heads), len(missing15)),
+        "ttc-schema.js path[0] ⊖ 生产 config.yml 顶层键", missing15 or "无",
+        "表单指向不存在的键 ⇒ 面板改了也不生效；补分组或删字段")
+    bad16, checked16 = [], 0
+    try:
+        params = json.loads(files.get("paramreg", "{}")).get("params", {})
+    except ValueError as exc:
+        add("C16", "待验", "param-registry.json 解析失败：%s" % exc,
+            "json.loads", str(exc)[:120], "修 JSON 或重取")
+        params = {}
+    src_lines = {}
+    for pid, param in params.items():
+        if not isinstance(param, dict):
+            continue
+        if param.get("channel") != "yaml" or param.get("effect") != "reload":
+            continue
+        key = str(param.get("key") or "").strip()
+        if not key:
+            continue
+        checked16 += 1
+        for dirpath, _dirs, names in os.walk(snap.get("src") or ""):
+            for name in names:
+                if not name.endswith(".java") or ".bak" in name:
+                    continue
+                path = os.path.join(dirpath, name)
+                if path not in src_lines:
+                    try:
+                        src_lines[path] = read_text(path).splitlines()
+                    except (IOError, OSError):
+                        src_lines[path] = []
+                lines = src_lines[path]
+                for i, line in enumerate(lines):
+                    if ('"%s"' % key) in line or ("'%s'" % key) in line:
+                        sig = enclosing_method(lines, i)
+                        if "onEnable" in sig:
+                            bad16.append("%s（%s:%d 位于 %s）"
+                                         % (pid, name, i + 1, sig[:60]))
+    if bad16:
+        add("C16", "中", "%d 条键标 effect=reload 但代码在 onEnable() 里读 ⇒ 应改 restart"
+            % len(bad16), "param-registry yaml+reload ⊖ 源码 onEnable 归属判定",
+            sorted(set(bad16))[:6], "把这些键的 effect 改为 restart（否则面板说生效、线上仍旧值）")
+    else:
+        add("C16", "信息", "param-registry 的 yaml+reload 项 %d 条，未发现 onEnable 误标"
+            % checked16, "同上", "无", "新增参数键时重跑")
+    declared, _src = prod_declared(prod)
+    try:
+        desc = json.loads(files.get("cmddesc", "{}")).get("commands", {})
+    except ValueError as exc:
+        add("C17", "待验", "command-descriptions.json 解析失败：%s" % exc,
+            "json.loads", str(exc)[:120], "修 JSON 或重取")
+        desc = {}
+    missing_player, missing_internal, tiers = [], [], {}
+    for key, value in desc.items():
+        if not key.startswith("taletowncore:") or not isinstance(value, dict):
+            continue
+        cmd = key.split(":", 1)[1]
+        tiers[value.get("t")] = tiers.get(value.get("t"), 0) + 1
+        if cmd not in declared:
+            if isinstance(value.get("t"), int) and value["t"] <= 2:
+                missing_player.append(cmd)
+            else:
+                missing_internal.append(cmd)
+    add("C17", "中" if missing_player else "信息",
+        "面板中文叠加层面向玩家（t≤2）却不存在的命令 %d 条；内部/预留缺失 %d 条"
+        % (len(missing_player), len(missing_internal)),
+        "command-descriptions.json ⊖ 生产声明源",
+        {"player": sorted(missing_player), "internal": sorted(missing_internal)},
+        "面向玩家的条目：删叠加层或补命令声明；内部条目随批次清理")
+    js = files.get("serverjs", "")
+    mdef = re.search(r"function\s+findJarFileName\s*\(", js)
+    seg = js[mdef.start():mdef.start() + 4000] if mdef else ""
+    jar_map = re.findall(r"'([a-z0-9_]+)'\s*:\s*'([^']+\.jar)'", seg)
+    missing18 = sorted({fn for _pid, fn in jar_map if jars and fn not in jars})
+    add("C18", "中" if missing18 else "信息",
+        "server.js 的 findJarFileName 有 %d 条 jar 常量，其中 %d 条在 plugins/ 不存在"
+        % (len(jar_map), len(missing18)),
+        "server.js findJarFileName ⊖ 生产 ls plugins/*.jar", missing18 or "无",
+        "换版后同步这些常量，否则面板显示错误版本")
+    fs = files.get("fashionshop", "")
+    staging = re.findall(r"TTC_STAGING\s*=\s*path\.join\([^)]*,\s*'([^']+)'\)", fs)
+    md5s = re.findall(r"TTC_EXPECTED_MD5\s*=\s*'([0-9a-f]{32})'", fs)
+    stale = []
+    if staging and staging[0] not in jars:
+        stale.append("TTC_STAGING 指向 %s（plugins/ 无此件）" % staging[0])
+    for digest in md5s:
+        stale.append("TTC_EXPECTED_MD5=%s…（历史常量留痕）" % digest[:8])
+    add("C19", "信息", "fashion-shop.js 历史常量留痕 %d 条" % len(stale),
+        "fashion-shop.js TTC_STAGING / TTC_EXPECTED_MD5", stale or "无",
+        "确认通道废弃后另批清理")
+    return issues
+
+
+def fixture_snapshot(clean=False):
+    if clean:
+        return {
+            "root": "/fixture", "src": "/fixture/src", "res": "/fixture/res",
+            "errors": [], "modules": {"alpha": ["module/AlphaModule.java"],
+                                      "beta": ["module/BetaModule.java"]},
+            "commands": {"shop": "alpha", "home": "beta"},
+            "duplicate_commands": {}, "duplicate_ids": {},
+            "registrations": [("AlphaModule", "TaleTownCore.java:10"),
+                              ("BetaModule", "TTCommandRouter.java:20")],
+            "router_literals": {}, "inline": [], "exempt": set(),
+            "plugin_commands": {"shop", "home"}, "plugin_permissions": set(),
+            "plugin_version": "1.2.3", "plugin_has_commands": True,
+            "commands_json_list": None, "commands_json_duplicates": [],
+            "commands_json_error": None, "toggles": {"alpha", "beta"},
+            "toggle_source": "modules.yml", "pom_version": "1.2.3",
+        }
+    return {
+        "root": "/fixture", "src": "/fixture/src", "res": "/fixture/res",
+        "errors": [],
+        "modules": {"alpha": ["module/AlphaModule.java"],
+                    "beta": ["module/BetaModule.java"],
+                    "ghost": ["module/GhostModule.java"]},
+        "commands": {"shop": "alpha", "home": "beta",
+                     "ghosty": "ghost", "deadcmd": "alpha"},
+        "duplicate_commands": {"shop": ["alpha", "beta"]},
+        "duplicate_ids": {"alpha": ["module/AlphaModule.java", "module/Alpha2.java"]},
+        "registrations": [("AlphaModule", "TaleTownCore.java:10"),
+                          ("BetaModule", "TTCommandRouter.java:20")],
+        "router_literals": {"legacy": "alpha"},
+        "inline": ["inlinecmd"], "exempt": {"exempted"},
+        "plugin_commands": {"shop", "home", "ghosty", "orphan", "exempted", "BadCmd"},
+        "plugin_permissions": set(), "plugin_version": "1.2.2",
+        "plugin_has_commands": True,
+        "commands_json_list": ["shop", "home"], "commands_json_duplicates": ["shop"],
+        "commands_json_error": None, "toggles": {"alpha"},
+        "toggle_source": "modules.yml", "pom_version": "1.2.3",
+    }
+
+
+def selftest():
+    checks, errors = 0, []
+
+    def expect(label, cond):
+        nonlocal checks
+        checks += 1
+        print("  [%s] %s" % ("PASS" if cond else "FAIL", label))
+        if not cond:
+            errors.append(label)
+
+    yml = ("name: TaleTownCore\nversion: 3.7.0\ncommands:\n"
+           "  仓库: {}\n  shop:\n    description: x\npermissions:\n  ttc.shop:\n    default: true\n")
+    cmds, perms, ver, tops, has_cmds = parse_plugin_yml(yml)
+    expect("plugin.yml 解析中文命令键", "仓库" in cmds and "shop" in cmds)
+    expect("plugin.yml 解析 version", ver == "3.7.0" and has_cmds)
+    expect("plugin.yml 解析 permissions", perms == {"ttc.shop"} and tops[:2] == ["name", "version"])
+
+    java = ('public class Alpha { public String getId() { return "alpha"; }\n'
+            'public String[] commands() { return new String[] { "shop", "Shop2" }; }\n'
+            'registerAndEnable(new AlphaModule(plugin));\n'
+            '// registerAndEnable(new GhostModule(plugin));\n}')
+    expect("Java getId", parse_get_id(java) == "alpha")
+    expect("Java commands 归一化", parse_java_commands(java) == ["shop", "shop2"])
+    expect("注册点排除注释", [c for c, _l in parse_registrations(java, "X")] == ["AlphaModule"])
+
+    router = ('commandToModule.put("legacy", "alpha");\n'
+              'private static final Set<String> INLINE_HANDLED = new LinkedHashSet<>(Arrays.asList("inlinecmd", "other"));\n'
+              'private static final String[] EXEMPT_DECLARED_ONLY = { "exempted", "another" };\n')
+    literals, inline, exempt = parse_router(router)
+    expect("router 字面量", literals == {"legacy": "alpha"})
+    expect("router 内联命令", inline == ["inlinecmd", "other"])
+    expect("router 豁免名单", exempt == {"exempted", "another"})
+
+    names, dup = parse_commands_json(
+        json.dumps({"commands": [{"name": "shop"}, {"name": "home"}, {"name": "shop"}]}))
+    expect("commands.json 解析与去重", names == ["shop", "home", "shop"] and dup == ["shop"])
+    expect("pom 版本", parse_pom_version(
+        "<artifactId>TaleTownCore</artifactId><version>3.7.1</version>") == "3.7.1")
+    toggles, inside = parse_modules_section("modules:\n  alpha: true\n  beta: false\nother: 1\n")
+    expect("modules 段解析", toggles == {"alpha", "beta"} and inside)
+
+    log = ("[00:00] Starting minecraft server version 1.21\n"
+           "[00:01] [Router] 路由未注册 old\n[00:01] [Module] X FAILED\n"
+           "[09:00] Starting minecraft server version 1.21\n"
+           "[09:01] [Router] 路由未注册 new\n"
+           "[09:02] done! enabled! Modules: 9/10\n")
+    parsed_log = parse_log(log)
+    expect("日志取最近启动段", parsed_log["router_warn"] == 1
+           and parsed_log["module_failed"] == 0
+           and parsed_log["runtime"] == (9, 10))
+
+    issues = analyze_local(fixture_snapshot())
+    ids = {i["id"] for i in issues}
+    for code in ("C0", "C1", "C2", "C3", "C4a", "C4b", "C6",
+                 "C8", "C9", "C10", "C11", "C12"):
+        expect("脏快照检出 %s" % code, code in ids)
+    clean = analyze_local(fixture_snapshot(clean=True))
+    bad = [i for i in clean if i["severity"] in SEVERE]
+    expect("干净快照无严重/中问题", not bad)
+
+    prod = {
+        "jar": "/data/mcserver/plugins/TaleTownCore-1.2.3.jar", "version": "1.2.3",
+        "modcl": "2", "cfg_lines": "50", "modsec": "0", "runmod": "Modules: 2/2",
+        "routerwarn": "0", "cb": "0", "mfailed": "0",
+        "py_cmds": ["shop", "home"], "ttcmds_raw": "",
+        "cfg_top": {"modules", "server"}, "jars": {"TaleTownCore-1.2.3.jar"},
+    }
+    pids = {i["id"] for i in analyze_prod(fixture_snapshot(clean=True), prod)}
+    expect("生产分析覆盖 C1b/C4b/C5b/C6b/C7", {"C1b", "C4b", "C5b", "C6b", "C7"} <= pids)
+    prod_bad = dict(prod, routerwarn="3", runmod="Modules: 1/2", modsec="1")
+    pbad = analyze_prod(fixture_snapshot(clean=True), prod_bad)
+    expect("生产漂移判红", any(i["id"] == "C7" and i["severity"] == "严重" for i in pbad)
+           and any(i["id"] == "C5b" and i["severity"] == "中" for i in pbad))
+
+    script = build_probe_script()
+    expect("探针含声明块", "@@TTCMDS@@BEGIN" in script and "@@JARS@@BEGIN" in script)
+    expect("探针仅只读工具", "unzip -p" in script and "grep" in script)
+    expect("探针无破坏性命令", not re.search(
+        r"(^|[;&|]\s*)(rm|mv|cp|tee|chmod|chown|kill|reboot|crontab)\s", script))
+    expect("探针无 systemctl 变更", not re.search(
+        r"systemctl\s+(start|stop|restart|reload|enable|disable)\b", script))
+    parsed = parse_probe_output("\n".join([
+        "@@JAR@@/x/TaleTownCore-1.2.3.jar", "@@VER@@1.2.3", "@@MODCL@@7",
+        "@@RUNMOD@@Modules: 7/7", "@@ROUTERWARN@@0", "@@CB@@0", "@@MFAILED@@0",
+        "@@PYYML@@BEGIN", " shop ", "@@PYYML@@END",
+        "@@TTCMDS@@BEGIN", '{"commands":[{"name":"shop"}]}', "@@TTCMDS@@END",
+        "@@CFGTOP@@BEGIN", "modules", "@@CFGTOP@@END",
+        "@@JARS@@BEGIN", "TaleTownCore-1.2.3.jar", "@@JARS@@END",
+    ]))
+    expect("探针输出解析", parsed["modcl"] == "7" and parsed["py_cmds"] == ["shop"]
+           and parsed["jars"] == {"TaleTownCore-1.2.3.jar"})
+    decl, src = prod_declared(parsed)
+    expect("生产声明优先 ttc-commands.json", decl == {"shop"} and src.endswith("ttc-commands.json"))
+
+    panel_files = {
+        "schema": "const f = { path: ['ghost', 'a'], path: ['modules', 'b'] };",
+        "paramreg": json.dumps({"params": {}}),
+        "cmddesc": json.dumps({"commands": {"taletowncore:missing": {"t": 0}}}),
+        "serverjs": ("function findJarFileName(p) {\n"
+                      "  const m = {'x': 'Old-1.jar', 'y': 'TaleTownCore-1.2.3.jar'};\n}\n"),
+        "fashionshop": "const TTC_STAGING = path.join(x, 'Gone.jar');\n",
+    }
+    panel_issues = check_panel(fixture_snapshot(clean=True), prod, panel_files)
+    panel_ids = {i["id"] for i in panel_issues}
+    expect("面板对账检出 C15/C17/C18", {"C15", "C17", "C18"} <= panel_ids)
+    expect("面板缺失判中而非信息", all(
+        any(i["id"] == code and i["severity"] == "中" for i in panel_issues)
+        for code in ("C15", "C17", "C18")))
+    return checks, errors
+
+
+def main():
+    ap = argparse.ArgumentParser(description="TTC 声明面一致性检查（只读）")
+    ap.add_argument("--target", default="phy", help="生产目标（announce.TARGETS 键）")
+    ap.add_argument("--no-prod", action="store_true", help="只查本地源码树")
+    ap.add_argument("--json", action="store_true", help="机读输出")
+    ap.add_argument("--no-write", action="store_true", help="不写 _issue_inbox 报告")
+    ap.add_argument("--print-probe", action="store_true", help="打印远端只读探针后退出")
+    ap.add_argument("--selftest", action="store_true", help="离线自测")
+    args = ap.parse_args()
+
+    if args.selftest:
+        checks, errs = selftest()
+        if errs:
+            print("selftest FAIL (%d/%d): %s" % (len(errs), checks, "; ".join(errs)))
+            return 4
+        print("selftest PASS (%d checks)" % checks)
+        return 0
+    if args.print_probe:
+        print(build_probe_script())
+        return 0
+
+    snap = collect_local(ROOT)
+    if snap["errors"]:
+        for err in snap["errors"]:
+            print("[输入缺失] %s" % err, file=sys.stderr)
+        return 2
+    issues = analyze_local(snap)
+    prod, prod_error = None, None
+    panel_error = None
+    if not args.no_prod:
+        prod, prod_error = collect_prod(args.target)
+        if prod is None:
+            issues.append(issue("P0", "待验",
+                                "生产读数未取得：%s ⇒ 生产侧结论本轮不成立" % prod_error,
+                                "announce.connect('%s')" % args.target, prod_error,
+                                "修通道或改用 --no-prod；禁止拿旧上下文替代"))
+        else:
+            issues.extend(analyze_prod(snap, prod))
+            panel, panel_error = collect_panel(args.target)
+            if panel is None:
+                issues.append(issue("C15..C19", "待验",
+                                    "面板静态副本对账未执行：%s" % panel_error,
+                                    "SFTP 取 %s 下五件" % PANEL, panel_error,
+                                    "面板不可达时不得当「无漂移」"))
+            else:
+                issues.extend(check_panel(snap, prod, panel))
+    else:
+        issues.append(issue("C15..C19", "待验",
+                            "面板静态副本对账本次未执行（--no-prod：面板文件只在生产机）",
+                            "python ttc-consistency.py（不带 --no-prod）", "skipped",
+                            "面板侧要结论时必须连生产跑一次"))
+
+    drifting = [i for i in issues if i["severity"] in SEVERE]
+    result = {
+        "tool": "ttc-consistency.py", "target": None if args.no_prod else args.target,
+        "root": ROOT,
+        "exit_meaning": "0=无漂移 1=有漂移 2=输入缺失 3=生产连接失败",
+        "issues": issues,
+        "baseline": {
+            "local_module_ids": len(snap["modules"]),
+            "registration_points": len(snap["registrations"]),
+            "router_selfdecl": len(snap["commands"]),
+            "declared_commands_local": len(
+                snap["commands_json_list"] if snap["commands_json_list"] is not None
+                else snap["plugin_commands"]),
+            "inline_commands": snap["inline"],
+            "toggle_source": snap["toggle_source"],
+            "prod": prod,
+        },
+    }
+    if args.json:
+        print(json.dumps(result, ensure_ascii=False, indent=2))
+    else:
+        print("TTC 声明面一致性（只读）——目标=%s"
+              % (args.target if not args.no_prod else "仅本地"))
+        for item in issues:
+            print("\n[%s|%s] %s" % (item["id"], item["severity"], item["summary"]))
+            print("   证据命令：%s" % item["evidence_cmd"])
+            print("   原始读数：%s"
+                  % json.dumps(item["evidence_raw"], ensure_ascii=False)[:220])
+            print("   建议动作：%s" % item["suggested_action"])
+        print("\n判定：%d 条需处理（严重/中），共 %d 条读数"
+              % (len(drifting), len(issues)))
+    if not args.no_write:
+        try:
+            os.makedirs(OUT_DIR, exist_ok=True)
+            with io.open(os.path.join(OUT_DIR, "ttc-consistency.json"), "w",
+                         encoding="utf-8") as fh:
+                json.dump(result, fh, ensure_ascii=False, indent=2)
+        except (IOError, OSError) as exc:
+            print("警告：报告写入失败：%s" % exc, file=sys.stderr)
+    if not args.no_prod and prod is None:
+        return 3
+    return 1 if drifting else 0
+
+
+if __name__ == "__main__":
+    if hasattr(sys.stdout, "reconfigure"):
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    sys.exit(main())
--- a/verify-architecture.py
+++ b/verify-architecture.py
@@ -1,6 +1,662 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement verify-architecture.py."""
+"""verify-architecture.py —— 架构图谱一致性校验（规则0.22 配套工具）
+
+作用：把「实际服务器状态」与「instance_registry.json 登记的分配值」逐项比对，
+输出 PASS / WARN / VIOLATION 清单，用于变更前后取基线与复核。
+
+只读承诺
+  * 本地只读 registry / panel_config。
+  * 远端只跑 systemctl show、ss、cat /proc、taskset -pc、test -d。
+  * 不写文件、不改配置、不重启任何服务（规则0.14 只读豁免）。
+  * --static-only / --selftest 全程离线，不建立任何网络连接。
+
+用法
+  python verify-architecture.py --static-only            # 只做 registry 内部一致性
+  python verify-architecture.py --phase P1 --host newphy # 静态 + 实探
+  python verify-architecture.py --include-reserved       # 连预留实例一起探
+  python verify-architecture.py --json --no-color        # 机读输出
+  python verify-architecture.py --selftest               # 离线自测
+
+退出码
+  0 = 无 VIOLATION   1 = 存在 VIOLATION / 实探失败   2 = 输入或参数错误   3 = 自测失败
+"""
+import argparse
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+BASE = os.path.dirname(os.path.abspath(__file__))
+REGISTRY = os.path.join(BASE, "instance_registry.json")
+CONFIG = os.path.join(BASE, "panel_config.json")
+KEY_FILE = os.path.expanduser("~/.ssh/id_ed25519")
+SHELL_SAFE = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")
+COLOR = True
+
+
+def paint(text, level):
+    if not COLOR:
+        return text
+    colors = {"ok": "\033[92m", "warn": "\033[93m", "bad": "\033[91m", "head": "\033[96m"}
+    return "%s%s\033[0m" % (colors.get(level, ""), text)
+
+
+def expand_cpus(spec):
+    """'0-15' / '16,17' / '24-27' / 3 -> set of ints；非法输入抛 ValueError。"""
+    if spec is None or spec == "":
+        return set()
+    if isinstance(spec, int):
+        return {spec}
+    out = set()
+    for part in str(spec).split(","):
+        part = part.strip()
+        if not part:
+            continue
+        if "-" in part:
+            a, b = part.split("-", 1)
+            lo, hi = int(a), int(b)
+            if lo > hi:
+                raise ValueError("倒置区间: %s" % part)
+            out.update(range(lo, hi + 1))
+        else:
+            out.add(int(part))
+    return out
+
+
+def parse_gb(spec):
+    """'12G' / '512M' / '1024' -> float GB；无法解析返回 None。"""
+    if spec is None or spec == "":
+        return None
+    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([gGmMkKtT]?)\s*$", str(spec))
+    if not m:
+        return None
+    val = float(m.group(1))
+    unit = (m.group(2) or "g").lower()
+    if unit == "m":
+        return val / 1024.0
+    if unit == "k":
+        return val / (1024.0 * 1024.0)
+    if unit == "t":
+        return val * 1024.0
+    return val
+
+
+def phase_res(inst, phase):
+    """兼容 res.{phase} 嵌套与扁平 res 两种登记形态。"""
+    res = inst.get("res") or {}
+    if isinstance(res.get(phase), dict):
+        return res[phase]
+    return res
+
+
+def hardware_model(reg):
+    hw = ((reg.get("hardware") or {}).get("cpu") or {})
+    pairs = hw.get("p_logical_pairs") or []
+    flat = set()
+    for pair in pairs:
+        try:
+            flat.update(int(x) for x in pair)
+        except (TypeError, ValueError):
+            continue
+    max_cpu = max(flat | set(hw.get("p_cores") or [31]))
+    p_cores = set(hw.get("p_cores") or [])
+    e_cores = set(hw.get("e_cores") or [])
+    if not p_cores:
+        p_cores = set(range(0, 16))
+    if not e_cores:
+        e_cores = set(range(16, max(32, max_cpu + 1)))
+    os_reserved = set(hw.get("os_reserved_cores") or hw.get("os_reserved") or [30, 31])
+    return {
+        "pairs": [tuple(p) for p in pairs if len(p) == 2],
+        "p_cores": p_cores, "e_cores": e_cores,
+        "os_reserved": os_reserved, "max_cpu": max(max_cpu, max(os_reserved)),
+    }
+
+
+def load_json(path):
+    with open(path, encoding="utf-8") as fh:
+        return json.load(fh)
+
+
+def safe_token(value):
+    """远端拼接前校验；不允许空白、引号、分号、重定向等 shell 元字符。"""
+    return isinstance(value, str) and bool(value) and bool(SHELL_SAFE.match(value))
+
+
+def analyze_static(reg, phase):
+    """registry 内部一致性；返回 (ok, warn, viol)，每项带检查码。"""
+    ok, warn, viol = [], [], []
+    if not isinstance(reg, dict):
+        return ok, warn, ["[S0] registry 顶层不是对象"]
+    insts = reg.get("instances")
+    if not isinstance(insts, list) or not insts:
+        return ok, warn, ["[S0] registry 缺少非空 instances 列表"]
+    ok.append("[S0] registry instances=%d" % len(insts))
+    meta = reg.get("meta") or {}
+    if not meta.get("schema_version"):
+        viol.append("[S1] meta.schema_version 缺失")
+    else:
+        ok.append("[S1] schema=%s" % meta["schema_version"])
+    hw = hardware_model(reg)
+    seen_ids, seen_services, seen_dirs, seen_ports = {}, {}, {}, {}
+    expected_affinity, core_owner = {}, {}
+
+    for inst in insts:
+        iid = inst.get("id") or "?"
+        missing = [k for k in ("id", "service", "dir") if not inst.get(k)]
+        if missing:
+            viol.append("[S2] %s 缺字段: %s" % (iid, ",".join(missing)))
+        if iid in seen_ids:
+            viol.append("[S3] 重复实例 id: %s" % iid)
+        seen_ids[iid] = seen_ids.get(iid, 0) + 1
+        for field, seen, code in (("service", seen_services, "[S5]"),
+                                  ("dir", seen_dirs, "[S6]")):
+            val = inst.get(field)
+            if not val:
+                continue
+            if val in seen:
+                viol.append("%s 重复 %s: %s" % (code, field, val))
+            seen[val] = iid
+            if not safe_token(val):
+                viol.append("[S7] %s 的 %s 含不安全字符，拒绝远端拼接: %r" % (iid, field, val))
+        res = phase_res(inst, phase)
+        if not isinstance(res, dict):
+            viol.append("[S4] %s 的 %s 资源段不是对象" % (iid, phase))
+            continue
+        status = res.get("status")
+        if status not in ("active", "reserved", "disabled", "planned"):
+            viol.append("[S4] %s status 非法: %r" % (iid, status))
+            continue
+        if status == "disabled":
+            continue
+        port = inst.get("port")
+        if status == "active":
+            if not port:
+                warn.append("[C7] %s 为 active 但未登记 port" % iid)
+            elif port in seen_ports:
+                viol.append("[C7] 端口 %s 同时属于 %s 与 %s" % (port, seen_ports[port], iid))
+            else:
+                seen_ports[port] = iid
+        aff = res.get("affinity")
+        if not aff:
+            continue
+        try:
+            cpus = expand_cpus(aff)
+        except (TypeError, ValueError) as exc:
+            viol.append("[C0] %s affinity 无法解析: %r (%s)" % (iid, aff, exc))
+            continue
+        expected_affinity[iid] = cpus
+        for cpu in sorted(cpus):
+            core_owner.setdefault(cpu, []).append(iid)
+        if res.get("apc") is not None and int(res["apc"]) != len(cpus):
+            viol.append("[C3] %s apc=%s 但 affinity 项数=%d" % (iid, res["apc"], len(cpus)))
+        mix_p, mix_e = cpus & hw["p_cores"], cpus & hw["e_cores"]
+        if mix_p and mix_e:
+            viol.append("[C2] %s 跨 P/E 混绑: P=%s E=%s"
+                        % (iid, sorted(mix_p), sorted(mix_e)))
+        outside = cpus - set(range(0, hw["max_cpu"] + 1))
+        if outside:
+            viol.append("[C4] %s affinity 越界: %s" % (iid, sorted(outside)))
+
+    dup = {cpu: owners for cpu, owners in core_owner.items() if len(owners) > 1}
+    if dup:
+        viol.append("[C1] 实例间核重叠: %s" % dict(sorted(dup.items())))
+    else:
+        ok.append("[C1] 实例间核不重叠: PASS")
+    for a, b in hw["pairs"]:
+        oa, ob = core_owner.get(a, []), core_owner.get(b, [])
+        if oa and ob and set(oa) != set(ob):
+            viol.append("[C1b] 兄弟对 (%d,%d) 跨实例: %s vs %s" % (a, b, oa, ob))
+    used_os = hw["os_reserved"] & set(core_owner)
+    if used_os:
+        viol.append("[C5] OS 预留核被占用: %s" % sorted(used_os))
+    else:
+        ok.append("[C5] OS 预留核 %s 未被占用: PASS" % sorted(hw["os_reserved"]))
+
+    for inst in insts:
+        iid = inst.get("id") or "?"
+        res = phase_res(inst, phase)
+        if not isinstance(res, dict) or res.get("status") == "disabled":
+            continue
+        xmx = res.get("xmx")
+        if not xmx:
+            warn.append("[C6] %s 未登记 xmx" % iid)
+            continue
+        heap = parse_gb(xmx)
+        if heap is None:
+            viol.append("[C6] %s xmx 无法解析: %r" % (iid, xmx))
+        elif heap >= 32:
+            viol.append("[C6] %s 堆 %s 超过 32G 上限" % (iid, xmx))
+        if heap is not None and heap > 10:
+            gc = res.get("gc_log")
+            if gc is False:
+                viol.append("[C13] %s 堆 %.1fG 但登记 gc_log=false（须开 GC 日志）" % (iid, heap))
+            elif gc is None:
+                warn.append("[C13] %s 堆 %.1fG、gc_log 未登记（实探再判）" % (iid, heap))
+            else:
+                ok.append("[C13] %s 堆 %.1fG 已登记 GC 日志" % (iid, heap))
+    return ok, warn, viol
+
+
+def _probe_instance_lines(inst, phase):
+    res = phase_res(inst, phase)
+    iid = inst.get("id") or "?"
+    unit = inst.get("service") or ""
+    directory = inst.get("dir") or ""
+    if not (safe_token(iid) and safe_token(unit) and safe_token(directory)):
+        return []
+    return [
+        "echo '@@INST %s'" % iid,
+        "printf 'unit_file=%%s\\n' \"$(systemctl show -p UnitFileState --value '%s' 2>/dev/null)\"" % unit,
+        "printf 'active=%%s\\n' \"$(systemctl show -p ActiveState --value '%s' 2>/dev/null)\"" % unit,
+        "printf 'sysaff=%%s\\n' \"$(systemctl show -p CPUAffinity --value '%s' 2>/dev/null)\"" % unit,
+        "pid=$(systemctl show -p MainPID --value '%s' 2>/dev/null)" % unit,
+        "printf 'pid=%s\\n' \"$pid\"",
+        "if [ -n \"$pid\" ] && [ \"$pid\" != \"0\" ] && [ -r \"/proc/$pid/cmdline\" ]; then",
+        "  printf 'cmd=%s\\n' \"$(tr '\\0' ' ' < \"/proc/$pid/cmdline\")\"",
+        "  printf 'liveaff=%s\\n' \"$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' \"/proc/$pid/status\" 2>/dev/null)\"",
+        "  if [ -z \"$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' \"/proc/$pid/status\" 2>/dev/null)\" ]; then",
+        "    printf 'liveaff=%s\\n' \"$(taskset -pc \"$pid\" 2>/dev/null | sed 's/.*: //')\"",
+        "  fi",
+        "fi",
+        "printf 'dir=%%s\\n' \"$( [ -d '%s' ] && echo ok || echo missing )\"" % directory,
+    ]
+
+
+def build_probe_script(reg, phase, include_reserved):
+    """生成远端只读探针；返回 (script, skipped_ids)。"""
+    lines, skipped = [], []
+    for inst in reg.get("instances", []):
+        res = phase_res(inst, phase)
+        status = res.get("status")
+        if status != "active" and not (include_reserved and status == "reserved"):
+            continue
+        chunk = _probe_instance_lines(inst, phase)
+        if not chunk:
+            skipped.append(inst.get("id") or "?")
+            continue
+        lines.extend(chunk)
+    script = "\n".join(lines)
+    script += "\necho '@@PORTS'\nss -tlnp 2>/dev/null | awk 'NR>1 {print $4\"|\"$NF}'\n"
+    script += ("echo '@@AUX'\nfor s in mc-plugin-panel qq-whitelist-bot; do "
+               "printf '%s=%s\\n' \"$s\" \"$(systemctl is-active \"$s\" 2>/dev/null)\"; done\n")
+    return script, skipped
+
+
+def parse_probe(raw):
+    """解析 marker 块 -> {insts: {id: {k: v}}, ports: [str], aux: [str]}。"""
+    insts, ports, aux = {}, [], []
+    cur = None
+    for line in raw.splitlines():
+        if line.startswith("@@INST "):
+            cur = line.split(None, 1)[1].strip()
+            insts.setdefault(cur, {})
+        elif line.startswith("@@PORTS"):
+            cur = "@PORTS"
+        elif line.startswith("@@AUX"):
+            cur = "@AUX"
+        elif cur == "@PORTS":
+            if "|" in line:
+                ports.append(line.split("|", 1)[0].strip())
+        elif cur == "@AUX":
+            if line.strip():
+                aux.append(line.strip())
+        elif cur and "=" in line:
+            key, val = line.split("=", 1)
+            insts[cur][key.strip()] = val.strip()
+    return {"insts": insts, "ports": ports, "aux": aux}
+
+
+def listen_ports(ports):
+    out = set()
+    for entry in ports:
+        m = re.search(r":(\d+)$", entry)
+        if m:
+            out.add(int(m.group(1)))
+    return out
+
+
+def analyze_probe(reg, phase, probed, include_reserved):
+    """实际状态 vs 登记值；返回 (ok, warn, viol)。"""
+    ok, warn, viol = [], [], []
+    insts = probed.get("insts") or {}
+    listening = listen_ports(probed.get("ports") or [])
+    expected = []
+    for inst in reg.get("instances", []):
+        res = phase_res(inst, phase)
+        status = res.get("status")
+        if status == "active" or (include_reserved and status == "reserved"):
+            expected.append(inst.get("id") or "?")
+    for iid in expected:
+        if iid not in insts:
+            viol.append("[B0] %s 未返回探针数据（实例/单元可能不存在）" % iid)
+    for iid, block in sorted(insts.items()):
+        inst = next((x for x in reg.get("instances", []) if x.get("id") == iid), None)
+        if inst is None:
+            warn.append("[B0] 探针返回了未登记实例: %s" % iid)
+            continue
+        res = phase_res(inst, phase)
+        status = res.get("status")
+        tag = "%-10s" % iid
+        if block.get("dir") == "ok":
+            ok.append("[B1] %s 目录存在" % tag)
+        else:
+            viol.append("[B1] %s 目录缺失: %s" % (tag, inst.get("dir")))
+        if status == "reserved":
+            uf = block.get("unit_file") or "absent"
+            if uf in ("disabled", "", "absent"):
+                ok.append("[B2] %s 预留守则 unit_file=%s" % (tag, uf))
+            else:
+                warn.append("[B2] %s 应为预留却 unit_file=%s" % (tag, uf))
+            continue
+        if block.get("active") != "active":
+            viol.append("[B2] %s 应为 active，实际=%s" % (tag, block.get("active") or "?"))
+            continue
+        port = inst.get("port")
+        if port and port in listening:
+            ok.append("[B3] %s 端口 %s 已监听" % (tag, port))
+        else:
+            viol.append("[B3] %s 端口 %s 未监听" % (tag, port))
+        live = block.get("liveaff") or ""
+        if not live:
+            warn.append("[B4] %s 取不到实际 affinity" % tag)
+        else:
+            try:
+                actual = expand_cpus(live)
+            except (TypeError, ValueError):
+                actual = None
+            try:
+                expect = expand_cpus(res.get("affinity"))
+            except (TypeError, ValueError):
+                expect = None
+            if actual is not None and actual == expect:
+                ok.append("[B4] %s 实际绑核 %s == 登记" % (tag, sorted(actual)))
+            else:
+                viol.append("[B4] %s 实际绑核 %s != 登记 %s"
+                            % (tag, sorted(actual) if actual else live,
+                               sorted(expect) if expect else res.get("affinity")))
+        cmd = block.get("cmd") or ""
+        m = re.search(r"-Xmx(\S+)", cmd)
+        if m:
+            if res.get("xmx") and m.group(1) == res["xmx"]:
+                ok.append("[B5] %s 堆 %s == 登记" % (tag, m.group(1)))
+            else:
+                viol.append("[B5] %s 堆 %s != 登记 %s" % (tag, m.group(1), res.get("xmx")))
+        elif cmd:
+            warn.append("[B5] %s 命令行取不到 -Xmx" % tag)
+        apc = re.search(r"-XX:ActiveProcessorCount=(\d+)", cmd)
+        if res.get("apc") is not None:
+            if apc and int(apc.group(1)) == int(res["apc"]):
+                ok.append("[B6] %s APC=%s == 登记" % (tag, apc.group(1)))
+            else:
+                viol.append("[B6] %s APC=%s != 登记 %s"
+                            % (tag, apc.group(1) if apc else "缺失", res["apc"]))
+        heap = parse_gb(res.get("xmx"))
+        has_gc = bool(re.search(r"-Xlog:gc", cmd))
+        has_roll = bool(re.search(r"-Xlog:gc[^\s]*filecount=\d+", cmd))
+        if heap is not None and heap > 10:
+            if has_gc:
+                ok.append("[B7] %s 堆 %.1fG 已开 GC 日志" % (tag, heap))
+                if not has_roll:
+                    warn.append("[B7] %s GC 日志缺 filecount 滚动上限" % tag)
+            else:
+                viol.append("[B7] %s 堆 %.1fG 但未开 GC 日志" % (tag, heap))
+        if "HeapDumpOnOutOfMemoryError" in cmd:
+            warn.append("[B8] %s 检到 HeapDumpOnOutOfMemoryError（排查后须移除）" % tag)
+    for line in probed.get("aux") or []:
+        ok.append("[B9] 附属 %s" % line)
+    return ok, warn, viol
+
+
+def connect(host_key, cfg):
+    """惰性建连：优先仓库内 announce.connect（唯一 SSH 实现），再退 paramiko。"""
+    try:
+        sys.path.insert(0, BASE)
+        from announce import connect as announce_connect  # type: ignore
+        return announce_connect(host_key)
+    except Exception:  # noqa: BLE001 —— announce 不存在或不可用时退 paramiko
+        pass
+    try:
+        import paramiko  # type: ignore
+    except ImportError as exc:
+        raise RuntimeError("无可用 SSH 通道（announce 不可导入且 paramiko 未安装）") from exc
+    ssh = (cfg or {}).get("ssh") or {}
+    cli = paramiko.SSHClient()
+    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+    kw = {"timeout": 25, "banner_timeout": 25, "auth_timeout": 25,
+          "allow_agent": False, "look_for_keys": False}
+    try:
+        cli.connect(ssh["host"], port=ssh.get("port", 22), username=ssh["user"],
+                    password=ssh.get("password"), **kw)
+    except paramiko.BadAuthenticationType:
+        cli.connect(ssh["host"], port=ssh.get("port", 22), username=ssh["user"],
+                    key_filename=KEY_FILE, **kw)
+    return cli
+
+
+def run_probe(cli, script):
+    sin, sout, serr = cli.exec_command("bash -s", timeout=180)
+    sin.write(script)
+    sin.channel.shutdown_write()
+    return sout.read().decode("utf-8", "replace")
+
+
+def print_results(ok, warn, viol, phase, header=True):
+    if header:
+        print("\n%s--- 结果 ---%s" % (paint("", "head"), paint("", "head")))
+    for item in ok:
+        print(content(paint("[PASS]", "ok"), item))
+    for item in warn:
+        print(content(paint("[WARN]", "warn"), item))
+    for item in viol:
+        print(content(paint("[VIOLATION]", "bad"), item))
+    print("\n合计: PASS=%d  WARN=%d  VIOLATION=%d  (phase=%s)"
+          % (len(ok), len(warn), len(viol), phase))
+
+
+def content(tag, text):
+    return "%s %s" % (tag, text)
+
+
+def golden_registry():
+    return {
+        "meta": {"schema_version": "1.0", "phase_current": "P1"},
+        "hardware": {"cpu": {"p_logical_pairs": [[0, 1], [2, 3], [4, 5], [6, 7]],
+                             "os_reserved_cores": [30, 31]}},
+        "instances": [
+            {"id": "alpha", "service": "alpha.service", "dir": "/srv/alpha", "port": 25565,
+             "res": {"P1": {"status": "active", "affinity": "0-3", "apc": 4,
+                            "xmx": "8G", "gc_log": True}}},
+            {"id": "beta", "service": "beta.service", "dir": "/srv/beta", "port": 25566,
+             "res": {"P1": {"status": "active", "affinity": "4-7", "apc": 4,
+                            "xmx": "12G", "gc_log": True}}},
+        ],
+    }
+
+
+def broken_registry():
+    reg = golden_registry()
+    reg["instances"] = [
+        {"id": "alpha", "service": "alpha.service", "dir": "/srv/alpha", "port": 25565,
+         "res": {"P1": {"status": "active", "affinity": "0,2", "apc": 2,
+                        "xmx": "8G", "gc_log": True}}},
+        {"id": "beta", "service": "beta.service", "dir": "/srv/beta", "port": 25565,
+         "res": {"P1": {"status": "active", "affinity": "1,3", "apc": 2,
+                        "xmx": "40G", "gc_log": True}}},
+        {"id": "gamma", "service": "gamma.service", "dir": "/srv/gamma", "port": 25566,
+         "res": {"P1": {"status": "active", "affinity": "4-5,16-17", "apc": 3,
+                        "xmx": "8G", "gc_log": True}}},
+        {"id": "delta", "service": "delta.service", "dir": "/srv/delta", "port": 25567,
+         "res": {"P1": {"status": "active", "affinity": "30-31", "apc": 2,
+                        "xmx": "8G", "gc_log": True}}},
+    ]
+    return reg
+
+
+def selftest():
+    checks, errors = 0, []
+
+    def expect(label, cond):
+        nonlocal checks
+        checks += 1
+        print("  [%s] %s" % ("PASS" if cond else "FAIL", label))
+        if not cond:
+            errors.append(label)
+
+    expect("expand_cpus 区间+列表", expand_cpus("0-3,6") == {0, 1, 2, 3, 6})
+    expect("expand_cpus 单个整数", expand_cpus(7) == {7})
+    expect("parse_gb 12G", parse_gb("12G") == 12.0)
+    expect("parse_gb 512M", parse_gb("512M") == 0.5)
+    expect("parse_gb 1024", parse_gb("1024") == 1024.0)
+    expect("parse_gb 非数", parse_gb("n/a") is None)
+
+    ok, warn, viol = analyze_static(golden_registry(), "P1")
+    expect("合格 registry 无 VIOLATION", not viol)
+    expect("合格 registry 有 PASS 记录", len(ok) >= 4)
+    ok2, _w2, viol2 = analyze_static(broken_registry(), "P1")
+    codes = " ".join(viol2)
+    for code in ("[C1b]", "[C2]", "[C3]", "[C5]", "[C6]", "[C7]"):
+        expect("坏 registry 检出 %s" % code, code in codes)
+    expect("坏 registry 仍有 PASS 记录", len(ok2) >= 1)
+
+    script, skipped = build_probe_script(broken_registry(), "P1", True)
+    expect("探针脚本生成 4 个实例", script.count("@@INST ") == 4 and not skipped)
+    expect("探针含 unit 状态读取", "systemctl show -p UnitFileState" in script)
+    expect("探针含 /proc 绑核读取", "/proc/$pid/status" in script)
+    bad_cmds = re.search(r"(^|[;&|]\s*)(rm|mv|cp|chmod|chown|kill|reboot)\s", script)
+    expect("探针无写/破坏性命令", bad_cmds is None)
+    expect("探针无 systemctl 变更动作",
+           not re.search(r"systemctl\s+(start|stop|restart|reload|enable|disable)\b", script))
+    unsafe = {"instances": [{"id": "x", "service": "bad;rm -rf /", "dir": "/tmp",
+                             "res": {"P1": {"status": "active", "affinity": "0"}}}]}
+    _s, skipped2 = build_probe_script(unsafe, "P1", False)
+    expect("不安全 service 被拒绝拼接", skipped2 == ["x"])
+
+    raw = "\n".join([
+        "@@INST alpha", "unit_file=enabled", "active=active", "sysaff=0-3", "pid=100",
+        "cmd=/usr/bin/java -Xmx8G -XX:ActiveProcessorCount=4 -Xlog:gc*:file=gc.log,filecount=5",
+        "liveaff=0-3", "dir=ok",
+        "@@INST beta", "unit_file=enabled", "active=active", "sysaff=4-7", "pid=200",
+        "cmd=/usr/bin/java -Xmx12G -XX:ActiveProcessorCount=4 -Xlog:gc*:file=gc.log,filecount=5",
+        "liveaff=4-7", "dir=ok",
+        "@@PORTS", "0.0.0.0:25565|java", "0.0.0.0:25566|java",
+        "@@AUX", "mc-plugin-panel=active", "qq-whitelist-bot=active",
+    ])
+    probed = parse_probe(raw)
+    expect("parse_probe 实例块", set(probed["insts"]) == {"alpha", "beta"})
+    expect("parse_probe 端口", listen_ports(probed["ports"]) == {25565, 25566})
+    expect("parse_probe 附属", len(probed["aux"]) == 2)
+    okb, _wb, violb = analyze_probe(golden_registry(), "P1", probed, False)
+    expect("探针读数与登记一致", not violb)
+    expect("探针产生 PASS 记录", len(okb) >= 6)
+
+    broken_raw = raw.replace("liveaff=0-3", "liveaff=0-1")
+    _ok, _w, violab = analyze_probe(golden_registry(), "P1", parse_probe(broken_raw), False)
+    expect("绑核漂移被检出", any("[B4]" in x for x in violab))
+    return checks, errors
+
+
+def main():
+    global COLOR
+    ap = argparse.ArgumentParser(description="架构图谱一致性校验（只读）")
+    ap.add_argument("--phase", default=None, choices=["P1", "P2", "P3"])
+    ap.add_argument("--host", default="newphy")
+    ap.add_argument("--include-reserved", action="store_true")
+    ap.add_argument("--static-only", action="store_true",
+                    help="只做 registry 内部一致性校验，不连服务器")
+    ap.add_argument("--registry", default=None)
+    ap.add_argument("--config", default=None)
+    ap.add_argument("--json", action="store_true")
+    ap.add_argument("--no-color", action="store_true")
+    ap.add_argument("--selftest", action="store_true")
+    args = ap.parse_args()
+    COLOR = not args.no_color and hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
+
+    if args.selftest:
+        checks, errors = selftest()
+        if errors:
+            print("selftest FAIL (%d/%d): %s" % (len(errors), checks, "; ".join(errors)))
+            return 3
+        print("selftest PASS (%d checks)" % checks)
+        return 0
+
+    reg_path = args.registry or REGISTRY
+    if not os.path.isfile(reg_path):
+        print("registry 不存在: %s" % reg_path, file=sys.stderr)
+        return 2
+    try:
+        reg = load_json(reg_path)
+    except (ValueError, OSError) as exc:
+        print("registry 读取失败: %s" % exc, file=sys.stderr)
+        return 2
+    phase = args.phase or ((reg.get("meta") or {}).get("phase_current"))
+    if phase not in ("P1", "P2", "P3"):
+        print("无法确定 phase（meta.phase_current 缺失，请用 --phase）", file=sys.stderr)
+        return 2
+
+    ok, warn, viol = analyze_static(reg, phase)
+    skipped = []
+    if not args.static_only:
+        cfg_path = args.config or CONFIG
+        try:
+            cfg = load_json(cfg_path)
+        except (ValueError, OSError) as exc:
+            print("panel_config 读取失败: %s" % exc, file=sys.stderr)
+            return 2
+        servers = cfg.get("servers") or {}
+        if args.host not in servers:
+            print("未知 host key: %s（可选 %s）" % (args.host, sorted(servers)), file=sys.stderr)
+            return 2
+        script, skipped = build_probe_script(reg, phase, args.include_reserved)
+        try:
+            cli = connect(args.host, servers[args.host])
+        except Exception as exc:  # noqa: BLE001
+            print("[FAIL] 无法连接 %s: %r" % (args.host, exc))
+            print_results(ok, warn, viol, phase)
+            return 1
+        try:
+            raw = run_probe(cli, script)
+        finally:
+            try:
+                cli.close()
+            except Exception:  # noqa: BLE001
+                pass
+        pok, pwarn, pviol = analyze_probe(reg, phase, parse_probe(raw),
+                                          args.include_reserved)
+        ok.extend(pok)
+        warn.extend(pwarn)
+        viol.extend(pviol)
+    for sid in skipped:
+        viol.append("[S7] %s 因不安全路径未纳入实探" % sid)
+
+    if args.json:
+        print(json.dumps({
+            "tool": "verify-architecture.py", "phase": phase,
+            "host": None if args.static_only else args.host,
+            "static_only": args.static_only, "ok": ok, "warn": warn,
+            "violations": viol,
+            "counts": {"pass": len(ok), "warn": len(warn),
+                       "violation": len(viol)},
+        }, ensure_ascii=False, indent=2))
+    else:
+        print("%s=== verify-architecture ★ 只读 ===%s"
+              % (paint("", "head"), paint("", "head")))
+        print("registry: %s" % os.path.basename(reg_path))
+        print("target  : %s (phase=%s, static_only=%s, include_reserved=%s)"
+              % ("offline" if args.static_only else args.host,
+                 phase, args.static_only, args.include_reserved))
+        print_results(ok, warn, viol, phase)
+    if viol:
+        if not args.json:
+            print(paint("结论: 存在 VIOLATION，按规则0.22 须先修正再继续。", "bad"))
+        return 1
+    if not args.json:
+        print(paint("结论: 无 VIOLATION。", "ok"))
+    return 0
+
+
+if __name__ == "__main__":
+    if hasattr(sys.stdout, "reconfigure"):
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    sys.exit(main())
--- a/world-inventory-guard.sh
+++ b/world-inventory-guard.sh
@@ -1,4 +1,274 @@
 #!/usr/bin/env bash
-# TODO: implement world-inventory-guard.sh
-echo TODO
-exit 2
+# world-inventory-guard.sh —— 世界数据清点与删除检测（只读 + 只写自己的状态/日志）
+#
+# 目的：误删可能拦不住（任何进程、任何方式的 rm），但**必须立刻知道**。
+#       本脚本定期清点关键资产，与上一次对比，发现断崖式变化就报 ALERT。
+#
+# 清点对象（全是不可再生的东西）：
+#   世界区域文件数 world/**/*.mca、世界总大小、玩家资料文件数、玩家资料体积、
+#   关键文件 level.dat、插件 jar 数、远端最新世界备份的时间与大小。
+#
+# 设计要点（每条对应一个已识别的风险）：
+#   1. 除自己的状态/日志外全程只读：不动游戏文件、不重启、不 reload。
+#   2. flock -n 防重叠：上一轮没跑完就跳过本轮，避免 cron 任务堆积。
+#      （系统无 flock 时降级为不加锁，并在日志里留痕。）
+#   3. timeout 包住网络调用：rclone 卡住不会拖死本轮。
+#   4. nice 19 + ionice idle：世界涨到 TB 级时也只吃空闲 CPU/IO。
+#   5. rclone 失败 ≠ 备份过期：区分「列表失败（网络抖动）」与「真的太久没备份」，
+#      前者不报警只记录，避免一次抖动触发每 15 分钟一次的误报刷屏。
+#   6. ALERT 去重：同一原因集在 ALERT_MIN_INTERVAL_S 内只写一次，
+#      避免持续异常把日志刷爆（监控自己刷爆日志本身就是事故）。
+#   7. 状态文件原子写：先写 .tmp 再 mv，避免中断留下半个基线导致下轮误判。
+#   8. 路径不存在 = 报警：绝不静默计 0，否则「目录没了」与「文件真没了」不可区分。
+#
+# 用法：
+#   world-inventory-guard.sh --dry-run    # 只计算与打印，不写任何文件
+#   world-inventory-guard.sh --baseline   # 建立基线，不报警（首次部署）
+#   world-inventory-guard.sh --baseline --force  # 关键路径缺失也强制建基线
+#   world-inventory-guard.sh              # 正常清点（cron 用）
+#
+# 可用环境变量覆盖（便于离线自测）：
+#   MC_DIR STATE_DIR RCLONE_REMOTE BACKUP_MAX_AGE_H ALERT_MIN_INTERVAL_S
+#
+# 部署（需批次 + 写锁 + 服主验收）：
+#   install -m 755 world-inventory-guard.sh /opt/world-inventory-guard.sh
+#   /opt/world-inventory-guard.sh --baseline
+#   ( crontab -l; echo "*/15 * * * * /opt/world-inventory-guard.sh" ) | crontab -
+# 回滚：
+#   crontab -l | grep -v world-inventory-guard | crontab -
+#   rm -f /opt/world-inventory-guard.sh
+
+set -u
+export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
+export LC_ALL=C
+
+MC_DIR="${MC_DIR:-/data/mcserver}"
+STATE_DIR="${STATE_DIR:-/data/world-backups}"
+STATE="${STATE_DIR}/inventory.state"
+LOG="${STATE_DIR}/inventory.log"
+ALERT="${STATE_DIR}/ALERT.log"
+ALERT_STAMP="${STATE_DIR}/ALERT.stamp"
+LOCK="${STATE_DIR}/inventory.lock"
+RCLONE_REMOTE="${RCLONE_REMOTE-ros:0819}"
+BACKUP_MAX_AGE_H="${BACKUP_MAX_AGE_H:-30}"
+ALERT_MIN_INTERVAL_S="${ALERT_MIN_INTERVAL_S:-3600}"
+BACKUP_RE="${BACKUP_RE:-worlds_[0-9]{8}_[0-9]{6}\.tar\.gz$}"
+BACKUP_CMD_TIMEOUT="${BACKUP_CMD_TIMEOUT:-30}"
+
+MODE="run"
+FORCE=0
+while [ $# -gt 0 ]; do
+    case "$1" in
+        --dry-run)  MODE="dry" ;;
+        --baseline) MODE="baseline" ;;
+        --force)    FORCE=1 ;;
+        -h|--help)
+            sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'
+            exit 0 ;;
+        *)
+            echo "用法: $0 [--dry-run|--baseline [--force]]" >&2
+            exit 3 ;;
+    esac
+    shift
+done
+
+have() { command -v "$1" >/dev/null 2>&1; }
+
+# ---------- 0. 防重叠（dry-run 不加锁，避免干扰生产轮次）----------
+if [ "${MODE}" != "dry" ]; then
+    if ! mkdir -p "${STATE_DIR}" 2>/dev/null; then
+        echo "[FATAL] 无法创建状态目录: ${STATE_DIR}" >&2
+        exit 3
+    fi
+    if have flock; then
+        exec 9>"${LOCK}"
+        if ! flock -n 9; then
+            exit 0          # 上一轮还在跑，静默跳过
+        fi
+    else
+        echo "WARN flock 不可用，本轮不加锁" >> "${LOG}" 2>/dev/null || true
+    fi
+fi
+
+ts=$(date '+%Y-%m-%dT%H:%M:%S')
+
+# ---------- 1. 清点（全部只读；nice/ionice 压到最低优先级）----------
+run_low() {
+    if have nice; then
+        if have ionice; then
+            nice -n 19 ionice -c3 "$@" 2>/dev/null
+        else
+            nice -n 19 "$@" 2>/dev/null
+        fi
+    elif have ionice; then
+        ionice -c3 "$@" 2>/dev/null
+    else
+        "$@" 2>/dev/null
+    fi
+}
+
+count_files() { run_low "$@" | wc -l | tr -d ' '; }
+dir_kb() { run_low du -sk "$1" | awk 'NR==1{print $1}'; }
+
+WORLD_DIR="${MC_DIR}/world"
+# 本机真实布局是 world/players/；原版布局 world/playerdata/ 作为兼容回退。
+if [ -d "${WORLD_DIR}/players" ]; then
+    PLAYERS_DIR="${WORLD_DIR}/players"
+elif [ -d "${WORLD_DIR}/playerdata" ]; then
+    PLAYERS_DIR="${WORLD_DIR}/playerdata"
+else
+    PLAYERS_DIR="${WORLD_DIR}/players"
+fi
+STATS_DIR="${PLAYERS_DIR}/stats"
+ADV_DIR="${PLAYERS_DIR}/advancements"
+[ -d "${STATS_DIR}" ] || STATS_DIR="${WORLD_DIR}/stats"
+[ -d "${ADV_DIR}" ] || ADV_DIR="${WORLD_DIR}/advancements"
+PLUGINS_DIR="${MC_DIR}/plugins"
+
+missing_paths=""
+for p in "${WORLD_DIR}" "${WORLD_DIR}/level.dat" "${PLAYERS_DIR}" "${PLUGINS_DIR}"; do
+    [ -e "${p}" ] || missing_paths="${missing_paths}${p} "
+done
+
+mca=0; world_kb=0; pd=0; st=0; adv=0; players_kb=0; jars=0; lvl=0
+[ -d "${WORLD_DIR}" ] && mca=$(count_files find "${WORLD_DIR}" -type f -name '*.mca')
+[ -d "${WORLD_DIR}" ] && world_kb=$(dir_kb "${WORLD_DIR}")
+[ -d "${PLAYERS_DIR}" ] && pd=$(count_files find "${PLAYERS_DIR}" -type f)
+[ -d "${PLAYERS_DIR}" ] && players_kb=$(dir_kb "${PLAYERS_DIR}")
+[ -d "${STATS_DIR}" ] && st=$(count_files find "${STATS_DIR}" -type f -name '*.json')
+[ -d "${ADV_DIR}" ] && adv=$(count_files find "${ADV_DIR}" -type f -name '*.json')
+[ -d "${PLUGINS_DIR}" ] && jars=$(count_files find "${PLUGINS_DIR}" -maxdepth 1 -type f -name '*.jar')
+[ -f "${WORLD_DIR}/level.dat" ] && lvl=1
+for n in mca world_kb pd st adv players_kb jars; do
+    eval "v=\${$n}"
+    case "$v" in ''|*[!0-9]*) eval "$n=0" ;; esac
+done
+
+# ---------- 2. 远端备份：区分「失败」与「过期」 ----------
+newest="NONE"; age_h=-1; rclone_ok=0
+if [ -n "${RCLONE_REMOTE}" ] && have rclone; then
+    if have timeout; then
+        rclone_out=$(timeout "${BACKUP_CMD_TIMEOUT}" rclone lsl "${RCLONE_REMOTE}" 2>/dev/null)
+        rclone_rc=$?
+    else
+        rclone_out=$(rclone lsl "${RCLONE_REMOTE}" 2>/dev/null)
+        rclone_rc=$?
+    fi
+    if [ "${rclone_rc}" -eq 0 ]; then
+        rclone_ok=1
+        newest_line=$(printf '%s\n' "${rclone_out}" \
+            | grep -E "${BACKUP_RE}" | sort -k4 | tail -1)
+        if [ -n "${newest_line}" ]; then
+            newest=$(printf '%s\n' "${newest_line}" | awk '{print $4}')
+            newest_bytes=$(printf '%s\n' "${newest_line}" | awk '{print $1}')
+            dt=$(printf '%s\n' "${newest_line}" | awk '{print $2" "$3}' | cut -d. -f1)
+            bts=$(date -d "${dt}" +%s 2>/dev/null \
+                || date -j -f "%Y-%m-%d %H:%M:%S" "${dt}" +%s 2>/dev/null \
+                || echo "")
+            if [ -n "${bts}" ]; then
+                age_h=$(( ( $(date +%s) - bts ) / 3600 ))
+            fi
+        else
+            rclone_ok=2      # 列表成功但没有任何 world 备份 —— 严重
+        fi
+    fi
+fi
+
+line="${ts},mca=${mca},world_kb=${world_kb},playerdata=${pd},players_kb=${players_kb},stats=${st},advancements=${adv},jars=${jars},level_dat=${lvl},rclone_ok=${rclone_ok},backup=${newest},backup_age_h=${age_h}"
+
+# ---------- 3. 与上一轮基线比对 ----------
+reasons=""
+prev_exists=0
+if [ -f "${STATE}" ]; then
+    prev_exists=1
+    prev=$(cat "${STATE}")
+    getn() {
+        printf '%s\n' "${prev}" | awk -F, -v k="$1" '{
+            for (i = 1; i <= NF; i++) { split($i, a, "="); if (a[1] == k) { print a[2]; exit } }
+        }'
+    }
+    check_drop() {   # $1=键 $2=当前 $3=阈值百分比 $4=中文名
+        old=$(getn "$1")
+        case "${old}" in ''|*[!0-9]*) return 0 ;; esac
+        if [ "${old}" -gt 0 ] && [ "$2" -lt "${old}" ]; then
+            drop=$(( (old - $2) * 100 / old ))
+            [ "${drop}" -ge "$3" ] && \
+                reasons="${reasons}$4 从 ${old} 降到 $2 (下降 ${drop}%); "
+        fi
+    }
+    check_drop mca "${mca}" 2 "区域文件数"
+    check_drop playerdata "${pd}" 5 "玩家数据文件"
+    check_drop jars "${jars}" 2 "插件 jar"
+    check_drop world_kb "${world_kb}" 5 "世界体积KB"
+    check_drop players_kb "${players_kb}" 10 "玩家资料体积KB"
+    [ "${lvl}" -eq 0 ] && reasons="${reasons}level.dat 不见了; "
+    [ -n "${missing_paths}" ] && reasons="${reasons}关键路径不存在: ${missing_paths}; "
+    if [ "${rclone_ok}" -eq 1 ] && [ "${age_h}" -ge 0 ] \
+        && [ "${age_h}" -gt "${BACKUP_MAX_AGE_H}" ]; then
+        reasons="${reasons}最新世界备份距今 ${age_h} 小时 (>${BACKUP_MAX_AGE_H}h); "
+    fi
+    [ "${rclone_ok}" -eq 2 ] && reasons="${reasons}远端没有任何 world 备份; "
+fi
+
+warn=""
+[ "${rclone_ok}" -eq 0 ] && warn="rclone 列表失败/超时/未配置（本条不报警，仅记录）"
+
+# ---------- 4. 输出与落盘 ----------
+if [ "${MODE}" = "dry" ]; then
+    echo "=== DRY-RUN（不写任何文件）==="
+    echo "CSV: ${line}"
+    echo "关键路径缺失: ${missing_paths:-（无）}"
+    echo "ALERT 原因: ${reasons:-（无）}"
+    echo "基线文件存在: $([ -f "${STATE}" ] && echo 是 || echo 否)"
+    echo "远端备份: ${newest}（age_h=${age_h}, rclone_ok=${rclone_ok}, bytes=${newest_bytes:-0}）"
+    [ -n "${warn}" ] && echo "提示: ${warn}"
+    exit 0
+fi
+
+printf '%s\n' "${line}" >> "${LOG}"
+
+if [ "${MODE}" = "baseline" ]; then
+    if [ -n "${missing_paths}" ] && [ "${FORCE}" -ne 1 ]; then
+        echo "[REFUSE] 关键路径不存在，拒绝把 0 写成基线：${missing_paths}" >&2
+        echo "         确认无误后可加 --force；否则先修路径再建基线。" >&2
+        exit 3
+    fi
+    printf '%s\n' "${line}" > "${STATE}.tmp" && mv -f "${STATE}.tmp" "${STATE}"
+    [ -n "${missing_paths}" ] && \
+        echo "[WARN] --force 建基线，缺失路径已写入基线：${missing_paths}" >&2
+    echo "[${ts}] 已建立基线（不报警）"
+    exit 0
+fi
+
+printf '%s\n' "${line}" > "${STATE}.tmp" && mv -f "${STATE}.tmp" "${STATE}"
+[ -n "${warn}" ] && printf '[%s] WARN %s\n' "${ts}" "${warn}" >> "${LOG}"
+[ -n "${warn}" ] && have logger && logger -t world-guard "WARN ${warn}" 2>/dev/null || true
+
+if [ "${prev_exists}" -eq 0 ] && [ -z "${reasons}" ]; then
+    printf '[%s] NOTE 首次运行无基线；建议执行 --baseline\n' "${ts}" >> "${LOG}"
+    exit 0
+fi
+
+if [ -n "${reasons}" ]; then
+    now_epoch=$(date +%s)
+    digest=$(printf '%s' "${reasons}" | cksum | awk '{print $1}')
+    last_epoch=0
+    if [ -f "${ALERT_STAMP}" ]; then
+        IFS='|' read -r last_epoch _last_hash < "${ALERT_STAMP}" || true
+    fi
+    case "${last_epoch}" in ''|*[!0-9]*) last_epoch=0 ;; esac
+    if [ $(( now_epoch - last_epoch )) -ge "${ALERT_MIN_INTERVAL_S}" ]; then
+        msg="[${ts}] ALERT world-guard: ${reasons} | 当前: ${line}"
+        printf '%s\n' "${msg}" >> "${ALERT}"
+        printf '%s|%s\n' "${now_epoch}" "${digest}" > "${ALERT_STAMP}.tmp" \
+            && mv -f "${ALERT_STAMP}.tmp" "${ALERT_STAMP}"
+        have logger && logger -t world-guard "${msg}" 2>/dev/null || true
+        echo "${msg}"
+    else
+        printf '[%s] ALERT suppressed (%.0fs<interval, digest=%s): %s\n' \
+            "${ts}" "$(( now_epoch - last_epoch ))" "${digest}" "${reasons}" >> "${LOG}"
+    fi
+    exit 2
+fi
+
+exit 0
````

### report.md

````markdown
# 候选验证摘要

## 自动检查

## 2. 根因

task 全量脚本按 task.md 实现

## 4.1 API 影响

- `secret-scan.py`：删除=无；签名变更=无；新增=['is_exempt', 'is_placeholder', 'iter_files', 'main', 'read_text', 'rel_path', 'render_human', 'run_scan', 'scan_file', 'selftest']
- `ttc-consistency.py`：删除=无；签名变更=无；新增=['analyze_local', 'analyze_prod', 'blank_snapshot', 'build_probe_script', 'check_panel', 'collect_local', 'collect_panel', 'collect_prod', 'enclosing_method', 'fixture_snapshot', 'issue', 'iter_java', 'main', 'parse_commands_json', 'parse_get_id', 'parse_java_commands', 'parse_log', 'parse_modules_section', 'parse_plugin_yml', 'parse_pom_version', 'parse_probe_output', 'parse_registrations', 'parse_router', 'prod_declared', 'read_text', 'registered_classes', 'selftest', 'toggle_ids']
- `verify-architecture.py`：删除=无；签名变更=无；新增=['analyze_probe', 'analyze_static', 'broken_registry', 'build_probe_script', 'connect', 'content', 'expand_cpus', 'golden_registry', 'hardware_model', 'listen_ports', 'load_json', 'main', 'paint', 'parse_gb', 'parse_probe', 'phase_res', 'print_results', 'run_probe', 'safe_token', 'selftest']
- `world-inventory-guard.sh`：删除=无；签名变更=无；新增=无

## 5. 验证（正确性阶梯）

| 级别 | 检查 | 结果 | 读数 |
|---|---|---|---|
| L1 | 目标测试 rc=0 | PASS | rc=0 elapsed=0.7s |
| L1 | 测试文件未被修改 | PASS | bad=[] |
| L6 | 无未说明的新增文件 | PASS | new=[] allowed=[] |
| L6 | 无删除文件 | PASS | deleted=[] |
| L0 | 源码有改动 | PASS | files=5 +2261/-21 |
| L6 | 改动范围可解释 | PASS | extra=[] |
| L3 | 基线为红（测试是有效 oracle） | PASS | init_rc=1 |
| L2 | 受影响测试 rc=0 | N-A | 与目标测试同命令，已由 L1 覆盖 |
| L4 | 规格测试 rc=0 | N-A | 未提供 --spec-cmd |
| L5 | 对抗验证 rc=0 | N-A | 未提供 --adversary-cmd |
| L7 | 独立签收 accept | N-A | 未提供 --signoff-file |
| L6 | 公开 API 未破坏 | PASS | breaking=[] |
| L6 | 跨文件引用完整 | PASS | broken=[] |
| L6 | 回滚自包含 | PASS | reverse_lines=2311 |

- 实际运行：10 项；未运行：4 项；失败：0 项。

**未验证项（N-A，不代表通过）**

- L2 受影响测试 rc=0：与目标测试同命令，已由 L1 覆盖
- L4 规格测试 rc=0：未提供 --spec-cmd
- L5 对抗验证 rc=0：未提供 --adversary-cmd
- L7 独立签收 accept：未提供 --signoff-file

目标测试输出尾部：

```text
[PASS] secret-scan.py lines=278 min=60
  [PASS] ttc-consistency.py lines=942 min=340
  [PASS] verify-architecture.py lines=600 min=175
  [PASS] world-inventory-guard.sh lines=252 min=90
  [PASS] compileall
  [PASS] shell present: world-inventory-guard.sh（不做 bash -n；Git Bash 子进程在 Windows 下误报）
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
@@ -1,8 +1,13 @@
 {
   "group": "task",
   "workspace": "workspace",
+  "failed": 4,
+  "fails": [
+    "secret-scan.py",
+    "ttc-consistency.py",
+    "verify-architecture.py",
+    "world-inventory-guard.sh"
+  ],
+  "solved": false,
+  "defects": 4
-  "failed": 0,
-  "fails": [],
-  "solved": true,
-  "defects": 0
 }
--- b/secret-scan.py
+++ a/secret-scan.py
@@ -1,312 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement secret-scan.py."""
-"""secret-scan.py —— 仓库明文凭据扫描闸（只读 / 零回显）
-
-背景：一次探针脚本的 shell 管道拼接写错，脱敏 sed 只作用到最后一个文件参数，
-使 rcon.password / Velocity forwarding.secret / management-server-secret 明文
-落进了本地 dump，人工发现太晚。按「每次事故产出一道机器门」补此闸。
-
-设计约束
-  * 只读：不修改、不删除任何文件，只报「文件 + 规则 + 命中次数」。
-  * 零回显：绝不打印命中内容本身，否则扫描器会成为新的泄露面。
-  * 凭据唯一存放处 panel_config.json 及镜像按定义豁免（已由 .gitignore 排除）。
-  * 私钥文件按提示级上报（它仍是明文，只是路径可预期）。
-
-用法
-  python secret-scan.py                    # 扫脚本所在目录（跳过 .git 等）
-  python secret-scan.py PATH [PATH ...]    # 只扫指定文件或目录
-  python secret-scan.py --json             # 机读输出
-  python secret-scan.py --list-rules       # 只列规则名
-  python secret-scan.py --selftest         # 规则自测（不打印任何样例值）
-
-退出码
-  0 = CLEAN   1 = 有发现（须处置）   2 = 参数/路径错误   3 = 自测失败
-"""
-import argparse
-import io
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-import tempfile
-
-ROOT = os.path.dirname(os.path.abspath(__file__))
-
-SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".idea",
-             ".vscode", ".mypy_cache", ".pytest_cache", "dist", "build"}
-EXEMPT_NAMES = {"panel_config.json", "ssh_known_hosts_snapshot"}
-MAX_SIZE = 4 * 1024 * 1024
-SOFT_ALLOW = {os.path.basename(os.path.abspath(__file__))}
-
-# (规则 id, 说明, 级别, 编译后正则, 取值分组, 是否做占位符过滤)
-RULES = [
-    ("private-key", "PEM 私钥材料", "高",
-     re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"), (), False),
-    ("aws-ak", "云厂商 AccessKeyId 形态", "高",
-     re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA|LTAI)[A-Z0-9]{12,20}(?![A-Z0-9])"), (), False),
-    ("github-token", "GitHub 令牌形态", "高",
-     re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), (), False),
-    ("slack-token", "Slack 令牌形态", "高",
-     re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), (), False),
-    ("google-api-key", "Google API Key 形态", "高",
-     re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), (), False),
-    ("jwt", "JWT 三段式令牌", "中",
-     re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), (), False),
-    ("url-credential", "URL 内嵌凭据", "高",
-     re.compile(r"\b[a-z][a-z0-9+.-]{1,15}://[^\s/@:'\"]{2,}:[^\s/@'\"]{6,}@", re.I), (), False),
-    ("rcon-password", "rcon.password 明文", "高",
-     re.compile(r"(?im)^[ \t]*rcon\.password[ \t]*[:=][ \t]*(?!<|\*|REDACT|\$)[^\s#]{6,}"), (), False),
-    ("forwarding-secret", "转发 secret 48 位十六进制明文", "高",
-     re.compile(r"(?i)\bsecret\b\s*[:=]\s*['\"]?([0-9a-f]{48})(?![0-9a-f])"), (1,), False),
-    ("mgmt-secret", "management-server-secret 明文", "高",
-     re.compile(r"(?im)^[ \t]*management-server-secret[ \t]*[:=][ \t]*(?!<)[^\s#]{8,}"), (), False),
-    ("json-secret", "JSON 里的长口令字段", "高",
-     re.compile(r'"(?:password|passwd|pwd|secret|token|api[_-]?key)"\s*:\s*"([^"\\\n]{9,})"', re.I),
-     (1,), True),
-    ("assignment", "配置式口令/令牌赋值", "中",
-     re.compile(r"""(?im)^[ \t]*(?:rcon[._-]?password|password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key)[ \t]*[:=][ \t]*(?:"([^"\n]{8,})"|'([^'\n]{8,})'|([^\s#'"<>${}]{8,}))"""),
-     (1, 2, 3), True),
-]
-
-PLACEHOLDER_RE = re.compile(
-    r"^(?:<.*>?|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|\*+|[xX]{4,}|REDACT\w*|"
-    r"CHANGE[_-]?ME|EXAMPLE\w*|PLACEHOLDER|DUMMY|FAKE|SAMPLE|NONE|NULL|TODO)$",
-    re.I)
-CODE_PREFIXES = ("os.", "sys.", "self.", "config.", "settings.", "env",
-                 "getenv", "process.", "params.", "args.", "request.")
-CODE_SUFFIXES = ("(", "[", ".get", ".value")
-
-
-def is_placeholder(value):
-    """占位符/代码引用不算凭据；服务端确实可能用短口令，故长度阈值留给正则。"""
-    v = (value or "").strip()
-    if not v:
-        return True
-    if PLACEHOLDER_RE.match(v):
-        return True
-    low = v.lower()
-    if low.startswith(CODE_PREFIXES) or low.endswith(CODE_SUFFIXES):
-        return True
-    if v in ("null", "None", "true", "false", "undefined"):
-        return True
-    return False
-
-
-def _hit_count(rule, text):
-    """返回该规则的非占位符命中次数；绝不保留命中文本。"""
-    _rid, _label, _sev, pat, groups, use_filter = rule
-    n = 0
-    for m in pat.finditer(text):
-        if not use_filter:
-            n += 1
-            continue
-        values = [m.group(g) for g in groups if g <= (m.lastindex or 0) and m.group(g)]
-        if any(not is_placeholder(v) for v in values):
-            n += 1
-    return n
-
-
-def iter_files(targets):
-    """确定性地遍历文件；跳过版本库/依赖/符号链接，避免扫到仓库外。"""
-    for target in targets:
-        if os.path.isfile(target):
-            if not os.path.islink(target):
-                yield target
-            continue
-        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
-            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
-            for fn in sorted(filenames):
-                p = os.path.join(dirpath, fn)
-                if not os.path.islink(p):
-                    yield p
-
-
-def rel_path(path):
-    try:
-        return os.path.relpath(path, ROOT).replace("\\", "/")
-    except ValueError:
-        return path.replace("\\", "/")
-
-
-def is_exempt(path):
-    base = os.path.basename(path)
-    if base in EXEMPT_NAMES or base in SOFT_ALLOW:
-        return True
-    rel = "/" + rel_path(path).lstrip("/")
-    return "/_panel_mirror/" in rel
-
-
-def read_text(path):
-    """按需读文本；二进制/超大/不可读返回 None。"""
-    try:
-        if os.path.getsize(path) > MAX_SIZE:
-            return None
-        with io.open(path, "rb") as fh:
-            head = fh.read(8192)
-            if b"\x00" in head:
-                return None
-            fh.seek(0)
-            data = fh.read()
-    except (IOError, OSError):
-        return None
-    return data.decode("utf-8", "replace")
-
-
-def scan_file(path):
-    """返回 [(规则 id, 说明, 级别, 次数)]；不返回命中内容。"""
-    if is_exempt(path):
-        return []
-    text = read_text(path)
-    if text is None:
-        return []
-    hits = []
-    for rule in RULES:
-        n = _hit_count(rule, text)
-        if n:
-            hits.append((rule[0], rule[1], rule[2], n))
-    return hits
-
-
-def render_human(root, scanned, findings):
-    lines = ["secret-scan · 只读 / 零回显", "扫描根: %s" % root,
-             "规则数: %d（命中内容一律不回显）" % len(RULES)]
-    if not findings:
-        lines.append("结果: CLEAN —— 未发现明文凭据（已扫描 %d 个文件）" % scanned)
-        return "\n".join(lines)
-    total = sum(item[3] for _p, hits in findings for item in hits)
-    lines.append("结果: FINDINGS —— %d 个文件 / 共 %d 处" % (len(findings), total))
-    for rel, hits in findings:
-        desc = " | ".join("%s(%s)×%d" % (rid, sev, n) for rid, _lbl, sev, n in hits)
-        lines.append("  %-58s %s" % (rel, desc))
-    lines.append("处置: 就地脱敏并轮换凭据；禁止把明文转录到任何文档/公告/对话。")
-    return "\n".join(lines)
-
-
-def run_scan(paths):
-    files = list(iter_files(paths))
-    findings, scanned = [], 0
-    for path in files:
-        if is_exempt(path):
-            continue
-        hits = scan_file(path)
-        scanned += 1
-        if hits:
-            findings.append((rel_path(path), hits))
-    findings.sort(key=lambda x: x[0])
-    return scanned, findings
-
-
-def selftest():
-    """规则自测：每规则命中运行时构造的样例；占位符/代码引用零命中；
-    报告渲染绝不包含样例值。"""
-    checks = 0
-    secret = "s3cr3t" + "V" * 12
-    canaries = [
-        ("private-key", "-----BEGIN " + "OPENSSH" + " PRIVATE KEY-----"),
-        ("aws-ak", "AKIA" + "Z" * 16),
-        ("github-token", "ghp" + "_" + "a" * 24),
-        ("slack-token", "xox" + "b" + "-" + "1" * 12),
-        ("google-api-key", "AIza" + "b" * 35),
-        ("jwt", "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12),
-        ("url-credential", "https://" + "user" + ":" + "p" * 10 + "@example.invalid"),
-        ("rcon-password", "rcon.password = " + secret),
-        ("forwarding-secret", "forwarding.secret: " + "0" * 48),
-        ("mgmt-secret", "management-server-secret = " + secret),
-        ("json-secret", '"password": "' + secret + '"'),
-        ("assignment", "token = " + secret),
-    ]
-    rules = {r[0]: r for r in RULES}
-    for rid, text in canaries:
-        ok = _hit_count(rules[rid], text) >= 1
-        print("  [%s] canary %s" % ("PASS" if ok else "FAIL", rid))
-        checks += 1
-        if not ok:
-            return checks, ["规则未命中样例: %s" % rid]
-    benign = [
-        "# password: <your-password-here>",
-        "token: ${APP_TOKEN}",
-        "api_key = os.environ[\"APP_KEY\"]",
-        "password = os.environ.get(\"APP_PASSWORD\")",
-        'password: "***"',
-        "token: xxxxxxxx",
-        "secret: changeme",
-        "说明：password 字段仅用于占位",
-        "management-server-secret: <redacted>",
-    ]
-    for line in benign:
-        n = sum(_hit_count(r, line) for r in RULES)
-        ok = n == 0
-        print("  [%s] benign %r" % ("PASS" if ok else "FAIL", line[:32]))
-        checks += 1
-        if not ok:
-            return checks, ["良性文本误报: %r" % line[:32]]
-    tmp = tempfile.mkdtemp(prefix="secret-scan-selftest-")
-    try:
-        leak = os.path.join(tmp, "leak.txt")
-        with io.open(leak, "w", encoding="utf-8") as fh:
-            fh.write("rcon.password = " + secret + "\n")
-        hits = scan_file(leak)
-        checks += 1
-        if not hits:
-            return checks, ["临时样本未被扫描到"]
-        report = render_human("selftest", 1, [(rel_path(leak), hits)])
-        ok = secret not in report and "rcon-password" in report
-        print("  [%s] 零回显（报告不含样例值）" % ("PASS" if ok else "FAIL"))
-        checks += 1
-        if not ok:
-            return checks, ["报告泄露了样例值"]
-    finally:
-        try:
-            os.remove(os.path.join(tmp, "leak.txt"))
-            os.rmdir(tmp)
-        except OSError:
-            pass
-    return checks, []
-
-
-def main(argv):
-    ap = argparse.ArgumentParser(description="仓库明文凭据扫描（只读、零回显）")
-    ap.add_argument("paths", nargs="*", help="待扫文件/目录（默认脚本所在目录）")
-    ap.add_argument("--json", action="store_true", help="机读输出")
-    ap.add_argument("--list-rules", action="store_true", help="只列规则")
-    ap.add_argument("--selftest", action="store_true", help="运行规则自测")
-    a = ap.parse_args(argv)
-
-    if a.selftest:
-        checks, errs = selftest()
-        if errs:
-            print("selftest FAIL: %s" % "; ".join(errs))
-            return 3
-        print("selftest PASS (%d checks)" % checks)
-        return 0
-    if a.list_rules:
-        for rid, label, sev, *_ in RULES:
-            print("%-16s %-4s %s" % (rid, sev, label))
-        return 0
-
-    targets = []
-    for t in (a.paths or [ROOT]):
-        p = t if os.path.isabs(t) else os.path.join(ROOT, t)
-        if not os.path.exists(p):
-            sys.stderr.write("路径不存在: %s\n" % t)
-            return 2
-        targets.append(p)
-    scanned, findings = run_scan(targets)
-    if a.json:
-        payload = {
-            "tool": "secret-scan.py", "root": ROOT, "scanned": scanned,
-            "rule_count": len(RULES), "clean": not findings,
-            "findings": [{"path": rel, "rules": [
-                {"id": rid, "label": label, "severity": sev, "count": n}
-                for rid, label, sev, n in hits]} for rel, hits in findings],
-        }
-        print(json.dumps(payload, ensure_ascii=False, indent=2))
-    else:
-        print(render_human(ROOT, scanned, findings))
-    return 0 if not findings else 1
-
-
-if __name__ == "__main__":
-    if hasattr(sys.stdout, "reconfigure"):
-        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
-    raise SystemExit(main(sys.argv[1:]))
--- b/ttc-consistency.py
+++ a/ttc-consistency.py
@@ -1,1019 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement ttc-consistency.py."""
-"""ttc-consistency.py —— TTC 声明面一致性机器门（只读）
-
-职责：把「加一个模块要同步 6~7 处」变成机器可判定的等值检查，并把结论落成
-      `_issue_inbox/ttc-consistency.json`，供面板「待处理问题」菜单读取。
-
-⚠️ 只读承诺：本地只读源码/配置；生产侧只跑 cat/grep/ls/unzip -p 与
-   systemctl/日志读取。不写生产、不改配置、不执行任何变更命令。
-
-检查项（任一 严重/中 ⇒ 退出码 1）
-  C0  字面量回流哨兵     源码里 commandToModule.put 应为 0 条（路由由模块自述派生）
-  C1  死路由             模块自述的命令未在声明源里登记
-  C2  孤儿声明           声明了但模块自述与内联处理都不接
-  C3  未注册模块         自述命令指向未 registerAndEnable 的模块
-  C4  版本一致性         pom / 本地 plugin.yml / 生产 jar / jar 文件名
-  C5  模块计数四口径     源码模块类 / 注册点 / jar *Module.class / 运行时 Modules N/N
-  C6  开关覆盖           modules.yml 或 config.yml 模板缺少的模块开关
-  C7  生产启动 WARN      [Router] 未注册 / CircuitBreaker / [Module] FAILED
-  C8  命令重复           同一命令被两个模块同时自述
-  C9  模块 id 重复       两个源码文件声明同一个 getId()
-  C10 命名卫生           命令名含空格或大写（Bukkit 命令名应小写无空格）
-  C11 内联未声明         内联已处理但声明源里没有（玩家侧不可见）
-  C12 声明源损坏         ttc-commands.json 解析失败
-  C15~C19 面板静态副本   仅在生产可达且面板五件可取时对账，取不到即「待验」
-
-用法
-  python ttc-consistency.py --no-prod         # 只查本地源码树（离线）
-  python ttc-consistency.py                    # 本地 + 生产（默认 --target phy）
-  python ttc-consistency.py --json             # 机读输出
-  python ttc-consistency.py --print-probe      # 只打印远端只读探针（不连接）
-  python ttc-consistency.py --selftest         # 离线自测（解析器 + 判定器）
-退出码
-  0 = 无漂移   1 = 有漂移   2 = 本地输入缺失   3 = 生产连接失败   4 = 自测失败
-"""
-import argparse
-import io
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-
-ROOT = os.path.dirname(os.path.abspath(__file__))
-TTC = os.path.join(ROOT, "_ttc_v2")
-SRC = os.path.join(TTC, "src", "main", "java", "com", "taletown", "core")
-RES = os.path.join(TTC, "src", "main", "resources")
-OUT_DIR = os.path.join(ROOT, "_issue_inbox")
-MC = "/data/mcserver"
-PANEL = "/opt/mc-plugin-panel"
-PANEL_FILES = {
-    "schema": PANEL + "/schemas/ttc-schema.js",
-    "paramreg": PANEL + "/param-registry.json",
-    "cmddesc": PANEL + "/data/command-descriptions.json",
-    "serverjs": PANEL + "/server.js",
-    "fashionshop": PANEL + "/modules/fashion-shop.js",
-}
-PROBE_BLOCKS = ("PYYML", "PYYMLRAW", "TTCMDS", "CFGTOP", "JARS")
-SEVERE = ("严重", "中")
-
-
-def issue(cid, sev, summary, cmd, raw, fix):
-    return {"id": cid, "severity": sev, "summary": summary,
-            "evidence_cmd": cmd, "evidence_raw": raw, "suggested_action": fix}
-
-
-def read_text(path):
-    with io.open(path, encoding="utf-8", errors="replace") as fh:
-        return fh.read()
-
-
-def iter_java(directory):
-    """按文件名排序返回 (.java) 路径，跳过 .bak。"""
-    out = []
-    if not os.path.isdir(directory):
-        return out
-    for name in sorted(os.listdir(directory)):
-        if name.endswith(".java") and ".bak" not in name:
-            out.append(os.path.join(directory, name))
-    return out
-
-
-def parse_get_id(text):
-    m = re.search(r'public\s+String\s+getId\s*\(\s*\)\s*\{\s*return\s+"([^"]+)"', text)
-    return m.group(1) if m else None
-
-
-def parse_java_commands(text):
-    """从模块的 commands() 里抠命令名；两种常见写法都支持。"""
-    names = []
-    for blob in re.findall(
-            r'String\[\]\s+commands\s*\(\s*\)\s*\{\s*return\s+new\s+String\[\]\s*\{([^}]*)\}',
-            text, re.S):
-        names.extend(re.findall(r'"([^"]+)"', blob))
-    for blob in re.findall(
-            r'commands\s*\(\s*\)\s*\{[^{}]*?return\s+(?:java\.util\.)?'
-            r'(?:Arrays|List)\.(?:asList|of)\s*\(([^)]*)\)', text, re.S):
-        names.extend(re.findall(r'"([^"]+)"', blob))
-    return [n.strip().lower() for n in names if n.strip()]
-
-
-def parse_registrations(text, loc):
-    hits = []
-    for lineno, line in enumerate(text.splitlines(), 1):
-        if line.strip().startswith("//"):
-            continue
-        for m in re.finditer(
-                r"registerAndEnable\(\s*new\s+(?:[\w.]+\.)?([A-Za-z0-9_]+)\s*\(", line):
-            hits.append((m.group(1), "%s:%d" % (loc, lineno)))
-    return hits
-
-
-def parse_router(text):
-    """返回 (字面量路由 dict, 内联命令 list, 豁免声明 set)。"""
-    literals = {}
-    for m in re.finditer(
-            r'commandToModule\.put\(\s*"([A-Za-z0-9_-]+)"\s*,\s*"([A-Za-z0-9_-]+)"', text):
-        literals[m.group(1).lower()] = m.group(2)
-    inline = []
-    m = re.search(
-        r'INLINE_HANDLED\s*=\s*(?:new\s+[\w.]*LinkedHashSet\s*<>\s*\(\s*[\w.]*'
-        r'Arrays\.asList\s*\(\s*|Set\.of\s*\(\s*|List\.of\s*\(\s*)([^)]*)\)', text)
-    if m:
-        inline = [x.strip().lower() for x in re.findall(r'"([^"]+)"', m.group(1))]
-    if not inline:
-        inline = [x.strip().lower()
-                  for x in re.findall(r'plugin\.getCommand\(\s*"([A-Za-z0-9_-]+)"', text)]
-    exempt = set()
-    em = re.search(r'EXEMPT_DECLARED_ONLY[^=]*=\s*(.{0,1500}?)(?=\n\s{0,4}\S|\Z)',
-                   text, re.S)
-    if em:
-        exempt = set(re.findall(r'"([a-z0-9_]+)"\s*[,)}]', em.group(1)))
-    return literals, sorted(set(inline)), exempt
-
-
-def parse_plugin_yml(text):
-    """不依赖 PyYAML：返回 (commands, permissions, version, tops, has_commands)。"""
-    cmds, perms, tops = set(), set(), []
-    sec, ver, has_commands = None, None, False
-    for raw in text.splitlines():
-        line = raw.rstrip("\n")
-        if not line.strip() or line.lstrip().startswith("#"):
-            continue
-        m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):(.*)$", line)
-        if m:
-            sec = m.group(1)
-            tops.append(sec)
-            if sec == "version":
-                ver = m.group(2).strip().strip("'\"")
-            if sec == "commands":
-                has_commands = True
-            continue
-        k = re.match(r"^\s{2}([^:\s][^:]*):", line)
-        if k and sec in ("commands", "permissions"):
-            (cmds if sec == "commands" else perms).add(k.group(1).strip())
-    return cmds, perms, ver, tops, has_commands
-
-
-def parse_commands_json(text):
-    """ttc-commands.json -> (命令名 list 保留原大小写, 重复名 list)；失败抛 ValueError。"""
-    data = json.loads(text)
-    names = []
-    for entry in data.get("commands", []):
-        if isinstance(entry, dict) and entry.get("name"):
-            names.append(str(entry["name"]).strip())
-    seen, dup = set(), set()
-    for name in names:
-        key = name.lower()
-        if key in seen:
-            dup.add(key)
-        seen.add(key)
-    return names, sorted(dup)
-
-
-def parse_pom_version(text):
-    m = re.search(r"<artifactId>\s*TaleTownCore\s*</artifactId>\s*"
-                  r"<version>\s*([^<\s]+)\s*</version>", text)
-    if not m:
-        m = re.search(r"<version>\s*(\d+\.\d+\.\d+[^<\s]*)\s*</version>", text)
-    return m.group(1) if m else None
-
-
-def parse_modules_section(text):
-    """返回 (`modules:` 段内二级键集合, 是否存在该段)。"""
-    keys, inside = set(), False
-    for line in text.splitlines():
-        if re.match(r"^modules:\s*$", line):
-            inside = True
-            continue
-        if inside:
-            if re.match(r"^[^#\s]", line):
-                break
-            m = re.match(r"^\s{2}([A-Za-z0-9][A-Za-z0-9_-]*):", line)
-            if m:
-                keys.add(m.group(1))
-    return keys, inside
-
-
-def parse_log(text):
-    """取最近一次启动段的读数，避免日志轮转后误判。"""
-    router = cb = mfailed = 0
-    runtime = None
-    for line in text.splitlines():
-        if "Starting minecraft server version" in line:
-            router = cb = mfailed = 0
-        if "[Router]" in line and "路由" in line:
-            router += 1
-        if "CircuitBreaker" in line:
-            cb += 1
-        if "[Module]" in line and re.search(r"(FAILED|DISABLED)", line):
-            mfailed += 1
-        m = re.search(r"Modules:\s*(\d+)\s*/\s*(\d+)", line)
-        if m and "enabled" in line.lower():
-            runtime = (int(m.group(1)), int(m.group(2)))
-    return {"router_warn": router, "circuit_breaker": cb,
-            "module_failed": mfailed, "runtime": runtime}
-
-
-def blank_snapshot(root):
-    return {
-        "root": root, "src": os.path.join(root, "_ttc_v2", "src", "main",
-                                           "java", "com", "taletown", "core"),
-        "res": os.path.join(root, "_ttc_v2", "src", "main", "resources"),
-        "errors": [], "modules": {}, "commands": {}, "duplicate_commands": {},
-        "duplicate_ids": {}, "registrations": [], "router_literals": {},
-        "inline": [], "exempt": set(), "plugin_commands": set(),
-        "plugin_permissions": set(), "plugin_version": None,
-        "plugin_has_commands": False, "commands_json_list": None,
-        "commands_json_duplicates": [], "commands_json_error": None,
-        "toggles": set(), "toggle_source": "none", "pom_version": None,
-    }
-
-
-def collect_local(root):
-    src = os.path.join(root, "_ttc_v2", "src", "main", "java", "com", "taletown", "core")
-    res = os.path.join(root, "_ttc_v2", "src", "main", "resources")
-    snap = blank_snapshot(root)
-    snap["src"], snap["res"] = src, res
-    if not os.path.isdir(src):
-        snap["errors"].append("源码目录缺失: %s" % src)
-        return snap
-    for base in ("module", "guild"):
-        for path in iter_java(os.path.join(src, base)):
-            text = read_text(path)
-            rel = os.path.relpath(path, src).replace("\\", "/")
-            mid = parse_get_id(text)
-            if not mid:
-                continue
-            snap["modules"].setdefault(mid, []).append(rel)
-            if len(snap["modules"][mid]) > 1:
-                snap["duplicate_ids"][mid] = snap["modules"][mid]
-            for cmd in parse_java_commands(text):
-                prev = snap["commands"].get(cmd)
-                if prev is not None and prev != mid:
-                    snap["duplicate_commands"].setdefault(cmd, [prev])
-                    if mid not in snap["duplicate_commands"][cmd]:
-                        snap["duplicate_commands"][cmd].append(mid)
-                else:
-                    snap["commands"][cmd] = mid
-    for rel in ("TaleTownCore.java", os.path.join("command", "TTCommandRouter.java")):
-        path = os.path.join(src, rel)
-        if os.path.isfile(path):
-            snap["registrations"].extend(
-                parse_registrations(read_text(path), rel.replace("\\", "/")))
-    router_path = os.path.join(src, "command", "TTCommandRouter.java")
-    if not os.path.isfile(router_path):
-        snap["errors"].append("路由类缺失: %s" % router_path)
-    else:
-        literals, inline, exempt = parse_router(read_text(router_path))
-        snap["router_literals"], snap["inline"], snap["exempt"] = literals, inline, exempt
-    plugin_path = os.path.join(res, "plugin.yml")
-    if not os.path.isfile(plugin_path):
-        snap["errors"].append("plugin.yml 缺失: %s" % plugin_path)
-    else:
-        cmds, perms, ver, _tops, has_cmds = parse_plugin_yml(read_text(plugin_path))
-        snap["plugin_commands"], snap["plugin_permissions"] = cmds, perms
-        snap["plugin_version"], snap["plugin_has_commands"] = ver, has_cmds
-    commands_json = os.path.join(res, "ttc-commands.json")
-    if os.path.isfile(commands_json):
-        try:
-            names, dup = parse_commands_json(read_text(commands_json))
-            snap["commands_json_list"], snap["commands_json_duplicates"] = names, dup
-        except ValueError as exc:
-            snap["commands_json_error"] = str(exc)
-    config_path = os.path.join(res, "config.yml")
-    if os.path.isfile(config_path):
-        toggles, inside = parse_modules_section(read_text(config_path))
-        if inside:
-            snap["toggles"], snap["toggle_source"] = toggles, "config.yml"
-    if snap["toggle_source"] == "none":
-        modules_yml = os.path.join(res, "modules.yml")
-        if os.path.isfile(modules_yml):
-            toggles, inside = parse_modules_section(read_text(modules_yml))
-            if inside:
-                snap["toggles"], snap["toggle_source"] = toggles, "modules.yml"
-    pom_path = os.path.join(root, "_ttc_v2", "pom.xml")
-    if os.path.isfile(pom_path):
-        snap["pom_version"] = parse_pom_version(read_text(pom_path))
-    return snap
-
-
-def registered_classes(snap):
-    return {cls for cls, _loc in snap["registrations"]}
-
-
-def toggle_ids(snap):
-    """只有真正注册的模块才要求开关；未注册的待部署模块不该计入缺口。"""
-    reg = registered_classes(snap)
-    return sorted(mid for mid, files in snap["modules"].items()
-                  if any(os.path.splitext(os.path.basename(f))[0] in reg for f in files))
-
-
-def analyze_local(snap):
-    issues = []
-    add = lambda *a: issues.append(issue(*a))
-    decl_source = snap["commands_json_list"] if snap["commands_json_list"] is not None else None
-    if decl_source is not None:
-        declared = {c.lower() for c in decl_source}
-        source_name = "ttc-commands.json"
-    else:
-        declared = {c.lower() for c in snap["plugin_commands"]}
-        source_name = "plugin.yml"
-    inline = set(snap["inline"])
-    commands = snap["commands"]
-
-    if snap["router_literals"]:
-        add("C0", "严重",
-            "源码里仍有 %d 条 commandToModule.put 字面量（应由模块自述派生）"
-            % len(snap["router_literals"]),
-            "grep -n 'commandToModule.put(\"' TTCommandRouter.java",
-            sorted(snap["router_literals"]),
-            "删除字面量：路由唯一来源 = 各模块 commands() 自述")
-    dead = sorted(c for c in commands if c not in declared and c not in inline)
-    add("C1", "严重" if dead else "信息",
-        "本地有 %d 条模块自述命令未在 %s 声明（死路由）" % (len(dead), source_name),
-        "各模块 commands() ⊖ %s" % source_name, dead or "无",
-        "在声明源补 commands 声明")
-    if snap["commands_json_error"]:
-        add("C12", "中", "本地 ttc-commands.json 解析失败：%s"
-            % snap["commands_json_error"],
-            "python -c json.load(resources/ttc-commands.json)",
-            snap["commands_json_error"][:160],
-            "修 JSON 语法后重跑；不得为过门禁而删声明表")
-    if not declared and not commands:
-        add("C1", "中", "找不到任何命令声明源（plugin.yml/ttc-commands.json 均空）",
-            "grep -n '^commands:' plugin.yml", "空", "确认声明源是否搬移后漏提交")
-    orphan = sorted(c for c in declared
-                    if c not in commands and c not in inline and c not in snap["exempt"])
-    add("C2", "中" if orphan else "信息",
-        "声明了但模块自述与内联都不接的命令 %d 条（豁免 %d 条）"
-        % (len(orphan), len(snap["exempt"])),
-        "声明源 ⊖ 自述 ⊖ 内联 ⊖ EXEMPT_DECLARED_ONLY", orphan or "无",
-        "确认是否内联处理；否则删除声明")
-    reg = registered_classes(snap)
-    unregistered = sorted(
-        mid for mid, files in snap["modules"].items()
-        if not any(os.path.splitext(os.path.basename(f))[0] in reg for f in files))
-    dangling = sorted({mid for mid in commands.values() if mid in unregistered})
-    add("C3", "严重" if dangling else "信息",
-        "自述命令指向未注册模块 %d 个（其命令必然回「模块暂时不可用」）" % len(dangling),
-        "各模块 getId() ⊖ 主类 registerAndEnable 调用点", dangling or "无",
-        "补注册模块，或移除该模块的 commands() 自述")
-    if unregistered:
-        add("C3b", "信息", "存在未注册模块 %d 个：%s"
-            % (len(unregistered), ",".join(unregistered)),
-            "modules/*.java 的 getId() ⊖ 注册点", unregistered,
-            "待部署模块可接受；但不得对外自述命令")
-    pv, lv = snap["pom_version"], snap["plugin_version"]
-    if not pv:
-        add("C4a", "中", "pom 版本读取失败（pom.xml 缺失或无 TaleTownCore version）",
-            "grep -m1 '<version>' _ttc_v2/pom.xml", "pom=%s" % pv,
-            "确认 pom.xml 是否在仓库内，版本需四处统一")
-    else:
-        add("C4a", "中" if pv != lv else "信息",
-            "本地版本 pom=%s vs plugin.yml=%s" % (pv, lv),
-            "grep -m1 <version> pom.xml; grep -m1 ^version: plugin.yml",
-            {"pom": pv, "plugin": lv},
-            "四处统一（pom/plugin.yml/jar 内 plugin.yml/文档）")
-    if snap["plugin_has_commands"] and snap["commands_json_list"] is not None:
-        only_plugin = sorted({c.lower() for c in snap["plugin_commands"]} - declared)
-        only_json = sorted(declared - {c.lower() for c in snap["plugin_commands"]})
-        if only_plugin or only_json:
-            add("C4b", "中", "两个声明源不一致：plugin.yml 独有 %d 条 / ttc-commands.json 独有 %d 条"
-                % (len(only_plugin), len(only_json)),
-                "plugin.yml commands 段 ⊖ resources/ttc-commands.json",
-                {"plugin_only": only_plugin[:10], "json_only": only_json[:10]},
-                "确认唯一事实源后删除过期声明，避免双源漂移")
-        else:
-            add("C4b", "信息", "plugin.yml 与 ttc-commands.json 声明集一致", "同上", "一致", "无需动作")
-    add("C5a", "信息",
-        "本地计数：模块 id=%d 注册点=%d 自述命令=%d 声明=%d 内联=%d"
-        % (len(snap["modules"]), len(snap["registrations"]), len(commands),
-           len(declared), len(inline)),
-        "见各解析函数", {"modules": len(snap["modules"]),
-                         "registrations": len(snap["registrations"])},
-        "作为登记表 ttc-modules.json 的对账基线")
-    ids = toggle_ids(snap)
-    if snap["toggle_source"] == "none":
-        add("C6", "中", "找不到模块开关模板（config.yml 无 modules 段且 modules.yml 缺失）",
-            "ls resources/modules.yml; grep -n '^modules:' resources/config.yml",
-            "缺失", "补 resources/modules.yml（缺失键运行期按默认启用）")
-    else:
-        missing = sorted(i for i in ids if i not in snap["toggles"])
-        add("C6", "中" if missing else "信息",
-            "%s 模板声明 %d 个开关，缺 %d 个"
-            % (snap["toggle_source"], len(snap["toggles"]), len(missing)),
-            "%s 的 modules 段二级键 ⊖ 各模块 getId()" % snap["toggle_source"],
-            missing[:14] + (["…共 %d 个" % len(missing)] if len(missing) > 14 else []),
-            "把缺失键补进开关模板（勿改引号/键位）")
-    dup_cmds = snap["duplicate_commands"]
-    add("C8", "严重" if dup_cmds else "信息",
-        "同一命令被多个模块自述：%d 条" % len(dup_cmds),
-        "各模块 commands() 反向索引", dup_cmds or "无",
-        "命令必须唯一归属；重复会导致路由注册顺序决定行为")
-    dup_ids = snap["duplicate_ids"]
-    add("C9", "中" if dup_ids else "信息",
-        "模块 id 重复 %d 个" % len(dup_ids),
-        "grep -rn 'String getId()' modules/", dup_ids or "无",
-        "一个 id 只能对应一个模块类")
-    bad_names = sorted({c for c in (set(snap["plugin_commands"])
-                                    | set(snap["commands_json_list"] or [])
-                                    | set(commands))
-                        if re.search(r"\s", c) or re.search(r"[A-Z]", c)})
-    add("C10", "中" if bad_names else "信息",
-        "命令名含空格或大写 %d 条（Bukkit 命令名应小写无空格）" % len(bad_names),
-        "声明源 ∪ 自述命令 的命令名正则 ^[a-z0-9_-]+$", bad_names or "无",
-        "统一小写；旧大写名保留别名时须显式登记")
-    inline_undeclared = sorted(c for c in inline if c not in declared)
-    add("C11", "中" if inline_undeclared else "信息",
-        "内联已处理但声明源未登记 %d 条（玩家侧不可见）" % len(inline_undeclared),
-        "INLINE_HANDLED ⊖ 声明源", inline_undeclared or "无",
-        "补声明或移除内联分支")
-    if snap["commands_json_duplicates"]:
-        add("C12", "中", "ttc-commands.json 内命令名重复 %d 条"
-            % len(snap["commands_json_duplicates"]),
-            "json commands[].name 去重", snap["commands_json_duplicates"],
-            "声明表内不得重复，否则后项覆盖前项")
-    return issues
-
-
-def build_probe_script():
-    """生产只读探针：只用 ls/unzip -p/grep/wc/awk/sed/zcat，不写任何文件。"""
-    template = r'''set -u
-MC="@MC@"
-J=$(ls "$MC"/plugins/TaleTownCore-*.jar 2>/dev/null | head -1)
-echo "@@JAR@@$J"
-echo "@@VER@@$(unzip -p "$J" plugin.yml 2>/dev/null | grep -m1 '^version:' | sed 's/^version: *//')"
-echo "@@MODCL@@$(unzip -l "$J" 2>/dev/null | grep -cE 'com/taletown/.*Module\.class$')"
-echo "@@CFGLINES@@$(wc -l < "$MC"/plugins/TaleTownCore/config.yml 2>/dev/null)"
-echo "@@MODSEC@@$(grep -cE '^modules:' "$MC"/plugins/TaleTownCore/config.yml 2>/dev/null)"
-echo "@@RUNMOD@@"
-echo "@@ROUTERWARN@@"
-echo "@@CB@@"
-echo "@@MFAILED@@"
-LOGS="$MC/logs/latest.log $(ls -1t "$MC"/logs/????-??-??-*.log.gz 2>/dev/null | head -2)"
-NEWEST=""
-for f in $LOGS; do
-  [ -f "$f" ] || continue
-  case "$f" in
-    *.gz) if zgrep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
-    *)    if grep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
-  esac
-done
-[ -n "$NEWEST" ] || NEWEST="$MC/logs/latest.log"
-case "$NEWEST" in *.gz) CAT="zcat -f";; *) CAT="cat";; esac
-$CAT "$NEWEST" | awk '
-  /Starting minecraft server version/ { router=0; cb=0; mf=0; rw="" }
-  /\[Router\] 路由/ { router++ }
-  /CircuitBreaker/ { cb++ }
-  /\[Module\].*(FAILED|DISABLED)/ { mf++ }
-  /enabled! Modules/ { if (match($0, /Modules: [0-9]+\/[0-9]+/)) rw=substr($0, RSTART, RLENGTH) }
-  END { print "@@RUNMOD@@" rw; print "@@ROUTERWARN@@" router+0; print "@@CB@@" cb+0; print "@@MFAILED@@" mf+0 }
-'
-echo "@@PYYML@@BEGIN"
-unzip -p "$J" plugin.yml 2>/dev/null | awk '/^commands:/,/^permissions:/' | grep -E '^  [A-Za-z0-9_.-]+:' | sed 's/:.*//' | tr -d ' '
-echo "@@PYYML@@END"
-echo "@@PYYMLRAW@@BEGIN"
-unzip -p "$J" plugin.yml 2>/dev/null
-echo "@@PYYMLRAW@@END"
-echo "@@TTCMDS@@BEGIN"
-unzip -p "$J" ttc-commands.json 2>/dev/null
-echo "@@TTCMDS@@END"
-echo "@@CFGTOP@@BEGIN"
-grep -E '^[A-Za-z][A-Za-z0-9_.-]*:' "$MC"/plugins/TaleTownCore/config.yml 2>/dev/null | sed 's/:.*//'
-echo "@@CFGTOP@@END"
-echo "@@JARS@@BEGIN"
-ls -1 "$MC"/plugins/*.jar 2>/dev/null | xargs -n1 basename
-echo "@@JARS@@END"
-'''
-    return template.replace("@MC@", MC)
-
-
-def parse_probe_output(raw):
-    simple, blocks, cur = {}, {}, None
-    for line in raw.splitlines():
-        if line.startswith("@@") and line.count("@@") >= 2:
-            tag, _sep, val = line[2:].partition("@@")
-            tag, val = tag.upper(), val.strip()
-            if tag in PROBE_BLOCKS:
-                if val == "BEGIN":
-                    cur = tag
-                    blocks.setdefault(tag, [])
-                elif val == "END":
-                    cur = None
-                continue
-            simple[tag.lower()] = val
-            continue
-        if cur:
-            blocks.setdefault(cur, []).append(line)
-    result = {
-        "jar": simple.get("jar", ""),
-        "version": simple.get("ver", ""),
-        "modcl": simple.get("modcl", ""),
-        "cfg_lines": simple.get("cfglines", ""),
-        "modsec": simple.get("modsec", ""),
-        "runmod": simple.get("runmod", ""),
-        "routerwarn": simple.get("routerwarn", "0"),
-        "cb": simple.get("cb", "0"),
-        "mfailed": simple.get("mfailed", "0"),
-        "py_cmds": [x.strip() for x in blocks.get("PYYML", []) if x.strip()],
-        "pyml_raw": "\n".join(blocks.get("PYYMLRAW", [])),
-        "ttcmds_raw": "\n".join(blocks.get("TTCMDS", [])),
-        "cfg_top": {x.strip() for x in blocks.get("CFGTOP", []) if x.strip()},
-        "jars": {x.strip() for x in blocks.get("JARS", []) if x.strip()},
-    }
-    return result
-
-
-def collect_prod(target):
-    try:
-        sys.path.insert(0, ROOT)
-        from announce import connect as announce_connect  # type: ignore
-    except Exception as exc:  # noqa: BLE001
-        return None, "无法导入 announce.connect：%s" % exc
-    try:
-        cli = announce_connect(target)
-    except Exception as exc:  # noqa: BLE001
-        return None, "SSH 连接失败（%s）：%s" % (target, type(exc).__name__)
-    try:
-        sin, sout, serr = cli.exec_command("bash -s", timeout=120)
-        sin.write(build_probe_script())
-        sin.channel.shutdown_write()
-        raw = sout.read().decode("utf-8", "replace")
-        if not raw.strip():
-            err = serr.read().decode("utf-8", "replace")[:200]
-            return None, "生产探针返回空（stderr：%s）" % err
-    except Exception as exc:  # noqa: BLE001
-        return None, "生产探针执行失败：%s" % exc
-    finally:
-        try:
-            cli.close()
-        except Exception:  # noqa: BLE001
-            pass
-    return parse_probe_output(raw), None
-
-
-def prod_declared(prod):
-    """生产声明唯一源：jar 内 ttc-commands.json，缺失时回落 jar 内 plugin.yml。"""
-    raw = (prod.get("ttcmds_raw") or "").strip()
-    if raw:
-        try:
-            names = [str(c["name"]).strip().lower() for c in
-                     json.loads(raw).get("commands", []) if isinstance(c, dict) and c.get("name")]
-            if names:
-                return set(names), "jar:ttc-commands.json"
-        except ValueError:
-            pass
-    return {x.strip().lower() for x in prod.get("py_cmds") or []}, "jar:plugin.yml"
-
-
-def analyze_prod(snap, prod):
-    issues = []
-    add = lambda *a: issues.append(issue(*a))
-    declared, source = prod_declared(prod)
-    inline = set(snap["inline"])
-    dead = sorted(c for c in snap["commands"] if c not in declared and c not in inline)
-    add("C1b", "严重" if dead else "信息",
-        "生产：模块自述 %d 条命令中未在 %s 声明的 = %d 条"
-        % (len(snap["commands"]), source, len(dead)),
-        "jar 声明源 ⊖ 各模块 commands()", dead or "无",
-        "补声明并重建 jar（这才是玩家实际遇到的路由）")
-    pv, lv = snap["pom_version"], snap["plugin_version"]
-    jar_ver = prod.get("version") or ""
-    jar_name = os.path.basename(prod.get("jar") or "")
-    m = re.search(r"TaleTownCore-(.+)\.jar$", jar_name)
-    name_ver = m.group(1) if m else ""
-    versions = [str(x).strip().strip('"') for x in (pv, lv, jar_ver, name_ver)]
-    add("C4b", "信息" if len(set(versions)) == 1 else "中",
-        "版本四处对账：pom=%s 本地 yml=%s 生产 jar=%s jar 名=%s"
-        % (pv, lv, jar_ver or "?", name_ver or "?"),
-        "unzip -p $J plugin.yml | grep ^version:; ls $J", versions,
-        "四处统一（pom/plugin.yml/jar 内/文件名），U5 门禁断言相等")
-    modcl = int(prod.get("modcl") or -1) if str(prod.get("modcl", "")).isdigit() else -1
-    rn = re.search(r"(\d+)\s*/\s*(\d+)", prod.get("runmod") or "")
-    runtime = (int(rn.group(1)), int(rn.group(2))) if rn else (-1, -1)
-    bad5 = (modcl != len(snap["modules"]) or runtime[0] != runtime[1]
-            or runtime[0] < 0 or runtime[1] != modcl)
-    add("C5b", "中" if bad5 else "信息",
-        "模块计数四口径：源码 id=%d 注册点=%d jar Module.class=%s 运行时=%s"
-        % (len(snap["modules"]), len(snap["registrations"]),
-           prod.get("modcl") or "?", prod.get("runmod") or "?"),
-        "unzip -l $J | grep -c 'com/taletown/.*Module.class$'; grep -a 'enabled! Modules'",
-        {"jar": prod.get("modcl"), "runtime": prod.get("runmod")},
-        "以登记表为期望值；运行时 ≠ 期望即点名失败")
-    add("C6b", "中" if str(prod.get("modsec")) == "0" else "信息",
-        "生产 config.yml 的 modules: 段计数 = %s（0 ⇒ 模块开关全关不掉）"
-        % prod.get("modsec"),
-        "grep -cE '^modules:' $MC/plugins/TaleTownCore/config.yml",
-        {"modsec": prod.get("modsec"), "cfg_lines": prod.get("cfg_lines")},
-        "模块开关落独立 modules.yml，勿写回 config.yml")
-    busy = {k: prod.get(k) for k in ("routerwarn", "cb", "mfailed")}
-    nonzero = any(str(v) not in ("0", "", "None") for v in busy.values())
-    add("C7", "严重" if nonzero else "信息",
-        "生产启动日志：[Router] WARN=%s 熔断=%s 模块 FAILED/DISABLED=%s"
-        % (busy["routerwarn"], busy["cb"], busy["mfailed"]),
-        "grep -acE '\\[Router\\] 路由|CircuitBreaker|\\[Module\\].*(FAILED|DISABLED)' latest.log",
-        busy, "逐条清零（WARN 不是装饰）")
-    add("C14", "信息", "生产声明源 = %s（%d 条）" % (source, len(declared)),
-        "unzip -p $J ttc-commands.json / plugin.yml", sorted(declared)[:20],
-        "3.7.0 起唯一事实源为 ttc-commands.json；旧件回落 plugin.yml")
-    return issues
-
-
-def collect_panel(target):
-    try:
-        sys.path.insert(0, ROOT)
-        from announce import connect as announce_connect  # type: ignore
-    except Exception as exc:  # noqa: BLE001
-        return None, "无法导入 announce.connect：%s" % exc
-    try:
-        cli = announce_connect(target)
-    except Exception as exc:  # noqa: BLE001
-        return None, "SSH 连接失败（%s）：%s" % (target, type(exc).__name__)
-    out = {}
-    try:
-        sftp = cli.open_sftp()
-        try:
-            for key, path in PANEL_FILES.items():
-                with sftp.open(path, "r") as fh:
-                    out[key] = fh.read().decode("utf-8", "replace")
-        finally:
-            sftp.close()
-    except Exception as exc:  # noqa: BLE001
-        return None, "面板取件失败：%s" % exc
-    finally:
-        try:
-            cli.close()
-        except Exception:  # noqa: BLE001
-            pass
-    return out, None
-
-
-def enclosing_method(lines, idx):
-    for j in range(idx, max(-1, idx - 80), -1):
-        line = lines[j].rstrip()
-        if not line.strip():
-            continue
-        if re.match(r"^\s{4}\S.*\([^;]*\)\s*\{?\s*$", line) and "=" not in line.split("(")[0]:
-            return line.strip()
-    return ""
-
-
-def check_panel(snap, prod, files):
-    """C15~C19：面板四处静态副本对账（只读，内存判定）。"""
-    issues = []
-    add = lambda *a: issues.append(issue(*a))
-    cfg_top = set(prod.get("cfg_top") or [])
-    jars = set(prod.get("jars") or [])
-    paths = re.findall(r"path\s*:\s*\[([^\]]*)\]", files.get("schema", ""))
-    heads = []
-    for raw in paths:
-        seg = [x.strip().strip("'\"") for x in raw.split(",") if x.strip()]
-        if seg:
-            heads.append(seg[0])
-    missing15 = sorted({h for h in heads if cfg_top and h not in cfg_top})
-    add("C15", "中" if missing15 else "信息",
-        "TTC 表单引用 %d 条路径，其中指向不存在的顶层键 %d 条"
-        % (len(heads), len(missing15)),
-        "ttc-schema.js path[0] ⊖ 生产 config.yml 顶层键", missing15 or "无",
-        "表单指向不存在的键 ⇒ 面板改了也不生效；补分组或删字段")
-    bad16, checked16 = [], 0
-    try:
-        params = json.loads(files.get("paramreg", "{}")).get("params", {})
-    except ValueError as exc:
-        add("C16", "待验", "param-registry.json 解析失败：%s" % exc,
-            "json.loads", str(exc)[:120], "修 JSON 或重取")
-        params = {}
-    src_lines = {}
-    for pid, param in params.items():
-        if not isinstance(param, dict):
-            continue
-        if param.get("channel") != "yaml" or param.get("effect") != "reload":
-            continue
-        key = str(param.get("key") or "").strip()
-        if not key:
-            continue
-        checked16 += 1
-        for dirpath, _dirs, names in os.walk(snap.get("src") or ""):
-            for name in names:
-                if not name.endswith(".java") or ".bak" in name:
-                    continue
-                path = os.path.join(dirpath, name)
-                if path not in src_lines:
-                    try:
-                        src_lines[path] = read_text(path).splitlines()
-                    except (IOError, OSError):
-                        src_lines[path] = []
-                lines = src_lines[path]
-                for i, line in enumerate(lines):
-                    if ('"%s"' % key) in line or ("'%s'" % key) in line:
-                        sig = enclosing_method(lines, i)
-                        if "onEnable" in sig:
-                            bad16.append("%s（%s:%d 位于 %s）"
-                                         % (pid, name, i + 1, sig[:60]))
-    if bad16:
-        add("C16", "中", "%d 条键标 effect=reload 但代码在 onEnable() 里读 ⇒ 应改 restart"
-            % len(bad16), "param-registry yaml+reload ⊖ 源码 onEnable 归属判定",
-            sorted(set(bad16))[:6], "把这些键的 effect 改为 restart（否则面板说生效、线上仍旧值）")
-    else:
-        add("C16", "信息", "param-registry 的 yaml+reload 项 %d 条，未发现 onEnable 误标"
-            % checked16, "同上", "无", "新增参数键时重跑")
-    declared, _src = prod_declared(prod)
-    try:
-        desc = json.loads(files.get("cmddesc", "{}")).get("commands", {})
-    except ValueError as exc:
-        add("C17", "待验", "command-descriptions.json 解析失败：%s" % exc,
-            "json.loads", str(exc)[:120], "修 JSON 或重取")
-        desc = {}
-    missing_player, missing_internal, tiers = [], [], {}
-    for key, value in desc.items():
-        if not key.startswith("taletowncore:") or not isinstance(value, dict):
-            continue
-        cmd = key.split(":", 1)[1]
-        tiers[value.get("t")] = tiers.get(value.get("t"), 0) + 1
-        if cmd not in declared:
-            if isinstance(value.get("t"), int) and value["t"] <= 2:
-                missing_player.append(cmd)
-            else:
-                missing_internal.append(cmd)
-    add("C17", "中" if missing_player else "信息",
-        "面板中文叠加层面向玩家（t≤2）却不存在的命令 %d 条；内部/预留缺失 %d 条"
-        % (len(missing_player), len(missing_internal)),
-        "command-descriptions.json ⊖ 生产声明源",
-        {"player": sorted(missing_player), "internal": sorted(missing_internal)},
-        "面向玩家的条目：删叠加层或补命令声明；内部条目随批次清理")
-    js = files.get("serverjs", "")
-    mdef = re.search(r"function\s+findJarFileName\s*\(", js)
-    seg = js[mdef.start():mdef.start() + 4000] if mdef else ""
-    jar_map = re.findall(r"'([a-z0-9_]+)'\s*:\s*'([^']+\.jar)'", seg)
-    missing18 = sorted({fn for _pid, fn in jar_map if jars and fn not in jars})
-    add("C18", "中" if missing18 else "信息",
-        "server.js 的 findJarFileName 有 %d 条 jar 常量，其中 %d 条在 plugins/ 不存在"
-        % (len(jar_map), len(missing18)),
-        "server.js findJarFileName ⊖ 生产 ls plugins/*.jar", missing18 or "无",
-        "换版后同步这些常量，否则面板显示错误版本")
-    fs = files.get("fashionshop", "")
-    staging = re.findall(r"TTC_STAGING\s*=\s*path\.join\([^)]*,\s*'([^']+)'\)", fs)
-    md5s = re.findall(r"TTC_EXPECTED_MD5\s*=\s*'([0-9a-f]{32})'", fs)
-    stale = []
-    if staging and staging[0] not in jars:
-        stale.append("TTC_STAGING 指向 %s（plugins/ 无此件）" % staging[0])
-    for digest in md5s:
-        stale.append("TTC_EXPECTED_MD5=%s…（历史常量留痕）" % digest[:8])
-    add("C19", "信息", "fashion-shop.js 历史常量留痕 %d 条" % len(stale),
-        "fashion-shop.js TTC_STAGING / TTC_EXPECTED_MD5", stale or "无",
-        "确认通道废弃后另批清理")
-    return issues
-
-
-def fixture_snapshot(clean=False):
-    if clean:
-        return {
-            "root": "/fixture", "src": "/fixture/src", "res": "/fixture/res",
-            "errors": [], "modules": {"alpha": ["module/AlphaModule.java"],
-                                      "beta": ["module/BetaModule.java"]},
-            "commands": {"shop": "alpha", "home": "beta"},
-            "duplicate_commands": {}, "duplicate_ids": {},
-            "registrations": [("AlphaModule", "TaleTownCore.java:10"),
-                              ("BetaModule", "TTCommandRouter.java:20")],
-            "router_literals": {}, "inline": [], "exempt": set(),
-            "plugin_commands": {"shop", "home"}, "plugin_permissions": set(),
-            "plugin_version": "1.2.3", "plugin_has_commands": True,
-            "commands_json_list": None, "commands_json_duplicates": [],
-            "commands_json_error": None, "toggles": {"alpha", "beta"},
-            "toggle_source": "modules.yml", "pom_version": "1.2.3",
-        }
-    return {
-        "root": "/fixture", "src": "/fixture/src", "res": "/fixture/res",
-        "errors": [],
-        "modules": {"alpha": ["module/AlphaModule.java"],
-                    "beta": ["module/BetaModule.java"],
-                    "ghost": ["module/GhostModule.java"]},
-        "commands": {"shop": "alpha", "home": "beta",
-                     "ghosty": "ghost", "deadcmd": "alpha"},
-        "duplicate_commands": {"shop": ["alpha", "beta"]},
-        "duplicate_ids": {"alpha": ["module/AlphaModule.java", "module/Alpha2.java"]},
-        "registrations": [("AlphaModule", "TaleTownCore.java:10"),
-                          ("BetaModule", "TTCommandRouter.java:20")],
-        "router_literals": {"legacy": "alpha"},
-        "inline": ["inlinecmd"], "exempt": {"exempted"},
-        "plugin_commands": {"shop", "home", "ghosty", "orphan", "exempted", "BadCmd"},
-        "plugin_permissions": set(), "plugin_version": "1.2.2",
-        "plugin_has_commands": True,
-        "commands_json_list": ["shop", "home"], "commands_json_duplicates": ["shop"],
-        "commands_json_error": None, "toggles": {"alpha"},
-        "toggle_source": "modules.yml", "pom_version": "1.2.3",
-    }
-
-
-def selftest():
-    checks, errors = 0, []
-
-    def expect(label, cond):
-        nonlocal checks
-        checks += 1
-        print("  [%s] %s" % ("PASS" if cond else "FAIL", label))
-        if not cond:
-            errors.append(label)
-
-    yml = ("name: TaleTownCore\nversion: 3.7.0\ncommands:\n"
-           "  仓库: {}\n  shop:\n    description: x\npermissions:\n  ttc.shop:\n    default: true\n")
-    cmds, perms, ver, tops, has_cmds = parse_plugin_yml(yml)
-    expect("plugin.yml 解析中文命令键", "仓库" in cmds and "shop" in cmds)
-    expect("plugin.yml 解析 version", ver == "3.7.0" and has_cmds)
-    expect("plugin.yml 解析 permissions", perms == {"ttc.shop"} and tops[:2] == ["name", "version"])
-
-    java = ('public class Alpha { public String getId() { return "alpha"; }\n'
-            'public String[] commands() { return new String[] { "shop", "Shop2" }; }\n'
-            'registerAndEnable(new AlphaModule(plugin));\n'
-            '// registerAndEnable(new GhostModule(plugin));\n}')
-    expect("Java getId", parse_get_id(java) == "alpha")
-    expect("Java commands 归一化", parse_java_commands(java) == ["shop", "shop2"])
-    expect("注册点排除注释", [c for c, _l in parse_registrations(java, "X")] == ["AlphaModule"])
-
-    router = ('commandToModule.put("legacy", "alpha");\n'
-              'private static final Set<String> INLINE_HANDLED = new LinkedHashSet<>(Arrays.asList("inlinecmd", "other"));\n'
-              'private static final String[] EXEMPT_DECLARED_ONLY = { "exempted", "another" };\n')
-    literals, inline, exempt = parse_router(router)
-    expect("router 字面量", literals == {"legacy": "alpha"})
-    expect("router 内联命令", inline == ["inlinecmd", "other"])
-    expect("router 豁免名单", exempt == {"exempted", "another"})
-
-    names, dup = parse_commands_json(
-        json.dumps({"commands": [{"name": "shop"}, {"name": "home"}, {"name": "shop"}]}))
-    expect("commands.json 解析与去重", names == ["shop", "home", "shop"] and dup == ["shop"])
-    expect("pom 版本", parse_pom_version(
-        "<artifactId>TaleTownCore</artifactId><version>3.7.1</version>") == "3.7.1")
-    toggles, inside = parse_modules_section("modules:\n  alpha: true\n  beta: false\nother: 1\n")
-    expect("modules 段解析", toggles == {"alpha", "beta"} and inside)
-
-    log = ("[00:00] Starting minecraft server version 1.21\n"
-           "[00:01] [Router] 路由未注册 old\n[00:01] [Module] X FAILED\n"
-           "[09:00] Starting minecraft server version 1.21\n"
-           "[09:01] [Router] 路由未注册 new\n"
-           "[09:02] done! enabled! Modules: 9/10\n")
-    parsed_log = parse_log(log)
-    expect("日志取最近启动段", parsed_log["router_warn"] == 1
-           and parsed_log["module_failed"] == 0
-           and parsed_log["runtime"] == (9, 10))
-
-    issues = analyze_local(fixture_snapshot())
-    ids = {i["id"] for i in issues}
-    for code in ("C0", "C1", "C2", "C3", "C4a", "C4b", "C6",
-                 "C8", "C9", "C10", "C11", "C12"):
-        expect("脏快照检出 %s" % code, code in ids)
-    clean = analyze_local(fixture_snapshot(clean=True))
-    bad = [i for i in clean if i["severity"] in SEVERE]
-    expect("干净快照无严重/中问题", not bad)
-
-    prod = {
-        "jar": "/data/mcserver/plugins/TaleTownCore-1.2.3.jar", "version": "1.2.3",
-        "modcl": "2", "cfg_lines": "50", "modsec": "0", "runmod": "Modules: 2/2",
-        "routerwarn": "0", "cb": "0", "mfailed": "0",
-        "py_cmds": ["shop", "home"], "ttcmds_raw": "",
-        "cfg_top": {"modules", "server"}, "jars": {"TaleTownCore-1.2.3.jar"},
-    }
-    pids = {i["id"] for i in analyze_prod(fixture_snapshot(clean=True), prod)}
-    expect("生产分析覆盖 C1b/C4b/C5b/C6b/C7", {"C1b", "C4b", "C5b", "C6b", "C7"} <= pids)
-    prod_bad = dict(prod, routerwarn="3", runmod="Modules: 1/2", modsec="1")
-    pbad = analyze_prod(fixture_snapshot(clean=True), prod_bad)
-    expect("生产漂移判红", any(i["id"] == "C7" and i["severity"] == "严重" for i in pbad)
-           and any(i["id"] == "C5b" and i["severity"] == "中" for i in pbad))
-
-    script = build_probe_script()
-    expect("探针含声明块", "@@TTCMDS@@BEGIN" in script and "@@JARS@@BEGIN" in script)
-    expect("探针仅只读工具", "unzip -p" in script and "grep" in script)
-    expect("探针无破坏性命令", not re.search(
-        r"(^|[;&|]\s*)(rm|mv|cp|tee|chmod|chown|kill|reboot|crontab)\s", script))
-    expect("探针无 systemctl 变更", not re.search(
-        r"systemctl\s+(start|stop|restart|reload|enable|disable)\b", script))
-    parsed = parse_probe_output("\n".join([
-        "@@JAR@@/x/TaleTownCore-1.2.3.jar", "@@VER@@1.2.3", "@@MODCL@@7",
-        "@@RUNMOD@@Modules: 7/7", "@@ROUTERWARN@@0", "@@CB@@0", "@@MFAILED@@0",
-        "@@PYYML@@BEGIN", " shop ", "@@PYYML@@END",
-        "@@TTCMDS@@BEGIN", '{"commands":[{"name":"shop"}]}', "@@TTCMDS@@END",
-        "@@CFGTOP@@BEGIN", "modules", "@@CFGTOP@@END",
-        "@@JARS@@BEGIN", "TaleTownCore-1.2.3.jar", "@@JARS@@END",
-    ]))
-    expect("探针输出解析", parsed["modcl"] == "7" and parsed["py_cmds"] == ["shop"]
-           and parsed["jars"] == {"TaleTownCore-1.2.3.jar"})
-    decl, src = prod_declared(parsed)
-    expect("生产声明优先 ttc-commands.json", decl == {"shop"} and src.endswith("ttc-commands.json"))
-
-    panel_files = {
-        "schema": "const f = { path: ['ghost', 'a'], path: ['modules', 'b'] };",
-        "paramreg": json.dumps({"params": {}}),
-        "cmddesc": json.dumps({"commands": {"taletowncore:missing": {"t": 0}}}),
-        "serverjs": ("function findJarFileName(p) {\n"
-                      "  const m = {'x': 'Old-1.jar', 'y': 'TaleTownCore-1.2.3.jar'};\n}\n"),
-        "fashionshop": "const TTC_STAGING = path.join(x, 'Gone.jar');\n",
-    }
-    panel_issues = check_panel(fixture_snapshot(clean=True), prod, panel_files)
-    panel_ids = {i["id"] for i in panel_issues}
-    expect("面板对账检出 C15/C17/C18", {"C15", "C17", "C18"} <= panel_ids)
-    expect("面板缺失判中而非信息", all(
-        any(i["id"] == code and i["severity"] == "中" for i in panel_issues)
-        for code in ("C15", "C17", "C18")))
-    return checks, errors
-
-
-def main():
-    ap = argparse.ArgumentParser(description="TTC 声明面一致性检查（只读）")
-    ap.add_argument("--target", default="phy", help="生产目标（announce.TARGETS 键）")
-    ap.add_argument("--no-prod", action="store_true", help="只查本地源码树")
-    ap.add_argument("--json", action="store_true", help="机读输出")
-    ap.add_argument("--no-write", action="store_true", help="不写 _issue_inbox 报告")
-    ap.add_argument("--print-probe", action="store_true", help="打印远端只读探针后退出")
-    ap.add_argument("--selftest", action="store_true", help="离线自测")
-    args = ap.parse_args()
-
-    if args.selftest:
-        checks, errs = selftest()
-        if errs:
-            print("selftest FAIL (%d/%d): %s" % (len(errs), checks, "; ".join(errs)))
-            return 4
-        print("selftest PASS (%d checks)" % checks)
-        return 0
-    if args.print_probe:
-        print(build_probe_script())
-        return 0
-
-    snap = collect_local(ROOT)
-    if snap["errors"]:
-        for err in snap["errors"]:
-            print("[输入缺失] %s" % err, file=sys.stderr)
-        return 2
-    issues = analyze_local(snap)
-    prod, prod_error = None, None
-    panel_error = None
-    if not args.no_prod:
-        prod, prod_error = collect_prod(args.target)
-        if prod is None:
-            issues.append(issue("P0", "待验",
-                                "生产读数未取得：%s ⇒ 生产侧结论本轮不成立" % prod_error,
-                                "announce.connect('%s')" % args.target, prod_error,
-                                "修通道或改用 --no-prod；禁止拿旧上下文替代"))
-        else:
-            issues.extend(analyze_prod(snap, prod))
-            panel, panel_error = collect_panel(args.target)
-            if panel is None:
-                issues.append(issue("C15..C19", "待验",
-                                    "面板静态副本对账未执行：%s" % panel_error,
-                                    "SFTP 取 %s 下五件" % PANEL, panel_error,
-                                    "面板不可达时不得当「无漂移」"))
-            else:
-                issues.extend(check_panel(snap, prod, panel))
-    else:
-        issues.append(issue("C15..C19", "待验",
-                            "面板静态副本对账本次未执行（--no-prod：面板文件只在生产机）",
-                            "python ttc-consistency.py（不带 --no-prod）", "skipped",
-                            "面板侧要结论时必须连生产跑一次"))
-
-    drifting = [i for i in issues if i["severity"] in SEVERE]
-    result = {
-        "tool": "ttc-consistency.py", "target": None if args.no_prod else args.target,
-        "root": ROOT,
-        "exit_meaning": "0=无漂移 1=有漂移 2=输入缺失 3=生产连接失败",
-        "issues": issues,
-        "baseline": {
-            "local_module_ids": len(snap["modules"]),
-            "registration_points": len(snap["registrations"]),
-            "router_selfdecl": len(snap["commands"]),
-            "declared_commands_local": len(
-                snap["commands_json_list"] if snap["commands_json_list"] is not None
-                else snap["plugin_commands"]),
-            "inline_commands": snap["inline"],
-            "toggle_source": snap["toggle_source"],
-            "prod": prod,
-        },
-    }
-    if args.json:
-        print(json.dumps(result, ensure_ascii=False, indent=2))
-    else:
-        print("TTC 声明面一致性（只读）——目标=%s"
-              % (args.target if not args.no_prod else "仅本地"))
-        for item in issues:
-            print("\n[%s|%s] %s" % (item["id"], item["severity"], item["summary"]))
-            print("   证据命令：%s" % item["evidence_cmd"])
-            print("   原始读数：%s"
-                  % json.dumps(item["evidence_raw"], ensure_ascii=False)[:220])
-            print("   建议动作：%s" % item["suggested_action"])
-        print("\n判定：%d 条需处理（严重/中），共 %d 条读数"
-              % (len(drifting), len(issues)))
-    if not args.no_write:
-        try:
-            os.makedirs(OUT_DIR, exist_ok=True)
-            with io.open(os.path.join(OUT_DIR, "ttc-consistency.json"), "w",
-                         encoding="utf-8") as fh:
-                json.dump(result, fh, ensure_ascii=False, indent=2)
-        except (IOError, OSError) as exc:
-            print("警告：报告写入失败：%s" % exc, file=sys.stderr)
-    if not args.no_prod and prod is None:
-        return 3
-    return 1 if drifting else 0
-
-
-if __name__ == "__main__":
-    if hasattr(sys.stdout, "reconfigure"):
-        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
-    sys.exit(main())
--- b/verify-architecture.py
+++ a/verify-architecture.py
@@ -1,662 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement verify-architecture.py."""
-"""verify-architecture.py —— 架构图谱一致性校验（规则0.22 配套工具）
-
-作用：把「实际服务器状态」与「instance_registry.json 登记的分配值」逐项比对，
-输出 PASS / WARN / VIOLATION 清单，用于变更前后取基线与复核。
-
-只读承诺
-  * 本地只读 registry / panel_config。
-  * 远端只跑 systemctl show、ss、cat /proc、taskset -pc、test -d。
-  * 不写文件、不改配置、不重启任何服务（规则0.14 只读豁免）。
-  * --static-only / --selftest 全程离线，不建立任何网络连接。
-
-用法
-  python verify-architecture.py --static-only            # 只做 registry 内部一致性
-  python verify-architecture.py --phase P1 --host newphy # 静态 + 实探
-  python verify-architecture.py --include-reserved       # 连预留实例一起探
-  python verify-architecture.py --json --no-color        # 机读输出
-  python verify-architecture.py --selftest               # 离线自测
-
-退出码
-  0 = 无 VIOLATION   1 = 存在 VIOLATION / 实探失败   2 = 输入或参数错误   3 = 自测失败
-"""
-import argparse
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-
-BASE = os.path.dirname(os.path.abspath(__file__))
-REGISTRY = os.path.join(BASE, "instance_registry.json")
-CONFIG = os.path.join(BASE, "panel_config.json")
-KEY_FILE = os.path.expanduser("~/.ssh/id_ed25519")
-SHELL_SAFE = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")
-COLOR = True
-
-
-def paint(text, level):
-    if not COLOR:
-        return text
-    colors = {"ok": "\033[92m", "warn": "\033[93m", "bad": "\033[91m", "head": "\033[96m"}
-    return "%s%s\033[0m" % (colors.get(level, ""), text)
-
-
-def expand_cpus(spec):
-    """'0-15' / '16,17' / '24-27' / 3 -> set of ints；非法输入抛 ValueError。"""
-    if spec is None or spec == "":
-        return set()
-    if isinstance(spec, int):
-        return {spec}
-    out = set()
-    for part in str(spec).split(","):
-        part = part.strip()
-        if not part:
-            continue
-        if "-" in part:
-            a, b = part.split("-", 1)
-            lo, hi = int(a), int(b)
-            if lo > hi:
-                raise ValueError("倒置区间: %s" % part)
-            out.update(range(lo, hi + 1))
-        else:
-            out.add(int(part))
-    return out
-
-
-def parse_gb(spec):
-    """'12G' / '512M' / '1024' -> float GB；无法解析返回 None。"""
-    if spec is None or spec == "":
-        return None
-    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([gGmMkKtT]?)\s*$", str(spec))
-    if not m:
-        return None
-    val = float(m.group(1))
-    unit = (m.group(2) or "g").lower()
-    if unit == "m":
-        return val / 1024.0
-    if unit == "k":
-        return val / (1024.0 * 1024.0)
-    if unit == "t":
-        return val * 1024.0
-    return val
-
-
-def phase_res(inst, phase):
-    """兼容 res.{phase} 嵌套与扁平 res 两种登记形态。"""
-    res = inst.get("res") or {}
-    if isinstance(res.get(phase), dict):
-        return res[phase]
-    return res
-
-
-def hardware_model(reg):
-    hw = ((reg.get("hardware") or {}).get("cpu") or {})
-    pairs = hw.get("p_logical_pairs") or []
-    flat = set()
-    for pair in pairs:
-        try:
-            flat.update(int(x) for x in pair)
-        except (TypeError, ValueError):
-            continue
-    max_cpu = max(flat | set(hw.get("p_cores") or [31]))
-    p_cores = set(hw.get("p_cores") or [])
-    e_cores = set(hw.get("e_cores") or [])
-    if not p_cores:
-        p_cores = set(range(0, 16))
-    if not e_cores:
-        e_cores = set(range(16, max(32, max_cpu + 1)))
-    os_reserved = set(hw.get("os_reserved_cores") or hw.get("os_reserved") or [30, 31])
-    return {
-        "pairs": [tuple(p) for p in pairs if len(p) == 2],
-        "p_cores": p_cores, "e_cores": e_cores,
-        "os_reserved": os_reserved, "max_cpu": max(max_cpu, max(os_reserved)),
-    }
-
-
-def load_json(path):
-    with open(path, encoding="utf-8") as fh:
-        return json.load(fh)
-
-
-def safe_token(value):
-    """远端拼接前校验；不允许空白、引号、分号、重定向等 shell 元字符。"""
-    return isinstance(value, str) and bool(value) and bool(SHELL_SAFE.match(value))
-
-
-def analyze_static(reg, phase):
-    """registry 内部一致性；返回 (ok, warn, viol)，每项带检查码。"""
-    ok, warn, viol = [], [], []
-    if not isinstance(reg, dict):
-        return ok, warn, ["[S0] registry 顶层不是对象"]
-    insts = reg.get("instances")
-    if not isinstance(insts, list) or not insts:
-        return ok, warn, ["[S0] registry 缺少非空 instances 列表"]
-    ok.append("[S0] registry instances=%d" % len(insts))
-    meta = reg.get("meta") or {}
-    if not meta.get("schema_version"):
-        viol.append("[S1] meta.schema_version 缺失")
-    else:
-        ok.append("[S1] schema=%s" % meta["schema_version"])
-    hw = hardware_model(reg)
-    seen_ids, seen_services, seen_dirs, seen_ports = {}, {}, {}, {}
-    expected_affinity, core_owner = {}, {}
-
-    for inst in insts:
-        iid = inst.get("id") or "?"
-        missing = [k for k in ("id", "service", "dir") if not inst.get(k)]
-        if missing:
-            viol.append("[S2] %s 缺字段: %s" % (iid, ",".join(missing)))
-        if iid in seen_ids:
-            viol.append("[S3] 重复实例 id: %s" % iid)
-        seen_ids[iid] = seen_ids.get(iid, 0) + 1
-        for field, seen, code in (("service", seen_services, "[S5]"),
-                                  ("dir", seen_dirs, "[S6]")):
-            val = inst.get(field)
-            if not val:
-                continue
-            if val in seen:
-                viol.append("%s 重复 %s: %s" % (code, field, val))
-            seen[val] = iid
-            if not safe_token(val):
-                viol.append("[S7] %s 的 %s 含不安全字符，拒绝远端拼接: %r" % (iid, field, val))
-        res = phase_res(inst, phase)
-        if not isinstance(res, dict):
-            viol.append("[S4] %s 的 %s 资源段不是对象" % (iid, phase))
-            continue
-        status = res.get("status")
-        if status not in ("active", "reserved", "disabled", "planned"):
-            viol.append("[S4] %s status 非法: %r" % (iid, status))
-            continue
-        if status == "disabled":
-            continue
-        port = inst.get("port")
-        if status == "active":
-            if not port:
-                warn.append("[C7] %s 为 active 但未登记 port" % iid)
-            elif port in seen_ports:
-                viol.append("[C7] 端口 %s 同时属于 %s 与 %s" % (port, seen_ports[port], iid))
-            else:
-                seen_ports[port] = iid
-        aff = res.get("affinity")
-        if not aff:
-            continue
-        try:
-            cpus = expand_cpus(aff)
-        except (TypeError, ValueError) as exc:
-            viol.append("[C0] %s affinity 无法解析: %r (%s)" % (iid, aff, exc))
-            continue
-        expected_affinity[iid] = cpus
-        for cpu in sorted(cpus):
-            core_owner.setdefault(cpu, []).append(iid)
-        if res.get("apc") is not None and int(res["apc"]) != len(cpus):
-            viol.append("[C3] %s apc=%s 但 affinity 项数=%d" % (iid, res["apc"], len(cpus)))
-        mix_p, mix_e = cpus & hw["p_cores"], cpus & hw["e_cores"]
-        if mix_p and mix_e:
-            viol.append("[C2] %s 跨 P/E 混绑: P=%s E=%s"
-                        % (iid, sorted(mix_p), sorted(mix_e)))
-        outside = cpus - set(range(0, hw["max_cpu"] + 1))
-        if outside:
-            viol.append("[C4] %s affinity 越界: %s" % (iid, sorted(outside)))
-
-    dup = {cpu: owners for cpu, owners in core_owner.items() if len(owners) > 1}
-    if dup:
-        viol.append("[C1] 实例间核重叠: %s" % dict(sorted(dup.items())))
-    else:
-        ok.append("[C1] 实例间核不重叠: PASS")
-    for a, b in hw["pairs"]:
-        oa, ob = core_owner.get(a, []), core_owner.get(b, [])
-        if oa and ob and set(oa) != set(ob):
-            viol.append("[C1b] 兄弟对 (%d,%d) 跨实例: %s vs %s" % (a, b, oa, ob))
-    used_os = hw["os_reserved"] & set(core_owner)
-    if used_os:
-        viol.append("[C5] OS 预留核被占用: %s" % sorted(used_os))
-    else:
-        ok.append("[C5] OS 预留核 %s 未被占用: PASS" % sorted(hw["os_reserved"]))
-
-    for inst in insts:
-        iid = inst.get("id") or "?"
-        res = phase_res(inst, phase)
-        if not isinstance(res, dict) or res.get("status") == "disabled":
-            continue
-        xmx = res.get("xmx")
-        if not xmx:
-            warn.append("[C6] %s 未登记 xmx" % iid)
-            continue
-        heap = parse_gb(xmx)
-        if heap is None:
-            viol.append("[C6] %s xmx 无法解析: %r" % (iid, xmx))
-        elif heap >= 32:
-            viol.append("[C6] %s 堆 %s 超过 32G 上限" % (iid, xmx))
-        if heap is not None and heap > 10:
-            gc = res.get("gc_log")
-            if gc is False:
-                viol.append("[C13] %s 堆 %.1fG 但登记 gc_log=false（须开 GC 日志）" % (iid, heap))
-            elif gc is None:
-                warn.append("[C13] %s 堆 %.1fG、gc_log 未登记（实探再判）" % (iid, heap))
-            else:
-                ok.append("[C13] %s 堆 %.1fG 已登记 GC 日志" % (iid, heap))
-    return ok, warn, viol
-
-
-def _probe_instance_lines(inst, phase):
-    res = phase_res(inst, phase)
-    iid = inst.get("id") or "?"
-    unit = inst.get("service") or ""
-    directory = inst.get("dir") or ""
-    if not (safe_token(iid) and safe_token(unit) and safe_token(directory)):
-        return []
-    return [
-        "echo '@@INST %s'" % iid,
-        "printf 'unit_file=%%s\\n' \"$(systemctl show -p UnitFileState --value '%s' 2>/dev/null)\"" % unit,
-        "printf 'active=%%s\\n' \"$(systemctl show -p ActiveState --value '%s' 2>/dev/null)\"" % unit,
-        "printf 'sysaff=%%s\\n' \"$(systemctl show -p CPUAffinity --value '%s' 2>/dev/null)\"" % unit,
-        "pid=$(systemctl show -p MainPID --value '%s' 2>/dev/null)" % unit,
-        "printf 'pid=%s\\n' \"$pid\"",
-        "if [ -n \"$pid\" ] && [ \"$pid\" != \"0\" ] && [ -r \"/proc/$pid/cmdline\" ]; then",
-        "  printf 'cmd=%s\\n' \"$(tr '\\0' ' ' < \"/proc/$pid/cmdline\")\"",
-        "  printf 'liveaff=%s\\n' \"$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' \"/proc/$pid/status\" 2>/dev/null)\"",
-        "  if [ -z \"$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' \"/proc/$pid/status\" 2>/dev/null)\" ]; then",
-        "    printf 'liveaff=%s\\n' \"$(taskset -pc \"$pid\" 2>/dev/null | sed 's/.*: //')\"",
-        "  fi",
-        "fi",
-        "printf 'dir=%%s\\n' \"$( [ -d '%s' ] && echo ok || echo missing )\"" % directory,
-    ]
-
-
-def build_probe_script(reg, phase, include_reserved):
-    """生成远端只读探针；返回 (script, skipped_ids)。"""
-    lines, skipped = [], []
-    for inst in reg.get("instances", []):
-        res = phase_res(inst, phase)
-        status = res.get("status")
-        if status != "active" and not (include_reserved and status == "reserved"):
-            continue
-        chunk = _probe_instance_lines(inst, phase)
-        if not chunk:
-            skipped.append(inst.get("id") or "?")
-            continue
-        lines.extend(chunk)
-    script = "\n".join(lines)
-    script += "\necho '@@PORTS'\nss -tlnp 2>/dev/null | awk 'NR>1 {print $4\"|\"$NF}'\n"
-    script += ("echo '@@AUX'\nfor s in mc-plugin-panel qq-whitelist-bot; do "
-               "printf '%s=%s\\n' \"$s\" \"$(systemctl is-active \"$s\" 2>/dev/null)\"; done\n")
-    return script, skipped
-
-
-def parse_probe(raw):
-    """解析 marker 块 -> {insts: {id: {k: v}}, ports: [str], aux: [str]}。"""
-    insts, ports, aux = {}, [], []
-    cur = None
-    for line in raw.splitlines():
-        if line.startswith("@@INST "):
-            cur = line.split(None, 1)[1].strip()
-            insts.setdefault(cur, {})
-        elif line.startswith("@@PORTS"):
-            cur = "@PORTS"
-        elif line.startswith("@@AUX"):
-            cur = "@AUX"
-        elif cur == "@PORTS":
-            if "|" in line:
-                ports.append(line.split("|", 1)[0].strip())
-        elif cur == "@AUX":
-            if line.strip():
-                aux.append(line.strip())
-        elif cur and "=" in line:
-            key, val = line.split("=", 1)
-            insts[cur][key.strip()] = val.strip()
-    return {"insts": insts, "ports": ports, "aux": aux}
-
-
-def listen_ports(ports):
-    out = set()
-    for entry in ports:
-        m = re.search(r":(\d+)$", entry)
-        if m:
-            out.add(int(m.group(1)))
-    return out
-
-
-def analyze_probe(reg, phase, probed, include_reserved):
-    """实际状态 vs 登记值；返回 (ok, warn, viol)。"""
-    ok, warn, viol = [], [], []
-    insts = probed.get("insts") or {}
-    listening = listen_ports(probed.get("ports") or [])
-    expected = []
-    for inst in reg.get("instances", []):
-        res = phase_res(inst, phase)
-        status = res.get("status")
-        if status == "active" or (include_reserved and status == "reserved"):
-            expected.append(inst.get("id") or "?")
-    for iid in expected:
-        if iid not in insts:
-            viol.append("[B0] %s 未返回探针数据（实例/单元可能不存在）" % iid)
-    for iid, block in sorted(insts.items()):
-        inst = next((x for x in reg.get("instances", []) if x.get("id") == iid), None)
-        if inst is None:
-            warn.append("[B0] 探针返回了未登记实例: %s" % iid)
-            continue
-        res = phase_res(inst, phase)
-        status = res.get("status")
-        tag = "%-10s" % iid
-        if block.get("dir") == "ok":
-            ok.append("[B1] %s 目录存在" % tag)
-        else:
-            viol.append("[B1] %s 目录缺失: %s" % (tag, inst.get("dir")))
-        if status == "reserved":
-            uf = block.get("unit_file") or "absent"
-            if uf in ("disabled", "", "absent"):
-                ok.append("[B2] %s 预留守则 unit_file=%s" % (tag, uf))
-            else:
-                warn.append("[B2] %s 应为预留却 unit_file=%s" % (tag, uf))
-            continue
-        if block.get("active") != "active":
-            viol.append("[B2] %s 应为 active，实际=%s" % (tag, block.get("active") or "?"))
-            continue
-        port = inst.get("port")
-        if port and port in listening:
-            ok.append("[B3] %s 端口 %s 已监听" % (tag, port))
-        else:
-            viol.append("[B3] %s 端口 %s 未监听" % (tag, port))
-        live = block.get("liveaff") or ""
-        if not live:
-            warn.append("[B4] %s 取不到实际 affinity" % tag)
-        else:
-            try:
-                actual = expand_cpus(live)
-            except (TypeError, ValueError):
-                actual = None
-            try:
-                expect = expand_cpus(res.get("affinity"))
-            except (TypeError, ValueError):
-                expect = None
-            if actual is not None and actual == expect:
-                ok.append("[B4] %s 实际绑核 %s == 登记" % (tag, sorted(actual)))
-            else:
-                viol.append("[B4] %s 实际绑核 %s != 登记 %s"
-                            % (tag, sorted(actual) if actual else live,
-                               sorted(expect) if expect else res.get("affinity")))
-        cmd = block.get("cmd") or ""
-        m = re.search(r"-Xmx(\S+)", cmd)
-        if m:
-            if res.get("xmx") and m.group(1) == res["xmx"]:
-                ok.append("[B5] %s 堆 %s == 登记" % (tag, m.group(1)))
-            else:
-                viol.append("[B5] %s 堆 %s != 登记 %s" % (tag, m.group(1), res.get("xmx")))
-        elif cmd:
-            warn.append("[B5] %s 命令行取不到 -Xmx" % tag)
-        apc = re.search(r"-XX:ActiveProcessorCount=(\d+)", cmd)
-        if res.get("apc") is not None:
-            if apc and int(apc.group(1)) == int(res["apc"]):
-                ok.append("[B6] %s APC=%s == 登记" % (tag, apc.group(1)))
-            else:
-                viol.append("[B6] %s APC=%s != 登记 %s"
-                            % (tag, apc.group(1) if apc else "缺失", res["apc"]))
-        heap = parse_gb(res.get("xmx"))
-        has_gc = bool(re.search(r"-Xlog:gc", cmd))
-        has_roll = bool(re.search(r"-Xlog:gc[^\s]*filecount=\d+", cmd))
-        if heap is not None and heap > 10:
-            if has_gc:
-                ok.append("[B7] %s 堆 %.1fG 已开 GC 日志" % (tag, heap))
-                if not has_roll:
-                    warn.append("[B7] %s GC 日志缺 filecount 滚动上限" % tag)
-            else:
-                viol.append("[B7] %s 堆 %.1fG 但未开 GC 日志" % (tag, heap))
-        if "HeapDumpOnOutOfMemoryError" in cmd:
-            warn.append("[B8] %s 检到 HeapDumpOnOutOfMemoryError（排查后须移除）" % tag)
-    for line in probed.get("aux") or []:
-        ok.append("[B9] 附属 %s" % line)
-    return ok, warn, viol
-
-
-def connect(host_key, cfg):
-    """惰性建连：优先仓库内 announce.connect（唯一 SSH 实现），再退 paramiko。"""
-    try:
-        sys.path.insert(0, BASE)
-        from announce import connect as announce_connect  # type: ignore
-        return announce_connect(host_key)
-    except Exception:  # noqa: BLE001 —— announce 不存在或不可用时退 paramiko
-        pass
-    try:
-        import paramiko  # type: ignore
-    except ImportError as exc:
-        raise RuntimeError("无可用 SSH 通道（announce 不可导入且 paramiko 未安装）") from exc
-    ssh = (cfg or {}).get("ssh") or {}
-    cli = paramiko.SSHClient()
-    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
-    kw = {"timeout": 25, "banner_timeout": 25, "auth_timeout": 25,
-          "allow_agent": False, "look_for_keys": False}
-    try:
-        cli.connect(ssh["host"], port=ssh.get("port", 22), username=ssh["user"],
-                    password=ssh.get("password"), **kw)
-    except paramiko.BadAuthenticationType:
-        cli.connect(ssh["host"], port=ssh.get("port", 22), username=ssh["user"],
-                    key_filename=KEY_FILE, **kw)
-    return cli
-
-
-def run_probe(cli, script):
-    sin, sout, serr = cli.exec_command("bash -s", timeout=180)
-    sin.write(script)
-    sin.channel.shutdown_write()
-    return sout.read().decode("utf-8", "replace")
-
-
-def print_results(ok, warn, viol, phase, header=True):
-    if header:
-        print("\n%s--- 结果 ---%s" % (paint("", "head"), paint("", "head")))
-    for item in ok:
-        print(content(paint("[PASS]", "ok"), item))
-    for item in warn:
-        print(content(paint("[WARN]", "warn"), item))
-    for item in viol:
-        print(content(paint("[VIOLATION]", "bad"), item))
-    print("\n合计: PASS=%d  WARN=%d  VIOLATION=%d  (phase=%s)"
-          % (len(ok), len(warn), len(viol), phase))
-
-
-def content(tag, text):
-    return "%s %s" % (tag, text)
-
-
-def golden_registry():
-    return {
-        "meta": {"schema_version": "1.0", "phase_current": "P1"},
-        "hardware": {"cpu": {"p_logical_pairs": [[0, 1], [2, 3], [4, 5], [6, 7]],
-                             "os_reserved_cores": [30, 31]}},
-        "instances": [
-            {"id": "alpha", "service": "alpha.service", "dir": "/srv/alpha", "port": 25565,
-             "res": {"P1": {"status": "active", "affinity": "0-3", "apc": 4,
-                            "xmx": "8G", "gc_log": True}}},
-            {"id": "beta", "service": "beta.service", "dir": "/srv/beta", "port": 25566,
-             "res": {"P1": {"status": "active", "affinity": "4-7", "apc": 4,
-                            "xmx": "12G", "gc_log": True}}},
-        ],
-    }
-
-
-def broken_registry():
-    reg = golden_registry()
-    reg["instances"] = [
-        {"id": "alpha", "service": "alpha.service", "dir": "/srv/alpha", "port": 25565,
-         "res": {"P1": {"status": "active", "affinity": "0,2", "apc": 2,
-                        "xmx": "8G", "gc_log": True}}},
-        {"id": "beta", "service": "beta.service", "dir": "/srv/beta", "port": 25565,
-         "res": {"P1": {"status": "active", "affinity": "1,3", "apc": 2,
-                        "xmx": "40G", "gc_log": True}}},
-        {"id": "gamma", "service": "gamma.service", "dir": "/srv/gamma", "port": 25566,
-         "res": {"P1": {"status": "active", "affinity": "4-5,16-17", "apc": 3,
-                        "xmx": "8G", "gc_log": True}}},
-        {"id": "delta", "service": "delta.service", "dir": "/srv/delta", "port": 25567,
-         "res": {"P1": {"status": "active", "affinity": "30-31", "apc": 2,
-                        "xmx": "8G", "gc_log": True}}},
-    ]
-    return reg
-
-
-def selftest():
-    checks, errors = 0, []
-
-    def expect(label, cond):
-        nonlocal checks
-        checks += 1
-        print("  [%s] %s" % ("PASS" if cond else "FAIL", label))
-        if not cond:
-            errors.append(label)
-
-    expect("expand_cpus 区间+列表", expand_cpus("0-3,6") == {0, 1, 2, 3, 6})
-    expect("expand_cpus 单个整数", expand_cpus(7) == {7})
-    expect("parse_gb 12G", parse_gb("12G") == 12.0)
-    expect("parse_gb 512M", parse_gb("512M") == 0.5)
-    expect("parse_gb 1024", parse_gb("1024") == 1024.0)
-    expect("parse_gb 非数", parse_gb("n/a") is None)
-
-    ok, warn, viol = analyze_static(golden_registry(), "P1")
-    expect("合格 registry 无 VIOLATION", not viol)
-    expect("合格 registry 有 PASS 记录", len(ok) >= 4)
-    ok2, _w2, viol2 = analyze_static(broken_registry(), "P1")
-    codes = " ".join(viol2)
-    for code in ("[C1b]", "[C2]", "[C3]", "[C5]", "[C6]", "[C7]"):
-        expect("坏 registry 检出 %s" % code, code in codes)
-    expect("坏 registry 仍有 PASS 记录", len(ok2) >= 1)
-
-    script, skipped = build_probe_script(broken_registry(), "P1", True)
-    expect("探针脚本生成 4 个实例", script.count("@@INST ") == 4 and not skipped)
-    expect("探针含 unit 状态读取", "systemctl show -p UnitFileState" in script)
-    expect("探针含 /proc 绑核读取", "/proc/$pid/status" in script)
-    bad_cmds = re.search(r"(^|[;&|]\s*)(rm|mv|cp|chmod|chown|kill|reboot)\s", script)
-    expect("探针无写/破坏性命令", bad_cmds is None)
-    expect("探针无 systemctl 变更动作",
-           not re.search(r"systemctl\s+(start|stop|restart|reload|enable|disable)\b", script))
-    unsafe = {"instances": [{"id": "x", "service": "bad;rm -rf /", "dir": "/tmp",
-                             "res": {"P1": {"status": "active", "affinity": "0"}}}]}
-    _s, skipped2 = build_probe_script(unsafe, "P1", False)
-    expect("不安全 service 被拒绝拼接", skipped2 == ["x"])
-
-    raw = "\n".join([
-        "@@INST alpha", "unit_file=enabled", "active=active", "sysaff=0-3", "pid=100",
-        "cmd=/usr/bin/java -Xmx8G -XX:ActiveProcessorCount=4 -Xlog:gc*:file=gc.log,filecount=5",
-        "liveaff=0-3", "dir=ok",
-        "@@INST beta", "unit_file=enabled", "active=active", "sysaff=4-7", "pid=200",
-        "cmd=/usr/bin/java -Xmx12G -XX:ActiveProcessorCount=4 -Xlog:gc*:file=gc.log,filecount=5",
-        "liveaff=4-7", "dir=ok",
-        "@@PORTS", "0.0.0.0:25565|java", "0.0.0.0:25566|java",
-        "@@AUX", "mc-plugin-panel=active", "qq-whitelist-bot=active",
-    ])
-    probed = parse_probe(raw)
-    expect("parse_probe 实例块", set(probed["insts"]) == {"alpha", "beta"})
-    expect("parse_probe 端口", listen_ports(probed["ports"]) == {25565, 25566})
-    expect("parse_probe 附属", len(probed["aux"]) == 2)
-    okb, _wb, violb = analyze_probe(golden_registry(), "P1", probed, False)
-    expect("探针读数与登记一致", not violb)
-    expect("探针产生 PASS 记录", len(okb) >= 6)
-
-    broken_raw = raw.replace("liveaff=0-3", "liveaff=0-1")
-    _ok, _w, violab = analyze_probe(golden_registry(), "P1", parse_probe(broken_raw), False)
-    expect("绑核漂移被检出", any("[B4]" in x for x in violab))
-    return checks, errors
-
-
-def main():
-    global COLOR
-    ap = argparse.ArgumentParser(description="架构图谱一致性校验（只读）")
-    ap.add_argument("--phase", default=None, choices=["P1", "P2", "P3"])
-    ap.add_argument("--host", default="newphy")
-    ap.add_argument("--include-reserved", action="store_true")
-    ap.add_argument("--static-only", action="store_true",
-                    help="只做 registry 内部一致性校验，不连服务器")
-    ap.add_argument("--registry", default=None)
-    ap.add_argument("--config", default=None)
-    ap.add_argument("--json", action="store_true")
-    ap.add_argument("--no-color", action="store_true")
-    ap.add_argument("--selftest", action="store_true")
-    args = ap.parse_args()
-    COLOR = not args.no_color and hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
-
-    if args.selftest:
-        checks, errors = selftest()
-        if errors:
-            print("selftest FAIL (%d/%d): %s" % (len(errors), checks, "; ".join(errors)))
-            return 3
-        print("selftest PASS (%d checks)" % checks)
-        return 0
-
-    reg_path = args.registry or REGISTRY
-    if not os.path.isfile(reg_path):
-        print("registry 不存在: %s" % reg_path, file=sys.stderr)
-        return 2
-    try:
-        reg = load_json(reg_path)
-    except (ValueError, OSError) as exc:
-        print("registry 读取失败: %s" % exc, file=sys.stderr)
-        return 2
-    phase = args.phase or ((reg.get("meta") or {}).get("phase_current"))
-    if phase not in ("P1", "P2", "P3"):
-        print("无法确定 phase（meta.phase_current 缺失，请用 --phase）", file=sys.stderr)
-        return 2
-
-    ok, warn, viol = analyze_static(reg, phase)
-    skipped = []
-    if not args.static_only:
-        cfg_path = args.config or CONFIG
-        try:
-            cfg = load_json(cfg_path)
-        except (ValueError, OSError) as exc:
-            print("panel_config 读取失败: %s" % exc, file=sys.stderr)
-            return 2
-        servers = cfg.get("servers") or {}
-        if args.host not in servers:
-            print("未知 host key: %s（可选 %s）" % (args.host, sorted(servers)), file=sys.stderr)
-            return 2
-        script, skipped = build_probe_script(reg, phase, args.include_reserved)
-        try:
-            cli = connect(args.host, servers[args.host])
-        except Exception as exc:  # noqa: BLE001
-            print("[FAIL] 无法连接 %s: %r" % (args.host, exc))
-            print_results(ok, warn, viol, phase)
-            return 1
-        try:
-            raw = run_probe(cli, script)
-        finally:
-            try:
-                cli.close()
-            except Exception:  # noqa: BLE001
-                pass
-        pok, pwarn, pviol = analyze_probe(reg, phase, parse_probe(raw),
-                                          args.include_reserved)
-        ok.extend(pok)
-        warn.extend(pwarn)
-        viol.extend(pviol)
-    for sid in skipped:
-        viol.append("[S7] %s 因不安全路径未纳入实探" % sid)
-
-    if args.json:
-        print(json.dumps({
-            "tool": "verify-architecture.py", "phase": phase,
-            "host": None if args.static_only else args.host,
-            "static_only": args.static_only, "ok": ok, "warn": warn,
-            "violations": viol,
-            "counts": {"pass": len(ok), "warn": len(warn),
-                       "violation": len(viol)},
-        }, ensure_ascii=False, indent=2))
-    else:
-        print("%s=== verify-architecture ★ 只读 ===%s"
-              % (paint("", "head"), paint("", "head")))
-        print("registry: %s" % os.path.basename(reg_path))
-        print("target  : %s (phase=%s, static_only=%s, include_reserved=%s)"
-              % ("offline" if args.static_only else args.host,
-                 phase, args.static_only, args.include_reserved))
-        print_results(ok, warn, viol, phase)
-    if viol:
-        if not args.json:
-            print(paint("结论: 存在 VIOLATION，按规则0.22 须先修正再继续。", "bad"))
-        return 1
-    if not args.json:
-        print(paint("结论: 无 VIOLATION。", "ok"))
-    return 0
-
-
-if __name__ == "__main__":
-    if hasattr(sys.stdout, "reconfigure"):
-        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
-    sys.exit(main())
--- b/world-inventory-guard.sh
+++ a/world-inventory-guard.sh
@@ -1,274 +1,4 @@
 #!/usr/bin/env bash
+# TODO: implement world-inventory-guard.sh
+echo TODO
+exit 2
-# world-inventory-guard.sh —— 世界数据清点与删除检测（只读 + 只写自己的状态/日志）
-#
-# 目的：误删可能拦不住（任何进程、任何方式的 rm），但**必须立刻知道**。
-#       本脚本定期清点关键资产，与上一次对比，发现断崖式变化就报 ALERT。
-#
-# 清点对象（全是不可再生的东西）：
-#   世界区域文件数 world/**/*.mca、世界总大小、玩家资料文件数、玩家资料体积、
-#   关键文件 level.dat、插件 jar 数、远端最新世界备份的时间与大小。
-#
-# 设计要点（每条对应一个已识别的风险）：
-#   1. 除自己的状态/日志外全程只读：不动游戏文件、不重启、不 reload。
-#   2. flock -n 防重叠：上一轮没跑完就跳过本轮，避免 cron 任务堆积。
-#      （系统无 flock 时降级为不加锁，并在日志里留痕。）
-#   3. timeout 包住网络调用：rclone 卡住不会拖死本轮。
-#   4. nice 19 + ionice idle：世界涨到 TB 级时也只吃空闲 CPU/IO。
-#   5. rclone 失败 ≠ 备份过期：区分「列表失败（网络抖动）」与「真的太久没备份」，
-#      前者不报警只记录，避免一次抖动触发每 15 分钟一次的误报刷屏。
-#   6. ALERT 去重：同一原因集在 ALERT_MIN_INTERVAL_S 内只写一次，
-#      避免持续异常把日志刷爆（监控自己刷爆日志本身就是事故）。
-#   7. 状态文件原子写：先写 .tmp 再 mv，避免中断留下半个基线导致下轮误判。
-#   8. 路径不存在 = 报警：绝不静默计 0，否则「目录没了」与「文件真没了」不可区分。
-#
-# 用法：
-#   world-inventory-guard.sh --dry-run    # 只计算与打印，不写任何文件
-#   world-inventory-guard.sh --baseline   # 建立基线，不报警（首次部署）
-#   world-inventory-guard.sh --baseline --force  # 关键路径缺失也强制建基线
-#   world-inventory-guard.sh              # 正常清点（cron 用）
-#
-# 可用环境变量覆盖（便于离线自测）：
-#   MC_DIR STATE_DIR RCLONE_REMOTE BACKUP_MAX_AGE_H ALERT_MIN_INTERVAL_S
-#
-# 部署（需批次 + 写锁 + 服主验收）：
-#   install -m 755 world-inventory-guard.sh /opt/world-inventory-guard.sh
-#   /opt/world-inventory-guard.sh --baseline
-#   ( crontab -l; echo "*/15 * * * * /opt/world-inventory-guard.sh" ) | crontab -
-# 回滚：
-#   crontab -l | grep -v world-inventory-guard | crontab -
-#   rm -f /opt/world-inventory-guard.sh
-
-set -u
-export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
-export LC_ALL=C
-
-MC_DIR="${MC_DIR:-/data/mcserver}"
-STATE_DIR="${STATE_DIR:-/data/world-backups}"
-STATE="${STATE_DIR}/inventory.state"
-LOG="${STATE_DIR}/inventory.log"
-ALERT="${STATE_DIR}/ALERT.log"
-ALERT_STAMP="${STATE_DIR}/ALERT.stamp"
-LOCK="${STATE_DIR}/inventory.lock"
-RCLONE_REMOTE="${RCLONE_REMOTE-ros:0819}"
-BACKUP_MAX_AGE_H="${BACKUP_MAX_AGE_H:-30}"
-ALERT_MIN_INTERVAL_S="${ALERT_MIN_INTERVAL_S:-3600}"
-BACKUP_RE="${BACKUP_RE:-worlds_[0-9]{8}_[0-9]{6}\.tar\.gz$}"
-BACKUP_CMD_TIMEOUT="${BACKUP_CMD_TIMEOUT:-30}"
-
-MODE="run"
-FORCE=0
-while [ $# -gt 0 ]; do
-    case "$1" in
-        --dry-run)  MODE="dry" ;;
-        --baseline) MODE="baseline" ;;
-        --force)    FORCE=1 ;;
-        -h|--help)
-            sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'
-            exit 0 ;;
-        *)
-            echo "用法: $0 [--dry-run|--baseline [--force]]" >&2
-            exit 3 ;;
-    esac
-    shift
-done
-
-have() { command -v "$1" >/dev/null 2>&1; }
-
-# ---------- 0. 防重叠（dry-run 不加锁，避免干扰生产轮次）----------
-if [ "${MODE}" != "dry" ]; then
-    if ! mkdir -p "${STATE_DIR}" 2>/dev/null; then
-        echo "[FATAL] 无法创建状态目录: ${STATE_DIR}" >&2
-        exit 3
-    fi
-    if have flock; then
-        exec 9>"${LOCK}"
-        if ! flock -n 9; then
-            exit 0          # 上一轮还在跑，静默跳过
-        fi
-    else
-        echo "WARN flock 不可用，本轮不加锁" >> "${LOG}" 2>/dev/null || true
-    fi
-fi
-
-ts=$(date '+%Y-%m-%dT%H:%M:%S')
-
-# ---------- 1. 清点（全部只读；nice/ionice 压到最低优先级）----------
-run_low() {
-    if have nice; then
-        if have ionice; then
-            nice -n 19 ionice -c3 "$@" 2>/dev/null
-        else
-            nice -n 19 "$@" 2>/dev/null
-        fi
-    elif have ionice; then
-        ionice -c3 "$@" 2>/dev/null
-    else
-        "$@" 2>/dev/null
-    fi
-}
-
-count_files() { run_low "$@" | wc -l | tr -d ' '; }
-dir_kb() { run_low du -sk "$1" | awk 'NR==1{print $1}'; }
-
-WORLD_DIR="${MC_DIR}/world"
-# 本机真实布局是 world/players/；原版布局 world/playerdata/ 作为兼容回退。
-if [ -d "${WORLD_DIR}/players" ]; then
-    PLAYERS_DIR="${WORLD_DIR}/players"
-elif [ -d "${WORLD_DIR}/playerdata" ]; then
-    PLAYERS_DIR="${WORLD_DIR}/playerdata"
-else
-    PLAYERS_DIR="${WORLD_DIR}/players"
-fi
-STATS_DIR="${PLAYERS_DIR}/stats"
-ADV_DIR="${PLAYERS_DIR}/advancements"
-[ -d "${STATS_DIR}" ] || STATS_DIR="${WORLD_DIR}/stats"
-[ -d "${ADV_DIR}" ] || ADV_DIR="${WORLD_DIR}/advancements"
-PLUGINS_DIR="${MC_DIR}/plugins"
-
-missing_paths=""
-for p in "${WORLD_DIR}" "${WORLD_DIR}/level.dat" "${PLAYERS_DIR}" "${PLUGINS_DIR}"; do
-    [ -e "${p}" ] || missing_paths="${missing_paths}${p} "
-done
-
-mca=0; world_kb=0; pd=0; st=0; adv=0; players_kb=0; jars=0; lvl=0
-[ -d "${WORLD_DIR}" ] && mca=$(count_files find "${WORLD_DIR}" -type f -name '*.mca')
-[ -d "${WORLD_DIR}" ] && world_kb=$(dir_kb "${WORLD_DIR}")
-[ -d "${PLAYERS_DIR}" ] && pd=$(count_files find "${PLAYERS_DIR}" -type f)
-[ -d "${PLAYERS_DIR}" ] && players_kb=$(dir_kb "${PLAYERS_DIR}")
-[ -d "${STATS_DIR}" ] && st=$(count_files find "${STATS_DIR}" -type f -name '*.json')
-[ -d "${ADV_DIR}" ] && adv=$(count_files find "${ADV_DIR}" -type f -name '*.json')
-[ -d "${PLUGINS_DIR}" ] && jars=$(count_files find "${PLUGINS_DIR}" -maxdepth 1 -type f -name '*.jar')
-[ -f "${WORLD_DIR}/level.dat" ] && lvl=1
-for n in mca world_kb pd st adv players_kb jars; do
-    eval "v=\${$n}"
-    case "$v" in ''|*[!0-9]*) eval "$n=0" ;; esac
-done
-
-# ---------- 2. 远端备份：区分「失败」与「过期」 ----------
-newest="NONE"; age_h=-1; rclone_ok=0
-if [ -n "${RCLONE_REMOTE}" ] && have rclone; then
-    if have timeout; then
-        rclone_out=$(timeout "${BACKUP_CMD_TIMEOUT}" rclone lsl "${RCLONE_REMOTE}" 2>/dev/null)
-        rclone_rc=$?
-    else
-        rclone_out=$(rclone lsl "${RCLONE_REMOTE}" 2>/dev/null)
-        rclone_rc=$?
-    fi
-    if [ "${rclone_rc}" -eq 0 ]; then
-        rclone_ok=1
-        newest_line=$(printf '%s\n' "${rclone_out}" \
-            | grep -E "${BACKUP_RE}" | sort -k4 | tail -1)
-        if [ -n "${newest_line}" ]; then
-            newest=$(printf '%s\n' "${newest_line}" | awk '{print $4}')
-            newest_bytes=$(printf '%s\n' "${newest_line}" | awk '{print $1}')
-            dt=$(printf '%s\n' "${newest_line}" | awk '{print $2" "$3}' | cut -d. -f1)
-            bts=$(date -d "${dt}" +%s 2>/dev/null \
-                || date -j -f "%Y-%m-%d %H:%M:%S" "${dt}" +%s 2>/dev/null \
-                || echo "")
-            if [ -n "${bts}" ]; then
-                age_h=$(( ( $(date +%s) - bts ) / 3600 ))
-            fi
-        else
-            rclone_ok=2      # 列表成功但没有任何 world 备份 —— 严重
-        fi
-    fi
-fi
-
-line="${ts},mca=${mca},world_kb=${world_kb},playerdata=${pd},players_kb=${players_kb},stats=${st},advancements=${adv},jars=${jars},level_dat=${lvl},rclone_ok=${rclone_ok},backup=${newest},backup_age_h=${age_h}"
-
-# ---------- 3. 与上一轮基线比对 ----------
-reasons=""
-prev_exists=0
-if [ -f "${STATE}" ]; then
-    prev_exists=1
-    prev=$(cat "${STATE}")
-    getn() {
-        printf '%s\n' "${prev}" | awk -F, -v k="$1" '{
-            for (i = 1; i <= NF; i++) { split($i, a, "="); if (a[1] == k) { print a[2]; exit } }
-        }'
-    }
-    check_drop() {   # $1=键 $2=当前 $3=阈值百分比 $4=中文名
-        old=$(getn "$1")
-        case "${old}" in ''|*[!0-9]*) return 0 ;; esac
-        if [ "${old}" -gt 0 ] && [ "$2" -lt "${old}" ]; then
-            drop=$(( (old - $2) * 100 / old ))
-            [ "${drop}" -ge "$3" ] && \
-                reasons="${reasons}$4 从 ${old} 降到 $2 (下降 ${drop}%); "
-        fi
-    }
-    check_drop mca "${mca}" 2 "区域文件数"
-    check_drop playerdata "${pd}" 5 "玩家数据文件"
-    check_drop jars "${jars}" 2 "插件 jar"
-    check_drop world_kb "${world_kb}" 5 "世界体积KB"
-    check_drop players_kb "${players_kb}" 10 "玩家资料体积KB"
-    [ "${lvl}" -eq 0 ] && reasons="${reasons}level.dat 不见了; "
-    [ -n "${missing_paths}" ] && reasons="${reasons}关键路径不存在: ${missing_paths}; "
-    if [ "${rclone_ok}" -eq 1 ] && [ "${age_h}" -ge 0 ] \
-        && [ "${age_h}" -gt "${BACKUP_MAX_AGE_H}" ]; then
-        reasons="${reasons}最新世界备份距今 ${age_h} 小时 (>${BACKUP_MAX_AGE_H}h); "
-    fi
-    [ "${rclone_ok}" -eq 2 ] && reasons="${reasons}远端没有任何 world 备份; "
-fi
-
-warn=""
-[ "${rclone_ok}" -eq 0 ] && warn="rclone 列表失败/超时/未配置（本条不报警，仅记录）"
-
-# ---------- 4. 输出与落盘 ----------
-if [ "${MODE}" = "dry" ]; then
-    echo "=== DRY-RUN（不写任何文件）==="
-    echo "CSV: ${line}"
-    echo "关键路径缺失: ${missing_paths:-（无）}"
-    echo "ALERT 原因: ${reasons:-（无）}"
-    echo "基线文件存在: $([ -f "${STATE}" ] && echo 是 || echo 否)"
-    echo "远端备份: ${newest}（age_h=${age_h}, rclone_ok=${rclone_ok}, bytes=${newest_bytes:-0}）"
-    [ -n "${warn}" ] && echo "提示: ${warn}"
-    exit 0
-fi
-
-printf '%s\n' "${line}" >> "${LOG}"
-
-if [ "${MODE}" = "baseline" ]; then
-    if [ -n "${missing_paths}" ] && [ "${FORCE}" -ne 1 ]; then
-        echo "[REFUSE] 关键路径不存在，拒绝把 0 写成基线：${missing_paths}" >&2
-        echo "         确认无误后可加 --force；否则先修路径再建基线。" >&2
-        exit 3
-    fi
-    printf '%s\n' "${line}" > "${STATE}.tmp" && mv -f "${STATE}.tmp" "${STATE}"
-    [ -n "${missing_paths}" ] && \
-        echo "[WARN] --force 建基线，缺失路径已写入基线：${missing_paths}" >&2
-    echo "[${ts}] 已建立基线（不报警）"
-    exit 0
-fi
-
-printf '%s\n' "${line}" > "${STATE}.tmp" && mv -f "${STATE}.tmp" "${STATE}"
-[ -n "${warn}" ] && printf '[%s] WARN %s\n' "${ts}" "${warn}" >> "${LOG}"
-[ -n "${warn}" ] && have logger && logger -t world-guard "WARN ${warn}" 2>/dev/null || true
-
-if [ "${prev_exists}" -eq 0 ] && [ -z "${reasons}" ]; then
-    printf '[%s] NOTE 首次运行无基线；建议执行 --baseline\n' "${ts}" >> "${LOG}"
-    exit 0
-fi
-
-if [ -n "${reasons}" ]; then
-    now_epoch=$(date +%s)
-    digest=$(printf '%s' "${reasons}" | cksum | awk '{print $1}')
-    last_epoch=0
-    if [ -f "${ALERT_STAMP}" ]; then
-        IFS='|' read -r last_epoch _last_hash < "${ALERT_STAMP}" || true
-    fi
-    case "${last_epoch}" in ''|*[!0-9]*) last_epoch=0 ;; esac
-    if [ $(( now_epoch - last_epoch )) -ge "${ALERT_MIN_INTERVAL_S}" ]; then
-        msg="[${ts}] ALERT world-guard: ${reasons} | 当前: ${line}"
-        printf '%s\n' "${msg}" >> "${ALERT}"
-        printf '%s|%s\n' "${now_epoch}" "${digest}" > "${ALERT_STAMP}.tmp" \
-            && mv -f "${ALERT_STAMP}.tmp" "${ALERT_STAMP}"
-        have logger && logger -t world-guard "${msg}" 2>/dev/null || true
-        echo "${msg}"
-    else
-        printf '[%s] ALERT suppressed (%.0fs<interval, digest=%s): %s\n' \
-            "${ts}" "$(( now_epoch - last_epoch ))" "${digest}" "${reasons}" >> "${LOG}"
-    fi
-    exit 2
-fi
-
-exit 0
```

## 7. 范围与风险

- 测试文件未改；无新增/删除文件。
- 标为“额外（已说明）”的文件需在评审时核对理由；未说明的额外文件会直接判失败。
````

