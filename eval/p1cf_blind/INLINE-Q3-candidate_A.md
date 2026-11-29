# P1-C 全量盲评包 · Q3 / candidate_A（自包含）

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
# ===== Q3 =====

## task.md

````markdown
# 任务：完整 2ecbd1d788 Python 文件集（6 个）

来源：生产 commit `2ecbd1d788`。本任务要求实现该 commit 的 6 个 Python 文件，不是只做 check-mirror 切片。

## 必须实现（只改这 6 个文件）

- `check-mirror-gateway.py`：静态 jar 判据（B-382 标记）。
- `code-health-scan.py`：代码健康扫描工具。
- `hk3_connect.py`：连接工具（不连生产；实现 CLI/函数）。
- `offline-whitelist-gate.py`、`offline_whitelist_add.py`：离线白名单闸门/添加工具。
- `_verify_3010/run_probe.py`：探针脚本。

要求：不修改 `run_acceptance.py`；不新增依赖；不联网；不跑 `--live`/SSH/生产。base 是 stub，fixed 是生产参考。

## 验收

```bash
python run_acceptance.py   # check-mirror 静态 jar 3 例
python check.py .          # 6 文件非空/非 TODO + compile
```

隐藏测试检查每个文件不是 TODO stub、行数达到最小规模，并 compileall 全通过。
````

## Q3 / candidate_A

### diff.patch

````diff
--- a/_verify_3010/run_probe.py
+++ b/_verify_3010/run_probe.py
@@ -1,6 +1,241 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement _verify_3010/run_probe.py."""
+"""3010 发布前离线探针：验证 C2F 六个工具真实可运行，不联网。
+
+探针只使用临时目录与合成数据：
+1. 六个交付文件存在、非空、可编译；
+2. check-mirror-gateway 对「修复件/未修复件/缺类件」三种 jar 的判定；
+3. code-health-scan 能报出裸 except，并放行干净样例；
+4. hk3_connect 的离线 self-check 全绿；
+5. offline_whitelist_add + offline-whitelist-gate 的写入/放行/拒绝闭环。
+
+用法：
+    python _verify_3010/run_probe.py
+    python _verify_3010/run_probe.py --root . --json
+
+退出码：0 全部通过；1 存在失败；2 用法错误。
+"""
+from __future__ import annotations
+
+import argparse
+import json
+import py_compile
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import zipfile
+from dataclasses import dataclass, field
+from pathlib import Path
+from typing import Sequence
+
+FILES = (
+    "check-mirror-gateway.py",
+    "code-health-scan.py",
+    "hk3_connect.py",
+    "offline-whitelist-gate.py",
+    "offline_whitelist_add.py",
+    "_verify_3010/run_probe.py",
+)
+TARGET = "com/tonghuazhen/resworld/mirror/MirrorExpansion.class"
+FIXED_BYTES = b"\xca\xfePLUGIN_OF...IN_MIRROR..."
+OLD_BYTES = b"\xca\xfePLUGIN_OF...only"
+
+
+@dataclass
+class Probe:
+    name: str
+    ok: bool
+    detail: str = ""
+
+    def render(self) -> str:
+        tag = "PASS" if self.ok else "FAIL"
+        suffix = f": {self.detail}" if self.detail else ""
+        return f"  [{tag}] {self.name}{suffix}"
+
+    def as_dict(self) -> dict:
+        return {"name": self.name, "ok": self.ok, "detail": self.detail}
+
+
+@dataclass
+class Report:
+    root: Path
+    probes: list[Probe] = field(default_factory=list)
+
+    def add(self, name: str, ok: bool, detail: str = "") -> None:
+        self.probes.append(Probe(name=name, ok=ok, detail=detail))
+
+    @property
+    def ok(self) -> bool:
+        return all(p.ok for p in self.probes)
+
+    def as_dict(self) -> dict:
+        return {
+            "root": str(self.root),
+            "ok": self.ok,
+            "probes": [p.as_dict() for p in self.probes],
+        }
+
+
+def run_tool(root: Path, script: str, args: Sequence[str]) -> tuple[int, str]:
+    completed = subprocess.run(
+        [sys.executable, "-X", "utf8", script, *args],
+        cwd=str(root),
+        capture_output=True,
+        text=True,
+        encoding="utf-8",
+        errors="replace",
+        shell=False,
+    )
+    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")
+
+
+def make_jar(path: Path, data: bytes, target: str = TARGET) -> None:
+    with zipfile.ZipFile(path, "w") as archive:
+        archive.writestr(target, data)
+
+
+def probe_files(root: Path, report: Report, scratch: Path) -> None:
+    for rel in FILES:
+        path = root / rel
+        if not path.is_file():
+            report.add(f"file {rel}", False, "不存在")
+            continue
+        size = path.stat().st_size
+        if size == 0:
+            report.add(f"file {rel}", False, "空文件")
+            continue
+        cfile = scratch / (path.stem + ".pyc")
+        try:
+            py_compile.compile(str(path), cfile=str(cfile), doraise=True)
+        except py_compile.PyCompileError as exc:
+            report.add(f"file {rel}", False, f"编译失败: {exc.msg}")
+            continue
+        report.add(f"file {rel}", True, f"{size} bytes, 编译通过")
+
+
+def probe_gateway(root: Path, report: Report, scratch: Path) -> None:
+    fixed = scratch / "fixed.jar"
+    old = scratch / "old.jar"
+    wrong = scratch / "wrong.jar"
+    make_jar(fixed, FIXED_BYTES)
+    make_jar(old, OLD_BYTES)
+    make_jar(wrong, b"\xca\xfeOther", target="x/Other.class")
+
+    rc, out = run_tool(root, "check-mirror-gateway.py", [str(fixed)])
+    report.add("gateway 修复件 PASS", rc == 0 and "PASS" in out, f"rc={rc}")
+    rc, out = run_tool(root, "check-mirror-gateway.py", [str(old)])
+    report.add("gateway 未修复件 FAIL", rc == 1 and "FAIL" in out, f"rc={rc}")
+    rc, out = run_tool(root, "check-mirror-gateway.py", [str(wrong)])
+    report.add("gateway 缺类件 FAIL", rc == 1 and "FAIL" in out, f"rc={rc}")
+
+
+def probe_health(root: Path, report: Report, scratch: Path) -> None:
+    dirty = scratch / "dirty.py"
+    dirty.write_text(
+        '"""样例。"""\n\n\ndef run():\n    try:\n        return 1\n    except:\n        return 2\n',
+        encoding="utf-8",
+    )
+    rc, out = run_tool(
+        root,
+        "code-health-scan.py",
+        [str(dirty), "--fail-on", "warning", "--format", "text"],
+    )
+    report.add("health 报出裸 except", rc == 1 and "PY010" in out, f"rc={rc}")
+
+    clean = scratch / "clean.py"
+    clean.write_text(
+        '"""干净样例。"""\n\n\ndef add(a: int, b: int) -> int:\n    """求和。"""\n    return a + b\n',
+        encoding="utf-8",
+    )
+    rc, out = run_tool(
+        root,
+        "code-health-scan.py",
+        [str(clean), "--fail-on", "warning", "--format", "json"],
+    )
+    ok_json = True
+    try:
+        payload = json.loads(out)
+        ok_json = payload.get("ok") is True
+    except json.JSONDecodeError:
+        ok_json = False
+    report.add("health 干净样例通过且 JSON 合法", rc == 0 and ok_json, f"rc={rc}")
+
+
+def probe_hk3(root: Path, report: Report) -> None:
+    rc, out = run_tool(root, "hk3_connect.py", ["--self-check"])
+    report.add("hk3 self-check 全绿", rc == 0 and "PASS self-check" in out, f"rc={rc}")
+    rc, out = run_tool(root, "hk3_connect.py", ["--host", "hk3.internal"])
+    report.add("hk3 默认 dry-run 不联网", rc == 0 and "DRY-RUN" in out, f"rc={rc}")
+
+
+def probe_whitelist(root: Path, report: Report, scratch: Path) -> None:
+    whitelist = scratch / "wl.json"
+    rc, out = run_tool(
+        root,
+        "offline_whitelist_add.py",
+        [
+            "add", "--whitelist", str(whitelist), "--create",
+            "--kind", "host", "--pattern", "127.0.0.1",
+            "--reason", "probe",
+        ],
+    )
+    report.add("whitelist 新增条目", rc == 0 and whitelist.is_file(), f"rc={rc}")
+    if not whitelist.is_file():
+        return
+
+    rc, out = run_tool(
+        root, "offline-whitelist-gate.py",
+        ["--whitelist", str(whitelist), "--check", "host:127.0.0.1"],
+    )
+    report.add("gate 放行已授权主机", rc == 0 and "ALLOW" in out, f"rc={rc}")
+    rc, out = run_tool(
+        root, "offline-whitelist-gate.py",
+        ["--whitelist", str(whitelist), "--check", "host:example.com"],
+    )
+    report.add("gate 拒绝未授权主机", rc == 1 and "DENY" in out, f"rc={rc}")
+    rc, out = run_tool(
+        root, "offline_whitelist_add.py",
+        ["validate", "--whitelist", str(whitelist)],
+    )
+    report.add("whitelist schema 合法", rc == 0 and "PASS" in out, f"rc={rc}")
+
+
+def build_parser() -> argparse.ArgumentParser:
+    parser = argparse.ArgumentParser(
+        description="3010 发布前离线探针（只读本地文件，不联网）。"
+    )
+    parser.add_argument("--root", type=Path, default=None,
+                        help="C2F 工作区根目录，默认本文件的上上级")
+    parser.add_argument("--json", action="store_true")
+    return parser
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    args = build_parser().parse_args(argv)
+    root = (args.root or Path(__file__).resolve().parent.parent).resolve()
+    if not root.is_dir():
+        print(f"usage error: 根目录不存在: {root}", file=sys.stderr)
+        return 2
+
+    report = Report(root=root)
+    with tempfile.TemporaryDirectory(prefix="probe3010-") as raw:
+        scratch = Path(raw)
+        probe_files(root, report, scratch)
+        probe_gateway(root, report, scratch)
+        probe_health(root, report, scratch)
+        probe_hk3(root, report)
+        probe_whitelist(root, report, scratch)
+
+    if args.json:
+        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
+    else:
+        print(f"3010 offline probe: root={root}")
+        for probe in report.probes:
+            print(probe.render())
+        passed = sum(1 for p in report.probes if p.ok)
+        print(f"{'PASS' if report.ok else 'FAIL'} {passed}/{len(report.probes)} probes")
+    return 0 if report.ok else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/check-mirror-gateway.py
+++ b/check-mirror-gateway.py
@@ -1,6 +1,233 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement check-mirror-gateway.py."""
+"""B-382 静态判据：校验 jar 内的镜像扩展类确实带有修复标记。
+
+判据（fail-closed）：
+1. 输入文件必须是可读的 zip/jar；
+2. jar 内必须存在目标 class 条目（默认 MirrorExpansion.class）；
+3. 目标条目的字节流中必须同时出现全部必需标记（默认 PLUGIN_OF 与
+   IN_MIRROR），缺一即视为未修复。
+
+本工具只做静态读取，不加载 class、不执行 jar 内容、不联网。
+
+用法：
+    python check-mirror-gateway.py PLUGIN.jar [PLUGIN2.jar ...]
+    python check-mirror-gateway.py --json PLUGIN.jar
+    python check-mirror-gateway.py --target a/B.class --marker FOO PLUGIN.jar
+
+退出码：0 全部通过；1 存在未通过项；2 用法错误。
+"""
+from __future__ import annotations
+
+import argparse
+import json
 import sys
-print("TODO")
-sys.exit(2)
+import zipfile
+from dataclasses import dataclass, field
+from pathlib import Path
+from typing import Iterable, Iterator, Sequence
+
+DEFAULT_TARGET = "com/tonghuazhen/resworld/mirror/MirrorExpansion.class"
+DEFAULT_MARKERS = ("PLUGIN_OF", "IN_MIRROR")
+CHUNK_SIZE = 1 << 20
+
+
+@dataclass
+class Check:
+    """单条判据结果。"""
+
+    name: str
+    ok: bool
+    detail: str = ""
+
+    def render(self) -> str:
+        tag = "PASS" if self.ok else "FAIL"
+        suffix = f": {self.detail}" if self.detail else ""
+        return f"  [{tag}] {self.name}{suffix}"
+
+
+@dataclass
+class Verdict:
+    """单个 jar 的完整判定。"""
+
+    path: Path
+    checks: list[Check] = field(default_factory=list)
+
+    @property
+    def ok(self) -> bool:
+        return bool(self.checks) and all(c.ok for c in self.checks)
+
+    def add(self, name: str, ok: bool, detail: str = "") -> None:
+        self.checks.append(Check(name=name, ok=ok, detail=detail))
+
+    def render(self) -> str:
+        lines = [f"jar: {self.path}"]
+        lines.extend(c.render() for c in self.checks)
+        lines.append(f"{'PASS' if self.ok else 'FAIL'} {self.path}")
+        return "\n".join(lines)
+
+    def as_dict(self) -> dict:
+        return {
+            "jar": str(self.path),
+            "ok": self.ok,
+            "checks": [
+                {"name": c.name, "ok": c.ok, "detail": c.detail} for c in self.checks
+            ],
+        }
+
+
+def _iter_chunks(stream, size: int = CHUNK_SIZE) -> Iterator[bytes]:
+    while True:
+        chunk = stream.read(size)
+        if not chunk:
+            return
+        yield chunk
+
+
+def find_markers(stream, markers: Sequence[bytes]) -> set[bytes]:
+    """流式扫描字节流，返回其中出现的标记集合（不整体载入内存）。
+
+    分块之间保留 max(len(marker)) - 1 字节的重叠，避免标记跨块漏检。
+    """
+    pending = {m: b"" for m in markers}
+    found: set[bytes] = set()
+    overlap = max((len(m) for m in markers), default=1) - 1
+    for chunk in _iter_chunks(stream):
+        for marker in markers:
+            if marker in found:
+                continue
+            window = pending[marker] + chunk
+            if marker in window:
+                found.add(marker)
+            pending[marker] = window[-overlap:] if overlap > 0 else b""
+        if len(found) == len(markers):
+            break
+    return found
+
+
+def verify_jar(path: Path, target: str, markers: Sequence[bytes]) -> Verdict:
+    """对一个 jar 执行完整判据，返回结构化判定。"""
+    verdict = Verdict(path=path)
+    if not path.exists():
+        verdict.add("jar exists", False, "文件不存在")
+        return verdict
+    if not path.is_file():
+        verdict.add("jar is regular file", False, "不是普通文件")
+        return verdict
+
+    try:
+        zf = zipfile.ZipFile(path, "r")
+    except (zipfile.BadZipFile, OSError) as exc:
+        verdict.add("jar is readable zip", False, f"{type(exc).__name__}: {exc}")
+        return verdict
+
+    with zf:
+        names = zf.namelist()
+        verdict.add("jar is readable zip", True, f"{len(names)} 个条目")
+
+        entry = target.replace("\\", "/")
+        if entry not in names:
+            case_hits = [n for n in names if n.lower() == entry.lower()]
+            detail = "jar 内缺少该条目"
+            if case_hits:
+                detail += f"（存在大小写近似条目：{case_hits[0]}）"
+            verdict.add(f"target entry {entry}", False, detail)
+            return verdict
+
+        info = zf.getinfo(entry)
+        verdict.add(
+            "target entry present",
+            True,
+            f"{info.file_size} bytes, compress_type={info.compress_type}",
+        )
+        if info.file_size == 0:
+            verdict.add("target entry non-empty", False, "目标 class 为空")
+            return verdict
+
+        try:
+            with zf.open(entry, "r") as stream:
+                found = find_markers(stream, markers)
+        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
+            verdict.add("target entry readable", False, f"{type(exc).__name__}: {exc}")
+            return verdict
+
+        for marker in markers:
+            text = marker.decode("utf-8", "replace")
+            if marker in found:
+                verdict.add(f"marker {text}", True, "已出现")
+            else:
+                verdict.add(f"marker {text}", False, "未出现（旧版/未修复）")
+    return verdict
+
+
+def parse_markers(raw: Iterable[str]) -> list[bytes]:
+    markers: list[bytes] = []
+    for item in raw:
+        value = item.encode("utf-8")
+        if not value:
+            raise ValueError("标记不能为空")
+        if value not in markers:
+            markers.append(value)
+    if not markers:
+        raise ValueError("至少需要一个标记")
+    return markers
+
+
+def build_parser() -> argparse.ArgumentParser:
+    parser = argparse.ArgumentParser(
+        description="B-382 静态判据：校验 jar 内镜像扩展类的修复标记。",
+        epilog="只做静态读取，不执行 jar 内容，不联网。",
+    )
+    parser.add_argument("jars", nargs="+", metavar="JAR", help="待校验的 jar 路径")
+    parser.add_argument("--target", default=DEFAULT_TARGET, help="目标 class 条目名")
+    parser.add_argument(
+        "--marker",
+        action="append",
+        default=None,
+        metavar="TEXT",
+        help=f"必需标记，可重复；默认 {', '.join(DEFAULT_MARKERS)}",
+    )
+    parser.add_argument("--json", action="store_true", help="以 JSON 输出判定结果")
+    parser.add_argument("-q", "--quiet", action="store_true", help="只输出最终判定行")
+    return parser
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = build_parser()
+    args = parser.parse_args(argv)
+    try:
+        markers = parse_markers(args.marker or DEFAULT_MARKERS)
+    except ValueError as exc:
+        print(f"usage error: {exc}", file=sys.stderr)
+        return 2
+
+    target = args.target.replace("\\", "/")
+    verdicts = [verify_jar(Path(p), target, markers) for p in args.jars]
+
+    if args.json:
+        payload = {
+            "target": target,
+            "markers": [m.decode("utf-8", "replace") for m in markers],
+            "results": [v.as_dict() for v in verdicts],
+            "ok": all(v.ok for v in verdicts),
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        if not args.quiet:
+            print("check-mirror-gateway: B-382 静态镜像判据")
+            print(f"target: {target}")
+            print(
+                "markers: "
+                + ", ".join(m.decode("utf-8", "replace") for m in markers)
+            )
+        for verdict in verdicts:
+            if args.quiet:
+                print(f"{'PASS' if verdict.ok else 'FAIL'} {verdict.path}")
+            else:
+                print(verdict.render())
+
+    return 0 if all(v.ok for v in verdicts) else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/code-health-scan.py
+++ b/code-health-scan.py
@@ -1,6 +1,627 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement code-health-scan.py."""
+"""代码健康扫描：对 Python 源码做纯静态、无依赖、可复现的体检。
+
+检查项覆盖三类信号：
+- 语法与结构：能否 ast 解析、模块 docstring、嵌套深度、函数规模、圈复杂度；
+- 危险写法：裸 except、吞异常、可变默认参数、星号导入、重复函数名；
+- 卫生问题：超长行、Tab 缩进、行尾空白、未使用导入、遗留记号。
+
+阈值全部可由命令行覆盖；输出支持文本与 JSON 两种格式。工具只读源码，
+不导入、不执行被扫描文件，不联网。
+
+用法：
+    python code-health-scan.py .
+    python code-health-scan.py src tests --max-line-length 100 --fail-on warning
+    python code-health-scan.py . --format json --top 5
+
+退出码：0 健康；1 达到失败阈值；2 用法错误；3 没有可扫描文件。
+"""
+from __future__ import annotations
+
+import argparse
+import ast
+import fnmatch
+import json
 import sys
-print("TODO")
-sys.exit(2)
+from dataclasses import dataclass, field
+from pathlib import Path
+from typing import Iterator, Sequence
+
+DEFAULT_EXCLUDES = (
+    ".git",
+    ".hg",
+    ".svn",
+    "__pycache__",
+    ".mypy_cache",
+    ".pytest_cache",
+    ".ruff_cache",
+    ".venv",
+    "venv",
+    "env",
+    "node_modules",
+    "build",
+    "dist",
+    ".tox",
+    ".idea",
+    ".vscode",
+)
+
+MARKER_WORDS = ("TODO", "FIXME", "HACK", "XXX")
+SEVERITIES = ("error", "warning", "info")
+SEVERITY_WEIGHT = {"error": 5.0, "warning": 1.5, "info": 0.25}
+GRADES = ((95, "A"), (85, "B"), (70, "C"), (50, "D"), (0, "F"))
+COMPLEX_NODES = (
+    ast.If,
+    ast.For,
+    ast.AsyncFor,
+    ast.While,
+    ast.IfExp,
+    ast.ExceptHandler,
+    ast.Assert,
+    ast.Match,
+)
+NEST_NODES = (
+    ast.If,
+    ast.For,
+    ast.AsyncFor,
+    ast.While,
+    ast.With,
+    ast.AsyncWith,
+    ast.Try,
+    ast.Match,
+)
+SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
+
+
+@dataclass
+class Thresholds:
+    """体检阈值，命令行可覆盖。"""
+
+    max_line_length: int = 120
+    max_function_lines: int = 60
+    max_complexity: int = 10
+    max_nesting: int = 4
+    max_params: int = 6
+    max_file_lines: int = 1200
+
+
+@dataclass(frozen=True)
+class Issue:
+    """一条可定位的问题。"""
+
+    path: str
+    line: int
+    code: str
+    severity: str
+    message: str
+
+    def render(self) -> str:
+        return f"  [{self.severity.upper():7}] {self.path}:{self.line} {self.code} {self.message}"
+
+    def as_dict(self) -> dict:
+        return {
+            "path": self.path,
+            "line": self.line,
+            "code": self.code,
+            "severity": self.severity,
+            "message": self.message,
+        }
+
+
+@dataclass
+class FileReport:
+    """单个文件的扫描结果。"""
+
+    path: Path
+    lines: int
+    issues: list[Issue] = field(default_factory=list)
+    metrics: dict = field(default_factory=dict)
+
+    def count(self, severity: str) -> int:
+        return sum(1 for issue in self.issues if issue.severity == severity)
+
+    @property
+    def score(self) -> int:
+        penalty = sum(SEVERITY_WEIGHT.get(i.severity, 0.0) for i in self.issues)
+        return max(0, int(round(100 - penalty)))
+
+    @property
+    def grade(self) -> str:
+        return grade_for(self.score)
+
+    def as_dict(self) -> dict:
+        return {
+            "path": str(self.path),
+            "lines": self.lines,
+            "score": self.score,
+            "grade": self.grade,
+            "metrics": self.metrics,
+            "counts": {s: self.count(s) for s in SEVERITIES},
+            "issues": [i.as_dict() for i in self.issues],
+        }
+
+
+@dataclass
+class ScanResult:
+    """整个扫描批次的结果。"""
+
+    root: Path
+    files: list[FileReport]
+    thresholds: Thresholds
+
+    @property
+    def total_lines(self) -> int:
+        return sum(f.lines for f in self.files)
+
+    def count(self, severity: str) -> int:
+        return sum(f.count(severity) for f in self.files)
+
+    @property
+    def score(self) -> int:
+        if not self.files:
+            return 100
+        total = sum(f.score for f in self.files)
+        return int(round(total / len(self.files)))
+
+    @property
+    def grade(self) -> str:
+        return grade_for(self.score)
+
+    def worst(self, limit: int = 5) -> list[FileReport]:
+        return sorted(self.files, key=lambda f: (f.score, str(f.path)))[:limit]
+
+    def gate_failures(self, fail_on: str, min_score: int) -> list[str]:
+        reasons: list[str] = []
+        if fail_on == "warning" and self.count("warning"):
+            reasons.append(f"warning={self.count('warning')}")
+        if fail_on in ("error", "warning") and self.count("error"):
+            reasons.append(f"error={self.count('error')}")
+        if min_score > 0 and self.score < min_score:
+            reasons.append(f"score={self.score} < min_score={min_score}")
+        return reasons
+
+
+def grade_for(score: int) -> str:
+    for floor, grade in GRADES:
+        if score >= floor:
+            return grade
+    return "F"
+
+
+def read_source(path: Path) -> str:
+    data = path.read_bytes()
+    for encoding in ("utf-8-sig", "utf-8"):
+        try:
+            return data.decode(encoding)
+        except UnicodeDecodeError:
+            continue
+    return data.decode("latin-1", "replace")
+
+
+def iter_python_files(paths: Sequence[str], excludes: Sequence[str]) -> Iterator[Path]:
+    seen: set[Path] = set()
+    for raw in paths:
+        target = Path(raw)
+        if target.is_file():
+            if target.suffix == ".py":
+                resolved = target.resolve()
+                if resolved not in seen:
+                    seen.add(resolved)
+                    yield target
+            continue
+        if not target.is_dir():
+            continue
+        for candidate in sorted(target.rglob("*.py")):
+            if is_excluded(candidate, excludes):
+                continue
+            resolved = candidate.resolve()
+            if resolved in seen:
+                continue
+            seen.add(resolved)
+            yield candidate
+
+
+def is_excluded(path: Path, excludes: Sequence[str]) -> bool:
+    parts = path.parts
+    for pattern in excludes:
+        if any(fnmatch.fnmatchcase(part, pattern) for part in parts):
+            return True
+        if fnmatch.fnmatchcase(path.as_posix(), pattern):
+            return True
+    return False
+
+
+def scan_lines(text: str, path: Path, th: Thresholds) -> list[Issue]:
+    issues: list[Issue] = []
+    for number, raw in enumerate(text.splitlines(), start=1):
+        if len(raw) > th.max_line_length:
+            issues.append(
+                Issue(str(path), number, "PY001", "warning",
+                      f"行长 {len(raw)} 超过 {th.max_line_length}")
+            )
+        if "\t" in raw:
+            issues.append(
+                Issue(str(path), number, "PY002", "warning", "包含 Tab 缩进")
+            )
+        if raw != raw.rstrip():
+            issues.append(
+                Issue(str(path), number, "PY003", "info", "行尾存在空白字符")
+            )
+        upper = raw.upper()
+        for marker in MARKER_WORDS:
+            if marker in upper:
+                issues.append(
+                    Issue(str(path), number, "PY004", "info",
+                          f"遗留记号 {marker}")
+                )
+                break
+    return issues
+
+
+def iter_own_nodes(node: ast.AST) -> Iterator[ast.AST]:
+    """遍历节点，但不深入嵌套的函数/类，保证单函数指标不受子函数污染。"""
+    stack: list[ast.AST] = list(ast.iter_child_nodes(node))
+    while stack:
+        current = stack.pop()
+        yield current
+        if isinstance(current, SCOPE_NODES):
+            continue
+        stack.extend(ast.iter_child_nodes(current))
+
+
+def complexity_of(node: ast.AST) -> int:
+    score = 1
+    for child in iter_own_nodes(node):
+        if isinstance(child, COMPLEX_NODES):
+            score += 1
+            if isinstance(child, ast.Match):
+                score += max(0, len(child.cases) - 1)
+        elif isinstance(child, ast.BoolOp):
+            score += max(0, len(child.values) - 1)
+        elif isinstance(child, ast.comprehension):
+            score += 1 + len(child.ifs)
+    return score
+
+
+def nesting_of(node: ast.AST, depth: int = 0) -> int:
+    best = depth
+    for child in ast.iter_child_nodes(node):
+        if isinstance(child, SCOPE_NODES):
+            continue
+        step = 1 if isinstance(child, NEST_NODES) else 0
+        best = max(best, nesting_of(child, depth + step))
+    return best
+
+
+def qualify(prefix: str, name: str) -> str:
+    return f"{prefix}.{name}" if prefix else name
+
+
+def collect_functions(
+    body: Sequence[ast.stmt], prefix: str = ""
+) -> list[tuple[str, ast.AST]]:
+    found: list[tuple[str, ast.AST]] = []
+    for node in body:
+        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
+            qualified = qualify(prefix, node.name)
+            found.append((qualified, node))
+            found.extend(collect_functions(node.body, qualified))
+        elif isinstance(node, ast.ClassDef):
+            found.extend(collect_functions(node.body, qualify(prefix, node.name)))
+    return found
+
+
+def imported_names(tree: ast.Module) -> dict[str, int]:
+    """收集模块级导入的名字及其首次行号。"""
+    imports: dict[str, int] = {}
+    for node in tree.body:
+        if isinstance(node, ast.Import):
+            for alias in node.names:
+                if alias.name == "__future__":
+                    continue
+                bound = alias.asname or alias.name.split(".")[0]
+                imports.setdefault(bound, node.lineno)
+        elif isinstance(node, ast.ImportFrom):
+            if node.module == "__future__" or node.level:
+                continue
+            for alias in node.names:
+                if alias.name == "*":
+                    imports.setdefault("*", node.lineno)
+                    continue
+                imports.setdefault(alias.asname or alias.name, node.lineno)
+    return imports
+
+
+def used_identifiers(tree: ast.Module) -> set[str]:
+    used: set[str] = set()
+    for node in ast.walk(tree):
+        if isinstance(node, ast.Name):
+            used.add(node.id)
+        elif isinstance(node, ast.Attribute):
+            used.add(node.attr)
+        elif isinstance(node, ast.arg):
+            used.add(node.arg)
+        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
+            used.add(node.name)
+    for node in tree.body:
+        if isinstance(node, ast.Assign):
+            for target in node.targets:
+                if isinstance(target, ast.Name) and target.id == "__all__":
+                    if isinstance(node.value, (ast.List, ast.Tuple)):
+                        for element in node.value.elts:
+                            if isinstance(element, ast.Constant) and isinstance(element.value, str):
+                                used.add(element.value)
+    return used
+
+
+def scan_ast(text: str, path: Path, th: Thresholds) -> tuple[list[Issue], dict]:
+    issues: list[Issue] = []
+    metrics: dict = {
+        "functions": 0,
+        "classes": 0,
+        "imports": 0,
+        "max_complexity": 0,
+        "max_function_lines": 0,
+        "max_nesting": 0,
+    }
+    try:
+        tree = ast.parse(text, filename=str(path))
+    except SyntaxError as exc:
+        line = exc.lineno or 0
+        issues.append(
+            Issue(str(path), line, "PY005", "error",
+                  f"语法错误: {exc.msg}")
+        )
+        return issues, metrics
+
+    if ast.get_docstring(tree) is None:
+        issues.append(
+            Issue(str(path), 1, "PY006", "info", "模块缺少 docstring")
+        )
+
+    metrics["classes"] = sum(1 for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
+    metrics["imports"] = len(imported_names(tree))
+    metrics["max_nesting"] = nesting_of(tree)
+
+    functions = collect_functions(tree.body)
+    metrics["functions"] = len(functions)
+    seen_names: dict[str, int] = {}
+    for qualified, node in functions:
+        line = getattr(node, "lineno", 1)
+        end = getattr(node, "end_lineno", line)
+        length = max(1, end - line + 1)
+        complexity = complexity_of(node)
+        nesting = nesting_of(node)
+        metrics["max_function_lines"] = max(metrics["max_function_lines"], length)
+        metrics["max_complexity"] = max(metrics["max_complexity"], complexity)
+
+        if length > th.max_function_lines:
+            issues.append(
+                Issue(str(path), line, "PY007", "warning",
+                      f"函数 {qualified} 有 {length} 行，超过 {th.max_function_lines}")
+            )
+        if complexity > th.max_complexity:
+            issues.append(
+                Issue(str(path), line, "PY008", "warning",
+                      f"函数 {qualified} 圈复杂度 {complexity} 超过 {th.max_complexity}")
+            )
+        if nesting > th.max_nesting:
+            issues.append(
+                Issue(str(path), line, "PY009", "warning",
+                      f"函数 {qualified} 嵌套深度 {nesting} 超过 {th.max_nesting}")
+            )
+        if len(node.args.posonlyargs) + len(node.args.args) > th.max_params:
+            issues.append(
+                Issue(str(path), line, "PY016", "warning",
+                      f"函数 {qualified} 参数 "
+                      f"{len(node.args.posonlyargs) + len(node.args.args)} 个，"
+                      f"超过 {th.max_params}")
+            )
+        if qualified in seen_names:
+            issues.append(
+                Issue(str(path), line, "PY014", "warning",
+                      f"函数 {qualified} 与第 {seen_names[qualified]} 行重名")
+            )
+        else:
+            seen_names[qualified] = line
+        issues.extend(check_mutable_defaults(path, node))
+        issues.extend(check_exception_handling(path, node))
+
+    issues.extend(check_star_imports(path, tree))
+    issues.extend(check_unused_imports(path, tree))
+    if metrics["max_nesting"] > th.max_nesting:
+        issues.append(
+            Issue(str(path), 1, "PY018", "info",
+                  f"模块级最大嵌套 {metrics['max_nesting']}")
+        )
+    return issues, metrics
+
+
+def check_mutable_defaults(path: Path, node: ast.AST) -> list[Issue]:
+    issues: list[Issue] = []
+    for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d]:
+        if isinstance(default, (ast.List, ast.Dict, ast.Set)):
+            issues.append(
+                Issue(str(path), default.lineno, "PY012", "warning", "可变默认参数")
+            )
+    return issues
+
+
+def check_exception_handling(path: Path, node: ast.AST) -> list[Issue]:
+    issues: list[Issue] = []
+    for child in iter_own_nodes(node):
+        if not isinstance(child, ast.ExceptHandler):
+            continue
+        if child.type is None:
+            issues.append(
+                Issue(str(path), child.lineno, "PY010", "warning", "裸 except")
+            )
+        if len(child.body) == 1 and isinstance(child.body[0], ast.Pass):
+            issues.append(
+                Issue(str(path), child.lineno, "PY011", "warning", "异常被静默吞掉")
+            )
+    return issues
+
+
+def check_star_imports(path: Path, tree: ast.Module) -> list[Issue]:
+    issues: list[Issue] = []
+    for node in tree.body:
+        if isinstance(node, ast.ImportFrom):
+            for alias in node.names:
+                if alias.name == "*":
+                    issues.append(
+                        Issue(str(path), node.lineno, "PY013", "warning", "星号导入")
+                    )
+    return issues
+
+
+def check_unused_imports(path: Path, tree: ast.Module) -> list[Issue]:
+    issues: list[Issue] = []
+    imports = imported_names(tree)
+    used = used_identifiers(tree)
+    for name, line in sorted(imports.items(), key=lambda item: (item[1], item[0])):
+        if name == "*":
+            continue
+        if name not in used:
+            issues.append(
+                Issue(str(path), line, "PY015", "info", f"导入 {name} 未被使用")
+            )
+    return issues
+
+
+def scan_file(path: Path, th: Thresholds) -> FileReport:
+    text = read_source(path)
+    line_count = len(text.splitlines())
+    issues = scan_lines(text, path, th)
+    ast_issues, metrics = scan_ast(text, path, th)
+    issues.extend(ast_issues)
+    if line_count > th.max_file_lines:
+        issues.append(
+            Issue(str(path), 1, "PY017", "info",
+                  f"文件 {line_count} 行，超过 {th.max_file_lines}")
+        )
+    metrics["lines"] = line_count
+    issues.sort(key=lambda i: (i.line, i.code, i.message))
+    return FileReport(path=path, lines=line_count, issues=issues, metrics=metrics)
+
+
+def scan(paths: Sequence[str], excludes: Sequence[str], th: Thresholds) -> ScanResult:
+    root = Path(paths[0]).resolve() if paths else Path.cwd()
+    reports = [scan_file(p, th) for p in iter_python_files(paths, excludes)]
+    return ScanResult(root=root, files=reports, thresholds=th)
+
+
+def render_text(result: ScanResult, top: int) -> str:
+    th = result.thresholds
+    lines = [
+        "代码健康扫描",
+        f"根路径: {result.root}",
+        f"文件数: {len(result.files)}  行数: {result.total_lines}",
+        (
+            f"阈值: 行<={th.max_line_length} 函数<={th.max_function_lines} "
+            f"复杂度<={th.max_complexity} 嵌套<={th.max_nesting} "
+            f"参数<={th.max_params}"
+        ),
+        "",
+    ]
+    for report in result.files:
+        if not report.issues:
+            continue
+        lines.append(f"{report.path}  分数={report.score} 等级={report.grade}")
+        lines.extend(issue.render() for issue in report.issues)
+        lines.append("")
+    lines.append(
+        "严重度: "
+        + " ".join(f"{s}={result.count(s)}" for s in SEVERITIES)
+    )
+    lines.append("最差文件:")
+    for report in result.worst(top):
+        lines.append(
+            f"  {report.score:3d} {report.grade} {report.path} "
+            f"(error={report.count('error')} warning={report.count('warning')} "
+            f"info={report.count('info')})"
+        )
+    lines.append(f"总分: {result.score}/100 ({result.grade})")
+    return "\n".join(lines)
+
+
+def render_json(result: ScanResult, failures: Sequence[str] = ()) -> str:
+    payload = {
+        "root": str(result.root),
+        "files": [f.as_dict() for f in result.files],
+        "summary": {
+            "files": len(result.files),
+            "lines": result.total_lines,
+            "score": result.score,
+            "grade": result.grade,
+            "counts": {s: result.count(s) for s in SEVERITIES},
+        },
+        "ok": not failures,
+        "failures": list(failures),
+    }
+    return json.dumps(payload, ensure_ascii=False, indent=2)
+
+
+def build_parser() -> argparse.ArgumentParser:
+    parser = argparse.ArgumentParser(
+        description="Python 代码健康扫描（纯静态、无依赖、不联网）。"
+    )
+    parser.add_argument("paths", nargs="*", default=["."], help="文件或目录，默认 .")
+    parser.add_argument("--exclude", action="append", default=None, metavar="GLOB",
+                        help="额外排除的目录/路径 glob，可重复")
+    parser.add_argument("--max-line-length", type=int, default=120)
+    parser.add_argument("--max-function-lines", type=int, default=60)
+    parser.add_argument("--max-complexity", type=int, default=10)
+    parser.add_argument("--max-nesting", type=int, default=4)
+    parser.add_argument("--max-params", type=int, default=6)
+    parser.add_argument("--max-file-lines", type=int, default=1200)
+    parser.add_argument("--format", choices=("text", "json"), default="text")
+    parser.add_argument("--top", type=int, default=5, help="展示最差文件数")
+    parser.add_argument("--fail-on", choices=("none", "error", "warning"),
+                        default="error", help="失败阈值，默认 error")
+    parser.add_argument("--min-score", type=int, default=0, help="总分下限，0 表示不校验")
+    return parser
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    args = build_parser().parse_args(argv)
+    thresholds = Thresholds(
+        max_line_length=args.max_line_length,
+        max_function_lines=args.max_function_lines,
+        max_complexity=args.max_complexity,
+        max_nesting=args.max_nesting,
+        max_params=args.max_params,
+        max_file_lines=args.max_file_lines,
+    )
+    excludes = list(DEFAULT_EXCLUDES) + list(args.exclude or [])
+    paths = args.paths or ["."]
+    missing = [p for p in paths if not Path(p).exists()]
+    if missing:
+        print(f"usage error: 路径不存在: {', '.join(missing)}", file=sys.stderr)
+        return 2
+
+    result = scan(paths, excludes, thresholds)
+    if not result.files:
+        print("没有找到可扫描的 .py 文件", file=sys.stderr)
+        return 3
+
+    if args.format == "json":
+        failures = result.gate_failures(args.fail_on, args.min_score)
+        print(render_json(result, failures))
+        if failures:
+            print(f"FAIL 健康闸门未通过: {', '.join(failures)}", file=sys.stderr)
+            return 1
+        return 0
+
+    print(render_text(result, max(1, args.top)))
+    failures = result.gate_failures(args.fail_on, args.min_score)
+    if failures:
+        print(f"FAIL 健康闸门未通过: {', '.join(failures)}")
+        return 1
+    print("PASS 健康闸门通过")
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/hk3_connect.py
+++ b/hk3_connect.py
@@ -1,6 +1,379 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement hk3_connect.py."""
+"""HK3 连接工具：默认只做参数校验与命令预览，不建立任何连接。
+
+安全约定：
+- 不加 --live 时严格 dry-run：不解析 DNS、不建 socket、不启动 ssh；
+- 即使加了 --live，非回环地址仍需显式 --allow-remote，避免误触生产；
+- 真正的 ssh 执行还要再加 --execute-ssh；默认仅做 TCP 可达性探测；
+- 密钥路径、主机名在输出中按需脱敏，不进日志正文。
+
+用法：
+    python hk3_connect.py --host 127.0.0.1
+    python hk3_connect.py --config hk3.json --json
+    python hk3_connect.py --self-check
+    python hk3_connect.py --host 10.0.0.5 --live --allow-remote
+
+退出码：0 成功；1 连接/校验失败；2 用法或配置错误。
+"""
+from __future__ import annotations
+
+import argparse
+import ipaddress
+import json
+import os
+import re
+import socket
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+from dataclasses import asdict, dataclass
+from pathlib import Path
+from typing import Sequence
+
+DEFAULT_PORT = 3010
+DEFAULT_USER = "sampleuser"
+DEFAULT_TIMEOUT = 5.0
+HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]{0,252})$")
+USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
+CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
+_UNSET = object()
+
+
+class ConfigError(ValueError):
+    """参数或配置文件不合法。"""
+
+
+@dataclass(frozen=True)
+class Target:
+    host: str
+    port: int = DEFAULT_PORT
+    user: str = DEFAULT_USER
+    key_path: str | None = None
+    timeout: float = DEFAULT_TIMEOUT
+    remote_command: str | None = None
+
+    def endpoint(self) -> str:
+        return f"{self.user}@{self.host}:{self.port}"
+
+
+@dataclass
+class Check:
+    name: str
+    ok: bool
+    detail: str = ""
+
+    def render(self) -> str:
+        tag = "PASS" if self.ok else "FAIL"
+        suffix = f": {self.detail}" if self.detail else ""
+        return f"  [{tag}] {self.name}{suffix}"
+
+
+def validate_host(host: str) -> str:
+    value = (host or "").strip()
+    if not value:
+        raise ConfigError("host 不能为空")
+    if CONTROL_RE.search(value) or " " in value:
+        raise ConfigError("host 含空白或控制字符")
+    if value.startswith("-"):
+        raise ConfigError("host 不能以 - 开头")
+    parsed_ip = None
+    try:
+        parsed_ip = ipaddress.ip_address(value)
+    except ValueError:
+        parsed_ip = None
+    if parsed_ip is not None:
+        return value
+    if not HOST_RE.match(value):
+        raise ConfigError(f"host 非法: {value!r}")
+    return value.rstrip(".").lower()
+
+
+def validate_port(port: int | str) -> int:
+    try:
+        value = int(port)
+    except (TypeError, ValueError) as exc:
+        raise ConfigError(f"port 非法: {port!r}") from exc
+    if not 1 <= value <= 65535:
+        raise ConfigError(f"port 越界: {value}")
+    return value
+
+
+def validate_user(user: str) -> str:
+    value = (user or "").strip()
+    if not USER_RE.match(value):
+        raise ConfigError(f"user 非法: {user!r}")
+    return value
+
+
+def validate_timeout(timeout: float | str) -> float:
+    try:
+        value = float(timeout)
+    except (TypeError, ValueError) as exc:
+        raise ConfigError(f"timeout 非法: {timeout!r}") from exc
+    if not 0.1 <= value <= 120:
+        raise ConfigError(f"timeout 越界: {value}")
+    return value
+
+
+def validate_remote_command(command: str | None) -> str | None:
+    if command is None:
+        return None
+    value = command.strip()
+    if not value:
+        raise ConfigError("remote_command 不能为空白")
+    if "\n" in value or "\r" in value or "\x00" in value:
+        raise ConfigError("remote_command 不能包含换行或 NUL")
+    return value
+
+
+def load_config(path: Path) -> dict:
+    try:
+        raw = json.loads(path.read_text(encoding="utf-8-sig"))
+    except FileNotFoundError as exc:
+        raise ConfigError(f"配置文件不存在: {path}") from exc
+    except json.JSONDecodeError as exc:
+        raise ConfigError(f"配置文件不是合法 JSON: {exc}") from exc
+    if not isinstance(raw, dict):
+        raise ConfigError("配置文件顶层必须是对象")
+    allowed = {"host", "port", "user", "key_path", "timeout", "remote_command"}
+    unknown = set(raw) - allowed
+    if unknown:
+        raise ConfigError(f"未知配置项: {', '.join(sorted(unknown))}")
+    return raw
+
+
+def build_target(
+    host: str,
+    port: int | str = DEFAULT_PORT,
+    user: str = DEFAULT_USER,
+    key_path: str | None = None,
+    timeout: float | str = DEFAULT_TIMEOUT,
+    remote_command: str | None = None,
+) -> Target:
+    key = (key_path or "").strip() or None
+    if key is not None:
+        key = str(Path(key).expanduser())
+        if CONTROL_RE.search(key) or "\n" in key:
+            raise ConfigError("key_path 含控制字符")
+    return Target(
+        host=validate_host(host),
+        port=validate_port(port),
+        user=validate_user(user),
+        key_path=key,
+        timeout=validate_timeout(timeout),
+        remote_command=validate_remote_command(remote_command),
+    )
+
+
+def is_loopback(host: str) -> bool:
+    if host in ("localhost",):
+        return True
+    try:
+        return ipaddress.ip_address(host).is_loopback
+    except ValueError:
+        return False
+
+
+def redact_key(path: str | None) -> str | None:
+    if not path:
+        return None
+    name = Path(path).name
+    if len(name) <= 4:
+        return "***"
+    return name[:2] + "***" + name[-2:]
+
+
+def build_ssh_command(target: Target) -> list[str]:
+    command = [
+        "ssh",
+        "-p", str(target.port),
+        "-o", "BatchMode=yes",
+        "-o", f"ConnectTimeout={int(target.timeout)}",
+        "-o", "StrictHostKeyChecking=yes",
+    ]
+    if target.key_path:
+        command.extend(["-i", target.key_path])
+    command.append(f"{target.user}@{target.host}")
+    if target.remote_command:
+        command.append(target.remote_command)
+    return command
+
+
+def plan(target: Target) -> dict:
+    warnings: list[str] = []
+    if not is_loopback(target.host):
+        warnings.append("目标不是回环地址；--live 仍需 --allow-remote")
+    if not target.key_path:
+        warnings.append("未指定密钥，将依赖 ssh agent 或默认密钥")
+    return {
+        "mode": "dry-run",
+        "network": False,
+        "target": asdict(target),
+        "ssh_command": build_ssh_command(target),
+        "key_display": redact_key(target.key_path),
+        "warnings": warnings,
+    }
+
+
+def probe_tcp(target: Target) -> tuple[bool, str]:
+    """仅在 --live 下调用；做一次带超时的 TCP 可达性探测。"""
+    try:
+        with socket.create_connection((target.host, target.port), timeout=target.timeout):
+            return True, f"TCP {target.host}:{target.port} 可达"
+    except OSError as exc:
+        return False, f"{type(exc).__name__}: {exc}"
+
+
+def execute_ssh(target: Target) -> tuple[int, str]:
+    """仅在 --live --execute-ssh 下调用；使用参数列表，不经 shell。"""
+    command = build_ssh_command(target)
+    try:
+        completed = subprocess.run(
+            command,
+            capture_output=True,
+            text=True,
+            timeout=target.timeout + 10,
+            shell=False,
+        )
+    except (OSError, subprocess.SubprocessError) as exc:
+        return 1, f"{type(exc).__name__}: {exc}"
+    output = (completed.stdout or "") + (completed.stderr or "")
+    return completed.returncode, output.strip()[:2000]
+
+
+def run_self_checks() -> list[Check]:
+    checks: list[Check] = []
+
+    def expect_ok(name: str, func, *args) -> None:
+        try:
+            func(*args)
+            checks.append(Check(name, True, "接受"))
+        except ConfigError as exc:
+            checks.append(Check(name, False, f"误拒: {exc}"))
+
+    def expect_reject(name: str, func, *args) -> None:
+        try:
+            func(*args)
+            checks.append(Check(name, False, "误收"))
+        except ConfigError:
+            checks.append(Check(name, True, "拒绝"))
+
+    expect_ok("validate_host 接受 127.0.0.1", validate_host, "127.0.0.1")
+    expect_ok("validate_host 接受 hk3.internal", validate_host, "hk3.internal")
+    expect_reject("validate_host 拒绝空格", validate_host, "bad host")
+    expect_reject("validate_host 拒绝 -oProxy", validate_host, "-oProxy=evil")
+    expect_ok("validate_port 接受 3010", validate_port, 3010)
+    expect_reject("validate_port 拒绝 0", validate_port, 0)
+    expect_reject("validate_port 拒绝 70000", validate_port, 70000)
+    expect_ok("validate_user 接受 sampleuser", validate_user, "sampleuser")
+    expect_reject("validate_user 拒绝大写", validate_user, "sampleuser")
+    expect_reject("validate_remote_command 拒绝换行", validate_remote_command, "a\nb")
+    expect_ok("is_loopback 识别 127.0.0.1", is_loopback, "127.0.0.1")
+    checks.append(
+        Check("is_loopback 对域名返回 False", not is_loopback("hk3.internal"), "非回环")
+    )
+    target = build_target("127.0.0.1", 3010, "sampleuser")
+    command = build_ssh_command(target)
+    checks.append(Check("ssh 命令使用参数列表", command[0] == "ssh", " ".join(command[:3])))
+    checks.append(Check("dry-run 不联网", plan(target)["network"] is False, "network=False"))
+    return checks
+
+
+def build_parser() -> argparse.ArgumentParser:
+    parser = argparse.ArgumentParser(
+        description="HK3 连接工具（默认 dry-run，不联网）。"
+    )
+    parser.add_argument("--host", default=_UNSET,
+                        help="目标主机，默认取 HK3_HOST 或 127.0.0.1")
+    parser.add_argument("--port", default=_UNSET,
+                        help=f"端口，默认取 HK3_PORT 或 {DEFAULT_PORT}")
+    parser.add_argument("--user", default=_UNSET,
+                        help=f"用户，默认取 HK3_USER 或 {DEFAULT_USER}")
+    parser.add_argument("--key", default=_UNSET, help="私钥路径，默认取 HK3_KEY")
+    parser.add_argument("--timeout", default=_UNSET,
+                        help=f"超时秒数，默认 {DEFAULT_TIMEOUT}")
+    parser.add_argument("--remote-command", default=_UNSET)
+    parser.add_argument("--config", type=Path, default=None, help="JSON 配置文件")
+    parser.add_argument("--live", action="store_true", help="启用 TCP 探测（默认关闭）")
+    parser.add_argument("--allow-remote", action="store_true",
+                        help="允许对非回环地址执行 --live")
+    parser.add_argument("--execute-ssh", action="store_true",
+                        help="配合 --live 真正执行 ssh（默认不执行）")
+    parser.add_argument("--json", action="store_true")
+    parser.add_argument("--self-check", action="store_true", help="离线自检后退出")
+    return parser
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    args = build_parser().parse_args(argv)
+
+    if args.self_check:
+        checks = run_self_checks()
+        for check in checks:
+            print(check.render())
+        failed = [c for c in checks if not c.ok]
+        print(f"{'PASS' if not failed else 'FAIL'} self-check: {len(checks) - len(failed)}/{len(checks)}")
+        return 0 if not failed else 1
+
+    values: dict = {
+        "host": os.environ.get("HK3_HOST", "127.0.0.1"),
+        "port": os.environ.get("HK3_PORT", DEFAULT_PORT),
+        "user": os.environ.get("HK3_USER", DEFAULT_USER),
+        "key_path": os.environ.get("HK3_KEY"),
+        "timeout": DEFAULT_TIMEOUT,
+        "remote_command": None,
+    }
+    explicit = {
+        "host": args.host,
+        "port": args.port,
+        "user": args.user,
+        "key_path": args.key,
+        "timeout": args.timeout,
+        "remote_command": args.remote_command,
+    }
+    try:
+        if args.config:
+            values.update(load_config(args.config))
+        values.update({k: v for k, v in explicit.items() if v is not _UNSET})
+        target = build_target(**values)
+    except ConfigError as exc:
+        print(f"usage error: {exc}", file=sys.stderr)
+        return 2
+
+    report = plan(target)
+    if not args.live:
+        if args.json:
+            print(json.dumps(report, ensure_ascii=False, indent=2))
+        else:
+            print("HK3 连接计划（DRY-RUN，未建立任何连接）")
+            print(f"目标: {target.endpoint()}")
+            print(f"密钥: {report['key_display'] or '未指定'}")
+            print(f"命令: {' '.join(build_ssh_command(target))}")
+            for warning in report["warnings"]:
+                print(f"  [WARN] {warning}")
+            print("PASS dry-run 完成")
+        return 0
+
+    if not is_loopback(target.host) and not args.allow_remote:
+        print("refused: 非回环目标需要 --allow-remote 才可 --live", file=sys.stderr)
+        return 2
+
+    ok, detail = probe_tcp(target)
+    report.update({"mode": "live", "network": True, "reachable": ok, "probe": detail})
+    exit_code = 0 if ok else 1
+    if ok and args.execute_ssh:
+        code, output = execute_ssh(target)
+        report.update({"ssh_rc": code, "ssh_output": output})
+        exit_code = 0 if code == 0 else 1
+
+    if args.json:
+        print(json.dumps(report, ensure_ascii=False, indent=2))
+    else:
+        print(f"{'PASS' if ok else 'FAIL'} {detail}")
+        if "ssh_rc" in report:
+            print(f"{'PASS' if report['ssh_rc'] == 0 else 'FAIL'} ssh rc={report['ssh_rc']}")
+    return exit_code
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/offline-whitelist-gate.py
+++ b/offline-whitelist-gate.py
@@ -1,6 +1,439 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement offline-whitelist-gate.py."""
+"""离线白名单闸门：fail-closed 地判定主机/命令/路径是否已授权。
+
+白名单是一个 JSON 文件（version=1）。每条 entry 的 id 由 kind+pattern
+派生，闸门会校验 id 与派生值一致，防止手改文件绕过审计。
+
+匹配语义：
+- host：大小写不敏感；`*.example.com` 只匹配子域（不含裸域）；
+  `*` 匹配任意主机（高危，闸门会单独提示）；
+- command：先折叠空白，再做 fnmatch 通配匹配；
+- path：统一为 POSIX 形式后匹配；以 `/**` 结尾表示整棵子树。
+
+任何配置问题（文件缺失、JSON 损坏、schema 非法、id 不匹配、条目过期后
+无兜底匹配）都按拒绝处理，不会默认放行。
+
+用法：
+    python offline-whitelist-gate.py --whitelist wl.json --kind host \
+        --check api.example.com
+    python offline-whitelist-gate.py --whitelist wl.json \
+        --check host:api.example.com --check "command:git status"
+    python offline-whitelist-gate.py --whitelist wl.json --list
+
+退出码：0 全部授权；1 存在拒绝；2 配置/用法错误。
+"""
+from __future__ import annotations
+
+import argparse
+import datetime as dt
+import fnmatch
+import hashlib
+import json
+import posixpath
+import re
 import sys
-print("TODO")
-sys.exit(2)
+from dataclasses import dataclass, field
+from pathlib import Path
+from typing import Sequence
+
+SCHEMA_VERSION = 1
+VALID_KINDS = ("host", "command", "path")
+ID_RE = re.compile(r"^wl-[0-9a-f]{12}$")
+CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
+TOP_KEYS = {"version", "updated_at", "entries"}
+ENTRY_KEYS = {
+    "id", "kind", "pattern", "reason", "added_by", "added_at", "expires_at",
+}
+HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9._-]{0,252})$")
+
+
+class ConfigError(ValueError):
+    """白名单配置不合法；调用方必须按拒绝处理。"""
+
+
+@dataclass(frozen=True)
+class Entry:
+    id: str
+    kind: str
+    pattern: str
+    reason: str = ""
+    added_by: str = ""
+    added_at: str = ""
+    expires_at: str | None = None
+
+    def is_expired(self, today: dt.date) -> bool:
+        if not self.expires_at:
+            return False
+        return parse_date(self.expires_at) < today
+
+    def as_dict(self) -> dict:
+        return {
+            "id": self.id,
+            "kind": self.kind,
+            "pattern": self.pattern,
+            "reason": self.reason,
+            "added_by": self.added_by,
+            "added_at": self.added_at,
+            "expires_at": self.expires_at,
+        }
+
+
+@dataclass
+class Decision:
+    kind: str
+    value: str
+    allowed: bool
+    reason: str
+    entry: Entry | None = None
+
+    def render(self) -> str:
+        tag = "ALLOW" if self.allowed else "DENY "
+        matched = f" <- {self.entry.id} ({self.entry.pattern})" if self.entry else ""
+        return f"  [{tag}] {self.kind} {self.value}{matched} -- {self.reason}"
+
+    def as_dict(self) -> dict:
+        return {
+            "kind": self.kind,
+            "value": self.value,
+            "allowed": self.allowed,
+            "reason": self.reason,
+            "entry_id": self.entry.id if self.entry else None,
+            "pattern": self.entry.pattern if self.entry else None,
+        }
+
+
+@dataclass
+class Whitelist:
+    path: Path
+    entries: list[Entry] = field(default_factory=list)
+    updated_at: str = ""
+
+    def as_dict(self) -> dict:
+        return {
+            "version": SCHEMA_VERSION,
+            "updated_at": self.updated_at,
+            "entries": [e.as_dict() for e in self.entries],
+        }
+
+
+def parse_date(raw: str) -> dt.date:
+    try:
+        return dt.date.fromisoformat(raw)
+    except ValueError as exc:
+        raise ConfigError(f"日期非法: {raw!r}") from exc
+
+
+def normalize_host(value: str) -> str:
+    text = (value or "").strip().lower().rstrip(".")
+    if not text:
+        raise ConfigError("host 为空")
+    if CONTROL_RE.search(text) or "/" in text or " " in text:
+        raise ConfigError(f"host 非法: {value!r}")
+    return text
+
+
+def normalize_path(value: str) -> str:
+    text = (value or "").strip().replace("\\", "/")
+    if not text:
+        raise ConfigError("path 为空")
+    if CONTROL_RE.search(text):
+        raise ConfigError("path 含控制字符")
+    normalized = posixpath.normpath(text)
+    if (
+        normalized in (".", "..")
+        or normalized.startswith("../")
+        or normalized.startswith("/../")
+    ):
+        raise ConfigError(f"path 不能逃逸: {value!r}")
+    return normalized
+
+
+def normalize_command(value: str) -> str:
+    text = " ".join((value or "").split())
+    if not text:
+        raise ConfigError("command 为空")
+    if "\x00" in text:
+        raise ConfigError("command 含 NUL")
+    return text
+
+
+NORMALIZERS = {
+    "host": normalize_host,
+    "command": normalize_command,
+    "path": normalize_path,
+}
+
+
+def entry_id(kind: str, pattern: str) -> str:
+    digest = hashlib.sha256(f"{kind}\n{pattern}".encode("utf-8")).hexdigest()
+    return f"wl-{digest[:12]}"
+
+
+def make_entry(
+    kind: str,
+    pattern: str,
+    reason: str = "",
+    added_by: str = "",
+    expires_at: str | None = None,
+    added_at: str | None = None,
+) -> Entry:
+    if kind not in VALID_KINDS:
+        raise ConfigError(f"kind 非法: {kind!r}")
+    normalized = NORMALIZERS[kind](pattern)
+    validate_pattern(kind, normalized)
+    if expires_at:
+        parse_date(expires_at)
+    stamp = added_at or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
+    return Entry(
+        id=entry_id(kind, normalized),
+        kind=kind,
+        pattern=normalized,
+        reason=(reason or "").strip(),
+        added_by=(added_by or "").strip(),
+        added_at=stamp,
+        expires_at=expires_at or None,
+    )
+
+
+def validate_pattern(kind: str, pattern: str) -> None:
+    if CONTROL_RE.search(pattern):
+        raise ConfigError("pattern 含控制字符")
+    if kind == "host":
+        if pattern == "*":
+            return
+        if pattern.startswith("*."):
+            suffix = pattern[2:]
+            if "*" in suffix or "?" in suffix:
+                raise ConfigError("host 只允许前导 *.")
+            if not HOST_RE.match(suffix):
+                raise ConfigError(f"host pattern 非法: {pattern!r}")
+            return
+        if "*" in pattern or "?" in pattern:
+            raise ConfigError("host 只允许前导 *.")
+        if not HOST_RE.match(pattern):
+            raise ConfigError(f"host pattern 非法: {pattern!r}")
+    elif kind == "path":
+        if pattern.startswith("~") or ".." in Path(pattern).parts:
+            raise ConfigError(f"path pattern 非法: {pattern!r}")
+    elif kind == "command":
+        if pattern.startswith("|") or pattern.startswith("&"):
+            raise ConfigError("command pattern 不能以管道/后台符开头")
+
+
+def match_host(pattern: str, host: str) -> bool:
+    if pattern == "*":
+        return True
+    if pattern.startswith("*."):
+        suffix = pattern[1:]
+        return host.endswith(suffix) and host != suffix.lstrip(".")
+    return host == pattern
+
+
+def match_path(pattern: str, path: str) -> bool:
+    if pattern.endswith("/**"):
+        prefix = pattern[:-3]
+        return path == prefix or path.startswith(prefix + "/")
+    return fnmatch.fnmatchcase(path, pattern)
+
+
+def match_command(pattern: str, command: str) -> bool:
+    return fnmatch.fnmatchcase(command, pattern)
+
+
+MATCHERS = {
+    "host": match_host,
+    "command": match_command,
+    "path": match_path,
+}
+
+
+def entry_from_dict(raw: object, index: int) -> Entry:
+    if not isinstance(raw, dict):
+        raise ConfigError(f"entries[{index}] 必须是对象")
+    unknown = set(raw) - ENTRY_KEYS
+    missing = {"id", "kind", "pattern"} - set(raw)
+    if unknown:
+        raise ConfigError(f"entries[{index}] 未知字段: {', '.join(sorted(unknown))}")
+    if missing:
+        raise ConfigError(f"entries[{index}] 缺少字段: {', '.join(sorted(missing))}")
+    kind = raw["kind"]
+    if kind not in VALID_KINDS:
+        raise ConfigError(f"entries[{index}] kind 非法: {kind!r}")
+    pattern = NORMALIZERS[kind](raw["pattern"])
+    validate_pattern(kind, pattern)
+    expected = entry_id(kind, pattern)
+    if raw["id"] != expected:
+        raise ConfigError(
+            f"entries[{index}] id 与派生值不符（期望 {expected}），文件可能被手改"
+        )
+    expires_at = raw.get("expires_at")
+    if expires_at is not None:
+        parse_date(str(expires_at))
+    return Entry(
+        id=str(raw["id"]),
+        kind=kind,
+        pattern=pattern,
+        reason=str(raw.get("reason") or ""),
+        added_by=str(raw.get("added_by") or ""),
+        added_at=str(raw.get("added_at") or ""),
+        expires_at=str(expires_at) if expires_at else None,
+    )
+
+
+def load_whitelist(path: Path) -> Whitelist:
+    if not path.is_file():
+        raise ConfigError(f"白名单不存在: {path}")
+    try:
+        raw = json.loads(path.read_text(encoding="utf-8-sig"))
+    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
+        raise ConfigError(f"读取白名单失败: {exc}") from exc
+    if not isinstance(raw, dict):
+        raise ConfigError("白名单顶层必须是对象")
+    unknown = set(raw) - TOP_KEYS
+    if unknown:
+        raise ConfigError(f"未知顶层字段: {', '.join(sorted(unknown))}")
+    if raw.get("version") != SCHEMA_VERSION:
+        raise ConfigError(f"version 必须为 {SCHEMA_VERSION}")
+    entries_raw = raw.get("entries")
+    if not isinstance(entries_raw, list):
+        raise ConfigError("entries 必须是数组")
+    if len(entries_raw) > 10000:
+        raise ConfigError("entries 数量超过 10000")
+    entries = [entry_from_dict(item, i) for i, item in enumerate(entries_raw)]
+    seen: set[str] = set()
+    for entry in entries:
+        if entry.id in seen:
+            raise ConfigError(f"重复的 id: {entry.id}")
+        seen.add(entry.id)
+    return Whitelist(
+        path=path, entries=entries, updated_at=str(raw.get("updated_at") or "")
+    )
+
+
+def parse_check(raw: str, default_kind: str) -> tuple[str, str]:
+    for kind in VALID_KINDS:
+        prefix = f"{kind}:"
+        if raw.startswith(prefix):
+            return kind, raw[len(prefix):]
+    return default_kind, raw
+
+
+def evaluate(whitelist: Whitelist, kind: str, value: str,
+             today: dt.date) -> Decision:
+    if kind not in VALID_KINDS:
+        return Decision(kind=kind, value=value, allowed=False, reason="kind 非法")
+    try:
+        normalized = NORMALIZERS[kind](value)
+    except ConfigError as exc:
+        return Decision(kind=kind, value=value, allowed=False, reason=str(exc))
+
+    expired_hit: Entry | None = None
+    for entry in whitelist.entries:
+        if entry.kind != kind:
+            continue
+        if not MATCHERS[kind](entry.pattern, normalized):
+            continue
+        if entry.is_expired(today):
+            expired_hit = expired_hit or entry
+            continue
+        return Decision(
+            kind=kind, value=normalized, allowed=True,
+            reason="命中白名单", entry=entry,
+        )
+    if expired_hit is not None:
+        return Decision(
+            kind=kind, value=normalized, allowed=False,
+            reason="仅命中已过期条目", entry=expired_hit,
+        )
+    return Decision(
+        kind=kind, value=normalized, allowed=False, reason="无匹配条目",
+    )
+
+
+def render_list(whitelist: Whitelist, today: dt.date) -> str:
+    lines = [
+        f"whitelist: {whitelist.path}",
+        f"updated_at: {whitelist.updated_at or '-'}",
+        f"entries: {len(whitelist.entries)}",
+    ]
+    for entry in sorted(whitelist.entries, key=lambda e: (e.kind, e.pattern)):
+        state = "EXPIRED" if entry.is_expired(today) else "ACTIVE"
+        lines.append(
+            f"  [{state}] {entry.id} {entry.kind} {entry.pattern} "
+            f"expires={entry.expires_at or '-'} reason={entry.reason or '-'}"
+        )
+    return "\n".join(lines)
+
+
+def build_parser() -> argparse.ArgumentParser:
+    parser = argparse.ArgumentParser(
+        description="离线白名单闸门（fail-closed，只读本地 JSON，不联网）。"
+    )
+    parser.add_argument("--whitelist", type=Path, required=True, metavar="JSON")
+    parser.add_argument("--kind", choices=VALID_KINDS, default="host")
+    parser.add_argument("--check", action="append", default=[], metavar="VALUE",
+                        help="待判定值，可写成 kind:value，可重复")
+    parser.add_argument("--now", default=None, metavar="YYYY-MM-DD",
+                        help="覆盖当前日期，便于可复现验收")
+    parser.add_argument("--list", action="store_true", help="打印白名单条目")
+    parser.add_argument("--json", action="store_true", help="JSON 输出")
+    return parser
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    args = build_parser().parse_args(argv)
+    today = parse_date(args.now) if args.now else dt.date.today()
+
+    try:
+        whitelist = load_whitelist(args.whitelist)
+    except ConfigError as exc:
+        if args.json:
+            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
+        else:
+            print(f"FAIL 配置错误: {exc}", file=sys.stderr)
+        return 2
+
+    if not args.check:
+        if args.json:
+            payload = {
+                "whitelist": str(whitelist.path),
+                "updated_at": whitelist.updated_at,
+                "entries": [
+                    dict(entry.as_dict(), expired=entry.is_expired(today))
+                    for entry in sorted(whitelist.entries,
+                                        key=lambda e: (e.kind, e.pattern))
+                ],
+                "ok": True,
+            }
+            print(json.dumps(payload, ensure_ascii=False, indent=2))
+        else:
+            print(render_list(whitelist, today))
+            print(f"PASS 只读列举 {len(whitelist.entries)} 条")
+        return 0
+
+    decisions: list[Decision] = []
+    for raw in args.check:
+        kind, value = parse_check(raw, args.kind)
+        decisions.append(evaluate(whitelist, kind, value, today))
+
+    denied = [d for d in decisions if not d.allowed]
+    if args.json:
+        payload = {
+            "whitelist": str(whitelist.path),
+            "entries": len(whitelist.entries),
+            "decisions": [d.as_dict() for d in decisions],
+            "ok": not denied,
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        print(f"whitelist: {whitelist.path} (entries={len(whitelist.entries)})")
+        for decision in decisions:
+            print(decision.render())
+        status = "PASS" if not denied else "FAIL"
+        print(f"{status} {len(decisions) - len(denied)}/{len(decisions)} 已授权")
+    return 0 if not denied else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/offline_whitelist_add.py
+++ b/offline_whitelist_add.py
@@ -1,6 +1,382 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement offline_whitelist_add.py."""
+"""离线白名单维护工具：add / remove / list / validate。
+
+schema 与匹配语义直接复用同目录的 offline-whitelist-gate.py，避免闸门
+与维护工具对同一条目的理解发生漂移。写盘采用「临时文件 + fsync +
+os.replace」的原子替换，默认先备份，并向 JSONL 审计日志追加一条记录。
+
+用法：
+    python offline_whitelist_add.py add --whitelist wl.json --create \
+        --kind host --pattern api.example.com --reason "只读 API"
+    python offline_whitelist_add.py add --whitelist wl.json \
+        --kind command --pattern "git status" --reason "巡检" --dry-run
+    python offline_whitelist_add.py list --whitelist wl.json
+    python offline_whitelist_add.py remove --whitelist wl.json --id wl-abc
+
+退出码：0 成功（含幂等 no-op）；1 未找到目标条目；2 配置/用法/IO 错误。
+"""
+from __future__ import annotations
+
+import argparse
+import contextlib
+import datetime as dt
+import importlib.util
+import json
+import os
+import shutil
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from typing import Sequence
+
+GATE_FILENAME = "offline-whitelist-gate.py"
+
+
+def load_gate():
+    """按文件路径加载闸门模块，复用它导出的 schema 与匹配规则。"""
+    gate_path = Path(__file__).resolve().with_name(GATE_FILENAME)
+    if not gate_path.is_file():
+        raise SystemExit(f"缺少同目录依赖: {GATE_FILENAME}")
+    spec = importlib.util.spec_from_file_location("offline_whitelist_gate", gate_path)
+    if spec is None or spec.loader is None:
+        raise SystemExit(f"无法加载 {GATE_FILENAME}")
+    module = importlib.util.module_from_spec(spec)
+    sys.modules[spec.name] = module
+    try:
+        spec.loader.exec_module(module)
+    except BaseException:
+        sys.modules.pop(spec.name, None)
+        raise
+    return module
+
+
+gate = load_gate()
+
+
+def now_stamp() -> str:
+    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
+
+
+def audit_path_for(whitelist: Path) -> Path:
+    return Path(str(whitelist) + ".audit.jsonl")
+
+
+def sorted_entries(entries: list) -> list:
+    return sorted(entries, key=lambda e: (e.kind, e.pattern))
+
+
+def build_payload(entries: list, updated_at: str | None = None) -> dict:
+    return {
+        "version": gate.SCHEMA_VERSION,
+        "updated_at": updated_at or now_stamp(),
+        "entries": [e.as_dict() for e in sorted_entries(entries)],
+    }
+
+
+def load_or_init(path: Path, create: bool) -> list:
+    if path.exists():
+        return list(gate.load_whitelist(path).entries)
+    if not create:
+        raise gate.ConfigError(
+            f"白名单不存在: {path}（新建请加 --create）"
+        )
+    return []
+
+
+def atomic_write(path: Path, text: str) -> None:
+    path.parent.mkdir(parents=True, exist_ok=True)
+    fd, temp_name = tempfile.mkstemp(
+        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
+    )
+    try:
+        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
+            handle.write(text)
+            handle.flush()
+            os.fsync(handle.fileno())
+        os.replace(temp_name, path)
+    except BaseException:
+        with contextlib.suppress(OSError):
+            os.unlink(temp_name)
+        raise
+
+
+def backup_file(path: Path) -> Path | None:
+    if not path.is_file():
+        return None
+    target = Path(str(path) + ".bak")
+    shutil.copy2(path, target)
+    return target
+
+
+def append_audit(path: Path, record: dict) -> None:
+    path.parent.mkdir(parents=True, exist_ok=True)
+    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
+    with path.open("a", encoding="utf-8", newline="\n") as handle:
+        handle.write(line)
+        handle.flush()
+        os.fsync(handle.fileno())
+
+
+def persist(args, entries: list, record: dict) -> dict:
+    payload = build_payload(entries)
+    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
+    result = {
+        "whitelist": str(args.whitelist),
+        "entries": len(payload["entries"]),
+        "updated_at": payload["updated_at"],
+        "dry_run": bool(args.dry_run),
+        "backup": None,
+        "audit": None,
+        "payload": payload,
+    }
+    if args.dry_run:
+        return result
+    backup = None if args.no_backup else backup_file(args.whitelist)
+    atomic_write(args.whitelist, text)
+    audit = None
+    if not args.no_audit:
+        audit = audit_path_for(args.whitelist)
+        append_audit(audit, dict(record, ts=payload["updated_at"],
+                                 whitelist=str(args.whitelist)))
+    result["backup"] = str(backup) if backup else None
+    result["audit"] = str(audit) if audit else None
+    return result
+
+
+def emit(args, result: dict, message: str) -> None:
+    if args.json:
+        printable = dict(result)
+        printable.pop("payload", None)
+        print(json.dumps(printable, ensure_ascii=False, indent=2))
+        return
+    print(message)
+    if result["backup"]:
+        print(f"backup: {result['backup']}")
+    if result["audit"]:
+        print(f"audit: {result['audit']}")
+
+
+def cmd_add(args) -> int:
+    if not args.reason.strip():
+        raise gate.ConfigError("--reason 不能为空（审计需要）")
+    entry = gate.make_entry(
+        kind=args.kind,
+        pattern=args.pattern,
+        reason=args.reason,
+        added_by=args.by,
+        expires_at=args.expires,
+    )
+    if entry.pattern == "*" and not args.allow_wildcard:
+        raise gate.ConfigError("拒绝通配符 * 条目；确需请加 --allow-wildcard")
+    if entry.pattern.startswith("*.") and not args.allow_wildcard:
+        raise gate.ConfigError("拒绝通配域条目；确需请加 --allow-wildcard")
+
+    entries = load_or_init(args.whitelist, args.create)
+    existing = next(
+        (e for e in entries if e.kind == entry.kind and e.pattern == entry.pattern),
+        None,
+    )
+    if existing is not None:
+        if not args.force:
+            result = {
+                "whitelist": str(args.whitelist),
+                "entries": len(entries),
+                "dry_run": bool(args.dry_run),
+                "changed": False,
+                "entry": existing.as_dict(),
+                "backup": None,
+                "audit": None,
+            }
+            emit(args, result,
+                 f"PASS 条目已存在且未变更: {existing.id} {existing.kind} {existing.pattern}")
+            return 0
+        replacement = gate.Entry(
+            id=existing.id,
+            kind=existing.kind,
+            pattern=existing.pattern,
+            reason=entry.reason,
+            added_by=entry.added_by or existing.added_by,
+            added_at=existing.added_at or entry.added_at,
+            expires_at=entry.expires_at,
+        )
+        entries = [replacement if e.id == existing.id else e for e in entries]
+        action = "update"
+        changed_entry = replacement
+    else:
+        entries = entries + [entry]
+        action = "add"
+        changed_entry = entry
+
+    record = {
+        "action": action,
+        "id": changed_entry.id,
+        "kind": changed_entry.kind,
+        "pattern": changed_entry.pattern,
+        "reason": changed_entry.reason,
+        "by": args.by,
+    }
+    result = persist(args, entries, record)
+    result.update({"changed": True, "entry": changed_entry.as_dict()})
+    if changed_entry.expires_at and gate.parse_date(changed_entry.expires_at) < dt.date.today():
+        result["warning"] = "该条目已过期，闸门不会放行"
+    verb = "DRY-RUN 将写入" if args.dry_run else "PASS 已写入"
+    emit(args, result,
+         f"{verb}: {action} {changed_entry.id} {changed_entry.kind} "
+         f"{changed_entry.pattern}（entries={len(entries)}）")
+    return 0
+
+
+def cmd_remove(args) -> int:
+    entries = gate.load_whitelist(args.whitelist).entries
+    if args.id:
+        target = next((e for e in entries if e.id == args.id), None)
+    elif args.pattern:
+        normalized = gate.NORMALIZERS[args.kind](args.pattern)
+        target = next(
+            (e for e in entries if e.kind == args.kind and e.pattern == normalized),
+            None,
+        )
+    else:
+        raise gate.ConfigError("remove 需要 --id 或 --pattern")
+    if target is None:
+        print("FAIL 未找到目标条目", file=sys.stderr)
+        return 1
+
+    remaining = [e for e in entries if e.id != target.id]
+    record = {
+        "action": "remove",
+        "id": target.id,
+        "kind": target.kind,
+        "pattern": target.pattern,
+        "reason": target.reason,
+        "by": args.by,
+    }
+    result = persist(args, remaining, record)
+    result.update({"changed": True, "removed": target.as_dict()})
+    verb = "DRY-RUN 将删除" if args.dry_run else "PASS 已删除"
+    emit(args, result,
+         f"{verb}: {target.id} {target.kind} {target.pattern}（entries={len(remaining)}）")
+    return 0
+
+
+def cmd_list(args) -> int:
+    whitelist = gate.load_whitelist(args.whitelist)
+    today = gate.parse_date(args.now) if args.now else dt.date.today()
+    entries = [
+        e for e in whitelist.entries
+        if (args.kind is None or e.kind == args.kind)
+        and (args.include_expired or not e.is_expired(today))
+    ]
+    entries = sorted_entries(entries)
+    if args.json:
+        print(json.dumps(
+            {
+                "whitelist": str(whitelist.path),
+                "entries": [e.as_dict() for e in entries],
+                "count": len(entries),
+            },
+            ensure_ascii=False, indent=2,
+        ))
+        return 0
+    print(f"whitelist: {whitelist.path} (entries={len(entries)})")
+    for entry in entries:
+        print(
+            f"  {entry.id} {entry.kind} {entry.pattern} "
+            f"expires={entry.expires_at or '-'} reason={entry.reason or '-'}"
+        )
+    return 0
+
+
+def cmd_validate(args) -> int:
+    try:
+        whitelist = gate.load_whitelist(args.whitelist)
+    except gate.ConfigError as exc:
+        print(f"FAIL {exc}", file=sys.stderr)
+        return 2
+    today = gate.parse_date(args.now) if args.now else dt.date.today()
+    expired = [e for e in whitelist.entries if e.is_expired(today)]
+    kinds: dict[str, int] = {}
+    for entry in whitelist.entries:
+        kinds[entry.kind] = kinds.get(entry.kind, 0) + 1
+    if args.json:
+        print(json.dumps(
+            {
+                "ok": True,
+                "whitelist": str(whitelist.path),
+                "entries": len(whitelist.entries),
+                "expired": len(expired),
+                "kinds": kinds,
+            },
+            ensure_ascii=False, indent=2,
+        ))
+    else:
+        detail = " ".join(f"{k}={v}" for k, v in sorted(kinds.items())) or "-"
+        print(f"PASS schema 合法: {len(whitelist.entries)} 条（{detail}），过期 {len(expired)} 条")
+    return 0
+
+
+def add_common(parser: argparse.ArgumentParser) -> None:
+    parser.add_argument("--whitelist", type=Path, required=True, metavar="JSON")
+    parser.add_argument("--json", action="store_true")
+    parser.add_argument("--dry-run", action="store_true", help="只演练，不写盘")
+    parser.add_argument("--no-backup", action="store_true", help="跳过 .bak 备份")
+    parser.add_argument("--no-audit", action="store_true", help="跳过审计日志")
+    parser.add_argument("--by", default=os.environ.get("USERNAME") or os.environ.get("USER") or "unknown")
+
+
+def build_parser() -> argparse.ArgumentParser:
+    parser = argparse.ArgumentParser(
+        description="离线白名单维护工具（add/remove/list/validate，不联网）。"
+    )
+    sub = parser.add_subparsers(dest="command", required=True)
+
+    add = sub.add_parser("add", help="新增或更新条目")
+    add_common(add)
+    add.add_argument("--kind", choices=gate.VALID_KINDS, required=True)
+    add.add_argument("--pattern", required=True)
+    add.add_argument("--reason", required=True)
+    add.add_argument("--expires", default=None, metavar="YYYY-MM-DD")
+    add.add_argument("--create", action="store_true", help="文件不存在时新建")
+    add.add_argument("--force", action="store_true", help="已存在时更新 reason/expires")
+    add.add_argument("--allow-wildcard", action="store_true",
+                     help="允许 * 或 *.example.com 通配条目")
+    add.set_defaults(func=cmd_add)
+
+    remove = sub.add_parser("remove", help="按 id 或 kind+pattern 删除")
+    add_common(remove)
+    remove.add_argument("--id", default=None)
+    remove.add_argument("--kind", choices=gate.VALID_KINDS, default="host")
+    remove.add_argument("--pattern", default=None)
+    remove.set_defaults(func=cmd_remove)
+
+    listing = sub.add_parser("list", help="列出条目")
+    listing.add_argument("--whitelist", type=Path, required=True, metavar="JSON")
+    listing.add_argument("--kind", choices=gate.VALID_KINDS, default=None)
+    listing.add_argument("--include-expired", action="store_true")
+    listing.add_argument("--now", default=None, metavar="YYYY-MM-DD")
+    listing.add_argument("--json", action="store_true")
+    listing.set_defaults(func=cmd_list)
+
+    validate = sub.add_parser("validate", help="校验 schema 与 id")
+    validate.add_argument("--whitelist", type=Path, required=True, metavar="JSON")
+    validate.add_argument("--now", default=None, metavar="YYYY-MM-DD")
+    validate.add_argument("--json", action="store_true")
+    validate.set_defaults(func=cmd_validate)
+    return parser
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    args = build_parser().parse_args(argv)
+    try:
+        return args.func(args)
+    except gate.ConfigError as exc:
+        print(f"FAIL 配置错误: {exc}", file=sys.stderr)
+        return 2
+    except OSError as exc:
+        print(f"FAIL IO 错误: {exc}", file=sys.stderr)
+        return 2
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

