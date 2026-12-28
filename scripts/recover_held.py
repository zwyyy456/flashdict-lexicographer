# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""离线恢复因重复短语标题或无法自动归属的固定表达而失败的编纂回稿。"""
import argparse
from copy import deepcopy
import csv
import fcntl
import hashlib
from io import StringIO
import json
from pathlib import Path

from export_editorial import filename, leaves
from mode_b import fixed_phrases, merge, phrase_key, phrase_title, product, supplements, entries
from word_v4 import EDITORIAL, FINAL, build, read, write


def normalize_reply(doc, raw):
    reply = deepcopy(raw)
    changes = []
    sources = supplements(doc)

    def remove_echo(item, title):
        for key in ("title", "phrase", "expression", "text"):
            if isinstance(item.get(key), str) and phrase_key(item[key]) == phrase_key(title):
                changes.append(dict(tag=key, duplicate=item.pop(key)))

    for lex, draft in zip(doc["lexemes"], reply["lexemes"]):
        for block, item in zip(lex.get("expressions", []), draft.get("expressions", [])):
            remove_echo(item, block["text"])
        # Never remove, reorder, or rewrite any of the original Oxford positions.
        count = len(list(leaves(lex)))
        rows = draft["senses"][:count]
        for row in draft["senses"][count:]:
            code = row.get("source")
            if code in sources:
                _, group, sense = sources[code]
                title = phrase_title(doc, group, sense)
                if title:
                    remove_echo(row, title)
                elif fixed_phrases(group, sense):
                    changes.append(dict(code=code, held=row))
                    continue
            rows.append(row)
        draft["senses"] = rows
    if not changes:
        raise ValueError("没有可安全恢复的标题或暂存项")
    trial = deepcopy(doc)
    merge(trial, reply)
    if any("explanation" in s for *_, s in entries(trial)):
        raise ValueError("首稿不接受讲解")
    EDITORIAL.validate(trial)
    FINAL.validate(product(trial))
    return reply, changes


def held_text(path, word, changes):
    text = path.read_text(encoding="utf-8-sig") if path.exists() else "headword\tsource\n"
    reader = csv.DictReader(StringIO(text), delimiter="\t")
    if not {"headword", "source"} <= set(reader.fieldnames or ()):
        raise ValueError("held.tsv 缺少 headword 或 source")
    seen = {row["source"] for row in reader if row["headword"] == word}
    buf = StringIO()
    buf.write(text.rstrip("\r\n") + "\n")
    writer = csv.DictWriter(buf, fieldnames=reader.fieldnames, delimiter="\t", lineterminator="\n")
    for change in changes:
        if "held" in change and change["code"] not in seen:
            writer.writerow(dict(headword=word, source=change["code"]))
            seen.add(change["code"])
    return buf.getvalue()


def recover(work, word, apply):
    name = filename(word)
    failure = work / "failed/build" / name
    job = work / "jobs" / Path(name).stem
    archive = work / "recovery" / name
    rejected = read(job / "build/rejected.json")
    original = read(failure)
    prompt = (job / "author.txt").read_text(encoding="utf8").replace("输出纯 JSON 至 source.json", "直接返回纯 JSON", 1)
    if (original["word"] != word or not original["error"].startswith("回稿校验失败")
            or rejected.get("prompt") != hashlib.sha256(prompt.encode()).hexdigest()
            or (job / "source.json").exists() or (work / "dictionary" / name).exists() or archive.exists()):
        raise ValueError("需同版失败回稿、未编纂的底稿和空闲的恢复路径")
    doc = read(work / "editorial" / name)
    if doc["headword"] != word:
        raise ValueError("底稿词头不符")
    reply, changes = normalize_reply(doc, json.loads(rejected["text"]))
    held = work / "held.tsv"
    updated = held_text(held, word, changes)
    if apply:
        write(archive, dict(failure=original, rejected=rejected, changes=changes))
        write(held, updated)
        build(work, word, reply=reply, core_only=True)
        failure.rename(archive.with_suffix(".resolved.json"))
    return [x.get("code", "重复标题") for x in changes]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("words", nargs="+")
    parser.add_argument("--apply", action="store_true", help="确认本地检查结果后保存暂存项与成品")
    args = parser.parse_args()
    failed = False
    with (args.work / ".batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for word in args.words:
            try:
                print(word, recover(args.work, word, args.apply))
            except Exception as exc:
                failed = True
                print(word, str(exc)[:200])
    raise SystemExit(int(failed))
