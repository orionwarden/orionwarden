# -*- coding: utf-8 -*-
"""hooks_admin 安装/卸载逻辑测试（沙箱配置，进程内调用，不碰真实配置）。"""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL / "scripts"))
import hooks_admin as ha  # noqa: E402

CFG = TOOL / "_sandbox" / "hooks_admin_test.json"
SEED = {
    "hooks": {
        "enabled": True,
        "events": {
            "PreToolUse": [
                {"hooks": [{"type": "process", "command": "python", "args": ["D:\\legacy-old\\hook_entry.py"]}]}
            ]
        },
    },
    "keep": "me",
}


def ns(remove: bool = False) -> Namespace:
    return Namespace(config=str(CFG), hook=None, python=None, remove_legacy=remove)


def counts() -> tuple[int, int]:
    data = json.loads(CFG.read_text(encoding="utf-8"))
    events = data.get("hooks", {}).get("events", {})
    ours = sum(1 for gs in events.values() for g in gs for h in (g.get("hooks") or [])
               if any("orionwarden_hook.py" in str(x) for x in (h.get("args") or [])))
    legacy = sum(1 for gs in events.values() for g in gs for h in (g.get("hooks") or [])
                 if any("hook_entry.py" in str(x) and "orionwarden" not in str(x) for x in (h.get("args") or [])))
    return ours, legacy


def main() -> int:
    CFG.write_text(json.dumps(SEED, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rc = ha.cmd_install(ns(remove=True))
    ours, legacy = counts()
    ok1 = rc == 0 and ours == 6 and legacy == 0
    print(f"[{'PASS' if ok1 else 'FAIL'}] install --remove-legacy: ours={ours} legacy={legacy}")

    rc = ha.cmd_install(ns(remove=True))
    ours2, legacy2 = counts()
    ok2 = rc == 0 and ours2 == 6 and legacy2 == 0
    print(f"[{'PASS' if ok2 else 'FAIL'}] 幂等重装: ours={ours2} legacy={legacy2}")

    rc = ha.cmd_uninstall(ns())
    ours3, legacy3 = counts()
    data = json.loads(CFG.read_text(encoding="utf-8"))
    ok3 = rc == 0 and ours3 == 0 and data.get("keep") == "me"
    print(f"[{'PASS' if ok3 else 'FAIL'}] uninstall: ours={ours3}，其它配置保留={data.get('keep') == 'me'}")

    passed = sum(1 for x in (ok1, ok2, ok3) if x)
    print(f"\n结果：{passed}/3 断言通过")
    return 0 if passed == 3 else 1


if __name__ == "__main__":
    sys.exit(main())
