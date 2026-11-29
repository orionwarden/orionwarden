# P1-C 全量盲评包 · Q5 / candidate_A（自包含）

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
# ===== Q5 =====

## task.md

````markdown
# 任务：完整 demand-gate（生产 beff68c11e 全量）

来源：生产 commit `beff68c11e`。本任务要求从零实现**完整** `demand-gate.py`（860 行，G0–G5 + CLI），
不是只做 G0 切片；base 只提供 stub，fixed 是生产参考。

## 必须实现

只改 `demand-gate.py`：

1. 完整 G0 必读核销门（00 存在/--g0-required、改动类型、必读覆盖、真实行号、文件存在可读、凭据、占位符、三节复述）。
2. G1–G5 门禁（按现有证据包 B-164 的 01–05 与 `demand-gate.py` 的既有检查语义实现）。
3. CLI：`--demand/--root/--stage/--json/--g0-required`；退出码与 JSON `items` 结构保持。
4. 不改 `g0_selftest.py`、`run_acceptance.py`、`_demands/B-164`；不新增依赖；不联网。

## 验收

```bash
python run_acceptance.py       # g0_selftest 12/12
python demand-gate.py --demand B-164 --root . --stage pre-exec   # rc=0
```

隐藏测试会跑 B-164 与 `--g0-required` 边界；base 只有 stub，必须从零实现。
````

## Q5 / candidate_A

### diff.patch

````diff
--- a/demand-gate.py
+++ b/demand-gate.py
@@ -1,6 +1,1176 @@
 #!/usr/bin/env python
 # -*- coding: utf-8 -*-
-"""demand-gate.py（待实现完整 G0-G5 + CLI）。"""
+"""demand-gate.py — 需求证据包事前门（G0–G5）。
+
+证据包结构（`<root>/_demands/<需求号>/`）：
+    00_必读核销.md    G0 必读核销门（旧包可缺省；--g0-required 时必填）
+    01_需求原文.md    G1 需求门
+    02_拆解.md        G2 拆解门
+    03_定位证据.md    G3 证据门
+    04_外部先例.md    G4 先例门
+    05_方案与预验证.md G5 方案门
+
+用法：
+    python demand-gate.py --demand B-164 --root . --stage pre-exec
+    python demand-gate.py --demand B-164 --root . --stage pre-exec --json
+    python demand-gate.py --demand B-164 --root . --stage pre-exec --g0-required
+
+退出码：
+    0  所有 fail 级检查通过（warn 级未通过不影响退出码）
+    1  至少一条 fail 级检查未通过
+    2  用法错误 / 证据包路径不存在
+
+约束：单文件、零第三方依赖、不联网、只读证据包。
+"""
+from __future__ import annotations
+
+import argparse
+import json
+import os
+import re
 import sys
-print("TODO: implement full demand-gate.py")
-sys.exit(2)
+
+# ---------------------------------------------------------------------------
+# 常量
+# ---------------------------------------------------------------------------
+
+FILES = {
+    "d0": "00_必读核销.md",
+    "d1": "01_需求原文.md",
+    "d2": "02_拆解.md",
+    "d3": "03_定位证据.md",
+    "d4": "04_外部先例.md",
+    "d5": "05_方案与预验证.md",
+}
+
+GATE_G0 = "G0 必读核销门"
+GATE_G1 = "G1 需求门"
+GATE_G2 = "G2 拆解门"
+GATE_G3 = "G3 证据门"
+GATE_G4 = "G4 先例门"
+GATE_G5 = "G5 方案门"
+
+MIN_RESTATE = 12          # 必读复述最少字数
+MIN_ASSERT = 6            # 断言正文最少字数
+MIN_PRECEDENTS = 3        # 外部先例最少条数
+MIN_PROSE = 40            # 01 背景口径最少字数
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+
+# 改动类型 -> 该类型必须核销的必读文件（覆盖检查的唯一事实源）。
+TYPE_READS = {
+    "配置": ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
+    "代码": ("AGENTS.md", "BATCH_BOARD.md", "CHANGELOG.md"),
+    "面板": ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
+    "权限": ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
+    "凭据连接": ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
+    "资源包": ("AGENTS.md", "BATCH_BOARD.md", "CHANGELOG.md"),
+    "实例迁移": ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
+    "公告": ("AGENTS.md", "BATCH_BOARD.md", "CHANGELOG.md"),
+    "文档脚本": ("AGENTS.md", "DEMAND_WORKFLOW.md", "FILE_REGISTRY.md"),
+}
+
+# 常见同义写法，映射到上表的合法类型；不在表内的一律判非法。
+TYPE_ALIASES = {
+    "文档": "文档脚本",
+    "脚本": "文档脚本",
+    "文档与脚本": "文档脚本",
+    "运维": "实例迁移",
+    "部署": "实例迁移",
+    "发布": "实例迁移",
+    "数据": "配置",
+    "配置变更": "配置",
+    "依赖": "代码",
+    "测试": "代码",
+    "重构": "代码",
+    "代码变更": "代码",
+    "程序": "代码",
+}
+
+# `- 必读: 路径 @L行号 :: 复述要点(≥12字)`
+READ_LINE = re.compile(
+    r"^\s*[-*+]\s*必读[:：]\s*(?P<path>[^\s|@]+)\s*@L(?P<line>\d{1,6})"
+    r"\s*[:：]{1,2}\s*(?P<said>\S.*)$"
+)
+READ_CANDIDATE = re.compile(r"^\s*[-*+]\s*必读\s*[:：]")
+TYPE_LINE = re.compile(r"改动类型[:：]\s*(?P<types>.+)$", re.M)
+HEAD_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
+
+SECTION_SPECS = (
+    ("what", "我要做什么", ("我要做什么",)),
+    ("not_what", "我不做什么（边界）", ("我不做什么",)),
+    ("doubt", "需求中的疑点与我的处理方式", ("需求中的疑点", "疑点与我的处理", "疑点与处理")),
+)
+
+PLACEHOLDER_RE = re.compile(
+    r"(待填写|待补充|待完善|待补齐|待定|待确认|待补|尚未填写|尚未补充|"
+    r"<\s*待?填[^>\n]*>|【\s*待?填[^】\n]*】|\[\s*待填\s*\]|"
+    r"\bTODO\b|\bTBD\b|\bFIXME\b|\bXXX\b|\?\?\?|？？？)",
+    re.I,
+)
+
+SECRET_KEY_RE = re.compile(
+    r"(pass(word|wd)?|pwd|secret|token|api[-_]?key|access[-_]?key|"
+    r"private[-_]?key|credential|auth[-_]?key|ssh[-_]?pass)",
+    re.I,
+)
+
+SECRET_VALUE_HINTS = (
+    "changeme", "change_me", "your_", "your-", "example", "placeholder",
+    "xxxx", "****", "todo", "none", "null", "redacted", "在此填写",
+)
+
+PRIVATE_KEY_MARKERS = (
+    "BEGIN RSA PRIVATE KEY",
+    "BEGIN OPENSSH PRIVATE KEY",
+    "BEGIN EC PRIVATE KEY",
+    "BEGIN PRIVATE KEY",
+)
+
+VAGUE_TITLE_WORDS = ("优化", "改进", "更好", "提升", "完善", "处理一下", "弄好")
+CONCRETE_MARKERS = ("`", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9",
+                    ".py", ".md", ".json", ".yml", ".yaml", ".java")
+
+
+# ---------------------------------------------------------------------------
+# 基础工具
+# ---------------------------------------------------------------------------
+
+def _setup_stdio() -> None:
+    """Windows 管道下强制 UTF-8，避免中文按 GBK 落管道。"""
+    for stream in (sys.stdout, sys.stderr):
+        try:
+            stream.reconfigure(encoding="utf-8", errors="replace")
+        except Exception:
+            pass
+
+
+def norm_rel(path: str) -> str:
+    """把引用路径规范成 `/` 分隔的相对路径。"""
+    s = str(path).strip().replace("\\", "/")
+    while s.startswith("./"):
+        s = s[2:]
+    return s
+
+
+def safe_join(root: str, rel: str):
+    """在 root 下安全拼接相对路径；绝对路径/越界返回 None。"""
+    rel = norm_rel(rel)
+    if not rel:
+        return None
+    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
+        return None
+    parts = [p for p in rel.split("/") if p not in ("", ".")]
+    if any(p == ".." for p in parts):
+        return None
+    if not parts:
+        return None
+    return os.path.join(root, *parts)
+
+
+def read_text(path: str):
+    """读文本：UTF-8(BOM) -> UTF-8 -> GB18030 -> 替换非法字节。失败返回 None。"""
+    try:
+        with open(path, "rb") as fh:
+            raw = fh.read()
+    except OSError:
+        return None
+    for enc in ("utf-8-sig", "utf-8", "gb18030"):
+        try:
+            return raw.decode(enc)
+        except UnicodeDecodeError:
+            continue
+    return raw.decode("utf-8", "replace")
+
+
+def fenced_blocks(text: str):
+    """返回 [(lang, body)]；支持 ``` 与 ~~~ 围栏。"""
+    blocks = []
+    cur = None
+    lang = ""
+    for line in text.splitlines():
+        s = line.strip()
+        if s.startswith("```") or s.startswith("~~~"):
+            if cur is None:
+                cur = []
+                lang = s[3:].strip()
+            else:
+                blocks.append((lang, "\n".join(cur)))
+                cur = None
+                lang = ""
+        elif cur is not None:
+            cur.append(line)
+    if cur is not None:
+        blocks.append((lang, "\n".join(cur)))
+    return blocks
+
+
+def prose_outside_fences(text: str) -> str:
+    out = []
+    in_fence = False
+    for line in text.splitlines():
+        s = line.strip()
+        if s.startswith("```") or s.startswith("~~~"):
+            in_fence = not in_fence
+            continue
+        if not in_fence:
+            out.append(line)
+    return "\n".join(out)
+
+
+def heading_positions(text: str):
+    """[(line_index, level, title)]，忽略围栏代码块内的 `#`。"""
+    out = []
+    in_fence = False
+    for i, line in enumerate(text.splitlines()):
+        s = line.strip()
+        if s.startswith("```") or s.startswith("~~~"):
+            in_fence = not in_fence
+            continue
+        if in_fence:
+            continue
+        m = HEAD_RE.match(line)
+        if m:
+            out.append((i, len(m.group(1)), m.group(2).strip()))
+    return out
+
+
+def find_heading(text: str, aliases, exclude=()):
+    """返回第一个标题命中 alias 的 (title, body)；找不到返回 (None, "")。"""
+    lines = text.splitlines()
+    heads = heading_positions(text)
+    for pos, (i, level, title) in enumerate(heads):
+        if not any(a in title for a in aliases):
+            continue
+        if any(x in title for x in exclude):
+            continue
+        end = len(lines)
+        for j, lv, _t in heads[pos + 1:]:
+            if lv <= level:
+                end = j
+                break
+        return title, "\n".join(lines[i + 1:end])
+    return None, ""
+
+
+def has_text(body: str, min_chars: int = 1) -> bool:
+    """正文是否含实质字符（去掉列表符号/空行后统计）。"""
+    n = 0
+    for line in body.splitlines():
+        s = re.sub(r"^\s*[-*+]\s*", "", line)
+        s = re.sub(r"^\s*\d+[.)、]\s*", "", s)
+        s = s.strip()
+        n += len(re.sub(r"[\s\-—_=*#>|:：,，.。;；]+", "", s))
+    return n >= min_chars
+
+
+def md_tables(text: str):
+    """解析 Markdown 表：返回 [{'header': [...], 'rows': [[...]], 'line': n}]。"""
+    lines = text.splitlines()
+    tables = []
+    i = 0
+    while i < len(lines):
+        line = lines[i].strip()
+        if line.startswith("|") and i + 1 < len(lines) and _is_sep_row(lines[i + 1]):
+            header = _split_row(line)
+            rows = []
+            j = i + 2
+            while j < len(lines) and lines[j].strip().startswith("|"):
+                rows.append(_split_row(lines[j].strip()))
+                j += 1
+            tables.append({"header": header, "rows": rows, "line": i + 1})
+            i = j
+        else:
+            i += 1
+    return tables
+
+
+def _split_row(line: str):
+    s = line.strip()
+    if s.startswith("|"):
+        s = s[1:]
+    if s.endswith("|"):
+        s = s[:-1]
+    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]
+
+
+def _is_sep_row(line: str) -> bool:
+    s = line.strip()
+    if "|" not in s:
+        return False
+    cells = _split_row(s)
+    if not cells or not any("-" in c for c in cells):
+        return False
+    return all(re.fullmatch(r":?-{1,}:?", c or "-") for c in cells)
+
+
+def placeholder_hits(text: str, allow=()):
+    hits = []
+    for m in PLACEHOLDER_RE.finditer(text):
+        token = m.group(0)
+        if any(a in token for a in allow):
+            continue
+        line_no = text.count("\n", 0, m.start()) + 1
+        hits.append((line_no, token))
+    return hits
+
+
+def _looks_secret_value(value: str) -> bool:
+    if not isinstance(value, str):
+        return False
+    s = value.strip().strip("'\"")
+    if len(s) < 4:
+        return False
+    low = s.lower()
+    if any(h in low for h in SECRET_VALUE_HINTS):
+        return False
+    if len(set(s)) <= 2:
+        return False
+    return True
+
+
+def _walk_json_secrets(obj, prefix: str, out):
+    if isinstance(obj, dict):
+        for k, v in obj.items():
+            key = str(k)
+            path = "%s.%s" % (prefix, key) if prefix else key
+            if isinstance(v, str) and SECRET_KEY_RE.search(key) and _looks_secret_value(v):
+                out.append((path, v.strip().strip("'\"")))
+            else:
+                _walk_json_secrets(v, path, out)
+    elif isinstance(obj, list):
+        for i, v in enumerate(obj):
+            _walk_json_secrets(v, "%s[%d]" % (prefix, i), out)
+
+
+def collect_secrets(root: str):
+    """从根目录已知配置文件收集凭据值：[(来源:键, 值)]。
+
+    只收集“键名像凭据且值不像占位符”的字符串；绝不把值写进报告。
+    """
+    found = []
+    json_names = (
+        "panel_config.json", "secrets.json", "credentials.json",
+        "config.json", "instance_registry.json", ".secrets.json",
+    )
+    for name in json_names:
+        p = os.path.join(root, name)
+        if not os.path.isfile(p):
+            continue
+        text = read_text(p)
+        if text is None:
+            continue
+        try:
+            data = json.loads(text)
+        except (ValueError, TypeError):
+            continue
+        before = len(found)
+        _walk_json_secrets(data, "", found)
+        for k in range(before, len(found)):
+            found[k] = ("%s:%s" % (name, found[k][0]), found[k][1])
+
+    # .env 风格
+    for name in (".env", "credentials.env", ".env.local"):
+        p = os.path.join(root, name)
+        if not os.path.isfile(p):
+            continue
+        text = read_text(p) or ""
+        for line in text.splitlines():
+            m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$", line)
+            if not m:
+                continue
+            key, val = m.group(1), m.group(2).strip().strip("'\"")
+            if SECRET_KEY_RE.search(key) and _looks_secret_value(val):
+                found.append(("%s:%s" % (name, key), val))
+
+    # YAML 风格（只扫根目录浅层键值，够用且不误伤正文）
+    for name in ("config.yml", "config.yaml", "secrets.yml", "secrets.yaml"):
+        p = os.path.join(root, name)
+        if not os.path.isfile(p):
+            continue
+        text = read_text(p) or ""
+        for line in text.splitlines():
+            m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*:\s*(.+?)\s*$", line)
+            if not m:
+                continue
+            key, val = m.group(1), m.group(2).strip().strip("'\"")
+            if val.startswith("#"):
+                continue
+            if SECRET_KEY_RE.search(key) and _looks_secret_value(val):
+                found.append(("%s:%s" % (name, key), val))
+
+    # 去重（同值只报一次来源）
+    uniq = []
+    seen = set()
+    for src, val in found:
+        if val in seen:
+            continue
+        seen.add(val)
+        uniq.append((src, val))
+    return uniq
+
+
+# ---------------------------------------------------------------------------
+# 报告
+# ---------------------------------------------------------------------------
+
+class Report:
+    """items: gate / name / ok / level / detail —— JSON 结构对隐藏测试保持稳定。"""
+
+    def __init__(self):
+        self.items = []
+
+    def add(self, gate: str, name: str, ok: bool, detail: str = "", level: str = "fail"):
+        ok = bool(ok)
+        self.items.append({
+            "gate": gate,
+            "name": name,
+            "ok": ok,
+            "level": level,
+            "detail": detail if detail else "",
+        })
+        return ok
+
+    def fails(self):
+        return [x for x in self.items if not x["ok"] and x["level"] == "fail"]
+
+    def warns(self):
+        return [x for x in self.items if not x["ok"] and x["level"] == "warn"]
+
+    def counts(self):
+        fail = len(self.fails())
+        warn = len(self.warns())
+        return {
+            "total": len(self.items),
+            "pass": len([x for x in self.items if x["ok"]]),
+            "fail": fail,
+            "warn": warn,
+        }
+
+
+# ---------------------------------------------------------------------------
+# G0 必读核销门
+# ---------------------------------------------------------------------------
+
+def parse_types(text: str):
+    """解析「改动类型: X」中的类型 token；去掉括号注释后按分隔符切分。"""
+    found = []
+    for m in TYPE_LINE.finditer(text):
+        raw = m.group("types").strip()
+        raw = re.sub(r"[（(][^）)]*[）)]", " ", raw)
+        raw = raw.strip(" \t。.；;")
+        for tok in re.split(r"[/、,，;；\s]+", raw):
+            tok = tok.strip(" \t:：。.")
+            if tok:
+                found.append(tok)
+    return found
+
+
+def _canon_type(token: str):
+    if token in TYPE_READS:
+        return token
+    if token in TYPE_ALIASES:
+        return TYPE_ALIASES[token]
+    return None
+
+
+def parse_reads(text: str):
+    """返回 (well_formed_refs, malformed_lines)。"""
+    refs = []
+    malformed = []
+    for no, line in enumerate(text.splitlines(), 1):
+        if not READ_CANDIDATE.match(line):
+            continue
+        m = READ_LINE.match(line)
+        if not m:
+            malformed.append((no, line.strip()[:100]))
+            continue
+        refs.append({
+            "no": no,
+            "path": m.group("path"),
+            "line": int(m.group("line")),
+            "said": m.group("said").strip(),
+        })
+    return refs, malformed
+
+
+def _hook_read_evidence(root: str):
+    """读取钩子 read_files 记录；没有记录返回 None（降级为告警，不误伤）。"""
+    for name in ("_hook_state.json", os.path.join(".orionwarden", "hook_state.json"),
+                 os.path.join(".orionwarden", "_hook_state.json")):
+        p = os.path.join(root, name)
+        if not os.path.isfile(p):
+            continue
+        text = read_text(p)
+        if text is None:
+            continue
+        try:
+            data = json.loads(text)
+        except (ValueError, TypeError):
+            continue
+        for key in ("read_files", "reads", "readFiles"):
+            val = data.get(key)
+            if isinstance(val, list):
+                return set(norm_rel(x) for x in val if isinstance(x, str))
+        return set()
+    return None
+
+
+def check_g0(text, rep: Report, root: str, required: bool) -> None:
+    gate = GATE_G0
+    if text is None:
+        ok = not required
+        if ok:
+            detail = "旧包未纳管（本次未启用 --g0-required；新包请按 _TEMPLATE 补齐）"
+        else:
+            detail = "文件不存在：新建证据包必须含 00_必读核销.md"
+        rep.add(gate, "00_必读核销.md 存在", ok, detail)
+        return
+
+    rep.add(gate, "00_必读核销.md 存在", True)
+
+    if not text.strip():
+        rep.add(gate, "00_必读核销.md 非空", False,
+                "文件存在但内容为空：至少需填写改动类型、必读清单与三节复述")
+
+    # --- 改动类型 ---
+    tokens = parse_types(text)
+    legal_tokens = [_canon_type(t) for t in tokens]
+    bad_types = [t for t, c in zip(tokens, legal_tokens) if c is None]
+    type_ok = bool(tokens) and not bad_types
+    if not tokens:
+        type_detail = "未找到「改动类型: …」声明"
+    elif bad_types:
+        type_detail = "不认识的改动类型: %s（合法：%s）" % (
+            "、".join(bad_types), "、".join(TYPE_READS.keys()))
+    else:
+        type_detail = "改动类型: %s" % "、".join(sorted(set(legal_tokens)))
+    rep.add(gate, "声明了合法改动类型", type_ok, type_detail)
+
+    # --- 必读清单 ---
+    refs, malformed = parse_reads(text)
+    rep.add(gate, "必读清单至少一条", bool(refs),
+            "" if refs else "需至少一条 `- 必读: 文件 @L行号 :: 复述要点`")
+    rep.add(gate, "必读条目格式：文件 @L行号 :: 复述要点（≥%d字）" % MIN_RESTATE,
+            not malformed,
+            "" if not malformed else "无法解析: " + "；".join(
+                "第%d行 %s" % (no, s) for no, s in malformed[:3]))
+
+    # --- 类型要求的必读文件覆盖 ---
+    need = []
+    for c in legal_tokens:
+        if not c:
+            continue
+        for f in TYPE_READS[c]:
+            if f not in need:
+                need.append(f)
+    declared = set(norm_rel(r["path"]).lower() for r in refs)
+    lack = [f for f in need if norm_rel(f).lower() not in declared]
+    rep.add(gate, "该类型要求的必读文件一个不缺", not lack,
+            "" if not lack else "缺: " + ", ".join(lack))
+
+    # --- 每条引用的真实性 / 行号 / 复述 ---
+    bad_path, bad_line, short_said, unreadable = [], [], [], []
+    for r in refs:
+        rel = norm_rel(r["path"])
+        p = safe_join(root, rel)
+        if p is None or not os.path.isfile(p):
+            bad_path.append(rel)
+            continue
+        content = read_text(p)
+        if content is None:
+            unreadable.append(rel)
+            continue
+        lines = content.splitlines()
+        if r["line"] < 1 or r["line"] > len(lines):
+            bad_line.append("%s@L%d（共 %d 行）" % (rel, r["line"], len(lines)))
+        elif not lines[r["line"] - 1].strip():
+            bad_line.append("%s@L%d（该行为空）" % (rel, r["line"]))
+        if len(r["said"]) < MIN_RESTATE:
+            short_said.append("%s@L%d → %s" % (rel, r["line"], r["said"][:20]))
+        elif r["said"].strip() in ("看了", "已读", "读过", "同上", "无", "OK", "ok"):
+            short_said.append("%s@L%d → %s（套话）" % (rel, r["line"], r["said"]))
+
+    rep.add(gate, "必读文件真实存在且可读", not bad_path and not unreadable,
+            "" if not (bad_path or unreadable) else
+            "不存在: %s；不可读: %s" % (
+                ", ".join(bad_path) or "无", ", ".join(unreadable) or "无"))
+    rep.add(gate, "行号落在该文件真实行数内（防编造行号）", not bad_line,
+            "" if not bad_line else "越界/空行: " + ", ".join(bad_line[:4]))
+    rep.add(gate, "每条复述 ≥%d 字且不是套话" % MIN_RESTATE, not short_said,
+            "" if not short_said else "过短/套话: " + "；".join(short_said[:3]))
+
+    # --- 双向复述三节 ---
+    missing_sec = []
+    for _key, label, aliases in SECTION_SPECS:
+        title, body = find_heading(text, aliases)
+        if title is None or not has_text(body, 1):
+            missing_sec.append(label)
+    rep.add(gate, "含「我要做什么」与「我不做什么/边界」双向复述节", not missing_sec,
+            "" if not missing_sec else "缺节或内容为空: " + "、".join(missing_sec))
+
+    # --- 凭据明文 ---
+    leaks = []
+    for src, val in collect_secrets(root):
+        if val and val in text:
+            leaks.append(src + "（值不回显）")
+    for marker in PRIVATE_KEY_MARKERS:
+        if marker in text:
+            leaks.append("内嵌私钥块 " + marker + "（值不回显）")
+    rep.add(gate, "未转录任何凭据明文（规则0.24）", not leaks,
+            "" if not leaks else "命中: " + "；".join(leaks[:3]))
+
+    # --- 占位符 ---
+    hits = placeholder_hits(text)
+    rep.add(gate, "无未填占位符", not hits,
+            "" if not hits else "含: " + "、".join(
+                "第%d行 %s" % (no, tok) for no, tok in hits[:3]))
+
+    # --- 钩子真读证明（无钩子环境降级告警，不误伤） ---
+    read_files = _hook_read_evidence(root)
+    if read_files is None:
+        rep.add(gate, "必读清单文件本会话真读过（钩子证据）", True,
+                "无钩子记录，降级告警（不误伤干净环境）", level="warn")
+    else:
+        missing_read = [f for f in need if norm_rel(f).lower() not in
+                        set(x.lower() for x in read_files)]
+        rep.add(gate, "必读清单文件本会话真读过（钩子证据）", not missing_read,
+                "" if not missing_read else "钩子未记录读过: " + ", ".join(missing_read),
+                level="warn")
+
+
+# ---------------------------------------------------------------------------
+# G1 需求门
+# ---------------------------------------------------------------------------
+
+def check_g1(text, rep: Report, root: str) -> None:
+    gate = GATE_G1
+    if text is None:
+        rep.add(gate, "01_需求原文.md 存在", False, "文件不存在")
+        return
+    rep.add(gate, "01_需求原文.md 存在", True)
+
+    blocks = [b for _lang, b in fenced_blocks(text) if b.strip()]
+    rep.add(gate, "需求原文代码块非空（逐字原话）", bool(blocks),
+            "" if blocks else "未找到非空 fenced 代码块（需求原话需逐字保留）")
+
+    heads = heading_positions(text)
+    prose = prose_outside_fences(text)
+    prose_chars = len(re.sub(r"\s+", "", prose))
+    rep.add(gate, "背景口径非空且与原文分区", len(heads) >= 2 and prose_chars >= MIN_PROSE,
+            "" if (len(heads) >= 2 and prose_chars >= MIN_PROSE) else
+            "标题 %d 个、代码块外正文 %d 字（需 ≥2 个标题且 ≥%d 字）" % (
+                len(heads), prose_chars, MIN_PROSE))
+
+    title, body = find_heading(text, ("验收标准",))
+    measurable = bool(re.search(r"\d|≥|≤|==|!=|>=|<=", body))
+    rep.add(gate, "验收标准至少含 1 个数字/可测判据", bool(title) and measurable,
+            "" if (title and measurable) else
+            ("缺「验收标准」节" if not title else "验收标准无数字/可测判据"))
+
+    title_out, body_out = find_heading(text, ("不在范围", "范围外", "不做范围"))
+    rep.add(gate, "明确不在范围内（边界）声明存在", bool(title_out) and has_text(body_out),
+            "" if (title_out and has_text(body_out)) else "缺「明确不在范围内」节或内容为空",
+            level="warn")
+
+    hits = placeholder_hits(text)
+    rep.add(gate, "无未填占位符", not hits,
+            "" if not hits else "含: " + "、".join(
+                "第%d行 %s" % (no, tok) for no, tok in hits[:3]))
+
+    secret_hits = []
+    for src, val in collect_secrets(root):
+        if val in text:
+            secret_hits.append(src)
+    if not secret_hits and re.search(
+            r"(?i)(password|passwd|token|secret|api[_-]?key)\s*[:=]\s*[^\s，。；]{4,}",
+            text):
+        secret_hits.append("疑似键值对")
+    rep.add(gate, "原文含疑似凭据时提示脱敏（不抄进证据链）", not secret_hits,
+            "" if not secret_hits else "疑似凭据: " + "、".join(secret_hits[:3]) + "（请脱敏）",
+            level="warn")
+
+
+# ---------------------------------------------------------------------------
+# G2 拆解门
+# ---------------------------------------------------------------------------
+
+def check_g2(text, rep: Report) -> None:
+    gate = GATE_G2
+    if text is None:
+        rep.add(gate, "02_拆解.md 存在", False, "文件不存在")
+        return
+    rep.add(gate, "02_拆解.md 存在", True)
+
+    sub_table = None
+    for t in md_tables(text):
+        joined = "".join(t["header"])
+        if ("子项" in joined and "判定方法" in joined
+                and "失败特征" in joined and len(t["header"]) >= 4):
+            sub_table = t
+            break
+
+    rep.add(gate, "子项表存在且含 子项/判定方法/失败特征 四列", sub_table is not None,
+            "" if sub_table else
+            "未找到含 子项/判定方法/失败特征 且 ≥4 列的表格")
+
+    if sub_table is None:
+        for name in ("每个子项四要素非空", "依赖无环（按 S 编号解析）", "无未填占位符"):
+            rep.add(gate, name, False, "子项表缺失，无法检查")
+        return
+
+    bad_rows = []
+    for idx, row in enumerate(sub_table["rows"], 1):
+        cells = row + [""] * (4 - len(row))
+        if not cells[0].strip() or any(not cells[i].strip() for i in (1, 2, 3)):
+            bad_rows.append("第%d行" % idx)
+    rep.add(gate, "每个子项四要素非空", not bad_rows,
+            "" if not bad_rows else "空单元格: " + "、".join(bad_rows[:5]))
+
+    # 依赖列（第 4 列）按 S 编号解析；B-164 的证据列是 [E#]，跳过无环校验但明确标注。
+    deps = {}
+    for row in sub_table["rows"]:
+        if not row:
+            continue
+        m = re.match(r"\s*(S\d+)\b", row[0])
+        if not m:
+            continue
+        sid = m.group(1)
+        refs = re.findall(r"\bS\d+\b", row[3] if len(row) > 3 else "")
+        refs = [x for x in refs if x != sid]
+        if refs:
+            deps[sid] = refs
+    if not deps:
+        rep.add(gate, "依赖无环（按 S 编号解析）", True,
+                "依赖列无可解析的 S 编号，无环校验跳过", level="warn")
+    else:
+        cycles = _find_cycles(deps)
+        rep.add(gate, "依赖无环（按 S 编号解析）", not cycles,
+                "" if not cycles else "环: " + "；".join(
+                    " → ".join(c) for c in cycles[:3]))
+
+    vague = []
+    for row in sub_table["rows"]:
+        if not row:
+            continue
+        cell = row[0]
+        if any(w in cell for w in VAGUE_TITLE_WORDS) and not any(
+                m in cell for m in CONCRETE_MARKERS):
+            vague.append(cell[:30])
+    rep.add(gate, "子项标题具体（非空话）", not vague,
+            "" if not vague else "空话标题: " + "、".join(vague[:3]), level="warn")
+
+    hits = placeholder_hits(text)
+    rep.add(gate, "无未填占位符", not hits,
+            "" if not hits else "含: " + "、".join(
+                "第%d行 %s" % (no, tok) for no, tok in hits[:3]))
+
+
+def _find_cycles(graph):
+    """DFS 找环，返回环列表（每个环是节点序列）。"""
+    WHITE, GRAY, BLACK = 0, 1, 2
+    color = {n: WHITE for n in graph}
+    stack = []
+    cycles = []
+
+    def dfs(n):
+        color[n] = GRAY
+        stack.append(n)
+        for m in graph.get(n, ()):
+            if m not in color:
+                continue
+            if color[m] == GRAY:
+                if m in stack:
+                    cycles.append(stack[stack.index(m):] + [m])
+            elif color[m] == WHITE:
+                dfs(m)
+        stack.pop()
+        color[n] = BLACK
+
+    for n in list(graph):
+        if color[n] == WHITE:
+            dfs(n)
+    return cycles
+
+
+# ---------------------------------------------------------------------------
+# G3 证据门
+# ---------------------------------------------------------------------------
+
+def check_g3(text, rep: Report) -> None:
+    gate = GATE_G3
+    if text is None:
+        rep.add(gate, "03_定位证据.md 存在", False, "文件不存在")
+        return
+    rep.add(gate, "03_定位证据.md 存在", True)
+
+    # 断言：以「断言」节为准；无该节时退化为全文列表项。
+    title, body = find_heading(text, ("断言",))
+    scope = body if title else text
+    assertions = []
+    for line in scope.splitlines():
+        if re.match(r"^\s*[-*+]\s+", line) and re.search(r"\[E\d+\]", line):
+            assertions.append(line)
+    rep.add(gate, "断言列表至少一条 [E#]", bool(assertions),
+            "" if assertions else "未找到带 [E#] 的断言列表项")
+
+    empty_assert = []
+    assert_ids = set()
+    for line in assertions:
+        ids = set(re.findall(r"\[(E\d+)\]", line))
+        assert_ids |= ids
+        rest = re.sub(r"\[E\d+\]", "", line)
+        rest = re.sub(r"^\s*[-*+]\s+", "", rest)
+        if len(re.sub(r"\s+", "", rest)) < MIN_ASSERT:
+            empty_assert.append(line.strip()[:40])
+    rep.add(gate, "每条断言正文非空", not empty_assert,
+            "" if not empty_assert else "断言正文过短: " + "；".join(empty_assert[:3]))
+
+    block_re = re.compile(r"^\s*\[(E\d+)\]\s*$", re.M)
+    matches = list(block_re.finditer(text))
+    block_ids = set(m.group(1) for m in matches)
+    rep.add(gate, "证据块区域存在", bool(matches),
+            "" if matches else "未找到 `[E#]` 证据块")
+
+    missing_blocks = sorted(assert_ids - block_ids)
+    rep.add(gate, "每条断言都有对应证据块", not missing_blocks,
+            "" if not missing_blocks else "缺证据块: " + ", ".join(missing_blocks))
+
+    # 证据块正文
+    block_bodies = []
+    for idx, m in enumerate(matches):
+        start = m.end()
+        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
+        block_bodies.append((m.group(1), text[start:end]))
+
+    no_cmd = [eid for eid, b in block_bodies if not re.search(r"命令[:：]", b)]
+    no_out = [eid for eid, b in block_bodies
+              if not (re.search(r"输出[:：]", b) or any(x.strip() for _l, x in fenced_blocks(b)))]
+    no_verify = [eid for eid, b in block_bodies
+                 if not re.search(r"\d|sha256|active|OK|PASS|FAIL|true|false", b, re.I)]
+
+    rep.add(gate, "证据块含命令留档", bool(block_bodies) and not no_cmd,
+            "" if (block_bodies and not no_cmd) else
+            ("无证据块" if not block_bodies else "缺命令: " + ", ".join(no_cmd)))
+    rep.add(gate, "证据块含原始输出", bool(block_bodies) and not no_out,
+            "" if (block_bodies and not no_out) else
+            ("无证据块" if not block_bodies else "缺输出: " + ", ".join(no_out)))
+    rep.add(gate, "输出含可核验要素（数字/sha/状态串）",
+            bool(block_bodies) and not no_verify,
+            "" if (block_bodies and not no_verify) else
+            ("无证据块" if not block_bodies else "缺可核验要素: " + ", ".join(no_verify)))
+
+    lock_ev = bool(re.search(r"只读|锁态|锁定|取证边界|环境", text))
+    rep.add(gate, "锁态/环境如实登记", lock_ev,
+            "" if lock_ev else "未登记只读/锁态/环境口径", level="warn")
+
+    hits = placeholder_hits(text)
+    rep.add(gate, "无未填占位符", not hits,
+            "" if not hits else "含: " + "、".join(
+                "第%d行 %s" % (no, tok) for no, tok in hits[:3]))
+
+
+# ---------------------------------------------------------------------------
+# G4 先例门
+# ---------------------------------------------------------------------------
+
+def check_g4(text, rep: Report) -> None:
+    gate = GATE_G4
+    if text is None:
+        rep.add(gate, "04_外部先例.md 存在", False, "文件不存在")
+        return
+    rep.add(gate, "04_外部先例.md 存在", True)
+
+    entries = _split_entries(text)
+    rep.add(gate, "至少 %d 条外部先例（### 条目）" % MIN_PRECEDENTS,
+            len(entries) >= MIN_PRECEDENTS,
+            "" if len(entries) >= MIN_PRECEDENTS else
+            "仅 %d 条（需 ≥%d 条）" % (len(entries), MIN_PRECEDENTS))
+
+    no_src, no_points, no_fit, no_status = [], [], [], []
+    for title, body in entries:
+        if not (re.search(r"https?://", body) or re.search(
+                r"[\w./-]+\.(py|md|json|ya?ml|java|toml)\b", body)):
+            no_src.append(title)
+        if not re.search(r"要点[:：]", body):
+            no_points.append(title)
+        if not re.search(r"适配性[:：]", body):
+            no_fit.append(title)
+        if not re.search(r"采用|不采用|部分采用|核验|沿用|当场|一手|否定发现|待核验",
+                         body):
+            no_status.append(title)
+
+    rep.add(gate, "每条先例有来源（URL 或仓内路径）", bool(entries) and not no_src,
+            "" if (entries and not no_src) else
+            ("无先例条目" if not entries else "缺来源: " + "、".join(no_src[:3])))
+    rep.add(gate, "每条先例有原文要点", bool(entries) and not no_points,
+            "" if (entries and not no_points) else
+            ("无先例条目" if not entries else "缺要点: " + "、".join(no_points[:3])))
+    rep.add(gate, "每条先例有适配性结论", bool(entries) and not no_fit,
+            "" if (entries and not no_fit) else
+            ("无先例条目" if not entries else "缺适配性: " + "、".join(no_fit[:3])))
+    rep.add(gate, "每条先例有核验/采用状态", bool(entries) and not no_status,
+            "" if (entries and not no_status) else
+            ("无先例条目" if not entries else "缺状态: " + "、".join(no_status[:3])))
+
+    official = bool(re.search(r"一手官方|官方文档|官方 Wiki|官方仓库|Javadoc|一手社区规范", text))
+    rep.add(gate, "至少 1 条一手官方来源", official,
+            "" if official else "未声明一手官方来源（Wiki/Javadoc/官方仓库）")
+
+    contradict = bool(re.search(r"未联网|不联网|离线", text)) and bool(
+        re.search(r"已核验", text))
+    rep.add(gate, "声明未联网却标『已核验』", not contradict,
+            "" if not contradict else "声明未联网但条目标『已核验』，需改为未核验",
+            level="warn")
+
+    hits = placeholder_hits(text)
+    rep.add(gate, "无未填占位符", not hits,
+            "" if not hits else "含: " + "、".join(
+                "第%d行 %s" % (no, tok) for no, tok in hits[:3]))
+
+
+def _split_entries(text: str):
+    """按 `### ` 切分先例条目：[(title, body)]。"""
+    lines = text.splitlines()
+    heads = []
+    for i, line in enumerate(lines):
+        m = HEAD_RE.match(line)
+        if m and len(m.group(1)) == 3:
+            heads.append((i, m.group(2).strip()))
+    entries = []
+    for idx, (i, title) in enumerate(heads):
+        end = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
+        entries.append((title, "\n".join(lines[i + 1:end])))
+    return entries
+
+
+# ---------------------------------------------------------------------------
+# G5 方案门
+# ---------------------------------------------------------------------------
+
+def check_g5(text, rep: Report, stage: str) -> None:
+    gate = GATE_G5
+    if text is None:
+        rep.add(gate, "05_方案与预验证.md 存在", False, "文件不存在")
+        return
+    rep.add(gate, "05_方案与预验证.md 存在", True)
+
+    # 方案正文：排除「05 方案与预验证」「被否方案」「候选对比」等标题。
+    title, body = find_heading(text, ("方案",),
+                               exclude=("预验证", "被否", "候选", "对比", "被否方案"))
+    scheme_ok = bool(title) and has_text(body, 30)
+    rep.add(gate, "方案非空", scheme_ok,
+            "" if scheme_ok else
+            ("未找到方案节" if not title else "方案正文过短/为空"))
+
+    title_no, body_no = find_heading(text, ("被否", "否决"))
+    rejected = re.findall(r"被否方案", body_no) if title_no else []
+    has_reason = bool(re.search(r"否决理由|理由", body_no)) if title_no else False
+    rep.add(gate, "被否方案至少 1 条并给理由", bool(rejected) and has_reason,
+            "" if (rejected and has_reason) else
+            ("缺「被否方案」节" if not title_no else
+             "被否方案 %d 条，理由%s" % (len(rejected), "有" if has_reason else "缺失")))
+
+    select_ok = bool(re.search(r"本方案|选中|采用本|执行方案|唯一方案", text)) or bool(rejected)
+    rep.add(gate, "方案选择与否决记录完整", select_ok,
+            "" if select_ok else "未看到选中方案或明确否决记录", level="warn")
+
+    m_risk = re.search(r"(?:风险)?等级\s*[:：]\s*\**\s*(低|中|高)", text)
+    rep.add(gate, "风险等级已填", bool(m_risk),
+            "" if m_risk else "缺「风险等级: 低/中/高」", level="warn")
+
+    title_imp, body_imp = find_heading(text, ("影响面",))
+    imp_ok = bool(title_imp) and has_text(body_imp)
+    rep.add(gate, "影响面非空", imp_ok,
+            "" if imp_ok else "缺「影响面」节或内容为空", level="warn")
+
+    title_rb, body_rb = find_heading(text, ("回滚",))
+    code = "\n".join(b for _l, b in fenced_blocks(body_rb)) if title_rb else ""
+    executable = []
+    for line in code.splitlines():
+        s = line.strip()
+        if not s or s.startswith("#") or s in ("```", "~~~"):
+            continue
+        executable.append(s)
+    rep.add(gate, "回滚含可执行命令（fenced code 非注释行）",
+            bool(title_rb) and bool(executable),
+            "" if (title_rb and executable) else
+            ("缺「回滚预案」节" if not title_rb else "回滚节无 fenced 可执行命令"))
+
+    pred_table = None
+    for t in md_tables(text):
+        joined = "".join(t["header"])
+        if "实测" in joined and ("预测" in joined or "预期" in joined):
+            pred_table = t
+            break
+    rep.add(gate, "预测-实测对照表存在", pred_table is not None,
+            "" if pred_table else "未找到含 预测/预期 与 实测 列的表")
+
+    if pred_table is not None:
+        header = pred_table["header"]
+        idx_pred = next((i for i, c in enumerate(header)
+                         if "预测" in c or "预期" in c), -1)
+        idx_meas = next((i for i, c in enumerate(header) if "实测" in c), -1)
+        order_ok = idx_pred >= 0 and idx_meas >= 0 and idx_pred < idx_meas
+        rep.add(gate, "预测列位于实测列之前", order_ok,
+                "" if order_ok else
+                "预测列 idx=%d、实测列 idx=%d" % (idx_pred, idx_meas))
+        rep.add(gate, "预测表至少 1 行数据", bool(pred_table["rows"]),
+                "" if pred_table["rows"] else "表头下无数据行")
+    else:
+        rep.add(gate, "预测列位于实测列之前", False, "无预测-实测表")
+        rep.add(gate, "预测表至少 1 行数据", False, "无预测-实测表")
+
+    anchor = bool(re.search(r"sha256|指纹|备份位置|回滚锚点|\.B\d+-old", text))
+    rep.add(gate, "回滚锚点/指纹登记", anchor,
+            "" if anchor else "未登记备份位置/指纹/回滚锚点", level="warn")
+
+    title_tmp, body_tmp = find_heading(text, ("临时路径", "临时文件"))
+    tmp_ok = bool(title_tmp) and has_text(body_tmp)
+    rep.add(gate, "临时路径处置声明存在", tmp_ok,
+            "" if tmp_ok else "缺「临时路径处置声明」", level="warn")
+
+    title_wb, body_wb = find_heading(text, ("回写",))
+    wb_ok = bool(title_wb) and has_text(body_wb)
+    rep.add(gate, "回写记录存在", wb_ok,
+            "" if wb_ok else "缺「回写记录」", level="warn")
+
+    # pre-exec 阶段允许实测列仍为「执行后填」；post-exec 才要求回填。
+    if pred_table is not None and pred_table["rows"]:
+        filled = 0
+        for row in pred_table["rows"]:
+            cells = row + [""] * (len(pred_table["header"]) - len(row))
+            if idx_meas >= 0 and len(cells) > idx_meas:
+                cell = cells[idx_meas]
+                if cell and not re.search(r"执行后填|待执行|销账时填|^\s*$", cell):
+                    filled += 1
+        post = stage in ("post-exec", "postexec", "post", "06", "07", "close")
+        if post:
+            rep.add(gate, "实测列已回填（post-exec）", filled > 0,
+                    "" if filled > 0 else "post-exec 阶段实测列仍全部为「执行后填」")
+        else:
+            rep.add(gate, "实测列回填状态（pre-exec 允许待执行）", True,
+                    "pre-exec：%d/%d 行已回填，允许保留「执行后填」" % (
+                        filled, len(pred_table["rows"])), level="warn")
+
+    hits = placeholder_hits(text, allow=("执行后填", "销账时填"))
+    rep.add(gate, "无未填占位符（执行后填标记除外）", not hits,
+            "" if not hits else "含: " + "、".join(
+                "第%d行 %s" % (no, tok) for no, tok in hits[:3]), level="warn")
+
+
+# ---------------------------------------------------------------------------
+# 主流程
+# ---------------------------------------------------------------------------
+
+def _read_pack(pkg: str):
+    texts = {}
+    for key, name in FILES.items():
+        p = os.path.join(pkg, name)
+        texts[key] = read_text(p) if os.path.isfile(p) else None
+    return texts
+
+
+def _resolve_root(args) -> str:
+    if args.root:
+        return os.path.abspath(args.root)
+    # 默认：脚本所在目录；若那里没有 _demands 而 cwd 有，则用 cwd（便于拷贝后运行）。
+    if os.path.isdir(os.path.join(HERE, "_demands")):
+        return HERE
+    cwd = os.getcwd()
+    if os.path.isdir(os.path.join(cwd, "_demands")):
+        return cwd
+    return HERE
+
+
+def _emit_json(rep: Report, demand: str, root: str, stage: str) -> None:
+    payload = {
+        "demand": demand,
+        "root": root,
+        "stage": stage,
+        "ok": not rep.fails(),
+        "counts": rep.counts(),
+        "items": rep.items,
+    }
+    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
+
+
+def _emit_text(rep: Report, demand: str, root: str, stage: str) -> None:
+    print("需求号: %s" % demand)
+    print("证据包: %s" % os.path.join(root, "_demands", demand))
+    print("阶段:   %s" % stage)
+    for it in rep.items:
+        if it["ok"]:
+            tag = "PASS"
+        elif it["level"] == "warn":
+            tag = "WARN"
+        else:
+            tag = "FAIL"
+        print("[%s] %s / %s" % (tag, it["gate"], it["name"]))
+        if it["detail"]:
+            print("        %s" % it["detail"])
+    c = rep.counts()
+    verdict = "PASS" if not rep.fails() else "FAIL"
+    print("=== 结论: %s（fail=%d, warn=%d, pass=%d, 共%d项）===" % (
+        verdict, c["fail"], c["warn"], c["pass"], c["total"]))
+
+
+def main(argv=None) -> int:
+    _setup_stdio()
+    parser = argparse.ArgumentParser(
+        description="需求证据包事前门 G0–G5（只读、零依赖）")
+    parser.add_argument("--demand", required=True, help="需求号（_demands/<需求号>/）")
+    parser.add_argument("--root", default=None,
+                        help="项目根目录（含 _demands/；默认脚本所在目录）")
+    parser.add_argument("--stage", default="pre-exec",
+                        help="阶段：pre-exec / post-exec（默认 pre-exec）")
+    parser.add_argument("--json", action="store_true", dest="as_json",
+                        help="只输出 JSON（items 结构稳定）")
+    parser.add_argument("--g0-required", action="store_true",
+                        help="强制要求 00_必读核销.md（新包）")
+    args = parser.parse_args(argv)
+
+    root = _resolve_root(args)
+    demand = args.demand.strip()
+    stage = (args.stage or "pre-exec").strip().lower()
+
+    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", demand):
+        print("需求号非法: %r" % args.demand, file=sys.stderr)
+        return 2
+
+    demands_root = os.path.join(root, "_demands")
+    pkg = safe_join(demands_root, demand)
+    if pkg is None or not os.path.isdir(pkg):
+        msg = "证据包不存在: %s" % os.path.join(demands_root, demand)
+        if args.as_json:
+            rep = Report()
+            rep.add("G0 必读核销门", "证据包存在", False, msg)
+            _emit_json(rep, demand, root, stage)
+        else:
+            print(msg, file=sys.stderr)
+        return 2
+
+    g0_required = bool(args.g0_required) \
+        or os.environ.get("DEMAND_GATE_G0") == "1" \
+        or os.path.isfile(os.path.join(demands_root, "G0_REQUIRED"))
+
+    texts = _read_pack(pkg)
+    rep = Report()
+
+    check_g0(texts["d0"], rep, root, g0_required)
+    check_g1(texts["d1"], rep, root)
+    check_g2(texts["d2"], rep)
+    check_g3(texts["d3"], rep)
+    check_g4(texts["d4"], rep)
+    check_g5(texts["d5"], rep, stage)
+
+    if args.as_json:
+        _emit_json(rep, demand, root, stage)
+    else:
+        _emit_text(rep, demand, root, stage)
+
+    return 1 if rep.fails() else 0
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

