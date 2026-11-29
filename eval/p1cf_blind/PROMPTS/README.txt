P1-C 全量盲评 · 路径提示词

首选（一次跑完 18 行）：
  E:/orionwarden/eval/p1cf_blind/WORKBUDDY-ALL.txt
  把工作区设为 E:/orionwarden/eval/p1cf_blind/package，粘贴全文。
  它按 Q1→Q6 顺序读文件，每任务 3 行，追加写入
  E:/orionwarden/eval/p1cf_blind/scores_workbuddy.csv（已建表头）。

如果模型上下文撑不住或中途停：
  再用 PROMPTS/WORKBUDDY-Q1.txt … WORKBUDDY-Q6.txt，每个 Q 跑一次，
  或 INLINE-Q*-candidate_*.md 单候选。

不要给模型 ~/.orionwarden/p1cf_private/mapping.json；不要上传文件；
不要只发路径不设工作区。
P1-C 全量盲评 · 路径提示词

用途：WorkBuddy / Qoder / 豆包 直接读取本地文件，不再粘贴 100–200KB 正文。

Q1–Q6 各一个文件：WORKBUDDY-Q1.txt … WORKBUDDY-Q6.txt。
每个文件评 3 个候选，输出 3 行 CSV。

WorkBuddy 操作：
1. 打开 WorkBuddy，把工作区/工作目录设为
   E:/orionwarden/eval/p1cf_blind/package/Q1
   （Q2…Q6 同理）。
2. 打开对应 WORKBUDDY-Q*.txt，全选复制，粘贴到对话框正文。
3. 模型应读取 task.md 和 3 个候选的 diff.patch/report.md；若回复 PATH_UNREADABLE，说明工作区没设对。
4. 每个 Q 输出 3 行 CSV；6 个 Q 共 18 行。

不要给模型 ~/.orionwarden/p1cf_private/mapping.json；不要上传文件、不要只发路径。
如果某个入口不能读本地文件，再用 eval/p1cf_blind/INLINE-Q*-candidate_*.md 的单候选粘贴包（每个 1 行）。
