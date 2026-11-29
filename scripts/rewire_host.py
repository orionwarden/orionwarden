#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 orionwarden 的宿主接线从旧根改到新根：hooks / skill / command / registry。

纪律：
- 先备份（~/.orionwarden/migration-backups/<ts>/），再原子写；
- 只替换旧根前缀，不动业务配置；
- 幂等：旧根 0 命中时仍可 verify；
- --restore-latest 可回滚最近一次重接；
- 不触碰生产目录。

用法：
  python scripts/rewire_host.py --old-root "E:/<旧根>/orionwarden" --new-root "E:/orionwarden" --verify
  python scripts/rewire_host.py --old-root ... --new-root ... --apply
  python scripts/rewire_host.py --restore-latest --home "%USERPROFILE%/.zcode"
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path


def variants(root: Path) -> list[str]:
    s = str(root)
    return sorted({s, s.replace("\\", "/"), s.replace("/", "\\")}, key=len, reverse=True)


def replace_obj(o, olds: list[str], new: str):
    if isinstance(o, str):
        for old in olds:
            o = o.replace(old, new)
        return o
    if isinstance(o, list):
        return [replace_obj(x, olds, new) for x in o]
    if isinstance(o, dict):
        return {k: replace_obj(v, olds, new) for k, v in o.items()}
    return o


def count_obj(o, needles: list[str]) -> int:
    if isinstance(o, str):
        return sum(o.count(n) for n in needles)
    if isinstance(o, list):
        return sum(count_obj(x, needles) for x in o)
    if isinstance(o, dict):
        return sum(count_obj(v, needles) for v in o.values())
    return 0


def count_text(path: Path, needles: list[str]) -> int:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return 0
    return sum(text.count(n) for n in needles)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-orionwarden")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def targets(home: Path, registry: Path, new_root: Path) -> dict[str, Path]:
    return {
        "config": home / "cli" / "config.json",
        "skill": home / "skills" / "orionwarden" / "SKILL.md",
        "command": home / "commands" / "orion.md",
        "registry": registry,
        "repo_skill": new_root / "skills" / "orionwarden" / "SKILL.md",
        "repo_command": new_root / "commands" / "orion.md",
    }


def backup(targets_map: dict[str, Path], backup_root: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bdir = backup_root / ts
    bdir.mkdir(parents=True, exist_ok=False)
    saved = {}
    for name, path in targets_map.items():
        if path.is_file():
            shutil.copy2(path, bdir / f"{name}{path.suffix or '.txt'}")
            saved[name] = {"target": str(path), "backup": f"{name}{path.suffix or '.txt'}"}
    atomic_write_json(bdir / "targets.json", saved)
    return bdir


def restore_latest(backup_root: Path) -> int:
    if not backup_root.is_dir():
        print(f"FAIL 无备份目录：{backup_root}", file=sys.stderr)
        return 2
    dirs = sorted([d for d in backup_root.iterdir() if d.is_dir()])
    if not dirs:
        print("FAIL 无备份", file=sys.stderr)
        return 2
    latest = dirs[-1]
    saved = load_json(latest / "targets.json")
    for name, info in saved.items():
        src = latest / info["backup"]
        dst = Path(info["target"])
        if not src.is_file():
            print(f"SKIP 备份缺失 {name}: {src}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"RESTORED {dst}")
    print(f"RESULT OK（回滚自 {latest}）")
    return 0


def count_hooks(config_obj, new_root: Path) -> int:
    events = 0
    data = (config_obj or {}).get("hooks", {}).get("events", {})
    if not isinstance(data, dict):
        return 0
    for ev, blocks in data.items():
        for block in blocks if isinstance(blocks, list) else []:
            for h in (block.get("hooks") or []) if isinstance(block, dict) else []:
                args = h.get("args") or []
                if any(str(new_root) in str(a) for a in args) and "orionwarden_hook.py" in " ".join(map(str, args)):
                    events += 1
                    break
    return events


def verify(tmap: dict[str, Path], olds: list[str], new_root: Path) -> dict:
    cfg_path = tmap["config"]
    cfg = load_json(cfg_path) if cfg_path.is_file() else {}
    skill = tmap["skill"]
    cmd = tmap["command"]
    reg = tmap["registry"]
    reg_obj = load_json(reg) if reg.is_file() else {}
    report = {
        "config_old_hits": count_obj(cfg, olds),
        "config_new_hits": count_obj(cfg, [str(new_root)]),
        "skill_old_hits": count_text(skill, olds),
        "skill_new_hits": count_text(skill, [str(new_root)]),
        "command_old_hits": count_text(cmd, olds),
        "command_new_hits": count_text(cmd, [str(new_root)]),
        "registry_old_hits": count_obj(reg_obj, olds),
        "registry_new_hits": count_obj(reg_obj, [str(new_root)]),
        "repo_skill_old_hits": count_text(tmap["repo_skill"], olds),
        "repo_skill_new_hits": count_text(tmap["repo_skill"], [str(new_root)]),
        "repo_command_old_hits": count_text(tmap["repo_command"], olds),
        "repo_command_new_hits": count_text(tmap["repo_command"], [str(new_root)]),
        "hooks_new_path": count_hooks(cfg, new_root),
        "active": (new_root / ".orionwarden" / "active").read_text(encoding="utf-8").strip()
        if (new_root / ".orionwarden" / "active").is_file() else "",
    }
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="orionwarden 宿主接线迁移")
    ap.add_argument("--old-root", default="", help="旧根（apply/verify 必填）")
    ap.add_argument("--new-root", default="", help="新根（apply/verify 必填）")
    ap.add_argument("--home", default=str(Path.home() / ".zcode"))
    ap.add_argument("--registry", default=str(Path.home() / ".orionwarden" / "registry.json"))
    ap.add_argument("--backup-root", default=str(Path.home() / ".orionwarden" / "migration-backups"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--restore-latest", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    home = Path(args.home).expanduser().resolve()
    registry = Path(args.registry).expanduser().resolve()
    backup_root = Path(args.backup_root).expanduser().resolve()

    if args.restore_latest:
        return restore_latest(backup_root)

    if not args.old_root or not args.new_root:
        print("FAIL 需要 --old-root 与 --new-root", file=sys.stderr)
        return 2
    old_root = Path(args.old_root).expanduser().resolve()
    new_root = Path(args.new_root).expanduser().resolve()
    olds = variants(old_root)
    tmap = targets(home, registry, new_root)

    missing = [str(p) for p in (tmap["config"], tmap["skill"], tmap["command"], tmap["registry"]) if not p.is_file()]
    if missing:
        print(f"WARN 目标缺失（跳过）：{missing}", file=sys.stderr)

    pre = verify(tmap, olds, new_root)
    if args.verify and not args.apply:
        print("VERIFY")
        print(json.dumps(pre, ensure_ascii=False, indent=2))
        ok = pre["config_old_hits"] == 0 and pre["skill_old_hits"] == 0 \
            and pre["command_old_hits"] == 0 and pre["registry_old_hits"] == 0 \
            and pre["hooks_new_path"] >= 6
        print("RESULT", "OK" if ok else "FAILED")
        return 0 if ok else 1

    if not args.apply:
        print("DRY-RUN（加 --apply 才写）")
        print(json.dumps(pre, ensure_ascii=False, indent=2))
        return 0

    bdir = backup(tmap, backup_root)
    print(f"BACKUP {bdir}")

    if tmap["config"].is_file():
        cfg = replace_obj(load_json(tmap["config"]), olds, str(new_root))
        atomic_write_json(tmap["config"], cfg)
        print(f"REWIRED config：{tmap['config']}")
    for name in ("skill", "command", "repo_skill", "repo_command"):
        path = tmap[name]
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            for old in olds:
                text = text.replace(old, str(new_root))
            atomic_write_text(path, text)
            print(f"REWIRED {name}：{path}")

    if tmap["registry"].is_file():
        reg = load_json(tmap["registry"])
        entries = reg.get("entries") if isinstance(reg, dict) else None
        if isinstance(entries, list):
            for e in entries:
                if not isinstance(e, dict):
                    continue
                for key in ("root", "cwd"):
                    val = e.get(key)
                    if not isinstance(val, str):
                        continue
                    for old in olds:
                        if val == old or val.startswith(old + "\\") or val.startswith(old + "/"):
                            e[key] = str(new_root) + val[len(old):]
                            break
        atomic_write_json(tmap["registry"], reg)
        print(f"REWIRED registry：{tmap['registry']}")

    active_batch = ""
    old_active = old_root / ".orionwarden" / "active"
    if old_active.is_file():
        active_batch = old_active.read_text(encoding="utf-8").strip()
    if active_batch:
        (new_root / ".orionwarden").mkdir(parents=True, exist_ok=True)
        atomic_write_text(new_root / ".orionwarden" / "active", active_batch + "\n")
        print(f"ACTIVE {active_batch} -> {new_root / '.orionwarden' / 'active'}")

    post = verify(tmap, olds, new_root)
    ok = post["config_old_hits"] == 0 and post["skill_old_hits"] == 0 \
        and post["command_old_hits"] == 0 and post["registry_old_hits"] == 0 \
        and post["repo_skill_old_hits"] == 0 and post["repo_command_old_hits"] == 0 \
        and post["hooks_new_path"] >= 6 and post["active"] == active_batch
    print(json.dumps(post, ensure_ascii=False, indent=2))
    print("RESULT", "OK" if ok else "FAILED（可用 --restore-latest 回滚）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
