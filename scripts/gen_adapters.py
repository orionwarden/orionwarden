#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成各宿主适配包 adapters/<host>/（第 3 期 C1）。

适配包由本脚本从宿主规格 + 技能纪律摘要生成，生成物提交进仓库；
改纪律先改这里再重跑，避免三份适配包各写各的漂移。
用法：python scripts/gen_adapters.py [--check]（--check 只校验不写）
"""
from __future__ import annotations

import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))
import host_surface  # noqa: E402

DISCIPLINE = """## orionwarden 纪律（{display} 适配）

本体在克隆目录：`{{{{TOOL}}}}/demand.py`（把 {{{{TOOL}}}} 换成本体绝对路径）。
用户说「用 orion 跑」/「orionwarden」/「开始一个批次」时走门禁流程：

1. 先澄清扫描 + 复述核对（01.5），用户确认前不写项目代码、不执行；
2. 02 大纲、04 调研计划、05 候选对比齐了才出开工简报（brief 卡整段贴给用户）；
3. 执行后 verify + judge + close 销账，07 经验回流；
4. 单测小修走证据引擎：`python {{{{TOOL}}}}/demand.py evidence init/finish`；
5. 签核只由 `demand.py confirm` 依据用户原话落盘，不手写、不代签。

常用命令：`python {{{{TOOL}}}}/demand.py init|check|restate|confirm|brief|verify|judge|close <批次> --root <项目>`

## 能力降级声明（如实）

{degradation}。门禁校验本身（demand.py check --strict）与 ZCode 版同一套
规则；差别只在阶段锁没有宿主钩子硬拦，靠你自觉先跑门禁再动手。
装完自检：`python {{{{TOOL}}}}/demand.py doctor`
"""


def render(host: str, spec: dict) -> dict[str, str]:
    body = DISCIPLINE.format(display=spec["display"],
                             degradation=spec.get("degradation") or "")
    if host == "codex":
        agents = "# AGENTS.md（orionwarden）\n\n" + body + \
            "\n技能全文见 .agents/skills/orionwarden/SKILL.md（装适配包时一并复制）。\n"
        skill = ("---\nname: orionwarden\n"
                 "description: orionwarden 门禁交付入口。用户说 \"用 orion 跑\" / "
                 "\"orionwarden\" / \"开始一个批次\" 时使用\n---\n\n" + body)
        return {"AGENTS.md": agents, "skills/orionwarden/SKILL.md": skill,
                "README.md": _readme(spec, "AGENTS.md 复制到项目根；skills/ 复制到项目 .agents/skills/")}
    if host == "cursor":
        mdc = ("---\ndescription: orionwarden 门禁交付纪律\nalwaysApply: true\n---\n\n"
               + body)
        return {"orionwarden.mdc": mdc,
                "README.md": _readme(spec, "orionwarden.mdc 复制到项目 .cursor/rules/")}
    if host == "muse":
        skill = ("---\nname: orionwarden\n"
                 "description: orionwarden 门禁交付入口。用户说 \"用 orion 跑\" / "
                 "\"orionwarden\" / \"开始一个批次\" 时使用：复述确认与终验收由用户拍板，"
                 "其余 AI 代跑、机器门禁逐条校验\n---\n\n" + body)
        return {"SKILL.md": skill,
                "README.md": _readme(spec, "SKILL.md 复制到自定义技能目录 orionwarden/，{{TOOL}} 换成本体路径")}
    return {}


def _readme(spec: dict, how: str) -> str:
    return (f"# orionwarden · {spec['display']} 适配包\n\n"
            f"安装：{how}。\n\n能力等级：{spec['capability']}。"
            f"{spec.get('degradation') or ''}\n\n"
            "本目录由 scripts/gen_adapters.py 生成，勿手改；改纪律改生成器后重跑。\n"
            "自检：`python {{TOOL}}/demand.py doctor`\n")


def main(argv: list[str] | None = None) -> int:
    check_only = "--check" in (argv or sys.argv[1:])
    specs = host_surface.load_host_specs()
    drift: list[str] = []
    for host, spec in sorted(specs.items()):
        files = render(host, spec)
        if not files:
            continue
        base = TOOL / str(spec["adapter"])
        for rel, text in files.items():
            dst = base / rel
            if check_only:
                if not dst.is_file() or dst.read_text(encoding="utf-8") != text:
                    drift.append(f"{spec['adapter']}/{rel}")
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(text, encoding="utf-8")
                print(f"WROTE {dst.relative_to(TOOL)}")
    if check_only:
        if drift:
            print("适配包漂移：" + "、".join(drift) + "；跑 scripts/gen_adapters.py 重新生成")
            return 1
        print("适配包与生成器一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
