#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实批次语料适配器（只读）。

用途：把 orionwarden 之外的真实批次（如 `D:\<生产项目>\_demands` 的 B-*）
归一化成 evolve 可用的证据：
- 05 预测-实测表里的真偏差（排除“无偏差/预期内/已解释/已自纠/等价方式”）；
- 06 验收里的失败/缺陷/返工/未通过；
- 07 的 EX 教训 ID；
- 可选 _gate_report.json 的规则命中。

纪律：
- 只读，不写任何外部根；
- 每条 incident 带 batch/file/line/text/类别，可复核；
- 检测器命中只做“关键词/表格行”级别，不做语义判断；候选必须双向验证。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# 真偏差排除词：出现这些说明是预期内/已解释，不应当作事故
FALSE_DEVIATION = ("无偏差", "预期内", "已解释", "已自纠", "等价方式", "预期变更",
                   "已知", "已登记", "已复核", "不影响", "非本批所致")
# 真事故信号
TRUE_SIGNAL = ("失败", "未达", "未完成", "缺结论", "误报", "不一致", "超时",
               "阻塞", "错误", "回滚", "异常", "偏差", "未通过", "缺陷", "返工")

# 类别：用于聚类与候选规则。每条是 (类别, 关键词, 缓解词)
CATEGORIES = [
    ("cwd_path", ("相对路径", "工作目录", "cwd", "当前目录"), ("绝对路径", "全路径")),
    ("old_log_line", ("旧行", "旧 Done", "pgrep", "自身命令", "时间戳"), ("晚于", "ActiveEnter", "时间戳")),
    ("count_mismatch", ("预期", "计数", "数量", "条数", "tar"), ("例外", "排除", "无数据", "纯 API")),
    ("tool_noise", ("argv", "usage", "argparse", "噪声"), ("已知", "登记", "备查")),
    ("service_state", ("is-active", "failed", "inactive", "状态词"), ("failed", "inactive")),
    ("whitelist_identity", ("uuid", "白名单", "whitelist", "source"), ("逐字符", "一致", "校验")),
    ("backup_integrity", ("备份", "md5", "sha256", "sha"), ("一致", "校验", "双端")),
    ("evidence_missing", ("未取到", "缺结论", "未完成", "未验证"), ("已补", "已复核")),
]

# 候选规则模板：只对“有真实事故、且有明确缓解词”的类别生成候选
CANDIDATE_RULES = {
    "cwd_path": {
        "rule": "pl.incident.cwd_path", "board": "05", "file": "05_方案与预验证.md",
        "type": "table_row", "keywords": ["相对路径", "工作目录", "cwd"],
        "absent": ["绝对路径", "全路径"],
        "desc": "05 验证命令不得依赖相对路径/cwd（真实事故：B-506 相对路径找不到脚本）",
    },
    "old_log_line": {
        "rule": "pl.incident.old_log_line", "board": "05", "file": "05_方案与预验证.md",
        "type": "table_row", "keywords": ["Done (", "pgrep", "旧行"],
        "absent": ["ActiveEnter", "时间戳", "晚于"],
        "desc": "重启/进程验证必须绑定时间戳或 ActiveEnter，不得命中旧行/自身（B-129/B-133）",
    },
    "count_mismatch": {
        "rule": "pl.incident.count_mismatch", "board": "05", "file": "05_方案与预验证.md",
        "type": "table_row", "keywords": ["预期", "计数", "数量", "条数"],
        "absent": ["例外", "排除", "无数据", "纯 API"],
        "desc": "数量类预测必须写清排除项/无数据例外（B-129/B-133 的 17 vs 18）",
    },
    "tool_noise": {
        "rule": "ev.incident.tool_noise", "board": "03", "file": "03_定位证据.md",
        "type": "keyword", "keywords": ["argv", "argparse", "usage", "噪声"],
        "absent": ["已知", "登记", "备查"],
        "desc": "工具输出噪声必须在证据里登记，不得当作失败/成功（B-503）",
    },
}


# 第 1 期 B2：类别与候选模板外置为数据文件 corpus_templates.json（可扩展新类别，
# 不必改代码）；文件缺失/损坏/结构非法时优雅降级回上面的内置定义，行为不变。
TEMPLATES_FILE = Path(__file__).resolve().parent / "corpus_templates.json"


def _load_templates(path: "Path | None" = None) -> dict | None:
    try:
        data = json.loads((path or TEMPLATES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cats = data.get("categories")
    rules = data.get("candidate_rules")
    if not isinstance(cats, list) or not isinstance(rules, dict) or not rules:
        return None
    for c in cats:
        if not (isinstance(c, dict) and c.get("name")
                and isinstance(c.get("keywords"), list)):
            return None
    for tpl in rules.values():
        if not (isinstance(tpl, dict) and tpl.get("rule") and tpl.get("board")
                and tpl.get("file") and isinstance(tpl.get("keywords"), list)):
            return None
    return data


def categories(path: "Path | None" = None) -> list[tuple[str, tuple, tuple]]:
    data = _load_templates(path)
    if data is None:
        return list(CATEGORIES)
    return [(str(c["name"]), tuple(c.get("keywords") or ()),
             tuple(c.get("absent") or ())) for c in data["categories"]]


def candidate_rules(path: "Path | None" = None) -> dict:
    data = _load_templates(path)
    if data is None:
        return {k: dict(v) for k, v in CANDIDATE_RULES.items()}
    return data["candidate_rules"]


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def table_rows(text: str):
    """逐行解析 markdown 表：返回 (line_no, cells)，跳过表头分隔行。"""
    header = None
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s.startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not cells:
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if header is None:
            header = cells
            continue
        yield i, header, cells


def classify_incident(text: str) -> list[str]:
    low = text.lower()
    cats = []
    for name, kws, _abs in categories():
        if any(k.lower() in low for k in kws):
            cats.append(name)
    return cats or ["other"]


def _is_true_deviation(text: str) -> bool:
    if any(w in text for w in FALSE_DEVIATION):
        return False
    return any(w in text for w in TRUE_SIGNAL)


def extract_deviations(bd: Path, source: str) -> list[dict]:
    """从 05 预测-实测表 + 偏差小节提取真偏差。"""
    path = bd / "05_方案与预验证.md"
    text = read_text(path)
    if not text:
        return []
    out: list[dict] = []
    for line_no, header, cells in table_rows(text):
        joined = " | ".join(cells)
        if not any("偏差" in h for h in header) and not any(
                w in joined for w in ("偏差", "实测")):
            continue
        # 只取最后一列（偏差判定/偏差）或含“偏差”的列
        dev_idx = None
        for i, h in enumerate(header):
            if "偏差" in h:
                dev_idx = i
                break
        dev = cells[dev_idx] if dev_idx is not None and dev_idx < len(cells) else (cells[-1] if cells else "")
        if not dev or dev in ("偏差", "偏差判定", "偏差说明"):
            continue
        if not _is_true_deviation(dev):
            # 有些批把真事故写在“实测”列，偏差列写“无偏差”；再看实测列
            mi = next((i for i, h in enumerate(header) if "实测" in h), None)
            actual = cells[mi] if mi is not None and mi < len(cells) else ""
            if not _is_true_deviation(actual):
                continue
            dev = actual
        out.append({"source": source, "batch": bd.name, "file": path.name,
                    "line": line_no, "kind": "deviation", "text": joined[:600],
                    "deviation": dev[:300], "categories": classify_incident(joined)})
    # 05 的“## 偏差”小节 bullet
    in_dev = False
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if re.match(r"^##+\s*偏差", s):
            in_dev = True
            continue
        if in_dev and s.startswith("#"):
            in_dev = False
        if in_dev and (s.startswith("-") or s.startswith("*")):
            if _is_true_deviation(s):
                out.append({"source": source, "batch": bd.name, "file": path.name,
                            "line": i, "kind": "deviation", "text": s[:600],
                            "deviation": s[:300], "categories": classify_incident(s)})
    # 去重（同批同行同文本）
    seen = set()
    uniq = []
    for x in out:
        key = (x["batch"], x["file"], x["line"], x["text"][:80])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(x)
    return uniq


def extract_defects(bd: Path, source: str) -> list[dict]:
    path = bd / "06_验收与销账.md"
    text = read_text(path)
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if any(w in s for w in ("偏差", "失败", "未通过", "缺陷", "返工", "事故")):
            if _is_true_deviation(s):
                out.append({"source": source, "batch": bd.name, "file": path.name,
                            "line": i, "kind": "acceptance_defect", "text": s[:600],
                            "deviation": s[:300], "categories": classify_incident(s)})
    return out


def _lesson_field(bullet: str, key: str) -> str:
    m = re.search(rf"{key}\s*[:：]\s*([^|]*)", bullet)
    return m.group(1).strip() if m else ""


def extract_lessons(bd: Path, source: str) -> list[dict]:
    """提取 07 教训正文（第 1 期 B1：不再只取 EX ID，evolve 可消费 lesson 全文）。"""
    path = bd / "07_经验回流.md"
    text = read_text(path)
    if not text:
        return []
    bullets: list[tuple[int, str]] = []
    current: list[str] | None = None
    start = 1
    in_lessons = False
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if re.match(r"^##+\s", s):
            in_lessons = bool(re.search(r"本批教训|教训", s))
            if current:
                bullets.append((start, "\n".join(current)))
                current = None
            continue
        if not in_lessons:
            continue
        if re.match(r"^[-*]\s+\S", s):
            if current:
                bullets.append((start, "\n".join(current)))
            current, start = [s], i
        elif current is not None and s:
            current.append(s)
    if current:
        bullets.append((start, "\n".join(current)))
    out = []
    for line_no, bullet in bullets:
        if len(_lesson_field(bullet, "现象")) < 4 and not _lesson_field(bullet, "lesson"):
            continue
        ids = sorted(set(re.findall(r"EX-\d{8}-\d{2}", bullet)))
        out.append({"source": source, "batch": bd.name, "file": path.name,
                    "line": line_no, "kind": "lesson",
                    "text": bullet[:1200], "deviation": "",
                    "ex_ids": ids,
                    "cue": _lesson_field(bullet, "cue"),
                    "lesson": _lesson_field(bullet, "lesson"),
                    "evidence": _lesson_field(bullet, "evidence"),
                    "confidence": _lesson_field(bullet, "confidence"),
                    "domains": [d.strip() for d in
                                re.split(r"[,，/、\s]+", _lesson_field(bullet, "领域"))
                                if d.strip()],
                    "categories": ["lesson"]})
    if not out:
        ids = sorted(set(re.findall(r"EX-\d{8}-\d{2}", text)))
        if ids:  # 旧格式只有 ID：保留兼容条目
            out.append({"source": source, "batch": bd.name, "file": path.name,
                        "line": 1, "kind": "lesson", "text": "、".join(ids),
                        "deviation": "", "ex_ids": ids, "categories": ["lesson"]})
    return out


def is_eval_batch(bd: Path) -> bool:
    """评测批次隔离（第 2 期 D3）：_batch.json 标 eval，或批次名 EVAL- 前缀。
    评测批次不进经验索引、不喂 evolve，防止基准泄漏。"""
    if bd.name.startswith("EVAL-"):
        return True
    try:
        meta = json.loads((bd / "_batch.json").read_text(encoding="utf-8"))
        return bool(isinstance(meta, dict) and meta.get("eval"))
    except (OSError, ValueError):
        return False


def extract_probe_deviations(bd: Path, source: str) -> list[dict]:
    """探针预测-实测偏差（第 2 期 A1）：_probe_deviations.jsonl → incident。"""
    out: list[dict] = []
    path = bd / "_probe_deviations.jsonl"
    if not path.is_file():
        return out
    for i, line in enumerate(read_text(path).splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or not r.get("deviation"):
            continue
        text = (f"探针候选 {r.get('candidate', '?')}：预测「{r.get('prediction', '')}」"
                f"实测「{r.get('measured', '')}」偏差「{r.get('deviation', '')}」")
        out.append({"source": source, "batch": bd.name, "file": path.name,
                    "line": i, "kind": "probe_deviation", "text": text[:600],
                    "deviation": str(r.get("deviation"))[:300],
                    "categories": classify_incident(text)})
    return out


def trajectory_summary(bd: Path) -> dict:
    """统一轨迹摘要（第 2 期 B4）：事件计数 + 失败事件，供 evolve 消费。
    trajectory_core 缺失时降级为空摘要，不造假。"""
    try:
        import trajectory_core
    except Exception:  # noqa: BLE001
        return {}
    try:
        events, missing = trajectory_core.collect(bd)
        summary = trajectory_core.summarize(events)
        summary["missing_sources"] = missing
        return summary
    except Exception:  # noqa: BLE001
        return {}


def scan(corpus_root: Path, tool_root: Path | None = None, limit: int = 0) -> dict:
    """扫描一个外部根的 _demands；只读。limit>0 时只取最后 N 批。"""
    base = corpus_root / "_demands"
    if not base.is_dir():
        return {"root": str(corpus_root), "batches": [], "incidents": [],
                "clean_batches": [], "errors": [f"缺少 _demands：{base}"]}
    dirs = sorted([d for d in base.iterdir() if d.is_dir() and not d.name.startswith("_")],
                  key=lambda p: p.name)
    if limit and limit > 0:
        dirs = dirs[-limit:]
    batches, incidents = [], []
    errors = []
    for bd in dirs:
        if tool_root is not None and bd.resolve() == (tool_root / "_demands" / bd.name).resolve():
            continue  # 本仓批次由本地 classify 处理，避免重复
        if is_eval_batch(bd):
            continue  # D3 隔离：评测批次不喂 evolve
        source = "external"
        inc = (extract_deviations(bd, source) + extract_defects(bd, source)
               + extract_lessons(bd, source) + extract_probe_deviations(bd, source))
        batches.append({"batch": bd.name, "source": source, "path": str(bd),
                        "incident_count": len(inc),
                        "trajectory": trajectory_summary(bd)})
        incidents.extend(inc)
    clean = [b["batch"] for b in batches if b["incident_count"] == 0]
    return {"root": str(corpus_root), "batches": batches, "incidents": incidents,
            "clean_batches": clean, "errors": errors}


def detector_hit(text: str, det: dict) -> bool:
    """通用检测器：keyword（全文）或 table_row（逐行）。"""
    kws = [str(k) for k in (det.get("keywords") or [])]
    absent = [str(a) for a in (det.get("absent") or [])]
    if not kws:
        return False
    if det.get("type") == "table_row":
        for _line, _header, cells in table_rows(text):
            joined = " | ".join(cells)
            if any(k.lower() in joined.lower() for k in kws) and \
                    not any(a.lower() in joined.lower() for a in absent):
                return True
        return False
    low = text.lower()
    return any(k.lower() in low for k in kws) and not any(a.lower() in low for a in absent)


def validate_detector(corpus: dict, det: dict) -> dict:
    """双向验证：命中批 vs 干净批；返回 hits/clean_hits 与证据批次。"""
    batches = {b["batch"]: b for b in corpus.get("batches") or []}
    clean = set(corpus.get("clean_batches") or [])
    hits, clean_hits = [], []
    for name, b in batches.items():
        bd = Path(str(b.get("path") or ""))
        if not bd.is_dir():
            continue
        text = read_text(bd / str(det.get("file") or ""))
        if detector_hit(text, det):
            hits.append(name)
            if name in clean:
                clean_hits.append(name)
    return {"hits": sorted(hits), "clean_hits": sorted(clean_hits),
            "hit_count": len(hits), "clean_hit_count": len(clean_hits)}
