#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orionwarden 钩子安装/卸载/校验（发布用）。

用法（**改全局配置前请完全退出 ZCode**）：
  python scripts/hooks_admin.py install [--remove-legacy] [--config PATH]
  python scripts/hooks_admin.py uninstall [--config PATH]
  python scripts/hooks_admin.py verify [--config PATH]

特性：备份、幂等、只增删 hooks 数组、原子写；不修改其它配置。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

EVENTS = ["PreToolUse", "PostToolUse", "PostToolUseFailure", "SessionStart", "UserPromptSubmit", "Stop"]
DEFAULT_CONFIG = Path.home() / ".zcode" / "cli" / "config.json"
try:  # 第 3 期 C1：宿主规格为单一事实源（hosts/zcode.json），缺失时用上面硬编码兜底
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import host_surface as _hs  # noqa: E402
    _zcode = _hs.load_host_specs().get("zcode") or {}
    if _zcode.get("hook_events"):
        EVENTS = list(_zcode["hook_events"]) + \
            [e for e in EVENTS if e not in _zcode["hook_events"]]
    if _zcode.get("config_root") and _zcode.get("hook_config"):
        DEFAULT_CONFIG = Path(str(_zcode["config_root"])).expanduser() / str(_zcode["hook_config"])
except Exception:  # noqa: BLE001
    pass
DEFAULT_HOOK = Path(__file__).resolve().parents[1] / "hooks" / "orionwarden_hook.py"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, data: dict) -> Path:
    backup = path.with_name(path.name + ".bak.orionwarden-" + datetime.now().strftime("%Y%m%d%H%M%S"))
    shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".orionwarden.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup


def is_ours(item: dict, hook: str) -> bool:
    return hook in [str(x) for x in (item.get("args") or [])]


def is_legacy(item: dict) -> bool:
    joined = " ".join(str(x) for x in (item.get("args") or [])).replace("\\", "/").lower()
    return "hook_entry.py" in joined and "orionwarden" not in joined


def entry(ev: str, hook: str, python: str) -> dict:
    return {
        "hooks": [{
            "type": "process",
            "command": python,
            "args": ["-X", "utf8", "-S", hook, "--event", ev],
            "timeoutMs": 5000,
            "statusMessage": "orionwarden 上下文总线…",
        }]
    }


def cmd_install(args) -> int:
    cfg = Path(args.config)
    hook = str(Path(args.hook or DEFAULT_HOOK).resolve())
    python = str(Path(args.python or sys.executable).resolve())
    data = load(cfg)
    events = data.setdefault("hooks", {}).setdefault("events", {})
    added = []
    for ev in EVENTS:
        arr = events.setdefault(ev, [])
        if not any(is_ours(h, hook) for g in arr for h in (g.get("hooks") or [])):
            arr.append(entry(ev, hook, python))
            added.append(ev)

    removed = 0
    if args.remove_legacy:
        for ev, groups in list(events.items()):
            kept_groups = []
            for group in groups:
                hooks = group.get("hooks") or []
                kept = [h for h in hooks if not is_legacy(h)]
                removed += len(hooks) - len(kept)
                if kept:
                    g = dict(group)
                    g["hooks"] = kept
                    kept_groups.append(g)
            if kept_groups:
                events[ev] = kept_groups
            else:
                events.pop(ev, None)

    if not added and not removed:
        print("NOTHING_TO_DO（已安装且无需移除旧版钩子）")
        return 0
    backup = save(cfg, data)
    print(f"BACKUP {backup}")
    print(f"ADDED {','.join(added) if added else '-'}")
    print(f"REMOVED_LEGACY {removed}")
    print("NEXT：重启 ZCode 生效；生效条件=项目根有 .orionwarden/active。")
    return 0


def cmd_uninstall(args) -> int:
    cfg = Path(args.config)
    hook = str(Path(args.hook or DEFAULT_HOOK).resolve())
    data = load(cfg)
    events = data.get("hooks", {}).get("events", {})
    removed = 0
    for ev, groups in list(events.items()):
        kept_groups = []
        for group in groups:
            hooks = group.get("hooks") or []
            kept = [h for h in hooks if not is_ours(h, hook)]
            removed += len(hooks) - len(kept)
            if kept:
                g = dict(group)
                g["hooks"] = kept
                kept_groups.append(g)
        if kept_groups:
            events[ev] = kept_groups
        else:
            events.pop(ev, None)
    if removed == 0:
        print("NOTHING_TO_REMOVE")
        return 0
    backup = save(cfg, data)
    print(f"BACKUP {backup}")
    print(f"REMOVED_ORIONWARDEN {removed}")
    return 0


def cmd_verify(args) -> int:
    cfg = Path(args.config)
    hook = str(Path(args.hook or DEFAULT_HOOK).resolve())
    data = load(cfg)
    events = data.get("hooks", {}).get("events", {})
    ours = sum(1 for groups in events.values() for g in groups for h in (g.get("hooks") or []) if is_ours(h, hook))
    legacy = sum(1 for groups in events.values() for g in groups for h in (g.get("hooks") or []) if is_legacy(h))
    total = sum(len(g.get("hooks") or []) for groups in events.values() for g in groups)
    print(f"CONFIG {cfg}")
    print(f"JSON_OK events={','.join(sorted(events))}")
    print(f"orionwarden={ours} legacy={legacy} hook_items={total}")
    return 0 if ours == 6 and legacy == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="orionwarden 钩子安装/卸载/校验")
    ap.add_argument("action", choices=["install", "uninstall", "verify"])
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--hook", default=None)
    ap.add_argument("--python", default=None)
    ap.add_argument("--remove-legacy", action="store_true",
                    help="install 时移除旧版全局钩子（hook_entry.py 且非 orionwarden）")
    args = ap.parse_args()
    return {"install": cmd_install, "uninstall": cmd_uninstall, "verify": cmd_verify}[args.action](args)


if __name__ == "__main__":
    sys.exit(main())
