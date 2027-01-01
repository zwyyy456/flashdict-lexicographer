# /// script
# requires-python = ">=3.9"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Check a compiled FlashDict editorial without changing the dictionary."""
import argparse
import csv
from hashlib import sha256
from contextlib import ExitStack, closing
import json
from pathlib import Path
import random
import re
import sqlite3
import sys

from jsonschema import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from audit_contract import VERSION, instructions, output_rules, validate_audit
from export_editorial import connect, direct_rule, filename, normalize, sense_candidates, leaves, trees
from mode_b import (addition_options, compound_heads, fixed_phrases, entries, materials,
                    phrase_forms, product, supplements, validate_additions, values)
from word_v4 import EDITORIAL, FINAL, ROOT, parse_json, read, write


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
            fields.extend((f"examples[{j}].en", "example", ex["en"]) for j, ex in enumerate(s["examples"]))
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
    fields = ("pronunciations", "inflections", "grammar", "labels", "patterns", "collocations", "relations", "variants")
    return {name: {key: row[key] for key in fields if key in row}
            for name, row in scopes if any(key in row for key in fields)}


def context(lex, block, group, s):
    return " ".join(filter(None, (lex["pos"], block.get("text"), group.get("pattern"),
                                 group.get("label", {}).get("zh"), s["definition"]["zh"])))


def quiz_task(doc):
    word = doc["headword"]
    options, questions = [], []
    for n, row in enumerate(entries(doc), 1):
        options.append((n, context(*row)))
        questions.extend((n, j, ex["en"]) for j, ex in enumerate(row[-1]["examples"]))
    if len(options) < 2:
        raise ValueError("单义词无需反选，请使用 audit")
    rng = random.Random(word)
    rng.shuffle(options)
    rng.shuffle(questions)
    prompt = f"{word} 按英文例句顺序选择最贴切的中义。可重复，只交编号 JSON 数组。\n"
    for rows in (options, questions):
        prompt += "\n" + "\n".join(f"{i} {row[-1]}" for i, row in enumerate(rows, 1)) + "\n"
    return prompt, [n for n, _ in options], [(n, j) for n, j, _ in questions]


def score(answers, options, questions):
    if not isinstance(answers, list) or len(answers) != len(questions) or any(
            type(a) is not int or not 1 <= a <= len(options) for a in answers):
        raise ValueError(f"需要 {len(questions)} 个有效候选编号")
    wrong, differences = [], []
    for i, (a, (n, j)) in enumerate(zip(answers, questions), 1):
        if options[a-1] != n:
            wrong.append(i)
            differences.append(dict(n=n, target=f"examples[{j}].en", selected=options[a-1]))
    return dict(correct=len(questions)-len(wrong), total=len(questions), wrong=wrong, differences=differences)


def review(work, doc, action):
    word = doc["headword"]
    key = filename(word)[:-5]
    folder = work / "blind" / key
    prompt, options, questions = quiz_task(doc)
    if action == "quiz":
        if (folder / "answers.json").exists():
            raise FileExistsError("该次反选已有答案，请先归档")
        write(folder / "questions.txt", prompt)
        return
    if (folder / "questions.txt").read_text(encoding="utf8") != prompt:
        raise ValueError("底稿与出题时不一致，请重新出题")
    result = score(read(folder / "answers.json"), options, questions)
    if action == "score":
        write(work / "checks" / (key + ".score.json"), result)
    return result


def audit_prompt(doc, report):
    word = doc["headword"]
    audit = []
    for n, (lex, block, group, s) in enumerate(entries(doc), 1):
        audit.append({"n": n, "context": context(lex, block, group, s), "book": s["source"]["book"],
                      "node": s["source"]["node"], "reference": s["source"].get("definitions", {}),
                      "publishedUsage": published_usage(lex, block, group, s),
                      "definition": s["definition"], "examples": s["examples"], "notes": s.get("notes", [])})
        if block is not lex:
            audit[-1]["phrase"] = block["text"]
        if "explanation" in s:
            audit[-1]["explanation"] = s["explanation"]
    prompt = instructions(any("explanation" in row for row in audit))
    notes = [lex.get("notes", []) for lex in doc["lexemes"]]
    text = "\n".join([prompt, f"词头 {word}，成品义项如下", json.dumps(audit, ensure_ascii=False),
                      "词元说明 " + json.dumps(notes, ensure_ascii=False), materials(doc),
                      "本地核查线索，命中不代表有错。", json.dumps(report, ensure_ascii=False),
                      output_rules(len(audit), report)])
    return text


def structure_hints(doc):
    """Flag ambiguous evidence for the proofreader, without merging distinct meanings."""
    phrases, collocations = {}, {}
    for i, lex in enumerate(doc["lexemes"], 1):
        if (doc["headword"] + "s" in values(lex, "variant") and
                any(p["ipa"].endswith("z") and not p.get("condition")
                    for pronunciations in lex.get("pronunciations", {}).values() for p in pronunciations)):
            yield f"词元{i}有加 s 的变体，请核对以 /z/ 结尾的读音属于哪种拼写"
    for n, (lex, block, group, sense) in enumerate(entries(doc), 1):
        if block is not lex:
            forms = frozenset(phrase_forms(block["text"]))
            key = (id(lex), forms)
            earlier, first = phrases.setdefault(key, (n, block))
            if sense is next(leaves(block)):
                if block is not first:
                    yield f"第{earlier}、{n}义的短语变体相同，请核对是否重复收录"
                for variant in values(block, "variant"):
                    if variant not in block.get("variants", []) and variant not in block["text"]:
                        yield f"第{n}义核对短语变体及其语域 {variant}"
            continue
        for variant in values(sense, "variant"):
            if (variant.startswith(doc["headword"] + " ") and
                    not any(variant in p["text"] for p in sense.get("patterns", []))):
                yield f"第{n}义核对是否须展示完整形式 {variant}"
        if sense.get("collocations"):
            key = (id(lex), json.dumps(sense["collocations"], sort_keys=True))
            earlier = collocations.setdefault(key, n)
            if earlier != n:
                yield f"第{earlier}、{n}义搭配表完全相同，请核对搭配是否适用于两义"
        if lex["pos"] != "verb" or sense["source"]["book"] != "oaldpe":
            continue
        trans = sense.get("grammar", {}).get("transitivity", lex.get("grammar", {}).get("transitivity"))
        if trans not in ("transitive", "intransitive"):
            continue
        for code, (entry, parent, other) in supplements(doc).items():
            if entry["source"]["node"] not in lex.get("longmanNodes", []):
                continue
            if len(list(leaves(entry))) != 1 or len(list(leaves(lex))) != 1:
                continue
            labels = values(other, "grammar") or values(parent, "grammar") or values(entry, "grammar")
            if any(re.search(r"\bintransitive\b", t) and re.search(r"\btransitive\b", t) for t in labels):
                yield f"第{n}义只标 {trans}，请核对 {code} 的及物性和补语要求 {labels}"


def check(doc, db):
    """Recompute review evidence from the current editorial, never from a stale job."""
    rows = list(entries(doc))
    codes = validate_additions(doc)
    additions = []
    for i, (_, _, _, sense) in enumerate(rows, 1):
        source = sense["source"]
        if source["book"] == "ldoce6":
            additions.append(dict(sense=i, node=source["node"], source=codes[source["node"]]))
    report = dict(headword=doc["headword"], additions=additions, overlap=overlap(doc, db),
                  longman=alignment_report(doc))
    if doc.get("structureVersion") and (hints := list(structure_hints(doc))):
        report["structureHints"] = hints
    return report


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


def target_meanings(con, links, book, lookup, target):
    """Resolve only indexed senses. A Longman title may be inside its sense."""
    meanings = []
    for sense, entry in links.execute("""
            SELECT m.sense, p.entry FROM meaning m JOIN phrase p USING(book,node)
            WHERE m.book=? AND m.node=? AND p.lookup=? ORDER BY m.sense""", (book, target, lookup)):
        definitions = {}
        for kind, value in con.execute("""
                SELECT d.kind,d.value FROM nodes s JOIN entries e ON e.id=s.entry_id
                JOIN nodes d ON d.id BETWEEN s.id AND s.last_id
                WHERE s.id=? AND s.entry_id=? AND e.lookup=? AND s.kind IN ('sense','subsense')
                  AND d.sense_id=s.id AND d.box_id IS NULL AND d.kind IN ('definition_en','definition_zh')
                ORDER BY d.id""", (sense, entry, lookup)):
            if value:
                definitions.setdefault(kind[-2:], []).append(value)
        if definitions:
            meanings.append(dict(node=sense, **definitions))
    return meanings


def cross_references(doc, db, links):
    """Use each book's page keys, restricting embedded verbs to their own subtree."""
    scopes = set()
    for lex in [*doc["lexemes"], *doc.get("longman", [])]:
        src = lex["source"]
        scopes.add((src["book"], src["lookup"], src["node"] if "entry" in src else None))
    own = {(book, key) for book, key, _ in scopes}
    evidence = {}
    variants = {}
    for code, (_, group, sense) in supplements(doc).items():
        for form in fixed_phrases(group, sense):
            slots = [set(slot.split("/")) for slot in re.findall(r"[a-z]+(?:/[a-z]+)*", normalize(form))]
            if {normalize(doc["headword"])} in slots:
                variants.setdefault(code, []).append([slot for slot in slots if not slot <= {
                    "a", "the", "an", "of", "in", "on", "to", "etc", "somebody", "something", "and", "or", "be"}])
    for book, lookup, node in scopes:
        if node is None:
            if variants:
                for page, title, target, head in links.execute("""
                        SELECT lookup,title,target,head FROM lookup_links
                        WHERE book=? AND source=? AND via='reverse'""", (book, lookup)):
                    if (book, page) in own or not head or not title:
                        continue
                    tokens = set(re.findall(r"[a-z]+", normalize(title)))
                    pair = {normalize(head), normalize(doc["headword"])}
                    if len(pair) != 2 or not pair <= tokens:
                        continue
                    for code, forms in variants.items():
                        if any(pair <= set().union(*slots) and all(slot & tokens for slot in slots) for slots in forms):
                            evidence.setdefault((book, page, title, target), set()).add("reverse:" + code)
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
    result = []
    with ExitStack() as stack:
        books = {}
        for (book, page, title, target), via in sorted(evidence.items()):
            if book not in books:
                books[book] = stack.enter_context(closing(connect(db / (book + ".sqlite"))))
            meanings = target_meanings(books[book], links, book, page, target)
            head, entry = links.execute("SELECT head,entry FROM phrase WHERE book=? AND node=?", (book, target)).fetchone()
            # Oxford can include the superscript homograph number in the
            # printed head. Only strip it when both the page and markup agree.
            if (book == "oaldpe" and head and head.startswith(page) and head[len(page):].isdigit()
                    and any(tree.root == entry for tree in trees(books[book], book, page))):
                head = page
            pos = [value.lstrip(", ") for value, in books[book].execute(
                """SELECT n.value FROM nodes n JOIN nodes parent ON parent.id=n.parent_id
                   WHERE n.id BETWEEN ? AND (SELECT last_id FROM nodes WHERE id=?) AND n.kind='pos'
                     AND parent.cls IN ('webtop','entryhead') ORDER BY n.id""", (entry, entry))
                if value]
            result.append(dict(book=book, lookup=page, headword=head, pos=list(dict.fromkeys(pos)), title=title, target=target,
                               evidence=",".join(sorted(via)), meanings=meanings))
    return result


def compound_references(doc, db):
    targets = {}
    for code, (_, group, sense) in supplements(doc).items():
        for form in fixed_phrases(group, sense):
            for head in compound_heads(form):
                if head != doc["headword"]:
                    targets.setdefault(head, []).append(code)
    if not targets:
        return
    with closing(connect(db / "oaldpe.sqlite")) as ox:
        for head, codes in targets.items():
            for tree in trees(ox, "oaldpe", head):
                meanings = [dict(node=s["source"]["node"], **s["source"]["definitions"])
                            for s in leaves(tree.oxford(tree.root)) if s["source"].get("definitions")]
                yield dict(book="oaldpe", lookup=tree.lookup, headword=head, pos=tree.pos, title=head,
                           target=tree.root, evidence="compound:" + ",".join(codes), meanings=meanings)


def local_coverage(work, refs, scope):
    """Only show compiled senses traceable to this target, never the entire other article."""
    compiled = {}
    for ref in refs:
        head = ref["headword"]
        ref["inScope"] = head in scope if scope is not None else None
        if head not in compiled:
            path = work / "editorial" / filename(head)
            published = work / "dictionary" / path.name
            compiled[head] = None
            if path.exists() and published.exists():
                other = read(path)
                if other["headword"] != head or product(other) != read(published):
                    raise ValueError(f"跨条目标 {head} 的成品与底稿不符")
                compiled[head] = list(entries(other))
            elif not path.exists() and not published.exists() and (ROOT / "dictionary" / path.name).is_file():
                other = read(ROOT / "dictionary" / path.name)
                FINAL.validate(other)
                if other["headword"] != head:
                    raise ValueError(f"正式词头与文件不符 {head}")
                compiled[head] = list(entries(other))
        rows = compiled[head]
        ref["compiled"] = rows is not None
        nodes = {m["node"] for m in ref["meanings"]}
        ref["compiledMeanings"] = []
        for n, (_, block, group, sense) in enumerate(rows or [], 1):
            source = sense.get("source", {})
            direct = source.get("book") == ref["book"] and source["node"] in nodes
            titles = [block.get("text"), group.get("pattern"), *[x["text"] for x in sense.get("patterns", [])]]
            if not source and "text" not in block:
                titles.append(head)
            if direct or ref["title"] in titles:
                ref["compiledMeanings"].append(dict(n=n, definition=sense["definition"],
                                                     match="source" if direct else "title"))


def evidence_for(work, doc, db, index=None, scope=None):
    """Prepare a single selected word's evidence. Do not edit or recompile it."""
    report = check(doc, db)
    report["additionOptions"] = dict(addition_options(doc))
    coverage = work / "coverage" / filename(doc["headword"])
    if coverage.is_file():
        report["补编线索（核对本词覆盖和变体范围）"] = read(coverage)
    stem = filename(doc["headword"])[:-5]
    normalized = work / "jobs" / stem / "build/normalization.json"
    report["held"] = [c["code"] for c in read(normalized) if "held" in c] if normalized.exists() else []
    held = work / "held.tsv"
    if held.exists():
        with held.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, delimiter="\t")
            if not {"headword", "source"}.issubset(reader.fieldnames or []):
                raise ValueError("held.tsv 需要 headword、source 列")
            codes = dict.fromkeys(r["source"] for r in reader if r["headword"] == doc["headword"])
        if not codes.keys() <= supplements(doc).keys():
            raise ValueError(f"{doc['headword']} 暂存来源缺失或编号与本词不符，请核对 held.tsv")
        report["held"] = list(dict.fromkeys([*report["held"], *codes]))
    if not set(report["held"]) <= supplements(doc).keys():
        raise ValueError("暂存来源与底稿不符")
    refs = list(compound_references(doc, db))
    if index:
        with closing(connect(index)) as links:
            refs.extend(cross_references(doc, db, links))
    if refs or index:
        local_coverage(work, refs, scope)
        report["crossReferences"] = refs
    if (work / "blind" / stem / "answers.json").exists():
        report["blind"] = review(work, doc, "compare")
    return report


def audit(work, doc, db, index=None, scope=None):
    stem = filename(doc["headword"])[:-5]
    report = evidence_for(work, doc, db, index, scope)
    write(work / "checks" / (stem + ".review.json"), report)
    write(work / "checks" / (stem + ".audit.txt"), audit_prompt(doc, report))
    return report


def save_findings(work, doc, report, prompt, reply, model, effort):
    word = doc["headword"]
    path = work / "editorial" / filename(word)
    validate_audit(reply, sum(1 for _ in entries(doc)), report, doc=doc)
    data = path.read_bytes()
    if parse_json(data) != doc:
        raise ValueError("审核期间底稿已变化，需按新稿重新审核")
    write(work / "checks" / (path.stem + ".findings.json"),
          dict(headword=word, prompt=sha256(prompt.encode()).hexdigest(), version=VERSION, model=model,
               editorial=sha256(data).hexdigest(), effort=effort, **reply))
    return dict(status="audited", findings=len(reply["findings"]), decisions=len(reply["decisions"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / "work/structured_vocabulary")
    parser.add_argument("--index", type=Path, help="Matching phrases.sqlite for additional cross-entry evidence")
    parser.add_argument("--scope", type=Path, help="本次编纂范围，每行一词")
    parser.add_argument("action", choices=["audit", "submit", "quiz", "score"])
    parser.add_argument("words", nargs="+")
    args = parser.parse_args()
    if args.index and args.action not in ("audit", "submit"):
        parser.error("--index 只用于 audit 或 submit")
    scope = set(args.scope.read_text(encoding="utf-8-sig").splitlines()) if args.scope else None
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
            if args.action == "submit":
                dest = checks / (stem + ".findings.json")
                if dest.exists():
                    raise FileExistsError("已有审核结果，请先归档")
                report = evidence_for(args.work, doc, args.db, args.index, scope)
                prompt = audit_prompt(doc, report)
                if (read(checks / (stem + ".review.json")) != report
                        or (checks / (stem + ".audit.txt")).read_text(encoding="utf8") != prompt):
                    raise ValueError("审核材料已改变，请重新出题并审核")
                save_findings(args.work, doc, report, prompt, read(checks / (stem + ".reply.json")), "manual", "")
                print(dest)
            elif args.action == "audit":
                report = audit(args.work, doc, args.db, args.index, scope)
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
