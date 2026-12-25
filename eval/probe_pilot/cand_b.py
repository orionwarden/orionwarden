# 候选 B：逐词 count 扫描统计词频（O(n*k)），写 out.txt
from pathlib import Path

words = Path("input.txt").read_text(encoding="utf-8").split()
lines = [f"{w}={words.count(w)}" for w in sorted(set(words))]
Path("out.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"B done kinds={len(lines)}")
