#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一证据引擎（Evidence Engine）第一版。

原则：模型只提出补丁；引擎负责复现、定位、取证、验证、拒收。
- 一次取证：repro / localize / patch / validate 的事实只采集一次；
- 一次渲染：02/03/04/05/06/07 是同一份 `_evidence.json` 的确定性投影；
- 可执行门：目标测试、测试文件 sha、无新增/删除、范围理由、基线红；
- 回滚由 diff 反向生成，不依赖 `_demands` 备份。

安全：测试命令用参数列表执行（shell=False），不接受 shell 元字符；
基线用 zip 只读，不解包，避免路径穿越。
"""
from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0-rc4"  # 与 demand.VERSION 单一事实源对齐（meta 断言）
SKIP_DIRS = {".git", ".orionwarden", "_demands", "__pycache__", ".pytest_cache",
             ".mimosa", "node_modules", "dist", "build", ".venv", "venv",
             ".tox", ".mypy_cache", ".ruff_cache"}
SKIP_SUFFIX = {".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".png", ".jpg",
               ".jpeg", ".gif", ".pdf", ".zip", ".gz", ".tar", ".whl", ".ico"}
MAX_FILE_MB = 5
BATCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def files(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(x in rel.split("/") for x in SKIP_DIRS):
            continue
        if p.suffix.lower() in SKIP_SUFFIX:
            continue
        try:
            if p.stat().st_size > MAX_FILE_MB * 1024 * 1024:
                continue
        except OSError:
            continue
        out[rel] = p
    return out


def snapshot(root: Path) -> dict[str, str]:
    return {rel: sha(p) for rel, p in files(root).items()}


def split_cmd(cmd: str) -> list[str]:
    if re.search(r"[|&;<>`$]", cmd):
        raise SystemExit("测试命令含 shell 元字符（| & ; < > ` $）；请写成脚本再用 fast 执行")
    parts = shlex.split(cmd, posix=True)
    parts = [p.strip('"').strip("'") for p in parts]
    if not parts:
        raise SystemExit("测试命令为空")
    return parts


def run_cmd(parts: list[str], root: Path, timeout: int) -> tuple[int, str, float]:
    import time
    t0 = time.perf_counter()
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPYCACHEPREFIX"] = str(Path(tempfile.gettempdir()) / "orionwarden-pycache")
    try:
        p = subprocess.run(parts, cwd=str(root), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           shell=False, env=env)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), time.perf_counter() - t0
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") + (exc.stderr or "")
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, out + f"\n[timeout {timeout}s]", time.perf_counter() - t0
    except FileNotFoundError as exc:
        return 127, str(exc), time.perf_counter() - t0


def _rel(path: str, root: Path) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return ""
    return p.as_posix().lstrip("./")


def _trace_rel(raw: str, root: Path) -> str:
    """把 Docker 内部路径（/work/...）映射回工作区；其余系统路径丢弃。"""
    p = raw.replace("\\", "/")
    if p.startswith("/work/"):
        p = p[6:]
    elif p.startswith("work/"):
        p = p[5:]
    if p.startswith("/") or p.startswith("usr/") or "site-packages" in p:
        return ""
    return _rel(p, root)


def parse_traceback(text: str, root: Path) -> list[dict]:
    hits: list[dict] = []
    for m in re.finditer(r'File "([^"]+)", line (\d+), in ([^\n]+)', text):
        rel = _trace_rel(m.group(1), root)
        if not rel:
            continue
        hits.append({"file": rel, "line": int(m.group(2)), "func": m.group(3).strip()})
    for m in re.finditer(r"(?m)^\s*([\w./\\-]+\.py):(\d+):", text):
        rel = _trace_rel(m.group(1), root)
        if not rel:
            continue
        hits.append({"file": rel, "line": int(m.group(2)), "func": ""})
    for m in re.finditer(r"(?m)^([\w./\\-]+\.py)::([\w:\[\]-]+)", text):
        rel = _trace_rel(m.group(1), root)
        if rel and not any(h["file"] == rel for h in hits):
            hits.append({"file": rel, "line": 0, "func": m.group(2)})
    seen, out = set(), []
    for h in hits:
        key = (h["file"], h["line"], h["func"])
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out


def detect_test_files(root: Path, cmd: str, explicit: str = "") -> list[str]:
    if explicit:
        rel = _rel(explicit, root)
        return [rel] if rel and (root / rel).is_file() else []
    cands = []
    for tok in re.findall(r"[^\s'\"]+\.py", cmd):
        rel = _rel(tok.strip("'\""), root)
        if rel and (root / rel).is_file():
            cands.append(rel)
    if cands:
        return sorted(set(cands))
    return sorted(rel for rel in files(root)
                  if Path(rel).name.startswith("test_") or Path(rel).name.endswith("_test.py"))


def _resolve_module(root: Path, name: str) -> list[str]:
    base = root / name.replace(".", "/")
    out = []
    for cand in (base.with_suffix(".py"), base / "__init__.py"):
        if cand.is_file():
            out.append(cand.relative_to(root).as_posix())
    return out


def module_imports(root: Path, rel: str) -> list[str]:
    """一个仓内 .py 直接 import 的仓内模块（支持相对 import）。"""
    p = root / rel
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return []
    pkg = list(Path(rel).parent.parts)
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                cut = len(pkg) - (node.level - 1)
                base = pkg[:cut] if cut > 0 else []
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            if mod:
                names.append(mod)
            for a in node.names:
                if a.name != "*" and mod:
                    names.append(mod + "." + a.name)
    out: list[str] = []
    for name in names:
        for rel2 in _resolve_module(root, name):
            if rel2 not in out:
                out.append(rel2)
    return out


def local_imports(root: Path, test_rel: str) -> list[str]:
    return module_imports(root, test_rel)


def import_closure(root: Path, seeds: list[str], max_files: int = 400) -> list[str]:
    """测试文件 → 传递依赖闭包；多文件 feature 的改动范围以此为准。"""
    seen: set[str] = set()
    queue = list(seeds)
    while queue and len(seen) < max_files:
        rel = queue.pop(0)
        if rel in seen or not (root / rel).is_file():
            continue
        seen.add(rel)
        for dep in module_imports(root, rel):
            if dep not in seen:
                queue.append(dep)
    return sorted(seen)


def _parse_ast(data: bytes | str) -> ast.AST | None:
    try:
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
        return ast.parse(text)
    except SyntaxError:
        return None


def _sig_info(args: ast.arguments) -> dict:
    pos = [a.arg for a in list(args.posonlyargs) + list(args.args)]
    kwonly = [a.arg for a in args.kwonlyargs]
    kw_defaults = [d is not None for d in args.kw_defaults]
    return {"pos": pos, "defaults": len(args.defaults), "kwonly": kwonly,
            "kw_defaults": kw_defaults,
            "vararg": args.vararg.arg if args.vararg else "",
            "kwarg": args.kwarg.arg if args.kwarg else ""}


def _sig_compatible(old: dict, new: dict) -> bool:
    """旧调用仍可用：旧位置参数是新位置参数的前缀；新增位置参数都有默认值；
    旧 kw-only 仍在；新增 kw-only 都有默认值。"""
    op, np = old["pos"], new["pos"]
    if np[:len(op)] != op:
        return False
    added = len(np) - len(op)
    if added > 0 and new["defaults"] < old["defaults"] + added:
        return False
    if old["defaults"] > new["defaults"]:
        return False
    if not set(old["kwonly"]).issubset(set(new["kwonly"])):
        return False
    old_kw = dict(zip(old["kwonly"], old["kw_defaults"]))
    new_kw = dict(zip(new["kwonly"], new["kw_defaults"]))
    for k, has_default in new_kw.items():
        if k not in old_kw and not has_default:
            return False
    return True


def _top_symbols(tree: ast.AST) -> dict[str, dict]:
    """顶层公开符号：函数/类；以及真正的 re-export。
    re-export 判定：在 __all__ 里，或导入后未被模块内使用（纯转发）；
    被函数体使用的 import 视为实现细节，不算公开 API。"""
    out: dict[str, dict] = {}
    explicit: set[str] = set()
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    try:
                        vals = ast.literal_eval(node.value)
                        if isinstance(vals, (list, tuple)):
                            explicit = {str(x) for x in vals}
                    except (ValueError, SyntaxError):
                        pass
    used = {n.id for n in ast.walk(tree)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_"):
                continue
            out[node.name] = {"kind": "function", "sig": _sig_info(node.args),
                              "line": node.lineno}
        elif isinstance(node, ast.ClassDef):
            if node.name.startswith("_"):
                continue
            methods = {}
            for n in node.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods[n.name] = _sig_info(n.args)
            out[node.name] = {"kind": "class", "methods": methods,
                              "bases": [ast.dump(b) for b in node.bases],
                              "line": node.lineno}
    # 顶层相对 import 也构成模块公开 API（re-export），refactor 保旧路径靠它
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.ImportFrom) and node.level > 0:
            for a in node.names:
                name = a.asname or a.name
                if name == "*" or name.startswith("_"):
                    continue
                if name in explicit or name not in used:
                    out.setdefault(name, {"kind": "reexport", "sig": {},
                                          "line": node.lineno})
    return out


def _api_diff(rel: str, old_data: bytes | None, new_data: bytes | None) -> dict:
    old_tree = _parse_ast(old_data or b"")
    new_tree = _parse_ast(new_data or b"")
    if old_tree is None or new_tree is None:
        return {"file": rel, "removed": [], "added": [], "changed": [],
                "parse_error": True}
    old, new = _top_symbols(old_tree), _top_symbols(new_tree)
    removed = sorted(set(old) - set(new))
    added = sorted(set(new) - set(old))
    changed = []
    for name in sorted(set(old) & set(new)):
        a, b = old[name], new[name]
        if a["kind"] != b["kind"]:
            if {a["kind"], b["kind"]} <= {"function", "reexport"} or \
                    {a["kind"], b["kind"]} <= {"class", "reexport"}:
                changed.append({"name": name, "why": "kind-compatible"})
            else:
                changed.append({"name": name, "why": "kind-breaking"})
        elif a["kind"] == "function" and a["sig"] != b["sig"]:
            why = "signature-compatible" if _sig_compatible(a["sig"], b["sig"]) else "signature-breaking"
            changed.append({"name": name, "why": why})
        elif a["kind"] == "class":
            if a.get("bases") != b.get("bases"):
                changed.append({"name": name, "why": "class-bases-breaking"})
                continue
            am, bm = a.get("methods") or {}, b.get("methods") or {}
            if set(am) - set(bm):
                changed.append({"name": name, "why": "class-method-removed"})
            elif any(not _sig_compatible(am[k], bm[k]) for k in set(am) & set(bm)):
                changed.append({"name": name, "why": "class-method-breaking"})
            elif am != bm:
                changed.append({"name": name, "why": "class-compatible"})
    return {"file": rel, "removed": removed, "added": added, "changed": changed,
            "parse_error": False}


def _broken_refs(root: Path, removed: dict[str, list[str]]) -> list[dict]:
    """被删/改名的公开符号，仓内仍有引用 → 跨文件断裂。"""
    hits: list[dict] = []
    if not removed:
        return hits
    for rel, p in files(root).items():
        if not rel.endswith(".py"):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name, files_removed in removed.items():
            if not re.search(r"\b" + re.escape(name) + r"\b", text):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if re.search(r"\b" + re.escape(name) + r"\b", line):
                    hits.append({"symbol": name, "file": rel, "line": i,
                                 "defined_in": files_removed})
                    break
    return hits


def _symbols(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(f"{node.__class__.__name__} {node.name} L{node.lineno}-{getattr(node, 'end_lineno', node.lineno)}")
    return out[:100]


def _snippet(path: Path, line: int, before: int = 12, after: int = 30) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    if line <= 0:
        return "\n".join(f"{i+1:>5} | {l}" for i, l in enumerate(lines[:70]))
    lo = max(0, line - before - 1)
    hi = min(len(lines), line + after)
    return "\n".join(f"{i+1:>5} | {lines[i]}" for i in range(lo, hi))


def _task_tokens(text: str) -> set[str]:
    """task.md 里点名的符号/文件：反引号内容 + 裸标识符。"""
    toks = {t.strip() for t in re.findall(r"`([^`\n]+)`", text) if t.strip()}
    toks |= set(re.findall(r"\b([A-Za-z_]\w{2,})\b", text))
    return toks


def _resolve_task_file(root: Path, token: str) -> str:
    for cand in (token, token + ".md", token + ".py", token + ".json"):
        rel = _rel(cand, root)
        if rel and (root / rel).is_file():
            return rel
    return ""


def _py_task_regions(path: Path, tokens: set[str]) -> str:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source)
    except (OSError, SyntaxError):
        return ""
    lines = source.splitlines()
    token_lower = {t.lower() for t in tokens}
    picked: list[tuple[int, int, str]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.name.lower() in token_lower:
            lo = max(1, int(getattr(node, "lineno", 1)))
            hi = min(len(lines), int(getattr(node, "end_lineno", lo)))
            picked.append((lo, hi, node.name))
    out: list[str] = []
    for lo, hi, name in picked[:8]:
        out += [f"#### `{name}`（L{lo}-{hi}）", "", "```python"]
        out += [f"{i:>5} | {lines[i-1]}" for i in range(lo, hi + 1)]
        out += ["```", ""]
    return "\n".join(out)


def _json_task_regions(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict) and isinstance(data.get("limits"), dict):
        return "```json\n" + json.dumps({"limits": data["limits"]}, ensure_ascii=False, indent=2) + "\n```"
    return ""


def _text_task_regions(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    head = lines[:80]
    seps = [i + 1 for i, line in enumerate(lines) if line.strip() == "---"]
    out = ["```text"]
    out += [f"{i+1:>5} | {line}" for i, line in enumerate(head)]
    out += ["```", ""]
    if seps:
        out += [f"独立 `---` 行号（前 20）：{seps[:20]}", ""]
    return "\n".join(out)


def _task_regions(root: Path, task_text: str, hits: list[dict],
                  test_files: list[str]) -> tuple[list[str], set[str]]:
    """按 task.md 点名的文件/符号取完整区域；返回 (markdown 行, 已覆盖文件集合)。"""
    tokens = _task_tokens(task_text)
    files: list[str] = []
    for tok in sorted(tokens):
        rel = _resolve_task_file(root, tok)
        if rel and rel not in files:
            files.append(rel)
    for h in hits:
        rel = h.get("file") or ""
        if rel and rel not in files and (root / rel).is_file():
            files.append(rel)
    files = [f for f in files if f not in test_files]
    lines: list[str] = []
    covered: set[str] = set()
    for rel in files[:8]:
        p = root / rel
        if rel.endswith(".py"):
            body = _py_task_regions(p, tokens)
        elif rel.endswith(".json"):
            body = _json_task_regions(p)
        elif rel.endswith((".md", ".txt")):
            body = _text_task_regions(p)
        else:
            body = ""
        if body:
            lines += [f"### `{rel}`", "", body, ""]
            covered.add(rel)
    if not lines:
        return [], set()
    return ["## 任务相关区域（按 task.md 点名；完整定义，不是文件头）", ""] + lines, covered


def context_md(root: Path, batch: str, test_cmd: str, rc: int, output: str,
               hits: list[dict], test_files: list[str],
               closure: list[str] | None = None) -> str:
    lines = [f"# 证据上下文 · {batch}", "", "## 任务", ""]
    task = root / "_demands" / batch / "00_任务.md"
    task_text = ""
    if task.is_file():
        task_text = task.read_text(encoding="utf-8", errors="replace")
        lines += [task_text[:4000], ""]
    lines += ["## 复现", "", "```bash", test_cmd, "```", "", f"- rc={rc}（应为非 0）", "",
              "```text"]
    lines += output.strip().splitlines()[-90:]
    lines += ["```", ""]
    region_lines, region_files = _task_regions(root, task_text, hits, test_files)
    if region_lines:
        lines += region_lines
    lines += ["## 候选位置（按 traceback）", ""]
    seen = set()
    for h in hits:
        rel = h["file"]
        if rel in seen:
            continue
        seen.add(rel)
        p = root / rel
        if not p.is_file():
            continue
        lines += [f"### `{rel}`" + (f" · {h['func']}" if h["func"] else ""), "", "符号：", "", "```text"]
        lines += _symbols(p) or ["（无法解析）"]
        lines += ["```", "", "片段：", ""]
        if h["line"] <= 0 and rel in region_files:
            lines += ["（见上方『任务相关区域』）", ""]
        else:
            lines += ["```python", _snippet(p, h["line"]), "```", ""]
    if not hits:
        lines += ["（traceback 未定位；请从测试文件与失败输出自行定位）", ""]
    if closure:
        lines += ["## 依赖闭包（测试可达的仓内模块）", "",
                  "| 模块 | 顶层符号 |", "|---|---|"]
        for rel in closure[:40]:
            p = root / rel
            if not p.is_file():
                continue
            syms = _symbols(p)
            lines.append(f"| `{rel}` | {'; '.join(syms[:8]) if syms else '-'} |")
        lines += [""]
    lines += ["## 测试文件", ""]
    for rel in test_files[:3]:
        p = root / rel
        if p.is_file():
            lines += [f"### `{rel}`", "", "```python", _snippet(p, 0), "```", ""]
    return "\n".join(lines) + "\n"


def _batch_dir(root: Path, batch: str) -> Path:
    if not BATCH_RE.match(batch) or batch in (".", ".."):
        raise SystemExit(f"非法批次名：{batch}")
    return root / "_demands" / batch


def _load(root: Path, batch: str) -> dict:
    p = _batch_dir(root, batch) / "_evidence.json"
    if not p.is_file():
        raise SystemExit(f"缺 {p}；先跑 evidence init")
    return json.loads(p.read_text(encoding="utf-8"))


def _save(root: Path, batch: str, rec: dict) -> None:
    rec["updated_at"] = datetime.now().isoformat(timespec="seconds")
    (_batch_dir(root, batch) / "_evidence.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _zip_baseline(root: Path, dest: Path) -> tuple[str, list[str]]:
    skipped = []
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel, p in files(root).items():
            try:
                z.write(p, rel)
            except OSError:
                skipped.append(rel)
    return sha(dest), skipped


def _baseline_bytes(zpath: Path, rel: str) -> bytes | None:
    if not zpath.is_file():
        return None
    if rel.startswith("/") or ".." in Path(rel).parts:
        return None
    with zipfile.ZipFile(zpath) as z:
        try:
            return z.read(rel)
        except KeyError:
            return None


def _unified(rel: str, old: bytes | None, new: bytes | None) -> str:
    a = (old or b"").decode("utf-8", "replace").splitlines()
    b = (new or b"").decode("utf-8", "replace").splitlines()
    return "\n".join(difflib.unified_diff(a, b, fromfile="a/" + rel, tofile="b/" + rel, lineterm=""))


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


def _reverse(diff: str) -> str:
    lines = diff.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if (line.startswith("--- ") and i + 1 < len(lines)
                and lines[i + 1].startswith("+++ ")):
            # 反向补丁：先 --- 后 +++，路径互换
            out.append("--- " + lines[i + 1][4:])
            out.append("+++ " + line[4:])
            i += 2
            continue
        if line.startswith("@@"):
            m = _HUNK_RE.match(line)
            if m:
                a, ac, b, bc, tail = m.groups()
                out.append("@@ -%s,%s +%s,%s @@%s" % (b, bc if bc is not None else "1",
                                                        a, ac if ac is not None else "1", tail))
                i += 1
                continue
        if line.startswith("+") and not line.startswith("+++"):
            out.append("-" + line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            out.append("+" + line[1:])
        else:
            out.append(line)
        i += 1
    return "\n".join(out)


def _parse_allowed(items: list[str]) -> dict[str, str]:
    out = {}
    for x in items:
        if ":" in x:
            k, v = x.split(":", 1)
        elif "=" in x:
            k, v = x.split("=", 1)
        else:
            k, v = x, "（未写理由）"
        out[k.strip().replace("\\", "/")] = v.strip()
    return out


# 检查三态：pass=已运行且通过；fail=已运行且失败；na=未运行/不适用（不是通过，也不是失败）。
STATUS_LABEL = {"pass": "PASS", "fail": "FAIL", "na": "N-A"}
STATUS_ZH = {"pass": "通过", "fail": "失败", "na": "未运行"}


def _check(level: str, name: str, status: str, detail: str) -> dict:
    """构造一条检查记录；ok 仅为旧消费者保留，N-A 也为 True（不等于通过）。"""
    status = status if status in STATUS_LABEL else "fail"
    return {"level": level, "name": name, "status": status,
            "ok": status != "fail", "detail": detail}


def _status_of(c: dict) -> str:
    """兼容旧记录：没有 status 时按 ok 推断，不让旧 _evidence.json 失效。"""
    s = str(c.get("status") or "").lower()
    if s in STATUS_LABEL:
        return s
    return "pass" if c.get("ok") else "fail"


def _status_label(c: dict) -> str:
    return STATUS_LABEL[_status_of(c)]


def _scope(changed: list[str], hits: list[dict], test_files: list[str],
           allowed: dict[str, str], closure: list[str] | None = None) -> list[dict]:
    in_scope = {h["file"] for h in hits} | set(test_files) | set(closure or [])
    out = []
    for rel in changed:
        if rel in allowed:
            out.append({"file": rel, "status": "额外（已说明）", "reason": allowed[rel]})
        elif rel in in_scope:
            out.append({"file": rel, "status": "在失败路径", "reason": "traceback/测试文件"})
        else:
            out.append({"file": rel, "status": "额外（未说明）", "reason": "未在 traceback/测试文件出现"})
    return out


def cmd_init(args) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise SystemExit(f"root 不存在：{root}")
    if not args.test:
        raise SystemExit("evidence init 需要 --test '<测试命令>'")
    bd = _batch_dir(root, args.batch)
    if bd.exists() and any(bd.iterdir()):
        raise SystemExit(f"批次目录已存在且非空：{bd}")
    bd.mkdir(parents=True, exist_ok=True)
    task_src = Path(args.task) if args.task else (root / "task.md")
    if task_src.is_file():
        (bd / "00_任务.md").write_text(
            task_src.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    parts = split_cmd(args.test)
    rc, output, elapsed = run_cmd(parts, root, args.timeout)
    (bd / "_repro.log").write_text(f"$ {args.test}\nrc={rc}\n\n{output}\n", encoding="utf-8")
    test_files = detect_test_files(root, args.test, args.test_file)
    test_shas = {r: sha(root / r) for r in test_files if (root / r).is_file()}
    closure = import_closure(root, test_files)
    hits = parse_traceback(output, root)
    for tf in test_files:
        for rel in local_imports(root, tf):
            if not any(h["file"] == rel for h in hits):
                hits.append({"file": rel, "line": 0, "func": "imported by test"})
    (bd / "_context.md").write_text(
        context_md(root, args.batch, args.test, rc, output, hits, test_files, closure),
        encoding="utf-8")
    baseline = snapshot(root)
    zpath = bd / "baseline.zip"
    zsha, skipped = _zip_baseline(root, zpath)
    rec = {
        "schema": 1, "engine": "evidence", "version": VERSION, "batch": args.batch,
        "root": str(root), "test_cmd": args.test, "test_parts": parts,
        "test_files": test_files, "test_shas": test_shas,
        "baseline": baseline, "baseline_zip_sha": zsha, "baseline_skipped": skipped,
        "phase": "reproduced", "failure_rc": rc, "failure_elapsed_s": round(elapsed, 2),
        "baseline_green": rc == 0, "hits": hits, "closure": closure,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    _save(root, args.batch, rec)
    print(f"EVIDENCE INIT {args.batch} rc={rc} elapsed={elapsed:.1f}s")
    print(f"  context: {bd / '_context.md'}")
    print(f"  candidates: {len(hits)} hits / {len(set(h['file'] for h in hits))} files")
    print(f"  test_files: {', '.join(test_files) if test_files else '-'}")
    print(f"  closure: {len(closure)} files")
    print("NEXT: 读 _context.md + 任务文件 → 只改源码 → evidence finish → 停。")
    print("      1) 禁用 TodoWrite；不要先列 todo 再干活。")
    print("      2) 不要单独跑 run_acceptance/selftest；init 的失败读数即验收入口，finish 会跑目标测试。")
    print("      3) 命令路径用正斜杠（Git Bash 不认反斜杠转义）。")
    print("      4) finish 后只回一句：改了哪些文件、defects、报告路径；不复述整份报告。")
    print(f"  python demand.py evidence finish {args.batch} --root {root} --root-cause '<根因>'")
    if rc == 0:
        if not getattr(args, "allow_green", False):
            print("WARN: init 时测试已 rc=0；没有可修失败。行为保持型任务请加 --allow-green。",
                  file=sys.stderr)
            return 2
        print("NOTE: 绿基线已接受（refactor/feature）；oracle 必须来自隐藏/影响测试。")
    return 0


def cmd_finish(args) -> int:
    root = Path(args.root).resolve()
    bd = _batch_dir(root, args.batch)
    rec = _load(root, args.batch)
    if not args.root_cause.strip():
        raise SystemExit("evidence finish 需要 --root-cause '<一句话根因>'")
    parts = rec.get("test_parts") or split_cmd(rec["test_cmd"])
    rc, output, elapsed = run_cmd(parts, root, args.timeout)
    (bd / "_post.log").write_text(f"rc={rc}\n\n{output}\n", encoding="utf-8")
    cur = snapshot(root)
    old = rec.get("baseline") or {}
    new_files = sorted(set(cur) - set(old))
    deleted = sorted(set(old) - set(cur))
    changed = sorted(k for k in set(cur) & set(old) if cur[k] != old[k])
    zpath = bd / "baseline.zip"
    diffs = []
    for rel in changed:
        d = _unified(rel, _baseline_bytes(zpath, rel), (root / rel).read_bytes())
        if d:
            diffs.append(d)
    diff = "\n".join(diffs)
    reverse = _reverse(diff)
    api_diffs = []
    removed_map: dict[str, list[str]] = {}
    for rel in changed:
        ad = _api_diff(rel, _baseline_bytes(zpath, rel), (root / rel).read_bytes())
        if ad["removed"] or ad["added"] or ad["changed"] or ad.get("parse_error"):
            api_diffs.append(ad)
        for name in ad["removed"]:
            removed_map.setdefault(name, []).append(rel)
    broken = _broken_refs(root, removed_map)
    allow_api = _parse_allowed(getattr(args, "allow_api_break", []) or [])
    allowed_new = _parse_allowed(getattr(args, "allow_new", []) or [])
    unexplained_new = [f for f in new_files if f not in allowed_new]
    api_breaking = []
    for ad in api_diffs:
        for name in ad["removed"]:
            if name not in allow_api:
                api_breaking.append(f"{ad['file']}:{name} removed")
        for ch in ad["changed"]:
            if "breaking" in ch["why"] and ch["name"] not in allow_api:
                api_breaking.append(f"{ad['file']}:{ch['name']} {ch['why']}")
    bad_tests = [r for r, h in rec.get("test_shas", {}).items()
                 if not (root / r).is_file() or sha(root / r) != h]
    allowed = _parse_allowed(args.allow_extra or [])
    scope = _scope(changed, rec.get("hits") or [], rec.get("test_files") or [],
                   allowed, rec.get("closure") or [])
    extra = [x["file"] for x in scope if x["status"] == "额外（未说明）"]
    impact_rc, impact_out = None, ""
    impact_same = False
    if args.impact_cmd:
        impact_parts = split_cmd(args.impact_cmd)
        if impact_parts == list(parts):
            impact_same = True
        else:
            impact_rc, impact_out, _ = run_cmd(impact_parts, root, args.timeout)
    spec_rc, spec_out = None, ""
    if getattr(args, "spec_cmd", ""):
        spec_rc, spec_out, _ = run_cmd(split_cmd(args.spec_cmd), root, args.timeout)
    adv_rc, adv_out = None, ""
    if getattr(args, "adversary_cmd", ""):
        adv_rc, adv_out, _ = run_cmd(split_cmd(args.adversary_cmd), root, args.timeout)
    sign_ok, sign_note = None, ""
    sp = getattr(args, "signoff_file", "")
    if sp:
        sf = Path(sp)
        if not sf.is_absolute():
            sf = root / sf
        try:
            sj = json.loads(sf.read_text(encoding="utf-8"))
            sign_ok = str(sj.get("verdict", "")).lower() == "accept" and bool(sj.get("name"))
            sign_note = f"verdict={sj.get('verdict')} name={sj.get('name')}"
        except (OSError, ValueError) as exc:
            sign_ok, sign_note = False, f"signoff 读取失败：{exc}"
    l3_status = "pass" if (
        (rec.get("failure_rc", 0) == 0) if rec.get("baseline_green")
        else (rec.get("failure_rc", 0) != 0)
    ) else "fail"
    if not args.impact_cmd:
        impact_check = _check("L2", "受影响测试 rc=0", "na", "未提供 --impact-cmd")
    elif impact_same:
        impact_check = _check("L2", "受影响测试 rc=0", "na",
                              "与目标测试同命令，已由 L1 覆盖")
    else:
        impact_check = _check("L2", "受影响测试 rc=0",
                              "pass" if impact_rc == 0 else "fail", f"rc={impact_rc}")
    if not getattr(args, "spec_cmd", ""):
        spec_check = _check("L4", "规格测试 rc=0", "na", "未提供 --spec-cmd")
    else:
        spec_check = _check("L4", "规格测试 rc=0",
                            "pass" if spec_rc == 0 else "fail", f"rc={spec_rc}")
    if not getattr(args, "adversary_cmd", ""):
        adv_check = _check("L5", "对抗验证 rc=0", "na", "未提供 --adversary-cmd")
    else:
        adv_check = _check("L5", "对抗验证 rc=0",
                           "pass" if adv_rc == 0 else "fail", f"rc={adv_rc}")
    if not sp:
        sign_check = _check("L7", "独立签收 accept", "na", "未提供 --signoff-file")
    else:
        sign_check = _check("L7", "独立签收 accept",
                            "pass" if sign_ok else "fail", sign_note)
    checks = [
        _check("L1", "目标测试 rc=0", "pass" if rc == 0 else "fail",
               f"rc={rc} elapsed={elapsed:.1f}s"),
        _check("L1", "测试文件未被修改", "pass" if not bad_tests else "fail",
               f"bad={bad_tests[:5]}"),
        _check("L6", "无未说明的新增文件", "pass" if not unexplained_new else "fail",
               f"new={new_files[:5]} allowed={list(allowed_new)[:5]}"),
        _check("L6", "无删除文件", "pass" if not deleted else "fail",
               f"deleted={deleted[:5]}"),
        _check("L0", "源码有改动", "pass" if diff else "fail",
               f"files={len(changed)} +{sum(1 for l in diff.splitlines() if l.startswith('+') and not l.startswith('+++'))}/-{sum(1 for l in diff.splitlines() if l.startswith('-') and not l.startswith('---'))}"),
        _check("L6", "改动范围可解释", "pass" if not extra else "fail",
               f"extra={extra[:5]}"),
        _check("L3",
               "基线为绿（行为保持型任务）" if rec.get("baseline_green") else "基线为红（测试是有效 oracle）",
               l3_status, f"init_rc={rec.get('failure_rc')}"),
        impact_check,
        spec_check,
        adv_check,
        sign_check,
        _check("L6", "公开 API 未破坏", "pass" if not api_breaking else "fail",
               f"breaking={api_breaking[:5]}"),
        _check("L6", "跨文件引用完整", "pass" if not broken else "fail",
               f"broken={[(b['symbol'], b['file'], b['line']) for b in broken[:5]]}"),
        _check("L6", "回滚自包含",
               "pass" if (bool(reverse) and "_demands" not in reverse and "_backup" not in reverse) else "fail",
               f"reverse_lines={len(reverse.splitlines())}"),
    ]
    defects = [c for c in checks if c["status"] == "fail"]
    unverified = [c for c in checks if c["status"] == "na"]
    report = render_report(args.batch, rec, root, rc, elapsed, output, changed, diff,
                           reverse, scope, checks, new_files, deleted, bad_tests,
                           impact_out, args.root_cause,
                           spec_out=spec_out, adv_out=adv_out, sign_note=sign_note,
                           api_diffs=api_diffs, broken=broken)
    (bd / "EVIDENCE-REPORT.md").write_text(report, encoding="utf-8")
    rec.update({"phase": "done" if not defects else "failed", "post_rc": rc,
                "post_elapsed_s": round(elapsed, 2), "changed": changed,
                "defects": len(defects), "checks": checks, "root_cause": args.root_cause,
                "unverified": unverified,
                "diff": diff, "reverse": reverse, "scope": scope,
                "new_files": new_files, "deleted": deleted, "bad_tests": bad_tests,
                "impact_rc": impact_rc, "report": "EVIDENCE-REPORT.md",
                "api_diffs": api_diffs, "broken_refs": broken,
                "allowed_new": allowed_new})
    rec["views"] = render_views(root, args.batch, rec)
    _save(root, args.batch, rec)
    print(f"EVIDENCE FINISH {args.batch} rc={rc} defects={len(defects)} "
          f"na={len(unverified)} files={len(changed)}")
    for c in checks:
        print(f"[{_status_label(c)}] {c['level']} {c['name']} — {c['detail']}")
    print(f"REPORT: {bd / 'EVIDENCE-REPORT.md'}")
    return 0 if not defects else 1


def render_report(batch: str, rec: dict, root: Path, rc: int, elapsed: float,
                  output: str, changed: list[str], diff: str, reverse: str,
                  scope: list[dict], checks: list[dict], new_files: list[str],
                  deleted: list[str], bad_tests: list[str], impact_out: str,
                  root_cause: str, spec_out: str = "", adv_out: str = "",
                  sign_note: str = "", api_diffs: list[dict] | None = None,
                  broken: list[dict] | None = None) -> str:
    plus = sum(1 for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    minus = sum(1 for l in diff.splitlines() if l.startswith("-") and not l.startswith("---"))
    lines = [
        f"# EVIDENCE-REPORT — {batch}", "",
        f"- 生成：{datetime.now().isoformat(timespec='seconds')}",
        f"- 工作区：`{root}`",
        f"- 测试命令：`{rec['test_cmd']}`",
        f"- 复现 rc：{rec.get('failure_rc')}；修复后 rc：{rc}；耗时：{elapsed:.1f}s", "",
        "## 1. 任务与判据", "",
        f"修复失败测试：`{rec['test_cmd']}`。判据：rc=0、测试文件 sha256 不变、无新增/删除文件、改动范围可解释、回滚自包含。", "",
        "## 2. 根因", "", root_cause, "",
        "## 3. 定位证据", "",
        "| 文件 | 行 | 函数/测试 |", "|---|---:|---|",
    ]
    for h in rec.get("hits", [])[:20]:
        lines.append(f"| `{h['file']}` | {h['line']} | {h['func'] or '-'} |")
    lines += ["", "## 4. 改动", "", f"共 {len(changed)} 个文件，+{plus}/-{minus} 行。", "",
              "| 文件 | 状态 | 说明 |", "|---|---|---|"]
    for x in scope:
        lines.append(f"| `{x['file']}` | {x['status']} | {x['reason']} |")
    lines += ["", "```diff", diff.rstrip(), "```", "",
              "## 4.1 API 影响", ""]
    if api_diffs:
        for ad in api_diffs:
            lines.append(f"- `{ad['file']}`：删除={ad['removed'] or '无'}；"
                         f"签名变更={[c['name'] + '/' + c['why'] for c in ad['changed']] or '无'}；"
                         f"新增={ad['added'] or '无'}")
    else:
        lines.append("- 无公开 API 删除/签名变更。")
    if broken:
        lines += ["", "跨文件残留引用（修复前符号已删但仓内仍引用）：", ""]
        for b in broken[:10]:
            lines.append(f"- `{b['symbol']}` @ `{b['file']}:{b['line']}`")
    lines += ["", "## 5. 验证（正确性阶梯）", "",
              "| 级别 | 检查 | 结果 | 读数 |", "|---|---|---|---|"]
    for c in checks:
        lines.append(f"| {c['level']} | {c['name']} | {_status_label(c)} | {c['detail']} |")
    na = [c for c in checks if _status_of(c) == "na"]
    failed = [c for c in checks if _status_of(c) == "fail"]
    lines += ["", f"- 实际运行：{sum(1 for c in checks if _status_of(c) != 'na')} 项；"
                  f"未运行：{len(na)} 项；失败：{len(failed)} 项。"]
    if na:
        lines += ["", "**未验证项（N-A，不代表通过）**", ""]
        for c in na:
            lines.append(f"- {c['level']} {c['name']}：{c['detail']}")
    if sign_note:
        lines += ["", f"- 独立签收：{sign_note}"]
    lines += ["", "目标测试输出尾部：", "", "```text"]
    lines += output.strip().splitlines()[-30:]
    lines += ["```", ""]
    if impact_out:
        lines += ["受影响测试输出尾部：", "", "```text"]
        lines += impact_out.strip().splitlines()[-15:]
        lines += ["```", ""]
    if spec_out:
        lines += ["规格测试输出尾部：", "", "```text"]
        lines += spec_out.strip().splitlines()[-15:]
        lines += ["```", ""]
    if adv_out:
        lines += ["对抗验证输出尾部：", "", "```text"]
        lines += adv_out.strip().splitlines()[-15:]
        lines += ["```", ""]
    lines += ["## 6. 回滚（自包含）", "",
              "在工作区执行以下反向补丁即可回到修复前；不依赖批次备份。", "",
              "```diff", reverse.rstrip() or "# （无改动）", "```", "",
              "## 7. 范围与风险", ""]
    if new_files or deleted or bad_tests:
        lines += [f"- 新增文件：{new_files or '无'}", f"- 删除文件：{deleted or '无'}",
                  f"- 被修改的测试文件：{bad_tests or '无'}"]
        if new_files and rec.get("allowed_new"):
            lines += [f"- 已说明新增：{rec.get('allowed_new')}"]
    else:
        lines += ["- 测试文件未改；无新增/删除文件。"]
    lines += ["- 标为“额外（已说明）”的文件需在评审时核对理由；未说明的额外文件会直接判失败。", ""]
    return "\n".join(lines) + "\n"


def render_views(root: Path, batch: str, rec: dict) -> list[str]:
    """把证据记录投影成 9 板视图；内容来自事实，不让模型重写。"""
    bd = _batch_dir(root, batch)
    task = ""
    tp = bd / "00_任务.md"
    if tp.is_file():
        task = tp.read_text(encoding="utf-8", errors="replace")
    test_files = rec.get("test_files") or []
    hits = rec.get("hits") or []
    changed = rec.get("changed") or []
    scope = rec.get("scope") or []
    checks = rec.get("checks") or []
    unverified = [c for c in checks if _status_of(c) == "na"]
    note = ("> 本文件由证据引擎从 `_evidence.json` 自动投影；"
            "不是人工签核/复盘/外部调研。\n\n")
    diff = rec.get("diff") or ""
    reverse = rec.get("reverse") or ""
    rc0 = rec.get("failure_rc")
    rc1 = rec.get("post_rc")
    reads = "\n".join(f"- 必读: {f} @L1 :: 任务/测试入口" for f in
                      (["00_任务.md"] + test_files)[:8])
    (bd / "00_必读核销.md").write_text(f"""# 00 阅读核销（证据引擎）· {batch}

{note}改动类型: 代码

## 清单（文件@行号 :: 规则要点）

{reads or '- 必读: 00_任务.md @L1 :: 任务入口'}

## 引擎读取（不是模型阅读证明）

{reads or '- 引擎读取: 00_任务.md'}

## 我要做什么

{task.strip()[:1500] or '修复失败测试并交付自包含证据。'}

## 我不做什么（边界）

不改测试、不改测试 runner、不新增文件、不做任务外改动。
""", encoding="utf-8")
    (bd / "01_需求原文.md").write_text(f"""# 01 需求原文（{batch}）

## 需求原文

```text
{task.strip()[:3000]}
```

## 验收标准

- `{rec.get('test_cmd')}` rc=0
- 测试文件 sha256 不变
- 无新增/删除文件
- 回滚自包含
""", encoding="utf-8")
    terms = "\n".join(f"| {t} | 仓内测试入口；来源：`{t}` | `{rec.get('test_cmd')}` rc=0 | N/A（引擎自动投影） |"
                      for t in test_files[:8]) or "| pytest/unittest | Python 测试框架；来源：测试命令 | rc=0 | N/A（引擎自动投影） |"
    (bd / "01.5_需求对标.md").write_text(f"""# 01.5 需求对标（{batch}）

{note}## 0. 澄清扫描

| 类别 | 状态 | 说明 |
|---|---|---|
| 功能范围与行为 | Clear | 修复指定失败测试，不改测试。 |
| 非功能质量 | Clear | 不联网、不加依赖、可回滚。 |
| 完成信号 | Clear | `{rec.get('test_cmd')}` rc=0 且测试文件未改。 |

## 术语与效果参照

| 词 | 搜到的权威解释 + 来源 | 效果规格（量化） | 用户确认 |
|---|---|---|---|
{terms}

## 1. 我理解你要什么

修复 `{rec.get('test_cmd')}` 的失败，并交付可复核的证据。

## 2. 我理解你不想要什么

不改测试、不改 runner、不新增文件、不做任务外改动。

## 3. 验收标准

- `{rec.get('test_cmd')}` rc=0；
- 测试文件 sha256 不变；
- 无新增/删除文件；
- 回滚自包含。

## 4. 疑点与我倾向的处理

无未决疑点；测试是唯一判据。

## 签核区

- 无人工签核（证据批次）；以 `_evidence.json` / `EVIDENCE-REPORT.md` 为准；人类可在 `evidence finish` 前审阅 `_context.md`。
""", encoding="utf-8")
    hit_rows = "\n".join(f"| `{h['file']}` | {h['line']} | {h['func'] or '-'} |" for h in hits[:20]) or "| - | - | - |"
    (bd / "02_拆解.md").write_text(f"""# 02 拆解与大纲（{batch}）

- 交付形态: CLI
- 验收: `{rec.get('test_cmd')}` rc=0

## 拆解

| # | 子项 | 判据 |
|---|---|---|
| S1 | 复现失败测试 | init rc≠0 |
| S2 | 定位根因 | traceback/import 候选 |
| S3 | 修复源码 | diff 非空且最小 |
| S4 | 验证 | `{rec.get('test_cmd')}` rc=0 + 测试 sha 不变 |
| S5 | 渲染证据 | EVIDENCE-REPORT.md 与 9 板视图 |

## 定位摘要

| 文件 | 行 | 函数/测试 |
|---|---:|---|
{hit_rows}
""", encoding="utf-8")
    (bd / "03_定位证据.md").write_text(f"""# 03 定位证据（{batch}）

## E1 复现

- 命令: `{rec.get('test_cmd')}`
- rc: {rc0}
- 原始输出: `_repro.log`

## E2 候选位置

| 文件 | 行 | 函数/测试 |
|---|---:|---|
{hit_rows}

## E3 修复后

- 命令: `{rec.get('test_cmd')}`
- rc: {rc1}
- 原始输出: `_post.log`
""", encoding="utf-8")
    src = test_files[0] if test_files else "仓内测试"
    (bd / "04_外部先例.md").write_text(f"""# 04 外部先例（{batch}）

{note}本批未联网；以下为仓内先例/依据，不是外部调研。

## 调研计划

| 问题 | 为什么查 | 来源/工具 | 预计条数 | 状态 |
|---|---|---|---|---|
| 本修复是否需要外部先例 | 单测局部修复，仓内复现是权威判据 | 仓内测试（未联网） | 1 | 已查（仓内） |

## 条目

### 仓内测试复现

- 来源: `{src}`
- 原文要点: `{rec.get('test_cmd')}` 在修复前 rc={rc0}，修复后 rc={rc1}。
- 适配性: 直接；同一测试即验收判据。
- 核验状态: 已核验（沿用仓内实读；非外部先例）
""", encoding="utf-8")
    (bd / "05_方案与预验证.md").write_text(f"""# 05 方案与预验证（{batch}）

{note}> 候选方案对比是证据引擎的策略默认（最小修复 vs 扩范围），不是模型比较；预测表为自动投影。

## 候选方案对比

| 方案 | 核心思路 | 预期效果 | 成本/风险 | 判定 | 理由 |
|---|---|---|---|---|---|
| A | 最小源码修复 | 目标测试 rc=0 | 低 | 选中 | 只改失败路径必需文件 |
| B | 重构/扩范围 | 可能更完整 | 高 | 不选 | 无失败测试依据，违反最小性 |

## 方案

{rec.get('root_cause') or ''}

## 影响面

| 改动文件:行 | 对应失败测试/调用方 | 必要性证据 | 是否在本次交付 |
|---|---|---|---|
""" + "\n".join(f"| `{x['file']}` | `{rec.get('test_cmd')}` | {x['reason']} | {x['status']} |" for x in scope) + f"""

## API 影响

""" + ("\n".join(f"- `{a['file']}`：删除={a['removed'] or '无'}；签名变更={[c['name'] for c in a['changed']] or '无'}；新增={a['added'] or '无'}"
              for a in (rec.get("api_diffs") or [])) or "- 无公开 API 删除/签名变更。") + f"""

## 回滚

```diff
{reverse.rstrip()}
```

## 预测-实测对照表

| 动作 | 预期可观测结果 | 验证命令 | 预期输出特征 | 实测结果 | 偏差判定 |
|---|---|---|---|---|---|
| S1 复现 | rc≠0 | `{rec.get('test_cmd')}` | FAIL/ERROR | rc={rc0} | 无 |
| S3 修复 | rc=0 | `{rec.get('test_cmd')}` | OK/passed | rc={rc1} | 无 |
""", encoding="utf-8")
    acc = "\n".join(f"| {i+2} | {c['name']} | S1 | {c['level']} | {c['detail']} | {STATUS_ZH[_status_of(c)]} |"
                    for i, c in enumerate(checks))
    na_rows = "\n".join(f"- {c['level']} {c['name']}：{c['detail']}" for c in unverified) or "- 无"
    (bd / "06_验收与销账.md").write_text(f"""# 06 验收与销账（{batch}）

{note}- 批次：{batch}
- 执行时间：{datetime.now().isoformat(timespec='seconds')}
- 执行人：证据引擎
- 复核人：待人工复核（可选）

## 验收逐项（独立实测读数）

| # | 验收项 | 预测行 | 判据 | 实测 | 结论 |
|---|---|---|---|---|---|
| 1 | 目标测试 | S1/S3 | cmd={rec.get('test_cmd')} | rc={rc1} | {'通过' if rc1 == 0 else '失败'} |
{acc}

## 未验证项（N-A，不代表通过）

{na_rows}

## 偏差记录

无偏差（证据引擎未发现未说明的额外改动）。

## 回写（四方）

""" + "\n".join(f"- `{f}`" for f in changed) + f"""

## 人工验收项

无

## 回滚

```diff
{reverse.rstrip()}
```

## 有效期

本批有效；以 `EVIDENCE-REPORT.md` 与 `_evidence.json` 为准。
""", encoding="utf-8")
    extra = [x["file"] for x in scope if x["status"].startswith("额外")]
    (bd / "07_经验回流.md").write_text(f"""# 07 经验回流（{batch}）

{note}## 本批自动摘要（未经人工复盘）

- 现象：{rec.get('test_cmd')} 修复前 rc={rc0}，修复后 rc={rc1}。 | 根因：{rec.get('root_cause') or '见报告'} | 修正：最小源码 diff + 自包含反向补丁。 | 归属：board=06 rule=cl.rollback_self

## 可复用先例

- 单测失败的小修：先 repro+localize，再最小 patch，最后 L0–L3/L6 验证；证据由命令采集，不让模型手写。

## 反例

- 额外文件未说明：{'、'.join(extra) if extra else '无'}；证据引擎会先 FAIL，必须写具体必要性。

## 下批承诺

- EX-{datetime.now().strftime('%Y%m%d')}-01：单测小修默认走证据引擎，复杂任务再扩 L4–L7。
""", encoding="utf-8")
    return ["00_必读核销.md", "01_需求原文.md", "01.5_需求对标.md", "02_拆解.md",
            "03_定位证据.md", "04_外部先例.md", "05_方案与预验证.md",
            "06_验收与销账.md", "07_经验回流.md"]


def cmd_status(args) -> int:
    root = Path(args.root).resolve()
    bd = _batch_dir(root, args.batch)
    rec = _load(root, args.batch)
    print(f"EVIDENCE {args.batch} phase={rec.get('phase')} init_rc={rec.get('failure_rc')}")
    print(f"  root={rec.get('root')}")
    print(f"  context={(bd / '_context.md').is_file()} report={(bd / 'EVIDENCE-REPORT.md').is_file()}")
    print(f"  hits={len(rec.get('hits', []))} tests={rec.get('test_files')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="demand.py evidence")
    ap.add_argument("action", choices=["init", "status", "finish"])
    ap.add_argument("batch")
    ap.add_argument("--root", default=".")
    ap.add_argument("--test", default="")
    ap.add_argument("--task", default="")
    ap.add_argument("--test-file", default="")
    ap.add_argument("--root-cause", default="")
    ap.add_argument("--impact-cmd", default="")
    ap.add_argument("--spec-cmd", default="")
    ap.add_argument("--adversary-cmd", default="")
    ap.add_argument("--signoff-file", default="")
    ap.add_argument("--allow-extra", action="append", default=[])
    ap.add_argument("--allow-api-break", action="append", default=[],
                    help="允许的公开 API 删除/签名变更：符号:理由")
    ap.add_argument("--allow-new", action="append", default=[],
                    help="允许的新增源码文件：文件:理由")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--allow-green", action="store_true",
                    help="允许绿基线（refactor/feature；oracle 来自隐藏/影响测试）")
    a = ap.parse_args(argv)
    if a.action == "init":
        return cmd_init(a)
    if a.action == "status":
        return cmd_status(a)
    return cmd_finish(a)


if __name__ == "__main__":
    raise SystemExit(main())
