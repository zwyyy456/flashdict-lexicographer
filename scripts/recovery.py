"""Reopen only failed words, keeping independent evidence, editing and verification."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from time import time_ns

from export_editorial import connect
from followup import FIELDS
from word_v4 import filename, read, write

GUIDE = """按证据裁定实际缺口。区分收义与标频，重要用法可按确证范围收录，未证实的频率和标签不写。缺关键证据且无网页用 need_web，查后仍不足用 unknown。
保留互补例句。变体 relations 用 [{"type":"variant","text":"…"}]，notes 用 [{"type":"usage","zh":"…"}]。
词形各槽为 [{"text":"…"}]，英美读音用 [{"ipa":"…","condition":"适用义项"}]。同一来源新增同音同词性时复用新词元号。"""
GUIDE += "\n" + "；".join(f"{layer} {','.join(sorted(fields))}" for layer, fields in FIELDS.items())


def groups(words, cases, limit=3):
    group = []
    size = 0
    for word in sorted(words):
        if group and (len(group) == limit or size + len(cases[word]) > 6):
            yield group
            group, size = [], 0
        group.append(word)
        size += len(cases[word])
    if group:
        yield group


def numbered_references(con, node):
    """Resolve a numbered reference inside the citing book only."""
    # Range-scan the one entry. A self-join builds an index over the whole dictionary.
    refs = {}
    for parent, kind, text in con.execute("""
            SELECT parent_id,kind,value FROM nodes WHERE id BETWEEN ? AND (SELECT last_id FROM nodes WHERE id=?)
              AND kind IN ('reference_headword','reference_homonym') ORDER BY id""", (node, node)):
        refs.setdefault(parent, []).append((kind, text))
    for pair in refs.values():
        if [k for k, _ in pair] != ["reference_headword", "reference_homonym"]:
            continue
        row = dict(lookup=pair[0][1], number=pair[1][1])
        for first, last in con.execute("SELECT first_id,last_id FROM pages WHERE lookup=? AND type='entry'",
                                       (row["lookup"],)):
            entries = con.execute("""
                SELECT entry_id FROM nodes WHERE id BETWEEN ? AND ? AND kind='homonym' AND value=?
                ORDER BY id""", (first, last, row["number"]))
            for entry, in entries:
                meaning = con.execute("""
                    SELECT value FROM nodes WHERE id BETWEEN ? AND ?
                    AND entry_id=? AND kind='definition_en' ORDER BY id LIMIT 1""", (first, last, entry)).fetchone()
                if meaning and meaning[0]:
                    yield dict(row, entry=entry, firstDefinition=meaning[0])


def disputed_sources(doc, questions, db):
    """Show scope and adjacent patterns only for disputed senses and links."""
    import re
    from export_editorial import MissingLexeme, word_draft
    from mode_b import entries, supplements

    codes = set(re.findall(r"(?<![A-Za-z0-9])[OL][1-9]\d*", questions))
    targets = dict.fromkeys(link["text"] for lex in doc["lexemes"] for link in lex.get("relations", [])
                            if link.get("type") == "phrasal_verb" and link["text"] in questions)
    result = {}
    if not (codes or targets):
        return result
    with closing(connect(db / "oaldpe.sqlite")) as ox, closing(connect(db / "ldoce6.sqlite")) as lm:
        if codes:
            senses = [s for *_, s in entries(doc) if s["source"]["book"] == "oaldpe"]
            by_code = {f"O{i}": s for i, s in enumerate(senses, 1)}
            by_code.update({k: s for k, (_, _, s) in supplements(doc).items()})
            facts = {}
            for key in sorted(codes.intersection(by_code)):
                source = by_code[key]["source"]
                rows = source.get("facts", [])
                if not any(f["kind"] in ("context_label", "label", "grammar", "pattern") for f in rows):
                    continue
                # Older drafts lack examples. Read the ordered source, retaining
                # actual parents to distinguish a pattern label from a sense label.
                con = ox if key.startswith("O") else lm
                node = source["node"]
                rows = [list(row) for row in con.execute("""
                    SELECT id,parent_id,kind,value FROM nodes
                    WHERE id BETWEEN ? AND (SELECT last_id FROM nodes WHERE id=?)
                      AND kind IN ('pattern','label','context_label','grammar','example_en','fixed_expression')
                    ORDER BY id LIMIT 24""", (node, node))]
                if rows:
                    facts[key] = [node, rows]
            if facts:
                result["争议原义节选 [义节点,[[节点,父节点,类型,原文]]]"] = facts
        links = {}
        for target in targets:
            try:
                ref = word_draft(ox, lm, target)
            except MissingLexeme:
                continue
            rows = [[s["source"]["node"], group.get("pattern"), s["source"]["definitions"]["en"]]
                    for _, _, group, s in entries(ref) if s["source"].get("definitions", {}).get("en")]
            if rows:
                links[target] = rows
        if links:
            result["牛津独立词头 [节点,句型,义]，仅核归属，补编另验"] = links
    return result


def local_material(owner, word, doc, db):
    """Audit R numbers belong to the original entry, before edits renumbered its senses."""
    material = {}
    if owner:
        path = owner / "checks" / (filename(word)[:-5] + ".review.json")
        if path.is_file():
            audit = read(path)
            if audit.get("headword") != word:
                raise ValueError(f"{word} 审核记录的词头不符")
            if audit.get("overlap"):
                material["原稿重合对照（原稿义序，勿照抄）"] = audit["overlap"]
    # Flattened phrase titles can hide whether a region applies to the main
    # form or to a nested variant. Keep the parent IDs for the reviewer.
    headers = []
    for lex in doc["lexemes"]:
        for group in [lex, *lex.get("senseGroups", []), *lex.get("expressions", [])]:
            source = group.get("source")
            if not source or source.get("book") != "oaldpe":
                continue
            facts = [f for f in source.get("facts", [])
                     if f["kind"] in ("label", "context_label", "variant", "pronunciation")]
            if facts:
                headers.append(dict(node=source["node"], lookup=source.get("lookup"), facts=facts))
    if headers:
        material["原书标签（相同 scope 表示同一层）"] = headers
        parents = {f["scope"] for row in headers for f in row["facts"] if f.get("scope")}
        if parents:
            with closing(connect(db / "oaldpe.sqlite")) as con:
                material["scope 层级"] = [dict(r) for node in sorted(parents) for r in con.execute(
                    "SELECT id, parent_id, cls FROM nodes WHERE id=?", (node,))]
    ipa = {lex["source"]["node"]: [f["text"] for f in lex["source"].get("facts", [])
                                  if f["kind"] == "pronunciation"] for lex in doc.get("longman", [])}
    if any(ipa.values()):
        material["朗文词元读音（空表不推断）"] = ipa
    for book, section in (("ldoce6", "longman"), ("oaldpe", "lexemes")):
        nodes = [lex["source"]["node"] for lex in doc.get(section, []) if lex["source"]["book"] == book]
        if nodes:
            with closing(connect(db / (book + ".sqlite"))) as con:
                refs = [item for node in nodes for item in numbered_references(con, node)]
            if refs:
                material[book + " 原书同形词编号对照"] = refs
    return material


def repair_group(root, number, words, cases, owners, errors, client, db, *, refresh=True):
    import rolling
    hints = {w: str(errors[w])[:700] + "\n" + GUIDE for w in words}
    rolling.log(f"专项第 {number} 组核实 {words}")
    group = {w: cases[w] for w in words}
    result = rolling.process_group(root, number, group, owners, client, db, feedback=hints,
                                   refresh=refresh, search_client=rolling.attach_researcher(client))
    row = dict(words=words, accepted=result["accepted"], failed=result["failed"])
    write(root / "rolling/recovery/results" / f"{number}.json", row)
    rolling.log(f"专项第 {number} 组独立验收通过 {row['accepted']}，未通过 {sorted(row['failed'])}")
    return row


def recover(root, pending, cases, owners, failures, client, db, parallel, replay, progress):
    """Re-check successful repairs with the original cases and publication validators."""
    import rolling
    from acceptance import Replay
    rolling.attach_researcher(client)
    candidates = {w for w in pending if w in failures and cases.get(w)}
    for attempt, limit in enumerate((3, 1, 1), 1):
        if not candidates or client.blocked or client.limits.blocked:
            return
        # A failed integrity check must not be replaced by a newly generated decision.
        eligible = [w for w in candidates if not any(s in failures[w] for s in
                    ("校验失败：来源", "验收记录不符", "来源校验失败", "版本变化", "题面已变化", "请先归档"))]
        # Escalate unresolved editorial issues once. Never recycle a failed
        # integrity check, a blocked CLI, or an unrelated operational error.
        if attempt == 3:
            eligible = [w for w in eligible if any(s in failures[w] for s in
                        ("证据不足", "独立验收未通过", "回稿校验失败", "查证引用未匹配"))]
        if not eligible:
            return
        hints = {w: failures[w] for w in eligible}
        if attempt == 3:
            for word in eligible:
                hints[word] = ("专项裁定：只查最小争议点。按义项核实，不要混同词形、语域和地域。"
                               "若争议是收录范围，请查有明确收词依据的当代学习词典或分义语料。"
                               "若争议在结构，请按原稿层级保留措辞和例句。证据不足继续挂起。\n" + hints[word])
        if len(eligible) <= parallel:
            limit = 1
        jobs = list(groups(eligible, cases, limit))
        number = time_ns()
        progress(attempt, len(eligible))
        with ThreadPoolExecutor(max_workers=min(parallel, len(jobs))) as pool:
            tasks = {pool.submit(repair_group, root, number + i, group, cases, owners,
                                 {w: hints[w] for w in group}, client, db): group
                     for i, group in enumerate(jobs)}
            for task in as_completed(tasks):
                group = tasks[task]
                try:
                    result = task.result()
                except Exception as exc:
                    rolling.log(f"专项组 {group} 未完成，保留原问题 {str(exc)[:200]}")
                    continue
                failures.update(result["failed"])
                for word in result["accepted"]:
                    replay(word, Replay(client.settings))
                progress(attempt, len(candidates.intersection(failures)))
        candidates.intersection_update(failures)
