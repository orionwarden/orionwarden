#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""host_surface — 宿主表面规格（第 3 期 C1）。

hosts/<host>.json 是宿主差异的单一事实源：配置根、skill/command 目录、
钩子事件与工具名表、常驻文件与上限、注入格式、静默失效清单、能力等级。
install.py / hooks_admin / doctor 共用本模块读规格；新宿主 = 加一份规格
+ 一份 adapters/<host>/ 适配包，不改核心代码。

能力等级如实分级：hook（钩子硬拦）/ discipline（纪律+CLI 门禁）/
announce（只公告安装位）。discipline/announce 不宣称与 hook 等效。
"""
from __future__ import annotations

import json
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
HOSTS_DIR = TOOL_DIR / "hosts"
CAPABILITIES = ("hook", "discipline", "announce")
REQUIRED_FIELDS = ("host", "display", "capability", "config_root", "skill_dir",
                   "hook_events", "tool_names", "always_on", "injection",
                   "silent_failures", "install", "degradation")


def load_host_specs(hosts_dir: Path | None = None) -> dict[str, dict]:
    """读取全部宿主规格；坏 JSON 跳过并在 validate 中报告（此处不抛）。"""
    hdir = hosts_dir or HOSTS_DIR
    specs: dict[str, dict] = {}
    if not hdir.is_dir():
        return specs
    for p in sorted(hdir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("host"):
            specs[str(data["host"])] = data
    return specs


def validate_host_specs(hosts_dir: Path | None = None) -> list[str]:
    """规格校验：字段齐全、能力等级合法、降级声明与等级匹配。返回问题清单。"""
    problems: list[str] = []
    specs = load_host_specs(hosts_dir)
    if not specs:
        return ["hosts/ 无可读规格"]
    for host, spec in sorted(specs.items()):
        for field in REQUIRED_FIELDS:
            if field not in spec:
                problems.append(f"hosts/{host}: 缺字段 {field}")
        cap = spec.get("capability")
        if cap not in CAPABILITIES:
            problems.append(f"hosts/{host}: capability={cap!r} 不合法")
        if cap == "hook" and not spec.get("hook_events"):
            problems.append(f"hosts/{host}: hook 等级但 hook_events 为空")
        if cap in ("discipline", "announce") and not spec.get("degradation"):
            problems.append(f"hosts/{host}: {cap} 等级必须写 degradation 降级声明")
        if cap == "discipline" and spec.get("hook_events"):
            problems.append(f"hosts/{host}: discipline 等级不应声明钩子事件（会误导为硬拦）")
        for entry in spec.get("always_on") or []:
            if not isinstance(entry, dict) or not entry.get("file") \
                    or not isinstance(entry.get("cap_bytes"), int):
                problems.append(f"hosts/{host}: always_on 条目须含 file 与 cap_bytes")
        if spec.get("adapter"):
            adapter = TOOL_DIR / str(spec["adapter"])
            if not adapter.is_dir():
                problems.append(f"hosts/{host}: adapter 目录不存在 {spec['adapter']}")
    return problems


def doctor(tool_dir: Path | None = None) -> list[dict]:
    """安装自检：接线/触发行/引用完整性/预算/规格一致性。

    返回 [{name, ok, detail, fix}]；fix 为可操作修复建议（ok 时为空）。
    只读，不改任何文件。
    """
    tool = tool_dir or TOOL_DIR
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "", fix: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail,
                       "fix": "" if ok else fix})

    specs = load_host_specs(tool / "hosts")
    problems = validate_host_specs(tool / "hosts")
    add("宿主规格", not problems and bool(specs),
        f"{len(specs)} 宿主：{', '.join(sorted(specs))}" if not problems
        else "；".join(problems[:3]),
        "按 hosts/zcode.json 形态补齐规格字段后重跑 doctor")

    skill = tool / "skills" / "orionwarden" / "SKILL.md"
    skill_text = skill.read_text(encoding="utf-8", errors="replace") \
        if skill.is_file() else ""
    add("技能文件", skill.is_file(), str(skill),
        "仓库缺 skills/orionwarden/SKILL.md，重新克隆或 git checkout 该文件")
    add("技能触发行", "orionwarden" in skill_text and "用 orion 跑" in skill_text,
        "description 含触发词" if "用 orion 跑" in skill_text else "description 缺触发词",
        "在 SKILL.md frontmatter description 补触发词（用 orion 跑/orionwarden/开始一个批次）")
    add("技能常驻预算", 0 < len(skill_text.encode("utf-8")) <= 11000,
        f"{len(skill_text.encode('utf-8'))}B / 11000B",
        "精简 SKILL.md 常驻内容，细节下沉到模板/文档按需读")

    for mod in ("demand.py", "demand_common.py", "demand_gate_defs.py",
                "demand_boards.py", "demand_gates.py", "demand_cli.py"):
        add(f"本体模块 {mod}", (tool / mod).is_file(), "",
            f"缺 {mod}：demand.py 入口依赖同目录模块，重新克隆完整仓库")

    try:
        import demand_gate_defs
        drift = demand_gate_defs.gate_json_drift()
    except Exception as e:  # noqa: BLE001
        drift = [f"导入失败 {e}"]
    add("门禁单一事实源", not drift, "gates/*.json 与 GATE_DEFS_DATA 一致"
        if not drift else "；".join(drift[:3]),
        "改级别请改 demand_gate_defs.GATE_DEFS_DATA 后跑 sync_gate_json()")

    templates = sorted((tool / "templates").glob("*.md")) \
        if (tool / "templates").is_dir() else []
    add("板块模板", len(templates) >= 9, f"{len(templates)} 份",
        "templates/ 缺板块模板，重新克隆或 git checkout templates/")

    for host, spec in sorted(specs.items()):
        if spec.get("capability") == "hook":
            hook = tool / "hooks" / "orionwarden_hook.py"
            add(f"{spec.get('display', host)} 钩子文件", hook.is_file(),
                str(hook), "缺钩子文件：阶段锁无法硬拦，重新克隆 hooks/")
        adapter = spec.get("adapter")
        if adapter:
            adir = tool / str(adapter)
            texts = ""
            if adir.is_dir():
                for p in sorted(adir.rglob("*")):
                    if p.is_file() and p.suffix in (".md", ".mdc", ".txt"):
                        texts += p.read_text(encoding="utf-8", errors="replace")
            add(f"{spec.get('display', host)} 适配包", bool(texts)
                and "demand.py" in texts
                and (not spec.get("degradation")
                     or "不是硬拦" in texts or "不拦截" in texts),
                str(adir),
                f"适配包须含 demand.py 调用方式与降级声明；跑 scripts/gen_adapters.py 重新生成")
    return checks
