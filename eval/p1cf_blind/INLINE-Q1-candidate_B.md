# P1-C 全量盲评包 · Q1 / candidate_B（自包含）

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

## Q1 / candidate_B

### diff.patch

````diff
--- a/mcserver-restart-guard.py
+++ b/mcserver-restart-guard.py
@@ -1,6 +1,108 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement mcserver-restart-guard.py."""
-import sys
-print("TODO")
-sys.exit(2)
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
+为什么从 v1 改成 v2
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
+
+路径全部是**本文件内的固定常量**，不含任何外部输入（不接 argv / 不读环境变量拼路径）。
+"""
+from __future__ import annotations
+
+import datetime
+import json
+import os
+from pathlib import Path
+
+STATE_DIR = Path("/var/lib/mcserver-restart")
+PENDING = STATE_DIR / "pending.json"
+PENDING_TMP = STATE_DIR / "pending.json.tmp"
+LOG = Path("/data/mcserver/logs/restart-window.log")
+
+TAG = "apt-hook"
+
+
+def _stamp() -> str:
+    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+
+
+def log(message: str) -> None:
+    """打印到 stdout（needrestart 会收进自己的日志）并尽力追加到统一日志。
+
+    日志写失败绝不影响登记结果：``/data`` 未挂载时也要能完成 pending 落盘。
+    """
+    line = "[%s] [%s] %s" % (_stamp(), TAG, message)
+    print(line, flush=True)
+    try:
+        with LOG.open("a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:
+        pass
+
+
+def read_previous() -> dict:
+    """读取上一次登记；首次登记或文件损坏都按「从零开始」处理。"""
+    try:
+        with PENDING.open(encoding="utf-8") as fh:
+            data = json.load(fh)
+        if not isinstance(data, dict):
+            return {}
+        return data
+    except Exception:
+        return {}
+
+
+def write_atomic(payload: dict) -> None:
+    """临时文件 + ``os.replace``：即使进程在写盘中途被杀也不会留下半个 JSON。"""
+    PENDING_TMP.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
+    os.replace(PENDING_TMP, PENDING)
+
+
+def main() -> int:
+    now = _stamp()
+    try:
+        STATE_DIR.mkdir(parents=True, exist_ok=True)
+        previous = read_previous()
+        first_seen = previous.get("first_seen") or now
+        try:
+            hits = int(previous.get("hits") or 0)
+        except (TypeError, ValueError):
+            hits = 0
+        write_atomic({
+            "first_seen": first_seen,
+            "last_seen": now,
+            "hits": hits + 1,
+        })
+        log(
+            "系统安全更新判定 mcserver 需重启 → 已登记 pending"
+            "（首次 %s，累计触发 %d 次）；实际重启交 05:40 窗口按冷却期执行"
+            % (first_seen, hits + 1)
+        )
+    except Exception as exc:  # noqa: BLE001 —— 任何异常都不得阻断 apt
+        log("登记 pending 失败（不阻断 apt）: %s: %s" % (type(exc).__name__, exc))
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/mcserver-restart-window.py
+++ b/mcserver-restart-window.py
@@ -1,6 +1,372 @@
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
+    2. JVM 比 pending 旧 —— 若 mcserver 进程是在补丁登记**之后**才启动的，说明补丁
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
+    MC_RESTART_DRY_RUN=1 python3 /opt/mcserver/restart-window.py   # 干跑：不发包不重启不改状态
+"""
+from __future__ import annotations
+
+import argparse
+import datetime
+import json
+import os
+import re
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import time
+from pathlib import Path
+
+SERVICE = "mcserver"
+MC_DIR = Path("/data/mcserver")
+LIB_DIR = "/opt/mcserver"                  # announce_stages / announce_helper 所在目录
+STATE_DIR = Path("/var/lib/mcserver-restart")
+PENDING = STATE_DIR / "pending.json"
+LAST_RESTART = STATE_DIR / "last-auto-restart.txt"
+LOG = MC_DIR / "logs" / "restart-window.log"
+
+COOLDOWN_DAYS = 7                          # 「不天天重启」的硬保证：两次自动重启间隔 ≥ 该值
+STAGES = ("2min", "1min", "10s")           # 与 announce_stages.STAGE_GAPS 配套
+ANNOUNCE_DEADLINE = 300                    # 播报阶段硬上限（秒），超时直接进入重启
+BOOT_VERIFY_TIMEOUT = 240                  # 重启后复验上限（秒）
+DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
+
+# decide() 的判定结果（也是 --status 的措辞来源）
+NO_PENDING = "no-pending"
+UNKNOWN_JVM = "unknown-jvm"
+ALREADY_EFFECTIVE = "already-effective"
+IN_COOLDOWN = "cooldown"
+NOT_RUNNING = "not-running"
+READY = "ready"
+
+
+def log(message: str) -> None:
+    line = "[%s] [window] %s" % (
+        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), message)
+    print(line, flush=True)
+    try:
+        with LOG.open("a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:
+        pass
+
+
+def systemctl(*args: str, timeout: int = 120) -> tuple[int, str, str]:
+    """统一封装 systemctl；异常也转成 rc=99，避免调用方区分异常路径。"""
+    try:
+        proc = subprocess.run(["systemctl", *args], capture_output=True, text=True,
+                              timeout=timeout)
+        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
+    except Exception as exc:  # noqa: BLE001
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def parse_systemd_time(raw: str) -> datetime.datetime | None:
+    """兼容两种来源的时间串，返回 naive datetime（丢弃时区缩写，本机单一时区）：
+
+      · systemd: ``Fri 2026-09-18 06:58:27 CST``
+      · 本脚本状态文件: ``2026-09-18 08:45:00``
+    """
+    raw = (raw or "").strip()
+    if not raw or raw in ("n/a", "-"):
+        return None
+    match = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)", raw)
+    if not match:
+        return None
+    clock = match.group(2)
+    if len(clock) == 5:
+        clock += ":00"
+    return datetime.datetime.strptime("%s %s" % (match.group(1), clock),
+                                      "%Y-%m-%d %H:%M:%S")
+
+
+def jvm_started_at() -> datetime.datetime | None:
+    """进程启动时刻（systemd 的 ActiveEnterTimestamp）；取不到返回 None。"""
+    rc, out, _ = systemctl("show", "-p", "ActiveEnterTimestamp", "--value", SERVICE)
+    return parse_systemd_time(out) if rc == 0 else None
+
+
+def read_pending() -> tuple[datetime.datetime | None, dict | None]:
+    """返回 (first_seen, 原始 pending 字典)；缺失/损坏 → (None, None|dict)。"""
+    try:
+        with PENDING.open(encoding="utf-8") as fh:
+            data = json.load(fh)
+        if not isinstance(data, dict):
+            return None, None
+        return parse_systemd_time(data.get("first_seen", "")), data
+    except Exception:
+        return None, None
+
+
+def read_last_restart() -> datetime.datetime | None:
+    try:
+        return parse_systemd_time(LAST_RESTART.read_text(encoding="utf-8"))
+    except Exception:
+        return None
+
+
+def write_last_restart(when: datetime.datetime | None = None) -> None:
+    stamp = (when or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
+    try:
+        LAST_RESTART.write_text(stamp, encoding="utf-8")
+    except Exception as exc:  # noqa: BLE001
+        log("写 last-auto-restart 失败: %s: %s" % (type(exc).__name__, exc))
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
+def decide(pending_ts: datetime.datetime | None,
+           jvm_ts: datetime.datetime | None,
+           last_ts: datetime.datetime | None,
+           active: bool,
+           now: datetime.datetime,
+           cooldown_days: float = COOLDOWN_DAYS) -> str:
+    """把四条判据收束成一个纯函数，便于 --status 与单测复用同一语义。"""
+    if pending_ts is None:
+        return NO_PENDING
+    if jvm_ts is None:
+        return UNKNOWN_JVM
+    if jvm_ts > pending_ts:
+        return ALREADY_EFFECTIVE
+    if last_ts is not None and (now - last_ts).total_seconds() < cooldown_days * 86400:
+        return IN_COOLDOWN
+    if not active:
+        return NOT_RUNNING
+    return READY
+
+
+def boot_evidence(restart_ts: float) -> tuple[bool | None, str]:
+    """返回 (是否启动完成, 说明)。
+
+    全文（尾部 5000 行）扫描，并要求日志文件确实已轮转为重启后的新文件。
+    返回 ``None`` 表示日志读不了（无法判定），与 ``False``（可读但未完成）区分。
+    """
+    path = MC_DIR / "logs" / "latest.log"
+    try:
+        if path.stat().st_mtime < restart_ts - 5:
+            return False, "log-not-rotated-yet"
+        with path.open(encoding="utf-8", errors="replace") as fh:
+            lines = fh.readlines()[-5000:]
+    except Exception as exc:  # noqa: BLE001
+        return None, "log-unreadable:%s" % exc
+    start_idx = None
+    for idx, line in enumerate(lines):
+        if "Starting minecraft server version" in line:
+            start_idx = idx
+    if start_idx is None:
+        return False, "no-starting-line"
+    for line in lines[start_idx:]:
+        if "Done (" in line:
+            return True, line.strip()[:160]
+    return False, "started-but-not-done"
+
+
+def load_announce_modules():
+    """按需导入公告模块；失败返回 (None, None)，由调用方降级。"""
+    sys.path.insert(0, LIB_DIR)
+    try:
+        import announce_helper as helper
+        import announce_stages as stages
+        return helper, stages
+    except Exception as exc:  # noqa: BLE001
+        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s"
+            % (type(exc).__name__, exc))
+        return None, None
+
+
+def announce_all() -> bool:
+    """三段播报；任一段失败都继续（补丁生效优先于播报）。返回是否降级。"""
+    helper, stages = load_announce_modules()
+    if helper is None or stages is None:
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
+        if DRY_RUN:
+            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
+        else:
+            try:
+                result = helper.send_say(str(MC_DIR), message, needle)
+            except Exception as exc:  # noqa: BLE001
+                result = {"ok": False, "stage": "exception",
+                          "error": "%s: %s" % (type(exc).__name__, exc)}
+            if result.get("ok"):
+                log("%s 播报已落地: %s" % (stage, result.get("detail")))
+            else:
+                degraded = True
+                log("%s 播报失败: stage=%s err=%s response=%s"
+                    % (stage, result.get("stage"),
+                       result.get("error") or result.get("detail"),
+                       result.get("response")))
+        gap = stages.STAGE_GAPS.get(stage, 0)
+        if time.time() + gap > deadline:
+            log("已达播报硬上限（%ds），跳过剩余等待直接进入重启" % ANNOUNCE_DEADLINE)
+            break
+        if not DRY_RUN:
+            time.sleep(gap)
+    return degraded
+
+
+def status() -> int:
+    """只读模式：不公告、不重启、不写状态文件。"""
+    pending_ts, pending = read_pending()
+    last = read_last_restart()
+    jvm = jvm_started_at()
+    _, active_raw, _ = systemctl("is-active", SERVICE)
+    active = active_raw.strip() == "active"
+    now = datetime.datetime.now()
+
+    print("mcserver 状态      :", active_raw or "unknown")
+    print("JVM 启动于         :", jvm)
+    print("pending            :", pending or "（无）")
+    print("上次自动重启        :", last or "（无记录）")
+    if pending_ts and last:
+        left = COOLDOWN_DAYS - (now - last).total_seconds() / 86400.0
+        print("冷却剩余           :", "已满足" if left <= 0 else "%.2f 天" % left)
+    verdict = decide(pending_ts, jvm, last, active, now)
+    wording = {
+        NO_PENDING: "无待重启登记 → 不重启",
+        UNKNOWN_JVM: "取 JVM 启动时间失败 → 本轮跳过（下一窗口重试）",
+        ALREADY_EFFECTIVE: "进程新于补丁登记 → 清账不重启",
+        IN_COOLDOWN: "冷却中 → 暂不重启",
+        NOT_RUNNING: "mcserver 未运行 → 清账不重启",
+        READY: "条件满足 → 会公告并重启",
+    }
+    print("下次判定           :", wording.get(verdict, verdict))
+    return 0
+
+
+def run_window() -> int:
+    t0 = time.time()
+    log("=== 重启窗口检查开始 DRY_RUN=%s 冷却=%d 天 ===" % (int(DRY_RUN), COOLDOWN_DAYS))
+    now = datetime.datetime.now()
+
+    pending_ts, pending = read_pending()
+    if pending_ts is None:
+        log("无 pending（本次系统更新无需重启或已处理）→ 退出，不公告不重启")
+        return 0
+    log("pending 首次登记于 %s（累计触发 %s 次）"
+        % (pending_ts, (pending or {}).get("hits", "?")))
+
+    jvm = jvm_started_at()
+    if jvm is None:
+        log("取 JVM 启动时间失败 → 保守跳过本轮（下一窗口重试）")
+        return 1
+    if jvm > pending_ts:
+        clear_pending("mcserver 已在此次补丁登记之后启动，补丁已在运行进程中生效")
+        return 0
+
+    last = read_last_restart()
+    if last is not None:
+        elapsed = (now - last).total_seconds()
+        if elapsed < COOLDOWN_DAYS * 86400:
+            log("冷却中：距上次自动重启 %.2f 天（< %d 天）→ 本轮不重启，保留 pending"
+                % (elapsed / 86400.0, COOLDOWN_DAYS))
+            log("=== 结束（未重启），耗时 %.1fs ===" % (time.time() - t0))
+            return 0
+
+    _, active_raw, _ = systemctl("is-active", SERVICE)
+    if active_raw.strip() != "active":
+        clear_pending("mcserver 当前未运行（%s），下次启动即使用新库"
+                      % (active_raw or "unknown"))
+        return 0
+
+    before = jvm
+    degraded = announce_all()                    # 播报失败也继续
+
+    if DRY_RUN:
+        log("[dry-run] 条件全部满足 → 本应执行 systemctl restart %s 并复验；"
+            "此处不动。degraded=%s" % (SERVICE, degraded))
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
+    ok, detail, after = False, "not-checked", None
+    deadline = time.time() + BOOT_VERIFY_TIMEOUT
+    while time.time() < deadline:
+        _, active_now, _ = systemctl("is-active", SERVICE)
+        if active_now.strip() == "active":
+            after = jvm_started_at()
+            if after is not None and after != before:
+                ok, detail = boot_evidence(restart_ts)
+                if ok is True:
+                    break
+        time.sleep(3)
+
+    if ok is True:
+        log("重启复验 PASS: ActiveEnterTimestamp %s → %s 且日志出现启动完成行 → %s"
+            % (before, after, detail))
+        write_last_restart()
+        clear_pending("重启完成并复验通过")
+    else:
+        log("!! 重启复验 FAIL(在 %ds 内): %s（ActiveEnter %s → %s）"
+            "→ 保留 pending，下一窗口重试"
+            % (BOOT_VERIFY_TIMEOUT, detail, before, after))
+    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
+    return 0
+
+
+def main(argv: list[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(description="mcserver 自动重启窗口")
+    parser.add_argument("--status", action="store_true",
+                        help="只读打印当前状态与下次判定")
+    args = parser.parse_args(argv)
+    if args.status:
+        return status()
+    return run_window()
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/needrestart-hook-mcserver.py
+++ b/needrestart-hook-mcserver.py
@@ -1,6 +1,192 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement needrestart-hook-mcserver.py."""
+"""needrestart 重启拦截器 —— 系统安全更新自动重启 mcserver 之前，先向全服播报。
+
+部署位置（**文件名必须等于完整服务名**，见 needrestart 3.6 `restart_cmd()`）：
+    /etc/needrestart/restart.d/mcserver.service      chmod 755 root:root
+调用约定：needrestart 以 ``system(<脚本绝对路径>)`` 调用，**不传任何参数**；
+          脚本本身与目标服务一一对应（与发行版自带的 restart.d/dbus.service 同理）。
+
+背景（2026-09-16 复盘）
+  Ubuntu 24.04 起 needrestart 在 APT 钩子内以 'a'（自动）模式重启「仍在使用旧库的
+  运行中服务」，mcserver 不在 ``$nrconf{override_rc}`` 名单内 ⇒ 每逢「真的有包升级」的
+  日子（09-12 / 09-16 实测两次），清晨 06:00~07:00 窗口内 mcserver 被无预警重启，
+  在线玩家收到 “Server closed” 被直接踢出。该路径完全绕开公告链路（规则0.25）。
+  服主 2026-09-16 裁定：**重启本身保留**（安全补丁必须真正生效），但**重启前必须发公告**。
+
+设计要点
+  1. 公告为「尽力而为」——任何一步失败都不阻止重启（补丁生效优先于播报）。
+  2. 三段式 T-2min / T-1min / T-10s，文案与配色取 announce_stages.py（单一事实源，
+     与人工公告 announce.py 逐字节同源，规则0.24 重启维护类=整条红 §c）。
+  3. 重启后复验生效（规则0.20#4）：轮询 ``systemctl is-active`` + 日志出现新的 ``Done (``。
+  4. 全链路超时（规则0.15）：统一 deadline 硬上限；发包 socket 12s、日志回读有界。
+  5. 干跑：环境变量 MC_RESTART_DRY_RUN=1 → 只组装并打印文案，不发包、不重启。
+  6. 零凭据落盘：RCON 口令由 announce_helper 在**本机内存**读 server.properties，
+     不落盘、不回显、不出机、不进 argv（规则0.8 / 0.24 凭据铁律）。
+
+注意：v1 仅负责「公告 + 立即重启」。若部署了 restart-guard v2（只登记 pending、
+由 05:40 窗口统一重启），则以 v2 为准，本文件不应再放进 restart.d。
+"""
+from __future__ import annotations
+
+import datetime
+import os
+import subprocess
 import sys
-print("TODO")
-sys.exit(2)
+import time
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
+
+DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
+
+
+def log(message: str) -> None:
+    line = "[%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), message)
+    print(line, flush=True)
+    try:
+        with open(LOG, "a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:
+        pass
+
+
+def last_boot_state() -> tuple[bool | None, str]:
+    """返回 (是否已出现新的 Starting 行且其后出现 Done, 说明)。
+
+    用于重启后判据：最新的 ``Starting minecraft server version`` 之后若出现
+    ``Done (``，即认为本轮启动完成（比按文件偏移读更抗日志轮转）。
+    日志读不了时返回 ``None``（无法判定），不要把「读不到」误判成「没启动」。
+    """
+    try:
+        with open(MC_DIR + "/logs/latest.log", encoding="utf-8", errors="replace") as fh:
+            lines = fh.readlines()[-400:]
+    except Exception as exc:  # noqa: BLE001
+        return None, "log-unreadable:%s" % exc
+    start_idx = None
+    for idx, line in enumerate(lines):
+        if "Starting minecraft server version" in line:
+            start_idx = idx
+    if start_idx is None:
+        return False, "no-starting-line"
+    for line in lines[start_idx:]:
+        if "Done (" in line:
+            return True, line.strip()[:160]
+    return False, "started-but-not-done"
+
+
+def systemctl(*args: str, timeout: int = 120) -> tuple[int, str, str]:
+    try:
+        proc = subprocess.run(["systemctl", *args], capture_output=True, text=True,
+                              timeout=timeout)
+        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
+    except Exception as exc:  # noqa: BLE001
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def announce_all() -> bool:
+    """三段式播报。返回是否有任意一段失败（失败也继续，不阻断重启）。"""
+    sys.path.insert(0, LIB_DIR)
+    try:
+        import announce_helper as helper
+        import announce_stages as stages
+    except Exception as exc:  # noqa: BLE001
+        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s"
+            % (type(exc).__name__, exc))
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
+        if DRY_RUN:
+            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
+            continue
+
+        try:
+            result = helper.send_say(MC_DIR, message, needle)
+        except Exception as exc:  # noqa: BLE001
+            result = {"ok": False, "stage": "exception",
+                      "error": "%s: %s" % (type(exc).__name__, exc)}
+        if result.get("ok"):
+            log("%s 播报已落地: %s" % (stage, result.get("detail")))
+        else:
+            degraded = True
+            log("%s 播报失败: stage=%s err=%s response=%s"
+                % (stage, result.get("stage"),
+                   result.get("error") or result.get("detail"),
+                   result.get("response")))
+        gap = stages.STAGE_GAPS.get(stage, 0)
+        if time.time() + gap > deadline:
+            log("已达播报硬上限（%ds），跳过剩余等待，直接进入重启" % ANNOUNCE_DEADLINE)
+            break
+        time.sleep(gap)
+    return degraded
+
+
+def main() -> int:
+    t0 = time.time()
+    log("=== needrestart 请求重启 %s（系统安全更新后自动重启）DRY_RUN=%s ==="
+        % (SERVICE, int(DRY_RUN)))
+    try:
+        before_rc, before_out, _ = systemctl("is-active", SERVICE)
+        log("重启前状态: is-active rc=%d out=%r" % (before_rc, before_out))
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
+    # 复验生效（规则0.20#4）
+    ok, detail = False, "not-checked"
+    deadline = time.time() + BOOT_VERIFY_TIMEOUT
+    while time.time() < deadline:
+        _, active_out, _ = systemctl("is-active", SERVICE)
+        if active_out.strip() == "active":
+            ok, detail = last_boot_state()
+            if ok is True:
+                break
+        time.sleep(3)
+
+    if ok is True:
+        log("重启复验 PASS: is-active=active 且日志出现启动完成行 → %s" % detail)
+    else:
+        log("!! 重启复验 FAIL(在 %ds 内): is-active 与 Done( 判据未同时满足: %s"
+            % (BOOT_VERIFY_TIMEOUT, detail))
+    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
+    return 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/p1-mga-supervise.py
+++ b/p1-mga-supervise.py
@@ -1,6 +1,712 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement p1-mga-supervise.py."""
+"""B-141 P1 玩法启用（《建筑大师》子服 mg-a 上物理机）· 只读监督校验器
+
+用途
+    把执行方案 `P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md` 的 §6 分步判据
+    固化成「可重放命令 + 输出特征」，供服主/监督会话随时抽查（规则0.27 抽查制）。
+
+性质（重要）
+    * 全程只读：仅 ssh 执行 is-active / grep / ls / stat / sha256sum / ss /
+      systemd-analyze verify —— 不写服务器、不 reload、不启停任何服务
+      （规则0.6 / 0.9 / 0.14）。
+    * 零凭据回显：RCON 口令、Velocity secret 一律只输出「是否一致/是否已设置」，
+      绝不打印原文（规则0.8）。
+
+判定语义
+    PASS    已具备且与判据一致
+    FAIL    已存在但与判据不符（**这是要停手的问题**）
+    PENDING 该步尚未执行（产物不存在）——执行中的正常状态，不是错误
+    WARN    能跑但需人确认
+    MANUAL  必须人工/OP 实测（如 §5.2 G1~G8 灰度清单、S6 的四项区块普查）
+
+用法
+    python p1-mga-supervise.py                 # 全量（事前门 + 事前步 + 事后步）
+    python p1-mga-supervise.py --phase pre     # 只跑事前（开工前自检）
+    python p1-mga-supervise.py --phase post    # 只跑事后（销账前自检）
+    python p1-mga-supervise.py --json          # 机器可读输出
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
+# ⚠️ 2026-09-19 20:1x 修：旧写法把 0.1.9 写死在命令里，B-144 换成 0.2.0 后误报
+#    "jar 未落位"（假 PENDING）。现改为"按版本识别 + 指纹比对"，并把未登记指纹判为
+#    FAIL（防"来源不明的新 jar 混入"）。
+KNOWN_JARS = {
+    "TaleTownBuildBattle-0.1.9.jar": JAR_SHA256,                                        # B-141 部署件（V1）
+    "TaleTownBuildBattle-0.2.0.jar": "941d1196062add7ccc1f321bd57aaf5c0f47400b9d6b791336d18c7fd4e7d0a4",  # B-144 部署件
+}
+MG = "/data/mcserver/instances/mg-a"
+MAIN_WL_SENTINEL = 243          # 主服白名单规模（2026-09-19 实测）——mg-a 绝不等于它（灰度铁律）
+PLOT_HEIGHT_EXPECT = 35         # 服主 2026-09-19 复裁（相对格心语义，F-4）
+EXPECT_AFFINITY = "20-21"       # registry：E 核 20-21（C2 禁混绑）
+EXPECT_APC = "2"                # 与 affinity 项数配对（规则0.22 速查表）
+FORBIDDEN_UNIT = ("HeapDumpOnOutOfMemoryError",)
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
+    ⚠️ 落坑留证：本文件在 Windows 上是 CRLF，直接把脚本喂给远端 ``bash -s`` 会因
+    ``\\r`` 被当成命令字符而中断（表现为 ``for ... do\\r`` 语法错、脚本后半段静默
+    不执行）。因此发送前必须归一化换行为 LF，并按字节流写入。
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
+        return 124, "TIMEOUT after %ds" % timeout
+    except FileNotFoundError:
+        return 127, "ssh 不可用"
+
+
+class Report:
+    """收集检查行，按严重度排序输出；有 FAIL 时退出码为 1。"""
+
+    def __init__(self) -> None:
+        self.rows: list[tuple[str, str, str, str]] = []   # (level, id, title, detail)
+
+    def add(self, level: str, cid: str, title: str, detail: str = "") -> None:
+        self.rows.append((level, cid, title, detail))
+
+    def count(self, level: str) -> int:
+        return sum(1 for row in self.rows if row[0] == level)
+
+    def emit(self, as_json: bool) -> int:
+        order = {"FAIL": 0, "WARN": 1, "PENDING": 2, "PASS": 3, "MANUAL": 4, "INFO": 5}
+        rows = sorted(self.rows, key=lambda row: (order.get(row[0], 9), row[1]))
+        if as_json:
+            print(json.dumps(
+                {"rows": [{"level": l, "id": i, "title": t, "detail": d}
+                          for l, i, t, d in rows],
+                 "summary": {k: self.count(k) for k in
+                             ("FAIL", "WARN", "PENDING", "PASS", "MANUAL", "INFO")}},
+                ensure_ascii=False, indent=1))
+        else:
+            icon = {"PASS": "[PASS]", "FAIL": "[FAIL]", "PENDING": "[--  ]",
+                    "WARN": "[WARN]", "MANUAL": "[人验]", "INFO": "[INFO]"}
+            for level, cid, title, detail in rows:
+                line = "%s %-6s %s" % (icon.get(level, level), cid, title)
+                if detail:
+                    line += "  —— %s" % detail
+                print(line)
+            print()
+            print("合计: PASS=%d  FAIL=%d  WARN=%d  PENDING=%d  MANUAL=%d"
+                  % (self.count("PASS"), self.count("FAIL"), self.count("WARN"),
+                     self.count("PENDING"), self.count("MANUAL")))
+        return 1 if self.count("FAIL") else 0
+
+
+def kv(text: str) -> dict[str, str]:
+    """解析远端脚本的 ``KEY=VALUE`` 行；只认行首键，忽略缩进行。"""
+    out: dict[str, str] = {}
+    for line in text.splitlines():
+        if "=" in line and not line.startswith((" ", "\t")):
+            key, _, value = line.partition("=")
+            out[key.strip()] = value.strip()
+    return out
+
+
+def _read_text(path: str, limit: int | None = None) -> str:
+    if not os.path.exists(path):
+        return ""
+    try:
+        with open(path, encoding="utf-8", errors="replace") as fh:
+            return fh.read() if limit is None else fh.read(limit)
+    except OSError:
+        return ""
+
+
+# ------------------------------------------------------------------ 事前门（本地）
+def gate_checks(rep: Report) -> None:
+    """开工前的本地门禁：证据包、demand-gate、看板、注册表、方案残留、CHANGELOG。"""
+    demands = os.path.join(ROOT, "_demands", "B-141")
+    if os.path.isdir(demands):
+        files = sorted(os.listdir(demands))
+        need = [f for f in files if f[:2] in ("01", "02", "03", "04", "05")]
+        if len(need) >= 5:
+            rep.add("PASS", "G-1", "证据包 _demands/B-141 就位（01~05）", ",".join(need))
+        else:
+            rep.add("FAIL", "G-1", "证据包文件不齐", "只有 %s" % files)
+    else:
+        rep.add("FAIL", "G-1", "证据包 _demands/B-141 不存在 ⇒ 写锁会被门禁拒发（rc=3）",
+                "cp -r _demands/_TEMPLATE _demands/B-141 后填 01~05（含预测列）")
+
+    rc, out = 0, ""
+    try:
+        proc = subprocess.run([sys.executable, os.path.join(ROOT, "demand-gate.py"),
+                               "--demand", "B-141", "--stage", "pre-exec"],
+                              capture_output=True, text=True, encoding="utf-8",
+                              errors="replace", cwd=ROOT, timeout=120)
+        rc, out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
+    except Exception as exc:  # noqa: BLE001
+        rc, out = 99, str(exc)
+    if rc == 0:
+        rep.add("PASS", "G-2", "demand-gate B-141 pre-exec 通过")
+    else:
+        rep.add("FAIL", "G-2", "demand-gate B-141 pre-exec rc=%d（门禁不过）" % rc,
+                out.strip().splitlines()[0] if out.strip() else "")
+
+    board = _read_text(os.path.join(ROOT, "BATCH_BOARD.md"))
+    match = re.search(r"^### .*B-141.*$", board, re.M)
+    head = match.group(0) if match else "(未找到 B-141 卡)"
+    if "待服主批准" in head or "未执行" in head:
+        rep.add("WARN", "G-3", "看板 B-141 仍标『待批准/未执行』", head[:120])
+    else:
+        rep.add("PASS", "G-3", "看板 B-141 状态非『待批准』", head[:120])
+
+    registry = _read_text(os.path.join(ROOT, "PLUGIN_COMMAND_REGISTRY.md"))
+    if "TaleTownBuildBattle" in registry and "§1.6d" in registry:
+        rep.add("PASS", "G-4", "规则0.5 前置：/ttbb 已登记注册表 §1.6d")
+    else:
+        rep.add("FAIL", "G-4", "命令注册表缺 /ttbb ⇒ 禁止部署（规则0.5）")
+
+    plan = _read_text(os.path.join(ROOT,
+                                   "P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md"))
+    stale = len(re.findall(r"建议显式写\s*\*{0,2}115", plan))
+    if stale > STALE_115_MAX:
+        rep.add("FAIL", "G-5",
+                "方案内仍有 %d 处『建议显式写 115』残留（服主已复裁 35）" % stale,
+                "照抄会写出 Y194 上限 > 墙顶 121 ⇒ 公平闸失效")
+    else:
+        rep.add("PASS", "G-5", "方案内无 115 残留")
+
+    changelog = _read_text(os.path.join(ROOT, "CHANGELOG.md"), 400_000)
+    rep.add("PASS" if "B-141" in changelog else "PENDING", "G-6",
+            "CHANGELOG 已见 B-141 条目" if "B-141" in changelog
+            else "CHANGELOG 尚无 B-141 执行条目")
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
+    """事前步：基线、备份、载体、jar、世界、unit、properties、配置。"""
+    rc, out = ssh(PHY, PRE_SCRIPT)
+    if rc != 0 and "HOST=" not in out:
+        rep.add("FAIL", "S1", "物理机只读探测失败 rc=%d" % rc, out.strip()[:160])
+        return
+    d = kv(out)
+    rep.add("INFO", "S1", "基线",
+            "mcserver=%s since=%s ERROR=%s load=%s mem_avail=%sG disk_avail=%s"
+            % (d.get("MC_ACTIVE"), d.get("MC_ENTER"), d.get("MC_ERR"),
+               d.get("LOAD"), d.get("MEMAVAIL"), d.get("DISKAVAIL")))
+
+    for key, cid, title in (("BAK_V", "S2", "velocity.toml.bak.B141-*"),
+                            ("BAK_S", "S2", "server.properties.bak.B141-*")):
+        count = int(d.get(key, "0") or 0)
+        size = d.get(key + "_SZ", "NA")
+        if count >= 1 and size not in ("NA", "0", ""):
+            rep.add("PASS", cid, "备份就位 %s" % title, "%d 个, 最大 %s B" % (count, size))
+        elif count >= 1:
+            rep.add("FAIL", cid, "备份疑似空文件 %s" % title, "size=%s" % size)
+        else:
+            rep.add("PENDING", cid, "备份未做 %s" % title)
+
+    dirs = [k for k in ("plugins", "config", "logs", "world")
+            if d.get("DIR_" + k) == "yes"]
+    rep.add("PASS" if len(dirs) == 4 else "PENDING", "S3", "目录骨架",
+            "%d/4 (%s)" % (len(dirs), ",".join(dirs) or "无"))
+
+    carrier = d.get("CARRIER", "NA")
+    if carrier == CARRIER_SHA256:
+        rep.add("PASS", "S4", "载体指纹 == 方案", carrier[:16] + "…")
+    elif carrier in ("NA", ""):
+        rep.add("FAIL", "S4", "取不到 /data/mcserver/paper-26.2-119.jar 指纹", carrier)
+    else:
+        rep.add("FAIL", "S4", "载体指纹不符 ⇒ 停手", carrier[:16] + "…")
+
+    jar_name = d.get("JAR_NAME", "none")
+    jar = d.get("JAR", "NA")
+    want = KNOWN_JARS.get(jar_name)
+    if jar_name in ("none", "") or not jar:
+        rep.add("PENDING", "S5", "mg-a 插件 jar 未落位")
+    elif want and jar == want:
+        rep.add("PASS", "S5", "插件 jar %s 指纹 == 登记值" % jar_name, jar[:16] + "…")
+    elif jar in KNOWN_JARS.values():
+        rep.add("WARN", "S5",
+                "jar 指纹命中已登记版本，但文件名 %s 对不上 ⇒ 核对版本号是否写错" % jar_name,
+                jar[:16] + "…")
+    else:
+        rev = "；回滚目标（0.1.9）= " + JAR_SHA256[:16] + "…"
+        rep.add("FAIL", "S5", "插件 jar %s 指纹未登记 ⇒ 停手核对来源与变更单" % jar_name,
+                jar[:16] + "…" + rev)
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
+                "%s (%s B)" % (region, d.get("REGION_SZ")))
+        rep.add("MANUAL", "S6", "四项区块验收（方案 S6-⑤）",
+                "water/stone/deepslate=0 · 无 mob_spawner/trial_spawner/vault/chest · "
+                "entities=0 · 逐绝对 Y 与制品一致")
+    else:
+        rep.add("PENDING", "S6", "mg-a 世界/模型未落位")
+
+    if d.get("PG") == "no":
+        rep.add("PENDING", "S6b", "paper-global.yml 未落位")
+    else:
+        enabled = d.get("PG_ENABLED")
+        online = d.get("PG_ONLINEMODE")
+        match = d.get("PG_SECRET_MATCH")
+        ok = (enabled == "True" and online == "True" and match == "yes")
+        rep.add("PASS" if ok else "FAIL", "S6b",
+                "Velocity 转发 enabled=%s online-mode=%s secret匹配=%s"
+                % (enabled, online, match),
+                "" if ok else "日志零 ERROR 也会 UUID 静默翻转 ⇒ 停手补写")
+
+    if d.get("UNIT") != "yes":
+        rep.add("PENDING", "S7", "mc-mg-a.service 未落盘")
+    else:
+        affinity = d.get("UNIT_AFFINITY", "")
+        apc, apc_n = d.get("UNIT_APC"), d.get("UNIT_APC_N")
+        gc, gc_roll, heapdump = (d.get("UNIT_GC"), d.get("UNIT_GCROLL"),
+                                 d.get("UNIT_HEAPDUMP"))
+        verify_lines = d.get("UNIT_VERIFY_LINES", "NA")
+        if affinity != EXPECT_AFFINITY:
+            rep.add("FAIL", "S7",
+                    "CPUAffinity=%r ≠ %s（规则0.22：空格=仅两核且跨核语义）"
+                    % (affinity, EXPECT_AFFINITY))
+        elif apc != EXPECT_APC or apc_n != "1":
+            rep.add("FAIL", "S7",
+                    "APC=%s 次数=%s（须与 affinity 项数配对）" % (apc, apc_n))
+        elif gc != "1" or gc_roll != "1":
+            rep.add("FAIL", "S7",
+                    "GC 日志写法不符（Xlog:gc×%s, 滚动上限×%s）" % (gc, gc_roll))
+        elif heapdump != "0":
+            rep.add("FAIL", "S7",
+                    "unit 含 HeapDumpOnOutOfMemoryError（方案判据要求 =0）")
+        else:
+            rep.add("PASS", "S7", "unit 五项合规",
+                    "affinity=%s APC=%s 堆=%s instance标记=%s 载体=%s"
+                    % (affinity, apc, d.get("UNIT_HEAP"),
+                       d.get("UNIT_INST"), d.get("UNIT_CARRIER")))
+        if verify_lines not in ("0", "NA", ""):
+            head = d.get("UNIT_VERIFY_HEAD", "")
+            if "not found" in head:
+                rep.add("WARN", "S7", "systemd-analyze verify 报未找到（环境路径）",
+                        head[:120])
+            else:
+                rep.add("FAIL", "S7",
+                        "systemd-analyze verify 有 %s 行输出（判据=无输出）" % verify_lines,
+                        head[:160])
+        if d.get("UNIT_HEAP") != "-Xmx4G":
+            rep.add("FAIL", "S7",
+                    "堆 %s ≠ 4G（规则0.22 玩法槽=4G）" % d.get("UNIT_HEAP"))
+
+    if d.get("SP") != "yes":
+        rep.add("PENDING", "S8", "mg-a server.properties 未落位")
+    else:
+        expected = {"SP_white-list": "true", "SP_enforce-whitelist": "true",
+                    "SP_online-mode": "false", "SP_server-ip": "127.0.0.1",
+                    "SP_server-port": "25569", "SP_enable-rcon": "true",
+                    "SP_rcon.port": "25578", "SP_rcon.ip": "127.0.0.1",
+                    "SP_generate-structures": "false", "SP_level-name": "world",
+                    "SP_view-distance": "8", "SP_max-players": "12"}
+        bad = ["%s=%r≠%s" % (key[3:], d.get(key), value)
+               for key, value in expected.items()
+               if (d.get(key) or "").strip() != value]
+        if bad:
+            rep.add("FAIL", "S8", "server.properties 与判据不符", "; ".join(bad))
+        else:
+            rep.add("PASS", "S8", "server.properties 12 项判据全中")
+        if d.get("SP_rcon.password") != "SET":
+            rep.add("FAIL", "S8",
+                    "mg-a rcon.password 未设置（须随机生成且只写 panel_config.json）")
+        if (d.get("SP_level-type") or "").find("flat") < 0:
+            rep.add("WARN", "S8",
+                    "level-type=%r（虚空世界应为 flat + 空层）" % d.get("SP_level-type"))
+        whitelist = d.get("WL_MG_N")
+        if whitelist is None:
+            rep.add("FAIL", "S8", "mg-a whitelist.json 缺失 ⇒ L1 硬闸不存在（灰度铁律）")
+        elif whitelist == "0":
+            rep.add("FAIL", "S8", "mg-a whitelist.json 空表 ⇒ 谁都进不去（G1/G4/G5 不可达）")
+        elif int(whitelist) > 3:
+            level = "FAIL" if int(whitelist) >= MAIN_WL_SENTINEL else "WARN"
+            rep.add(level, "S8", "mg-a 白名单 %s 条（灰度期应 ≤3）" % whitelist,
+                    "疑似照搬主服名单" if int(whitelist) >= MAIN_WL_SENTINEL else "")
+        else:
+            rep.add("PASS", "S8", "mg-a 白名单 %s 条（≤3）" % whitelist,
+                    "非白名单账号须实测被拒 = G2 核心判据")
+        if d.get("OPS_MG_OWNER") not in ("1", None):
+            rep.add("WARN", "S8", "ops.json 未见 tenjun1412", d.get("OPS_MG_OWNER", ""))
+
+    if d.get("CFG") == "no":
+        rep.add("PENDING", "S8c", "mg-a 插件 config.yml 未落位")
+    else:
+        height = d.get("CFG_PLOT_HEIGHT")
+        running = d.get("MG_ACTIVE_NOW") == "active"
+        if height in ("35", "35.0"):
+            rep.add("PASS", "S8c", "plot_height=35（相对格心，上限 Y114 < 墙顶）")
+        elif height == "'MISSING'":
+            if running:
+                rep.add("FAIL", "S8c",
+                        "实例已在跑但 plot_height 未写入 ⇒ 默认 200 = 可飞越墙体（F-4 未落地）")
+            else:
+                rep.add("WARN", "S8c",
+                        "配置未完成：plot_height 未写入（缺键=代码默认 200）",
+                        "写 config 时必须显式写 35；玩家进入对局前必须补齐")
+        else:
+            rep.add("FAIL", "S8c",
+                    "plot_height=%s ≠ 35 ⇒ 公平闸失效（停手改配置）" % height)
+        if d.get("CFG_ALLOW_DIRECT") != "True":
+            rep.add("WARN", "S8c",
+                    "allow_direct_join=%s（灰度期应为 true，F-3）"
+                    % d.get("CFG_ALLOW_DIRECT"))
+        rep.add("INFO", "S8c", "灰度期其余配置",
+                "allowed_player_commands=%s lobby_radius=%s lobby_platform_y=%s "
+                "plots=%s arena=%s target=%s"
+                % (d.get("CFG_ALLOWED_PCMD"), d.get("CFG_LOBBY_RADIUS"),
+                   d.get("CFG_LOBBY_PY"), d.get("CFG_PLOTS"),
+                   d.get("CFG_ARENA"), d.get("CFG_TARGET")))
+        spawn = (d.get("CFG_SPAWN") or "").strip()
+        if "320," in spawn and "55," in spawn:
+            rep.add("FAIL", "S8b",
+                    "回城兜底点仍是测试机主城坐标 ⇒ 兜底会把玩家丢进虚空（F-10）",
+                    spawn[:120])
+        elif spawn and spawn not in ("None", "null", "{}"):
+            rep.add("PASS", "S8b",
+                    "回城兜底点已重设（须人工核对坐标落在 mg-a 世界大厅）", spawn[:120])
+        else:
+            # ⚠️ 2026-09-19 修：JSON 序列化的 null（Python None）曾被当作有效值判
+            # PASS —— 假通过
+            rep.add("PENDING", "S8b",
+                    "回城兜底点未设置（S8b：/ttbb setspawn 后 locations.spawn 才非空）")
+
+    rebuild = d.get("REBUILD_TOOL") not in ("none", "", None)
+    rep.add("PASS" if rebuild else "PENDING", "S12p",
+            "世界一键重建脚本" if rebuild
+            else "§5.5.1 重建脚本未落盘（S12 前须空跑一次）")
+    worldbak = int(d.get("WORLDBAK_N") or 0)
+    rep.add("PASS" if worldbak >= 1 else "PENDING", "S12p",
+            "重建空跑留证 world.bak.* × %d" % worldbak)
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
+# ⚠️ 2026-09-19 15:31 修：Linux 上绑定 127.0.0.1 会显示成 IPv4 映射形式
+# `[::ffff:127.0.0.1]:25569`，旧写法只认 `127.0.0.1:25569` 会把合规的回环监听
+# 误判为"非回环"（假 FAIL）。三种回环写法都要认。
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
+    """事后步：进程/日志/监听/代理路由/残留。"""
+    rc, out = ssh(PHY, POST_SCRIPT)
+    if rc != 0 and "MG_ACTIVE=" not in out:
+        rep.add("FAIL", "S9", "物理机只读探测失败 rc=%d" % rc, out.strip()[:160])
+        return
+    d = kv(out)
+    if d.get("MG_ACTIVE") == "active":
+        rep.add("PASS", "S9", "mc-mg-a 已 active")
+    else:
+        rep.add("PENDING", "S9", "mc-mg-a 未运行（%s）" % d.get("MG_ACTIVE"))
+    if d.get("MG_LOG"):
+        done = d.get("MG_DONE", "0")
+        rep.add("PASS" if done != "0" else "FAIL", "S9",
+                "启动完成判据 Done( ×%s · 插件 Enabling ×%s · ERROR=%s"
+                % (done, d.get("MG_ENABLING"), d.get("MG_ERR")))
+        if d.get("MG_ENABLING") == "0":
+            rep.add("FAIL", "S9/V10",
+                    "日志无 Enabling TaleTownBuildBattle（插件没加载=白跑）")
+        if d.get("MG_FWD_ERR") not in ("0", "NA"):
+            rep.add("WARN", "S9/V11",
+                    "转发链失败特征命中 %s 次" % d.get("MG_FWD_ERR"))
+    else:
+        rep.add("PENDING", "S9", "mg-a 日志不存在（尚未首启）")
+    listen = d.get("LISTEN_25569")
+    if listen in (None, "0"):
+        rep.add("PENDING", "S9", "25569 未监听")
+    else:
+        rep.add("PASS" if d.get("LISTEN_25569_NONLOCAL") == "0" else "FAIL", "S9",
+                "25569 监听 %s 行，非回环行 %s（须仅 127.0.0.1）"
+                % (listen, d.get("LISTEN_25569_NONLOCAL")))
+    rep.add("PASS" if d.get("MG_RCON_LISTEN", "0") != "0" else "PENDING", "S9",
+            "RCON 25578 已监听" if d.get("MG_RCON_LISTEN", "0") != "0"
+            else "RCON 25578 未监听")
+
+    if d.get("VEL_MGA_LINE"):
+        rep.add("PASS", "S10", "velocity.toml 已启用 mg-a 条目",
+                d.get("VEL_MGA_LINE", "")[:90])
+    elif d.get("VEL_MGA_COMMENTED"):
+        rep.add("PENDING", "S10", "velocity.toml 中 mg-a 行仍被注释",
+                d.get("VEL_MGA_COMMENTED", "")[:90])
+    else:
+        rep.add("FAIL", "S10", "velocity.toml 找不到 mg-a 条目（被删或改名）")
+    rep.add("INFO", "S10", "velocity 状态 / try 路由",
+            "%s | try=%s" % (d.get("VEL_ACTIVE"), d.get("VEL_TRY")))
+
+    tmp_residue = d.get("TMP_RESIDUE", "0")
+    rep.add("PASS" if tmp_residue in ("0", "") else "WARN", "S13",
+            "/tmp 本批残留名 %s 条（规则0.15）" % tmp_residue)
+    py_residue = d.get("PY_RESIDUE", "0")
+    rep.add("PASS" if py_residue in ("0", "") else "WARN", "S13",
+            "疑似残留 python 进程 %s 个（须确认非本批）" % py_residue)
+
+
+def local_post_checks(rep: Report) -> None:
+    """事后本地检查：架构校验、面板检查、载体行同步、看板销账。"""
+    for cid, cmd in (("S11", [sys.executable, "verify-architecture.py"]),
+                     ("S11b", [sys.executable, "panel-check.py"])):
+        try:
+            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
+                                  errors="replace", cwd=ROOT, timeout=180)
+            blob = (proc.stdout or "") + (proc.stderr or "")
+            if cid == "S11":
+                match = re.search(r"VIOLATION=(\d+)", blob)
+                if match:
+                    rep.add("PASS" if match.group(1) == "0" else "FAIL", cid,
+                            "verify-architecture VIOLATION=%s" % match.group(1))
+                else:
+                    rep.add("WARN", cid, "verify-architecture 输出无 VIOLATION 计数",
+                            blob.strip()[-120:])
+            else:
+                rep.add("PASS" if proc.returncode == 0 else "FAIL", cid,
+                        "panel-check rc=%d" % proc.returncode,
+                        "" if proc.returncode == 0 else blob.strip()[-140:])
+        except Exception as exc:  # noqa: BLE001
+            rep.add("WARN", cid, "%s 执行异常" % cmd[1], str(exc)[:120])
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
+            path = os.path.join(dirpath, filename)
+            try:
+                with open(path, encoding="utf-8", errors="replace") as fh:
+                    found = carrier in fh.read()
+            except OSError:
+                continue
+            if not found:
+                continue
+            if filename in authoritative:
+                hits.append(filename)
+            else:
+                historical += 1
+    rep.add("PASS" if not hits else "PENDING", "S14",
+            "载体行三处权威文档已同步（零命中）" if not hits
+            else "三处权威文档仍有 %d 处旧载体路径 ⇒ S14 未完成" % len(hits),
+            ", ".join(hits[:5]))
+    rep.add("INFO", "S14", "历史文档（AUDIT/CHANGELOG 等）含旧载体路径 %d 处" % historical,
+            "历史记录按惯例不回改，不计入 S14 判据")
+
+    board = _read_text(os.path.join(ROOT, "BATCH_BOARD.md"), 600_000)
+    start = board.find("B-141")
+    segment = board[start:start + 4000] if start >= 0 else ""
+    if "已销账" in segment or "销账" in segment[:2000]:
+        rep.add("PASS", "S14", "看板 B-141 已见销账字样")
+    else:
+        rep.add("PENDING", "S14", "看板 B-141 尚未销账")
+
+
+def manual_items(rep: Report) -> None:
+    """无法自动判定的项统一标 MANUAL，避免把「没验」伪装成「通过」。"""
+    rep.add("MANUAL", "S12",
+            "灰度清单 G1~G8 实机验收（G2 ＝ **主服白名单内、但不在 mg-a 灰度名单**"
+            "的账号 `/server mg-a` 被拒）",
+            "⚠️ 2026-09-19 22:2x 修正口径：**\"非白名单小号\"不可达且冗余** —— 代理 "
+            "`try=[\"survival\"]` ＋ 主服 `enforce-whitelist=true` ⇒ 没有主服白名单的人"
+            "连主服都进不去、根本没机会敲 `/server`；真正要验的是「能进主服(244 人)、"
+            "但不在 mg-a 灰度名单(3 人)」的账号被 mg-a 白名单挡住 —— 这是灰度期"
+            "「普通玩家进不来小游戏」的唯一防线；G6 用 RCON 25578 跑 ttbb status；"
+            "G7 比对主服 ERROR 基线")
+    rep.add("MANUAL", "S10", "代理重启前三段全红公告（announce.py maintenance）",
+            "规则0.24/0.25：唯一通道，类型选 maintenance ⇒ 整条 §c")
+
+
+def main() -> int:
+    parser = argparse.ArgumentParser(description="B-141 mg-a 只读监督校验器")
+    parser.add_argument("--phase", choices=("pre", "post", "all"), default="all")
+    parser.add_argument("--json", action="store_true")
+    args = parser.parse_args()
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
@@ -1,6 +1,470 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement plugin-update-check.py."""
+"""plugin-update-check.py — 第三方插件版本盘点 + 更新提示巡检（只读）
+
+用途
+    ①SSH 到目标服务器，读取 ``plugins/*.jar`` 内 plugin.yml（或 paper-plugin.yml /
+      bungee.yml），输出「插件名 | 版本 | 大小 | jar 文件名」权威清单（版本取 jar 内
+      声明，非文件名推断）；
+    ②从 ``logs/latest.log``（及最近归档日志，含 .log.gz）抓取「有新版本可用」类
+      提示，即玩家在游戏内/控制台看到的升级提醒来源；
+    ③列出 ``plugins/`` 下的非 jar 文件（被禁用/改名留档的插件等）。
+
+只读承诺
+    仅执行只读命令（ls / python3 读 zip 与日志）；不写服务器任何文件、不重启、不 reload。
+
+用法
+    python plugin-update-check.py                      # 默认 --target new（雨云测试机）
+    python plugin-update-check.py --target phy         # 物理机（生产）
+    python plugin-update-check.py --no-log             # 只看插件清单
+    python plugin-update-check.py --archives 2         # 归档日志扫描份数（默认 3）
+    python plugin-update-check.py --strings            # 扫描 jar 内更新提示字符串
+    python plugin-update-check.py --inventory          # 部署前后只读对照清单
+
+凭据
+    唯一来源 panel_config.json（规则0.8）；口令/密钥只在内存取用，不打印、不落盘。
+
+依赖
+    paramiko 仅在实际发起 SSH 时导入；未安装时本文件仍可被编译/查看帮助。
+"""
+from __future__ import annotations
+
+import argparse
+import base64
+import json
+import os
 import sys
-print("TODO")
-sys.exit(2)
+
+try:                                    # 延迟到 connect() 也可用；这里只探测一次
+    import paramiko
+except ImportError:                     # pragma: no cover - 目标机以外的环境
+    paramiko = None
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+PLUGINS_DIRS = {
+    "new": "/data/mcserver/plugins",
+    "phy": "/data/mcserver/plugins",
+    "old": "/opt/mcserver/plugins",
+}
+SSH_ALIAS = {"phy": "newphy", "new": "new", "old": "old"}
+
+REMOTE_PY = r'''
+import glob, gzip, json, os, re, zipfile
+
+PLUGINS = "__PLUGINS__"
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
+out = {"plugins_dir": PLUGINS, "jars": [], "other_files": [], "notices": [],
+       "scanned_logs": []}
+
+for p in sorted(glob.glob(PLUGINS + "/*.jar")):
+    fn = os.path.basename(p)
+    nm, ver = "?", "?"
+    try:
+        z = zipfile.ZipFile(p)
+        for cand in ("plugin.yml", "paper-plugin.yml", "bungee.yml"):
+            if cand in z.namelist():
+                t = z.read(cand).decode("utf-8", "replace")
+                m = re.search(r"^version:\s*(.+)$", t, re.M)
+                n = re.search(r"^name:\s*(.+)$", t, re.M)
+                ver = (m.group(1).strip().strip("\"'") if m else "?")
+                nm = (n.group(1).strip().strip("\"'") if n else "?")
+                break
+        z.close()
+    except Exception as e:
+        ver = "ERR:" + type(e).__name__
+    out["jars"].append({"file": fn, "name": nm, "version": ver,
+                        "size": os.path.getsize(p)})
+
+for p in sorted(glob.glob(PLUGINS + "/*")):
+    if not os.path.isfile(p):
+        continue
+    if p.endswith(".jar"):
+        continue
+    out["other_files"].append({"file": os.path.basename(p),
+                               "size": os.path.getsize(p)})
+
+def scan(path):
+    hit = []
+    try:
+        op = gzip.open if path.endswith(".gz") else open
+        with op(path, "rt", encoding="utf-8", errors="replace") as f:
+            for i, line in enumerate(f, 1):
+                if NOTICE.search(line):
+                    hit.append({"line": i, "text": line.rstrip()[:400]})
+                    if len(hit) >= 400:
+                        break
+    except Exception as e:
+        hit.append({"line": 0,
+                    "text": "READ_ERR " + type(e).__name__ + ": " + str(e)[:120]})
+    return hit
+
+if SCAN_LOGS:
+    logs_dir = "/data/mcserver/logs" if PLUGINS.startswith("/data") else "/opt/mcserver/logs"
+    cand = []
+    for p in glob.glob(logs_dir + "/*"):
+        b = os.path.basename(p)
+        if b.startswith("post-start") or b.startswith("flag_monitor") or b.startswith("."):
+            continue
+        if b == "latest.log" or re.match(r"^\d{4}-\d{2}-\d{2}-\d+\.log(\.gz)?$", b):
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
+        z = zipfile.ZipFile(p)
+        for e in z.namelist():
+            if not e.endswith(".class"):
+                continue
+            data = z.read(e)
+            hits = []
+            for m in re.finditer(rb"[\x20-\x7e]{12,}", data):
+                s = m.group().decode("ascii", "ignore")
+                if NOTICE.search(s):
+                    hits.append(s[:200])
+            if hits:
+                entry["classes"][e] = {
+                    "strings": sorted(set(hits))[:8],
+                    "player_ref": any(r in data for r in PLAYER_REF),
+                }
+        z.close()
+    except Exception as ex:
+        entry["err"] = type(ex).__name__
+    out.append(entry)
+
+print(json.dumps(out, ensure_ascii=False))
+'''
+
+REMOTE_INVENTORY = r'''
+import glob, hashlib, json, os, re
+
+PLUGINS = "__PLUGINS__"
+LOG = "/data/mcserver/logs/latest.log"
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
+def java_release():
+    try:
+        for ln in open("/opt/java/current/release", errors="replace"):
+            if ln.startswith("JAVA_VERSION="):
+                return ln.split("=", 1)[1].strip().strip(chr(34))
+    except Exception as e:
+        return "ERR:" + type(e).__name__
+    return "?"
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
+mc_procs = java_procs()
+
+# LuckPerms 数据面标记：H2 库为二进制，RCON 亦无回显（LP 行为），
+# 故以"组名字符串是否仍在库内"作存活佐证（仅佐证，不是结构校验）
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
+    "data_files": {os.path.relpath(p, PLUGINS): {"sha256": sha256(p), "size": (os.path.getsize(p) if os.path.exists(p) else -1)} for p in data_files},
+    "crates": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/CrazyCrates/crates/*.yml")),
+    "panels": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/CommandPanels/panels/*.yml")),
+    "panel_count": len(glob.glob(PLUGINS + "/CommandPanels/panels/*.yml")),
+    "worlds_yml_lines": (sum(1 for _ in open(PLUGINS + "/Multiverse-Core/worlds.yml", errors="replace")) if os.path.exists(PLUGINS + "/Multiverse-Core/worlds.yml") else -1),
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
+def build_payload(plugins: str, archives: int, pattern: str = "",
+                  no_log: bool = False) -> str:
+    """填充远端脚本模板；集中替换可避免四处手改漏掉占位符。"""
+    return (REMOTE_PY
+            .replace("__PLUGINS__", plugins)
+            .replace("__ARCHIVES__", str(int(archives)))
+            .replace("__EXTRA__", repr(pattern or ""))
+            .replace("__SCAN_LOGS__", "False" if no_log else "True"))
+
+
+def render_jar_table(data: dict) -> str:
+    lines = ["%s %s %s  %s" % ("插件名".ljust(30), "版本".ljust(32),
+                               "大小".rjust(12), "jar 文件"),
+             "-" * 110]
+    for jar in sorted(data["jars"], key=lambda item: item["name"].lower()):
+        lines.append("%s %s %s  %s"
+                     % (jar["name"][:30].ljust(30), jar["version"][:32].ljust(32),
+                        format(jar["size"], ",d").rjust(12), jar["file"]))
+    return "\n".join(lines)
+
+
+def format_report(data: dict, target: str, no_log: bool) -> str:
+    parts = ["服务器 target=%s  插件目录=%s  共 %d 个 jar\n"
+             % (target, data["plugins_dir"], len(data["jars"])),
+             render_jar_table(data)]
+    if data["other_files"]:
+        parts.append("\n[非 jar 文件]")
+        for item in data["other_files"]:
+            parts.append("  %s  (%s B)" % (item["file"], format(item["size"], ",")))
+    if not no_log:
+        parts.append("\n=== 日志中的『新版本/更新』类提示 ===")
+        for scanned in data["scanned_logs"]:
+            parts.append("  扫描 %s → 命中 %s 行"
+                         % (scanned["file"], scanned["hits"]))
+        seen = set()
+        for notice in data["notices"]:
+            key = notice["text"][:200]
+            if key in seen:
+                continue
+            seen.add(key)
+            parts.append("  [%s:%s] %s"
+                         % (notice["file"], notice["line"], notice["text"]))
+    return "\n".join(parts)
+
+
+def _require_paramiko():
+    if paramiko is None:
+        raise SystemExit("需要 paramiko：python -m pip install paramiko")
+    return paramiko
+
+
+def connect(target: str):
+    """按 panel_config.json 的 servers.<alias> 建立 SSH；口令只在内存使用。"""
+    lib = _require_paramiko()
+    with open(os.path.join(HERE, "panel_config.json"), encoding="utf-8") as fh:
+        cfg = json.load(fh)
+    alias = SSH_ALIAS.get(target, target)
+    node = cfg["servers"].get(alias)
+    if not node:
+        raise SystemExit("panel_config.json 无 servers.%s 节点" % alias)
+    ssh_cfg = node["ssh"]
+    keys = [os.path.expanduser("~/.ssh/" + name)
+            for name in ("id_ed25519", "panelgate_ed25519")]
+    keys = [key for key in keys if os.path.exists(key)]
+    last_error = None
+    for kwargs in [{"key_filename": key} for key in keys] + \
+                  [{"password": ssh_cfg["password"]}]:
+        try:
+            client = lib.SSHClient()
+            client.set_missing_host_key_policy(lib.AutoAddPolicy())
+            client.connect(ssh_cfg["host"], port=ssh_cfg["port"],
+                           username=ssh_cfg["user"], timeout=20,
+                           banner_timeout=20, auth_timeout=20,
+                           allow_agent=False, look_for_keys=False, **kwargs)
+            return client
+        except Exception as exc:  # noqa: BLE001
+            last_error = exc
+    raise SystemExit("SSH 连接失败（%s）：%s: %s"
+                     % (target, type(last_error).__name__, last_error))
+
+
+def run(client, command: str, timeout: int = 180) -> tuple[str, str]:
+    _, stdout, stderr = client.exec_command(command, timeout=timeout)
+    out = stdout.read().decode("utf-8", "replace")
+    err = stderr.read().decode("utf-8", "replace")
+    return out, err
+
+
+def _remote_call(payload: str, target: str, timeout: int) -> tuple[str, str]:
+    client = connect(target)
+    try:
+        encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
+        return run(client, "echo %s | base64 -d | python3 -" % encoded, timeout)
+    finally:
+        client.close()
+
+
+def cmd_inventory(args) -> int:
+    payload = REMOTE_INVENTORY.replace("__PLUGINS__", PLUGINS_DIRS[args.target])
+    out, err = _remote_call(payload, args.target, 300)
+    print(out)
+    if err.strip():
+        print("[stderr]", err[:500])
+    return 0
+
+
+def cmd_strings(args) -> int:
+    payload = REMOTE_STRINGS.replace("__PLUGINS__", PLUGINS_DIRS[args.target])
+    out, err = _remote_call(payload, args.target, 600)
+    try:
+        data = json.loads(out)
+    except Exception:  # noqa: BLE001
+        print("远端输出解析失败：")
+        print(out[:3000])
+        print("[stderr]", err[:1000])
+        return 1
+    if args.json:
+        print(json.dumps(data, ensure_ascii=False, indent=2))
+        return 0
+    print("服务器 target=%s：jar 内『更新提示』字符串扫描"
+          "（只统计含 update/new version 等字样的类）\n" % args.target)
+    for entry in data:
+        if entry.get("err"):
+            print("  %s: 读取失败 %s" % (entry["file"], entry["err"]))
+            continue
+        classes = entry["classes"]
+        if not classes:
+            print("  %-46s — 未发现更新提示字符串" % entry["file"])
+            continue
+        player = any(value["player_ref"] for value in classes.values())
+        print("  %-46s 类数=%d  含玩家消息引用=%s"
+              % (entry["file"], len(classes), "是" if player else "否"))
+        for name, value in list(classes.items())[:6]:
+            print("      %s  player_ref=%s" % (name, value["player_ref"]))
+            for text in value["strings"][:4]:
+                print("          · %s" % text)
+    print("\n注：player_ref=该含更新提示的类引用了 Player/sendMessage 等符号 ⇒ 具备"
+          "『游戏内私聊』能力；仍需结合其配置开关确认是否启用。")
+    return 0
+
+
+def cmd_list(args) -> int:
+    plugins = PLUGINS_DIRS[args.target]
+    payload = build_payload(plugins, args.archives, args.pattern, args.no_log)
+    out, err = _remote_call(payload, args.target, 180)
+    try:
+        data = json.loads(out)
+    except Exception:  # noqa: BLE001
+        print("远端输出解析失败：")
+        print(out[:3000])
+        print("[stderr]", err[:1000])
+        return 1
+
+    if args.json:
+        print(json.dumps(data, ensure_ascii=False, indent=2))
+        return 0
+    print(format_report(data, args.target, args.no_log))
+    return 0
+
+
+def main(argv: list[str] | None = None) -> int:
+    parser = argparse.ArgumentParser(description="插件版本盘点与更新提示巡检（只读）")
+    parser.add_argument("--target", default="new", choices=sorted(PLUGINS_DIRS))
+    parser.add_argument("--no-log", action="store_true")
+    parser.add_argument("--archives", type=int, default=3,
+                        help="扫描的日志份数（含 latest.log）；0=全部归档")
+    parser.add_argument("--pattern", default="",
+                        help="自定义匹配正则（覆盖默认的『新版本』模式）")
+    parser.add_argument("--json", action="store_true", help="输出原始 JSON")
+    parser.add_argument("--strings", action="store_true",
+                        help="扫描各 jar 内的『更新提示』字符串")
+    parser.add_argument("--inventory", action="store_true",
+                        help="只读清点：jar / 数据文件 sha256 / 面板 / 进程 / 磁盘")
+    args = parser.parse_args(argv)
+
+    if args.inventory:
+        return cmd_inventory(args)
+    if args.strings:
+        return cmd_strings(args)
+    return cmd_list(args)
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/plugin-verify.py
+++ b/plugin-verify.py
@@ -1,6 +1,188 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement plugin-verify.py."""
+"""plugin-verify.py — 已下载 jar 的上游一致性校验与指纹行输出（只读工具）
+
+职责边界（刻意）
+    本工具**只读**：读本地文件 + 读上游元数据，不下载、不写盘、不改动任何目录。
+    下载由调用方用 curl 完成（``curl -L -o <路径> <URL>``）——把"写盘"留在 shell 层，
+    工具层只做校验与留证，避免引入动态写路径。
+
+用途
+    批次变更单要求每个部署物带"可复核指纹"。本工具按「上游项目 + 版本号」把本地文件
+    与上游公布哈希比对，并打印可直接粘进变更单的一行：
+
+        插件名 | 版本 | 文件名 | 字节数 | sha256 | 校验状态
+
+用法
+    python plugin-verify.py --modrinth <slug> <版本> --file <本地jar>
+    python plugin-verify.py --github   <owner/repo> <tag> --asset <正则> --file <本地jar>
+    python plugin-verify.py --sha256   <上游公布的sha256> --file <本地jar>
+    python plugin-verify.py --file <本地jar>            # 仅出指纹，标注未与上游比对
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
+READ_LIMIT = 8 << 20          # 上游元数据响应体上限（8 MiB）
+
+
+def _assert_public_https(url: str) -> None:
+    """只放行 https + 白名单主机 + 公网解析结果，挡住 SSRF/内网探测。"""
+    parsed = urllib.parse.urlparse(url)
+    if parsed.scheme != "https":
+        raise ValueError("非 https 协议被拒: %s" % parsed.scheme)
+    host = (parsed.hostname or "").lower()
+    if host not in ALLOWED_HOSTS:
+        raise ValueError("主机不在官方源白名单: %s" % host)
+    for info in socket.getaddrinfo(host, parsed.port or 443,
+                                   proto=socket.IPPROTO_TCP):
+        ip = ipaddress.ip_address(info[4][0])
+        if (ip.is_private or ip.is_loopback or ip.is_link_local
+                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
+            raise ValueError("%s 解析到非公网地址 %s，已拒绝" % (host, ip))
+
+
+class _LimitedRedirect(urllib.request.HTTPRedirectHandler):
+    """每一跳重定向都重新做协议/主机/公网校验，并限制跳数。"""
+
+    max_redirections = REDIRECT_LIMIT
+
+    def redirect_request(self, req, fp, code, msg, headers, newurl):
+        _assert_public_https(newurl)
+        return super().redirect_request(req, fp, code, msg, headers, newurl)
+
+
+def get_json(url: str):
+    _assert_public_https(url)
+    opener = urllib.request.build_opener(_LimitedRedirect())
+    request = urllib.request.Request(url, headers=UA)
+    try:
+        with opener.open(request, timeout=60) as response:
+            raw = response.read(READ_LIMIT)
+            return json.loads(raw.decode("utf-8"))
+    except urllib.error.HTTPError as exc:
+        raise SystemExit("[ERR] %s -> HTTP %s" % (url, exc.code))
+    except urllib.error.URLError as exc:
+        raise SystemExit("[ERR] %s -> %s" % (url, exc.reason))
+
+
+def digest(path: str) -> dict[str, str]:
+    hashers = {"sha256": hashlib.sha256(), "sha512": hashlib.sha512()}
+    with open(path, "rb") as fh:
+        for chunk in iter(lambda: fh.read(1 << 20), b""):
+            for hasher in hashers.values():
+                hasher.update(chunk)
+    return {name: hasher.hexdigest() for name, hasher in hashers.items()}
+
+
+def upstream_modrinth(slug: str, version: str) -> dict:
+    """按精确 version_number 找构建，取 primary 文件（无则第一个）的哈希。"""
+    for entry in get_json("https://api.modrinth.com/v2/project/%s/version" % slug):
+        if entry.get("version_number") != version:
+            continue
+        files = entry.get("files") or [{}]
+        primary = ([f for f in files if f.get("primary")] or files)[0]
+        return {
+            "name": primary.get("filename", "?"),
+            "hashes": primary.get("hashes", {}),
+            "page": entry.get("page_url") or "https://modrinth.com/plugin/%s" % slug,
+            "channel": entry.get("version_type"),
+            "date": (entry.get("date_published") or "")[:10],
+        }
+    raise SystemExit("[ERR] Modrinth 项目 %s 无精确版本 %s" % (slug, version))
+
+
+def upstream_github(repo: str, tag: str, asset_re: str) -> dict:
+    """按 tag 取 release，按正则挑资产；GitHub 的 digest 字段形如 sha256:<hex>。"""
+    release = get_json("https://api.github.com/repos/%s/releases/tags/%s" % (repo, tag))
+    pattern = re.compile(asset_re)
+    for asset in release.get("assets", []):
+        if not pattern.search(asset.get("name", "")):
+            continue
+        upstream = {
+            "name": asset["name"],
+            "hashes": {},
+            "page": release.get("html_url", "-"),
+            "channel": "release",
+            "date": (release.get("published_at") or "")[:10],
+        }
+        digest_value = str(asset.get("digest", ""))
+        if digest_value.startswith("sha256:"):
+            upstream["hashes"]["sha256"] = digest_value.split(":", 1)[1]
+        return upstream
+    raise SystemExit("[ERR] GitHub %s %s 无匹配资产 %s" % (repo, tag, asset_re))
+
+
+def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
+    parser = argparse.ArgumentParser(description="插件 jar 上游一致性校验（只读）")
+    parser.add_argument("--file", required=True)
+    parser.add_argument("--modrinth", nargs=2, metavar=("SLUG", "VERSION"))
+    parser.add_argument("--github", nargs=2, metavar=("OWNER/REPO", "TAG"))
+    parser.add_argument("--asset", default=r".*\.jar$")
+    parser.add_argument("--sha256", default="")
+    parser.add_argument("--label", default="")
+    return parser.parse_args(argv)
+
+
+def main(argv: list[str] | None = None) -> int:
+    args = _parse_args(argv)
+
+    if not os.path.isfile(args.file):
+        raise SystemExit("[ERR] 本地文件不存在: %s" % args.file)
+
+    upstream = {"name": "?", "hashes": {}, "page": "-", "channel": "-", "date": "-"}
+    if args.modrinth:
+        upstream = upstream_modrinth(args.modrinth[0], args.modrinth[1])
+    elif args.github:
+        upstream = upstream_github(args.github[0], args.github[1], args.asset)
+    elif args.sha256:
+        upstream["hashes"] = {"sha256": args.sha256.strip()}
+
+    local = digest(args.file)
+    label = args.label or os.path.basename(args.file)
+    checked: list[str] = []
+    for algorithm, want in (upstream["hashes"] or {}).items():
+        if algorithm not in local or not want:
+            continue
+        if local[algorithm] != want:
+            print("[FAIL] %s: %s 与上游不符\n  上游=%s\n  本地=%s"
+                  % (label, algorithm, want, local[algorithm]))
+            return 2
+        checked.append(algorithm)
+
+    state = ("已校验(" + ",".join(sorted(checked)) + ")") if checked else "未与上游比对"
+    print("%s\t%s\t%d\t%s\t%s" % (label, upstream["name"],
+                                  os.path.getsize(args.file),
+                                  local["sha256"], state))
+    print("[源] %s | 通道=%s | 发布=%s"
+          % (upstream["page"], upstream["channel"], upstream["date"]))
+    return 0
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

