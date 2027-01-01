# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Freeze a phrase audit for the grouped Codex runner. Keep every lookup spelling."""
import argparse
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from export_editorial import connect, filename
from mode_b import entries
from review_queue import digest
from word_v4 import EDITORIAL, ROOT, prepare, read, write


def plan(rows):
    targets, families, reuse = {}, defaultdict(list), []
    for row in rows:
        word = row["target"]
        if not word or word != " ".join(word.split()) or word in targets or not row["references"]:
            raise ValueError(f"短语重复、格式错误或无引用 {word!r}")
        targets[word] = row
        if row["priority"] == "R" and row["decision"].startswith("复用"):
            reuse.append(word)
        elif row["priority"] in ("P0", "P1", "P2") and row["decision"] in ("新增", "补义"):
            families[row["task"]].append(word)
        else:
            raise ValueError(f"未识别的分派方式 {word}")
    for word, members in families.items():
        if word not in members or len(members) > 30 or len({targets[t]["priority"] for t in members}) != 1:
            raise ValueError(f"同组清单不符 {word}")
        members.sort(key=lambda t: (t != word, t))

    def order(word):
        row = targets[word]
        return row["priority"], not any(r["empty"] for r in row["references"]), word

    # Fill the end of a group with a singleton instead of splitting a family.
    todo = sorted(families, key=order)
    words = []
    while todo:
        room = 30 - len(words) % 30
        i = next((i for i, t in enumerate(todo) if len(families[t]) <= room), None)
        if i is None:
            raise ValueError("请调整多形式任务，无法按 30 词分组")
        words.extend(families[todo.pop(i)])
    return dict(words=words, families=dict(families), reuse=reuse, evidence=digest(rows))


def brief(row, family):
    info = {}
    if len(family) > 1:
        info["同组另编"] = [t for t in family if t != row["target"]]
    if row["decision"] == "补义" or row["local_matches"] or len(row["references"]) > 1:
        info["关注"] = row["reason"]
        info["已有用法线索"] = list(dict.fromkeys(
            m["form"] + " " + m["gloss"][:80] for m in row["local_matches"]))[:8]
    return info


def freeze(folder, evidence):
    rows = read(evidence)
    data = plan(rows)
    words = data["words"]
    dest = folder / "production"
    path = folder / "pv-plan.json"
    if path.exists() and read(path) != data:
        raise ValueError("核查清单已改变，请另用新批次目录")
    if not path.exists() and (dest.exists() or (folder / "words.txt").exists()):
        raise ValueError("请使用未占用的批次目录")
    for row in rows:
        for r in row["references"]:
            item = read(ROOT / "dictionary" / filename(r["source"]))
            for key in r["path"].split("/")[1:]:
                item = item[int(key)] if isinstance(item, list) else item[key]
            if item["type"] != "phrasal_verb" or item.get("lookup", item["text"]) != row["target"]:
                raise ValueError(f"原词引用已变更 {r['source']} {r['path']}")
    write(path, data)
    write(folder / "selection.json", dict(kind="phrasal_verbs", selected=len(words), plan=digest(data)))
    write(folder / "words.txt", "\n".join(words) + "\n")
    for i in range(0, len(words), 30):
        write(folder / "groups" / f"{i//30+1:03}.txt", "\n".join(words[i:i+30]) + "\n")
    for row in rows:
        if row["target"] in data["reuse"]:
            continue
        info = brief(row, data["families"][row["task"]])
        if info:
            write(dest / "coverage" / filename(row["target"]), info)
    print(f"{len(data['families'])} 组任务，{len(words)} 个拼写，{len(data['reuse'])} 个复用目标")


def preflight(folder, evidence):
    rows = read(evidence)
    data = read(folder / "pv-plan.json")
    if data != plan(rows):
        raise ValueError("核查清单与分组不符")
    by_word = {r["target"]: r for r in rows}
    work = folder / "production"
    db = ROOT / "work/structured_vocabulary"
    checks = {}
    with closing(connect(ROOT / "work/phrase_index/phrases.sqlite")) as index:
        for i, word in enumerate(data["words"], 1):
            row = by_word[word]
            path = work / "editorial" / filename(word)
            if path.exists():
                doc = read(path)
                EDITORIAL.validate(doc)
            else:
                doc = prepare(work, word, db, index)
            ox = {item["source"]["node"] for *_, item in entries(doc)}
            expected = {s for group in row["oxford"] for s in group["senses"]}
            lm = {str(x["source"]["node"]) for x in doc.get("longman", [])}
            missing = set(row["longman"]) - lm
            extra = lm & set(row["non_pv_lm_nodes"])
            if (doc["headword"] != word or doc["type"] != "phrasal_verb" or not expected
                    or not expected <= ox or missing or extra):
                raise ValueError(f"{word} 取材异常 牛津缺 {expected-ox} 朗文缺 {missing} 混入 {extra}")
            checks[word] = dict(oxford=sorted(ox), longman=sorted(lm))
            if i % 100 == 0:
                print(i, word, flush=True)
    write(folder / "sources.json", checks)
    print(f"已核对 {len(checks)} 个拼写")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "preflight"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    (freeze if args.action == "freeze" else preflight)(args.folder, args.evidence)
