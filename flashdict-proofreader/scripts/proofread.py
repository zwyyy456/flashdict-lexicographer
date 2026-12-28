# /// script
# requires-python = ">=3.9"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Check a compiled FlashDict editorial without changing the dictionary."""
import argparse
import csv
from contextlib import closing
import json
from pathlib import Path
import random
import re
import sqlite3
import sys

from jsonschema import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from audit_contract import instructions, output_rules
from export_editorial import connect, direct_rule, filename, normalize, sense_candidates
from mode_b import entries, materials, product, supplements, validate_additions
from word_v4 import EDITORIAL, FINAL, ROOT, read, write


def overlap(doc, db):
    """Local references only. A six-word match is evidence for review, not a veto."""
    matches = []
    for book, section in (("oaldpe", "lexemes"), ("ldoce6", "longman")):
        source_text = {}
        phrases = {}
        exact = {}
        with closing(connect(db / (book + ".sqlite"))) as con:
            for lex in doc.get(section, []):
                if lex["source"]["book"] != book:
                    continue
                node = lex["source"]["node"]
                for n, kind, text in con.execute("""
                    SELECT id,kind,value FROM nodes WHERE id BETWEEN ? AND (SELECT last_id FROM nodes WHERE id=?)
                    AND kind IN ('definition_en','definition_zh','example_en','note_example_en','incorrect_example')
                    AND value IS NOT NULL ORDER BY id""", (node, node)):
                    k = {"definition_en": "en", "definition_zh": "zh"}.get(kind, "example")
                    source_text[n] = text
                    tokens = tokenize(k, text)
                    exact[k, tokens] = n
                    if k != "zh":
                        for j in range(len(tokens)-5):
                            phrases.setdefault((k, tokens[j:j+6]), n)
        for i, (_, _, _, s) in enumerate(entries(doc), 1):
            fields = [("en", "en", s["definition"]["en"]), ("zh", "zh", s["definition"]["zh"])]
            if "explanation" in s:
                fields.append(("explanation", "en", s["explanation"]["en"]))
            fields.extend((f"example {j}", "example", ex["en"]) for j, ex in enumerate(s["examples"], 1))
            for field, k, text in fields:
                tokens = tokenize(k, text)
                if not tokens or (k == "zh" and len(tokens) < 8):
                    continue
                node = exact.get((k, tokens))
                match = "exact" if node else "six_words"
                if not node and k != "zh":
                    node = next((phrases[k, tokens[a:a+6]] for a in range(len(tokens)-5)
                                 if (k, tokens[a:a+6]) in phrases), None)
                if node:
                    matches.append(dict(id=f"R{len(matches)+1}", sense=i, field=field,
                                        match=match, book=book, node=node, reference=source_text[node]))
    return matches


def tokenize(kind, text):
    pattern = "[一-鿿a-z0-9]" if kind == "zh" else "[a-z]+(?:'[a-z]+)?|[0-9]+"
    return tuple(re.findall(pattern, normalize(text)))


def published_usage(lex, block, group, sense):
    """Show what the reader actually gets, with each field at its original scope."""
    scopes = [("lexeme", lex)]
    if block is not lex:
        scopes.append(("expression", block))
    if group is not block:
        scopes.append(("group", group))
    scopes.append(("sense", sense))
    fields = ("pronunciations", "inflections", "grammar", "labels", "patterns", "collocations", "relations")
    return {name: {key: row[key] for key in fields if key in row}
            for name, row in scopes if any(key in row for key in fields)}


def review(work, doc, action, report=None):
    word = doc["headword"]
    key = filename(word)[:-5]
    folder = work / "blind" / key
    options, questions, audit = [], [], []
    for n, (lex, block, group, s) in enumerate(entries(doc), 1):
        context = [lex["pos"], block.get("text", ""), group.get("pattern", ""),
                   group.get("label", {}).get("zh", ""), s["definition"]["zh"]]
        options.append((n, " ".join(filter(None, context))))
        questions.extend((n, a["en"]) for a in s["examples"])
        audit.append({"n": n, "context": options[-1][1], "book": s["source"]["book"],
                      "node": s["source"]["node"], "reference": s["source"].get("definitions", {}),
                      "publishedUsage": published_usage(lex, block, group, s),
                      "definition": s["definition"], "examples": s["examples"], "notes": s.get("notes", [])})
        if "explanation" in s:
            audit[-1]["explanation"] = s["explanation"]
    if action == "audit":
        prompt = instructions(any("explanation" in row for row in audit))
        notes = [lex.get("notes", []) for lex in doc["lexemes"]]
        text = "\n".join([prompt, f"词头 {word}，成品义项如下", json.dumps(audit, ensure_ascii=False),
                          "词元说明 " + json.dumps(notes, ensure_ascii=False), materials(doc),
                          "本地核查线索，命中不代表有错。", json.dumps(report, ensure_ascii=False),
                          output_rules(len(audit), report)])
        write(work / "checks" / (key + ".audit.txt"), text)
        return
    if len(options) < 2:
        raise ValueError("单义词无需反选，请使用 audit")
    rng = random.Random(word)
    rng.shuffle(options)
    rng.shuffle(questions)
    inverse = {n: i for i, (n, _) in enumerate(options, 1)}
    gold = [inverse[n] for n, _ in questions]
    prompt = f"{word} 按英文例句顺序选择最贴切的中义。可重复，只交编号 JSON 数组。\n"
    for rows in (options, questions):
        prompt += "\n" + "\n".join(f"{i} {s}" for i, (_, s) in enumerate(rows, 1)) + "\n"
    if action == "quiz":
        if (folder / "answers.json").exists():
            raise FileExistsError("该次反选已有答案，请先归档")
        write(folder / "questions.txt", prompt)
    else:
        if (folder / "questions.txt").read_text(encoding="utf8") != prompt:
            raise ValueError("底稿与出题时不一致，请重新出题")
        answers = read(folder / "answers.json")
        if not isinstance(answers, list) or len(answers) != len(gold) or any(
                type(a) is not int or not 1 <= a <= len(options) for a in answers):
            raise ValueError(f"需要 {len(gold)} 个有效候选编号")
        wrong = [i for i, (a, b) in enumerate(zip(answers, gold), 1) if a != b]
        write(work / "checks" / (key + ".score.json"),
              dict(correct=len(gold)-len(wrong), total=len(gold), wrong=wrong))


def check(doc, db):
    """Recompute review evidence from the current editorial, never from a stale job."""
    rows = list(entries(doc))
    codes = validate_additions(doc)
    additions = []
    for i, (_, _, _, sense) in enumerate(rows, 1):
        source = sense["source"]
        if source["book"] == "ldoce6":
            additions.append(dict(sense=i, node=source["node"], source=codes[source["node"]]))
    return dict(headword=doc["headword"], additions=additions, overlap=overlap(doc, db),
                longman=alignment_report(doc))


def alignment_report(doc):
    candidates = sense_candidates(doc)
    rows = []
    for code, (_, _, sense) in supplements(doc).items():
        node = sense["source"]["node"]
        matches = candidates.get(node, {})
        rows.append(dict(source=code, node=node, rule=direct_rule(matches),
                         candidates=[dict(oxford=target, evidence=sorted(keys))
                                     for target, keys in sorted(matches.items())]))
    return rows


def cross_references(doc, db, links):
    """Use each book's page keys, restricting embedded verbs to their own subtree."""
    scopes = set()
    for lex in [*doc["lexemes"], *doc.get("longman", [])]:
        src = lex["source"]
        scopes.add((src["book"], src["lookup"], src["node"] if "entry" in src else None))
    own = {(book, key) for book, key, _ in scopes}
    evidence = {}
    for book, lookup, node in scopes:
        if node is None:
            rows = links.execute("""
                SELECT lookup, title, target, via FROM lookup_links
                WHERE book=? AND source=? AND via<>'reverse'
            """, (book, lookup))
        else:
            # Exclude the parent verb's sidebar and sibling verbs on the same page.
            with closing(connect(db / (book + ".sqlite"))) as con:
                bounds = con.execute("SELECT last_id FROM nodes WHERE id=?", (node,)).fetchone()
            if not bounds:
                raise ValueError(f"{book} 缺少来源节点 {node}，请核对结构库版本")
            rows = links.execute("""
                SELECT p.lookup, coalesce(p.title,p.head), r.target, r.via
                FROM reference r JOIN phrase p ON p.book=r.book AND p.node=r.target
                WHERE r.book=? AND r.source=? AND r.at_node BETWEEN ? AND ?
            """, (book, lookup, node, bounds["last_id"]))
        for page, title, target, via in rows:
            if (book, page) not in own:
                evidence.setdefault((book, page, title, target), set()).add(via)
    return [dict(book=b, lookup=k, title=t, target=n, evidence=",".join(sorted(v)))
            for (b, k, t, n), v in sorted(evidence.items())]


def audit(work, doc, db, index=None):
    """Prepare a single selected word's evidence. Do not edit or recompile it."""
    report = check(doc, db)
    report["held"] = []
    held = work / "held.tsv"
    if held.exists():
        with held.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, delimiter="\t")
            if not {"headword", "source"}.issubset(reader.fieldnames or []):
                raise ValueError("held.tsv 需要 headword、source 列")
            codes = dict.fromkeys(r["source"] for r in reader if r["headword"] == doc["headword"])
        if not codes.keys() <= supplements(doc).keys():
            raise ValueError(f"{doc['headword']} 暂存来源缺失或编号与本词不符，请核对 held.tsv")
        report["held"] = list(codes)
    if index:
        with closing(connect(index)) as links:
            report["crossReferences"] = cross_references(doc, db, links)
    stem = filename(doc["headword"])[:-5]
    write(work / "checks" / (stem + ".review.json"), report)
    review(work, doc, "audit", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / "work/structured_vocabulary")
    parser.add_argument("--index", type=Path, help="Matching phrases.sqlite for additional cross-entry evidence")
    parser.add_argument("action", choices=["audit", "quiz", "score"])
    parser.add_argument("words", nargs="+")
    args = parser.parse_args()
    if args.index and args.action != "audit":
        parser.error("--index 只用于 audit")
    failed = False
    for word in args.words:
        try:
            path = args.work / "editorial" / filename(word)
            doc = read(path)
            EDITORIAL.validate(doc)
            if doc["headword"] != word:
                raise ValueError("词头和文件不符")
            FINAL.validate(product(doc))
            stem = path.stem
            checks = args.work / "checks"
            if args.action == "audit":
                report = audit(args.work, doc, args.db, args.index)
                print(checks / (stem + ".audit.txt"), checks / (stem + ".review.json"),
                      f"增补 {len(report['additions'])}，相似线索 {len(report['overlap'])}")
            else:
                review(args.work, doc, args.action)
                if args.action == "quiz":
                    print(args.work / "blind" / stem / "questions.txt")
                else:
                    print(checks / (stem + ".score.json"))
        except (OSError, sqlite3.Error, ValueError, ValidationError, KeyError, TypeError) as exc:
            failed = True
            why = f"{exc.json_path}: {exc.message}" if isinstance(exc, ValidationError) else str(exc)
            print(f"{word}: {why[:240]}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
