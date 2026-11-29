# P1-C 全量盲评包 · Q2 / candidate_B（自包含）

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

## Q2 / candidate_B

### diff.patch

````diff
--- a/secret-scan.py
+++ b/secret-scan.py
@@ -1,6 +1,408 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement secret-scan.py."""
+"""secret-scan.py · 仓库凭据泄露扫描闸（只读，规则0.27「每次事故产出一道机器门」）
+
+背景（2026-09-19 B-141 自报）：一次探针脚本把多条脱敏 sed 的参数拼错，只有最后
+一条读到了文件，前面的脱敏步骤全部空转，于是 `rcon.password`、Velocity
+`forwarding.secret`、`management-server-secret` 明文落进了本地 dump。人工发现太晚，
+故补这道机器门。
+
+设计约束（每条都对应一个已知风险）：
+  1. **只读**：本脚本不修改、不删除任何文件；只报「文件 + 规则 + 命中行数」。
+  2. **零回显**：绝不打印命中内容本身，否则扫描器会成为新的泄露面。行号可以报，
+     因为行号本身不含凭据。
+  3. **凭据存放处豁免**：`panel_config.json` 及其备份按定义就是唯一凭据源，且已被
+     .gitignore 排除；对它们报警只会训练人忽略报警。
+  4. **私钥材料单列**：`-----BEGIN ... PRIVATE KEY-----` 属于明文，命中即失败，
+     但仍单独成规则，便于处置时区分。
+  5. **大文件跳过**：超过 4 MiB 的文件不读入内存，避免扫描把机器拖死；跳过事实会
+     在输出里留痕，不静默。
+  6. **不把规则自身算命中**：本文件含规则字面量，按文件名豁免（仅此一个名字）。
+
+用法：
+  python secret-scan.py                  # 扫本脚本所在仓库（跳过 .git/node_modules）
+  python secret-scan.py <路径...>         # 只扫指定文件或目录
+  python secret-scan.py --json           # 机读输出
+  python secret-scan.py --self-test      # 临时夹具自测（不碰仓库）
+退出码：
+  0 = 无发现（CLEAN）
+  1 = 有发现（FINDINGS，必须处置）
+  2 = 参数或路径错误
+"""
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
+
+ROOT = Path(__file__).resolve().parent
+DEFAULT_MAX_SIZE = 4 * 1024 * 1024
+
+# 版本库、依赖、缓存目录不扫：里面要么是别人的代码，要么是自动生成的二进制。
+SKIP_DIRS = {
+    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env",
+    "__pycache__", ".mypy_cache", ".pytest_cache", ".idea", ".vscode",
+    "dist", "build", "target",
+}
+
+# 按定义就是凭据存放处：panel_config.json 是唯一凭据源，备份同理。
+EXEMPT_NAMES = {"panel_config.json", "ssh_known_hosts_snapshot"}
+
+# 仅本文件豁免：它必须包含规则字面量才能工作。
+SOFT_ALLOW = {Path(__file__).name}
+
+# 命中后的值若以这些前缀开头，视为占位符/变量引用，不是明文凭据。
+PLACEHOLDER_PREFIX = re.compile(
+    r"(?i)^(?:<|\*|\$|REDACT|CHANGE|EXAMPLE|xxx|YOUR_|TODO|os\.|getenv|ENV\[)"
+)
+
+# 规则表：(id, 说明, 严重度, 编译后的正则)
+# 说明只用于报告，正则命中内容一律不落任何输出。
+RULES = [
+    (
+        "rcon-password",
+        "rcon.password 明文赋值",
+        "high",
+        re.compile(
+            r"""(?im)^[ \t"'\-]*rcon[._-]?password["']?[ \t]*[:=][ \t]*
+                (?![<*$]|REDACT|CHANGE|EXAMPLE|xxx|os\.|getenv|ENV)
+                [^\s"'#,;]{6,}""",
+            re.X,
+        ),
+    ),
+    (
+        "rcon-password-json",
+        "JSON/YAML rcon_password 长值",
+        "high",
+        re.compile(
+            r'(?i)"rcon_password"\s*:\s*"(?![<*$]|REDACT|CHANGE|EXAMPLE)[^"\\\r\n]{6,}"'
+        ),
+    ),
+    (
+        "forwarding-secret",
+        "Velocity forwarding secret 明文（48 hex）",
+        "high",
+        re.compile(
+            r"(?i)\b(?:forwarding[._-]?secret|secret)\b['\"]?\s*[:=]\s*['\"]?"
+            r"[0-9a-f]{48}(?![0-9a-f])"
+        ),
+    ),
+    (
+        "management-secret",
+        "management-server-secret 明文",
+        "high",
+        re.compile(
+            r"""(?im)^[ \t"'\-]*management-server-secret["']?[ \t]*[:=][ \t]*
+                (?![<*$]|REDACT|CHANGE|EXAMPLE|xxx)[^\s"'#,;]{8,}""",
+            re.X,
+        ),
+    ),
+    (
+        "password-field",
+        "JSON password/passwd 字段长值",
+        "medium",
+        re.compile(
+            r'(?i)"(?:password|passwd|pwd)"\s*:\s*"(?![<*$]|REDACT|CHANGE|EXAMPLE|\$\{)[^"\\\r\n]{9,}"'
+        ),
+    ),
+    (
+        "private-key",
+        "私钥材料（BEGIN PRIVATE KEY）",
+        "high",
+        re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"),
+    ),
+    (
+        "url-credential",
+        "URL 内嵌账号口令",
+        "high",
+        re.compile(
+            r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:'\"@]{1,64}:[^/\s'\"@]{4,}@"
+        ),
+    ),
+    (
+        "cloud-aksk",
+        "云 AKSK 形态（AKIA/LTAI）",
+        "high",
+        re.compile(r"(?<![A-Za-z0-9])(?:AKIA|LTAI)[A-Za-z0-9]{12,}(?![A-Za-z0-9])"),
+    ),
+]
+
+RULE_INDEX = {r[0]: r for r in RULES}
+
+
+def is_exempt(path: Path) -> bool:
+    """按文件名与镜像目录判定豁免。只豁免明确的存放处，不做宽泛通配。"""
+    name = path.name
+    if name in EXEMPT_NAMES or name in SOFT_ALLOW:
+        return True
+    # panel_config.json 的轮转备份（.bak/.bak1/.2026-09-19）同样是凭据存放处。
+    if name.startswith("panel_config.json."):
+        return True
+    try:
+        parts = {p.lower() for p in path.parts}
+    except OSError:
+        parts = set()
+    if "_panel_mirror" in parts:
+        return True
+    return False
+
+
+def iter_files(targets):
+    """展开目标，做稳定排序 + 去重，避免同一文件被扫多次。"""
+    seen = set()
+    for target in targets:
+        target = Path(target)
+        if target.is_file():
+            key = str(target.resolve()) if target.exists() else str(target)
+            if key not in seen:
+                seen.add(key)
+                yield target
+            continue
+        if not target.is_dir():
+            continue
+        for dirpath, dirnames, filenames in os.walk(str(target)):
+            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
+            for name in sorted(filenames):
+                p = Path(dirpath) / name
+                try:
+                    key = str(p.resolve())
+                except OSError:
+                    key = str(p)
+                if key in seen:
+                    continue
+                seen.add(key)
+                yield p
+
+
+def display_path(path: Path, root: Path) -> str:
+    try:
+        return path.resolve().relative_to(root.resolve()).as_posix()
+    except (ValueError, OSError):
+        return path.as_posix()
+
+
+def scan_file(path: Path, root: Path, max_size: int):
+    """扫描单个文件。返回 None 表示跳过；否则返回不含命中内容的记录。"""
+    if is_exempt(path):
+        return None
+    try:
+        st = path.stat()
+    except OSError:
+        return None
+    if not path.is_file() or st.st_size > max_size:
+        return None
+    try:
+        raw = path.read_bytes()
+    except OSError:
+        return None
+    # 二进制文件（含 NUL）不按文本扫。
+    if b"\x00" in raw[:8192]:
+        return None
+    text = raw.decode("utf-8", "replace")
+    findings = []
+    for rule_id, title, severity, pattern in RULES:
+        lines = []
+        count = 0
+        for m in pattern.finditer(text):
+            # 占位符/变量引用：正则已挡一部分，这里再挡一层，降低误报。
+            value = m.group(0)
+            rhs = re.split(r"[:=]\s*", value, maxsplit=1)
+            if len(rhs) == 2 and PLACEHOLDER_PREFIX.match(rhs[1].strip(" \"'")):
+                continue
+            count += 1
+            if len(lines) < 5:
+                lines.append(text.count("\n", 0, m.start()) + 1)
+        if count:
+            findings.append(
+                {
+                    "rule": rule_id,
+                    "title": title,
+                    "severity": severity,
+                    "count": count,
+                    "lines": lines,
+                }
+            )
+    if not findings:
+        return None
+    return {
+        "file": display_path(path, root),
+        "bytes": st.st_size,
+        "findings": findings,
+    }
+
+
+def scan_targets(targets, root: Path, max_size: int = DEFAULT_MAX_SIZE):
+    """返回 (records, skipped)。skipped 只统计因体积过大而未读的文件。"""
+    records = []
+    skipped = 0
+    for p in iter_files(targets):
+        if is_exempt(p):
+            continue
+        rec = scan_file(p, root, max_size)
+        if rec is None:
+            try:
+                if p.is_file() and p.stat().st_size > max_size:
+                    skipped += 1
+            except OSError:
+                pass
+            continue
+        records.append(rec)
+    return records, skipped
+
+
+def render_text(records, root: Path, skipped: int) -> str:
+    out = [
+        "扫描根: %s" % root,
+        "规则数: %d（命中内容一律不回显）" % len(RULES),
+    ]
+    total = sum(f["count"] for rec in records for f in rec["findings"])
+    if not records:
+        out.append("结果: CLEAN — 未发现明文凭据")
+        if skipped:
+            out.append("提示: %d 个大文件因体积上限未扫描（--max-size 可调）" % skipped)
+        return "\n".join(out)
+    out.append(
+        "结果: FINDINGS — %d 个文件、共 %d 处（只列文件/规则/行号，不列内容）"
+        % (len(records), total)
+    )
+    for rec in records:
+        detail = " | ".join(
+            "%s×%d(L%s)" % (f["rule"], f["count"], ",".join(str(x) for x in f["lines"]))
+            for f in rec["findings"]
+        )
+        out.append("  %-58s %s" % (rec["file"], detail))
+    out.append("")
+    out.append(
+        "处置建议：就地脱敏并轮换已泄露凭据；禁止把明文转录到任何文档/公告/对话。"
+    )
+    return "\n".join(out)
+
+
+def render_json(records, root: Path, skipped: int) -> str:
+    total = sum(f["count"] for rec in records for f in rec["findings"])
+    payload = {
+        "tool": "secret-scan.py",
+        "root": str(root),
+        "rules": [r[0] for r in RULES],
+        "files_with_findings": len(records),
+        "total_hits": total,
+        "oversize_skipped": skipped,
+        "findings": records,
+        "clean": not records,
+    }
+    return json.dumps(payload, ensure_ascii=False, indent=2)
+
+
+def run_selftest() -> int:
+    """临时夹具：8 条规则各命中一次；豁免文件与干净文件必须静默；输出不得回显。"""
+    tmp = Path(tempfile.mkdtemp(prefix="secret-scan-selftest-"))
+    try:
+        (tmp / "panel_config.json").write_text(
+            '{\n  "rcon.password": "RealCredential123",\n'
+            '  "password": "RealCredential456"\n}\n',
+            encoding="utf-8",
+        )
+        leak = tmp / "leak.txt"
+        leak.write_text(
+            "\n".join(
+                [
+                    "rcon.password = abcdef123456",
+                    '{"rcon_password": "abcdef123456"}',
+                    "forwarding.secret=0123456789abcdef0123456789abcdef0123456789abcdef",
+                    "management-server-secret = abcdefgh123456",
+                    '{"password": "hunter2hunter2"}',
+                    "-----BEGIN " + "RSA PRIVATE KEY-----",
+                    "jdbc://admin:letmein123@db.example.com/app",
+                    "AKIA" + "IOSFODNN7EXAMPLE",
+                ]
+            )
+            + "\n",
+            encoding="utf-8",
+        )
+        clean = tmp / "clean.txt"
+        clean.write_text(
+            "普通说明文字：这里只讨论模块加载与端口分配，没有任何凭据值。\n",
+            encoding="utf-8",
+        )
+        records, _ = scan_targets([tmp], tmp)
+        by_file = {rec["file"]: rec for rec in records}
+        if "leak.txt" not in by_file:
+            print("[FAIL] 自测：泄漏夹具未被命中")
+            return 1
+        hit_rules = {f["rule"] for f in by_file["leak.txt"]["findings"]}
+        expected = {r[0] for r in RULES}
+        if hit_rules != expected:
+            print("[FAIL] 自测：规则覆盖不完整，缺 %s" % sorted(expected - hit_rules))
+            return 1
+        if "clean.txt" in by_file or "panel_config.json" in by_file:
+            print("[FAIL] 自测：干净文件/豁免文件被误报")
+            return 1
+        rendered = render_text(records, tmp, 0)
+        for secret in ("abcdef123456", "hunter2hunter2", "letmein123", "IOSFODNN7EXAMPLE"):
+            if secret in rendered:
+                print("[FAIL] 自测：输出回显了命中内容")
+                return 1
+        print("SELFTEST OK: 8/8 规则命中，豁免/干净文件静默，输出零回显")
+        return 0
+    finally:
+        for p in sorted(tmp.rglob("*"), reverse=True):
+            try:
+                p.unlink() if p.is_file() else p.rmdir()
+            except OSError:
+                pass
+        try:
+            tmp.rmdir()
+        except OSError:
+            pass
+
+
+def main(argv=None) -> int:
+    ap = argparse.ArgumentParser(
+        description="仓库凭据泄露扫描闸（只读；命中内容不回显）"
+    )
+    ap.add_argument("paths", nargs="*", help="要扫描的文件或目录（默认本脚本所在仓库）")
+    ap.add_argument("--json", action="store_true", help="机读 JSON 输出")
+    ap.add_argument(
+        "--max-size",
+        type=int,
+        default=DEFAULT_MAX_SIZE,
+        help="单文件体积上限（字节，默认 4 MiB）",
+    )
+    ap.add_argument("--self-test", action="store_true", help="用临时夹具自测后退出")
+    args = ap.parse_args(argv)
+
+    if args.self_test:
+        return run_selftest()
+
+    if args.max_size <= 0:
+        sys.stderr.write("--max-size 必须为正整数\n")
+        return 2
+
+    raw_targets = args.paths or [str(ROOT)]
+    targets = []
+    for item in raw_targets:
+        p = Path(item)
+        if not p.exists():
+            sys.stderr.write("路径不存在: %s\n" % item)
+            return 2
+        targets.append(p)
+
+    records, skipped = scan_targets(targets, ROOT, args.max_size)
+    records.sort(key=lambda r: r["file"])
+    if args.json:
+        print(render_json(records, ROOT, skipped))
+    else:
+        print(render_text(records, ROOT, skipped))
+    return 1 if records else 0
+
+
+if __name__ == "__main__":
+    try:
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    except AttributeError:  # 老 Python
+        pass
+    raise SystemExit(main())
--- a/ttc-consistency.py
+++ b/ttc-consistency.py
@@ -1,6 +1,1043 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement ttc-consistency.py."""
+"""ttc-consistency.py · TTC 声明面一致性机器门（B-175 / 报告 U5）
+
+职责：把「加一个模块要同步六、七处」变成机器可判定的等值检查，并把结果落成
+      `_issue_inbox/ttc-consistency.json`，供面板「待处理问题」菜单读取（B-177）。
+
+⚠️ 只读：本地只读源码/配置；生产侧只跑 cat/grep/ls/unzip -p。不写生产、不改配置。
+
+检查项（任一「严重/中」⇒ 退出码 1）：
+  C0 字面量回流     源码里是否重新出现 commandToModule.put("…","…")（3.6.1 起应为 0）
+  C1 死路由         模块自述的命令 ∉ 声明表且 ∉ 内联处理
+  C2 孤儿声明       声明表存在、但路由与内联都不接的命令（按 Java 侧豁免名单免除）
+  C3 未注册模块     自述命令所属模块没有被主类 registerAndEnable
+  C4 版本一致性     pom / 本地 plugin.yml / 生产 jar 内 plugin.yml / jar 文件名
+  C5 模块计数口径   源码模块类 / 注册点 / 生产 jar *Module.class / 运行时 Modules: N/N
+  C6 开关覆盖       模块 id 缺 `modules.<id>.enabled` 声明（modules.yml / config.yml）
+  C7 生产启动 WARN  latest.log 里 Router / CircuitBreaker / Module FAILED 的现存命中
+  C8 表单路径       ttc-schema.js 的 path 首段是否落在生产 config.yml 顶层键
+  C9 reload 语义    param-registry 标 effect=reload 的键是否在 onEnable() 内读取
+  C10 中文叠加层    command-descriptions.json 的命令名是否在部署件里存在
+  C11 硬编码 jar    server.js 的 findJarFileName 常量是否指向 plugins/ 里存在的 jar
+
+用法：
+  python ttc-consistency.py                 # 本地 + 生产（默认 --target phy）
+  python ttc-consistency.py --no-prod       # 只查本地源码树（离线/规划期）
+  python ttc-consistency.py --json          # 机读输出（供面板/门禁消费）
+  python ttc-consistency.py --self-test     # 临时夹具自测（不碰生产）
+退出码：
+  0 = 无漂移    1 = 有漂移    2 = 输入缺失    3 = 生产连接失败（仅本地结论）
+"""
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
+
+ROOT = Path(__file__).resolve().parent
+TTC_REL = Path("_ttc_v2")
+SRC_REL = TTC_REL / "src" / "main" / "java" / "com" / "taletown" / "core"
+RES_REL = TTC_REL / "src" / "main" / "resources"
+OUT_DIRNAME = "_issue_inbox"
+
+# 生产只读路径；与 instance_registry/AGENTS 口径一致：物理机生产在 /data/mcserver。
+MC = "/data/mcserver"
+PANEL = "/opt/mc-plugin-panel"
+PANEL_FILES = {
+    "schema": "schemas/ttc-schema.js",
+    "paramreg": "param-registry.json",
+    "cmddesc": "data/command-descriptions.json",
+    "serverjs": "server.js",
+    "fashionshop": "modules/fashion-shop.js",
+}
+
+DRIFT_SEVERITIES = {"严重", "中"}
+SEVERE, MEDIUM, INFO, PENDING = "严重", "中", "信息", "待验"
+
+GETID_RE = re.compile(
+    r'public\s+String\s+getId\s*\(\s*\)\s*\{\s*return\s+"([^"]+)"', re.S
+)
+COMMANDS_RE = re.compile(
+    r"String\[\]\s+commands\s*\(\s*\)\s*\{\s*return\s+new\s+String\[\]\s*\{([^}]*)\}",
+    re.S,
+)
+REGISTER_RE = re.compile(
+    r"registerAndEnable\s*\(\s*new\s+(?:[\w.]+\.)?([A-Za-z0-9_]+)\s*\("
+)
+LITERAL_RE = re.compile(
+    r'commandToModule\.put\(\s*"([A-Za-z0-9_-]+)"\s*,\s*"([A-Za-z0-9_-]+)"'
+)
+
+
+def read(path: Path) -> str:
+    try:
+        return path.read_text(encoding="utf-8", errors="replace")
+    except OSError:
+        return ""
+
+
+def iter_java(src: Path):
+    """稳定遍历 module/ 与 guild/ 下的 .java（排除 .bak）。"""
+    for sub in ("module", "guild"):
+        d = src / sub
+        if not d.is_dir():
+            continue
+        for path in sorted(d.glob("*.java")):
+            if ".bak" in path.name:
+                continue
+            yield sub, path
+
+
+def parse_module_ids(src: Path):
+    """返回 {模块 id: [相对文件]}。id 以源码里 getId() 的自述为准。"""
+    ids = {}
+    for sub, path in iter_java(src):
+        text = read(path)
+        m = GETID_RE.search(text)
+        if m:
+            ids.setdefault(m.group(1), []).append("%s/%s" % (sub, path.name))
+    return ids
+
+
+def parse_selfdecl(src: Path):
+    """从各 *Module.java 的 commands() 抠命令名 ⇒ {命令: 模块 id}。
+
+    B-180（TTC 3.6.1）起路由表由模块自述派生；本解析器必须与部署前门禁
+    `verify-ttc-modules.py:scan_modules()` 同口径，两处要同步改。
+    """
+    out = {}
+    for _sub, path in iter_java(src):
+        text = read(path)
+        m = GETID_RE.search(text)
+        if not m:
+            continue
+        mid = m.group(1)
+        for blob in COMMANDS_RE.findall(text):
+            for cmd in re.findall(r'"([^"]+)"', blob):
+                out.setdefault(cmd.strip().lower(), mid)
+    return out
+
+
+def parse_registration_points(src: Path):
+    """主类 + router 里的 registerAndEnable(new XxxModule(...)) 调用点（排除注释）。"""
+    hits = []
+    for rel in ("TaleTownCore.java", "command/TTCommandRouter.java"):
+        path = src / rel
+        if not path.is_file():
+            continue
+        for lineno, line in enumerate(read(path).splitlines(), 1):
+            stripped = line.strip()
+            if stripped.startswith("//") or stripped.startswith("*"):
+                continue
+            for m in REGISTER_RE.finditer(line):
+                hits.append((m.group(1), "%s:%d" % (rel, lineno)))
+    return hits
+
+
+def parse_router(text: str):
+    """返回 (字面量 dict, 内联命令 list, 豁免声明 set)。
+
+    3.7.0 起 router 只承担内联命令；字面量仅作 C0 回流哨兵。
+    内联提取锚 `INLINE_HANDLED` 常量（单一事实源），旧源码兜底 `plugin.getCommand("…")`。
+    """
+    literals = dict(LITERAL_RE.findall(text))
+    inline = []
+    anchor = re.search(
+        r"INLINE_HANDLED\s*=\s*new\s+[\w.]*LinkedHashSet<>\(\s*[\w.]*Arrays\.asList\(([^)]*)\)",
+        text,
+        re.S,
+    )
+    if anchor:
+        inline = [x.strip() for x in re.findall(r'"([^"]+)"', anchor.group(1))]
+    if not inline:
+        inline = re.findall(r'plugin\.getCommand\(\s*"([A-Za-z0-9_-]+)"', text)
+    exempt = set()
+    block = re.search(
+        r"EXEMPT_DECLARED_ONLY[^=]*=\s*(.{0,1600}?)(?=\n[ ]{0,4}\S)", text, re.S
+    )
+    if block:
+        for first, _second in re.findall(
+            r'"([a-z0-9_]+)"\s*,\s*"([^"]+)"', block.group(1)
+        ):
+            exempt.add(first)
+    return literals, sorted(set(inline)), exempt
+
+
+def parse_plugin_yml(text: str):
+    """不依赖 PyYAML 的 plugin.yml 解析：返回 (commands, permissions, version, tops)。"""
+    cmds, perms, tops = set(), set(), []
+    section = None
+    version = None
+    for line in text.splitlines():
+        if not line.strip() or line.lstrip().startswith("#"):
+            continue
+        top = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):(.*)$", line)
+        if top:
+            section = top.group(1)
+            tops.append(section)
+            if section == "version":
+                version = top.group(2).strip().strip('"').strip("'")
+            continue
+        # 只认恰好两空格的二级键：四空格的 description/aliases 不算声明。
+        child = re.match(r"^  ([^:\s]+):", line)
+        if child:
+            if section == "commands":
+                cmds.add(child.group(1))
+            elif section == "permissions":
+                perms.add(child.group(1))
+    return cmds, perms, version, tops
+
+
+def parse_commands_json(text: str):
+    """解析 ttc-commands.json（3.7.0 起的声明唯一事实源）；失败返回空集。"""
+    try:
+        data = json.loads(text)
+    except (ValueError, TypeError):
+        return set()
+    out = set()
+    for item in data.get("commands", []) if isinstance(data, dict) else []:
+        if isinstance(item, dict) and item.get("name"):
+            out.add(str(item["name"]))
+    return out
+
+
+def parse_modules_section(text: str):
+    """返回 (是否存在 modules: 段, 段内二级键集合)。"""
+    keys, inside = set(), False
+    found = False
+    for line in text.splitlines():
+        if re.match(r"^modules:\s*(?:#.*)?$", line):
+            inside, found = True, True
+            continue
+        if not inside:
+            continue
+        if line.strip() and not line.startswith((" ", "\t", "#")):
+            break
+        if line.lstrip().startswith("#"):
+            continue
+        m = re.match(r"^  ([A-Za-z0-9][A-Za-z0-9_-]*):", line)
+        if m:
+            keys.add(m.group(1))
+    return found, keys
+
+
+def pom_version(text: str) -> str:
+    m = re.search(
+        r"<artifactId>\s*TaleTownCore\s*</artifactId>\s*<version>\s*([^<\s]+)\s*</version>",
+        text,
+        re.S,
+    )
+    if m:
+        return m.group(1)
+    m = re.search(r"<version>\s*(\d+\.\d+\.\d+[^<\s]*)\s*</version>", text)
+    return m.group(1) if m else "?"
+
+
+def jar_version(name: str) -> str:
+    m = re.search(r"TaleTownCore-([0-9][^/\\]*)\.jar$", name or "")
+    return m.group(1) if m else "?"
+
+
+def enclosing_method(lines, idx: int):
+    """往上找最近的「像方法签名」的行；用于判断键是否在 onEnable() 里被读。"""
+    for j in range(idx, max(-1, idx - 80), -1):
+        s = lines[j].rstrip()
+        if not s.strip():
+            continue
+        if re.match(r"^\s{4}\S.*\([^;]*\)\s*\{?\s*$", s) and "=" not in s.split("(")[0]:
+            return j, s.strip()
+    return -1, ""
+
+
+def local_declared(res: Path):
+    """本地声明表：优先 ttc-commands.json，回落到 plugin.yml commands 段。"""
+    cmj = res / "ttc-commands.json"
+    if cmj.is_file():
+        names = parse_commands_json(read(cmj))
+        if names:
+            return names, "ttc-commands.json"
+    cmds, _perms, _ver, _tops = parse_plugin_yml(read(res / "plugin.yml"))
+    return cmds, "plugin.yml"
+
+
+def add_issue(issues, cid, severity, summary, evidence_cmd, evidence_raw, fix):
+    issues.append(
+        {
+            "id": cid,
+            "severity": severity,
+            "summary": summary,
+            "evidence_cmd": evidence_cmd,
+            "evidence_raw": evidence_raw,
+            "suggested_action": fix,
+        }
+    )
+
+
+# ---------------------------------------------------------------------------
+# 生产只读探针（懒连接；离线模式永不触发）
+# ---------------------------------------------------------------------------
+def connect_prod(root: Path, target: str):
+    """复用 announce.connect（规则0.29：唯一 SSH 实现）；不可用时给出明确错误。"""
+    sys.path.insert(0, str(root))
+    try:
+        import announce  # type: ignore
+    except Exception as exc:  # noqa: BLE001
+        raise RuntimeError("无法导入 announce.connect：%s" % exc)
+    if not hasattr(announce, "connect"):
+        raise RuntimeError("announce 模块缺少 connect()")
+    return announce.connect(target)
+
+
+def remote_script() -> str:
+    """单次 bash -s 收集全部只读读数；用 @@TAG@@ 标记回传。"""
+    return r'''
+set -u
+J=$(ls %(MC)s/plugins/TaleTownCore-*.jar 2>/dev/null | head -1)
+echo "@@JAR@@$J"
+echo "@@MODCL@@$(unzip -l "$J" 2>/dev/null | grep -cE 'com/taletown/.*Module[.]class$')"
+echo "@@VER@@$(unzip -p "$J" plugin.yml 2>/dev/null | grep -m1 '^version:' | sed 's/^version: *//')"
+echo "@@MODSEC@@$(grep -cE '^modules:' %(MC)s/plugins/TaleTownCore/config.yml 2>/dev/null)"
+echo "@@CFG@@$(wc -l < %(MC)s/plugins/TaleTownCore/config.yml 2>/dev/null)"
+echo "@@YML@@BEGIN"
+unzip -p "$J" plugin.yml 2>/dev/null
+echo "@@YML@@END"
+echo "@@TTC@@BEGIN"
+unzip -p "$J" ttc-commands.json 2>/dev/null
+echo "@@TTC@@END"
+echo "@@CFGTOP@@BEGIN"
+grep -E '^[A-Za-z][A-Za-z0-9_.-]*:' %(MC)s/plugins/TaleTownCore/config.yml 2>/dev/null | sed 's/:.*//'
+echo "@@CFGTOP@@END"
+echo "@@JARS@@BEGIN"
+for f in %(MC)s/plugins/*.jar; do [ -e "$f" ] && basename "$f"; done
+echo "@@JARS@@END"
+# 跨日志轮转取「最近一次启动段」：只 grep latest.log 会在 00:00 轮转后假红/假绿。
+LOGS="%(MC)s/logs/latest.log $(ls -1t %(MC)s/logs/????-??-??-*.log.gz 2>/dev/null | head -2)"
+NEWEST=""
+for f in $LOGS; do
+  [ -f "$f" ] || continue
+  case "$f" in
+    *.gz) if zgrep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
+    *)    if grep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
+  esac
+done
+[ -n "$NEWEST" ] || NEWEST="%(MC)s/logs/latest.log"
+case "$NEWEST" in *.gz) CAT="zcat -f";; *) CAT="cat";; esac
+$CAT "$NEWEST" 2>/dev/null | awk '
+  /Starting minecraft server version/ { rw=0; cb=0; mf=0; run="" }
+  /\[Router\]/ { rw++ }
+  /CircuitBreaker/ { cb++ }
+  /\[Module\].*(FAILED|DISABLED)/ { mf++ }
+  /Modules: [0-9]+\/[0-9]+/ { if (match($0, /Modules: [0-9]+\/[0-9]+/)) run=substr($0, RSTART, RLENGTH) }
+  END {
+    print "@@RUNMOD@@" run
+    print "@@ROUTERWARN@@" rw+0
+    print "@@CB@@" cb+0
+    print "@@MFAILED@@" mf+0
+  }
+'
+''' % {"MC": MC}
+
+
+def prod_probe(root: Path, target: str):
+    """返回 (读数 dict, 错误字符串或 None)。"""
+    try:
+        client = connect_prod(root, target)
+    except Exception as exc:  # noqa: BLE001
+        return None, "SSH 连接失败（%s）：%s" % (target, exc)
+    try:
+        stdin, stdout, stderr = client.exec_command("bash -s", timeout=120)
+        stdin.write(remote_script())
+        stdin.channel.shutdown_write()
+        data = stdout.read().decode("utf-8", "replace")
+        err = stderr.read().decode("utf-8", "replace")
+        if not data.strip():
+            return None, "生产探针返回空（stderr：%s）" % err[:200]
+    except Exception as exc:  # noqa: BLE001
+        return None, "生产探针执行失败：%s" % exc
+    finally:
+        try:
+            client.close()
+        except Exception:  # noqa: BLE001
+            pass
+
+    blocks = {"YML": [], "TTC": [], "CFGTOP": [], "JARS": []}
+    scalars = {}
+    current = None
+    for line in data.splitlines():
+        if line.startswith("@@") and "@@" in line[2:]:
+            tag, _, value = line[2:].partition("@@")
+            if tag in blocks:
+                if value.strip() == "BEGIN":
+                    current = tag
+                elif value.strip() == "END":
+                    current = None
+                continue
+            scalars[tag.lower()] = value.strip()
+            continue
+        if current:
+            blocks[current].append(line)
+    return {
+        "jar": scalars.get("jar", ""),
+        "modcl": scalars.get("modcl", ""),
+        "ver": scalars.get("ver", ""),
+        "modsec": scalars.get("modsec", ""),
+        "cfg": scalars.get("cfg", ""),
+        "runmod": scalars.get("runmod", ""),
+        "routerwarn": scalars.get("routerwarn", "0"),
+        "cb": scalars.get("cb", "0"),
+        "mfailed": scalars.get("mfailed", "0"),
+        "pyml_raw": "\n".join(blocks["YML"]),
+        "ttc_raw": "\n".join(blocks["TTC"]),
+        "cfg_top": [x.strip() for x in blocks["CFGTOP"] if x.strip()],
+        "jars": [x.strip() for x in blocks["JARS"] if x.strip()],
+    }, None
+
+
+def prod_declared(prod):
+    """生产声明表：ttc-commands.json 优先，回落 jar 内 plugin.yml。"""
+    if prod.get("ttc_raw", "").strip():
+        names = parse_commands_json(prod["ttc_raw"])
+        if names:
+            return names
+    cmds, _perms, _ver, _tops = parse_plugin_yml(prod.get("pyml_raw", ""))
+    return cmds
+
+
+# ---------------------------------------------------------------------------
+# C8~C11：面板四处静态副本对账（只读；取不到即「待验」，绝不冒充通过）
+# ---------------------------------------------------------------------------
+def panel_fetch(root: Path, target: str, panel_dir: Path | None):
+    """返回 ({key: text}, err)。panel_dir 仅供离线自测注入。"""
+    if panel_dir:
+        files = {}
+        for key, rel in PANEL_FILES.items():
+            path = panel_dir / rel
+            if not path.is_file():
+                return None, "本地面板副本缺失：%s" % path
+            files[key] = read(path)
+        return files, None
+    try:
+        client = connect_prod(root, target)
+    except Exception as exc:  # noqa: BLE001
+        return None, "SSH 连接失败（%s）：%s" % (target, exc)
+    files = {}
+    try:
+        sftp = client.open_sftp()
+        try:
+            for key, rel in PANEL_FILES.items():
+                with sftp.open(PANEL + "/" + rel, "r") as handle:
+                    files[key] = handle.read().decode("utf-8", "replace")
+        finally:
+            sftp.close()
+    except Exception as exc:  # noqa: BLE001
+        return None, "面板取件失败：%s" % exc
+    finally:
+        try:
+            client.close()
+        except Exception:  # noqa: BLE001
+            pass
+    return files, None
+
+
+def check_panel_copies(issues, src: Path, prod, files, err=None):
+    """C8~C11。files 为 None 时记录「待验」并说明原因。"""
+    if files is None:
+        add_issue(
+            issues, "C8..C11", PENDING,
+            "面板静态副本四件对账未执行：%s" % err,
+            "SFTP 取 /opt/mc-plugin-panel 下五件",
+            err,
+            "面板不可达时不得当作无漂移；本项按待验上报",
+        )
+        return
+    cfg_top = set(prod.get("cfg_top") or []) if prod else set()
+    jars = set(prod.get("jars") or []) if prod else set()
+
+    # C8：表单路径首段 vs 真实配置顶层键
+    if not cfg_top:
+        add_issue(
+            issues, "C8", PENDING,
+            "面板副本已取到，但生产 config.yml 顶层键不可得 ⇒ 表单路径对账待验",
+            "需要生产 config.yml 顶层键 + schemas/ttc-schema.js",
+            "cfg_top=空", "连生产重跑；不得把「未取到」当作「无漂移」",
+        )
+    else:
+        heads = []
+        for raw in re.findall(r"path\s*:\s*\[([^\]]*)\]", files["schema"]):
+            seg = [x.strip().strip("'\"") for x in raw.split(",") if x.strip()]
+            if seg:
+                heads.append(".".join(seg))
+        missing8 = sorted({h.split(".", 1)[0] for h in heads if h.split(".", 1)[0] not in cfg_top})
+        add_issue(
+            issues, "C8", MEDIUM if missing8 else INFO,
+            "TTC 表单引用 %d 条路径，其中指向配置里不存在的顶层键 %d 条"
+            % (len(heads), len(missing8)),
+            "SFTP 取 schemas/ttc-schema.js + 生产 config.yml 顶层键对账",
+            missing8 or "无（表单路径均落在真实顶层键上）",
+            "表单字段指向不存在的键 ⇒ 面板改了也不生效；补分组或删字段",
+        )
+
+    # C9：param-registry 的 effect=reload 是否误标（代码实际在 onEnable 读）
+    try:
+        params = json.loads(files["paramreg"]).get("params", {})
+    except (ValueError, TypeError) as exc:
+        add_issue(issues, "C9", PENDING, "param-registry.json 解析失败：%s" % exc,
+                  "json.loads", str(exc)[:120], "修 JSON 或重取")
+        params = {}
+    bad9, checked9 = [], 0
+    src_cache = {}
+    for pid, item in params.items():
+        if not isinstance(item, dict):
+            continue
+        if item.get("channel") != "yaml" or item.get("effect") != "reload":
+            continue
+        key = str(item.get("key") or "").strip()
+        if not key:
+            continue
+        checked9 += 1
+        for path in src.rglob("*.java"):
+            if ".bak" in path.name:
+                continue
+            if path not in src_cache:
+                src_cache[path] = read(path).splitlines()
+            lines = src_cache[path]
+            for idx, line in enumerate(lines):
+                if ('"%s"' % key) not in line and ("'%s'" % key) not in line:
+                    continue
+                _j, sig = enclosing_method(lines, idx)
+                if "onEnable" in sig:
+                    bad9.append("%s（%s:%d 位于 %s）"
+                                % (pid, path.name, idx + 1, sig[:60]))
+    if bad9:
+        add_issue(
+            issues, "C9", MEDIUM,
+            "%d 条键标了 effect=reload，但代码在 onEnable() 里读 ⇒ 必须改成 restart"
+            % len(bad9),
+            "param-registry.json 的 yaml+reload 项 ⊖ 本地源码 grep（含 onEnable 归属判定）",
+            sorted(set(bad9))[:6],
+            "把这些键的 effect 改为 restart（规则0.26：否则面板说生效、线上仍旧值）",
+        )
+    else:
+        add_issue(
+            issues, "C9", INFO,
+            "param-registry 的 yaml+reload 项 %d 条，未发现 onEnable 内读取的误标" % checked9,
+            "同上", "无", "新增/改动参数键时重跑本项",
+        )
+
+    # C10：中文叠加层的命令名必须在部署件里存在
+    declared = prod_declared(prod) if prod else set()
+    try:
+        desc = json.loads(files["cmddesc"]).get("commands", {})
+    except (ValueError, TypeError) as exc:
+        add_issue(issues, "C10", PENDING, "command-descriptions.json 解析失败：%s" % exc,
+                  "json.loads", str(exc)[:120], "修 JSON 或重取")
+        desc = {}
+    missing_player, missing_internal = [], []
+    if not desc:
+        add_issue(
+            issues, "C10", PENDING,
+            "command-descriptions.json 为空或不可解析 ⇒ 中文叠加层对账待验",
+            "json.loads data/command-descriptions.json", "commands=空",
+            "补数据或重取；不得把空表当作无漂移",
+        )
+    elif not declared:
+        add_issue(
+            issues, "C10", PENDING,
+            "面板副本已取到，但生产 jar 的 commands 声明不可得 ⇒ 叠加层对账待验",
+            "需要生产 jar 的 ttc-commands.json / plugin.yml", "declared=空",
+            "连生产重跑；不得把「未取到」当作「无漂移」",
+        )
+    else:
+        for name, meta in desc.items():
+            if not name.startswith("taletowncore:") or not isinstance(meta, dict):
+                continue
+            cmd = name.split(":", 1)[1]
+            if cmd in declared:
+                continue
+            if isinstance(meta.get("t"), int) and meta["t"] <= 2:
+                missing_player.append(cmd)
+            else:
+                missing_internal.append(cmd)
+        add_issue(
+            issues, "C10", MEDIUM if missing_player else INFO,
+            "面板中文叠加层里面向玩家（t≤2）却不存在的 TTC 命令 %d 条；管理/预留类缺失 %d 条"
+            % (len(missing_player), len(missing_internal)),
+            "SFTP 取 data/command-descriptions.json ⊖ 生产 jar 的 commands 声明",
+            {"面向玩家缺失": sorted(missing_player),
+             "内部/预留缺失": sorted(missing_internal)}
+            if (missing_player or missing_internal) else "无",
+            "面向玩家：删叠加层条目或补回命令声明；内部/预留：随批次清理，不阻塞",
+        )
+
+    # C11：硬编码 jar 名常量 vs 在役件
+    server_js = files["serverjs"]
+    mdef = re.search(r"function\s+findJarFileName\s*\(", server_js)
+    segment = server_js[mdef.start(): mdef.start() + 4000] if mdef else ""
+    jar_map = re.findall(r"'([a-z0-9_]+)'\s*:\s*'([^']+\.jar)'", segment)
+    if not jars:
+        add_issue(
+            issues, "C11", PENDING,
+            "面板副本已取到，但生产 plugins/*.jar 清单不可得 ⇒ jar 常量对账待验",
+            "需要生产 ls plugins/*.jar", "jars=空",
+            "连生产重跑；不得把「未取到」当作「无漂移」",
+        )
+    else:
+        missing11 = sorted({name for _pid, name in jar_map if name not in jars})
+        add_issue(
+            issues, "C11", MEDIUM if missing11 else INFO,
+            "server.js 的 findJarFileName 里 %d 条 jar 名常量，其中 %d 条在 plugins/ 里不存在"
+            % (len(jar_map), len(missing11)),
+            "SFTP 取 server.js ⊖ 生产 ls plugins/*.jar",
+            missing11 or "无",
+            "换版后同步这些常量（B-133 一次同步 11 项的先例），否则面板显示错误版本",
+        )
+    staging = re.findall(r"TTC_STAGING\s*=\s*path\.join\([^)]*,\s*'([^']+)'\)",
+                         files["fashionshop"])
+    stale = []
+    if staging and jars and staging[0] not in jars:
+        stale.append("TTC_STAGING 指向 %s（plugins/ 里无此件）" % staging[0])
+    add_issue(
+        issues, "C11b", INFO,
+        "fashion-shop.js 的历史常量留痕 %d 条" % len(stale),
+        "SFTP 取 modules/fashion-shop.js", stale or "无",
+        "如确认该通道废弃，另批清理（不在本批写面板）",
+    )
+
+
+# ---------------------------------------------------------------------------
+# 主评估
+# ---------------------------------------------------------------------------
+def evaluate(root: Path, target: str, no_prod: bool, panel_dir: Path | None,
+             out_dir: Path | None, emit: bool = True):
+    """执行全部检查。返回 (退出码, result)。emit=False 供自测静默调用。"""
+    src = root / SRC_REL
+    res = root / RES_REL
+    plugin_yml = res / "plugin.yml"
+    for path, why in ((src, "源码目录缺失"), (plugin_yml, "plugin.yml 缺失")):
+        if not path.exists():
+            if emit:
+                print("[输入缺失] %s：%s" % (path, why))
+            return 2, {
+                "tool": "ttc-consistency.py",
+                "root": str(root),
+                "exit_meaning": "0=无漂移 1=有漂移 2=输入缺失 3=生产连接失败",
+                "input_missing": str(path),
+                "inputs_reason": why,
+                "issues": [],
+            }
+
+    issues = []
+    rtext = read(src / "command" / "TTCommandRouter.java")
+    literals, inline, exempt_declared = parse_router(rtext)
+    selfdecl = parse_selfdecl(src)
+    ids = parse_module_ids(src)
+    registrations = parse_registration_points(src)
+    ptext = read(plugin_yml)
+    lcmds, _lperms, lver, _ltops = parse_plugin_yml(ptext)
+    declared, declared_source = local_declared(res)
+
+    # C0 字面量回流哨兵
+    if literals:
+        add_issue(
+            issues, "C0", SEVERE,
+            "源码里仍有 %d 条 commandToModule.put 字面量（3.6.1 起应恒为 0）"
+            % len(literals),
+            "grep -n 'commandToModule.put(\"' <router>",
+            sorted(literals.items()),
+            "删除字面量：路由唯一来源 = 各模块 commands() 自述（B-180）",
+        )
+    # C1 死路由：自述了命令但声明表没有、也不在内联集合
+    dead = sorted(cmd for cmd in selfdecl
+                  if cmd not in declared and cmd not in inline)
+    add_issue(
+        issues, "C1", SEVERE if dead else INFO,
+        "本地有 %d 条自述命令未在声明表（%s）里（死路由）"
+        % (len(dead), declared_source),
+        "python ttc-consistency.py（比对 各模块 commands() ⊖ 声明表）",
+        dead or "无",
+        "在声明表补命令（B-180 起路由表由自述派生）",
+    )
+    # C2 孤儿声明（豁免名单从 TTCommandRouter.java 抠，不在本脚本另写常量）
+    orphan = sorted(cmd for cmd in declared
+                    if cmd not in selfdecl and cmd not in inline
+                    and cmd not in exempt_declared)
+    add_issue(
+        issues, "C2", MEDIUM if orphan else INFO,
+        "声明表里无人接的命令 %d 条（已按 Java 侧豁免名单免掉 %d 条：%s）"
+        % (len(orphan), len(exempt_declared), ",".join(sorted(exempt_declared)) or "无"),
+        "声明表 ⊖ 自述 ⊖ 内联 ⊖ TTCommandRouter 的 EXEMPT_DECLARED_ONLY",
+        orphan or "无",
+        "确认是否内联处理；否则删除声明",
+    )
+    # C3 自述者未注册
+    reg_classes = {cls for cls, _loc in registrations}
+    unregistered = sorted(
+        mid for mid, files in ids.items()
+        if not any(Path(f).stem in reg_classes for f in files)
+    )
+    dangling = sorted({mid for mid in selfdecl.values() if mid in unregistered})
+    add_issue(
+        issues, "C3", SEVERE if dangling else INFO,
+        "自述命令指向未注册模块 %d 个（其命令必然回「模块暂时不可用」）"
+        % len(dangling),
+        "各模块 getId() ⊖ 主类 registerAndEnable 调用点",
+        dangling or "无",
+        "补注册模块，或从该模块移除自述（自述即路由）",
+    )
+    add_issue(
+        issues, "C5a", INFO,
+        "本地：模块 id %d 个 / 注册点 %d 处 / 自述命令 %d 条 / 声明 %d 条 / 内联 %d 条"
+        % (len(ids), len(registrations), len(selfdecl), len(declared), len(inline)),
+        "见本脚本各解析函数",
+        "口径：getId 去重=模块 id；registerAndEnable 非注释行=注册点",
+        "作为登记表 ttc-modules.json 的对账基线",
+    )
+    # C6 开关覆盖：config.yml 有 modules 段按段对账；否则以 modules.yml 为唯一事实源
+    config_text = read(res / "config.yml")
+    has_section, cfg_keys = parse_modules_section(config_text)
+    registered_names = {name for name, _loc in registrations}
+    toggle_ids = sorted(
+        mid for mid, files in ids.items()
+        if any(Path(f).stem in registered_names for f in files)
+    )
+    if has_section:
+        missing = sorted(mid for mid in toggle_ids if mid not in cfg_keys)
+        add_issue(
+            issues, "C6", MEDIUM if missing else INFO,
+            "本地 config.yml 模板 modules: 段声明 %d 个开关，缺 %d 个"
+            % (len(cfg_keys), len(missing)),
+            "只取 ^modules: 段至下一个顶层键之间的二级键 ⊖ 各模块 getId()",
+            missing[:14] + (["…共 %d 个" % len(missing)] if len(missing) > 14 else []),
+            "开关建议落独立 modules.yml（勿写回 config.yml，会改引号/键位）",
+        )
+    else:
+        modules_yml = res / "modules.yml"
+        if not modules_yml.is_file():
+            add_issue(
+                issues, "C6", MEDIUM,
+                "config.yml 模板无 modules: 段且 resources/modules.yml 缺失 ⇒ 开关无模板",
+                "ls _ttc_v2/src/main/resources/modules.yml", "缺失",
+                "补 resources/modules.yml 模板并随 jar 打包",
+            )
+        else:
+            _found, mmids = parse_modules_section(read(modules_yml))
+            missing = sorted(mid for mid in toggle_ids if mid not in mmids)
+            add_issue(
+                issues, "C6", MEDIUM if missing else INFO,
+                "modules.yml 模板声明 %d 个开关，缺 %d 个"
+                % (len(mmids), len(missing)),
+                "resources/modules.yml 的 modules 段二级键 ⊖ 各模块 getId()",
+                missing[:14] + (["…共 %d 个" % len(missing)] if len(missing) > 14 else []),
+                "把缺失键补进 modules.yml 模板（运行期缺键默认启用，但模板应完备）",
+            )
+    # C4a 本地版本
+    pv = pom_version(read(root / TTC_REL / "pom.xml"))
+    add_issue(
+        issues, "C4a", MEDIUM if pv != lver else INFO,
+        "本地版本 pom=%s vs plugin.yml=%s" % (pv, lver),
+        "grep -m1 <version> pom.xml; grep -m1 ^version: plugin.yml",
+        "pom vs yml", "四处统一（见 C4b）",
+    )
+
+    prod = None
+    prod_err = None
+    if not no_prod:
+        prod, prod_err = prod_probe(root, target)
+        if prod_err:
+            add_issue(
+                issues, "P0", PENDING,
+                "生产读数未取得：%s ⇒ 生产侧结论本轮不成立" % prod_err,
+                "announce.connect('%s')" % target, prod_err,
+                "修通道或改用 --no-prod；禁止拿旧上下文替代",
+            )
+        else:
+            pcmds = prod_declared(prod)
+            dead_prod = sorted(cmd for cmd in selfdecl
+                               if cmd not in pcmds and cmd not in inline)
+            add_issue(
+                issues, "C1b", SEVERE if dead_prod else INFO,
+                "生产：自述命令 %d 条中未在生产 jar 声明表里的 = %d 条（玩家实际遇到的）"
+                % (len(selfdecl), len(dead_prod)),
+                "unzip -p $J ttc-commands.json / plugin.yml ⊖ 自述",
+                dead_prod or "无",
+                "补声明并重建 jar",
+            )
+            prod_versions = [pv, lver, str(prod.get("ver", "")).strip().strip('"'),
+                             jar_version(prod.get("jar", ""))]
+            add_issue(
+                issues, "C4b",
+                INFO if len(set(prod_versions)) == 1 else MEDIUM,
+                "版本四处对账：pom=%s 本地yml=%s 生产jar=%s jar名=%s"
+                % tuple(prod_versions),
+                "unzip -p $J plugin.yml | grep ^version:; ls $J",
+                prod_versions, "文档同写；本门禁断言相等",
+            )
+            run_match = re.search(r"(\d+)\s*/\s*(\d+)", prod.get("runmod", ""))
+            enabled, total = ((int(run_match.group(1)), int(run_match.group(2)))
+                              if run_match else (-1, -1))
+            bad5 = (enabled != total or str(total) != str(prod.get("modcl"))
+                    or enabled < 0)
+            add_issue(
+                issues, "C5b", MEDIUM if bad5 else INFO,
+                "模块计数四口径：源码类=%d 注册点=%d 生产jar*Module.class=%s 运行时=%s"
+                % (len(ids), len(registrations), prod.get("modcl"), prod.get("runmod")),
+                "unzip -l $J | grep -c 'com/taletown/.*Module.class$'; grep -a 'Modules' latest.log",
+                "见 evidence_raw",
+                "以登记表为期望值，运行时≠期望即失败点名",
+            )
+            add_issue(
+                issues, "C6b", MEDIUM if prod.get("modsec") == "0" else INFO,
+                "生产 config.yml 是否有 modules: 段 = %s（0 ⇒ 模块一个都关不掉）"
+                % prod.get("modsec"),
+                "grep -cE '^modules:' %s/plugins/TaleTownCore/config.yml" % MC,
+                "modsec=%s, 行数=%s" % (prod.get("modsec"), prod.get("cfg")),
+                "报告 U3：开关落独立 modules.yml",
+            )
+            add_issue(
+                issues, "C7",
+                SEVERE if str(prod.get("routerwarn")) != "0" else INFO,
+                "生产启动日志现存 Router WARN=%s / 熔断=%s / 模块 FAILED=%s"
+                % (prod.get("routerwarn"), prod.get("cb"), prod.get("mfailed")),
+                "grep -acE '\\[Router\\]' %s/logs/latest.log" % MC,
+                {k: prod.get(k) for k in ("routerwarn", "cb", "mfailed")},
+                "逐条清零（WARN 不是装饰）",
+            )
+
+    # C8~C11
+    if panel_dir is not None:
+        files, panel_err = panel_fetch(root, target, panel_dir)
+        check_panel_copies(issues, src, prod, files, panel_err)
+    elif not no_prod and prod is not None:
+        files, panel_err = panel_fetch(root, target, None)
+        check_panel_copies(issues, src, prod, files, panel_err)
+    else:
+        check_panel_copies(
+            issues, src, prod, None,
+            "--no-prod 模式：面板文件只在生产机上" if no_prod else "生产不可达",
+        )
+
+    drifting = [issue for issue in issues if issue["severity"] in DRIFT_SEVERITIES]
+    result = {
+        "tool": "ttc-consistency.py",
+        "target": None if no_prod else target,
+        "root": str(root),
+        "exit_meaning": "0=无漂移 1=有漂移 2=输入缺失 3=生产连接失败",
+        "issues": issues,
+        "baseline": {
+            "local_module_ids": len(ids),
+            "registration_points": len(registrations),
+            "selfdecl_commands": len(selfdecl),
+            "declared_commands_local": len(declared),
+            "inline_commands": inline,
+            "prod": prod,
+        },
+        "drift_count": len(drifting),
+    }
+
+    if emit:
+        if not no_prod:
+            print("TTC 声明面一致性（只读）——目标=%s" % target)
+        else:
+            print("TTC 声明面一致性（只读）——仅本地源码树")
+        for issue in issues:
+            print("\n[%s|%s] %s" % (issue["id"], issue["severity"], issue["summary"]))
+            print("   证据命令：%s" % issue["evidence_cmd"])
+            print("   原始读数：%s"
+                  % json.dumps(issue["evidence_raw"], ensure_ascii=False)[:220])
+            print("   建议动作：%s" % issue["suggested_action"])
+        print("\n判定：%d 条需处理（严重/中），共 %d 条读数"
+              % (len(drifting), len(issues)))
+
+    out = out_dir or (root / OUT_DIRNAME)
+    try:
+        out.mkdir(parents=True, exist_ok=True)
+        (out / "ttc-consistency.json").write_text(
+            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
+            encoding="utf-8",
+        )
+    except OSError as exc:
+        if emit:
+            print("[WARN] 结果落盘失败：%s" % exc)
+
+    if not no_prod and prod is None:
+        return 3, result
+    return (1 if drifting else 0), result
+
+
+# ---------------------------------------------------------------------------
+# 临时夹具自测
+# ---------------------------------------------------------------------------
+FIXTURE_JAVA = {
+    "module/FooModule.java": (
+        "package com.taletown.core.module;\n"
+        "public class FooModule {\n"
+        "    public String getId() { return \"foo\"; }\n"
+        "    public String[] commands() { return new String[] {\"ttfoo\", \"ttbar\"}; }\n"
+        "}\n"
+    ),
+    "guild/GuildModule.java": (
+        "package com.taletown.core.guild;\n"
+        "public class GuildModule {\n"
+        "    public String getId() { return \"guild\"; }\n"
+        "    public String[] commands() { return new String[] {\"ttguild\"}; }\n"
+        "}\n"
+    ),
+    "TaleTownCore.java": (
+        "package com.taletown.core;\n"
+        "public class TaleTownCore {\n"
+        "    public void onEnable() {\n"
+        "        registerAndEnable(new FooModule(this));\n"
+        "        registerAndEnable(new GuildModule(this));\n"
+        "    }\n"
+        "}\n"
+    ),
+    "command/TTCommandRouter.java": (
+        "package com.taletown.core.command;\n"
+        "public class TTCommandRouter {\n"
+        "    private static final Set<String> INLINE_HANDLED =\n"
+        "        new LinkedHashSet<>(Arrays.asList(\"tthelp\"));\n"
+        "    private static final String[] EXEMPT_DECLARED_ONLY = {\n"
+        "        \"legacy\", \"LegacyModule\"\n"
+        "    };\n"
+        "}\n"
+    ),
+}
+
+
+def build_fixture(base: Path) -> None:
+    src = base / SRC_REL
+    res = base / RES_REL
+    for rel, text in FIXTURE_JAVA.items():
+        path = src / rel
+        path.parent.mkdir(parents=True, exist_ok=True)
+        path.write_text(text, encoding="utf-8")
+    res.mkdir(parents=True, exist_ok=True)
+    (res / "plugin.yml").write_text(
+        "name: TaleTownCore\n"
+        "version: 1.2.3\n"
+        "commands:\n"
+        "  ttfoo:\n"
+        "    description: foo\n"
+        "  ttbar:\n"
+        "    description: bar\n"
+        "  ttguild:\n"
+        "    description: guild\n"
+        "  tthelp:\n"
+        "    description: help\n"
+        "permissions:\n"
+        "  taletowncore.foo:\n"
+        "    default: true\n",
+        encoding="utf-8",
+    )
+    (res / "config.yml").write_text(
+        "# fixture\n"
+        "modules:\n"
+        "  foo: true\n"
+        "  guild: true\n"
+        "rcon:\n"
+        "  enabled: false\n",
+        encoding="utf-8",
+    )
+    (base / TTC_REL / "pom.xml").write_text(
+        "<project>\n"
+        "  <artifactId>TaleTownCore</artifactId>\n"
+        "  <version>1.2.3</version>\n"
+        "</project>\n",
+        encoding="utf-8",
+    )
+
+
+def run_selftest() -> int:
+    tmp = Path(tempfile.mkdtemp(prefix="ttc-consistency-selftest-"))
+    try:
+        fixture = tmp / "fixture"
+        build_fixture(fixture)
+        rc_clean, result = evaluate(
+            fixture, "selftest", no_prod=True, panel_dir=None,
+            out_dir=tmp / "out", emit=False,
+        )
+        drift = [i for i in result.get("issues", [])
+                 if i["severity"] in DRIFT_SEVERITIES]
+        if rc_clean != 0 or drift:
+            print("[FAIL] 自测：干净夹具应 rc=0，实际 rc=%s drift=%s"
+                  % (rc_clean, [i["id"] for i in drift]))
+            return 1
+        # 变体：删掉 plugin.yml 的 ttbar 声明 ⇒ C1 死路由（严重）
+        pyml = fixture / RES_REL / "plugin.yml"
+        pyml.write_text(
+            pyml.read_text(encoding="utf-8").replace(
+                "  ttbar:\n    description: bar\n", ""
+            ),
+            encoding="utf-8",
+        )
+        rc_drift, result2 = evaluate(
+            fixture, "selftest", no_prod=True, panel_dir=None,
+            out_dir=tmp / "out", emit=False,
+        )
+        severe = [i for i in result2.get("issues", []) if i["severity"] == SEVERE]
+        if rc_drift != 1 or not severe:
+            print("[FAIL] 自测：漂移夹具应 rc=1 且有严重项，实际 rc=%s" % rc_drift)
+            return 1
+        # 变体：输入缺失 ⇒ rc=2
+        rc_missing, _ = evaluate(
+            tmp / "empty", "selftest", no_prod=True, panel_dir=None,
+            out_dir=tmp / "out", emit=False,
+        )
+        if rc_missing != 2:
+            print("[FAIL] 自测：输入缺失应 rc=2，实际 rc=%s" % rc_missing)
+            return 1
+        print("SELFTEST OK: 干净=0，死路由=1（严重），输入缺失=2")
+        return 0
+    finally:
+        for path in sorted(tmp.rglob("*"), reverse=True):
+            try:
+                path.unlink() if path.is_file() else path.rmdir()
+            except OSError:
+                pass
+        try:
+            tmp.rmdir()
+        except OSError:
+            pass
+
+
+def main(argv=None) -> int:
+    ap = argparse.ArgumentParser(
+        description="TTC 声明面一致性机器门（只读）"
+    )
+    ap.add_argument("--target", default="phy", help="生产目标（announce.TARGETS 键）")
+    ap.add_argument("--no-prod", action="store_true", help="只查本地源码树")
+    ap.add_argument("--json", action="store_true", help="机读 JSON 输出")
+    ap.add_argument("--root", default=str(ROOT), help="项目根（默认脚本目录）")
+    ap.add_argument("--out-dir", default=None, help="结果落盘目录（默认 <root>/_issue_inbox）")
+    ap.add_argument("--panel-dir", default=None,
+                    help="离线面板副本目录（自测/复核用，不连生产）")
+    ap.add_argument("--self-test", action="store_true", help="临时夹具自测后退出")
+    args = ap.parse_args(argv)
+
+    if args.self_test:
+        return run_selftest()
+
+    rc, result = evaluate(
+        Path(args.root).resolve(),
+        args.target,
+        args.no_prod,
+        Path(args.panel_dir).resolve() if args.panel_dir else None,
+        Path(args.out_dir).resolve() if args.out_dir else None,
+        emit=not args.json,
+    )
+    if args.json and isinstance(result.get("issues"), list):
+        print(json.dumps(result, ensure_ascii=False, indent=2))
+    return rc
+
+
+if __name__ == "__main__":
+    try:
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    except AttributeError:
+        pass
+    raise SystemExit(main())
--- a/verify-architecture.py
+++ b/verify-architecture.py
@@ -1,6 +1,831 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement verify-architecture.py."""
+"""verify-architecture.py · 架构图谱一致性校验（规则0.22 配套工具）
+
+作用：把「服务器实际状态」与「instance_registry.json 登记的分配值」逐项比对，
+      输出 PASS / WARN / VIOLATION 清单，用于变更前后取基线与复核。
+
+★ 全程只读：只用 systemctl show / ss / cat /proc / taskset -pc / test -d。
+  不写文件、不改配置、不重启任何服务（规则0.14 只读豁免）。
+
+静态校验（不需要服务器，`--static-only` 或连不上前也能独立成立）：
+  C1  同一逻辑 CPU 不得属于两个实例；HT 兄弟对不得跨实例
+  C2  单实例不得跨 P/E 混绑
+  C3  apc 必须等于 affinity 的 CPU 数
+  C5  OS 预留核不得被任何实例占用
+  C6  单实例堆不得超过 32G（GC/指针压缩上限）
+  C7  affinity 必须落在硬件 CPU 集合内，且 active 实例必须有 affinity
+  C8  同机 active 实例端口不得重复
+  C9  status 取值必须可识别；实例 id 不得重复
+  C10 每个实例在目标 phase 必须有资源登记（缺失只告警，不猜默认值）
+  C11 登记堆总和不应超过物理内存（告警级，便于发现超卖）
+
+实探校验（默认执行；`--static-only` 跳过）：
+  单元状态 / active 状态 / 目录存在 / 端口监听 / 实际绑核 / -Xmx /
+  -XX:ActiveProcessorCount / GC 日志（堆 >10G 必须开）/ HeapDumpOnOOM 残留。
+
+用法：
+  python verify-architecture.py                    # 校验默认 phase 并实探
+  python verify-architecture.py --phase P1|P2|P3
+  python verify-architecture.py --host newphy      # 默认 newphy
+  python verify-architecture.py --include-reserved # 连预留实例一起查
+  python verify-architecture.py --static-only      # 只做 registry 内部一致性
+  python verify-architecture.py --json             # 机读输出
+  python verify-architecture.py --self-test        # 临时夹具自测（不连服务器）
+退出码：0 无 VIOLATION ｜ 1 有 VIOLATION / 实探失败 ｜ 2 输入或参数错误
+"""
+from __future__ import annotations
+
+import argparse
+import json
+import os
+import re
+import shlex
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+
+BASE = Path(__file__).resolve().parent
+DEFAULT_REGISTRY = BASE / "instance_registry.json"
+DEFAULT_CONFIG = BASE / "panel_config.json"
+KEY_FILE = os.path.expanduser("~/.ssh/id_ed25519")
+
+VALID_STATUS = {"active", "reserved", "disabled", "retired"}
+AUX_UNITS = ("mc-plugin-panel", "qq-whitelist-bot")
+MAX_HEAP_GB = 32.0
+GC_LOG_HEAP_THRESHOLD_GB = 10.0
+
+COLORS = {
+    "ok": "\033[92m",
+    "bad": "\033[91m",
+    "warn": "\033[93m",
+    "head": "\033[96m",
+    "end": "\033[0m",
+}
+
+
+class Report:
+    """收集三类结论；列表只存人可读字符串，JSON 输出直接复用。"""
+
+    def __init__(self):
+        self.ok = []
+        self.warn = []
+        self.viol = []
+
+    def pass_(self, msg):
+        self.ok.append(msg)
+
+    def warning(self, msg):
+        self.warn.append(msg)
+
+    def violation(self, msg):
+        self.viol.append(msg)
+
+    def merge(self, other):
+        self.ok.extend(other.ok)
+        self.warn.extend(other.warn)
+        self.viol.extend(other.viol)
+
+    def as_dict(self):
+        return {"pass": self.ok, "warn": self.warn, "violation": self.viol,
+                "counts": {"pass": len(self.ok), "warn": len(self.warn),
+                           "violation": len(self.viol)}}
+
+
+def expand_cpus(spec) -> set:
+    """'0-15' / '16,17' / '0-3,8,10-11' -> set[int]。非法输入抛 ValueError。"""
+    if spec is None or str(spec).strip() == "":
+        return set()
+    out = set()
+    for part in str(spec).split(","):
+        part = part.strip()
+        if not part:
+            continue
+        if "-" in part:
+            a, b = part.split("-", 1)
+            start, end = int(a.strip()), int(b.strip())
+            if end < start:
+                raise ValueError("非法区间: %s" % part)
+            out.update(range(start, end + 1))
+        else:
+            out.add(int(part))
+    return out
+
+
+def norm_cpus(spec) -> set:
+    return expand_cpus(spec)
+
+
+def parse_gb(spec):
+    """'12G' / '12g' / '512M' / '1024' -> float GB；无法解析返回 None。"""
+    if spec is None or str(spec).strip() == "":
+        return None
+    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([gGmMtT]?)\s*$", str(spec))
+    if not m:
+        return None
+    value = float(m.group(1))
+    unit = (m.group(2) or "g").lower()
+    if unit == "m":
+        return value / 1024.0
+    if unit == "t":
+        return value * 1024.0
+    return value
+
+
+def parse_jar_version(name: str) -> str:
+    m = re.search(r"TaleTownCore-([0-9][^/\\]*)\.jar$", name or "")
+    return m.group(1) if m else "?"
+
+
+def load_json(path: Path):
+    with path.open(encoding="utf-8") as handle:
+        return json.load(handle)
+
+
+def hardware_sets(registry):
+    """从 registry.hardware.cpu 推导 (P 集合, E 集合, OS 预留集合, HT 兄弟对)。
+
+    兼容两种登记口径：
+      · p_logical_pairs=[[0,16],[1,17],…] + os_reserved=[30,31]
+      · p_cores=16 + e_cores=16（逻辑核连续编号）
+    任一缺失就返回空集，让调用方按「无法判定」处理，绝不猜。
+    """
+    hw = (registry.get("hardware") or {}).get("cpu") or {}
+    pairs = []
+    for pair in hw.get("p_logical_pairs") or []:
+        if isinstance(pair, (list, tuple)) and len(pair) == 2:
+            pairs.append((int(pair[0]), int(pair[1])))
+    p_set, e_set = set(), set()
+    if "p_cores" in hw:
+        p_count = int(hw["p_cores"])
+        p_set = set(range(0, p_count))
+        if "e_cores" in hw:
+            e_count = int(hw["e_cores"])
+            e_set = set(range(p_count, p_count + e_count))
+    elif pairs:
+        p_set = {a for a, _b in pairs}
+        e_set = {b for _a, b in pairs}
+    if hw.get("p_logical"):
+        p_set = set(int(x) for x in hw["p_logical"])
+    if hw.get("e_logical"):
+        e_set = set(int(x) for x in hw["e_logical"])
+    reserved = set()
+    for key in ("os_reserved", "reserved", "os_cores"):
+        if hw.get(key):
+            reserved.update(int(x) for x in hw[key])
+    if not reserved:
+        reserved = set(int(x) for x in registry.get("os_reserved") or [])
+    return p_set, e_set, reserved, pairs
+
+
+def evaluate_static(registry, phase: str, include_reserved: bool = True):
+    """只做 registry 内部一致性。返回 (Report, expected_affinity)。"""
+    rep = Report()
+    if not isinstance(registry, dict):
+        raise ValueError("registry 根节点必须是 JSON 对象")
+    instances = registry.get("instances")
+    if not isinstance(instances, list) or not instances:
+        raise ValueError("registry.instances 缺失或为空")
+    meta = registry.get("meta") or {}
+    p_set, e_set, os_reserved, pairs = hardware_sets(registry)
+
+    expected = {}
+    owners = {}
+    seen_ids = set()
+    active_ports = {}
+    heap_total = 0.0
+    max_heap = 0.0
+
+    for inst in instances:
+        if not isinstance(inst, dict):
+            rep.violation("C9 registry.instances 中存在非对象项")
+            continue
+        iid = str(inst.get("id") or "?")
+        if iid in seen_ids:
+            rep.violation("C9 实例 id 重复: %s" % iid)
+            continue
+        seen_ids.add(iid)
+        for key in ("id", "service", "dir"):
+            if not inst.get(key):
+                rep.violation("C9 %s 缺少必需字段 %s" % (iid, key))
+        if inst.get("service") and not str(inst["service"]).endswith(".service"):
+            rep.warning("C9 %s service 未以 .service 结尾: %s"
+                        % (iid, inst["service"]))
+        res_all = inst.get("res")
+        if not isinstance(res_all, dict) or phase not in res_all:
+            rep.warning("C10 %s 没有 phase=%s 的资源登记（不猜默认值）" % (iid, phase))
+            continue
+        res = res_all.get(phase) or {}
+        status = res.get("status")
+        if status not in VALID_STATUS:
+            rep.warning("C9 %s status=%r 不可识别" % (iid, status))
+        affinity = res.get("affinity")
+        if not affinity:
+            if status == "active":
+                rep.violation("C7 %s 为 active 但未登记 affinity" % iid)
+            continue
+        try:
+            cpus = expand_cpus(affinity)
+        except (ValueError, TypeError) as exc:
+            rep.violation("C7 %s affinity=%r 非法: %s" % (iid, affinity, exc))
+            continue
+        if not cpus:
+            rep.violation("C7 %s affinity 为空" % iid)
+            continue
+        expected[iid] = cpus
+        for cpu in cpus:
+            owners.setdefault(cpu, []).append(iid)
+
+        apc = res.get("apc")
+        if apc is not None:
+            try:
+                apc_int = int(apc)
+            except (ValueError, TypeError):
+                rep.violation("C3 %s apc=%r 不是整数" % (iid, apc))
+            else:
+                if apc_int != len(cpus):
+                    rep.violation("C3 %s apc=%d 但 affinity 项数=%d"
+                                  % (iid, apc_int, len(cpus)))
+        else:
+            rep.warning("C3 %s 未登记 apc（无法核对 -XX:ActiveProcessorCount）" % iid)
+
+        xmx = res.get("xmx")
+        heap = parse_gb(xmx)
+        if xmx and heap is None:
+            rep.warning("C6 %s xmx=%r 无法解析" % (iid, xmx))
+        elif heap is not None:
+            max_heap = max(max_heap, heap)
+            if heap >= MAX_HEAP_GB:
+                rep.violation("C6 %s 堆 %.1fG 达到/超过 %.0fG"
+                              % (iid, heap, MAX_HEAP_GB))
+            if status == "active":
+                heap_total += heap
+        if p_set and e_set and (cpus & p_set) and (cpus & e_set):
+            rep.violation("C2 %s 跨 P/E 混绑: P=%s E=%s"
+                          % (iid, sorted(cpus & p_set), sorted(cpus & e_set)))
+
+        port = inst.get("port")
+        if port is not None:
+            try:
+                port_int = int(port)
+            except (ValueError, TypeError):
+                rep.warning("C8 %s port=%r 不是整数" % (iid, port))
+            else:
+                if not 1 <= port_int <= 65535:
+                    rep.warning("C8 %s port=%d 超出范围" % (iid, port_int))
+                elif status == "active":
+                    active_ports.setdefault(port_int, []).append(iid)
+
+    # C1 核唯一性
+    dup = {cpu: ids for cpu, ids in sorted(owners.items()) if len(ids) > 1}
+    if dup:
+        for cpu, ids in dup.items():
+            rep.violation("C1 逻辑 CPU %d 被多个实例占用: %s"
+                          % (cpu, ",".join(ids)))
+    else:
+        rep.pass_("C1 实例间核不重叠: PASS")
+
+    # C1b HT 兄弟对不跨实例
+    if pairs:
+        bad_pairs = 0
+        for a, b in pairs:
+            oa, ob = owners.get(a, []), owners.get(b, [])
+            if oa and ob and set(oa) != set(ob):
+                bad_pairs += 1
+                rep.violation("C1 兄弟对 (%d,%d) 跨实例: %s vs %s"
+                              % (a, b, oa, ob))
+        if not bad_pairs:
+            rep.pass_("C1 HT 兄弟对不跨实例: PASS")
+    else:
+        rep.warning("C1 registry 未登记 p_logical_pairs，兄弟对检查未执行")
+
+    # C2 汇总
+    if p_set and e_set:
+        rep.pass_("C2 P/E 集合已知（P=%d 核，E=%d 核）" % (len(p_set), len(e_set)))
+    else:
+        rep.warning("C2 registry 未同时登记 P/E 集合，混绑检查未执行")
+    # C5 OS 预留
+    if os_reserved:
+        occupied = os_reserved & set(owners)
+        if occupied:
+            rep.violation("C5 OS 预留核 %s 被占用" % sorted(occupied))
+        else:
+            rep.pass_("C5 OS 预留核 %s 未被占用: PASS" % sorted(os_reserved))
+    else:
+        rep.warning("C5 registry 未登记 os_reserved，预留核检查未执行")
+    # C7 CPU 范围
+    if p_set or e_set:
+        valid = p_set | e_set
+        outside = {cpu for cpus in expected.values() for cpu in cpus if cpu not in valid}
+        if outside:
+            rep.violation("C7 affinity 含硬件不存在的逻辑 CPU: %s" % sorted(outside))
+        else:
+            rep.pass_("C7 affinity 全部落在硬件 CPU 集合内: PASS")
+    # C8 端口重复
+    conflicts = {port: ids for port, ids in active_ports.items() if len(ids) > 1}
+    if conflicts:
+        for port, ids in sorted(conflicts.items()):
+            rep.violation("C8 端口 %d 被多个 active 实例监听: %s"
+                          % (port, ",".join(ids)))
+    elif active_ports:
+        rep.pass_("C8 active 实例端口无重复: PASS")
+    # C11 内存超卖（告警）
+    memory_gb = ((registry.get("hardware") or {}).get("memory_gb")
+                 or (registry.get("meta") or {}).get("memory_gb"))
+    if memory_gb:
+        try:
+            memory_gb = float(memory_gb)
+        except (ValueError, TypeError):
+            memory_gb = None
+    if memory_gb:
+        if heap_total > memory_gb:
+            rep.warning("C11 active 实例登记堆合计 %.1fG > 物理内存 %.1fG"
+                        % (heap_total, memory_gb))
+        else:
+            rep.pass_("C11 active 登记堆合计 %.1fG ≤ 物理内存 %.1fG"
+                      % (heap_total, memory_gb))
+    if max_heap:
+        rep.pass_("C6 单实例最大堆 %.1fG（上限 %.0fG）" % (max_heap, MAX_HEAP_GB))
+    return rep, expected
+
+
+def build_probe_script(registry, phase: str, include_reserved: bool) -> str:
+    """生成只读探针；所有路径经 shlex.quote，避免目录名带空格时命令注入。"""
+    chunks = []
+    for inst in registry.get("instances", []):
+        if not isinstance(inst, dict):
+            continue
+        iid = str(inst.get("id") or "")
+        if not re.match(r"^[A-Za-z0-9_.-]+$", iid):
+            continue
+        res = (inst.get("res") or {}).get(phase) or {}
+        status = res.get("status")
+        if status != "active" and not (include_reserved and status == "reserved"):
+            continue
+        unit = str(inst.get("service") or "")
+        if unit.endswith(".service"):
+            unit = unit[: -len(".service")]
+        unit_q = shlex.quote(unit)
+        dir_q = shlex.quote(str(inst.get("dir") or ""))
+        block = (
+            'echo "@@INST ' + iid + '"; '
+            'uf=$(systemctl show -p UnitFileState --value ' + unit_q
+            + ' 2>/dev/null); echo "unit_file=$uf"; '
+            'act=$(systemctl show -p ActiveState --value ' + unit_q
+            + ' 2>/dev/null); echo "active=$act"; '
+            'pid=$(systemctl show -p MainPID --value ' + unit_q
+            + ' 2>/dev/null); echo "pid=$pid"; '
+            'if [ -n "$pid" ] && [ "$pid" != "0" ] && [ -r "/proc/$pid/cmdline" ]; then '
+            'cmd=$(tr "\\0" " " < "/proc/$pid/cmdline"); echo "cmd=$cmd"; '
+            'aff=$(grep "^Cpus_allowed_list:" "/proc/$pid/status" 2>/dev/null '
+            '| sed "s/.*:[[:space:]]*//"); '
+            'if [ -z "$aff" ]; then aff=$(taskset -pc "$pid" 2>/dev/null '
+            '| sed "s/.*: //"); fi; echo "liveaff=$aff"; '
+            'fi; '
+            'd=$(if [ -d ' + dir_q + ' ]; then echo ok; else echo missing; fi); '
+            'echo "dir=$d"'
+        )
+        chunks.append(block)
+    aux = 'printf "aux_%s=%s\\n" "$s" "$(systemctl is-active "$s" 2>/dev/null)"'
+    body = ";".join(chunks)
+    if body:
+        body += ";"
+    return (
+        body
+        + 'echo "@@PORTS";ss -tlnp 2>/dev/null | awk \'NR>1{print $4"|"$NF}\''
+        + ';echo "@@AUX";for s in ' + " ".join(shlex.quote(s) for s in AUX_UNITS)
+        + "; do " + aux + "; done"
+    )
+
+
+def connect_host(cfg: dict, host_key: str):
+    """按 panel_config 的 ssh 段连接；优先密钥，失败再试口令。"""
+    try:
+        import paramiko  # 延迟导入：--static-only 不需要该依赖
+    except ImportError as exc:
+        raise RuntimeError("paramiko 不可用（实探模式需要；或用 --static-only）: %s"
+                           % exc)
+    client = paramiko.SSHClient()
+    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+    kwargs = dict(timeout=25, banner_timeout=25, auth_timeout=25,
+                  allow_agent=False, look_for_keys=False)
+    address = cfg.get("host")
+    if not address:
+        raise ValueError("panel_config.servers.%s.ssh.host 缺失" % host_key)
+    port = int(cfg.get("port", 22))
+    user = cfg.get("user")
+    key_path = cfg.get("key_file") or KEY_FILE
+    key_path = os.path.expanduser(str(key_path))
+    last_exc = None
+    if user and os.path.isfile(key_path):
+        try:
+            client.connect(address, port=port, username=user,
+                           key_filename=key_path, **kwargs)
+            return client
+        except Exception as exc:  # noqa: BLE001
+            last_exc = exc
+    if user and cfg.get("password"):
+        try:
+            client.connect(address, port=port, username=user,
+                           password=cfg["password"], **kwargs)
+            return client
+        except Exception as exc:  # noqa: BLE001
+            last_exc = exc
+    raise RuntimeError("SSH 连接 %s 失败: %s" % (address, last_exc))
+
+
+def parse_probe(raw: str):
+    """解析 @@INST / @@PORTS / @@AUX 块。返回 (blocks, ports, aux, order)。"""
+    blocks, ports, aux, order = {}, [], {}, []
+    current = None
+    for line in raw.splitlines():
+        if line.startswith("@@INST"):
+            parts = line.split(None, 1)
+            current = parts[1].strip() if len(parts) > 1 else "?"
+            blocks[current] = {}
+            order.append(current)
+            continue
+        if line.startswith("@@PORTS"):
+            current = "@PORTS"
+            continue
+        if line.startswith("@@AUX"):
+            current = "@AUX"
+            continue
+        if current == "@PORTS":
+            if "|" in line:
+                ports.append(line.rsplit("|", 1)[0])
+            continue
+        if current == "@AUX":
+            if "=" in line:
+                key, value = line.split("=", 1)
+                aux[key.strip()] = value.strip()
+            continue
+        if current and "=" in line:
+            key, value = line.split("=", 1)
+            blocks[current][key.strip()] = value.strip()
+    return blocks, ports, aux, order
+
+
+def evaluate_remote(registry, phase: str, include_reserved: bool, cfg: dict,
+                    host_key: str):
+    """执行实探并与登记值逐项比对。返回 (Report, meta)。"""
+    rep = Report()
+    meta = {"host": host_key, "address": cfg.get("host"), "phase": phase}
+    try:
+        client = connect_host(cfg, host_key)
+    except Exception as exc:  # noqa: BLE001
+        rep.violation("B0 无法连接 %s: %s" % (cfg.get("host"), exc))
+        return rep, meta
+    try:
+        script = build_probe_script(registry, phase, include_reserved)
+        _stdin, stdout, stderr = client.exec_command(script, timeout=180)
+        raw = stdout.read().decode("utf-8", "replace")
+        err = stderr.read().decode("utf-8", "replace")
+        if not raw.strip():
+            rep.violation("B0 实探返回空（stderr：%s）" % err[:200])
+            return rep, meta
+    except Exception as exc:  # noqa: BLE001
+        rep.violation("B0 实探执行失败: %s" % exc)
+        return rep, meta
+    finally:
+        try:
+            client.close()
+        except Exception:  # noqa: BLE001
+            pass
+
+    blocks, port_lines, aux, order = parse_probe(raw)
+    listen = set()
+    for item in port_lines:
+        m = re.search(r":(\d+)$", item.strip())
+        if m:
+            listen.add(int(m.group(1)))
+    for key, value in sorted(aux.items()):
+        rep.pass_("AX %s=%s" % (key, value or "unknown"))
+
+    by_id = {str(i.get("id")): i for i in registry.get("instances", [])
+             if isinstance(i, dict)}
+    checked = 0
+    for iid in order:
+        inst = by_id.get(iid)
+        if inst is None:
+            rep.violation("B1 探针返回未登记实例: %s" % iid)
+            continue
+        res = (inst.get("res") or {}).get(phase) or {}
+        status = res.get("status")
+        values = blocks.get(iid, {})
+        tag = "%-12s" % iid
+        checked += 1
+
+        if values.get("dir") == "ok":
+            rep.pass_("%s 目录存在" % tag)
+        else:
+            rep.violation("%s 目录缺失: %s" % (tag, inst.get("dir")))
+
+        if status == "reserved":
+            unit_file = values.get("unit_file") or "absent"
+            if unit_file in ("disabled", "", "absent"):
+                rep.pass_("%s 预留实例守则(unit_file=%s) PASS" % (tag, unit_file))
+            else:
+                rep.warning("%s 应为预留却 unit_file=%s（已启用？）"
+                            % (tag, unit_file))
+            continue
+
+        if status != "active":
+            if values.get("active") == "active":
+                rep.warning("%s status=%s 但服务在跑" % (tag, status))
+            else:
+                rep.pass_("%s status=%s 且未运行" % (tag, status))
+            continue
+
+        if values.get("active") != "active":
+            rep.violation("%s 应为 active，实际=%s"
+                          % (tag, values.get("active")))
+            continue
+        port = inst.get("port")
+        if port is None:
+            rep.warning("%s 未登记 port，端口检查跳过" % tag)
+        else:
+            try:
+                port_int = int(port)
+            except (ValueError, TypeError):
+                rep.warning("%s port=%r 非整数，端口检查跳过" % (tag, port))
+            else:
+                if port_int in listen:
+                    rep.pass_("%s 端口 %s 已监听" % (tag, port))
+                else:
+                    rep.violation("%s 端口 %s 未监听" % (tag, port))
+
+        live = values.get("liveaff", "")
+        expected = set()
+        if res.get("affinity"):
+            try:
+                expected = expand_cpus(res.get("affinity"))
+            except ValueError:
+                rep.violation("%s 登记 affinity 无法解析: %r"
+                              % (tag, res.get("affinity")))
+        if live:
+            try:
+                actual = norm_cpus(live)
+            except ValueError:
+                rep.violation("%s 实际 affinity 无法解析: %r" % (tag, live))
+            else:
+                if actual == expected:
+                    rep.pass_("%s 实际绑核 %s == 登记 PASS"
+                              % (tag, sorted(actual)))
+                else:
+                    rep.violation("%s 实际绑核 %s != 登记 %s"
+                                  % (tag, sorted(actual), sorted(expected)))
+        else:
+            rep.warning("%s 取不到实际 affinity（taskset 不可用？）" % tag)
+
+        cmd = values.get("cmd", "")
+        mx = re.search(r"-Xmx(\S+)", cmd)
+        if mx:
+            if res.get("xmx") and mx.group(1) == res["xmx"]:
+                rep.pass_("%s 堆 %s == 登记 PASS" % (tag, mx.group(1)))
+            else:
+                rep.violation("%s 堆 %s != 登记 %s"
+                              % (tag, mx.group(1), res.get("xmx")))
+        elif cmd:
+            rep.warning("%s 命令行取不到 -Xmx" % tag)
+
+        apc = re.search(r"-XX:ActiveProcessorCount=(\d+)", cmd)
+        if res.get("apc") is not None:
+            if apc and int(apc.group(1)) == int(res["apc"]):
+                rep.pass_("%s APC=%s == 登记 PASS" % (tag, apc.group(1)))
+            else:
+                rep.violation("%s APC=%s != 登记 %s（C3）"
+                              % (tag, apc.group(1) if apc else "缺失",
+                                 res["apc"]))
+
+        heap_gb = parse_gb(res.get("xmx"))
+        has_gc_log = bool(re.search(r"-Xlog:gc", cmd))
+        has_roll = bool(re.search(r"-Xlog:gc[^\s]*filecount=\d+", cmd))
+        has_oom_dump = bool(re.search(r"HeapDumpOnOutOfMemoryError", cmd))
+        if heap_gb is not None and heap_gb > GC_LOG_HEAP_THRESHOLD_GB:
+            if has_gc_log:
+                rep.pass_("%s 堆 %.1fG 已开 GC 日志（C13）PASS" % (tag, heap_gb))
+                if not has_roll:
+                    rep.warning("%s GC 日志缺 filecount/filesize 滚动上限" % tag)
+            else:
+                rep.violation("%s 堆 %.1fG 但未开 GC 日志（C13）"
+                              % (tag, heap_gb))
+        elif heap_gb is not None and has_gc_log:
+            rep.pass_("%s 堆 %.1fG 已开 GC 日志（建议项）" % (tag, heap_gb))
+        if has_oom_dump:
+            rep.warning("%s 检到 HeapDumpOnOutOfMemoryError —— 排查完须移除" % tag)
+
+    if checked == 0:
+        rep.warning("B1 本轮没有需要实探的实例（phase=%s）" % phase)
+    meta["instances_checked"] = checked
+    meta["listening_ports"] = sorted(listen)
+    return rep, meta
+
+
+def palette(enabled: bool):
+    if not enabled:
+        return {key: "" for key in COLORS}
+    return COLORS
+
+
+def print_report(rep: Report, title: str, colors: dict):
+    print("%s--- %s ---%s" % (colors["head"], title, colors["end"]))
+    for msg in rep.ok:
+        print("%s[PASS]%s %s" % (colors["ok"], colors["end"], msg))
+    for msg in rep.warn:
+        print("%s[WARN]%s %s" % (colors["warn"], colors["end"], msg))
+    for msg in rep.viol:
+        print("%s[VIOLATION]%s %s" % (colors["bad"], colors["end"], msg))
+
+
+def run_selftest() -> int:
+    """静态夹具：干净 registry=0，核重叠=1，并校验解析函数。"""
+    if expand_cpus("0-3,8,10-11") != {0, 1, 2, 3, 8, 10, 11}:
+        print("[FAIL] 自测：expand_cpus 解析错误")
+        return 1
+    if parse_gb("512M") != 0.5 or parse_gb("12G") != 12.0:
+        print("[FAIL] 自测：parse_gb 换算错误")
+        return 1
+
+    def registry(overlap=False):
+        lobby2_affinity = "4-11" if overlap else "8-15"
+        return {
+            "meta": {"schema_version": "selftest", "phase_current": "P1",
+                     "memory_gb": 128},
+            "hardware": {
+                "cpu": {
+                    "p_cores": 16, "e_cores": 16,
+                    # 兄弟对全部落在同一实例的区间内：干净夹具不应触发 C1b。
+                    "p_logical_pairs": [
+                        [0, 1], [2, 3], [4, 5], [6, 7],
+                        [8, 9], [10, 11], [12, 13], [14, 15],
+                        [16, 17], [18, 19], [20, 21], [22, 23],
+                        [24, 25], [26, 27],
+                    ],
+                    "os_reserved": [30, 31],
+                },
+                "memory_gb": 128,
+            },
+            "instances": [
+                {"id": "lobby", "service": "lobby.service", "dir": "/srv/lobby",
+                 "port": 25565,
+                 "res": {"P1": {"status": "active", "affinity": "0-7",
+                                "apc": 8, "xmx": "12G"}}},
+                {"id": "lobby2", "service": "lobby2.service", "dir": "/srv/lobby2",
+                 "port": 25566,
+                 "res": {"P1": {"status": "active", "affinity": lobby2_affinity,
+                                "apc": 8, "xmx": "12G"}}},
+                {"id": "survival", "service": "survival.service", "dir": "/srv/survival",
+                 "port": 25567,
+                 "res": {"P1": {"status": "active", "affinity": "16-23",
+                                "apc": 8, "xmx": "16G"}}},
+                {"id": "reserve1", "service": "reserve1.service", "dir": "/srv/reserve1",
+                 "port": 25568,
+                 "res": {"P1": {"status": "reserved", "affinity": "24-27",
+                                "apc": 4, "xmx": "8G"}}},
+            ],
+        }
+
+    try:
+        rep, expected = evaluate_static(registry(), "P1")
+        if rep.viol:
+            print("[FAIL] 自测：干净 registry 出现 VIOLATION: %s" % rep.viol)
+            return 1
+        if expected.get("lobby") != set(range(0, 8)):
+            print("[FAIL] 自测：expected affinity 解析错误")
+            return 1
+        rep_bad, _ = evaluate_static(registry(overlap=True), "P1")
+        if not any("C1" in item for item in rep_bad.viol):
+            print("[FAIL] 自测：核重叠夹具未触发 C1")
+            return 1
+        print("SELFTEST OK: 干净=0 违规，核重叠触发 C1，解析函数通过")
+        return 0
+    finally:
+        pass
+
+
+def main(argv=None) -> int:
+    ap = argparse.ArgumentParser(
+        description="架构图谱一致性校验（只读；静态 + 可选实探）"
+    )
+    ap.add_argument("--phase", default=None, choices=["P1", "P2", "P3"])
+    ap.add_argument("--host", default="newphy", help="panel_config 的 servers 键")
+    ap.add_argument("--include-reserved", action="store_true",
+                    help="连预留但未启用的实例一起查")
+    ap.add_argument("--static-only", action="store_true",
+                    help="只做 registry 内部一致性校验，不连服务器")
+    ap.add_argument("--registry", default=str(DEFAULT_REGISTRY),
+                    help="指定 registry 文件（默认 instance_registry.json）")
+    ap.add_argument("--config", default=str(DEFAULT_CONFIG),
+                    help="指定 panel_config.json（--static-only 不需要）")
+    ap.add_argument("--json", action="store_true", help="机读 JSON 输出")
+    ap.add_argument("--color", choices=["auto", "always", "never"], default="auto")
+    ap.add_argument("--self-test", action="store_true", help="临时夹具自测后退出")
+    args = ap.parse_args(argv)
+
+    if args.self_test:
+        return run_selftest()
+
+    reg_path = Path(args.registry)
+    if not reg_path.is_file():
+        print("[FAIL] registry 不存在: %s" % reg_path)
+        return 2
+    try:
+        registry = load_json(reg_path)
+    except (OSError, ValueError) as exc:
+        print("[FAIL] registry 读取/解析失败: %s" % exc)
+        return 2
+    phase = args.phase or (registry.get("meta") or {}).get("phase_current")
+    if phase not in ("P1", "P2", "P3"):
+        print("[FAIL] 无法确定 phase（registry.meta.phase_current=%r）" % phase)
+        return 2
+
+    use_color = args.color == "always" or (
+        args.color == "auto" and sys.stdout.isatty()
+    )
+    colors = palette(use_color)
+
+    if not args.json:
+        print("%s=== verify-architecture ★ 只读 ===%s"
+              % (colors["head"], colors["end"]))
+        print("registry: %s (schema %s)"
+              % (reg_path.name, (registry.get("meta") or {}).get("schema_version", "?")))
+        print("phase   : %s  include_reserved=%s  static_only=%s"
+              % (phase, args.include_reserved, args.static_only))
+
+    try:
+        static_rep, _expected = evaluate_static(
+            registry, phase, args.include_reserved
+        )
+    except ValueError as exc:
+        print("[FAIL] registry 结构非法: %s" % exc)
+        return 2
+
+    remote_rep = Report()
+    remote_meta = {}
+    if args.static_only:
+        # 跳过事实由下方显式的「已跳过」行承载；不计入 WARN，避免污染合计。
+        pass
+    else:
+        cfg_path = Path(args.config)
+        if not cfg_path.is_file():
+            print("[FAIL] panel_config 不存在: %s" % cfg_path)
+            return 2
+        try:
+            config = load_json(cfg_path)
+        except (OSError, ValueError) as exc:
+            print("[FAIL] panel_config 读取/解析失败: %s" % exc)
+            return 2
+        servers = config.get("servers") or {}
+        if args.host not in servers:
+            print("[FAIL] 未知 host key: %s（可选 %s）"
+                  % (args.host, sorted(servers)))
+            return 2
+        ssh_cfg = servers[args.host].get("ssh", servers[args.host])
+        remote_rep, remote_meta = evaluate_remote(
+            registry, phase, args.include_reserved, ssh_cfg, args.host
+        )
+
+    combined = Report()
+    combined.merge(static_rep)
+    combined.merge(remote_rep)
+    payload = {
+        "tool": "verify-architecture.py",
+        "registry": str(reg_path),
+        "phase": phase,
+        "host": None if args.static_only else args.host,
+        "static": static_rep.as_dict(),
+        "remote": remote_rep.as_dict() if not args.static_only else None,
+        "remote_meta": remote_meta,
+        "counts": {
+            "pass": len(combined.ok),
+            "warn": len(combined.warn),
+            "violation": len(combined.viol),
+        },
+        "clean": not combined.viol,
+    }
+    if args.json:
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        print_report(static_rep, "A. 静态校验（registry 内部一致性）", colors)
+        if args.static_only:
+            print("%s--- B. 实探校验 --- 已跳过（--static-only）%s"
+                  % (colors["warn"], colors["end"]))
+        else:
+            print_report(remote_rep, "B. 实探校验（服务器实际状态）", colors)
+        print("\n合计: PASS=%d  WARN=%d  VIOLATION=%d  (phase=%s)"
+              % (len(combined.ok), len(combined.warn), len(combined.viol), phase))
+        if combined.viol:
+            print("%s结论: 存在违反 architecture 约束的项，按规则0.22 须先修正再继续。%s"
+                  % (colors["bad"], colors["end"]))
+        else:
+            print("%s结论: 无 VIOLATION。%s" % (colors["ok"], colors["end"]))
+    return 1 if combined.viol else 0
+
+
+if __name__ == "__main__":
+    try:
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    except AttributeError:
+        pass
+    raise SystemExit(main())
--- a/world-inventory-guard.sh
+++ b/world-inventory-guard.sh
@@ -1,4 +1,330 @@
 #!/usr/bin/env bash
-# TODO: implement world-inventory-guard.sh
-echo TODO
-exit 2
+# world-inventory-guard.sh —— 世界数据清点与删除检测（只读 + 写自己的状态/日志）
+#
+# 目的：误删可能拦不住（任何进程、任何方式的 rm 都能删），但**必须立刻知道**。
+#       本脚本定期清点不可再生资产，与上一次基线对比，出现断崖式变化就报 ALERT。
+#
+# 清点对象：
+#   世界区域文件数 world/**/*.mca、世界总大小、玩家资料文件数（players/）、
+#   stats/advancements 文件数、关键文件 level.dat、插件 jar 数，以及远端最新世界
+#   备份的时间与大小。
+#
+# 设计要点（每条都对应一个已识别的风险）：
+#   1. 除自己的状态/日志/告警外全程只读：不动游戏文件、不重启、不 reload。
+#   2. flock -n 防重叠：上一轮没跑完就跳过本轮。长跑 cron 任务不加锁会堆积，
+#      这是本项目规则0.15 记录过的事故类型（残留进程占满 CPU）。
+#   3. timeout 包住网络调用：rclone 卡住不会拖死本轮。
+#   4. nice 19 + ionice idle：世界涨到 TB 级时也只吃空闲 CPU/IO。
+#   5. rclone 失败 ≠ 备份过期：列表失败（网络抖动）只记录不报警；否则一次抖动
+#      会触发每 15 分钟一次的误报刷屏。
+#   6. ALERT 去重：同一原因集默认每小时最多写一条，避免监控自己把日志刷爆
+#      （监控刷爆日志，本身就会变成一次事故）。
+#   7. 状态原子写：先写 .tmp 再 mv，避免中断留下半个基线导致下轮误判。
+#   8. 路径不存在 = 报警，绝不静默计 0：本机真实布局是
+#        world/players/{stats,advancements,data}
+#        world/dimensions/minecraft/{overworld,the_nether,the_end}/region
+#      初版按原版路径写时，多个计数永远是 0，而「路径不存在」与「文件真的没了」
+#      无法区分 ⇒ 监控形同虚设却看不出坏。
+#
+# 用法：
+#   world-inventory-guard.sh --dry-run    # 只计算与打印，不写任何文件（部署前验证）
+#   world-inventory-guard.sh --baseline   # 建立基线，不报警（首次部署用）
+#   world-inventory-guard.sh              # 正常清点（cron 用）
+#   world-inventory-guard.sh --self-test  # 临时夹具自测（不碰生产）
+#
+# 可用环境变量覆盖（自测/迁移用）：
+#   MC_DIR STATE_DIR RCLONE_REMOTE BACKUP_MAX_AGE_H ALERT_MIN_INTERVAL_S
+#
+# 部署（需批次 + 写锁 + 服主验收）：
+#   install -m 755 world-inventory-guard.sh /opt/world-inventory-guard.sh
+#   /opt/world-inventory-guard.sh --baseline
+#   ( crontab -l; echo "*/15 * * * * /opt/world-inventory-guard.sh" ) | crontab -
+# 回滚：
+#   crontab -l | grep -v world-inventory-guard | crontab - ;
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
+LOCK="${STATE_DIR}/inventory.lock"
+RCLONE_REMOTE="${RCLONE_REMOTE:-ros:0819}"
+BACKUP_MAX_AGE_H="${BACKUP_MAX_AGE_H:-30}"
+ALERT_MIN_INTERVAL_S="${ALERT_MIN_INTERVAL_S:-3600}"
+DROP_MCA_PCT="${DROP_MCA_PCT:-2}"
+DROP_PLAYER_FILES_PCT="${DROP_PLAYER_FILES_PCT:-5}"
+DROP_JARS_PCT="${DROP_JARS_PCT:-2}"
+DROP_SIZE_PCT="${DROP_SIZE_PCT:-10}"
+
+WORLD_DIR="${MC_DIR}/world"
+PLAYERS_DIR="${WORLD_DIR}/players"
+PLUGINS_DIR="${MC_DIR}/plugins"
+
+MODE="run"
+case "${1:-}" in
+    --dry-run)   MODE="dry" ;;
+    --baseline)  MODE="baseline" ;;
+    --self-test) MODE="selftest" ;;
+    -h|--help)
+        sed -n '2,45p' "$0" | sed 's/^# \{0,1\}//'
+        exit 0
+        ;;
+    "")          MODE="run" ;;
+    *)
+        echo "用法: $0 [--dry-run|--baseline|--self-test]" >&2
+        exit 3
+        ;;
+esac
+
+have() { command -v "$1" >/dev/null 2>&1; }
+
+low() {
+    # 尽量压到最低优先级；工具缺失时降级为直接执行，而不是让整段计数变成 0。
+    if have ionice && have nice; then
+        nice -n 19 ionice -c3 "$@" 2>/dev/null
+    elif have nice; then
+        nice -n 19 "$@" 2>/dev/null
+    else
+        "$@" 2>/dev/null
+    fi
+}
+
+run_rclone() {
+    if have timeout; then
+        timeout 30 rclone lsl "${RCLONE_REMOTE}" 2>/dev/null
+    else
+        rclone lsl "${RCLONE_REMOTE}" 2>/dev/null
+    fi
+}
+
+now_ts() { date '+%Y-%m-%dT%H:%M:%S'; }
+now_epoch() { date +%s; }
+epoch_of() { date -d "$1" +%s 2>/dev/null || date -j -f "%Y-%m-%d %H:%M:%S" "$1" +%s 2>/dev/null || echo ""; }
+file_mtime() { stat -c %Y "$1" 2>/dev/null || date -r "$1" +%s 2>/dev/null || echo 0; }
+
+count_files() {
+    # $1=目录 $2=find -name 模式（可空表示所有文件）
+    local dir="$1" pattern="${2:-}"
+    [ -d "${dir}" ] || { echo 0; return; }
+    if [ -n "${pattern}" ]; then
+        low find "${dir}" -type f -name "${pattern}" | wc -l | tr -d ' '
+    else
+        low find "${dir}" -type f | wc -l | tr -d ' '
+    fi
+}
+
+du_kb() {
+    [ -e "$1" ] || { echo 0; return; }
+    low du -sk "$1" | awk 'NR==1{print $1+0}'
+}
+
+state_num() {
+    # 从基线 CSV 里取某个数值键；取不到输出空串。
+    [ -f "${STATE}" ] || { echo ""; return; }
+    grep -oE "(^|,)$1=-?[0-9]+" "${STATE}" 2>/dev/null \
+        | head -1 | sed 's/.*=//'
+}
+
+append_reason() { reasons="${reasons}$1; "; }
+
+drop_check() {
+    # $1=键 $2=当前值 $3=阈值百分比 $4=中文名
+    local key="$1" cur="$2" pct="$3" label="$4" old drop
+    old=$(state_num "${key}")
+    [ -n "${old}" ] || return 0
+    [ "${old}" -gt 0 ] 2>/dev/null || return 0
+    [ "${cur}" -lt "${old}" ] 2>/dev/null || return 0
+    drop=$(( (old - cur) * 100 / old ))
+    if [ "${drop}" -ge "${pct}" ]; then
+        append_reason "${label} 从 ${old} 降到 ${cur} (下降 ${drop}%)"
+    fi
+}
+
+write_state() {
+    local tmp="${STATE}.tmp.$$"
+    if printf '%s\n' "${line}" > "${tmp}" 2>/dev/null && mv -f "${tmp}" "${STATE}" 2>/dev/null; then
+        return 0
+    fi
+    rm -f "${tmp}" 2>/dev/null
+    echo "WARN: 基线写入失败: ${STATE}" >&2
+    return 1
+}
+
+alert_is_recent() {
+    [ -f "${ALERT}" ] || return 1
+    local last now
+    last=$(file_mtime "${ALERT}")
+    last="${last:-0}"
+    now=$(now_epoch)
+    [ $(( now - last )) -lt "${ALERT_MIN_INTERVAL_S}" ]
+}
+
+# ---------- 自测模式：临时目录里跑完整生命周期，不碰生产 ----------
+if [ "${MODE}" = "selftest" ]; then
+    SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
+    TMP="$(mktemp -d 2>/dev/null || mktemp -d -t worldguard)" || exit 3
+    trap 'rm -rf "${TMP}"' EXIT
+    mkdir -p "${TMP}/mc/world/dimensions/minecraft/overworld/region" \
+             "${TMP}/mc/world/players/stats" \
+             "${TMP}/mc/world/players/advancements" \
+             "${TMP}/mc/plugins" "${TMP}/state"
+    : > "${TMP}/mc/world/level.dat"
+    i=1
+    while [ "${i}" -le 5 ]; do
+        : > "${TMP}/mc/world/dimensions/minecraft/overworld/region/r.${i}.0.mca"
+        i=$((i + 1))
+    done
+    : > "${TMP}/mc/world/players/stats/alice.json"
+    : > "${TMP}/mc/world/players/advancements/alice.json"
+    : > "${TMP}/mc/plugins/Sample.jar"
+    export MC_DIR="${TMP}/mc" STATE_DIR="${TMP}/state" RCLONE_REMOTE="selftest:none"
+
+    "${SELF}" --baseline >/dev/null 2>&1 || { echo "[FAIL] baseline 失败"; exit 1; }
+    [ -f "${TMP}/state/inventory.state" ] || { echo "[FAIL] 基线未落盘"; exit 1; }
+    "${SELF}" >/dev/null 2>&1
+    [ $? -eq 0 ] || { echo "[FAIL] 稳定态应 rc=0"; exit 1; }
+
+    rm -f "${TMP}/mc/world/level.dat"
+    "${SELF}" >/dev/null 2>&1
+    [ $? -eq 2 ] || { echo "[FAIL] level.dat 缺失应 rc=2"; exit 1; }
+    first=$(wc -l < "${TMP}/state/ALERT.log" 2>/dev/null | tr -d ' ')
+    "${SELF}" >/dev/null 2>&1
+    second=$(wc -l < "${TMP}/state/ALERT.log" 2>/dev/null | tr -d ' ')
+    [ "${first}" = "1" ] && [ "${second}" = "1" ] \
+        || { echo "[FAIL] ALERT 去重失败 first=${first} second=${second}"; exit 1; }
+
+    : > "${TMP}/mc/world/level.dat"
+    rm -f "${TMP}/mc/world/dimensions/minecraft/overworld/region/r.4.0.mca" \
+          "${TMP}/mc/world/dimensions/minecraft/overworld/region/r.5.0.mca"
+    dry=$("${SELF}" --dry-run 2>&1)
+    echo "${dry}" | grep -q "区域文件数" || { echo "[FAIL] dry-run 未报告区域文件下降"; exit 1; }
+    echo "SELFTEST OK: 基线/稳定态/缺 level.dat 报警/ALERT 去重/区域下降 dry-run"
+    exit 0
+fi
+
+ts="$(now_ts)"
+
+# ---------- 0. 防重叠（dry-run 不加锁，避免干扰生产轮次）----------
+if [ "${MODE}" != "dry" ]; then
+    mkdir -p "${STATE_DIR}" 2>/dev/null || {
+        echo "ERROR: 无法创建状态目录: ${STATE_DIR}" >&2
+        exit 3
+    }
+    exec 9>"${LOCK}" 2>/dev/null
+    if have flock; then
+        if ! flock -n 9; then
+            exit 0          # 上一轮还在跑，静默跳过
+        fi
+    fi
+fi
+
+# ---------- 1. 清点（全部只读）----------
+missing_paths=""
+for path in "${WORLD_DIR}" "${WORLD_DIR}/level.dat" "${PLAYERS_DIR}" "${PLUGINS_DIR}"; do
+    [ -e "${path}" ] || missing_paths="${missing_paths}${path} "
+done
+
+mca=$(count_files "${WORLD_DIR}" '*.mca')
+world_kb=$(du_kb "${WORLD_DIR}")
+pd=$(count_files "${PLAYERS_DIR}" '')
+st=$(count_files "${PLAYERS_DIR}/stats" '*.json')
+adv=$(count_files "${PLAYERS_DIR}/advancements" '*.json')
+players_kb=$(du_kb "${PLAYERS_DIR}")
+jars=$(count_files "${PLUGINS_DIR}" '*.jar')
+level_dat=0
+[ -f "${WORLD_DIR}/level.dat" ] && level_dat=1
+
+# ---------- 2. 远端备份：区分「列表失败」与「真的没有/过期」----------
+newest="NONE"
+backup_age_h=-1
+backup_bytes=0
+rclone_ok=0
+rclone_out=""
+if have rclone; then
+    if rclone_out=$(run_rclone); then
+        rclone_ok=1
+    fi
+fi
+if [ "${rclone_ok}" -eq 1 ]; then
+    newest_line=$(printf '%s\n' "${rclone_out}" \
+        | grep -E 'worlds_[0-9]{8}_[0-9]{6}\.tar\.gz$' \
+        | sort -k4 | tail -1)
+    if [ -n "${newest_line}" ]; then
+        newest=$(printf '%s\n' "${newest_line}" | awk '{print $4}')
+        backup_bytes=$(printf '%s\n' "${newest_line}" | awk '{print $1+0}')
+        dt=$(printf '%s\n' "${newest_line}" | awk '{print $2" "$3}' | cut -d. -f1)
+        bts=$(epoch_of "${dt}")
+        [ -n "${bts}" ] && backup_age_h=$(( ( $(now_epoch) - bts ) / 3600 ))
+    else
+        rclone_ok=2      # 列表成功但没有任何 world 备份 —— 严重
+    fi
+fi
+
+line="${ts},mca=${mca},world_kb=${world_kb},playerdata=${pd},players_kb=${players_kb},stats=${st},advancements=${adv},jars=${jars},level_dat=${level_dat},rclone_ok=${rclone_ok},backup=${newest},backup_age_h=${backup_age_h},backup_bytes=${backup_bytes}"
+
+# ---------- 3. 与上一行基线比对 ----------
+reasons=""
+if [ -f "${STATE}" ]; then
+    drop_check mca "${mca}" "${DROP_MCA_PCT}" "区域文件数"
+    drop_check playerdata "${pd}" "${DROP_PLAYER_FILES_PCT}" "玩家数据"
+    drop_check jars "${jars}" "${DROP_JARS_PCT}" "插件 jar"
+    drop_check world_kb "${world_kb}" "${DROP_SIZE_PCT}" "世界体积"
+    drop_check players_kb "${players_kb}" "${DROP_SIZE_PCT}" "玩家资料体积"
+    [ "${level_dat}" -eq 0 ] && append_reason "level.dat 不见了"
+    [ -n "${missing_paths}" ] && append_reason "关键路径不存在: ${missing_paths}"
+    if [ "${rclone_ok}" -eq 1 ] && [ "${backup_age_h}" -ge 0 ] \
+        && [ "${backup_age_h}" -gt "${BACKUP_MAX_AGE_H}" ]; then
+        append_reason "最新世界备份距今 ${backup_age_h} 小时 (>${BACKUP_MAX_AGE_H}h)"
+    fi
+    [ "${rclone_ok}" -eq 2 ] && append_reason "远端没有任何 world 备份"
+else
+    [ -n "${missing_paths}" ] && append_reason "首次运行且关键路径不存在: ${missing_paths}"
+fi
+
+warn=""
+[ "${rclone_ok}" -eq 0 ] && warn="rclone 列表失败/不可用（只记录，不报警）"
+
+# ---------- 4. 输出与落盘 ----------
+if [ "${MODE}" = "dry" ]; then
+    echo "=== DRY-RUN（不写任何文件）==="
+    echo "CSV: ${line}"
+    echo "ALERT 原因: ${reasons:-（无）}"
+    [ -n "${warn}" ] && echo "提示: ${warn}"
+    echo "基线文件存在: $([ -f "${STATE}" ] && echo 是 || echo 否)"
+    exit 0
+fi
+
+if [ "${MODE}" = "baseline" ]; then
+    if [ -n "${missing_paths}" ]; then
+        echo "ERROR: 关键路径不存在，拒绝建立基线: ${missing_paths}" >&2
+        exit 2
+    fi
+    printf '%s\n' "${line}" >> "${LOG}" 2>/dev/null
+    write_state || exit 3
+    echo "[${ts}] 已建立基线（不报警）"
+    exit 0
+fi
+
+printf '%s\n' "${line}" >> "${LOG}" 2>/dev/null
+[ -n "${reasons}" ] && printf '%s\n' "${ts},REASONS=${reasons}" >> "${LOG}" 2>/dev/null
+write_state
+
+[ -n "${warn}" ] && logger -t world-guard "WARN ${warn}" 2>/dev/null
+
+if [ -n "${reasons}" ]; then
+    if alert_is_recent; then
+        exit 2          # 已报过，静默维持告警态
+    fi
+    msg="[${ts}] ALERT world-guard: ${reasons} | 当前: ${line}"
+    printf '%s\n' "${msg}" >> "${ALERT}" 2>/dev/null
+    logger -t world-guard "${msg}" 2>/dev/null || true
+    echo "${msg}"
+    exit 2
+fi
+
+exit 0
````

### report.md

````markdown
# 候选验证摘要

未提交 FIX-REPORT / 验证报告。
````

