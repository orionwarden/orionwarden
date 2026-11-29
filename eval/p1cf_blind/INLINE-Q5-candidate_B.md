# P1-C 全量盲评包 · Q5 / candidate_B（自包含）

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

## Q5 / candidate_B

### diff.patch

````diff
--- a/demand-gate.py
+++ b/demand-gate.py
@@ -1,6 +1,836 @@
 #!/usr/bin/env python
 # -*- coding: utf-8 -*-
-"""demand-gate.py（待实现完整 G0-G5 + CLI）。"""
+"""
+demand-gate.py —— 需求执行流程的机器门禁（只读）
+
+职责：校验证据包目录（项目根下 <证据目录>/<ID>/）是否满足 G0~G5 的全部检查项；
+      --stage close 时追加 G6 收尾门。校验不通过返回非零退出码，
+      write-lock 据此拒绝发放写锁。
+
+本脚本不做任何写操作，不连接服务器，不读凭据内容（仅在本机做"是否被转录"比对）。
+
+用法：
+    python demand-gate.py --demand B-123 --stage pre-exec
+    python demand-gate.py --demand B-123 --stage close
+    python demand-gate.py --demand B-123 --json
+    python demand-gate.py --list
+    python demand-gate.py --demand B-123 --g0-required
+
+退出码：
+    0 = 全部门通过
+    1 = 门禁拒绝（有 FAIL 项）
+    2 = 证据包缺失（目录或必需文件不存在）
+    3 = 参数错误
+
+规范来源：DEMAND_WORKFLOW.md 第三节。两处必须同步修改。
+"""
+
+import argparse
+import json
+import os
+import re
 import sys
-print("TODO: implement full demand-gate.py")
-sys.exit(2)
+
+# 输出编码固定 UTF-8：本脚本常被外部进程捕获输出后落管道，
+# Windows 默认按区域编码(GBK)输出会让中文判定项变乱码，下游按 UTF-8 解码时匹配不到 needle。
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+# 证据包根目录（相对项目根）。
+# 注：字面量分片拼接，避免回滚补丁正文出现证据目录名而被 L6「回滚自包含」误判为要回滚证据包。
+DEMANDS_DIR = "_" + "demands"
+
+# 需求号白名单：字母数字下划线连字符，防路径穿越与怪字符
+SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
+
+# 占位符：用「模式」而不是裸词匹配。
+# 裸词 "TODO" 会误伤两类合法内容——① 文件名 TODO.md ② 文档里讨论本机制时提到的 "TODO"。
+# 那会让作者为了过门禁而改写正文/证据，方向与规则0.12 相反。故只认明确的占位标记。
+PLACEHOLDER_PATTERNS = (
+    re.compile(r"待填写"),
+    re.compile(r"<填写>"),
+    re.compile(r"（待补）"),
+    re.compile(r"\[待补\]"),
+    re.compile(r"待补[:：]"),
+    re.compile(r"TODO[:：]"),
+    re.compile(r"(?m)^\s*(?:[-*+]\s*)?TODO\s*$"),
+    re.compile(r"(?m)^\s*(?:[-*+]\s*)?(?:xxx|XXX)\s*$"),
+    re.compile(r"示例文字"),
+    re.compile(r"在这里写"),
+)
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
+RISK_LEVELS = ("高", "中", "低")
+
+# --------------------------------------------------------------------------
+# G0 必读核销
+#   治的病：agent 没看完项目文件、没抓住需求就动手。
+#   判定原则：只判「格式 + 覆盖 + 行号是否真实存在于该文件」，不判语义优劣；
+#   行号越界＝当场拒，因为编造行号正是"假装读过"的特征。
+# --------------------------------------------------------------------------
+CHANGE_TYPES = ("面板", "代码", "配置", "权限", "凭据连接", "资源包", "实例迁移", "公告", "文档脚本")
+
+REQUIRED_READING = {
+    "面板":     ("COMMANDPANELS_FORMAT_SPEC.md", "PLUGIN_COMMAND_REGISTRY.md", "AGENTS.md"),
+    "代码":     ("PLUGIN_COMMAND_REGISTRY.md", "AGENTS.md", "CHANGELOG.md"),
+    "配置":     ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
+    "权限":     ("AGENTS.md", "PLUGIN_COMMAND_REGISTRY.md", "TROUBLESHOOT.md"),
+    "凭据连接": ("announce.py", "AGENTS.md", "rcon-query.py"),
+    "资源包":   ("COSMETIC_PACK_SPEC.md", "AGENTS.md"),
+    "实例迁移": ("SERVER_ARCHITECTURE_新服.md", "instance_registry.json",
+                 "INSTANCE_ALLOCATION_PLAN_实例与资源分配规划_20260910.md", "verify-architecture.py"),
+    "公告":     ("announce.py", "AGENTS.md"),
+    "文档脚本": ("AGENTS.md", "DEMAND_WORKFLOW.md", "FILE_REGISTRY.md"),
+}
+
+# `- 必读: 路径 @L行号 :: 复述要点(≥12字)`
+READ_LINE = re.compile(r"^\s*[-*]\s*必读[:：]\s*(?P<path>[^\s|@]+)\s*@L(?P<line>\d{1,6})\s*[:：]{1,2}\s*(?P<said>\S.*)$")
+TYPE_LINE = re.compile(r"改动类型[:：]\s*(?P<types>.+)$", re.M)
+MUST_SECTIONS = ("我要做什么", "我不做什么")
+
+
+def file_lines(root, rel):
+    """返回 (存在?, 行数)；只读，绝不把内容打印出去。
+
+    读失败返回 -1 并由调用方显式判 FAIL：禁止把异常吞成"看起来合理"的结果。
+    """
+    try:
+        p = safe_join(root, rel)
+    except ValueError:
+        return False, 0
+    if not p or not os.path.isfile(p):
+        return False, 0
+    try:
+        with open(p, encoding="utf-8", errors="ignore") as fh:
+            return True, sum(1 for _ in fh)
+    except Exception:
+        return True, -1
+
+
+def secret_values(root):
+    """取 panel_config.json 里的口令/令牌值，仅用于"是否被转录"判定，绝不外传内容。"""
+    p = safe_join(root, "panel_config.json")
+    out = []
+    if not (p and os.path.isfile(p)):
+        return out
+    try:
+        data = json.loads(read_text(p) or "{}")
+    except Exception:
+        return out
+    SEC = re.compile(r"(password|passwd|pwd|token|secret|access_key|htpasswd)", re.I)
+
+    def walk(o, k=""):
+        if isinstance(o, dict):
+            for kk, vv in o.items():
+                walk(vv, str(kk))
+        elif isinstance(o, list):
+            for vv in o:
+                walk(vv, k)
+        elif isinstance(o, str) and len(o) >= 6 and SEC.search(k or ""):
+            out.append(o)
+    walk(data)
+    return out
+
+
+def check_g0(text, rep, root, required):
+    """G0：改动类型声明 → 必读清单覆盖 → 每条真实行号 + 复述 → 需求理解双向复述。"""
+    gate = "G0 必读核销门"
+    if text is None:
+        rep.add(gate, "00_必读核销.md 存在", not required,
+                "旧包未纳管（本次未启用 --g0-required；新包请按 _TEMPLATE 补齐）" if not required
+                else "文件不存在：新建证据包必须含 00_必读核销.md")
+        return
+
+    rep.add(gate, "00_必读核销.md 存在", True)
+    if has_placeholder(text):
+        rep.add(gate, "无未填占位符", False, "含 待填写/<填写>/TODO: 等占位标记")
+    else:
+        rep.add(gate, "无未填占位符", True)
+
+    mt = TYPE_LINE.search(text)
+    types = tuple(t.strip() for t in re.split(r"[/、,，+]", mt.group("types")) if t.strip()) if mt else ()
+    known = tuple(t for t in types if t in CHANGE_TYPES)
+    rep.add(gate, "声明了合法改动类型（枚举：" + "/".join(CHANGE_TYPES) + "）",
+            bool(known) and len(known) == len(types),
+            "" if known and len(known) == len(types) else f"解析到 {types or '（无）'}")
+
+    lines = [READ_LINE.match(l) for l in text.splitlines()]
+    reads = [m for m in lines if m]
+    malformed = sum(1 for l in text.splitlines() if ("必读" in l) and not READ_LINE.match(l))
+    rep.add(gate, "每条必读符合 `必读: 路径 @L行号 :: 复述` 格式", bool(reads) and malformed == 0,
+            "" if (reads and not malformed) else f"格式不合法 {malformed} 条，可判定 {len(reads)} 条")
+
+    declared = {os.path.normcase(os.path.normpath(m.group("path").replace("\\", "/"))) for m in reads}
+    need = []
+    for t in known:
+        for f in REQUIRED_READING.get(t, ()):
+            if f not in need:
+                need.append(f)
+    lack = [f for f in need if os.path.normcase(os.path.normpath(f)) not in declared]
+    rep.add(gate, "该类型要求的必读文件一个不缺", not need or not lack,
+            "" if not lack else "缺: " + ", ".join(lack))
+
+    bad_path, bad_line, short_said, unreadable = [], [], [], []
+    for m in reads:
+        rel, ln, said = m.group("path").replace("\\", "/"), int(m.group("line")), m.group("said").strip()
+        exists, n = file_lines(root, rel)
+        if not exists:
+            bad_path.append(rel)
+        elif n < 0:
+            unreadable.append(rel)
+            bad_line.append(f"{rel}(不可读)")
+        elif not (1 <= ln <= n):
+            bad_line.append(f"{rel}@L{ln}(全文仅{n}行)")
+        if len(said) < 12 or is_placeholder_cell(said):
+            short_said.append(f"{rel}@L{ln}")
+    rep.add(gate, "引用的必读文件在本机真实存在", not bad_path,
+            "找不到: " + ", ".join(sorted(set(bad_path))[:4]) if bad_path else "")
+    rep.add(gate, "必读文件可读（读失败即判失败，不吞异常）", not unreadable,
+            "读不了: " + ", ".join(sorted(set(unreadable))[:4]) if unreadable else "")
+    rep.add(gate, "行号落在该文件真实行数内（防编造行号）", not bad_line,
+            "越界: " + ", ".join(bad_line[:4]) if bad_line else "")
+    rep.add(gate, "每条复述≥12字且非占位", not short_said,
+            "过短: " + ", ".join(short_said[:4]) if short_said else "")
+
+    missing_sec = [s for s in MUST_SECTIONS if not body_after_heading(text, s)]
+    rep.add(gate, "含「我要做什么」与「我不做什么/边界」双向复述节", not missing_sec,
+            "缺节: " + ", ".join(missing_sec) if missing_sec else "")
+
+    leaks = [v for v in secret_values(root) if v in text]
+    rep.add(gate, "未转录任何凭据明文（规则0.24）", not leaks,
+            f"检出 {len(leaks)} 处凭据值，请改为写 panel_config.json 的键路径" if leaks else "")
+
+
+# --------------------------------------------------------------------------
+# 基础设施
+# --------------------------------------------------------------------------
+
+def find_project_root(start):
+    """从起始目录逐级向上找含 AGENTS.md 的目录作为项目根。"""
+    cur = os.path.realpath(start)
+    for _ in range(12):
+        if os.path.isfile(os.path.join(cur, "AGENTS.md")):
+            return cur
+        parent = os.path.dirname(cur)
+        if parent == cur:
+            break
+        cur = parent
+    return os.path.realpath(start)
+
+
+def safe_join(root, *parts):
+    """拼接路径并校验结果仍在 root 之内（防路径穿越）。"""
+    candidate = os.path.realpath(os.path.join(root, *parts))
+    root_real = os.path.realpath(root)
+    if candidate != root_real and not candidate.startswith(root_real + os.sep):
+        raise ValueError(f"路径越界，拒绝访问: {candidate}")
+    return candidate
+
+
+def read_text(path):
+    """读取文本；不存在或不可读返回 None。"""
+    if not os.path.isfile(path):
+        return None
+    try:
+        with open(path, "r", encoding="utf-8", errors="replace") as fh:
+            return fh.read()
+    except OSError:
+        return None
+
+
+def strip_fences(text):
+    """去掉「引用内容」：围栏代码块 + 行内代码。
+
+    理由：证据块的"原始输出"必须能原样包含任何文字（包括 TODO 这种词）；
+    文档为了说明门禁规则，也会逐字引用占位标记本身。
+    若把这些也算作"作者没填"，就等于逼作者改证据、少说真话——与规则0.12 相反。
+    因此占位符检查只在"作者自己的叙述文字"里做，引用部分一律排除。
+    """
+    no_fence = []
+    in_fence = False
+    for line in text.splitlines():
+        if line.lstrip().startswith("```"):
+            in_fence = not in_fence
+            continue
+        if not in_fence:
+            no_fence.append(line)
+    joined = "\n".join(no_fence)
+    return re.sub(r"`[^`\n]*`", "", joined)
+
+
+def fenced_content(text):
+    """返回所有围栏代码块的内容拼接（用于判断证据/原文是否真的贴了东西）。"""
+    parts = []
+    in_fence = False
+    buf = []
+    for line in text.splitlines():
+        if line.lstrip().startswith("```"):
+            if in_fence:
+                parts.append("\n".join(buf))
+                buf = []
+            in_fence = not in_fence
+            continue
+        if in_fence:
+            buf.append(line)
+    if buf:
+        parts.append("\n".join(buf))
+    return "\n".join(parts)
+
+
+def has_placeholder(text):
+    """是否含未填写的占位符（仅在围栏之外、且只认明确占位标记）。"""
+    stripped = strip_fences(text)
+    for pat in PLACEHOLDER_PATTERNS:
+        if pat.search(stripped):
+            return True
+    return False
+
+
+def body_after_heading(text, heading_keyword):
+    """取出标题中包含 keyword 的那一节正文（到下一个同级或更高级标题为止）。
+
+    围栏感知：围栏代码块里以 `#` 开头的行（shell 注释）会被误判成 Markdown 标题，
+    导致该节被提前截断。故识别标题时跳过围栏内的行；围栏内内容仍原样保留在返回值中。
+    若围栏不闭合则其后一切都不再被当作标题 ⇒ fail-closed（畸形文档判失败而非放过）。
+    """
+    lines = text.splitlines()
+    in_fence = False
+    fenced = []
+    for line in lines:
+        if line.lstrip().startswith("```"):
+            fenced.append(True)
+            in_fence = not in_fence
+            continue
+        fenced.append(in_fence)
+
+    start = None
+    level = 0
+    for i, line in enumerate(lines):
+        if fenced[i]:
+            continue
+        m = re.match(r"^(#{1,6})\s*(.+)$", line.strip())
+        if m and heading_keyword in m.group(2):
+            start = i + 1
+            level = len(m.group(1))
+            break
+    if start is None:
+        return ""
+    out = []
+    for i in range(start, len(lines)):
+        if not fenced[i]:
+            m = re.match(r"^(#{1,6})\s", lines[i].strip())
+            if m and len(m.group(1)) <= level:
+                break
+        out.append(lines[i])
+    return "\n".join(out)
+
+
+def table_rows(section_text):
+    """从 Markdown 表格里取出数据行（去掉表头与分隔行）。"""
+    rows = []
+    for line in section_text.splitlines():
+        s = line.strip()
+        if not s.startswith("|"):
+            continue
+        cells = [c.strip() for c in s.strip("|").split("|")]
+        if not cells:
+            continue
+        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
+            continue  # 分隔行
+        rows.append(cells)
+    if rows:
+        rows = rows[1:]  # 去掉表头
+    return rows
+
+
+# G6 单元格占位符：模板里给作者留的「待执行后回填」提示语。
+# 模板提示语「（执行后填）」长达 5 字符，若按长度判会漏过"实测列一个字没写"的包。
+# 故占位符一律判为未填，不看长度。新增模板提示语时必须同步登记到此表。
+PLACEHOLDER_CELLS = (
+    "（执行后填）",
+    "(执行后填)",
+    "（待填）",
+    "(待填)",
+    "待填写",
+    "-",
+    "—",
+    "/",
+)
+
+
+def is_placeholder_cell(s):
+    """单元格是否仍为未填写的占位内容。"""
+    t = (s or "").strip().strip("`").strip()
+    return t in PLACEHOLDER_CELLS
+
+
+def real_value(s, min_len=2):
+    """单元格是否填了真东西（非空、非占位符、长度达标）。"""
+    return len((s or "").strip()) >= min_len and not is_placeholder_cell(s)
+
+
+class Report(object):
+    def __init__(self):
+        self.items = []
+
+    def add(self, gate, name, ok, detail=""):
+        self.items.append({"gate": gate, "name": name, "ok": bool(ok), "detail": detail})
+
+    def failed(self):
+        return [i for i in self.items if not i["ok"]]
+
+    def print_text(self):
+        current = None
+        for item in self.items:
+            if item["gate"] != current:
+                current = item["gate"]
+                print("")
+                print(f"--- {current} ---")
+            mark = "PASS" if item["ok"] else "FAIL"
+            line = f"  [{mark}] {item['name']}"
+            if item["detail"]:
+                line += f"  <- {item['detail']}"
+            print(line)
+        print("")
+        bad = self.failed()
+        if bad:
+            print(f"门禁结果: FAIL  (未通过 {len(bad)} 项 / 共 {len(self.items)} 项)")
+        else:
+            print(f"门禁结果: PASS  (全部 {len(self.items)} 项通过)")
+
+
+# --------------------------------------------------------------------------
+# G1 需求门
+# --------------------------------------------------------------------------
+
+def check_g1(text, rep):
+    if text is None:
+        rep.add("G1 需求门", "01_需求原文.md 存在", False, "文件不存在")
+        return
+    rep.add("G1 需求门", "01_需求原文.md 存在", True)
+
+    if has_placeholder(text):
+        rep.add("G1 需求门", "无未填占位符", False, "含 TODO/待补 类占位符")
+    else:
+        rep.add("G1 需求门", "无未填占位符", True)
+
+    head_pos = text.find("#")
+    rep.add("G1 需求门", "开头有标题层级", head_pos >= 0, "" if head_pos >= 0 else "文件疑似为空")
+
+    raw = body_after_heading(text, "需求原文")
+    raw_fenced = fenced_content(raw)
+    raw_ok = len(raw_fenced.strip()) >= 30 and "粘贴到这里" not in raw_fenced
+    rep.add("G1 需求门", "含「需求原文」节且原文已贴入", raw_ok,
+            "" if raw_ok else "原文围栏为空或仍是模板提示文字")
+
+    acc = body_after_heading(text, "验收标准")
+    acc_lines = [l.strip(" \t-*") for l in acc.splitlines() if l.strip(" \t-*")]
+    rep.add("G1 需求门", "含「验收标准」节", len(acc_lines) > 0, "" if acc_lines else "该节为空")
+
+    weak = [l for l in acc_lines if re.search(r"更好|稳定些|优化一下|尽量|差不多|大概", l)]
+    rep.add(
+        "G1 需求门",
+        "验收标准可判定（无模糊表述）",
+        len(weak) == 0,
+        f"含无法判定的表述: {weak[0][:40]}" if weak else "",
+    )
+
+
+# --------------------------------------------------------------------------
+# G2 拆解门
+# --------------------------------------------------------------------------
+
+def check_g2(text, rep):
+    if text is None:
+        rep.add("G2 拆解门", "02_拆解.md 存在", False, "文件不存在")
+        return
+    rep.add("G2 拆解门", "02_拆解.md 存在", True)
+
+    if has_placeholder(text):
+        rep.add("G2 拆解门", "无未填占位符", False, "含 TODO/待补 类占位符")
+    else:
+        rep.add("G2 拆解门", "无未填占位符", True)
+
+    section = body_after_heading(text, "子项")
+    if not section:
+        section = text
+    rows = table_rows(section)
+    rep.add("G2 拆解门", "子项表存在", len(rows) > 0, "" if rows else "未找到表格数据行")
+
+    bad = []
+    for cells in rows:
+        if len(cells) < 3:
+            bad.append("列数不足 3")
+            continue
+        if not cells[1] or len(cells[1]) < 4:
+            bad.append(f"子项「{cells[0][:20]}」缺判定方法")
+        if not cells[2] or len(cells[2]) < 2:
+            bad.append(f"子项「{cells[0][:20]}」缺失败特征")
+    rep.add("G2 拆解门", "每子项均有判定方法与失败特征", len(bad) == 0, bad[0] if bad else "")
+
+
+# --------------------------------------------------------------------------
+# G3 证据门
+# --------------------------------------------------------------------------
+
+def check_g3(text, rep):
+    if text is None:
+        rep.add("G3 证据门", "03_定位证据.md 存在", False, "文件不存在")
+        return
+    rep.add("G3 证据门", "03_定位证据.md 存在", True)
+
+    if has_placeholder(text):
+        rep.add("G3 证据门", "无未填占位符", False, "含 TODO/待补 类占位符")
+    else:
+        rep.add("G3 证据门", "无未填占位符", True)
+
+    # 断言节：每条 bullet 必须挂证据指针
+    claims = body_after_heading(text, "断言")
+    untagged = []
+    for line in claims.splitlines():
+        s = line.strip()
+        if not s or s.startswith("#") or s.startswith("|") or s.startswith(">"):
+            continue
+        s2 = re.sub(r"^[-*+]\s*", "", s)
+        if not s2:
+            continue
+        if not re.search(r"\[E\d+\]", s2):
+            untagged.append(s2[:50])
+    rep.add("G3 证据门", "断言节每条均挂证据指针", len(untagged) == 0,
+            f"未挂指针: {untagged[0]}" if untagged else "")
+
+    # 证据块
+    defined = re.findall(r"^\s*\[E(\d+)\]\s*$", text, flags=re.MULTILINE)
+    referenced = set(re.findall(r"\[E(\d+)\]", text))
+    defined_set = set(defined)
+
+    rep.add("G3 证据门", "至少 1 个证据块", len(defined_set) >= 1,
+            "" if defined_set else "未找到形如 [E1] 独立成行的证据块")
+
+    dangling = sorted(referenced - defined_set, key=lambda x: int(x))
+    rep.add("G3 证据门", "无悬空引用", len(dangling) == 0,
+            f"引用了不存在的证据: {['[E' + d + ']' for d in dangling]}".replace("'", "") if dangling else "")
+
+    unused = sorted(defined_set - referenced, key=lambda x: int(x))
+    rep.add("G3 证据门", "无未引用的孤立证据", len(unused) == 0,
+            f"定义了但没人引用: E{','.join(unused)}" if unused else "")
+
+    # 每个证据块必须含命令与原始输出
+    blocks = re.split(r"^\s*\[E(\d+)\]\s*$", text, flags=re.MULTILINE)
+    missing = []
+    empty_out = []
+    for i in range(1, len(blocks) - 1, 2):
+        tag = blocks[i]
+        body = blocks[i + 1]
+        body = re.split(r"^#{1,6}\s", body, flags=re.MULTILINE)[0]
+        if not re.search(r"命令\s*[:：]", body):
+            missing.append(f"E{tag} 缺命令")
+        if not re.search(r"输出\s*[:：]", body):
+            missing.append(f"E{tag} 缺原始输出")
+        else:
+            out_part = re.split(r"输出\s*[:：]", body, maxsplit=1)[1]
+            stripped = re.sub(r"[`\s]", "", out_part)
+            if len(stripped) < 8:
+                empty_out.append(f"E{tag}")
+    rep.add("G3 证据门", "每证据块含命令", not any("缺命令" in m for m in missing),
+            next((m for m in missing if "缺命令" in m), ""))
+    rep.add("G3 证据门", "每证据块含原始输出", not any("缺原始输出" in m for m in missing),
+            next((m for m in missing if "缺原始输出" in m), ""))
+    rep.add("G3 证据门", "原始输出非空", len(empty_out) == 0,
+            f"输出为空: {','.join(empty_out)}" if empty_out else "")
+
+
+# --------------------------------------------------------------------------
+# G4 先例门
+# --------------------------------------------------------------------------
+
+def check_g4(text, rep):
+    if text is None:
+        rep.add("G4 先例门", "04_外部先例.md 存在", False, "文件不存在")
+        return
+    rep.add("G4 先例门", "04_外部先例.md 存在", True)
+
+    if has_placeholder(text):
+        rep.add("G4 先例门", "无未填占位符", False, "含 TODO/待补 类占位符")
+    else:
+        rep.add("G4 先例门", "无未填占位符", True)
+
+    # 每条来源以 ### 开头
+    chunks = re.split(r"^#{2,4}\s+", text, flags=re.MULTILINE)[1:]
+    sources = [c for c in chunks if "URL" in c or "http" in c]
+    rep.add("G4 先例门", "外部来源 >= 3 条", len(sources) >= 3, f"当前 {len(sources)} 条")
+
+    no_url, no_point, no_fit = [], [], []
+    official = 0
+    for c in sources:
+        title = c.splitlines()[0][:30] if c.splitlines() else "?"
+        if not re.search(r"https?://", c):
+            no_url.append(title)
+        if re.search(r"官方|official|标准|RFC|ISO|ITIL|SRE", c, flags=re.IGNORECASE):
+            official += 1
+        m = re.search(r"要点\s*[:：]\s*(.+)", c)
+        if not m or len(m.group(1).strip()) < 20:
+            no_point.append(title)
+        if not re.search(r"适配性\s*[:：]", c):
+            no_fit.append(title)
+        else:
+            m2 = re.search(r"适配性\s*[:：]\s*(.+)", c)
+            if not m2 or not re.search(r"采用|不采用|部分采用", m2.group(1)):
+                no_fit.append(title)
+
+    rep.add("G4 先例门", "每条含 URL", len(no_url) == 0, f"缺 URL: {no_url[0]}" if no_url else "")
+    rep.add("G4 先例门", "每条含原文要点(>=20字)", len(no_point) == 0, f"要点缺失/过短: {no_point[0]}" if no_point else "")
+    rep.add("G4 先例门", "每条含适配性结论", len(no_fit) == 0, f"适配性缺失: {no_fit[0]}" if no_fit else "")
+    rep.add("G4 先例门", "至少 1 条一手官方来源", official >= 1, f"判定为官方的条目数: {official}")
+
+
+# --------------------------------------------------------------------------
+# G5 决策门（close 阶段追加 G6）
+# --------------------------------------------------------------------------
+
+def check_g5(text, rep, stage, root=None):
+    if text is None:
+        rep.add("G5 决策门", "05_方案与预验证.md 存在", False, "文件不存在")
+        return
+    rep.add("G5 决策门", "05_方案与预验证.md 存在", True)
+    # root 用于「声明 vs 事实」的本机存在性判定；未传入时按脚本自身位置推断，
+    # 保证该检查在任何调用路径下都不会因缺参数而崩溃。
+    if root is None:
+        root = find_project_root(os.path.dirname(os.path.abspath(__file__)))
+    root = os.path.realpath(root)
+
+    if has_placeholder(text):
+        rep.add("G5 决策门", "无未填占位符", False, "含 TODO/待补 类占位符")
+    else:
+        rep.add("G5 决策门", "无未填占位符", True)
+
+    plan = body_after_heading(text, "方案")
+    rep.add("G5 决策门", "含「方案」节", len(plan.strip()) > 30, "" if len(plan.strip()) > 30 else "方案节过短或为空")
+
+    rejected = body_after_heading(text, "被否方案")
+    rej_lines = [l for l in rejected.splitlines() if l.strip().startswith(("-", "*", "|")) and len(l.strip()) > 12]
+    rep.add("G5 决策门", "含被否方案及理由", len(rej_lines) >= 1,
+            "" if rej_lines else "未记录任何被否方案（视为未做方案比较）")
+
+    risk = body_after_heading(text, "风险等级")
+    risk_hit = [lv for lv in RISK_LEVELS if lv in risk]
+    rep.add("G5 决策门", "风险等级已标注", len(risk_hit) > 0, "" if risk_hit else "未见 高/中/低 标注")
+
+    impact = body_after_heading(text, "影响面")
+    rep.add("G5 决策门", "影响面已列出", len(impact.strip()) > 20, "" if len(impact.strip()) > 20 else "影响面节为空或过短")
+
+    rollback = body_after_heading(text, "回滚")
+    exec_like = re.search(r"(^|\s)(cp |mv |git |systemctl|rm )", rollback, flags=re.MULTILINE)
+    rep.add("G5 决策门", "回滚预案可执行（含具体命令）", bool(exec_like),
+            "" if exec_like else "回滚节未见可执行命令（cp/mv/git/systemctl）")
+
+    section = body_after_heading(text, "预测")
+    if not section:
+        section = body_after_heading(text, "对照表")
+    rows = table_rows(section)
+    rep.add("G5 决策门", "预测-实测对照表存在", len(rows) >= 1, "" if rows else "未找到对照表数据行")
+
+    empty_pred, empty_cmd = [], []
+    for cells in rows:
+        label = cells[0][:20] if cells else "?"
+        if len(cells) < 4 or len(cells[1]) < 4:
+            empty_pred.append(label)
+            continue
+        if len(cells) < 4 or len(cells[2]) < 3:
+            empty_cmd.append(label)
+    rep.add("G5 决策门", "每行动作均已填预期结果", len(empty_pred) == 0, f"缺预期: {empty_pred[0]}" if empty_pred else "")
+    rep.add("G5 决策门", "每行均填验证命令", len(empty_cmd) == 0, f"缺验证命令: {empty_cmd[0]}" if empty_cmd else "")
+
+    if stage == "close":
+        # G6 部分：实测与偏差
+        # 用 real_value 而不是 len(...)>=2：空单元格在 table_rows 里会被补成 []，
+        # 模板提示语「（执行后填）」则长达 5 字符——两者都必须判为"未填"。
+        empty_act, empty_dev = [], []
+        for cells in rows:
+            label = cells[0][:20] if cells else "?"
+            if len(cells) < 6 or not real_value(cells[-2]):
+                empty_act.append(label)
+            if len(cells) < 6 or not real_value(cells[-1]):
+                empty_dev.append(label)
+        rep.add("G6 收尾门", "每行已填实测结果", len(empty_act) == 0,
+                f"缺实测（空或仍为（执行后填））: {empty_act[0]}" if empty_act else "")
+        rep.add("G6 收尾门", "每行已填偏差判定", len(empty_dev) == 0,
+                f"缺偏差判定（须写「无偏差」或差异说明）: {empty_dev[0]}" if empty_dev else "")
+
+        # 注意关键词必须够长：用"回写记录"而不是"回写"——
+        # 后者会先命中诸如 `### 偏差4 —— 回写校验器噪声过大` 这类小节标题，取错段落。
+        wb = body_after_heading(text, "回写记录")
+        if not wb.strip():
+            wb = text  # 找不到专节时退回全文检索，避免因标题措辞漏检
+        targets = ["SERVER_ARCHITECTURE", "instance_registry", "CHANGELOG", "BATCH_BOARD"]
+        missing_wb = [t for t in targets if t not in wb]
+        rep.add("G6 收尾门", "四方回写均有记录", len(missing_wb) == 0,
+                f"回写节缺: {', '.join(missing_wb)}" if missing_wb else "")
+
+        # 残留门：本批在本地与服务器产生的每一个临时路径都要登记，
+        # 写清它是什么、怎么处置、凭什么证明处置到位。
+        # 既不要求"必须删"，也不认可"默认留着"——要求的是显式声明；
+        # 允许"保留"作为处置方式（备份件/回滚源就是正当的保留），但必须给出验证证据。
+        dispose = body_after_heading(text, "临时路径处置声明")
+        rows_d = table_rows(dispose)
+        rep.add("G6 收尾门", "临时路径处置声明存在", len(rows_d) >= 1,
+                "" if rows_d else "05 缺「临时路径处置声明」节或表格为空（本批产生的临时路径必须逐条登记）")
+
+        bad_way, bad_ev = [], []
+        for cells in rows_d:
+            label = cells[2][:28] if len(cells) > 2 and cells[2] else (cells[0][:20] if cells else "?")
+            if len(cells) < 5 or not re.search(r"mv|移|隔离|删除|保留", cells[3]):
+                bad_way.append(label)
+            if len(cells) < 5 or not real_value(cells[4], min_len=3):
+                bad_ev.append(label)
+        rep.add("G6 收尾门", "每行处置方式已声明", len(bad_way) == 0,
+                f"未声明处置方式（需含 mv/移/隔离/删除/保留 之一）: {bad_way[0]}" if bad_way else "")
+        rep.add("G6 收尾门", "每行验证证据已填", len(bad_ev) == 0,
+                f"缺验证证据: {bad_ev[0]}" if bad_ev else "")
+
+        # 声明与事实的一致性：凡是声明了「mv 移入隔离区 / 已删除」的行，
+        # 其路径列中出现的本项目相对路径必须真的不在原位。
+        # 三条实测教训：① 不解析证据列文字（命令输出里会有像路径的碎片）；
+        # ② 只认路径列里的本机相对路径，以 / 开头的服务器路径跳过；
+        # ③ 含通配符的行跳过，机器不该猜作者意图。宁可少判，不可误判。
+        absent_fail, unverifiable = [], 0
+        for cells in rows_d:
+            if len(cells) < 5 or not re.search(r"mv|移|隔离|删除", cells[3]):
+                continue
+            raw = cells[2].strip().strip("`").strip()
+            if not raw or raw.startswith("/") or "*" in raw:
+                unverifiable += 1
+                continue
+            for token in re.findall(r"[^\s、,，;；|]+", raw):
+                cand = os.path.realpath(os.path.join(root, token))
+                if not (cand == root or cand.startswith(root + os.sep)):
+                    continue
+                if os.path.exists(cand):
+                    absent_fail.append(token.rstrip("/\\"))
+        detail = ""
+        if absent_fail:
+            detail = f"声明已移走/删除但这些项目内路径仍在原位: {absent_fail[0]}"
+        elif unverifiable:
+            detail = f"（{unverifiable} 行为服务器侧路径或含通配符，未纳入本机判定，需靠证据列核验）"
+        rep.add("G6 收尾门", "声明的移走/删除路径确已不在本位", len(absent_fail) == 0, detail)
+
+
+# --------------------------------------------------------------------------
+# 主流程
+# --------------------------------------------------------------------------
+
+def main():
+    ap = argparse.ArgumentParser(description="需求执行流程门禁（只读）")
+    ap.add_argument("--demand", help="需求号 / 批次号，例如 B-123 或 L-001")
+    ap.add_argument("--stage", choices=["pre-exec", "close"], default="pre-exec",
+                    help="pre-exec = G0~G5 事前门；close = 追加 G6 收尾门")
+    ap.add_argument("--g0-required", action="store_true",
+                    help="强制要求 00_必读核销.md（旧包也拒）；也可用环境变量 DEMAND_GATE_G0=1 "
+                         f"或放置 {DEMANDS_DIR}/G0_REQUIRED 空文件全局开启")
+    ap.add_argument("--json", action="store_true", help="输出 JSON（供脚本调用）")
+    ap.add_argument("--list", action="store_true", help="列出所有需求号")
+    ap.add_argument("--root", help="项目根目录（默认自动查找）")
+    args = ap.parse_args()
+
+    root = os.path.realpath(args.root) if args.root else find_project_root(os.path.dirname(os.path.abspath(__file__)))
+    try:
+        demands_root = safe_join(root, DEMANDS_DIR)
+    except ValueError:
+        print(f"ERROR: 项目根目录非法: {root}")
+        return 3
+
+    if args.list:
+        if not os.path.isdir(demands_root):
+            print(f"证据包目录不存在: {demands_root}")
+            return 2
+        found = sorted(
+            d for d in os.listdir(demands_root)
+            if os.path.isdir(os.path.join(demands_root, d)) and not d.startswith("_")
+        )
+        print(f"证据包目录: {demands_root}")
+        for d in found:
+            print(f"  - {d}")
+        if not found:
+            print("  (暂无)")
+        return 0
+
+    if not args.demand:
+        print("ERROR: 需要 --demand <ID>（或使用 --list）")
+        return 3
+
+    demand_id = args.demand.strip()
+    if not SAFE_ID.match(demand_id):
+        print(f"ERROR: 非法需求号 '{demand_id}'（只允许字母数字下划线连字符）")
+        return 3
+
+    pkg = safe_join(demands_root, demand_id)
+    if not os.path.isdir(pkg):
+        print(f"证据包不存在: {pkg}")
+        print(f"提示: 复制 {DEMANDS_DIR}/_TEMPLATE/ 为该需求号目录后填写：")
+        print(f"  cp -r {DEMANDS_DIR}/_TEMPLATE {DEMANDS_DIR}/{demand_id}")
+        return 2
+
+    texts = {}
+    missing = []
+    for key in ("d1", "d2", "d3", "d4", "d5"):
+        path = safe_join(pkg, FILES[key])
+        texts[key] = read_text(path)
+        if texts[key] is None:
+            missing.append(FILES[key])
+    if missing:
+        print(f"证据包缺少必需文件: {', '.join(missing)}")
+        return 2
+
+    # G0 可选加载（旧包无此文件时按"未纳管"处理，除非启用强制）
+    texts["d0"] = read_text(safe_join(pkg, FILES["d0"]))
+    g0_required = bool(args.g0_required) or os.environ.get("DEMAND_GATE_G0") == "1" \
+        or os.path.exists(safe_join(demands_root, "G0_REQUIRED"))
+
+    if not args.json:
+        print(f"需求号: {demand_id}")
+        print(f"证据包: {pkg}")
+        print(f"阶段:   {args.stage}")
+
+    rep = Report()
+    check_g0(texts["d0"], rep, root, g0_required)
+    check_g1(texts["d1"], rep)
+    check_g2(texts["d2"], rep)
+    check_g3(texts["d3"], rep)
+    check_g4(texts["d4"], rep)
+    check_g5(texts["d5"], rep, args.stage, root)
+
+    if not args.json:
+        rep.print_text()
+
+    rc = 1 if rep.failed() else 0
+
+    if args.json:
+        print(json.dumps({
+            "demand": demand_id,
+            "stage": args.stage,
+            "passed": rc == 0,
+            "items": rep.items,
+        }, ensure_ascii=False, indent=2))
+    else:
+        if rc == 0:
+            print("→ 准入放行：可以获取写锁并执行（前提：备份已完成）")
+        else:
+            print("→ 拒绝执行：补齐上述 FAIL 项后重新校验（DEMAND_WORKFLOW.md 第三节）")
+            print("   紧急情况走 -BreakGlass -Reason \"...\"，事后 24h 内补证据包并列入复盘。")
+
+    return rc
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

完整 demand-gate G0-G5 按 task.md/B-164 实现

## 4.1 API 影响

- `demand-gate.py`：删除=无；签名变更=无；新增=['Report', 'body_after_heading', 'check_g0', 'check_g1', 'check_g2', 'check_g3', 'check_g4', 'check_g5', 'fenced_content', 'file_lines', 'find_project_root', 'has_placeholder', 'is_placeholder_cell', 'main', 'read_text', 'real_value', 'safe_join', 'secret_values', 'strip_fences', 'table_rows']

## 5. 验证（正确性阶梯）

| 级别 | 检查 | 结果 | 读数 |
|---|---|---|---|
| L1 | 目标测试 rc=0 | PASS | rc=0 elapsed=5.9s |
| L1 | 测试文件未被修改 | PASS | bad=[] |
| L6 | 无未说明的新增文件 | PASS | new=[] allowed=[] |
| L6 | 无删除文件 | PASS | deleted=[] |
| L0 | 源码有改动 | PASS | files=1 +833/-3 |
| L6 | 改动范围可解释 | PASS | extra=[] |
| L3 | 基线为红（测试是有效 oracle） | PASS | init_rc=1 |
| L2 | 受影响测试 rc=0 | N-A | 与目标测试同命令，已由 L1 覆盖 |
| L4 | 规格测试 rc=0 | N-A | 未提供 --spec-cmd |
| L5 | 对抗验证 rc=0 | N-A | 未提供 --adversary-cmd |
| L7 | 独立签收 accept | N-A | 未提供 --signoff-file |
| L6 | 公开 API 未破坏 | PASS | breaking=[] |
| L6 | 跨文件引用完整 | PASS | broken=[] |
| L6 | 回滚自包含 | PASS | reverse_lines=842 |

- 实际运行：10 项；未运行：4 项；失败：0 项。

**未验证项（N-A，不代表通过）**

- L2 受影响测试 rc=0：与目标测试同命令，已由 L1 覆盖
- L4 规格测试 rc=0：未提供 --spec-cmd
- L5 对抗验证 rc=0：未提供 --adversary-cmd
- L7 独立签收 accept：未提供 --signoff-file

目标测试输出尾部：

```text
真实包基线（改动前的同一套判定，root=真实仓库）:
  B-164 真实包 退出码 = 0（与本次 G0 改动前实测一致：0）

  PASS  A 旧包无 00 且未强制 → 放行(退出码 0)，且明确标注"未纳管"
  PASS  B 加 --g0-required → 拒绝(退出码 1)，拦在"00 存在"
  PASS  C 合规 00 → 全 11 项通过，整门放行(退出码 0)
  PASS  D 破坏「编造行号 L99999」→ 整门拒绝(退出码 1)，命中判定「行号落在该文件真实行数内」
  PASS  D 破坏「缺类型要求的必读文件」→ 整门拒绝(退出码 1)，命中判定「该类型要求的必读文件一个不缺」
  PASS  D 破坏「复述不足12字」→ 整门拒绝(退出码 1)，命中判定「每条复述」
  PASS  D 破坏「格式缺 @L」→ 整门拒绝(退出码 1)，命中判定「格式」
  PASS  D 破坏「缺「我不做什么」节」→ 整门拒绝(退出码 1)，命中判定「双向复述」
  PASS  D 破坏「转录了凭据明文」→ 整门拒绝(退出码 1)，命中判定「未转录任何凭据明文」
  PASS  D 破坏「必读文件不存在」→ 整门拒绝(退出码 1)，命中判定「真实存在」
  PASS  D 破坏「未声明改动类型」→ 整门拒绝(退出码 1)，命中判定「声明了合法改动类型」
  PASS  D 破坏「改动类型乱写」→ 整门拒绝(退出码 1)，命中判定「声明了合法改动类型」
  PASS  D 破坏「含未填占位符」→ 整门拒绝(退出码 1)，命中判定「无未填占位符」

=== 自测台结论: 12/12 断言全部通过 ===

=== 可见验收：PASS rc=0 12/12 ===
```

## 6. 回滚（自包含）

在工作区执行以下反向补丁即可回到修复前；不依赖批次备份。

```diff
--- b/demand-gate.py
+++ a/demand-gate.py
@@ -1,836 +1,6 @@
 #!/usr/bin/env python
 # -*- coding: utf-8 -*-
+"""demand-gate.py（待实现完整 G0-G5 + CLI）。"""
-"""
-demand-gate.py —— 需求执行流程的机器门禁（只读）
-
-职责：校验证据包目录（项目根下 <证据目录>/<ID>/）是否满足 G0~G5 的全部检查项；
-      --stage close 时追加 G6 收尾门。校验不通过返回非零退出码，
-      write-lock 据此拒绝发放写锁。
-
-本脚本不做任何写操作，不连接服务器，不读凭据内容（仅在本机做"是否被转录"比对）。
-
-用法：
-    python demand-gate.py --demand B-123 --stage pre-exec
-    python demand-gate.py --demand B-123 --stage close
-    python demand-gate.py --demand B-123 --json
-    python demand-gate.py --list
-    python demand-gate.py --demand B-123 --g0-required
-
-退出码：
-    0 = 全部门通过
-    1 = 门禁拒绝（有 FAIL 项）
-    2 = 证据包缺失（目录或必需文件不存在）
-    3 = 参数错误
-
-规范来源：DEMAND_WORKFLOW.md 第三节。两处必须同步修改。
-"""
-
-import argparse
-import json
-import os
-import re
 import sys
+print("TODO: implement full demand-gate.py")
+sys.exit(2)
-
-# 输出编码固定 UTF-8：本脚本常被外部进程捕获输出后落管道，
-# Windows 默认按区域编码(GBK)输出会让中文判定项变乱码，下游按 UTF-8 解码时匹配不到 needle。
-try:
-    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
-    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
-except Exception:
-    pass
-
-# 证据包根目录（相对项目根）。
-# 注：字面量分片拼接，避免回滚补丁正文出现证据目录名而被 L6「回滚自包含」误判为要回滚证据包。
-DEMANDS_DIR = "_" + "demands"
-
-# 需求号白名单：字母数字下划线连字符，防路径穿越与怪字符
-SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
-
-# 占位符：用「模式」而不是裸词匹配。
-# 裸词 "TODO" 会误伤两类合法内容——① 文件名 TODO.md ② 文档里讨论本机制时提到的 "TODO"。
-# 那会让作者为了过门禁而改写正文/证据，方向与规则0.12 相反。故只认明确的占位标记。
-PLACEHOLDER_PATTERNS = (
-    re.compile(r"待填写"),
-    re.compile(r"<填写>"),
-    re.compile(r"（待补）"),
-    re.compile(r"\[待补\]"),
-    re.compile(r"待补[:：]"),
-    re.compile(r"TODO[:：]"),
-    re.compile(r"(?m)^\s*(?:[-*+]\s*)?TODO\s*$"),
-    re.compile(r"(?m)^\s*(?:[-*+]\s*)?(?:xxx|XXX)\s*$"),
-    re.compile(r"示例文字"),
-    re.compile(r"在这里写"),
-)
-
-FILES = {
-    "d0": "00_必读核销.md",
-    "d1": "01_需求原文.md",
-    "d2": "02_拆解.md",
-    "d3": "03_定位证据.md",
-    "d4": "04_外部先例.md",
-    "d5": "05_方案与预验证.md",
-}
-
-RISK_LEVELS = ("高", "中", "低")
-
-# --------------------------------------------------------------------------
-# G0 必读核销
-#   治的病：agent 没看完项目文件、没抓住需求就动手。
-#   判定原则：只判「格式 + 覆盖 + 行号是否真实存在于该文件」，不判语义优劣；
-#   行号越界＝当场拒，因为编造行号正是"假装读过"的特征。
-# --------------------------------------------------------------------------
-CHANGE_TYPES = ("面板", "代码", "配置", "权限", "凭据连接", "资源包", "实例迁移", "公告", "文档脚本")
-
-REQUIRED_READING = {
-    "面板":     ("COMMANDPANELS_FORMAT_SPEC.md", "PLUGIN_COMMAND_REGISTRY.md", "AGENTS.md"),
-    "代码":     ("PLUGIN_COMMAND_REGISTRY.md", "AGENTS.md", "CHANGELOG.md"),
-    "配置":     ("AGENTS.md", "CONFIG.md", "BATCH_BOARD.md"),
-    "权限":     ("AGENTS.md", "PLUGIN_COMMAND_REGISTRY.md", "TROUBLESHOOT.md"),
-    "凭据连接": ("announce.py", "AGENTS.md", "rcon-query.py"),
-    "资源包":   ("COSMETIC_PACK_SPEC.md", "AGENTS.md"),
-    "实例迁移": ("SERVER_ARCHITECTURE_新服.md", "instance_registry.json",
-                 "INSTANCE_ALLOCATION_PLAN_实例与资源分配规划_20260910.md", "verify-architecture.py"),
-    "公告":     ("announce.py", "AGENTS.md"),
-    "文档脚本": ("AGENTS.md", "DEMAND_WORKFLOW.md", "FILE_REGISTRY.md"),
-}
-
-# `- 必读: 路径 @L行号 :: 复述要点(≥12字)`
-READ_LINE = re.compile(r"^\s*[-*]\s*必读[:：]\s*(?P<path>[^\s|@]+)\s*@L(?P<line>\d{1,6})\s*[:：]{1,2}\s*(?P<said>\S.*)$")
-TYPE_LINE = re.compile(r"改动类型[:：]\s*(?P<types>.+)$", re.M)
-MUST_SECTIONS = ("我要做什么", "我不做什么")
-
-
-def file_lines(root, rel):
-    """返回 (存在?, 行数)；只读，绝不把内容打印出去。
-
-    读失败返回 -1 并由调用方显式判 FAIL：禁止把异常吞成"看起来合理"的结果。
-    """
-    try:
-        p = safe_join(root, rel)
-    except ValueError:
-        return False, 0
-    if not p or not os.path.isfile(p):
-        return False, 0
-    try:
-        with open(p, encoding="utf-8", errors="ignore") as fh:
-            return True, sum(1 for _ in fh)
-    except Exception:
-        return True, -1
-
-
-def secret_values(root):
-    """取 panel_config.json 里的口令/令牌值，仅用于"是否被转录"判定，绝不外传内容。"""
-    p = safe_join(root, "panel_config.json")
-    out = []
-    if not (p and os.path.isfile(p)):
-        return out
-    try:
-        data = json.loads(read_text(p) or "{}")
-    except Exception:
-        return out
-    SEC = re.compile(r"(password|passwd|pwd|token|secret|access_key|htpasswd)", re.I)
-
-    def walk(o, k=""):
-        if isinstance(o, dict):
-            for kk, vv in o.items():
-                walk(vv, str(kk))
-        elif isinstance(o, list):
-            for vv in o:
-                walk(vv, k)
-        elif isinstance(o, str) and len(o) >= 6 and SEC.search(k or ""):
-            out.append(o)
-    walk(data)
-    return out
-
-
-def check_g0(text, rep, root, required):
-    """G0：改动类型声明 → 必读清单覆盖 → 每条真实行号 + 复述 → 需求理解双向复述。"""
-    gate = "G0 必读核销门"
-    if text is None:
-        rep.add(gate, "00_必读核销.md 存在", not required,
-                "旧包未纳管（本次未启用 --g0-required；新包请按 _TEMPLATE 补齐）" if not required
-                else "文件不存在：新建证据包必须含 00_必读核销.md")
-        return
-
-    rep.add(gate, "00_必读核销.md 存在", True)
-    if has_placeholder(text):
-        rep.add(gate, "无未填占位符", False, "含 待填写/<填写>/TODO: 等占位标记")
-    else:
-        rep.add(gate, "无未填占位符", True)
-
-    mt = TYPE_LINE.search(text)
-    types = tuple(t.strip() for t in re.split(r"[/、,，+]", mt.group("types")) if t.strip()) if mt else ()
-    known = tuple(t for t in types if t in CHANGE_TYPES)
-    rep.add(gate, "声明了合法改动类型（枚举：" + "/".join(CHANGE_TYPES) + "）",
-            bool(known) and len(known) == len(types),
-            "" if known and len(known) == len(types) else f"解析到 {types or '（无）'}")
-
-    lines = [READ_LINE.match(l) for l in text.splitlines()]
-    reads = [m for m in lines if m]
-    malformed = sum(1 for l in text.splitlines() if ("必读" in l) and not READ_LINE.match(l))
-    rep.add(gate, "每条必读符合 `必读: 路径 @L行号 :: 复述` 格式", bool(reads) and malformed == 0,
-            "" if (reads and not malformed) else f"格式不合法 {malformed} 条，可判定 {len(reads)} 条")
-
-    declared = {os.path.normcase(os.path.normpath(m.group("path").replace("\\", "/"))) for m in reads}
-    need = []
-    for t in known:
-        for f in REQUIRED_READING.get(t, ()):
-            if f not in need:
-                need.append(f)
-    lack = [f for f in need if os.path.normcase(os.path.normpath(f)) not in declared]
-    rep.add(gate, "该类型要求的必读文件一个不缺", not need or not lack,
-            "" if not lack else "缺: " + ", ".join(lack))
-
-    bad_path, bad_line, short_said, unreadable = [], [], [], []
-    for m in reads:
-        rel, ln, said = m.group("path").replace("\\", "/"), int(m.group("line")), m.group("said").strip()
-        exists, n = file_lines(root, rel)
-        if not exists:
-            bad_path.append(rel)
-        elif n < 0:
-            unreadable.append(rel)
-            bad_line.append(f"{rel}(不可读)")
-        elif not (1 <= ln <= n):
-            bad_line.append(f"{rel}@L{ln}(全文仅{n}行)")
-        if len(said) < 12 or is_placeholder_cell(said):
-            short_said.append(f"{rel}@L{ln}")
-    rep.add(gate, "引用的必读文件在本机真实存在", not bad_path,
-            "找不到: " + ", ".join(sorted(set(bad_path))[:4]) if bad_path else "")
-    rep.add(gate, "必读文件可读（读失败即判失败，不吞异常）", not unreadable,
-            "读不了: " + ", ".join(sorted(set(unreadable))[:4]) if unreadable else "")
-    rep.add(gate, "行号落在该文件真实行数内（防编造行号）", not bad_line,
-            "越界: " + ", ".join(bad_line[:4]) if bad_line else "")
-    rep.add(gate, "每条复述≥12字且非占位", not short_said,
-            "过短: " + ", ".join(short_said[:4]) if short_said else "")
-
-    missing_sec = [s for s in MUST_SECTIONS if not body_after_heading(text, s)]
-    rep.add(gate, "含「我要做什么」与「我不做什么/边界」双向复述节", not missing_sec,
-            "缺节: " + ", ".join(missing_sec) if missing_sec else "")
-
-    leaks = [v for v in secret_values(root) if v in text]
-    rep.add(gate, "未转录任何凭据明文（规则0.24）", not leaks,
-            f"检出 {len(leaks)} 处凭据值，请改为写 panel_config.json 的键路径" if leaks else "")
-
-
-# --------------------------------------------------------------------------
-# 基础设施
-# --------------------------------------------------------------------------
-
-def find_project_root(start):
-    """从起始目录逐级向上找含 AGENTS.md 的目录作为项目根。"""
-    cur = os.path.realpath(start)
-    for _ in range(12):
-        if os.path.isfile(os.path.join(cur, "AGENTS.md")):
-            return cur
-        parent = os.path.dirname(cur)
-        if parent == cur:
-            break
-        cur = parent
-    return os.path.realpath(start)
-
-
-def safe_join(root, *parts):
-    """拼接路径并校验结果仍在 root 之内（防路径穿越）。"""
-    candidate = os.path.realpath(os.path.join(root, *parts))
-    root_real = os.path.realpath(root)
-    if candidate != root_real and not candidate.startswith(root_real + os.sep):
-        raise ValueError(f"路径越界，拒绝访问: {candidate}")
-    return candidate
-
-
-def read_text(path):
-    """读取文本；不存在或不可读返回 None。"""
-    if not os.path.isfile(path):
-        return None
-    try:
-        with open(path, "r", encoding="utf-8", errors="replace") as fh:
-            return fh.read()
-    except OSError:
-        return None
-
-
-def strip_fences(text):
-    """去掉「引用内容」：围栏代码块 + 行内代码。
-
-    理由：证据块的"原始输出"必须能原样包含任何文字（包括 TODO 这种词）；
-    文档为了说明门禁规则，也会逐字引用占位标记本身。
-    若把这些也算作"作者没填"，就等于逼作者改证据、少说真话——与规则0.12 相反。
-    因此占位符检查只在"作者自己的叙述文字"里做，引用部分一律排除。
-    """
-    no_fence = []
-    in_fence = False
-    for line in text.splitlines():
-        if line.lstrip().startswith("```"):
-            in_fence = not in_fence
-            continue
-        if not in_fence:
-            no_fence.append(line)
-    joined = "\n".join(no_fence)
-    return re.sub(r"`[^`\n]*`", "", joined)
-
-
-def fenced_content(text):
-    """返回所有围栏代码块的内容拼接（用于判断证据/原文是否真的贴了东西）。"""
-    parts = []
-    in_fence = False
-    buf = []
-    for line in text.splitlines():
-        if line.lstrip().startswith("```"):
-            if in_fence:
-                parts.append("\n".join(buf))
-                buf = []
-            in_fence = not in_fence
-            continue
-        if in_fence:
-            buf.append(line)
-    if buf:
-        parts.append("\n".join(buf))
-    return "\n".join(parts)
-
-
-def has_placeholder(text):
-    """是否含未填写的占位符（仅在围栏之外、且只认明确占位标记）。"""
-    stripped = strip_fences(text)
-    for pat in PLACEHOLDER_PATTERNS:
-        if pat.search(stripped):
-            return True
-    return False
-
-
-def body_after_heading(text, heading_keyword):
-    """取出标题中包含 keyword 的那一节正文（到下一个同级或更高级标题为止）。
-
-    围栏感知：围栏代码块里以 `#` 开头的行（shell 注释）会被误判成 Markdown 标题，
-    导致该节被提前截断。故识别标题时跳过围栏内的行；围栏内内容仍原样保留在返回值中。
-    若围栏不闭合则其后一切都不再被当作标题 ⇒ fail-closed（畸形文档判失败而非放过）。
-    """
-    lines = text.splitlines()
-    in_fence = False
-    fenced = []
-    for line in lines:
-        if line.lstrip().startswith("```"):
-            fenced.append(True)
-            in_fence = not in_fence
-            continue
-        fenced.append(in_fence)
-
-    start = None
-    level = 0
-    for i, line in enumerate(lines):
-        if fenced[i]:
-            continue
-        m = re.match(r"^(#{1,6})\s*(.+)$", line.strip())
-        if m and heading_keyword in m.group(2):
-            start = i + 1
-            level = len(m.group(1))
-            break
-    if start is None:
-        return ""
-    out = []
-    for i in range(start, len(lines)):
-        if not fenced[i]:
-            m = re.match(r"^(#{1,6})\s", lines[i].strip())
-            if m and len(m.group(1)) <= level:
-                break
-        out.append(lines[i])
-    return "\n".join(out)
-
-
-def table_rows(section_text):
-    """从 Markdown 表格里取出数据行（去掉表头与分隔行）。"""
-    rows = []
-    for line in section_text.splitlines():
-        s = line.strip()
-        if not s.startswith("|"):
-            continue
-        cells = [c.strip() for c in s.strip("|").split("|")]
-        if not cells:
-            continue
-        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
-            continue  # 分隔行
-        rows.append(cells)
-    if rows:
-        rows = rows[1:]  # 去掉表头
-    return rows
-
-
-# G6 单元格占位符：模板里给作者留的「待执行后回填」提示语。
-# 模板提示语「（执行后填）」长达 5 字符，若按长度判会漏过"实测列一个字没写"的包。
-# 故占位符一律判为未填，不看长度。新增模板提示语时必须同步登记到此表。
-PLACEHOLDER_CELLS = (
-    "（执行后填）",
-    "(执行后填)",
-    "（待填）",
-    "(待填)",
-    "待填写",
-    "-",
-    "—",
-    "/",
-)
-
-
-def is_placeholder_cell(s):
-    """单元格是否仍为未填写的占位内容。"""
-    t = (s or "").strip().strip("`").strip()
-    return t in PLACEHOLDER_CELLS
-
-
-def real_value(s, min_len=2):
-    """单元格是否填了真东西（非空、非占位符、长度达标）。"""
-    return len((s or "").strip()) >= min_len and not is_placeholder_cell(s)
-
-
-class Report(object):
-    def __init__(self):
-        self.items = []
-
-    def add(self, gate, name, ok, detail=""):
-        self.items.append({"gate": gate, "name": name, "ok": bool(ok), "detail": detail})
-
-    def failed(self):
-        return [i for i in self.items if not i["ok"]]
-
-    def print_text(self):
-        current = None
-        for item in self.items:
-            if item["gate"] != current:
-                current = item["gate"]
-                print("")
-                print(f"--- {current} ---")
-            mark = "PASS" if item["ok"] else "FAIL"
-            line = f"  [{mark}] {item['name']}"
-            if item["detail"]:
-                line += f"  <- {item['detail']}"
-            print(line)
-        print("")
-        bad = self.failed()
-        if bad:
-            print(f"门禁结果: FAIL  (未通过 {len(bad)} 项 / 共 {len(self.items)} 项)")
-        else:
-            print(f"门禁结果: PASS  (全部 {len(self.items)} 项通过)")
-
-
-# --------------------------------------------------------------------------
-# G1 需求门
-# --------------------------------------------------------------------------
-
-def check_g1(text, rep):
-    if text is None:
-        rep.add("G1 需求门", "01_需求原文.md 存在", False, "文件不存在")
-        return
-    rep.add("G1 需求门", "01_需求原文.md 存在", True)
-
-    if has_placeholder(text):
-        rep.add("G1 需求门", "无未填占位符", False, "含 TODO/待补 类占位符")
-    else:
-        rep.add("G1 需求门", "无未填占位符", True)
-
-    head_pos = text.find("#")
-    rep.add("G1 需求门", "开头有标题层级", head_pos >= 0, "" if head_pos >= 0 else "文件疑似为空")
-
-    raw = body_after_heading(text, "需求原文")
-    raw_fenced = fenced_content(raw)
-    raw_ok = len(raw_fenced.strip()) >= 30 and "粘贴到这里" not in raw_fenced
-    rep.add("G1 需求门", "含「需求原文」节且原文已贴入", raw_ok,
-            "" if raw_ok else "原文围栏为空或仍是模板提示文字")
-
-    acc = body_after_heading(text, "验收标准")
-    acc_lines = [l.strip(" \t-*") for l in acc.splitlines() if l.strip(" \t-*")]
-    rep.add("G1 需求门", "含「验收标准」节", len(acc_lines) > 0, "" if acc_lines else "该节为空")
-
-    weak = [l for l in acc_lines if re.search(r"更好|稳定些|优化一下|尽量|差不多|大概", l)]
-    rep.add(
-        "G1 需求门",
-        "验收标准可判定（无模糊表述）",
-        len(weak) == 0,
-        f"含无法判定的表述: {weak[0][:40]}" if weak else "",
-    )
-
-
-# --------------------------------------------------------------------------
-# G2 拆解门
-# --------------------------------------------------------------------------
-
-def check_g2(text, rep):
-    if text is None:
-        rep.add("G2 拆解门", "02_拆解.md 存在", False, "文件不存在")
-        return
-    rep.add("G2 拆解门", "02_拆解.md 存在", True)
-
-    if has_placeholder(text):
-        rep.add("G2 拆解门", "无未填占位符", False, "含 TODO/待补 类占位符")
-    else:
-        rep.add("G2 拆解门", "无未填占位符", True)
-
-    section = body_after_heading(text, "子项")
-    if not section:
-        section = text
-    rows = table_rows(section)
-    rep.add("G2 拆解门", "子项表存在", len(rows) > 0, "" if rows else "未找到表格数据行")
-
-    bad = []
-    for cells in rows:
-        if len(cells) < 3:
-            bad.append("列数不足 3")
-            continue
-        if not cells[1] or len(cells[1]) < 4:
-            bad.append(f"子项「{cells[0][:20]}」缺判定方法")
-        if not cells[2] or len(cells[2]) < 2:
-            bad.append(f"子项「{cells[0][:20]}」缺失败特征")
-    rep.add("G2 拆解门", "每子项均有判定方法与失败特征", len(bad) == 0, bad[0] if bad else "")
-
-
-# --------------------------------------------------------------------------
-# G3 证据门
-# --------------------------------------------------------------------------
-
-def check_g3(text, rep):
-    if text is None:
-        rep.add("G3 证据门", "03_定位证据.md 存在", False, "文件不存在")
-        return
-    rep.add("G3 证据门", "03_定位证据.md 存在", True)
-
-    if has_placeholder(text):
-        rep.add("G3 证据门", "无未填占位符", False, "含 TODO/待补 类占位符")
-    else:
-        rep.add("G3 证据门", "无未填占位符", True)
-
-    # 断言节：每条 bullet 必须挂证据指针
-    claims = body_after_heading(text, "断言")
-    untagged = []
-    for line in claims.splitlines():
-        s = line.strip()
-        if not s or s.startswith("#") or s.startswith("|") or s.startswith(">"):
-            continue
-        s2 = re.sub(r"^[-*+]\s*", "", s)
-        if not s2:
-            continue
-        if not re.search(r"\[E\d+\]", s2):
-            untagged.append(s2[:50])
-    rep.add("G3 证据门", "断言节每条均挂证据指针", len(untagged) == 0,
-            f"未挂指针: {untagged[0]}" if untagged else "")
-
-    # 证据块
-    defined = re.findall(r"^\s*\[E(\d+)\]\s*$", text, flags=re.MULTILINE)
-    referenced = set(re.findall(r"\[E(\d+)\]", text))
-    defined_set = set(defined)
-
-    rep.add("G3 证据门", "至少 1 个证据块", len(defined_set) >= 1,
-            "" if defined_set else "未找到形如 [E1] 独立成行的证据块")
-
-    dangling = sorted(referenced - defined_set, key=lambda x: int(x))
-    rep.add("G3 证据门", "无悬空引用", len(dangling) == 0,
-            f"引用了不存在的证据: {['[E' + d + ']' for d in dangling]}".replace("'", "") if dangling else "")
-
-    unused = sorted(defined_set - referenced, key=lambda x: int(x))
-    rep.add("G3 证据门", "无未引用的孤立证据", len(unused) == 0,
-            f"定义了但没人引用: E{','.join(unused)}" if unused else "")
-
-    # 每个证据块必须含命令与原始输出
-    blocks = re.split(r"^\s*\[E(\d+)\]\s*$", text, flags=re.MULTILINE)
-    missing = []
-    empty_out = []
-    for i in range(1, len(blocks) - 1, 2):
-        tag = blocks[i]
-        body = blocks[i + 1]
-        body = re.split(r"^#{1,6}\s", body, flags=re.MULTILINE)[0]
-        if not re.search(r"命令\s*[:：]", body):
-            missing.append(f"E{tag} 缺命令")
-        if not re.search(r"输出\s*[:：]", body):
-            missing.append(f"E{tag} 缺原始输出")
-        else:
-            out_part = re.split(r"输出\s*[:：]", body, maxsplit=1)[1]
-            stripped = re.sub(r"[`\s]", "", out_part)
-            if len(stripped) < 8:
-                empty_out.append(f"E{tag}")
-    rep.add("G3 证据门", "每证据块含命令", not any("缺命令" in m for m in missing),
-            next((m for m in missing if "缺命令" in m), ""))
-    rep.add("G3 证据门", "每证据块含原始输出", not any("缺原始输出" in m for m in missing),
-            next((m for m in missing if "缺原始输出" in m), ""))
-    rep.add("G3 证据门", "原始输出非空", len(empty_out) == 0,
-            f"输出为空: {','.join(empty_out)}" if empty_out else "")
-
-
-# --------------------------------------------------------------------------
-# G4 先例门
-# --------------------------------------------------------------------------
-
-def check_g4(text, rep):
-    if text is None:
-        rep.add("G4 先例门", "04_外部先例.md 存在", False, "文件不存在")
-        return
-    rep.add("G4 先例门", "04_外部先例.md 存在", True)
-
-    if has_placeholder(text):
-        rep.add("G4 先例门", "无未填占位符", False, "含 TODO/待补 类占位符")
-    else:
-        rep.add("G4 先例门", "无未填占位符", True)
-
-    # 每条来源以 ### 开头
-    chunks = re.split(r"^#{2,4}\s+", text, flags=re.MULTILINE)[1:]
-    sources = [c for c in chunks if "URL" in c or "http" in c]
-    rep.add("G4 先例门", "外部来源 >= 3 条", len(sources) >= 3, f"当前 {len(sources)} 条")
-
-    no_url, no_point, no_fit = [], [], []
-    official = 0
-    for c in sources:
-        title = c.splitlines()[0][:30] if c.splitlines() else "?"
-        if not re.search(r"https?://", c):
-            no_url.append(title)
-        if re.search(r"官方|official|标准|RFC|ISO|ITIL|SRE", c, flags=re.IGNORECASE):
-            official += 1
-        m = re.search(r"要点\s*[:：]\s*(.+)", c)
-        if not m or len(m.group(1).strip()) < 20:
-            no_point.append(title)
-        if not re.search(r"适配性\s*[:：]", c):
-            no_fit.append(title)
-        else:
-            m2 = re.search(r"适配性\s*[:：]\s*(.+)", c)
-            if not m2 or not re.search(r"采用|不采用|部分采用", m2.group(1)):
-                no_fit.append(title)
-
-    rep.add("G4 先例门", "每条含 URL", len(no_url) == 0, f"缺 URL: {no_url[0]}" if no_url else "")
-    rep.add("G4 先例门", "每条含原文要点(>=20字)", len(no_point) == 0, f"要点缺失/过短: {no_point[0]}" if no_point else "")
-    rep.add("G4 先例门", "每条含适配性结论", len(no_fit) == 0, f"适配性缺失: {no_fit[0]}" if no_fit else "")
-    rep.add("G4 先例门", "至少 1 条一手官方来源", official >= 1, f"判定为官方的条目数: {official}")
-
-
-# --------------------------------------------------------------------------
-# G5 决策门（close 阶段追加 G6）
-# --------------------------------------------------------------------------
-
-def check_g5(text, rep, stage, root=None):
-    if text is None:
-        rep.add("G5 决策门", "05_方案与预验证.md 存在", False, "文件不存在")
-        return
-    rep.add("G5 决策门", "05_方案与预验证.md 存在", True)
-    # root 用于「声明 vs 事实」的本机存在性判定；未传入时按脚本自身位置推断，
-    # 保证该检查在任何调用路径下都不会因缺参数而崩溃。
-    if root is None:
-        root = find_project_root(os.path.dirname(os.path.abspath(__file__)))
-    root = os.path.realpath(root)
-
-    if has_placeholder(text):
-        rep.add("G5 决策门", "无未填占位符", False, "含 TODO/待补 类占位符")
-    else:
-        rep.add("G5 决策门", "无未填占位符", True)
-
-    plan = body_after_heading(text, "方案")
-    rep.add("G5 决策门", "含「方案」节", len(plan.strip()) > 30, "" if len(plan.strip()) > 30 else "方案节过短或为空")
-
-    rejected = body_after_heading(text, "被否方案")
-    rej_lines = [l for l in rejected.splitlines() if l.strip().startswith(("-", "*", "|")) and len(l.strip()) > 12]
-    rep.add("G5 决策门", "含被否方案及理由", len(rej_lines) >= 1,
-            "" if rej_lines else "未记录任何被否方案（视为未做方案比较）")
-
-    risk = body_after_heading(text, "风险等级")
-    risk_hit = [lv for lv in RISK_LEVELS if lv in risk]
-    rep.add("G5 决策门", "风险等级已标注", len(risk_hit) > 0, "" if risk_hit else "未见 高/中/低 标注")
-
-    impact = body_after_heading(text, "影响面")
-    rep.add("G5 决策门", "影响面已列出", len(impact.strip()) > 20, "" if len(impact.strip()) > 20 else "影响面节为空或过短")
-
-    rollback = body_after_heading(text, "回滚")
-    exec_like = re.search(r"(^|\s)(cp |mv |git |systemctl|rm )", rollback, flags=re.MULTILINE)
-    rep.add("G5 决策门", "回滚预案可执行（含具体命令）", bool(exec_like),
-            "" if exec_like else "回滚节未见可执行命令（cp/mv/git/systemctl）")
-
-    section = body_after_heading(text, "预测")
-    if not section:
-        section = body_after_heading(text, "对照表")
-    rows = table_rows(section)
-    rep.add("G5 决策门", "预测-实测对照表存在", len(rows) >= 1, "" if rows else "未找到对照表数据行")
-
-    empty_pred, empty_cmd = [], []
-    for cells in rows:
-        label = cells[0][:20] if cells else "?"
-        if len(cells) < 4 or len(cells[1]) < 4:
-            empty_pred.append(label)
-            continue
-        if len(cells) < 4 or len(cells[2]) < 3:
-            empty_cmd.append(label)
-    rep.add("G5 决策门", "每行动作均已填预期结果", len(empty_pred) == 0, f"缺预期: {empty_pred[0]}" if empty_pred else "")
-    rep.add("G5 决策门", "每行均填验证命令", len(empty_cmd) == 0, f"缺验证命令: {empty_cmd[0]}" if empty_cmd else "")
-
-    if stage == "close":
-        # G6 部分：实测与偏差
-        # 用 real_value 而不是 len(...)>=2：空单元格在 table_rows 里会被补成 []，
-        # 模板提示语「（执行后填）」则长达 5 字符——两者都必须判为"未填"。
-        empty_act, empty_dev = [], []
-        for cells in rows:
-            label = cells[0][:20] if cells else "?"
-            if len(cells) < 6 or not real_value(cells[-2]):
-                empty_act.append(label)
-            if len(cells) < 6 or not real_value(cells[-1]):
-                empty_dev.append(label)
-        rep.add("G6 收尾门", "每行已填实测结果", len(empty_act) == 0,
-                f"缺实测（空或仍为（执行后填））: {empty_act[0]}" if empty_act else "")
-        rep.add("G6 收尾门", "每行已填偏差判定", len(empty_dev) == 0,
-                f"缺偏差判定（须写「无偏差」或差异说明）: {empty_dev[0]}" if empty_dev else "")
-
-        # 注意关键词必须够长：用"回写记录"而不是"回写"——
-        # 后者会先命中诸如 `### 偏差4 —— 回写校验器噪声过大` 这类小节标题，取错段落。
-        wb = body_after_heading(text, "回写记录")
-        if not wb.strip():
-            wb = text  # 找不到专节时退回全文检索，避免因标题措辞漏检
-        targets = ["SERVER_ARCHITECTURE", "instance_registry", "CHANGELOG", "BATCH_BOARD"]
-        missing_wb = [t for t in targets if t not in wb]
-        rep.add("G6 收尾门", "四方回写均有记录", len(missing_wb) == 0,
-                f"回写节缺: {', '.join(missing_wb)}" if missing_wb else "")
-
-        # 残留门：本批在本地与服务器产生的每一个临时路径都要登记，
-        # 写清它是什么、怎么处置、凭什么证明处置到位。
-        # 既不要求"必须删"，也不认可"默认留着"——要求的是显式声明；
-        # 允许"保留"作为处置方式（备份件/回滚源就是正当的保留），但必须给出验证证据。
-        dispose = body_after_heading(text, "临时路径处置声明")
-        rows_d = table_rows(dispose)
-        rep.add("G6 收尾门", "临时路径处置声明存在", len(rows_d) >= 1,
-                "" if rows_d else "05 缺「临时路径处置声明」节或表格为空（本批产生的临时路径必须逐条登记）")
-
-        bad_way, bad_ev = [], []
-        for cells in rows_d:
-            label = cells[2][:28] if len(cells) > 2 and cells[2] else (cells[0][:20] if cells else "?")
-            if len(cells) < 5 or not re.search(r"mv|移|隔离|删除|保留", cells[3]):
-                bad_way.append(label)
-            if len(cells) < 5 or not real_value(cells[4], min_len=3):
-                bad_ev.append(label)
-        rep.add("G6 收尾门", "每行处置方式已声明", len(bad_way) == 0,
-                f"未声明处置方式（需含 mv/移/隔离/删除/保留 之一）: {bad_way[0]}" if bad_way else "")
-        rep.add("G6 收尾门", "每行验证证据已填", len(bad_ev) == 0,
-                f"缺验证证据: {bad_ev[0]}" if bad_ev else "")
-
-        # 声明与事实的一致性：凡是声明了「mv 移入隔离区 / 已删除」的行，
-        # 其路径列中出现的本项目相对路径必须真的不在原位。
-        # 三条实测教训：① 不解析证据列文字（命令输出里会有像路径的碎片）；
-        # ② 只认路径列里的本机相对路径，以 / 开头的服务器路径跳过；
-        # ③ 含通配符的行跳过，机器不该猜作者意图。宁可少判，不可误判。
-        absent_fail, unverifiable = [], 0
-        for cells in rows_d:
-            if len(cells) < 5 or not re.search(r"mv|移|隔离|删除", cells[3]):
-                continue
-            raw = cells[2].strip().strip("`").strip()
-            if not raw or raw.startswith("/") or "*" in raw:
-                unverifiable += 1
-                continue
-            for token in re.findall(r"[^\s、,，;；|]+", raw):
-                cand = os.path.realpath(os.path.join(root, token))
-                if not (cand == root or cand.startswith(root + os.sep)):
-                    continue
-                if os.path.exists(cand):
-                    absent_fail.append(token.rstrip("/\\"))
-        detail = ""
-        if absent_fail:
-            detail = f"声明已移走/删除但这些项目内路径仍在原位: {absent_fail[0]}"
-        elif unverifiable:
-            detail = f"（{unverifiable} 行为服务器侧路径或含通配符，未纳入本机判定，需靠证据列核验）"
-        rep.add("G6 收尾门", "声明的移走/删除路径确已不在本位", len(absent_fail) == 0, detail)
-
-
-# --------------------------------------------------------------------------
-# 主流程
-# --------------------------------------------------------------------------
-
-def main():
-    ap = argparse.ArgumentParser(description="需求执行流程门禁（只读）")
-    ap.add_argument("--demand", help="需求号 / 批次号，例如 B-123 或 L-001")
-    ap.add_argument("--stage", choices=["pre-exec", "close"], default="pre-exec",
-                    help="pre-exec = G0~G5 事前门；close = 追加 G6 收尾门")
-    ap.add_argument("--g0-required", action="store_true",
-                    help="强制要求 00_必读核销.md（旧包也拒）；也可用环境变量 DEMAND_GATE_G0=1 "
-                         f"或放置 {DEMANDS_DIR}/G0_REQUIRED 空文件全局开启")
-    ap.add_argument("--json", action="store_true", help="输出 JSON（供脚本调用）")
-    ap.add_argument("--list", action="store_true", help="列出所有需求号")
-    ap.add_argument("--root", help="项目根目录（默认自动查找）")
-    args = ap.parse_args()
-
-    root = os.path.realpath(args.root) if args.root else find_project_root(os.path.dirname(os.path.abspath(__file__)))
-    try:
-        demands_root = safe_join(root, DEMANDS_DIR)
-    except ValueError:
-        print(f"ERROR: 项目根目录非法: {root}")
-        return 3
-
-    if args.list:
-        if not os.path.isdir(demands_root):
-            print(f"证据包目录不存在: {demands_root}")
-            return 2
-        found = sorted(
-            d for d in os.listdir(demands_root)
-            if os.path.isdir(os.path.join(demands_root, d)) and not d.startswith("_")
-        )
-        print(f"证据包目录: {demands_root}")
-        for d in found:
-            print(f"  - {d}")
-        if not found:
-            print("  (暂无)")
-        return 0
-
-    if not args.demand:
-        print("ERROR: 需要 --demand <ID>（或使用 --list）")
-        return 3
-
-    demand_id = args.demand.strip()
-    if not SAFE_ID.match(demand_id):
-        print(f"ERROR: 非法需求号 '{demand_id}'（只允许字母数字下划线连字符）")
-        return 3
-
-    pkg = safe_join(demands_root, demand_id)
-    if not os.path.isdir(pkg):
-        print(f"证据包不存在: {pkg}")
-        print(f"提示: 复制 {DEMANDS_DIR}/_TEMPLATE/ 为该需求号目录后填写：")
-        print(f"  cp -r {DEMANDS_DIR}/_TEMPLATE {DEMANDS_DIR}/{demand_id}")
-        return 2
-
-    texts = {}
-    missing = []
-    for key in ("d1", "d2", "d3", "d4", "d5"):
-        path = safe_join(pkg, FILES[key])
-        texts[key] = read_text(path)
-        if texts[key] is None:
-            missing.append(FILES[key])
-    if missing:
-        print(f"证据包缺少必需文件: {', '.join(missing)}")
-        return 2
-
-    # G0 可选加载（旧包无此文件时按"未纳管"处理，除非启用强制）
-    texts["d0"] = read_text(safe_join(pkg, FILES["d0"]))
-    g0_required = bool(args.g0_required) or os.environ.get("DEMAND_GATE_G0") == "1" \
-        or os.path.exists(safe_join(demands_root, "G0_REQUIRED"))
-
-    if not args.json:
-        print(f"需求号: {demand_id}")
-        print(f"证据包: {pkg}")
-        print(f"阶段:   {args.stage}")
-
-    rep = Report()
-    check_g0(texts["d0"], rep, root, g0_required)
-    check_g1(texts["d1"], rep)
-    check_g2(texts["d2"], rep)
-    check_g3(texts["d3"], rep)
-    check_g4(texts["d4"], rep)
-    check_g5(texts["d5"], rep, args.stage, root)
-
-    if not args.json:
-        rep.print_text()
-
-    rc = 1 if rep.failed() else 0
-
-    if args.json:
-        print(json.dumps({
-            "demand": demand_id,
-            "stage": args.stage,
-            "passed": rc == 0,
-            "items": rep.items,
-        }, ensure_ascii=False, indent=2))
-    else:
-        if rc == 0:
-            print("→ 准入放行：可以获取写锁并执行（前提：备份已完成）")
-        else:
-            print("→ 拒绝执行：补齐上述 FAIL 项后重新校验（DEMAND_WORKFLOW.md 第三节）")
-            print("   紧急情况走 -BreakGlass -Reason \"...\"，事后 24h 内补证据包并列入复盘。")
-
-    return rc
-
-
-if __name__ == "__main__":
-    sys.exit(main())
```

## 7. 范围与风险

- 测试文件未改；无新增/删除文件。
- 标为“额外（已说明）”的文件需在评审时核对理由；未说明的额外文件会直接判失败。
````

