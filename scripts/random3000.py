"""Prepare an independent, reproducible 100 × 30 batch outside Oxford 3000."""
import argparse
from contextlib import closing
from pathlib import Path
import random
import re
import secrets

from jsonschema import ValidationError

from export_editorial import connect, filename
from mode_b import entries
from oxford3000 import records
from word_v4 import ROOT, prepare, write


def plain(db):
    return {w for w, in db.execute("SELECT DISTINCT headword FROM entries")
            if w and re.fullmatch("[a-z]+", w)}


def candidates(db, dictionary):
    with closing(connect(db / "oaldpe.sqlite")) as ox, closing(connect(db / "ldoce6.sqlite")) as lm:
        core = {row[-1].lower() for row in records(ox)}
        pool = (plain(ox) & plain(lm)) - core
    return sorted(w for w in pool if not (dictionary / filename(w)).exists())


def select(pool, seed, check, count=3000):
    rng = random.Random(seed)
    stream = sorted(set(pool))
    rng.shuffle(stream)
    chosen, rejected = [], {}
    for word in stream:
        try:
            check(word)
        except (ValueError, ValidationError) as error:
            rejected[word] = str(error)[:250]
            continue
        chosen.append(word)
        if len(chosen) == count:
            rng.shuffle(chosen)
            return chosen, rejected
    raise ValueError(f"合格词头不足 {count} 个，只找到 {len(chosen)} 个")


def prepare_batch(folder, seed):
    db = ROOT / "work/structured_vocabulary"
    pool = candidates(db, ROOT / "dictionary")
    folder.mkdir(parents=True, exist_ok=False)
    write(folder / "seed.txt", f"{seed}\n")
    print(f"seed={seed}, candidates={len(pool)}", flush=True)
    staging = folder / "selection"
    production = folder / "production"
    with closing(connect(ROOT / "work/phrase_index/phrases.sqlite")) as index:
        def check(word):
            doc = prepare(staging, word, db, index)
            if not doc.get("longman") or not any(entries(doc)):
                raise ValueError("缺少朗文资料或可编写的义项")

        chosen, rejected = select(pool, seed, check)
    for name in ("editorial", "jobs"):
        (production / name).mkdir(parents=True)
    for word in chosen:
        for path in (Path("editorial") / filename(word), Path("jobs") / word):
            (staging / path).rename(production / path)
    write(folder / "selection.json", dict(seed=seed, candidates=len(pool), rejected=rejected))
    for i in range(100):
        group = chosen[30 * i:30 * (i + 1)]
        write(folder / "groups" / f"{i + 1:03}.txt", "\n".join(group) + "\n")
    write(folder / "words.txt", "\n".join(chosen) + "\n")
    print(f"selected={len(chosen)}, rejected={len(rejected)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=secrets.randbits(63))
    parser.add_argument("--output", type=Path, default=ROOT / "work/random3000")
    args = parser.parse_args()
    prepare_batch(args.output, args.seed)
