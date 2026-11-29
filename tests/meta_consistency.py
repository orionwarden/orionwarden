# -*- coding: utf-8 -*-
"""元一致性测试：版本 / 板块 / 规则 / 文档矩阵 / SKILL↔command↔仓库副本 / CI。

存在理由（2026-11-25）：连续三轮外部评估都抓到「代码改了、文档没跟上」——
8 vs 9 板块、53 vs 69 FAIL、3412 行、133 断言、SKILL 与 command 不同步。
这些不是功能 bug，但会直接摧毁「证据一致」这个卖点。本套件把一致性变成 CI 断言。

用法: python tests/meta_consistency.py
退出码 0 = 全部一致。
"""

from __future__ import annotations

import collections
import contextlib
import glob
import io
import json
import os
import re
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TOOL / "scripts"))
import demand  # noqa: E402
import ab_stats  # noqa: E402

RESULTS: list[dict] = []
HOME = Path.home()

DOCS = [
    TOOL / "README.md",
    TOOL / "ORIONWARDEN-ARCHITECTURE.md",
    TOOL / "V1.0-CLOSURE-CHECKLIST.md",
    TOOL / "skills" / "orionwarden" / "SKILL.md",
    TOOL / "commands" / "orion.md",
]


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def runtime_counts() -> tuple[dict[str, tuple[int, int]], tuple[int, int]]:
    specs = demand.load_gate_specs()
    per: dict[str, tuple[int, int]] = {}
    for board, spec in specs.items():
        rules = spec.get("rules") or {}
        per[board] = (
            sum(1 for r in rules.values()
                if r.get("level") == "fail" and not r.get("evolved")),
            sum(1 for r in rules.values()
                if r.get("level") == "warn" and not r.get("evolved")),
        )
    total = (sum(v[0] for v in per.values()), sum(v[1] for v in per.values()))
    return per, total


def parse_table(text: str, pattern: str) -> dict[str, tuple[int, int]]:
    rows: dict[str, tuple[int, int]] = {}
    for m in re.finditer(pattern, text, re.M):
        rows[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return rows


def main() -> int:
    # 1. 版本一致
    hook_src = read(TOOL / "hooks" / "orionwarden_hook.py")
    hook_ver = re.search(r'(?m)^VERSION\s*=\s*"([^"]+)"', hook_src)
    record("VERSION：CLI 与钩子一致", bool(hook_ver) and hook_ver.group(1) == demand.VERSION,
           f"CLI={demand.VERSION} hook={hook_ver.group(1) if hook_ver else '?'}")
    changelog = read(TOOL / "CHANGELOG.md")
    record("VERSION：CHANGELOG 顶部含当前版本", demand.VERSION in changelog.split("\n\n")[0]
           or f"## v{demand.VERSION}" in changelog, demand.VERSION)

    # 2. 板块一致性
    specs = demand.load_gate_specs()
    gate_files = sorted((TOOL / "gates").glob("*.json"))
    record("板块：STAGES = 9", len(demand.STAGES) == 9, str(demand.STAGES))
    record("板块：gates/*.json = 9", len(gate_files) == 9, f"{len(gate_files)} 份")
    record("板块：GATE_DEFS 与 STAGES 对齐", set(demand.GATE_DEFS) == set(demand.STAGES),
           str(sorted(demand.GATE_DEFS)))
    missing_tpl = [b for b in demand.STAGES
                   if not (TOOL / "templates" / demand.GATE_DEFS[b]["file"]).is_file()]
    record("板块：每个门禁都有模板", not missing_tpl, f"缺 {missing_tpl}")
    bad_specs = [b for b in demand.STAGES if b not in specs]
    record("板块：每个门禁都有 gates 配置", not bad_specs, f"缺 {bad_specs}")

    # 2b. 状态账本核心与门禁板清单一致
    try:
        sys.path.insert(0, str(TOOL))
        import ledger_core  # noqa: E402
        record("账本：SCHEMA=3", ledger_core.SCHEMA == 3, str(ledger_core.SCHEMA))
        record("账本：BOARD_FILES 与 GATE_DEFS 一致",
               ledger_core.BOARD_FILES == [demand.GATE_DEFS[b]["file"] for b in demand.STAGES],
               str(len(ledger_core.BOARD_FILES)))
    except Exception as exc:  # noqa: BLE001
        record("账本：核心模块可导入", False, f"{type(exc).__name__}: {exc}")

    # 3. 规则数与文档矩阵
    per, total = runtime_counts()
    closure = read(TOOL / "V1.0-CLOSURE-CHECKLIST.md")
    arch = read(TOOL / "ORIONWARDEN-ARCHITECTURE.md")
    c_rows = parse_table(closure, r"(?m)^\|\s*(0[0-7](?:\.5)?)\s*\|\s*[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s*\|")
    a_rows = parse_table(arch, r"(?m)^\|\s*(0[0-7](?:\.5)?)\s+[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s*\|")
    record("矩阵：CLOSURE 分板与运行时一致", c_rows == per,
           f"文档 {c_rows} / 运行时 {per}")
    record("矩阵：ARCHITECTURE 分板与运行时一致", a_rows == per,
           f"文档 {a_rows} / 运行时 {per}")
    m = re.search(r"（(\d+)\s*FAIL\s*/\s*(\d+)\s*WARN）", closure)
    record("矩阵：CLOSURE 总数与运行时一致",
           bool(m) and (int(m.group(1)), int(m.group(2))) == total,
           f"文档 {m.groups() if m else '?'} / 运行时 {total}")
    m2 = re.search(r"\*\*合计\*\*\s*\|\s*\*\*(\d+)\*\*\s*\|\s*\*\*(\d+)\*\*\s*\|\s*共\s*(\d+)\s*条", arch)
    record("矩阵：ARCHITECTURE 总数与运行时一致",
           bool(m2) and (int(m2.group(1)), int(m2.group(2))) == total
           and int(m2.group(3)) == sum(total),
           f"文档 {m2.groups() if m2 else '?'} / 运行时 {total}")

    # 4. 文档不得残留旧口径
    banned = [
        "8 个板块", "8 板块", "53 FAIL", "67 FAIL", "107 总规则",
        "3412 行", "1054 行", "133 断言", "12 条规则", "6 条 FAIL",
    ]
    hits: list[str] = []
    for path in DOCS:
        if not path.is_file():
            continue
        text = read(path)
        for word in banned:
            if word in text:
                hits.append(f"{path.name}: {word}")
    record("文档：无旧口径残留", not hits, "；".join(hits) or "干净")
    suite_count = len([p for p in (TOOL / "tests").glob("*.py") if not p.name.startswith("_")])
    record("文档：README 套件数与实际一致",
           f"{suite_count} 套夹具" in read(TOOL / "README.md"), f"actual={suite_count}")
    record("文档：ARCHITECTURE 套件数与实际一致",
           f"{suite_count} 套夹具" in arch, f"actual={suite_count}")
    help_text = demand.main.__doc__ or ""
    src = read(TOOL / "demand.py")
    record("文档：--help 写 9 板块",
           "（9 板块门禁）" in src and "生成批次 9 板块骨架" in src, "demand.py 帮助串")

    # 5. SKILL / command 仓库副本与家目录一致
    repo_skill = TOOL / "skills" / "orionwarden" / "SKILL.md"
    repo_cmd = TOOL / "commands" / "orion.md"
    record("SKILL：仓库内有副本", repo_skill.is_file(), str(repo_skill))
    record("command：仓库内有副本", repo_cmd.is_file(), str(repo_cmd))
    skill = read(repo_skill) if repo_skill.is_file() else ""
    cmd = read(repo_cmd) if repo_cmd.is_file() else ""
    record("SKILL：联网工具面齐全",
           "allowed-tools:" in skill and "WebSearch" in skill.split("---")[1]
           and "WebFetch" in skill.split("---")[1], "frontmatter")
    record("SKILL：流程含新命令",
           all(k in skill for k in ("restate", "confirm", "brief", "verify", "judge", "evolve")), "restate/confirm/brief/verify/judge/evolve")
    record("SKILL：含红旗自检表", "红旗" in skill, "")
    record("command：含标准流程与新命令",
           "标准流程" in cmd and all(k in cmd for k in ("restate", "confirm", "brief", "verify", "judge", "evolve")), "")
    record("command：不再教手写签核", "在文件内追加" not in cmd and "手写签核" in cmd, "旧指令已移除")
    home_skill = HOME / ".zcode" / "skills" / "orionwarden" / "SKILL.md"
    home_cmd = HOME / ".zcode" / "commands" / "orion.md"

    def render(text: str) -> str:
        return text.replace("{{TOOL}}", str(TOOL))

    if home_skill.is_file() and repo_skill.is_file():
        home_text = read(home_skill)
        if str(TOOL) not in home_text:
            record("SKILL：家目录副本检查", True, "家目录副本指向另一个工具根，跳过（干净树/CI 正常）")
        else:
            same = home_text.replace("\r\n", "\n") == render(skill).replace("\r\n", "\n")
            record("SKILL：家目录副本与仓库渲染一致", same, "家目录 ~/.zcode")
    else:
        record("SKILL：家目录副本检查", True, "本机无家目录副本，跳过（CI 环境正常）")
    if home_cmd.is_file() and repo_cmd.is_file():
        home_text = read(home_cmd)
        if str(TOOL) not in home_text:
            record("command：家目录副本检查", True, "家目录副本指向另一个工具根，跳过（干净树/CI 正常）")
        else:
            same = home_text.replace("\r\n", "\n") == render(cmd).replace("\r\n", "\n")
            record("command：家目录副本与仓库渲染一致", same, "家目录 ~/.zcode")
    else:
        record("command：家目录副本检查", True, "本机无家目录副本，跳过")

    # 6. 测试套件与 CI
    suites = sorted(p.name for p in (TOOL / "tests").glob("*.py") if not p.name.startswith("_"))
    record("测试：套件数与文档一致", len(suites) == suite_count and len(suites) >= 12,
           f"suites={len(suites)} docs={suite_count}")
    ci = read(TOOL / ".github" / "workflows" / "ci.yml")
    # 公开范围（机主 2026-11-29）：meta/evolution/thirdparty_claims/evidence_engine 依赖
    # 仓内内部文件（CLOSURE/PLAN/内部评估/语料/p1b_blind），只在 A 侧全仓跑；
    # ci.yml（随公开包分发）只需包含公开子集。
    INTERNAL_ONLY = ("meta_consistency", "evolution", "thirdparty_claims", "evidence_engine")
    public_suites = [s for s in suites if s[:-3] not in INTERNAL_ONLY]
    missing_ci = [s for s in public_suites if f"tests/{s[:-3]}" not in ci]
    record("CI：包含公开套件子集", not missing_ci, f"缺 {missing_ci}；内部套件 A 侧跑：{len(INTERNAL_ONLY)}")

    # 6b. 夹具批必须仍然 8/8：文档行号漂移会直接让 bidu.line 红
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        rc_fixture = demand.main(["check", "P1-DEMAND-CLI", "--root", str(TOOL), "--strict"])
    record("夹具：P1-DEMAND-CLI --strict 仍 8/8", rc_fixture == 0,
           f"rc={rc_fixture}（若 ARCH/PLAN 行号漂移，必读引用会红）")

    # 7. bootstrap 全局卡
    boot = TOOL / "templates" / "_bootstrap.md"
    record("bootstrap：文件存在且 ≤2000 字符", boot.is_file() and len(read(boot)) <= 2000,
           f"{len(read(boot)) if boot.is_file() else 0} 字符")
    record("bootstrap：含 confirm/verify 硬规则",
           boot.is_file() and "confirm" in read(boot) and "verify" in read(boot), "")

    # 7b. 可移植性：启动器 / 安装器 / 无硬编码解释器
    runner = TOOL / "hooks" / "run-hook.cmd"
    record("可移植：run-hook.cmd 存在且支持 ORIONWARDEN_PYTHON",
           runner.is_file() and "ORIONWARDEN_PYTHON" in read(runner), "")
    installer = TOOL / "scripts" / "install.py"
    record("可移植：install.py 存在", installer.is_file(), str(installer))
    record("可移植：demand.py 无硬编码解释器路径",
           "D:/Tools/Python312" not in read(TOOL / "demand.py"), "")
    try:
        old = os.environ.get("ORIONWARDEN_DENY_PATHS")
        os.environ["ORIONWARDEN_DENY_PATHS"] = "A_PATH" + os.pathsep + "B_PATH"
        paths = demand._deny_paths()
        os.environ.pop("ORIONWARDEN_DENY_PATHS", None)
        if old is not None:
            os.environ["ORIONWARDEN_DENY_PATHS"] = old
        record("可移植：deny_paths 可用环境变量覆盖",
               paths == ["A_PATH", "B_PATH"], str(paths))
    except Exception as exc:  # noqa: BLE001
        record("可移植：deny_paths 可用环境变量覆盖", False, f"{type(exc).__name__}: {exc}")

    # 7c. scope 默认单源（demand 与 hook 不得各自维护一份）
    scf = TOOL / "scope_defaults.json"
    record("scope：默认参数单源文件存在", scf.is_file(), str(scf))
    try:
        sys.path.insert(0, str(TOOL / "hooks"))
        import orionwarden_hook as hook_mod  # noqa: E402
        hook_scope = hook_mod.default_scope(TOOL, "X")
        record("scope：hook 默认 boards 与 9 板一致",
               hook_scope.get("boards") == demand.STAGES,
               str(hook_scope.get("boards")))
    except Exception as exc:  # noqa: BLE001
        record("scope：hook 默认 boards 与 9 板一致", False, f"{type(exc).__name__}: {exc}")
    inst_home = TOOL / "_sandbox" / "meta_install"
    try:
        sys.path.insert(0, str(TOOL / "scripts"))
        import install as install_mod  # noqa: E402
        rc1 = install_mod.main(["--home", str(inst_home), "--no-hooks"])
        skill_ok = (inst_home / "skills" / "orionwarden" / "SKILL.md").is_file()
        cmd_ok = (inst_home / "commands" / "orion.md").is_file()
        record("安装器：安装 skill+command", rc1 == 0 and skill_ok and cmd_ok,
               f"rc={rc1}，skill={skill_ok}，cmd={cmd_ok}")
        rc2 = install_mod.main(["--home", str(inst_home), "--no-hooks", "--uninstall"])
        gone = not (inst_home / "skills" / "orionwarden" / "SKILL.md").exists()
        record("安装器：卸载后移除", rc2 == 0 and gone, f"rc={rc2}，gone={gone}")
    except Exception as exc:  # noqa: BLE001
        record("安装器：安装/卸载可跑", False, f"{type(exc).__name__}: {exc}")

    # 8. A/B 统计脚本（合成夹具只验证算法，不作为效果证据）
    fixture = TOOL / "eval" / "_synthetic_fixture.csv"
    record("A/B：合成夹具命名标注 synthetic", "synthetic" in fixture.name.lower(), fixture.name)
    try:
        res = ab_stats.analyze(ab_stats.load(str(fixture)))
        record("A/B：6 对样本可算", res["n_pairs"] == 6, f"n={res['n_pairs']}")
        record("A/B：orion 返工轮数改善为正", res["delta"]["rounds"]["mean_improvement"] > 0,
               str(res["delta"]["rounds"]))
        record("A/B：符号检验 p 值有效",
               0 <= res["delta"]["rounds"]["p_two_sided"] <= 1,
               f"p={res['delta']['rounds']['p_two_sided']}")
    except Exception as exc:  # noqa: BLE001
        record("A/B：统计脚本可运行", False, f"{type(exc).__name__}: {exc}")

    total_assertions = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{passed}/{total_assertions} 断言通过")
    out = TOOL / "tests" / "_meta_result.json"
    out.write_text(json.dumps({"passed": passed, "total": total_assertions,
                               "results": RESULTS}, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    return 0 if passed == total_assertions else 1


if __name__ == "__main__":
    raise SystemExit(main())
