"""Create 99 groups of 30 and one of 11 from the prepared Oxford 3000."""

from pathlib import Path
from collections import defaultdict, Counter
import csv, sys, random, statistics

here = Path(__file__).resolve().parents[2] / "work/oxford3000"
sys.path.insert(0, str(here.parents[1]))
import batch
from mode_b import entries
from word_v4 import read

rng = random.Random(3000)
levels = {}
with (here / "oxford3000.tsv").open() as f:
    for row in csv.DictReader(f, delimiter="\t"):
        levels.setdefault(row["headword"], row["level"].upper())
counts = {}
bucket = {}
bins = ["0–1", "2–4", "5–9", "10–19", "20+"]
strata = defaultdict(list)
for word, level in levels.items():
    doc = read(here / "run/editorial" / batch.filename(word))
    counts[word] = sum(s["source"]["book"] == "oaldpe" for *_, s in entries(doc))
    bucket[word] = bins[sum(counts[word] >= n for n in [2, 5, 10, 20])]
    strata[level, bucket[word]].append(word)
stream = []
for k in sorted(strata, key=lambda k: (k[0], bins.index(k[1]))):
    rng.shuffle(strata[k])
    stream.extend(strata[k])
# Take the short group at regular intervals through the stratified stream.
offset = rng.random()
short = {int((i + offset) * len(stream) / 11) for i in range(11)}
last = [x for i, x in enumerate(stream) if i in short]
full = [x for i, x in enumerate(stream) if i not in short]
groups = [full[i::99] for i in range(99)]
# Balance column totals by exchanging the same level, keeping every
# level/bucket pair within floor/ceil of its expected count.
pairs = [Counter((levels[x], bucket[x]) for x in g) for g in groups]

bands = [Counter(bucket[x] for x in g) for g in groups]
for b in bins:
    for i in range(99):
        while (
            bands[i][b] > (sum(c[b] for c in bands) + 98) // 99
            or bands[i][b] > min(c[b] for c in bands) + 1
        ):
            options = []
            for j in range(99):
                if bands[i][b] - bands[j][b] < 2:
                    continue
                for m, x in enumerate(groups[i]):
                    if bucket[x] != b or pairs[i][levels[x], b] <= pairs[j][levels[x], b]:
                        continue
                    for n, y in enumerate(groups[j]):
                        c = bucket[y]
                        if (
                            levels[x] == levels[y]
                            and bands[j][c] > bands[i][c]
                            and pairs[j][levels[y], c] > pairs[i][levels[x], c]
                        ):
                            options.append(
                                (
                                    bands[i][b] - bands[j][b] + bands[j][c] - bands[i][c],
                                    rng.random(),
                                    j,
                                    m,
                                    n,
                                )
                            )
            if not options:
                break
            _, _, j, m, n = max(options)
            groups[i][m], groups[j][n] = groups[j][n], groups[i][m]
            for k in (i, j):
                bands[k] = Counter(bucket[x] for x in groups[k])
                pairs[k] = Counter((levels[x], bucket[x]) for x in groups[k])
# Exchange items within each stratum only, reducing dispersion of sense counts.
loads = [sum(counts[x] for x in g) for g in groups]
for _ in range(80000):
    i, j = rng.sample(range(99), 2)
    m = rng.randrange(30)
    x = groups[i][m]
    if counts[x] < 2:
        continue
    options = [n for n, y in enumerate(groups[j]) if levels[x] == levels[y] and bucket[x] == bucket[y]]
    if not options:
        continue
    n = rng.choice(options)
    y = groups[j][n]
    diff = counts[x] - counts[y]
    if abs(loads[i] - loads[j] - 2 * diff) < abs(loads[i] - loads[j]):
        groups[i][m], groups[j][n] = y, x
        loads[i] -= diff
        loads[j] += diff
rng.shuffle(groups)
groups.append(last)
for g in groups:
    rng.shuffle(g)
assert list(map(len, groups)) == [30] * 99 + [11]
assert Counter(w for g in groups for w in g) == Counter(levels.keys())
out = here / "balanced"
out.mkdir()
with (out / "distribution.tsv").open("x", encoding="utf-8-sig", newline="") as f:
    t = csv.writer(f, delimiter="\t", lineterminator="\n")
    t.writerow(["group", "headword", "level", "oxford_senses", "bucket"])
    for i, g in enumerate(groups, 1):
        (out / f"{i:03}.txt").write_text("".join(x + "\n" for x in g))
        t.writerows((i, x, levels[x], counts[x], bucket[x]) for x in g)
for g in (levels, groups[0], last):
    print(
        len(g),
        Counter(levels[x] for x in g),
        Counter(bucket[x] for x in g),
        sum(counts[x] for x in g),
        round(statistics.mean(counts[x] for x in g), 2),
    )
print("full groups", min(loads), max(loads))
print([(x, levels[x], counts[x]) for x in groups[0]])
