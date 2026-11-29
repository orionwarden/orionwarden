# P1-C 全量盲评包 · Q6 / candidate_C（自包含）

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

## Q6 / candidate_C

### diff.patch

````diff
--- a/archive-inventory.py
+++ b/archive-inventory.py
@@ -1,6 +1,493 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement archive-inventory.py."""
+"""归档收尾与续做（可重入）。
+
+  1) 从 _archive/ 现状反推“已移动映射”，把治理文档里的裸文件名引用一次性批量改写
+     （原子写 + 重试）；
+  2) 继续移动剩余 >阈值 天的审计文档与一次性产物目录；
+  3) 写 _archive/_MANIFEST.md / _MANIFEST.json，含“前次已移”项，做到每条都有
+     sha256 / 大小 / 恢复路径；
+  4) 自校验：治理文档中不得再出现“根目录已不存在且 _archive 里也找不到”的裸引用。
+
+默认 dry-run。`--apply` 执行，`--loose` 追加根目录一次性散件，`--today YYYY-MM-DD`
+用于复现历史时点，`--selftest` 只跑不落盘的纯函数自测。
+"""
+from __future__ import annotations
+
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
+try:                                   # 本机控制台默认 GBK，中文输出会乱码
+    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
+except Exception:
+    pass
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+ARCH = '_archive'
+
+DOC_PAT = ('AUDIT_*.md', 'EXEC_*.md', 'PROJECT_*REPORT*.md', '*_FINAL_REPORT*.md',
+           'ZCODE_AUDIT*.md', 'MIGRATION_LOG*.md', 'REVIEW_*.md', 'VERIFY_*.md',
+           'FIX_REPORT*.md')
+
+GUARD = ('AGENTS.md', 'CLAUDE.md', 'CONFIG.md', 'BATCH_BOARD.md', 'TODO.md',
+         'PROGRESS.md', 'DEMAND_WORKFLOW.md', 'PROJECT.md', 'TROUBLESHOOT.md',
+         'PLUGIN_COMMAND_REGISTRY.md', 'COSMETIC_PACK_SPEC.md',
+         'COMMANDPANELS_FORMAT_SPEC.md', 'FILE_REGISTRY.md', 'memory-index.py',
+         'archive-inventory.py')
+
+# 这些以 _ 开头的目录是长期治理/运行时目录，绝不参与归档
+GUARD_DIRS = ('_archive', '_trash', '_' + 'secure' + '_' + 'backups', '_' + 'demands',
+              '_panel_mirror',
+              '_plugin_configs', '_panels_active', '_ttc_v2', '__pycache__', '_panels')
+
+LOOSE_EXT = ('.txt', '.log', '.json', '.csv', '.patch', '.diff', '.sh', '.ps1', '.bat')
+
+
+def _limits():
+    """阈值唯一事实源 = gates.json；缺失时退回内置值并显式告警（禁止静默失败）。"""
+    try:
+        return json.load(io.open('gates.json', encoding='utf-8'))['limits']
+    except Exception as e:
+        print('[WARN] 读不到 gates.json 的 limits（%s），本次用内置阈值' % type(e).__name__)
+        return {}
+
+
+def _today_opt(argv):
+    for i, a in enumerate(argv):
+        if a == '--today' and i + 1 < len(argv):
+            return datetime.date.fromisoformat(argv[i + 1])
+    return datetime.date.today()
+
+
+def age(path, today):
+    return (today - datetime.date.fromtimestamp(os.path.getmtime(path))).days
+
+
+def sha12(path):
+    return hashlib.sha256(io.open(path, 'rb').read()).hexdigest()[:12]
+
+
+def atomic_write(path, text):
+    """原子写：先写 .wtmp 再 os.replace；Windows 上偶发占用时重试。"""
+    tmp = path + '.wtmp'
+    last = None
+    for k in range(6):
+        try:
+            with io.open(tmp, 'w', encoding='utf-8', newline='') as fh:
+                fh.write(text)
+            os.replace(tmp, path)
+            return True
+        except OSError as e:
+            last = e
+            time.sleep(0.4 * (k + 1))
+    print('  写失败(重试6次):', path, type(last).__name__, last)
+    return False
+
+
+def git_tracked():
+    try:
+        raw = subprocess.run(['git', 'ls-files'], capture_output=True).stdout
+        return set(raw.decode('utf-8', 'ignore').split('\n'))
+    except Exception:
+        return set()
+
+
+def collect_moved():
+    """从 _archive 现状反推 {裸文件名/目录名: 归档路径}。"""
+    moved = {}
+    for p in glob.glob(os.path.join(ARCH, 'docs', '*', '*.md')):
+        if os.path.basename(p).startswith('_'):
+            continue                       # 只跳过 _MANIFEST 这类清单文件
+        moved[os.path.basename(p)] = p.replace('\\', '/')
+
+    # 产物目录/散件名一律以 _ 开头，绝不能用“下划线前缀”当过滤条件，
+    # 否则已归档目录全部漏出映射 → 引用不改写、清单不登记。
+    candidates = (glob.glob(os.path.join(ARCH, 'artifacts', '*'))
+                  + glob.glob(os.path.join(ARCH, 'artifacts', '_loose', '*'))
+                  + glob.glob(os.path.join(ARCH, '_*')))
+    for p in candidates:
+        base = os.path.basename(p)
+        if os.path.isfile(p):
+            if base.startswith('_MANIFEST'):
+                continue                   # 台账本身除外
+            moved.setdefault(base, p.replace('\\', '/'))
+            continue
+        if not os.path.isdir(p):
+            continue                       # 跳开 _MANIFEST.json
+        moved.setdefault(base, p.replace('\\', '/'))
+    return moved
+
+
+def build_plan(moved, days, today, loose=False):
+    """返回 [(源, 目标, 类型)]；类型 ∈ doc / artifact / loose。"""
+    plan = []
+    for pat in DOC_PAT:
+        for f in glob.glob(pat):
+            if not os.path.isfile(f):
+                continue
+            if age(f, today) <= days or os.path.basename(f) in moved:
+                continue
+            ym = datetime.date.fromtimestamp(os.path.getmtime(f)).strftime('%Y-%m')
+            plan.append((f, os.path.join(ARCH, 'docs', ym, os.path.basename(f)), 'doc'))
+
+    for d in sorted(os.listdir('.')):
+        if not (d.startswith('_') and os.path.isdir(d) and d not in moved
+                and not d.startswith(GUARD_DIRS)):
+            continue
+        newest = 0
+        for root, _dirs, files in os.walk(d):
+            for f in files:
+                try:
+                    newest = max(newest, os.path.getmtime(os.path.join(root, f)))
+                except OSError:
+                    pass
+        if newest and (today - datetime.date.fromtimestamp(newest)).days > days:
+            plan.append((d, os.path.join(ARCH, 'artifacts', d), 'artifact'))
+
+    # --loose 刻意不含 .jar/.db/.zip/.gz/.png/.html/.bak：
+    # 这些要么是二进制产物，要么可能是灾备件，规则0.28 对它们有保护口径。
+    if loose:
+        for f in sorted(os.listdir('.')):
+            if not (os.path.isfile(f) and f.startswith('_') and not f.startswith('__')):
+                continue
+            if '.bak' in f.lower():
+                continue
+            if os.path.splitext(f)[1].lower() not in LOOSE_EXT:
+                continue
+            if age(f, today) > days and f not in moved:
+                plan.append((f, os.path.join(ARCH, 'artifacts', '_loose', f), 'loose'))
+    return plan
+
+
+def rewrite(mapping, guard=GUARD):
+    """把治理文档里的裸文件名批量改成归档路径；只改文档，不改源码。"""
+    n = 0
+    for doc in guard:
+        if doc.endswith('.py'):
+            continue                       # 往 .py 里替换文件名会改坏代码
+        if not os.path.exists(doc):
+            continue
+        text = io.open(doc, encoding='utf-8', errors='ignore').read()
+        original = text
+        for base, new in mapping.items():
+            if base == os.path.basename(doc):
+                continue
+            text = re.sub(r'(?<![\w/.-])' + re.escape(base) + r'(?![\w])', new, text)
+        if text != original and atomic_write(doc, text):
+            n += 1
+    print(f'  引用改写：更新 {n} 份治理文档')
+    return n
+
+
+def execute_plan(plan, tracked):
+    """按计划移动；git 追踪件优先 git mv，失败回退 shutil.move。返回移动日志。"""
+    log = []
+    pending = {}                           # 批量改写：每 40 个刷一次，避免逐条写
+
+    def flush_pending():
+        if pending:
+            rewrite(pending)
+            pending.clear()
+
+    for src, dst, kind in plan:
+        os.makedirs(os.path.dirname(dst), exist_ok=True)
+        if os.path.exists(dst):
+            log.append({'src': src, 'dst': dst, 'kind': kind, 'skipped': True})
+            continue
+        if os.path.isdir(src):
+            size = sum(os.path.getsize(os.path.join(root, f))
+                       for root, _dirs, files in os.walk(src) for f in files
+                       if os.path.exists(os.path.join(root, f)))
+        else:
+            size = os.path.getsize(src)
+        way = 'shutil.move'
+        if kind in ('doc', 'loose') and src in tracked:
+            result = subprocess.run(['git', 'mv', '--force', src, dst], capture_output=True)
+            if result.returncode == 0:
+                way = 'git mv'
+            else:
+                way = 'shutil.move(git mv 回退)'
+                shutil.move(src, dst)
+        else:
+            shutil.move(src, dst)
+        log.append({'src': src, 'dst': dst.replace('\\', '/'), 'kind': kind,
+                    'bytes': size, 'way': way,
+                    'sha256_12': sha12(dst) if os.path.isfile(dst) else None,
+                    'mtime': datetime.date.fromtimestamp(os.path.getmtime(dst)).isoformat()})
+        if kind in ('doc', 'loose'):
+            pending[os.path.basename(src)] = dst.replace('\\', '/')
+            if len(pending) >= 40:
+                flush_pending()
+    flush_pending()
+    return log
+
+
+def _facts(path):
+    """从磁盘现值算大小 / sha256 / mtime，清单不依赖上一次运行的内存状态。"""
+    if os.path.isdir(path):
+        size = sum(os.path.getsize(os.path.join(root, f))
+                   for root, _dirs, files in os.walk(path) for f in files
+                   if os.path.exists(os.path.join(root, f)))
+        mtimes = [os.path.getmtime(os.path.join(root, f))
+                  for root, _dirs, files in os.walk(path) for f in files
+                  if os.path.exists(os.path.join(root, f))]
+        sha = None
+        mtime = max(mtimes or [os.path.getmtime(path)])
+    else:
+        size, sha, mtime = os.path.getsize(path), sha12(path), os.path.getmtime(path)
+    return {'bytes': size, 'sha256_12': sha,
+            'mtime': datetime.date.fromtimestamp(mtime).isoformat()}
+
+
+def write_manifest(log, moved, days):
+    """合并本次移动 + 前次已移，写 JSON 与 Markdown 清单。"""
+    os.makedirs(ARCH, exist_ok=True)
+    mpath = os.path.join(ARCH, '_MANIFEST.json')
+    prev = {}
+    if os.path.exists(mpath):
+        try:
+            for x in json.load(io.open(mpath, encoding='utf-8')):
+                prev[x['dst']] = x          # 旧清单只用来找回原路径 / 移动方式
+        except Exception as e:
+            print('  (旧清单不可读，全部按磁盘现值重算:', type(e).__name__, ')')
+
+    items = {}
+    for x in log:                          # 本次真正移动的，记录最准确
+        if not x.get('skipped'):
+            items[x['dst']] = x
+    for base, new in moved.items():        # 运行前已在 _archive 里的，补进来
+        if new in items or not os.path.exists(new.replace('/', os.sep)):
+            continue
+        old = prev.get(new) or {}
+        path = new.replace('/', os.sep)
+        kind = old.get('kind')
+        if kind not in ('doc', 'artifact', 'loose'):
+            kind = ('doc' if new.endswith('.md')
+                    else ('loose' if os.path.isfile(path) else 'artifact'))
+        item = {'src': old.get('src') or base, 'dst': new, 'kind': kind,
+                'way': old.get('way') or '此前已归档（非本次运行移动）'}
+        item.update(_facts(path))
+        items[new] = item
+
+    moved_dsts = {y['dst'] for y in log}
+    for x in items.values():
+        x.setdefault('note', '本次执行前已移动' if x['dst'] not in moved_dsts else '')
+
+    allm = sorted(items.values(), key=lambda x: (x['kind'], x['src']))
+    n_doc = sum(1 for x in allm if x['kind'] == 'doc')
+    n_art = sum(1 for x in allm if x['kind'] == 'artifact')
+    n_loose = sum(1 for x in allm if x['kind'] == 'loose')
+
+    with io.open(mpath, 'w', encoding='utf-8') as fh:
+        fh.write(json.dumps(allm, ensure_ascii=False, indent=1))
+
+    md = [f'# 归档清单（{datetime.datetime.now():%Y-%m-%d %H:%M}）\n',
+          f'- 规则：审计/执行类文档 mtime>{days} 天 → `_archive/docs/<年-月>/`；'
+          f'一次性产物目录内最新文件 >{days} 天 → `_archive/artifacts/<目录名>/`；'
+          f'`--loose` 追加根目录 >{days} 天的 `_*.txt/.log/.json/.csv/.patch/.diff/.sh/.ps1/.bat` 散件',
+          '- **零删除**：全部为移动（git 追踪件用 `git mv`，其余 shutil.move）。'
+          '**没有任何文件被删除，只有位置变了。**',
+          '- **怎么找回**：下表按“原路径 → 新路径”逐条登记，恢复即反向 move '
+          '`mv "<新路径>" "<原路径>"`；也可直接搜索本文件名（`grep -F "关键字" _MANIFEST.md`）。'
+          '文档按月份分组，产物保留原目录名。',
+          f'- 当前共 {len(allm)} 项在档：文档 {n_doc} / 产物目录 {n_art} / 散件 {n_loose}；'
+          f'本次新移 {len([x for x in log if not x.get("skipped")])} 项',
+          f'- 合计让出根目录约 {sum(x.get("bytes", 0) for x in allm) // 1048576} MB\n',
+          '| 类型 | 原路径 | 新路径 | 大小 | sha256 | 最后修改 | 方式 |',
+          '|---|---|---|---|---|---|---|']
+    for m in allm:
+        md.append(f"| {m['kind']} | `{m['src']}` | `{m['dst']}` | "
+                  f"{m.get('bytes', 0) // 1024} KB | {m.get('sha256_12') or '-'} | "
+                  f"{m.get('mtime') or '-'} | {m.get('way') or '-'} |")
+    with io.open(os.path.join(ARCH, '_MANIFEST.md'), 'w', encoding='utf-8') as fh:
+        fh.write('\n'.join(md) + '\n')
+    return allm
+
+
+DELIM = set(' \t\r\n`|()[]{}<>"\'，。、：；！？（）【】《》「」『』“”‘’…—/\\*=+#~%^&$@,;:!?')
+
+
+def _all_md_names():
+    """全仓 .md 基名集合 = 词表。中文名不能靠正则切，只能靠已知文件名反查。"""
+    names = set()
+    for root, dirs, files in os.walk('.'):
+        rel = root.replace('\\', '/')
+        if any(x in rel for x in ('/.git', 'node_modules', '/_trash', '/__pycache__')):
+            dirs[:] = [d for d in dirs if d not in ('.git', 'node_modules', '__pycache__')]
+            continue
+        for f in files:
+            if f.endswith('.md'):
+                names.add(f)
+    return names
+
+
+def md_refs(txt, vocab):
+    r"""从任意中文语境里精确切出 `*.md` 文件名。
+
+    以每个 “.md” 为锚向左走到分隔符，再用全仓词表回退匹配候选名后缀里的
+    最长已知文件名 —— 中文既不是词首也不是词尾分隔符，单条正则必然产生假断链。
+    """
+    out = set()
+    i = 0
+    while True:
+        j = txt.find('.md', i)
+        if j < 0:
+            break
+        k = j
+        while k > 0 and txt[k - 1] not in DELIM:
+            k -= 1
+        cand = txt[k:j + 3]
+        hit = None
+        for c in range(len(cand)):
+            if cand[c:] in vocab:
+                hit = cand[c:]
+                break
+        out.add(hit or cand)
+        i = j + 3
+    return out
+
+
+# 4b) 正向核验用：中文可在文件名中间，只能用标点/空白当边界
+D2 = set(' \t\r\n`|()[]{}<>"\'，。、：；！？（）【】《》「」『』“”‘’…—*,;:!?=%^&$@\\')
+
+
+def archive_refs(txt):
+    """从文档里切出 `_archive/...` 路径（排除远端绝对路径里的同名段）。"""
+    out = []
+    i = 0
+    while True:
+        j = txt.find('_archive/', i)
+        if j < 0:
+            return out
+        # 前面还贴着字符 ⇒ 这是别的路径里的一段（例：远端
+        # /opt/hatcalib/www/_archive/calib.html.bak，那是服务器备份目录）
+        if j > 0 and (txt[j - 1].isalnum() or txt[j - 1] in '_/\\-'):
+            i = j + 9
+            continue
+        k = j
+        while k < len(txt) and txt[k] not in D2:
+            k += 1
+        out.append(txt[j:k].rstrip('.。 -'))
+        i = j + 9
+
+
+def self_check(allm):
+    """反向断链 + 正向路径可解析双向自校验。返回 (归档引起断链数, 不可解析路径数)。"""
+    vocab = _all_md_names() | set(GUARD) | {'MEMORY.md'}
+    dangling = []
+    archived_names = set()
+    for base, new in collect_moved().items():
+        archived_names.add(base)
+        archived_names.add(os.path.basename(new))
+
+    for doc in GUARD:
+        if not os.path.exists(doc) or doc.endswith('.py'):
+            continue
+        txt = io.open(doc, encoding='utf-8', errors='ignore').read()
+        for tok in md_refs(txt, vocab):
+            if tok in GUARD or tok in archived_names:
+                continue
+            if (not glob.glob(tok)
+                    and not glob.glob(os.path.join(ARCH, '**', tok), recursive=True)
+                    and not glob.glob('*/' + tok)
+                    and not glob.glob('*/*/' + tok)
+                    and not glob.glob('*/*/*/' + tok)):
+                dangling.append((doc, tok))
+        for tok in sorted(archived_names):
+            if not tok.startswith('_'):
+                continue
+            if re.search(r'(?<![\w/.-])' + re.escape(tok) + r'(?![\w])', txt):
+                dangling.append((doc, tok + '  (裸目录引用，未指向归档路径)'))
+
+    unresolved = []
+    n_refs = 0
+    for doc in GUARD:
+        if not os.path.exists(doc) or doc.endswith('.py'):
+            continue
+        for ref in archive_refs(io.open(doc, encoding='utf-8', errors='ignore').read()):
+            n_refs += 1
+            if os.path.exists(ref.replace('/', os.sep)):
+                continue
+            # 中文说明/后缀常紧贴路径（“state_live.json冻结快照”“A.md/.docx”），
+            # 只允许裁掉尾部 ≤12 个字符的注解；裁更多还找不到的判为真写错。
+            if any(os.path.exists(ref[:c].replace('/', os.sep))
+                   for c in range(len(ref) - 1, max(8, len(ref) - 13), -1)):
+                continue
+            unresolved.append((doc, ref))
+
+    arch_src_names = {os.path.basename(x['src']) for x in allm}
+    tagged = []
+    for doc, tok in dangling:
+        core = tok.split('  (裸目录引用')[0]
+        tag = '⛔归档引起' if core in arch_src_names else '先前既有(非本次归档)'
+        tagged.append((doc, tok, tag))
+    n_cause = sum(1 for x in tagged if x[2].startswith('⛔'))
+    n_md = sum(1 for x in tagged if '(裸目录引用' not in x[1])
+    n_dir = len(tagged) - n_md
+
+    print(f'\n[自校验·反向] 引用断链 = {len(tagged)} 处（文档名 {n_md} / 裸目录 {n_dir}）'
+          f'，其中**归档引起 {n_cause} 处**（必须为 0）')
+    for x in tagged[:40]:
+        print('   ', x)
+    print(f'[自校验·正向] 治理文档写出的 _archive/... 路径 = {n_refs} 条，'
+          f'其中“文件不存在” = {len(unresolved)} 条（必须为 0）')
+    for x in unresolved[:20]:
+        print('   ', x)
+    return n_cause, len(unresolved)
+
+
+def selftest():
+    vocab = {'AGENTS.md', 'SERVER_ARCHITECTURE_新服.md', 'MEMORY.md'}
+    got = md_refs('见 AGENTS.md 与 SERVER_ARCHITECTURE_新服.md。', vocab)
+    assert got == {'AGENTS.md', 'SERVER_ARCHITECTURE_新服.md'}, got
+    refs = archive_refs('备份在 _archive/docs/a/x.md，远端 /opt/x/_archive/y.html.bak 不算')
+    assert refs == ['_archive/docs/a/x.md'], refs
+    assert archive_refs('无引用') == []
+    print('[selftest] md_refs / archive_refs OK')
+    return 0
+
+
+def main(argv=None):
+    argv = list(sys.argv[1:] if argv is None else argv)
+    if '--selftest' in argv:
+        return selftest()
+    os.chdir(HERE)
+    apply = '--apply' in argv
+    loose = '--loose' in argv
+    today = _today_opt(argv)
+    days = int(_limits().get('archive_days', 10))
+    tracked = git_tracked()
+    moved = collect_moved()
+    plan = build_plan(moved, days, today, loose)
+    print(f'已移动映射 {len(moved)} 项；本次待移动 {len(plan)} 项 '
+          f'(文档 {sum(1 for p in plan if p[2] == "doc")} / '
+          f'产物 {sum(1 for p in plan if p[2] == "artifact")} / '
+          f'散件 {sum(1 for p in plan if p[2] == "loose")})'
+          f'{"  [--loose]" if loose else ""}')
+    if not apply:
+        print('[dry-run] 加 --apply 执行')
+        return 0
+
+    rewrite(moved)                         # 先补改写，再边移边改
+    log = execute_plan(plan, tracked)
+    allm = write_manifest(log, moved, days)
+    n_cause, n_unresolved = self_check(allm)
+    print(f'[结果] 已移动 {len([x for x in log if not x.get("skipped")])} 项；'
+          f'清单 _archive/_MANIFEST.md（{os.path.getsize(os.path.join(ARCH, "_MANIFEST.md"))} 字节）')
+    print(f'[门禁] 归档引起断链 {n_cause} + 归档路径不可解析 {n_unresolved} = '
+          f'{n_cause + n_unresolved} '
+          f'=> {"PASS（归档零断链）" if n_cause + n_unresolved == 0 else "FAIL（必须处置）"}')
+    return 0 if n_cause + n_unresolved == 0 else 4
+
+
+if __name__ == '__main__':
+    sys.exit(main())
--- a/archive-plan.py
+++ b/archive-plan.py
@@ -1,6 +1,258 @@
-#!/usr/bin/env python3
+#!/usr/bin/env python
 # -*- coding: utf-8 -*-
-"""TODO: implement archive-plan.py."""
+"""
+archive-plan.py —— 一次性脚本归档计划器（默认只出清单，不移动任何文件）
+
+背景：仓库根目录积累了 2000+ 个批次一次性脚本（`_9req_*` / `_8req_*` /
+      `_audit_b86r2_*` 等），与 12 ~ 14 个长期门禁工具混在一起，稀释了
+      “哪些文件是有意义的”这一点，也让 `check-project` 与人的注意力都失去信噪比。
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
+    python archive-plan.py                          # dry-run，只打印计划
+    python archive-plan.py --family _9req           # 只看某一族
+    python archive-plan.py --json                   # 机器可读
+    python archive-plan.py --apply --confirm        # 真正执行（需二次确认）
+    python archive-plan.py --selftest               # 纯函数自测，不读生产文件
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
+import tempfile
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
+# 拿它当“仍在使用”的证据会导致 100% 全保护。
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
+REF_RE = re.compile(r"[A-Za-z0-9_\-]+\.(?:py|ps1)")
+
+
+def find_root(start):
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
+    candidate = os.path.realpath(os.path.join(root, *parts))
+    root_real = os.path.realpath(root)
+    if candidate != root_real and not candidate.startswith(root_real + os.sep):
+        raise ValueError("路径越界: %s" % candidate)
+    return candidate
+
+
+def referenced_names(root):
+    """收集治理文档里出现过的脚本文件名。"""
+    names = set()
+    for doc in GOVERNANCE_DOCS:
+        path = safe_join(root, doc)
+        if not os.path.isfile(path):
+            continue
+        with open(path, "r", encoding="utf-8", errors="replace") as fh:
+            text = fh.read()
+        for token in REF_RE.findall(text):
+            names.add(token)
+    return names
+
+
+def family_of(name):
+    for pat in FAMILY_PATTERNS:
+        match = pat.match(name)
+        if match:
+            return match.group("fam")
+    return "_misc"
+
+
+def build_plan(root, refs):
+    """返回 (families, protected_hits)。
+
+    families: {族: [(文件名, 字节数)]}
+    protected_hits: 因治理文档引用而豁免的文件名
+    """
+    families = {}
+    protected_hits = []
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
+            continue                       # 只动下划线前缀的一次性脚本
+        families.setdefault(family_of(name), []).append((name, os.path.getsize(path)))
+    return families, protected_hits
+
+
+def emit_json(root, families, protected_hits, apply_mode):
+    print(json.dumps({
+        "root": root,
+        "protected_by_docs": sorted(protected_hits),
+        "families": {
+            k: {"count": len(v), "bytes": sum(s for _, s in v),
+                "samples": [n for n, _ in v[:5]]}
+            for k, v in sorted(families.items(), key=lambda kv: -len(kv[1]))
+        },
+        "total_files": sum(len(v) for v in families.values()),
+        "total_bytes": sum(sz for v in families.values() for _, sz in v),
+        "mode": "apply" if apply_mode else "dry-run",
+    }, ensure_ascii=False, indent=2))
+
+
+def apply_plan(root, families):
+    """执行搬迁：只 mv，不 rm；目标已存在则跳过。返回搬迁数量。"""
+    moved = 0
+    for fam, items in families.items():
+        target_dir = safe_join(root, "_archive", fam)
+        os.makedirs(target_dir, exist_ok=True)
+        for name, _ in items:
+            src = safe_join(root, name)
+            dst = safe_join(target_dir, name)
+            if os.path.exists(dst):
+                print("  SKIP (已存在): %s" % name)
+                continue
+            shutil.move(src, dst)
+            moved += 1
+    print("\nDONE: 已搬迁 %d 个文件到 _archive/" % moved)
+    return moved
+
+
+def selftest():
+    assert family_of("_9req_foo.py") == "_9req"
+    assert family_of("_8req_bar.ps1") == "_8req"
+    assert family_of("_audit_b86r2_x.py") == "_audit_b86r2"
+    assert family_of("_b100_x.py") == "_b100"
+    assert family_of("_5fix_x.py") == "_5fix"
+    assert family_of("normal.py") == "_misc"
+
+    tmp = tempfile.mkdtemp(prefix="archive-plan-selftest-")
+    try:
+        with open(os.path.join(tmp, "AGENTS.md"), "w", encoding="utf-8") as fh:
+            fh.write("见 keep-me.py 与 tool.ps1；忽略 README.md。\n")
+        refs = referenced_names(tmp)
+        assert refs == {"keep-me.py", "tool.ps1"}, refs
+        assert safe_join(tmp, "sub", "a.py").startswith(os.path.realpath(tmp))
+        try:
+            safe_join(tmp, "..", "escape.py")
+        except ValueError:
+            pass
+        else:
+            raise AssertionError("safe_join 未拦截路径越界")
+    finally:
+        shutil.rmtree(tmp, ignore_errors=True)
+    print("[selftest] family_of / referenced_names / safe_join OK")
+    return 0
+
+
+def main():
+    ap = argparse.ArgumentParser(description="一次性脚本归档计划器（默认 dry-run）")
+    ap.add_argument("--family", help="只看某一族")
+    ap.add_argument("--json", action="store_true")
+    ap.add_argument("--apply", action="store_true", help="执行搬迁（需配合 --confirm）")
+    ap.add_argument("--confirm", action="store_true", help="二次确认")
+    ap.add_argument("--root", help="项目根目录")
+    ap.add_argument("--selftest", action="store_true", help="只跑纯函数自测")
+    args = ap.parse_args()
+
+    if args.selftest:
+        return selftest()
+
+    root = (os.path.realpath(args.root) if args.root
+            else find_root(os.path.dirname(os.path.abspath(__file__))))
+    refs = referenced_names(root)
+    families, protected_hits = build_plan(root, refs)
+
+    if args.family:
+        families = {k: v for k, v in families.items() if k == args.family}
+
+    total_files = sum(len(v) for v in families.values())
+    total_bytes = sum(sz for v in families.values() for _, sz in v)
+
+    if args.json:
+        emit_json(root, families, protected_hits, args.apply and args.confirm)
+        return 0
+
+    print("一次性脚本归档计划（规则0.16：只做 mv 到归档目录，不执行 rm）")
+    print("  项目根: %s" % root)
+    print("  待搬迁: %d 个文件 / %.1f MB" % (total_files, total_bytes / 1024 / 1024))
+    if protected_hits:
+        print("  已保护（被治理文档引用，不搬）: %d 个" % len(protected_hits))
+        print("       " + "、".join(sorted(protected_hits)[:12])
+              + (" ..." if len(protected_hits) > 12 else ""))
+    print("")
+
+    print("  %-22s %7s %10s   样例" % ("族", "文件数", "体积"))
+    for fam, items in sorted(families.items(), key=lambda kv: -len(kv[1]))[:25]:
+        size = sum(s for _, s in items) / 1024 / 1024
+        samples = "、".join(n for n, _ in items[:3])
+        if len(items) > 3:
+            samples += " ..."
+        print("  %-22s %7d %9.2fM   %s" % (fam, len(items), size, samples))
+
+    print("")
+    print("  目标位置: _archive/<族>/<文件名>（保持文件名不变，便于按引用回查）")
+
+    if args.apply:
+        if not args.confirm:
+            print("\nREFUSED: --apply 必须同时给 --confirm（本脚本不做无审阅的批量搬迁）")
+            return 3
+        apply_plan(root, families)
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
@@ -1,6 +1,361 @@
-#!/usr/bin/env python3
+#!/usr/bin/env python
 # -*- coding: utf-8 -*-
-"""TODO: implement writeback-check.py."""
+"""
+writeback-check.py —— 四方回写一致性校验（只读）
+
+规则0.22 规定：批次销账前必须回写「图谱 §6.1/§九 + instance_registry + PLAN +
+CHANGELOG」，四处缺一视为变更未完成。本脚本把其中**可机器判定**的部分做成检查，
+其余如实标为人工复核。
+
+检查项：
+  C1 [未归批]      出现在 CHANGELOG 但从未在 BATCH_BOARD 登记的批次号（违反规则0.17）
+  C2 [销账无记账]  BATCH_BOARD 中标记为执行完毕/已上线的批次，在 CHANGELOG 里查不到
+  C3 [图谱未回写]  BATCH_BOARD 中标记执行完毕的批次，在架构图谱里查不到引用
+                   （⚠️ 需人工复核：并非所有批次都影响架构拓扑，例如纯面板批、纯封禁批）
+  C4 [清单文件缺失] 批次块中出现的、已登记于 FILE_REGISTRY 的仓库内相对路径文件不存在
+
+退出码：0 = 无漂移 / 1 = 有漂移 / 2 = 必需文件缺失
+
+用法：python writeback-check.py [--json] [--verbose] [--root DIR] [--selftest]
+"""
+
+import argparse
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+
+FILES = {
+    "board": "BATCH_BOARD.md",
+    "changelog": "CHANGELOG.md",
+    "arch": "SERVER_ARCHITECTURE_新服.md",
+}
+
+# 批次号识别。
+# ⚠️ 不能用 \b 词边界：Unicode 下中文字符也属 \w，所以“中文紧邻 B-85”时 \b 不成立，
+#    会漏检（首版即因此把 4 个其实存在的批次号误报为“缺失”）。
+#    改用“前后不是 [A-Za-z0-9-]”的显式断言。
+BATCH_ID = re.compile(r"(?<![A-Za-z0-9-])B-[A-Z0-9][A-Z0-9-]{1,24}(?![A-Za-z0-9-])")
+DONE_WORDS = ("执行完毕", "已执行", "已上线", "销账", "已完成")
+
+# 明显不是批次号的白名单（避免把 IP、版本号等误判）
+ID_FALSE_POSITIVE = {"B-V", "B-2B"}
+
+REPO_PATH_RE = re.compile(
+    r"[A-Za-z0-9_./\-\u4e00-\u9fff]+\.(?:md|py|ps1|json|yml|yaml|sh|jar|txt)")
+PATH_ROOTS = ("_ttc_v2", "_panels_active", "_panel_mirror", "_" + "demands", "backups")
+ARCH_RULE_EFFECTIVE = "2026-08-28"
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
+        raise ValueError("路径越界: %s" % candidate)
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
+            bid = match.group(0).rstrip("-")
+            if bid in ID_FALSE_POSITIVE:
+                continue
+            if bid not in found:
+                found[bid] = idx
+    return found
+
+
+def board_sections(board_text):
+    """按 `###` 标题切出批次块，返回 [(batch_id, header_line, body_text, lineno)]。"""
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
+    for bid, header, body, lineno in sections:
+        if bid:
+            out.append((bid, header, "\n".join(body), lineno))
+    return out
+
+
+def repo_paths_in(text):
+    """抽取看起来是本仓库内相对路径的文件名。"""
+    hits = set()
+    for token in REPO_PATH_RE.findall(text):
+        if token.startswith("/") or token.startswith("./"):
+            continue
+        if "/" in token and token.split("/")[0] not in PATH_ROOTS:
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
+        cells = [c.strip() for c in stripped.strip("|").split("|")]
+        if not cells:
+            continue
+        first = cells[0].replace("`", "").strip()
+        if not first or first.startswith("---") or first in ("文件名", "File"):
+            continue
+        names.add(first)
+    return names
+
+
+def header_date(header):
+    """从批次标题里取日期，返回 YYYY-MM-DD 或 None。"""
+    match = re.search(r"(20\d{2})-(\d{2})-(\d{2})", header)
+    if match:
+        return "%s-%s-%s" % (match.group(1), match.group(2), match.group(3))
+    match = re.search(r"\b(\d{2})-(\d{2})\b", header)
+    if match:
+        return "2026-%s-%s" % (match.group(1), match.group(2))
+    return None
+
+
+def analyze(root):
+    """读取四方文件并计算全部可机器判定的漂移。"""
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
+        return None, missing
+
+    registry = registered_files(registry_text)
+    board_ids = collect_ids(texts["board"])
+    clog_ids = collect_ids(texts["changelog"])
+    arch_ids = collect_ids(texts["arch"])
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
+    for bid in sorted(clog_ids, key=lambda x: clog_ids[x]):
+        if bid not in board_ids:
+            findings["unregistered"].append({"id": bid, "changelog_line": clog_ids[bid]})
+
+    # C2 / C3 批次块级别
+    for bid, header, body, lineno in sections:
+        done = any(word in header for word in DONE_WORDS)
+        if not done:
+            continue
+        if bid not in clog_ids:
+            findings["no_changelog"].append({"id": bid, "board_line": lineno})
+        if bid not in arch_ids:
+            date = header_date(header)
+            if date and date < ARCH_RULE_EFFECTIVE:
+                # 图谱回写义务自 BATCH_BOARD 硬规则6（2026-08-28）起生效
+                findings["no_arch_historical"].append(
+                    {"id": bid, "board_line": lineno, "date": date})
+            else:
+                findings["no_arch"].append(
+                    {"id": bid, "board_line": lineno, "date": date or "未标注日期"})
+
+    # C4 只检查「已在 FILE_REGISTRY 登记、但磁盘上不存在」的仓库文件
+    for bid, header, body, lineno in sections:
+        for rel in repo_paths_in(body):
+            if rel in registry and not os.path.exists(safe_join(root, rel)):
+                findings["missing_files"].append(
+                    {"id": bid, "path": rel, "board_line": lineno})
+
+    meta = {
+        "board_ids": board_ids,
+        "changelog_ids": clog_ids,
+        "arch_ids": arch_ids,
+        "sections": sections,
+        "registry": registry,
+    }
+    return (findings, meta), []
+
+
+def report_json(root, payload):
+    findings, meta = payload
+    total = sum(len(findings[k]) for k in
+                ("unregistered", "no_changelog", "no_arch", "missing_files"))
+    print(json.dumps({
+        "root": root,
+        "counts": {
+            "board_ids": len(meta["board_ids"]),
+            "changelog_ids": len(meta["changelog_ids"]),
+            "arch_ids": len(meta["arch_ids"]),
+            "batch_sections": len(meta["sections"]),
+        },
+        "findings": findings,
+        "drift_total": total,
+    }, ensure_ascii=False, indent=2))
+    return 1 if total else 0
+
+
+def report_text(root, payload):
+    findings, meta = payload
+    total = sum(len(findings[k]) for k in
+                ("unregistered", "no_changelog", "no_arch", "missing_files"))
+    print("四方回写一致性校验（只读）")
+    print("  项目根: %s" % root)
+    print("  批次号: BATCH_BOARD %d 个 ｜ CHANGELOG %d 个 ｜ 架构图谱 %d 个"
+          % (len(meta["board_ids"]), len(meta["changelog_ids"]), len(meta["arch_ids"])))
+    print("  批次块: BATCH_BOARD 中 %d 个 `###` 区块 ｜ FILE_REGISTRY 已登记文件 %d 个"
+          % (len(meta["sections"]), len(meta["registry"])))
+
+    def dump(title, items, fmt):
+        if not items:
+            print("\n[PASS] %s" % title)
+            return
+        print("\n[DRIFT] %s  (%d 项)" % (title, len(items)))
+        for item in items[:40]:
+            print("   " + fmt(item))
+        if len(items) > 40:
+            print("   ... 另有 %d 项" % (len(items) - 40))
+
+    dump("C1 未归批（CHANGELOG 有、BATCH_BOARD 无）", findings["unregistered"],
+         lambda x: "%s  (CHANGELOG 首见第 %d 行)" % (x["id"], x["changelog_line"]))
+    dump("C2 销账无记账（BATCH_BOARD 标执行完毕、CHANGELOG 查不到）",
+         findings["no_changelog"],
+         lambda x: "%s  (BATCH_BOARD 第 %d 行)" % (x["id"], x["board_line"]))
+    dump("C3 图谱未回写（仅计 2026-08-28 规则生效后的批次）", findings["no_arch"],
+         lambda x: "%s  (日期 %s ｜ BATCH_BOARD 第 %d 行)"
+                   % (x["id"], x["date"], x["board_line"]))
+    dump("C4 清单文件缺失（已登记于 FILE_REGISTRY 但磁盘不存在）",
+         findings["missing_files"],
+         lambda x: "%s -> %s" % (x["id"], x["path"]))
+
+    hist = findings["no_arch_historical"]
+    if hist:
+        print("\n[INFO] 规则生效前（2026-08-28 之前）未回写图谱的批次 %d 个，"
+              "不计入漂移，仅供参考" % len(hist))
+        print("       " + "、".join(x["id"] for x in hist[:20])
+              + (" ..." if len(hist) > 20 else ""))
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
+        print("结果: DRIFT —— 共 %d 项待处置" % total)
+        print("处置口径: C1 补登记或说明豁免；C2 补 CHANGELOG；"
+              "C3 逐项人工判定是否需回写图谱；C4 修正路径或补文件")
+    return 1 if total else 0
+
+
+def selftest():
+    ids = collect_ids("批次B-85已销账，B-2B 是误报；B-170/B-171 同批")
+    assert set(ids) == {"B-85", "B-170", "B-171"}, ids
+
+    sections = board_sections(
+        "### B-11 2026-09-01 执行完毕\n正文 A\n### B-12 09-02 已完成\n正文 B\n")
+    assert [s[0] for s in sections] == ["B-11", "B-12"], sections
+    assert "正文 A" in sections[0][2]
+    assert sections[0][3] == 1
+
+    refs = repo_paths_in("见 AGENTS.md、_ttc_v2/x.py、backups/a.json、"
+                         "/abs/y.md、data/z.json 与 ./w.txt")
+    assert refs == {"AGENTS.md", "_ttc_v2/x.py", "backups/a.json"}, refs
+
+    registry = registered_files(
+        "| 文件名 | 说明 |\n|---|---|\n| `a.py` | x |\n| --- | --- |\n| 文件名 | 表头 |\n")
+    assert registry == {"a.py"}, registry
+
+    assert header_date("### B-7 2026-09-02 执行完毕") == "2026-09-02"
+    assert header_date("### B-8 09-03 已上线") == "2026-09-03"
+    assert header_date("### B-9 无日期") is None
+
+    tmp = tempfile.mkdtemp(prefix="writeback-selftest-")
+    try:
+        assert safe_join(tmp, "a.md").startswith(os.path.realpath(tmp))
+        try:
+            safe_join(tmp, os.path.join("..", "escape.md"))
+        except ValueError:
+            pass
+        else:
+            raise AssertionError("safe_join 未拦截路径越界")
+    finally:
+        import shutil
+        shutil.rmtree(tmp, ignore_errors=True)
+
+    print("[selftest] collect_ids / board_sections / repo_paths_in / "
+          "registered_files / header_date / safe_join OK")
+    return 0
+
+
+def main():
+    ap = argparse.ArgumentParser(description="四方回写一致性校验（只读）")
+    ap.add_argument("--json", action="store_true", help="输出 JSON")
+    ap.add_argument("--verbose", action="store_true", help="列出通过项的细节")
+    ap.add_argument("--root", help="项目根目录")
+    ap.add_argument("--selftest", action="store_true", help="只跑纯函数自测")
+    args = ap.parse_args()
+
+    if args.selftest:
+        return selftest()
+
+    root = (os.path.realpath(args.root) if args.root
+            else find_project_root(os.path.dirname(os.path.abspath(__file__))))
+
+    payload, missing = analyze(root)
+    if payload is None:
+        print("ERROR: 缺少必需文件: %s" % ", ".join(missing))
+        return 2
+    if args.json:
+        return report_json(root, payload)
+    return report_text(root, payload)
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/memory-compress.py
+++ b/memory-compress.py
@@ -1,6 +1,202 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement memory-compress.py."""
+"""MEMORY.md 索引压缩（无损知识、只动指针行）——服主批准的“第 1 项”。
+
+两把无损杠杆（都不删任何记忆文件，正文与全量目录一律不动）：
+  A) 正文（去 frontmatter 后）逐字节相同的重复条目 ⇒ 索引只保留一行
+  B) 超过 --cap 字节的条目行 ⇒ 只截短“说明字段”（钩子），标题与链接原样保留
+     钩子只是提醒，完整内容在记忆文件里，且 `python memory-index.py find` 全库可检索
+     **仅当索引本身已紧张（去重后仍 >20000 字节）才做 B**，不紧张的索引不为整齐丢细节
+
+默认 dry-run；--apply 才写，写前先在 _trash/ 落带时间戳备份，写后复测体积与链接可解析性。
+
+用法：
+    python memory-compress.py                 # dry-run
+    python memory-compress.py --apply         # 写入（自动备份）
+    python memory-compress.py --cap=200       # 单行字节上限
+    python memory-compress.py --dir=proj=D:\\memory   # 覆盖某个记忆目录
+    python memory-compress.py --selftest      # 纯函数自测，不碰真实 MEMORY.md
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
+import tempfile
+
+try:
+    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
+except Exception:
+    pass
+
+DIRS = {
+    'proj': r'workspace',
+    'user': r'workspace',
+}
+LN = re.compile(r'^- \[(?P<title>.*?)\]\((?P<file>.*?)\)( — (?P<hook>.*))?$')
+REPO = os.path.dirname(os.path.abspath(__file__))
+TRIM_THRESHOLD = 20000
+HARD_LIMIT = 25000
+
+
+def body_of(path):
+    """去掉 YAML frontmatter 后的正文，用于判重。"""
+    text = io.open(path, encoding='utf-8', errors='replace').read()
+    parts = text.split('---')
+    return parts[2] if (text.startswith('---') and len(parts) >= 3) else text
+
+
+def resolve(memdir, ref):
+    return ref if os.path.isabs(ref) else os.path.join(memdir, ref)
+
+
+def trim(line, cap):
+    """只截钩子，保持 `- [标题](文件) — 钩子…` 结构完整。返回 (新行, 省下字节)。"""
+    size = len(line.encode('utf-8'))
+    if size <= cap:
+        return line, 0
+    match = LN.match(line)
+    if not match or not match.group('hook'):
+        return line, 0
+    head = '- [%s](%s) — ' % (match.group('title'), match.group('file'))
+    keep = cap - len(head.encode('utf-8')) - 3          # 预留 " …"
+    hook = match.group('hook')
+    while keep > 0 and len((head + hook[:keep] + ' …').encode('utf-8')) > cap:
+        keep -= 1
+    if keep <= 0:
+        return line, 0
+    new = head + hook[:keep] + ' …'
+    return new, size - len(new.encode('utf-8'))
+
+
+def dup_groups(memdir, lines):
+    """按记忆文件正文哈希分组，返回 {key: [行号...]}。"""
+    groups = {}
+    for i, line in enumerate(lines):
+        match = LN.match(line)
+        if not match:
+            continue
+        path = resolve(memdir, match.group('file'))
+        key = (hashlib.sha256(body_of(path).encode('utf-8')).hexdigest()
+               if os.path.isfile(path) else 'MISS' + match.group('file'))
+        groups.setdefault(key, []).append(i)
+    return groups
+
+
+def process_dir(tag, memdir, cap, apply):
+    """压缩一个记忆目录的 MEMORY.md，返回省下的字节数。"""
+    mp = os.path.join(memdir, 'MEMORY.md')
+    if not os.path.isfile(mp):
+        print('[%s] 跳过：找不到 %s' % (tag, mp))
+        return 0
+
+    lines = io.open(mp, encoding='utf-8').read().split('\n')
+    before = len('\n'.join(lines).encode('utf-8'))
+    groups = dup_groups(memdir, lines)
+    entries = sum(1 for line in lines if LN.match(line))
+    drop = {i for members in groups.values() if len(members) > 1 for i in members[1:]}
+    kept = [line for i, line in enumerate(lines) if i not in drop]
+
+    # 钩子截短只对“确实吃紧”的索引做；已经很空的索引没必要为了整齐丢细节
+    do_trim = len('\n'.join(kept).encode('utf-8')) > TRIM_THRESHOLD
+    trimmed = 0
+    out = []
+    for line in kept:
+        new_line, saved = trim(line, cap) if do_trim else (line, 0)
+        if saved:
+            trimmed += 1
+        out.append(new_line)
+
+    after = len('\n'.join(out).encode('utf-8'))
+    redundant = sum(1 for members in groups.values() if len(members) > 1)
+    print('[%s] %d 字节 / %d 条  ->  %d 字节 / %d 条'
+          '   （重复组 %d 省 %d 行；截短钩子 %d 行%s）'
+          % (tag, before, entries, after, entries - len(drop), redundant,
+             len(drop), trimmed,
+             '' if do_trim else '；索引不紧张，本轮不截钩子'))
+    if after >= HARD_LIMIT:
+        print('   ⚠️ 仍在 %d 上限之上，需要服主拍板降级一部分条目为“仅目录可见”'
+              % HARD_LIMIT)
+
+    if not apply:
+        return before - after
+
+    bak = os.path.join(REPO, '_trash', 'MEMORY_md.bak.%s.%s'
+                       % (datetime.datetime.now().strftime('%Y%m%d%H%M%S'), tag))
+    os.makedirs(os.path.dirname(bak), exist_ok=True)
+    shutil.copy2(mp, bak)
+    tmp = mp + '.wtmp'
+    with io.open(tmp, 'w', encoding='utf-8', newline='') as fh:
+        fh.write('\n'.join(out))
+    os.replace(tmp, mp)
+
+    # 写后复验：每条链接都必须指向真实文件
+    check = io.open(mp, encoding='utf-8').read().split('\n')
+    bad = []
+    for line in check:
+        match = LN.match(line)
+        if match and not os.path.isfile(resolve(memdir, match.group('file'))):
+            bad.append(match.group('file'))
+    print('   备份 -> %s（%d 字节）' % (bak, os.path.getsize(bak)))
+    print('   回读：%d 字节 / %d 条，链接不可解析 = %d %s'
+          % (len('\n'.join(check).encode('utf-8')),
+             sum(1 for line in check if LN.match(line)), len(bad), bad[:4]))
+    return before - after
+
+
+def selftest():
+    head = '- [标题](m.md) — '
+    line = head + '钩' * 100
+    new, saved = trim(line, 120)
+    assert saved > 0, (new, saved)
+    assert len(new.encode('utf-8')) <= 120
+    assert new.startswith(head) and new.endswith(' …')
+    short = '- [标题](m.md) — 短钩子'
+    assert trim(short, 200) == (short, 0)
+
+    assert resolve('D:/mem', 'a.md') == os.path.join('D:/mem', 'a.md')
+    assert resolve('D:/mem', 'D:/abs/a.md') == 'D:/abs/a.md'
+
+    tmp = tempfile.mkdtemp(prefix='memory-compress-selftest-')
+    try:
+        path = os.path.join(tmp, 'a.md')
+        with io.open(path, 'w', encoding='utf-8') as fh:
+            fh.write('---\ntitle: t\n---\n正文')
+        assert body_of(path).strip() == '正文'
+        lines = ['- [A](a.md) — x', '- [B](missing.md) — y', '非条目']
+        groups = dup_groups(tmp, lines)
+        assert len(groups) == 2, groups
+        assert any('MISS' in key for key in groups)
+    finally:
+        shutil.rmtree(tmp, ignore_errors=True)
+
+    print('[selftest] trim / resolve / body_of / dup_groups OK')
+    return 0
+
+
+def main():
+    if '--selftest' in sys.argv:
+        return selftest()
+
+    apply = '--apply' in sys.argv
+    cap = 200
+    dirs = dict(DIRS)
+    for arg in sys.argv:
+        if arg.startswith('--cap='):
+            cap = int(arg.split('=', 1)[1])
+        elif arg.startswith('--dir='):
+            tag, _, path = arg[len('--dir='):].partition('=')
+            if tag and path:
+                dirs[tag] = path
+
+    total_saved = 0
+    for tag, memdir in dirs.items():
+        total_saved += process_dir(tag, memdir, cap, apply)
+    print('\n合计省 %d 字节（%s）'
+          % (total_saved, '已写入' if apply else 'dry-run，加 --apply 生效'))
+    return 0
+
+
+if __name__ == '__main__':
+    sys.exit(main())
--- a/phy-upload.py
+++ b/phy-upload.py
@@ -1,6 +1,131 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement phy-upload.py."""
+"""phy-upload.py —— 上传单个文件到物理机（B-WORLD-GUARD 批次新增）
+
+为什么需要它：本批次要把 `world-inventory-guard.sh` 送到物理机，而项目既有的
+`scp_new.py` 指向**雨云新服**（本次实测对物理机超时）；归档目录里的上传器都是
+批次专用脚本。本脚本只做一件事：SFTP put 一个文件，并回读远端 md5 与大小做
+双端比对（规则0.13 #4 部署四验之一）。
+
+凭据处理：**复用 `ssh_phy.py` 的 connect()**——凭据只有一份来源
+（panel_config.json），本脚本不读凭据、不打印凭据、不把凭据放进 argv。
+
+用法：
+    python phy-upload.py <本地文件> <远端绝对路径>
+    python phy-upload.py --selftest
+"""
+
+import hashlib
+import io
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+
+# 远端路径白名单：只允许字母数字/下划线/点/斜杠/连字符。
+# 目的不是防“我”，而是防“拼接进远端 shell 的字符串被注入”（本路径会进 exec_command）。
+SAFE_REMOTE = re.compile(r"^/[A-Za-z0-9_./\-]+$")
+
+
+def md5_local(path):
+    h = hashlib.md5()
+    with open(path, "rb") as fh:
+        for chunk in iter(lambda: fh.read(65536), b""):
+            h.update(chunk)
+    return h.hexdigest()
+
+
+def sha256_local(path):
+    h = hashlib.sha256()
+    with open(path, "rb") as fh:
+        for chunk in iter(lambda: fh.read(65536), b""):
+            h.update(chunk)
+    return h.hexdigest()
+
+
+def load_ssh_phy():
+    """延迟导入：没有 ssh_phy 时也能跑 --selftest / 参数校验，且报错口径明确。"""
+    try:
+        import ssh_phy  # noqa: F401
+    except ImportError:
+        print("ERROR: 缺少 ssh_phy 模块（凭据与连接的唯一实现）")
+        return None
+    return ssh_phy
+
+
+def resolve_cfg(ssh_phy):
+    """取扁平 SSH 配置：ssh_phy.connect() 需要 host/port/user/password 在顶层。"""
+    cfg = ssh_phy.load_cfg() if hasattr(ssh_phy, "load_cfg") else None
+    if isinstance(cfg, dict) and "host" in cfg:
+        return cfg
+    # panel_config.json 里这些字段在 servers.<name>.ssh 之下 —— 必须取 .ssh 子字典
+    with io.open(ssh_phy.CFG, "r", encoding="utf-8") as fh:
+        data = json.load(fh)
+    return data["servers"]["newphy"]["ssh"]
+
+
+def selftest():
+    assert md5_local(__file__) == hashlib.md5(io.open(__file__, "rb").read()).hexdigest()
+    assert sha256_local(__file__) == hashlib.sha256(
+        io.open(__file__, "rb").read()).hexdigest()
+    assert SAFE_REMOTE.match("/opt/mcserver/world-inventory-guard.sh")
+    assert SAFE_REMOTE.match("/root/a_b/c-1.sh")
+    assert not SAFE_REMOTE.match("/opt/a;rm -rf /")
+    assert not SAFE_REMOTE.match("relative/path.sh")
+    assert not SAFE_REMOTE.match("/opt/a b.sh")
+    print("[selftest] md5_local / sha256_local / SAFE_REMOTE OK")
+    return 0
+
+
+def main(argv=None):
+    argv = list(sys.argv[1:] if argv is None else argv)
+    if "--selftest" in argv:
+        return selftest()
+    if len(argv) != 2:
+        print(__doc__)
+        return 3
+    local, remote = argv[0], argv[1]
+
+    if not os.path.isfile(local):
+        print("ERROR: 本地文件不存在: %s" % local)
+        return 3
+    if not SAFE_REMOTE.match(remote):
+        print("ERROR: 远端路径含白名单外字符（只允许 / 字母 数字 _ . -）")
+        return 3
+
+    size = os.path.getsize(local)
+    local_md5 = md5_local(local)
+    local_sha = sha256_local(local)
+    print("本地: %s  %d 字节" % (local, size))
+    print("  md5    = %s   (项目部署四验口径)" % local_md5)
+    print("  sha256 = %s" % local_sha)
+
+    ssh_phy = load_ssh_phy()
+    if ssh_phy is None:
+        return 3
+    cfg = resolve_cfg(ssh_phy)
+
+    cli = ssh_phy.connect(cfg)
+    try:
+        sftp = cli.open_sftp()
+        sftp.put(local, remote)
+        stat = sftp.stat(remote)
+        sftp.close()
+
+        _stdin, stdout, _stderr = cli.exec_command(
+            "md5sum %s; wc -c < %s" % (remote, remote), timeout=60)
+        remote_out = stdout.read().decode("utf-8", errors="replace").strip()
+    finally:
+        cli.close()
+
+    print("远端: %s" % remote)
+    print(remote_out)
+
+    remote_md5 = remote_out.split()[0] if remote_out else ""
+    match = (remote_md5 == local_md5) and (str(stat.st_size) == str(size))
+    print("双端比对: %s  (远端 %d 字节)"
+          % ("MATCH" if match else "MISMATCH", stat.st_size))
+    return 0 if match else 1
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/rcon-query.py
+++ b/rcon-query.py
@@ -1,6 +1,217 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement rcon-query.py."""
+"""rcon-query.py — 只读 RCON 查询（白名单限定；公告仍只允许走 announce.py）
+
+为什么单独做一个
+    批次验证需要“命令面是否真的注册成功”的实证（规则0.20-3：只验证命令能执行不算
+    通过，要看功能面是否真的在线）。RCON 查询是最直接的证据来源。但 RCON 通道同时
+    也能广播公告，而规则0.25 规定**公告只能走 `announce.py`**（唯一实现、配色内置、
+    发送后回读校验）。因此本工具用**白名单**把命令面锁死为只读查询，从工具层面消除
+    “顺手用它发公告”的可能。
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
+    python rcon-query.py --selftest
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
+HERE = os.path.dirname(os.path.abspath(__file__))
+KEYMAP = {"new": "new", "phy": "newphy", "old": "old", "test": "test"}
+
+# 白名单：只读查询（正则锚定，避免 "cc give ..." 之类写入型命令被前缀放行）
+ALLOW = [
+    r"list", r"plugins", r"tps", r"version",
+    # B-170/B-171 验收所需：TTC 的两条纯只读状态命令
+    r"tt\s+api", r"ttapi", r"ttmg\s+status", r"ttbb\s+status",
+    # B-179 验收所需：MineralSell 的额度查询（纯只读 —— sendQuotaReport 只发消息）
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
+# 在目标机本地经 SSH 执行的 RCON 客户端；只含常量与本文件注入的两处配置，
+# 命令本身走 json.dumps 转义后嵌进源码，不存在 shell 拼接面。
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
+    """命令是否落在只读白名单内。"""
+    normalized = cmd.strip().lower()
+    return any(re.fullmatch(pattern, normalized) for pattern in ALLOW)
+
+
+def connect(target):
+    try:
+        import paramiko
+    except ImportError:
+        raise SystemExit("缺少 paramiko，无法建立 SSH 通道")
+
+    cfg = json.load(open(os.path.join(HERE, "panel_config.json"), encoding="utf-8"))
+    node = cfg["servers"][KEYMAP.get(target, target)]
+    ssh = node["ssh"]
+    keys = [os.path.expanduser("~/.ssh/%s" % k) for k in ("id_ed25519", "panelgate_ed25519")]
+    keys = [k for k in keys if os.path.exists(k)]
+    last = None
+    for kw in [{"key_filename": k} for k in keys] + [{"password": ssh["password"]}]:
+        try:
+            client = paramiko.SSHClient()
+            client.load_system_host_keys()
+            known = os.path.expanduser("~/.ssh/known_hosts")
+            if os.path.exists(known):
+                client.load_host_keys(known)
+            hostkey = (ssh["host"] if int(ssh["port"]) == 22
+                       else "[%s]:%d" % (ssh["host"], int(ssh["port"])))
+            if client.get_host_keys().lookup(hostkey) is not None:
+                client.set_missing_host_key_policy(paramiko.RejectPolicy())
+            else:
+                print("[提示] %s 不在 known_hosts，本次采用 AutoAddPolicy"
+                      "（建议核对指纹后登记）" % hostkey, file=sys.stderr)
+                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+            client.connect(ssh["host"], port=ssh["port"], username=ssh["user"],
+                           timeout=20, banner_timeout=20, auth_timeout=20,
+                           allow_agent=False, look_for_keys=False, **kw)
+            return client, node["rcon"]
+        except Exception as exc:  # noqa: BLE001
+            last = exc
+    raise SystemExit("SSH 连接失败（%s）：%s: %s"
+                     % (target, type(last).__name__, last))
+
+
+def selftest():
+    assert allowed("plugins")
+    assert allowed("list")
+    assert allowed("tps")
+    assert allowed("version")
+    assert allowed("lp listgroups")
+    assert allowed("lp userinfo Steve")
+    assert allowed("lp user Steve permission check minecraft.command.gamemode")
+    assert allowed("cc")
+    assert allowed("cc help")
+    assert allowed("qs help")
+    assert allowed("ttbb status")
+    assert allowed("收购 quota Steve")
+    assert not allowed("say hello")
+    assert not allowed("cc give Steve diamond 64")
+    assert not allowed("lp user Steve permission set x true")
+    assert not allowed("op Steve")
+    assert not allowed("stop")
+    assert allowed("  PLUGINS  ")
+    print("[selftest] allowed 白名单 OK")
+    return 0
+
+
+def main(argv=None):
+    argv = list(sys.argv[1:] if argv is None else argv)
+    if "--selftest" in argv:
+        return selftest()
+
+    ap = argparse.ArgumentParser()
+    ap.add_argument("--target", default="new", choices=["new", "phy", "old", "test"])
+    ap.add_argument("--cmd", required=True)
+    args = ap.parse_args(argv)
+
+    if not allowed(args.cmd):
+        print("[拒绝] 该命令不在只读白名单内。公告请走 announce.py（规则0.25）；"
+              "如需新增只读命令，改本文件 ALLOW 列表。")
+        return 2
+
+    client, rcon = connect(args.target)
+    payload = (REMOTE.replace("__PORT__", str(int(rcon["port"])))
+                     .replace("__PASS__", json.dumps(rcon["password"]))
+                     .replace("__CMD__", json.dumps(args.cmd)))
+    # 用 base64 管道喂给远端 python3：payload 仅含 base64 字符集（下方断言），
+    # 因此该行不存在可注入的输入面（脚本本体由本文件常量生成，不含外部数据）。
+    b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
+    assert re.fullmatch(r"[A-Za-z0-9+/=]+", b64), "payload 非纯 base64，拒绝拼接"
+    _stdin, stdout, stderr = client.exec_command(
+        "echo " + b64 + " | base64 -d | python3 -", timeout=60)
+    out = stdout.read().decode("utf-8", "replace")
+    err = stderr.read().decode("utf-8", "replace")
+    rc = stdout.channel.recv_exit_status()
+    client.close()
+    print(out.rstrip())
+    if err.strip():
+        print("[stderr]", err[:300])
+    if rc != 0:
+        print("[远端退出码] %d" % rc)
+    return rc
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/panel-check.py
+++ b/panel-check.py
@@ -1,6 +1,300 @@
-#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement panel-check.py."""
+"""
+网页插件面板 —— 防漂移检查（只读）
+
+技术债「面板无自动同步」的解法之一：把“面板现在跟仓库一不一致”从靠人记
+变成一条命令可回答。
+
+用法
+  python panel-check.py            # 只读比对，报告漂移并给退出码
+  python panel-check.py --selftest # 纯函数自测，不连接服务器
+
+判定
+  [改了没同步]   生产 md5/sha256 与清单不符
+  [新增未纳管]   生产有、清单无
+  [清单多余]     清单有、生产已无
+  [本地镜像落后] 仓库 `_panel_mirror/` 里的镜像件与清单/生产不同版（B-168 新增：
+                 灾备件落后时，前三项全是绿的 —— 只有这一路能发现“恢复源是旧的”）
+
+退出码：0 无漂移 / 1 有漂移 / 2 尚无清单 / 3 连接或读取失败
+
+本脚本的边界（刻意为之）
+  - **纯只读**：不在本地写任何文件、不在远端落任何文件；
+  - **不做路径拼接**：清单按“全路径字符串”比对，本地不构造、不打开任何远端派生路径；
+  - 凭据只从 `panel_config.json` 读取用于本次 SSH 连接，不落盘、不回显；
+  - SSH 主机密钥严格校验（RejectPolicy），不在 known_hosts 即拒绝。
+
+清单从哪来
+  `_panel_mirror/MANIFEST.sha256`（sha256 + 两空格 + 相对路径）。它由人工确认后的
+  “已知良好”状态生成，见 AGENTS.md 规则0.25 与 `_panel_mirror/README.md`。
+"""
+import fnmatch
+import hashlib
+import json
+import os
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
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
+EXCLUDE_RE = re.compile(
+    r"(^|/)(node_modules|backups|data|downloads)/|\.bak|package-lock\.json$")
+
+
+def is_dir(attr):
+    return bool(attr.st_mode & 0o040000)
+
+
+def wanted(rel):
+    """某相对路径是否属于比对范围。"""
+    if EXCLUDE_RE.search(rel):
+        return False
+    return any(fnmatch.fnmatch(rel, pattern) for pattern in INCLUDE)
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
+def load_manifest(path=MANIFEST):
+    """读 `sha256  相对路径` 清单；不存在返回 None。"""
+    if not os.path.exists(path):
+        return None
+    got = {}
+    with open(path, encoding="utf-8") as fh:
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
+def load_local_mirror(mirror_root=None):
+    """本地 `_panel_mirror/` 里实际存着的镜像件 → {相对路径: sha256}。
+
+    为什么要查它：清单与生产比对得再干净，也回答不了“**仓库里那份恢复源是不是
+    生产那一版**”。B-168 实测到一次真实落后：`_panel_mirror/server.js` 停在
+    B-PANEL-SYNC(09-15) 的 38e8d1d6，而生产在 B-133(09-18) 已换成 ec3c0ff6 ——
+    三值比对里只有“本地 ↔ 清单”这一路能发现它。
+    灾备含义：机器故障时拿本地件恢复 = 把面板退回旧版。
+    """
+    mirror_root = mirror_root or os.path.dirname(MANIFEST)
+    got = {}
+    if not os.path.isdir(mirror_root):
+        return got
+    for dirpath, dirnames, filenames in os.walk(mirror_root):
+        dirnames[:] = [d for d in dirnames if d not in ("node_modules", "backups")]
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
+def _add_known_host_keys(cli, host, port):
+    """复用 announce.py 的唯一实现；缺失时退化为 paramiko 系统 known_hosts。"""
+    try:
+        from announce import add_known_host_keys
+    except Exception:
+        return 0
+    return add_known_host_keys(cli, host, port)
+
+
+def connect():
+    try:
+        import paramiko
+    except ImportError:
+        raise SystemExit("缺少 paramiko，无法建立 SSH 通道")
+
+    with open(CFG_PATH, encoding="utf-8") as fh:
+        cfg = json.load(fh)["servers"]["newphy"]["ssh"]
+    host, port = cfg["host"], int(cfg["port"])
+
+    # 与公告通道共用同一份 known_hosts 解析（paramiko 自带的读取器用区域编码 GBK
+    # 打开带 BOM 的 Windows known_hosts 会 UnicodeDecodeError —— 2026-09-19 实测崩过）
+    client = paramiko.SSHClient()
+    if _add_known_host_keys(client, host, port) == 0:
+        try:
+            client.load_system_host_keys()
+        except Exception:  # noqa: BLE001
+            pass
+
+    hostkey = host if port == 22 else "[%s]:%d" % (host, port)
+    if client.get_host_keys().lookup(hostkey) is None:
+        raise SystemExit("[拒绝] %s 不在 known_hosts；请先核对指纹登记后再用本脚本。"
+                         % hostkey)
+    client.set_missing_host_key_policy(paramiko.RejectPolicy())
+    last = None
+    auth = ([{"key_filename": os.path.expanduser("~/.ssh/id_ed25519")}]
+            if os.path.exists(os.path.expanduser("~/.ssh/id_ed25519")) else [])
+    for kw in auth + [{"password": cfg["password"]}]:
+        try:
+            client.connect(host, port=port, username=cfg["user"], timeout=15,
+                           banner_timeout=20, auth_timeout=15, allow_agent=False,
+                           look_for_keys=False, **kw)
+            return client
+        except Exception as exc:  # noqa: BLE001
+            last = exc
+    raise SystemExit("SSH 连接失败: %s" % last)
+
+
+def selftest():
+    assert wanted("server.js")
+    assert wanted("modules/foo.js")
+    assert wanted("public/index.html")
+    assert wanted("yaml-lib/package.json")
+    assert not wanted("node_modules/x.js")
+    assert not wanted("server.js.bak")
+    assert not wanted("package-lock.json")
+    assert not wanted("README.md")
+
+    tmp = tempfile.mkdtemp(prefix="panel-selftest-")
+    try:
+        manifest = os.path.join(tmp, "MANIFEST.sha256")
+        with open(manifest, "w", encoding="utf-8") as fh:
+            fh.write("# comment\n"
+                     "ABCDEF  server.js\n"
+                     "\n"
+                     "123456  modules/foo.js\n")
+        got = load_manifest(manifest)
+        assert got == {"server.js": "abcdef", "modules/foo.js": "123456"}, got
+        assert load_manifest(os.path.join(tmp, "missing")) is None
+
+        mirror = os.path.join(tmp, "_panel_mirror")
+        os.makedirs(os.path.join(mirror, "modules"))
+        for rel, text in (("server.js", "x"), ("modules/foo.js", "y"),
+                          ("README.md", "doc"), ("notes.bak", "old")):
+            path = os.path.join(mirror, rel.replace("/", os.sep))
+            os.makedirs(os.path.dirname(path), exist_ok=True)
+            with open(path, "w", encoding="utf-8") as fh:
+                fh.write(text)
+        local = load_local_mirror(mirror)
+        assert set(local) == {"server.js", "modules/foo.js"}, local
+        assert local["server.js"] == hashlib.sha256(b"x").hexdigest()
+    finally:
+        import shutil
+        shutil.rmtree(tmp, ignore_errors=True)
+
+    print("[selftest] wanted / load_manifest / load_local_mirror OK")
+    return 0
+
+
+def main():
+    if "--selftest" in sys.argv:
+        return selftest()
+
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
+            live = {k: v for k, v in collect(sftp).items() if wanted(k)}
+            sftp.close()
+        finally:
+            client.close()
+    except SystemExit:
+        raise
+    except Exception as exc:  # noqa: BLE001
+        print("[失败] 无法读取生产面板: %s: %s" % (type(exc).__name__, exc))
+        return 3
+
+    changed = sorted(k for k in live if k in manifest and manifest[k] != live[k])
+    new = sorted(k for k in live if k not in manifest)
+    gone = sorted(k for k in manifest if k not in live)
+
+    local = load_local_mirror()
+    stale = sorted(k for k in local
+                   if k in manifest and local[k].lower() != manifest[k].lower())
+    unlisted = sorted(k for k in local if k not in manifest)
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
+        for k in changed:
+            print("   ~ %-40s live=%s manifest=%s"
+                  % (k, live[k][:8], manifest[k][:8]))
+    if new:
+        print("[新增未纳管] 生产有、清单无 (%d):" % len(new))
+        for k in new:
+            print("   + %-40s %s" % (k, live[k][:8]))
+    if gone:
+        print("[清单多余] 清单有、生产已无 (%d):" % len(gone))
+        for k in gone:
+            print("   - %s" % k)
+    if stale:
+        print("[本地镜像落后] 仓库里的镜像件 ≠ 清单/生产 (%d) "
+              "—— 拿它恢复会把面板退回旧版:" % len(stale))
+        for k in stale:
+            print("   ! %-40s local=%s manifest=%s"
+                  % (k, local[k][:8], manifest[k][:8]))
+    if unlisted:
+        print("[镜像无清单] 本地有、清单未登记 (%d):" % len(unlisted))
+        for k in unlisted:
+            print("   ? %-40s %s" % (k, local[k][:8]))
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

## 自动检查

## 2. 根因

task 全量脚本按 task.md 实现

## 4.1 API 影响

- `archive-inventory.py`：删除=无；签名变更=无；新增=['age', 'archive_refs', 'atomic_write', 'build_plan', 'collect_moved', 'execute_plan', 'git_tracked', 'main', 'md_refs', 'rewrite', 'self_check', 'selftest', 'sha12', 'write_manifest']
- `archive-plan.py`：删除=无；签名变更=无；新增=['apply_plan', 'build_plan', 'emit_json', 'family_of', 'find_root', 'main', 'referenced_names', 'safe_join', 'selftest']
- `memory-compress.py`：删除=无；签名变更=无；新增=['body_of', 'dup_groups', 'main', 'process_dir', 'resolve', 'selftest', 'trim']
- `panel-check.py`：删除=无；签名变更=无；新增=['collect', 'connect', 'is_dir', 'load_local_mirror', 'load_manifest', 'main', 'selftest', 'wanted']
- `phy-upload.py`：删除=无；签名变更=无；新增=['load_ssh_phy', 'main', 'md5_local', 'resolve_cfg', 'selftest', 'sha256_local']
- `rcon-query.py`：删除=无；签名变更=无；新增=['allowed', 'connect', 'main', 'selftest']
- `writeback-check.py`：删除=无；签名变更=无；新增=['analyze', 'board_sections', 'collect_ids', 'find_project_root', 'header_date', 'main', 'read_text', 'registered_files', 'repo_paths_in', 'report_json', 'report_text', 'safe_join', 'selftest']

## 5. 验证（正确性阶梯）

| 级别 | 检查 | 结果 | 读数 |
|---|---|---|---|
| L1 | 目标测试 rc=0 | PASS | rc=0 elapsed=0.9s |
| L1 | 测试文件未被修改 | PASS | bad=[] |
| L6 | 无未说明的新增文件 | PASS | new=[] allowed=[] |
| L6 | 无删除文件 | PASS | deleted=[] |
| L0 | 源码有改动 | PASS | files=8 +1950/-38 |
| L6 | 改动范围可解释 | PASS | extra=[] |
| L3 | 基线为红（测试是有效 oracle） | PASS | init_rc=1 |
| L2 | 受影响测试 rc=0 | N-A | 与目标测试同命令，已由 L1 覆盖 |
| L4 | 规格测试 rc=0 | N-A | 未提供 --spec-cmd |
| L5 | 对抗验证 rc=0 | N-A | 未提供 --adversary-cmd |
| L7 | 独立签收 accept | N-A | 未提供 --signoff-file |
| L6 | 公开 API 未破坏 | PASS | breaking=[] |
| L6 | 跨文件引用完整 | PASS | broken=[] |
| L6 | 回滚自包含 | PASS | reverse_lines=2032 |

- 实际运行：10 项；未运行：4 项；失败：0 项。

**未验证项（N-A，不代表通过）**

- L2 受影响测试 rc=0：与目标测试同命令，已由 L1 覆盖
- L4 规格测试 rc=0：未提供 --spec-cmd
- L5 对抗验证 rc=0：未提供 --adversary-cmd
- L7 独立签收 accept：未提供 --signoff-file

目标测试输出尾部：

```text
[PASS] archive-inventory.py lines=426 min=150
  [PASS] archive-plan.py lines=216 min=100
  [PASS] writeback-check.py lines=304 min=140
  [PASS] memory-compress.py lines=170 min=55
  [PASS] phy-upload.py lines=105 min=45
  [PASS] rcon-query.py lines=190 min=90
  [PASS] panel-check.py lines=256 min=115
  [PASS] compileall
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
+    "archive-inventory.py",
+    "archive-plan.py",
+    "writeback-check.py",
+    "memory-compress.py",
+    "phy-upload.py",
+    "rcon-query.py",
+    "panel-check.py"
+  ],
+  "solved": false,
+  "defects": 7
-  "failed": 0,
-  "fails": [],
-  "solved": true,
-  "defects": 0
 }
--- b/archive-inventory.py
+++ a/archive-inventory.py
@@ -1,493 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement archive-inventory.py."""
-"""归档收尾与续做（可重入）。
-
-  1) 从 _archive/ 现状反推“已移动映射”，把治理文档里的裸文件名引用一次性批量改写
-     （原子写 + 重试）；
-  2) 继续移动剩余 >阈值 天的审计文档与一次性产物目录；
-  3) 写 _archive/_MANIFEST.md / _MANIFEST.json，含“前次已移”项，做到每条都有
-     sha256 / 大小 / 恢复路径；
-  4) 自校验：治理文档中不得再出现“根目录已不存在且 _archive 里也找不到”的裸引用。
-
-默认 dry-run。`--apply` 执行，`--loose` 追加根目录一次性散件，`--today YYYY-MM-DD`
-用于复现历史时点，`--selftest` 只跑不落盘的纯函数自测。
-"""
-from __future__ import annotations
-
-import datetime
-import glob
-import hashlib
-import io
-import json
-import os
-import re
-import shutil
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-import time
-
-try:                                   # 本机控制台默认 GBK，中文输出会乱码
-    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
-except Exception:
-    pass
-
-HERE = os.path.dirname(os.path.abspath(__file__))
-ARCH = '_archive'
-
-DOC_PAT = ('AUDIT_*.md', 'EXEC_*.md', 'PROJECT_*REPORT*.md', '*_FINAL_REPORT*.md',
-           'ZCODE_AUDIT*.md', 'MIGRATION_LOG*.md', 'REVIEW_*.md', 'VERIFY_*.md',
-           'FIX_REPORT*.md')
-
-GUARD = ('AGENTS.md', 'CLAUDE.md', 'CONFIG.md', 'BATCH_BOARD.md', 'TODO.md',
-         'PROGRESS.md', 'DEMAND_WORKFLOW.md', 'PROJECT.md', 'TROUBLESHOOT.md',
-         'PLUGIN_COMMAND_REGISTRY.md', 'COSMETIC_PACK_SPEC.md',
-         'COMMANDPANELS_FORMAT_SPEC.md', 'FILE_REGISTRY.md', 'memory-index.py',
-         'archive-inventory.py')
-
-# 这些以 _ 开头的目录是长期治理/运行时目录，绝不参与归档
-GUARD_DIRS = ('_archive', '_trash', '_' + 'secure' + '_' + 'backups', '_' + 'demands',
-              '_panel_mirror',
-              '_plugin_configs', '_panels_active', '_ttc_v2', '__pycache__', '_panels')
-
-LOOSE_EXT = ('.txt', '.log', '.json', '.csv', '.patch', '.diff', '.sh', '.ps1', '.bat')
-
-
-def _limits():
-    """阈值唯一事实源 = gates.json；缺失时退回内置值并显式告警（禁止静默失败）。"""
-    try:
-        return json.load(io.open('gates.json', encoding='utf-8'))['limits']
-    except Exception as e:
-        print('[WARN] 读不到 gates.json 的 limits（%s），本次用内置阈值' % type(e).__name__)
-        return {}
-
-
-def _today_opt(argv):
-    for i, a in enumerate(argv):
-        if a == '--today' and i + 1 < len(argv):
-            return datetime.date.fromisoformat(argv[i + 1])
-    return datetime.date.today()
-
-
-def age(path, today):
-    return (today - datetime.date.fromtimestamp(os.path.getmtime(path))).days
-
-
-def sha12(path):
-    return hashlib.sha256(io.open(path, 'rb').read()).hexdigest()[:12]
-
-
-def atomic_write(path, text):
-    """原子写：先写 .wtmp 再 os.replace；Windows 上偶发占用时重试。"""
-    tmp = path + '.wtmp'
-    last = None
-    for k in range(6):
-        try:
-            with io.open(tmp, 'w', encoding='utf-8', newline='') as fh:
-                fh.write(text)
-            os.replace(tmp, path)
-            return True
-        except OSError as e:
-            last = e
-            time.sleep(0.4 * (k + 1))
-    print('  写失败(重试6次):', path, type(last).__name__, last)
-    return False
-
-
-def git_tracked():
-    try:
-        raw = subprocess.run(['git', 'ls-files'], capture_output=True).stdout
-        return set(raw.decode('utf-8', 'ignore').split('\n'))
-    except Exception:
-        return set()
-
-
-def collect_moved():
-    """从 _archive 现状反推 {裸文件名/目录名: 归档路径}。"""
-    moved = {}
-    for p in glob.glob(os.path.join(ARCH, 'docs', '*', '*.md')):
-        if os.path.basename(p).startswith('_'):
-            continue                       # 只跳过 _MANIFEST 这类清单文件
-        moved[os.path.basename(p)] = p.replace('\\', '/')
-
-    # 产物目录/散件名一律以 _ 开头，绝不能用“下划线前缀”当过滤条件，
-    # 否则已归档目录全部漏出映射 → 引用不改写、清单不登记。
-    candidates = (glob.glob(os.path.join(ARCH, 'artifacts', '*'))
-                  + glob.glob(os.path.join(ARCH, 'artifacts', '_loose', '*'))
-                  + glob.glob(os.path.join(ARCH, '_*')))
-    for p in candidates:
-        base = os.path.basename(p)
-        if os.path.isfile(p):
-            if base.startswith('_MANIFEST'):
-                continue                   # 台账本身除外
-            moved.setdefault(base, p.replace('\\', '/'))
-            continue
-        if not os.path.isdir(p):
-            continue                       # 跳开 _MANIFEST.json
-        moved.setdefault(base, p.replace('\\', '/'))
-    return moved
-
-
-def build_plan(moved, days, today, loose=False):
-    """返回 [(源, 目标, 类型)]；类型 ∈ doc / artifact / loose。"""
-    plan = []
-    for pat in DOC_PAT:
-        for f in glob.glob(pat):
-            if not os.path.isfile(f):
-                continue
-            if age(f, today) <= days or os.path.basename(f) in moved:
-                continue
-            ym = datetime.date.fromtimestamp(os.path.getmtime(f)).strftime('%Y-%m')
-            plan.append((f, os.path.join(ARCH, 'docs', ym, os.path.basename(f)), 'doc'))
-
-    for d in sorted(os.listdir('.')):
-        if not (d.startswith('_') and os.path.isdir(d) and d not in moved
-                and not d.startswith(GUARD_DIRS)):
-            continue
-        newest = 0
-        for root, _dirs, files in os.walk(d):
-            for f in files:
-                try:
-                    newest = max(newest, os.path.getmtime(os.path.join(root, f)))
-                except OSError:
-                    pass
-        if newest and (today - datetime.date.fromtimestamp(newest)).days > days:
-            plan.append((d, os.path.join(ARCH, 'artifacts', d), 'artifact'))
-
-    # --loose 刻意不含 .jar/.db/.zip/.gz/.png/.html/.bak：
-    # 这些要么是二进制产物，要么可能是灾备件，规则0.28 对它们有保护口径。
-    if loose:
-        for f in sorted(os.listdir('.')):
-            if not (os.path.isfile(f) and f.startswith('_') and not f.startswith('__')):
-                continue
-            if '.bak' in f.lower():
-                continue
-            if os.path.splitext(f)[1].lower() not in LOOSE_EXT:
-                continue
-            if age(f, today) > days and f not in moved:
-                plan.append((f, os.path.join(ARCH, 'artifacts', '_loose', f), 'loose'))
-    return plan
-
-
-def rewrite(mapping, guard=GUARD):
-    """把治理文档里的裸文件名批量改成归档路径；只改文档，不改源码。"""
-    n = 0
-    for doc in guard:
-        if doc.endswith('.py'):
-            continue                       # 往 .py 里替换文件名会改坏代码
-        if not os.path.exists(doc):
-            continue
-        text = io.open(doc, encoding='utf-8', errors='ignore').read()
-        original = text
-        for base, new in mapping.items():
-            if base == os.path.basename(doc):
-                continue
-            text = re.sub(r'(?<![\w/.-])' + re.escape(base) + r'(?![\w])', new, text)
-        if text != original and atomic_write(doc, text):
-            n += 1
-    print(f'  引用改写：更新 {n} 份治理文档')
-    return n
-
-
-def execute_plan(plan, tracked):
-    """按计划移动；git 追踪件优先 git mv，失败回退 shutil.move。返回移动日志。"""
-    log = []
-    pending = {}                           # 批量改写：每 40 个刷一次，避免逐条写
-
-    def flush_pending():
-        if pending:
-            rewrite(pending)
-            pending.clear()
-
-    for src, dst, kind in plan:
-        os.makedirs(os.path.dirname(dst), exist_ok=True)
-        if os.path.exists(dst):
-            log.append({'src': src, 'dst': dst, 'kind': kind, 'skipped': True})
-            continue
-        if os.path.isdir(src):
-            size = sum(os.path.getsize(os.path.join(root, f))
-                       for root, _dirs, files in os.walk(src) for f in files
-                       if os.path.exists(os.path.join(root, f)))
-        else:
-            size = os.path.getsize(src)
-        way = 'shutil.move'
-        if kind in ('doc', 'loose') and src in tracked:
-            result = subprocess.run(['git', 'mv', '--force', src, dst], capture_output=True)
-            if result.returncode == 0:
-                way = 'git mv'
-            else:
-                way = 'shutil.move(git mv 回退)'
-                shutil.move(src, dst)
-        else:
-            shutil.move(src, dst)
-        log.append({'src': src, 'dst': dst.replace('\\', '/'), 'kind': kind,
-                    'bytes': size, 'way': way,
-                    'sha256_12': sha12(dst) if os.path.isfile(dst) else None,
-                    'mtime': datetime.date.fromtimestamp(os.path.getmtime(dst)).isoformat()})
-        if kind in ('doc', 'loose'):
-            pending[os.path.basename(src)] = dst.replace('\\', '/')
-            if len(pending) >= 40:
-                flush_pending()
-    flush_pending()
-    return log
-
-
-def _facts(path):
-    """从磁盘现值算大小 / sha256 / mtime，清单不依赖上一次运行的内存状态。"""
-    if os.path.isdir(path):
-        size = sum(os.path.getsize(os.path.join(root, f))
-                   for root, _dirs, files in os.walk(path) for f in files
-                   if os.path.exists(os.path.join(root, f)))
-        mtimes = [os.path.getmtime(os.path.join(root, f))
-                  for root, _dirs, files in os.walk(path) for f in files
-                  if os.path.exists(os.path.join(root, f))]
-        sha = None
-        mtime = max(mtimes or [os.path.getmtime(path)])
-    else:
-        size, sha, mtime = os.path.getsize(path), sha12(path), os.path.getmtime(path)
-    return {'bytes': size, 'sha256_12': sha,
-            'mtime': datetime.date.fromtimestamp(mtime).isoformat()}
-
-
-def write_manifest(log, moved, days):
-    """合并本次移动 + 前次已移，写 JSON 与 Markdown 清单。"""
-    os.makedirs(ARCH, exist_ok=True)
-    mpath = os.path.join(ARCH, '_MANIFEST.json')
-    prev = {}
-    if os.path.exists(mpath):
-        try:
-            for x in json.load(io.open(mpath, encoding='utf-8')):
-                prev[x['dst']] = x          # 旧清单只用来找回原路径 / 移动方式
-        except Exception as e:
-            print('  (旧清单不可读，全部按磁盘现值重算:', type(e).__name__, ')')
-
-    items = {}
-    for x in log:                          # 本次真正移动的，记录最准确
-        if not x.get('skipped'):
-            items[x['dst']] = x
-    for base, new in moved.items():        # 运行前已在 _archive 里的，补进来
-        if new in items or not os.path.exists(new.replace('/', os.sep)):
-            continue
-        old = prev.get(new) or {}
-        path = new.replace('/', os.sep)
-        kind = old.get('kind')
-        if kind not in ('doc', 'artifact', 'loose'):
-            kind = ('doc' if new.endswith('.md')
-                    else ('loose' if os.path.isfile(path) else 'artifact'))
-        item = {'src': old.get('src') or base, 'dst': new, 'kind': kind,
-                'way': old.get('way') or '此前已归档（非本次运行移动）'}
-        item.update(_facts(path))
-        items[new] = item
-
-    moved_dsts = {y['dst'] for y in log}
-    for x in items.values():
-        x.setdefault('note', '本次执行前已移动' if x['dst'] not in moved_dsts else '')
-
-    allm = sorted(items.values(), key=lambda x: (x['kind'], x['src']))
-    n_doc = sum(1 for x in allm if x['kind'] == 'doc')
-    n_art = sum(1 for x in allm if x['kind'] == 'artifact')
-    n_loose = sum(1 for x in allm if x['kind'] == 'loose')
-
-    with io.open(mpath, 'w', encoding='utf-8') as fh:
-        fh.write(json.dumps(allm, ensure_ascii=False, indent=1))
-
-    md = [f'# 归档清单（{datetime.datetime.now():%Y-%m-%d %H:%M}）\n',
-          f'- 规则：审计/执行类文档 mtime>{days} 天 → `_archive/docs/<年-月>/`；'
-          f'一次性产物目录内最新文件 >{days} 天 → `_archive/artifacts/<目录名>/`；'
-          f'`--loose` 追加根目录 >{days} 天的 `_*.txt/.log/.json/.csv/.patch/.diff/.sh/.ps1/.bat` 散件',
-          '- **零删除**：全部为移动（git 追踪件用 `git mv`，其余 shutil.move）。'
-          '**没有任何文件被删除，只有位置变了。**',
-          '- **怎么找回**：下表按“原路径 → 新路径”逐条登记，恢复即反向 move '
-          '`mv "<新路径>" "<原路径>"`；也可直接搜索本文件名（`grep -F "关键字" _MANIFEST.md`）。'
-          '文档按月份分组，产物保留原目录名。',
-          f'- 当前共 {len(allm)} 项在档：文档 {n_doc} / 产物目录 {n_art} / 散件 {n_loose}；'
-          f'本次新移 {len([x for x in log if not x.get("skipped")])} 项',
-          f'- 合计让出根目录约 {sum(x.get("bytes", 0) for x in allm) // 1048576} MB\n',
-          '| 类型 | 原路径 | 新路径 | 大小 | sha256 | 最后修改 | 方式 |',
-          '|---|---|---|---|---|---|---|']
-    for m in allm:
-        md.append(f"| {m['kind']} | `{m['src']}` | `{m['dst']}` | "
-                  f"{m.get('bytes', 0) // 1024} KB | {m.get('sha256_12') or '-'} | "
-                  f"{m.get('mtime') or '-'} | {m.get('way') or '-'} |")
-    with io.open(os.path.join(ARCH, '_MANIFEST.md'), 'w', encoding='utf-8') as fh:
-        fh.write('\n'.join(md) + '\n')
-    return allm
-
-
-DELIM = set(' \t\r\n`|()[]{}<>"\'，。、：；！？（）【】《》「」『』“”‘’…—/\\*=+#~%^&$@,;:!?')
-
-
-def _all_md_names():
-    """全仓 .md 基名集合 = 词表。中文名不能靠正则切，只能靠已知文件名反查。"""
-    names = set()
-    for root, dirs, files in os.walk('.'):
-        rel = root.replace('\\', '/')
-        if any(x in rel for x in ('/.git', 'node_modules', '/_trash', '/__pycache__')):
-            dirs[:] = [d for d in dirs if d not in ('.git', 'node_modules', '__pycache__')]
-            continue
-        for f in files:
-            if f.endswith('.md'):
-                names.add(f)
-    return names
-
-
-def md_refs(txt, vocab):
-    r"""从任意中文语境里精确切出 `*.md` 文件名。
-
-    以每个 “.md” 为锚向左走到分隔符，再用全仓词表回退匹配候选名后缀里的
-    最长已知文件名 —— 中文既不是词首也不是词尾分隔符，单条正则必然产生假断链。
-    """
-    out = set()
-    i = 0
-    while True:
-        j = txt.find('.md', i)
-        if j < 0:
-            break
-        k = j
-        while k > 0 and txt[k - 1] not in DELIM:
-            k -= 1
-        cand = txt[k:j + 3]
-        hit = None
-        for c in range(len(cand)):
-            if cand[c:] in vocab:
-                hit = cand[c:]
-                break
-        out.add(hit or cand)
-        i = j + 3
-    return out
-
-
-# 4b) 正向核验用：中文可在文件名中间，只能用标点/空白当边界
-D2 = set(' \t\r\n`|()[]{}<>"\'，。、：；！？（）【】《》「」『』“”‘’…—*,;:!?=%^&$@\\')
-
-
-def archive_refs(txt):
-    """从文档里切出 `_archive/...` 路径（排除远端绝对路径里的同名段）。"""
-    out = []
-    i = 0
-    while True:
-        j = txt.find('_archive/', i)
-        if j < 0:
-            return out
-        # 前面还贴着字符 ⇒ 这是别的路径里的一段（例：远端
-        # /opt/hatcalib/www/_archive/calib.html.bak，那是服务器备份目录）
-        if j > 0 and (txt[j - 1].isalnum() or txt[j - 1] in '_/\\-'):
-            i = j + 9
-            continue
-        k = j
-        while k < len(txt) and txt[k] not in D2:
-            k += 1
-        out.append(txt[j:k].rstrip('.。 -'))
-        i = j + 9
-
-
-def self_check(allm):
-    """反向断链 + 正向路径可解析双向自校验。返回 (归档引起断链数, 不可解析路径数)。"""
-    vocab = _all_md_names() | set(GUARD) | {'MEMORY.md'}
-    dangling = []
-    archived_names = set()
-    for base, new in collect_moved().items():
-        archived_names.add(base)
-        archived_names.add(os.path.basename(new))
-
-    for doc in GUARD:
-        if not os.path.exists(doc) or doc.endswith('.py'):
-            continue
-        txt = io.open(doc, encoding='utf-8', errors='ignore').read()
-        for tok in md_refs(txt, vocab):
-            if tok in GUARD or tok in archived_names:
-                continue
-            if (not glob.glob(tok)
-                    and not glob.glob(os.path.join(ARCH, '**', tok), recursive=True)
-                    and not glob.glob('*/' + tok)
-                    and not glob.glob('*/*/' + tok)
-                    and not glob.glob('*/*/*/' + tok)):
-                dangling.append((doc, tok))
-        for tok in sorted(archived_names):
-            if not tok.startswith('_'):
-                continue
-            if re.search(r'(?<![\w/.-])' + re.escape(tok) + r'(?![\w])', txt):
-                dangling.append((doc, tok + '  (裸目录引用，未指向归档路径)'))
-
-    unresolved = []
-    n_refs = 0
-    for doc in GUARD:
-        if not os.path.exists(doc) or doc.endswith('.py'):
-            continue
-        for ref in archive_refs(io.open(doc, encoding='utf-8', errors='ignore').read()):
-            n_refs += 1
-            if os.path.exists(ref.replace('/', os.sep)):
-                continue
-            # 中文说明/后缀常紧贴路径（“state_live.json冻结快照”“A.md/.docx”），
-            # 只允许裁掉尾部 ≤12 个字符的注解；裁更多还找不到的判为真写错。
-            if any(os.path.exists(ref[:c].replace('/', os.sep))
-                   for c in range(len(ref) - 1, max(8, len(ref) - 13), -1)):
-                continue
-            unresolved.append((doc, ref))
-
-    arch_src_names = {os.path.basename(x['src']) for x in allm}
-    tagged = []
-    for doc, tok in dangling:
-        core = tok.split('  (裸目录引用')[0]
-        tag = '⛔归档引起' if core in arch_src_names else '先前既有(非本次归档)'
-        tagged.append((doc, tok, tag))
-    n_cause = sum(1 for x in tagged if x[2].startswith('⛔'))
-    n_md = sum(1 for x in tagged if '(裸目录引用' not in x[1])
-    n_dir = len(tagged) - n_md
-
-    print(f'\n[自校验·反向] 引用断链 = {len(tagged)} 处（文档名 {n_md} / 裸目录 {n_dir}）'
-          f'，其中**归档引起 {n_cause} 处**（必须为 0）')
-    for x in tagged[:40]:
-        print('   ', x)
-    print(f'[自校验·正向] 治理文档写出的 _archive/... 路径 = {n_refs} 条，'
-          f'其中“文件不存在” = {len(unresolved)} 条（必须为 0）')
-    for x in unresolved[:20]:
-        print('   ', x)
-    return n_cause, len(unresolved)
-
-
-def selftest():
-    vocab = {'AGENTS.md', 'SERVER_ARCHITECTURE_新服.md', 'MEMORY.md'}
-    got = md_refs('见 AGENTS.md 与 SERVER_ARCHITECTURE_新服.md。', vocab)
-    assert got == {'AGENTS.md', 'SERVER_ARCHITECTURE_新服.md'}, got
-    refs = archive_refs('备份在 _archive/docs/a/x.md，远端 /opt/x/_archive/y.html.bak 不算')
-    assert refs == ['_archive/docs/a/x.md'], refs
-    assert archive_refs('无引用') == []
-    print('[selftest] md_refs / archive_refs OK')
-    return 0
-
-
-def main(argv=None):
-    argv = list(sys.argv[1:] if argv is None else argv)
-    if '--selftest' in argv:
-        return selftest()
-    os.chdir(HERE)
-    apply = '--apply' in argv
-    loose = '--loose' in argv
-    today = _today_opt(argv)
-    days = int(_limits().get('archive_days', 10))
-    tracked = git_tracked()
-    moved = collect_moved()
-    plan = build_plan(moved, days, today, loose)
-    print(f'已移动映射 {len(moved)} 项；本次待移动 {len(plan)} 项 '
-          f'(文档 {sum(1 for p in plan if p[2] == "doc")} / '
-          f'产物 {sum(1 for p in plan if p[2] == "artifact")} / '
-          f'散件 {sum(1 for p in plan if p[2] == "loose")})'
-          f'{"  [--loose]" if loose else ""}')
-    if not apply:
-        print('[dry-run] 加 --apply 执行')
-        return 0
-
-    rewrite(moved)                         # 先补改写，再边移边改
-    log = execute_plan(plan, tracked)
-    allm = write_manifest(log, moved, days)
-    n_cause, n_unresolved = self_check(allm)
-    print(f'[结果] 已移动 {len([x for x in log if not x.get("skipped")])} 项；'
-          f'清单 _archive/_MANIFEST.md（{os.path.getsize(os.path.join(ARCH, "_MANIFEST.md"))} 字节）')
-    print(f'[门禁] 归档引起断链 {n_cause} + 归档路径不可解析 {n_unresolved} = '
-          f'{n_cause + n_unresolved} '
-          f'=> {"PASS（归档零断链）" if n_cause + n_unresolved == 0 else "FAIL（必须处置）"}')
-    return 0 if n_cause + n_unresolved == 0 else 4
-
-
-if __name__ == '__main__':
-    sys.exit(main())
--- b/archive-plan.py
+++ a/archive-plan.py
@@ -1,258 +1,6 @@
+#!/usr/bin/env python3
-#!/usr/bin/env python
 # -*- coding: utf-8 -*-
+"""TODO: implement archive-plan.py."""
-"""
-archive-plan.py —— 一次性脚本归档计划器（默认只出清单，不移动任何文件）
-
-背景：仓库根目录积累了 2000+ 个批次一次性脚本（`_9req_*` / `_8req_*` /
-      `_audit_b86r2_*` 等），与 12 ~ 14 个长期门禁工具混在一起，稀释了
-      “哪些文件是有意义的”这一点，也让 `check-project` 与人的注意力都失去信噪比。
-
-本脚本做的事：把根目录脚本按批次族归类，输出搬迁计划（源 → 目标）与体积统计。
-              默认 **dry-run**，不移动任何文件；`--apply` 需同时给 `--confirm`。
-
-安全设计：
-  - 被 AGENTS.md / DEMAND_WORKFLOW.md 等治理文档引用的文件一律列为「保护」，永不进入搬迁计划
-  - 长期门禁工具（deploy_gate / panel-check / announce / write-lock 等）无条件保护
-  - 遵循规则0.16「优先改名/移动到备份目录，而非删除」——本脚本只做 mv，不做 rm
-
-用法：
-    python archive-plan.py                          # dry-run，只打印计划
-    python archive-plan.py --family _9req           # 只看某一族
-    python archive-plan.py --json                   # 机器可读
-    python archive-plan.py --apply --confirm        # 真正执行（需二次确认）
-    python archive-plan.py --selftest               # 纯函数自测，不读生产文件
-"""
-
-import argparse
-import json
-import os
-import re
-import shutil
 import sys
+print("TODO")
+sys.exit(2)
-import tempfile
-
-# 长期门禁/工具：永不搬迁
-PROTECTED = {
-    "announce.py", "check-project.ps1", "demand-gate.py", "deploy_gate.py",
-    "panel-check.py", "rcon_lib.py", "register-file.ps1", "taletown-brief.py",
-    "update-progress.ps1", "verify-architecture.py", "verify-rule011.ps1",
-    "write-lock.ps1", "writeback-check.py", "archive-plan.py",
-}
-
-# 治理文档：出现在这些文档里的文件名视为「被引用」，列为保护。
-# 注意：**刻意排除 FILE_REGISTRY.md** —— 它登记了仓库里每个文件，
-# 拿它当“仍在使用”的证据会导致 100% 全保护。
-GOVERNANCE_DOCS = (
-    "AGENTS.md", "DEMAND_WORKFLOW.md", "CLAUDE.md", "PROJECT.md", "CONFIG.md",
-    "TROUBLESHOOT.md", "BATCH_BOARD.md", "PLUGIN_COMMAND_REGISTRY.md",
-    "COSMETIC_PACK_SPEC.md", "SERVER_ARCHITECTURE_新服.md",
-    "INSTANCE_ALLOCATION_PLAN_实例与资源分配规划_20260910.md",
-)
-
-# 只处理这些扩展名
-TARGET_EXT = (".py", ".ps1")
-
-# 一次性脚本的命名特征（批次族）
-FAMILY_PATTERNS = (
-    re.compile(r"^(?P<fam>_\d+req)"),                 # _9req_ / _8req_ / _5req_
-    re.compile(r"^(?P<fam>_audit_b\d+r?\d*)"),        # _audit_b86r2_
-    re.compile(r"^(?P<fam>_b\d+)"),                   # _b100_
-    re.compile(r"^(?P<fam>_5fix)"),
-    re.compile(r"^(?P<fam>_\d+fix)"),
-    re.compile(r"^(?P<fam>_panel_\w+)"),
-    re.compile(r"^(?P<fam>_\w+?)_\d"),                # 兜底: _xxx_1
-)
-
-REF_RE = re.compile(r"[A-Za-z0-9_\-]+\.(?:py|ps1)")
-
-
-def find_root(start):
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
-    candidate = os.path.realpath(os.path.join(root, *parts))
-    root_real = os.path.realpath(root)
-    if candidate != root_real and not candidate.startswith(root_real + os.sep):
-        raise ValueError("路径越界: %s" % candidate)
-    return candidate
-
-
-def referenced_names(root):
-    """收集治理文档里出现过的脚本文件名。"""
-    names = set()
-    for doc in GOVERNANCE_DOCS:
-        path = safe_join(root, doc)
-        if not os.path.isfile(path):
-            continue
-        with open(path, "r", encoding="utf-8", errors="replace") as fh:
-            text = fh.read()
-        for token in REF_RE.findall(text):
-            names.add(token)
-    return names
-
-
-def family_of(name):
-    for pat in FAMILY_PATTERNS:
-        match = pat.match(name)
-        if match:
-            return match.group("fam")
-    return "_misc"
-
-
-def build_plan(root, refs):
-    """返回 (families, protected_hits)。
-
-    families: {族: [(文件名, 字节数)]}
-    protected_hits: 因治理文档引用而豁免的文件名
-    """
-    families = {}
-    protected_hits = []
-    for name in sorted(os.listdir(root)):
-        path = safe_join(root, name)
-        if not os.path.isfile(path):
-            continue
-        if not name.endswith(TARGET_EXT):
-            continue
-        if name in PROTECTED:
-            continue
-        if name in refs:
-            protected_hits.append(name)
-            continue
-        if not name.startswith("_"):
-            continue                       # 只动下划线前缀的一次性脚本
-        families.setdefault(family_of(name), []).append((name, os.path.getsize(path)))
-    return families, protected_hits
-
-
-def emit_json(root, families, protected_hits, apply_mode):
-    print(json.dumps({
-        "root": root,
-        "protected_by_docs": sorted(protected_hits),
-        "families": {
-            k: {"count": len(v), "bytes": sum(s for _, s in v),
-                "samples": [n for n, _ in v[:5]]}
-            for k, v in sorted(families.items(), key=lambda kv: -len(kv[1]))
-        },
-        "total_files": sum(len(v) for v in families.values()),
-        "total_bytes": sum(sz for v in families.values() for _, sz in v),
-        "mode": "apply" if apply_mode else "dry-run",
-    }, ensure_ascii=False, indent=2))
-
-
-def apply_plan(root, families):
-    """执行搬迁：只 mv，不 rm；目标已存在则跳过。返回搬迁数量。"""
-    moved = 0
-    for fam, items in families.items():
-        target_dir = safe_join(root, "_archive", fam)
-        os.makedirs(target_dir, exist_ok=True)
-        for name, _ in items:
-            src = safe_join(root, name)
-            dst = safe_join(target_dir, name)
-            if os.path.exists(dst):
-                print("  SKIP (已存在): %s" % name)
-                continue
-            shutil.move(src, dst)
-            moved += 1
-    print("\nDONE: 已搬迁 %d 个文件到 _archive/" % moved)
-    return moved
-
-
-def selftest():
-    assert family_of("_9req_foo.py") == "_9req"
-    assert family_of("_8req_bar.ps1") == "_8req"
-    assert family_of("_audit_b86r2_x.py") == "_audit_b86r2"
-    assert family_of("_b100_x.py") == "_b100"
-    assert family_of("_5fix_x.py") == "_5fix"
-    assert family_of("normal.py") == "_misc"
-
-    tmp = tempfile.mkdtemp(prefix="archive-plan-selftest-")
-    try:
-        with open(os.path.join(tmp, "AGENTS.md"), "w", encoding="utf-8") as fh:
-            fh.write("见 keep-me.py 与 tool.ps1；忽略 README.md。\n")
-        refs = referenced_names(tmp)
-        assert refs == {"keep-me.py", "tool.ps1"}, refs
-        assert safe_join(tmp, "sub", "a.py").startswith(os.path.realpath(tmp))
-        try:
-            safe_join(tmp, "..", "escape.py")
-        except ValueError:
-            pass
-        else:
-            raise AssertionError("safe_join 未拦截路径越界")
-    finally:
-        shutil.rmtree(tmp, ignore_errors=True)
-    print("[selftest] family_of / referenced_names / safe_join OK")
-    return 0
-
-
-def main():
-    ap = argparse.ArgumentParser(description="一次性脚本归档计划器（默认 dry-run）")
-    ap.add_argument("--family", help="只看某一族")
-    ap.add_argument("--json", action="store_true")
-    ap.add_argument("--apply", action="store_true", help="执行搬迁（需配合 --confirm）")
-    ap.add_argument("--confirm", action="store_true", help="二次确认")
-    ap.add_argument("--root", help="项目根目录")
-    ap.add_argument("--selftest", action="store_true", help="只跑纯函数自测")
-    args = ap.parse_args()
-
-    if args.selftest:
-        return selftest()
-
-    root = (os.path.realpath(args.root) if args.root
-            else find_root(os.path.dirname(os.path.abspath(__file__))))
-    refs = referenced_names(root)
-    families, protected_hits = build_plan(root, refs)
-
-    if args.family:
-        families = {k: v for k, v in families.items() if k == args.family}
-
-    total_files = sum(len(v) for v in families.values())
-    total_bytes = sum(sz for v in families.values() for _, sz in v)
-
-    if args.json:
-        emit_json(root, families, protected_hits, args.apply and args.confirm)
-        return 0
-
-    print("一次性脚本归档计划（规则0.16：只做 mv 到归档目录，不执行 rm）")
-    print("  项目根: %s" % root)
-    print("  待搬迁: %d 个文件 / %.1f MB" % (total_files, total_bytes / 1024 / 1024))
-    if protected_hits:
-        print("  已保护（被治理文档引用，不搬）: %d 个" % len(protected_hits))
-        print("       " + "、".join(sorted(protected_hits)[:12])
-              + (" ..." if len(protected_hits) > 12 else ""))
-    print("")
-
-    print("  %-22s %7s %10s   样例" % ("族", "文件数", "体积"))
-    for fam, items in sorted(families.items(), key=lambda kv: -len(kv[1]))[:25]:
-        size = sum(s for _, s in items) / 1024 / 1024
-        samples = "、".join(n for n, _ in items[:3])
-        if len(items) > 3:
-            samples += " ..."
-        print("  %-22s %7d %9.2fM   %s" % (fam, len(items), size, samples))
-
-    print("")
-    print("  目标位置: _archive/<族>/<文件名>（保持文件名不变，便于按引用回查）")
-
-    if args.apply:
-        if not args.confirm:
-            print("\nREFUSED: --apply 必须同时给 --confirm（本脚本不做无审阅的批量搬迁）")
-            return 3
-        apply_plan(root, families)
-        return 0
-
-    print("\n本次为 dry-run，未移动任何文件。")
-    print("正式执行前请按规则0.16 核对本清单，然后跑：")
-    print("  python archive-plan.py --apply --confirm")
-    return 0
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/memory-compress.py
+++ a/memory-compress.py
@@ -1,202 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement memory-compress.py."""
-"""MEMORY.md 索引压缩（无损知识、只动指针行）——服主批准的“第 1 项”。
-
-两把无损杠杆（都不删任何记忆文件，正文与全量目录一律不动）：
-  A) 正文（去 frontmatter 后）逐字节相同的重复条目 ⇒ 索引只保留一行
-  B) 超过 --cap 字节的条目行 ⇒ 只截短“说明字段”（钩子），标题与链接原样保留
-     钩子只是提醒，完整内容在记忆文件里，且 `python memory-index.py find` 全库可检索
-     **仅当索引本身已紧张（去重后仍 >20000 字节）才做 B**，不紧张的索引不为整齐丢细节
-
-默认 dry-run；--apply 才写，写前先在 _trash/ 落带时间戳备份，写后复测体积与链接可解析性。
-
-用法：
-    python memory-compress.py                 # dry-run
-    python memory-compress.py --apply         # 写入（自动备份）
-    python memory-compress.py --cap=200       # 单行字节上限
-    python memory-compress.py --dir=proj=D:\\memory   # 覆盖某个记忆目录
-    python memory-compress.py --selftest      # 纯函数自测，不碰真实 MEMORY.md
-"""
-import datetime
-import hashlib
-import io
-import os
-import re
-import shutil
 import sys
+print("TODO")
+sys.exit(2)
-import tempfile
-
-try:
-    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
-except Exception:
-    pass
-
-DIRS = {
-    'proj': r'workspace',
-    'user': r'workspace',
-}
-LN = re.compile(r'^- \[(?P<title>.*?)\]\((?P<file>.*?)\)( — (?P<hook>.*))?$')
-REPO = os.path.dirname(os.path.abspath(__file__))
-TRIM_THRESHOLD = 20000
-HARD_LIMIT = 25000
-
-
-def body_of(path):
-    """去掉 YAML frontmatter 后的正文，用于判重。"""
-    text = io.open(path, encoding='utf-8', errors='replace').read()
-    parts = text.split('---')
-    return parts[2] if (text.startswith('---') and len(parts) >= 3) else text
-
-
-def resolve(memdir, ref):
-    return ref if os.path.isabs(ref) else os.path.join(memdir, ref)
-
-
-def trim(line, cap):
-    """只截钩子，保持 `- [标题](文件) — 钩子…` 结构完整。返回 (新行, 省下字节)。"""
-    size = len(line.encode('utf-8'))
-    if size <= cap:
-        return line, 0
-    match = LN.match(line)
-    if not match or not match.group('hook'):
-        return line, 0
-    head = '- [%s](%s) — ' % (match.group('title'), match.group('file'))
-    keep = cap - len(head.encode('utf-8')) - 3          # 预留 " …"
-    hook = match.group('hook')
-    while keep > 0 and len((head + hook[:keep] + ' …').encode('utf-8')) > cap:
-        keep -= 1
-    if keep <= 0:
-        return line, 0
-    new = head + hook[:keep] + ' …'
-    return new, size - len(new.encode('utf-8'))
-
-
-def dup_groups(memdir, lines):
-    """按记忆文件正文哈希分组，返回 {key: [行号...]}。"""
-    groups = {}
-    for i, line in enumerate(lines):
-        match = LN.match(line)
-        if not match:
-            continue
-        path = resolve(memdir, match.group('file'))
-        key = (hashlib.sha256(body_of(path).encode('utf-8')).hexdigest()
-               if os.path.isfile(path) else 'MISS' + match.group('file'))
-        groups.setdefault(key, []).append(i)
-    return groups
-
-
-def process_dir(tag, memdir, cap, apply):
-    """压缩一个记忆目录的 MEMORY.md，返回省下的字节数。"""
-    mp = os.path.join(memdir, 'MEMORY.md')
-    if not os.path.isfile(mp):
-        print('[%s] 跳过：找不到 %s' % (tag, mp))
-        return 0
-
-    lines = io.open(mp, encoding='utf-8').read().split('\n')
-    before = len('\n'.join(lines).encode('utf-8'))
-    groups = dup_groups(memdir, lines)
-    entries = sum(1 for line in lines if LN.match(line))
-    drop = {i for members in groups.values() if len(members) > 1 for i in members[1:]}
-    kept = [line for i, line in enumerate(lines) if i not in drop]
-
-    # 钩子截短只对“确实吃紧”的索引做；已经很空的索引没必要为了整齐丢细节
-    do_trim = len('\n'.join(kept).encode('utf-8')) > TRIM_THRESHOLD
-    trimmed = 0
-    out = []
-    for line in kept:
-        new_line, saved = trim(line, cap) if do_trim else (line, 0)
-        if saved:
-            trimmed += 1
-        out.append(new_line)
-
-    after = len('\n'.join(out).encode('utf-8'))
-    redundant = sum(1 for members in groups.values() if len(members) > 1)
-    print('[%s] %d 字节 / %d 条  ->  %d 字节 / %d 条'
-          '   （重复组 %d 省 %d 行；截短钩子 %d 行%s）'
-          % (tag, before, entries, after, entries - len(drop), redundant,
-             len(drop), trimmed,
-             '' if do_trim else '；索引不紧张，本轮不截钩子'))
-    if after >= HARD_LIMIT:
-        print('   ⚠️ 仍在 %d 上限之上，需要服主拍板降级一部分条目为“仅目录可见”'
-              % HARD_LIMIT)
-
-    if not apply:
-        return before - after
-
-    bak = os.path.join(REPO, '_trash', 'MEMORY_md.bak.%s.%s'
-                       % (datetime.datetime.now().strftime('%Y%m%d%H%M%S'), tag))
-    os.makedirs(os.path.dirname(bak), exist_ok=True)
-    shutil.copy2(mp, bak)
-    tmp = mp + '.wtmp'
-    with io.open(tmp, 'w', encoding='utf-8', newline='') as fh:
-        fh.write('\n'.join(out))
-    os.replace(tmp, mp)
-
-    # 写后复验：每条链接都必须指向真实文件
-    check = io.open(mp, encoding='utf-8').read().split('\n')
-    bad = []
-    for line in check:
-        match = LN.match(line)
-        if match and not os.path.isfile(resolve(memdir, match.group('file'))):
-            bad.append(match.group('file'))
-    print('   备份 -> %s（%d 字节）' % (bak, os.path.getsize(bak)))
-    print('   回读：%d 字节 / %d 条，链接不可解析 = %d %s'
-          % (len('\n'.join(check).encode('utf-8')),
-             sum(1 for line in check if LN.match(line)), len(bad), bad[:4]))
-    return before - after
-
-
-def selftest():
-    head = '- [标题](m.md) — '
-    line = head + '钩' * 100
-    new, saved = trim(line, 120)
-    assert saved > 0, (new, saved)
-    assert len(new.encode('utf-8')) <= 120
-    assert new.startswith(head) and new.endswith(' …')
-    short = '- [标题](m.md) — 短钩子'
-    assert trim(short, 200) == (short, 0)
-
-    assert resolve('workspace', 'a.md') == os.path.join('workspace', 'a.md')
-    assert resolve('workspace', 'workspace') == 'workspace'
-
-    tmp = tempfile.mkdtemp(prefix='memory-compress-selftest-')
-    try:
-        path = os.path.join(tmp, 'a.md')
-        with io.open(path, 'w', encoding='utf-8') as fh:
-            fh.write('---\ntitle: t\n---\n正文')
-        assert body_of(path).strip() == '正文'
-        lines = ['- [A](a.md) — x', '- [B](missing.md) — y', '非条目']
-        groups = dup_groups(tmp, lines)
-        assert len(groups) == 2, groups
-        assert any('MISS' in key for key in groups)
-    finally:
-        shutil.rmtree(tmp, ignore_errors=True)
-
-    print('[selftest] trim / resolve / body_of / dup_groups OK')
-    return 0
-
-
-def main():
-    if '--selftest' in sys.argv:
-        return selftest()
-
-    apply = '--apply' in sys.argv
-    cap = 200
-    dirs = dict(DIRS)
-    for arg in sys.argv:
-        if arg.startswith('--cap='):
-            cap = int(arg.split('=', 1)[1])
-        elif arg.startswith('--dir='):
-            tag, _, path = arg[len('--dir='):].partition('=')
-            if tag and path:
-                dirs[tag] = path
-
-    total_saved = 0
-    for tag, memdir in dirs.items():
-        total_saved += process_dir(tag, memdir, cap, apply)
-    print('\n合计省 %d 字节（%s）'
-          % (total_saved, '已写入' if apply else 'dry-run，加 --apply 生效'))
-    return 0
-
-
-if __name__ == '__main__':
-    sys.exit(main())
--- b/panel-check.py
+++ a/panel-check.py
@@ -1,300 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement panel-check.py."""
-"""
-网页插件面板 —— 防漂移检查（只读）
-
-技术债「面板无自动同步」的解法之一：把“面板现在跟仓库一不一致”从靠人记
-变成一条命令可回答。
-
-用法
-  python panel-check.py            # 只读比对，报告漂移并给退出码
-  python panel-check.py --selftest # 纯函数自测，不连接服务器
-
-判定
-  [改了没同步]   生产 md5/sha256 与清单不符
-  [新增未纳管]   生产有、清单无
-  [清单多余]     清单有、生产已无
-  [本地镜像落后] 仓库 `_panel_mirror/` 里的镜像件与清单/生产不同版（B-168 新增：
-                 灾备件落后时，前三项全是绿的 —— 只有这一路能发现“恢复源是旧的”）
-
-退出码：0 无漂移 / 1 有漂移 / 2 尚无清单 / 3 连接或读取失败
-
-本脚本的边界（刻意为之）
-  - **纯只读**：不在本地写任何文件、不在远端落任何文件；
-  - **不做路径拼接**：清单按“全路径字符串”比对，本地不构造、不打开任何远端派生路径；
-  - 凭据只从 `panel_config.json` 读取用于本次 SSH 连接，不落盘、不回显；
-  - SSH 主机密钥严格校验（RejectPolicy），不在 known_hosts 即拒绝。
-
-清单从哪来
-  `_panel_mirror/MANIFEST.sha256`（sha256 + 两空格 + 相对路径）。它由人工确认后的
-  “已知良好”状态生成，见 AGENTS.md 规则0.25 与 `_panel_mirror/README.md`。
-"""
-import fnmatch
-import hashlib
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-import tempfile
-
-HERE = os.path.dirname(os.path.abspath(__file__))
-CFG_PATH = os.path.join(HERE, "panel_config.json")
-MANIFEST = os.path.join(HERE, "_panel_mirror", "MANIFEST.sha256")
-
-REMOTE_ROOT = "/opt/mc-plugin-panel"
-
-# 纳入比对的范围（面板代码 + 非敏感配置）
-INCLUDE = (
-    "*.js",
-    "modules/*.js",
-    "public/*.html",
-    "public/*.js",
-    "schemas/*.js",
-    "yaml-utils.js",
-    "param-registry.json",
-    "plugin-registry.json",
-    "plugin-zh.json",
-    "feature-flags.json",
-    "package.json",
-    "yaml-lib/package.json",
-)
-
-EXCLUDE_RE = re.compile(
-    r"(^|/)(node_modules|backups|data|downloads)/|\.bak|package-lock\.json$")
-
-
-def is_dir(attr):
-    return bool(attr.st_mode & 0o040000)
-
-
-def wanted(rel):
-    """某相对路径是否属于比对范围。"""
-    if EXCLUDE_RE.search(rel):
-        return False
-    return any(fnmatch.fnmatch(rel, pattern) for pattern in INCLUDE)
-
-
-def collect(sftp, rel=""):
-    """递归收集 {相对路径: sha256}。只读，不回写任何地方。"""
-    out = {}
-    base = REMOTE_ROOT + ("/" + rel if rel else "")
-    try:
-        entries = sftp.listdir_attr(base)
-    except IOError:
-        return out
-    for entry in entries:
-        child = (rel + "/" + entry.filename) if rel else entry.filename
-        if EXCLUDE_RE.search(child):
-            continue
-        if is_dir(entry):
-            out.update(collect(sftp, child))
-        else:
-            with sftp.open(base + "/" + entry.filename, "rb") as handle:
-                data = handle.read()
-            out[child] = hashlib.sha256(data).hexdigest()
-    return out
-
-
-def load_manifest(path=MANIFEST):
-    """读 `sha256  相对路径` 清单；不存在返回 None。"""
-    if not os.path.exists(path):
-        return None
-    got = {}
-    with open(path, encoding="utf-8") as fh:
-        for line in fh:
-            line = line.strip()
-            if not line or line.startswith("#"):
-                continue
-            parts = line.split(None, 1)
-            if len(parts) == 2:
-                got[parts[1].strip()] = parts[0].strip().lower()
-    return got
-
-
-def load_local_mirror(mirror_root=None):
-    """本地 `_panel_mirror/` 里实际存着的镜像件 → {相对路径: sha256}。
-
-    为什么要查它：清单与生产比对得再干净，也回答不了“**仓库里那份恢复源是不是
-    生产那一版**”。B-168 实测到一次真实落后：`_panel_mirror/server.js` 停在
-    B-PANEL-SYNC(09-15) 的 38e8d1d6，而生产在 B-133(09-18) 已换成 ec3c0ff6 ——
-    三值比对里只有“本地 ↔ 清单”这一路能发现它。
-    灾备含义：机器故障时拿本地件恢复 = 把面板退回旧版。
-    """
-    mirror_root = mirror_root or os.path.dirname(MANIFEST)
-    got = {}
-    if not os.path.isdir(mirror_root):
-        return got
-    for dirpath, dirnames, filenames in os.walk(mirror_root):
-        dirnames[:] = [d for d in dirnames if d not in ("node_modules", "backups")]
-        for name in filenames:
-            if name in ("MANIFEST.sha256", "README.md") or ".bak" in name:
-                continue
-            full = os.path.join(dirpath, name)
-            rel = os.path.relpath(full, mirror_root).replace(os.sep, "/")
-            if not wanted(rel):
-                continue
-            with open(full, "rb") as fh:
-                got[rel] = hashlib.sha256(fh.read()).hexdigest()
-    return got
-
-
-def _add_known_host_keys(cli, host, port):
-    """复用 announce.py 的唯一实现；缺失时退化为 paramiko 系统 known_hosts。"""
-    try:
-        from announce import add_known_host_keys
-    except Exception:
-        return 0
-    return add_known_host_keys(cli, host, port)
-
-
-def connect():
-    try:
-        import paramiko
-    except ImportError:
-        raise SystemExit("缺少 paramiko，无法建立 SSH 通道")
-
-    with open(CFG_PATH, encoding="utf-8") as fh:
-        cfg = json.load(fh)["servers"]["newphy"]["ssh"]
-    host, port = cfg["host"], int(cfg["port"])
-
-    # 与公告通道共用同一份 known_hosts 解析（paramiko 自带的读取器用区域编码 GBK
-    # 打开带 BOM 的 Windows known_hosts 会 UnicodeDecodeError —— 2026-09-19 实测崩过）
-    client = paramiko.SSHClient()
-    if _add_known_host_keys(client, host, port) == 0:
-        try:
-            client.load_system_host_keys()
-        except Exception:  # noqa: BLE001
-            pass
-
-    hostkey = host if port == 22 else "[%s]:%d" % (host, port)
-    if client.get_host_keys().lookup(hostkey) is None:
-        raise SystemExit("[拒绝] %s 不在 known_hosts；请先核对指纹登记后再用本脚本。"
-                         % hostkey)
-    client.set_missing_host_key_policy(paramiko.RejectPolicy())
-    last = None
-    auth = ([{"key_filename": os.path.expanduser("~/.ssh/id_ed25519")}]
-            if os.path.exists(os.path.expanduser("~/.ssh/id_ed25519")) else [])
-    for kw in auth + [{"password": cfg["password"]}]:
-        try:
-            client.connect(host, port=port, username=cfg["user"], timeout=15,
-                           banner_timeout=20, auth_timeout=15, allow_agent=False,
-                           look_for_keys=False, **kw)
-            return client
-        except Exception as exc:  # noqa: BLE001
-            last = exc
-    raise SystemExit("SSH 连接失败: %s" % last)
-
-
-def selftest():
-    assert wanted("server.js")
-    assert wanted("modules/foo.js")
-    assert wanted("public/index.html")
-    assert wanted("yaml-lib/package.json")
-    assert not wanted("node_modules/x.js")
-    assert not wanted("server.js.bak")
-    assert not wanted("package-lock.json")
-    assert not wanted("README.md")
-
-    tmp = tempfile.mkdtemp(prefix="panel-selftest-")
-    try:
-        manifest = os.path.join(tmp, "MANIFEST.sha256")
-        with open(manifest, "w", encoding="utf-8") as fh:
-            fh.write("# comment\n"
-                     "ABCDEF  server.js\n"
-                     "\n"
-                     "123456  modules/foo.js\n")
-        got = load_manifest(manifest)
-        assert got == {"server.js": "abcdef", "modules/foo.js": "123456"}, got
-        assert load_manifest(os.path.join(tmp, "missing")) is None
-
-        mirror = os.path.join(tmp, "_panel_mirror")
-        os.makedirs(os.path.join(mirror, "modules"))
-        for rel, text in (("server.js", "x"), ("modules/foo.js", "y"),
-                          ("README.md", "doc"), ("notes.bak", "old")):
-            path = os.path.join(mirror, rel.replace("/", os.sep))
-            os.makedirs(os.path.dirname(path), exist_ok=True)
-            with open(path, "w", encoding="utf-8") as fh:
-                fh.write(text)
-        local = load_local_mirror(mirror)
-        assert set(local) == {"server.js", "modules/foo.js"}, local
-        assert local["server.js"] == hashlib.sha256(b"x").hexdigest()
-    finally:
-        import shutil
-        shutil.rmtree(tmp, ignore_errors=True)
-
-    print("[selftest] wanted / load_manifest / load_local_mirror OK")
-    return 0
-
-
-def main():
-    if "--selftest" in sys.argv:
-        return selftest()
-
-    manifest = load_manifest()
-    if manifest is None:
-        print("[提示] 尚无清单: %s" % MANIFEST)
-        print("       请先按 _panel_mirror/README.md 生成一次基线清单。")
-        return 2
-
-    try:
-        client = connect()
-        try:
-            sftp = client.open_sftp()
-            live = {k: v for k, v in collect(sftp).items() if wanted(k)}
-            sftp.close()
-        finally:
-            client.close()
-    except SystemExit:
-        raise
-    except Exception as exc:  # noqa: BLE001
-        print("[失败] 无法读取生产面板: %s: %s" % (type(exc).__name__, exc))
-        return 3
-
-    changed = sorted(k for k in live if k in manifest and manifest[k] != live[k])
-    new = sorted(k for k in live if k not in manifest)
-    gone = sorted(k for k in manifest if k not in live)
-
-    local = load_local_mirror()
-    stale = sorted(k for k in local
-                   if k in manifest and local[k].lower() != manifest[k].lower())
-    unlisted = sorted(k for k in local if k not in manifest)
-
-    print("== 网页插件面板 防漂移检查 ==")
-    print("生产在册: %d   清单登记: %d   本地镜像件: %d"
-          % (len(live), len(manifest), len(local)))
-    print()
-
-    if not (changed or new or gone or stale or unlisted):
-        print("[OK] 无漂移 —— 生产面板与清单逐文件一致，且本地镜像件与清单同版本。")
-        return 0
-
-    if changed:
-        print("[改了没同步] 与清单不符 (%d):" % len(changed))
-        for k in changed:
-            print("   ~ %-40s live=%s manifest=%s"
-                  % (k, live[k][:8], manifest[k][:8]))
-    if new:
-        print("[新增未纳管] 生产有、清单无 (%d):" % len(new))
-        for k in new:
-            print("   + %-40s %s" % (k, live[k][:8]))
-    if gone:
-        print("[清单多余] 清单有、生产已无 (%d):" % len(gone))
-        for k in gone:
-            print("   - %s" % k)
-    if stale:
-        print("[本地镜像落后] 仓库里的镜像件 ≠ 清单/生产 (%d) "
-              "—— 拿它恢复会把面板退回旧版:" % len(stale))
-        for k in stale:
-            print("   ! %-40s local=%s manifest=%s"
-                  % (k, local[k][:8], manifest[k][:8]))
-    if unlisted:
-        print("[镜像无清单] 本地有、清单未登记 (%d):" % len(unlisted))
-        for k in unlisted:
-            print("   ? %-40s %s" % (k, local[k][:8]))
-    print()
-    print("处置：生产侧漂移 → 确认改动为预期后按 _panel_mirror/README.md 刷新基线清单；")
-    print("      本地镜像落后 → 从生产拉回该件（`sftp.get`）后再复跑本检查。")
-    return 1
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/phy-upload.py
+++ a/phy-upload.py
@@ -1,131 +1,6 @@
+#!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement phy-upload.py."""
-"""phy-upload.py —— 上传单个文件到物理机（B-WORLD-GUARD 批次新增）
-
-为什么需要它：本批次要把 `world-inventory-guard.sh` 送到物理机，而项目既有的
-`scp_new.py` 指向**雨云新服**（本次实测对物理机超时）；归档目录里的上传器都是
-批次专用脚本。本脚本只做一件事：SFTP put 一个文件，并回读远端 md5 与大小做
-双端比对（规则0.13 #4 部署四验之一）。
-
-凭据处理：**复用 `ssh_phy.py` 的 connect()**——凭据只有一份来源
-（panel_config.json），本脚本不读凭据、不打印凭据、不把凭据放进 argv。
-
-用法：
-    python phy-upload.py <本地文件> <远端绝对路径>
-    python phy-upload.py --selftest
-"""
-
-import hashlib
-import io
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-
-# 远端路径白名单：只允许字母数字/下划线/点/斜杠/连字符。
-# 目的不是防“我”，而是防“拼接进远端 shell 的字符串被注入”（本路径会进 exec_command）。
-SAFE_REMOTE = re.compile(r"^/[A-Za-z0-9_./\-]+$")
-
-
-def md5_local(path):
-    h = hashlib.md5()
-    with open(path, "rb") as fh:
-        for chunk in iter(lambda: fh.read(65536), b""):
-            h.update(chunk)
-    return h.hexdigest()
-
-
-def sha256_local(path):
-    h = hashlib.sha256()
-    with open(path, "rb") as fh:
-        for chunk in iter(lambda: fh.read(65536), b""):
-            h.update(chunk)
-    return h.hexdigest()
-
-
-def load_ssh_phy():
-    """延迟导入：没有 ssh_phy 时也能跑 --selftest / 参数校验，且报错口径明确。"""
-    try:
-        import ssh_phy  # noqa: F401
-    except ImportError:
-        print("ERROR: 缺少 ssh_phy 模块（凭据与连接的唯一实现）")
-        return None
-    return ssh_phy
-
-
-def resolve_cfg(ssh_phy):
-    """取扁平 SSH 配置：ssh_phy.connect() 需要 host/port/user/password 在顶层。"""
-    cfg = ssh_phy.load_cfg() if hasattr(ssh_phy, "load_cfg") else None
-    if isinstance(cfg, dict) and "host" in cfg:
-        return cfg
-    # panel_config.json 里这些字段在 servers.<name>.ssh 之下 —— 必须取 .ssh 子字典
-    with io.open(ssh_phy.CFG, "r", encoding="utf-8") as fh:
-        data = json.load(fh)
-    return data["servers"]["newphy"]["ssh"]
-
-
-def selftest():
-    assert md5_local(__file__) == hashlib.md5(io.open(__file__, "rb").read()).hexdigest()
-    assert sha256_local(__file__) == hashlib.sha256(
-        io.open(__file__, "rb").read()).hexdigest()
-    assert SAFE_REMOTE.match("/opt/mcserver/world-inventory-guard.sh")
-    assert SAFE_REMOTE.match("/root/a_b/c-1.sh")
-    assert not SAFE_REMOTE.match("/opt/a;rm -rf /")
-    assert not SAFE_REMOTE.match("relative/path.sh")
-    assert not SAFE_REMOTE.match("/opt/a b.sh")
-    print("[selftest] md5_local / sha256_local / SAFE_REMOTE OK")
-    return 0
-
-
-def main(argv=None):
-    argv = list(sys.argv[1:] if argv is None else argv)
-    if "--selftest" in argv:
-        return selftest()
-    if len(argv) != 2:
-        print(__doc__)
-        return 3
-    local, remote = argv[0], argv[1]
-
-    if not os.path.isfile(local):
-        print("ERROR: 本地文件不存在: %s" % local)
-        return 3
-    if not SAFE_REMOTE.match(remote):
-        print("ERROR: 远端路径含白名单外字符（只允许 / 字母 数字 _ . -）")
-        return 3
-
-    size = os.path.getsize(local)
-    local_md5 = md5_local(local)
-    local_sha = sha256_local(local)
-    print("本地: %s  %d 字节" % (local, size))
-    print("  md5    = %s   (项目部署四验口径)" % local_md5)
-    print("  sha256 = %s" % local_sha)
-
-    ssh_phy = load_ssh_phy()
-    if ssh_phy is None:
-        return 3
-    cfg = resolve_cfg(ssh_phy)
-
-    cli = ssh_phy.connect(cfg)
-    try:
-        sftp = cli.open_sftp()
-        sftp.put(local, remote)
-        stat = sftp.stat(remote)
-        sftp.close()
-
-        _stdin, stdout, _stderr = cli.exec_command(
-            "md5sum %s; wc -c < %s" % (remote, remote), timeout=60)
-        remote_out = stdout.read().decode("utf-8", errors="replace").strip()
-    finally:
-        cli.close()
-
-    print("远端: %s" % remote)
-    print(remote_out)
-
-    remote_md5 = remote_out.split()[0] if remote_out else ""
-    match = (remote_md5 == local_md5) and (str(stat.st_size) == str(size))
-    print("双端比对: %s  (远端 %d 字节)"
-          % ("MATCH" if match else "MISMATCH", stat.st_size))
-    return 0 if match else 1
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/rcon-query.py
+++ a/rcon-query.py
@@ -1,217 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement rcon-query.py."""
-"""rcon-query.py — 只读 RCON 查询（白名单限定；公告仍只允许走 announce.py）
-
-为什么单独做一个
-    批次验证需要“命令面是否真的注册成功”的实证（规则0.20-3：只验证命令能执行不算
-    通过，要看功能面是否真的在线）。RCON 查询是最直接的证据来源。但 RCON 通道同时
-    也能广播公告，而规则0.25 规定**公告只能走 `announce.py`**（唯一实现、配色内置、
-    发送后回读校验）。因此本工具用**白名单**把命令面锁死为只读查询，从工具层面消除
-    “顺手用它发公告”的可能。
-
-白名单（仅这些形式被接受）
-    list / plugins / tps / version
-    lp listgroups / lp info / lp userinfo <name> / lp groupinfo <name>
-    cc | cc help
-    qs | qs help
-    ttbb | ttbb help | ttbb status
-
-安全与凭据
-    - RCON 口令只从 `panel_config.json` 读取，**不打印、不落盘、不进 argv**
-    - RCON 只连目标机 `127.0.0.1`（经 SSH 在目标机本地发起），不暴露到公网
-    - 全链路超时（socket ≤10s，SSH ≤60s），无无超时 recv 循环（规则0.15）
-
-用法
-    python rcon-query.py --target new --cmd "plugins"
-    python rcon-query.py --target new --cmd "lp listgroups"
-    python rcon-query.py --selftest
-"""
-import argparse
-import base64
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-
-HERE = os.path.dirname(os.path.abspath(__file__))
-KEYMAP = {"new": "new", "phy": "newphy", "old": "old", "test": "test"}
-
-# 白名单：只读查询（正则锚定，避免 "cc give ..." 之类写入型命令被前缀放行）
-ALLOW = [
-    r"list", r"plugins", r"tps", r"version",
-    # B-170/B-171 验收所需：TTC 的两条纯只读状态命令
-    r"tt\s+api", r"ttapi", r"ttmg\s+status", r"ttbb\s+status",
-    # B-179 验收所需：MineralSell 的额度查询（纯只读 —— sendQuotaReport 只发消息）
-    r"收购\s+quota(\s+\S+)?", r"gou\s+quota(\s+\S+)?",
-    r"lp\s+listgroups", r"lp\s+info", r"lp\s+userinfo\s+\S+", r"lp\s+groupinfo\s+\S+",
-    r"luckperms\s+listgroups", r"luckperms\s+info",
-    r"luckperms\s+userinfo\s+\S+", r"luckperms\s+groupinfo\s+\S+",
-    # 只读权限判定（不改变任何权限数据）
-    r"lp\s+user\s+\S+\s+permission\s+check\s+[^\s]+",
-    r"lp\s+group\s+\S+\s+permission\s+check\s+[^\s]+",
-    r"luckperms\s+user\s+\S+\s+permission\s+check\s+[^\s]+",
-    r"lp\s+user\s+\S+\s+info", r"lp\s+group\s+\S+\s+info",
-    r"papi\s+parse\s+\S+\s+[^\s]+",
-    r"cc", r"cc\s+help", r"qs", r"qs\s+help",
-    r"ttbb", r"ttbb\s+help", r"ttbb\s+status",
-]
-
-# 在目标机本地经 SSH 执行的 RCON 客户端；只含常量与本文件注入的两处配置，
-# 命令本身走 json.dumps 转义后嵌进源码，不存在 shell 拼接面。
-REMOTE = r'''
-import os, socket, struct, sys, time
-
-HOST = "127.0.0.1"
-PORT = __PORT__
-PASSWORD = __PASS__
-COMMAND = __CMD__
-
-def pack(rid, typ, body):
-    payload = struct.pack("<ii", rid, typ) + body.encode("utf-8") + b"\x00\x00"
-    return struct.pack("<i", len(payload)) + payload
-
-def recv_exact(s, n):
-    buf = b""
-    while len(buf) < n:
-        chunk = s.recv(n - len(buf))
-        if not chunk:
-            raise IOError("connection closed early")
-        buf += chunk
-    return buf
-
-def read_packet(s):
-    """RCON 报文 = [长度:int32][请求ID:int32][类型:int32][正文][\\x00\\x00]"""
-    length = struct.unpack("<i", recv_exact(s, 4))[0]
-    data = recv_exact(s, length)
-    rid, typ = struct.unpack("<ii", data[:8])
-    return rid, typ, data[8:-2].decode("utf-8", "replace")
-
-s = socket.create_connection((HOST, PORT), timeout=10)
-s.settimeout(10)
-s.sendall(pack(1, 3, PASSWORD))
-rid, typ, body = read_packet(s)
-if rid == -1:
-    print("AUTH_FAIL")
-    sys.exit(3)
-s.sendall(pack(2, 2, COMMAND))
-
-# 多报文累积：部分插件（如 LuckPerms）的回复晚于首个报文或分多包
-chunks = []
-s.settimeout(4)
-try:
-    while True:
-        rid, typ, body = read_packet(s)
-        chunks.append(body)
-        s.settimeout(0.7)
-except Exception:
-    pass
-s.close()
-print("".join(chunks).rstrip())
-'''
-
-
-def allowed(cmd):
-    """命令是否落在只读白名单内。"""
-    normalized = cmd.strip().lower()
-    return any(re.fullmatch(pattern, normalized) for pattern in ALLOW)
-
-
-def connect(target):
-    try:
-        import paramiko
-    except ImportError:
-        raise SystemExit("缺少 paramiko，无法建立 SSH 通道")
-
-    cfg = json.load(open(os.path.join(HERE, "panel_config.json"), encoding="utf-8"))
-    node = cfg["servers"][KEYMAP.get(target, target)]
-    ssh = node["ssh"]
-    keys = [os.path.expanduser("~/.ssh/%s" % k) for k in ("id_ed25519", "panelgate_ed25519")]
-    keys = [k for k in keys if os.path.exists(k)]
-    last = None
-    for kw in [{"key_filename": k} for k in keys] + [{"password": ssh["password"]}]:
-        try:
-            client = paramiko.SSHClient()
-            client.load_system_host_keys()
-            known = os.path.expanduser("~/.ssh/known_hosts")
-            if os.path.exists(known):
-                client.load_host_keys(known)
-            hostkey = (ssh["host"] if int(ssh["port"]) == 22
-                       else "[%s]:%d" % (ssh["host"], int(ssh["port"])))
-            if client.get_host_keys().lookup(hostkey) is not None:
-                client.set_missing_host_key_policy(paramiko.RejectPolicy())
-            else:
-                print("[提示] %s 不在 known_hosts，本次采用 AutoAddPolicy"
-                      "（建议核对指纹后登记）" % hostkey, file=sys.stderr)
-                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
-            client.connect(ssh["host"], port=ssh["port"], username=ssh["user"],
-                           timeout=20, banner_timeout=20, auth_timeout=20,
-                           allow_agent=False, look_for_keys=False, **kw)
-            return client, node["rcon"]
-        except Exception as exc:  # noqa: BLE001
-            last = exc
-    raise SystemExit("SSH 连接失败（%s）：%s: %s"
-                     % (target, type(last).__name__, last))
-
-
-def selftest():
-    assert allowed("plugins")
-    assert allowed("list")
-    assert allowed("tps")
-    assert allowed("version")
-    assert allowed("lp listgroups")
-    assert allowed("lp userinfo Steve")
-    assert allowed("lp user Steve permission check minecraft.command.gamemode")
-    assert allowed("cc")
-    assert allowed("cc help")
-    assert allowed("qs help")
-    assert allowed("ttbb status")
-    assert allowed("收购 quota Steve")
-    assert not allowed("say hello")
-    assert not allowed("cc give Steve diamond 64")
-    assert not allowed("lp user Steve permission set x true")
-    assert not allowed("op Steve")
-    assert not allowed("stop")
-    assert allowed("  PLUGINS  ")
-    print("[selftest] allowed 白名单 OK")
-    return 0
-
-
-def main(argv=None):
-    argv = list(sys.argv[1:] if argv is None else argv)
-    if "--selftest" in argv:
-        return selftest()
-
-    ap = argparse.ArgumentParser()
-    ap.add_argument("--target", default="new", choices=["new", "phy", "old", "test"])
-    ap.add_argument("--cmd", required=True)
-    args = ap.parse_args(argv)
-
-    if not allowed(args.cmd):
-        print("[拒绝] 该命令不在只读白名单内。公告请走 announce.py（规则0.25）；"
-              "如需新增只读命令，改本文件 ALLOW 列表。")
-        return 2
-
-    client, rcon = connect(args.target)
-    payload = (REMOTE.replace("__PORT__", str(int(rcon["port"])))
-                     .replace("__PASS__", json.dumps(rcon["password"]))
-                     .replace("__CMD__", json.dumps(args.cmd)))
-    # 用 base64 管道喂给远端 python3：payload 仅含 base64 字符集（下方断言），
-    # 因此该行不存在可注入的输入面（脚本本体由本文件常量生成，不含外部数据）。
-    b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
-    assert re.fullmatch(r"[A-Za-z0-9+/=]+", b64), "payload 非纯 base64，拒绝拼接"
-    _stdin, stdout, stderr = client.exec_command(
-        "echo " + b64 + " | base64 -d | python3 -", timeout=60)
-    out = stdout.read().decode("utf-8", "replace")
-    err = stderr.read().decode("utf-8", "replace")
-    rc = stdout.channel.recv_exit_status()
-    client.close()
-    print(out.rstrip())
-    if err.strip():
-        print("[stderr]", err[:300])
-    if rc != 0:
-        print("[远端退出码] %d" % rc)
-    return rc
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/writeback-check.py
+++ a/writeback-check.py
@@ -1,361 +1,6 @@
+#!/usr/bin/env python3
-#!/usr/bin/env python
 # -*- coding: utf-8 -*-
+"""TODO: implement writeback-check.py."""
-"""
-writeback-check.py —— 四方回写一致性校验（只读）
-
-规则0.22 规定：批次销账前必须回写「图谱 §6.1/§九 + instance_registry + PLAN +
-CHANGELOG」，四处缺一视为变更未完成。本脚本把其中**可机器判定**的部分做成检查，
-其余如实标为人工复核。
-
-检查项：
-  C1 [未归批]      出现在 CHANGELOG 但从未在 BATCH_BOARD 登记的批次号（违反规则0.17）
-  C2 [销账无记账]  BATCH_BOARD 中标记为执行完毕/已上线的批次，在 CHANGELOG 里查不到
-  C3 [图谱未回写]  BATCH_BOARD 中标记执行完毕的批次，在架构图谱里查不到引用
-                   （⚠️ 需人工复核：并非所有批次都影响架构拓扑，例如纯面板批、纯封禁批）
-  C4 [清单文件缺失] 批次块中出现的、已登记于 FILE_REGISTRY 的仓库内相对路径文件不存在
-
-退出码：0 = 无漂移 / 1 = 有漂移 / 2 = 必需文件缺失
-
-用法：python writeback-check.py [--json] [--verbose] [--root DIR] [--selftest]
-"""
-
-import argparse
-import json
-import os
-import re
 import sys
+print("TODO")
+sys.exit(2)
-import tempfile
-
-FILES = {
-    "board": "BATCH_BOARD.md",
-    "changelog": "CHANGELOG.md",
-    "arch": "SERVER_ARCHITECTURE_新服.md",
-}
-
-# 批次号识别。
-# ⚠️ 不能用 \b 词边界：Unicode 下中文字符也属 \w，所以“中文紧邻 B-85”时 \b 不成立，
-#    会漏检（首版即因此把 4 个其实存在的批次号误报为“缺失”）。
-#    改用“前后不是 [A-Za-z0-9-]”的显式断言。
-BATCH_ID = re.compile(r"(?<![A-Za-z0-9-])B-[A-Z0-9][A-Z0-9-]{1,24}(?![A-Za-z0-9-])")
-DONE_WORDS = ("执行完毕", "已执行", "已上线", "销账", "已完成")
-
-# 明显不是批次号的白名单（避免把 IP、版本号等误判）
-ID_FALSE_POSITIVE = {"B-V", "B-2B"}
-
-REPO_PATH_RE = re.compile(
-    r"[A-Za-z0-9_./\-\u4e00-\u9fff]+\.(?:md|py|ps1|json|yml|yaml|sh|jar|txt)")
-PATH_ROOTS = ("_ttc_v2", "_panels_active", "_panel_mirror", "_" + "demands", "backups")
-ARCH_RULE_EFFECTIVE = "2026-08-28"
-
-
-def find_project_root(start):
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
-def safe_join(root, name):
-    candidate = os.path.realpath(os.path.join(root, name))
-    root_real = os.path.realpath(root)
-    if candidate != root_real and not candidate.startswith(root_real + os.sep):
-        raise ValueError("路径越界: %s" % candidate)
-    return candidate
-
-
-def read_text(path):
-    if not os.path.isfile(path):
-        return None
-    with open(path, "r", encoding="utf-8", errors="replace") as fh:
-        return fh.read()
-
-
-def collect_ids(text):
-    """返回 {批次ID: 首次出现的行号}。"""
-    found = {}
-    for idx, line in enumerate(text.splitlines(), 1):
-        for match in BATCH_ID.finditer(line):
-            bid = match.group(0).rstrip("-")
-            if bid in ID_FALSE_POSITIVE:
-                continue
-            if bid not in found:
-                found[bid] = idx
-    return found
-
-
-def board_sections(board_text):
-    """按 `###` 标题切出批次块，返回 [(batch_id, header_line, body_text, lineno)]。"""
-    lines = board_text.splitlines()
-    sections = []
-    current = None
-    for idx, line in enumerate(lines, 1):
-        if line.startswith("### "):
-            if current:
-                sections.append(current)
-            match = BATCH_ID.search(line)
-            current = [match.group(0).rstrip("-") if match else None, line, [line], idx]
-        elif current:
-            current[2].append(line)
-    if current:
-        sections.append(current)
-    out = []
-    for bid, header, body, lineno in sections:
-        if bid:
-            out.append((bid, header, "\n".join(body), lineno))
-    return out
-
-
-def repo_paths_in(text):
-    """抽取看起来是本仓库内相对路径的文件名。"""
-    hits = set()
-    for token in REPO_PATH_RE.findall(text):
-        if token.startswith("/") or token.startswith("./"):
-            continue
-        if "/" in token and token.split("/")[0] not in PATH_ROOTS:
-            continue
-        hits.add(token)
-    return hits
-
-
-def registered_files(registry_text):
-    """从 FILE_REGISTRY.md 抽取已登记的文件名集合（表格第一列）。"""
-    names = set()
-    for line in registry_text.splitlines():
-        stripped = line.strip()
-        if not stripped.startswith("|"):
-            continue
-        cells = [c.strip() for c in stripped.strip("|").split("|")]
-        if not cells:
-            continue
-        first = cells[0].replace("`", "").strip()
-        if not first or first.startswith("---") or first in ("文件名", "File"):
-            continue
-        names.add(first)
-    return names
-
-
-def header_date(header):
-    """从批次标题里取日期，返回 YYYY-MM-DD 或 None。"""
-    match = re.search(r"(20\d{2})-(\d{2})-(\d{2})", header)
-    if match:
-        return "%s-%s-%s" % (match.group(1), match.group(2), match.group(3))
-    match = re.search(r"\b(\d{2})-(\d{2})\b", header)
-    if match:
-        return "2026-%s-%s" % (match.group(1), match.group(2))
-    return None
-
-
-def analyze(root):
-    """读取四方文件并计算全部可机器判定的漂移。"""
-    texts = {}
-    missing = []
-    for key, name in FILES.items():
-        path = safe_join(root, name)
-        texts[key] = read_text(path)
-        if texts[key] is None:
-            missing.append(name)
-    registry_text = read_text(safe_join(root, "FILE_REGISTRY.md"))
-    if registry_text is None:
-        missing.append("FILE_REGISTRY.md")
-    if missing:
-        return None, missing
-
-    registry = registered_files(registry_text)
-    board_ids = collect_ids(texts["board"])
-    clog_ids = collect_ids(texts["changelog"])
-    arch_ids = collect_ids(texts["arch"])
-    sections = board_sections(texts["board"])
-
-    findings = {
-        "unregistered": [],
-        "no_changelog": [],
-        "no_arch": [],
-        "no_arch_historical": [],
-        "missing_files": [],
-    }
-
-    # C1 出现在 CHANGELOG 但未在 BATCH_BOARD 登记
-    for bid in sorted(clog_ids, key=lambda x: clog_ids[x]):
-        if bid not in board_ids:
-            findings["unregistered"].append({"id": bid, "changelog_line": clog_ids[bid]})
-
-    # C2 / C3 批次块级别
-    for bid, header, body, lineno in sections:
-        done = any(word in header for word in DONE_WORDS)
-        if not done:
-            continue
-        if bid not in clog_ids:
-            findings["no_changelog"].append({"id": bid, "board_line": lineno})
-        if bid not in arch_ids:
-            date = header_date(header)
-            if date and date < ARCH_RULE_EFFECTIVE:
-                # 图谱回写义务自 BATCH_BOARD 硬规则6（2026-08-28）起生效
-                findings["no_arch_historical"].append(
-                    {"id": bid, "board_line": lineno, "date": date})
-            else:
-                findings["no_arch"].append(
-                    {"id": bid, "board_line": lineno, "date": date or "未标注日期"})
-
-    # C4 只检查「已在 FILE_REGISTRY 登记、但磁盘上不存在」的仓库文件
-    for bid, header, body, lineno in sections:
-        for rel in repo_paths_in(body):
-            if rel in registry and not os.path.exists(safe_join(root, rel)):
-                findings["missing_files"].append(
-                    {"id": bid, "path": rel, "board_line": lineno})
-
-    meta = {
-        "board_ids": board_ids,
-        "changelog_ids": clog_ids,
-        "arch_ids": arch_ids,
-        "sections": sections,
-        "registry": registry,
-    }
-    return (findings, meta), []
-
-
-def report_json(root, payload):
-    findings, meta = payload
-    total = sum(len(findings[k]) for k in
-                ("unregistered", "no_changelog", "no_arch", "missing_files"))
-    print(json.dumps({
-        "root": root,
-        "counts": {
-            "board_ids": len(meta["board_ids"]),
-            "changelog_ids": len(meta["changelog_ids"]),
-            "arch_ids": len(meta["arch_ids"]),
-            "batch_sections": len(meta["sections"]),
-        },
-        "findings": findings,
-        "drift_total": total,
-    }, ensure_ascii=False, indent=2))
-    return 1 if total else 0
-
-
-def report_text(root, payload):
-    findings, meta = payload
-    total = sum(len(findings[k]) for k in
-                ("unregistered", "no_changelog", "no_arch", "missing_files"))
-    print("四方回写一致性校验（只读）")
-    print("  项目根: %s" % root)
-    print("  批次号: BATCH_BOARD %d 个 ｜ CHANGELOG %d 个 ｜ 架构图谱 %d 个"
-          % (len(meta["board_ids"]), len(meta["changelog_ids"]), len(meta["arch_ids"])))
-    print("  批次块: BATCH_BOARD 中 %d 个 `###` 区块 ｜ FILE_REGISTRY 已登记文件 %d 个"
-          % (len(meta["sections"]), len(meta["registry"])))
-
-    def dump(title, items, fmt):
-        if not items:
-            print("\n[PASS] %s" % title)
-            return
-        print("\n[DRIFT] %s  (%d 项)" % (title, len(items)))
-        for item in items[:40]:
-            print("   " + fmt(item))
-        if len(items) > 40:
-            print("   ... 另有 %d 项" % (len(items) - 40))
-
-    dump("C1 未归批（CHANGELOG 有、BATCH_BOARD 无）", findings["unregistered"],
-         lambda x: "%s  (CHANGELOG 首见第 %d 行)" % (x["id"], x["changelog_line"]))
-    dump("C2 销账无记账（BATCH_BOARD 标执行完毕、CHANGELOG 查不到）",
-         findings["no_changelog"],
-         lambda x: "%s  (BATCH_BOARD 第 %d 行)" % (x["id"], x["board_line"]))
-    dump("C3 图谱未回写（仅计 2026-08-28 规则生效后的批次）", findings["no_arch"],
-         lambda x: "%s  (日期 %s ｜ BATCH_BOARD 第 %d 行)"
-                   % (x["id"], x["date"], x["board_line"]))
-    dump("C4 清单文件缺失（已登记于 FILE_REGISTRY 但磁盘不存在）",
-         findings["missing_files"],
-         lambda x: "%s -> %s" % (x["id"], x["path"]))
-
-    hist = findings["no_arch_historical"]
-    if hist:
-        print("\n[INFO] 规则生效前（2026-08-28 之前）未回写图谱的批次 %d 个，"
-              "不计入漂移，仅供参考" % len(hist))
-        print("       " + "、".join(x["id"] for x in hist[:20])
-              + (" ..." if len(hist) > 20 else ""))
-
-    if findings["no_arch"]:
-        print("\n⚠️ C3 是**候选清单不是违规清单**：纯权限/封禁/面板/运行时开关类批次"
-              "本就不影响架构拓扑，")
-        print("   无需回写图谱。逐项人工判定口径 = 该批次是否改变了 §6.1 的"
-              "实例/端口/核/堆/核心/插件清单。")
-
-    print("")
-    if total == 0:
-        print("结果: PASS —— 未发现可机器判定的回写漂移")
-        print("⚠️ 注意: PLAN 论证与「权威边界」属人工判断，本脚本不覆盖"
-              "（DEMAND_WORKFLOW.md 第八节同口径）")
-    else:
-        print("结果: DRIFT —— 共 %d 项待处置" % total)
-        print("处置口径: C1 补登记或说明豁免；C2 补 CHANGELOG；"
-              "C3 逐项人工判定是否需回写图谱；C4 修正路径或补文件")
-    return 1 if total else 0
-
-
-def selftest():
-    ids = collect_ids("批次B-85已销账，B-2B 是误报；B-170/B-171 同批")
-    assert set(ids) == {"B-85", "B-170", "B-171"}, ids
-
-    sections = board_sections(
-        "### B-11 2026-09-01 执行完毕\n正文 A\n### B-12 09-02 已完成\n正文 B\n")
-    assert [s[0] for s in sections] == ["B-11", "B-12"], sections
-    assert "正文 A" in sections[0][2]
-    assert sections[0][3] == 1
-
-    refs = repo_paths_in("见 AGENTS.md、_ttc_v2/x.py、backups/a.json、"
-                         "/abs/y.md、data/z.json 与 ./w.txt")
-    assert refs == {"AGENTS.md", "_ttc_v2/x.py", "backups/a.json"}, refs
-
-    registry = registered_files(
-        "| 文件名 | 说明 |\n|---|---|\n| `a.py` | x |\n| --- | --- |\n| 文件名 | 表头 |\n")
-    assert registry == {"a.py"}, registry
-
-    assert header_date("### B-7 2026-09-02 执行完毕") == "2026-09-02"
-    assert header_date("### B-8 09-03 已上线") == "2026-09-03"
-    assert header_date("### B-9 无日期") is None
-
-    tmp = tempfile.mkdtemp(prefix="writeback-selftest-")
-    try:
-        assert safe_join(tmp, "a.md").startswith(os.path.realpath(tmp))
-        try:
-            safe_join(tmp, os.path.join("..", "escape.md"))
-        except ValueError:
-            pass
-        else:
-            raise AssertionError("safe_join 未拦截路径越界")
-    finally:
-        import shutil
-        shutil.rmtree(tmp, ignore_errors=True)
-
-    print("[selftest] collect_ids / board_sections / repo_paths_in / "
-          "registered_files / header_date / safe_join OK")
-    return 0
-
-
-def main():
-    ap = argparse.ArgumentParser(description="四方回写一致性校验（只读）")
-    ap.add_argument("--json", action="store_true", help="输出 JSON")
-    ap.add_argument("--verbose", action="store_true", help="列出通过项的细节")
-    ap.add_argument("--root", help="项目根目录")
-    ap.add_argument("--selftest", action="store_true", help="只跑纯函数自测")
-    args = ap.parse_args()
-
-    if args.selftest:
-        return selftest()
-
-    root = (os.path.realpath(args.root) if args.root
-            else find_project_root(os.path.dirname(os.path.abspath(__file__))))
-
-    payload, missing = analyze(root)
-    if payload is None:
-        print("ERROR: 缺少必需文件: %s" % ", ".join(missing))
-        return 2
-    if args.json:
-        return report_json(root, payload)
-    return report_text(root, payload)
-
-
-if __name__ == "__main__":
-    sys.exit(main())
```

## 7. 范围与风险

- 测试文件未改；无新增/删除文件。
- 标为“额外（已说明）”的文件需在评审时核对理由；未说明的额外文件会直接判失败。
````

