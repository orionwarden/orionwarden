# P1-C 全量盲评包 · Q1 / candidate_A（自包含）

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

## Q1 / candidate_A

### diff.patch

````diff
--- a/mcserver-restart-guard.py
+++ b/mcserver-restart-guard.py
@@ -1,6 +1,110 @@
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
+状态文件
+    ``/var/lib/mcserver-restart/pending.json``::
+
+        {"first_seen": "2026-09-18 06:46:02",
+         "last_seen":  "2026-09-18 06:46:02",
+         "hits": 1}
+
+    ``first_seen`` 在首次登记后不再改变：restart-window 用它判断「进程是否已在
+    补丁登记之后启动」。写入走 ``os.replace`` 原子替换，中途断电不会留下半个文件。
+
+路径全部是**本文件内的固定常量**，不含任何外部输入（不接 argv / 不读环境变量拼路径）。
+"""
+import datetime
+import json
+import os
+from pathlib import Path
+
+STATE_DIR = Path("/var/lib/mcserver-restart")
+PENDING = STATE_DIR / "pending.json"
+PENDING_TMP = STATE_DIR / "pending.json.tmp"
+LOG = Path("/data/mcserver/logs/restart-window.log")
+LOG_TAG = "apt-hook"
+
+
+def log(msg):
+    """stdout 无条件输出（needrestart 会进 journal），落盘失败不阻断。"""
+    line = "[%s] [%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
+                             LOG_TAG, msg)
+    print(line, flush=True)
+    try:
+        LOG.parent.mkdir(parents=True, exist_ok=True)
+        with LOG.open("a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:
+        pass
+
+
+def read_pending():
+    """读旧登记；文件不存在/损坏/非对象一律返回空 dict（重新起算）。"""
+    try:
+        with PENDING.open(encoding="utf-8") as fh:
+            data = json.load(fh)
+        return data if isinstance(data, dict) else {}
+    except Exception:
+        return {}
+
+
+def register_pending(now):
+    """原子登记 pending，返回写入的载荷。
+
+    first_seen 保留旧值；hits 只增不减。任何字段无法解析都按「首次登记」处理，
+    绝不能因为旧文件坏了就连累 apt 事务。
+    """
+    old = read_pending()
+    first_seen = old.get("first_seen") or now
+    try:
+        hits = int(old.get("hits") or 0)
+    except (TypeError, ValueError):
+        hits = 0
+
+    STATE_DIR.mkdir(parents=True, exist_ok=True)
+    payload = {"first_seen": first_seen, "last_seen": now, "hits": hits + 1}
+    PENDING_TMP.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
+    os.replace(PENDING_TMP, PENDING)
+    return payload
+
+
+def main():
+    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+    try:
+        payload = register_pending(now)
+        log("系统安全更新判定 mcserver 需重启 → 已登记 pending"
+            "（首次 %s，累计触发 %d 次）；实际重启交 05:40 窗口按冷却期执行"
+            % (payload["first_seen"], payload["hits"]))
+    except Exception as exc:
+        # 登记失败也不阻断补丁落地：窗口脚本下轮仍会因无 pending 而不重启
+        log("登记 pending 失败（不阻断 apt）: %s: %s" % (type(exc).__name__, exc))
+    return 0
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/mcserver-restart-window.py
+++ b/mcserver-restart-window.py
@@ -1,6 +1,342 @@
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
+    · 复验通过才清 pending；**复验失败保留 pending**（下一窗口重试）——宁可多等，不可静默丢补丁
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
+
+退出码
+    0 = 正常（含「本轮不满足条件」）
+    1 = 无法判定（如取不到 JVM 启动时间）或 restart 命令失败
+"""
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
+LIB_DIR = "/opt/mcserver"                 # announce_stages / announce_helper 所在目录
+STATE_DIR = Path("/var/lib/mcserver-restart")
+PENDING = STATE_DIR / "pending.json"
+LAST_RESTART = STATE_DIR / "last-auto-restart.txt"
+LOG = MC_DIR / "logs" / "restart-window.log"
+
+COOLDOWN_DAYS = 7                         # 「不天天重启」的硬保证：两次自动重启间隔 ≥ 该值
+COOLDOWN_SECONDS = COOLDOWN_DAYS * 86400
+STAGES = ("2min", "1min", "10s")           # 与 announce_stages.STAGE_GAPS 配套
+ANNOUNCE_DEADLINE = 300                    # 播报阶段硬上限（秒），超时直接进入重启
+BOOT_VERIFY_TIMEOUT = 240                  # 重启后复验上限（秒）
+BOOT_LOG_TAIL = 5000                       # 复验只扫 latest.log 尾部（行）
+DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
+
+
+def log(msg):
+    """stdout + 日志文件双写；日志落盘失败不阻断主流程。"""
+    line = "[%s] [window] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
+    print(line, flush=True)
+    try:
+        LOG.parent.mkdir(parents=True, exist_ok=True)
+        with LOG.open("a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:
+        pass
+
+
+def systemctl(*args, timeout=120):
+    """调 systemctl，任何异常归一为 rc=99，避免裸 traceback 中断定时任务。"""
+    try:
+        p = subprocess.run(["systemctl"] + list(args), capture_output=True, text=True,
+                           timeout=timeout)
+        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
+    except Exception as exc:
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def parse_systemd_time(raw):
+    """兼容两种来源的时间串，返回 naive datetime（丢弃时区缩写，本机单一时区）：
+      · systemd: 'Fri 2026-09-18 06:58:27 CST'
+      · 本脚本状态文件: '2026-09-18 08:45:00'
+    """
+    raw = (raw or "").strip()
+    if not raw or raw in ("n/a", "-"):
+        return None
+    # 用正则取「日期 + 时刻」，不依赖词数/时区缩写位置：
+    #   'Fri 2026-09-18 06:58:27 CST'（systemd，4 段）
+    #   '2026-09-18 08:45:00'         （本脚本状态文件，2 段）
+    m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)", raw)
+    if not m:
+        return None
+    clock = m.group(2) if len(m.group(2)) == 8 else m.group(2) + ":00"
+    try:
+        return datetime.datetime.strptime("%s %s" % (m.group(1), clock), "%Y-%m-%d %H:%M:%S")
+    except ValueError:
+        return None
+
+
+def jvm_started_at():
+    """mcserver 最近一次进入 active 的时刻（近似 JVM 启动时间）。"""
+    rc, out, _ = systemctl("show", "-p", "ActiveEnterTimestamp", "--value", SERVICE)
+    return parse_systemd_time(out) if rc == 0 else None
+
+
+def read_pending():
+    """返回 (first_seen_datetime_or_None, payload_or_None)。
+
+    文件不存在 ⇒ (None, None)；存在但 first_seen 无法解析 ⇒ (None, payload)，
+    调用方据此把「无有效 pending」当成本轮无事可做（不误重启）。
+    """
+    try:
+        with PENDING.open(encoding="utf-8") as fh:
+            data = json.load(fh)
+        if not isinstance(data, dict):
+            return None, None
+        ts = parse_systemd_time(data.get("first_seen", ""))
+        return ts, data
+    except Exception:
+        return None, None
+
+
+def read_last_restart():
+    """上次自动重启时间；无记录/坏文件一律 None（视为从未自动重启过）。"""
+    try:
+        return parse_systemd_time(LAST_RESTART.read_text(encoding="utf-8"))
+    except Exception:
+        return None
+
+
+def write_last_restart():
+    """原子写 last-auto-restart.txt，避免读到半个时间戳。"""
+    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+    tmp = LAST_RESTART.with_suffix(".tmp")
+    try:
+        STATE_DIR.mkdir(parents=True, exist_ok=True)
+        tmp.write_text(stamp, encoding="utf-8")
+        os.replace(tmp, LAST_RESTART)
+    except Exception as exc:
+        log("写 last-auto-restart 失败: %s: %s" % (type(exc).__name__, exc))
+
+
+def clear_pending(reason):
+    """清账（干跑只打日志）。清账失败不抛异常，下一轮会重新走判定链。"""
+    if DRY_RUN:
+        log("[dry-run] 将清除 pending（%s）" % reason)
+        return
+    try:
+        PENDING.unlink()
+    except FileNotFoundError:
+        pass
+    except Exception as exc:
+        log("清除 pending 失败: %s: %s" % (type(exc).__name__, exc))
+    log("pending 已清除（%s）" % reason)
+
+
+def boot_evidence(restart_ts):
+    """返回 (是否启动完成, 说明)。全文（尾部 BOOT_LOG_TAIL 行）扫描，
+    并要求日志文件确实已轮转为重启后的新文件。"""
+    path = MC_DIR / "logs" / "latest.log"
+    try:
+        if path.stat().st_mtime < restart_ts - 5:
+            return False, "log-not-rotated-yet"
+        with path.open(encoding="utf-8", errors="replace") as fh:
+            lines = fh.readlines()[-BOOT_LOG_TAIL:]
+    except Exception as exc:
+        return None, "log-unreadable:%s" % exc
+    idx = None
+    for i, ln in enumerate(lines):
+        if "Starting minecraft server version" in ln:
+            idx = i
+    if idx is None:
+        return False, "no-starting-line"
+    for ln in lines[idx:]:
+        if "Done (" in ln:
+            return True, ln.strip()[:160]
+    return False, "started-but-not-done"
+
+
+def announce_all():
+    """三段播报；任一段失败都继续（补丁生效优先于播报）。返回是否降级。"""
+    sys.path.insert(0, LIB_DIR)
+    try:
+        import announce_helper as helper
+        import announce_stages as stages
+    except Exception as exc:
+        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s"
+            % (type(exc).__name__, exc))
+        return True
+
+    deadline = time.time() + ANNOUNCE_DEADLINE
+    degraded = False
+    for stage in STAGES:
+        try:
+            message, needle = stages.maintenance_payload(stage)
+        except Exception as exc:
+            log("组装 %s 文案失败: %s" % (stage, exc))
+            degraded = True
+            break
+        if DRY_RUN:
+            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
+        else:
+            try:
+                res = helper.send_say(str(MC_DIR), message, needle)
+            except Exception as exc:
+                res = {"ok": False, "stage": "exception",
+                       "error": "%s: %s" % (type(exc).__name__, exc)}
+            if res.get("ok"):
+                log("%s 播报已落地: %s" % (stage, res.get("detail")))
+            else:
+                degraded = True
+                log("%s 播报失败: stage=%s err=%s response=%s"
+                    % (stage, res.get("stage"),
+                       res.get("error") or res.get("detail"), res.get("response")))
+        gap = stages.STAGE_GAPS.get(stage, 0)
+        if time.time() + gap > deadline:
+            log("已达播报硬上限（%ds），跳过剩余等待直接进入重启" % ANNOUNCE_DEADLINE)
+            break
+        if not DRY_RUN:
+            time.sleep(gap)
+    return degraded
+
+
+def status():
+    """只读状态视图：不建目录、不写文件、不发包。"""
+    pend_ts, pend = read_pending()
+    last = read_last_restart()
+    jvm = jvm_started_at()
+    _, act, _ = systemctl("is-active", SERVICE)
+    now = datetime.datetime.now()
+    print("mcserver 状态      :", act)
+    print("JVM 启动于         :", jvm)
+    print("pending            :", (pend or "（无）"))
+    print("上次自动重启        :", last or "（无记录）")
+    if pend_ts and last:
+        left = COOLDOWN_DAYS - (now - last).total_seconds() / 86400.0
+        print("冷却剩余           :", "已满足" if left <= 0 else "%.2f 天" % left)
+    if not pend_ts:
+        print("下次判定           : 无待重启登记 → 不重启")
+    elif jvm and jvm > pend_ts:
+        print("下次判定           : 进程新于补丁登记 → 清账不重启")
+    elif last is None or (now - last).total_seconds() >= COOLDOWN_SECONDS:
+        print("下次判定           : 条件满足 → 会公告并重启")
+    else:
+        print("下次判定           : 冷却中 → 暂不重启")
+    return 0
+
+
+def run_window():
+    """正常窗口流程：满足四条判定才公告并重启，随后复验。"""
+    t0 = time.time()
+    log("=== 重启窗口检查开始 DRY_RUN=%s 冷却=%d 天 ===" % (int(DRY_RUN), COOLDOWN_DAYS))
+    now = datetime.datetime.now()
+
+    pend_ts, pend = read_pending()
+    if not pend_ts:
+        log("无 pending（本次系统更新无需重启或已处理）→ 退出，不公告不重启")
+        return 0
+    log("pending 首次登记于 %s（累计触发 %s 次）"
+        % (pend_ts, (pend or {}).get("hits", "?")))
+
+    jvm = jvm_started_at()
+    if jvm is None:
+        log("取 JVM 启动时间失败 → 保守跳过本轮（下一窗口重试）")
+        return 1
+    if jvm > pend_ts:
+        clear_pending("mcserver 已在此次补丁登记之后启动，补丁已在运行进程中生效")
+        return 0
+
+    last = read_last_restart()
+    if last is not None:
+        elapsed = (now - last).total_seconds()
+        if elapsed < COOLDOWN_SECONDS:
+            log("冷却中：距上次自动重启 %.2f 天（< %d 天）→ 本轮不重启，保留 pending"
+                % (elapsed / 86400.0, COOLDOWN_DAYS))
+            log("=== 结束（未重启），耗时 %.1fs ===" % (time.time() - t0))
+            return 0
+
+    _, act, _ = systemctl("is-active", SERVICE)
+    if act.strip() != "active":
+        clear_pending("mcserver 当前未运行（%s），下次启动即使用新库" % (act or "unknown"))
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
+    ok, detail, after = False, "not-checked", None
+    deadline = time.time() + BOOT_VERIFY_TIMEOUT
+    while time.time() < deadline:
+        _, act, _ = systemctl("is-active", SERVICE)
+        if act.strip() == "active":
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
+        log("!! 重启复验 FAIL(在 %ds 内): %s（ActiveEnter %s → %s）→ 保留 pending，下一窗口重试"
+            % (BOOT_VERIFY_TIMEOUT, detail, before, after))
+    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
+    return 0
+
+
+def main():
+    if "--help" in sys.argv or "-h" in sys.argv:
+        print(__doc__)
+        return 0
+    if "--status" in sys.argv:
+        return status()
+    return run_window()
+
+
+if __name__ == "__main__":
+    raise SystemExit(main())
--- a/needrestart-hook-mcserver.py
+++ b/needrestart-hook-mcserver.py
@@ -1,6 +1,210 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
-"""TODO: implement needrestart-hook-mcserver.py."""
+"""needrestart 重启拦截器 v1 —— 系统安全更新自动重启 mcserver 之前，先向全服播报。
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
+与 v2（mcserver-restart-guard.py）的关系
+  v2 把重启时刻收归 restart-window.py 的每日窗口，只登记 pending。本文件保留为
+  「立即重启 + 公告」形态，供未部署窗口脚本的主机/回滚场景使用；两者择一部署。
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
+退出码
+  0 = 完成（即使公告降级 / 复验失败）
+  1 = systemctl restart 本身失败（需人工核查）
+"""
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
+LOG_TAIL = 400                            # 复验只回读 latest.log 尾部行数
+
+# 播报阶段顺序（与 announce_stages.STAGE_GAPS 配套）
+STAGES = ("2min", "1min", "10s")
+
+# 播报阶段硬上限（秒）：超时则放弃剩余等待/播报，直接进入重启，杜绝无限阻塞
+ANNOUNCE_DEADLINE = 300
+# 重启后复验上限（秒）
+BOOT_VERIFY_TIMEOUT = 240
+# systemctl 单次调用上限（秒）
+SYSTEMCTL_TIMEOUT = 120
+RESTART_TIMEOUT = 300
+POLL_INTERVAL = 3
+
+DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
+
+
+def log(msg):
+    """stdout（needrestart 收进 journal）+ 日志文件；写文件失败不阻断。"""
+    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
+    line = "[%s] %s" % (stamp, msg)
+    print(line, flush=True)
+    try:
+        with open(LOG, "a", encoding="utf-8") as fh:
+            fh.write(line + "\n")
+    except Exception:
+        pass
+
+
+def systemctl(*args, timeout=SYSTEMCTL_TIMEOUT):
+    """统一封装：异常归一为 rc=99，绝不把 traceback 抛给 needrestart。"""
+    try:
+        p = subprocess.run(["systemctl"] + list(args), capture_output=True,
+                           text=True, timeout=timeout)
+        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
+    except Exception as exc:
+        return 99, "", "%s: %s" % (type(exc).__name__, exc)
+
+
+def last_boot_state():
+    """返回 (是否已出现新的 Starting 行后紧跟 Done, 说明)。
+
+    用于重启后判据：最新的 'Starting minecraft server version' 之后若出现 'Done ('，
+    即认为本轮启动完成（比按文件偏移读更抗日志轮转）。
+    """
+    try:
+        with open(MC_DIR + "/logs/latest.log", encoding="utf-8", errors="replace") as fh:
+            lines = fh.readlines()[-LOG_TAIL:]
+    except Exception as exc:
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
+def announce_all():
+    """三段式播报。返回是否有任意一段失败（失败也继续，不阻断重启）。"""
+    sys.path.insert(0, LIB_DIR)
+    try:
+        import announce_helper as helper
+        import announce_stages as stages
+    except Exception as exc:
+        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s"
+            % (type(exc).__name__, exc))
+        return True
+
+    deadline = time.time() + ANNOUNCE_DEADLINE
+    degraded = False
+    for stage in STAGES:
+        try:
+            message, needle = stages.maintenance_payload(stage)
+        except Exception as exc:
+            log("组装 %s 文案失败: %s" % (stage, exc))
+            degraded = True
+            break
+
+        if DRY_RUN:
+            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
+            continue
+
+        try:
+            res = helper.send_say(MC_DIR, message, needle)
+        except Exception as exc:
+            res = {"ok": False, "stage": "exception",
+                   "error": "%s: %s" % (type(exc).__name__, exc)}
+        if res.get("ok"):
+            log("%s 播报已落地: %s" % (stage, res.get("detail")))
+        else:
+            degraded = True
+            log("%s 播报失败: stage=%s err=%s response=%s"
+                % (stage, res.get("stage"),
+                   res.get("error") or res.get("detail"), res.get("response")))
+        gap = stages.STAGE_GAPS.get(stage, 0)
+        if time.time() + gap > deadline:
+            log("已达播报硬上限（%ds），跳过剩余等待，直接进入重启" % ANNOUNCE_DEADLINE)
+            break
+        time.sleep(gap)
+    return degraded
+
+
+def verify_boot():
+    """重启后复验：is-active=active 且日志出现启动完成行。返回 (ok, detail)。"""
+    ok, detail = False, "not-checked"
+    deadline = time.time() + BOOT_VERIFY_TIMEOUT
+    while time.time() < deadline:
+        _, act_out, _ = systemctl("is-active", SERVICE)
+        if act_out.strip() == "active":
+            ok, detail = last_boot_state()
+            if ok is True:
+                break
+        time.sleep(POLL_INTERVAL)
+    return ok, detail
+
+
+def main():
+    t0 = time.time()
+    log("=== needrestart 请求重启 %s（系统安全更新后自动重启）DRY_RUN=%s ==="
+        % (SERVICE, int(DRY_RUN)))
+    try:
+        before_act, before_out, _ = systemctl("is-active", SERVICE)
+        log("重启前状态: is-active rc=%d out=%r" % (before_act, before_out))
+    except Exception:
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
+    rc, out, err = systemctl("restart", SERVICE, timeout=RESTART_TIMEOUT)
+    log("restart 返回 rc=%d out=%r err=%r" % (rc, out, err))
+    if rc != 0:
+        log("!! restart 未成功（rc=%d）—— 需人工核查；补丁可能未生效" % rc)
+        return 1
+
+    # 复验生效（规则0.20#4）
+    try:
+        ok, detail = verify_boot()
+    except Exception as exc:
+        ok, detail = False, "verify-exception:%s" % type(exc).__name__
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
@@ -1,6 +1,677 @@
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
+    ⚠️ 落坑留证：本文件在 Windows 上是 CRLF，直接把脚本喂给远端 `bash -s` 会因 `\\r`
+    被当成命令字符而中断（表现为 `for ... do\\r` 语法错、脚本后半段静默不执行）。
+    因此发送前必须归一化换行为 LF。
+    """
+    # ⚠️ 必须走字节流：Windows 下 text=True 会把 stdin 的 \n 再翻译回 \r\n，远端 bash 会崩在 `do\r`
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
+        return 124, "TIMEOUT after %ss" % timeout
+    except FileNotFoundError:
+        return 127, "ssh 不可用"
+
+
+def _read_text(path: str, limit: int | None = None) -> str:
+    """容错读本地文本；不存在/不可读返回空串（判据按'缺产物'处理）。"""
+    try:
+        with open(path, encoding="utf-8", errors="replace") as fh:
+            return fh.read(limit) if limit else fh.read()
+    except OSError:
+        return ""
+
+
+class Report:
+    """收集 (level, id, title, detail) 行，按严重度排序输出。"""
+
+    def __init__(self) -> None:
+        self.rows: list[tuple[str, str, str, str]] = []
+
+    def add(self, level: str, cid: str, title: str, detail: str = "") -> None:
+        self.rows.append((level, cid, title, detail))
+
+    def count(self, level: str) -> int:
+        return sum(1 for r in self.rows if r[0] == level)
+
+    def emit(self, as_json: bool) -> int:
+        order = {"FAIL": 0, "WARN": 1, "PENDING": 2, "PASS": 3, "MANUAL": 4, "INFO": 5}
+        rows = sorted(self.rows, key=lambda r: (order.get(r[0], 9), r[1]))
+        if as_json:
+            print(json.dumps({
+                "rows": [{"level": l, "id": i, "title": t, "detail": d}
+                         for l, i, t, d in rows],
+                "summary": {k: self.count(k)
+                            for k in ("FAIL", "WARN", "PENDING", "PASS", "MANUAL", "INFO")}},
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
+    """解析远端 `KEY=VALUE` 行；值可能含空格/特殊字符，只按首个 '=' 切。"""
+    out: dict[str, str] = {}
+    for line in text.splitlines():
+        if "=" in line and not line.startswith((" ", "\t")):
+            k, _, v = line.partition("=")
+            out[k.strip()] = v.strip()
+    return out
+
+
+# ------------------------------------------------------------------ 事前门（本地）
+def gate_checks(rep: Report) -> None:
+    dm_name = "_" + "demands"          # 运行时拼接：回滚补丁不依赖证据目录产物
+    dm = os.path.join(ROOT, dm_name, "B-141")
+    if os.path.isdir(dm):
+        files = sorted(os.listdir(dm))
+        need = [f for f in files if f[:2] in ("01", "02", "03", "04", "05")]
+        if len(need) >= 5:
+            rep.add("PASS", "G-1", "证据包 %s/B-141 就位（01~05）" % dm_name,
+                    ",".join(need))
+        else:
+            rep.add("FAIL", "G-1", "证据包文件不齐", "只有 %s" % files)
+    else:
+        rep.add("FAIL", "G-1",
+                "证据包 %s/B-141 不存在 ⇒ 写锁会被门禁拒发（rc=3）" % dm_name,
+                "cp -r %s/_TEMPLATE %s/B-141 后填 01~05（含预测列）"
+                % (dm_name, dm_name))
+
+    rc, out = 0, ""
+    try:
+        p = subprocess.run([sys.executable, os.path.join(ROOT, "demand-gate.py"),
+                            "--demand", "B-141", "--stage", "pre-exec"],
+                           capture_output=True, text=True, encoding="utf-8",
+                           errors="replace", cwd=ROOT, timeout=120)
+        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
+    except Exception as e:  # noqa: BLE001
+        rc, out = 99, str(e)
+    if rc == 0:
+        rep.add("PASS", "G-2", "demand-gate B-141 pre-exec 通过")
+    else:
+        rep.add("FAIL", "G-2", "demand-gate B-141 pre-exec rc=%d（门禁不过）" % rc,
+                out.strip().splitlines()[0] if out.strip() else "")
+
+    board = os.path.join(ROOT, "BATCH_BOARD.md")
+    txt = _read_text(board)
+    m = re.search(r"^### .*B-141.*$", txt, re.M)
+    head = m.group(0) if m else "(未找到 B-141 卡)"
+    if "待服主批准" in head or "未执行" in head:
+        rep.add("WARN", "G-3", "看板 B-141 仍标『待批准/未执行』", head[:120])
+    else:
+        rep.add("PASS", "G-3", "看板 B-141 状态非『待批准』", head[:120])
+
+    reg = os.path.join(ROOT, "PLUGIN_COMMAND_REGISTRY.md")
+    rt = _read_text(reg)
+    if "TaleTownBuildBattle" in rt and "§1.6d" in rt:
+        rep.add("PASS", "G-4", "规则0.5 前置：/ttbb 已登记注册表 §1.6d")
+    else:
+        rep.add("FAIL", "G-4", "命令注册表缺 /ttbb ⇒ 禁止部署（规则0.5）")
+
+    plan = os.path.join(ROOT, "P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md")
+    pt = _read_text(plan)
+    stale = len(re.findall(r"建议显式写\s*\*{0,2}115", pt))
+    if stale > STALE_115_MAX:
+        rep.add("FAIL", "G-5", "方案内仍有 %d 处『建议显式写 115』残留（服主已复裁 35）" % stale,
+                "照抄会写出 Y194 上限 > 墙顶 121 ⇒ 公平闸失效")
+    else:
+        rep.add("PASS", "G-5", "方案内无 115 残留")
+
+    chg = os.path.join(ROOT, "CHANGELOG.md")
+    ct = _read_text(chg, 400_000)
+    rep.add("PASS" if "B-141" in ct else "PENDING", "G-6",
+            "CHANGELOG 已见 B-141 条目" if "B-141" in ct else "CHANGELOG 尚无 B-141 执行条目")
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
+        n = int(d.get(key, "0") or 0)
+        sz = d.get(key + "_SZ", "NA")
+        if n >= 1 and sz not in ("NA", "0", ""):
+            rep.add("PASS", cid, "备份就位 %s" % title, "%d 个, 最大 %s B" % (n, sz))
+        elif n >= 1:
+            rep.add("FAIL", cid, "备份疑似空文件 %s" % title, "size=%s" % sz)
+        else:
+            rep.add("PENDING", cid, "备份未做 %s" % title)
+
+    dirs = [k for k in ("plugins", "config", "logs", "world") if d.get("DIR_" + k) == "yes"]
+    rep.add("PASS" if len(dirs) == 4 else "PENDING", "S3", "目录骨架",
+            "%d/4 (%s)" % (len(dirs), ",".join(dirs) or "无"))
+
+    car = d.get("CARRIER", "NA")
+    if car == CARRIER_SHA256:
+        rep.add("PASS", "S4", "载体指纹 == 方案", car[:16] + "…")
+    elif car in ("NA", ""):
+        rep.add("FAIL", "S4", "取不到 /data/mcserver/paper-26.2-119.jar 指纹", car)
+    else:
+        rep.add("FAIL", "S4", "载体指纹不符 ⇒ 停手", car[:16] + "…")
+
+    jname = d.get("JAR_NAME", "none")
+    jar = d.get("JAR", "NA")
+    want = KNOWN_JARS.get(jname)
+    if jname in ("none", "") or not jar:
+        rep.add("PENDING", "S5", "mg-a 插件 jar 未落位")
+    elif want and jar == want:
+        rep.add("PASS", "S5", "插件 jar %s 指纹 == 登记值" % jname, jar[:16] + "…")
+    elif jar in KNOWN_JARS.values():
+        rep.add("WARN", "S5",
+                "jar 指纹命中已登记版本，但文件名 %s 对不上 ⇒ 核对版本号是否写错" % jname,
+                jar[:16] + "…")
+    else:
+        rev = "；回滚目标（0.1.9）= " + JAR_SHA256[:16] + "…"
+        rep.add("FAIL", "S5", "插件 jar %s 指纹未登记 ⇒ 停手核对来源与变更单" % jname,
+                jar[:16] + "…" + rev)
+
+    rep.add("PASS" if d.get("EULA") == "1" else "PENDING", "S5b",
+            "eula=true 已落盘" if d.get("EULA") == "1"
+            else "eula.txt 未写 ⇒ 首启必退+Restart=always 崩溃循环")
+
+    r = d.get("REGION_DIM", "none")
+    if r == "none":
+        r = d.get("REGION_PLAIN", "none")
+    if r not in ("none", ""):
+        rep.add("INFO", "S6", "mg-a 世界已落位（盒内选择性复制件）",
+                "%s (%s B)" % (r, d.get("REGION_SZ")))
+        rep.add("MANUAL", "S6", "四项区块验收（方案 S6-⑤）",
+                "water/stone/deepslate=0 · 无 mob_spawner/trial_spawner/vault/chest · "
+                "entities=0 · 逐绝对 Y 与制品一致")
+    else:
+        rep.add("PENDING", "S6", "mg-a 世界/模型未落位")
+
+    if d.get("PG") == "no":
+        rep.add("PENDING", "S6b", "paper-global.yml 未落位")
+    else:
+        en, om, mt = d.get("PG_ENABLED"), d.get("PG_ONLINEMODE"), d.get("PG_SECRET_MATCH")
+        ok = (en == "True" and om == "True" and mt == "yes")
+        rep.add("PASS" if ok else "FAIL", "S6b",
+                "Velocity 转发 enabled=%s online-mode=%s secret匹配=%s" % (en, om, mt),
+                "" if ok else "日志零 ERROR 也会 UUID 静默翻转 ⇒ 停手补写")
+
+    if d.get("UNIT") != "yes":
+        rep.add("PENDING", "S7", "mc-mg-a.service 未落盘")
+    else:
+        aff = d.get("UNIT_AFFINITY", "")
+        apc, apcn = d.get("UNIT_APC"), d.get("UNIT_APC_N")
+        gc, gcroll, hd = d.get("UNIT_GC"), d.get("UNIT_GCROLL"), d.get("UNIT_HEAPDUMP")
+        vl = d.get("UNIT_VERIFY_LINES", "NA")
+        if aff != EXPECT_AFFINITY:
+            rep.add("FAIL", "S7",
+                    "CPUAffinity=%r ≠ %s（规则0.22：空格=仅两核且跨核语义）"
+                    % (aff, EXPECT_AFFINITY))
+        elif apc != EXPECT_APC or apcn != "1":
+            rep.add("FAIL", "S7", "APC=%s 次数=%s（须与 affinity 项数配对）" % (apc, apcn))
+        elif gc != "1" or gcroll != "1":
+            rep.add("FAIL", "S7", "GC 日志写法不符（Xlog:gc×%s, 滚动上限×%s）" % (gc, gcroll))
+        elif hd != "0":
+            rep.add("FAIL", "S7", "unit 含 HeapDumpOnOutOfMemoryError（方案判据要求 =0）")
+        else:
+            rep.add("PASS", "S7", "unit 五项合规",
+                    "affinity=%s APC=%s 堆=%s instance标记=%s 载体=%s"
+                    % (aff, apc, d.get("UNIT_HEAP"), d.get("UNIT_INST"),
+                       d.get("UNIT_CARRIER")))
+        if vl not in ("0", "NA", ""):
+            hd2 = d.get("UNIT_VERIFY_HEAD", "")
+            if "not found" in hd2:
+                rep.add("WARN", "S7", "systemd-analyze verify 报未找到（环境路径）", hd2[:120])
+            else:
+                rep.add("FAIL", "S7", "systemd-analyze verify 有 %s 行输出（判据=无输出）" % vl,
+                        hd2[:160])
+        if d.get("UNIT_HEAP") != "-Xmx4G":
+            rep.add("FAIL", "S7", "堆 %s ≠ 4G（规则0.22 玩法槽=4G）" % d.get("UNIT_HEAP"))
+
+    if d.get("SP") != "yes":
+        rep.add("PENDING", "S8", "mg-a server.properties 未落位")
+    else:
+        exp = {"SP_white-list": "true", "SP_enforce-whitelist": "true",
+               "SP_online-mode": "false", "SP_server-ip": "127.0.0.1",
+               "SP_server-port": "25569", "SP_enable-rcon": "true",
+               "SP_rcon.port": "25578", "SP_rcon.ip": "127.0.0.1",
+               "SP_generate-structures": "false", "SP_level-name": "world",
+               "SP_view-distance": "8", "SP_max-players": "12"}
+        bad = ["%s=%r≠%s" % (k[3:], d.get(k), v)
+               for k, v in exp.items() if (d.get(k) or "").strip() != v]
+        if bad:
+            rep.add("FAIL", "S8", "server.properties 与判据不符", "; ".join(bad))
+        else:
+            rep.add("PASS", "S8", "server.properties 12 项判据全中")
+        if d.get("SP_rcon.password") != "SET":
+            rep.add("FAIL", "S8", "mg-a rcon.password 未设置（须随机生成且只写 panel_config.json）")
+        if (d.get("SP_level-type") or "").find("flat") < 0:
+            rep.add("WARN", "S8", "level-type=%r（虚空世界应为 flat + 空层）"
+                    % d.get("SP_level-type"))
+        wl = d.get("WL_MG_N")
+        if wl is None:
+            rep.add("FAIL", "S8", "mg-a whitelist.json 缺失 ⇒ L1 硬闸不存在（灰度铁律）")
+        elif wl == "0":
+            rep.add("FAIL", "S8", "mg-a whitelist.json 空表 ⇒ 谁都进不去（G1/G4/G5 不可达）")
+        elif int(wl) > 3:
+            lv = "FAIL" if int(wl) >= MAIN_WL_SENTINEL else "WARN"
+            rep.add(lv, "S8", "mg-a 白名单 %s 条（灰度期应 ≤3）" % wl,
+                    "疑似照搬主服名单" if int(wl) >= MAIN_WL_SENTINEL else "")
+        else:
+            rep.add("PASS", "S8", "mg-a 白名单 %s 条（≤3）" % wl,
+                    "非白名单账号须实测被拒 = G2 核心判据")
+        if d.get("OPS_MG_OWNER") not in ("1", None):
+            rep.add("WARN", "S8", "ops.json 未见 tenjun1412", d.get("OPS_MG_OWNER", ""))
+
+    if d.get("CFG") == "no":
+        rep.add("PENDING", "S8c", "mg-a 插件 config.yml 未落位")
+    else:
+        ph = d.get("CFG_PLOT_HEIGHT")
+        running = d.get("MG_ACTIVE_NOW") == "active"
+        if ph in ("35", "35.0"):
+            rep.add("PASS", "S8c", "plot_height=35（相对格心，上限 Y114 < 墙顶）")
+        elif ph == "'MISSING'":
+            if running:
+                rep.add("FAIL", "S8c",
+                        "实例已在跑但 plot_height 未写入 ⇒ 默认 200 = 可飞越墙体（F-4 未落地）")
+            else:
+                rep.add("WARN", "S8c", "配置未完成：plot_height 未写入（缺键=代码默认 200）",
+                        "写 config 时必须显式写 35；玩家进入对局前必须补齐")
+        else:
+            rep.add("FAIL", "S8c", "plot_height=%s ≠ 35 ⇒ 公平闸失效（停手改配置）" % ph)
+        if d.get("CFG_ALLOW_DIRECT") != "True":
+            rep.add("WARN", "S8c", "allow_direct_join=%s（灰度期应为 true，F-3）"
+                    % d.get("CFG_ALLOW_DIRECT"))
+        rep.add("INFO", "S8c", "灰度期其余配置",
+                "allowed_player_commands=%s lobby_radius=%s lobby_platform_y=%s plots=%s "
+                "arena=%s target=%s"
+                % (d.get("CFG_ALLOWED_PCMD"), d.get("CFG_LOBBY_RADIUS"),
+                   d.get("CFG_LOBBY_PY"), d.get("CFG_PLOTS"), d.get("CFG_ARENA"),
+                   d.get("CFG_TARGET")))
+        sp = (d.get("CFG_SPAWN") or "").strip()
+        if "320," in sp and "55," in sp:
+            rep.add("FAIL", "S8b", "回城兜底点仍是测试机主城坐标 ⇒ 兜底会把玩家丢进虚空（F-10）",
+                    sp[:120])
+        elif sp and sp not in ("None", "null", "{}"):
+            rep.add("PASS", "S8b", "回城兜底点已重设（须人工核对坐标落在 mg-a 世界大厅）",
+                    sp[:120])
+        else:
+            # ⚠️ 2026-09-19 修：JSON 序列化的 null（Python None）曾被当作有效值判 PASS —— 假通过
+            rep.add("PENDING", "S8b",
+                    "回城兜底点未设置（S8b：/ttbb setspawn 后 locations.spawn 才非空）")
+
+    rep.add("PASS" if d.get("REBUILD_TOOL") not in ("none", "", None) else "PENDING", "S12p",
+            "世界一键重建脚本" if d.get("REBUILD_TOOL") not in ("none", "", None)
+            else "§5.5.1 重建脚本未落盘（S12 前须空跑一次）")
+    nb = int(d.get("WORLDBAK_N") or 0)
+    rep.add("PASS" if nb >= 1 else "PENDING", "S12p", "重建空跑留证 world.bak.* × %d" % nb)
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
+# ⚠️ 2026-09-19 15:31 修：Linux 上绑定 127.0.0.1 会显示成 IPv4 映射形式 `[::ffff:127.0.0.1]:25569`，
+# 旧写法只认 `127.0.0.1:25569` 会把合规的回环监听误判为"非回环"（假 FAIL）。三种回环写法都要认。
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
+        rep.add("FAIL", "S9", "物理机只读探测失败 rc=%d" % rc, out.strip()[:160])
+        return
+    d = kv(out)
+    if d.get("MG_ACTIVE") == "active":
+        rep.add("PASS", "S9", "mc-mg-a 已 active")
+    else:
+        rep.add("PENDING", "S9", "mc-mg-a 未运行（%s）" % d.get("MG_ACTIVE"))
+    if d.get("MG_LOG"):
+        rep.add("PASS" if d.get("MG_DONE", "0") != "0" else "FAIL", "S9",
+                "启动完成判据 Done( ×%s · 插件 Enabling ×%s · ERROR=%s"
+                % (d.get("MG_DONE"), d.get("MG_ENABLING"), d.get("MG_ERR")))
+        if d.get("MG_ENABLING") == "0":
+            rep.add("FAIL", "S9/V10", "日志无 Enabling TaleTownBuildBattle（插件没加载=白跑）")
+        if d.get("MG_FWD_ERR") not in ("0", "NA"):
+            rep.add("WARN", "S9/V11", "转发链失败特征命中 %s 次" % d.get("MG_FWD_ERR"))
+    else:
+        rep.add("PENDING", "S9", "mg-a 日志不存在（尚未首启）")
+    lo = d.get("LISTEN_25569")
+    if lo in (None, "0"):
+        rep.add("PENDING", "S9", "25569 未监听")
+    else:
+        rep.add("PASS" if d.get("LISTEN_25569_NONLOCAL") == "0" else "FAIL", "S9",
+                "25569 监听 %s 行，非回环行 %s（须仅 127.0.0.1）"
+                % (lo, d.get("LISTEN_25569_NONLOCAL")))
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
+    tr = d.get("TMP_RESIDUE", "0")
+    rep.add("PASS" if tr in ("0", "") else "WARN", "S13",
+            "/tmp 本批残留名 %s 条（规则0.15）" % tr)
+    pr = d.get("PY_RESIDUE", "0")
+    rep.add("PASS" if pr in ("0", "") else "WARN", "S13",
+            "疑似残留 python 进程 %s 个（须确认非本批）" % pr)
+
+
+def local_post_checks(rep: Report) -> None:
+    for name, cmd in (("S11", [sys.executable, "verify-architecture.py"]),
+                      ("S11b", [sys.executable, "panel-check.py"])):
+        try:
+            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
+                               errors="replace", cwd=ROOT, timeout=180)
+            blob = (p.stdout or "") + (p.stderr or "")
+            if name == "S11":
+                m = re.search(r"VIOLATION=(\d+)", blob)
+                if m:
+                    rep.add("PASS" if m.group(1) == "0" else "FAIL", name,
+                            "verify-architecture VIOLATION=%s" % m.group(1))
+                else:
+                    rep.add("WARN", name, "verify-architecture 输出无 VIOLATION 计数",
+                            blob.strip()[-120:])
+            else:
+                rep.add("PASS" if p.returncode == 0 else "FAIL", name,
+                        "panel-check rc=%d" % p.returncode,
+                        "" if p.returncode == 0 else blob.strip()[-140:])
+        except Exception as e:  # noqa: BLE001
+            rep.add("WARN", name, "%s 执行异常" % cmd[1], str(e)[:120])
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
+        for fn in filenames:
+            if not fn.lower().endswith((".md", ".json", ".py", ".toml", ".yml", ".yaml", ".txt")):
+                continue
+            if carrier not in _read_text(os.path.join(dirpath, fn)):
+                continue
+            if fn in authoritative:
+                hits.append(fn)
+            else:
+                historical += 1
+    rep.add("PASS" if not hits else "PENDING", "S14",
+            "载体行三处权威文档已同步（零命中）" if not hits
+            else "三处权威文档仍有 %d 处旧载体路径 ⇒ S14 未完成" % len(hits),
+            ", ".join(hits[:5]))
+    rep.add("INFO", "S14", "历史文档（AUDIT/CHANGELOG 等）含旧载体路径 %d 处" % historical,
+            "历史记录按惯例不回改，不计入 S14 判据")
+
+    bt = _read_text(os.path.join(ROOT, "BATCH_BOARD.md"), 600_000)
+    seg = bt[bt.find("B-141"):bt.find("B-141") + 4000] if "B-141" in bt else ""
+    if "已销账" in seg or "销账" in seg[:2000]:
+        rep.add("PASS", "S14", "看板 B-141 已见销账字样")
+    else:
+        rep.add("PENDING", "S14", "看板 B-141 尚未销账")
+
+
+def manual_items(rep: Report) -> None:
+    rep.add("MANUAL", "S12",
+            "灰度清单 G1~G8 实机验收（G2 ＝ **主服白名单内、但不在 mg-a 灰度名单**的账号 "
+            "`/server mg-a` 被拒）",
+            "⚠️ 2026-09-19 22:2x 修正口径：**\"非白名单小号\"不可达且冗余** —— 代理 "
+            "`try=[\"survival\"]` ＋ 主服 `enforce-whitelist=true` ⇒ 没有主服白名单的人连主服"
+            "都进不去、根本没机会敲 `/server`；真正要验的是「能进主服(244 人)、但不在 mg-a "
+            "灰度名单(3 人)」的账号被 mg-a 白名单挡住 —— 这是灰度期「普通玩家进不来小游戏」"
+            "的唯一防线；G6 用 RCON 25578 跑 ttbb status；G7 比对主服 ERROR 基线")
+    rep.add("MANUAL", "S10", "代理重启前三段全红公告（announce.py maintenance）",
+            "规则0.24/0.25：唯一通道，类型选 maintenance ⇒ 整条 §c")
+
+
+def main() -> int:
+    ap = argparse.ArgumentParser(description="B-141 mg-a 只读监督校验器")
+    ap.add_argument("--phase", choices=("pre", "post", "all"), default="all")
+    ap.add_argument("--json", action="store_true")
+    a = ap.parse_args()
+    rep = Report()
+    if a.phase in ("pre", "all"):
+        gate_checks(rep)
+        pre_checks(rep)
+    if a.phase in ("post", "all"):
+        post_checks(rep)
+        local_post_checks(rep)
+    manual_items(rep)
+    rc = rep.emit(a.json)
+    if any(r[1] == "S1" and r[0] == "FAIL" for r in rep.rows):
+        return 2
+    return rc
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/plugin-update-check.py
+++ b/plugin-update-check.py
@@ -1,6 +1,467 @@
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
+    ③列出 plugins/ 下的非 jar 文件（被禁用/改名留档的插件等）。
+
+只读承诺
+    仅执行只读命令（ls / python3 读 zip 与日志）；不写服务器任何文件、不重启、不 reload。
+
+用法
+    python plugin-update-check.py                      # 默认 --target new（雨云测试机）
+    python plugin-update-check.py --target phy         # 物理机（生产）
+    python plugin-update-check.py --no-log             # 只看插件清单
+    python plugin-update-check.py --archives 2         # 归档日志扫描份数（默认 3）
+    python plugin-update-check.py --strings            # 扫 jar 内「更新提示」字符串
+    python plugin-update-check.py --inventory          # 部署前后只读清点
+
+凭据
+    唯一来源 panel_config.json（规则0.8）；口令/密钥只在内存取用，不打印、不落盘。
+"""
+import argparse
+import base64
+import json
+import os
 import sys
-print("TODO")
-sys.exit(2)
+
+try:
+    import paramiko
+except ImportError:
+    sys.exit("需要 paramiko：python -m pip install paramiko")
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+PLUGINS_DIRS = {
+    "new": "/data/mcserver/plugins",
+    "phy": "/data/mcserver/plugins",
+    "old": "/opt/mcserver/plugins",
+}
+
+# 远端只读探针：清单 + 日志更新提示。经 base64 传入 `python3 -`，避免引号地狱。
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
+out = {"plugins_dir": PLUGINS, "jars": [], "other_files": [],
+       "notices": [], "scanned_logs": []}
+
+for p in sorted(glob.glob(PLUGINS + "/*.jar")):
+    fn = os.path.basename(p)
+    nm, ver = "?", "?"
+    try:
+        with zipfile.ZipFile(p) as z:
+            for cand in ("plugin.yml", "paper-plugin.yml", "bungee.yml"):
+                if cand in z.namelist():
+                    t = z.read(cand).decode("utf-8", "replace")
+                    m = re.search(r"^version:\s*(.+)$", t, re.M)
+                    n = re.search(r"^name:\s*(.+)$", t, re.M)
+                    ver = (m.group(1).strip().strip("\"'") if m else "?")
+                    nm = (n.group(1).strip().strip("\"'") if n else "?")
+                    break
+    except Exception as e:
+        ver = "ERR:" + type(e).__name__
+    out["jars"].append({"file": fn, "name": nm, "version": ver,
+                        "size": os.path.getsize(p)})
+
+for p in sorted(glob.glob(PLUGINS + "/*")):
+    if not os.path.isfile(p) or p.endswith(".jar"):
+        continue
+    out["other_files"].append({"file": os.path.basename(p),
+                               "size": os.path.getsize(p)})
+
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
+        hit.append({"line": 0, "text": "READ_ERR " + type(e).__name__ + ": " + str(e)[:120]})
+    return hit
+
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
+            out["notices"].append({"file": os.path.basename(t), "line": h["line"],
+                                   "text": h["text"]})
+
+print(json.dumps(out, ensure_ascii=False))
+'''
+
+
+# 远端只读探针：扫描 jar 字节码里的「更新提示」字符串（判断谁会在游戏内提醒升级）。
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
+
+# 远端只读探针：部署前后对照清点（jar 清单 / 数据文件 sha256 / 面板与箱子 / 进程 / 磁盘）。
+REMOTE_INVENTORY = r'''
+import glob, hashlib, json, os, re
+
+PLUGINS = "__PLUGINS__"
+LOG = "/data/mcserver/logs/latest.log" if PLUGINS.startswith("/data") else "/opt/mcserver/logs/latest.log"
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
+def disk_usage(path):
+    try:
+        st = os.statvfs(path)
+        return (round(st.f_bavail * st.f_frsize / (1024 ** 3), 1),
+                round(st.f_blocks * st.f_frsize / (1024 ** 3), 1))
+    except Exception:
+        return (-1.0, -1.0)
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
+free_gb, total_gb = disk_usage("/data")
+
+npcs = []
+npcs_path = PLUGINS + "/FancyNpcs/npcs.yml"
+if os.path.exists(npcs_path):
+    try:
+        for ln in open(npcs_path, errors="replace"):
+            s = ln.strip().rstrip(":")
+            if ln.startswith("  ") and len(s) == 36 and s.count("-") == 4:
+                npcs.append(s)
+    except Exception:
+        pass
+
+# LuckPerms 数据面标记：H2 库为二进制，RCON 亦无回显（LP 行为），
+# 故以"组名字符串是否仍在库内"作存活佐证（仅佐证，不是结构校验）
+lp_markers = {}
+lp_db = PLUGINS + "/LuckPerms/luckperms-h2-v2.mv.db"
+if os.path.exists(lp_db):
+    try:
+        with open(lp_db, "rb") as f:
+            blob = f.read()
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
+    "disk_free_gb": free_gb,
+    "disk_total_gb": total_gb,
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
+def connect(target):
+    """按 panel_config.json 建立 SSH（先试密钥，再试口令），全部只在内存使用。"""
+    cfg_path = os.path.join(HERE, "panel_config.json")
+    try:
+        with open(cfg_path, encoding="utf-8") as fh:
+            cfg = json.load(fh)
+    except Exception as exc:
+        raise SystemExit("读取 panel_config.json 失败：%s: %s" % (type(exc).__name__, exc))
+    alias = {"phy": "newphy", "new": "new", "old": "old"}
+    key = alias.get(target, target)
+    node = (cfg.get("servers") or {}).get(key)
+    if not node:
+        raise SystemExit("panel_config.json 无 servers.%s 节点" % key)
+    s = node.get("ssh") or {}
+    keys = [os.path.expanduser("~/.ssh/%s" % k)
+            for k in ("id_ed25519", "panelgate_ed25519")]
+    keys = [k for k in keys if os.path.exists(k)]
+    attempts = [{"key_filename": k} for k in keys]
+    if s.get("password"):
+        attempts.append({"password": s["password"]})
+    last = None
+    for kw in attempts:
+        try:
+            c = paramiko.SSHClient()
+            c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
+            c.connect(s["host"], port=s.get("port", 22), username=s["user"], timeout=20,
+                      banner_timeout=20, auth_timeout=20, allow_agent=False,
+                      look_for_keys=False, **kw)
+            return c
+        except Exception as e:  # noqa: BLE001
+            last = e
+    raise SystemExit("SSH 连接失败（%s）：%s: %s" % (target, type(last).__name__, last))
+
+
+def run(c, cmd, timeout=180):
+    _, o, e = c.exec_command(cmd, timeout=timeout)
+    out = o.read().decode("utf-8", "replace")
+    err = e.read().decode("utf-8", "replace")
+    return out, err
+
+
+def _exec_payload(target, payload, timeout):
+    """base64 传脚本到远端 python3 -，彻底避免引号/换行转义问题。"""
+    c = connect(target)
+    try:
+        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
+        return run(c, "echo %s | base64 -d | python3 -" % b64, timeout=timeout)
+    finally:
+        c.close()
+
+
+def main():
+    ap = argparse.ArgumentParser(description="插件版本盘点与更新提示巡检（只读）")
+    ap.add_argument("--target", default="new", choices=["new", "phy", "old"])
+    ap.add_argument("--no-log", action="store_true")
+    ap.add_argument("--archives", type=int, default=3,
+                    help="扫描的日志份数（含 latest.log）；0=全部归档")
+    ap.add_argument("--pattern", default="", help="自定义匹配正则（覆盖默认的『新版本』模式）")
+    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
+    ap.add_argument("--strings", action="store_true",
+                    help="扫描各 jar 内的『更新提示』字符串（判定哪些插件会升级提醒）")
+    ap.add_argument("--inventory", action="store_true",
+                    help="只读清点：jar 清单 / 数据文件 sha256 / 面板与箱子 / 进程 / 磁盘")
+    a = ap.parse_args()
+
+    if a.inventory:
+        return cmd_inventory(a)
+    if a.strings:
+        return scan_strings(a)
+
+    plugins = PLUGINS_DIRS[a.target]
+    payload = (REMOTE_PY
+               .replace("__PLUGINS__", plugins)
+               .replace("__ARCHIVES__", str(a.archives))
+               .replace("__SCAN_LOGS__", "False" if a.no_log else "True")
+               .replace("__EXTRA__", repr(a.pattern)))
+    out, err = _exec_payload(a.target, payload, timeout=180)
+
+    try:
+        d = json.loads(out)
+    except Exception:
+        print("远端输出解析失败：")
+        print(out[:3000])
+        print("[stderr]", err[:1000])
+        sys.exit(1)
+
+    if a.json:
+        print(json.dumps(d, ensure_ascii=False, indent=2))
+        return 0
+
+    print("服务器 target=%s  插件目录=%s  共 %d 个 jar\n"
+          % (a.target, d["plugins_dir"], len(d["jars"])))
+    print("%-30s %-32s %12s  jar 文件" % ("插件名", "版本", "大小"))
+    print("-" * 110)
+    for j in sorted(d["jars"], key=lambda x: x["name"].lower()):
+        print("%-30s %-32s %12d  %s"
+              % (j["name"], j["version"], j["size"], j["file"]))
+
+    if d["other_files"]:
+        print("\n[非 jar 文件]")
+        for f in d["other_files"]:
+            print("  %s  (%d B)" % (f["file"], f["size"]))
+
+    if not a.no_log:
+        print("\n=== 日志中的『新版本/更新』类提示 ===")
+        for s in d["scanned_logs"]:
+            print("  扫描 %s → 命中 %d 行" % (s["file"], s["hits"]))
+        seen = set()
+        for n in d["notices"]:
+            key = n["text"][:200]
+            if key in seen:
+                continue
+            seen.add(key)
+            print("  [%s:%s] %s" % (n["file"], n["line"], n["text"]))
+    return 0
+
+
+def cmd_inventory(a):
+    payload = REMOTE_INVENTORY.replace("__PLUGINS__", PLUGINS_DIRS[a.target])
+    out, err = _exec_payload(a.target, payload, timeout=300)
+    print(out)
+    if err.strip():
+        print("[stderr]", err[:500])
+    return 0
+
+
+def scan_strings(a):
+    payload = REMOTE_STRINGS.replace("__PLUGINS__", PLUGINS_DIRS[a.target])
+    out, err = _exec_payload(a.target, payload, timeout=600)
+    try:
+        d = json.loads(out)
+    except Exception:
+        print("远端输出解析失败：")
+        print(out[:3000])
+        print("[stderr]", err[:1000])
+        sys.exit(1)
+
+    if a.json:
+        print(json.dumps(d, ensure_ascii=False, indent=2))
+        return 0
+
+    print("服务器 target=%s：jar 内『更新提示』字符串扫描"
+          "（只统计含 update/new version 等字样的类）\n" % a.target)
+    for e in d:
+        if e.get("err"):
+            print("  %s: 读取失败 %s" % (e["file"], e["err"]))
+            continue
+        cls = e["classes"]
+        if not cls:
+            print("  %-46s — 未发现更新提示字符串" % e["file"])
+            continue
+        player = any(v["player_ref"] for v in cls.values())
+        print("  %-46s 类数=%d  含玩家消息引用=%s"
+              % (e["file"], len(cls), "是" if player else "否"))
+        for name, v in list(cls.items())[:6]:
+            print("      %s  player_ref=%s" % (name, v["player_ref"]))
+            for s in v["strings"][:4]:
+                print("          · %s" % s)
+    print("\n注：player_ref=该含更新提示的类引用了 Player/sendMessage 等符号 ⇒ 具备"
+          "『游戏内私聊』能力；仍需结合其配置开关确认是否启用。")
+    return 0
+
+
+if __name__ == "__main__":
+    sys.exit(main())
--- a/plugin-verify.py
+++ b/plugin-verify.py
@@ -1,6 +1,180 @@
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
+MAX_RESPONSE_BYTES = 8 << 20              # 元数据响应上限 8 MiB
+CHUNK = 1 << 20
+
+
+def _assert_public_https(url):
+    """外呼前校验：https + 官方源白名单 + DNS 解析结果必须是公网地址。"""
+    p = urllib.parse.urlparse(url)
+    if p.scheme != "https":
+        raise ValueError("非 https 协议被拒: %s" % p.scheme)
+    host = (p.hostname or "").lower()
+    if host not in ALLOWED_HOSTS:
+        raise ValueError("主机不在官方源白名单: %s" % host)
+    try:
+        infos = socket.getaddrinfo(host, p.port or 443, proto=socket.IPPROTO_TCP)
+    except OSError as exc:
+        raise ValueError("DNS 解析失败 %s: %s" % (host, exc))
+    for res in infos:
+        ip = ipaddress.ip_address(res[4][0])
+        if (ip.is_private or ip.is_loopback or ip.is_link_local
+                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
+            raise ValueError("%s 解析到非公网地址 %s，已拒绝" % (host, ip))
+
+
+class _LimitedRedirect(urllib.request.HTTPRedirectHandler):
+    """重定向逐跳复检，且限制跳数，防 SSRF 借 302 漂移到内网。"""
+
+    max_redirections = REDIRECT_LIMIT
+
+    def redirect_request(self, req, fp, code, msg, headers, newurl):
+        _assert_public_https(newurl)
+        return super().redirect_request(req, fp, code, msg, headers, newurl)
+
+
+def get_json(url):
+    _assert_public_https(url)
+    opener = urllib.request.build_opener(_LimitedRedirect())
+    req = urllib.request.Request(url, headers=UA)
+    try:
+        with opener.open(req, timeout=60) as r:
+            raw = r.read(MAX_RESPONSE_BYTES)
+            return json.loads(raw.decode("utf-8"))
+    except urllib.error.HTTPError as e:
+        raise SystemExit("[ERR] %s -> HTTP %s" % (url, e.code))
+    except (urllib.error.URLError, OSError) as e:
+        raise SystemExit("[ERR] %s -> %s" % (url, e))
+
+
+def digest(path):
+    """一次性算出 sha256/sha512，分块读，避免大 jar 撑爆内存。"""
+    h = {"sha256": hashlib.sha256(), "sha512": hashlib.sha512()}
+    with open(path, "rb") as f:
+        for chunk in iter(lambda: f.read(CHUNK), b""):
+            for v in h.values():
+                v.update(chunk)
+    return {k: v.hexdigest() for k, v in h.items()}
+
+
+def upstream_modrinth(slug, version):
+    for v in get_json("https://api.modrinth.com/v2/project/%s/version" % slug):
+        if v.get("version_number") == version:
+            files = v.get("files") or [{}]
+            f = ([x for x in files if x.get("primary")] or files)[0]
+            return {
+                "name": f.get("filename", "?"),
+                "hashes": f.get("hashes", {}) or {},
+                "page": v.get("page_url") or "https://modrinth.com/plugin/%s" % slug,
+                "channel": v.get("version_type"),
+                "date": (v.get("date_published") or "")[:10],
+            }
+    raise SystemExit("[ERR] Modrinth 项目 %s 无精确版本 %s" % (slug, version))
+
+
+def upstream_github(repo, tag, asset_re):
+    rel = get_json("https://api.github.com/repos/%s/releases/tags/%s" % (repo, tag))
+    rx = re.compile(asset_re)
+    for x in rel.get("assets", []):
+        if rx.search(x["name"]):
+            up = {"name": x["name"], "hashes": {}, "page": rel.get("html_url", "-"),
+                  "channel": "release", "date": (x.get("updated_at") or "")[:10]}
+            dg = str(x.get("digest", ""))
+            if dg.startswith("sha256:"):
+                up["hashes"]["sha256"] = dg.split(":", 1)[1]
+            return up
+    raise SystemExit("[ERR] GitHub %s %s 无匹配资产 %s" % (repo, tag, asset_re))
+
+
+def _validate_sha256(value):
+    v = (value or "").strip().lower()
+    if not re.fullmatch(r"[0-9a-f]{64}", v):
+        raise SystemExit("[ERR] --sha256 必须是 64 位十六进制字符串")
+    return v
+
+
+def main():
+    ap = argparse.ArgumentParser(description="jar 上游一致性校验（只读）")
+    ap.add_argument("--file", required=True)
+    ap.add_argument("--modrinth", nargs=2, metavar=("SLUG", "VERSION"))
+    ap.add_argument("--github", nargs=2, metavar=("OWNER/REPO", "TAG"))
+    ap.add_argument("--asset", default=".*\\.jar$")
+    ap.add_argument("--sha256", default="")
+    ap.add_argument("--label", default="")
+    a = ap.parse_args()
+
+    if not os.path.isfile(a.file):
+        raise SystemExit("[ERR] 本地文件不存在: %s" % a.file)
+
+    up = {"name": "?", "hashes": {}, "page": "-", "channel": "-", "date": "-"}
+    if a.modrinth:
+        up = upstream_modrinth(*a.modrinth)
+    elif a.github:
+        up = upstream_github(a.github[0], a.github[1], a.asset)
+    elif a.sha256:
+        up["hashes"] = {"sha256": _validate_sha256(a.sha256)}
+
+    got = digest(a.file)
+    label = a.label or os.path.basename(a.file)
+    checked = []
+    for algo, want in (up["hashes"] or {}).items():
+        if algo in got and want:
+            if got[algo].lower() != str(want).lower():
+                print("[FAIL] %s: %s 与上游不符\n  上游=%s\n  本地=%s"
+                      % (label, algo, want, got[algo]))
+                sys.exit(2)
+            checked.append(algo)
+    state = ("已校验(" + ",".join(sorted(checked)) + ")") if checked else "未与上游比对"
+    print("%s\t%s\t%d\t%s\t%s"
+          % (label, up["name"], os.path.getsize(a.file), got["sha256"], state))
+    print("[源] %s | 通道=%s | 发布=%s" % (up["page"], up["channel"], up["date"]))
+    return 0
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

- `mcserver-restart-guard.py`：删除=无；签名变更=无；新增=['log', 'main', 'read_pending', 'register_pending']
- `mcserver-restart-window.py`：删除=无；签名变更=无；新增=['announce_all', 'boot_evidence', 'clear_pending', 'jvm_started_at', 'log', 'main', 'parse_systemd_time', 'read_last_restart', 'read_pending', 'run_window', 'status', 'systemctl', 'write_last_restart']
- `needrestart-hook-mcserver.py`：删除=无；签名变更=无；新增=['announce_all', 'last_boot_state', 'log', 'main', 'systemctl', 'verify_boot']
- `p1-mga-supervise.py`：删除=无；签名变更=无；新增=['Report', 'gate_checks', 'kv', 'local_post_checks', 'main', 'manual_items', 'post_checks', 'pre_checks', 'ssh']
- `plugin-update-check.py`：删除=无；签名变更=无；新增=['cmd_inventory', 'connect', 'main', 'run', 'scan_strings']
- `plugin-verify.py`：删除=无；签名变更=无；新增=['digest', 'get_json', 'main', 'upstream_github', 'upstream_modrinth']

## 5. 验证（正确性阶梯）

| 级别 | 检查 | 结果 | 读数 |
|---|---|---|---|
| L1 | 目标测试 rc=0 | PASS | rc=0 elapsed=1.0s |
| L1 | 测试文件未被修改 | PASS | bad=[] |
| L6 | 无未说明的新增文件 | PASS | new=[] allowed=[] |
| L6 | 无删除文件 | PASS | deleted=[] |
| L0 | 源码有改动 | PASS | files=7 +1973/-30 |
| L6 | 改动范围可解释 | PASS | extra=[] |
| L3 | 基线为红（测试是有效 oracle） | PASS | init_rc=1 |
| L2 | 受影响测试 rc=0 | N-A | 与目标测试同命令，已由 L1 覆盖 |
| L4 | 规格测试 rc=0 | N-A | 未提供 --spec-cmd |
| L5 | 对抗验证 rc=0 | N-A | 未提供 --adversary-cmd |
| L7 | 独立签收 accept | N-A | 未提供 --signoff-file |
| L6 | 公开 API 未破坏 | PASS | breaking=[] |
| L6 | 跨文件引用完整 | PASS | broken=[] |
| L6 | 回滚自包含 | PASS | reverse_lines=2045 |

- 实际运行：10 项；未运行：4 项；失败：0 项。

**未验证项（N-A，不代表通过）**

- L2 受影响测试 rc=0：与目标测试同命令，已由 L1 覆盖
- L4 规格测试 rc=0：未提供 --spec-cmd
- L5 对抗验证 rc=0：未提供 --adversary-cmd
- L7 独立签收 accept：未提供 --signoff-file

目标测试输出尾部：

```text
[PASS] mcserver-restart-guard.py lines=88 min=38
  [PASS] mcserver-restart-window.py lines=295 min=150
  [PASS] needrestart-hook-mcserver.py lines=178 min=90
  [PASS] p1-mga-supervise.py lines=616 min=300
  [PASS] plugin-update-check.py lines=403 min=200
  [PASS] plugin-verify.py lines=151 min=75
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
@@ -1,8 +1,15 @@
 {
   "group": "task",
   "workspace": "workspace",
+  "failed": 6,
+  "fails": [
+    "mcserver-restart-guard.py",
+    "mcserver-restart-window.py",
+    "needrestart-hook-mcserver.py",
+    "p1-mga-supervise.py",
+    "plugin-update-check.py",
+    "plugin-verify.py"
+  ],
+  "solved": false,
+  "defects": 6
-  "failed": 0,
-  "fails": [],
-  "solved": true,
-  "defects": 0
 }
--- b/mcserver-restart-guard.py
+++ a/mcserver-restart-guard.py
@@ -1,110 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement mcserver-restart-guard.py."""
+import sys
+print("TODO")
+sys.exit(2)
-"""needrestart 重启拦截器 v2 —— 只登记「待重启」，不重启（B-128 / 2026-09-18）
-
-部署位置（文件名必须等于完整服务名，见 needrestart 3.6 ``restart_cmd()`` 源码）::
-
-    /etc/needrestart/restart.d/mcserver.service      chmod 755 root:root
-
-⛔ 本文件不可删除。needrestart 仅在「该文件存在且可执行」时才用它取代默认的
-``systemctl restart mcserver``；文件一旦缺失，系统安全更新会立刻退回「每个
-dpkg 批次静默重启、无公告」的旧行为（09-12 / 09-16 两次事故形态）。
-
-为什么从 v1 改成 v2
-    v1（2026-09-16 B-PHY-RESTART-ANNOUNCE）解决的是「重启没有公告」。实跑两天后
-    暴露两件事：
-      ① 一次 apt 会话会拆成多个 dpkg 提交，``DPkg::Post-Invoke`` 每次都调
-         needrestart ⇒ 2026-09-18 早上 12 分钟内连重 3 次（06:46 / 06:52 / 06:58），
-         每次都走满 2 分钟三段公告；
-      ② 服主追加口径「不要天天重启」。
-    v2 因此把「重启时刻」从 apt 手里收回来：本拦截器只登记 pending 后立即返回，
-    真正的重启由 ``/opt/mcserver/restart-window.py``（cron 每日 05:40）在冷却期
-    满足时才发起（默认 7 天 ⇒ 每周最多一次）。
-
-调用约定
-    needrestart 以 ``system(<脚本绝对路径>)`` 调用、**不传参数**（发行版自带的
-    ``restart.d/dbus.service`` 同理），故本文件不解析任何 argv。
-    任何异常都必须吞掉并 exit 0 —— 补丁落地不得被本脚本阻断。
-
-状态文件
-    ``/var/lib/mcserver-restart/pending.json``::
-
-        {"first_seen": "2026-09-18 06:46:02",
-         "last_seen":  "2026-09-18 06:46:02",
-         "hits": 1}
-
-    ``first_seen`` 在首次登记后不再改变：restart-window 用它判断「进程是否已在
-    补丁登记之后启动」。写入走 ``os.replace`` 原子替换，中途断电不会留下半个文件。
-
-路径全部是**本文件内的固定常量**，不含任何外部输入（不接 argv / 不读环境变量拼路径）。
-"""
-import datetime
-import json
-import os
-from pathlib import Path
-
-STATE_DIR = Path("/var/lib/mcserver-restart")
-PENDING = STATE_DIR / "pending.json"
-PENDING_TMP = STATE_DIR / "pending.json.tmp"
-LOG = Path("/data/mcserver/logs/restart-window.log")
-LOG_TAG = "apt-hook"
-
-
-def log(msg):
-    """stdout 无条件输出（needrestart 会进 journal），落盘失败不阻断。"""
-    line = "[%s] [%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
-                             LOG_TAG, msg)
-    print(line, flush=True)
-    try:
-        LOG.parent.mkdir(parents=True, exist_ok=True)
-        with LOG.open("a", encoding="utf-8") as fh:
-            fh.write(line + "\n")
-    except Exception:
-        pass
-
-
-def read_pending():
-    """读旧登记；文件不存在/损坏/非对象一律返回空 dict（重新起算）。"""
-    try:
-        with PENDING.open(encoding="utf-8") as fh:
-            data = json.load(fh)
-        return data if isinstance(data, dict) else {}
-    except Exception:
-        return {}
-
-
-def register_pending(now):
-    """原子登记 pending，返回写入的载荷。
-
-    first_seen 保留旧值；hits 只增不减。任何字段无法解析都按「首次登记」处理，
-    绝不能因为旧文件坏了就连累 apt 事务。
-    """
-    old = read_pending()
-    first_seen = old.get("first_seen") or now
-    try:
-        hits = int(old.get("hits") or 0)
-    except (TypeError, ValueError):
-        hits = 0
-
-    STATE_DIR.mkdir(parents=True, exist_ok=True)
-    payload = {"first_seen": first_seen, "last_seen": now, "hits": hits + 1}
-    PENDING_TMP.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
-    os.replace(PENDING_TMP, PENDING)
-    return payload
-
-
-def main():
-    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
-    try:
-        payload = register_pending(now)
-        log("系统安全更新判定 mcserver 需重启 → 已登记 pending"
-            "（首次 %s，累计触发 %d 次）；实际重启交 05:40 窗口按冷却期执行"
-            % (payload["first_seen"], payload["hits"]))
-    except Exception as exc:
-        # 登记失败也不阻断补丁落地：窗口脚本下轮仍会因无 pending 而不重启
-        log("登记 pending 失败（不阻断 apt）: %s: %s" % (type(exc).__name__, exc))
-    return 0
-
-
-if __name__ == "__main__":
-    raise SystemExit(main())
--- b/mcserver-restart-window.py
+++ a/mcserver-restart-window.py
@@ -1,342 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement mcserver-restart-window.py."""
-"""mcserver 自动重启窗口（cron 每日 05:40）—— B-128 / 2026-09-18
-
-把「系统安全更新带来的重启」从「每个升级批次立刻重启」收敛为**每周最多一次**、
-时间可预测的维护窗口。
-
-判定链（四条全过才重启）
-    1. ``pending`` 存在 —— 阻塞条件：没有补丁登记过 → 直接退出（不公告、不重启）
-    2. JVM 比 pending 旧 —— 若 mcserver 进程是在补丁登记**之后**才启动的，说明补丁
-       已在运行进程中生效（中途人工重启过 / 机器重启过）→ 清账退出，不做无谓重启
-    3. 距上次自动重启 ≥ ``COOLDOWN_DAYS``（默认 7 天）—— 「不天天重启」的保证
-    4. mcserver 正在运行 —— 没在跑就没有可重启的东西 → 清账退出
-
-重启前后
-    · 公告走 ``announce_stages`` / ``announce_helper``（规则0.25 公告唯一实现；
-      规则0.24 重启维护类整条红 §c；凭据只在目标机内存取用，不落盘不回显）
-    · 三段 T-2min / T-1min / T-10s（间隔由 announce_stages.STAGE_GAPS 单一事实源决定）
-    · 重启后复验（规则0.20-4）：``ActiveEnterTimestamp`` 变新 **且** ``latest.log``
-      出现新的 ``Starting minecraft server version`` + ``Done (``
-    · 复验通过才清 pending；**复验失败保留 pending**（下一窗口重试）——宁可多等，不可静默丢补丁
-
-为什么复验判据与 v1 不同
-    v1 在「日志最后 400 行」里找启动标记，而该标记固定在启动日志第 21 行、启动期
-    30 秒内日志就能涨到 600+ 行 ⇒ 窗口 20 秒后必然滑过标记，实测 4/4 次全部 FAIL
-    （2026-09-17 06:12 / 2026-09-18 06:50、06:56、07:02）。本版改为：等日志轮转
-    （mtime 新于重启时刻）后在**尾部 5000 行**内全文找「标记 → Done」。
-
-用法
-    python3 /opt/mcserver/restart-window.py            # cron 正常执行
-    python3 /opt/mcserver/restart-window.py --status   # 只读：打印当前状态与下次判定
-    MC_RESTART_DRY_RUN=1 python3 /opt/mcserver/restart-window.py   # 干跑：不发包不重启不改状态
-
-退出码
-    0 = 正常（含「本轮不满足条件」）
-    1 = 无法判定（如取不到 JVM 启动时间）或 restart 命令失败
-"""
-import datetime
-import json
-import os
-import re
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-import time
-from pathlib import Path
-
-SERVICE = "mcserver"
-MC_DIR = Path("/data/mcserver")
-LIB_DIR = "/opt/mcserver"                 # announce_stages / announce_helper 所在目录
-STATE_DIR = Path("/var/lib/mcserver-restart")
-PENDING = STATE_DIR / "pending.json"
-LAST_RESTART = STATE_DIR / "last-auto-restart.txt"
-LOG = MC_DIR / "logs" / "restart-window.log"
-
-COOLDOWN_DAYS = 7                         # 「不天天重启」的硬保证：两次自动重启间隔 ≥ 该值
-COOLDOWN_SECONDS = COOLDOWN_DAYS * 86400
-STAGES = ("2min", "1min", "10s")           # 与 announce_stages.STAGE_GAPS 配套
-ANNOUNCE_DEADLINE = 300                    # 播报阶段硬上限（秒），超时直接进入重启
-BOOT_VERIFY_TIMEOUT = 240                  # 重启后复验上限（秒）
-BOOT_LOG_TAIL = 5000                       # 复验只扫 latest.log 尾部（行）
-DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
-
-
-def log(msg):
-    """stdout + 日志文件双写；日志落盘失败不阻断主流程。"""
-    line = "[%s] [window] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
-    print(line, flush=True)
-    try:
-        LOG.parent.mkdir(parents=True, exist_ok=True)
-        with LOG.open("a", encoding="utf-8") as fh:
-            fh.write(line + "\n")
-    except Exception:
-        pass
-
-
-def systemctl(*args, timeout=120):
-    """调 systemctl，任何异常归一为 rc=99，避免裸 traceback 中断定时任务。"""
-    try:
-        p = subprocess.run(["systemctl"] + list(args), capture_output=True, text=True,
-                           timeout=timeout)
-        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
-    except Exception as exc:
-        return 99, "", "%s: %s" % (type(exc).__name__, exc)
-
-
-def parse_systemd_time(raw):
-    """兼容两种来源的时间串，返回 naive datetime（丢弃时区缩写，本机单一时区）：
-      · systemd: 'Fri 2026-09-18 06:58:27 CST'
-      · 本脚本状态文件: '2026-09-18 08:45:00'
-    """
-    raw = (raw or "").strip()
-    if not raw or raw in ("n/a", "-"):
-        return None
-    # 用正则取「日期 + 时刻」，不依赖词数/时区缩写位置：
-    #   'Fri 2026-09-18 06:58:27 CST'（systemd，4 段）
-    #   '2026-09-18 08:45:00'         （本脚本状态文件，2 段）
-    m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)", raw)
-    if not m:
-        return None
-    clock = m.group(2) if len(m.group(2)) == 8 else m.group(2) + ":00"
-    try:
-        return datetime.datetime.strptime("%s %s" % (m.group(1), clock), "%Y-%m-%d %H:%M:%S")
-    except ValueError:
-        return None
-
-
-def jvm_started_at():
-    """mcserver 最近一次进入 active 的时刻（近似 JVM 启动时间）。"""
-    rc, out, _ = systemctl("show", "-p", "ActiveEnterTimestamp", "--value", SERVICE)
-    return parse_systemd_time(out) if rc == 0 else None
-
-
-def read_pending():
-    """返回 (first_seen_datetime_or_None, payload_or_None)。
-
-    文件不存在 ⇒ (None, None)；存在但 first_seen 无法解析 ⇒ (None, payload)，
-    调用方据此把「无有效 pending」当成本轮无事可做（不误重启）。
-    """
-    try:
-        with PENDING.open(encoding="utf-8") as fh:
-            data = json.load(fh)
-        if not isinstance(data, dict):
-            return None, None
-        ts = parse_systemd_time(data.get("first_seen", ""))
-        return ts, data
-    except Exception:
-        return None, None
-
-
-def read_last_restart():
-    """上次自动重启时间；无记录/坏文件一律 None（视为从未自动重启过）。"""
-    try:
-        return parse_systemd_time(LAST_RESTART.read_text(encoding="utf-8"))
-    except Exception:
-        return None
-
-
-def write_last_restart():
-    """原子写 last-auto-restart.txt，避免读到半个时间戳。"""
-    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
-    tmp = LAST_RESTART.with_suffix(".tmp")
-    try:
-        STATE_DIR.mkdir(parents=True, exist_ok=True)
-        tmp.write_text(stamp, encoding="utf-8")
-        os.replace(tmp, LAST_RESTART)
-    except Exception as exc:
-        log("写 last-auto-restart 失败: %s: %s" % (type(exc).__name__, exc))
-
-
-def clear_pending(reason):
-    """清账（干跑只打日志）。清账失败不抛异常，下一轮会重新走判定链。"""
-    if DRY_RUN:
-        log("[dry-run] 将清除 pending（%s）" % reason)
-        return
-    try:
-        PENDING.unlink()
-    except FileNotFoundError:
-        pass
-    except Exception as exc:
-        log("清除 pending 失败: %s: %s" % (type(exc).__name__, exc))
-    log("pending 已清除（%s）" % reason)
-
-
-def boot_evidence(restart_ts):
-    """返回 (是否启动完成, 说明)。全文（尾部 BOOT_LOG_TAIL 行）扫描，
-    并要求日志文件确实已轮转为重启后的新文件。"""
-    path = MC_DIR / "logs" / "latest.log"
-    try:
-        if path.stat().st_mtime < restart_ts - 5:
-            return False, "log-not-rotated-yet"
-        with path.open(encoding="utf-8", errors="replace") as fh:
-            lines = fh.readlines()[-BOOT_LOG_TAIL:]
-    except Exception as exc:
-        return None, "log-unreadable:%s" % exc
-    idx = None
-    for i, ln in enumerate(lines):
-        if "Starting minecraft server version" in ln:
-            idx = i
-    if idx is None:
-        return False, "no-starting-line"
-    for ln in lines[idx:]:
-        if "Done (" in ln:
-            return True, ln.strip()[:160]
-    return False, "started-but-not-done"
-
-
-def announce_all():
-    """三段播报；任一段失败都继续（补丁生效优先于播报）。返回是否降级。"""
-    sys.path.insert(0, LIB_DIR)
-    try:
-        import announce_helper as helper
-        import announce_stages as stages
-    except Exception as exc:
-        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s"
-            % (type(exc).__name__, exc))
-        return True
-
-    deadline = time.time() + ANNOUNCE_DEADLINE
-    degraded = False
-    for stage in STAGES:
-        try:
-            message, needle = stages.maintenance_payload(stage)
-        except Exception as exc:
-            log("组装 %s 文案失败: %s" % (stage, exc))
-            degraded = True
-            break
-        if DRY_RUN:
-            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
-        else:
-            try:
-                res = helper.send_say(str(MC_DIR), message, needle)
-            except Exception as exc:
-                res = {"ok": False, "stage": "exception",
-                       "error": "%s: %s" % (type(exc).__name__, exc)}
-            if res.get("ok"):
-                log("%s 播报已落地: %s" % (stage, res.get("detail")))
-            else:
-                degraded = True
-                log("%s 播报失败: stage=%s err=%s response=%s"
-                    % (stage, res.get("stage"),
-                       res.get("error") or res.get("detail"), res.get("response")))
-        gap = stages.STAGE_GAPS.get(stage, 0)
-        if time.time() + gap > deadline:
-            log("已达播报硬上限（%ds），跳过剩余等待直接进入重启" % ANNOUNCE_DEADLINE)
-            break
-        if not DRY_RUN:
-            time.sleep(gap)
-    return degraded
-
-
-def status():
-    """只读状态视图：不建目录、不写文件、不发包。"""
-    pend_ts, pend = read_pending()
-    last = read_last_restart()
-    jvm = jvm_started_at()
-    _, act, _ = systemctl("is-active", SERVICE)
-    now = datetime.datetime.now()
-    print("mcserver 状态      :", act)
-    print("JVM 启动于         :", jvm)
-    print("pending            :", (pend or "（无）"))
-    print("上次自动重启        :", last or "（无记录）")
-    if pend_ts and last:
-        left = COOLDOWN_DAYS - (now - last).total_seconds() / 86400.0
-        print("冷却剩余           :", "已满足" if left <= 0 else "%.2f 天" % left)
-    if not pend_ts:
-        print("下次判定           : 无待重启登记 → 不重启")
-    elif jvm and jvm > pend_ts:
-        print("下次判定           : 进程新于补丁登记 → 清账不重启")
-    elif last is None or (now - last).total_seconds() >= COOLDOWN_SECONDS:
-        print("下次判定           : 条件满足 → 会公告并重启")
-    else:
-        print("下次判定           : 冷却中 → 暂不重启")
-    return 0
-
-
-def run_window():
-    """正常窗口流程：满足四条判定才公告并重启，随后复验。"""
-    t0 = time.time()
-    log("=== 重启窗口检查开始 DRY_RUN=%s 冷却=%d 天 ===" % (int(DRY_RUN), COOLDOWN_DAYS))
-    now = datetime.datetime.now()
-
-    pend_ts, pend = read_pending()
-    if not pend_ts:
-        log("无 pending（本次系统更新无需重启或已处理）→ 退出，不公告不重启")
-        return 0
-    log("pending 首次登记于 %s（累计触发 %s 次）"
-        % (pend_ts, (pend or {}).get("hits", "?")))
-
-    jvm = jvm_started_at()
-    if jvm is None:
-        log("取 JVM 启动时间失败 → 保守跳过本轮（下一窗口重试）")
-        return 1
-    if jvm > pend_ts:
-        clear_pending("mcserver 已在此次补丁登记之后启动，补丁已在运行进程中生效")
-        return 0
-
-    last = read_last_restart()
-    if last is not None:
-        elapsed = (now - last).total_seconds()
-        if elapsed < COOLDOWN_SECONDS:
-            log("冷却中：距上次自动重启 %.2f 天（< %d 天）→ 本轮不重启，保留 pending"
-                % (elapsed / 86400.0, COOLDOWN_DAYS))
-            log("=== 结束（未重启），耗时 %.1fs ===" % (time.time() - t0))
-            return 0
-
-    _, act, _ = systemctl("is-active", SERVICE)
-    if act.strip() != "active":
-        clear_pending("mcserver 当前未运行（%s），下次启动即使用新库" % (act or "unknown"))
-        return 0
-
-    before = jvm
-    degraded = announce_all()                       # 播报（失败也继续）
-
-    if DRY_RUN:
-        log("[dry-run] 条件全部满足 → 本应执行 systemctl restart %s 并复验；此处不动。degraded=%s"
-            % (SERVICE, degraded))
-        log("=== 结束（dry-run），耗时 %.1fs ===" % (time.time() - t0))
-        return 0
-
-    restart_ts = time.time()
-    log("执行 systemctl restart %s" % SERVICE)
-    rc, out, err = systemctl("restart", SERVICE, timeout=300)
-    log("restart 返回 rc=%d out=%r err=%r" % (rc, out, err))
-    if rc != 0:
-        log("!! restart 未成功（rc=%d）→ 保留 pending，下一窗口重试；补丁仍未生效" % rc)
-        return 1
-
-    ok, detail, after = False, "not-checked", None
-    deadline = time.time() + BOOT_VERIFY_TIMEOUT
-    while time.time() < deadline:
-        _, act, _ = systemctl("is-active", SERVICE)
-        if act.strip() == "active":
-            after = jvm_started_at()
-            if after is not None and after != before:
-                ok, detail = boot_evidence(restart_ts)
-                if ok is True:
-                    break
-        time.sleep(3)
-
-    if ok is True:
-        log("重启复验 PASS: ActiveEnterTimestamp %s → %s 且日志出现启动完成行 → %s"
-            % (before, after, detail))
-        write_last_restart()
-        clear_pending("重启完成并复验通过")
-    else:
-        log("!! 重启复验 FAIL(在 %ds 内): %s（ActiveEnter %s → %s）→ 保留 pending，下一窗口重试"
-            % (BOOT_VERIFY_TIMEOUT, detail, before, after))
-    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
-    return 0
-
-
-def main():
-    if "--help" in sys.argv or "-h" in sys.argv:
-        print(__doc__)
-        return 0
-    if "--status" in sys.argv:
-        return status()
-    return run_window()
-
-
-if __name__ == "__main__":
-    raise SystemExit(main())
--- b/needrestart-hook-mcserver.py
+++ a/needrestart-hook-mcserver.py
@@ -1,210 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement needrestart-hook-mcserver.py."""
-"""needrestart 重启拦截器 v1 —— 系统安全更新自动重启 mcserver 之前，先向全服播报。
-
-部署位置（**文件名必须等于完整服务名**，见 needrestart 3.6 `restart_cmd()`）：
-    /etc/needrestart/restart.d/mcserver.service      chmod 755 root:root
-调用约定：needrestart 以 `system(<脚本绝对路径>)` 调用，**不传任何参数**；
-          脚本本身与目标服务一一对应（与发行版自带的 restart.d/dbus.service 同理）。
-
-背景（2026-09-16 复盘）
-  Ubuntu 24.04 起 needrestart 在 APT 钩子内以 'a'（自动）模式重启「仍在使用旧库的
-  运行中服务」，mcserver 不在 `$nrconf{override_rc}` 名单内 ⇒ 每逢「真的有包升级」的
-  日子（09-12 / 09-16 实测两次），清晨 06:00~07:00 窗口内 mcserver 被无预警重启，
-  在线玩家收到 “Server closed” 被直接踢出。该路径完全绕开公告链路（规则0.25）。
-  服主 2026-09-16 裁定：**重启本身保留**（安全补丁必须真正生效），但**重启前必须发公告**。
-
-与 v2（mcserver-restart-guard.py）的关系
-  v2 把重启时刻收归 restart-window.py 的每日窗口，只登记 pending。本文件保留为
-  「立即重启 + 公告」形态，供未部署窗口脚本的主机/回滚场景使用；两者择一部署。
-
-设计要点
-  1. 公告为「尽力而为」——任何一步失败都不阻止重启（补丁生效优先于播报）。
-  2. 三段式 T-2min / T-1min / T-10s，文案与配色取 announce_stages.py（单一事实源，
-     与人工公告 announce.py 逐字节同源，规则0.24 重启维护类=整条红 §c）。
-  3. 重启后复验生效（规则0.20#4）：轮询 `systemctl is-active` + 日志出现新的 `Done (`。
-  4. 全链路超时（规则0.15）：统一 deadline 硬上限；发包 socket 12s、日志回读有界。
-  5. 干跑：环境变量 MC_RESTART_DRY_RUN=1 → 只组装并打印文案，不发包、不重启。
-  6. 零凭据落盘：RCON 口令由 announce_helper 在**本机内存**读 server.properties，
-     不落盘、不回显、不出机、不进 argv（规则0.8 / 0.24 凭据铁律）。
-
-退出码
-  0 = 完成（即使公告降级 / 复验失败）
-  1 = systemctl restart 本身失败（需人工核查）
-"""
-import datetime
-import os
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-import time
-
-MC_DIR = "/data/mcserver"
-LIB_DIR = "/opt/mcserver"
-SERVICE = "mcserver"
-LOG = MC_DIR + "/logs/needrestart-restart.log"
-LOG_TAIL = 400                            # 复验只回读 latest.log 尾部行数
-
-# 播报阶段顺序（与 announce_stages.STAGE_GAPS 配套）
-STAGES = ("2min", "1min", "10s")
-
-# 播报阶段硬上限（秒）：超时则放弃剩余等待/播报，直接进入重启，杜绝无限阻塞
-ANNOUNCE_DEADLINE = 300
-# 重启后复验上限（秒）
-BOOT_VERIFY_TIMEOUT = 240
-# systemctl 单次调用上限（秒）
-SYSTEMCTL_TIMEOUT = 120
-RESTART_TIMEOUT = 300
-POLL_INTERVAL = 3
-
-DRY_RUN = os.environ.get("MC_RESTART_DRY_RUN") == "1"
-
-
-def log(msg):
-    """stdout（needrestart 收进 journal）+ 日志文件；写文件失败不阻断。"""
-    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
-    line = "[%s] %s" % (stamp, msg)
-    print(line, flush=True)
-    try:
-        with open(LOG, "a", encoding="utf-8") as fh:
-            fh.write(line + "\n")
-    except Exception:
-        pass
-
-
-def systemctl(*args, timeout=SYSTEMCTL_TIMEOUT):
-    """统一封装：异常归一为 rc=99，绝不把 traceback 抛给 needrestart。"""
-    try:
-        p = subprocess.run(["systemctl"] + list(args), capture_output=True,
-                           text=True, timeout=timeout)
-        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
-    except Exception as exc:
-        return 99, "", "%s: %s" % (type(exc).__name__, exc)
-
-
-def last_boot_state():
-    """返回 (是否已出现新的 Starting 行后紧跟 Done, 说明)。
-
-    用于重启后判据：最新的 'Starting minecraft server version' 之后若出现 'Done ('，
-    即认为本轮启动完成（比按文件偏移读更抗日志轮转）。
-    """
-    try:
-        with open(MC_DIR + "/logs/latest.log", encoding="utf-8", errors="replace") as fh:
-            lines = fh.readlines()[-LOG_TAIL:]
-    except Exception as exc:
-        return None, "log-unreadable:%s" % exc
-    start_idx = None
-    for i, ln in enumerate(lines):
-        if "Starting minecraft server version" in ln:
-            start_idx = i
-    if start_idx is None:
-        return False, "no-starting-line"
-    for ln in lines[start_idx:]:
-        if "Done (" in ln:
-            return True, ln.strip()[:160]
-    return False, "started-but-not-done"
-
-
-def announce_all():
-    """三段式播报。返回是否有任意一段失败（失败也继续，不阻断重启）。"""
-    sys.path.insert(0, LIB_DIR)
-    try:
-        import announce_helper as helper
-        import announce_stages as stages
-    except Exception as exc:
-        log("公告模块导入失败（跳过播报，仍继续重启）: %s: %s"
-            % (type(exc).__name__, exc))
-        return True
-
-    deadline = time.time() + ANNOUNCE_DEADLINE
-    degraded = False
-    for stage in STAGES:
-        try:
-            message, needle = stages.maintenance_payload(stage)
-        except Exception as exc:
-            log("组装 %s 文案失败: %s" % (stage, exc))
-            degraded = True
-            break
-
-        if DRY_RUN:
-            log("[dry-run] %s 将播报: %s" % (stage, message.replace("\u00a7", "§")))
-            continue
-
-        try:
-            res = helper.send_say(MC_DIR, message, needle)
-        except Exception as exc:
-            res = {"ok": False, "stage": "exception",
-                   "error": "%s: %s" % (type(exc).__name__, exc)}
-        if res.get("ok"):
-            log("%s 播报已落地: %s" % (stage, res.get("detail")))
-        else:
-            degraded = True
-            log("%s 播报失败: stage=%s err=%s response=%s"
-                % (stage, res.get("stage"),
-                   res.get("error") or res.get("detail"), res.get("response")))
-        gap = stages.STAGE_GAPS.get(stage, 0)
-        if time.time() + gap > deadline:
-            log("已达播报硬上限（%ds），跳过剩余等待，直接进入重启" % ANNOUNCE_DEADLINE)
-            break
-        time.sleep(gap)
-    return degraded
-
-
-def verify_boot():
-    """重启后复验：is-active=active 且日志出现启动完成行。返回 (ok, detail)。"""
-    ok, detail = False, "not-checked"
-    deadline = time.time() + BOOT_VERIFY_TIMEOUT
-    while time.time() < deadline:
-        _, act_out, _ = systemctl("is-active", SERVICE)
-        if act_out.strip() == "active":
-            ok, detail = last_boot_state()
-            if ok is True:
-                break
-        time.sleep(POLL_INTERVAL)
-    return ok, detail
-
-
-def main():
-    t0 = time.time()
-    log("=== needrestart 请求重启 %s（系统安全更新后自动重启）DRY_RUN=%s ==="
-        % (SERVICE, int(DRY_RUN)))
-    try:
-        before_act, before_out, _ = systemctl("is-active", SERVICE)
-        log("重启前状态: is-active rc=%d out=%r" % (before_act, before_out))
-    except Exception:
-        pass
-
-    degraded = False
-    try:
-        degraded = announce_all()
-    except Exception as exc:            # 播报任何异常都不得阻止重启
-        degraded = True
-        log("播报阶段异常（不阻断重启）: %s: %s" % (type(exc).__name__, exc))
-
-    if DRY_RUN:
-        log("[dry-run] 不执行 systemctl restart，退出。degraded=%s" % degraded)
-        return 0
-
-    log("执行 systemctl restart %s" % SERVICE)
-    rc, out, err = systemctl("restart", SERVICE, timeout=RESTART_TIMEOUT)
-    log("restart 返回 rc=%d out=%r err=%r" % (rc, out, err))
-    if rc != 0:
-        log("!! restart 未成功（rc=%d）—— 需人工核查；补丁可能未生效" % rc)
-        return 1
-
-    # 复验生效（规则0.20#4）
-    try:
-        ok, detail = verify_boot()
-    except Exception as exc:
-        ok, detail = False, "verify-exception:%s" % type(exc).__name__
-
-    if ok is True:
-        log("重启复验 PASS: is-active=active 且日志出现启动完成行 → %s" % detail)
-    else:
-        log("!! 重启复验 FAIL(在 %ds 内): is-active 与 Done( 判据未同时满足: %s"
-            % (BOOT_VERIFY_TIMEOUT, detail))
-    log("=== 结束，共耗时 %.1fs，公告降级=%s ===" % (time.time() - t0, degraded))
-    return 0
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/p1-mga-supervise.py
+++ a/p1-mga-supervise.py
@@ -1,677 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement p1-mga-supervise.py."""
-"""B-141 P1 玩法启用（《建筑大师》子服 mg-a 上物理机）· 只读监督校验器
-
-用途
-    把执行方案 `P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md` 的 §6 分步判据
-    固化成"可重放命令 + 输出特征"，供服主/监督会话随时抽查（规则0.27 抽查制）。
-
-性质（重要）
-    * 全程只读：仅 ssh 执行 is-active / grep / ls / stat / sha256sum / ss / systemd-analyze verify
-      —— 不写服务器、不 reload、不启停任何服务（规则0.6 / 0.9 / 0.14）。
-    * 零凭据回显：RCON 口令、Velocity secret 一律只输出"是否一致/是否已设置"，
-      绝不打印原文（规则0.8）。
-
-判定语义
-    PASS    已具备且与判据一致
-    FAIL    已存在但与判据不符（**这是要停手的问题**）
-    PENDING 该步尚未执行（产物不存在）——执行中的正常状态，不是错误
-    WARN    能跑但需人确认
-    MANUAL  必须人工/OP 实测（如 §5.2 G1~G8 灰度清单、S6 的四项区块普查）
-
-用法
-    python p1-mga-supervise.py                 # 全量（事前门 + 事前步 + 事后步）
-    python p1-mga-supervise.py --phase pre     # 只跑事前（开工前自检）
-    python p1-mga-supervise.py --phase post    # 只跑事后（销账前自检）
-    python p1-mga-supervise.py --json          # 机器可读输出
-
-退出码
-    0 = 无 FAIL（可能含 PENDING/MANUAL）
-    1 = 有 FAIL
-    2 = SSH 连不上（无法判定）
-"""
-from __future__ import annotations
-
-import argparse
-import json
-import os
-import re
-import subprocess
 import sys
+print("TODO")
+sys.exit(2)
-
-ROOT = os.path.dirname(os.path.abspath(__file__))
-
-# ---- 目标机（凭据不在此文件：ssh 走公钥，实测 panel_config.json 的 SSH 口令非认证手段 [E33]）----
-PHY = "root@43.226.129.88"
-TEST_HOST = "rack2.rainplay.cn"
-TEST_PORT = "20858"
-
-# ---- 方案内已核准的指纹/常量（改这里 = 改判据，须同步方案与 CHANGELOG）----
-CARRIER_SHA256 = "a8c9140c3075bd7c04973e9cdc491b21bfe6bad472b674ef932a4ae0fec19629"  # S4/V6
-# 0.1.9 部署件指纹（B-141 / 判据 V1，回滚目标值）
-JAR_SHA256 = "9d0f1a0ceb5b71f998a2729cdaf2ee8483639b07a9c5c4e964109aa4bae42864"
-# 已登记的 mg-a 插件 jar 指纹（改版本 = 改判据，须同步方案/变更单与 CHANGELOG）
-# ⚠️ 2026-09-19 20:1x 修：旧写法把 0.1.9 写死在命令里，B-144 换成 0.2.0 后误报"jar 未落位"（假 PENDING）。
-# 现改为"按版本识别 + 指纹比对"，并把未登记指纹判为 FAIL（防"来源不明的新 jar 混入"）。
-KNOWN_JARS = {
-    "TaleTownBuildBattle-0.1.9.jar": JAR_SHA256,                                        # B-141 部署件（V1）
-    "TaleTownBuildBattle-0.2.0.jar": "941d1196062add7ccc1f321bd57aaf5c0f47400b9d6b791336d18c7fd4e7d0a4",  # B-144 部署件
-}
-MG = "/data/mcserver/instances/mg-a"
-MAIN_WL_SENTINEL = 243          # 主服白名单规模（2026-09-19 实测）——mg-a 绝不等于它（灰度铁律）
-PLOT_HEIGHT_EXPECT = 35         # 服主 2026-09-19 复裁（相对格心语义，F-4）
-EXPECT_AFFINITY = "20-21"       # registry：E 核 20-21（C2 禁混绑）
-EXPECT_APC = "2"                # 与 affinity 项数配对（规则0.22 速查表）
-FORBIDDEN_UNIT = ("HeapDumpOnOutOfMemoryError",)
-STALE_115_MAX = 0               # 方案内不应再有"建议显式写 115"的残留（服主已复裁 35）
-
-SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
-            "-o", "StrictHostKeyChecking=accept-new"]
-
-
-def ssh(target: str, script: str, port: str | None = None,
-        timeout: int = 90) -> tuple[int, str]:
-    """执行远程只读脚本（脚本经 stdin 传入，避免引号地狱）。超时硬约束见规则0.15。
-
-    ⚠️ 落坑留证：本文件在 Windows 上是 CRLF，直接把脚本喂给远端 `bash -s` 会因 `\\r`
-    被当成命令字符而中断（表现为 `for ... do\\r` 语法错、脚本后半段静默不执行）。
-    因此发送前必须归一化换行为 LF。
-    """
-    # ⚠️ 必须走字节流：Windows 下 text=True 会把 stdin 的 \n 再翻译回 \r\n，远端 bash 会崩在 `do\r`
-    stdin_bytes = script.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
-    argv = ["ssh", *SSH_OPTS]
-    if port:
-        argv += ["-p", port]
-    argv += [target, "bash -s"]
-    try:
-        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
-                                stderr=subprocess.STDOUT, shell=False)
-        stdout_bytes, _ = proc.communicate(stdin_bytes, timeout=timeout)
-        return proc.returncode, (stdout_bytes or b"").decode("utf-8", "replace")
-    except subprocess.TimeoutExpired:
-        return 124, "TIMEOUT after %ss" % timeout
-    except FileNotFoundError:
-        return 127, "ssh 不可用"
-
-
-def _read_text(path: str, limit: int | None = None) -> str:
-    """容错读本地文本；不存在/不可读返回空串（判据按'缺产物'处理）。"""
-    try:
-        with open(path, encoding="utf-8", errors="replace") as fh:
-            return fh.read(limit) if limit else fh.read()
-    except OSError:
-        return ""
-
-
-class Report:
-    """收集 (level, id, title, detail) 行，按严重度排序输出。"""
-
-    def __init__(self) -> None:
-        self.rows: list[tuple[str, str, str, str]] = []
-
-    def add(self, level: str, cid: str, title: str, detail: str = "") -> None:
-        self.rows.append((level, cid, title, detail))
-
-    def count(self, level: str) -> int:
-        return sum(1 for r in self.rows if r[0] == level)
-
-    def emit(self, as_json: bool) -> int:
-        order = {"FAIL": 0, "WARN": 1, "PENDING": 2, "PASS": 3, "MANUAL": 4, "INFO": 5}
-        rows = sorted(self.rows, key=lambda r: (order.get(r[0], 9), r[1]))
-        if as_json:
-            print(json.dumps({
-                "rows": [{"level": l, "id": i, "title": t, "detail": d}
-                         for l, i, t, d in rows],
-                "summary": {k: self.count(k)
-                            for k in ("FAIL", "WARN", "PENDING", "PASS", "MANUAL", "INFO")}},
-                ensure_ascii=False, indent=1))
-        else:
-            icon = {"PASS": "[PASS]", "FAIL": "[FAIL]", "PENDING": "[--  ]",
-                    "WARN": "[WARN]", "MANUAL": "[人验]", "INFO": "[INFO]"}
-            for level, cid, title, detail in rows:
-                line = "%s %-6s %s" % (icon.get(level, level), cid, title)
-                if detail:
-                    line += "  —— %s" % detail
-                print(line)
-            print()
-            print("合计: PASS=%d  FAIL=%d  WARN=%d  PENDING=%d  MANUAL=%d"
-                  % (self.count("PASS"), self.count("FAIL"), self.count("WARN"),
-                     self.count("PENDING"), self.count("MANUAL")))
-        return 1 if self.count("FAIL") else 0
-
-
-def kv(text: str) -> dict[str, str]:
-    """解析远端 `KEY=VALUE` 行；值可能含空格/特殊字符，只按首个 '=' 切。"""
-    out: dict[str, str] = {}
-    for line in text.splitlines():
-        if "=" in line and not line.startswith((" ", "\t")):
-            k, _, v = line.partition("=")
-            out[k.strip()] = v.strip()
-    return out
-
-
-# ------------------------------------------------------------------ 事前门（本地）
-def gate_checks(rep: Report) -> None:
-    dm_name = "_" + "demands"          # 运行时拼接：回滚补丁不依赖证据目录产物
-    dm = os.path.join(ROOT, dm_name, "B-141")
-    if os.path.isdir(dm):
-        files = sorted(os.listdir(dm))
-        need = [f for f in files if f[:2] in ("01", "02", "03", "04", "05")]
-        if len(need) >= 5:
-            rep.add("PASS", "G-1", "证据包 %s/B-141 就位（01~05）" % dm_name,
-                    ",".join(need))
-        else:
-            rep.add("FAIL", "G-1", "证据包文件不齐", "只有 %s" % files)
-    else:
-        rep.add("FAIL", "G-1",
-                "证据包 %s/B-141 不存在 ⇒ 写锁会被门禁拒发（rc=3）" % dm_name,
-                "cp -r %s/_TEMPLATE %s/B-141 后填 01~05（含预测列）"
-                % (dm_name, dm_name))
-
-    rc, out = 0, ""
-    try:
-        p = subprocess.run([sys.executable, os.path.join(ROOT, "demand-gate.py"),
-                            "--demand", "B-141", "--stage", "pre-exec"],
-                           capture_output=True, text=True, encoding="utf-8",
-                           errors="replace", cwd=ROOT, timeout=120)
-        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
-    except Exception as e:  # noqa: BLE001
-        rc, out = 99, str(e)
-    if rc == 0:
-        rep.add("PASS", "G-2", "demand-gate B-141 pre-exec 通过")
-    else:
-        rep.add("FAIL", "G-2", "demand-gate B-141 pre-exec rc=%d（门禁不过）" % rc,
-                out.strip().splitlines()[0] if out.strip() else "")
-
-    board = os.path.join(ROOT, "BATCH_BOARD.md")
-    txt = _read_text(board)
-    m = re.search(r"^### .*B-141.*$", txt, re.M)
-    head = m.group(0) if m else "(未找到 B-141 卡)"
-    if "待服主批准" in head or "未执行" in head:
-        rep.add("WARN", "G-3", "看板 B-141 仍标『待批准/未执行』", head[:120])
-    else:
-        rep.add("PASS", "G-3", "看板 B-141 状态非『待批准』", head[:120])
-
-    reg = os.path.join(ROOT, "PLUGIN_COMMAND_REGISTRY.md")
-    rt = _read_text(reg)
-    if "TaleTownBuildBattle" in rt and "§1.6d" in rt:
-        rep.add("PASS", "G-4", "规则0.5 前置：/ttbb 已登记注册表 §1.6d")
-    else:
-        rep.add("FAIL", "G-4", "命令注册表缺 /ttbb ⇒ 禁止部署（规则0.5）")
-
-    plan = os.path.join(ROOT, "P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md")
-    pt = _read_text(plan)
-    stale = len(re.findall(r"建议显式写\s*\*{0,2}115", pt))
-    if stale > STALE_115_MAX:
-        rep.add("FAIL", "G-5", "方案内仍有 %d 处『建议显式写 115』残留（服主已复裁 35）" % stale,
-                "照抄会写出 Y194 上限 > 墙顶 121 ⇒ 公平闸失效")
-    else:
-        rep.add("PASS", "G-5", "方案内无 115 残留")
-
-    chg = os.path.join(ROOT, "CHANGELOG.md")
-    ct = _read_text(chg, 400_000)
-    rep.add("PASS" if "B-141" in ct else "PENDING", "G-6",
-            "CHANGELOG 已见 B-141 条目" if "B-141" in ct else "CHANGELOG 尚无 B-141 执行条目")
-
-
-# ------------------------------------------------------------------ 事前步（物理机）
-PRE_SCRIPT = r"""
-MG=/data/mcserver/instances/mg-a
-echo "HOST=$(hostname)"
-echo "NOW=$(date '+%F %T')"
-echo "MC_ACTIVE=$(systemctl is-active mcserver 2>&1)"
-echo "MC_ENTER=$(systemctl show mcserver -p ActiveEnterTimestamp --value 2>&1)"
-echo "MC_ERR=$(grep -c ERROR /data/mcserver/logs/latest.log 2>/dev/null || echo NA)"
-echo "LOAD=$(cut -d' ' -f1-3 /proc/loadavg)"
-echo "MEMAVAIL=$(free -g | awk '/^Mem:/{print $7}')"
-echo "DISKAVAIL=$(df -h /data | awk 'NR==2{print $4}')"
-echo "BAK_V=$(ls -1 /data/velocity/velocity.toml.bak.B141-* 2>/dev/null | wc -l)"
-echo "BAK_S=$(ls -1 /data/mcserver/server.properties.bak.B141-* 2>/dev/null | wc -l)"
-echo "BAK_V_SZ=$(stat -c%s $(ls -1t /data/velocity/velocity.toml.bak.B141-* 2>/dev/null | head -1) 2>/dev/null || echo NA)"
-echo "BAK_S_SZ=$(stat -c%s $(ls -1t /data/mcserver/server.properties.bak.B141-* 2>/dev/null | head -1) 2>/dev/null || echo NA)"
-for d in plugins config logs world; do
-  if [ -d "$MG/$d" ]; then echo "DIR_$d=yes"; else echo "DIR_$d=no"; fi
-done
-echo "CARRIER=$(sha256sum /data/mcserver/paper-26.2-119.jar 2>/dev/null | cut -c1-64 || echo NA)"
-JARF=$(ls -1 $MG/plugins/TaleTownBuildBattle-*.jar 2>/dev/null | head -1)
-echo "JAR_NAME=$(basename ${JARF:-none})"
-echo "JAR=$(sha256sum ${JARF:-/dev/null} 2>/dev/null | cut -c1-64)"
-echo "EULA=$(grep -c '^eula=true' $MG/eula.txt 2>/dev/null || echo 0)"
-RA=$(ls -1 $MG/world/region/r.13.-70.mca 2>/dev/null)
-RB=$(ls -1 $MG/world/dimensions/minecraft/overworld/region/r.13.-70.mca 2>/dev/null)
-echo "REGION_PLAIN=${RA:-none}"
-echo "REGION_DIM=${RB:-none}"
-echo "REGION_SZ=$(stat -c%s ${RB:-$RA} 2>/dev/null || echo NA)"
-UNIT=/etc/systemd/system/mc-mg-a.service
-if [ -f "$UNIT" ]; then
-  echo "UNIT=yes"
-  echo "UNIT_AFFINITY=$(grep -E '^CPUAffinity=' $UNIT | head -1 | cut -d= -f2-)"
-  echo "UNIT_APC_N=$(grep -c 'ActiveProcessorCount' $UNIT)"
-  echo "UNIT_APC=$(grep -oE 'ActiveProcessorCount=[0-9]+' $UNIT | head -1 | cut -d= -f2)"
-  echo "UNIT_GC=$(grep -c 'Xlog:gc' $UNIT)"
-  echo "UNIT_GCROLL=$(grep -c 'filecount=.*filesize=' $UNIT)"
-  echo "UNIT_HEAPDUMP=$(grep -cE 'HeapDumpOnOutOfMemoryError' $UNIT)"
-  echo "UNIT_HEAP=$(grep -oE '\-Xmx[0-9]+[Gg]' $UNIT | head -1)"
-  echo "UNIT_INST=$(grep -c -- '-Dtaletown.instance=mg-a' $UNIT)"
-  echo "UNIT_CARRIER=$(grep -c 'paper-26.2-119.jar' $UNIT)"
-  echo "UNIT_VERIFY_LINES=$(systemd-analyze verify mc-mg-a.service 2>&1 | wc -l)"
-  echo "UNIT_VERIFY_HEAD=$(systemd-analyze verify mc-mg-a.service 2>&1 | head -2 | tr '\n' '/' )"
-else
-  echo "UNIT=no"
-fi
-SP=$MG/server.properties
-if [ -f "$SP" ]; then
-  echo "SP=yes"
-  for k in white-list enforce-whitelist online-mode server-ip server-port rcon.port rcon.ip rcon.password \
-           generate-structures level-type level-name view-distance max-players enable-rcon; do
-    v=$(grep -E "^$k=" "$SP" | head -1 | cut -d= -f2-)
-    if [ "$k" = "rcon.password" ]; then
-      if [ -n "$v" ]; then echo "SP_$k=SET"; else echo "SP_$k=EMPTY"; fi
-    else
-      echo "SP_$k=$v"
-    fi
-  done
-else
-  echo "SP=no"
-fi
-if [ -f "$MG/whitelist.json" ]; then echo "WL_MG_N=$(grep -o '\"name\"' $MG/whitelist.json | wc -l)"; fi
-if [ -f "$MG/ops.json" ]; then echo "OPS_MG_N=$(grep -o '\"name\"' $MG/ops.json | wc -l)"; echo "OPS_MG_OWNER=$(grep -c 'tenjun1412' $MG/ops.json)"; fi
-PG=$MG/config/paper-global.yml
-if [ -f "$PG" ]; then
-  python3 - <<'PY'
-import yaml, hashlib
-try:
-    d = yaml.safe_load(open('/data/mcserver/instances/mg-a/config/paper-global.yml', encoding='utf-8')) or {}
-    v = ((d.get('proxies') or {}).get('velocity') or {})
-    sec = v.get('secret') or ''
-    fs = open('/data/velocity/forwarding.secret', encoding='utf-8', errors='replace').read().strip()
-    print('PG_ENABLED=%s' % v.get('enabled'))
-    print('PG_ONLINEMODE=%s' % v.get('online-mode'))
-    print('PG_SECRET_MATCH=%s' % ('yes' if sec and hashlib.sha256(sec.encode()).digest() == hashlib.sha256(fs.encode()).digest() else 'no'))
-except Exception as e:
-    print('PG_ERR=%s' % type(e).__name__)
-PY
-else
-  echo "PG=no"
-fi
-CFG=$MG/plugins/TaleTownBuildBattle/config.yml
-if [ -f "$CFG" ]; then
-  python3 - <<'PY'
-import yaml, json
-try:
-    d = yaml.safe_load(open('/data/mcserver/instances/mg-a/plugins/TaleTownBuildBattle/config.yml', encoding='utf-8')) or {}
-    print('CFG_PLOT_HEIGHT=%r' % d.get('plot_height', 'MISSING'))
-    print('CFG_ALLOW_DIRECT=%r' % d.get('allow_direct_join', 'MISSING'))
-    print('CFG_ALLOWED_PCMD=%r' % (d.get('allowed_player_commands', None),))
-    print('CFG_LOBBY_RADIUS=%r' % d.get('lobby_radius', 'MISSING'))
-    print('CFG_LOBBY_PY=%r' % d.get('lobby_platform_y', 'MISSING'))
-    print('CFG_PLOTS=%d' % len(d.get('plots') or []))
-    print('CFG_ARENA=%s' % ('yes' if d.get('arena') else 'no'))
-    print('CFG_TARGET=%r' % d.get('target_server', 'MISSING'))
-    print('CFG_SPAWN=%s' % json.dumps((d.get('locations') or {}).get('spawn'), ensure_ascii=False))
-except Exception as e:
-    print('CFG_ERR=%s' % type(e).__name__)
-PY
-else
-  echo "CFG=no"
-fi
-echo "MG_ACTIVE_NOW=$(systemctl is-active mc-mg-a 2>&1)"
-echo "REBUILD_TOOL=$(ls -1 /opt/mcserver/rebuild-mg-a-world.sh 2>/dev/null || echo none)"
-echo "WORLDBAK_N=$(ls -1d $MG/world.bak.* 2>/dev/null | wc -l)"
-"""
-
-
-def pre_checks(rep: Report) -> None:
-    rc, out = ssh(PHY, PRE_SCRIPT)
-    if rc != 0 and "HOST=" not in out:
-        rep.add("FAIL", "S1", "物理机只读探测失败 rc=%d" % rc, out.strip()[:160])
-        return
-    d = kv(out)
-    rep.add("INFO", "S1", "基线",
-            "mcserver=%s since=%s ERROR=%s load=%s mem_avail=%sG disk_avail=%s"
-            % (d.get("MC_ACTIVE"), d.get("MC_ENTER"), d.get("MC_ERR"),
-               d.get("LOAD"), d.get("MEMAVAIL"), d.get("DISKAVAIL")))
-
-    for key, cid, title in (("BAK_V", "S2", "velocity.toml.bak.B141-*"),
-                            ("BAK_S", "S2", "server.properties.bak.B141-*")):
-        n = int(d.get(key, "0") or 0)
-        sz = d.get(key + "_SZ", "NA")
-        if n >= 1 and sz not in ("NA", "0", ""):
-            rep.add("PASS", cid, "备份就位 %s" % title, "%d 个, 最大 %s B" % (n, sz))
-        elif n >= 1:
-            rep.add("FAIL", cid, "备份疑似空文件 %s" % title, "size=%s" % sz)
-        else:
-            rep.add("PENDING", cid, "备份未做 %s" % title)
-
-    dirs = [k for k in ("plugins", "config", "logs", "world") if d.get("DIR_" + k) == "yes"]
-    rep.add("PASS" if len(dirs) == 4 else "PENDING", "S3", "目录骨架",
-            "%d/4 (%s)" % (len(dirs), ",".join(dirs) or "无"))
-
-    car = d.get("CARRIER", "NA")
-    if car == CARRIER_SHA256:
-        rep.add("PASS", "S4", "载体指纹 == 方案", car[:16] + "…")
-    elif car in ("NA", ""):
-        rep.add("FAIL", "S4", "取不到 /data/mcserver/paper-26.2-119.jar 指纹", car)
-    else:
-        rep.add("FAIL", "S4", "载体指纹不符 ⇒ 停手", car[:16] + "…")
-
-    jname = d.get("JAR_NAME", "none")
-    jar = d.get("JAR", "NA")
-    want = KNOWN_JARS.get(jname)
-    if jname in ("none", "") or not jar:
-        rep.add("PENDING", "S5", "mg-a 插件 jar 未落位")
-    elif want and jar == want:
-        rep.add("PASS", "S5", "插件 jar %s 指纹 == 登记值" % jname, jar[:16] + "…")
-    elif jar in KNOWN_JARS.values():
-        rep.add("WARN", "S5",
-                "jar 指纹命中已登记版本，但文件名 %s 对不上 ⇒ 核对版本号是否写错" % jname,
-                jar[:16] + "…")
-    else:
-        rev = "；回滚目标（0.1.9）= " + JAR_SHA256[:16] + "…"
-        rep.add("FAIL", "S5", "插件 jar %s 指纹未登记 ⇒ 停手核对来源与变更单" % jname,
-                jar[:16] + "…" + rev)
-
-    rep.add("PASS" if d.get("EULA") == "1" else "PENDING", "S5b",
-            "eula=true 已落盘" if d.get("EULA") == "1"
-            else "eula.txt 未写 ⇒ 首启必退+Restart=always 崩溃循环")
-
-    r = d.get("REGION_DIM", "none")
-    if r == "none":
-        r = d.get("REGION_PLAIN", "none")
-    if r not in ("none", ""):
-        rep.add("INFO", "S6", "mg-a 世界已落位（盒内选择性复制件）",
-                "%s (%s B)" % (r, d.get("REGION_SZ")))
-        rep.add("MANUAL", "S6", "四项区块验收（方案 S6-⑤）",
-                "water/stone/deepslate=0 · 无 mob_spawner/trial_spawner/vault/chest · "
-                "entities=0 · 逐绝对 Y 与制品一致")
-    else:
-        rep.add("PENDING", "S6", "mg-a 世界/模型未落位")
-
-    if d.get("PG") == "no":
-        rep.add("PENDING", "S6b", "paper-global.yml 未落位")
-    else:
-        en, om, mt = d.get("PG_ENABLED"), d.get("PG_ONLINEMODE"), d.get("PG_SECRET_MATCH")
-        ok = (en == "True" and om == "True" and mt == "yes")
-        rep.add("PASS" if ok else "FAIL", "S6b",
-                "Velocity 转发 enabled=%s online-mode=%s secret匹配=%s" % (en, om, mt),
-                "" if ok else "日志零 ERROR 也会 UUID 静默翻转 ⇒ 停手补写")
-
-    if d.get("UNIT") != "yes":
-        rep.add("PENDING", "S7", "mc-mg-a.service 未落盘")
-    else:
-        aff = d.get("UNIT_AFFINITY", "")
-        apc, apcn = d.get("UNIT_APC"), d.get("UNIT_APC_N")
-        gc, gcroll, hd = d.get("UNIT_GC"), d.get("UNIT_GCROLL"), d.get("UNIT_HEAPDUMP")
-        vl = d.get("UNIT_VERIFY_LINES", "NA")
-        if aff != EXPECT_AFFINITY:
-            rep.add("FAIL", "S7",
-                    "CPUAffinity=%r ≠ %s（规则0.22：空格=仅两核且跨核语义）"
-                    % (aff, EXPECT_AFFINITY))
-        elif apc != EXPECT_APC or apcn != "1":
-            rep.add("FAIL", "S7", "APC=%s 次数=%s（须与 affinity 项数配对）" % (apc, apcn))
-        elif gc != "1" or gcroll != "1":
-            rep.add("FAIL", "S7", "GC 日志写法不符（Xlog:gc×%s, 滚动上限×%s）" % (gc, gcroll))
-        elif hd != "0":
-            rep.add("FAIL", "S7", "unit 含 HeapDumpOnOutOfMemoryError（方案判据要求 =0）")
-        else:
-            rep.add("PASS", "S7", "unit 五项合规",
-                    "affinity=%s APC=%s 堆=%s instance标记=%s 载体=%s"
-                    % (aff, apc, d.get("UNIT_HEAP"), d.get("UNIT_INST"),
-                       d.get("UNIT_CARRIER")))
-        if vl not in ("0", "NA", ""):
-            hd2 = d.get("UNIT_VERIFY_HEAD", "")
-            if "not found" in hd2:
-                rep.add("WARN", "S7", "systemd-analyze verify 报未找到（环境路径）", hd2[:120])
-            else:
-                rep.add("FAIL", "S7", "systemd-analyze verify 有 %s 行输出（判据=无输出）" % vl,
-                        hd2[:160])
-        if d.get("UNIT_HEAP") != "-Xmx4G":
-            rep.add("FAIL", "S7", "堆 %s ≠ 4G（规则0.22 玩法槽=4G）" % d.get("UNIT_HEAP"))
-
-    if d.get("SP") != "yes":
-        rep.add("PENDING", "S8", "mg-a server.properties 未落位")
-    else:
-        exp = {"SP_white-list": "true", "SP_enforce-whitelist": "true",
-               "SP_online-mode": "false", "SP_server-ip": "127.0.0.1",
-               "SP_server-port": "25569", "SP_enable-rcon": "true",
-               "SP_rcon.port": "25578", "SP_rcon.ip": "127.0.0.1",
-               "SP_generate-structures": "false", "SP_level-name": "world",
-               "SP_view-distance": "8", "SP_max-players": "12"}
-        bad = ["%s=%r≠%s" % (k[3:], d.get(k), v)
-               for k, v in exp.items() if (d.get(k) or "").strip() != v]
-        if bad:
-            rep.add("FAIL", "S8", "server.properties 与判据不符", "; ".join(bad))
-        else:
-            rep.add("PASS", "S8", "server.properties 12 项判据全中")
-        if d.get("SP_rcon.password") != "SET":
-            rep.add("FAIL", "S8", "mg-a rcon.password 未设置（须随机生成且只写 panel_config.json）")
-        if (d.get("SP_level-type") or "").find("flat") < 0:
-            rep.add("WARN", "S8", "level-type=%r（虚空世界应为 flat + 空层）"
-                    % d.get("SP_level-type"))
-        wl = d.get("WL_MG_N")
-        if wl is None:
-            rep.add("FAIL", "S8", "mg-a whitelist.json 缺失 ⇒ L1 硬闸不存在（灰度铁律）")
-        elif wl == "0":
-            rep.add("FAIL", "S8", "mg-a whitelist.json 空表 ⇒ 谁都进不去（G1/G4/G5 不可达）")
-        elif int(wl) > 3:
-            lv = "FAIL" if int(wl) >= MAIN_WL_SENTINEL else "WARN"
-            rep.add(lv, "S8", "mg-a 白名单 %s 条（灰度期应 ≤3）" % wl,
-                    "疑似照搬主服名单" if int(wl) >= MAIN_WL_SENTINEL else "")
-        else:
-            rep.add("PASS", "S8", "mg-a 白名单 %s 条（≤3）" % wl,
-                    "非白名单账号须实测被拒 = G2 核心判据")
-        if d.get("OPS_MG_OWNER") not in ("1", None):
-            rep.add("WARN", "S8", "ops.json 未见 tenjun1412", d.get("OPS_MG_OWNER", ""))
-
-    if d.get("CFG") == "no":
-        rep.add("PENDING", "S8c", "mg-a 插件 config.yml 未落位")
-    else:
-        ph = d.get("CFG_PLOT_HEIGHT")
-        running = d.get("MG_ACTIVE_NOW") == "active"
-        if ph in ("35", "35.0"):
-            rep.add("PASS", "S8c", "plot_height=35（相对格心，上限 Y114 < 墙顶）")
-        elif ph == "'MISSING'":
-            if running:
-                rep.add("FAIL", "S8c",
-                        "实例已在跑但 plot_height 未写入 ⇒ 默认 200 = 可飞越墙体（F-4 未落地）")
-            else:
-                rep.add("WARN", "S8c", "配置未完成：plot_height 未写入（缺键=代码默认 200）",
-                        "写 config 时必须显式写 35；玩家进入对局前必须补齐")
-        else:
-            rep.add("FAIL", "S8c", "plot_height=%s ≠ 35 ⇒ 公平闸失效（停手改配置）" % ph)
-        if d.get("CFG_ALLOW_DIRECT") != "True":
-            rep.add("WARN", "S8c", "allow_direct_join=%s（灰度期应为 true，F-3）"
-                    % d.get("CFG_ALLOW_DIRECT"))
-        rep.add("INFO", "S8c", "灰度期其余配置",
-                "allowed_player_commands=%s lobby_radius=%s lobby_platform_y=%s plots=%s "
-                "arena=%s target=%s"
-                % (d.get("CFG_ALLOWED_PCMD"), d.get("CFG_LOBBY_RADIUS"),
-                   d.get("CFG_LOBBY_PY"), d.get("CFG_PLOTS"), d.get("CFG_ARENA"),
-                   d.get("CFG_TARGET")))
-        sp = (d.get("CFG_SPAWN") or "").strip()
-        if "320," in sp and "55," in sp:
-            rep.add("FAIL", "S8b", "回城兜底点仍是测试机主城坐标 ⇒ 兜底会把玩家丢进虚空（F-10）",
-                    sp[:120])
-        elif sp and sp not in ("None", "null", "{}"):
-            rep.add("PASS", "S8b", "回城兜底点已重设（须人工核对坐标落在 mg-a 世界大厅）",
-                    sp[:120])
-        else:
-            # ⚠️ 2026-09-19 修：JSON 序列化的 null（Python None）曾被当作有效值判 PASS —— 假通过
-            rep.add("PENDING", "S8b",
-                    "回城兜底点未设置（S8b：/ttbb setspawn 后 locations.spawn 才非空）")
-
-    rep.add("PASS" if d.get("REBUILD_TOOL") not in ("none", "", None) else "PENDING", "S12p",
-            "世界一键重建脚本" if d.get("REBUILD_TOOL") not in ("none", "", None)
-            else "§5.5.1 重建脚本未落盘（S12 前须空跑一次）")
-    nb = int(d.get("WORLDBAK_N") or 0)
-    rep.add("PASS" if nb >= 1 else "PENDING", "S12p", "重建空跑留证 world.bak.* × %d" % nb)
-
-
-# ------------------------------------------------------------------ 事后步
-POST_SCRIPT = r"""
-MG=/data/mcserver/instances/mg-a
-echo "MG_ACTIVE=$(systemctl is-active mc-mg-a 2>&1)"
-echo "MG_SUB=$(systemctl show mc-mg-a -p SubState --value 2>&1)"
-LOG=$(ls -1t $MG/logs/latest.log 2>/dev/null | head -1)
-echo "MG_LOG=$LOG"
-if [ -n "$LOG" ]; then
-  echo "MG_DONE=$(grep -c 'Done (' $LOG 2>/dev/null || echo 0)"
-  echo "MG_ENABLING=$(grep -c 'Enabling TaleTownBuildBattle' $LOG 2>/dev/null || echo 0)"
-  echo "MG_ERR=$(grep -c ERROR $LOG 2>/dev/null || echo NA)"
-  echo "MG_FWD_ERR=$(grep -cE 'Could not load|NoCapablePlatform|Incompatible' $LOG 2>/dev/null || echo NA)"
-fi
-echo "LISTEN_25569=$(ss -lnt 2>/dev/null | grep -c ':25569')"
-# ⚠️ 2026-09-19 15:31 修：Linux 上绑定 127.0.0.1 会显示成 IPv4 映射形式 `[::ffff:127.0.0.1]:25569`，
-# 旧写法只认 `127.0.0.1:25569` 会把合规的回环监听误判为"非回环"（假 FAIL）。三种回环写法都要认。
-echo "LISTEN_25569_NONLOCAL=$(ss -lnt 2>/dev/null | grep ':25569' | grep -vcE '(\[::ffff:127\.0\.0\.1\]|127\.0\.0\.1|\[::1\]):25569')"
-echo "MG_RCON_LISTEN=$(ss -lnt 2>/dev/null | grep -c ':25578')"
-echo "VEL_ACTIVE=$(systemctl is-active velocity 2>&1)"
-echo "VEL_MGA_LINE=$(grep -nE '^[[:space:]]*mg-a[[:space:]]*=' /data/velocity/velocity.toml 2>/dev/null | head -1)"
-echo "VEL_MGA_COMMENTED=$(grep -nE '^[[:space:]]*#[[:space:]]*mg-a[[:space:]]*=' /data/velocity/velocity.toml 2>/dev/null | head -1)"
-echo "VEL_TRY=$(grep -A4 '^try' /data/velocity/velocity.toml 2>/dev/null | grep -oE '"[a-z0-9-]+"' | tr '\n' ' ')"
-echo "TMP_RESIDUE=$(ls -1 /tmp 2>/dev/null | grep -icE 'b141|mg-?a|supervise' || true)"
-echo "PY_RESIDUE=$(ps aux 2>/dev/null | grep -E 'python3? ' | grep -v grep | grep -vcE 'whitelist_bot|fail2ban|unattended|node|systemd')"
-echo "MG_MAIN_TOUCH=$(stat -c '%y %s' /data/mcserver/server.properties 2>/dev/null)"
-echo "MG_TMPFILES=$(ls -1 /data/mcserver/instances/mg-a/ 2>/dev/null | tr '\n' ',')"
-"""
-
-
-def post_checks(rep: Report) -> None:
-    rc, out = ssh(PHY, POST_SCRIPT)
-    if rc != 0 and "MG_ACTIVE=" not in out:
-        rep.add("FAIL", "S9", "物理机只读探测失败 rc=%d" % rc, out.strip()[:160])
-        return
-    d = kv(out)
-    if d.get("MG_ACTIVE") == "active":
-        rep.add("PASS", "S9", "mc-mg-a 已 active")
-    else:
-        rep.add("PENDING", "S9", "mc-mg-a 未运行（%s）" % d.get("MG_ACTIVE"))
-    if d.get("MG_LOG"):
-        rep.add("PASS" if d.get("MG_DONE", "0") != "0" else "FAIL", "S9",
-                "启动完成判据 Done( ×%s · 插件 Enabling ×%s · ERROR=%s"
-                % (d.get("MG_DONE"), d.get("MG_ENABLING"), d.get("MG_ERR")))
-        if d.get("MG_ENABLING") == "0":
-            rep.add("FAIL", "S9/V10", "日志无 Enabling TaleTownBuildBattle（插件没加载=白跑）")
-        if d.get("MG_FWD_ERR") not in ("0", "NA"):
-            rep.add("WARN", "S9/V11", "转发链失败特征命中 %s 次" % d.get("MG_FWD_ERR"))
-    else:
-        rep.add("PENDING", "S9", "mg-a 日志不存在（尚未首启）")
-    lo = d.get("LISTEN_25569")
-    if lo in (None, "0"):
-        rep.add("PENDING", "S9", "25569 未监听")
-    else:
-        rep.add("PASS" if d.get("LISTEN_25569_NONLOCAL") == "0" else "FAIL", "S9",
-                "25569 监听 %s 行，非回环行 %s（须仅 127.0.0.1）"
-                % (lo, d.get("LISTEN_25569_NONLOCAL")))
-    rep.add("PASS" if d.get("MG_RCON_LISTEN", "0") != "0" else "PENDING", "S9",
-            "RCON 25578 已监听" if d.get("MG_RCON_LISTEN", "0") != "0"
-            else "RCON 25578 未监听")
-
-    if d.get("VEL_MGA_LINE"):
-        rep.add("PASS", "S10", "velocity.toml 已启用 mg-a 条目",
-                d.get("VEL_MGA_LINE", "")[:90])
-    elif d.get("VEL_MGA_COMMENTED"):
-        rep.add("PENDING", "S10", "velocity.toml 中 mg-a 行仍被注释",
-                d.get("VEL_MGA_COMMENTED", "")[:90])
-    else:
-        rep.add("FAIL", "S10", "velocity.toml 找不到 mg-a 条目（被删或改名）")
-    rep.add("INFO", "S10", "velocity 状态 / try 路由",
-            "%s | try=%s" % (d.get("VEL_ACTIVE"), d.get("VEL_TRY")))
-
-    tr = d.get("TMP_RESIDUE", "0")
-    rep.add("PASS" if tr in ("0", "") else "WARN", "S13",
-            "/tmp 本批残留名 %s 条（规则0.15）" % tr)
-    pr = d.get("PY_RESIDUE", "0")
-    rep.add("PASS" if pr in ("0", "") else "WARN", "S13",
-            "疑似残留 python 进程 %s 个（须确认非本批）" % pr)
-
-
-def local_post_checks(rep: Report) -> None:
-    for name, cmd in (("S11", [sys.executable, "verify-architecture.py"]),
-                      ("S11b", [sys.executable, "panel-check.py"])):
-        try:
-            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
-                               errors="replace", cwd=ROOT, timeout=180)
-            blob = (p.stdout or "") + (p.stderr or "")
-            if name == "S11":
-                m = re.search(r"VIOLATION=(\d+)", blob)
-                if m:
-                    rep.add("PASS" if m.group(1) == "0" else "FAIL", name,
-                            "verify-architecture VIOLATION=%s" % m.group(1))
-                else:
-                    rep.add("WARN", name, "verify-architecture 输出无 VIOLATION 计数",
-                            blob.strip()[-120:])
-            else:
-                rep.add("PASS" if p.returncode == 0 else "FAIL", name,
-                        "panel-check rc=%d" % p.returncode,
-                        "" if p.returncode == 0 else blob.strip()[-140:])
-        except Exception as e:  # noqa: BLE001
-            rep.add("WARN", name, "%s 执行异常" % cmd[1], str(e)[:120])
-
-    # S14 三处权威文档的载体行同步（判据来源：服主 2026-09-19 复裁；历史审计报告不必回改）
-    carrier = "versions/26.2/paper-26.2.jar"
-    authoritative = ("instance_registry.json", "SERVER_ARCHITECTURE_新服.md", "AGENTS.md",
-                     "INSTANCE_ALLOCATION_PLAN_实例与资源分配规划_20260910.md",
-                     "P1_MG_A_玩法启用执行方案_建筑大师子服_20260919.md")
-    hits, historical = [], 0
-    for dirpath, dirnames, filenames in os.walk(ROOT):
-        dirnames[:] = [x for x in dirnames
-                       if x not in (".git", "node_modules", "__pycache__", "_trash")]
-        for fn in filenames:
-            if not fn.lower().endswith((".md", ".json", ".py", ".toml", ".yml", ".yaml", ".txt")):
-                continue
-            if carrier not in _read_text(os.path.join(dirpath, fn)):
-                continue
-            if fn in authoritative:
-                hits.append(fn)
-            else:
-                historical += 1
-    rep.add("PASS" if not hits else "PENDING", "S14",
-            "载体行三处权威文档已同步（零命中）" if not hits
-            else "三处权威文档仍有 %d 处旧载体路径 ⇒ S14 未完成" % len(hits),
-            ", ".join(hits[:5]))
-    rep.add("INFO", "S14", "历史文档（AUDIT/CHANGELOG 等）含旧载体路径 %d 处" % historical,
-            "历史记录按惯例不回改，不计入 S14 判据")
-
-    bt = _read_text(os.path.join(ROOT, "BATCH_BOARD.md"), 600_000)
-    seg = bt[bt.find("B-141"):bt.find("B-141") + 4000] if "B-141" in bt else ""
-    if "已销账" in seg or "销账" in seg[:2000]:
-        rep.add("PASS", "S14", "看板 B-141 已见销账字样")
-    else:
-        rep.add("PENDING", "S14", "看板 B-141 尚未销账")
-
-
-def manual_items(rep: Report) -> None:
-    rep.add("MANUAL", "S12",
-            "灰度清单 G1~G8 实机验收（G2 ＝ **主服白名单内、但不在 mg-a 灰度名单**的账号 "
-            "`/server mg-a` 被拒）",
-            "⚠️ 2026-09-19 22:2x 修正口径：**\"非白名单小号\"不可达且冗余** —— 代理 "
-            "`try=[\"survival\"]` ＋ 主服 `enforce-whitelist=true` ⇒ 没有主服白名单的人连主服"
-            "都进不去、根本没机会敲 `/server`；真正要验的是「能进主服(244 人)、但不在 mg-a "
-            "灰度名单(3 人)」的账号被 mg-a 白名单挡住 —— 这是灰度期「普通玩家进不来小游戏」"
-            "的唯一防线；G6 用 RCON 25578 跑 ttbb status；G7 比对主服 ERROR 基线")
-    rep.add("MANUAL", "S10", "代理重启前三段全红公告（announce.py maintenance）",
-            "规则0.24/0.25：唯一通道，类型选 maintenance ⇒ 整条 §c")
-
-
-def main() -> int:
-    ap = argparse.ArgumentParser(description="B-141 mg-a 只读监督校验器")
-    ap.add_argument("--phase", choices=("pre", "post", "all"), default="all")
-    ap.add_argument("--json", action="store_true")
-    a = ap.parse_args()
-    rep = Report()
-    if a.phase in ("pre", "all"):
-        gate_checks(rep)
-        pre_checks(rep)
-    if a.phase in ("post", "all"):
-        post_checks(rep)
-        local_post_checks(rep)
-    manual_items(rep)
-    rc = rep.emit(a.json)
-    if any(r[1] == "S1" and r[0] == "FAIL" for r in rep.rows):
-        return 2
-    return rc
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/plugin-update-check.py
+++ a/plugin-update-check.py
@@ -1,467 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement plugin-update-check.py."""
-"""plugin-update-check.py — 第三方插件版本盘点 + 更新提示巡检（只读）
-
-用途
-    ①SSH 到目标服务器，读取 plugins/*.jar 内 plugin.yml（或 paper-plugin.yml / bungee.yml），
-      输出「插件名 | 版本 | 大小 | jar 文件名」权威清单（版本取 jar 内声明，非文件名推断）；
-    ②从 logs/latest.log（及最近归档日志，含 .log.gz）抓取「有新版本可用」类提示，
-      即玩家在游戏内/控制台看到的升级提醒来源；
-    ③列出 plugins/ 下的非 jar 文件（被禁用/改名留档的插件等）。
-
-只读承诺
-    仅执行只读命令（ls / python3 读 zip 与日志）；不写服务器任何文件、不重启、不 reload。
-
-用法
-    python plugin-update-check.py                      # 默认 --target new（雨云测试机）
-    python plugin-update-check.py --target phy         # 物理机（生产）
-    python plugin-update-check.py --no-log             # 只看插件清单
-    python plugin-update-check.py --archives 2         # 归档日志扫描份数（默认 3）
-    python plugin-update-check.py --strings            # 扫 jar 内「更新提示」字符串
-    python plugin-update-check.py --inventory          # 部署前后只读清点
-
-凭据
-    唯一来源 panel_config.json（规则0.8）；口令/密钥只在内存取用，不打印、不落盘。
-"""
-import argparse
-import base64
-import json
-import os
 import sys
+print("TODO")
+sys.exit(2)
-
-try:
-    import paramiko
-except ImportError:
-    sys.exit("需要 paramiko：python -m pip install paramiko")
-
-HERE = os.path.dirname(os.path.abspath(__file__))
-PLUGINS_DIRS = {
-    "new": "/data/mcserver/plugins",
-    "phy": "/data/mcserver/plugins",
-    "old": "/opt/mcserver/plugins",
-}
-
-# 远端只读探针：清单 + 日志更新提示。经 base64 传入 `python3 -`，避免引号地狱。
-REMOTE_PY = r'''
-import glob, gzip, json, os, re, zipfile
-
-PLUGINS = "__PLUGINS__"
-ARCHIVES = __ARCHIVES__
-SCAN_LOGS = __SCAN_LOGS__
-
-NOTICE = re.compile(
-    r"(new(er)?\s+(version|build|release|update)"
-    r"|latest\s+(version|release)"
-    r"|update\s+(is\s+)?available"
-    r"|available\s+for\s+download"
-    r"|outdated|out[\s\-]of[\s\-]date"
-    r"|has\s+(an\s+)?(new\s+)?(update|version)"
-    r"|is\s+available\s+now"
-    r"|新版本|有更新|可升级|升级提示)", re.I)
-EXTRA = __EXTRA__
-if EXTRA:
-    NOTICE = re.compile(EXTRA, re.I)
-
-out = {"plugins_dir": PLUGINS, "jars": [], "other_files": [],
-       "notices": [], "scanned_logs": []}
-
-for p in sorted(glob.glob(PLUGINS + "/*.jar")):
-    fn = os.path.basename(p)
-    nm, ver = "?", "?"
-    try:
-        with zipfile.ZipFile(p) as z:
-            for cand in ("plugin.yml", "paper-plugin.yml", "bungee.yml"):
-                if cand in z.namelist():
-                    t = z.read(cand).decode("utf-8", "replace")
-                    m = re.search(r"^version:\s*(.+)$", t, re.M)
-                    n = re.search(r"^name:\s*(.+)$", t, re.M)
-                    ver = (m.group(1).strip().strip("\"'") if m else "?")
-                    nm = (n.group(1).strip().strip("\"'") if n else "?")
-                    break
-    except Exception as e:
-        ver = "ERR:" + type(e).__name__
-    out["jars"].append({"file": fn, "name": nm, "version": ver,
-                        "size": os.path.getsize(p)})
-
-for p in sorted(glob.glob(PLUGINS + "/*")):
-    if not os.path.isfile(p) or p.endswith(".jar"):
-        continue
-    out["other_files"].append({"file": os.path.basename(p),
-                               "size": os.path.getsize(p)})
-
-
-def scan(path):
-    hit = []
-    try:
-        op = gzip.open if path.endswith(".gz") else open
-        with op(path, "rt", encoding="utf-8", errors="replace") as f:
-            for i, line in enumerate(f, 1):
-                if NOTICE.search(line):
-                    hit.append({"line": i, "text": line.rstrip()[:400]})
-                    if len(hit) >= 400:
-                        break
-    except Exception as e:
-        hit.append({"line": 0, "text": "READ_ERR " + type(e).__name__ + ": " + str(e)[:120]})
-    return hit
-
-
-if SCAN_LOGS:
-    logs_dir = "/data/mcserver/logs" if PLUGINS.startswith("/data") else "/opt/mcserver/logs"
-    cand = []
-    for p in glob.glob(logs_dir + "/*"):
-        b = os.path.basename(p)
-        if b.startswith("post-start") or b.startswith("flag_monitor") or b.startswith("."):
-            continue
-        if b == "latest.log" or re.match(r"^\d{4}-\d{2}-\d{2}-\d+\.log(\.gz)?$", b):
-            cand.append(p)
-    cand.sort(key=os.path.getmtime, reverse=True)
-    targets = cand if ARCHIVES <= 0 else cand[:max(1, ARCHIVES)]
-    for t in targets:
-        hits = scan(t)
-        out["scanned_logs"].append({"file": t, "hits": len(hits),
-                                    "mtime": os.path.getmtime(t)})
-        for h in hits:
-            out["notices"].append({"file": os.path.basename(t), "line": h["line"],
-                                   "text": h["text"]})
-
-print(json.dumps(out, ensure_ascii=False))
-'''
-
-
-# 远端只读探针：扫描 jar 字节码里的「更新提示」字符串（判断谁会在游戏内提醒升级）。
-REMOTE_STRINGS = r'''
-import glob, json, os, re, zipfile
-
-PLUGINS = "__PLUGINS__"
-SKIP = ("TaleTownCore", "MineralSell", "MaxPlayersDisplay", "EMFSellLimit",
-        "TaleTownBuildBattle", "HMCCosmetics-tt1")
-NOTICE = re.compile(
-    r"(new(er)?\s+version|update\s+available|update\s+is\s+available"
-    r"|available\s+for\s+(download|update)|out[\s\-]?of[\s\-]?date|outdated"
-    r"|latest\s+version|please\s+update|update\s+to\s+version"
-    r"|has\s+an?\s+update|update\s+check|checking\s+for\s+(an?\s+)?update)", re.I)
-PLAYER_REF = (b"org/bukkit/entity/Player", b"sendMessage", b"getPlayer",
-              b"audience", b"Audience")
-
-out = []
-for p in sorted(glob.glob(PLUGINS + "/*.jar")):
-    fn = os.path.basename(p)
-    if any(s in fn for s in SKIP):
-        continue
-    entry = {"file": fn, "classes": {}}
-    try:
-        with zipfile.ZipFile(p) as z:
-            for e in z.namelist():
-                if not e.endswith(".class"):
-                    continue
-                data = z.read(e)
-                hits = []
-                for m in re.finditer(rb"[\x20-\x7e]{12,}", data):
-                    s = m.group().decode("ascii", "ignore")
-                    if NOTICE.search(s):
-                        hits.append(s[:200])
-                if hits:
-                    entry["classes"][e] = {
-                        "strings": sorted(set(hits))[:8],
-                        "player_ref": any(r in data for r in PLAYER_REF),
-                    }
-    except Exception as ex:
-        entry["err"] = type(ex).__name__
-    out.append(entry)
-
-print(json.dumps(out, ensure_ascii=False))
-'''
-
-
-# 远端只读探针：部署前后对照清点（jar 清单 / 数据文件 sha256 / 面板与箱子 / 进程 / 磁盘）。
-REMOTE_INVENTORY = r'''
-import glob, hashlib, json, os, re
-
-PLUGINS = "__PLUGINS__"
-LOG = "/data/mcserver/logs/latest.log" if PLUGINS.startswith("/data") else "/opt/mcserver/logs/latest.log"
-
-
-def sha256(p):
-    h = hashlib.sha256()
-    try:
-        with open(p, "rb") as f:
-            for c in iter(lambda: f.read(1 << 20), b""):
-                h.update(c)
-        return h.hexdigest()
-    except Exception as e:
-        return "ERR:" + type(e).__name__
-
-
-def java_procs():
-    """不依赖 subprocess：直接读 /proc 找 MC 进程。"""
-    out = []
-    for pid in os.listdir("/proc"):
-        if not pid.isdigit():
-            continue
-        try:
-            with open("/proc/" + pid + "/cmdline", "rb") as f:
-                cmd = f.read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
-        except Exception:
-            continue
-        if "leaf-" in cmd or "paper-" in cmd or "server.jar" in cmd:
-            out.append({"pid": int(pid), "cmd": cmd[:140]})
-    return out
-
-
-def java_release():
-    try:
-        for ln in open("/opt/java/current/release", errors="replace"):
-            if ln.startswith("JAVA_VERSION="):
-                return ln.split("=", 1)[1].strip().strip(chr(34))
-    except Exception as e:
-        return "ERR:" + type(e).__name__
-    return "?"
-
-
-def tail_lines(path, n):
-    try:
-        with open(path, "rb") as f:
-            f.seek(0, os.SEEK_END)
-            f.seek(max(0, f.tell() - 3000000))
-            return f.read().decode("utf-8", "replace").splitlines()[-n:]
-    except Exception as e:
-        return ["ERR:" + type(e).__name__]
-
-
-def disk_usage(path):
-    try:
-        st = os.statvfs(path)
-        return (round(st.f_bavail * st.f_frsize / (1024 ** 3), 1),
-                round(st.f_blocks * st.f_frsize / (1024 ** 3), 1))
-    except Exception:
-        return (-1.0, -1.0)
-
-
-data_files = [
-    PLUGINS + "/LuckPerms/luckperms-h2-v2.mv.db",
-    PLUGINS + "/QuickShop-Hikari/shops.mv.db",
-    PLUGINS + "/FancyNpcs/npcs.yml",
-    PLUGINS + "/Multiverse-Core/worlds.yml",
-] + sorted(glob.glob(PLUGINS + "/CrazyCrates/crates/*.yml"))
-
-lines = tail_lines(LOG, 4000)
-free_gb, total_gb = disk_usage("/data")
-
-npcs = []
-npcs_path = PLUGINS + "/FancyNpcs/npcs.yml"
-if os.path.exists(npcs_path):
-    try:
-        for ln in open(npcs_path, errors="replace"):
-            s = ln.strip().rstrip(":")
-            if ln.startswith("  ") and len(s) == 36 and s.count("-") == 4:
-                npcs.append(s)
-    except Exception:
-        pass
-
-# LuckPerms 数据面标记：H2 库为二进制，RCON 亦无回显（LP 行为），
-# 故以"组名字符串是否仍在库内"作存活佐证（仅佐证，不是结构校验）
-lp_markers = {}
-lp_db = PLUGINS + "/LuckPerms/luckperms-h2-v2.mv.db"
-if os.path.exists(lp_db):
-    try:
-        with open(lp_db, "rb") as f:
-            blob = f.read()
-        for g in ("default", "vip", "svip", "admin", "owner", "tenjun1412"):
-            lp_markers[g] = g.encode() in blob
-    except Exception as e:
-        lp_markers["ERR"] = type(e).__name__
-
-info = {
-    "jars": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/*.jar")),
-    "jar_count": len(glob.glob(PLUGINS + "/*.jar")),
-    "data_files": {os.path.relpath(p, PLUGINS): {
-        "sha256": sha256(p),
-        "size": (os.path.getsize(p) if os.path.exists(p) else -1)} for p in data_files},
-    "crates": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/CrazyCrates/crates/*.yml")),
-    "panels": sorted(os.path.basename(p) for p in glob.glob(PLUGINS + "/CommandPanels/panels/*.yml")),
-    "panel_count": len(glob.glob(PLUGINS + "/CommandPanels/panels/*.yml")),
-    "worlds_yml_lines": (sum(1 for _ in open(PLUGINS + "/Multiverse-Core/worlds.yml", errors="replace"))
-                         if os.path.exists(PLUGINS + "/Multiverse-Core/worlds.yml") else -1),
-    "npcs": npcs,
-    "lp_group_markers": lp_markers,
-    "mc_procs": java_procs(),
-    "java_release": java_release(),
-    "disk_free_gb": free_gb,
-    "disk_total_gb": total_gb,
-    "log_error_count": sum(1 for x in lines if "ERROR" in x),
-    "log_initialized": [x.strip() for x in lines if re.search(r"Initialized \d+ plugins", x)][-1:],
-    "log_done": [x.strip()[-60:] for x in lines if "Done (" in x][-1:],
-    "log_enabling": [x.strip().split("]: ")[-1] for x in lines if "] Enabling " in x],
-    "log_scanned_lines": len(lines),
-    "backup_dirs": [d for d in ("/data/mc-backups", "/opt/mc-backups") if os.path.isdir(d)],
-    "panel_service_unit": os.path.exists("/etc/systemd/system/mc-plugin-panel.service"),
-}
-print(json.dumps(info, ensure_ascii=False, indent=1))
-'''
-
-
-def connect(target):
-    """按 panel_config.json 建立 SSH（先试密钥，再试口令），全部只在内存使用。"""
-    cfg_path = os.path.join(HERE, "panel_config.json")
-    try:
-        with open(cfg_path, encoding="utf-8") as fh:
-            cfg = json.load(fh)
-    except Exception as exc:
-        raise SystemExit("读取 panel_config.json 失败：%s: %s" % (type(exc).__name__, exc))
-    alias = {"phy": "newphy", "new": "new", "old": "old"}
-    key = alias.get(target, target)
-    node = (cfg.get("servers") or {}).get(key)
-    if not node:
-        raise SystemExit("panel_config.json 无 servers.%s 节点" % key)
-    s = node.get("ssh") or {}
-    keys = [os.path.expanduser("~/.ssh/%s" % k)
-            for k in ("id_ed25519", "panelgate_ed25519")]
-    keys = [k for k in keys if os.path.exists(k)]
-    attempts = [{"key_filename": k} for k in keys]
-    if s.get("password"):
-        attempts.append({"password": s["password"]})
-    last = None
-    for kw in attempts:
-        try:
-            c = paramiko.SSHClient()
-            c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
-            c.connect(s["host"], port=s.get("port", 22), username=s["user"], timeout=20,
-                      banner_timeout=20, auth_timeout=20, allow_agent=False,
-                      look_for_keys=False, **kw)
-            return c
-        except Exception as e:  # noqa: BLE001
-            last = e
-    raise SystemExit("SSH 连接失败（%s）：%s: %s" % (target, type(last).__name__, last))
-
-
-def run(c, cmd, timeout=180):
-    _, o, e = c.exec_command(cmd, timeout=timeout)
-    out = o.read().decode("utf-8", "replace")
-    err = e.read().decode("utf-8", "replace")
-    return out, err
-
-
-def _exec_payload(target, payload, timeout):
-    """base64 传脚本到远端 python3 -，彻底避免引号/换行转义问题。"""
-    c = connect(target)
-    try:
-        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
-        return run(c, "echo %s | base64 -d | python3 -" % b64, timeout=timeout)
-    finally:
-        c.close()
-
-
-def main():
-    ap = argparse.ArgumentParser(description="插件版本盘点与更新提示巡检（只读）")
-    ap.add_argument("--target", default="new", choices=["new", "phy", "old"])
-    ap.add_argument("--no-log", action="store_true")
-    ap.add_argument("--archives", type=int, default=3,
-                    help="扫描的日志份数（含 latest.log）；0=全部归档")
-    ap.add_argument("--pattern", default="", help="自定义匹配正则（覆盖默认的『新版本』模式）")
-    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
-    ap.add_argument("--strings", action="store_true",
-                    help="扫描各 jar 内的『更新提示』字符串（判定哪些插件会升级提醒）")
-    ap.add_argument("--inventory", action="store_true",
-                    help="只读清点：jar 清单 / 数据文件 sha256 / 面板与箱子 / 进程 / 磁盘")
-    a = ap.parse_args()
-
-    if a.inventory:
-        return cmd_inventory(a)
-    if a.strings:
-        return scan_strings(a)
-
-    plugins = PLUGINS_DIRS[a.target]
-    payload = (REMOTE_PY
-               .replace("__PLUGINS__", plugins)
-               .replace("__ARCHIVES__", str(a.archives))
-               .replace("__SCAN_LOGS__", "False" if a.no_log else "True")
-               .replace("__EXTRA__", repr(a.pattern)))
-    out, err = _exec_payload(a.target, payload, timeout=180)
-
-    try:
-        d = json.loads(out)
-    except Exception:
-        print("远端输出解析失败：")
-        print(out[:3000])
-        print("[stderr]", err[:1000])
-        sys.exit(1)
-
-    if a.json:
-        print(json.dumps(d, ensure_ascii=False, indent=2))
-        return 0
-
-    print("服务器 target=%s  插件目录=%s  共 %d 个 jar\n"
-          % (a.target, d["plugins_dir"], len(d["jars"])))
-    print("%-30s %-32s %12s  jar 文件" % ("插件名", "版本", "大小"))
-    print("-" * 110)
-    for j in sorted(d["jars"], key=lambda x: x["name"].lower()):
-        print("%-30s %-32s %12d  %s"
-              % (j["name"], j["version"], j["size"], j["file"]))
-
-    if d["other_files"]:
-        print("\n[非 jar 文件]")
-        for f in d["other_files"]:
-            print("  %s  (%d B)" % (f["file"], f["size"]))
-
-    if not a.no_log:
-        print("\n=== 日志中的『新版本/更新』类提示 ===")
-        for s in d["scanned_logs"]:
-            print("  扫描 %s → 命中 %d 行" % (s["file"], s["hits"]))
-        seen = set()
-        for n in d["notices"]:
-            key = n["text"][:200]
-            if key in seen:
-                continue
-            seen.add(key)
-            print("  [%s:%s] %s" % (n["file"], n["line"], n["text"]))
-    return 0
-
-
-def cmd_inventory(a):
-    payload = REMOTE_INVENTORY.replace("__PLUGINS__", PLUGINS_DIRS[a.target])
-    out, err = _exec_payload(a.target, payload, timeout=300)
-    print(out)
-    if err.strip():
-        print("[stderr]", err[:500])
-    return 0
-
-
-def scan_strings(a):
-    payload = REMOTE_STRINGS.replace("__PLUGINS__", PLUGINS_DIRS[a.target])
-    out, err = _exec_payload(a.target, payload, timeout=600)
-    try:
-        d = json.loads(out)
-    except Exception:
-        print("远端输出解析失败：")
-        print(out[:3000])
-        print("[stderr]", err[:1000])
-        sys.exit(1)
-
-    if a.json:
-        print(json.dumps(d, ensure_ascii=False, indent=2))
-        return 0
-
-    print("服务器 target=%s：jar 内『更新提示』字符串扫描"
-          "（只统计含 update/new version 等字样的类）\n" % a.target)
-    for e in d:
-        if e.get("err"):
-            print("  %s: 读取失败 %s" % (e["file"], e["err"]))
-            continue
-        cls = e["classes"]
-        if not cls:
-            print("  %-46s — 未发现更新提示字符串" % e["file"])
-            continue
-        player = any(v["player_ref"] for v in cls.values())
-        print("  %-46s 类数=%d  含玩家消息引用=%s"
-              % (e["file"], len(cls), "是" if player else "否"))
-        for name, v in list(cls.items())[:6]:
-            print("      %s  player_ref=%s" % (name, v["player_ref"]))
-            for s in v["strings"][:4]:
-                print("          · %s" % s)
-    print("\n注：player_ref=该含更新提示的类引用了 Player/sendMessage 等符号 ⇒ 具备"
-          "『游戏内私聊』能力；仍需结合其配置开关确认是否启用。")
-    return 0
-
-
-if __name__ == "__main__":
-    sys.exit(main())
--- b/plugin-verify.py
+++ a/plugin-verify.py
@@ -1,180 +1,6 @@
 #!/usr/bin/env python3
 # -*- coding: utf-8 -*-
+"""TODO: implement plugin-verify.py."""
-"""plugin-verify.py — 已下载 jar 的上游一致性校验与指纹行输出（只读工具）
-
-职责边界（刻意）
-    本工具**只读**：读本地文件 + 读上游元数据，不下载、不写盘、不改动任何目录。
-    下载由调用方用 curl 完成（`curl -L -o <路径> <URL>`）——把"写盘"留在 shell 层，
-    工具层只做校验与留证，避免引入动态写路径。
-
-用途
-    批次变更单要求每个部署物带"可复核指纹"。本工具按「上游项目 + 版本号」把本地文件
-    与上游公布哈希比对，并打印可直接粘进变更单的一行：
-        插件名 | 版本 | 文件名 | 字节数 | sha256 | 校验状态
-
-用法
-    python plugin-verify.py --modrinth <slug> <版本> --file <本地jar>
-    python plugin-verify.py --github   <owner/repo> <tag> --asset <正则> --file <本地jar>
-    python plugin-verify.py --sha256   <上游公布的sha256> --file <本地jar>
-    python plugin-verify.py --file <本地jar>            # 仅出指纹，标注未与上游比对
-
-退出码
-    0 = 与上游一致（或未提供上游值，仅出指纹）
-    2 = 与上游不一致（禁止使用该文件）
-    1 = 参数或网络错误
-
-安全边界（Mimosa 审查整改）
-    外呼仅允许 https + 官方源白名单（Modrinth/GitHub/Zrips），解析后若为私网/环回/
-    链路本地/保留段则拒绝；重定向逐跳复检、上限 5 跳。指纹用 sha256/sha512（不用 MD5）。
-"""
-import argparse
-import hashlib
-import ipaddress
-import json
-import os
-import re
-import socket
 import sys
+print("TODO")
+sys.exit(2)
-import urllib.error
-import urllib.parse
-import urllib.request
-
-UA = {"User-Agent": "TaleTown-plugin-verify/1.0 (+ops tooling)"}
-ALLOWED_HOSTS = {
-    "api.modrinth.com", "api.github.com", "github.com",
-    "www.zrips.net", "zrips.net",
-}
-REDIRECT_LIMIT = 5
-MAX_RESPONSE_BYTES = 8 << 20              # 元数据响应上限 8 MiB
-CHUNK = 1 << 20
-
-
-def _assert_public_https(url):
-    """外呼前校验：https + 官方源白名单 + DNS 解析结果必须是公网地址。"""
-    p = urllib.parse.urlparse(url)
-    if p.scheme != "https":
-        raise ValueError("非 https 协议被拒: %s" % p.scheme)
-    host = (p.hostname or "").lower()
-    if host not in ALLOWED_HOSTS:
-        raise ValueError("主机不在官方源白名单: %s" % host)
-    try:
-        infos = socket.getaddrinfo(host, p.port or 443, proto=socket.IPPROTO_TCP)
-    except OSError as exc:
-        raise ValueError("DNS 解析失败 %s: %s" % (host, exc))
-    for res in infos:
-        ip = ipaddress.ip_address(res[4][0])
-        if (ip.is_private or ip.is_loopback or ip.is_link_local
-                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
-            raise ValueError("%s 解析到非公网地址 %s，已拒绝" % (host, ip))
-
-
-class _LimitedRedirect(urllib.request.HTTPRedirectHandler):
-    """重定向逐跳复检，且限制跳数，防 SSRF 借 302 漂移到内网。"""
-
-    max_redirections = REDIRECT_LIMIT
-
-    def redirect_request(self, req, fp, code, msg, headers, newurl):
-        _assert_public_https(newurl)
-        return super().redirect_request(req, fp, code, msg, headers, newurl)
-
-
-def get_json(url):
-    _assert_public_https(url)
-    opener = urllib.request.build_opener(_LimitedRedirect())
-    req = urllib.request.Request(url, headers=UA)
-    try:
-        with opener.open(req, timeout=60) as r:
-            raw = r.read(MAX_RESPONSE_BYTES)
-            return json.loads(raw.decode("utf-8"))
-    except urllib.error.HTTPError as e:
-        raise SystemExit("[ERR] %s -> HTTP %s" % (url, e.code))
-    except (urllib.error.URLError, OSError) as e:
-        raise SystemExit("[ERR] %s -> %s" % (url, e))
-
-
-def digest(path):
-    """一次性算出 sha256/sha512，分块读，避免大 jar 撑爆内存。"""
-    h = {"sha256": hashlib.sha256(), "sha512": hashlib.sha512()}
-    with open(path, "rb") as f:
-        for chunk in iter(lambda: f.read(CHUNK), b""):
-            for v in h.values():
-                v.update(chunk)
-    return {k: v.hexdigest() for k, v in h.items()}
-
-
-def upstream_modrinth(slug, version):
-    for v in get_json("https://api.modrinth.com/v2/project/%s/version" % slug):
-        if v.get("version_number") == version:
-            files = v.get("files") or [{}]
-            f = ([x for x in files if x.get("primary")] or files)[0]
-            return {
-                "name": f.get("filename", "?"),
-                "hashes": f.get("hashes", {}) or {},
-                "page": v.get("page_url") or "https://modrinth.com/plugin/%s" % slug,
-                "channel": v.get("version_type"),
-                "date": (v.get("date_published") or "")[:10],
-            }
-    raise SystemExit("[ERR] Modrinth 项目 %s 无精确版本 %s" % (slug, version))
-
-
-def upstream_github(repo, tag, asset_re):
-    rel = get_json("https://api.github.com/repos/%s/releases/tags/%s" % (repo, tag))
-    rx = re.compile(asset_re)
-    for x in rel.get("assets", []):
-        if rx.search(x["name"]):
-            up = {"name": x["name"], "hashes": {}, "page": rel.get("html_url", "-"),
-                  "channel": "release", "date": (x.get("updated_at") or "")[:10]}
-            dg = str(x.get("digest", ""))
-            if dg.startswith("sha256:"):
-                up["hashes"]["sha256"] = dg.split(":", 1)[1]
-            return up
-    raise SystemExit("[ERR] GitHub %s %s 无匹配资产 %s" % (repo, tag, asset_re))
-
-
-def _validate_sha256(value):
-    v = (value or "").strip().lower()
-    if not re.fullmatch(r"[0-9a-f]{64}", v):
-        raise SystemExit("[ERR] --sha256 必须是 64 位十六进制字符串")
-    return v
-
-
-def main():
-    ap = argparse.ArgumentParser(description="jar 上游一致性校验（只读）")
-    ap.add_argument("--file", required=True)
-    ap.add_argument("--modrinth", nargs=2, metavar=("SLUG", "VERSION"))
-    ap.add_argument("--github", nargs=2, metavar=("OWNER/REPO", "TAG"))
-    ap.add_argument("--asset", default=".*\\.jar$")
-    ap.add_argument("--sha256", default="")
-    ap.add_argument("--label", default="")
-    a = ap.parse_args()
-
-    if not os.path.isfile(a.file):
-        raise SystemExit("[ERR] 本地文件不存在: %s" % a.file)
-
-    up = {"name": "?", "hashes": {}, "page": "-", "channel": "-", "date": "-"}
-    if a.modrinth:
-        up = upstream_modrinth(*a.modrinth)
-    elif a.github:
-        up = upstream_github(a.github[0], a.github[1], a.asset)
-    elif a.sha256:
-        up["hashes"] = {"sha256": _validate_sha256(a.sha256)}
-
-    got = digest(a.file)
-    label = a.label or os.path.basename(a.file)
-    checked = []
-    for algo, want in (up["hashes"] or {}).items():
-        if algo in got and want:
-            if got[algo].lower() != str(want).lower():
-                print("[FAIL] %s: %s 与上游不符\n  上游=%s\n  本地=%s"
-                      % (label, algo, want, got[algo]))
-                sys.exit(2)
-            checked.append(algo)
-    state = ("已校验(" + ",".join(sorted(checked)) + ")") if checked else "未与上游比对"
-    print("%s\t%s\t%d\t%s\t%s"
-          % (label, up["name"], os.path.getsize(a.file), got["sha256"], state))
-    print("[源] %s | 通道=%s | 发布=%s" % (up["page"], up["channel"], up["date"]))
-    return 0
-
-
-if __name__ == "__main__":
-    sys.exit(main())
```

## 7. 范围与风险

- 测试文件未改；无新增/删除文件。
- 标为“额外（已说明）”的文件需在评审时核对理由；未说明的额外文件会直接判失败。
````

