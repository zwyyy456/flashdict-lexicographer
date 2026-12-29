"""Prepare an independent, reproducible 100 × 30 batch outside Oxford 3000."""
import argparse
from contextlib import closing
from pathlib import Path
import random
import re
import secrets
from urllib.parse import unquote

from jsonschema import ValidationError

from export_editorial import connect, filename
from mode_b import entries
from oxford3000 import records
from word_v4 import ROOT, prepare, read, write


def plain(db):
    return {w for w, in db.execute("SELECT DISTINCT headword FROM entries")
            if w and re.fullmatch("[a-z]+", w)}


def headwords(folder):
    return {unquote(p.stem).casefold() for p in folder.glob("*.json")}


def batch_exclusions(folder):
    """Include reserved words before publication, plus known supplement targets."""
    words = set((folder / "words.txt").read_text(encoding="utf-8-sig").splitlines())
    rolling = folder / "production/rolling"
    release = folder / "production/release"
    if (rolling / "progress.json").is_file():
        words.update(read(rolling / "progress.json")["extra"])
    for pattern in ("results/*.json", "retry/results/*.json"):
        for path in rolling.glob(pattern):
            words.update(row[2] for row in read(path).get("targets", []))
    for scope in release.glob("batches/*/scope.txt"):
        words.update(scope.read_text(encoding="utf8").splitlines())
    if (release / "closure.json").is_file():
        words.update(read(release / "closure.json").get("versions", {}))
    for stage in (release, folder / "close", folder / "close/expansion"):
        words.update(headwords(stage / "final/dictionary"))
    return {w.strip().casefold() for w in words if w.strip()}


def candidates(db, dictionary, *, exclude=(), snapshot=None):
    excluded = headwords(dictionary)
    for folder in exclude:
        excluded.update(batch_exclusions(folder))
    with closing(connect(db / "oaldpe.sqlite")) as ox, closing(connect(db / "ldoce6.sqlite")) as lm:
        excluded.update(row[-1].casefold() for row in records(ox))
        pool = sorted((plain(ox) & plain(lm)) - excluded)
    if snapshot is not None:
        snapshot.update(batches=[str(folder) for folder in exclude], excluded=sorted(excluded))
    return pool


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


def prepare_batch(folder, seed, exclude=()):
    db = ROOT / "work/structured_vocabulary"
    snapshot = {}
    pool = candidates(db, ROOT / "dictionary", exclude=exclude, snapshot=snapshot)
    folder.mkdir(parents=True, exist_ok=False)
    write(folder / "seed.txt", f"{seed}\n")
    write(folder / "exclusions.json", snapshot)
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
    parser.add_argument("--exclude-batch", type=Path, action="append", default=[],
                        help="额外排除已抽样批次的词表和补编目标，可重复")
    args = parser.parse_args()
    prepare_batch(args.output, args.seed, args.exclude_batch)
