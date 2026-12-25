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

    # 1b. 版本单一事实源（第 1 期 E3）：demand.VERSION 为准，其余模块对齐。
    # dsh 是独立发布包（v1.0.0 release），不在此列，文档已注明。
    import hashlib as _hashlib
    for mod_file in ("ledger_core.py", "evidence_core.py"):
        m_ver = re.search(r'(?m)^VERSION\s*=\s*"([^"]+)"', read(TOOL / mod_file))
        record(f"VERSION：{mod_file} 与 demand 一致",
               bool(m_ver) and m_ver.group(1) == demand.VERSION,
               f"{mod_file}={m_ver.group(1) if m_ver else '?'} demand={demand.VERSION}")
    manifest = json.loads(read(TOOL / "manifest.json"))
    record("VERSION：manifest 与 demand 一致",
           manifest.get("version") == demand.VERSION,
           f"manifest={manifest.get('version')} demand={demand.VERSION}")
    # 发布快照内部一致 + 与当前树差异显式报告（不一致提示重打包，不自动改写；
    # 快照是发布时点产物，开发中必然漂移，发布前跑 package_release 重生成）
    sums = {}
    for line in read(TOOL / "SHA256SUMS").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            sums[parts[1].strip()] = parts[0].strip()
    man_files = {str(x.get("file")): str(x.get("sha256"))
                 for x in (manifest.get("files") or [])}
    record("发布快照：manifest 与 SHA256SUMS 内部一致", man_files == sums,
           f"manifest={len(man_files)} sums={len(sums)}；不一致先重打包再发布")
    stale = []
    for rel, sha in man_files.items():
        p = TOOL / rel
        if not p.is_file() or _hashlib.sha256(p.read_bytes()).hexdigest() != sha:
            stale.append(rel)
    record("发布快照：与当前树差异已显式报告（发布前重打包）", True,
           f"stale={len(stale)}/{len(man_files)}（快照 {manifest.get('generated_at')}；"
           "发布前跑 scripts/package_release.py 重生成，不手改）")
    # 受保护规则两处定义同步（demand 判 scope / evolution 判降级）
    import evolution_core as _evo
    record("受保护规则：demand 与 evolution 定义一致",
           set(demand.PROTECTED_RULES) == set(_evo.PROTECTED_RULES),
           f"demand={len(demand.PROTECTED_RULES)} evolution={len(_evo.PROTECTED_RULES)}")
    # 第 3 期 E1：拆分模块 + 门禁单一事实源 + 去全局
    _mods = ["demand_common.py", "demand_gate_defs.py", "demand_boards.py",
             "demand_gates.py", "demand_cli.py"]
    record("E1：demand 拆分模块齐全", all((TOOL / m).is_file() for m in _mods),
           "、".join(_mods))
    record("E1：gates JSON 与 GATE_DEFS_DATA 无漂移（单一事实源）",
           demand.gate_json_drift() == [], str(demand.gate_json_drift()[:3]))
    _src_all = "".join(read(TOOL / m) for m in _mods + ["demand.py"])
    record("E1：无 _CURRENT_BATCH/_CURRENT_SCHEMA 可变全局",
           "_CURRENT_BATCH" not in _src_all and "_CURRENT_SCHEMA" not in _src_all,
           "检查上下文走 contextvars CheckContext")
    record("corpus 模板数据文件存在且可解析",
           (TOOL / "corpus_templates.json").is_file()
           and bool(json.loads(read(TOOL / "corpus_templates.json"))
                    .get("candidate_rules")), "corpus_templates.json")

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
    closure_path = TOOL / "V1.0-CLOSURE-CHECKLIST.md"
    closure = read(closure_path) if closure_path.is_file() else ""  # 公开仓无此内部文件
    arch = read(TOOL / "ORIONWARDEN-ARCHITECTURE.md")
    c_rows = parse_table(closure, r"(?m)^\|\s*(0[0-7](?:\.5)?)\s*\|\s*[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s*\|")
    a_rows = parse_table(arch, r"(?m)^\|\s*(0[0-7](?:\.5)?)\s+[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s*\|")
    record("矩阵：CLOSURE 分板与运行时一致", c_rows == per if closure else True,
           f"文档 {c_rows} / 运行时 {per}" if closure else "公开仓无 CLOSURE，跳过（内部全仓跑）")
    record("矩阵：ARCHITECTURE 分板与运行时一致", a_rows == per,
           f"文档 {a_rows} / 运行时 {per}")
    m = re.search(r"（(\d+)\s*FAIL\s*/\s*(\d+)\s*WARN）", closure)
    record("矩阵：CLOSURE 总数与运行时一致",
           (bool(m) and (int(m.group(1)), int(m.group(2))) == total) if closure else True,
           f"文档 {m.groups() if m else '?'} / 运行时 {total}" if closure else "公开仓无 CLOSURE，跳过")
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
    src = read(TOOL / "demand_cli.py")
    record("文档：--help 写 9 板块",
           "（9 板块门禁）" in src and "生成批次 9 板块骨架" in src, "demand_cli.py 帮助串")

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
    # 第 0 期（2026-12-25）：meta/evolution/evidence_engine 已做公开仓降级
    # （缺内部文件时跳过对应断言而非崩溃），全部进 CI；只剩 thirdparty_claims
    # 依赖 eval/claims/claims.json（公开仓无此输入），仍只在内部全仓跑。
    INTERNAL_ONLY = ("thirdparty_claims",)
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

    # 7d. 上下文预算（第 0 期 C2）：常驻文本每轮全量注入，超限即红。
    # 预算按 2026-12-25 现状计量后留约 20% 余量：SKILL 9,274B / bootstrap 1,020B /
    # 模板最大单份 6,222B、总 16,325B。涨过预算说明纪律在膨胀，先删后加。
    def budget_record(name: str, path: Path, limit: int, hint: str) -> None:
        size = path.stat().st_size if path.is_file() else -1
        record(name, 0 <= size <= limit,
               f"{path.relative_to(TOOL)} {size}B / 预算 {limit}B"
               + (f"，超 {size - limit}B；{hint}" if size > limit else ""))

    budget_record("预算：SKILL.md 常驻 ≤11000B", repo_skill, 11000,
                  "删重复纪律或把细节挪进模板/文档，SKILL 只留触发后必读")
    budget_record("预算：bootstrap ≤1600B", boot, 1600,
                  "全局提醒只留入口与硬规则，细节进 SKILL")
    tpl_files = sorted((TOOL / "templates").glob("*.md"))
    over_tpl = [f"{f.name} {f.stat().st_size}B" for f in tpl_files if f.stat().st_size > 8000]
    record("预算：模板单份 ≤8000B", not over_tpl,
           "超限：" + "、".join(over_tpl) + "；拆注释或删占位说明" if over_tpl
           else f"max={max(f.stat().st_size for f in tpl_files)}B")
    tpl_total = sum(f.stat().st_size for f in tpl_files)
    record("预算：模板总 ≤20000B", tpl_total <= 20000,
           f"total={tpl_total}B / 预算 20000B"
           + (f"，超 {tpl_total - 20000}B；先瘦身 01.5 模板" if tpl_total > 20000 else ""))
    m_excerpt = re.search(r"(?m)^MAX_EXCERPT\s*=\s*(\d+)", hook_src)
    record("预算：钩子注入摘录上限 ≤8000 字",
           bool(m_excerpt) and int(m_excerpt.group(1)) <= 8000,
           f"MAX_EXCERPT={m_excerpt.group(1) if m_excerpt else '?'}；调大须同步改本预算并说明理由")
    trim_caps = [int(x) for x in re.findall(r"_trim_lines\([^)]*,\s*(\d+)\)", src)]
    record("预算：简报卡分段行数上限 ≤12",
           bool(trim_caps) and max(trim_caps) <= 12,
           f"caps={trim_caps}；简报是给用户看的卡片，不是全文转储")

    # 7e. 静默失效最小集（第 0 期 C2）：装了但永不触发的东西在这里拦
    fm = skill.split("---")[1] if skill.count("---") >= 2 else ""
    m_name = re.search(r"(?m)^name:\s*(\S+)", fm)
    record("静默失效：SKILL frontmatter name 与目录一致",
           bool(m_name) and m_name.group(1) == repo_skill.parent.name,
           f"name={m_name.group(1) if m_name else '?'} dir={repo_skill.parent.name}；"
           "不一致会被宿主静默丢弃")
    record("静默失效：SKILL description 含触发词",
           "用 orion 跑" in fm and "orionwarden" in fm,
           "description 必须含「用 orion 跑」与 orionwarden，否则永不触发")
    ref_missing = []
    for doc in [repo_skill, repo_cmd, *tpl_files]:
        for ref in re.findall(r"\{\{TOOL\}\}/([\w./-]+\.py)|(?<![\w/])(scripts/[\w./-]+\.py)",
                              read(doc)):
            rel = ref[0] or ref[1]
            if rel and not (TOOL / rel).is_file():
                ref_missing.append(f"{doc.name}→{rel}")
    record("静默失效：SKILL/模板引用的脚本路径存在", not ref_missing,
           "缺失：" + "、".join(ref_missing) if ref_missing else "引用完整")
    record("静默失效：command 指向 SKILL 副本",
           "skills/orionwarden/SKILL.md" in cmd, "commands/orion.md 必须指回技能文件")

    # 8. A/B 统计脚本（合成夹具只验证算法，不作为效果证据）
    fixture = TOOL / "eval" / "_synthetic_fixture.csv"
    record("A/B：合成夹具命名标注 synthetic", "synthetic" in fixture.name.lower(), fixture.name)
    if not fixture.is_file():
        record("A/B：合成夹具不在公开仓，跳过（内部全仓跑）", True, "skipped")
    try:
        if not fixture.is_file():
            raise FileNotFoundError("synthetic fixture absent (public repo)")
        res = ab_stats.analyze(ab_stats.load(str(fixture)))
        record("A/B：6 对样本可算", res["n_pairs"] == 6, f"n={res['n_pairs']}")
        record("A/B：orion 返工轮数改善为正", res["delta"]["rounds"]["mean_improvement"] > 0,
               str(res["delta"]["rounds"]))
        record("A/B：符号检验 p 值有效",
               0 <= res["delta"]["rounds"]["p_two_sided"] <= 1,
               f"p={res['delta']['rounds']['p_two_sided']}")
    except FileNotFoundError:
        pass  # 公开仓无合成夹具，上面已记录跳过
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
