# /// script
# requires-python = ">=3.9"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Seed v4 editorial files from read-only structure databases. Never overwrite edits."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from extract_phrase_links import norm as phrase_norm

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SUPPORTED_POS = set(json.loads((ASSETS / "entry.v4.schema.json").read_text(encoding="utf8"))["$defs"]["pos"]["enum"])
WORDS = "advice borrow expensive bank order match give go turn as if to refuse left bow".split()
PHRASALS = ["give up", "go off"]
NOTES = {"which_word", "synonyms", "mlt", "grammar", "british_american", "express",
         "langbank", "colloc", "grambox", "usagebox", "f2nbox", "hint", "thesbox"}
SCOPES = {"entry", "sense_group", "sense", "subsense", "idiom", "phrasal_verb"}
FACTS = {"grammar", "label", "region", "register", "signpost", "signpost_zh",
         "fixed_expression", "variant", "synonym", "antonym", "homonym", "sense_number",
         "pattern", "pattern_zh", "collocation", "collocation_zh", "example_collocation",
         "inflection", "verb_form", "expression_title", "level", "frequency", "pos", "pronunciation"}


def filename(headword):
    # Escape uppercase, spaces, percent and all non-ASCII bytes as well as path separators.
    return "".join(chr(b) if 97 <= b <= 122 or 48 <= b <= 57 or b == 45 else f"%{b:02x}"
                   for b in headword.encode("utf-8")) + ".json"


def validator():
    entry = json.loads((ASSETS / "entry.v4.schema.json").read_text(encoding="utf-8"))
    editorial = json.loads((ASSETS / "editorial.schema.json").read_text(encoding="utf-8"))
    for schema in (entry, editorial):
        Draft202012Validator.check_schema(schema)
    registry = Registry().with_resource("entry.v4.schema.json", Resource.from_contents(entry))
    return Draft202012Validator(editorial, registry=registry)


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def attrs(row):
    return json.loads(row["attrs"] or "{}")


def tidy(text):
    return " ".join(text.split())


def add(obj, key, value):
    if value not in obj.setdefault(key, []):
        obj[key].append(value)


def facts(source, kind):
    return [x["text"] for x in source.get("facts", []) if x["kind"] == kind]


def canonical_pos(pos):
    return {"number": "numeral", "modal verb": "modal", "auxiliary verb": "auxiliary",
            "phrasal verb": "verb"}.get(pos, pos.replace(" ", "_"))


def matches_pos(lex, entry):
    if any(ref["type"] == "inflection_of" for ref in lex.get("relations", [])):
        return False
    return bool(set(lex["pos"].split(", ")).intersection(map(canonical_pos, entry.get("pos", []))))


def grammar(raw):
    mapping = {"countable": ("countability", "countable"), "uncountable": ("countability", "uncountable"),
               "transitive": ("transitivity", "transitive"), "intransitive": ("transitivity", "intransitive"),
               "singular": ("number", "singular_only"), "plural": ("number", "plural_only"),
               "usually singular": ("number", "usually_singular"), "usually plural": ("number", "usually_plural"),
               "no passive": ("voice", "no_passive"), "often passive": ("voice", "often_passive"),
               "only before noun": ("position", "only_before_noun")}
    out = {}
    for label in raw:
        if label.strip("[]") in ("uncountable, plural", "plural, uncountable"):
            # Alternative uses in one source label, not two simultaneous constraints.
            add(out, "restrictions", "also used in the plural")
            label = "uncountable"
        for part in label.strip("[]").split(", "):
            if part not in mapping:
                add(out, "restrictions", part)
                continue
            key, value = mapping[part]
            if key in out and out[key] != value:
                if key not in ("transitivity", "countability"):
                    raise ValueError(f"Conflicting grammar: {raw}")
                value = "both"
            out[key] = value
    return out


class Tree:
    """Partition a single entry at lexical boundaries, retaining original node order."""
    def __init__(self, db, book, lookup, root):
        self.book, self.lookup, self.root = book, lookup, root["id"]
        self.rows = {r["id"]: r for r in db.execute(
            "SELECT * FROM nodes WHERE id BETWEEN ? AND ? ORDER BY id", (self.root, root["last_id"]))}
        self.anchors = dict(db.execute(
            "SELECT target_id,name FROM anchors WHERE page_id=? AND target_id BETWEEN ? AND ?",
            (self.rows[self.root]["page_id"], self.root, root["last_id"])))
        self.children = defaultdict(list)
        self.members = defaultdict(list)
        self.groups = defaultdict(list)
        owner = {}
        for i, row in self.rows.items():
            p = row["parent_id"]
            self.children[p].append(row)
            scope = owner.get(p)
            if scope == -1:
                owner[i] = -1
            elif row["kind"] == "run_on":
                # A Longman derivative has its own POS, grammar and examples.
                # Keep its address without assigning descendants to the headword.
                self.members[scope].append(row)
                owner[i] = -1
            elif row["kind"] == "box" or row["cls"] == "usagebox":
                self.members[scope].append(row)
                # Longman popup buttons contain separate nested boxes.
                owner[i] = scope if row["cls"] == "buttons" else -1
            elif row["kind"] in SCOPES:
                self.groups[scope].append(i)
                owner[i] = i
            else:
                self.members[scope].append(row)
                owner[i] = scope
        self.pos = [n["value"].lstrip(", ") for n in self.members[self.root]
                    if n["kind"] == "pos" and n["value"] and self.parent(n) in ("entryhead", "webtop")]
        head = next(n for n in self.members[self.root] if n["kind"] == "headword")
        self.word = tidy(self.text(head, {"hm"}))

    def parent(self, row):
        return self.rows[row["parent_id"]]["cls"]

    def under(self, row):
        return (self.rows[i] for i in range(row["id"] + 1, row["last_id"] + 1))

    def text(self, row, omit=()):
        parts = [row["head"] or ""]
        for ch in self.children[row["id"]]:
            if (ch["cls"] or ch["tag"]) not in omit:
                parts.append(self.text(ch, omit))
            parts.append(ch["tail"] or "")
        return "".join(parts)

    def first(self, i, kind):
        return next((r["value"] for r in self.members[i] if r["kind"] == kind), None)

    def pronunciations(self, phonetics):
        out = {}
        for accent in self.children[phonetics["id"]]:
            if accent["cls"] not in ("phons_br", "phons_n_am"):
                continue
            region = "uk" if accent["cls"] == "phons_br" else "us"
            label = ""
            for child in self.children[accent["id"]]:
                if child["cls"] == "prefix":
                    label = tidy(self.text(child))
                elif child["kind"] == "pronunciation":
                    pron = dict(ipa=child["value"].strip("/"))
                    if label in ("strong form", "weak form"):
                        pron["form"] = label.split()[0]
                    elif label:
                        pron["condition"] = label
                    add(out, region, pron)
                    label = ""
        return out

    def origin(self, i):
        result = dict(book=self.book, lookup=self.lookup, node=i)
        if i != self.root:
            result["entry"] = self.root
        if anchor := attrs(self.rows[i]).get("id") or self.anchors.get(i):
            result["anchor"] = anchor
        return result

    def note(self, row, kind):
        box = dict(node=row["id"], type=kind)
        omit = {"examples", "example", "unx", "badexa", "closed", "hintitalic", "cross"}
        for ch in self.children[row["id"]]:
            if (ch["cls"] or ch["tag"]) not in omit:
                if line := tidy(self.text(ch, omit)):
                    add(box, "lines", line)
        if kind == "hint" and (line := tidy(self.text(row, omit))):
            box["lines"] = [line]
        for n in self.under(row):
            if n["kind"] == "incorrect_example" and n["value"]:
                add(box, "errors", dict(node=n["id"], text=n["value"]))
        return box

    def oxford_collocations(self, row, result):
        for n in self.under(row):
            if n["kind"] != "collocation_list":
                continue
            siblings = self.children[n["parent_id"]]
            index = siblings.index(n)
            if not index or siblings[index-1]["cls"] not in ("unbox", "eb"):
                raise ValueError(f"Unknown collocation slot at {n['id']}")
            label = siblings[index-1]
            slot = tidy(self.text(label) + (label["tail"] or ""))
            group = dict(kind="group", slot=slot)
            for c in self.children[n["id"]]:
                if c["kind"] == "collocation":
                    if c["value"] in ("…", "..."):
                        group["truncated"] = True
                    else:
                        add(group, "items", c["value"])
            add(result["source"], "facts", dict(node=n["id"], kind="slot", text=slot, scope=row["id"]))
            if "items" in group:
                add(result, "collocations", group)

    def longman_terms(self, row, kind, terms):
        meaning = slot = None
        for n in self.under(row):
            if n["cls"] in ("heading", "colloboxheading"):
                title = tidy(self.text(n)).lstrip("–- ")
                meaning = None if title == "COLLOCATIONS" else title
                slot = None
            elif n["kind"] == "section_title":
                slot = tidy(self.text(n))
            elif n["kind"] == "collocation" and n["value"]:
                key = (meaning, slot, n["value"])
                term = terms.setdefault(key, dict(text=n["value"]))
                if meaning:
                    term["meaning"] = meaning
                if slot:
                    term["slot"] = slot
                add(term, "occurrences", dict(node=n["id"], box=row["id"], type=kind))

    def box(self, row, result, terms):
        kind = attrs(row).get("unbox") if self.book == "oaldpe" else row["cls"]
        if kind == "entry" and any(c["value"] == "COLLOCATIONS FROM THE ENTRY"
                                   for c in self.children[row["id"]]):
            kind = "fromEntry"
        if kind == "snippet":
            self.oxford_collocations(row, result)
        elif kind in ("collobox", "fromEntry"):
            self.longman_terms(row, kind, terms)
        elif kind in NOTES:
            add(result["source"], "boxes", self.note(row, kind))
        elif self.book == "oaldpe":
            slots = {"he / she / it": "thirdPersonSingular", "past simple": "past",
                     "past participle": "pastParticiple", "-ing form": "presentParticiple"}
            for row_form in self.under(row):
                if row_form["kind"] != "verb_row":
                    continue
                n = next(c for c in self.children[row_form["id"]] if c["kind"] == "verb_form")
                add(result["source"], "facts", dict(node=n["id"], kind="verb_form", text=n["value"]))
                for prefix, key in slots.items():
                    if not n["value"].startswith(prefix + " "):
                        continue
                    form = n["value"][len(prefix)+1:]
                    if form.isalpha():
                        item = dict(text=form)
                        phonetics = next((c for c in self.under(row_form) if c["cls"] == "phonetics"), None)
                        if phonetics and (ipa := self.pronunciations(phonetics)):
                            item["pronunciations"] = ipa
                        add(result.setdefault("inflections", {}), key, item)

    def collect(self, i):
        source = self.origin(i)
        result = dict(source=source)
        ox = self.book == "oaldpe"
        a = attrs(self.rows[i])
        terms, levels, direct = {}, {}, []
        for key in ("cefr", "ox3000", "ox5000"):
            if "fk"+key in a:
                source.setdefault("inherited", {})[key] = a["fk"+key]
        if "cefr" in a:
            levels["cefr"] = a["cefr"].upper()
        for size in ("3000", "5000"):
            if a.get("ox"+size) == "y":
                add(levels, "wordLists", "Oxford"+size)
        example_frames = set()
        frame = ""
        for row in self.members[i]:
            k, c, val, node = row["kind"], row["cls"], row["value"], row["id"]
            # Only a leaf's own examples can illustrate it. Boxes and run-ons
            # are partitioned out in Tree.__init__; never promote a child's text.
            if k == "pattern":
                frame = val or ""
            if k == "example_en" and val and row["sense_id"] == i and row["box_id"] is None:
                cues = [n["value"] for n in self.under(row) if n["kind"] == "example_collocation" and n["value"]]
                cue = normalize(frame or " ".join(cues))
                if not example_frames or (len(example_frames) == 1 and cue and cue not in example_frames):
                    add(source, "facts", dict(node=node, kind=k, text=val))
                    example_frames.add(cue)
                continue
            if k == "run_on":
                for n in self.under(row):
                    if n["kind"] == "derivative" and n["value"]:
                        add(source, "facts", dict(node=n["id"], kind=k, text=n["value"], scope=node))
                continue
            if k == "box" or c == "usagebox":
                self.box(row, result, terms)
                continue
            if k in ("definition_en", "definition_zh"):
                if val:
                    source.setdefault("definitions", {}).setdefault(k[-2:], []).append(val)
                continue
            if k == "phrasal_references":
                for ref in self.under(row):
                    if ref["cls"] == "Ref":
                        # A homograph number belongs to the source target, not the lookup spelling.
                        text = tidy(self.text(ref, {"xhm"}))
                        add(result, "relations", dict(type="phrasal_verb", text=text))
                        add(source, "facts", dict(node=ref["id"], kind="pvref", text=text,
                                                  targets=[attrs(ref)["href"].removeprefix("entry://")]))
                continue
            if k == "references" or c in ("crossref", "nondv"):
                ref = dict(node=node, kind=attrs(row).get("xt", "reference"), text=tidy(self.text(row)))
                for n in [row, *self.under(row)]:
                    href = attrs(n).get("href", "")
                    if href.startswith("entry://"):
                        add(ref, "targets", href[8:])
                        # Only explicit Oxford links scoped to this sense are publishable.
                        if (ox and row["parent_id"] == i and self.rows[i]["kind"] == "sense"
                                and ref["kind"] in ("syn", "opp") and n["cls"] == "Ref"):
                            heads = [tidy(self.text(x)) for x in self.under(n) if x["cls"] == "xh"]
                            lookup = href[8:].split("#")[0]
                            if len(heads) == 1 and heads[0] and lookup:
                                relation = dict(type="synonym" if ref["kind"] == "syn" else "antonym",
                                                text=heads[0])
                                if lookup != heads[0]:
                                    relation["lookup"] = lookup
                                add(result, "relations", relation)
                if ref["text"]:
                    add(source, "facts", ref)
                continue
            if ox and (m := re.fullmatch(r"ox([35])ksym(?:sub)?_([abc][12])", c or "")):
                add(levels, "wordLists", "Oxford"+m[1]+"000")
                levels.setdefault("cefr", m[2].upper())
                continue
            if ox and c == "phonetics" and self.parent(row) == "webtop":
                if ipa := self.pronunciations(row):
                    result["pronunciations"] = ipa
            if k not in FACTS or not val:
                continue
            parent = self.parent(row)
            # Mark nested labels and constraints so they cannot propagate from a
            # variant or an example to its enclosing sense or whole lexeme.
            local = row["parent_id"] == i or parent in ("entryhead", "webtop", "sensetop")
            contextual = k in ("grammar", "label", "register", "region") and not local
            add(source, "facts", dict(node=node, kind="context_" + k if contextual else k,
                                      text=val, scope=row["parent_id"]))
            if not ox:
                if k == "frequency" and re.fullmatch("[SW][123]", val):
                    levels["spoken" if val[0] == "S" else "written"] = int(val[1])
                elif k == "level" and "●" in val:
                    levels["frequencyBand"] = val.count("●")
                continue
            if k == "grammar" and parent in ("webtop", "sense", "sensetop"):
                direct.append(val)
            elif k == "pattern":
                add(result, "patterns", dict(text=val))
            # Local variants (e.g. chemist’s) keep their forms in source.facts.
            # Only the entry itself owns a lexeme-wide inflection table.
            elif k == "inflection" and parent == "inflections" and i == self.root:
                group = self.rows[row["parent_id"]]
                if tidy(group["head"] or "") == "(plural":
                    item = dict(text=val)
                    following = self.rows.get(row["last_id"]+1)
                    if following and following["parent_id"] == group["id"] and following["cls"] == "phonetics":
                        item["pronunciations"] = self.pronunciations(following)
                    add(result.setdefault("inflections", {}), "plural", item)
        if levels:
            result["levels"] = {"oxford": levels} if ox else levels
        if direct:
            result["grammar"] = grammar(direct)
        if terms:
            source["terms"] = list(terms.values())
        return result

    def oxford(self, i):
        result = self.collect(i)
        kind = self.rows[i]["kind"]
        if kind == "entry":
            result["pos"] = ", ".join(canonical_pos(p) for label in self.pos for p in label.split(", "))
        elif kind == "sense_group":
            en, zh = self.first(i, "signpost"), self.first(i, "signpost_zh")
            if en and zh:
                result["label"] = dict(en=en, zh=zh)
        elif kind == "phrasal_verb":
            if title := self.first(i, "expression_title"):
                result["pattern"] = title
        elif kind == "idiom":
            result.update(type="idiom", text=self.first(i, "expression_title"))
        for child in self.groups[i]:
            dest = {"sense": "senses", "sense_group": "senseGroups", "phrasal_verb": "senseGroups",
                    "idiom": "expressions"}[self.rows[child]["kind"]]
            result.setdefault(dest, []).append(self.oxford(child))
        return result

    def longman(self, i):
        result = self.collect(i)
        if self.pos:
            result["pos"] = self.pos
        if i != self.root:
            result["pos"] = ["verb"]
        groups = []
        numbered = defaultdict(list)
        for child in self.groups[i]:
            if self.rows[child]["kind"] == "phrasal_verb":
                add(result["source"], "facts", dict(node=child, kind="phrasal_verb",
                                                     text=self.first(child, "expression_title")))
                continue
            item = self.collect(child)
            if number := self.first(child, "sense_number"):
                numbered[number].append(child)
            if self.groups[child]:
                item["senses"] = [self.collect(j) for j in self.groups[child]]
                groups.append(item)
            else:
                if not groups or "source" in groups[-1]:
                    groups.append({"senses": []})
                groups[-1]["senses"].append(item)
        for term in result["source"].get("terms", []):
            match = re.fullmatch(r"Meaning ([0-9]+)", term.get("meaning", ""))
            if match and len(numbered[match[1]]) == 1:
                term["senseNode"] = numbered[match[1]][0]
        if len(groups) == 1 and "source" not in groups[0]:
            result.update(groups[0])
        elif groups:
            result["senseGroups"] = groups
        return result


def trees(db, book, word):
    # Oxford's indexed headword can include an hm number (bow1). Recheck the
    # actual spelling after removing that markup, even on a shared page.
    spelling = word.replace("’", "'")
    lookup = spelling.lower().replace(" ", "-").replace("'", "-") if book == "oaldpe" else spelling
    rows = db.execute("""SELECT id,last_id,lookup FROM entries WHERE headword IN (?,?)
                         UNION SELECT id,last_id,lookup FROM entries WHERE lookup=? ORDER BY id""",
                      (spelling, spelling.replace("'", "’"), lookup))
    candidates = (Tree(db, book, row["lookup"], row) for row in rows)
    return [t for t in candidates if t.word.replace("’", "'") == spelling]


def sections(block):
    # Header-only and cross-reference entries have no local sense sequence.
    return [block] if "senses" in block else block.get("senseGroups", [])


def leaves(entry):
    for group in sections(entry):
        yield from group["senses"]


def sense_rows(entry):
    """Return leaves with the nearest enclosing phrase, including Longman parent titles."""
    for block in [entry, *entry.get("expressions", [])]:
        for group in sections(block):
            for sense in group["senses"]:
                title = block.get("text") or group.get("pattern")
                forms = (facts(sense["source"], "fixed_expression")
                         or facts(group.get("source", {}), "fixed_expression"))
                yield sense, [title] if title else forms


def normalize(text):
    return tidy(unicodedata.normalize("NFKC", text).casefold().replace("’", "'")).rstrip(".")


def hints(sense, forms):
    source = sense["source"]
    definitions = source.get("definitions", {})
    for en in definitions.get("en", []):
        yield "definition", normalize(en)
    for zh in definitions.get("zh", []):
        gloss = normalize(zh)
        if len(gloss) >= 2:
            yield "whole_gloss", gloss
        for part in re.split("[,;、]", gloss):
            if re.fullmatch(r"[一-鿿]{2,}", part.strip()):
                yield "gloss", part.strip()
    for title in forms:
        for part in normalize(title).split("|"):
            key = re.sub("^(?:be |the )", "", part.strip()).removesuffix("(something)").strip()
            if key:
                yield "expression", key
    for pattern in facts(source, "pattern"):
        yield "pattern", normalize(pattern)


def lexeme_pairs(doc):
    for lex in doc["lexemes"]:
        if lex.get("source", {}).get("book") == "ldoce6":
            continue
        pos = lex["pos"]
        matches = [e for e in doc.get("longman", []) if matches_pos(lex, e)]
        basis, match = "pos", pos
        if doc.get("type") == "phrasal_verb":
            basis, match = "expression", doc["headword"]
            nodes = {c["node"] for c in lex.get("longmanCandidates", [])
                     if c["basis"] == basis and c["match"] == match}
            if nodes:
                for entry in matches:
                    if entry["source"]["node"] in nodes:
                        yield lex, entry, basis, match
                continue
            # Older drafts only recorded the literal printed title. Never infer
            # a homograph assignment merely because one of the titles is bare.
            if len(doc["lexemes"]) != 1:
                continue
            matches = [e for e in matches if match in facts(e["source"], "expression_title")]
        elif len(matches) > 1:
            ipa = {p["ipa"] for p in lex.get("pronunciations", {}).get("uk", [])}
            matches = [e for e in matches if ipa.intersection(facts(e["source"], "pronunciation")[:1])]
            basis, match = "pos_ipa", pos + " /" + ", ".join(sorted(ipa)) + "/"
        if len(matches) == 1:
            yield lex, matches[0], basis, match


def sense_candidates(doc):
    """Longman leaf -> Oxford leaf -> evidence. Never use prior editorial decisions."""
    result = defaultdict(lambda: defaultdict(set))
    for lex, lm, _, _ in lexeme_pairs(doc):
        indices = []
        for entry in (lex, lm):
            index = defaultdict(set)
            for sense, forms in sense_rows(entry):
                # Compiled drafts may already contain Longman additions.
                if entry is lex and sense["source"].get("book") == "ldoce6":
                    continue
                for key in hints(sense, forms):
                    index[key].add(sense["source"]["node"])
            indices.append(index)
        ox_index, lm_index = indices
        for key, left in lm_index.items():
            right = ox_index.get(key, set())
            if len(left) == len(right) == 1:
                src, = left
                dst, = right
                result[src][dst].add(key)
    return result


def direct_rule(candidates):
    """Conservative rule for identifying a target, not merging or copying its content."""
    if len(candidates) != 1:
        return None
    keys, = candidates.values()
    evidence = Counter(k for k, _ in keys)
    for k in ("definition", "whole_gloss"):
        if evidence[k]:
            return k
    if evidence["gloss"] >= 2:
        return "multiple_glosses"
    if evidence["expression"] and evidence["gloss"]:
        return "expression_gloss"
    if evidence["pattern"] and evidence["gloss"]:
        return "pattern_gloss"
    return None


def align(doc):
    # Seed suggestions only. Confirmed links are maintained separately in editorial.
    for lex, lm, basis, match in lexeme_pairs(doc):
        add(lex, "longmanCandidates", dict(node=lm["source"]["node"], basis=basis, match=match))
    items = {s["source"]["node"]: s for lex in doc["lexemes"] for s, _ in sense_rows(lex)
             if s["source"].get("book") != "ldoce6"}
    for src, candidates in sense_candidates(doc).items():
        for dst, keys in candidates.items():
            for basis, match in sorted(keys):
                if basis == "whole_gloss" and ("gloss", match) in keys:
                    continue
                add(items[dst], "longmanCandidates", dict(node=src, basis=basis, match=match))


def resolve_phrasal_header(ox, word, lex, verbs):
    """Link an empty phrasal page only when another Oxford entry supplies its frame."""
    parts = word.split()
    if len(parts) != 2:
        return
    base, particle = parts
    groups = sections(lex)
    if not groups:
        # A construction like "train something at/on ..." belongs to the base verb.
        matches = []
        for tree in verbs:
            if tree.pos != ["verb"]:
                continue
            for row in tree.rows.values():
                if (row["kind"] != "pattern" or not row["sense_id"] or row["box_id"]
                        or row["expression_id"] or not row["value"]):
                    continue
                tokens = row["value"].split()
                if (len(tokens) >= 3 and tokens[0] == base and tokens[1] in ("somebody", "something")
                        and particle in tokens[2].split("/")):
                    matches.append((tree, row))
        if len(matches) == 1:
            tree, row = matches[0]
            add(lex, "relations", dict(type="expression", text=row["value"], lookup=base))
            target = tree.lookup
            if anchor := tree.origin(row["sense_id"]).get("anchor"):
                target += "#" + anchor
            add(lex["source"], "facts", dict(kind="pattern_ref", node=row["id"], text=row["value"],
                                             targets=[target]))
        return
    if len(groups) != 1 or "senses" in groups[0]:
        return
    # A title-only frame may reverse the particles of a populated sibling page.
    group = groups[0]
    title = group.get("pattern", "")
    match = re.fullmatch(r"(\S+) (\w+)/(\w+)( .*)?", title)
    if not match or (match[1], match[2]) != (base, particle) or match[3] == particle:
        return
    sibling = base + " " + match[3]
    mirror = sibling + "/" + particle + (match[4] or "")
    targets = [t.origin(i) for t in trees(ox, "oaldpe", sibling) if t.pos == ["phrasal verb"]
               for i in t.groups[t.root] if t.first(i, "expression_title") == mirror
               and any(t.rows[j]["kind"] == "sense" for j in t.groups[i])]
    if len(targets) == 1:
        target = targets[0]["lookup"]
        if anchor := targets[0].get("anchor"):
            target += "#" + anchor
        add(lex, "relations", dict(type="phrasal_verb", text=sibling))
        add(lex, "patterns", dict(text=title))
        add(lex["source"], "facts", dict(kind="pattern_ref", node=group["source"]["node"],
                                         text=title, targets=[target]))
        del lex["senseGroups"]


def resolve_word_headers(doc):
    """Distinguish redirects, redundant headers and a missing POS with Longman evidence."""
    complete = [lex for lex in doc["lexemes"] if sections(lex) or lex.get("expressions") or lex.get("relations")]
    if len(complete) == len(doc["lexemes"]):
        return
    kept = []
    for lex in doc["lexemes"]:
        if lex in complete:
            kept.append(lex)
            continue
        src = lex["source"]
        expansions = [f for f in src.get("facts", []) if f["kind"] == "eq" and len(f.get("targets", [])) == 1]
        if lex["pos"] == "abbreviation" and len(expansions) == 1:
            lex["relations"] = [dict(type="expansion", text=expansions[0]["text"].removeprefix("=").strip())]
        else:
            covered = {p for other in complete if other["source"]["lookup"] == src["lookup"]
                       and other.get("pronunciations") == lex.get("pronunciations")
                       for p in other["pos"].split(", ")}
            if set(lex["pos"].split(", ")) <= covered:
                add(doc, "oxfordHeaders", src)
                continue
            matches = [other for other in doc.get("longman", []) if len(other.get("pos", [])) == 1
                       and matches_pos(lex, other) and any(s["source"].get("definitions") for s in leaves(other))]
            if len(matches) == 1:
                lex["longmanNodes"] = [matches[0]["source"]["node"]]
        kept.append(lex)
    doc["lexemes"] = kept


def repair_verb_table(word, forms):
    """Recover a duplicated, mislabelled -ing row without guessing irregular forms."""
    past = forms.get("past", [])
    participle = forms.get("pastParticiple", [])
    if forms.get("presentParticiple") or len(past) != 2 or past != participle:
        return
    stem = word.removesuffix("e")
    if {f["text"] for f in past} != {stem + "ed", stem + "ing"}:
        return
    item = next(f for f in past if f["text"] == stem + "ing")
    forms["presentParticiple"] = [item]
    for slot in ("past", "pastParticiple"):
        forms[slot] = [f for f in forms[slot] if f != item]


def local_pos(tree, i):
    return [r["value"] for r in tree.members[i] if r["kind"] == "pos"
            and (r["parent_id"] == i or tree.parent(r) == "sensetop")]


def split_uses(tree, root):
    """Separate explicit local uses without copying header constraints or verb tables."""
    extra, kept = [], []
    for sense in root.get("senses", []):
        src = sense["source"]
        i = src["node"]
        local = local_pos(tree, i)
        variants = facts(src, "variant")
        form = variants[0] if len(variants) == 1 else ""
        pos = canonical_pos(local[0]) if len(local) == 1 else None
        if not local and re.fullmatch(r"-[a-z]+", form) and any(
                r["kind"] == "usage" and r["parent_id"] == i
                and tidy(r["value"].strip("() ")) == "in adjectives" for r in tree.members[i]):
            pos = "combining_form"
        refs = [f for f in src.get("facts", []) if f["kind"] in
                ("ptof", "ptppof", "ppof", "presptof", "thirdpsof")]
        target = None
        if (root["pos"] == "verb" and len(root["senses"]) > 1 and not src.get("definitions")
                and len(refs) == 1 and len(refs[0].get("targets", [])) == 1):
            target = refs[0]["targets"][0].split("#")[0]
        if not target and (pos not in SUPPORTED_POS or pos == root["pos"]):
            kept.append(sense)
            continue
        lex = dict(source=tree.origin(i), pos="verb" if target else pos, senses=[sense])
        if target:
            lex["relations"] = [dict(type="inflection_of", text=target)]
        elif form and (pos == "combining_form" or form.casefold().rstrip("!") in
                       (tree.word.casefold(), "the " + tree.word.casefold())):
            add(sense, "patterns", dict(text=form))
        if pos != "combining_form" and "pronunciations" in root:
            lex["pronunciations"] = deepcopy(root["pronunciations"])
        extra.append(lex)
    if not extra:
        return [root]
    if kept:
        root["senses"] = kept
    else:
        del root["senses"]
    return [root, *extra] if kept or root.get("expressions") or root.get("relations") else extra


def oxford_lexemes(tree):
    if tree.pos:
        root = tree.oxford(tree.root)
        if root["pos"] == "verb":
            repair_verb_table(tree.word, root.get("inflections", {}))
        return split_uses(tree, root)
    # Some numerals put the POS on each main sense instead of the header.
    # Require the complete number + noun pattern, ignoring nested examples.
    labels = []
    for i in tree.groups[tree.root]:
        if tree.rows[i]["kind"] == "idiom":
            continue
        if tree.rows[i]["kind"] != "sense":
            return []
        local = local_pos(tree, i)
        if len(local) != 1:
            return []
        labels.append(local[0])
    if labels[:1] != ["number"] or set(labels[1:]) != {"noun"}:
        return []
    root = tree.oxford(tree.root)
    phrases = root.pop("expressions", [])
    senses = root.pop("senses")
    number = dict(root, pos="numeral", senses=senses[:1])
    noun = dict(deepcopy(root), pos="noun", senses=senses[1:])
    plural = tree.word.removesuffix("y") + ("ies" if tree.word.endswith("y") else "s")
    for phrase in phrases:
        target = noun if plural in phrase["text"].split() else number
        target.setdefault("expressions", []).append(phrase)
    return [number, noun]


def scope_links(ox, word, lex):
    """Keep raw source evidence, even when the linked POS rules out a synonym."""
    for sense in leaves(lex):
        for ref in list(sense.get("relations", [])):
            if ref["type"] not in ("synonym", "antonym"):
                continue
            targets = trees(ox, "oaldpe", ref["text"])
            if (targets and all(t.pos for t in targets)
                    and not any(matches_pos(lex, {"pos": p.split(", ")}) for t in targets for p in t.pos)
                    and not any(local_pos(t, i) for t in targets for i in t.groups[t.root])):
                sense["relations"].remove(ref)
        if not sense.get("relations"):
            sense.pop("relations", None)
    for phrase in lex.get("expressions", []):
        for group in list(phrase.get("collocations", [])):
            if group.get("slot", "").casefold().startswith(word.casefold() + " is used "):
                add(lex, "collocations", group)
                phrase["collocations"].remove(group)
        if not phrase.get("collocations"):
            phrase.pop("collocations", None)


class MissingLexeme(ValueError):
    """No matching Oxford entry. Do not confuse malformed source data with absence."""


def phrasal_nodes(lm, word, index):
    """Resolve attested Longman aliases. Keep every target of a shared key."""
    if index is not None:
        return {node: (base, entry, title) for node, base, entry, title in index.execute("""
            SELECT p.node,p.lookup,p.entry,p.title FROM form f JOIN phrase p USING(book,node)
            WHERE f.book='ldoce6' AND f.norm=? AND p.kind='phrasal_verb'""", (phrase_norm(word),))}
    # The optional index is derived from these same query pages and redirects.
    pending, seen, targets = {word}, set(), {}
    while pending:
        key = pending.pop()
        seen.add(key)
        pending.update(k for k, in lm.execute("""
            SELECT l.target_key FROM pages p JOIN links l ON l.page_id=p.id
            WHERE p.lookup=? AND l.relation='redirect'""", (key,)) if k not in seen)
        for node, base, entry in lm.execute("""
                SELECT n.id,p.lookup,n.entry_id FROM expression_sources x
                JOIN nodes n ON n.id=x.target_node JOIN pages p ON p.id=n.page_id
                WHERE x.lookup=? AND n.kind='phrasal_verb' AND n.box_id IS NULL""", (key,)):
            targets[node] = (base, entry, None)
    return targets


def phrasal_base(verbs, word, tree):
    """A stale href fragment is not enough to distinguish two homographs."""
    hm = attrs(tree.rows[tree.root]).get("hm")
    bases = []
    for verb in verbs:
        for ref in verb.collect(verb.root)["source"].get("facts", []):
            if (ref["kind"] != "pvref" or ref["text"] != word
                    or ref["targets"][0].split("#")[0] != tree.lookup):
                continue
            if hm and not any(r["cls"] == "xhm" and verb.text(r) == hm
                              for r in verb.under(verb.rows[ref["node"]])):
                continue
            bases.append(verb)
            break
    return bases[0] if len(bases) == 1 else None


def base_reading(tree):
    # Longman /tiə/ and Oxford /tɪə(r)/ use different UK conventions.
    ipa = tree.first(tree.root, "pronunciation") or ""
    return ipa.strip("/").removesuffix("(r)").replace("iə", "ɪə")


def phrasal_material(ox, lm, word, main, index):
    targets = phrasal_nodes(lm, word, index)
    # "not care for" and "get caught up in" are listed under care and catch.
    # Check explicit Oxford phrasal references, not general cross-references.
    parents = {p for p, in ox.execute("""
        SELECT p.lookup FROM links l JOIN nodes n ON n.id=l.node_id JOIN pages p ON n.page_id=p.id
        WHERE l.target_key=? AND n.cls='Ref' AND EXISTS (
            SELECT 1 FROM nodes b WHERE b.page_id=n.page_id AND b.kind='phrasal_references'
            AND n.id BETWEEN b.id AND b.last_id)""", (main[0][0].lookup,))}
    base = next(iter(parents)) if len(parents) == 1 else word.split()[0]
    verbs = trees(ox, "oaldpe", base)
    readings = defaultdict(list)
    for tree, lex in main:
        if not sections(lex) or any("senses" not in g for g in sections(lex)):
            resolve_phrasal_header(ox, word, lex, verbs)
        owner = phrasal_base(verbs, word, tree)
        if owner:
            lex["inflectionBase"] = owner.origin(owner.root)
            if ipa := base_reading(owner):
                readings[ipa].append(lex)
    pending = {node for node, (parent, _, _) in targets.items() if parent == base}
    for tree in trees(lm, "ldoce6", base):
        for node in tree.groups[tree.root]:
            if tree.rows[node]["kind"] != "phrasal_verb":
                continue
            title = tree.first(node, "expression_title")
            if node in targets:
                parent, entry, printed = targets[node]
                if parent != tree.lookup or entry != tree.root or printed not in (None, title):
                    raise ValueError(f"{word}: 朗文短语索引与结构库不一致，节点 {node}")
                pending.discard(node)
            elif title != word:
                continue
            # Each distinct structure is material, not a decision to add a sense.
            owners = [main[0][1]] if len(main) == 1 else readings[base_reading(tree)]
            if len(owners) == 1:
                add(owners[0], "longmanCandidates", dict(node=node, basis="expression", match=word))
            yield tree.longman(node)
    if pending:
        raise ValueError(f"{word}: 朗文短语节点不在源词下 {sorted(pending)}")


def word_draft(ox, lm, word, index=None):
    """Select all homographs, preserving the actual lookup key in each source."""
    main = [(tree, lex) for tree in trees(ox, "oaldpe", word) for lex in oxford_lexemes(tree)]
    if not main:
        raise MissingLexeme(f"{word}: no Oxford lexeme with a POS and this spelling")
    doc = dict(schemaVersion=4, structureVersion=1, type="word", headword=word,
               lexemes=[lex for _, lex in main])
    if all(tree.pos == ["phrasal verb"] for tree, _ in main):
        doc["type"] = "phrasal_verb"
        other = list(phrasal_material(ox, lm, word, main, index))
    else:
        other = [t.longman(t.root) for t in trees(lm, "ldoce6", word)]
    if other:
        doc["longman"] = other
    if doc["type"] == "word":
        resolve_word_headers(doc)
        for lex in doc["lexemes"]:
            scope_links(ox, word, lex)
            variants = facts(lex["source"], "variant")
            if (len(doc["lexemes"]) == 1 and len(variants) == 1
                    and not facts(lex["source"], "context_label")
                    and set(facts(lex["source"], "label")) &
                    {"(both British English)", "(both North American English)"}):
                add(doc, "variants", variants[0])
    return doc


def sample(ox, lm):
    for word in WORDS + PHRASALS:
        doc = word_draft(ox, lm, word)
        align(doc)
        yield doc


def export(db_dir, output):
    check = validator()
    with closing(connect(db_dir / "oaldpe.sqlite")) as ox, closing(connect(db_dir / "ldoce6.sqlite")) as lm:
        documents = list(sample(ox, lm))
    for doc in documents:
        for error in check.iter_errors(doc):
            raise ValueError(f"{doc['headword']} {error.json_path}: {error.validator} {error.validator_value}")
    output.mkdir(parents=True, exist_ok=False)
    for doc in documents:
        with (output / filename(doc["headword"])).open("x", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
    print(f"{len(documents)} validated editorial files in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db_dir", type=Path)
    parser.add_argument("output", type=Path, help="new editorial directory")
    args = parser.parse_args()
    export(args.db_dir, args.output)
