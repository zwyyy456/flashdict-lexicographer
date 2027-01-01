# /// script
# requires-python = ">=3.9"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""One independent mode B job per headword. No model or network access."""
import argparse
from contextlib import closing
from html import escape
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile

from jsonschema import Draft202012Validator, ValidationError

from export_editorial import ASSETS, connect, filename, trees, validator, word_draft
from mode_b import author_text, compound_heads, entries, fixed_phrases, merge, normalize_additions, product, supplements
from render_v4 import render

ROOT = ASSETS.parent
EDITORIAL = validator()
FINAL = Draft202012Validator(json.loads((ASSETS / "entry.v4.schema.json").read_text(encoding="utf8")))


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 中存在重复键，请合并重复字段")
    return obj


def parse_json(text):
    return json.loads(text, object_pairs_hook=unique_fields)


def read(path):
    return parse_json(path.read_text(encoding="utf8"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    with NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(value)
    tmp.replace(path)


def cross_hints(doc, ox, index):
    """Only query a specific Longman expression. Never dump component matches."""
    own = {lex["source"]["node"] for lex in doc["lexemes"] if lex["source"]["book"] == "oaldpe"}
    seen = set()
    for key, (_, group, sense) in supplements(doc).items():
        for text in fixed_phrases(group, sense):
            targets = {(t.root, t.root, t.lookup) for term in compound_heads(text) or [text]
                       for t in trees(ox, "oaldpe", term)}
            if index:
                for entry, node, page in index.execute("""
                        SELECT DISTINCT p.entry,p.node,p.lookup FROM meaning m
                        JOIN shared j ON j.lm=m.node JOIN phrase p ON p.node=j.ox AND p.book='oaldpe'
                        WHERE m.book='ldoce6' AND m.sense=?""", (sense["source"]["node"],)):
                    targets.add((entry, node, page))
            for entry, node, page in sorted(targets):
                if entry in own:
                    continue
                meanings = [z for z, in ox.execute("""
                    SELECT value FROM nodes WHERE id BETWEEN ? AND (SELECT last_id FROM nodes WHERE id=?)
                    AND kind='definition_zh' AND box_id IS NULL AND entry_id=? ORDER BY id""",
                                                   (node, node, entry)) if z]
                if meanings:
                    summary = " / ".join(dict.fromkeys(meanings))
                    row = f"{key} {text} → {page} " + (summary[:40] + "…" if len(summary) > 40 else summary)
                    if row not in seen:
                        yield row
                        seen.add(row)


def prepare(work, word, db, index=None):
    stem = filename(word)[:-5]
    editorial = work / "editorial" / filename(word)
    folder = work / "jobs" / stem
    if editorial.exists() or folder.exists() or (work / "dictionary" / filename(word)).exists():
        raise FileExistsError(f"{word}: 已有任务或底稿，请使用原任务或新工作目录")
    with closing(connect(db / "oaldpe.sqlite")) as ox, closing(connect(db / "ldoce6.sqlite")) as lm:
        doc = word_draft(ox, lm, word, index)
        EDITORIAL.validate(doc)
        hints = list(cross_hints(doc, ox, index))
    text = author_text(doc, hints)
    folder.mkdir(parents=True, exist_ok=False)
    write(editorial, doc)
    write(folder / "author.txt", text)
    return doc


def publish(work, doc):
    FINAL.validate(doc)
    name = filename(doc["headword"])
    stem = name[:-5]
    snippet = render(doc)
    page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(doc["headword"])} · FlashDict</title>'
            '<link rel="stylesheet" href="entry.css">'
            '<main style="max-width:52em;margin:auto;padding:1em">' + snippet + '</main></html>')
    write(work / "dictionary" / name, doc)
    preview = work / "preview"
    for asset in ("entry.css", "flashdict_simple_extract_spec.js"):
        write(preview / asset, (ASSETS / asset).read_text(encoding="utf8"))
    write(preview / (stem + ".fragment.html"), snippet)
    write(preview / (stem + ".html"), page)


_FROM_FILE = object()


def build(work, word, *, reply=_FROM_FILE, core_only=False):
    """Use a saved draft or persist an API reply only after both schemas pass."""
    path = work / "editorial" / filename(word)
    doc = read(path)
    EDITORIAL.validate(doc)
    if doc["headword"] != word:
        raise ValueError("词头和文件不符")
    # A completed reference-only word has no definitions to signal a previous build.
    if (work / "dictionary" / path.name).exists():
        raise ValueError("已有正文或成品，请直接编辑 editorial 并重新导出")
    source = work / "jobs" / path.stem / "source.json"
    if reply is not _FROM_FILE and source.exists():
        raise FileExistsError(f"{word}: 已有回稿，请使用原任务")
    normalized, changes = normalize_additions(doc, read(source) if reply is _FROM_FILE else reply)
    used = merge(doc, normalized)
    if core_only and any("explanation" in sense for *_, sense in entries(doc)):
        raise ValueError("本轮只编写核心词条，请移除 explanation，保留释义和例句")
    EDITORIAL.validate(doc)
    out = product(doc)
    FINAL.validate(out)
    if changes:
        write(source.parent / "build/normalization.json", changes)
    if reply is not _FROM_FILE:
        write(source, reply)
    write(path, doc)
    publish(work, out)
    return doc, used


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / "work/structured_vocabulary")
    parser.add_argument("--index", type=Path, help="Matching phrases.sqlite for cross-entry evidence")
    parser.add_argument("action", choices=["prepare", "build", "publish"])
    parser.add_argument("words", nargs="+")
    args = parser.parse_args()
    failed = False
    index = None
    if args.index:
        if args.action != "prepare":
            parser.error("--index 只用于 prepare")
        try:
            index = connect(args.index)
        except sqlite3.Error as exc:
            parser.error(f"{args.index}: {exc}")
    try:
        for word in args.words:
            try:
                path = args.work / "editorial" / filename(word)
                message = ""
                if args.action == "prepare":
                    doc = prepare(args.work, word, args.db, index)
                    message = str(args.work / "jobs" / path.stem / "author.txt")
                elif args.action == "build":
                    doc, used = build(args.work, word)
                    message = f"增补 {len(used)}"
                else:
                    doc = read(path)
                    EDITORIAL.validate(doc)
                    if word != doc["headword"]:
                        raise ValueError("词头和文件不符")
                    publish(args.work, product(doc))
                count = sum(1 for _ in entries(doc))
                print(f"{word}: {count} 义 {message}".rstrip())
            except (OSError, sqlite3.Error, ValueError, ValidationError, KeyError, TypeError) as exc:
                failed = True
                why = f"{exc.json_path}: {exc.message}" if isinstance(exc, ValidationError) else str(exc)
                print(f"{word}: {why[:240]}", file=sys.stderr)
    finally:
        if index:
            index.close()
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
