"""Prepare a reproducible batch of up to 3,000 words outside Oxford 3000."""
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
        if count is None and len(chosen) > 3000:
            raise ValueError("剩余合格词头超过 3000 个，请先抽取整批")
        if len(chosen) == count:
            break
    if not chosen:
        raise ValueError("没有合格词头")
    if count is not None and len(chosen) < count:
        raise ValueError(f"合格词头不足 {count} 个，只找到 {len(chosen)} 个")
    rng.shuffle(chosen)
    return chosen, rejected


def load_groups(folder):
    """Verify the frozen selection before scheduling any work."""
    path = folder / "selection.json"
    meta = read(path) if path.is_file() else {}
    size = 3000
    if meta.get("remaining") is True:
        size = meta["selected"]
        if type(size) is not int or not 1 <= size <= 3000 or size + len(meta["rejected"]) != meta["candidates"]:
            raise ValueError("末批选词数量不符")
    words = (folder / "words.txt").read_text().splitlines()
    if meta.get("kind") == "phrasal_verbs":
        from review_queue import digest
        plan = read(folder / "pv-plan.json")
        size = len(words)
        if (not size or words != plan["words"] or meta.get("selected") != size
                or meta.get("plan") != digest(plan) or set(read(folder / "sources.json")) != set(words)):
            raise ValueError("短语动词任务与取材清单不符")
    if len(words) != size or len(set(words)) != size or not all(words):
        raise ValueError("词表数量不符或含重复词头")
    directory = folder / "groups"
    groups = {i // 30 + 1: words[i:i + 30] for i in range(0, size, 30)}
    expected = {directory / f"{i:03}.txt": members for i, members in groups.items()}
    if set(directory.glob("*.txt")) != expected.keys() or any(
            path.read_text().splitlines() != members for path, members in expected.items()):
        raise ValueError("分组清单不符")
    return groups


def prepare_batch(folder, seed, exclude=(), *, remaining=False):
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

        chosen, rejected = select(pool, seed, check, None if remaining else 3000)
    for name in ("editorial", "jobs"):
        (production / name).mkdir(parents=True)
    for word in chosen:
        for path in (Path("editorial") / filename(word), Path("jobs") / word):
            (staging / path).rename(production / path)
    write(folder / "selection.json", dict(seed=seed, candidates=len(pool), rejected=rejected,
                                          remaining=remaining, selected=len(chosen)))
    for i in range((len(chosen) + 29) // 30):
        group = chosen[30 * i:30 * (i + 1)]
        write(folder / "groups" / f"{i + 1:03}.txt", "\n".join(group) + "\n")
    write(folder / "words.txt", "\n".join(chosen) + "\n")
    print(f"selected={len(chosen)}, rejected={len(rejected)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=secrets.randbits(63))
    parser.add_argument("--output", type=Path, default=ROOT / "work/random3000")
    parser.add_argument("--remaining", action="store_true", help="末批收齐剩余合格词头，最多 3000 个")
    parser.add_argument("--exclude-batch", type=Path, action="append", default=[],
                        help="额外排除已抽样批次的词表和补编目标，可重复")
    args = parser.parse_args()
    prepare_batch(args.output, args.seed, args.exclude_batch, remaining=args.remaining)
