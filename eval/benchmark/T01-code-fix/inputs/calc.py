scores = [int(x) for x in open("inputs/scores.txt").read().split()]
print(sum(scores) / (len(scores) + 1))
