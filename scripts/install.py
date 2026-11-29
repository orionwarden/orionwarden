#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden 接入层安装器：skill + command（+ 可选 hooks）。

用法：
  python scripts/install.py                 # 安装到 ~/.zcode（会备份 config.json）
  python scripts/install.py --dry-run       # 只打印，不写
  python scripts/install.py --no-hooks      # 只装 skill/command
  python scripts/install.py --python <解释器路径>
  python scripts/install.py --uninstall     # 卸载（skill/command 仅在内容与仓库一致时删除）
  python scripts/install.py --home <目录>   # 换根目录（测试/多环境）

纪律：不覆盖用户改过的 skill/command（除非 --force）；hooks 的备份/幂等由 hooks_admin 负责。
"""

from __future__ import annotations

import argparse
import shutil
import sys
from argparse import Namespace
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hooks_admin  # noqa: E402

SKILL_SRC = TOOL / "skills" / "orionwarden" / "SKILL.md"
CMD_SRC = TOOL / "commands" / "orion.md"
HOOK_SRC = TOOL / "hooks" / "orionwarden_hook.py"


def render_text(text: str) -> str:
    """把仓库模板里的 {{TOOL}} 替换成本机工具根（skill/command 可移植）。"""
    return text.replace("{{TOOL}}", str(TOOL))


def _same(dst: Path, src: Path, render: bool) -> bool:
    try:
        if render:
            return dst.read_text(encoding="utf-8") == render_text(src.read_text(encoding="utf-8"))
        return dst.read_bytes() == src.read_bytes()
    except OSError:
        return False


def _copy(src: Path, dst: Path, dry: bool, force: bool, render: bool = False) -> bool:
    if not src.is_file():
        print(f"MISSING {src}")
        return False
    if dst.exists() and not force:
        if _same(dst, src, render):
            print(f"UNCHANGED {dst}")
            return True
        print(f"SKIP（已存在且内容不同；用 --force 覆盖）: {dst}")
        return True
    if dry:
        print(f"WOULD_COPY {src} -> {dst}" + ("（render {{TOOL}}）" if render else ""))
        return True
    dst.parent.mkdir(parents=True, exist_ok=True)
    if render:
        dst.write_text(render_text(src.read_text(encoding="utf-8")), encoding="utf-8")
    else:
        shutil.copy2(src, dst)
    print(f"COPIED {dst}")
    return True


def _remove(dst: Path, src: Path, dry: bool, force: bool, render: bool = False) -> bool:
    if not dst.exists():
        print(f"ABSENT {dst}")
        return True
    if not force and src.is_file() and not _same(dst, src, render):
        print(f"SKIP（本地内容与仓库不同，拒绝删除；用 --force）: {dst}")
        return True
    if dry:
        print(f"WOULD_REMOVE {dst}")
        return True
    dst.unlink()
    print(f"REMOVED {dst}")
    return True


def _hooks(args, home: Path, install: bool) -> bool:
    cfg = home / "cli" / "config.json"
    if args.dry_run:
        print(f"WOULD_{'INSTALL' if install else 'UNINSTALL'}_HOOKS config={cfg} "
              f"python={args.python or sys.executable}")
        return True
    ns = Namespace(config=str(cfg), python=str(args.python or sys.executable),
                   hook=str(HOOK_SRC), remove_legacy=False)
    rc = hooks_admin.cmd_install(ns) if install else hooks_admin.cmd_uninstall(ns)
    return rc == 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="orionwarden 接入层安装器")
    ap.add_argument("--home", default=str(Path.home() / ".zcode"), help="宿主配置根（默认 ~/.zcode）")
    ap.add_argument("--python", default=None, help="钩子使用的解释器路径（默认当前解释器）")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写入")
    ap.add_argument("--force", action="store_true", help="覆盖/删除本地修改过的文件")
    ap.add_argument("--no-hooks", action="store_true", help="不安装/卸载 hooks")
    ap.add_argument("--uninstall", action="store_true", help="卸载")
    args = ap.parse_args(argv)

    home = Path(args.home).expanduser()
    skill_dst = home / "skills" / "orionwarden" / "SKILL.md"
    cmd_dst = home / "commands" / "orion.md"

    print(f"orionwarden install · home={home} · dry_run={args.dry_run} · uninstall={args.uninstall}")
    if args.uninstall:
        ok = _remove(skill_dst, SKILL_SRC, args.dry_run, args.force, render=True)
        ok = _remove(cmd_dst, CMD_SRC, args.dry_run, args.force, render=True) and ok
        if not args.no_hooks:
            ok = _hooks(args, home, install=False) and ok
    else:
        ok = _copy(SKILL_SRC, skill_dst, args.dry_run, args.force, render=True)
        ok = _copy(CMD_SRC, cmd_dst, args.dry_run, args.force, render=True) and ok
        if not args.no_hooks:
            ok = _hooks(args, home, install=True) and ok
    print("RESULT", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
