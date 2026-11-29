# P1-C 全量盲评包 · Q6 / candidate_A（自包含）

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

## Q6 / candidate_A

### diff.patch

````diff
--- a/archive-inventory.py
+++ b/archive-inventory.py
@@ -1,6 +1,433 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement archive-inventory.py."""
+"""归档收尾与续做（可重入）：
+
+  1) 从 `_archive/` 现状反推「已移动映射」，把治理文档里的裸文件名引用一次性批量改写（原子写 + 重试）
+  2) 继续移动剩余 >N 天的审计文档与一次性产物目录
+  3) 写 `_archive/_MANIFEST.md` / `.json`（含「前次已移」项，做到每条都有 sha256/大小/恢复路径）
+  4) 自校验：治理文档中不得再出现「根目录已不存在且 _archive 里也找不到」的裸引用
+
+阈值唯一事实源是 `gates.json` 的 `limits.archive_days`；读不到时回退内置值并显式告警。
+默认 dry-run；`--apply` 才真正移动。`--loose` 追加根目录 `_*` 一次性散件。
+"""
+import datetime
+import glob
+import hashlib
+import io
+import json
+import os
+import re
+import shutil
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import time
+
+try:  # 本机控制台默认 GBK，中文输出会乱码
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+APPLY = "--apply" in sys.argv
+LOOSE = "--loose" in sys.argv
+os.chdir(os.path.dirname(os.path.abspath(__file__)))
+
+
+def _limits():
+    """阈值唯一事实源 = gates.json；缺失时退回内置值并显式告警（禁止静默失败）。"""
+    try:
+        return json.load(io.open("gates.json", encoding="utf-8"))["limits"]
+    except Exception as exc:
+        print("[WARN] 读不到 gates.json 的 limits（%s），本次用内置阈值" % type(exc).__name__)
+        return {}
+
+
+def _today_opt():
+    for i, arg in enumerate(sys.argv):
+        if arg == "--today" and i + 1 < len(sys.argv):
+            return datetime.date.fromisoformat(sys.argv[i + 1])
+    return datetime.date.today()
+
+
+_L = _limits()
+DAYS = int(_L.get("archive_days", 10))
+ARCH = "_archive"
+TODAY = _today_opt()
+
+DOC_PAT = ("AUDIT_*.md", "EXEC_*.md", "PROJECT_*REPORT*.md", "*_FINAL_REPORT*.md",
+           "ZCODE_AUDIT*.md", "MIGRATION_LOG*.md", "REVIEW_*.md", "VERIFY_*.md",
+           "FIX_REPORT*.md")
+GUARD = ("AGENTS.md", "CLAUDE.md", "CONFIG.md", "BATCH_BOARD.md", "TODO.md",
+         "PROGRESS.md", "DEMAND_WORKFLOW.md", "PROJECT.md", "TROUBLESHOOT.md",
+         "PLUGIN_COMMAND_REGISTRY.md", "COSMETIC_PACK_SPEC.md",
+         "COMMANDPANELS_FORMAT_SPEC.md", "FILE_REGISTRY.md", "memory-index.py",
+         "archive-inventory.py")
+
+tracked = set(subprocess.run(["git", "ls-files"], capture_output=True)
+              .stdout.decode("utf-8", "ignore").split("\n"))
+
+
+def age(path):
+    return (TODAY - datetime.date.fromtimestamp(os.path.getmtime(path))).days
+
+
+def sha12(path):
+    return hashlib.sha256(io.open(path, "rb").read()).hexdigest()[:12]
+
+
+def atomic_write(path, text):
+    tmp = path + ".wtmp"
+    last = None
+    for attempt in range(6):
+        try:
+            with io.open(tmp, "w", encoding="utf-8", newline="") as fh:
+                fh.write(text)
+            os.replace(tmp, path)
+            return True
+        except OSError as exc:
+            last = exc
+            time.sleep(0.4 * (attempt + 1))
+    print("  写失败(重试6次):", path, type(last).__name__, last)
+    return False
+
+
+# ---------------------------------------------------------------- 1) 已移动映射
+moved = {}
+for path in glob.glob(os.path.join(ARCH, "docs", "*", "*.md")):
+    if os.path.basename(path).startswith("_"):
+        continue  # 只跳过 _MANIFEST 这类清单文件
+    moved[os.path.basename(path)] = path.replace("\\", "/")
+
+# 产物目录/散件名一律以 _ 开头，绝不能用「下划线前缀」当过滤条件，否则已归档目录全部漏出映射
+# → 引用不改写、清单不登记。
+for path in (glob.glob(os.path.join(ARCH, "artifacts", "*"))
+             + glob.glob(os.path.join(ARCH, "artifacts", "_loose", "*"))
+             + glob.glob(os.path.join(ARCH, "_*"))):
+    base = os.path.basename(path)
+    if os.path.isfile(path):
+        if base.startswith("_MANIFEST"):
+            continue  # 台账本身不算归档产物
+        moved.setdefault(base, path.replace("\\", "/"))
+        continue
+    if not os.path.isdir(path):
+        continue  # 跳过 _MANIFEST.json 等散文件
+    moved.setdefault(base, path.replace("\\", "/"))
+
+plan = []
+for pattern in DOC_PAT:
+    for name in glob.glob(pattern):
+        if (os.path.isfile(name) and age(name) > DAYS
+                and os.path.basename(name) not in moved):
+            year_month = datetime.date.fromtimestamp(os.path.getmtime(name)).strftime("%Y-%m")
+            plan.append((name, os.path.join(ARCH, "docs", year_month, os.path.basename(name)), "doc"))
+
+for dirname in sorted(os.listdir(".")):
+    if not (dirname.startswith("_") and os.path.isdir(dirname)
+            and dirname not in moved
+            and not dirname.startswith(("_archive", "_trash", "_secure_backups", "_demands",
+                                        "_panel_mirror", "_plugin_configs", "_panels_active",
+                                        "_ttc_v2", "__pycache__", "_panels"))):
+        continue
+    newest = 0
+    for root_dir, _dirs, files in os.walk(dirname):
+        for name in files:
+            try:
+                newest = max(newest, os.path.getmtime(os.path.join(root_dir, name)))
+            except OSError:
+                pass
+    if newest and (TODAY - datetime.date.fromtimestamp(newest)).days > DAYS:
+        plan.append((dirname, os.path.join(ARCH, "artifacts", dirname), "artifact"))
+
+# --loose：根目录 `_` 开头的一次性散件（探针输出/远端脚本副本）。刻意不含
+# .jar/.db/.zip/.gz/.png/.html/.bak* —— 这些要么是二进制产物要么可能是灾备件，受规则0.28 保护。
+LOOSE_EXT = (".txt", ".log", ".json", ".csv", ".patch", ".diff", ".sh", ".ps1", ".bat")
+if LOOSE:
+    for name in sorted(os.listdir(".")):
+        if not (os.path.isfile(name) and name.startswith("_") and not name.startswith("__")):
+            continue
+        if ".bak" in name.lower():
+            continue
+        if os.path.splitext(name)[1].lower() not in LOOSE_EXT:
+            continue
+        if age(name) > DAYS and name not in moved:
+            plan.append((name, os.path.join(ARCH, "artifacts", "_loose", name), "loose"))
+
+print(f"已移动映射 {len(moved)} 项；本次待移动 {len(plan)} 项 "
+      f"(文档 {sum(1 for p in plan if p[2] == 'doc')}"
+      f" / 产物 {sum(1 for p in plan if p[2] == 'artifact')}"
+      f" / 散件 {sum(1 for p in plan if p[2] == 'loose')}){'  [--loose]' if LOOSE else ''}")
+
+if not APPLY:
+    print("[dry-run] 加 --apply 执行")
+    sys.exit(0)
+
+
+# ---------------------------------------------------------------- 2) 引用改写
+def rewrite(mapping):
+    """把文档里的裸文件名引用改成归档后的相对路径。只改文档，不改源码。"""
+    changed = 0
+    for doc in GUARD:
+        if doc.endswith(".py"):
+            continue  # ⛔ 往 .py 里替换文件名会改坏代码
+        if not os.path.exists(doc):
+            continue
+        text = io.open(doc, encoding="utf-8", errors="ignore").read()
+        original = text
+        for base, new in mapping.items():
+            if base == os.path.basename(doc):
+                continue
+            text = re.sub(r"(?<![\w/.-])" + re.escape(base) + r"(?![\w])", new, text)
+        if text != original and atomic_write(doc, text):
+            changed += 1
+    print(f"  引用改写：更新 {changed} 份治理文档")
+    return changed
+
+
+rewrite(moved)
+
+log = []
+pending = {}  # 批量改写：散件逐个改会导致大量重复写，每 40 个刷一次
+
+
+def flush_pending():
+    global pending
+    if pending:
+        rewrite(pending)
+        pending = {}
+
+
+for src, dst, kind in plan:
+    os.makedirs(os.path.dirname(dst), exist_ok=True)
+    if os.path.exists(dst):
+        log.append({"src": src, "dst": dst, "kind": kind, "skipped": True})
+        continue
+    if os.path.isdir(src):
+        size = sum(os.path.getsize(os.path.join(root_dir, name))
+                   for root_dir, _dirs, files in os.walk(src)
+                   for name in files
+                   if os.path.exists(os.path.join(root_dir, name)))
+    else:
+        size = os.path.getsize(src)
+    way = "shutil.move"
+    if kind in ("doc", "loose") and src in tracked:
+        result = subprocess.run(["git", "mv", "--force", src, dst], capture_output=True)
+        way = "git mv" if result.returncode == 0 else "shutil.move(git mv 回退)"
+        if result.returncode != 0:
+            shutil.move(src, dst)
+    else:
+        shutil.move(src, dst)
+    log.append({"src": src, "dst": dst.replace("\\", "/"), "kind": kind,
+                "bytes": size, "way": way,
+                "sha256_12": sha12(dst) if os.path.isfile(dst) else None,
+                "mtime": datetime.date.fromtimestamp(os.path.getmtime(dst)).isoformat()})
+    if kind in ("doc", "loose"):
+        pending[os.path.basename(src)] = dst.replace("\\", "/")
+        if len(pending) >= 40:
+            flush_pending()
+flush_pending()
+
+
+# ---------------------------------------------------------------- 3) 清单
+def _facts(path):
+    """从磁盘现值算出大小/sha256/mtime —— 清单不依赖上一次运行的内存状态。"""
+    if os.path.isdir(path):
+        entries = [(os.path.join(root_dir, name), os.path.getsize(os.path.join(root_dir, name)))
+                   for root_dir, _dirs, files in os.walk(path)
+                   for name in files
+                   if os.path.exists(os.path.join(root_dir, name))]
+        stamps = [os.path.getmtime(full) for full, _size in entries]
+        size, sha = sum(size for _full, size in entries), None
+        mtime = max(stamps or [os.path.getmtime(path)])
+    else:
+        size, sha, mtime = os.path.getsize(path), sha12(path), os.path.getmtime(path)
+    return {"bytes": size, "sha256_12": sha,
+            "mtime": datetime.date.fromtimestamp(mtime).isoformat()}
+
+
+MPATH = os.path.join(ARCH, "_MANIFEST.json")
+prev = {}
+if os.path.exists(MPATH):
+    try:
+        for item in json.load(io.open(MPATH, encoding="utf-8")):
+            prev[item["dst"]] = item  # 旧清单只用来找回「原路径/移动方式」
+    except Exception as exc:
+        print("  (旧清单不可读，全部按磁盘现值重算:", type(exc).__name__, ")")
+
+items = {}
+for item in log:  # 本次真正移动的，记录最准确
+    if not item.get("skipped"):
+        items[item["dst"]] = item
+for base, new in moved.items():  # 运行前已在 _archive 里的，补进来
+    if new in items or not os.path.exists(new.replace("/", os.sep)):
+        continue
+    old = prev.get(new) or {}
+    real = new.replace("/", os.sep)
+    entry = {
+        "src": old.get("src") or base,
+        "dst": new,
+        "kind": old.get("kind") if old.get("kind") in ("doc", "artifact", "loose")
+                else ("doc" if new.endswith(".md")
+                      else ("loose" if os.path.isfile(real) else "artifact")),
+        "way": old.get("way") or "此前已归档（非本次运行移动）",
+    }
+    entry.update(_facts(real))
+    items[new] = entry
+
+moved_dsts = [entry["dst"] for entry in log]
+for entry in items.values():
+    entry.setdefault("note", "本次执行前已移动" if entry["dst"] not in moved_dsts else "")
+
+allm = sorted(items.values(), key=lambda entry: (entry["kind"], entry["src"]))
+n_doc = sum(1 for entry in allm if entry["kind"] == "doc")
+n_art = sum(1 for entry in allm if entry["kind"] == "artifact")
+n_loose = sum(1 for entry in allm if entry["kind"] == "loose")
+with io.open(MPATH, "w", encoding="utf-8") as fh:
+    fh.write(json.dumps(allm, ensure_ascii=False, indent=1))
+md = [f"# 归档清单（{datetime.datetime.now():%Y-%m-%d %H:%M}）\n",
+      f"- 规则：审计/执行类文档 mtime>{DAYS} 天 → `_archive/docs/<年-月>/`；"
+      f"一次性产物目录内最新文件 >{DAYS} 天 → `_archive/artifacts/<目录名>/`；"
+      f"`--loose` 追加根目录 >{DAYS} 天的 `_*.txt/.log/.json/.csv/.patch/.diff/.sh/.ps1/.bat` 散件"
+      f" → `_archive/artifacts/_loose/`",
+      "- **零删除**：全部为移动（git 追踪件用 `git mv`，其余 shutil.move）。"
+      "**没有任何文件被删除，只有位置变了。**",
+      "- **怎么找回**：下表按\"原路径 → 新路径\"逐条登记，恢复即反向 move "
+      "`mv \"<新路径>\" \"<原路径>\"`；也可直接搜索本文件名"
+      "（`grep -F \"关键字\" _MANIFEST.md`）。文档按月份分组，产物保留原目录名。",
+      f"- 当前共 {len(allm)} 项在档：文档 {n_doc} / 产物目录 {n_art} / 散件 {n_loose}；"
+      f"本次新移 {len([entry for entry in log if not entry.get('skipped')])} 项",
+      f"- 合计让出根目录约 {sum(entry.get('bytes', 0) for entry in allm) // 1048576} MB\n",
+      "| 类型 | 原路径 | 新路径 | 大小 | sha256 | 最后修改 | 方式 |",
+      "|---|---|---|---|---|---|---|"]
+for item in allm:
+    md.append(f"| {item['kind']} | `{item['src']}` | `{item['dst']}` | "
+              f"{item.get('bytes', 0) // 1024} KB | {item.get('sha256_12') or '-'} | "
+              f"{item.get('mtime') or '-'} | {item.get('way') or '-'} |")
+with io.open(os.path.join(ARCH, "_MANIFEST.md"), "w", encoding="utf-8") as fh:
+    fh.write("\n".join(md) + "\n")
+
+
+# ---------------------------------------------------------------- 4) 自校验
+DELIM = set(" \t\r\n`|()[]{}<>\"'，。、：；！？（）【】《》「」『』“”‘’…—/\\*=+#~%^&$@,;:!?")
+
+
+def _all_md_names():
+    """全仓 .md 基名集合＝词表。中文名不能靠正则切，只能靠「已知文件名」反查。"""
+    names = set()
+    for root_dir, dirs, files in os.walk("."):
+        repo_path = root_dir.replace("\\", "/")
+        if any(part in repo_path for part in ("/.git", "node_modules", "/_trash", "/__pycache__")):
+            dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__")]
+            continue
+        for name in files:
+            if name.endswith(".md"):
+                names.add(name)
+    return names
+
+
+def md_refs(text, vocab):
+    r"""从任意中文语境里精确切出 `*.md` 文件名。
+
+    以每个 ".md" 为锚向左走到分隔符，再用全仓词表回退匹配「候选名后缀里的最长已知文件名」。
+    中文既不是词首也不是词尾分隔符：`[\w.]+\.md` 会把整句吞进来，纯 ASCII 类又会把中文名截成半截。
+    """
+    out = set()
+    i = 0
+    while True:
+        j = text.find(".md", i)
+        if j < 0:
+            break
+        k = j
+        while k > 0 and text[k - 1] not in DELIM:
+            k -= 1
+        candidate = text[k:j + 3]
+        hit = None
+        for cut in range(len(candidate)):
+            if candidate[cut:] in vocab:
+                hit = candidate[cut:]
+                break
+        out.add(hit or candidate)
+        i = j + 3
+    return out
+
+
+VOCAB = _all_md_names() | set(GUARD) | {"MEMORY.md"}
+dangling = []
+ARCHIVED_NAMES = set(moved) | {os.path.basename(path) for path in moved.values()}
+for doc in GUARD:
+    if not os.path.exists(doc) or doc.endswith(".py"):
+        continue
+    text = io.open(doc, encoding="utf-8", errors="ignore").read()
+    for token in md_refs(text, VOCAB):
+        if token in GUARD or token in ARCHIVED_NAMES:
+            continue
+        if (not glob.glob(token)
+                and not glob.glob(os.path.join(ARCH, "**", token), recursive=True)
+                and not glob.glob("*/" + token)
+                and not glob.glob("*/*/" + token)
+                and not glob.glob("*/*/*/" + token)):
+            dangling.append((doc, token))
+    for token in sorted(ARCHIVED_NAMES):  # 已归档目录：仍是裸名＝断链
+        if not token.startswith("_"):
+            continue
+        if re.search(r"(?<![\w/.-])" + re.escape(token) + r"(?![\w])", text):
+            dangling.append((doc, token + "  (裸目录引用，未指向归档路径)"))
+
+# 4b) 正向核验：文档里写出来的 _archive/... 路径必须真实存在
+#     中文可以出现在文件名中间，所以只能用标点/空白当边界。
+D2 = set(" \t\r\n`|()[]{}<>\"'，。、：；！？（）【】《》「」『』“”‘’…—*,;:!?=%^&$@\\")
+
+
+def archive_refs(text):
+    out, i = [], 0
+    while True:
+        j = text.find("_archive/", i)
+        if j < 0:
+            return out
+        # 前面还贴着字符 ⇒ 这是别的路径里的一段（例如远端绝对路径里的备份目录）
+        if j > 0 and (text[j - 1].isalnum() or text[j - 1] in "_/\\-"):
+            i = j + 9
+            continue
+        k = j
+        while k < len(text) and text[k] not in D2:
+            k += 1
+        out.append(text[j:k].rstrip(".。-"))
+        i = j + 9
+
+
+unres = []
+n_refs = 0
+for doc in GUARD:
+    if not os.path.exists(doc) or doc.endswith(".py"):
+        continue
+    for ref in archive_refs(io.open(doc, encoding="utf-8", errors="ignore").read()):
+        n_refs += 1
+        if os.path.exists(ref.replace("/", os.sep)):
+            continue
+        # 中文说明/后缀常常紧贴路径，只允许裁掉尾部 ≤12 个字符的注解；裁更多还找不到的判为写错。
+        if any(os.path.exists(ref[:cut].replace("/", os.sep))
+               for cut in range(len(ref) - 1, max(8, len(ref) - 13), -1)):
+            continue
+        unres.append((doc, ref))
+
+ARCH_SRC_NAMES = {os.path.basename(item["src"]) for item in allm}
+dangling = [(doc, token,
+             "⛔归档引起" if token.rstrip("  (裸目录引用，未指向归档路径)") in ARCH_SRC_NAMES
+             else "先前既有(非本次归档)")
+            for doc, token in dangling]
+n_cause = sum(1 for entry in dangling if entry[2].startswith("⛔"))
+n_md_dangling = sum(1 for entry in dangling if "(裸目录引用" not in entry[1])
+n_dir_dangling = len(dangling) - n_md_dangling
+print(f"\n[自校验·反向] 引用断链 = {len(dangling)} 处"
+      f"（文档名 {n_md_dangling} / 裸目录 {n_dir_dangling}），"
+      f"其中**归档引起 {n_cause} 处**（必须为 0）")
+for entry in dangling[:40]:
+    print("   ", entry)
+print(f"[自校验·正向] 治理文档写出的 _archive/... 路径 = {n_refs} 条，"
+      f"其中\"文件不存在\" = {len(unres)} 条（必须为 0）")
+for entry in unres[:20]:
+    print("   ", entry)
+manifest_size = os.path.getsize(os.path.join(ARCH, "_MANIFEST.md"))
+print(f"[结果] 已移动 {len([entry for entry in log if not entry.get('skipped')])} 项；"
+      f"清单 _archive/_MANIFEST.md（{manifest_size} 字节）")
+print(f"[门禁] 归档引起断链 {n_cause} + 归档路径不可解析 {len(unres)} = {n_cause + len(unres)} "
+      f"=> {'PASS（归档零断链）' if n_cause + len(unres) == 0 else 'FAIL（必须处置）'}")
+sys.exit(0 if n_cause + len(unres) == 0 else 4)
--- a/archive-plan.py
+++ b/archive-plan.py
@@ -1,6 +1,209 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement archive-plan.py."""
+"""archive-plan.py —— 一次性脚本归档计划器（默认只出清单，不移动任何文件）
+
+背景：仓库根目录积累了 2000+ 个批次一次性脚本（`_9req_*` / `_8req_*` / `_audit_b86r2_*` 等），
+      与长期门禁工具混在一起，稀释了「哪些文件是有意义的」这一点，
+      也让 `check-project` 与人的注意力都失去信噪比。
+
+本脚本做的事：把根目录脚本按批次族归类，输出搬迁计划（源 → 目标）与体积统计。
+              默认 **dry-run**，不移动任何文件；`--apply` 需同时给 `--confirm`。
+
+安全设计：
+  - 被 AGENTS.md / DEMAND_WORKFLOW.md 等治理文档引用的文件一律列为「保护」，永不进入搬迁计划
+  - 长期门禁工具（deploy_gate / panel-check / announce / write-lock 等）无条件保护
+  - 遵循规则0.16「优先改名/移动到备份目录，而非删除」——本脚本只做 mv，不做 rm
+
+用法：
+    python archive-plan.py                     # dry-run，只打印计划
+    python archive-plan.py --family _9req      # 只看某一族
+    python archive-plan.py --json              # 机器可读
+    python archive-plan.py --apply --confirm   # 真正执行（需二次确认）
+"""
+
+import argparse
+import json
+import os
+import re
+import shutil
 import sys
-print("TODO")
-sys.exit(2)
+
+# 长期门禁/工具：永不搬迁
+PROTECTED = {
+    "announce.py", "check-project.ps1", "demand-gate.py", "deploy_gate.py",
+    "panel-check.py", "rcon_lib.py", "register-file.ps1", "taletown-brief.py",
+    "update-progress.ps1", "verify-architecture.py", "verify-rule011.ps1",
+    "write-lock.ps1", "writeback-check.py", "archive-plan.py",
+}
+
+# 治理文档：出现在这些文档里的文件名视为「被引用」，列为保护。
+# 注意：**刻意排除 FILE_REGISTRY.md** —— 它登记了仓库里每个文件，
+#      拿它当「仍在使用」的证据会导致 100% 全保护。
+GOVERNANCE_DOCS = (
+    "AGENTS.md", "DEMAND_WORKFLOW.md", "CLAUDE.md", "PROJECT.md", "CONFIG.md",
+    "TROUBLESHOOT.md", "BATCH_BOARD.md", "PLUGIN_COMMAND_REGISTRY.md",
+    "COSMETIC_PACK_SPEC.md", "SERVER_ARCHITECTURE_新服.md",
+    "INSTANCE_ALLOCATION_PLAN_实例与资源分配规划_20260910.md",
+)
+
+# 只处理这些扩展名
+TARGET_EXT = (".py", ".ps1")
+
+# 一次性脚本的命名特征（批次族）
+FAMILY_PATTERNS = (
+    re.compile(r"^(?P<fam>_\d+req)"),                 # _9req_ / _8req_ / _5req_
+    re.compile(r"^(?P<fam>_audit_b\d+r?\d*)"),        # _audit_b86r2_
+    re.compile(r"^(?P<fam>_b\d+)"),                   # _b100_
+    re.compile(r"^(?P<fam>_5fix)"),
+    re.compile(r"^(?P<fam>_\d+fix)"),
+    re.compile(r"^(?P<fam>_panel_\w+)"),
+    re.compile(r"^(?P<fam>_\w+?)_\d"),                # 兜底: _xxx_1
+)
+
+
+def find_root(start):
+    """向上找含 AGENTS.md 的项目根，最多 12 层。"""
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
+    """拼接路径并断言仍在 root 之内，防越界。"""
+    candidate = os.path.realpath(os.path.join(root, *parts))
+    root_real = os.path.realpath(root)
+    if candidate != root_real and not candidate.startswith(root_real + os.sep):
+        raise ValueError(f"路径越界: {candidate}")
+    return candidate
+
+
+def referenced_names(root):
+    """收集治理文档里出现过的文件名。"""
+    names = set()
+    for doc in GOVERNANCE_DOCS:
+        path = safe_join(root, doc)
+        if not os.path.isfile(path):
+            continue
+        with open(path, "r", encoding="utf-8", errors="replace") as fh:
+            text = fh.read()
+        for token in re.findall(r"[A-Za-z0-9_\-]+\.(?:py|ps1)", text):
+            names.add(token)
+    return names
+
+
+def family_of(name):
+    """按命名特征归类到批次族；无特征归 _misc。"""
+    for pattern in FAMILY_PATTERNS:
+        match = pattern.match(name)
+        if match:
+            return match.group("fam")
+    return "_misc"
+
+
+def main():
+    parser = argparse.ArgumentParser(description="一次性脚本归档计划器（默认 dry-run）")
+    parser.add_argument("--family", help="只看某一族")
+    parser.add_argument("--json", action="store_true")
+    parser.add_argument("--apply", action="store_true", help="执行搬迁（需配合 --confirm）")
+    parser.add_argument("--confirm", action="store_true", help="二次确认")
+    parser.add_argument("--root", help="项目根目录")
+    args = parser.parse_args()
+
+    root = (os.path.realpath(args.root) if args.root
+            else find_root(os.path.dirname(os.path.abspath(__file__))))
+    refs = referenced_names(root)
+
+    families = {}
+    protected_hits = []
+
+    for name in sorted(os.listdir(root)):
+        path = safe_join(root, name)
+        if not os.path.isfile(path):
+            continue
+        if not name.endswith(TARGET_EXT):
+            continue
+        if name in PROTECTED:
+            continue
+        if name in refs:
+            protected_hits.append(name)
+            continue
+        if not name.startswith("_"):
+            continue  # 只动下划线前缀的一次性脚本，普通脚本不碰
+        family = family_of(name)
+        families.setdefault(family, []).append((name, os.path.getsize(path)))
+
+    if args.family:
+        families = {key: value for key, value in families.items() if key == args.family}
+
+    total_files = sum(len(items) for items in families.values())
+    total_bytes = sum(size for items in families.values() for _name, size in items)
+
+    if args.json:
+        print(json.dumps({
+            "root": root,
+            "protected_by_docs": sorted(protected_hits),
+            "families": {
+                key: {"count": len(items),
+                      "bytes": sum(size for _name, size in items),
+                      "samples": [name for name, _size in items[:5]]}
+                for key, items in sorted(families.items(), key=lambda kv: -len(kv[1]))
+            },
+            "total_files": total_files,
+            "total_bytes": total_bytes,
+            "mode": "apply" if (args.apply and args.confirm) else "dry-run",
+        }, ensure_ascii=False, indent=2))
+        return 0
+
+    print("一次性脚本归档计划（规则0.16：只做 mv 到归档目录，不执行 rm）")
+    print(f"  项目根: {root}")
+    print(f"  待搬迁: {total_files} 个文件 / {total_bytes / 1024 / 1024:.1f} MB")
+    if protected_hits:
+        print(f"  已保护（被治理文档引用，不搬）: {len(protected_hits)} 个")
+        print("       " + "、".join(sorted(protected_hits)[:12])
+              + (" ..." if len(protected_hits) > 12 else ""))
+    print("")
+
+    print(f"  {'族':<22} {'文件数':>7} {'体积':>10}   样例")
+    for family, items in sorted(families.items(), key=lambda kv: -len(kv[1]))[:25]:
+        size = sum(item_size for _name, item_size in items) / 1024 / 1024
+        samples = "、".join(name for name, _size in items[:3])
+        if len(items) > 3:
+            samples += " ..."
+        print(f"  {family:<22} {len(items):>7} {size:>9.2f}M   {samples}")
+
+    print("")
+    print("  目标位置: _archive/<族>/<文件名>（保持文件名不变，便于按引用回查）")
+
+    if args.apply:
+        if not args.confirm:
+            print("\nREFUSED: --apply 必须同时给 --confirm（本脚本不做无审阅的批量搬迁）")
+            return 3
+        moved = 0
+        for family, items in families.items():
+            target_dir = safe_join(root, "_archive", family)
+            os.makedirs(target_dir, exist_ok=True)
+            for name, _size in items:
+                source = safe_join(root, name)
+                destination = safe_join(target_dir, name)
+                if os.path.exists(destination):
+                    print(f"  SKIP (已存在): {name}")
+                    continue
+                shutil.move(source, destination)
+                moved += 1
+        print(f"\nDONE: 已搬迁 {moved} 个文件到 _archive/")
+        return 0
+
+    print("\n本次为 dry-run，未移动任何文件。")
+    print("正式执行前请按规则0.16 核对本清单，然后跑：")
+    print("  python archive-plan.py --apply --confirm")
+    return 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/writeback-check.py
+++ b/writeback-check.py
@@ -1,6 +1,290 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement writeback-check.py."""
+"""writeback-check.py —— 四方回写一致性校验（只读）
+
+规则0.22 规定：批次销账前必须回写「图谱 §6.1/§九 + instance_registry + PLAN + CHANGELOG」，
+四处缺一视为变更未完成。本脚本把其中**可机器判定**的部分做成检查，其余如实标为人工复核。
+
+检查项：
+  C1 [未归批]      出现在 CHANGELOG 但从未在 BATCH_BOARD 登记的批次号（违反规则0.17）
+  C2 [销账无记账]  BATCH_BOARD 中标记为执行完毕/已上线的批次，在 CHANGELOG 里查不到
+  C3 [图谱未回写]  BATCH_BOARD 中标记执行完毕的批次，在架构图谱里查不到引用（⚠️ 需人工复核：
+                   并非所有批次都影响架构拓扑，例如纯面板批、纯封禁批）
+  C4 [清单文件缺失] 批次块中出现的仓库内相对路径文件不存在
+
+退出码：0 = 无漂移 / 1 = 有漂移 / 2 = 必需文件缺失
+
+用法：python writeback-check.py [--json] [--verbose]
+"""
+
+import argparse
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+FILES = {
+    "board": "BATCH_BOARD.md",
+    "changelog": "CHANGELOG.md",
+    "arch": "SERVER_ARCHITECTURE_新服.md",
+}
+
+# 批次号识别。
+# ⚠️ 不能用 \b 词边界：Unicode 下中文字符也属 \w，所以「中文紧邻 B-85」时 \b 不成立，
+#    会漏检。改用「前后不是 [A-Za-z0-9-]」的显式断言。
+BATCH_ID = re.compile(r"(?<![A-Za-z0-9-])B-[A-Z0-9][A-Z0-9-]{1,24}(?![A-Za-z0-9-])")
+DONE_WORDS = ("执行完毕", "已执行", "已上线", "销账", "已完成")
+
+# 明显不是批次号的白名单（避免把 IP、版本号等误判）
+ID_FALSE_POSITIVE = {"B-V", "B-2B"}
+
+
+def find_project_root(start):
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
+def safe_join(root, name):
+    candidate = os.path.realpath(os.path.join(root, name))
+    root_real = os.path.realpath(root)
+    if candidate != root_real and not candidate.startswith(root_real + os.sep):
+        raise ValueError(f"路径越界: {candidate}")
+    return candidate
+
+
+def read_text(path):
+    if not os.path.isfile(path):
+        return None
+    with open(path, "r", encoding="utf-8", errors="replace") as fh:
+        return fh.read()
+
+
+def collect_ids(text):
+    """返回 {批次ID: 首次出现的行号}。"""
+    found = {}
+    for idx, line in enumerate(text.splitlines(), 1):
+        for match in BATCH_ID.finditer(line):
+            batch_id = match.group(0).rstrip("-")
+            if batch_id in ID_FALSE_POSITIVE:
+                continue
+            if batch_id not in found:
+                found[batch_id] = idx
+    return found
+
+
+def board_sections(board_text):
+    """按 `###` 标题切出批次块，返回 [(batch_id, header_line, body_text, header_lineno)]。"""
+    lines = board_text.splitlines()
+    sections = []
+    current = None
+    for idx, line in enumerate(lines, 1):
+        if line.startswith("### "):
+            if current:
+                sections.append(current)
+            match = BATCH_ID.search(line)
+            current = [match.group(0).rstrip("-") if match else None, line, [line], idx]
+        elif current:
+            current[2].append(line)
+    if current:
+        sections.append(current)
+    out = []
+    for batch_id, header, body, lineno in sections:
+        if batch_id:
+            out.append((batch_id, header, "\n".join(body), lineno))
+    return out
+
+
+def repo_paths_in(text):
+    """抽取看起来是本仓库内相对路径的文件名。"""
+    hits = set()
+    for token in re.findall(
+            r"[A-Za-z0-9_./\-\u4e00-\u9fff]+\.(?:md|py|ps1|json|yml|yaml|sh|jar|txt)", text):
+        if token.startswith("/") or token.startswith("./"):
+            continue
+        if "/" in token and token.split("/")[0] not in ("_ttc_v2", "_panels_active",
+                                                        "_panel_mirror", "_demands", "backups"):
+            continue
+        hits.add(token)
+    return hits
+
+
+def registered_files(registry_text):
+    """从 FILE_REGISTRY.md 抽取已登记的文件名集合（表格第一列）。"""
+    names = set()
+    for line in registry_text.splitlines():
+        stripped = line.strip()
+        if not stripped.startswith("|"):
+            continue
+        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
+        if not cells:
+            continue
+        first = cells[0].replace("`", "").strip()
+        if not first or first.startswith("---") or first in ("文件名", "File"):
+            continue
+        names.add(first)
+    return names
+
+
+ARCH_RULE_EFFECTIVE = "2026-08-28"
+
+
+def header_date(header):
+    """从批次标题里取日期，返回 YYYY-MM-DD 或 None。"""
+    match = re.search(r"(20\d{2})-(\d{2})-(\d{2})", header)
+    if match:
+        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
+    match = re.search(r"\b(\d{2})-(\d{2})\b", header)
+    if match:
+        return f"2026-{match.group(1)}-{match.group(2)}"
+    return None
+
+
+def main():
+    parser = argparse.ArgumentParser(description="四方回写一致性校验（只读）")
+    parser.add_argument("--json", action="store_true", help="输出 JSON")
+    parser.add_argument("--verbose", action="store_true", help="列出通过项的细节")
+    parser.add_argument("--root", help="项目根目录")
+    args = parser.parse_args()
+
+    root = (os.path.realpath(args.root) if args.root
+            else find_project_root(os.path.dirname(os.path.abspath(__file__))))
+
+    texts = {}
+    missing = []
+    for key, name in FILES.items():
+        path = safe_join(root, name)
+        texts[key] = read_text(path)
+        if texts[key] is None:
+            missing.append(name)
+    registry_text = read_text(safe_join(root, "FILE_REGISTRY.md"))
+    if registry_text is None:
+        missing.append("FILE_REGISTRY.md")
+    if missing:
+        print(f"ERROR: 缺少必需文件: {', '.join(missing)}")
+        return 2
+
+    registry = registered_files(registry_text)
+    board_ids = collect_ids(texts["board"])
+    clog_ids = collect_ids(texts["changelog"])
+    arch_ids = collect_ids(texts["arch"])
+
+    sections = board_sections(texts["board"])
+
+    findings = {
+        "unregistered": [],
+        "no_changelog": [],
+        "no_arch": [],
+        "no_arch_historical": [],
+        "missing_files": [],
+    }
+
+    # C1 出现在 CHANGELOG 但未在 BATCH_BOARD 登记
+    for batch_id in sorted(clog_ids, key=lambda item: clog_ids[item]):
+        if batch_id not in board_ids:
+            findings["unregistered"].append(
+                {"id": batch_id, "changelog_line": clog_ids[batch_id]})
+
+    # C2 / C3 批次块级别
+    for batch_id, header, body, lineno in sections:
+        done = any(word in header for word in DONE_WORDS)
+        if not done:
+            continue
+        if batch_id not in clog_ids:
+            findings["no_changelog"].append({"id": batch_id, "board_line": lineno})
+        if batch_id not in arch_ids:
+            date = header_date(header)
+            if date and date < ARCH_RULE_EFFECTIVE:
+                # 图谱回写义务自 BATCH_BOARD 硬规则6（2026-08-28）起生效，之前的批次不受约束
+                findings["no_arch_historical"].append(
+                    {"id": batch_id, "board_line": lineno, "date": date})
+            else:
+                findings["no_arch"].append(
+                    {"id": batch_id, "board_line": lineno, "date": date or "未标注日期"})
+
+    # C4 只检查「已在 FILE_REGISTRY 登记、但磁盘上不存在」的仓库文件（低噪声高信号）
+    for batch_id, header, body, lineno in sections:
+        for rel in repo_paths_in(body):
+            if rel in registry and not os.path.exists(safe_join(root, rel)):
+                findings["missing_files"].append(
+                    {"id": batch_id, "path": rel, "board_line": lineno})
+
+    total = sum(len(findings[key]) for key in
+                ("unregistered", "no_changelog", "no_arch", "missing_files"))
+    rc = 1 if total else 0
+
+    if args.json:
+        print(json.dumps({
+            "root": root,
+            "counts": {
+                "board_ids": len(board_ids),
+                "changelog_ids": len(clog_ids),
+                "arch_ids": len(arch_ids),
+                "batch_sections": len(sections),
+            },
+            "findings": findings,
+            "drift_total": total,
+        }, ensure_ascii=False, indent=2))
+        return rc
+
+    print("四方回写一致性校验（只读）")
+    print(f"  项目根: {root}")
+    print(f"  批次号: BATCH_BOARD {len(board_ids)} 个 ｜ CHANGELOG {len(clog_ids)} 个"
+          f" ｜ 架构图谱 {len(arch_ids)} 个")
+    print(f"  批次块: BATCH_BOARD 中 {len(sections)} 个 `###` 区块"
+          f" ｜ FILE_REGISTRY 已登记文件 {len(registry)} 个")
+
+    def dump(title, items, formatter):
+        if not items:
+            print(f"\n[PASS] {title}")
+            return
+        print(f"\n[DRIFT] {title}  ({len(items)} 项)")
+        for item in items[:40]:
+            print("   " + formatter(item))
+        if len(items) > 40:
+            print(f"   ... 另有 {len(items) - 40} 项")
+
+    dump("C1 未归批（CHANGELOG 有、BATCH_BOARD 无）", findings["unregistered"],
+         lambda item: f"{item['id']}  (CHANGELOG 首见第 {item['changelog_line']} 行)")
+    dump("C2 销账无记账（BATCH_BOARD 标执行完毕、CHANGELOG 查不到）",
+         findings["no_changelog"],
+         lambda item: f"{item['id']}  (BATCH_BOARD 第 {item['board_line']} 行)")
+    dump("C3 图谱未回写（仅计 2026-08-28 规则生效后的批次）", findings["no_arch"],
+         lambda item: f"{item['id']}  (日期 {item['date']} ｜ BATCH_BOARD 第 {item['board_line']} 行)")
+    dump("C4 清单文件缺失（已登记于 FILE_REGISTRY 但磁盘不存在）",
+         findings["missing_files"],
+         lambda item: f"{item['id']} -> {item['path']}")
+
+    historical = findings["no_arch_historical"]
+    if historical:
+        print(f"\n[INFO] 规则生效前（2026-08-28 之前）未回写图谱的批次 {len(historical)} 个，"
+              f"不计入漂移，仅供参考")
+        print("       " + "、".join(item["id"] for item in historical[:20])
+              + (" ..." if len(historical) > 20 else ""))
+
+    if findings["no_arch"]:
+        print("\n⚠️ C3 是**候选清单不是违规清单**：纯权限/封禁/面板/运行时开关类批次"
+              "本就不影响架构拓扑，")
+        print("   无需回写图谱。逐项人工判定口径 = 该批次是否改变了 §6.1 的"
+              "实例/端口/核/堆/核心/插件清单。")
+
+    print("")
+    if total == 0:
+        print("结果: PASS —— 未发现可机器判定的回写漂移")
+        print("⚠️ 注意: PLAN 论证与「权威边界」属人工判断，本脚本不覆盖"
+              "（DEMAND_WORKFLOW.md 第八节同口径）")
+    else:
+        print(f"结果: DRIFT —— 共 {total} 项待处置")
+        print("处置口径: C1 补登记或说明豁免；C2 补 CHANGELOG；"
+              "C3 逐项人工判定是否需回写图谱；C4 修正路径或补文件")
+    return rc
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/memory-compress.py
+++ b/memory-compress.py
@@ -1,6 +1,124 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement memory-compress.py."""
+"""MEMORY.md 索引压缩（无损知识、只动指针行）——服主批准的「第 1 项」。
+
+两把无损杠杆（都不删任何记忆文件，正文与全量目录一律不动）：
+  A) 正文（去 frontmatter 后）逐字节相同的重复条目 ⇒ 索引只保留一行
+  B) 超过 --cap 字节的条目行 ⇒ 只截短「说明字段」（钩子），标题与链接原样保留
+     钩子只是提醒，完整内容在记忆文件里，且 `python memory-index.py find` 全库可检索
+     **仅当索引本身已紧张（去重后仍 >20000 字节）才做 B**，不紧张的索引不为整齐丢细节
+
+默认 dry-run；--apply 才写，写前先在 _trash/ 落带时间戳备份，写后复测体积与链接可解析性。
+"""
+import datetime
+import hashlib
+import io
+import os
+import re
+import shutil
 import sys
-print("TODO")
-sys.exit(2)
+
+APPLY = "--apply" in sys.argv
+CAP = 200
+for arg in sys.argv:
+    if arg.startswith("--cap="):
+        CAP = int(arg.split("=", 1)[1])
+try:
+    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
+except Exception:
+    pass
+
+DIRS = {
+    'proj': r'workspace',
+    'user': r'workspace',
+}
+LN = re.compile(r"^- \[(?P<title>.*?)\]\((?P<file>.*?)\)( — (?P<hook>.*))?$")
+REPO = os.path.dirname(os.path.abspath(__file__))
+
+
+def body_of(path):
+    """取 frontmatter 之后的正文；无 frontmatter 时返回全文。"""
+    text = io.open(path, encoding="utf-8", errors="replace").read()
+    parts = text.split("---")
+    return parts[2] if (text.startswith("---") and len(parts) >= 3) else text
+
+
+def resolve(memdir, ref):
+    return ref if os.path.isabs(ref) else os.path.join(memdir, ref)
+
+
+def trim(line, cap):
+    """只截钩子，保持 `- [标题](文件) — 钩子…` 结构完整。"""
+    size = len(line.encode("utf-8"))
+    if size <= cap:
+        return line, 0
+    match = LN.match(line)
+    if not match or not match.group("hook"):
+        return line, 0
+    head = "- [%s](%s) — " % (match.group("title"), match.group("file"))
+    keep = cap - len(head.encode("utf-8")) - 3  # 预留 " …"
+    hook = match.group("hook")
+    while keep > 0 and len((head + hook[:keep] + " …").encode("utf-8")) > cap:
+        keep -= 1
+    if keep <= 0:
+        return line, 0
+    shortened = head + hook[:keep] + " …"
+    return shortened, size - len(shortened.encode("utf-8"))
+
+
+total_saved = 0
+for tag, directory in DIRS.items():
+    memory_path = os.path.join(directory, "MEMORY.md")
+    lines = io.open(memory_path, encoding="utf-8").read().split("\n")
+    before = len("\n".join(lines).encode("utf-8"))
+    indexed = [(idx, LN.match(line)) for idx, line in enumerate(lines)]
+    entries = [(idx, match) for idx, match in indexed if match]
+
+    groups = {}
+    for idx, match in entries:
+        path = resolve(directory, match.group("file"))
+        key = (hashlib.sha256(body_of(path).encode("utf-8")).hexdigest()
+               if os.path.isfile(path) else "MISS" + match.group("file"))
+        groups.setdefault(key, []).append(idx)
+    drop = {idx for members in groups.values() if len(members) > 1 for idx in members[1:]}
+    kept = [line for idx, line in enumerate(lines) if idx not in drop]
+
+    # 钩子截短只对「确实吃紧」的索引做：已经很空的索引没必要为了整齐丢细节
+    do_trim = len("\n".join(kept).encode("utf-8")) > 20000
+    trimmed = 0
+    out = []
+    for line in kept:
+        new_line, saved = trim(line, CAP) if do_trim else (line, 0)
+        if saved:
+            trimmed += 1
+        out.append(new_line)
+    after = len("\n".join(out).encode("utf-8"))
+    total_saved += before - after
+    dup_groups = sum(1 for members in groups.values() if len(members) > 1)
+    print("[%s] %d 字节 / %d 条  ->  %d 字节 / %d 条   "
+          "（重复组 %d 省 %d 行；截短钩子 %d 行%s）"
+          % (tag, before, len(entries), after, len(entries) - len(drop), dup_groups,
+             len(drop), trimmed,
+             "" if do_trim else "；索引不紧张，本轮不截钩子"))
+    if after >= 25000:
+        print('   ⚠️ 仍在 25000 上限之上，需要服主拍板降级一部分条目为"仅目录可见"')
+    if not APPLY:
+        continue
+    backup = os.path.join(REPO, "_trash", "MEMORY_md.bak.%s.%s"
+                          % (datetime.datetime.now().strftime("%Y%m%d%H%M%S"), tag))
+    os.makedirs(os.path.dirname(backup), exist_ok=True)
+    shutil.copy2(memory_path, backup)
+    tmp = memory_path + ".wtmp"
+    with io.open(tmp, "w", encoding="utf-8", newline="") as fh:
+        fh.write("\n".join(out))
+    os.replace(tmp, memory_path)
+    # 写后复验：每条链接都必须指向真实文件
+    check = io.open(memory_path, encoding="utf-8").read().split("\n")
+    bad = [LN.match(line).group("file") for line in check
+           if LN.match(line) and not os.path.isfile(resolve(directory, LN.match(line).group("file")))]
+    print("   备份 -> %s（%d 字节）" % (backup, os.path.getsize(backup)))
+    print("   回读：%d 字节 / %d 条，链接不可解析 = %d %s"
+          % (len("\n".join(check).encode("utf-8")),
+             sum(1 for line in check if LN.match(line)), len(bad), bad[:4]))
+
+print("\n合计省 %d 字节（%s）" % (total_saved, "已写入" if APPLY else "dry-run，加 --apply 生效"))
--- a/phy-upload.py
+++ b/phy-upload.py
@@ -1,6 +1,104 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement phy-upload.py."""
+"""phy-upload.py —— 上传单个文件到物理机 43.226.129.88（B-WORLD-GUARD 批次新增）
+
+为什么需要它：本批次要把 `world-inventory-guard.sh` 送到物理机，而项目既有的
+`scp_new.py` 指向**雨云新服**（本次实测对物理机超时）；归档目录里的上传器都是批次专用脚本。
+本脚本只做一件事：SFTP put 一个文件，并回读远端 md5 与大小做双端比对（规则0.13 #4 部署四验之一）。
+
+凭据处理：**复用 `ssh_phy.py` 的 connect()**——凭据只有一份来源（panel_config.json），
+本脚本不读凭据、不打印凭据、不把凭据放进 argv。
+
+用法：
+    python phy-upload.py <本地文件> <远端绝对路径>
+"""
+
+import hashlib
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+try:
+    import ssh_phy
+except ImportError:  # 本脚本单独拷出时也能给出可读提示，而不是一上来就 traceback
+    ssh_phy = None
+
+# 远端路径白名单：只允许字母数字/下划线/点/斜杠/连字符。
+# 目的不是防「我」，而是防「拼接进远端 shell 的字符串被注入」（本路径会进 exec_command）。
+SAFE_REMOTE = re.compile(r"^/[A-Za-z0-9_./\-]+$")
+
+
+def md5_local(path):
+    digest = hashlib.md5()
+    with open(path, "rb") as fh:
+        for chunk in iter(lambda: fh.read(65536), b""):
+            digest.update(chunk)
+    return digest.hexdigest()
+
+
+def sha256_local(path):
+    digest = hashlib.sha256()
+    with open(path, "rb") as fh:
+        for chunk in iter(lambda: fh.read(65536), b""):
+            digest.update(chunk)
+    return digest.hexdigest()
+
+
+def main():
+    if len(sys.argv) != 3:
+        print(__doc__)
+        return 3
+    local, remote = sys.argv[1], sys.argv[2]
+
+    if not os.path.isfile(local):
+        print(f"ERROR: 本地文件不存在: {local}")
+        return 3
+    if not SAFE_REMOTE.match(remote):
+        print("ERROR: 远端路径含白名单外字符（只允许 / 字母 数字 _ . -）")
+        return 3
+
+    size = os.path.getsize(local)
+    local_md5 = md5_local(local)
+    local_sha = sha256_local(local)
+    print(f"本地: {local}  {size} 字节")
+    print(f"  md5    = {local_md5}   (项目部署四验口径)")
+    print(f"  sha256 = {local_sha}")
+
+    if ssh_phy is None:
+        print("ERROR: 缺少 ssh_phy.py（本脚本复用它的 connect() 读取唯一凭据来源）")
+        return 3
+
+    cfg = ssh_phy.load_cfg() if hasattr(ssh_phy, "load_cfg") else None
+    if not isinstance(cfg, dict) or "host" not in cfg:
+        # ssh_phy.connect() 需要「扁平」结构（host/port/user/password 在顶层），
+        # 而 panel_config.json 里这些字段在 servers.<name>.ssh 之下 —— 必须取 .ssh 子字典。
+        import json
+        with open(ssh_phy.CFG, "r", encoding="utf-8") as fh:
+            data = json.load(fh)
+        cfg = data["servers"]["newphy"]["ssh"]
+
+    cli = ssh_phy.connect(cfg)
+    try:
+        sftp = cli.open_sftp()
+        sftp.put(local, remote)
+        stat_result = sftp.stat(remote)
+        sftp.close()
+
+        _stdin, stdout, _stderr = cli.exec_command(
+            f"md5sum {remote}; wc -c < {remote}", timeout=60)
+        remote_out = stdout.read().decode("utf-8", errors="replace").strip()
+    finally:
+        cli.close()
+
+    print(f"远端: {remote}")
+    print(remote_out)
+
+    remote_md5 = remote_out.split()[0] if remote_out else ""
+    match = (remote_md5 == local_md5) and (str(stat_result.st_size) == str(size))
+    print(f"双端比对: {'MATCH' if match else 'MISMATCH'}  "
+          f"(远端 {stat_result.st_size} 字节)")
+    return 0 if match else 1
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/rcon-query.py
+++ b/rcon-query.py
@@ -1,6 +1,181 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement rcon-query.py."""
+"""rcon-query.py — 只读 RCON 查询（白名单限定；公告仍只允许走 announce.py）
+
+为什么单独做一个
+    批次验证需要「命令面是否真的注册成功」的实证（规则0.20-3：只验证命令能执行不算通过，
+    要看功能面是否真的在线）。RCON 查询是最直接的证据来源。但 RCON 通道同时也能广播公告，
+    而规则0.25 规定**公告只能走 `announce.py`**（唯一实现、配色内置、发送后回读校验）。
+    因此本工具用**白名单**把命令面锁死为只读查询，从工具层面消除「顺手用它发公告」的可能。
+
+白名单（仅这些形式被接受）
+    list / plugins / tps / version
+    lp listgroups / lp info / lp userinfo <name> / lp groupinfo <name>
+    cc | cc help
+    qs | qs help
+    ttbb | ttbb help | ttbb status
+
+安全与凭据
+    - RCON 口令只从 `panel_config.json` 读取，**不打印、不落盘、不进 argv**
+    - RCON 只连目标机 `127.0.0.1`（经 SSH 在目标机本地发起），不暴露到公网
+    - 全链路超时（socket ≤10s，SSH ≤60s），无无超时 recv 循环（规则0.15）
+
+用法
+    python rcon-query.py --target new --cmd "plugins"
+    python rcon-query.py --target new --cmd "lp listgroups"
+"""
+import argparse
+import base64
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+import paramiko
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+KEYMAP = {"new": "new", "phy": "newphy", "old": "old", "test": "test"}
+
+# 白名单：只读查询（正则锚定，避免 "cc give ..." 之类写入型命令被前缀放行）
+ALLOW = [
+    r"list", r"plugins", r"tps", r"version",
+    # B-170/B-171 验收所需：TTC 的两条纯只读状态命令（不回写任何数据，不改任何权限）
+    r"tt\s+api", r"ttapi", r"ttmg\s+status", r"ttbb\s+status",
+    # B-179 验收所需：MineralSell 的额度查询（纯只读 —— sendQuotaReport 只发消息，不写任何数据）
+    #   用途：OP 可查**任意在线玩家**的最小「按组个人上限」，是「鱼/矿按组开没开」最直接的运行时证据
+    r"收购\s+quota(\s+\S+)?", r"gou\s+quota(\s+\S+)?",
+    r"lp\s+listgroups", r"lp\s+info", r"lp\s+userinfo\s+\S+", r"lp\s+groupinfo\s+\S+",
+    r"luckperms\s+listgroups", r"luckperms\s+info",
+    r"luckperms\s+userinfo\s+\S+", r"luckperms\s+groupinfo\s+\S+",
+    # 只读权限判定（不改变任何权限数据）
+    r"lp\s+user\s+\S+\s+permission\s+check\s+[^\s]+",
+    r"lp\s+group\s+\S+\s+permission\s+check\s+[^\s]+",
+    r"luckperms\s+user\s+\S+\s+permission\s+check\s+[^\s]+",
+    r"lp\s+user\s+\S+\s+info", r"lp\s+group\s+\S+\s+info",
+    r"papi\s+parse\s+\S+\s+[^\s]+",
+    r"cc", r"cc\s+help", r"qs", r"qs\s+help",
+    r"ttbb", r"ttbb\s+help", r"ttbb\s+status",
+]
+
+REMOTE = r'''
+import os, socket, struct, sys, time
+
+HOST = "127.0.0.1"
+PORT = __PORT__
+PASSWORD = __PASS__
+COMMAND = __CMD__
+
+def pack(rid, typ, body):
+    payload = struct.pack("<ii", rid, typ) + body.encode("utf-8") + b"\x00\x00"
+    return struct.pack("<i", len(payload)) + payload
+
+def recv_exact(s, n):
+    buf = b""
+    while len(buf) < n:
+        chunk = s.recv(n - len(buf))
+        if not chunk:
+            raise IOError("connection closed early")
+        buf += chunk
+    return buf
+
+def read_packet(s):
+    """RCON 报文 = [长度:int32][请求ID:int32][类型:int32][正文][\\x00\\x00]"""
+    length = struct.unpack("<i", recv_exact(s, 4))[0]
+    data = recv_exact(s, length)
+    rid, typ = struct.unpack("<ii", data[:8])
+    return rid, typ, data[8:-2].decode("utf-8", "replace")
+
+s = socket.create_connection((HOST, PORT), timeout=10)
+s.settimeout(10)
+s.sendall(pack(1, 3, PASSWORD))
+rid, typ, body = read_packet(s)
+if rid == -1:
+    print("AUTH_FAIL")
+    sys.exit(3)
+s.sendall(pack(2, 2, COMMAND))
+
+# 多报文累积：部分插件（如 LuckPerms）的回复晚于首个报文或分多包
+chunks = []
+s.settimeout(4)
+try:
+    while True:
+        rid, typ, body = read_packet(s)
+        chunks.append(body)
+        s.settimeout(0.7)
+except Exception:
+    pass
+s.close()
+print("".join(chunks).rstrip())
+'''
+
+
+def allowed(cmd):
+    """做全串锚定匹配（lowercase），只放行白名单里的只读形式。"""
+    normalized = cmd.strip().lower()
+    return any(re.fullmatch(pattern, normalized) for pattern in ALLOW)
+
+
+def connect(target):
+    cfg = json.load(open(os.path.join(HERE, "panel_config.json"), encoding="utf-8"))
+    node = cfg["servers"][KEYMAP.get(target, target)]
+    ssh = node["ssh"]
+    keys = [os.path.expanduser(f"~/.ssh/{name}") for name in ("id_ed25519", "panelgate_ed25519")]
+    keys = [key for key in keys if os.path.exists(key)]
+    last = None
+    for kwargs in [{"key_filename": key} for key in keys] + [{"password": ssh["password"]}]:
+        try:
+            client = paramiko.SSHClient()
+            client.load_system_host_keys()
+            known = os.path.expanduser("~/.ssh/known_hosts")
+            if os.path.exists(known):
+                client.load_host_keys(known)
+            host_key = (ssh["host"] if int(ssh["port"]) == 22
+                        else "[%s]:%d" % (ssh["host"], int(ssh["port"])))
+            if client.get_host_keys().lookup(host_key) is not None:
+                client.set_missing_host_key_policy(paramiko.RejectPolicy())  # 已知主机：严格校验
+            else:
+                print(f"[提示] {host_key} 不在 known_hosts，本次采用 AutoAddPolicy"
+                      f"（建议核对指纹后登记）", file=sys.stderr)
+                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+            client.connect(ssh["host"], port=ssh["port"], username=ssh["user"], timeout=20,
+                           banner_timeout=20, auth_timeout=20, allow_agent=False,
+                           look_for_keys=False, **kwargs)
+            return client, node["rcon"]
+        except Exception as exc:  # noqa: BLE001
+            last = exc
+    raise SystemExit(f"SSH 连接失败（{target}）：{type(last).__name__}: {last}")
+
+
+def main():
+    parser = argparse.ArgumentParser()
+    parser.add_argument("--target", default="new", choices=["new", "phy", "old", "test"])
+    parser.add_argument("--cmd", required=True)
+    args = parser.parse_args()
+
+    if not allowed(args.cmd):
+        sys.exit("[拒绝] 该命令不在只读白名单内。公告请走 announce.py（规则0.25）；"
+                 "如需新增只读命令，改本文件 ALLOW 列表。")
+
+    client, rcon = connect(args.target)
+    payload = (REMOTE.replace("__PORT__", str(int(rcon["port"])))
+                     .replace("__PASS__", json.dumps(rcon["password"]))
+                     .replace("__CMD__", json.dumps(args.cmd)))
+    # 用 base64 管道喂给远端 python3：payload 仅含 base64 字符集（下方断言），
+    # 因此该行不存在可注入的输入面（脚本本体由本文件常量生成，不含外部数据）。
+    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
+    assert re.fullmatch(r"[A-Za-z0-9+/=]+", encoded), "payload 非纯 base64，拒绝拼接"
+    _stdin, stdout, stderr = client.exec_command(
+        "echo " + encoded + " | base64 -d | python3 -", timeout=60)
+    out = stdout.read().decode("utf-8", "replace")
+    err = stderr.read().decode("utf-8", "replace")
+    rc = stdout.channel.recv_exit_status()
+    client.close()
+    print(out.rstrip())
+    if err.strip():
+        print("[stderr]", err[:300])
+    if rc != 0:
+        print(f"[远端退出码] {rc}")
+
+
+if __name__ == "__main__":
+    main()
--- a/panel-check.py
+++ b/panel-check.py
@@ -1,6 +1,236 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement panel-check.py."""
+"""
+网页插件面板 —— 防漂移检查（只读）
+
+技术债「面板无自动同步」的解法之一：把「面板现在跟仓库一不一致」从靠人记
+变成一条命令可回答。
+
+用法
+  python panel-check.py            # 只读比对，报告漂移并给退出码
+
+判定
+  [改了没同步] 生产 md5 与清单不符
+  [新增未纳管] 生产有、清单无
+  [清单多余]   清单有、生产已无
+  [本地镜像落后] 仓库 `_panel_mirror/` 里的镜像件与清单/生产不同版（B-168 新增：
+                灾备件落后时，前三项全是绿的 —— 只有这一路能发现「恢复源是旧的」）
+
+退出码：0 无漂移 / 1 有漂移 / 2 尚无清单 / 3 连接或读取失败
+
+本脚本的边界（刻意为之）
+  - **纯只读**：不在本地写任何文件、不在远端落任何文件；
+  - **不做路径拼接**：清单按「全路径字符串」比对，本地不构造、不打开任何远端派生路径；
+  - 凭据只从 `panel_config.json` 读取用于本次 SSH 连接，不落盘、不回显；
+  - SSH 主机密钥严格校验（RejectPolicy），不在 known_hosts 即拒绝。
+
+清单从哪来
+  `_panel_mirror/MANIFEST.sha256`（sha256 + 两空格 + 相对路径）。它由人工确认后的
+  「已知良好」状态生成，见 AGENTS.md 规则0.25 与 `_panel_mirror/README.md`。
+"""
+import hashlib
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+import paramiko
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+CFG_PATH = os.path.join(HERE, "panel_config.json")
+MANIFEST = os.path.join(HERE, "_panel_mirror", "MANIFEST.sha256")
+
+REMOTE_ROOT = "/opt/mc-plugin-panel"
+
+# 纳入比对的范围（面板代码 + 非敏感配置）
+INCLUDE = (
+    "*.js",
+    "modules/*.js",
+    "public/*.html",
+    "public/*.js",
+    "schemas/*.js",
+    "yaml-utils.js",
+    "param-registry.json",
+    "plugin-registry.json",
+    "plugin-zh.json",
+    "feature-flags.json",
+    "package.json",
+    "yaml-lib/package.json",
+)
+
+EXCLUDE_RE = re.compile(r"(^|/)(node_modules|backups|data|downloads)/|\.bak|package-lock\.json$")
+
+
+def connect():
+    with open(CFG_PATH, encoding="utf-8") as fh:
+        cfg = json.load(fh)["servers"]["newphy"]["ssh"]
+    host, port = cfg["host"], int(cfg["port"])
+
+    # 与公告通道共用同一份 known_hosts 解析（paramiko 自带的读取器用区域编码 GBK
+    # 打开带 BOM 的 Windows known_hosts 会 UnicodeDecodeError —— 实测崩在这里）
+    from announce import add_known_host_keys  # 唯一实现，不在这里再抄一遍
+
+    client = paramiko.SSHClient()
+    if add_known_host_keys(client, host, port) == 0:
+        try:
+            client.load_system_host_keys()
+        except Exception:  # noqa: BLE001
+            pass
+
+    host_key = host if port == 22 else "[%s]:%d" % (host, port)
+    if client.get_host_keys().lookup(host_key) is None:
+        raise SystemExit("[拒绝] %s 不在 known_hosts；请先核对指纹登记后再用本脚本。" % host_key)
+    client.set_missing_host_key_policy(paramiko.RejectPolicy())
+    last = None
+    for kwargs in ([{"key_filename": os.path.expanduser("~/.ssh/id_ed25519")}]
+                   if os.path.exists(os.path.expanduser("~/.ssh/id_ed25519")) else []) + \
+                  [{"password": cfg["password"]}]:
+        try:
+            client.connect(host, port=port, username=cfg["user"], timeout=15,
+                           banner_timeout=20, auth_timeout=15, allow_agent=False,
+                           look_for_keys=False, **kwargs)
+            return client
+        except Exception as exc:  # noqa: BLE001
+            last = exc
+    raise SystemExit("SSH 连接失败: %s" % last)
+
+
+def is_dir(attr):
+    return bool(attr.st_mode & 0o040000)
+
+
+def collect(sftp, rel=""):
+    """递归收集 {相对路径: sha256}。只读，不回写任何地方。"""
+    out = {}
+    base = REMOTE_ROOT + ("/" + rel if rel else "")
+    try:
+        entries = sftp.listdir_attr(base)
+    except IOError:
+        return out
+    for entry in entries:
+        child = (rel + "/" + entry.filename) if rel else entry.filename
+        if EXCLUDE_RE.search(child):
+            continue
+        if is_dir(entry):
+            out.update(collect(sftp, child))
+        else:
+            with sftp.open(base + "/" + entry.filename, "rb") as handle:
+                data = handle.read()
+            out[child] = hashlib.sha256(data).hexdigest()
+    return out
+
+
+def wanted(rel):
+    import fnmatch
+    if EXCLUDE_RE.search(rel):
+        return False
+    return any(fnmatch.fnmatch(rel, pattern) for pattern in INCLUDE)
+
+
+def load_manifest():
+    if not os.path.exists(MANIFEST):
+        return None
+    got = {}
+    with open(MANIFEST, encoding="utf-8") as fh:
+        for line in fh:
+            line = line.strip()
+            if not line or line.startswith("#"):
+                continue
+            parts = line.split(None, 1)
+            if len(parts) == 2:
+                got[parts[1].strip()] = parts[0].strip().lower()
+    return got
+
+
+def load_local_mirror():
+    """本地 `_panel_mirror/` 里实际存着的镜像件 → {相对路径: sha256}。
+
+    为什么要查它：清单与生产比对得再干净，也回答不了「**仓库里那份恢复源是不是生产那一版**」。
+    实测到一次真实落后：`_panel_mirror/server.js` 停在旧批次，而生产已换新版 ——
+    三值比对里只有「本地 ↔ 清单」这一路能发现它。
+    灾备含义：机器故障时拿本地件恢复 = 把面板退回旧版。
+    """
+    got = {}
+    mirror_root = os.path.dirname(MANIFEST)
+    for dirpath, dirnames, filenames in os.walk(mirror_root):
+        dirnames[:] = [name for name in dirnames if name not in ("node_modules", "backups")]
+        for name in filenames:
+            if name in ("MANIFEST.sha256", "README.md") or ".bak" in name:
+                continue
+            full = os.path.join(dirpath, name)
+            rel = os.path.relpath(full, mirror_root).replace(os.sep, "/")
+            if not wanted(rel):
+                continue
+            with open(full, "rb") as fh:
+                got[rel] = hashlib.sha256(fh.read()).hexdigest()
+    return got
+
+
+def main():
+    manifest = load_manifest()
+    if manifest is None:
+        print("[提示] 尚无清单: %s" % MANIFEST)
+        print("       请先按 _panel_mirror/README.md 生成一次基线清单。")
+        return 2
+
+    try:
+        client = connect()
+        try:
+            sftp = client.open_sftp()
+            live = {key: value for key, value in collect(sftp).items() if wanted(key)}
+            sftp.close()
+        finally:
+            client.close()
+    except SystemExit:
+        raise
+    except Exception as exc:  # noqa: BLE001
+        print("[失败] 无法读取生产面板: %s: %s" % (type(exc).__name__, exc))
+        return 3
+
+    changed = sorted(key for key in live if key in manifest and manifest[key] != live[key])
+    new = sorted(key for key in live if key not in manifest)
+    gone = sorted(key for key in manifest if key not in live)
+
+    local = load_local_mirror()
+    stale = sorted(key for key in local
+                   if key in manifest and local[key].lower() != manifest[key].lower())
+    unlisted = sorted(key for key in local if key not in manifest)
+
+    print("== 网页插件面板 防漂移检查 ==")
+    print("生产在册: %d   清单登记: %d   本地镜像件: %d"
+          % (len(live), len(manifest), len(local)))
+    print()
+
+    if not (changed or new or gone or stale or unlisted):
+        print("[OK] 无漂移 —— 生产面板与清单逐文件一致，且本地镜像件与清单同版本。")
+        return 0
+
+    if changed:
+        print("[改了没同步] 与清单不符 (%d):" % len(changed))
+        for key in changed:
+            print("   ~ %-40s live=%s manifest=%s" % (key, live[key][:8], manifest[key][:8]))
+    if new:
+        print("[新增未纳管] 生产有、清单无 (%d):" % len(new))
+        for key in new:
+            print("   + %-40s %s" % (key, live[key][:8]))
+    if gone:
+        print("[清单多余] 清单有、生产已无 (%d):" % len(gone))
+        for key in gone:
+            print("   - %s" % key)
+    if stale:
+        print("[本地镜像落后] 仓库里的镜像件 ≠ 清单/生产 (%d) —— 拿它恢复会把面板退回旧版:"
+              % len(stale))
+        for key in stale:
+            print("   ! %-40s local=%s manifest=%s" % (key, local[key][:8], manifest[key][:8]))
+    if unlisted:
+        print("[镜像无清单] 本地有、清单未登记 (%d):" % len(unlisted))
+        for key in unlisted:
+            print("   ? %-40s %s" % (key, local[key][:8]))
+    print()
+    print("处置：生产侧漂移 → 确认改动为预期后按 _panel_mirror/README.md 刷新基线清单；")
+    print("      本地镜像落后 → 从生产拉回该件（`sftp.get`）后再复跑本检查。")
+    return 1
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

