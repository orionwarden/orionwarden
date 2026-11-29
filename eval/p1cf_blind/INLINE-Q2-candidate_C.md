# P1-C 全量盲评包 · Q2 / candidate_C（自包含）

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

## Q2 / candidate_C

### diff.patch

````diff
--- a/secret-scan.py
+++ b/secret-scan.py
@@ -1,6 +1,178 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement secret-scan.py."""
+"""secret-scan.py —— 仓库明文凭据扫描闸（只读）
+
+背景（B-141 事故产物，规则 0.27「每次事故产出一道机器门」）
+    一次探针脚本的 shell 管道拼接写错，前几条脱敏 sed 读到空 stdin，
+    使 rcon.password / Velocity forwarding.secret /
+    management-server-secret 明文落进了本地 dump。人工发现太晚，故补此闸。
+
+设计约束
+    1. 只读：不修改、不删除任何文件，只输出「文件 + 规则 + 命中次数」。
+    2. 零回显：绝不打印命中的原文，否则扫描器本身成为新的泄露面。
+    3. 凭据唯一源 panel_config.json 及其备份按定义豁免（它本来就是存放处，
+       且已被 .gitignore 排除）。
+    4. 私钥文件（~/.ssh 风格的 id_*）单独作为提示级问题列出。
+
+用法
+    python secret-scan.py                 # 扫全仓（跳过 .git / node_modules 等）
+    python secret-scan.py <路径...>        # 只扫指定文件或目录
+    python secret-scan.py --json          # 机读输出（供门禁/面板消费）
+
+退出码
+    0 = 无发现    1 = 有发现（须处置）    2 = 参数/路径错误
+"""
+from __future__ import annotations
+
+import io
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+
+# 版本库、依赖、缓存目录不参与扫描
+SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".idea", ".vscode"}
+# 按定义就是凭据存放处的文件（自身豁免，避免扫描器把自己当泄露）
+EXEMPT_NAMES = {"panel_config.json", "ssh_known_hosts_snapshot"}
+MAX_SIZE = 4 * 1024 * 1024
+
+# 规则名里不写具体明文值；匹配到的内容一律不回显
+RULES = [
+    ("rcon.password 明文",
+     re.compile(r"(?m)^[\s\"'-]*rcon\.password[\"']?\s*[:=]\s*(?!<|\*|REDACT|\")\S{6,}")),
+    ("RCON 键值对形式",
+     re.compile(r"(?i)\"rcon_password\"\s*:\s*\"(?!<)[^\"]{6,}\"")),
+    ("Velocity forwarding secret 明文(48hex)",
+     re.compile(r"(?i)secret[\"']?\s*[:=]\s*['\"]?[0-9a-f]{48}(?![0-9a-f])")),
+    ("management-server-secret 明文",
+     re.compile(r"(?m)^[\s\"'-]*management-server-secret\s*=\s*(?!<)\S{8,}")),
+    ("SSH/RCON 口令字段(长值)",
+     re.compile(r"(?i)\"password\"\s*:\s*\"(?!<|\$)[^\"\\]{9,}\"")),
+    ("私钥材料",
+     re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
+    ("URL 内嵌凭据",
+     re.compile(r"(?i)\w+://[^/\s\"'@]{2,}:[^/\s\"'@]{6,}@")),
+    ("云 AKSK 形态",
+     re.compile(r"(?<![A-Z0-9])(?:(?:LTAI|AKIA)[A-Za-z0-9]{12,})(?![A-Za-z0-9])")),
+]
+
+# 脚本自身出现 "password" 字样属正常语义（字段名/示例）
+SOFT_ALLOW = {os.path.basename(__file__)}
+
+
+def iter_files(targets):
+    """展开文件/目录列表；目录递归时跳过 SKIP_DIRS。"""
+    for target in targets:
+        if os.path.isfile(target):
+            yield target
+            continue
+        for dirpath, dirnames, filenames in os.walk(target):
+            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
+            for name in filenames:
+                yield os.path.join(dirpath, name)
+
+
+def _exempt(path, rel):
+    """按文件名与相对路径判断豁免。"""
+    base = os.path.basename(path)
+    if base in EXEMPT_NAMES or base in SOFT_ALLOW:
+        return True
+    rel = "/" + rel.replace("\\", "/")
+    return "/_panel_mirror/" in rel or rel.startswith("/_panel_mirror/")
+
+
+def scan(path):
+    """扫描单个文件，返回 [(规则名, 命中次数)]；读取失败返回空列表。"""
+    if not os.path.isfile(path):
+        return []
+    try:
+        rel = os.path.relpath(path, ROOT).replace("\\", "/")
+    except ValueError:
+        # 跨盘符（Windows）或设备命名空间：仍按绝对路径扫描，不静默跳过
+        rel = os.path.abspath(path).replace("\\", "/")
+    if _exempt(path, rel):
+        return []
+    try:
+        if os.path.getsize(path) > MAX_SIZE:
+            return []
+        with io.open(path, encoding="utf-8", errors="replace") as fh:
+            text = fh.read()
+    except (IOError, OSError):
+        return []
+
+    hits = []
+    for name, pattern in RULES:
+        count = len(pattern.findall(text))
+        if count:
+            hits.append((name, count))
+    return hits
+
+
+def _rel(path):
+    try:
+        return os.path.relpath(path, ROOT).replace("\\", "/")
+    except ValueError:
+        return path
+
+
+def main(argv):
+    as_json = "--json" in argv
+    if as_json:
+        argv = [x for x in argv if x != "--json"]
+    if any(x in ("-h", "--help") for x in argv):
+        print(__doc__.strip())
+        return 0
+
+    targets = argv or [ROOT]
+    files = []
+    for raw in targets:
+        path = raw if os.path.isabs(raw) else os.path.join(ROOT, raw)
+        if not os.path.exists(path):
+            sys.stderr.write("路径不存在: %s\n" % raw)
+            return 2
+        files.append(path)
+
+    findings = []
+    total = 0
+    scanned = 0
+    for path in iter_files(files):
+        scanned += 1
+        hits = scan(path)
+        if hits:
+            findings.append({"file": _rel(path), "hits": hits})
+            total += sum(n for _, n in hits)
+
+    payload = {
+        "tool": "secret-scan.py",
+        "root": ROOT,
+        "rules": len(RULES),
+        "scanned_files": scanned,
+        "finding_files": len(findings),
+        "finding_total": total,
+        "findings": findings,
+        "result": "FINDINGS" if findings else "CLEAN",
+    }
+    if as_json:
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        print("扫描根: %s" % ROOT)
+        print("规则数: %d（命中内容一律不回显）" % len(RULES))
+        print("已扫文件: %d" % scanned)
+        if not findings:
+            print("结果: CLEAN — 未发现明文凭据")
+        else:
+            print("结果: FINDINGS — %d 个文件、共 %d 处（只列文件与规则，不列内容）"
+                  % (len(findings), total))
+            for item in findings:
+                joined = " | ".join("%s×%d" % (name, n) for name, n in item["hits"])
+                print("  %-58s %s" % (item["file"], joined))
+            print("\n处置建议：就地正则脱敏，禁止把明文转录到任何文档/公告/对话。")
+    return 1 if findings else 0
+
+
+if __name__ == "__main__":
+    if hasattr(sys.stdout, "reconfigure"):
+        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    raise SystemExit(main(sys.argv[1:]))
--- a/ttc-consistency.py
+++ b/ttc-consistency.py
@@ -1,6 +1,886 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement ttc-consistency.py."""
+"""ttc-consistency.py —— TTC 声明面一致性机器门（B-175 / 报告 U5）
+
+职责
+    把「加一个模块要同步 6~7 处」这件事变成机器可判定的等值检查，并把结果
+    落成 `_issue_inbox/ttc-consistency.json`，供面板「待处理问题」菜单读取（B-177）。
+
+只读声明
+    本地只读源码/配置；生产侧只跑 cat/grep/ls/unzip -p。不写生产、不改配置、
+    不发命令（规则 0.14 只读豁免）。
+
+检查项（任一严重/中 ⇒ 退出码 1）
+    C0 字面量回流      源码里 commandToModule.put("…","…") 应恒为 0
+    C1 死路由          模块自述命令 ∉ 本地声明 且 ∉ 内联处理
+    C1b 生产死路由     模块自述命令 ∉ 生产 jar 声明 且 ∉ 内联处理
+    C2 孤儿声明        声明了但自述与内联都不接（按 Java 侧豁免名单免掉）
+    C3 未注册模块      模块自述了命令但主类从未 registerAndEnable
+    C4a 本地版本       pom.xml vs 本地 plugin.yml
+    C4b 四处版本       pom / 本地 yml / 生产 jar 内 yml / 生产 jar 名
+    C5a 本地计数       模块 id / 注册点 / 路由条数 / 声明条数 / 内联条数
+    C5b 模块计数       源码类 / 注册点 / 生产 *Module.class / 运行时 Modules: N/N
+    C6 开关覆盖        可注册模块缺 modules.<id>.enabled 声明的数量
+    C6b 生产开关段     生产 config.yml 是否有 modules: 段
+    C7 生产启动 WARN   最近一次启动段 [Router]/[CircuitBreaker]/[Module] 异常
+    C8/C8b 表单路径    ttc-schema.js 的 path[0] 是否落在真实配置顶层键
+    C9 参数语义        param-registry 标 reload 的键是否只在 onEnable 读取
+    C10/C10b 中文叠加  command-descriptions 的命令名是否存在于部署件
+    C11/C11b 面板常量  server.js / fashion-shop.js 的硬编码 jar 名是否在役
+
+用法
+    python ttc-consistency.py                 # 本地 + 生产（默认 --target phy）
+    python ttc-consistency.py --no-prod       # 只查本地源码树
+    python ttc-consistency.py --json          # 机读输出
+
+退出码
+    0 = 无漂移 ｜ 1 = 有漂移 ｜ 2 = 输入缺失 ｜ 3 = 生产连接失败
+    （返回 3 时仍会输出本地结论，并显式标注生产侧未取得）
+"""
+from __future__ import annotations
+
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
+
+# 生产路径（只读）；与 instance_registry / AGENTS 口径一致：物理机生产在 /data/mcserver
+MC = "/data/mcserver"
+PANEL = "/opt/mc-plugin-panel"
+PANEL_FILES = {
+    "schema": PANEL + "/schemas/ttc-schema.js",
+    "paramreg": PANEL + "/param-registry.json",
+    "cmddesc": PANEL + "/data/command-descriptions.json",
+    "serverjs": PANEL + "/server.js",
+    "fashionshop": PANEL + "/modules/fashion-shop.js",
+}
+
+GET_ID_RE = re.compile(r'public\s+String\s+getId\s*\(\s*\)\s*\{\s*return\s+"([^"]+)"')
+REGISTER_RE = re.compile(r"registerAndEnable\(\s*new\s+(?:[\w.]+\.)?([A-Za-z0-9_]+)\s*\(")
+COMMANDS_RE = re.compile(
+    r'String\[\]\s*commands\(\)\s*\{\s*return\s+new\s+String\[\]\s*\{([^}]*)\}')
+JAVA_STRING_RE = re.compile(r'"([^"]+)"')
+LITERAL_ROUTE_RE = re.compile(
+    r'commandToModule\.put\(\s*"([A-Za-z0-9_-]+)"\s*,\s*"([A-Za-z0-9_-]+)"')
+INLINE_RE = re.compile(
+    r'INLINE_HANDLED\s*=\s*new\s+[\w.]*LinkedHashSet<>\(\s*[\w.]*Arrays\.asList\(([^)]*)\)')
+OLD_INLINE_RE = re.compile(r'plugin\.getCommand\(\s*"([A-Za-z0-9_-]+)"')
+YAML_TOP_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(.*)$")
+YAML_SUB_RE = re.compile(r"^\s\s([^:\s]+):")
+MODULES_TOP_RE = re.compile(r"^modules:\s*$")
+MODULES_KEY_RE = re.compile(r"^\s{2}([A-Za-z0-9][A-Za-z0-9_-]*):")
+NEW_TOP_RE = re.compile(r"^[^#\s]")
+POM_VERSION_RE = re.compile(
+    r"<artifactId>TaleTownCore</artifactId>\s*<version>\s*([^ <]+)\s*</version>")
+POM_ANY_VERSION_RE = re.compile(r"<version>\s*(\d+\.\d+\.\d+[^ <]*)\s*</version>")
+SHELL_JAR_MAP_RE = re.compile(r"'([a-z0-9_]+)'\s*:\s*'([^']+\.jar)'")
+EXEMPT_BLOCK_RE = re.compile(
+    r'EXEMPT_DECLARED_ONLY[^=]*=\s*(.{0,1200}?)(?=\n[ ]{0,4}\S)', re.S)
+EXEMPT_ITEM_RE = re.compile(r'"([a-z0-9_]+)",\s*"')
+SCHEMA_PATH_RE = re.compile(r"path\s*:\s*\[([^\]]*)\]")
+FIND_JAR_FN_RE = re.compile(r"function\s+findJarFileName\s*\(")
+STAGING_RE = re.compile(r"TTC_STAGING\s*=\s*path\.join\([^)]*,\s*'([^']+)'\)")
+EXPECTED_MD5_RE = re.compile(r"TTC_EXPECTED_MD5\s*=\s*'([0-9a-f]{32})'")
+
+
+# ===========================================================================
+# 基础读取
+# ===========================================================================
+def read(path):
+    """按 UTF-8 读取（坏字节替换），文件不存在时抛 OSError。"""
+    with io.open(path, encoding="utf-8", errors="replace") as fh:
+        return fh.read()
+
+
+def read_if_exists(path):
+    return read(path) if os.path.isfile(path) else ""
+
+
+def java_sources(base):
+    """枚举 module/ 或 guild/ 下的 .java（跳过 .bak 备份）。"""
+    directory = os.path.join(SRC, base)
+    if not os.path.isdir(directory):
+        return []
+    return [
+        (name, os.path.join(directory, name))
+        for name in sorted(os.listdir(directory))
+        if name.endswith(".java") and ".bak" not in name
+    ]
+
+
+def all_java_files():
+    for dirpath, _dirnames, filenames in os.walk(SRC):
+        for name in filenames:
+            if name.endswith(".java") and ".bak" not in name:
+                yield os.path.join(dirpath, name)
+
+
+# ===========================================================================
+# 本地源码解析
+# ===========================================================================
+def local_module_ids():
+    """解析每个模块类自述的 getId()，返回 {模块 id: [相对文件]}。"""
+    ids = {}
+    for base in ("module", "guild"):
+        for name, path in java_sources(base):
+            match = GET_ID_RE.search(read(path))
+            if match:
+                ids.setdefault(match.group(1), []).append("%s/%s" % (base, name))
+    return ids
+
+
+def local_registration_points():
+    """主类与 router 里的 registerAndEnable(new XxxModule(...)) 调用点（排除注释行）。"""
+    hits = []
+    relatives = (
+        "TaleTownCore.java",
+        os.path.join("command", "TTCommandRouter.java"),
+    )
+    for rel in relatives:
+        path = os.path.join(SRC, rel)
+        if not os.path.isfile(path):
+            continue
+        for lineno, line in enumerate(read(path).splitlines(), 1):
+            if line.strip().startswith("//"):
+                continue
+            for match in REGISTER_RE.finditer(line):
+                hits.append((match.group(1), "%s:%d" % (rel, lineno)))
+    return hits
+
+
+def local_selfdecl():
+    """路由表由模块自述派生（B-180/3.6.1 起）：
+    从各 *Module.java 的 commands() 抠命令名，返回 {命令: 模块 id}。
+    """
+    out = {}
+    for base in ("module", "guild"):
+        for _name, path in java_sources(base):
+            text = read(path)
+            match = GET_ID_RE.search(text)
+            if not match:
+                continue
+            module_id = match.group(1)
+            for blob in COMMANDS_RE.findall(text):
+                for command in JAVA_STRING_RE.findall(blob):
+                    out.setdefault(command.strip().lower(), module_id)
+    return out
+
+
+def parse_router(text):
+    """解析 router：返回 (字面量映射, 内联命令列表)。
+
+    B-180 起 router 只承担两件事：内联命令 + 字面量回流哨兵。
+    内联提取优先锚 INLINE_HANDLED 常量（单一事实源），失败才回落旧形态
+    plugin.getCommand("…")（3.6.x 绑定循环仍在时的源码）。
+    """
+    literals = dict(LITERAL_ROUTE_RE.findall(text))
+    inline = []
+    match = INLINE_RE.search(text)
+    if match:
+        inline = sorted(set(
+            item.strip()
+            for item in match.group(1).replace('"', "").split(",")
+            if item.strip()
+        ))
+    if not inline:
+        inline = sorted(set(OLD_INLINE_RE.findall(text)))
+    return literals, inline
+
+
+def parse_plugin_yml(text):
+    """返回 (commands, permissions, version, 顶层键)；不依赖 PyYAML。"""
+    commands, permissions, tops = set(), set(), []
+    section = None
+    version = None
+    for line in text.splitlines():
+        if not line.strip():
+            continue
+        if line.lstrip().startswith("#"):
+            continue
+        top = YAML_TOP_RE.match(line)
+        if top:
+            section = top.group(1)
+            tops.append(section)
+            if section == "version":
+                version = top.group(2).strip().strip('"').strip("'")
+            continue
+        sub = YAML_SUB_RE.match(line)
+        if sub:
+            if section == "commands":
+                commands.add(sub.group(1))
+            elif section == "permissions":
+                permissions.add(sub.group(1))
+    return commands, permissions, version, tops
+
+
+def parse_modules_section(text):
+    """提取 `modules:` 段的二级键；没有该段返回空集合。"""
+    keys, inside = set(), False
+    for line in text.splitlines():
+        if MODULES_TOP_RE.match(line):
+            inside = True
+            continue
+        if inside:
+            if NEW_TOP_RE.match(line):
+                break
+            key = MODULES_KEY_RE.match(line)
+            if key:
+                keys.add(key.group(1))
+    return keys
+
+
+def declared_from_ttc_commands(text):
+    """从 ttc-commands.json 取命令名集合；空/坏 JSON 返回空集合。"""
+    try:
+        payload = json.loads(text)
+    except (TypeError, ValueError):
+        return set()
+    result = set()
+    for item in payload.get("commands", []):
+        if isinstance(item, dict) and item.get("name"):
+            result.add(item["name"])
+    return result
+
+
+def declared_from_plugin_yml(text, prod=None):
+    """新部署件优先 ttc-commands.json；旧部署件回落 plugin.yml 的 commands 段。"""
+    declared = declared_from_ttc_commands(text)
+    if declared:
+        return declared
+    if prod is not None:
+        raw = "\n".join(prod.get("pyml_raw") or [])
+        if raw.strip():
+            try:
+                import yaml  # 可选依赖；不存在时走手写解析
+
+                data = yaml.safe_load(raw) or {}
+                return set((data.get("commands") or {}).keys())
+            except Exception:  # noqa: BLE001
+                pass
+        return set(prod.get("py_cmds") or [])
+    commands, _permissions, _version, _tops = parse_plugin_yml(text)
+    return commands
+
+
+# ===========================================================================
+# 生产探针（只读）
+# ===========================================================================
+PROBE_SCRIPT = r"""
+J=$(ls @MC@/plugins/TaleTownCore-*.jar 2>/dev/null | head -1)
+echo "@@JAR@@$J"
+echo "@@MODCL@@$(unzip -l "$J" 2>/dev/null | grep -cE 'com/taletown/.*Module\.class$')"
+echo "@@VER@@$(unzip -p "$J" plugin.yml 2>/dev/null | grep -m1 '^version:' | sed 's/^version: *//')"
+echo "@@CFG@@$(wc -l < @MC@/plugins/TaleTownCore/config.yml 2>/dev/null)"
+echo "@@MODSEC@@$(grep -cE '^modules:' @MC@/plugins/TaleTownCore/config.yml 2>/dev/null)"
+echo "@@RUNMOD@@"
+echo "@@ROUTERWARN@@"
+echo "@@CB@@"
+echo "@@MFAILED@@"
+
+# 启动期读数跨日志轮转：优先 latest.log，其次最近两个 .log.gz 中含 "Done (" 的文件。
+LOGS="@MC@/logs/latest.log $(ls -1t @MC@/logs/????-??-??-*.log.gz 2>/dev/null | head -2)"
+NEWEST=""
+for f in $LOGS; do
+  [ -f "$f" ] || continue
+  case "$f" in
+    *.gz) if zgrep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
+    *)    if grep -qa 'Done (' "$f"; then NEWEST="$f"; break; fi ;;
+  esac
+done
+[ -n "$NEWEST" ] || NEWEST="@MC@/logs/latest.log"
+case "$NEWEST" in
+  *.gz) CAT="zcat -f" ;;
+  *)    CAT="cat" ;;
+esac
+$CAT "$NEWEST" | awk '
+  /Starting minecraft server version/ { router=0; cb=0; mf=0; rw="" }
+  /\[Router\] 路由/ { router++ }
+  /CircuitBreaker/ { cb++ }
+  /\[Module\].*(FAILED|DISABLED)/ { mf++ }
+  /enabled! Modules/ { if (match($0, /Modules: [0-9]+\/[0-9]+/)) rw=substr($0, RSTART, RLENGTH) }
+  END { print "@@RUNMOD@@" rw; print "@@ROUTERWARN@@" router+0; print "@@CB@@" cb+0; print "@@MFAILED@@" mf+0 }
+'
+
+echo "@@PYYML@@BEGIN"
+unzip -p "$J" plugin.yml 2>/dev/null | awk '/^commands:/,/^permissions:/' | grep -E '^  [A-Za-z0-9_.-]+:' | sed 's/:.*//' | tr -d ' '
+echo "@@PYYML@@END"
+
+echo "@@PYYMLRAW@@BEGIN"
+unzip -p "$J" plugin.yml 2>/dev/null
+echo "@@PYYMLRAW@@END"
+
+# 3.7.0 起命令声明迁 ttc-commands.json；旧 jar 无此资源 ⇒ 块为空。
+echo "@@TTCMDS@@BEGIN"
+unzip -p "$J" ttc-commands.json 2>/dev/null
+echo "@@TTCMDS@@END"
+
+echo "@@CFGTOP@@BEGIN"
+grep -E '^[A-Za-z][A-Za-z0-9_.-]*:' @MC@/plugins/TaleTownCore/config.yml 2>/dev/null | sed 's/:.*//'
+echo "@@CFGTOP@@END"
+
+echo "@@JARS@@BEGIN"
+ls -1 @MC@/plugins/*.jar 2>/dev/null | xargs -n1 basename
+echo "@@JARS@@END"
+""".replace("@MC@", MC)
+
+
+def _import_connect():
+    """announce.connect 是规则 0.29 的唯一 SSH 实现。"""
+    try:
+        sys.path.insert(0, ROOT)
+        from announce import connect  # noqa: PLC0415
+
+        return connect, None
+    except Exception as exc:  # noqa: BLE001
+        return None, "无法导入 announce.connect：%s" % exc
+
+
+def prod_probe(target):
+    """SSH 只读取生产读数。返回 (dict, err)。"""
+    connect, err = _import_connect()
+    if err:
+        return None, err
+    try:
+        client = connect(target)
+    except Exception as exc:  # noqa: BLE001
+        return None, "SSH 连接失败（%s）：%s" % (target, type(exc).__name__)
+    try:
+        stdin, stdout, stderr = client.exec_command("bash -s", timeout=90)
+        stdin.write(PROBE_SCRIPT)
+        stdin.channel.shutdown_write()
+        data = stdout.read().decode("utf-8", "replace")
+        if not data.strip():
+            err_text = stderr.read().decode("utf-8", "replace")[:200]
+            return None, "生产探针返回空（stderr：%s）" % err_text
+    except Exception as exc:  # noqa: BLE001
+        return None, "生产探针执行失败：%s" % exc
+    finally:
+        try:
+            client.close()
+        except Exception:  # noqa: BLE001
+            pass
+    return _parse_probe(data), None
+
+
+BLOCK_TAGS = {
+    "PYYML": "py_cmds",
+    "PYYMLRAW": "pyml_raw",
+    "CFGTOP": "cfg_top",
+    "JARS": "jars",
+    "TTCMDS": "ttcmds_raw",
+}
+
+
+def _parse_probe(data):
+    """解析探针 stdout。
+
+    值标记形如 @@TAG@@value；块标记形如 @@TAG@@BEGIN ... @@TAG@@END。
+    raw 块保留原始缩进（YAML 对缩进敏感），其余块逐行 strip。
+    """
+    parsed = {"py_cmds": []}
+    current = None
+    for line in data.splitlines():
+        if line.startswith("@@") and "@@" in line[2:]:
+            tag, _sep, value = line[2:].partition("@@")
+            if tag in BLOCK_TAGS:
+                current = BLOCK_TAGS[tag] if value == "BEGIN" else None
+                if current:
+                    parsed.setdefault(current, [])
+                continue
+            parsed[tag.lower()] = value.strip()
+            continue
+        if current == "py_cmds":
+            if line.strip():
+                parsed["py_cmds"].append(line.strip())
+        elif current == "pyml_raw":
+            parsed.setdefault("pyml_raw", []).append(line)
+        elif current and line.strip():
+            parsed.setdefault(current, []).append(line.strip())
+    return parsed
+
+
+# ===========================================================================
+# 面板四处静态副本对账（B-182 / C8~C11）
+# ===========================================================================
+def panel_fetch(target):
+    """SFTP 只读取五件；任一件失败返回 (None, err)，调用方按「待验」上报。"""
+    connect, err = _import_connect()
+    if err:
+        return None, err
+    try:
+        client = connect(target)
+    except Exception as exc:  # noqa: BLE001
+        return None, "SSH 连接失败（%s）：%s" % (target, type(exc).__name__)
+    files = {}
+    try:
+        sftp = client.open_sftp()
+        try:
+            for key, path in PANEL_FILES.items():
+                with sftp.open(path, "r") as handle:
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
+def _enclosing_method(lines, index):
+    """向上找最近的「像方法签名」的一行，用于判断键在哪个方法里被读取。"""
+    for j in range(index, max(-1, index - 80), -1):
+        stripped = lines[j].rstrip()
+        if not stripped.strip():
+            continue
+        if re.match(r"^\s{4}\S.*\([^;]*\)\s*\{?\s*$", stripped) \
+                and "=" not in stripped.split("(")[0]:
+            return j, stripped.strip()
+    return -1, ""
+
+
+def _source_cache():
+    return {"lines": {}, "text": {}}
+
+
+def _lines_for(cache, path):
+    if path not in cache["lines"]:
+        cache["text"][path] = read(path)
+        cache["lines"][path] = cache["text"][path].splitlines()
+    return cache["lines"][path]
+
+
+def check_panel_copies(add, prod, target, files=None):
+    """C8~C11：面板四处静态副本对账（只读）。
+
+    `files` 仅供反向自测注入内存副本；生产路径由 panel_fetch 取。
+    任一子项不可得 ⇒ 记「待验」，绝不冒充通过。
+    """
+    if files is None:
+        files, err = panel_fetch(target)
+        if files is None:
+            add("C8..C11", "待验",
+                "面板静态副本四件对账未执行：%s" % err,
+                "SFTP 取 %s 下列五件" % PANEL, err,
+                "面板不可达时不得当「无漂移」——本项按待验上报")
+            return
+
+    cfg_top = set(prod.get("cfg_top") or [])
+    jars = set(prod.get("jars") or [])
+
+    # ---- C8：schema 表单路径 vs 真实配置顶层键 ----
+    heads = []
+    for raw in SCHEMA_PATH_RE.findall(files.get("schema", "")):
+        segments = [x.strip().strip("'\"") for x in raw.split(",") if x.strip()]
+        if segments:
+            heads.append((segments[0], ".".join(segments)))
+    missing8 = sorted({head for head, _path in heads if cfg_top and head not in cfg_top})
+    add("C8", "中" if missing8 else "信息",
+        "TTC 表单（ttc-schema.js）引用 %d 条路径，其中指向配置里不存在的顶层键 %d 条"
+        % (len(heads), len(missing8)),
+        "SFTP 取 schemas/ttc-schema.js + 生产 config.yml 顶层键对账",
+        missing8 or "无（表单路径均落在真实顶层键上）",
+        "表单字段指向不存在的键 ⇒ 面板改了也不生效；应为新增/改名键补分组或删字段")
+    if cfg_top:
+        covered = {head for head, _path in heads}
+        add("C8b", "信息",
+            "口径留痕：生产 config.yml 顶层键 %d 个；表单覆盖 %d 个；未覆盖 %d 个"
+            % (len(cfg_top), len(covered & cfg_top), len(cfg_top - covered)),
+            "同上", "未覆盖 ≠ 缺陷（表单只覆盖常用项）",
+            "如要把未覆盖项做成待办，另立批次评估")
+
+    # ---- C9：param-registry 的 effect 语义 vs 代码实际读取位置 ----
+    params = {}
+    try:
+        params = json.loads(files.get("paramreg", "{}")).get("params", {})
+    except (TypeError, ValueError) as exc:
+        add("C9", "待验", "param-registry.json 解析失败：%s" % exc,
+            "json.loads", str(exc)[:120], "修 JSON 或重取")
+    bad9, checked9 = [], 0
+    if params:
+        cache = _source_cache()
+        for param_id, param in params.items():
+            if param.get("channel") != "yaml" or param.get("effect") != "reload":
+                continue
+            key = str(param.get("key") or "").strip()
+            if not key:
+                continue
+            checked9 += 1
+            for path in all_java_files():
+                lines = _lines_for(cache, path)
+                for index, line in enumerate(lines):
+                    if ('"' + key + '"') in line or ("'" + key + "'") in line:
+                        _j, signature = _enclosing_method(lines, index)
+                        if "onEnable" in signature:
+                            bad9.append("%s（%s:%d 位于 %s）"
+                                        % (param_id, os.path.basename(path),
+                                           index + 1, signature[:60]))
+    if bad9:
+        add("C9", "中",
+            "%d 条键标了 effect=reload，但代码在 onEnable() 里读 ⇒ 必须改成 restart"
+            % len(bad9),
+            "param-registry.json 的 yaml+reload 项 ⊖ 本地源码 grep（含 onEnable 归属判定）",
+            sorted(set(bad9))[:6],
+            "把这些键的 effect 改为 restart（规则 0.26：null 语义会做成"
+            "「面板说生效、线上仍旧值」）")
+    else:
+        add("C9", "信息",
+            "param-registry 的 yaml+reload 项 %d 条，未发现「onEnable 内读取」的误标"
+            % checked9,
+            "同上", "无", "新增/改动参数键时重跑本项")
+
+    # ---- C10：中文叠加层的命令名必须在部署件里存在 ----
+    declared = set()
+    ttc_raw = "\n".join(prod.get("ttcmds_raw") or [])
+    if ttc_raw.strip():
+        declared = declared_from_ttc_commands(ttc_raw)
+    if not declared:
+        declared = declared_from_plugin_yml("", prod=prod)
+    missing10, tiers = [], {}
+    missing_player, missing_internal = [], []
+    try:
+        desc = json.loads(files.get("cmddesc", "{}")).get("commands", {})
+    except (TypeError, ValueError) as exc:
+        add("C10", "待验", "command-descriptions.json 解析失败：%s" % exc,
+            "json.loads", str(exc)[:120], "修 JSON 或重取")
+        desc = {}
+    if desc and declared:
+        for key, value in desc.items():
+            if not key.startswith("taletowncore:") or not isinstance(value, dict):
+                continue
+            command = key.split(":", 1)[1]
+            tier = value.get("t")
+            tiers[tier] = tiers.get(tier, 0) + 1
+            if command not in declared:
+                missing10.append(command)
+                if isinstance(tier, int) and tier <= 2:
+                    missing_player.append(command)
+                else:
+                    missing_internal.append(command)
+    add("C10", "中" if missing_player else "信息",
+        "面板中文叠加层里面向玩家（t≤2）却不存在的 TTC 命令 %d 条；"
+        "管理/预留类缺失 %d 条" % (len(missing_player), len(missing_internal)),
+        "SFTP 取 data/command-descriptions.json ⊖ 生产 jar 的 commands 声明",
+        ({"面向玩家缺失": sorted(missing_player),
+          "内部/预留缺失": sorted(missing_internal)} if missing10 else "无"),
+        "面向玩家的条目：删除叠加层条目或补回命令声明；"
+        "内部/预留条目：随批次清理即可，不阻塞")
+    add("C10b", "信息",
+        "口径留痕：叠加层 tier 分布 %s（t=0 全员/1 VIP/2 SVIP/3 管理/4 服主/9 停用）；"
+        "t 档与 permission default 的关系不判红（VIP 门禁由 LP 群组/模块承担）"
+        % json.dumps(tiers, ensure_ascii=False, sort_keys=True),
+        "同上", "见说明", "如需收紧口径，先定义「t 档 ↔ LP 群组」的可判定映射")
+
+    # ---- C11：硬编码 jar 名常量 vs 在役件 ----
+    server_js = files.get("serverjs", "")
+    match = FIND_JAR_FN_RE.search(server_js)
+    segment = server_js[match.start(): match.start() + 4000] if match else ""
+    jar_map = SHELL_JAR_MAP_RE.findall(segment)
+    missing11 = sorted({name for _pid, name in jar_map if jars and name not in jars})
+    add("C11", "中" if missing11 else "信息",
+        "server.js 的 findJarFileName 里 %d 条 jar 名常量，其中 %d 条在 plugins/ 里不存在"
+        % (len(jar_map), len(missing11)),
+        "SFTP 取 server.js ⊖ 生产 ls plugins/*.jar",
+        missing11 or "无",
+        "换版后同步这些常量，否则面板显示错误版本")
+
+    fashion = files.get("fashionshop", "")
+    staging = STAGING_RE.findall(fashion)
+    md5s = EXPECTED_MD5_RE.findall(fashion)
+    stale = []
+    if staging and jars and staging[0] not in jars:
+        stale.append("TTC_STAGING 指向 %s（plugins/ 里无此件）" % staging[0])
+    if md5s:
+        stale.append("TTC_EXPECTED_MD5=%s（期常量，本通道近年未走 ⇒ 仅留痕）"
+                     % md5s[0][:8])
+    add("C11b", "信息", "fashion-shop.js 的历史常量留痕 %d 条" % len(stale),
+        "SFTP 取 modules/fashion-shop.js", stale or "无",
+        "如确认该通道废弃，另批清理（不在本批写面板）")
+
+
+# ===========================================================================
+# 主流程
+# ===========================================================================
+def main(argv=None):
+    ap = argparse.ArgumentParser(description="TTC 声明面一致性机器门（只读）")
+    ap.add_argument("--target", default="phy", help="生产目标（announce.TARGETS 键）")
+    ap.add_argument("--no-prod", action="store_true", help="只查本地源码树")
+    ap.add_argument("--json", action="store_true", help="机读 JSON 输出")
+    args = ap.parse_args(argv)
+
+    issues = []
+
+    def add(check_id, severity, summary, evidence_cmd, evidence_raw, fix):
+        issues.append({
+            "id": check_id,
+            "severity": severity,
+            "summary": summary,
+            "evidence_cmd": evidence_cmd,
+            "evidence_raw": evidence_raw,
+            "suggested_action": fix,
+        })
+
+    for path, why in ((SRC, "源码目录缺失"),
+                      (os.path.join(RES, "plugin.yml"), "plugin.yml 缺失")):
+        if not os.path.exists(path):
+            print("[输入缺失] %s：%s" % (path, why))
+            return 2
+
+    # ---------- 本地解析 ----------
+    router_text = read(os.path.join(SRC, "command", "TTCommandRouter.java"))
+    literals, inline = parse_router(router_text)
+    router = local_selfdecl()
+    ids = local_module_ids()
+    registrations = local_registration_points()
+    registered_classes = {cls for cls, _loc in registrations}
+
+    plugin_text = read(os.path.join(RES, "plugin.yml"))
+    local_commands, _local_perms, local_version, _tops = parse_plugin_yml(plugin_text)
+    commands_json = os.path.join(RES, "ttc-commands.json")
+    if os.path.exists(commands_json):
+        try:
+            local_commands = declared_from_ttc_commands(read(commands_json))
+        except OSError as exc:
+            add("C1", "中", "本地 ttc-commands.json 读取失败：%s（声明面对账不可判）" % exc,
+                "读取 resources/ttc-commands.json", str(exc)[:120],
+                "修文件权限后重跑；不得为过门禁而删声明表")
+
+    # ---------- C0 字面量回流哨兵 ----------
+    if literals:
+        add("C0", "严重",
+            "源码里仍有 %d 条 commandToModule.put 字面量（3.6.1 起路由表由自述派生，"
+            "应恒为 0）" % len(literals),
+            "grep -n 'commandToModule.put(\"' <router>",
+            sorted(literals) or "无",
+            "删除字面量：路由唯一来源 = 各模块 TTCModule.commands() 自述（B-180）")
+
+    # ---------- C1 死路由（本地）----------
+    dead = sorted(key for key in router if key not in local_commands and key not in inline)
+    add("C1", "严重" if dead else "信息",
+        "本地有 %d 条自述命令未在本地声明（死路由）" % len(dead),
+        "cmp 各模块 commands() ⊖ plugin.yml/ttc-commands.json",
+        dead or "无",
+        "补 commands 声明（B-180 起路由表由自述派生）")
+
+    # ---------- C2 孤儿声明 ----------
+    exempt_declared = set()
+    block = EXEMPT_BLOCK_RE.search(router_text)
+    if block:
+        exempt_declared = set(EXEMPT_ITEM_RE.findall(block.group(1)))
+    orphan = sorted(
+        command for command in local_commands
+        if command not in router and command not in inline
+        and command not in exempt_declared
+    )
+    add("C2", "中" if orphan else "信息",
+        "声明了但无人接的命令 %d 条（已按 Java 侧豁免名单免掉 %d 条：%s）"
+        % (len(orphan), len(exempt_declared), ",".join(sorted(exempt_declared)) or "无"),
+        "同上 ⊖ 反向差集 ⊖ TTCommandRouter 的 EXEMPT_DECLARED_ONLY",
+        orphan or "无", "确认是否内联处理；否则删除声明")
+
+    # ---------- C3 自述者未注册 ----------
+    unregistered = sorted(
+        module_id for module_id, files in ids.items()
+        if not any(os.path.splitext(os.path.basename(f))[0] in registered_classes
+                   for f in files)
+    )
+    dangling = sorted({module_id for module_id in router.values()
+                       if module_id in unregistered})
+    add("C3", "严重" if dangling else "信息",
+        "自述命令指向未注册模块 %d 个（其命令必然回「模块暂时不可用」）"
+        % len(set(dangling)),
+        "各模块 getId() ⊖ 主类 registerAndEnable 调用点",
+        sorted(set(dangling)) or "无",
+        "补注册模块，或从该模块移除自述（B-180 起自述即路由）")
+
+    # ---------- C5a 本地计数 ----------
+    add("C5a", "信息",
+        "本地：模块 id %d 个 / 注册点 %d 处 / router %d 条 / 声明 %d 条 / 内联 %d 条"
+        % (len(ids), len(registrations), len(router), len(local_commands), len(inline)),
+        "见本脚本各解析函数",
+        "口径：getId 去重=模块 id；registerAndEnable 非注释行=注册点",
+        "作为登记表 ttc-modules.json 的对账基线")
+
+    # ---------- C6 开关覆盖（本地模板）----------
+    config_text = read(os.path.join(RES, "config.yml"))
+    module_keys = parse_modules_section(config_text)
+    registered_names = {name for name, _loc in registrations}
+    toggle_ids = sorted(
+        module_id for module_id, files in ids.items()
+        if any(os.path.splitext(os.path.basename(f))[0] in registered_names
+               for f in files)
+    )
+    if module_keys:
+        missing_toggle = sorted(key for key in toggle_ids if key not in module_keys)
+        add("C6", "中" if missing_toggle else "信息",
+            "本地 config.yml 模板 modules: 段声明 %d 个开关，缺 %d 个（段内二级键口径）"
+            % (len(module_keys), len(missing_toggle)),
+            "只取 ^modules: 段至下一个顶层键之间的二级键 ⊖ 各模块 getId()",
+            missing_toggle[:14] + (["…共 %d 个" % len(missing_toggle)]
+                                   if len(missing_toggle) > 14 else []),
+            "开关应落独立 modules.yml（勿写回 config.yml，会改引号/键位）")
+    else:
+        modules_yml = os.path.join(RES, "modules.yml")
+        if not os.path.exists(modules_yml):
+            add("C6", "中",
+                "config.yml 模板无 modules: 段且 resources/modules.yml 缺失"
+                " ⇒ 模块开关无模板（D-α 同型）",
+                "ls resources/modules.yml", "缺失",
+                "补 resources/modules.yml 模板并随 jar 打包")
+        else:
+            yml_keys = parse_modules_section(read(modules_yml))
+            missing_toggle = sorted(key for key in toggle_ids if key not in yml_keys)
+            if missing_toggle:
+                add("C6", "中",
+                    "modules.yml 模板声明 %d 个开关，缺 %d 个（B-181 新事实源口径）"
+                    % (len(yml_keys), len(missing_toggle)),
+                    "resources/modules.yml 的 modules 段二级键 ⊖ 各模块 getId()",
+                    missing_toggle[:14] + (["…共 %d 个" % len(missing_toggle)]
+                                           if len(missing_toggle) > 14 else []),
+                    "把缺失键补进 modules.yml 模板（缺失键运行期按默认启用，但模板应完备）")
+            else:
+                add("C6", "信息",
+                    "B-181 架构生效：config.yml 模板不再承载模块开关；"
+                    "modules.yml 模板 %d 键全覆盖" % len(yml_keys),
+                    "config.yml 模板无 modules 段 + resources/modules.yml 键集 ⊖ getId() = ∅",
+                    "模块开关唯一事实源 = plugins/TaleTownCore/modules.yml",
+                    "无需动作；生产 config.yml 的旧 modules 段为只读残段")
+
+    # ---------- C4a 本地版本 ----------
+    pom_text = read(os.path.join(TTC, "pom.xml"))
+    match = POM_VERSION_RE.search(pom_text) or POM_ANY_VERSION_RE.search(pom_text)
+    pom_version = match.group(1) if match else "?"
+    add("C4a", "中" if pom_version != local_version else "信息",
+        "本地版本 pom=%s vs plugin.yml=%s" % (pom_version, local_version),
+        "grep -m1 <version> pom.xml; grep -m1 ^version: plugin.yml",
+        "pom vs yml", "四处统一（见 C4b）")
+
+    # ---------- 生产侧 ----------
+    prod = None
+    if not args.no_prod:
+        prod, err = prod_probe(args.target)
+        if err:
+            add("P0", "待验",
+                "生产读数未取得：%s ⇒ 生产侧结论本轮不成立" % err,
+                "announce.connect('%s')" % args.target, err,
+                "修通道或改用 --no-prod；禁止拿旧上下文替代")
+        else:
+            prod_commands = set(prod.get("py_cmds") or [])
+            dead_prod = sorted(key for key in router
+                               if key not in prod_commands and key not in inline)
+            add("C1b", "严重" if dead_prod else "信息",
+                "生产：router %d 条中未在生产 jar 声明的 = %d 条（这才是玩家实际遇到的）"
+                % (len(router), len(dead_prod)),
+                "unzip -p $J plugin.yml（或 ttc-commands.json）", dead_prod or "无",
+                "补声明并重建 jar")
+
+            router_warn = prod.get("routerwarn", "0")
+            add("C7", "严重" if router_warn != "0" else "信息",
+                "生产启动日志现存 [Router] 路由未注册 WARN = %s 条；熔断 = %s；"
+                "模块 FAILED/DISABLED = %s"
+                % (router_warn, prod.get("cb"), prod.get("mfailed")),
+                "grep -acE '\\[Router\\] 路由' %s/logs/latest.log" % MC,
+                {key: prod.get(key) for key in ("routerwarn", "cb", "mfailed")},
+                "逐条清零（WARN 不是装饰）")
+
+            versions = [
+                str(value).strip().strip('"') for value in (
+                    pom_version,
+                    local_version,
+                    prod.get("ver"),
+                    prod.get("jar", "").split("/")[-1]
+                        .replace("TaleTownCore-", "").replace(".jar", ""),
+                )
+            ]
+            add("C4b", "信息" if len(set(versions)) == 1 else "中",
+                "版本四处对账：pom=%s 本地yml=%s 生产jar=%s 生产jar名=%s"
+                % (pom_version, local_version, prod.get("ver"),
+                   prod.get("jar", "").split("/")[-1]),
+                "unzip -p $J plugin.yml | grep ^version:; ls $J",
+                "见 evidence_raw", "文档同写；U5 门禁断言相等")
+
+            run_match = re.search(r"(\d+)\s*/\s*(\d+)", prod.get("runmod", ""))
+            enabled, total_modules = (
+                (int(run_match.group(1)), int(run_match.group(2)))
+                if run_match else (-1, -1)
+            )
+            bad_counts = (
+                enabled != total_modules
+                or str(total_modules) != str(prod.get("modcl"))
+                or enabled < 0
+            )
+            add("C5b", "中" if bad_counts else "信息",
+                "模块计数四口径：源码类=%d 注册点=%d 生产jar*Module.class=%s 运行时=%s"
+                % (len(ids), len(registrations), prod.get("modcl"), prod.get("runmod")),
+                "unzip -l $J | grep -c 'com/taletown/.*Module.class$'; "
+                "grep -a 'enabled! Modules' latest.log",
+                "见 evidence_raw", "以登记表为期望值，运行时≠期望即失败点名")
+
+            add("C6b", "中" if prod.get("modsec") == "0" else "信息",
+                "生产 config.yml 是否有 modules: 段 = %s（0 ⇒ 模块一个都关不掉）"
+                % prod.get("modsec"),
+                "grep -cE '^modules:' %s/plugins/TaleTownCore/config.yml" % MC,
+                "modsec=%s, 行数=%s" % (prod.get("modsec"), prod.get("cfg")),
+                "报告 U3")
+
+            check_panel_copies(add, prod, args.target)
+    else:
+        add("C8..C11", "待验",
+            "面板静态副本四件对账本次未执行（--no-prod 模式：面板文件只在生产机上）",
+            "python ttc-consistency.py（不带 --no-prod）", "skipped",
+            "面板侧要结论时必须连生产跑一次")
+
+    # ---------- 汇总与落盘 ----------
+    result = {
+        "tool": "ttc-consistency.py",
+        "target": None if args.no_prod else args.target,
+        "root": ROOT,
+        "exit_meaning": "0=无漂移 1=有漂移 2=输入缺失 3=生产连接失败",
+        "issues": issues,
+        "baseline": {
+            "local_module_ids": len(ids),
+            "registration_points": len(registrations),
+            "router_entries": len(router),
+            "declared_commands_local": len(local_commands),
+            "inline_commands": inline,
+            "prod": prod,
+        },
+    }
+    drifting = [item for item in issues if item["severity"] in ("严重", "中")]
+    if args.json:
+        print(json.dumps(result, ensure_ascii=False, indent=2))
+    else:
+        print("TTC 声明面一致性（只读）——目标=%s"
+              % ("仅本地" if args.no_prod else args.target))
+        for item in issues:
+            print("\n[%s|%s] %s" % (item["id"], item["severity"], item["summary"]))
+            print("   证据命令：%s" % item["evidence_cmd"])
+            print("   原始读数：%s"
+                  % json.dumps(item["evidence_raw"], ensure_ascii=False)[:220])
+            print("   建议动作：%s" % item["suggested_action"])
+        print("\n判定：%d 条需处理（严重/中），共 %d 条读数"
+              % (len(drifting), len(issues)))
+
+    os.makedirs(OUT_DIR, exist_ok=True)
+    with io.open(os.path.join(OUT_DIR, "ttc-consistency.json"), "w",
+                 encoding="utf-8") as handle:
+        json.dump(result, handle, ensure_ascii=False, indent=2)
+
+    if not args.no_prod and prod is None and any(item["id"] == "P0" for item in issues):
+        return 3
+    return 1 if drifting else 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/verify-architecture.py
+++ b/verify-architecture.py
@@ -1,6 +1,494 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement verify-architecture.py."""
+"""verify-architecture.py —— 架构图谱一致性校验（规则 0.22 配套工具）
+
+作用
+    把「服务器实际状态」与「instance_registry.json 登记的分配值」逐项比对，
+    输出 PASS / WARN / VIOLATION 清单，用于变更前后取基线与复核。
+
+只读声明
+    生产侧仅执行 systemctl show / ss / cat /proc / taskset / test -d，
+    不写文件、不改配置、不重启任何服务（规则 0.14 只读豁免）。
+
+用法
+    python verify-architecture.py                     # 校验 registry 内的当前 phase
+    python verify-architecture.py --phase P1|P2|P3
+    python verify-architecture.py --host newphy       # panel_config.json 的 servers 键
+    python verify-architecture.py --include-reserved  # 连同「预留未启用」实例一起查
+    python verify-architecture.py --static-only       # 只做 registry 内部一致性校验
+    python verify-architecture.py --registry path.json
+
+退出码
+    0 = 无 VIOLATION    1 = 存在 VIOLATION 或连接/执行失败    2 = 输入缺失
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
+
+BASE = os.path.dirname(os.path.abspath(__file__))
+REGISTRY = os.path.join(BASE, "instance_registry.json")
+CONFIG = os.path.join(BASE, "panel_config.json")
+KEY_FILE = os.path.expanduser(r"~/.ssh/id_ed25519")
+
+# 颜色；被重定向或 NO_COLOR 时自动降级为空串
+_USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
+C_OK = "\033[92m" if _USE_COLOR else ""
+C_BAD = "\033[91m" if _USE_COLOR else ""
+C_WARN = "\033[93m" if _USE_COLOR else ""
+C_HEAD = "\033[96m" if _USE_COLOR else ""
+C_END = "\033[0m" if _USE_COLOR else ""
+
+P_CORES = 16          # 0-15 为 P 核
+TOTAL_CORES = 32      # 0-31 逻辑核
+XMX_LIMIT_GB = 32.0   # 规则：单实例堆必须 < 32G
+GC_LOG_MIN_GB = 10.0  # 堆 > 10G 必须开 GC 日志（C13）
+
+
+# ---------------------------------------------------------------------------
+# 纯函数：规格解析
+# ---------------------------------------------------------------------------
+def expand_cpus(spec):
+    """'0-15' / '16,17' / '24-27' -> set[int]"""
+    if spec is None or spec == "":
+        return set()
+    out = set()
+    for part in str(spec).split(","):
+        part = part.strip()
+        if not part:
+            continue
+        if "-" in part:
+            a, b = part.split("-", 1)
+            out.update(range(int(a), int(b) + 1))
+        else:
+            out.add(int(part))
+    return out
+
+
+def norm_cpus(spec):
+    """归一化 CPU 集合（便于与实际亲和性比较）。"""
+    return expand_cpus(spec)
+
+
+def parse_gb(spec):
+    """'12G' / '12g' / '512M' / '1024' -> float GB；无法解析返回 None。"""
+    if spec is None or spec == "":
+        return None
+    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([gGmM]?)\s*$", str(spec))
+    if not m:
+        return None
+    value = float(m.group(1))
+    unit = (m.group(2) or "g").lower()
+    return value / 1024.0 if unit == "m" else value
+
+
+def phase_res(inst, phase):
+    """取实例在指定 phase 下的资源声明；缺失返回空 dict。"""
+    return (inst.get("res") or {}).get(phase) or {}
+
+
+# ---------------------------------------------------------------------------
+# 输入加载
+# ---------------------------------------------------------------------------
+def load_json(path, label):
+    try:
+        with open(path, encoding="utf-8") as fh:
+            return json.load(fh), None
+    except OSError as exc:
+        return None, "%s 读取失败：%s" % (label, exc)
+    except ValueError as exc:
+        return None, "%s 解析失败：%s" % (label, exc)
+
+
+def validate_registry(reg):
+    """最小结构校验，错误信息直接面向使用者。"""
+    if not isinstance(reg, dict):
+        return "registry 顶层必须是对象"
+    for key in ("meta", "instances", "hardware"):
+        if key not in reg:
+            return "registry 缺少顶层键 %r" % key
+    if not isinstance(reg["instances"], list) or not reg["instances"]:
+        return "registry.instances 必须是非空数组"
+    ids = set()
+    for idx, inst in enumerate(reg["instances"]):
+        for key in ("id", "service", "dir"):
+            if key not in inst:
+                return "instances[%d] 缺少 %r" % (idx, key)
+        if inst["id"] in ids:
+            return "instances 出现重复 id：%s" % inst["id"]
+        ids.add(inst["id"])
+    return None
+
+
+# ---------------------------------------------------------------------------
+# 甲、静态校验：只依赖 registry
+# ---------------------------------------------------------------------------
+def static_checks(reg, phase):
+    """返回 (ok, warn, viol)，每项是一条可打印的中文结论。"""
+    ok, warn, viol = [], [], []
+    exp_res, core_owner = {}, {}
+
+    for inst in reg["instances"]:
+        res = phase_res(inst, phase)
+        affinity = res.get("affinity")
+        if not affinity:
+            continue
+        cpus = expand_cpus(affinity)
+        exp_res[inst["id"]] = cpus
+        for core in cpus:
+            core_owner.setdefault(core, []).append(inst["id"])
+
+    # C1 同一逻辑 CPU 不得属于两个实例
+    duplicates = {c: owners for c, owners in core_owner.items() if len(owners) > 1}
+    if duplicates:
+        viol.append("C1 实例间核重叠: %s" % duplicates)
+    else:
+        ok.append("C1 实例间核不重叠: PASS")
+
+    # C1b HT 兄弟对不得跨实例
+    pairs = ((reg.get("hardware") or {}).get("cpu") or {}).get("p_logical_pairs") or []
+    for pair in pairs:
+        try:
+            a, b = pair
+        except (TypeError, ValueError):
+            continue
+        owners_a = set(core_owner.get(a, []))
+        owners_b = set(core_owner.get(b, []))
+        if owners_a and owners_b and owners_a != owners_b:
+            viol.append("C1 兄弟对 (%d,%d) 跨实例: %s vs %s"
+                        % (a, b, sorted(owners_a), sorted(owners_b)))
+
+    # C2 单实例不得跨 P/E 混绑
+    p_cores = set(range(0, P_CORES))
+    e_cores = set(range(P_CORES, TOTAL_CORES))
+    for iid, cpus in exp_res.items():
+        p_hit = cpus & p_cores
+        e_hit = cpus & e_cores
+        if p_hit and e_hit:
+            viol.append("C2 %s 跨 P/E 混绑: P=%s E=%s"
+                        % (iid, sorted(p_hit), sorted(e_hit)))
+
+    # C3 registry 内 apc 与 affinity 项数一致
+    for inst in reg["instances"]:
+        res = phase_res(inst, phase)
+        if res.get("affinity") and res.get("apc") is not None:
+            count = len(expand_cpus(res["affinity"]))
+            if count != res["apc"]:
+                viol.append("C3(registry) %s apc=%s 但 affinity 项数=%d"
+                            % (inst["id"], res["apc"], count))
+
+    # C5 OS 预留核不得被任何实例占用
+    os_reserved = set(((reg.get("hardware") or {}).get("cpu") or {})
+                      .get("os_reserved") or range(TOTAL_CORES - 2, TOTAL_CORES))
+    taken = os_reserved & set(core_owner)
+    if taken:
+        viol.append("C5 OS 预留核 %s 被占用" % sorted(taken))
+    else:
+        ok.append("C5 OS 预留 %s 未被占用: PASS" % sorted(os_reserved))
+
+    # C6 单实例堆必须 < 32G
+    for inst in reg["instances"]:
+        xmx = phase_res(inst, phase).get("xmx")
+        if not xmx:
+            continue
+        heap = parse_gb(xmx)
+        if heap is not None and heap >= XMX_LIMIT_GB:
+            viol.append("C6 %s 堆 %s 超过 %.0fG" % (inst["id"], xmx, XMX_LIMIT_GB))
+
+    return ok, warn, viol
+
+
+# ---------------------------------------------------------------------------
+# 乙、实探校验：生成只读探针并解析
+# ---------------------------------------------------------------------------
+def _active_ids(reg, phase, include_reserved):
+    ids = []
+    for inst in reg["instances"]:
+        status = phase_res(inst, phase).get("status")
+        if status == "active" or (include_reserved and status == "reserved"):
+            ids.append(inst["id"])
+    return ids
+
+
+def build_probe_script(reg, phase, include_reserved):
+    """生成一段 bash：每个实例输出 @@INST + 若干 key=value，末尾端口与附属。"""
+    lines = []
+    for iid in _active_ids(reg, phase, include_reserved):
+        inst = next(x for x in reg["instances"] if x["id"] == iid)
+        unit = inst["service"]
+        if unit.endswith(".service"):
+            unit = unit[: -len(".service")]
+        lines.append(
+            'echo "@@INST %s";'
+            'echo "unit_file=$(systemctl show -p UnitFileState --value %s 2>/dev/null)";'
+            'echo "active=$(systemctl show -p ActiveState --value %s 2>/dev/null)";'
+            'echo "sysaff=$(systemctl show -p CPUAffinity --value %s 2>/dev/null)";'
+            'pid=$(systemctl show -p MainPID --value %s 2>/dev/null);'
+            'echo "pid=$pid";'
+            'if [ -n "$pid" ] && [ "$pid" != "0" ] && [ -r /proc/$pid/cmdline ]; then '
+            'echo "cmd=$(tr \'\\0\' \' \' < /proc/$pid/cmdline)";'
+            'echo "liveaff=$(grep \'^Cpus_allowed_list:\' /proc/$pid/status '
+            '2>/dev/null | sed \'s/.*:\\s*//\')";'
+            'if [ -z "$(grep \'^Cpus_allowed_list:\' /proc/$pid/status 2>/dev/null)" ]; '
+            'then echo "liveaff=$(taskset -pc $pid 2>/dev/null | sed \'s/.*: //\')"; fi;'
+            'fi;'
+            'echo "dir=$( [ -d %s ] && echo ok || echo missing )"'
+            % (iid, unit, unit, unit, unit, inst["dir"])
+        )
+    body = ";".join(lines)
+    script = (
+        body
+        + ';echo "@@PORTS";ss -tlnp 2>/dev/null | awk \'NR>1{print $4"|"$NF}\''
+        + ';echo "@@AUX";for s in mc-plugin-panel qq-whitelist-bot; do '
+        'printf "%s=%s\\n" "$s" "$(systemctl is-active $s 2>/dev/null)"; done'
+    )
+    # 该 phase 没有任何 active/reserved 实例时，body 为空，避免脚本以 `;` 开头
+    return script.lstrip(";")
+
+
+def connect(cfg, key_file=KEY_FILE):
+    """paramiko 延迟导入：静态模式/无依赖环境不 import。"""
+    import paramiko
+
+    client = paramiko.SSHClient()
+    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+    kwargs = dict(timeout=25, banner_timeout=25, auth_timeout=25,
+                  allow_agent=False, look_for_keys=False)
+    try:
+        client.connect(cfg["host"], port=cfg.get("port", 22),
+                       username=cfg["user"], password=cfg.get("password"), **kwargs)
+    except paramiko.BadAuthenticationType:
+        client.connect(cfg["host"], port=cfg.get("port", 22),
+                       username=cfg["user"], key_filename=key_file, **kwargs)
+    return client
+
+
+def parse_probe(raw):
+    """把探针 stdout 解析成 ({实例: {键: 值}}, [端口], [附属行])。"""
+    blocks, current = {}, None
+    ports, aux = [], []
+    for line in raw.splitlines():
+        if line.startswith("@@INST"):
+            parts = line.split()
+            current = parts[1] if len(parts) > 1 else ""
+            blocks[current] = {}
+        elif line.startswith("@@PORTS"):
+            current = "@PORTS"
+        elif line.startswith("@@AUX"):
+            current = "@AUX"
+        elif current == "@PORTS":
+            if "|" in line:
+                ports.append(line.split("|", 1)[0])
+        elif current == "@AUX":
+            if line.strip():
+                aux.append(line.strip())
+        elif current and "=" in line:
+            key, value = line.split("=", 1)
+            blocks[current][key.strip()] = value.strip()
+    return blocks, ports, aux
+
+
+def _listen_ports(ports):
+    out = set()
+    for item in ports:
+        m = re.search(r":(\d+)$", item)
+        if m:
+            out.add(int(m.group(1)))
+    return out
+
+
+def live_checks(reg, phase, blocks, ports):
+    """逐实例比对目录/单元/端口/亲和性/堆/APC/GC 日志。"""
+    ok, warn, viol = [], [], []
+    listen = _listen_ports(ports)
+
+    for iid, block in blocks.items():
+        matches = [x for x in reg["instances"] if x["id"] == iid]
+        if not matches:
+            warn.append("%s 探针返回了未知实例 id，registry 已变更？" % iid)
+            continue
+        inst = matches[0]
+        res = phase_res(inst, phase)
+        status = res.get("status")
+        tag = "%-10s" % iid
+
+        if block.get("dir") == "ok":
+            ok.append("%s 目录存在" % tag)
+        else:
+            viol.append("%s 目录缺失: %s" % (tag, inst["dir"]))
+
+        if status == "reserved":
+            unit_state = block.get("unit_file") or ""
+            if unit_state in ("disabled", ""):
+                ok.append("%s 预留守则(unit_file=%s) PASS" % (tag, unit_state or "absent"))
+            else:
+                warn.append("%s 应为预留却 unit_file=%s（已启用？）" % (tag, unit_state))
+            continue
+
+        if block.get("active") != "active":
+            viol.append("%s 应为 active，实际=%s" % (tag, block.get("active")))
+            continue
+
+        port = inst.get("port")
+        if port and port in listen:
+            ok.append("%s 端口 %s 已监听" % (tag, port))
+        else:
+            viol.append("%s 端口 %s 未监听" % (tag, port))
+
+        live = block.get("liveaff", "")
+        if live:
+            actual = norm_cpus(live)
+            expected = expand_cpus(res.get("affinity"))
+            if actual == expected:
+                ok.append("%s 实际绑核 %s == 登记 PASS" % (tag, sorted(actual)))
+            else:
+                viol.append("%s 实际绑核 %s != 登记 %s"
+                            % (tag, sorted(actual), sorted(expected)))
+        else:
+            warn.append("%s 取不到实际 affinity（taskset 不可用？）" % tag)
+
+        cmd = block.get("cmd", "")
+        xmx = re.search(r"-Xmx(\S+)", cmd)
+        if xmx:
+            if res.get("xmx") and xmx.group(1) == res["xmx"]:
+                ok.append("%s 堆 %s == 登记 PASS" % (tag, xmx.group(1)))
+            else:
+                viol.append("%s 堆 %s != 登记 %s"
+                            % (tag, xmx.group(1), res.get("xmx")))
+        elif cmd:
+            warn.append("%s 命令行取不到 -Xmx" % tag)
+
+        apc = re.search(r"-XX:ActiveProcessorCount=(\d+)", cmd)
+        if res.get("apc") is not None:
+            if apc and int(apc.group(1)) == res["apc"]:
+                ok.append("%s APC=%s == 登记 PASS" % (tag, apc.group(1)))
+            else:
+                viol.append("%s APC=%s != 登记 %s（C3）"
+                            % (tag, apc.group(1) if apc else "缺失", res["apc"]))
+
+        heap_gb = parse_gb(res.get("xmx"))
+        has_gc_log = bool(re.search(r"-Xlog:gc", cmd))
+        has_roll = bool(re.search(r"-Xlog:gc[^\s]*filecount=\d+", cmd))
+        has_oom_dump = bool(re.search(r"HeapDumpOnOutOfMemoryError", cmd))
+        if heap_gb is not None and heap_gb > GC_LOG_MIN_GB:
+            if has_gc_log:
+                ok.append("%s 堆 %.1fG 已开 GC 日志（C13）PASS" % (tag, heap_gb))
+                if not has_roll:
+                    warn.append("%s GC 日志缺 filecount/filesize 滚动上限" % tag)
+            else:
+                viol.append("%s 堆 %.1fG 但未开 GC 日志（C13）" % (tag, heap_gb))
+        elif heap_gb is not None and has_gc_log:
+            ok.append("%s 堆 %.1fG 已开 GC 日志（建议项）" % (tag, heap_gb))
+        if has_oom_dump:
+            warn.append("%s 检到 HeapDumpOnOutOfMemoryError —— 排查完须移除" % tag)
+
+    return ok, warn, viol
+
+
+# ---------------------------------------------------------------------------
+# 入口
+# ---------------------------------------------------------------------------
+def main(argv=None):
+    ap = argparse.ArgumentParser(description="架构图谱一致性校验（只读）")
+    ap.add_argument("--phase", default=None, choices=["P1", "P2", "P3"])
+    ap.add_argument("--host", default="newphy")
+    ap.add_argument("--include-reserved", action="store_true")
+    ap.add_argument("--static-only", action="store_true",
+                    help="只做 registry 内部一致性校验，不连服务器")
+    ap.add_argument("--registry", default=None)
+    ap.add_argument("--config", default=None)
+    args = ap.parse_args(argv)
+
+    reg_path = args.registry or REGISTRY
+    reg, err = load_json(reg_path, "registry")
+    if err:
+        print("[输入缺失] %s" % err)
+        return 2
+    problem = validate_registry(reg)
+    if problem:
+        print("[输入缺失] registry 结构非法：%s" % problem)
+        return 2
+
+    phase = args.phase or (reg.get("meta") or {}).get("phase_current")
+    if phase not in ("P1", "P2", "P3"):
+        print("[输入缺失] 无法确定 phase（registry.meta.phase_current=%r）" % phase)
+        return 2
+
+    cfg, cfg_err = None, None
+    if not args.static_only:
+        config_path = args.config or CONFIG
+        all_cfg, cfg_err = load_json(config_path, "panel_config")
+        if all_cfg is None:
+            print("[输入缺失] %s" % cfg_err)
+            return 2
+        servers = all_cfg.get("servers") or {}
+        if args.host not in servers:
+            print("未知 host key: %s（可选 %s）" % (args.host, sorted(servers)))
+            return 2
+        cfg = servers[args.host].get("ssh") or {}
+
+    print("%s=== verify-architecture ★ 只读 ===%s" % (C_HEAD, C_END))
+    print("registry: %s (schema %s)"
+          % (os.path.basename(reg_path), (reg.get("meta") or {}).get("schema_version")))
+    target = "static" if args.static_only else "%s @ %s" % (args.host, cfg.get("host"))
+    print("target  : %s (phase=%s, include_reserved=%s)\n"
+          % (target, phase, args.include_reserved))
+
+    print("%s--- A. 静态校验（registry 内部一致性）---%s" % (C_HEAD, C_END))
+    ok, warn, viol = static_checks(reg, phase)
+
+    if args.static_only:
+        print("\n%s--- B. 实探校验 --- 已跳过（--static-only）%s" % (C_WARN, C_END))
+    else:
+        print("\n%s--- B. 实探校验（服务器实际状态）---%s" % (C_HEAD, C_END))
+        try:
+            client = connect(cfg)
+        except Exception as exc:  # noqa: BLE001
+            print("%s[FAIL] 无法连接 %s: %r%s" % (C_BAD, cfg.get("host"), exc, C_END))
+            print("静态校验结果: PASS=%d VIOLATION=%d" % (len(ok), len(viol)))
+            return 1
+        try:
+            stdin, stdout, _stderr = client.exec_command(
+                build_probe_script(reg, phase, args.include_reserved), timeout=180)
+            raw = stdout.read().decode("utf-8", "replace")
+        except Exception as exc:  # noqa: BLE001
+            print("%s[FAIL] 探针执行失败: %r%s" % (C_BAD, exc, C_END))
+            return 1
+        finally:
+            try:
+                client.close()
+            except Exception:  # noqa: BLE001
+                pass
+
+        blocks, ports, aux = parse_probe(raw)
+        for line in aux:
+            print("  附属: %s" % line)
+        if not blocks:
+            warn.append("探针无任何实例块返回，实探结论不可用")
+        lok, lwarn, lviol = live_checks(reg, phase, blocks, ports)
+        ok.extend(lok)
+        warn.extend(lwarn)
+        viol.extend(lviol)
+
+    print("\n%s--- 结果 ---%s" % (C_HEAD, C_END))
+    for item in ok:
+        print("%s[PASS]%s %s" % (C_OK, C_END, item))
+    for item in warn:
+        print("%s[WARN]%s %s" % (C_WARN, C_END, item))
+    for item in viol:
+        print("%s[VIOLATION]%s %s" % (C_BAD, C_END, item))
+    print("\n合计: PASS=%d  WARN=%d  VIOLATION=%d  (phase=%s)"
+          % (len(ok), len(warn), len(viol), phase))
+    if viol:
+        print("%s结论: 存在违反 architecture 约束的项，按规则 0.22 须先修正再继续。%s"
+              % (C_BAD, C_END))
+        return 1
+    print("%s结论: 无 VIOLATION。%s" % (C_OK, C_END))
+    return 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/world-inventory-guard.sh
+++ b/world-inventory-guard.sh
@@ -1,4 +1,221 @@
-#!/usr/bin/env bash
-# TODO: implement world-inventory-guard.sh
-echo TODO
-exit 2
+#!/bin/bash
+# world-inventory-guard.sh —— 世界数据清点与删除检测（只读 + 只写自己的状态/日志）
+#
+# 目的：误删可能拦不住（任何进程、任何方式的 rm），但必须立刻知道。
+#       本脚本定期清点关键资产，与上一次基线对比，出现断崖式变化就报 ALERT。
+#
+# 清点对象（全部不可再生）：
+#   世界区域文件数 world/**/*.mca、世界总大小、玩家资料文件数、
+#   关键文件 level.dat 是否存在、插件 jar 数、远端最新世界备份的时间与大小。
+#
+# 设计要点（每条对应一个已识别的风险）：
+#   1. 除自己的状态/日志外全程只读：不动游戏文件、不重启、不 reload。
+#   2. flock -n 防重叠：上一轮没跑完就静默跳过本轮，避免 cron 任务堆积。
+#   3. timeout 包住 rclone：网络调用卡住不会拖死整轮。
+#   4. nice 19 + ionice idle：即使世界涨到 TB 级也只吃空闲 CPU/IO。
+#   5. rclone 失败 != 备份过期：列表失败只记录不报警，避免网络抖动刷屏；
+#      "列表成功但没有 world 备份"才是严重问题。
+#   6. ALERT 去重：同一原因集每小时最多写一条，且原因集变化时立即报警。
+#   7. 状态文件原子写：先写 .tmp 再 mv，避免中断留下半个基线导致下轮误判。
+#   8. 路径不存在 = 报警，绝不静默按 0 计算（本机路径布局与上游默认不同）。
+#
+# 用法：
+#   world-inventory-guard.sh --dry-run    # 只计算并打印，不写任何文件
+#   world-inventory-guard.sh --baseline   # 建立基线，不报警（首次部署用）
+#   world-inventory-guard.sh              # 正常清点（cron 用）
+#
+# 部署（需批次 + 写锁 + 服主验收）：
+#   install -m 755 world-inventory-guard.sh /opt/world-inventory-guard.sh
+#   /opt/world-inventory-guard.sh --baseline
+#   ( crontab -l; echo "*/15 * * * * /opt/world-inventory-guard.sh" ) | crontab -
+#
+# 回滚：
+#   crontab -l | grep -v world-inventory-guard | crontab -
+#   rm -f /opt/world-inventory-guard.sh
+
+set -uo pipefail
+export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
+
+# ---- 可被环境变量覆盖，便于本地演练；生产使用默认值 ----
+MC_DIR="${MC_DIR:-/data/mcserver}"
+STATE_DIR="${STATE_DIR:-/data/world-backups}"
+RCLONE_REMOTE="${RCLONE_REMOTE:-ros:0819}"
+BACKUP_MAX_AGE_H="${BACKUP_MAX_AGE_H:-30}"
+ALERT_MIN_INTERVAL_S="${ALERT_MIN_INTERVAL_S:-3600}"
+
+STATE="${STATE_DIR}/inventory.state"
+LOG="${STATE_DIR}/inventory.log"
+ALERT="${STATE_DIR}/ALERT.log"
+STAMP="${STATE_DIR}/ALERT.stamp"
+LOCK="${STATE_DIR}/inventory.lock"
+
+MODE="run"
+case "${1:-}" in
+    --dry-run)  MODE="dry" ;;
+    --baseline) MODE="baseline" ;;
+    "")         MODE="run" ;;
+    *)
+        echo "用法: $0 [--dry-run|--baseline]" >&2
+        exit 3
+        ;;
+esac
+
+# ---------- 0. 防重叠（dry-run 不加锁，避免干扰生产轮次）----------
+if [ "${MODE}" != "dry" ]; then
+    mkdir -p "${STATE_DIR}" 2>/dev/null
+    if command -v flock >/dev/null 2>&1; then
+        exec 9>"${LOCK}"
+        if ! flock -n 9; then
+            exit 0          # 上一轮还在跑，静默跳过
+        fi
+    fi
+fi
+
+ts=$(date '+%Y-%m-%dT%H:%M:%S')
+
+# ---------- 1. 清点（全部只读；nice/ionice 压到最低优先级）----------
+PLAYERS_DIR="${MC_DIR}/world/players"
+WORLD_DIR="${MC_DIR}/world"
+PLUGINS_DIR="${MC_DIR}/plugins"
+
+run_low() {
+    if command -v ionice >/dev/null 2>&1 && command -v nice >/dev/null 2>&1; then
+        nice -n 19 ionice -c3 "$@"
+    elif command -v nice >/dev/null 2>&1; then
+        nice -n 19 "$@"
+    else
+        "$@"
+    fi
+}
+
+missing_paths=""
+for p in "${WORLD_DIR}" "${WORLD_DIR}/level.dat" "${PLAYERS_DIR}" "${PLUGINS_DIR}"; do
+    [ -e "${p}" ] || missing_paths="${missing_paths}${p} "
+done
+
+mca=$(run_low find "${WORLD_DIR}" -name '*.mca' 2>/dev/null | wc -l)
+world_kb=$(run_low du -sk "${WORLD_DIR}" 2>/dev/null | awk '{print $1}')
+player_files=$(run_low find "${PLAYERS_DIR}" -type f 2>/dev/null | wc -l)
+stats_files=$(run_low find "${PLAYERS_DIR}/stats" -name '*.json' 2>/dev/null | wc -l)
+adv_files=$(run_low find "${PLAYERS_DIR}/advancements" -name '*.json' 2>/dev/null | wc -l)
+players_kb=$(run_low du -sk "${PLAYERS_DIR}" 2>/dev/null | awk '{print $1}')
+jars=$(run_low find "${PLUGINS_DIR}" -maxdepth 1 -name '*.jar' 2>/dev/null | wc -l)
+
+level_dat=0
+[ -f "${WORLD_DIR}/level.dat" ] && level_dat=1
+
+# ---------- 2. 远端备份：区分"列表失败"与"真的过期" ----------
+newest="NONE"
+age_h=-1
+rclone_ok=0            # 0=失败/超时，1=成功且有备份，2=成功但无 world 备份
+if command -v rclone >/dev/null 2>&1; then
+    rclone_out=$(timeout 30 rclone lsl "${RCLONE_REMOTE}" 2>/dev/null) && rclone_ok=1
+fi
+if [ "${rclone_ok}" -eq 1 ]; then
+    newest_line=$(printf '%s\n' "${rclone_out}" \
+        | grep -E 'worlds_[0-9]{8}_[0-9]{6}\.tar\.gz$' | sort -k4 | tail -1)
+    if [ -n "${newest_line}" ]; then
+        newest=$(printf '%s\n' "${newest_line}" | awk '{print $4}')
+        when=$(printf '%s\n' "${newest_line}" | awk '{print $2" "$3}' | cut -d. -f1)
+        backup_epoch=$(date -d "${when}" +%s 2>/dev/null || echo "")
+        if [ -n "${backup_epoch}" ]; then
+            age_h=$(( ( $(date +%s) - backup_epoch ) / 3600 ))
+        fi
+    else
+        rclone_ok=2      # 列表成功但没有 world 备份 —— 严重
+    fi
+fi
+
+line="${ts},mca=${mca},world_kb=${world_kb},playerdata=${player_files},players_kb=${players_kb},stats=${stats_files},advancements=${adv_files},jars=${jars},level_dat=${level_dat},rclone_ok=${rclone_ok},backup=${newest},backup_age_h=${age_h}"
+
+# ---------- 3. 与上一行基线比对 ----------
+reasons=""
+if [ -f "${STATE}" ]; then
+    prev=$(cat "${STATE}")
+    getn() {
+        printf '%s\n' "${prev}" | grep -oE "$1=[0-9]+" | head -1 | cut -d= -f2
+    }
+    check_drop() {
+        # $1=键 $2=当前值 $3=阈值百分比 $4=中文名
+        local old current threshold label drop
+        old=$(getn "$1")
+        current="$2"
+        threshold="$3"
+        label="$4"
+        if [ -n "${old}" ] && [ "${old}" -gt 0 ] && [ "${current}" -lt "${old}" ]; then
+            drop=$(( (old - current) * 100 / old ))
+            if [ "${drop}" -ge "${threshold}" ]; then
+                reasons="${reasons}${label} 从 ${old} 降到 ${current} (下降 ${drop}%); "
+            fi
+        fi
+    }
+    check_drop mca "${mca}" 2 "区域文件数"
+    check_drop playerdata "${player_files}" 5 "玩家数据"
+    check_drop jars "${jars}" 2 "插件 jar"
+
+    [ "${level_dat}" -eq 0 ] && reasons="${reasons}level.dat 不见了; "
+    [ -n "${missing_paths}" ] && reasons="${reasons}关键路径不存在: ${missing_paths}; "
+
+    old_kb=$(getn players_kb)
+    if [ -n "${old_kb}" ] && [ "${old_kb}" -gt 0 ] && [ "${players_kb:-0}" -lt "${old_kb}" ]; then
+        drop=$(( (old_kb - players_kb) * 100 / old_kb ))
+        [ "${drop}" -ge 10 ] && reasons="${reasons}玩家资料体积 从 ${old_kb}KB 降到 ${players_kb}KB (下降 ${drop}%); "
+    fi
+
+    if [ "${rclone_ok}" -eq 1 ] && [ "${age_h}" -ge 0 ] && [ "${age_h}" -gt "${BACKUP_MAX_AGE_H}" ]; then
+        reasons="${reasons}最新世界备份距今 ${age_h} 小时 (>${BACKUP_MAX_AGE_H}h); "
+    fi
+    [ "${rclone_ok}" -eq 2 ] && reasons="${reasons}远端没有任何 world 备份; "
+fi
+
+warn=""
+[ "${rclone_ok}" -eq 0 ] && warn="rclone 列表失败/超时/未安装（本条不报警，仅记录）"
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
+printf '%s\n' "${line}" >> "${LOG}"
+
+if [ "${MODE}" = "baseline" ]; then
+    printf '%s\n' "${line}" > "${STATE}.tmp" && mv -f "${STATE}.tmp" "${STATE}"
+    echo "[${ts}] 已建立基线（不报警）"
+    exit 0
+fi
+
+printf '%s\n' "${line}" > "${STATE}.tmp" && mv -f "${STATE}.tmp" "${STATE}"
+
+[ -n "${warn}" ] && logger -t world-guard "WARN ${warn}" 2>/dev/null
+[ -n "${warn}" ] && echo "[${ts}] WARN ${warn}"
+
+if [ -n "${reasons}" ]; then
+    # ALERT 去重：同一原因集在 ALERT_MIN_INTERVAL_S 内只写一次；
+    # 原因集变化（新问题出现）则立即放行，不被旧的刷屏窗口吞掉。
+    now_epoch=$(date +%s)
+    reason_hash=$(printf '%s' "${reasons}" | cksum | awk '{print $1}')
+    last_epoch=0
+    last_hash=""
+    if [ -f "${STAMP}" ]; then
+        last_epoch=$(awk -F= '/^epoch=/{print $2}' "${STAMP}" 2>/dev/null | head -1)
+        last_hash=$(awk -F= '/^hash=/{print $2}' "${STAMP}" 2>/dev/null | head -1)
+    fi
+    : "${last_epoch:=0}"
+    if [ "${last_hash}" != "${reason_hash}" ] \
+        || [ $(( now_epoch - last_epoch )) -ge "${ALERT_MIN_INTERVAL_S}" ]; then
+        msg="[${ts}] ALERT world-guard: ${reasons} | 当前: ${line}"
+        printf '%s\n' "${msg}" >> "${ALERT}"
+        logger -t world-guard "${msg}" 2>/dev/null || true
+        echo "${msg}"
+        printf 'epoch=%s\nhash=%s\n' "${now_epoch}" "${reason_hash}" > "${STAMP}.tmp" \
+            && mv -f "${STAMP}.tmp" "${STAMP}"
+    fi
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

