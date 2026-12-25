import sys
# 把文本文件每行倒序输出
for line in open(sys.argv[1], encoding="utf-8"):
    print(line.rstrip("\n")[::-1])
