# P1-C 全量盲评包 · Q3 / candidate_B（自包含）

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

## Q3 / candidate_B

### diff.patch

````diff
--- a/_verify_3010/run_probe.py
+++ b/_verify_3010/run_probe.py
@@ -1,6 +1,374 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement _verify_3010/run_probe.py."""
+"""真实编译探针（默认零文件写入版，_verify_3010/run_probe.py）。
+
+目的
+----
+``code-health-scan.py`` 的自测用的是手写 javap 文本，容易"自证"。本探针
+用六组内嵌字节码覆盖扫描器的已知边界，把预期固化成断言：
+
+    direct      循环内直接写                 预期 HIT
+    lambda      forEach + lambda             预期 MISS（循环在 JDK 内）
+    methodref   forEach + this::saveOne      预期 MISS（invokedynamic）
+    anonymous   匿名类 run 内循环直接写        预期 HIT
+    three       循环内 3 跳 -> write          预期 HIT
+    nine        循环内 9 跳 > max_depth=8     预期 MISS
+
+若本机提供 JDK，可用 ``--real --source Probe.java`` 走真实 ``javac`` 编译
+（.class 只落在系统临时目录，结束即清理），再用 ``javap`` 导出并复用同一
+扫描器判定。默认模式完全不读写业务文件、不联网。
+
+用法
+----
+    python run_probe.py
+    python run_probe.py --json
+    python run_probe.py --scan ../code-health-scan.py
+    python run_probe.py --real --source Probe.java \
+        --javac C:/jdk/bin/javac.exe --javap C:/jdk/bin/javap.exe \
+        --classes "Probe,Probe$1"
+
+退出码：0 全部符合预期；1 有偏差；2 环境/扫描器不可用。
+"""
+from __future__ import annotations
+
+import argparse
+import importlib.util
+import json
+import os
+import shutil
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from types import ModuleType
+from typing import Sequence
+
+HERE = Path(__file__).resolve().parent
+DEFAULT_SCAN = HERE.parent / "code-health-scan.py"
+
+EXPECT: dict[str, bool] = {
+    "direct": True,
+    "lambda": False,
+    "methodref": False,
+    "anonymous": True,
+    "three": True,
+    "nine": False,
+}
+
+
+def _case_direct() -> str:
+    return """
+public class Direct {
+  public void run(java.util.List<java.lang.String> xs);
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: aload_1
+       4: invokeinterface #1,  1            // InterfaceMethod java/util/List.size:()I
+       9: if_icmpge     38
+      12: aconst_null
+      13: aconst_null
+      14: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+      17: iinc          1, 1
+      20: goto          2
+      23: return
+}
+"""
+
+
+def _case_lambda() -> str:
+    return """
+public class Lambda {
+  public void run(java.util.List<java.lang.String> xs, java.util.function.Consumer<java.lang.String> c);
+    Code:
+       0: aload_1
+       1: aload_2
+       2: invokeinterface #1,  2            // InterfaceMethod java/util/List.forEach:(Ljava/util/function/Consumer;)V
+       7: return
+  private static void lambda$run$0(java.lang.String s);
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+"""
+
+
+def _case_methodref() -> str:
+    return """
+public class MethodRef {
+  public void run(java.util.List<java.lang.String> xs);
+    Code:
+       0: aload_1
+       1: invokedynamic #1,  0              // InvokeDynamic #0:accept:()Ljava/util/function/Consumer;
+       6: invokeinterface #2,  1            // InterfaceMethod java/util/List.forEach:(Ljava/util/function/Consumer;)V
+      11: return
+  private void saveOne(java.lang.String s);
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #3                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+"""
+
+
+def _case_anonymous() -> str:
+    return """
+public class Probe$1 {
+  public void run();
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: bipush        4
+       5: if_icmpge     24
+       8: aconst_null
+       9: aconst_null
+      10: invokestatic  #1                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+      13: iinc          1, 1
+      16: goto          2
+      19: return
+}
+"""
+
+
+def _case_three() -> str:
+    return """
+public class Three {
+  public void tick();
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: bipush        6
+       5: if_icmpge     18
+       8: aload_0
+       9: invokevirtual #1                  // Method stepA:()V
+      12: iinc          1, 1
+      15: goto          2
+      18: return
+  public void stepA();
+    Code:
+       0: aload_0
+       1: invokevirtual #1                  // Method stepB:()V
+       4: return
+  public void stepB();
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+"""
+
+
+def _case_nine() -> str:
+    parts = ["""
+public class Nine {
+  public void run();
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: bipush        6
+       5: if_icmpge     18
+       8: aload_0
+       9: invokevirtual #1                  // Method m1:()V
+      12: iinc          1, 1
+      15: goto          2
+      18: return
+"""]
+    for index in range(1, 9):
+        parts.append(
+            f"""  public void m{index}();
+    Code:
+       0: aload_0
+       1: invokevirtual #1                  // Method m{index + 1}:()V
+       4: return
+"""
+        )
+    parts.append(
+        """  public void m9();
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+"""
+    )
+    return "".join(parts)
+
+
+CASES = {
+    "direct": _case_direct,
+    "lambda": _case_lambda,
+    "methodref": _case_methodref,
+    "anonymous": _case_anonymous,
+    "three": _case_three,
+    "nine": _case_nine,
+}
+
+
+def load_scanner(path: Path) -> ModuleType:
+    """按文件路径加载扫描器；失败抛 ImportError。"""
+    if not path.is_file():
+        raise ImportError(f"扫描器不存在: {path}")
+    spec = importlib.util.spec_from_file_location("chs_probe", str(path))
+    if spec is None or spec.loader is None:
+        raise ImportError(f"无法为 {path} 建立模块规格")
+    module = importlib.util.module_from_spec(spec)
+    # dataclasses 在求值注解时会按 cls.__module__ 回查 sys.modules，必须登记。
+    sys.modules[spec.name] = module
+    spec.loader.exec_module(module)
+    for attr in ("parse_javap", "scan_entries"):
+        if not hasattr(module, attr):
+            raise ImportError(f"扫描器缺少 {attr}（接口变更？）")
+    return module
+
+
+def evaluate(scanner: ModuleType, text: str, max_depth: int = 8) -> set[str]:
+    """返回命中方法名集合。"""
+    hits = scanner.scan_entries(scanner.parse_javap(text), max_depth)
+    names: set[str] = set()
+    for hit in hits:
+        method = getattr(hit, "method", "")
+        if "(" in method:
+            method = method.split("(", 1)[0].strip().split()[-1]
+        names.add(method)
+    return names
+
+
+def run_memory_probe(scanner: ModuleType, max_depth: int) -> tuple[int, list[dict[str, object]]]:
+    results: list[dict[str, object]] = []
+    failed = 0
+    print("扫描器判定（内嵌字节码）：")
+    for name, builder in CASES.items():
+        hits = evaluate(scanner, builder(), max_depth)
+        # 内嵌用例以"该场景是否命中"为断言；真实编译模式才按方法名核对。
+        got = bool(hits)
+        want = EXPECT[name]
+        ok = got == want
+        if not ok:
+            failed += 1
+        results.append(
+            {"case": name, "expected_hit": want, "got_hit": got, "ok": ok,
+             "hits": sorted(hits)}
+        )
+        print(
+            f"  [{'PASS' if ok else 'FAIL'}] {name:<10} "
+            f"预期HIT={str(want):<5} 实际HIT={str(got):<5} hits={sorted(hits)}"
+        )
+    return failed, results
+
+
+def run_real_probe(
+    scanner: ModuleType,
+    source: Path,
+    javac: str,
+    javap: str,
+    classes: Sequence[str],
+    max_depth: int,
+) -> tuple[int, list[dict[str, object]]]:
+    """真实编译：class 只写系统临时目录，结束自动清理。"""
+    if not source.is_file():
+        raise FileNotFoundError(f"Java 源文件不存在: {source}")
+    for tool in (javac, javap):
+        if not (shutil.which(tool) or Path(tool).is_file()):
+            raise FileNotFoundError(f"找不到工具: {tool}")
+
+    with tempfile.TemporaryDirectory(prefix="owl-probe-") as tmp:
+        out_dir = Path(tmp) / "out"
+        out_dir.mkdir()
+        compile_proc = subprocess.run(
+            [javac, "-d", str(out_dir), str(source)],
+            capture_output=True, text=True, encoding="utf-8", errors="replace",
+        )
+        if compile_proc.returncode != 0:
+            raise RuntimeError(
+                f"javac rc={compile_proc.returncode}: "
+                f"{compile_proc.stderr.strip()[:800]}"
+            )
+        dump = subprocess.run(
+            [javap, "-p", "-c", "-cp", str(out_dir), *classes],
+            capture_output=True, text=True, encoding="utf-8", errors="replace",
+        )
+        if dump.returncode != 0:
+            raise RuntimeError(
+                f"javap rc={dump.returncode}: {dump.stderr.strip()[:800]}"
+            )
+        text = dump.stdout
+        hits = evaluate(scanner, text, max_depth)
+        failed = 0
+        results: list[dict[str, object]] = []
+        print(f"javap bytes={len(text)} 类数={text.count('Compiled from')}")
+        print("扫描器判定（真实编译产物）：")
+        for name, want in EXPECT.items():
+            got = name in hits
+            ok = got == want
+            if not ok:
+                failed += 1
+            results.append(
+                {"case": name, "expected_hit": want, "got_hit": got, "ok": ok}
+            )
+            print(
+                f"  [{'PASS' if ok else 'FAIL'}] {name:<10} "
+                f"预期HIT={str(want):<5} 实际HIT={str(got):<5}"
+            )
+        return failed, results
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(description="code-health-scan 真实编译探针")
+    parser.add_argument("--scan", default=str(DEFAULT_SCAN), help="扫描器路径")
+    parser.add_argument("--max-depth", type=int, default=8, help="调用闭包深度")
+    parser.add_argument("--json", action="store_true", help="JSON 输出")
+    parser.add_argument("--real", action="store_true", help="走真实 javac/javap")
+    parser.add_argument("--source", help="Probe.java 路径（--real 时必需）")
+    parser.add_argument("--javac", default="javac", help="javac 可执行文件")
+    parser.add_argument("--javap", default="javap", help="javap 可执行文件")
+    parser.add_argument(
+        "--classes",
+        default="Probe,Probe$1",
+        help="javap 要导出的类名，逗号分隔",
+    )
+    args = parser.parse_args(argv)
+
+    try:
+        scanner = load_scanner(Path(args.scan))
+    except (ImportError, OSError) as exc:
+        print(f"ERROR: 扫描器不可用: {exc}", file=sys.stderr)
+        return 2
+
+    try:
+        if args.real:
+            if not args.source:
+                print("ERROR: --real 需要 --source", file=sys.stderr)
+                return 2
+            classes = [c.strip() for c in args.classes.split(",") if c.strip()]
+            failed, results = run_real_probe(
+                scanner, Path(args.source), args.javac, args.javap,
+                classes, max(0, args.max_depth),
+            )
+        else:
+            failed, results = run_memory_probe(scanner, max(0, args.max_depth))
+    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
+        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
+        return 2
+
+    total = len(results)
+    print(f"\n{total - failed}/{total} 与预期一致")
+    if args.json:
+        print(json.dumps(
+            {"scanner": str(Path(args.scan)), "total": total,
+             "failed": failed, "results": results},
+            ensure_ascii=False, indent=2,
+        ))
+    return 0 if failed == 0 else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/check-mirror-gateway.py
+++ b/check-mirror-gateway.py
@@ -1,6 +1,297 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement check-mirror-gateway.py."""
+"""B-382 镜像网关静态闸门（check-mirror-gateway.py）。
+
+背景
+----
+TaleTownResWorld 的镜像代答网关一旦在真插件注册之前抢注了 PAPI 标识，
+镜像自检就会把查询弹回镜像自身，形成无限递归（StackOverflowError），
+撞上外部插件的分段锁后主线程停泊，服务器呈现"在线但登录全卡"的假死。
+
+B-382 的修复由两个字节码级标记固定下来：
+
+* ``PLUGIN_OF``  —— 只有本体插件在场时才做映射，绝不冒名顶替；
+* ``IN_MIRROR``  —— 镜像重入护栏，反射/代答路径上禁止再次进入。
+
+本闸门的静态判据只做一件事：读取 resworld jar 中的
+``com/tonghuazhen/resworld/mirror/MirrorExpansion.class``，确认这两个
+标记同时存在。缺任意一个都视为未修复旧件，在部署前直接拒绝。
+
+用法
+----
+    python check-mirror-gateway.py <jar> [<jar> ...]
+    python check-mirror-gateway.py --selftest
+    python check-mirror-gateway.py --json <jar>
+
+退出码
+------
+    0  全部通过
+    1  至少一个 jar 判为 FAIL（部署前拒绝）
+    2  参数错误、文件不可读或 jar 结构损坏
+
+说明：本沙箱版只实现静态判据；生产版的 ``--live`` 需要 SSH 与在役日志，
+按本任务约束不联网，因此这里显式拒绝该参数。
+"""
+from __future__ import annotations
+
+import argparse
+import io
+import json
 import sys
-print("TODO")
-sys.exit(2)
+import zipfile
+from dataclasses import dataclass, field
+from pathlib import Path
+from typing import Sequence
+
+# 目标类在 jar 内的固定路径（zip 条目名始终使用正斜杠）。
+TARGET_CLASS = "com/tonghuazhen/resworld/mirror/MirrorExpansion.class"
+# B-382 修复必须同时出现的两个标记。
+REQUIRED_MARKERS: tuple[bytes, ...] = (b"PLUGIN_OF", b"IN_MIRROR")
+
+
+@dataclass
+class CheckResult:
+    """单个 jar 的检查结果。"""
+
+    path: Path
+    status: str  # PASS / FAIL / ERROR
+    detail: str
+    found: list[str] = field(default_factory=list)
+    missing: list[str] = field(default_factory=list)
+
+    @property
+    def ok(self) -> bool:
+        return self.status == "PASS"
+
+    def as_dict(self) -> dict[str, object]:
+        return {
+            "path": str(self.path),
+            "status": self.status,
+            "detail": self.detail,
+            "found": list(self.found),
+            "missing": list(self.missing),
+        }
+
+
+def _marker_text(marker: bytes) -> str:
+    """把字节标记转成可打印文本；非 UTF-8 时用 repr 兜底。"""
+    try:
+        return marker.decode("utf-8")
+    except UnicodeDecodeError:
+        return repr(marker)
+
+
+def _judge_bytes(
+    label: str, data: bytes, markers: Sequence[bytes]
+) -> CheckResult:
+    """对已读出的目标 class 字节做标记判据。"""
+    if not data:
+        return CheckResult(Path(label), "FAIL", "目标 class 内容为空（损坏件？）")
+    found = [_marker_text(m) for m in markers if m in data]
+    missing = [_marker_text(m) for m in markers if m not in data]
+    if missing:
+        return CheckResult(
+            Path(label),
+            "FAIL",
+            f"缺少 B-382 修复标记 {missing} ⇒ 未修复旧件，"
+            "部署到装有本体插件的实例会引发抢注递归假死；请换用含修复的构建",
+            found=found,
+            missing=missing,
+        )
+    return CheckResult(
+        Path(label),
+        "PASS",
+        f"含 B-382 修复标记 {found}",
+        found=found,
+    )
+
+
+def inspect_jar(
+    path: str | Path,
+    target: str = TARGET_CLASS,
+    markers: Sequence[bytes] = REQUIRED_MARKERS,
+) -> CheckResult:
+    """检查单个 jar。
+
+    只读取目标 class 的字节内容，不解压到磁盘、不执行、不加载类。
+    读取失败归为 ERROR；jar 合法但判据不满足归为 FAIL。
+    """
+    jar_path = Path(path)
+    if not jar_path.is_file():
+        return CheckResult(jar_path, "ERROR", f"文件不存在: {jar_path}")
+
+    try:
+        with zipfile.ZipFile(jar_path) as archive:
+            names = set(archive.namelist())
+            if target not in names:
+                return CheckResult(
+                    jar_path,
+                    "FAIL",
+                    f"jar 内无 {target}（不是 resworld 系件？）",
+                )
+            info = archive.getinfo(target)
+            if info.is_dir():
+                return CheckResult(
+                    jar_path, "FAIL", f"{target} 是目录条目，不是可加载 class"
+                )
+            data = archive.read(target)
+    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
+        return CheckResult(
+            jar_path,
+            "ERROR",
+            f"不是合法 jar 或读取失败: {type(exc).__name__}: {exc}",
+        )
+
+    result = _judge_bytes(str(jar_path), data, markers)
+    result.path = jar_path
+    return result
+
+
+def _build_jar(entries: dict[str, bytes]) -> bytes:
+    """在内存中生成最小 zip，避免自测落盘。"""
+    buffer = io.BytesIO()
+    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
+        for name, payload in entries.items():
+            archive.writestr(name, payload)
+    return buffer.getvalue()
+
+
+def _inspect_bytes(payload: bytes, label: str) -> CheckResult:
+    """对内存中的 zip 内容执行与 inspect_jar 相同的判据。"""
+    try:
+        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
+            if TARGET_CLASS not in archive.namelist():
+                return CheckResult(Path(label), "FAIL", f"jar 内无 {TARGET_CLASS}")
+            data = archive.read(TARGET_CLASS)
+    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
+        return CheckResult(Path(label), "ERROR", f"坏 zip: {exc}")
+    return _judge_bytes(label, data, REQUIRED_MARKERS)
+
+
+def selftest() -> int:
+    """用内存样本验证判据：修复件必过、旧件必拦、缺类必拦、空类必拦。"""
+    samples = {
+        "修复件": _build_jar({TARGET_CLASS: b"\xca\xfePLUGIN_OF...IN_MIRROR..."}),
+        "未修复件": _build_jar({TARGET_CLASS: b"\xca\xfePLUGIN_OF...only"}),
+        "缺目标 class": _build_jar({"x/Other.class": b"\xca\xfeOther"}),
+        "空 class": _build_jar({TARGET_CLASS: b""}),
+    }
+    expectations = {
+        "修复件": "PASS",
+        "未修复件": "FAIL",
+        "缺目标 class": "FAIL",
+        "空 class": "FAIL",
+    }
+    failed = 0
+    for label, payload in samples.items():
+        result = _inspect_bytes(payload, label)
+        expected = expectations[label]
+        ok = result.status == expected
+        print(f"  [{'PASS' if ok else 'FAIL'}] {label}: {result.status} == {expected}")
+        if not ok:
+            failed += 1
+            print(f"          detail={result.detail}")
+
+    corrupt = inspect_jar(Path("__selftest_missing__.jar"))
+    ok = corrupt.status == "ERROR"
+    print(f"  [{'PASS' if ok else 'FAIL'}] 不存在路径: {corrupt.status} == ERROR")
+    if not ok:
+        failed += 1
+
+    total = len(samples) + 1
+    print(f"\nSELFTEST {'PASS' if failed == 0 else 'FAIL'}（{total - failed}/{total}）")
+    return 0 if failed == 0 else 1
+
+
+def _render_result(result: CheckResult) -> None:
+    tag = result.path.name or str(result.path)
+    if result.status == "PASS":
+        print(f"[{tag}] PASS: {result.detail}")
+    elif result.status == "FAIL":
+        print(f"[{tag}] FAIL: {result.detail}")
+    else:
+        print(f"[{tag}] ERROR: {result.detail}", file=sys.stderr)
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(
+        description="B-382 镜像网关静态 jar 闸门",
+        add_help=True,
+    )
+    parser.add_argument("jars", nargs="*", help="一个或多个 resworld jar 路径")
+    parser.add_argument(
+        "--target",
+        default=TARGET_CLASS,
+        help=f"目标 class 条目名（默认 {TARGET_CLASS}）",
+    )
+    parser.add_argument(
+        "--marker",
+        action="append",
+        default=[],
+        metavar="TEXT",
+        help="追加一个必须存在的标记（可重复；默认 PLUGIN_OF 与 IN_MIRROR）",
+    )
+    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
+    parser.add_argument("--selftest", action="store_true", help="运行内建自测")
+    parser.add_argument(
+        "--live",
+        action="store_true",
+        help="生产版运行态检查；本沙箱不联网，显式拒绝",
+    )
+    args = parser.parse_args(argv)
+
+    if args.live:
+        print(
+            "ERROR: --live 需要 SSH 与在役日志；本环境禁止联网/生产访问，"
+            "只支持静态 jar 判据。",
+            file=sys.stderr,
+        )
+        return 2
+
+    if args.selftest:
+        return selftest()
+
+    if not args.jars:
+        parser.print_usage(sys.stderr)
+        print("ERROR: 至少给出一个 jar 路径（或使用 --selftest）", file=sys.stderr)
+        return 2
+
+    markers: tuple[bytes, ...] = REQUIRED_MARKERS
+    if args.marker:
+        extra = tuple(m.encode("utf-8") for m in args.marker)
+        markers = tuple(dict.fromkeys(REQUIRED_MARKERS + extra))
+
+    results = [inspect_jar(jar, args.target, markers) for jar in args.jars]
+
+    if args.json:
+        payload = {
+            "target": args.target,
+            "markers": [_marker_text(m) for m in markers],
+            "results": [r.as_dict() for r in results],
+            "status": "PASS" if all(r.ok for r in results) else "FAIL",
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        for result in results:
+            _render_result(result)
+
+    has_fail = any(r.status == "FAIL" for r in results)
+    has_error = any(r.status == "ERROR" for r in results)
+
+    if not args.json:
+        if has_fail:
+            print("== 闸门 FAIL（部署前拒绝）==")
+        elif has_error:
+            print("== 闸门 ERROR（输入不可判定）==", file=sys.stderr)
+        else:
+            print("== 闸门 PASS ==")
+
+    if has_fail:
+        return 1
+    if has_error:
+        return 2
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/code-health-scan.py
+++ b/code-health-scan.py
@@ -1,6 +1,711 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement code-health-scan.py."""
+"""code-health-scan.py — Java 插件「循环内写操作」字节码静态扫描。
+
+为什么需要它
+------------
+Bukkit 主线程里的循环如果最终触发真实写操作（磁盘 / 数据库 / 世界方块），
+耗时会随数据量线性放大，表现为 TPS 周期性塌陷甚至主线程停泊。
+只看源码里的直接调用不够：首个真实案例 ``XferGuest.tick`` 跨了四层才到
+``Files.write``（tick → engine.live → Mailbox.write → Mailbox.atomicWrite
+→ Files.write），只匹配直接调用会把这一处完全漏掉。
+
+三层检测
+--------
+1. 从 jar 中列出目标包内的 class，调用 ``javap -p -c`` 导出字节码文本；
+2. 用后向跳转（goto / if_* 目标偏移小于当前偏移）划出循环区间；
+3. 循环区间内的 invoke 记为「循环内调用」，再做传递闭包（默认深度 8），
+   闭包终点若命中写 API，则判该外层方法命中。
+
+已知边界（不是 bug）
+--------------------
+* ``List.forEach`` + lambda / 方法引用：循环发生在 JDK 内部，字节码里只有
+  一次 invokeinterface，lambda 体是独立方法，本扫描器不会把它并回调用方；
+* 反射目标、jar 外接口的实现类、Bukkit 事件回调链无法静态追踪；
+* 只扫 ``--prefix`` 指定的包，默认扫描全部 class。
+
+用法
+----
+    python code-health-scan.py --selftest
+    python code-health-scan.py --jar X.jar --javap /path/to/javap [--prefix com/foo]
+    python code-health-scan.py --javap-file a.javap.txt [--javap-file b.javap.txt]
+    python code-health-scan.py ... --json
+
+退出码：0 无命中；1 有命中；2 自测失败（扫描器不可信）；3 输入错误。
+"""
+from __future__ import annotations
+
+import argparse
+import json
+import os
+import re
+import shutil
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import zipfile
+from collections import defaultdict
+from dataclasses import dataclass, field
+from pathlib import Path
+from typing import Iterable, Sequence
+
+# javap 的类声明行，例如：
+#   public final class com/foo/Bar {
+#   interface com/foo/Baz {
+CLASS_RE = re.compile(
+    r"^(?:(?:public|protected|private|final|abstract|static|sealed|non-sealed|"
+    r"strictfp)\s+)*(?:class|interface|enum|record)\s+([\w.$]+)"
+)
+# 方法签名行，例如：  public void run(java.util.List<java.lang.String>);
+# 只接受恰好两个空格缩进，避免把四空格缩进的指令 / 异常表误判为方法。
+METHOD_RE = re.compile(
+    r"^  (?:\S+\s+)*[\w$<>\[\].]+\s*\([^;]*\)"
+    r"(?:\s+throws\s+[\w.,\s]+)?;$"
+)
+# 指令行，例如：  17: invokeinterface #3, 1 // InterfaceMethod ...
+INSN_RE = re.compile(r"^\s+(\d+):\s+(\w+)(?:\s+(.*?))?(?:\s*//\s*(.*))?$")
+# 调用注释，例如：// Method java/nio/file/Files.write:(...)V
+CALL_RE = re.compile(r"(?:Method|InterfaceMethod)\s+(\S+)")
+
+JUMPS = {
+    "goto", "goto_w",
+    "ifeq", "ifne", "iflt", "ifge", "ifgt", "ifle",
+    "if_icmpeq", "if_icmpne", "if_icmplt", "if_icmpge", "if_icmpgt", "if_icmple",
+    "if_acmpeq", "if_acmpne", "ifnull", "ifnonnull",
+}
+
+# 方法名本身足以判定为写操作（用于循环内直接调用与闭包末端）。
+WRITE_NAMES = set("""
+save saveConfig saveAsync saveToString saveToFile saveToDisk write writeBytes
+writeUTF writeString writeObject flush executeUpdate executeLargeUpdate addBatch
+executeBatch commit dispatchCommand addItem deposit withdraw delete deleteIfExists
+move copy createDirectories createNewFile setType dropItemNaturally force
+sendAsync post
+""".split())
+
+# 磁盘类写 API 的 owner.method 特征（判为 DISK）。
+DISK_MARKERS = (
+    "Files.write", "Files.move", "Files.delete", "Files.copy",
+    "Files.createDirectories", "Files.newOutputStream",
+    "FileWriter.", "FileOutputStream.", "BufferedWriter.", "PrintWriter.",
+    "RandomAccessFile.", "FileChannel.force", "YamlConfiguration.save",
+    "PreparedStatement.addBatch", "PreparedStatement.executeUpdate",
+    "Statement.execute", "Connection.commit",
+)
+# 其他真实写操作（判为 OTHER：世界、背包、命令、网络等）。
+OTHER_MARKERS = (
+    "Bukkit.dispatchCommand", "Inventory.addItem", "World.dropItemNaturally",
+    "Block.setType", "DataOutputStream.write", "StructureModifier.write",
+)
+
+
+@dataclass
+class MethodEntry:
+    """javap 中一个类的一个方法（含静态初始化块）。"""
+
+    owner: str
+    signature: str
+    loop_calls: list[tuple[str, str]] = field(default_factory=list)
+    all_calls: list[tuple[str, str]] = field(default_factory=list)
+    loop_writes: list[str] = field(default_factory=list)
+
+
+@dataclass
+class Hit:
+    """命中的外层方法。"""
+
+    source: str
+    owner: str
+    method: str
+    disk: list[str] = field(default_factory=list)
+    other: list[str] = field(default_factory=list)
+
+    def as_dict(self) -> dict[str, object]:
+        return {
+            "source": self.source,
+            "class": self.owner,
+            "method": self.method,
+            "disk": list(self.disk),
+            "other": list(self.other),
+        }
+
+
+def short_class(owner: str) -> str:
+    """``com.foo.Bar`` -> ``Bar``；``Outer$Inner`` 原样保留。"""
+    return (owner or "").rsplit(".", 1)[-1]
+
+
+def method_name(signature: str) -> str:
+    """从完整签名里取方法名。"""
+    match = re.search(r"\b([\w$<>]+)\s*\(", signature)
+    return match.group(1) if match else signature
+
+
+def parse_call(comment: str, owner: str) -> tuple[str, str] | None:
+    """解析 javap 调用注释，返回 (owner, method)；同类调用补当前类名。"""
+    match = CALL_RE.search(comment)
+    if not match:
+        return None
+    ref = match.group(1).strip("\"'")
+    ref = ref.split(":", 1)[0]
+    if "." in ref:
+        cls_part, name = ref.rsplit(".", 1)
+        return cls_part.replace("/", "."), name
+    return owner, ref
+
+
+def _loop_intervals(
+    instructions: Sequence[tuple[int, str, str, str]]
+) -> list[tuple[int, int]]:
+    """后向跳转划出循环区间 [target, jump_offset]。"""
+    intervals: list[tuple[int, int]] = []
+    for offset, opcode, operand, _comment in instructions:
+        if opcode in JUMPS and operand.isdigit():
+            target = int(operand)
+            if target < offset:
+                intervals.append((target, offset))
+    return intervals
+
+
+def _in_loop(offset: int, intervals: Sequence[tuple[int, int]]) -> bool:
+    return any(low <= offset <= high for low, high in intervals)
+
+
+def parse_javap(text: str) -> list[MethodEntry]:
+    """把 javap ``-p -c`` 文本解析成方法条目列表。
+
+    处理了两个历史解析陷阱：
+    * 同类内部调用输出 ``// Method foo:(...)V``，没有类名前缀；
+    * 静态初始化块输出为 ``static {};``，与方法签名格式不同。
+    """
+    entries: list[MethodEntry] = []
+    owner: str | None = None
+    current: MethodEntry | None = None
+    instructions: list[tuple[int, str, str, str]] = []
+
+    def flush() -> None:
+        nonlocal current, instructions
+        if current is None or owner is None:
+            return
+        intervals = _loop_intervals(instructions)
+        calls: list[tuple[str, str]] = []
+        for offset, opcode, _operand, comment in instructions:
+            if not opcode.startswith("invoke"):
+                continue
+            parsed = parse_call(comment, owner)
+            if parsed is None:
+                continue
+            calls.append(parsed)
+            if _in_loop(offset, intervals):
+                call_owner, call_name = parsed
+                current.loop_calls.append((call_owner, call_name))
+                if call_name in WRITE_NAMES:
+                    current.loop_writes.append(
+                        f"{call_owner}.{call_name}"
+                    )
+        current.all_calls = calls
+        entries.append(current)
+        current = None
+        instructions = []
+
+    for raw_line in text.splitlines():
+        line = raw_line.rstrip("\r\n")
+        class_match = CLASS_RE.match(line)
+        if class_match:
+            flush()
+            owner = class_match.group(1)
+            continue
+        stripped = line.strip()
+        if stripped == "static {};":
+            flush()
+            current = MethodEntry(owner=owner or "", signature=owner + "#<clinit>"
+                                  if owner else "#<clinit>")
+            instructions = []
+            continue
+        if line.startswith("  ") and not line.startswith("    ") and METHOD_RE.match(line):
+            flush()
+            current = MethodEntry(owner=owner or "", signature=stripped)
+            instructions = []
+            continue
+        insn_match = INSN_RE.match(line)
+        if insn_match and current is not None:
+            instructions.append(
+                (
+                    int(insn_match.group(1)),
+                    insn_match.group(2),
+                    (insn_match.group(3) or "").strip(),
+                    (insn_match.group(4) or "").strip(),
+                )
+            )
+    flush()
+    return entries
+
+
+def is_disk(full_name: str) -> bool:
+    return any(marker in full_name for marker in DISK_MARKERS)
+
+
+def is_other(full_name: str) -> bool:
+    return any(marker in full_name for marker in OTHER_MARKERS)
+
+
+def classify(full_name: str) -> str:
+    if is_disk(full_name):
+        return "disk"
+    if is_other(full_name):
+        return "other"
+    # 名字在 WRITE_NAMES 但 owner 未列入特征表：保守归为 OTHER。
+    return "other"
+
+
+def scan_entries(entries: Sequence[MethodEntry], max_depth: int = 8) -> list[Hit]:
+    """找出「循环内最终发生写」的方法，返回命中列表。"""
+    index: dict[tuple[str, str], list[MethodEntry]] = defaultdict(list)
+    for entry in entries:
+        index[(short_class(entry.owner), method_name(entry.signature))].append(entry)
+    own_classes = {short_class(e.owner) for e in entries if e.owner}
+
+    hits: list[Hit] = []
+    for entry in entries:
+        disk: set[str] = set()
+        other: set[str] = set()
+
+        # 本方法循环内直接调用写 API。
+        for full_name in entry.loop_writes:
+            (disk if is_disk(full_name) else other).add(full_name)
+
+        if entry.loop_calls:
+            queue: list[tuple[str, str, int]] = [
+                (call_owner, call_name, 1)
+                for call_owner, call_name in entry.loop_calls
+            ]
+            seen: set[tuple[str, str]] = set()
+            while queue:
+                call_owner, call_method, depth = queue.pop(0)
+                if depth > max_depth:
+                    continue
+                for callee in index.get((short_class(call_owner), call_method), []):
+                    key = (callee.owner, callee.signature)
+                    if key in seen:
+                        continue
+                    seen.add(key)
+                    for full_name in callee.loop_writes:
+                        (disk if is_disk(full_name) else other).add(full_name)
+                    for target_owner, target_name in callee.all_calls:
+                        if (
+                            target_name in WRITE_NAMES
+                            and short_class(target_owner) not in own_classes
+                        ):
+                            full_name = f"{target_owner}.{target_name}"
+                            (disk if is_disk(full_name) else other).add(full_name)
+                        queue.append((target_owner, target_name, depth + 1))
+
+        if disk or other:
+            hits.append(
+                Hit(
+                    source="",
+                    owner=entry.owner,
+                    method=entry.signature,
+                    disk=sorted(disk),
+                    other=sorted(other),
+                )
+            )
+    return hits
+
+
+# ---------------------------------------------------------------------------
+# 自测：固定七组手写字节码，既验证正向能力，也固化已知盲区。
+# ---------------------------------------------------------------------------
+
+SELFTEST_CASES: list[tuple[str, str, bool, list[str]]] = [
+    (
+        "direct-loop-write",
+        """
+public class A {
+  public void run(java.util.List<java.lang.String> xs);
+    Code:
+       0: aload_1
+       1: invokeinterface #1,  1            // InterfaceMethod java/util/List.iterator:()Ljava/util/Iterator;
+       6: astore_2
+       7: aload_2
+       8: invokeinterface #2,  1            // InterfaceMethod java/util/Iterator.hasNext:()Z
+      13: ifeq          45
+      16: aload_2
+      17: invokeinterface #3,  1            // InterfaceMethod java/util/Iterator.next:()Ljava/lang/Object;
+      22: checkcast     #4                  // class java/lang/String
+      25: astore_3
+      26: aconst_null
+      27: invokestatic  #5                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+      30: goto          7
+      33: return
+}
+""",
+        True,
+        ["Files.write"],
+    ),
+    (
+        "indirect-three-hops",
+        """
+public class B {
+  public void tick();
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: bipush        10
+       5: if_icmpge     24
+       8: aload_0
+       9: invokevirtual #1                  // Method live:()V
+      12: iinc          1, 1
+      15: goto          2
+      18: return
+  }
+  public void live();
+    Code:
+       0: aload_0
+       1: invokevirtual #2                  // Method box:()LBox;
+       4: invokevirtual #3                  // Method Box.write:()V
+       7: return
+  }
+}
+public class Box {
+  public void write();
+    Code:
+       0: aload_0
+       1: invokevirtual #1                  // Method atomicWrite:()V
+       4: return
+  }
+  public void atomicWrite();
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+""",
+        True,
+        ["Files.write"],
+    ),
+    (
+        "static-block-loop-write",
+        """
+public class C {
+  static {};
+    Code:
+       0: iconst_0
+       1: istore_0
+       2: iload_0
+       3: bipush        3
+       5: if_icmpge     20
+       8: aconst_null
+       9: aconst_null
+      10: invokestatic  #1                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+      13: iinc          0, 1
+      16: goto          2
+      19: return
+}
+""",
+        True,
+        ["Files.write"],
+    ),
+    (
+        "negative-memory-only",
+        """
+public class D {
+  public void run(java.util.List<java.lang.String> xs, java.util.Map<java.lang.String,java.lang.String> m);
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: aload_1
+       4: invokeinterface #1,  1            // InterfaceMethod java/util/List.size:()I
+       9: if_icmpge     40
+      12: aload_2
+      13: iload_1
+      14: invokeinterface #2,  2            // InterfaceMethod java/util/List.get:(I)Ljava/lang/Object;
+      19: ldc           #3                  // String v
+      21: invokeinterface #4,  3            // InterfaceMethod java/util/Map.put:(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;
+      26: pop
+      27: iinc          1, 1
+      30: goto          2
+      33: return
+}
+""",
+        False,
+        [],
+    ),
+    (
+        "negative-write-outside-loop",
+        """
+public class E {
+  public void run(java.util.List<java.lang.String> xs);
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: bipush        5
+       5: if_icmpge     20
+       8: iinc          1, 1
+      11: goto          2
+      14: aconst_null
+      15: aconst_null
+      16: invokestatic  #1                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+      19: return
+}
+""",
+        False,
+        [],
+    ),
+    (
+        "same-class-invoke-no-prefix",
+        """
+public class F {
+  public void tick();
+    Code:
+       0: iconst_0
+       1: istore_1
+       2: iload_1
+       3: bipush        5
+       5: if_icmpge     22
+       8: aload_0
+       9: invokevirtual #1                  // Method saveState:()V
+      12: iinc          1, 1
+      15: goto          2
+      18: return
+  }
+  private void saveState();
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+""",
+        True,
+        ["Files.write"],
+    ),
+    (
+        "known-blindspot-lambda",
+        """
+public class G {
+  public void run(java.util.List<java.lang.String> xs, java.util.function.Consumer<java.lang.String> c);
+    Code:
+       0: aload_1
+       1: aload_2
+       2: invokeinterface #1,  2            // InterfaceMethod java/util/List.forEach:(Ljava/util/function/Consumer;)V
+       7: return
+  private static void lambda$run$0(java.lang.String s);
+    Code:
+       0: aconst_null
+       1: aconst_null
+       2: invokestatic  #2                  // Method java/nio/file/Files.write:(Ljava/nio/file/Path;[B)V
+       5: return
+}
+""",
+        False,
+        [],
+    ),
+]
+
+
+def selftest() -> int:
+    """运行内建用例；任一失败说明扫描器不可信。"""
+    passed = 0
+    failures: list[str] = []
+    for name, text, expect_hit, expect_apis in SELFTEST_CASES:
+        hits = scan_entries(parse_javap(text))
+        got_hit = bool(hits)
+        ok = got_hit == expect_hit
+        if ok and expect_hit and expect_apis:
+            found: set[str] = set()
+            for hit in hits:
+                found.update(hit.disk)
+                found.update(hit.other)
+            ok = all(any(api in item for item in found) for api in expect_apis)
+        if ok:
+            passed += 1
+            print(f"  [PASS] {name:<32} hit={got_hit}")
+        else:
+            failures.append(name)
+            print(
+                f"  [FAIL] {name:<32} expect_hit={expect_hit} "
+                f"got_hit={got_hit} hits={hits}"
+            )
+    total = len(SELFTEST_CASES)
+    print(f"\nSELFTEST {passed}/{total} {'PASS' if not failures else 'FAIL'}")
+    if failures:
+        print("失败用例：" + ", ".join(failures))
+        print("扫描器自身不可信，本次结果不得用于下结论。")
+        return 2
+    return 0
+
+
+# ---------------------------------------------------------------------------
+# 输入读取
+# ---------------------------------------------------------------------------
+
+
+def read_text(path: str) -> str | None:
+    """只读单个由调用方显式给出的文件。"""
+    target = os.path.realpath(path)
+    if not os.path.isfile(target):
+        print(f"文件不存在：{path}", file=sys.stderr)
+        return None
+    try:
+        with open(target, encoding="utf-8", errors="replace") as handle:
+            return handle.read()
+    except OSError as exc:
+        print(f"读取失败：{path}: {exc}", file=sys.stderr)
+        return None
+
+
+def list_jar_classes(jar_path: str, prefix: str = "") -> list[str] | None:
+    """用标准库列出 jar 内可分析的类名（点号形式）。"""
+    jar = os.path.realpath(jar_path)
+    if not os.path.isfile(jar):
+        print(f"jar 不存在：{jar_path}", file=sys.stderr)
+        return None
+    try:
+        with zipfile.ZipFile(jar) as archive:
+            names = archive.namelist()
+    except (zipfile.BadZipFile, OSError) as exc:
+        print(f"不是合法 jar：{jar_path}: {exc}", file=sys.stderr)
+        return None
+
+    classes: list[str] = []
+    for name in names:
+        if not name.endswith(".class") or ".." in name:
+            continue
+        if name.endswith("module-info.class") or name.endswith("package-info.class"):
+            continue
+        if prefix and not name.startswith(prefix):
+            continue
+        classes.append(name[:-6].replace("/", "."))
+    return classes
+
+
+def javap_jar(jar_path: str, javap_exe: str, prefix: str = "") -> str | None:
+    """对一个 jar 批量执行 javap，返回合并后的文本。"""
+    jar = os.path.realpath(jar_path)
+    classes = list_jar_classes(jar, prefix)
+    if classes is None:
+        return None
+    if not classes:
+        return ""
+    chunks: list[str] = []
+    for start in range(0, len(classes), 40):
+        batch = classes[start:start + 40]
+        try:
+            proc = subprocess.run(
+                [javap_exe, "-p", "-c", "-cp", jar, *batch],
+                capture_output=True,
+                text=True,
+                timeout=600,
+                encoding="utf-8",
+                errors="replace",
+            )
+        except (OSError, subprocess.SubprocessError) as exc:
+            print(f"javap 执行失败：{exc}", file=sys.stderr)
+            return None
+        chunks.append(proc.stdout)
+        if proc.stderr.strip():
+            print(f"javap stderr: {proc.stderr.strip()[:300]}", file=sys.stderr)
+    return "\n".join(chunks)
+
+
+# ---------------------------------------------------------------------------
+# 命令行
+# ---------------------------------------------------------------------------
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(
+        description="Java 插件「循环内写操作」字节码静态扫描"
+    )
+    parser.add_argument("--selftest", action="store_true", help="运行内建自测")
+    parser.add_argument("--jar", help="待扫描的 jar 路径")
+    parser.add_argument(
+        "--javap-file",
+        action="append",
+        default=[],
+        help="已导出的 javap 文本（可重复）",
+    )
+    parser.add_argument(
+        "--javap",
+        default=os.environ.get("JAVAP", "javap"),
+        help="javap 可执行文件（默认 $JAVAP 或 PATH 中的 javap）",
+    )
+    parser.add_argument("--prefix", default="", help="只扫描此前缀的类（如 com/foo）")
+    parser.add_argument("--max-depth", type=int, default=8, help="调用闭包最大深度")
+    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
+    parser.add_argument(
+        "--include-libs",
+        action="store_true",
+        help="不过滤包名含 .libs. 的重定位类",
+    )
+    args = parser.parse_args(argv)
+
+    if args.selftest:
+        return selftest()
+
+    chunks: list[tuple[str, str]] = []
+    for file_path in args.javap_file:
+        text = read_text(file_path)
+        if text is None:
+            return 3
+        chunks.append((os.path.basename(file_path), text))
+
+    if args.jar:
+        if not (shutil.which(args.javap) or os.path.isfile(args.javap)):
+            print(f"找不到 javap：{args.javap}", file=sys.stderr)
+            return 3
+        text = javap_jar(args.jar, args.javap, args.prefix)
+        if text is None:
+            return 3
+        chunks.append((os.path.basename(args.jar), text))
+
+    if not chunks:
+        parser.print_help()
+        print("错误：需要 --jar 或至少一个 --javap-file（或 --selftest）",
+              file=sys.stderr)
+        return 3
+
+    entries_total = 0
+    hits: list[Hit] = []
+    for label, text in chunks:
+        if not text.strip():
+            continue
+        entries = parse_javap(text)
+        entries_total += len(entries)
+        for hit in scan_entries(entries, max(0, args.max_depth)):
+            if not hit.owner:
+                continue
+            if not args.include_libs and ".libs." in hit.owner:
+                continue
+            hit.source = label
+            hits.append(hit)
+
+    if not entries_total:
+        print("没有可分析的类（检查 --prefix / javap 输出）", file=sys.stderr)
+        return 3
+
+    if args.json:
+        payload = {
+            "entries": entries_total,
+            "hits": [hit.as_dict() for hit in hits],
+            "status": "HIT" if hits else "CLEAN",
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        print(f"方法条目 {entries_total}，命中 {len(hits)}")
+        for hit in hits:
+            print(f"\n[{hit.source}] {hit.owner} :: {hit.method[:100]}")
+            if hit.disk:
+                print("   DISK : " + ", ".join(hit.disk[:6]))
+            if hit.other:
+                print("   OTHER: " + ", ".join(hit.other[:6]))
+
+    return 1 if hits else 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/hk3_connect.py
+++ b/hk3_connect.py
@@ -1,6 +1,322 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement hk3_connect.py."""
+"""hk3 跳板通道（离线规划版，hk3_connect.py）。
+
+生产环境里 hk3 是境外取件中继/跳板机，连接逻辑统一由 ``announce.connect()``
+提供；本文件在生产版中只做运行时目标登记，不复制任何 SSH 实现。
+
+本沙箱任务的硬约束是「不联网、不 SSH、不碰生产」，因此这里实现的是同一
+命令面的**离线规划器**：
+
+* ``connect(target)`` 返回 :class:`ConnectionPlan`（纯数据），不建立连接；
+* ``build_ssh_command(plan, cmd)`` 生成可直接交给运维审计的 ssh argv，
+  默认带 BatchMode / ConnectTimeout / 严格主机密钥校验；
+* ``probe(plan)`` 只做本地配置校验（地址形态、端口范围、超时上限、
+  密钥与 known_hosts 是否存在），不做 DNS 解析、不发任何网络包；
+* ``run_command()`` 永远拒绝执行，避免误用本文件绕过生产锁。
+
+用法
+----
+    python hk3_connect.py --plan                 # 打印计划（默认，不联网）
+    python hk3_connect.py --probe                # 本地配置探针
+    python hk3_connect.py --probe --json
+    python hk3_connect.py --cmd "uname -a"       # 只生成待审命令，不执行
+    python hk3_connect.py --list                 # 列出登记目标
+    import hk3_connect; hk3_connect.connect("hk3")
+
+退出码：0 计划/探针通过；1 配置校验失败；2 参数错误或拒绝执行。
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
+from dataclasses import asdict, dataclass, field
+from pathlib import Path
+from typing import Sequence
+
+# 生产规则 0.29：连接实现只允许一处。本文件不 import paramiko / announce，
+# 也不在模块导入时做任何网络动作。
+HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,253}[A-Za-z0-9])?$")
+USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,31}$")
+DEFAULT_TIMEOUT = 15
+
+# 登记表：与生产 announce.TARGETS 的 hk2 条目同形（panel_config 键, 远端家目录）。
+# host 仅作离线规划展示；真正连接必须回生产 announce.connect()。
+TARGETS: dict[str, dict[str, object]] = {
+    "hk3": {
+        "host": os.environ.get("HK3_HOST", "191.40.41.99"),
+        "port": int(os.environ.get("HK3_PORT", "22") or 22),
+        "user": os.environ.get("HK3_USER", "root"),
+        "home": "/root",
+        "role": "境外取件中继/跳板（非常驻写入目标）",
+    },
+}
+
+
+class LiveConnectionBlocked(RuntimeError):
+    """尝试在本环境建立或执行实时连接时抛出。"""
+
+
+@dataclass
+class ConnectionPlan:
+    """一条待审计的 SSH 连接计划（不含口令、不含私钥内容）。"""
+
+    target: str
+    host: str
+    port: int = 22
+    user: str = "root"
+    home: str = "/root"
+    key_path: str = ""
+    timeout: int = DEFAULT_TIMEOUT
+    known_hosts: str = ""
+    dry_run: bool = True
+    notes: list[str] = field(default_factory=list)
+
+    def as_dict(self) -> dict[str, object]:
+        return asdict(self)
+
+
+def _default_key() -> str:
+    override = os.environ.get("HK3_KEY", "")
+    if override:
+        return override
+    candidate = Path.home() / ".ssh" / "id_ed25519"
+    return str(candidate)
+
+
+def _default_known_hosts() -> str:
+    override = os.environ.get("HK3_KNOWN_HOSTS", "")
+    if override:
+        return override
+    return str(Path.home() / ".ssh" / "known_hosts")
+
+
+def connect(
+    target: str = "hk3",
+    *,
+    dry_run: bool = True,
+    timeout: int = DEFAULT_TIMEOUT,
+    host: str | None = None,
+    user: str | None = None,
+    port: int | None = None,
+    key_path: str | None = None,
+) -> ConnectionPlan:
+    """构造连接计划。
+
+    本沙箱只允许 ``dry_run=True``。若调用方显式要求实时连接，抛出
+    :class:`LiveConnectionBlocked`，而不是悄悄降级或真的去连。
+    """
+    if not dry_run:
+        raise LiveConnectionBlocked(
+            "实时 SSH 连接在本环境被禁用（不联网/不碰生产）；"
+            "请使用 dry_run=True 获取计划，或在生产机走 announce.connect()。"
+        )
+    entry = TARGETS.get(target)
+    if entry is None:
+        raise KeyError(f"未登记目标: {target}（已登记: {', '.join(sorted(TARGETS))}）")
+    plan = ConnectionPlan(
+        target=target,
+        host=str(host if host is not None else entry["host"]),
+        port=int(port if port is not None else entry["port"]),
+        user=str(user if user is not None else entry["user"]),
+        home=str(entry.get("home", "/root")),
+        key_path=str(key_path if key_path is not None else _default_key()),
+        timeout=int(timeout),
+        known_hosts=_default_known_hosts(),
+        dry_run=True,
+    )
+    role = str(entry.get("role", ""))
+    if role:
+        plan.notes.append(role)
+    plan.notes.append("仅计划：未解析 DNS、未建立 TCP、未加载私钥")
+    return plan
+
+
+def build_ssh_command(plan: ConnectionPlan, command: str | None = None) -> list[str]:
+    """生成待审计的 ssh 命令（不执行）。
+
+    固定启用 BatchMode 与严格主机密钥校验，避免交互式确认或 TOFU。
+    """
+    argv = [
+        "ssh",
+        "-o", "BatchMode=yes",
+        "-o", f"ConnectTimeout={max(1, int(plan.timeout))}",
+        "-o", "StrictHostKeyChecking=yes",
+        "-o", "ServerAliveInterval=15",
+        "-o", "ServerAliveCountMax=2",
+        "-p", str(plan.port),
+    ]
+    if plan.known_hosts:
+        argv += ["-o", f"UserKnownHostsFile={plan.known_hosts}"]
+    if plan.key_path:
+        argv += ["-i", plan.key_path]
+    argv.append(f"{plan.user}@{plan.host}")
+    if command:
+        argv.append(command)
+    return argv
+
+
+def probe(plan: ConnectionPlan) -> dict[str, object]:
+    """本地配置探针：不联网，只检查计划本身是否自洽。"""
+    checks: list[dict[str, object]] = []
+
+    def add(name: str, ok: bool, detail: str) -> None:
+        checks.append({"check": name, "ok": ok, "detail": detail})
+
+    add("host-shape", bool(HOST_RE.match(plan.host)), plan.host)
+    add("port-range", 1 <= plan.port <= 65535, f"port={plan.port}")
+    add("user-shape", bool(USER_RE.match(plan.user)), f"user={plan.user}")
+    add("timeout-range", 1 <= plan.timeout <= 300, f"timeout={plan.timeout}s")
+    key = Path(plan.key_path) if plan.key_path else None
+    add(
+        "key-file",
+        bool(key and key.is_file()),
+        str(key) if key else "未指定私钥（可回退 ssh-agent）",
+    )
+    known_hosts = Path(plan.known_hosts) if plan.known_hosts else None
+    add(
+        "known-hosts",
+        bool(known_hosts and known_hosts.is_file()),
+        str(known_hosts) if known_hosts else "未找到 known_hosts（严格校验下将无法连接）",
+    )
+    add("no-network", True, "本探针未发起任何网络请求")
+
+    # 前三项是硬性配置错误；密钥/known_hosts 缺失只作提示，不判失败。
+    hard_failed = [c for c in checks[:4] if not c["ok"]]
+    return {
+        "target": plan.target,
+        "host": plan.host,
+        "port": plan.port,
+        "user": plan.user,
+        "ok": not hard_failed,
+        "checks": checks,
+        "ssh": build_ssh_command(plan),
+        "policy": "offline/dry-run",
+    }
+
+
+def run_command(plan: ConnectionPlan, command: str) -> int:
+    """生产版在此执行只读命令；沙箱版永远拒绝。"""
+    raise LiveConnectionBlocked(
+        "拒绝执行远端命令（不联网/不碰生产）。待审命令：\n  "
+        + " ".join(build_ssh_command(plan, command))
+    )
+
+
+def load_config(path: str) -> int:
+    """读取只读 JSON 配置并补充目标登记；失败返回非零。"""
+    try:
+        data = json.loads(Path(path).read_text(encoding="utf-8"))
+    except (OSError, ValueError) as exc:
+        print(f"读取配置失败：{path}: {exc}", file=sys.stderr)
+        return 2
+    servers = data.get("servers", data) if isinstance(data, dict) else {}
+    if not isinstance(servers, dict):
+        print("配置格式错误：servers 必须是对象", file=sys.stderr)
+        return 2
+    for name, item in servers.items():
+        if not isinstance(item, dict):
+            continue
+        ssh = item.get("ssh", item)
+        if not isinstance(ssh, dict):
+            continue
+        entry = dict(TARGETS.get(name, {}))
+        for key in ("host", "port", "user", "home", "role"):
+            if key in ssh:
+                entry[key] = ssh[key]
+        if entry:
+            TARGETS[name] = entry
+    return 0
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(
+        description="hk3 跳板通道离线规划器（不联网/不 SSH）"
+    )
+    parser.add_argument("--target", default="hk3", help="已登记目标（默认 hk3）")
+    parser.add_argument("--host", help="覆盖计划中的主机名/IP")
+    parser.add_argument("--port", type=int, help="覆盖端口")
+    parser.add_argument("--user", help="覆盖登录用户")
+    parser.add_argument("--key", help="覆盖私钥路径")
+    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
+    parser.add_argument("--config", help="只读 JSON 配置（servers.<name>.ssh）")
+    group = parser.add_mutually_exclusive_group()
+    group.add_argument("--plan", action="store_true", help="打印连接计划（默认）")
+    group.add_argument("--probe", action="store_true", help="本地配置探针")
+    group.add_argument("--cmd", metavar="COMMAND", help="生成待审命令，不执行")
+    group.add_argument("--list", action="store_true", help="列出登记目标")
+    parser.add_argument("--json", action="store_true", help="JSON 输出")
+    args = parser.parse_args(argv)
+
+    if args.config:
+        rc = load_config(args.config)
+        if rc:
+            return rc
+
+    if args.list:
+        if args.json:
+            print(json.dumps(TARGETS, ensure_ascii=False, indent=2))
+        else:
+            for name in sorted(TARGETS):
+                entry = TARGETS[name]
+                print(
+                    f"{name}: {entry.get('user')}@{entry.get('host')}:"
+                    f"{entry.get('port')} home={entry.get('home')} "
+                    f"role={entry.get('role', '')}"
+                )
+        return 0
+
+    try:
+        plan = connect(
+            args.target,
+            dry_run=True,
+            timeout=args.timeout,
+            host=args.host,
+            user=args.user,
+            port=args.port,
+            key_path=args.key,
+        )
+    except KeyError as exc:
+        print(f"ERROR: {exc}", file=sys.stderr)
+        return 2
+
+    if args.cmd:
+        print(
+            "拒绝执行（不联网/不碰生产）。待审命令：",
+            file=sys.stderr,
+        )
+        print("  " + " ".join(build_ssh_command(plan, args.cmd)), file=sys.stderr)
+        return 2
+
+    if args.probe:
+        report = probe(plan)
+        if args.json:
+            print(json.dumps(report, ensure_ascii=False, indent=2))
+        else:
+            print(f"[{plan.target}] 离线探针（不联网）")
+            for check in report["checks"]:
+                mark = "OK  " if check["ok"] else "FAIL"
+                print(f"  {mark} {check['check']}: {check['detail']}")
+            print(f"PROBE {'PASS' if report['ok'] else 'FAIL'}")
+        return 0 if report["ok"] else 1
+
+    if args.json:
+        print(json.dumps(plan.as_dict(), ensure_ascii=False, indent=2))
+    else:
+        print(f"[{plan.target}] 连接计划（dry-run，不联网）")
+        print(f"  endpoint : {plan.user}@{plan.host}:{plan.port}")
+        print(f"  home     : {plan.home}")
+        print(f"  key      : {plan.key_path}")
+        print(f"  known    : {plan.known_hosts}")
+        print(f"  timeout  : {plan.timeout}s")
+        for note in plan.notes:
+            print(f"  note     : {note}")
+        print("  ssh      : " + " ".join(build_ssh_command(plan)))
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/offline-whitelist-gate.py
+++ b/offline-whitelist-gate.py
@@ -1,6 +1,236 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement offline-whitelist-gate.py."""
+"""B-396 离线名单对账闸门（只读、离线版）。
+
+规则（服主裁定）：「离线玩家名单必须经我同意才可以，OP 都不可以随便放行
+离线玩家」。本闸门是该裁定的机器落点：从 whitelist.json 中挑出"离线 UUID
+形态"的条目（uuid == UUIDv3(MD5("OfflinePlayer:" + name))），与批准名册
+逐条对账。任何"名单外离线条目"或"名单内缺失"都判 FAIL，只报不动。
+
+生产版通过 announce.connect() 读取远端文件；本沙箱任务禁止联网，因此这里
+只接受显式给出的本地文件路径，不 import 任何 SSH 模块，也不做 DNS 解析。
+
+离线 UUID 算法说明
+------------------
+``hashlib.md5`` 在这里不是"安全哈希选型"，而是 Minecraft 离线 UUID
+（UUIDv3）的算法定义：Java ``UUID.nameUUIDFromBytes`` = MD5 摘要后设置
+version=3 / variant 位。改成 SHA-256 会产出与服务器不一致的 UUID，
+导致对账全线误报。请勿修改。
+
+用法
+----
+    python offline-whitelist-gate.py --selftest
+    python offline-whitelist-gate.py --whitelist whitelist.json
+    python offline-whitelist-gate.py --whitelist whitelist.json \
+        --approved approved.json --json
+
+退出码：0 对账通过；1 有差异（部署/放行前拒绝）；2 输入不可判定。
+"""
+from __future__ import annotations
+
+import argparse
+import hashlib
+import json
+import re
 import sys
-print("TODO")
-sys.exit(2)
+import uuid
+from pathlib import Path
+from typing import Iterable, Sequence
+
+# 服主批准的封闭集合（生产 2026-10-27 v9）。任何变更须服主同意后同步本表、
+# 白名单与批次记录。离线 UUID 逐字符敏感，大小写以服主原文为准。
+APPROVED: tuple[str, ...] = (
+    "konglinghang",
+    "Daibe",
+    "ryskenX",
+    "wenqing",
+    "oql",
+    "Byelann",
+    "TianX",
+    "linwc",
+    "zvbnv",
+    "Water1106",
+    "xiemanbo",
+    "CYLDY",
+    "bengbeng",
+    "macha",
+    "LYHL001H",
+    "bilibili_Sava",
+    "suosuo",
+    "Stratocumulus",
+)
+
+UUID_RE = re.compile(
+    r"^[0-9a-f]{8}-[0-9a-f]{4}-3[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
+)
+
+
+def offline_uuid(name: str) -> str:
+    """Java ``UUID.nameUUIDFromBytes(("OfflinePlayer:"+name).getBytes(UTF_8))``。"""
+    digest = hashlib.md5(
+        ("OfflinePlayer:" + name).encode("utf-8")
+    ).digest()
+    return str(uuid.UUID(bytes=digest, version=3))
+
+
+def classify(entries: Iterable[object]) -> dict[str, str]:
+    """返回 whitelist 条目里"离线 UUID 形态"的 {name: uuid}。
+
+    非字典条目、缺 name、uuid 与算法结果不一致的条目都不算离线形态。
+    """
+    offline: dict[str, str] = {}
+    for entry in entries:
+        if not isinstance(entry, dict):
+            continue
+        name = str(entry.get("name") or "").strip()
+        value = str(entry.get("uuid") or "").strip().lower()
+        if name and value == offline_uuid(name):
+            offline[name] = value
+    return offline
+
+
+def load_json(path: str) -> object:
+    """读取 JSON；异常由调用方转成退出码 2。"""
+    return json.loads(Path(path).read_text(encoding="utf-8"))
+
+
+def load_approved(path: str | None) -> tuple[str, ...]:
+    """批准名册：默认内建；也可用 JSON 列表或 {"approved": [...]} 覆盖。"""
+    if not path:
+        return APPROVED
+    data = load_json(path)
+    if isinstance(data, dict):
+        data = data.get("approved", [])
+    if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
+        raise ValueError("批准名册必须是字符串数组，或 {\"approved\": [...]}")
+    return tuple(data)
+
+
+def reconcile(
+    entries: Sequence[object], approved: Sequence[str]
+) -> dict[str, object]:
+    """对账并返回结构化结果。"""
+    offline = classify(entries)
+    approved_set = set(approved)
+    extra = sorted(set(offline) - approved_set)
+    missing = sorted(approved_set - set(offline))
+    return {
+        "entries": len(entries),
+        "offline": offline,
+        "extra": extra,
+        "missing": missing,
+        "ok": not extra and not missing,
+    }
+
+
+def selftest() -> int:
+    """算法与边界自测，不读取任何生产文件。"""
+    failures: list[str] = []
+    total = 0
+
+    def check(label: str, condition: bool) -> None:
+        nonlocal total
+        total += 1
+        print(f"  [{'PASS' if condition else 'FAIL'}] {label}")
+        if not condition:
+            failures.append(label)
+
+    check("所有批准名生成 UUIDv3 形态", all(UUID_RE.match(offline_uuid(n)) for n in APPROVED))
+    check(
+        "已知基准 konglinghang",
+        offline_uuid("konglinghang") == "d43beca8-2106-38dd-baa9-cd413417a16e",
+    )
+    check("大小写敏感（oql != oqI）", offline_uuid("oql") != offline_uuid("oqI"))
+    check("大小写敏感（wenqing != WenQing）", offline_uuid("wenqing") != offline_uuid("WenQing"))
+    check("确定性", offline_uuid("Daibe") == offline_uuid("Daibe"))
+    check("version/variant 位固定", offline_uuid("x").split("-")[2].startswith("3"))
+
+    good = [{"name": "Daibe", "uuid": offline_uuid("Daibe")}]
+    result = reconcile(good, ["Daibe"])
+    check("单人名单对账通过", result["ok"] and not result["extra"] and not result["missing"])
+
+    extra = [{"name": "Daibe", "uuid": offline_uuid("Daibe")},
+             {"name": "NotApproved", "uuid": offline_uuid("NotApproved")}]
+    result = reconcile(extra, ["Daibe"])
+    check("名单外离线条目被识别", not result["ok"] and result["extra"] == ["NotApproved"])
+
+    result = reconcile([], ["Daibe"])
+    check("名单内缺失被识别", not result["ok"] and result["missing"] == ["Daibe"])
+
+    online = [{"name": "Daibe", "uuid": "11111111-1111-4111-8111-111111111111"}]
+    check("正版 UUID 条目不计入离线形态", classify(online) == {})
+
+    print(f"\nSELFTEST {'PASS' if not failures else 'FAIL'} "
+          f"({total - len(failures)}/{total})")
+    return 0 if not failures else 1
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(description="离线白名单对账闸门（只读）")
+    parser.add_argument("--whitelist", default="whitelist.json",
+                        help="本地 whitelist.json（默认 ./whitelist.json）")
+    parser.add_argument("--approved", help="可选批准名册 JSON")
+    parser.add_argument("--selftest", action="store_true", help="运行算法自测")
+    parser.add_argument("--json", action="store_true", help="JSON 输出")
+    parser.add_argument("--live", action="store_true",
+                        help="生产版远端扫描；本沙箱禁止联网")
+    args = parser.parse_args(argv)
+
+    if args.live:
+        print("ERROR: --live 需要 SSH 读取生产 whitelist；本环境禁止联网，"
+              "请用 --whitelist 指定本地副本。", file=sys.stderr)
+        return 2
+
+    if args.selftest:
+        return selftest()
+
+    try:
+        approved = load_approved(args.approved)
+    except (OSError, ValueError) as exc:
+        print(f"ERROR: 批准名册不可用：{exc}", file=sys.stderr)
+        return 2
+
+    try:
+        data = load_json(args.whitelist)
+    except (OSError, ValueError) as exc:
+        print(f"ERROR: whitelist 不可读或不是 JSON：{args.whitelist}: {exc}",
+              file=sys.stderr)
+        return 2
+
+    if not isinstance(data, list):
+        print("ERROR: whitelist 必须是 JSON 数组", file=sys.stderr)
+        return 2
+
+    result = reconcile(data, approved)
+
+    if args.json:
+        payload = {
+            "whitelist": args.whitelist,
+            "approved_count": len(approved),
+            "entries": result["entries"],
+            "offline": result["offline"],
+            "extra": result["extra"],
+            "missing": result["missing"],
+            "status": "PASS" if result["ok"] else "FAIL",
+        }
+        print(json.dumps(payload, ensure_ascii=False, indent=2))
+    else:
+        print(f"[{args.whitelist}] 共 {result['entries']} 条；"
+              f"离线形态 {len(result['offline'])} 条")
+        for name, value in sorted(result["offline"].items()):
+            print(f"  offline: {name:<16} {value}")
+        if result["extra"]:
+            print("  FAIL 名单外离线条目（未经服主同意？）: "
+                  + ", ".join(result["extra"]))
+        if result["missing"]:
+            print("  FAIL 名单内缺失: " + ", ".join(result["missing"]))
+        if result["ok"]:
+            print(f"  OK 离线条目集合 == 服主批准名单（{len(approved)} 人），"
+                  "零多余零缺失")
+        print("GATE " + ("PASS" if result["ok"] else "FAIL"))
+
+    return 0 if result["ok"] else 1
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/offline_whitelist_add.py
+++ b/offline_whitelist_add.py
@@ -1,6 +1,321 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement offline_whitelist_add.py."""
+"""离线白名单加人（本地安全版，offline_whitelist_add.py）。
+
+工艺背景
+--------
+Minecraft 的 ``whitelist add <离线名>`` 对离线玩家恒报 "That player does
+not exist"，因此生产流程只能走「字节级插入 + whitelist reload」。生产版在
+远端完成 SFTP 上传、三重 sha 断言、``os.replace`` 原子换名与机内 RCON
+reload；本沙箱任务禁止联网/SSH/生产，因此这里实现等价的**本地安全写**：
+
+1. 用 ``offline-whitelist-gate.py`` 的 ``offline_uuid()`` 计算 UUID
+   （单一事实源；内含 MD5 = Minecraft 离线 UUIDv3 算法定义，非哈希选型）；
+2. 校验名字、目标文件结构、重复条目（大小写不敏感）；
+3. 可选 CAS：``--expect-sha256`` 与当前文件 sha256 不符则拒绝写入；
+4. 可选备份；写入走同目录临时文件 + ``os.replace``，失败自动清理残留；
+5. ``--check-only`` 全程只读，``--execute`` 才落盘，``--selftest`` 只在
+   系统临时目录做内存/往返测试，不触碰任何真实名单。
+
+用法
+----
+    python offline_whitelist_add.py --name <玩家名> --check-only
+    python offline_whitelist_add.py --name <玩家名> --execute
+    python offline_whitelist_add.py --selftest
+
+退出码：0 成功/预检可加；1 预检发现已存在；2 参数或输入错误；
+3 CAS/结构校验失败；4 写入失败。
+"""
+from __future__ import annotations
+
+import argparse
+import hashlib
+import importlib.machinery
+import importlib.util
+import json
+import os
+import re
+import shutil
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import time
+from pathlib import Path
+from types import ModuleType
+from typing import Sequence
+
+NAME_RE = re.compile(r"[A-Za-z0-9_]{3,16}")
+HERE = Path(__file__).resolve().parent
+GATE_FILE = HERE / "offline-whitelist-gate.py"
+
+
+def load_gate() -> ModuleType:
+    """按文件路径加载离线闸门模块（文件名含连字符，不能普通 import）。"""
+    if not GATE_FILE.is_file():
+        raise FileNotFoundError(f"缺少同源闸门文件: {GATE_FILE}")
+    loader = importlib.machinery.SourceFileLoader("owl_gate", str(GATE_FILE))
+    spec = importlib.util.spec_from_loader(loader.name, loader)
+    if spec is None:
+        raise ImportError(f"无法为 {GATE_FILE} 建立模块规格")
+    module = importlib.util.module_from_spec(spec)
+    sys.modules[spec.name] = module
+    loader.exec_module(module)
+    return module
+
+
+def sha256_bytes(payload: bytes) -> str:
+    return hashlib.sha256(payload).hexdigest()
+
+
+def parse_entries(raw: bytes) -> list[dict[str, str]]:
+    """严格解析 whitelist.json，避免在坏数据上做"修复式"写入。"""
+    try:
+        data = json.loads(raw.decode("utf-8"))
+    except (UnicodeDecodeError, ValueError) as exc:
+        raise ValueError(f"whitelist 不是合法 UTF-8 JSON: {exc}") from exc
+    if not isinstance(data, list):
+        raise ValueError("whitelist 顶层必须是 JSON 数组")
+    entries: list[dict[str, str]] = []
+    for index, item in enumerate(data):
+        if not isinstance(item, dict):
+            raise ValueError(f"第 {index} 条不是对象")
+        name = item.get("name")
+        value = item.get("uuid")
+        if not isinstance(name, str) or not isinstance(value, str):
+            raise ValueError(f"第 {index} 条缺少字符串 name/uuid")
+        entries.append({"uuid": value, "name": name})
+    return entries
+
+
+def find_hits(entries: Sequence[dict[str, str]], name: str) -> list[dict[str, str]]:
+    """大小写不敏感地查重，防止离线 UUID 大小写陷阱造成双条目。"""
+    lowered = name.lower()
+    return [e for e in entries if e["name"].lower() == lowered]
+
+
+def add_entry(
+    entries: Sequence[dict[str, str]], name: str, target_uuid: str
+) -> list[dict[str, str]]:
+    """返回追加后的新列表；已存在则抛 ValueError（不做隐式覆盖）。"""
+    if find_hits(entries, name):
+        raise ValueError(f"ALREADY_PRESENT: {name}")
+    if any(e["uuid"].lower() == target_uuid.lower() for e in entries):
+        raise ValueError(f"UUID_ALREADY_PRESENT: {target_uuid}")
+    return [dict(e) for e in entries] + [{"uuid": target_uuid, "name": name}]
+
+
+def render_entries(entries: Sequence[dict[str, str]]) -> bytes:
+    """稳定输出：2 空格缩进、保留非 ASCII、末尾换行。"""
+    text = json.dumps(list(entries), ensure_ascii=False, indent=2) + "\n"
+    return text.encode("utf-8")
+
+
+def atomic_write(path: Path, payload: bytes, backup: bool = False) -> None:
+    """同目录临时文件 + os.replace；可选时间戳备份。"""
+    path = path.resolve()
+    directory = path.parent
+    if not directory.is_dir():
+        raise FileNotFoundError(f"目录不存在: {directory}")
+    if backup and path.is_file():
+        stamp = time.strftime("%Y%m%d%H%M%S")
+        shutil.copy2(path, path.with_name(path.name + f".bak-{stamp}"))
+    fd, tmp_name = tempfile.mkstemp(
+        prefix=path.name + ".", suffix=".tmp", dir=str(directory)
+    )
+    try:
+        with os.fdopen(fd, "wb") as handle:
+            handle.write(payload)
+            handle.flush()
+            os.fsync(handle.fileno())
+        os.replace(tmp_name, path)
+    except BaseException:
+        try:
+            os.unlink(tmp_name)
+        except OSError:
+            pass
+        raise
+
+
+def read_state(path: Path) -> tuple[bytes, list[dict[str, str]], str]:
+    raw = path.read_bytes()
+    return raw, parse_entries(raw), sha256_bytes(raw)
+
+
+def do_check(name: str, path: Path, gate: ModuleType) -> int:
+    target_uuid = gate.offline_uuid(name)
+    print(f"name={name} uuid={target_uuid}")
+    if not path.is_file():
+        print(f"FATAL whitelist 不存在: {path}")
+        return 2
+    raw, entries, sha = read_state(path)
+    hits = find_hits(entries, name)
+    print(f"bytes={len(raw)} sha256={sha} entries={len(entries)}")
+    print(f"name_hits={[(e['name'], e['uuid']) for e in hits]}")
+    # 预演拼接，确保结构合法（内存中完成，不写盘）。
+    try:
+        new_entries = add_entry(entries, name, target_uuid)
+        new_raw = render_entries(new_entries)
+        parse_entries(new_raw)
+    except ValueError as exc:
+        print(f"RESULT FAIL {exc}")
+        return 1
+    print(f"preview entries={len(new_entries)} bytes={len(new_raw)} "
+          f"sha256={sha256_bytes(new_raw)}")
+    print("CHECK_DONE name_absent=True")
+    return 0
+
+
+def do_execute(
+    name: str, path: Path, gate: ModuleType, expect_sha: str, backup: bool
+) -> int:
+    target_uuid = gate.offline_uuid(name)
+    print(f"name={name} uuid={target_uuid}")
+    print(f"T0 {time.strftime('%Y-%m-%d %H:%M:%S')}")
+    if not path.is_file():
+        print(f"FATAL whitelist 不存在: {path}")
+        return 2
+    try:
+        raw, entries, sha = read_state(path)
+    except (OSError, ValueError) as exc:
+        print(f"FATAL 读取失败: {exc}")
+        return 3
+    if expect_sha and sha.lower() != expect_sha.lower():
+        print(f"RESULT FAIL CAS_MISMATCH current={sha} expected={expect_sha}")
+        return 3
+    print(f"pre entries={len(entries)} bytes={len(raw)} sha256={sha}")
+    try:
+        new_entries = add_entry(entries, name, target_uuid)
+        new_raw = render_entries(new_entries)
+        # 写入前再次自校验，确保不会把坏 JSON 落盘。
+        reparsed = parse_entries(new_raw)
+        hits = [e for e in reparsed
+                if e["name"] == name and e["uuid"].lower() == target_uuid.lower()]
+        if len(reparsed) != len(entries) + 1 or len(hits) != 1:
+            raise ValueError("POST_VALIDATE_FAILED")
+    except ValueError as exc:
+        print(f"RESULT FAIL {exc}")
+        return 3
+    try:
+        atomic_write(path, new_raw, backup=backup)
+    except OSError as exc:
+        print(f"RESULT FAIL WRITE_ERROR {type(exc).__name__}: {exc}")
+        return 4
+    raw_after, entries_after, sha_after = read_state(path)
+    actual = [e for e in entries_after
+              if e["name"] == name and e["uuid"].lower() == target_uuid.lower()]
+    ok = (
+        raw_after == new_raw
+        and sha_after == sha256_bytes(new_raw)
+        and len(entries_after) == len(entries) + 1
+        and len(actual) == 1
+    )
+    print(f"post entries={len(entries_after)} bytes={len(raw_after)} "
+          f"sha256={sha_after} {name}_hits={len(actual)}")
+    print(f"RESULT {'PASS' if ok else 'FAIL'}")
+    return 0 if ok else 4
+
+
+def do_selftest(gate: ModuleType) -> int:
+    failures: list[str] = []
+    total = 0
+
+    def check(label: str, condition: bool) -> None:
+        nonlocal total
+        total += 1
+        print(f"  [{'PASS' if condition else 'FAIL'}] {label}")
+        if not condition:
+            failures.append(label)
+
+    print("== selftest ==")
+    check("名字正则接受 konglinghang/Stratocumulus/a_B9",
+          all(NAME_RE.fullmatch(n) for n in ("konglinghang", "Stratocumulus", "a_B9")))
+    check("名字正则拒绝 空串/带横杠/17位/非 ASCII",
+          not any(NAME_RE.fullmatch(n) for n in ("", "ab-cd", "a" * 17, "玩家名")))
+    check("离线 UUID 与闸门同源（konglinghang 基准）",
+          gate.offline_uuid("konglinghang") == "d43beca8-2106-38dd-baa9-cd413417a16e")
+
+    base = [{"uuid": gate.offline_uuid("alpha"), "name": "alpha"}]
+    target = gate.offline_uuid("betaX")
+    merged = add_entry(base, "betaX", target)
+    rendered = render_entries(merged)
+    reparsed = parse_entries(rendered)
+    check("追加后 2 条/JSON 合法/hit 唯一",
+          len(reparsed) == 2 and reparsed[1]["name"] == "betaX"
+          and len(find_hits(reparsed, "betaX")) == 1)
+    check("sha256 可复算", sha256_bytes(rendered) == hashlib.sha256(rendered).hexdigest())
+
+    try:
+        add_entry(merged, "betax", gate.offline_uuid("betax"))
+        check("重复名（大小写不敏感）被拒绝", False)
+    except ValueError as exc:
+        check("重复名（大小写不敏感）被拒绝", "ALREADY_PRESENT" in str(exc))
+
+    try:
+        add_entry(base, "gammaX", base[0]["uuid"])
+        check("重复 UUID 被拒绝", False)
+    except ValueError as exc:
+        check("重复 UUID 被拒绝", "UUID_ALREADY_PRESENT" in str(exc))
+
+    try:
+        add_entry([{"uuid": "x", "name": "alpha"}], "betaX", target)
+        check("原列表未被原地修改",
+              merged[0]["name"] == "alpha" and len(merged) == 2)
+    except ValueError:
+        check("原列表未被原地修改", False)
+
+    # 原子写往返：只使用系统临时目录，结束后自动清理。
+    with tempfile.TemporaryDirectory(prefix="owl-add-selftest-") as tmp:
+        target_path = Path(tmp) / "whitelist.json"
+        atomic_write(target_path, render_entries(base))
+        raw1 = target_path.read_bytes()
+        atomic_write(target_path, rendered, backup=True)
+        raw2 = target_path.read_bytes()
+        backups = list(Path(tmp).glob("whitelist.json.bak-*"))
+        check("原子写往返 + 备份生成",
+              raw1 != raw2 and parse_entries(raw2) == merged and len(backups) == 1)
+        check("无 .tmp 残留", not list(Path(tmp).glob("*.tmp")))
+
+    print(f"\nSELFTEST {'PASS' if not failures else 'FAIL'} "
+          f"({total - len(failures)}/{total})")
+    return 0 if not failures else 1
+
+
+def main(argv: Sequence[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(description="离线白名单加人（本地安全版）")
+    group = parser.add_mutually_exclusive_group(required=True)
+    group.add_argument("--check-only", action="store_true", help="只读预检（零写）")
+    group.add_argument("--execute", action="store_true", help="执行本地写入")
+    group.add_argument("--selftest", action="store_true", help="本地自测（不联网）")
+    parser.add_argument("--name", help="玩家名（3~16 位 A-Za-z0-9_，逐字符区分大小写）")
+    parser.add_argument("--whitelist", default="whitelist.json",
+                        help="本地 whitelist.json（默认 ./whitelist.json）")
+    parser.add_argument("--expect-sha256", default="",
+                        help="CAS：写入前要求当前文件 sha256 与此值一致")
+    parser.add_argument("--backup", action="store_true", help="写入前生成同目录时间戳备份")
+    args = parser.parse_args(argv)
+
+    try:
+        gate = load_gate()
+    except (OSError, ImportError) as exc:
+        print(f"FATAL 无法加载同源闸门: {exc}", file=sys.stderr)
+        return 2
+
+    if args.selftest:
+        return do_selftest(gate)
+
+    if not args.name or not NAME_RE.fullmatch(args.name):
+        print("FATAL 名字不合法（3~16 位 A-Za-z0-9_，逐字符区分大小写）: "
+              f"{args.name!r}", file=sys.stderr)
+        return 2
+
+    path = Path(args.whitelist)
+    if args.check_only:
+        try:
+            return do_check(args.name, path, gate)
+        except (OSError, ValueError) as exc:
+            print(f"FATAL 预检失败: {exc}", file=sys.stderr)
+            return 2
+    return do_execute(args.name, path, gate, args.expect_sha256, args.backup)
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

