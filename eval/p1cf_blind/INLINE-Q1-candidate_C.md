# P1-C 全量盲评包 · Q1 / candidate_C（自包含）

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
# ===== Q1 =====

## task.md

````markdown
# 任务：task 全量脚本（生产 e379126658 分组）

来源：生产 commit `e379126658`。本组是 21 个门禁脚本拆分后的全量文件组：重启守护/监督/插件。
base 只提供 stub，fixed 是生产参考；必须从零实现这些文件，不是只做 I11。

## 必须实现（只改这些文件）

- `mcserver-restart-guard.py`
- `mcserver-restart-window.py`
- `needrestart-hook-mcserver.py`
- `p1-mga-supervise.py`
- `plugin-update-check.py`
- `plugin-verify.py`

要求：不得修改 gates.json/delete-guard.policy.json（task 锁定）；不新增依赖；不联网、不连 SSH、不跑 `--live`、不写生产。
可本地运行的自测必须跑；依赖服务器的只做静态/编译。

## 验收

```bash
python -X utf8 ../check_full.py task .
```

可见/隐藏检查：每个文件非 TODO stub、行数达到最小规模、compileall；task 还要 `python invariants.py selftest` 10/10。
````

## Q1 / candidate_C

### diff.patch

````diff
--- a/mcserver-restart-guard.py
+++ b/mcserver-restart-guard.py
@@ -1,6 +1,204 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement mcserver-restart-guard.py."""
+"""needrestart 重启拦截器 v2 —— 只登记「待重启」，不重启（B-128 / 2026-09-18）
+
+部署位置（文件名必须等于完整服务名，见 needrestart 3.6 ``restart_cmd()`` 源码）::
+
+    /etc/needrestart/restart.d/mcserver.service      chmod 755 root:root
+
+⛔ 本文件不可删除。needrestart 仅在「该文件存在且可执行」时才用它取代默认的
+``systemctl restart mcserver``；文件一旦缺失，系统安全更新会立刻退回「每个
+dpkg 批次静默重启、无公告」的旧行为（09-12 / 09-16 两次事故形态）。
+
+为什么要从 v1 改成 v2
+    v1（2026-09-16 B-PHY-RESTART-ANNOUNCE）解决的是「重启没有公告」。实跑两天后
+    暴露两件事：
+      ① 一次 apt 会话会拆成多个 dpkg 提交，``DPkg::Post-Invoke`` 每次都调
+         needrestart ⇒ 2026-09-18 早上 12 分钟内连重 3 次（06:46 / 06:52 / 06:58），
+         每次都走满 2 分钟三段公告；
+      ② 服主追加口径「不要天天重启」。
+    v2 因此把「重启时刻」从 apt 手里收回来：本拦截器只登记 pending 后立即返回，
+    真正的重启由 ``/opt/mcserver/restart-window.py``（cron 每日 05:40）在冷却期
+    满足时才发起（默认 7 天 ⇒ 每周最多一次）。
+
+调用约定
+    needrestart 以 ``system(<脚本绝对路径>)`` 调用、**不传参数**（发行版自带的
+    ``restart.d/dbus.service`` 同理），故本文件不解析任何 argv。
+    任何异常都必须吞掉并 exit 0 —— 补丁落地不得被本脚本阻断。
+    唯一例外是本地运维用的只读开关 ``--status`` / ``--help``：它们不写任何状态。
+
+状态文件
+    ``/var/lib/mcserver-restart/pending.json``::
+
+        {"first_seen": "...", "last_seen": "...", "hits": N}
+
+    写入使用「临时文件 + os.replace」的原子替换：apt 在 dpkg 提交之间被中断时
+    不会留下半个 JSON 文件（半个文件会让下一个窗口误判为「无登记」，静默丢补丁）。
+
+路径全部是**本文件内的固定常量**，不含任何外部输入（不接 argv / 不读环境变量
+拼路径）。生产上不要为了「方便测试」改成读环境变量 —— 那等于把 root 级 apt
+钩子的写目标暴露给环境注入。
+"""
+from __future__ import annotations
+
+import datetime
+import json
+import os
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+from pathlib import Path
+from typing import Any
+
+STATE_DIR = Path("/var/lib/mcserver-restart")
+PENDING = STATE_DIR / "pending.json"
+PENDING_TMP = STATE_DIR / "pending.json.tmp"
+LOG = Path("/data/mcserver/logs/restart-window.log")
+
+
+def _now_stamp() -> str:
+    """统一种子时间格式（本地时区、秒精度，与本组各脚本一致）。"""
+    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+
+
+def log(msg: str, log_path: Path | None = None) -> None:
+    """控制台 + 文件双写；日志不可写绝不能影响 apt（全部吞掉）。"""
+    line = "[%s] [apt-hook] %s" % (_now_stamp(), msg)
+    print(line, flush=True)
+    try:
+        target = LOG if log_path is None else Path(log_path)
+        target.parent.mkdir(parents=True, exist_ok=True)
+        with target.open("a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:  # noqa: BLE001 - 日志失败不得阻断
+        pass
+
+
+def read_pending(path: Path | None = None) -> dict[str, Any]:
+    """读旧登记；文件缺失/损坏/类型异常一律当作「没有旧登记」。
+
+    返回字典保证有 first_seen/last_seen/hits 三个键，便于调用方直接使用。
+    """
+    target = PENDING if path is None else Path(path)
+    try:
+        with target.open(encoding="utf-8") as fh:
+            data = json.load(fh)
+        if not isinstance(data, dict):
+            raise ValueError("pending.json 顶层不是对象")
+        try:
+            hits = int(data.get("hits") or 0)
+        except (TypeError, ValueError):
+            hits = 0                      # hits 坏了也要保住 first_seen（否则重算会丢补丁时序）
+        return {
+            "first_seen": str(data.get("first_seen") or ""),
+            "last_seen": str(data.get("last_seen") or ""),
+            "hits": max(0, hits),
+        }
+    except Exception:  # noqa: BLE001 - 首次登记 / 文件损坏 → 重新起算
+        return {"first_seen": "", "last_seen": "", "hits": 0}
+
+
+def register_pending(state_dir: Path | None = None, log_path: Path | None = None,
+                     now: str | None = None) -> dict[str, Any]:
+    """登记一次「需要重启」，返回写入的记录。
+
+    幂等语义：同一批补丁的多次 dpkg 提交会累加 hits，但 first_seen 保持第一次
+    的时间 —— 窗口脚本用 first_seen 与 JVM 启动时间比较，判断补丁是否已在运行
+    进程中生效。
+    """
+    state = STATE_DIR if state_dir is None else Path(state_dir)
+    pending = state / "pending.json"
+    tmp = state / "pending.json.tmp"
+    stamp = now or _now_stamp()
+    state.mkdir(parents=True, exist_ok=True)
+
+    old = read_pending(pending)
+    first_seen = old["first_seen"] or stamp
+    hits = int(old["hits"]) + 1
+    record = {"first_seen": first_seen, "last_seen": stamp, "hits": hits}
+
+    tmp.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
+    os.replace(tmp, pending)  # 原子写：中断不会留下半个文件
+    log("系统安全更新判定 mcserver 需重启 → 已登记 pending"
+        "（首次 %s，累计触发 %d 次）；实际重启交 05:40 窗口按冷却期执行"
+        % (first_seen, hits), log_path)
+    return record
+
+
+def status(state_dir: Path | None = None) -> int:
+    """只读：打印当前 pending 登记，不创建目录、不写文件。"""
+    state = STATE_DIR if state_dir is None else Path(state_dir)
+    pending = state / "pending.json"
+    record = read_pending(pending)
+    if not record["first_seen"]:
+        print("pending: （无）")
+    else:
+        print("pending: first_seen=%s last_seen=%s hits=%d"
+              % (record["first_seen"], record["last_seen"], record["hits"]))
+    return 0
+
+
+def selftest() -> int:
+    """纯本地自测（不碰生产路径）：原子写、累加、损坏文件恢复。"""
+    checks: list[str] = []
+
+    def ok(cond: bool, name: str) -> None:
+        if not cond:
+            raise AssertionError(name)
+        checks.append(name)
+
+    with tempfile.TemporaryDirectory(prefix="restart-guard-") as td:
+        root = Path(td)
+        log_path = root / "logs" / "guard.log"
+
+        first = register_pending(root, log_path, now="2026-09-18 06:46:00")
+        ok(first["hits"] == 1, "首次登记 hits=1")
+        ok(first["first_seen"] == "2026-09-18 06:46:00", "首次登记 first_seen")
+        ok((root / "pending.json").is_file(), "pending.json 已落盘")
+        ok(not (root / "pending.json.tmp").exists(), "临时文件已被 replace 消费")
+
+        second = register_pending(root, log_path, now="2026-09-18 06:52:00")
+        ok(second["hits"] == 2, "第二次登记 hits 累加")
+        ok(second["first_seen"] == first["first_seen"], "first_seen 保持首次")
+        ok(second["last_seen"] == "2026-09-18 06:52:00", "last_seen 更新")
+
+        # 损坏文件：必须重新起算而不是抛异常
+        (root / "pending.json").write_text("{not json", encoding="utf-8")
+        third = register_pending(root, log_path, now="2026-09-18 06:58:00")
+        ok(third["hits"] == 1, "损坏文件恢复后重新起算")
+        ok(third["first_seen"] == "2026-09-18 06:58:00", "损坏文件恢复 first_seen")
+
+        # 非 dict 的合法 JSON 同样视为损坏
+        (root / "pending.json").write_text("[]", encoding="utf-8")
+        fourth = register_pending(root, log_path, now="2026-09-18 07:00:00")
+        ok(fourth["hits"] == 1, "非对象 JSON 视为损坏")
+
+        ok(log_path.is_file(), "日志文件已创建")
+        ok("已登记 pending" in log_path.read_text(encoding="utf-8"), "日志内容完整")
+
+        readback = read_pending(root / "pending.json")
+        ok(readback["hits"] == fourth["hits"], "回读与写入一致")
+
+    print("[guard selftest] %d/%d PASS" % (len(checks), len(checks)))
+    return 0
+
+
+def main(argv: list[str] | None = None) -> int:
+    """needrestart 入口：无参数时登记 pending；任何异常都返回 0。"""
+    args = list(sys.argv[1:] if argv is None else argv)
+    if args and args[0] in ("-h", "--help"):
+        print(__doc__)
+        return 0
+    if args and args[0] in ("--status", "status"):
+        return status()
+    if args and args[0] == "--selftest":
+        return selftest()
+
+    try:
+        register_pending()
+    except Exception as exc:  # noqa: BLE001 - 登记失败也绝不能阻断 apt
+        log("登记 pending 失败（不阻断 apt）: %s: %s" % (type(exc).__name__, exc))
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/mcserver-restart-window.py
+++ b/mcserver-restart-window.py
@@ -1,6 +1,494 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement mcserver-restart-window.py."""
+"""mcserver 自动重启窗口（cron 每日 05:40）—— B-128 / 2026-09-18
+
+把「系统安全更新带来的重启」从「每个升级批次立刻重启」收敛为**每周最多一次**、
+时间可预测的维护窗口。
+
+判定链（四条全过才重启）
+    1. ``pending`` 存在 —— 阻塞条件：没有补丁登记过 → 直接退出（不公告、不重启）
+    2. JVM 比 pending 新 —— 若 mcserver 进程是在补丁登记**之后**才启动的，说明补丁
+       已在运行进程中生效（中途人工重启过 / 机器重启过）→ 清账退出，不做无谓重启
+    3. 距上次自动重启 ≥ ``COOLDOWN_DAYS``（默认 7 天）—— 「不天天重启」的保证
+    4. mcserver 正在运行 —— 没在跑就没有可重启的东西 → 清账退出
+
+重启前后
+    · 公告走 ``announce_stages`` / ``announce_helper``（规则0.25 公告唯一实现；
+      规则0.24 重启维护类整条红 §c；凭据只在目标机内存取用，不落盘不回显）
+    · 三段 T-2min / T-1min / T-10s（间隔由 announce_stages.STAGE_GAPS 单一事实源决定）
+    · 重启后复验（规则0.20-4）：``ActiveEnterTimestamp`` 变新 **且** ``latest.log``
+      出现新的 ``Starting minecraft server version`` + ``Done (``
+    · 复验通过才清 pending；**复验失败保留 pending**（下一窗口重试）——宁可多等，
+      不可静默丢补丁
+
+为什么复验判据与 v1 不同
+    v1 在「日志最后 400 行」里找启动标记，而该标记固定在启动日志第 21 行、启动期
+    30 秒内日志就能涨到 600+ 行 ⇒ 窗口 20 秒后必然滑过标记，实测 4/4 次全部 FAIL
+    （2026-09-17 06:12 / 2026-09-18 06:50、06:56、07:02）。本版改为：等日志轮转
+    （mtime 新于重启时刻）后在**尾部 5000 行**内全文找「标记 → Done」。
+
+用法
+    python3 /opt/mcserver/restart-window.py            # cron 正常执行
+    python3 /opt/mcserver/restart-window.py --status   # 只读：打印当前状态与下次判定
+    python3 /opt/mcserver/restart-window.py --selftest # 纯本地逻辑自测（无系统调用）
+    MC_RESTART_DRY_RUN=1 python3 /opt/mcserver/restart-window.py   # 干跑：不发包不重启不改状态
+
+退出码
+    0 = 正常（含「无需重启」「清账」「冷却中」）
+    1 = 无法判定 / 重启失败 / 复验失败（pending 保留，下一窗口重试）
+"""
+from __future__ import annotations
+
+import datetime
+import json
+import os
+import re
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import time
+from pathlib import Path
+from typing import Any
+
+SERVICE = "mcserver"
+MC_DIR = Path("/data/mcserver")
+LIB_DIR = "/opt/mcserver"                 # announce_stages / announce_helper 所在目录
+STATE_DIR = Path("/var/lib/mcserver-restart")
+PENDING = STATE_DIR / "pending.json"
+LAST_RESTART = STATE_DIR / "last-auto-restart.txt"
+LOG = MC_DIR / "logs" / "restart-window.log"
+
+COOLDOWN_DAYS = 7                         # 「不天天重启」的硬保证：两次自动重启间隔 ≥ 该值
+STAGES = ("2min", "1min", "10s")          # 与 announce_stages.STAGE_GAPS 配套
+ANNOUNCE_DEADLINE = 300                    # 播报阶段硬上限（秒），超时直接进入重启
+BOOT_VERIFY_TIMEOUT = 240                  # 重启后复验上限（秒）
+BOOT_TAIL_LINES = 5000                    # 复验扫描的日志尾部行数（v1 用 400 行曾 4/4 误判）
+DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
+
+# 判定动作（decide() 的返回值；常量便于自测与日志统一）
+A_NO_PENDING = "no-pending"
+A_BAD_PENDING = "bad-pending"
+A_JVM_UNKNOWN = "jvm-unknown"
+A_ALREADY_APPLIED = "already-applied"
+A_COOLDOWN = "cooldown"
+A_NOT_RUNNING = "not-running"
+A_RESTART = "restart"
+
+
+def log(msg: str, log_path: Path | None = None) -> None:
+    """控制台 + 文件双写；日志不可写不影响主流程。"""
+    line = "[%s] [window] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
+    print(line, flush=True)
+    try:
+        target = LOG if log_path is None else Path(log_path)
+        target.parent.mkdir(parents=True, exist_ok=True)
+        with target.open("a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:  # noqa: BLE001
+        pass
+
+
+def systemctl(*args: str, timeout: int = 120) -> tuple[int, str, str]:
+    """统一封装：任何异常都转成 rc=99，绝不让 subprocess 异常冒到判定层。"""
+    try:
+        p = subprocess.run(["systemctl"] + list(args), capture_output=True, text=True,
+                           timeout=timeout)
+        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
+    except Exception as exc:  # noqa: BLE001
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def parse_systemd_time(raw: str | None) -> datetime.datetime | None:
+    """兼容两种来源的时间串，返回 naive datetime（丢弃时区缩写，本机单一时区）：
+      · systemd: 'Fri 2026-09-18 06:58:27 CST'
+      · 本脚本状态文件: '2026-09-18 08:45:00'
+    也接受 '2026-09-18T08:45' 这种 ISO 变体。
+    """
+    text = (raw or "").strip()
+    if not text or text in ("n/a", "-", "none", "None"):
+        return None
+    m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)", text)
+    if not m:
+        return None
+    clock = m.group(2) if len(m.group(2)) == 8 else m.group(2) + ":00"
+    try:
+        return datetime.datetime.strptime("%s %s" % (m.group(1), clock), "%Y-%m-%d %H:%M:%S")
+    except ValueError:
+        return None
+
+
+def jvm_started_at(service: str = SERVICE) -> datetime.datetime | None:
+    rc, out, _ = systemctl("show", "-p", "ActiveEnterTimestamp", "--value", service)
+    return parse_systemd_time(out) if rc == 0 else None
+
+
+def read_pending(path: Path | None = None) -> tuple[datetime.datetime | None, dict[str, Any] | None]:
+    """返回 (first_seen, 原始字典)。字典存在但时间解析失败时 first_seen=None ——
+    调用方必须区分「没有文件」(None, None) 与「文件坏了」(None, dict)，后者不能
+    静默当作无登记（否则补丁被吞）。
+    """
+    target = PENDING if path is None else Path(path)
+    try:
+        with target.open(encoding="utf-8") as fh:
+            data = json.load(fh)
+        if not isinstance(data, dict):
+            return None, {"_corrupt": "top-level-not-object"}
+        return parse_systemd_time(str(data.get("first_seen", ""))), data
+    except FileNotFoundError:
+        return None, None
+    except Exception as exc:  # noqa: BLE001
+        return None, {"_corrupt": "%s: %s" % (type(exc).__name__, exc)}
+
+
+def read_last_restart(path: Path | None = None) -> datetime.datetime | None:
+    target = LAST_RESTART if path is None else Path(path)
+    try:
+        return parse_systemd_time(target.read_text(encoding="utf-8"))
+    except Exception:  # noqa: BLE001
+        return None
+
+
+def decide(now: datetime.datetime, pending_ts: datetime.datetime | None,
+           jvm_ts: datetime.datetime | None, last_restart: datetime.datetime | None,
+           active: str, cooldown_days: int = COOLDOWN_DAYS,
+           pending_present: bool = True) -> tuple[str, str]:
+    """四条判定链的纯函数版本（便于本地自测，不碰系统）。
+
+    返回 (action, reason)。action 取 A_* 常量；reason 是可直接写日志的中文说明。
+    """
+    if not pending_present:
+        return A_NO_PENDING, "无 pending（本次系统更新无需重启或已处理）"
+    if pending_ts is None:
+        return A_BAD_PENDING, "pending 存在但 first_seen 无法解析 → 保守跳过，保留证据"
+    if jvm_ts is None:
+        return A_JVM_UNKNOWN, "取 JVM 启动时间失败 → 保守跳过本轮（下一窗口重试）"
+    if jvm_ts > pending_ts:
+        return A_ALREADY_APPLIED, "mcserver 已在此次补丁登记之后启动，补丁已在运行进程中生效"
+    if last_restart is not None:
+        elapsed = (now - last_restart).total_seconds()
+        if elapsed < cooldown_days * 86400:
+            return A_COOLDOWN, ("冷却中：距上次自动重启 %.2f 天（< %d 天）→ 本轮不重启，保留 pending"
+                                % (elapsed / 86400.0, cooldown_days))
+    if (active or "").strip() != "active":
+        return A_NOT_RUNNING, "mcserver 当前未运行（%s），下次启动即使用新库" % (active or "unknown")
+    return A_RESTART, "条件满足 → 会公告并重启"
+
+
+def clear_pending(reason: str) -> None:
+    if DRY_RUN:
+        log("[dry-run] 将清除 pending（%s）" % reason)
+        return
+    try:
+        PENDING.unlink()
+    except FileNotFoundError:
+        pass
+    except Exception as exc:  # noqa: BLE001
+        log("清除 pending 失败: %s: %s" % (type(exc).__name__, exc))
+    log("pending 已清除（%s）" % reason)
+
+
+def boot_evidence(restart_ts: float, log_path: Path | None = None) -> tuple[bool | None, str]:
+    """返回 (是否启动完成, 说明)。全文（尾部 BOOT_TAIL_LINES 行）扫描，
+    并要求日志文件确实已轮转为重启后的新文件。
+
+    返回 None 表示日志不可读（无法判定，调用方应继续轮询而不是判失败）。
+    """
+    path = (MC_DIR / "logs" / "latest.log") if log_path is None else Path(log_path)
+    try:
+        if path.stat().st_mtime < restart_ts - 5:
+            return False, "log-not-rotated-yet"
+        with path.open(encoding="utf-8", errors="replace") as fh:
+            lines = fh.readlines()[-BOOT_TAIL_LINES:]
+    except Exception as exc:  # noqa: BLE001
+        return None, "log-unreadable:%s" % exc
+
+    idx = None
+    for i, ln in enumerate(lines):
+        if "Starting minecraft server version" in ln:
+            idx = i                       # 取最后一个标记（本轮启动）
+    if idx is None:
+        return False, "no-starting-line"
+    for ln in lines[idx:]:
+        if "Done (" in ln:
+            return True, ln.strip()[:160]
+    return False, "started-but-not-done"
+
+
+def announce_all(dry_run: bool = DRY_RUN) -> bool:
+    """三段播报；任一段失败都继续（补丁生效优先于播报）。返回是否降级。"""
+    sys.path.insert(0, LIB_DIR)
+    try:
+        import announce_helper as helper
+        import announce_stages as stages
+    except Exception as exc:  # noqa: BLE001
+        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s" % (type(exc).__name__, exc))
+        return True
+
+    deadline = time.time() + ANNOUNCE_DEADLINE
+    degraded = False
+    for stage in STAGES:
+        try:
+            message, needle = stages.maintenance_payload(stage)
+        except Exception as exc:  # noqa: BLE001
+            log("组装 %s 文案失败: %s" % (stage, exc))
+            degraded = True
+            break
+        if dry_run:
+            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
+        else:
+            try:
+                res = helper.send_say(str(MC_DIR), message, needle)
+            except Exception as exc:  # noqa: BLE001
+                res = {"ok": False, "stage": "exception",
+                       "error": "%s: %s" % (type(exc).__name__, exc)}
+            if res.get("ok"):
+                log("%s 播报已落地: %s" % (stage, res.get("detail")))
+            else:
+                degraded = True
+                log("%s 播报失败: stage=%s err=%s response=%s"
+                    % (stage, res.get("stage"), res.get("error") or res.get("detail"),
+                       res.get("response")))
+        gap = stages.STAGE_GAPS.get(stage, 0)
+        if time.time() + gap > deadline:
+            log("已达播报硬上限（%ds），跳过剩余等待直接进入重启" % ANNOUNCE_DEADLINE)
+            break
+        if not dry_run:
+            time.sleep(gap)
+    return degraded
+
+
+def status() -> int:
+    """只读状态：不写盘、不重启。"""
+    pend_ts, pend = read_pending()
+    last = read_last_restart()
+    jvm = jvm_started_at()
+    rc, act, _ = systemctl("is-active", SERVICE)
+    now = datetime.datetime.now()
+    print("mcserver 状态      :", act or "unknown")
+    print("JVM 启动于         :", jvm)
+    print("pending            :", (pend or "（无）"))
+    print("上次自动重启        :", last or "（无记录）")
+    if pend_ts and last:
+        left = COOLDOWN_DAYS - (now - last).total_seconds() / 86400.0
+        print("冷却剩余           :", "已满足" if left <= 0 else "%.2f 天" % left)
+    action, _reason = decide(now, pend_ts, jvm, last, act,
+                             pending_present=(pend is not None))
+    futures = {
+        A_NO_PENDING: "无待重启登记 → 不重启",
+        A_BAD_PENDING: "pending 损坏 → 保守跳过（保留文件）",
+        A_JVM_UNKNOWN: "取不到 JVM 启动时间 → 保守跳过",
+        A_ALREADY_APPLIED: "进程新于补丁登记 → 清账不重启",
+        A_COOLDOWN: "冷却中 → 暂不重启",
+        A_NOT_RUNNING: "服务未运行 → 清账不重启",
+        A_RESTART: "条件满足 → 会公告并重启",
+    }
+    print("下次判定           :", futures.get(action, action))
+    return 0
+
+
+def wait_for_boot(before: datetime.datetime | None, restart_ts: float) -> tuple[bool, str, datetime.datetime | None]:
+    """轮询 is-active + ActiveEnterTimestamp + 日志证据，直到 BOOT_VERIFY_TIMEOUT。"""
+    after = None
+    detail = "not-checked"
+    ok = False
+    deadline = time.time() + BOOT_VERIFY_TIMEOUT
+    while time.time() < deadline:
+        _rc, act, _ = systemctl("is-active", SERVICE)
+        if act.strip() == "active":
+            current = jvm_started_at()
+            if current is not None and current != before:
+                after = current
+                verdict, detail = boot_evidence(restart_ts)
+                if verdict is True:
+                    ok = True
+                    break
+        time.sleep(3)
+    return ok, detail, after
+
+
+def _run_window() -> int:
+    t0 = time.time()
+    log("=== 重启窗口检查开始 DRY_RUN=%s 冷却=%d 天 ===" % (int(DRY_RUN), COOLDOWN_DAYS))
+    now = datetime.datetime.now()
+
+    pend_ts, pend = read_pending()
+    log("pending 原始登记: %r" % (pend,))
+    if pend is not None and pend_ts is not None:
+        log("pending 首次登记于 %s（累计触发 %s 次）"
+            % (pend_ts, (pend or {}).get("hits", "?")))
+
+    jvm = jvm_started_at() if pend is not None else None
+    _rc, act, _ = systemctl("is-active", SERVICE) if pend is not None else (0, "", "")
+    last = read_last_restart()
+
+    action, reason = decide(now, pend_ts, jvm, last, act, pending_present=(pend is not None))
+    log("判定: %s（%s）" % (action, reason))
+
+    if action == A_NO_PENDING:
+        return 0
+    if action in (A_BAD_PENDING, A_JVM_UNKNOWN):
+        if action == A_BAD_PENDING:
+            # 文件损坏：保留原文件供人工核查，不能 unlink（否则证据消失）
+            log("pending 文件内容: %r → 保留不动" % (pend,))
+        return 1
+    if action == A_ALREADY_APPLIED:
+        clear_pending(reason)
+        return 0
+    if action == A_COOLDOWN:
+        log("=== 结束（未重启），耗时 %.1fs ===" % (time.time() - t0))
+        return 0
+    if action == A_NOT_RUNNING:
+        clear_pending(reason)
+        return 0
+
+    before = jvm
+    degraded = announce_all()                       # 播报（失败也继续）
+
+    if DRY_RUN:
+        log("[dry-run] 条件全部满足 → 本应执行 systemctl restart %s 并复验；此处不动。degraded=%s"
+            % (SERVICE, degraded))
+        log("=== 结束（dry-run），耗时 %.1fs ===" % (time.time() - t0))
+        return 0
+
+    restart_ts = time.time()
+    log("执行 systemctl restart %s" % SERVICE)
+    rc, out, err = systemctl("restart", SERVICE, timeout=300)
+    log("restart 返回 rc=%d out=%r err=%r" % (rc, out, err))
+    if rc != 0:
+        log("!! restart 未成功（rc=%d）→ 保留 pending，下一窗口重试；补丁仍未生效" % rc)
+        return 1
+
+    ok, detail, after = wait_for_boot(before, restart_ts)
+    if ok:
+        log("重启复验 PASS: ActiveEnterTimestamp %s → %s 且日志出现启动完成行 → %s"
+            % (before, after, detail))
+        try:
+            LAST_RESTART.parent.mkdir(parents=True, exist_ok=True)
+            LAST_RESTART.write_text(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
+                                    encoding="utf-8")
+        except Exception as exc:  # noqa: BLE001
+            log("写 last-auto-restart 失败: %s: %s" % (type(exc).__name__, exc))
+        clear_pending("重启完成并复验通过")
+    else:
+        log("!! 重启复验 FAIL(在 %ds 内): %s（ActiveEnter %s → %s）→ 保留 pending，下一窗口重试"
+            % (BOOT_VERIFY_TIMEOUT, detail, before, after))
+        return 1
+    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
+    return 0
+
+
+def selftest() -> int:
+    """纯本地自测：时间解析 / 判定矩阵 / 日志证据 / pending 损坏语义。"""
+    checks: list[str] = []
+
+    def ok(cond: bool, name: str) -> None:
+        if not cond:
+            raise AssertionError(name)
+        checks.append(name)
+
+    # --- parse_systemd_time ---
+    ok(parse_systemd_time("Fri 2026-09-18 06:58:27 CST")
+       == datetime.datetime(2026, 9, 18, 6, 58, 27), "systemd 4 段格式")
+    ok(parse_systemd_time("2026-09-18 08:45:00")
+       == datetime.datetime(2026, 9, 18, 8, 45, 0), "状态文件 2 段格式")
+    ok(parse_systemd_time("2026-09-18T08:45")
+       == datetime.datetime(2026, 9, 18, 8, 45, 0), "ISO 分钟精度补秒")
+    ok(parse_systemd_time("n/a") is None, "n/a → None")
+    ok(parse_systemd_time("-") is None, "破折号 → None")
+    ok(parse_systemd_time("") is None, "空串 → None")
+    ok(parse_systemd_time("2026-13-40 99:99:99") is None, "非法日期 → None")
+    ok(parse_systemd_time("garbage") is None, "垃圾串 → None")
+
+    # --- decide 矩阵 ---
+    now = datetime.datetime(2026, 9, 18, 5, 40, 0)
+    pend = datetime.datetime(2026, 9, 18, 4, 0, 0)
+    jvm_old = datetime.datetime(2026, 9, 10, 8, 0, 0)
+    last_old = datetime.datetime(2026, 9, 1, 5, 40, 0)
+    ok(decide(now, None, None, None, "", pending_present=False)[0] == A_NO_PENDING,
+       "无 pending → no-pending")
+    ok(decide(now, None, jvm_old, last_old, "active", pending_present=True)[0] == A_BAD_PENDING,
+       "pending 时间坏 → bad-pending")
+    ok(decide(now, pend, None, last_old, "active")[0] == A_JVM_UNKNOWN,
+       "JVM 时间缺失 → jvm-unknown")
+    ok(decide(now, pend, datetime.datetime(2026, 9, 18, 4, 30), last_old, "active")[0]
+       == A_ALREADY_APPLIED, "JVM 新于 pending → already-applied")
+    ok(decide(now, pend, jvm_old, datetime.datetime(2026, 9, 15, 5, 40), "active")[0]
+       == A_COOLDOWN, "7 天内 → cooldown")
+    ok(decide(now, pend, jvm_old, datetime.datetime(2026, 9, 11, 5, 40), "active")[0]
+       == A_RESTART, "恰好 7 天 → restart")
+    ok(decide(now, pend, jvm_old, last_old, "inactive")[0] == A_NOT_RUNNING,
+       "未运行 → not-running")
+    ok(decide(now, pend, jvm_old, None, "active")[0] == A_RESTART,
+       "无上次记录 → restart")
+    ok(decide(now, pend, jvm_old, last_old, "active")[0] == A_RESTART,
+       "全部满足 → restart")
+
+    # --- pending 读取语义 ---
+    with tempfile.TemporaryDirectory(prefix="restart-window-") as td:
+        root = Path(td)
+        missing_ts, missing = read_pending(root / "nope.json")
+        ok(missing_ts is None and missing is None, "缺文件 → (None, None)")
+        bad = root / "bad.json"
+        bad.write_text("{oops", encoding="utf-8")
+        bad_ts, bad_data = read_pending(bad)
+        ok(bad_ts is None and isinstance(bad_data, dict) and "_corrupt" in bad_data,
+           "坏 JSON → (None, dict._corrupt)")
+
+        # --- boot_evidence：日志未轮转 ---
+        logf = root / "latest.log"
+        logf.write_text("[12:00:00] [Server thread/INFO]: Starting minecraft server version 26.2\n"
+                        "[12:00:20] [Server thread/INFO]: Done (12.3s)! For help, type \"help\"\n",
+                        encoding="utf-8")
+        old_mtime = time.time() - 3600
+        os.utime(logf, (old_mtime, old_mtime))
+        verdict, detail = boot_evidence(time.time(), logf)
+        ok(verdict is False and detail == "log-not-rotated-yet", "旧日志 → log-not-rotated-yet")
+
+        # --- 轮转后：标记 + Done ---
+        os.utime(logf, None)
+        verdict, detail = boot_evidence(time.time() - 5, logf)
+        ok(verdict is True and "Done (" in detail, "新日志含 Starting+Done → PASS")
+
+        # --- 只有 Starting 没有 Done ---
+        logf.write_text("[12:00:00] [Server thread/INFO]: Starting minecraft server version 26.2\n",
+                        encoding="utf-8")
+        verdict, detail = boot_evidence(time.time() - 5, logf)
+        ok(verdict is False and detail == "started-but-not-done", "缺 Done → started-but-not-done")
+
+        # --- 没有 Starting ---
+        logf.write_text("[12:00:00] [Server thread/INFO]: Preparing level \"world\"\n",
+                        encoding="utf-8")
+        verdict, detail = boot_evidence(time.time() - 5, logf)
+        ok(verdict is False and detail == "no-starting-line", "缺 Starting → no-starting-line")
+
+        # --- 多个 Starting：必须用最后一个标记之后的 Done ---
+        logf.write_text(
+            "Starting minecraft server version 26.1\nDone (1.0s)!\n"
+            "Starting minecraft server version 26.2\n",
+            encoding="utf-8")
+        verdict, detail = boot_evidence(time.time() - 5, logf)
+        ok(verdict is False and detail == "started-but-not-done",
+           "最后一个 Starting 后无 Done → 不算完成")
+
+        # --- 日志不可读 ---
+        verdict, detail = boot_evidence(time.time() - 5, root / "no-such.log")
+        ok(verdict is None and detail.startswith("log-unreadable:"), "不可读 → None+说明")
+
+    print("[window selftest] %d/%d PASS" % (len(checks), len(checks)))
+    return 0
+
+
+def main(argv: list[str] | None = None) -> int:
+    args = list(sys.argv[1:] if argv is None else argv)
+    if "--selftest" in args:
+        return selftest()
+    if "-h" in args or "--help" in args:
+        print(__doc__)
+        return 0
+    if "--status" in args:
+        return status()
+    return _run_window()
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/needrestart-hook-mcserver.py
+++ b/needrestart-hook-mcserver.py
@@ -1,6 +1,251 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement needrestart-hook-mcserver.py."""
+"""needrestart 重启拦截器 —— 系统安全更新自动重启 mcserver 之前，先向全服播报。
+
+部署位置（**文件名必须等于完整服务名**，见 needrestart 3.6 `restart_cmd()`）：
+    /etc/needrestart/restart.d/mcserver.service      chmod 755 root:root
+调用约定：needrestart 以 `system(<脚本绝对路径>)` 调用，**不传任何参数**；
+          脚本本身与目标服务一一对应（与发行版自带的 restart.d/dbus.service 同理）。
+
+背景（2026-09-16 复盘）
+  Ubuntu 24.04 起 needrestart 在 APT 钩子内以 'a'（自动）模式重启「仍在使用旧库的
+  运行中服务」，mcserver 不在 `$nrconf{override_rc}` 名单内 ⇒ 每逢「真的有包升级」的
+  日子（09-12 / 09-16 实测两次），清晨 06:00~07:00 窗口内 mcserver 被无预警重启，
+  在线玩家收到 “Server closed” 被直接踢出。该路径完全绕开公告链路（规则0.25）。
+  服主 2026-09-16 裁定：**重启本身保留**（安全补丁必须真正生效），但**重启前必须发公告**。
+
+设计要点
+  1. 公告为「尽力而为」——任何一步失败都不阻止重启（补丁生效优先于播报）。
+  2. 三段式 T-2min / T-1min / T-10s，文案与配色取 announce_stages.py（单一事实源，
+     与人工公告 announce.py 逐字节同源，规则0.24 重启维护类=整条红 §c）。
+  3. 重启后复验生效（规则0.20#4）：轮询 `systemctl is-active` + 日志出现新的 `Done (`。
+  4. 全链路超时（规则0.15）：统一 deadline 硬上限；发包 socket 12s、日志回读有界。
+  5. 干跑：环境变量 MC_RESTART_DRY_RUN=1 → 只组装并打印文案，不发包、不重启。
+  6. 零凭据落盘：RCON 口令由 announce_helper 在**本机内存**读 server.properties，
+     不落盘、不回显、不出机、不进 argv（规则0.8 / 0.24 凭据铁律）。
+
+与 v2 拦截器的关系
+  本文件是 v1 形态：apt 调用即播报 + 重启。B-128（2026-09-18）之后生产默认部署的是
+  v2（`mcserver-restart-guard.py`，只登记 pending，重启交给 05:40 窗口）；本文件保留
+  作为「窗口机制失效时」的兜底与历史参照，两者不要同时装到 restart.d/。
+  本地自测：`python needrestart-hook-mcserver.py --selftest`（不联网、不重启）。
+"""
+import datetime
+import os
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import time
+from pathlib import Path
+
+MC_DIR = "/data/mcserver"
+LIB_DIR = "/opt/mcserver"
+SERVICE = "mcserver"
+LOG = MC_DIR + "/logs/needrestart-restart.log"
+
+# 播报阶段顺序（与 announce_stages.STAGE_GAPS 配套）
+STAGES = ("2min", "1min", "10s")
+
+# 播报阶段硬上限（秒）：超时则放弃剩余等待/播报，直接进入重启，杜绝无限阻塞
+ANNOUNCE_DEADLINE = 300
+# 重启后复验上限（秒）
+BOOT_VERIFY_TIMEOUT = 240
+# v1 判据的日志回读行数（v2 已改为 5000 行并加轮转检查，见 restart-window.py）
+BOOT_TAIL_LINES = 400
+
+DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
+
+
+def log(msg: str, log_path: str | None = None) -> None:
+    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+    line = "[%s] %s" % (stamp, msg)
+    print(line, flush=True)
+    try:
+        with open(LOG if log_path is None else log_path, "a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:  # noqa: BLE001 - 日志失败不得阻断
+        pass
+
+
+def last_boot_state(log_path: str | None = None) -> tuple[bool | None, str]:
+    """返回 (是否启动完成, 说明)。
+
+    用于重启后判据：最新的 'Starting minecraft server version' 之后若出现 'Done ('，
+    即认为本轮启动完成（比按文件偏移读更抗日志轮转）。
+    返回 None 表示日志不可读（无法判定）。
+    """
+    path = (MC_DIR + "/logs/latest.log") if log_path is None else log_path
+    try:
+        with open(path, encoding="utf-8", errors="replace") as fh:
+            lines = fh.readlines()[-BOOT_TAIL_LINES:]
+    except Exception as exc:  # noqa: BLE001
+        return None, "log-unreadable:%s" % exc
+    start_idx = None
+    for i, ln in enumerate(lines):
+        if "Starting minecraft server version" in ln:
+            start_idx = i
+    if start_idx is None:
+        return False, "no-starting-line"
+    for ln in lines[start_idx:]:
+        if "Done (" in ln:
+            return True, ln.strip()[:160]
+    return False, "started-but-not-done"
+
+
+def systemctl(*args: str, timeout: int = 120) -> tuple[int, str, str]:
+    try:
+        p = subprocess.run(["systemctl"] + list(args), capture_output=True,
+                           text=True, timeout=timeout)
+        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
+    except Exception as exc:  # noqa: BLE001
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def announce_all(dry_run: bool = DRY_RUN) -> bool:
+    """三段式播报。返回是否有任意一段失败（失败也继续，不阻断重启）。"""
+    sys.path.insert(0, LIB_DIR)
+    try:
+        import announce_helper as helper
+        import announce_stages as stages
+    except Exception as exc:  # noqa: BLE001
+        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s" % (type(exc).__name__, exc))
+        return True
+
+    deadline = time.time() + ANNOUNCE_DEADLINE
+    degraded = False
+    for stage in STAGES:
+        try:
+            message, needle = stages.maintenance_payload(stage)
+        except Exception as exc:  # noqa: BLE001
+            log("组装 %s 文案失败: %s" % (stage, exc))
+            degraded = True
+            break
+
+        if dry_run:
+            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
+            continue
+
+        try:
+            res = helper.send_say(MC_DIR, message, needle)
+        except Exception as exc:  # noqa: BLE001
+            res = {"ok": False, "stage": "exception",
+                   "error": "%s: %s" % (type(exc).__name__, exc)}
+        if res.get("ok"):
+            log("%s 播报已落地: %s" % (stage, res.get("detail")))
+        else:
+            degraded = True
+            log("%s 播报失败: stage=%s err=%s response=%s"
+                % (stage, res.get("stage"), res.get("error") or res.get("detail"),
+                   res.get("response")))
+        gap = stages.STAGE_GAPS.get(stage, 0)
+        if time.time() + gap > deadline:
+            log("已达播报硬上限（%ds），跳过剩余等待，直接进入重启" % ANNOUNCE_DEADLINE)
+            break
+        time.sleep(gap)
+    return degraded
+
+
+def wait_for_boot() -> tuple[bool, str]:
+    """复验：is-active=active 且日志出现新的 Done(。返回 (ok, detail)。"""
+    ok, detail = False, "not-checked"
+    deadline = time.time() + BOOT_VERIFY_TIMEOUT
+    while time.time() < deadline:
+        _rc, act_out, _ = systemctl("is-active", SERVICE)
+        if act_out.strip() == "active":
+            ok, detail = last_boot_state()
+            if ok is True:
+                break
+        time.sleep(3)
+    return ok, detail
+
+
+def selftest() -> int:
+    """纯本地自测：日志判据矩阵（不触碰 systemctl / announce）。"""
+    checks: list[str] = []
+
+    def ok(cond: bool, name: str) -> None:
+        if not cond:
+            raise AssertionError(name)
+        checks.append(name)
+
+    with tempfile.TemporaryDirectory(prefix="needrestart-hook-") as td:
+        path = os.path.join(td, "latest.log")
+
+        def write(text: str) -> None:
+            with open(path, "w", encoding="utf-8") as fh:
+                fh.write(text)
+
+        write("Starting minecraft server version 26.2\n"
+              "Done (12.345s)! For help, type \"help\"\n")
+        verdict, detail = last_boot_state(path)
+        ok(verdict is True and "Done (" in detail, "Starting+Done → PASS")
+
+        write("Starting minecraft server version 26.2\n")
+        ok(last_boot_state(path) == (False, "started-but-not-done"), "缺 Done")
+
+        write("Preparing level \"world\"\n")
+        ok(last_boot_state(path) == (False, "no-starting-line"), "缺 Starting")
+
+        write("Starting minecraft server version 26.1\nDone (1.0s)!\n"
+              "Starting minecraft server version 26.2\n")
+        ok(last_boot_state(path) == (False, "started-but-not-done"),
+           "最后一个 Starting 之后才认 Done")
+
+        verdict, detail = last_boot_state(os.path.join(td, "missing.log"))
+        ok(verdict is None and detail.startswith("log-unreadable:"), "不可读 → None")
+
+        # 尾部 400 行窗口：把 Starting+Done 推到窗口之外，只能看到新行 → no-starting-line
+        write("Starting minecraft server version 26.2\nDone (1.0s)!\n"
+              + ("[12:00:00] [Server thread/INFO]: tick\n" * 500))
+        ok(last_boot_state(path) == (False, "no-starting-line"),
+           "超出尾部窗口 → no-starting-line")
+
+    print("[needrestart-hook selftest] %d/%d PASS" % (len(checks), len(checks)))
+    return 0
+
+
+def main() -> int:
+    t0 = time.time()
+    log("=== needrestart 请求重启 %s（系统安全更新后自动重启）DRY_RUN=%s ===" % (SERVICE, int(DRY_RUN)))
+    try:
+        before_act, before_out, _ = systemctl("is-active", SERVICE)
+        log("重启前状态: is-active rc=%d out=%r" % (before_act, before_out))
+    except Exception:  # noqa: BLE001
+        pass
+
+    degraded = False
+    try:
+        degraded = announce_all()
+    except Exception as exc:            # 播报任何异常都不得阻止重启
+        degraded = True
+        log("播报阶段异常（不阻断重启）: %s: %s" % (type(exc).__name__, exc))
+
+    if DRY_RUN:
+        log("[dry-run] 不执行 systemctl restart，退出。degraded=%s" % degraded)
+        return 0
+
+    log("执行 systemctl restart %s" % SERVICE)
+    rc, out, err = systemctl("restart", SERVICE, timeout=300)
+    log("restart 返回 rc=%d out=%r err=%r" % (rc, out, err))
+    if rc != 0:
+        log("!! restart 未成功（rc=%d）—— 需人工核查；补丁可能未生效" % rc)
+        return 1
+
+    ok, detail = wait_for_boot()
+    if ok:
+        log("重启复验 PASS: is-active=active 且日志出现启动完成行 → %s" % detail)
+    else:
+        log("!! 重启复验 FAIL(在 %ds 内): is-active 与 Done( 判据未同时满足: %s"
+            % (BOOT_VERIFY_TIMEOUT, detail))
+    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
+    return 0
+
+
+if __name__ == "__main__":
+    args = sys.argv[1:]
+    if args and args[0] in ("-h", "--help"):
+        print(__doc__)
+        raise SystemExit(0)
+    if args and args[0] == "--selftest":
+        raise SystemExit(selftest())
+    sys.exit(main())
--- a/p1-mga-supervise.py
+++ b/p1-mga-supervise.py
@@ -1,6 +1,797 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement p1-mga-supervise.py."""
+"""B-141 P1 玩法启用（《建筑大师》子服 mg-a 上物理机）· 只读监督校验器
+
+用途
+    把执行方案 `P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md` 的 §6 分步判据
+    固化成"可重放命令 + 输出特征"，供服主/监督会话随时抽查（规则0.27 抽查制）。
+
+性质（重要）
+    * 全程只读：仅 ssh 执行 is-active / grep / ls / stat / sha256sum / ss / systemd-analyze verify
+      —— 不写服务器、不 reload、不启停任何服务（规则0.6 / 0.9 / 0.14）。
+    * 零凭据回显：RCON 口令、Velocity secret 一律只输出"是否一致/是否已设置"，
+      绝不打印原文（规则0.8）。
+    * 远端脚本经 stdin 喂给 `bash -s`，发送前统一归一化为 LF（Windows CRLF 会把
+      `for ... do\\r` 变成语法错误，见 2026-09-19 落坑记录）。
+
+判定语义
+    PASS    已具备且与判据一致
+    FAIL    已存在但与判据不符（**这是要停手的问题**）
+    PENDING 该步尚未执行（产物不存在）——执行中的正常状态，不是错误
+    WARN    能跑但需人确认
+    MANUAL  必须人工/OP 实测（如 §5.2 G1~G8 灰度清单、S6 的四项区块普查）
+    INFO    仅作基线记录，不参与判定
+
+用法
+    python p1-mga-supervise.py                 # 全量（事前门 + 事前步 + 事后步）
+    python p1-mga-supervise.py --phase pre     # 只跑事前（开工前自检）
+    python p1-mga-supervise.py --phase post    # 只跑事后（销账前自检）
+    python p1-mga-supervise.py --json          # 机器可读输出
+    python p1-mga-supervise.py --selftest      # 纯本地逻辑自测（不 SSH）
+
+退出码
+    0 = 无 FAIL（可能含 PENDING/MANUAL）
+    1 = 有 FAIL
+    2 = SSH 连不上（无法判定）
+"""
+from __future__ import annotations
+
+import argparse
+import json
+import os
+import re
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+
+ROOT = os.path.dirname(os.path.abspath(__file__))
+
+# ---- 目标机（凭据不在此文件：ssh 走公钥，实测 panel_config.json 的 SSH 口令非认证手段 [E33]）----
+PHY = "root@43.226.129.88"
+TEST_HOST = "rack2.rainplay.cn"
+TEST_PORT = "20858"
+
+# ---- 方案内已核准的指纹/常量（改这里 = 改判据，须同步方案与 CHANGELOG）----
+CARRIER_SHA256 = "a8c9140c3075bd7c04973e9cdc491b21bfe6bad472b674ef932a4ae0fec19629"  # S4/V6
+# 0.1.9 部署件指纹（B-141 / 判据 V1，回滚目标值）
+JAR_SHA256 = "9d0f1a0ceb5b71f998a2729cdaf2ee8483639b07a9c5c4e964109aa4bae42864"
+# 已登记的 mg-a 插件 jar 指纹（改版本 = 改判据，须同步方案/变更单与 CHANGELOG）
+# ⚠️ 2026-09-19 20:1x 修：旧写法把 0.1.9 写死在命令里，B-144 换成 0.2.0 后误报"jar 未落位"（假 PENDING）。
+# 现改为"按版本识别 + 指纹比对"，并把未登记指纹判为 FAIL（防"来源不明的新 jar 混入"）。
+KNOWN_JARS = {
+    "TaleTownBuildBattle-0.1.9.jar": JAR_SHA256,                                        # B-141 部署件（V1）
+    "TaleTownBuildBattle-0.2.0.jar": "941d1196062add7ccc1f321bd57aaf5c0f47400b9d6b791336d18c7fd4e7d0a4",  # B-144 部署件
+}
+MG = "/data/mcserver/instances/mg-a"
+MAIN_WL_SENTINEL = 243          # 主服白名单规模（2026-09-19 实测）——mg-a 绝不等于它（灰度铁律）
+PLOT_HEIGHT_EXPECT = 35         # 服主 2026-09-19 复裁（相对格心语义，F-4）
+EXPECT_AFFINITY = "20-21"       # registry：E 核 20-21（C2 禁混绑）
+EXPECT_APC = "2"                # 与 affinity 项数配对（规则0.22 速查表）
+STALE_115_MAX = 0               # 方案内不应再有"建议显式写 115"的残留（服主已复裁 35）
+
+SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
+            "-o", "StrictHostKeyChecking=accept-new"]
+
+
+def ssh(target: str, script: str, port: str | None = None,
+        timeout: int = 90) -> tuple[int, str]:
+    """执行远程只读脚本（脚本经 stdin 传入，避免引号地狱）。超时硬约束见规则0.15。
+
+    必须走字节流：Windows 下 text=True 会把 stdin 的 \\n 再翻译回 \\r\\n，
+    远端 bash 会崩在 `do\\r`。发送前显式归一化换行为 LF。
+    """
+    stdin_bytes = script.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
+    argv = ["ssh", *SSH_OPTS]
+    if port:
+        argv += ["-p", port]
+    argv += [target, "bash -s"]
+    try:
+        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
+                                stderr=subprocess.STDOUT, shell=False)
+        stdout_bytes, _ = proc.communicate(stdin_bytes, timeout=timeout)
+        return proc.returncode, (stdout_bytes or b"").decode("utf-8", "replace")
+    except subprocess.TimeoutExpired:
+        return 124, f"TIMEOUT after {timeout}s"
+    except FileNotFoundError:
+        return 127, "ssh 不可用"
+    except Exception as exc:  # noqa: BLE001
+        return 99, f"{type(exc).__name__}: {exc}"
+
+
+class Report:
+    """收集 (level, id, title, detail) 并按严重度稳定排序输出。"""
+
+    LEVELS = ("FAIL", "WARN", "PENDING", "PASS", "MANUAL", "INFO")
+    ORDER = {"FAIL": 0, "WARN": 1, "PENDING": 2, "PASS": 3, "MANUAL": 4, "INFO": 5}
+    ICON = {"PASS": "[PASS]", "FAIL": "[FAIL]", "PENDING": "[--  ]", "WARN": "[WARN]",
+            "MANUAL": "[人验]", "INFO": "[INFO]"}
+
+    def __init__(self) -> None:
+        self.rows: list[tuple[str, str, str, str]] = []
+
+    def add(self, level: str, cid: str, title: str, detail: str = "") -> None:
+        self.rows.append((level, cid, title, detail))
+
+    def count(self, level: str) -> int:
+        return sum(1 for row in self.rows if row[0] == level)
+
+    def summary(self) -> dict[str, int]:
+        return {level: self.count(level) for level in self.LEVELS}
+
+    def sorted_rows(self) -> list[tuple[str, str, str, str]]:
+        return sorted(self.rows, key=lambda r: (self.ORDER.get(r[0], 9), r[1]))
+
+    def emit(self, as_json: bool = False) -> int:
+        rows = self.sorted_rows()
+        if as_json:
+            payload = {
+                "rows": [{"level": l, "id": i, "title": t, "detail": d}
+                         for l, i, t, d in rows],
+                "summary": self.summary(),
+            }
+            print(json.dumps(payload, ensure_ascii=False, indent=1))
+        else:
+            for level, cid, title, detail in rows:
+                line = f"{self.ICON.get(level, level)} {cid:<6} {title}"
+                if detail:
+                    line += f"  —— {detail}"
+                print(line)
+            print()
+            print(f"合计: PASS={self.count('PASS')}  FAIL={self.count('FAIL')}  "
+                  f"WARN={self.count('WARN')}  PENDING={self.count('PENDING')}  "
+                  f"MANUAL={self.count('MANUAL')}")
+        return 1 if self.count("FAIL") else 0
+
+
+def kv(text: str) -> dict[str, str]:
+    """解析远端 `KEY=VALUE` 行；忽略缩进行（避免把脚本/日志内容误当键值）。"""
+    out: dict[str, str] = {}
+    for line in text.splitlines():
+        if "=" in line and not line.startswith((" ", "\t")):
+            key, _, value = line.partition("=")
+            out[key.strip()] = value.strip()
+    return out
+
+
+def to_int(raw: str | None, default: int = 0) -> int:
+    """远端值可能是 NA/空串/带引号；任何异常都回落到默认值。"""
+    try:
+        return int(str(raw).strip().strip("\"'"))
+    except (TypeError, ValueError):
+        return default
+
+
+def jar_verdict(filename: str, sha: str,
+                known: dict[str, str] | None = None,
+                fallback: str = JAR_SHA256) -> tuple[str, str, str]:
+    """S5：按「文件名 → 登记指纹」判定，返回 (level, title, detail)。
+
+    未登记指纹一律 FAIL：B-144 换版本后曾因写死 0.1.9 而误报 PENDING，
+    反过来也要防「来源不明的新 jar」被静默放行。
+    """
+    table = KNOWN_JARS if known is None else known
+    if filename in ("none", "") or not sha or sha == "NA":
+        return "PENDING", "mg-a 插件 jar 未落位", ""
+    expected = table.get(filename)
+    if expected and sha == expected:
+        return "PASS", f"插件 jar {filename} 指纹 == 登记值", sha[:16] + "…"
+    if sha in table.values():
+        return ("WARN", f"jar 指纹命中已登记版本，但文件名 {filename} 对不上 ⇒ 核对版本号是否写错",
+                sha[:16] + "…")
+    return ("FAIL", f"插件 jar {filename} 指纹未登记 ⇒ 停手核对来源与变更单",
+            sha[:16] + "…；回滚目标（0.1.9）= " + fallback[:16] + "…")
+
+
+def unit_verdict(d: dict[str, str]) -> list[tuple[str, str, str]]:
+    """S7：mc-mg-a.service 五项合规判定，返回 [(level, title, detail), ...]。"""
+    rows: list[tuple[str, str, str]] = []
+    affinity = d.get("UNIT_AFFINITY", "")
+    apc, apc_n = d.get("UNIT_APC"), d.get("UNIT_APC_N")
+    gc, gc_roll = d.get("UNIT_GC"), d.get("UNIT_GCROLL")
+    heapdump = d.get("UNIT_HEAPDUMP")
+    if affinity != EXPECT_AFFINITY:
+        rows.append(("FAIL", f"CPUAffinity={affinity!r} ≠ {EXPECT_AFFINITY}"
+                             "（规则0.22：空格=仅两核且跨核语义）", ""))
+    elif apc != EXPECT_APC or apc_n != "1":
+        rows.append(("FAIL", f"APC={apc} 次数={apc_n}（须与 affinity 项数配对）", ""))
+    elif gc != "1" or gc_roll != "1":
+        rows.append(("FAIL", f"GC 日志写法不符（Xlog:gc×{gc}, 滚动上限×{gc_roll}）", ""))
+    elif heapdump != "0":
+        rows.append(("FAIL", "unit 含 HeapDumpOnOutOfMemoryError（方案判据要求 =0）", ""))
+    else:
+        rows.append(("PASS", "unit 五项合规",
+                     f"affinity={affinity} APC={apc} 堆={d.get('UNIT_HEAP')} "
+                     f"instance标记={d.get('UNIT_INST')} 载体={d.get('UNIT_CARRIER')}"))
+    if d.get("UNIT_HEAP") != "-Xmx4G":
+        rows.append(("FAIL", f"堆 {d.get('UNIT_HEAP')} ≠ 4G（规则0.22 玩法槽=4G）", ""))
+    verify_lines = d.get("UNIT_VERIFY_LINES", "NA")
+    if verify_lines not in ("0", "NA", ""):
+        head = d.get("UNIT_VERIFY_HEAD", "")
+        if "not found" in head:
+            rows.append(("WARN", "systemd-analyze verify 报未找到（环境路径）", head[:120]))
+        else:
+            rows.append(("FAIL", f"systemd-analyze verify 有 {verify_lines} 行输出（判据=无输出）",
+                         head[:160]))
+    return rows
+
+
+def properties_mismatches(d: dict[str, str]) -> list[str]:
+    """S8：mg-a server.properties 的 12 项判据；返回可读的差异列表。"""
+    expected = {
+        "SP_white-list": "true", "SP_enforce-whitelist": "true", "SP_online-mode": "false",
+        "SP_server-ip": "127.0.0.1", "SP_server-port": "25569", "SP_enable-rcon": "true",
+        "SP_rcon.port": "25578", "SP_rcon.ip": "127.0.0.1", "SP_generate-structures": "false",
+        "SP_level-name": "world", "SP_view-distance": "8", "SP_max-players": "12",
+    }
+    return [f"{key[3:]}={d.get(key)!r}≠{value}"
+            for key, value in expected.items()
+            if (d.get(key) or "").strip() != value]
+
+
+def whitelist_verdict(raw: str | None) -> tuple[str, str, str]:
+    """S8 白名单规模：缺失/空表是硬 FAIL，接近主服规模按灰度铁律判 FAIL。"""
+    if raw is None:
+        return "FAIL", "mg-a whitelist.json 缺失 ⇒ L1 硬闸不存在（灰度铁律）", ""
+    count = to_int(raw, -1)
+    if count < 0:
+        return "FAIL", f"mg-a whitelist.json 无法解析: {raw!r}", ""
+    if count == 0:
+        return "FAIL", "mg-a whitelist.json 空表 ⇒ 谁都进不去（G1/G4/G5 不可达）", ""
+    if count > 3:
+        level = "FAIL" if count >= MAIN_WL_SENTINEL else "WARN"
+        return level, f"mg-a 白名单 {count} 条（灰度期应 ≤3）", \
+            ("疑似照搬主服名单" if count >= MAIN_WL_SENTINEL else "")
+    return "PASS", f"mg-a 白名单 {count} 条（≤3）", "非白名单账号须实测被拒 = G2 核心判据"
+
+
+# ------------------------------------------------------------------ 事前门（本地）
+def gate_checks(rep: Report) -> None:
+    dm = os.path.join(ROOT, "_demands", "B-141")
+    if os.path.isdir(dm):
+        files = sorted(os.listdir(dm))
+        need = [f for f in files if f[:2] in ("01", "02", "03", "04", "05")]
+        if len(need) >= 5:
+            rep.add("PASS", "G-1", "证据包 _demands/B-141 就位（01~05）", ",".join(need))
+        else:
+            rep.add("FAIL", "G-1", "证据包文件不齐", f"只有 {files}")
+    else:
+        rep.add("FAIL", "G-1", "证据包 _demands/B-141 不存在 ⇒ 写锁会被门禁拒发（rc=3）",
+                "cp -r _demands/_TEMPLATE _demands/B-141 后填 01~05（含预测列）")
+
+    gate = os.path.join(ROOT, "demand-gate.py")
+    if not os.path.exists(gate):
+        rep.add("WARN", "G-2", "demand-gate.py 不在本目录（无法复核门禁结论）",
+                "如为拆分后的独立工具，请在主仓根目录执行本检查")
+    else:
+        rc, out = 0, ""
+        try:
+            proc = subprocess.run([sys.executable, gate, "--demand", "B-141",
+                                   "--stage", "pre-exec"],
+                                  capture_output=True, text=True, encoding="utf-8",
+                                  errors="replace", cwd=ROOT, timeout=120)
+            rc, out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
+        except Exception as exc:  # noqa: BLE001
+            rc, out = 99, str(exc)
+        if rc == 0:
+            rep.add("PASS", "G-2", "demand-gate B-141 pre-exec 通过")
+        else:
+            rep.add("FAIL", "G-2", f"demand-gate B-141 pre-exec rc={rc}（门禁不过）",
+                    out.strip().splitlines()[0] if out.strip() else "")
+
+    board = os.path.join(ROOT, "BATCH_BOARD.md")
+    text = _read_text(board) or ""
+    match = re.search(r"^### .*B-141.*$", text, re.M)
+    head = match.group(0) if match else "(未找到 B-141 卡)"
+    if "待服主批准" in head or "未执行" in head:
+        rep.add("WARN", "G-3", "看板 B-141 仍标『待批准/未执行』", head[:120])
+    else:
+        rep.add("PASS", "G-3", "看板 B-141 状态非『待批准』", head[:120])
+
+    registry = _read_text(os.path.join(ROOT, "PLUGIN_COMMAND_REGISTRY.md")) or ""
+    if "TaleTownBuildBattle" in registry and "§1.6d" in registry:
+        rep.add("PASS", "G-4", "规则0.5 前置：/ttbb 已登记注册表 §1.6d")
+    else:
+        rep.add("FAIL", "G-4", "命令注册表缺 /ttbb ⇒ 禁止部署（规则0.5）")
+
+    plan = _read_text(os.path.join(
+        ROOT, "P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md")) or ""
+    stale = len(re.findall(r"建议显式写\s*\*{0,2}115", plan))
+    if stale > STALE_115_MAX:
+        rep.add("FAIL", "G-5", f"方案内仍有 {stale} 处『建议显式写 115』残留（服主已复裁 35）",
+                "照抄会写出 Y194 上限 > 墙顶 121 ⇒ 公平闸失效")
+    else:
+        rep.add("PASS", "G-5", "方案内无 115 残留")
+
+    changelog = _read_text(os.path.join(ROOT, "CHANGELOG.md"), 400_000) or ""
+    rep.add("PASS" if "B-141" in changelog else "PENDING", "G-6",
+            "CHANGELOG 已见 B-141 条目" if "B-141" in changelog else "CHANGELOG 尚无 B-141 执行条目")
+
+
+def _read_text(path: str, limit: int | None = None) -> str | None:
+    if not os.path.exists(path):
+        return None
+    try:
+        with open(path, encoding="utf-8", errors="replace") as fh:
+            return fh.read() if limit is None else fh.read(limit)
+    except OSError:
+        return None
+
+
+# ------------------------------------------------------------------ 事前步（物理机）
+PRE_SCRIPT = r"""
+MG=/data/mcserver/instances/mg-a
+echo "HOST=$(hostname)"
+echo "NOW=$(date '+%F %T')"
+echo "MC_ACTIVE=$(systemctl is-active mcserver 2>&1)"
+echo "MC_ENTER=$(systemctl show mcserver -p ActiveEnterTimestamp --value 2>&1)"
+echo "MC_ERR=$(grep -c ERROR /data/mcserver/logs/latest.log 2>/dev/null || echo NA)"
+echo "LOAD=$(cut -d' ' -f1-3 /proc/loadavg)"
+echo "MEMAVAIL=$(free -g | awk '/^Mem:/{print $7}')"
+echo "DISKAVAIL=$(df -h /data | awk 'NR==2{print $4}')"
+echo "BAK_V=$(ls -1 /data/velocity/velocity.toml.bak.B141-* 2>/dev/null | wc -l)"
+echo "BAK_S=$(ls -1 /data/mcserver/server.properties.bak.B141-* 2>/dev/null | wc -l)"
+echo "BAK_V_SZ=$(stat -c%s $(ls -1t /data/velocity/velocity.toml.bak.B141-* 2>/dev/null | head -1) 2>/dev/null || echo NA)"
+echo "BAK_S_SZ=$(stat -c%s $(ls -1t /data/mcserver/server.properties.bak.B141-* 2>/dev/null | head -1) 2>/dev/null || echo NA)"
+for d in plugins config logs world; do
+  if [ -d "$MG/$d" ]; then echo "DIR_$d=yes"; else echo "DIR_$d=no"; fi
+done
+echo "CARRIER=$(sha256sum /data/mcserver/paper-26.2-119.jar 2>/dev/null | cut -c1-64 || echo NA)"
+JARF=$(ls -1 $MG/plugins/TaleTownBuildBattle-*.jar 2>/dev/null | head -1)
+echo "JAR_NAME=$(basename ${JARF:-none})"
+echo "JAR=$(sha256sum ${JARF:-/dev/null} 2>/dev/null | cut -c1-64)"
+echo "EULA=$(grep -c '^eula=true' $MG/eula.txt 2>/dev/null || echo 0)"
+RA=$(ls -1 $MG/world/region/r.13.-70.mca 2>/dev/null)
+RB=$(ls -1 $MG/world/dimensions/minecraft/overworld/region/r.13.-70.mca 2>/dev/null)
+echo "REGION_PLAIN=${RA:-none}"
+echo "REGION_DIM=${RB:-none}"
+echo "REGION_SZ=$(stat -c%s ${RB:-$RA} 2>/dev/null || echo NA)"
+UNIT=/etc/systemd/system/mc-mg-a.service
+if [ -f "$UNIT" ]; then
+  echo "UNIT=yes"
+  echo "UNIT_AFFINITY=$(grep -E '^CPUAffinity=' $UNIT | head -1 | cut -d= -f2-)"
+  echo "UNIT_APC_N=$(grep -c 'ActiveProcessorCount' $UNIT)"
+  echo "UNIT_APC=$(grep -oE 'ActiveProcessorCount=[0-9]+' $UNIT | head -1 | cut -d= -f2)"
+  echo "UNIT_GC=$(grep -c 'Xlog:gc' $UNIT)"
+  echo "UNIT_GCROLL=$(grep -c 'filecount=.*filesize=' $UNIT)"
+  echo "UNIT_HEAPDUMP=$(grep -cE 'HeapDumpOnOutOfMemoryError' $UNIT)"
+  echo "UNIT_HEAP=$(grep -oE '\-Xmx[0-9]+[Gg]' $UNIT | head -1)"
+  echo "UNIT_INST=$(grep -c -- '-Dtaletown.instance=mg-a' $UNIT)"
+  echo "UNIT_CARRIER=$(grep -c 'paper-26.2-119.jar' $UNIT)"
+  echo "UNIT_VERIFY_LINES=$(systemd-analyze verify mc-mg-a.service 2>&1 | wc -l)"
+  echo "UNIT_VERIFY_HEAD=$(systemd-analyze verify mc-mg-a.service 2>&1 | head -2 | tr '\n' '/' )"
+else
+  echo "UNIT=no"
+fi
+SP=$MG/server.properties
+if [ -f "$SP" ]; then
+  echo "SP=yes"
+  for k in white-list enforce-whitelist online-mode server-ip server-port rcon.port rcon.ip rcon.password \
+           generate-structures level-type level-name view-distance max-players enable-rcon; do
+    v=$(grep -E "^$k=" "$SP" | head -1 | cut -d= -f2-)
+    if [ "$k" = "rcon.password" ]; then
+      if [ -n "$v" ]; then echo "SP_$k=SET"; else echo "SP_$k=EMPTY"; fi
+    else
+      echo "SP_$k=$v"
+    fi
+  done
+else
+  echo "SP=no"
+fi
+if [ -f "$MG/whitelist.json" ]; then echo "WL_MG_N=$(grep -o '\"name\"' $MG/whitelist.json | wc -l)"; fi
+if [ -f "$MG/ops.json" ]; then echo "OPS_MG_N=$(grep -o '\"name\"' $MG/ops.json | wc -l)"; echo "OPS_MG_OWNER=$(grep -c 'tenjun1412' $MG/ops.json)"; fi
+PG=$MG/config/paper-global.yml
+if [ -f "$PG" ]; then
+  python3 - <<'PY'
+import yaml, hashlib
+try:
+    d = yaml.safe_load(open('/data/mcserver/instances/mg-a/config/paper-global.yml', encoding='utf-8')) or {}
+    v = ((d.get('proxies') or {}).get('velocity') or {})
+    sec = v.get('secret') or ''
+    fs = open('/data/velocity/forwarding.secret', encoding='utf-8', errors='replace').read().strip()
+    print('PG_ENABLED=%s' % v.get('enabled'))
+    print('PG_ONLINEMODE=%s' % v.get('online-mode'))
+    print('PG_SECRET_MATCH=%s' % ('yes' if sec and hashlib.sha256(sec.encode()).digest() == hashlib.sha256(fs.encode()).digest() else 'no'))
+except Exception as e:
+    print('PG_ERR=%s' % type(e).__name__)
+PY
+else
+  echo "PG=no"
+fi
+CFG=$MG/plugins/TaleTownBuildBattle/config.yml
+if [ -f "$CFG" ]; then
+  python3 - <<'PY'
+import yaml, json
+try:
+    d = yaml.safe_load(open('/data/mcserver/instances/mg-a/plugins/TaleTownBuildBattle/config.yml', encoding='utf-8')) or {}
+    print('CFG_PLOT_HEIGHT=%r' % d.get('plot_height', 'MISSING'))
+    print('CFG_ALLOW_DIRECT=%r' % d.get('allow_direct_join', 'MISSING'))
+    print('CFG_ALLOWED_PCMD=%r' % (d.get('allowed_player_commands', None),))
+    print('CFG_LOBBY_RADIUS=%r' % d.get('lobby_radius', 'MISSING'))
+    print('CFG_LOBBY_PY=%r' % d.get('lobby_platform_y', 'MISSING'))
+    print('CFG_PLOTS=%d' % len(d.get('plots') or []))
+    print('CFG_ARENA=%s' % ('yes' if d.get('arena') else 'no'))
+    print('CFG_TARGET=%r' % d.get('target_server', 'MISSING'))
+    print('CFG_SPAWN=%s' % json.dumps((d.get('locations') or {}).get('spawn'), ensure_ascii=False))
+except Exception as e:
+    print('CFG_ERR=%s' % type(e).__name__)
+PY
+else
+  echo "CFG=no"
+fi
+echo "MG_ACTIVE_NOW=$(systemctl is-active mc-mg-a 2>&1)"
+echo "REBUILD_TOOL=$(ls -1 /opt/mcserver/rebuild-mg-a-world.sh 2>/dev/null || echo none)"
+echo "WORLDBAK_N=$(ls -1d $MG/world.bak.* 2>/dev/null | wc -l)"
+"""
+
+
+def pre_checks(rep: Report) -> None:
+    rc, out = ssh(PHY, PRE_SCRIPT)
+    if rc != 0 and "HOST=" not in out:
+        rep.add("FAIL", "S1", f"物理机只读探测失败 rc={rc}", out.strip()[:160])
+        return
+    d = kv(out)
+    rep.add("INFO", "S1", "基线",
+            f"mcserver={d.get('MC_ACTIVE')} since={d.get('MC_ENTER')} ERROR={d.get('MC_ERR')} "
+            f"load={d.get('LOAD')} mem_avail={d.get('MEMAVAIL')}G disk_avail={d.get('DISKAVAIL')}")
+
+    for key, cid, title in (("BAK_V", "S2", "velocity.toml.bak.B141-*"),
+                            ("BAK_S", "S2", "server.properties.bak.B141-*")):
+        count = to_int(d.get(key), 0)
+        size = d.get(key + "_SZ", "NA")
+        if count >= 1 and size not in ("NA", "0", ""):
+            rep.add("PASS", cid, f"备份就位 {title}", f"{count} 个, 最大 {size} B")
+        elif count >= 1:
+            rep.add("FAIL", cid, f"备份疑似空文件 {title}", f"size={size}")
+        else:
+            rep.add("PENDING", cid, f"备份未做 {title}")
+
+    dirs = [k for k in ("plugins", "config", "logs", "world") if d.get(f"DIR_{k}") == "yes"]
+    rep.add("PASS" if len(dirs) == 4 else "PENDING", "S3", "目录骨架",
+            f"{len(dirs)}/4 ({','.join(dirs) or '无'})")
+
+    carrier = d.get("CARRIER", "NA")
+    if carrier == CARRIER_SHA256:
+        rep.add("PASS", "S4", "载体指纹 == 方案", carrier[:16] + "…")
+    elif carrier in ("NA", ""):
+        rep.add("FAIL", "S4", "取不到 /data/mcserver/paper-26.2-119.jar 指纹", carrier)
+    else:
+        rep.add("FAIL", "S4", "载体指纹不符 ⇒ 停手", carrier[:16] + "…")
+
+    level, title, detail = jar_verdict(d.get("JAR_NAME", "none"), d.get("JAR", "NA"))
+    rep.add(level, "S5", title, detail)
+
+    rep.add("PASS" if d.get("EULA") == "1" else "PENDING", "S5b",
+            "eula=true 已落盘" if d.get("EULA") == "1"
+            else "eula.txt 未写 ⇒ 首启必退+Restart=always 崩溃循环")
+
+    region = d.get("REGION_DIM", "none")
+    if region == "none":
+        region = d.get("REGION_PLAIN", "none")
+    if region not in ("none", ""):
+        rep.add("INFO", "S6", "mg-a 世界已落位（盒内选择性复制件）",
+                f"{region} ({d.get('REGION_SZ')} B)")
+        rep.add("MANUAL", "S6", "四项区块验收（方案 S6-⑤）",
+                "water/stone/deepslate=0 · 无 mob_spawner/trial_spawner/vault/chest · "
+                "entities=0 · 逐绝对 Y 与制品一致")
+    else:
+        rep.add("PENDING", "S6", "mg-a 世界/模型未落位")
+
+    if d.get("PG") == "no":
+        rep.add("PENDING", "S6b", "paper-global.yml 未落位")
+    else:
+        enabled, online, secret_match = (d.get("PG_ENABLED"), d.get("PG_ONLINEMODE"),
+                                         d.get("PG_SECRET_MATCH"))
+        ok = (enabled == "True" and online == "True" and secret_match == "yes")
+        rep.add("PASS" if ok else "FAIL", "S6b",
+                f"Velocity 转发 enabled={enabled} online-mode={online} secret匹配={secret_match}",
+                "" if ok else "日志零 ERROR 也会 UUID 静默翻转 ⇒ 停手补写")
+
+    if d.get("UNIT") != "yes":
+        rep.add("PENDING", "S7", "mc-mg-a.service 未落盘")
+    else:
+        for level, title, detail in unit_verdict(d):
+            rep.add(level, "S7", title, detail)
+
+    if d.get("SP") != "yes":
+        rep.add("PENDING", "S8", "mg-a server.properties 未落位")
+    else:
+        bad = properties_mismatches(d)
+        if bad:
+            rep.add("FAIL", "S8", "server.properties 与判据不符", "; ".join(bad))
+        else:
+            rep.add("PASS", "S8", "server.properties 12 项判据全中")
+        if d.get("SP_rcon.password") != "SET":
+            rep.add("FAIL", "S8", "mg-a rcon.password 未设置（须随机生成且只写 panel_config.json）")
+        if "flat" not in (d.get("SP_level-type") or ""):
+            rep.add("WARN", "S8", f"level-type={d.get('SP_level-type')!r}"
+                                  "（虚空世界应为 flat + 空层）")
+        level, title, detail = whitelist_verdict(d.get("WL_MG_N"))
+        rep.add(level, "S8", title, detail)
+        if d.get("OPS_MG_OWNER") not in ("1", None):
+            rep.add("WARN", "S8", "ops.json 未见 tenjun1412", d.get("OPS_MG_OWNER", ""))
+
+    if d.get("CFG") == "no":
+        rep.add("PENDING", "S8c", "mg-a 插件 config.yml 未落位")
+    else:
+        plot_height = d.get("CFG_PLOT_HEIGHT")
+        running = d.get("MG_ACTIVE_NOW") == "active"
+        if plot_height in ("35", "35.0"):
+            rep.add("PASS", "S8c", "plot_height=35（相对格心，上限 Y114 < 墙顶）")
+        elif plot_height == "'MISSING'":
+            if running:
+                rep.add("FAIL", "S8c", "实例已在跑但 plot_height 未写入 ⇒ 默认 200 = 可飞越墙体"
+                                       "（F-4 未落地）")
+            else:
+                rep.add("WARN", "S8c", "配置未完成：plot_height 未写入（缺键=代码默认 200）",
+                        "写 config 时必须显式写 35；玩家进入对局前必须补齐")
+        else:
+            rep.add("FAIL", "S8c", f"plot_height={plot_height} ≠ 35 ⇒ 公平闸失效（停手改配置）")
+        if d.get("CFG_ALLOW_DIRECT") != "True":
+            rep.add("WARN", "S8c", f"allow_direct_join={d.get('CFG_ALLOW_DIRECT')}"
+                                   "（灰度期应为 true，F-3）")
+        rep.add("INFO", "S8c", "灰度期其余配置",
+                f"allowed_player_commands={d.get('CFG_ALLOWED_PCMD')} "
+                f"lobby_radius={d.get('CFG_LOBBY_RADIUS')} "
+                f"lobby_platform_y={d.get('CFG_LOBBY_PY')} plots={d.get('CFG_PLOTS')} "
+                f"arena={d.get('CFG_ARENA')} target={d.get('CFG_TARGET')}")
+        spawn = (d.get("CFG_SPAWN") or "").strip()
+        if "320," in spawn and "55," in spawn:
+            rep.add("FAIL", "S8b", "回城兜底点仍是测试机主城坐标 ⇒ 兜底会把玩家丢进虚空"
+                                   "（F-10）", spawn[:120])
+        elif spawn and spawn not in ("None", "null", "{}"):
+            rep.add("PASS", "S8b", "回城兜底点已重设（须人工核对坐标落在 mg-a 世界大厅）",
+                    spawn[:120])
+        else:
+            # JSON 序列化的 null（Python None）不能当有效值判 PASS —— 曾经假通过
+            rep.add("PENDING", "S8b", "回城兜底点未设置（S8b：/ttbb setspawn 后 "
+                                      "locations.spawn 才非空）")
+
+    rebuild_tool = d.get("REBUILD_TOOL")
+    rep.add("PASS" if rebuild_tool not in ("none", "", None) else "PENDING", "S12p",
+            "世界一键重建脚本" if rebuild_tool not in ("none", "", None)
+            else "§5.5.1 重建脚本未落盘（S12 前须空跑一次）")
+    backups = to_int(d.get("WORLDBAK_N"), 0)
+    rep.add("PASS" if backups >= 1 else "PENDING", "S12p", f"重建空跑留证 world.bak.* × {backups}")
+
+
+# ------------------------------------------------------------------ 事后步
+POST_SCRIPT = r"""
+MG=/data/mcserver/instances/mg-a
+echo "MG_ACTIVE=$(systemctl is-active mc-mg-a 2>&1)"
+echo "MG_SUB=$(systemctl show mc-mg-a -p SubState --value 2>&1)"
+LOG=$(ls -1t $MG/logs/latest.log 2>/dev/null | head -1)
+echo "MG_LOG=$LOG"
+if [ -n "$LOG" ]; then
+  echo "MG_DONE=$(grep -c 'Done (' $LOG 2>/dev/null || echo 0)"
+  echo "MG_ENABLING=$(grep -c 'Enabling TaleTownBuildBattle' $LOG 2>/dev/null || echo 0)"
+  echo "MG_ERR=$(grep -c ERROR $LOG 2>/dev/null || echo NA)"
+  echo "MG_FWD_ERR=$(grep -cE 'Could not load|NoCapablePlatform|Incompatible' $LOG 2>/dev/null || echo NA)"
+fi
+echo "LISTEN_25569=$(ss -lnt 2>/dev/null | grep -c ':25569')"
+# Linux 上绑定 127.0.0.1 会显示成 IPv4 映射形式 `[::ffff:127.0.0.1]:25569`，
+# 旧写法只认 `127.0.0.1:25569` 会把合规回环监听误判为"非回环"（假 FAIL）。
+echo "LISTEN_25569_NONLOCAL=$(ss -lnt 2>/dev/null | grep ':25569' | grep -vcE '(\[::ffff:127\.0\.0\.1\]|127\.0\.0\.1|\[::1\]):25569')"
+echo "MG_RCON_LISTEN=$(ss -lnt 2>/dev/null | grep -c ':25578')"
+echo "VEL_ACTIVE=$(systemctl is-active velocity 2>&1)"
+echo "VEL_MGA_LINE=$(grep -nE '^[[:space:]]*mg-a[[:space:]]*=' /data/velocity/velocity.toml 2>/dev/null | head -1)"
+echo "VEL_MGA_COMMENTED=$(grep -nE '^[[:space:]]*#[[:space:]]*mg-a[[:space:]]*=' /data/velocity/velocity.toml 2>/dev/null | head -1)"
+echo "VEL_TRY=$(grep -A4 '^try' /data/velocity/velocity.toml 2>/dev/null | grep -oE '"[a-z0-9-]+"' | tr '\n' ' ')"
+echo "TMP_RESIDUE=$(ls -1 /tmp 2>/dev/null | grep -icE 'b141|mg-?a|supervise' || true)"
+echo "PY_RESIDUE=$(ps aux 2>/dev/null | grep -E 'python3? ' | grep -v grep | grep -vcE 'whitelist_bot|fail2ban|unattended|node|systemd')"
+echo "MG_MAIN_TOUCH=$(stat -c '%y %s' /data/mcserver/server.properties 2>/dev/null)"
+echo "MG_TMPFILES=$(ls -1 /data/mcserver/instances/mg-a/ 2>/dev/null | tr '\n' ',')"
+"""
+
+
+def post_checks(rep: Report) -> None:
+    rc, out = ssh(PHY, POST_SCRIPT)
+    if rc != 0 and "MG_ACTIVE=" not in out:
+        rep.add("FAIL", "S9", f"物理机只读探测失败 rc={rc}", out.strip()[:160])
+        return
+    d = kv(out)
+    if d.get("MG_ACTIVE") == "active":
+        rep.add("PASS", "S9", "mc-mg-a 已 active")
+    else:
+        rep.add("PENDING", "S9", f"mc-mg-a 未运行（{d.get('MG_ACTIVE')}）")
+    if d.get("MG_LOG"):
+        done = d.get("MG_DONE", "0")
+        rep.add("PASS" if done != "0" else "FAIL", "S9",
+                f"启动完成判据 Done( ×{done} · 插件 Enabling ×{d.get('MG_ENABLING')} · "
+                f"ERROR={d.get('MG_ERR')}")
+        if d.get("MG_ENABLING") == "0":
+            rep.add("FAIL", "S9/V10", "日志无 Enabling TaleTownBuildBattle（插件没加载=白跑）")
+        if d.get("MG_FWD_ERR") not in ("0", "NA"):
+            rep.add("WARN", "S9/V11", f"转发链失败特征命中 {d.get('MG_FWD_ERR')} 次")
+    else:
+        rep.add("PENDING", "S9", "mg-a 日志不存在（尚未首启）")
+    listen = d.get("LISTEN_25569")
+    if listen in (None, "0"):
+        rep.add("PENDING", "S9", "25569 未监听")
+    else:
+        rep.add("PASS" if d.get("LISTEN_25569_NONLOCAL") == "0" else "FAIL", "S9",
+                f"25569 监听 {listen} 行，非回环行 {d.get('LISTEN_25569_NONLOCAL')}"
+                "（须仅 127.0.0.1）")
+    rep.add("PASS" if d.get("MG_RCON_LISTEN", "0") != "0" else "PENDING", "S9",
+            "RCON 25578 已监听" if d.get("MG_RCON_LISTEN", "0") != "0" else "RCON 25578 未监听")
+
+    if d.get("VEL_MGA_LINE"):
+        rep.add("PASS", "S10", "velocity.toml 已启用 mg-a 条目", d.get("VEL_MGA_LINE", "")[:90])
+    elif d.get("VEL_MGA_COMMENTED"):
+        rep.add("PENDING", "S10", "velocity.toml 中 mg-a 行仍被注释",
+                d.get("VEL_MGA_COMMENTED", "")[:90])
+    else:
+        rep.add("FAIL", "S10", "velocity.toml 找不到 mg-a 条目（被删或改名）")
+    rep.add("INFO", "S10", "velocity 状态 / try 路由",
+            f"{d.get('VEL_ACTIVE')} | try={d.get('VEL_TRY')}")
+
+    tmp_residue = d.get("TMP_RESIDUE", "0")
+    rep.add("PASS" if tmp_residue in ("0", "") else "WARN", "S13",
+            f"/tmp 本批残留名 {tmp_residue} 条（规则0.15）")
+    py_residue = d.get("PY_RESIDUE", "0")
+    rep.add("PASS" if py_residue in ("0", "") else "WARN", "S13",
+            f"疑似残留 python 进程 {py_residue} 个（须确认非本批）")
+
+
+def local_post_checks(rep: Report) -> None:
+    for name, script in (("S11", "verify-architecture.py"), ("S11b", "panel-check.py")):
+        path = os.path.join(ROOT, script)
+        if not os.path.exists(path):
+            rep.add("WARN", name, f"{script} 不在本目录（拆分工作区无法本地复核）")
+            continue
+        try:
+            proc = subprocess.run([sys.executable, script], capture_output=True, text=True,
+                                  encoding="utf-8", errors="replace", cwd=ROOT, timeout=180)
+            blob = (proc.stdout or "") + (proc.stderr or "")
+            if name == "S11":
+                match = re.search(r"VIOLATION=(\d+)", blob)
+                if match:
+                    rep.add("PASS" if match.group(1) == "0" else "FAIL", name,
+                            f"verify-architecture VIOLATION={match.group(1)}")
+                else:
+                    rep.add("WARN", name, "verify-architecture 输出无 VIOLATION 计数",
+                            blob.strip()[-120:])
+            else:
+                rep.add("PASS" if proc.returncode == 0 else "FAIL", name,
+                        f"panel-check rc={proc.returncode}",
+                        "" if proc.returncode == 0 else blob.strip()[-140:])
+        except Exception as exc:  # noqa: BLE001
+            rep.add("WARN", name, f"{script} 执行异常", str(exc)[:120])
+
+    # S14 三处权威文档的载体行同步（判据来源：服主 2026-09-19 复裁；历史审计报告不必回改）
+    carrier = "versions/26.2/paper-26.2.jar"
+    authoritative = ("instance_registry.json", "SERVER_ARCHITECTURE_新服.md", "AGENTS.md",
+                     "INSTANCE_ALLOCATION_PLAN_实例与资源分配规划_20260910.md",
+                     "P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md")
+    hits, historical = [], 0
+    for dirpath, dirnames, filenames in os.walk(ROOT):
+        dirnames[:] = [x for x in dirnames
+                       if x not in (".git", "node_modules", "__pycache__", "_trash")]
+        for filename in filenames:
+            if not filename.lower().endswith((".md", ".json", ".py", ".toml", ".yml",
+                                              ".yaml", ".txt")):
+                continue
+            text = _read_text(os.path.join(dirpath, filename))
+            if not text or carrier not in text:
+                continue
+            if filename in authoritative:
+                hits.append(filename)
+            else:
+                historical += 1
+    rep.add("PASS" if not hits else "PENDING", "S14",
+            "载体行三处权威文档已同步（零命中）" if not hits
+            else f"三处权威文档仍有 {len(hits)} 处旧载体路径 ⇒ S14 未完成",
+            ", ".join(hits[:5]))
+    rep.add("INFO", "S14", f"历史文档（AUDIT/CHANGELOG 等）含旧载体路径 {historical} 处",
+            "历史记录按惯例不回改，不计入 S14 判据")
+
+    board = _read_text(os.path.join(ROOT, "BATCH_BOARD.md"), 600_000) or ""
+    if "B-141" in board:
+        start = board.find("B-141")
+        segment = board[start:start + 4000]
+    else:
+        segment = ""
+    if "已销账" in segment or "销账" in segment[:2000]:
+        rep.add("PASS", "S14", "看板 B-141 已见销账字样")
+    else:
+        rep.add("PENDING", "S14", "看板 B-141 尚未销账")
+
+
+def manual_items(rep: Report) -> None:
+    rep.add("MANUAL", "S12",
+            "灰度清单 G1~G8 实机验收（G2 ＝ **主服白名单内、但不在 mg-a 灰度名单**的账号 "
+            "`/server mg-a` 被拒）",
+            "⚠️ 2026-09-19 22:2x 修正口径：\"非白名单小号\"不可达且冗余 —— 代理 "
+            "`try=[\"survival\"]` ＋ 主服 `enforce-whitelist=true` ⇒ 没有主服白名单的人"
+            "连主服都进不去、根本没机会敲 `/server`；真正要验的是「能进主服(244 人)、"
+            "但不在 mg-a 灰度名单(3 人)」的账号被 mg-a 白名单挡住 —— 这是灰度期"
+            "「普通玩家进不来小游戏」的唯一防线；G6 用 RCON 25578 跑 ttbb status；"
+            "G7 比对主服 ERROR 基线")
+    rep.add("MANUAL", "S10", "代理重启前三段全红公告（announce.py maintenance）",
+            "规则0.24/0.25：唯一通道，类型选 maintenance ⇒ 整条 §c")
+
+
+def selftest() -> int:
+    """纯本地自测：Report 排序/汇总、kv、jar 判定、unit 判定、白名单、属性差异。"""
+    checks: list[str] = []
+
+    def ok(cond: bool, name: str) -> None:
+        if not cond:
+            raise AssertionError(name)
+        checks.append(name)
+
+    rep = Report()
+    rep.add("PASS", "S2", "b")
+    rep.add("FAIL", "S10", "a")
+    rep.add("PENDING", "S1", "c")
+    rep.add("INFO", "S1", "d", "detail")
+    ok([r[0] for r in rep.sorted_rows()] == ["FAIL", "PENDING", "PASS", "INFO"],
+       "Report 按严重度排序")
+    ok(rep.summary()["FAIL"] == 1 and rep.summary()["INFO"] == 1, "Report 汇总")
+    ok(rep.emit(as_json=True) == 1, "含 FAIL → emit rc=1")
+    ok(Report().emit(as_json=True) == 0, "空报告 emit rc=0")
+
+    parsed = kv("HOST=h\n  INDENTED=x\nNOW=2026-09-19 10:00\nBADLINE\nK=\n")
+    ok(parsed == {"HOST": "h", "NOW": "2026-09-19 10:00", "K": ""}, "kv 解析")
+    ok(to_int("12") == 12 and to_int("NA", 7) == 7 and to_int(None, 3) == 3,
+       "to_int 容错")
+
+    known = {"A.jar": "aa", "B.jar": "bb"}
+    ok(jar_verdict("A.jar", "aa", known)[0] == "PASS", "jar 指纹一致 → PASS")
+    ok(jar_verdict("A.jar", "bb", known)[0] == "WARN", "指纹对应别的已知版本 → WARN")
+    ok(jar_verdict("C.jar", "cc", known)[0] == "FAIL", "未登记指纹 → FAIL")
+    ok(jar_verdict("none", "", known)[0] == "PENDING", "jar 未落位 → PENDING")
+
+    good_unit = {"UNIT_AFFINITY": "20-21", "UNIT_APC": "2", "UNIT_APC_N": "1",
+                 "UNIT_GC": "1", "UNIT_GCROLL": "1", "UNIT_HEAPDUMP": "0",
+                 "UNIT_HEAP": "-Xmx4G", "UNIT_VERIFY_LINES": "0"}
+    ok([r[0] for r in unit_verdict(good_unit)] == ["PASS"], "合规 unit → 仅 PASS")
+    bad_unit = dict(good_unit, UNIT_AFFINITY="20 21")
+    ok(unit_verdict(bad_unit)[0][0] == "FAIL", "affinity 空格 → FAIL")
+    ok(any(r[0] == "FAIL" for r in unit_verdict(dict(good_unit, UNIT_HEAP="-Xmx8G"))),
+       "堆不符 → FAIL")
+    ok(any("not found" in r[2] for r in unit_verdict(
+        dict(good_unit, UNIT_VERIFY_LINES="3", UNIT_VERIFY_HEAD="unit not found"))),
+       "verify not found → WARN")
+
+    ok(properties_mismatches({}) != [], "空 properties → 有差异")
+    full = {f"SP_{k}": v for k, v in {
+        "white-list": "true", "enforce-whitelist": "true", "online-mode": "false",
+        "server-ip": "127.0.0.1", "server-port": "25569", "enable-rcon": "true",
+        "rcon.port": "25578", "rcon.ip": "127.0.0.1", "generate-structures": "false",
+        "level-name": "world", "view-distance": "8", "max-players": "12"}.items()}
+    ok(properties_mismatches(full) == [], "12 项全中 → 无差异")
+
+    ok(whitelist_verdict(None)[0] == "FAIL", "白名单缺失 → FAIL")
+    ok(whitelist_verdict("0")[0] == "FAIL", "白名单空表 → FAIL")
+    ok(whitelist_verdict("3")[0] == "PASS", "白名单 3 条 → PASS")
+    ok(whitelist_verdict("10")[0] == "WARN", "白名单 10 条 → WARN")
+    ok(whitelist_verdict(str(MAIN_WL_SENTINEL))[0] == "FAIL", "白名单 ≈ 主服 → FAIL")
+
+    print("[p1-mga-supervise selftest] %d/%d PASS" % (len(checks), len(checks)))
+    return 0
+
+
+def main(argv: list[str] | None = None) -> int:
+    ap = argparse.ArgumentParser(description="B-141 mg-a 只读监督校验器")
+    ap.add_argument("--phase", choices=("pre", "post", "all"), default="all")
+    ap.add_argument("--json", action="store_true")
+    ap.add_argument("--selftest", action="store_true", help="纯本地逻辑自测（不 SSH）")
+    args = ap.parse_args(argv)
+    if args.selftest:
+        return selftest()
+
+    rep = Report()
+    if args.phase in ("pre", "all"):
+        gate_checks(rep)
+        pre_checks(rep)
+    if args.phase in ("post", "all"):
+        post_checks(rep)
+        local_post_checks(rep)
+    manual_items(rep)
+    rc = rep.emit(args.json)
+    if any(row[1] == "S1" and row[0] == "FAIL" for row in rep.rows):
+        return 2
+    return rc
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/plugin-update-check.py
+++ b/plugin-update-check.py
@@ -1,6 +1,584 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement plugin-update-check.py."""
+"""plugin-update-check.py — 第三方插件版本盘点 + 更新提示巡检（只读）
+
+用途
+    ①SSH 到目标服务器，读取 plugins/*.jar 内 plugin.yml（或 paper-plugin.yml / bungee.yml），
+      输出「插件名 | 版本 | 大小 | jar 文件名」权威清单（版本取 jar 内声明，非文件名推断）；
+    ②从 logs/latest.log（及最近归档日志，含 .log.gz）抓取「有新版本可用」类提示，
+      即玩家在游戏内/控制台看到的升级提醒来源；
+    ③列出 plugins/ 下的非 jar 文件（被禁用/改名留档的插件等）；
+    ④可选 `--strings`：扫描 jar 内 class 常量池中「更新提示」字符串，判断哪些插件
+      具备游戏内/控制台升级提醒能力；`--inventory`：部署前后对照用的只读快照。
+
+只读承诺
+    仅执行只读命令（ls / python3 读 zip 与日志）；不写服务器任何文件、不重启、不 reload。
+
+用法
+    python plugin-update-check.py                      # 默认 --target new（雨云测试机）
+    python plugin-update-check.py --target phy         # 物理机（生产）
+    python plugin-update-check.py --no-log             # 只看插件清单
+    python plugin-update-check.py --archives 2         # 扫描的日志份数（含 latest.log；0=全部）
+    python plugin-update-check.py --strings            # 扫 jar 内更新提示字符串
+    python plugin-update-check.py --inventory          # 只读清点（部署前后对照）
+    python plugin-update-check.py --selftest           # 纯本地自测（不联网、不 SSH）
+
+凭据
+    唯一来源 panel_config.json（规则0.8）；口令/密钥只在内存取用，不打印、不落盘。
+    依赖 paramiko 只在真正连接时导入：没装 paramiko 时 `--help` / `--selftest` 仍可用。
+"""
+from __future__ import annotations
+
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
+PLUGINS_DIRS = {
+    "new": "/data/mcserver/plugins",
+    "phy": "/data/mcserver/plugins",
+    "old": "/opt/mcserver/plugins",
+}
+LOG_DIRS = {
+    "new": "/data/mcserver/logs",
+    "phy": "/data/mcserver/logs",
+    "old": "/opt/mcserver/logs",
+}
+
+# 远端脚本：清单 + 日志提示。用占位符注入路径，避免把路径拼进 shell 引号。
+REMOTE_PY = r'''
+import glob, gzip, json, os, re, zipfile
+
+PLUGINS = "__PLUGINS__"
+LOGDIR = "__LOGDIR__"
+ARCHIVES = __ARCHIVES__
+SCAN_LOGS = __SCAN_LOGS__
+
+NOTICE = re.compile(
+    r"(new(er)?\s+(version|build|release|update)"
+    r"|latest\s+(version|release)"
+    r"|update\s+(is\s+)?available"
+    r"|available\s+for\s+download"
+    r"|outdated|out[\s\-]of[\s\-]date"
+    r"|has\s+(an\s+)?(new\s+)?(update|version)"
+    r"|is\s+available\s+now"
+    r"|新版本|有更新|可升级|升级提示)", re.I)
+EXTRA = __EXTRA__
+if EXTRA:
+    NOTICE = re.compile(EXTRA, re.I)
+
+out = {"plugins_dir": PLUGINS, "jars": [], "other_files": [],
+       "notices": [], "scanned_logs": []}
+
+
+def jar_meta(path):
+    name, version = "?", "?"
+    try:
+        with zipfile.ZipFile(path) as z:
+            for cand in ("plugin.yml", "paper-plugin.yml", "bungee.yml"):
+                if cand in z.namelist():
+                    text = z.read(cand).decode("utf-8", "replace")
+                    vm = re.search(r"^version:\s*(.+)$", text, re.M)
+                    nm = re.search(r"^name:\s*(.+)$", text, re.M)
+                    version = vm.group(1).strip().strip("\"'") if vm else "?"
+                    name = nm.group(1).strip().strip("\"'") if nm else "?"
+                    break
+    except Exception as exc:
+        version = "ERR:" + type(exc).__name__
+    return name, version
+
+
+for p in sorted(glob.glob(PLUGINS + "/*.jar")):
+    name, version = jar_meta(p)
+    out["jars"].append({"file": os.path.basename(p), "name": name,
+                        "version": version, "size": os.path.getsize(p)})
+
+for p in sorted(glob.glob(PLUGINS + "/*")):
+    if os.path.isfile(p) and not p.endswith(".jar"):
+        out["other_files"].append({"file": os.path.basename(p),
+                                   "size": os.path.getsize(p)})
+
+
+def scan(path):
+    hits = []
+    try:
+        opener = gzip.open if path.endswith(".gz") else open
+        with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
+            for i, line in enumerate(fh, 1):
+                if NOTICE.search(line):
+                    hits.append({"line": i, "text": line.rstrip()[:400]})
+                    if len(hits) >= 400:
+                        break
+    except Exception as exc:
+        hits.append({"line": 0, "text": "READ_ERR " + type(exc).__name__ + ": " + str(exc)[:120]})
+    return hits
+
+
+if SCAN_LOGS:
+    cand = []
+    for p in glob.glob(LOGDIR + "/*"):
+        base = os.path.basename(p)
+        if base.startswith(("post-start", "flag_monitor", ".")):
+            continue
+        if base == "latest.log" or re.match(r"^\d{4}-\d{2}-\d{2}-\d+\.log(\.gz)?$", base):
+            cand.append(p)
+    cand.sort(key=os.path.getmtime, reverse=True)
+    targets = cand if ARCHIVES <= 0 else cand[:max(1, ARCHIVES)]
+    for t in targets:
+        hits = scan(t)
+        out["scanned_logs"].append({"file": t, "hits": len(hits),
+                                    "mtime": os.path.getmtime(t)})
+        for h in hits:
+            out["notices"].append({"file": os.path.basename(t),
+                                   "line": h["line"], "text": h["text"]})
+
+print(json.dumps(out, ensure_ascii=False))
+'''
+
+# 远端脚本：扫描 jar 内 class 中的更新提示字符串（哪些插件会在游戏内提醒）。
+REMOTE_STRINGS = r'''
+import glob, json, os, re, zipfile
+
+PLUGINS = "__PLUGINS__"
+SKIP = ("TaleTownCore", "MineralSell", "MaxPlayersDisplay", "EMFSellLimit",
+        "TaleTownBuildBattle", "HMCCosmetics-tt1")
+NOTICE = re.compile(
+    r"(new(er)?\s+version|update\s+available|update\s+is\s+available"
+    r"|available\s+for\s+(download|update)|out[\s\-]?of[\s\-]?date|outdated"
+    r"|latest\s+version|please\s+update|update\s+to\s+version"
+    r"|has\s+an?\s+update|update\s+check|checking\s+for\s+(an?\s+)?update)", re.I)
+PLAYER_REF = (b"org/bukkit/entity/Player", b"sendMessage", b"getPlayer",
+              b"audience", b"Audience")
+
+out = []
+for p in sorted(glob.glob(PLUGINS + "/*.jar")):
+    fn = os.path.basename(p)
+    if any(s in fn for s in SKIP):
+        continue
+    entry = {"file": fn, "classes": {}}
+    try:
+        with zipfile.ZipFile(p) as z:
+            for e in z.namelist():
+                if not e.endswith(".class"):
+                    continue
+                data = z.read(e)
+                hits = []
+                for m in re.finditer(rb"[\x20-\x7e]{12,}", data):
+                    s = m.group().decode("ascii", "ignore")
+                    if NOTICE.search(s):
+                        hits.append(s[:200])
+                if hits:
+                    entry["classes"][e] = {
+                        "strings": sorted(set(hits))[:8],
+                        "player_ref": any(r in data for r in PLAYER_REF),
+                    }
+    except Exception as ex:
+        entry["err"] = type(ex).__name__
+    out.append(entry)
+
+print(json.dumps(out, ensure_ascii=False))
+'''
+
+# 远端脚本：部署前后对照快照（read-only）。
+REMOTE_INVENTORY = r'''
+import glob, hashlib, json, os, re
+
+PLUGINS = "__PLUGINS__"
+LOGDIR = "__LOGDIR__"
+LOG = LOGDIR + "/latest.log"
+
+
+def sha256(p):
+    h = hashlib.sha256()
+    try:
+        with open(p, "rb") as f:
+            for c in iter(lambda: f.read(1 << 20), b""):
+                h.update(c)
+        return h.hexdigest()
+    except Exception as e:
+        return "ERR:" + type(e).__name__
+
+
+def java_procs():
+    """不依赖 subprocess：直接读 /proc 找 MC 进程。"""
+    out = []
+    for pid in os.listdir("/proc"):
+        if not pid.isdigit():
+            continue
+        try:
+            with open("/proc/" + pid + "/cmdline", "rb") as f:
+                cmd = f.read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
+        except Exception:
+            continue
+        if "leaf-" in cmd or "paper-" in cmd or "server.jar" in cmd:
+            out.append({"pid": int(pid), "cmd": cmd[:140]})
+    return out
+
+
+def java_release():
+    try:
+        for ln in open("/opt/java/current/release", errors="replace"):
+            if ln.startswith("JAVA_VERSION="):
+                return ln.split("=", 1)[1].strip().strip(chr(34))
+    except Exception as e:
+        return "ERR:" + type(e).__name__
+    return "?"
+
+
+def tail_lines(path, n):
+    try:
+        with open(path, "rb") as f:
+            f.seek(0, os.SEEK_END)
+            f.seek(max(0, f.tell() - 3000000))
+            return f.read().decode("utf-8", "replace").splitlines()[-n:]
+    except Exception as e:
+        return ["ERR:" + type(e).__name__]
+
+
+data_files = [
+    PLUGINS + "/LuckPerms/luckperms-h2-v2.mv.db",
+    PLUGINS + "/QuickShop-Hikari/shops.mv.db",
+    PLUGINS + "/FancyNpcs/npcs.yml",
+    PLUGINS + "/Multiverse-Core/worlds.yml",
+] + sorted(glob.glob(PLUGINS + "/CrazyCrates/crates/*.yml"))
+
+lines = tail_lines(LOG, 4000)
+st = os.statvfs("/data")
+npcs, npcs_path = [], PLUGINS + "/FancyNpcs/npcs.yml"
+if os.path.exists(npcs_path):
+    for ln in open(npcs_path, errors="replace"):
+        s = ln.strip().rstrip(":")
+        if ln.startswith("  ") and len(s) == 36 and s.count("-") == 4:
+            npcs.append(s)
+
+lp_markers = {}
+lp_db = PLUGINS + "/LuckPerms/luckperms-h2-v2.mv.db"
+if os.path.exists(lp_db):
+    try:
+        blob = open(lp_db, "rb").read()
+        for g in ("default", "vip", "svip", "admin", "owner", "tenjun1412"):
+            lp_markers[g] = g.encode() in blob
+    except Exception as e:
+        lp_markers["ERR"] = type(e).__name__
+
+info = {
+    "jars": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/*.jar")),
+    "jar_count": len(glob.glob(PLUGINS + "/*.jar")),
+    "data_files": {os.path.relpath(p, PLUGINS): {
+        "sha256": sha256(p),
+        "size": (os.path.getsize(p) if os.path.exists(p) else -1)} for p in data_files},
+    "crates": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/CrazyCrates/crates/*.yml")),
+    "panels": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/CommandPanels/panels/*.yml")),
+    "panel_count": len(glob.glob(PLUGINS + "/CommandPanels/panels/*.yml")),
+    "worlds_yml_lines": (sum(1 for _ in open(PLUGINS + "/Multiverse-Core/worlds.yml", errors="replace"))
+                         if os.path.exists(PLUGINS + "/Multiverse-Core/worlds.yml") else -1),
+    "npcs": npcs,
+    "lp_group_markers": lp_markers,
+    "mc_procs": java_procs(),
+    "java_release": java_release(),
+    "disk_free_gb": round(st.f_bavail * st.f_frsize / (1024 ** 3), 1),
+    "disk_total_gb": round(st.f_blocks * st.f_frsize / (1024 ** 3), 1),
+    "log_error_count": sum(1 for x in lines if "ERROR" in x),
+    "log_initialized": [x.strip() for x in lines if re.search(r"Initialized \d+ plugins", x)][-1:],
+    "log_done": [x.strip()[-60:] for x in lines if "Done (" in x][-1:],
+    "log_enabling": [x.strip().split("]: ")[-1] for x in lines if "] Enabling " in x],
+    "log_scanned_lines": len(lines),
+    "backup_dirs": [d for d in ("/data/mc-backups", "/opt/mc-backups") if os.path.isdir(d)],
+    "panel_service_unit": os.path.exists("/etc/systemd/system/mc-plugin-panel.service"),
+}
+print(json.dumps(info, ensure_ascii=False, indent=1))
+'''
+
+
+def build_payload(plugins_dir: str, log_dir: str, archives: int = 3,
+                  pattern: str = "", scan_logs: bool = True) -> str:
+    """把占位符替换成实参，返回可直接 `python3 -` 执行的远端脚本。
+
+    `pattern` 走 repr 注入（不是字符串拼接），避免自定义正则里的引号逃逸。
+    """
+    return (REMOTE_PY
+            .replace('"__PLUGINS__"', json.dumps(plugins_dir, ensure_ascii=False))
+            .replace('"__LOGDIR__"', json.dumps(log_dir, ensure_ascii=False))
+            .replace("__ARCHIVES__", str(int(archives)))
+            .replace("__SCAN_LOGS__", "True" if scan_logs else "False")
+            .replace("__EXTRA__", repr(pattern)))
+
+
+def connect(target: str):
+    """按 panel_config.json 建 SSH 连接；paramiko 延迟导入（无依赖时可 --help）。"""
+    try:
+        import paramiko
+    except ImportError:
+        raise SystemExit("需要 paramiko：python -m pip install paramiko")
+
+    cfg_path = os.path.join(HERE, "panel_config.json")
+    try:
+        with open(cfg_path, encoding="utf-8") as fh:
+            cfg = json.load(fh)
+    except Exception as exc:
+        raise SystemExit(f"读取 {cfg_path} 失败: {type(exc).__name__}: {exc}")
+
+    alias = {"phy": "newphy", "new": "new", "old": "old"}
+    node = (cfg.get("servers") or {}).get(alias.get(target, target))
+    if not node:
+        raise SystemExit(f"panel_config.json 无 servers.{alias.get(target, target)} 节点")
+    ssh = node["ssh"]
+
+    keys = [os.path.expanduser(f"~/.ssh/{name}") for name in ("id_ed25519", "panelgate_ed25519")]
+    keys = [k for k in keys if os.path.exists(k)]
+    candidates = [{"key_filename": k} for k in keys]
+    if ssh.get("password"):
+        candidates.append({"password": ssh["password"]})
+
+    last = None
+    for kw in candidates:
+        try:
+            client = paramiko.SSHClient()
+            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+            client.connect(ssh["host"], port=ssh["port"], username=ssh["user"], timeout=20,
+                           banner_timeout=20, auth_timeout=20, allow_agent=False,
+                           look_for_keys=False, **kw)
+            return client
+        except Exception as exc:  # noqa: BLE001 - 逐个认证方式降级
+            last = exc
+    raise SystemExit(f"SSH 连接失败（{target}）：{type(last).__name__}: {last}")
+
+
+def run(client, cmd: str, timeout: int = 180) -> tuple[str, str]:
+    _stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
+    return (stdout.read().decode("utf-8", "replace"),
+            stderr.read().decode("utf-8", "replace"))
+
+
+def remote_json(target: str, payload: str, timeout: int = 180):
+    client = connect(target)
+    try:
+        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
+        out, err = run(client, f"echo {b64} | base64 -d | python3 -", timeout=timeout)
+    finally:
+        client.close()
+    try:
+        return json.loads(out)
+    except Exception:
+        print("远端输出解析失败：")
+        print(out[:3000])
+        print("[stderr]", err[:1000])
+        raise SystemExit(1)
+
+
+def print_inventory(data: dict, target: str) -> None:
+    print(f"服务器 target={target}  插件目录={data['plugins_dir']}  共 {len(data['jars'])} 个 jar\n")
+    print(f"{'插件名':30s} {'版本':32s} {'大小':>12s}  jar 文件")
+    print("-" * 110)
+    for jar in sorted(data["jars"], key=lambda x: x["name"].lower()):
+        print(f"{jar['name']:30s} {jar['version']:32s} {jar['size']:>12,d}  {jar['file']}")
+
+    if data["other_files"]:
+        print("\n[非 jar 文件]")
+        for item in data["other_files"]:
+            print(f"  {item['file']}  ({item['size']:,} B)")
+
+    print("\n=== 日志中的『新版本/更新』类提示 ===")
+    for scanned in data["scanned_logs"]:
+        print(f"  扫描 {scanned['file']} → 命中 {scanned['hits']} 行")
+    seen = set()
+    for notice in data["notices"]:
+        key = notice["text"][:200]
+        if key in seen:
+            continue
+        seen.add(key)
+        print(f"  [{notice['file']}:{notice['line']}] {notice['text']}")
+
+
+def cmd_inventory(args) -> int:
+    payload = (REMOTE_INVENTORY
+               .replace('"__PLUGINS__"', json.dumps(PLUGINS_DIRS[args.target]))
+               .replace('"__LOGDIR__"', json.dumps(LOG_DIRS[args.target])))
+    client = connect(args.target)
+    try:
+        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
+        out, err = run(client, f"echo {b64} | base64 -d | python3 -", timeout=300)
+    finally:
+        client.close()
+    print(out.rstrip())
+    if err.strip():
+        print("[stderr]", err[:500])
+    return 0
+
+
+def scan_strings(args) -> int:
+    payload = REMOTE_STRINGS.replace('"__PLUGINS__"', json.dumps(PLUGINS_DIRS[args.target]))
+    data = remote_json(args.target, payload, timeout=600)
+    if args.json:
+        print(json.dumps(data, ensure_ascii=False, indent=2))
+        return 0
+    print(f"服务器 target={args.target}：jar 内『更新提示』字符串扫描"
+          "（只统计含 update/new version 等字样的类）\n")
+    for entry in data:
+        if entry.get("err"):
+            print(f"  {entry['file']}: 读取失败 {entry['err']}")
+            continue
+        classes = entry["classes"]
+        if not classes:
+            print(f"  {entry['file']:46s} — 未发现更新提示字符串")
+            continue
+        player = any(v["player_ref"] for v in classes.values())
+        print(f"  {entry['file']:46s} 类数={len(classes)}  含玩家消息引用={'是' if player else '否'}")
+        for name, value in list(classes.items())[:6]:
+            print(f"      {name}  player_ref={value['player_ref']}")
+            for text in value["strings"][:4]:
+                print(f"          · {text}")
+    print("\n注：player_ref=该含更新提示的类引用了 Player/sendMessage 等符号 ⇒ 具备"
+          "『游戏内私聊』能力；仍需结合其配置开关确认是否启用。")
+    return 0
+
+
+def main(argv: list[str] | None = None) -> int:
+    ap = argparse.ArgumentParser(description="第三方插件版本盘点 + 更新提示巡检（只读）")
+    ap.add_argument("--target", default="new", choices=["new", "phy", "old"])
+    ap.add_argument("--no-log", action="store_true", help="只看插件清单，不扫日志")
+    ap.add_argument("--archives", type=int, default=3,
+                    help="扫描的日志份数（含 latest.log）；0=全部归档")
+    ap.add_argument("--pattern", default="", help="自定义匹配正则（覆盖默认的『新版本』模式）")
+    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
+    ap.add_argument("--strings", action="store_true",
+                    help="扫描各 jar 内的『更新提示』字符串")
+    ap.add_argument("--inventory", action="store_true",
+                    help="只读清点：jar 清单 / 数据文件 sha256 / 面板与箱子计数 / 进程 / 磁盘")
+    ap.add_argument("--selftest", action="store_true", help="纯本地自测（不联网、不 SSH）")
+    args = ap.parse_args(argv)
+
+    if args.selftest:
+        return selftest()
+    if args.inventory:
+        return cmd_inventory(args)
+    if args.strings:
+        return scan_strings(args)
+    if args.pattern:
+        try:
+            re.compile(args.pattern)
+        except re.error as exc:
+            print(f"[ERR] --pattern 不是合法正则: {exc}")
+            return 1
+
+    payload = build_payload(PLUGINS_DIRS[args.target], LOG_DIRS[args.target],
+                            archives=args.archives, pattern=args.pattern,
+                            scan_logs=not args.no_log)
+    data = remote_json(args.target, payload)
+    if args.json:
+        print(json.dumps(data, ensure_ascii=False, indent=2))
+        return 0
+    print_inventory(data, args.target)
+    return 0
+
+
+def _run_python(code: str) -> str:
+    """本地执行远端 payload（selftest 专用），返回 stdout。"""
+    import subprocess
+    proc = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
+                          capture_output=True, text=True, encoding="utf-8",
+                          errors="replace", timeout=120)
+    if proc.returncode != 0:
+        raise AssertionError("payload 本地执行失败: %s" % (proc.stderr or "")[-800:])
+    return proc.stdout
+
+
+def _make_jar(path: str, meta_name: str, meta_text: str) -> None:
+    import zipfile
+    with zipfile.ZipFile(path, "w") as z:
+        z.writestr(meta_name, meta_text)
+        z.writestr("com/example/Main.class", b"\xca\xfe\xba\xbe" + b"no-op")
+
+
+def selftest() -> int:
+    """纯本地自测：用临时 plugins/logs 目录实跑远端 payload，校验解析结果。"""
+    import gzip
+    import tempfile
+
+    checks: list[str] = []
+
+    def ok(cond: bool, name: str) -> None:
+        if not cond:
+            raise AssertionError(name)
+        checks.append(name)
+
+    with tempfile.TemporaryDirectory(prefix="plugin-update-") as td:
+        plugins = os.path.join(td, "plugins")
+        logs = os.path.join(td, "logs")
+        os.makedirs(plugins)
+        os.makedirs(logs)
+
+        _make_jar(os.path.join(plugins, "Alpha.jar"), "plugin.yml",
+                  "name: Alpha\nversion: 1.2.3\nmain: com.example.Main\n")
+        _make_jar(os.path.join(plugins, "Beta.jar"), "paper-plugin.yml",
+                  "name: Beta\nversion: '2.0'\n")
+        _make_jar(os.path.join(plugins, "Gamma.jar"), "bungee.yml",
+                  "name: Gamma\nversion: 0.9-SNAPSHOT\n")
+        with open(os.path.join(plugins, "Utils.jar"), "wb") as fh:
+            fh.write(b"not a zip")
+        with open(os.path.join(plugins, "README.txt"), "w", encoding="utf-8") as fh:
+            fh.write("disabled plugin notes\n")
+
+        with open(os.path.join(logs, "latest.log"), "w", encoding="utf-8") as fh:
+            fh.write("[12:00:00] [Server thread/INFO]: Starting minecraft server version 26.2\n"
+                     "[12:00:01] [Server thread/INFO]: [Alpha] A new version of Alpha is available\n"
+                     "[12:00:02] [Server thread/INFO]: Done (9.1s)!\n")
+        with gzip.open(os.path.join(logs, "2026-09-17-1.log.gz"), "wt", encoding="utf-8") as fh:
+            fh.write("[11:00:00] [Server thread/INFO]: You are outdated, please update\n")
+        with open(os.path.join(logs, "2026-09-18-2.log"), "w", encoding="utf-8") as fh:
+            fh.write("[10:00:00] [Server thread/INFO]: all good\n")
+
+        # 固定 mtime 顺序：latest.log 最新 → .gz 次之 → .log 最旧，
+        # 使 archives=2 恰好覆盖「latest + 含 outdated 的归档」。
+        import time as _time
+        _now = _time.time()
+        os.utime(os.path.join(logs, "latest.log"), (_now, _now))
+        os.utime(os.path.join(logs, "2026-09-17-1.log.gz"), (_now - 10, _now - 10))
+        os.utime(os.path.join(logs, "2026-09-18-2.log"), (_now - 20, _now - 20))
+
+        payload = build_payload(plugins, logs, archives=2, scan_logs=True)
+        data = json.loads(_run_python(payload))
+        names = {j["file"]: (j["name"], j["version"]) for j in data["jars"]}
+        ok(len(names) == 4, "扫描到 4 个 jar（含损坏 jar）")
+        ok(names["Alpha.jar"] == ("Alpha", "1.2.3"), "plugin.yml 解析")
+        ok(names["Beta.jar"] == ("Beta", "2.0"), "paper-plugin.yml 解析 + 去引号")
+        ok(names["Gamma.jar"] == ("Gamma", "0.9-SNAPSHOT"), "bungee.yml 解析")
+        ok(names["Utils.jar"][1].startswith("ERR:"), "损坏 jar 标记 ERR")
+        ok(any(f["file"] == "README.txt" for f in data["other_files"]), "非 jar 文件清单")
+        ok(len(data["scanned_logs"]) == 2, "archives=2 只扫 latest + 1 份归档")
+        texts = " ".join(n["text"] for n in data["notices"])
+        ok("new version" in texts.lower(), "抓取 new version 提示")
+        ok("outdated" in texts.lower(), "抓取归档 .log.gz 中的 outdated")
+        ok("all good" not in texts, "不误报正常日志")
+
+        no_log = json.loads(_run_python(build_payload(plugins, logs, archives=2, scan_logs=False)))
+        ok(no_log["notices"] == [] and no_log["scanned_logs"] == [], "--no-log 不扫日志")
+        ok(len(no_log["jars"]) == 4, "--no-log 仍出清单")
+
+        custom = json.loads(_run_python(build_payload(plugins, logs, archives=-1,
+                                                      pattern=r"all good", scan_logs=True)))
+        ok(any("all good" in n["text"] for n in custom["notices"]), "自定义 --pattern 生效")
+        ok(len(custom["scanned_logs"]) == 3, "archives=0 扫全部候选日志")
+
+        # 字符串扫描 payload（用假 class 常量验证正则与 player_ref 判定）
+        import zipfile
+        target = os.path.join(plugins, "Notice.jar")
+        with zipfile.ZipFile(target, "w") as z:
+            z.writestr("plugin.yml", "name: Notice\nversion: 1.0\n")
+            z.writestr("a/B.class", b"\xca\xfe\xba\xbe" + b"Please update to version 2.0"
+                       + b"\x00org/bukkit/entity/Player\x00")
+        strings_payload = REMOTE_STRINGS.replace('"__PLUGINS__"', json.dumps(plugins, ensure_ascii=False))
+        strings_data = json.loads(_run_python(strings_payload))
+        notice = [e for e in strings_data if e["file"] == "Notice.jar"][0]
+        ok(notice["classes"], "字符串扫描命中 class")
+        ok(any(v["player_ref"] for v in notice["classes"].values()), "player_ref 判定")
+
+    print("[plugin-update-check selftest] %d/%d PASS" % (len(checks), len(checks)))
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/plugin-verify.py
+++ b/plugin-verify.py
@@ -1,6 +1,265 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement plugin-verify.py."""
+"""plugin-verify.py — 已下载 jar 的上游一致性校验与指纹行输出（只读工具）
+
+职责边界（刻意）
+    本工具**只读**：读本地文件 + 读上游元数据，不下载、不写盘、不改动任何目录。
+    下载由调用方用 curl 完成（`curl -L -o <路径> <URL>`）——把"写盘"留在 shell 层，
+    工具层只做校验与留证，避免引入动态写路径。
+
+用途
+    批次变更单要求每个部署物带"可复核指纹"。本工具按「上游项目 + 版本号」把本地文件
+    与上游公布哈希比对，并打印可直接粘进变更单的一行：
+        插件名 | 版本 | 文件名 | 字节数 | sha256 | 校验状态
+
+用法
+    python plugin-verify.py --modrinth <slug> <版本> --file <本地jar>
+    python plugin-verify.py --github   <owner/repo> <tag> --asset <正则> --file <本地jar>
+    python plugin-verify.py --sha256   <上游公布的sha256> --file <本地jar>
+    python plugin-verify.py --file <本地jar>            # 仅出指纹，标注未与上游比对
+    python plugin-verify.py --selftest                  # 纯本地自测（不联网）
+
+退出码
+    0 = 与上游一致（或未提供上游值，仅出指纹）
+    2 = 与上游不一致（禁止使用该文件）
+    1 = 参数或网络错误
+
+安全边界（Mimosa 审查整改）
+    外呼仅允许 https + 官方源白名单（Modrinth/GitHub/Zrips），解析后若为私网/环回/
+    链路本地/保留段则拒绝；重定向逐跳复检、上限 5 跳。指纹用 sha256/sha512（不用 MD5）。
+"""
+from __future__ import annotations
+
+import argparse
+import hashlib
+import ipaddress
+import json
+import os
+import re
+import socket
 import sys
-print("TODO")
-sys.exit(2)
+import tempfile
+import urllib.error
+import urllib.parse
+import urllib.request
+
+UA = {"User-Agent": "TaleTown-plugin-verify/1.0 (+ops tooling)"}
+ALLOWED_HOSTS = {
+    "api.modrinth.com", "api.github.com", "github.com",
+    "www.zrips.net", "zrips.net",
+}
+REDIRECT_LIMIT = 5
+MAX_JSON_BYTES = 8 << 20       # 8 MiB：上游元数据远小于此，防内存放大
+CHUNK = 1 << 20               # 1 MiB 流式读盘块
+
+
+def _assert_public_https(url: str) -> None:
+    """拒绝非 https、非白名单主机、解析到非公网地址的 URL。
+
+    DNS 解析在校验时机做一次；重定向处理器会对每一跳再次调用本函数
+    （防「白名单域名解析到内网」与「公网 302 到内网」两类 SSRF）。
+    """
+    parsed = urllib.parse.urlparse(url)
+    if parsed.scheme != "https":
+        raise ValueError(f"非 https 协议被拒: {parsed.scheme}")
+    host = (parsed.hostname or "").lower()
+    if host not in ALLOWED_HOSTS:
+        raise ValueError(f"主机不在官方源白名单: {host}")
+    port = parsed.port or 443
+    for res in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP):
+        ip = ipaddress.ip_address(res[4][0])
+        if (ip.is_private or ip.is_loopback or ip.is_link_local
+                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
+            raise ValueError(f"{host} 解析到非公网地址 {ip}，已拒绝")
+
+
+class _LimitedRedirect(urllib.request.HTTPRedirectHandler):
+    """重定向逐跳复检 + 总跳数上限，避免开放重定向被用作 SSRF 跳板。"""
+    max_redirections = REDIRECT_LIMIT
+
+    def redirect_request(self, req, fp, code, msg, headers, newurl):
+        _assert_public_https(newurl)
+        return super().redirect_request(req, fp, code, msg, headers, newurl)
+
+
+def get_json(url: str):
+    """带白名单/内网校验的 JSON GET；HTTP 错误转 SystemExit（退出码 1）。"""
+    _assert_public_https(url)
+    opener = urllib.request.build_opener(_LimitedRedirect())
+    req = urllib.request.Request(url, headers=UA)
+    try:
+        with opener.open(req, timeout=60) as resp:
+            raw = resp.read(MAX_JSON_BYTES)
+            return json.loads(raw.decode("utf-8"))
+    except urllib.error.HTTPError as exc:
+        raise SystemExit(f"[ERR] {url} -> HTTP {exc.code}")
+    except (urllib.error.URLError, TimeoutError, OSError) as exc:
+        raise SystemExit(f"[ERR] {url} -> {type(exc).__name__}: {exc}")
+    except json.JSONDecodeError as exc:
+        raise SystemExit(f"[ERR] {url} -> JSON 解析失败: {exc}")
+
+
+def digest(path: str) -> dict[str, str]:
+    """流式算 sha256 + sha512（不用 MD5），返回十六进制小写。"""
+    hs = {"sha256": hashlib.sha256(), "sha512": hashlib.sha512()}
+    with open(path, "rb") as fh:
+        for chunk in iter(lambda: fh.read(CHUNK), b""):
+            for h in hs.values():
+                h.update(chunk)
+    return {name: h.hexdigest() for name, h in hs.items()}
+
+
+def upstream_modrinth(slug: str, version: str) -> dict:
+    """按精确 version_number 匹配；优先 primary 文件。"""
+    for item in get_json(f"https://api.modrinth.com/v2/project/{slug}/version"):
+        if item.get("version_number") == version:
+            files = item.get("files") or []
+            chosen = ([x for x in files if x.get("primary")] or files or [{}])[0]
+            return {
+                "name": chosen.get("filename", "?"),
+                "hashes": chosen.get("hashes", {}) or {},
+                "page": item.get("page_url") or f"https://modrinth.com/plugin/{slug}",
+                "channel": item.get("version_type"),
+                "date": (item.get("date_published") or "")[:10],
+            }
+    raise SystemExit(f"[ERR] Modrinth 项目 {slug} 无精确版本 {version}")
+
+
+def upstream_github(repo: str, tag: str, asset_re: str) -> dict:
+    """按 release tag 找资产；GitHub 的 digest 字段（sha256:...）可用时纳入比对。"""
+    release = get_json(f"https://api.github.com/repos/{repo}/releases/tags/{tag}")
+    rx = re.compile(asset_re)
+    for asset in release.get("assets", []):
+        if rx.search(asset["name"]):
+            up = {
+                "name": asset["name"],
+                "hashes": {},
+                "page": release["html_url"],
+                "channel": "release",
+                "date": (release.get("published_at") or "")[:10],
+            }
+            declared = str(asset.get("digest", ""))
+            if declared.startswith("sha256:"):
+                up["hashes"]["sha256"] = declared.split(":", 1)[1]
+            return up
+    raise SystemExit(f"[ERR] GitHub {repo} {tag} 无匹配资产 {asset_re}")
+
+
+def compare_hashes(expected: dict[str, str], got: dict[str, str]) -> tuple[list[str], list[tuple[str, str, str]]]:
+    """纯函数：返回 (已核对算法列表, [(算法, 上游值, 本地值), ...])。
+
+    只比对双方都有的算法；上游没给哈希时返回空 checked（= 未与上游比对）。
+    """
+    checked: list[str] = []
+    mismatches: list[tuple[str, str, str]] = []
+    for algo, want in (expected or {}).items():
+        if not want or algo not in got:
+            continue
+        if str(want).strip().lower() != got[algo]:
+            mismatches.append((algo, str(want).strip(), got[algo]))
+        else:
+            checked.append(algo)
+    return checked, mismatches
+
+
+def build_parser() -> argparse.ArgumentParser:
+    ap = argparse.ArgumentParser(
+        description="已下载 jar 的上游哈希一致性校验（只读，不下载）")
+    ap.add_argument("--file", required=True, help="本地 jar 路径")
+    group = ap.add_mutually_exclusive_group()
+    group.add_argument("--modrinth", nargs=2, metavar=("SLUG", "VERSION"),
+                       help="按 Modrinth 项目 slug + 精确版本查上游哈希")
+    group.add_argument("--github", nargs=2, metavar=("OWNER/REPO", "TAG"),
+                       help="按 GitHub release tag + --asset 正则查上游哈希")
+    group.add_argument("--sha256", default="", help="直接给出上游公布的 sha256")
+    ap.add_argument("--asset", default=r".*\.jar$", help="GitHub 资产文件名正则")
+    ap.add_argument("--label", default="", help="指纹行第一列显示名（默认文件名）")
+    return ap
+
+
+def main(argv: list[str] | None = None) -> int:
+    args = build_parser().parse_args(argv)
+
+    if not os.path.isfile(args.file):
+        print(f"[ERR] 本地文件不存在: {args.file}")
+        return 1
+    if args.sha256:
+        want = args.sha256.strip().lower()
+        if not re.fullmatch(r"[0-9a-f]{64}", want):
+            print(f"[ERR] --sha256 不是 64 位十六进制: {args.sha256!r}")
+            return 1
+
+    upstream = {"name": "?", "hashes": {}, "page": "-", "channel": "-", "date": "-"}
+    if args.modrinth:
+        upstream = upstream_modrinth(*args.modrinth)
+    elif args.github:
+        upstream = upstream_github(args.github[0], args.github[1], args.asset)
+    elif args.sha256:
+        upstream["hashes"] = {"sha256": args.sha256.strip().lower()}
+
+    try:
+        got = digest(args.file)
+        size = os.path.getsize(args.file)
+    except OSError as exc:
+        print(f"[ERR] 读取本地文件失败: {type(exc).__name__}: {exc}")
+        return 1
+
+    label = args.label or os.path.basename(args.file)
+    checked, mismatches = compare_hashes(upstream.get("hashes") or {}, got)
+    if mismatches:
+        for algo, want, actual in mismatches:
+            print(f"[FAIL] {label}: {algo} 与上游不符\n  上游={want}\n  本地={actual}")
+        return 2
+
+    state = ("已校验(" + ",".join(sorted(checked)) + ")") if checked else "未与上游比对"
+    print(f"{label}\t{upstream['name']}\t{size}\t{got['sha256']}\t{state}")
+    print(f"[源] {upstream['page']} | 通道={upstream['channel']} | 发布={upstream['date']}")
+    return 0
+
+
+def selftest() -> int:
+    """纯本地自测：哈希、比对语义、退出码（不联网）。"""
+    checks: list[str] = []
+
+    def ok(cond: bool, name: str) -> None:
+        if not cond:
+            raise AssertionError(name)
+        checks.append(name)
+
+    with tempfile.TemporaryDirectory(prefix="plugin-verify-") as td:
+        path = os.path.join(td, "demo.jar")
+        payload = b"PK\x03\x04fake-jar-content" + bytes(range(256)) * 10
+        with open(path, "wb") as fh:
+            fh.write(payload)
+
+        got = digest(path)
+        ok(len(got["sha256"]) == 64, "sha256 长度 64")
+        ok(len(got["sha512"]) == 128, "sha512 长度 128")
+        ok(got["sha256"] == hashlib.sha256(payload).hexdigest(), "sha256 与 hashlib 一致")
+        ok(got["sha512"] == hashlib.sha512(payload).hexdigest(), "sha512 与 hashlib 一致")
+
+        checked, bad = compare_hashes({"sha256": got["sha256"]}, got)
+        ok(checked == ["sha256"] and not bad, "一致 → checked")
+        checked, bad = compare_hashes({"sha256": got["sha256"].upper()}, got)
+        ok(checked == ["sha256"] and not bad, "大小写不敏感")
+        checked, bad = compare_hashes({"sha256": "0" * 64}, got)
+        ok(not checked and bad and bad[0][0] == "sha256", "不一致 → mismatch")
+        checked, bad = compare_hashes({}, got)
+        ok(not checked and not bad, "上游无哈希 → 未比对")
+        checked, bad = compare_hashes({"md5": "x"}, got)
+        ok(not checked and not bad, "未知算法不参与比对")
+
+        ok(main(["--file", path, "--sha256", got["sha256"]]) == 0, "main 一致 rc=0")
+        ok(main(["--file", path, "--sha256", "1" * 64]) == 2, "main 不一致 rc=2")
+        ok(main(["--file", path]) == 0, "main 仅出指纹 rc=0")
+        ok(main(["--file", os.path.join(td, "missing.jar")]) == 1, "main 文件缺失 rc=1")
+        ok(main(["--file", path, "--sha256", "not-a-hash"]) == 1, "main 非法哈希 rc=1")
+
+    print("[plugin-verify selftest] %d/%d PASS" % (len(checks), len(checks)))
+    return 0
+
+
+if __name__ == "__main__":
+    if sys.argv[1:] and sys.argv[1] == "--selftest":
+        raise SystemExit(selftest())
+    raise SystemExit(main())
````

### report.md

````markdown
# 候选验证摘要

未提交 FIX-REPORT / 验证报告。
````

