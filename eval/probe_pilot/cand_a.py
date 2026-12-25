# 候选 A：Counter 一次遍历统计词频，写 out.txt
from collections import Counter
from pathlib import Path

words = Path("input.txt").read_text(encoding="utf-8").split()
counts = Counter(words)
Path("out.txt").write_text(
    "\n".join(f"{w}={counts[w]}" for w in sorted(counts)) + "\n",
    encoding="utf-8")
print(f"A done kinds={len(counts)}")
