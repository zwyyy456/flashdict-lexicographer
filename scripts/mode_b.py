"""Build a single word's writing task, then merge only author-owned fields."""
from copy import deepcopy
import re

from quality import QUALITY
from export_editorial import (SUPPORTED_POS, add, canonical_pos, facts, grammar, leaves, lexeme_pairs,
                              matches_pos, normalize, sections)

PROMPT = QUALITY + "\n" + """独立编写 FlashDict。只读本题，输出纯 JSON 至 source.json。
{"lexemes":[{"senses":[{"definition":{"zh":"精确中释","en":"简明英文释义"},"examples":[{"en":"能区分本义的原创例句","zh":"自然中译"}]}]}]}
按牛津 O 的词元、组、义和短语原序写，不合并、删拆或重排。逐项核对朗文 L 与跨条归属。重要用法融入现义，独立缺义按权限增补。
英释优先 A2–B1，避免循环和生僻同义词。每义至少一例，含目标形式。重要用法加互补例句。逐例反选，核对例译。
必要的 notes 用 [{"type":"usage","zh":"…"}]，type 也可为 common_mistake 或 distinction。首稿不写 explanation。词形、标签、搭配表和关系由程序处理。"""


def entries(doc):
    for lex in doc["lexemes"]:
        for block in [lex, *lex.get("expressions", [])]:
            for group in sections(block):
                for sense in group["senses"]:
                    yield lex, block, group, sense


def supplements(doc):
    rows = ((e, g, s) for e in doc.get("longman", [])
            for g in sections(e) for s in g["senses"])
    return {f"L{i}": row for i, row in enumerate(rows, 1)}


def values(block, *kinds):
    source = block.get("source", {})
    return [value for kind in kinds for value in facts(source, kind)]


def detail(block, writing=False):
    source = block.get("source", {})
    parts = values(block, "signpost", "grammar", "label", "region", "register", "fixed_expression",
                   "variant", "inflection", "ptppof", "ptof", "ppof", "presptof", "thirdpsof",
                   "plof", "singof", "comparof")
    parts.extend("释义见 " + ref for ref in values(block, "defat"))
    for lang in ("en", "zh"):
        parts.extend(source.get("definitions", {}).get(lang, []))
    parts.extend(values(block, "pattern", "collocation"))
    marks = values(block, "example_collocation")
    if marks:
        parts.append("例中片段 " + ", ".join(dict.fromkeys(marks)))
    if writing:
        return " · ".join(dict.fromkeys(parts))
    for kind, label in (("synonym", "同义词"), ("antonym", "反义词")):
        parts.extend(f"{label} {text}" for text in values(block, kind))
    for group in block.get("collocations", []):
        if group["kind"] == "group":
            parts.append(group["slot"] + " " + ", ".join(group["items"]))
        else:
            parts.append(group["text"])
    return " · ".join(dict.fromkeys(parts))


def boxes(block, writing=False):
    source = block.get("source", {})
    for box in source.get("boxes", []):
        if box.get("lines") and (not writing or box["type"] in ("grammar", "grambox", "usagebox", "hint", "f2nbox")):
            yield box["type"] + " " + " ".join(box["lines"])
        if box.get("errors"):
            yield "误例勿仿 " + " / ".join(e["text"] for e in box["errors"])
    if not writing and source.get("terms"):
        yield "搭配 " + " | ".join(t["text"] for t in source["terms"])


def fixed_phrases(group, sense):
    forms = values(sense, "fixed_expression") or values(group, "fixed_expression")
    return [form for form in forms if len(form.split()) > 1 or compound_heads(form)]


def compound_heads(form):
    parts = re.sub(r" etc\.?$", "", form).split("/")
    return parts if all(re.fullmatch(r"[A-Za-z]+(?:-[A-Za-z]+)+", p) for p in parts) else []


def phrasal_frame(headword, title):
    """Only object slots and a separability mark may interrupt the head."""
    words = title.replace("↔", " ").split()
    slots = {"somebody", "something", "somebody/something", "something/somebody"}
    fixed = [w for w in words if w not in slots and not (w.startswith("(") and w.endswith(")") and w[1:-1] in slots)]
    return bool(fixed) and words[0] == fixed[0] and " ".join(fixed) == headword


def main_frame(doc, row):
    """Recognize attested frames that belong on a main sense, not a separate idiom."""
    entry, group, sense = row
    forms = fixed_phrases(group, sense)
    if len(forms) != 1 or not sense["source"].get("definitions"):
        return None
    title = forms[0]
    head = re.escape(doc["headword"])
    if doc.get("structureVersion") and entry.get("pos") == ["noun"]:
        if title in ("the " + doc["headword"], "play " + doc["headword"]) and missing_pos(doc, entry):
            return title
        if re.fullmatch(r"an? [a-zA-Z]+(?:/[a-zA-Z]+)+ etc\.? " + head, title):
            return "a/an … " + doc["headword"]
    if entry.get("pos") != ["verb"]:
        return None
    if doc["type"] == "phrasal_verb" and phrasal_frame(doc["headword"], title):
        return title
    if doc.get("structureVersion"):
        if title == "be " + doc["headword"] and title.endswith("ed"):
            return title
        if title == "be " + doc["headword"].removesuffix("e") + "ed" and missing_pos(doc, entry):
            return title
        if any(title == "be " + f["text"] for lex in doc["lexemes"] if matches_pos(lex, entry)
               for f in lex.get("inflections", {}).get("presentParticiple", [])):
            return title
    if re.fullmatch(head + r" [£$€]\d[\d,.]*(?:/[£$€]\d[\d,.]*)* etc\.?", title):
        return title
    match = re.fullmatch(r"be (\w+) (?:\(\w+\) )?[a-z]+(?:/[a-z]+)+ etc (?:somebody|something)", title)
    if match and any(match[1] == form["text"] for lex in doc["lexemes"] if matches_pos(lex, entry)
                     for form in lex.get("inflections", {}).get("pastParticiple", [])):
        return title
    return None


def missing_pos(doc, entry):
    """Require a single, unambiguous missing POS."""
    if (doc.get("structureVersion") and doc["type"] == "word"
            and entry.get("pos") == ["adjective", "adverb"] and len(list(leaves(entry))) == 1):
        existing = {pos for lex in doc["lexemes"] if lex["source"]["book"] == "oaldpe"
                    for pos in lex["pos"].split(", ")}
        if "adjective" in existing and "adverb" not in existing:
            return "adverb"
        if not existing.intersection(entry["pos"]):
            return "adjective, adverb"
        return None
    if doc["type"] != "word" or len(entry.get("pos", [])) != 1:
        return None
    raw = entry["pos"][0]
    pos = canonical_pos(raw)
    if raw == "phrasal verb" or pos not in SUPPORTED_POS or "," in pos:
        return None
    if any(matches_pos(lex, entry) for lex in doc["lexemes"] if lex["source"]["book"] == "oaldpe"):
        return None
    return pos


def phrase_title(doc, group, sense):
    """Keep the attested title, including a single slot with parallel spellings."""
    forms = values(sense, "fixed_expression") or values(group, "fixed_expression")
    if len(forms) != 1 or not sense["source"].get("definitions"):
        return None
    title = forms[0]
    words = normalize(title).split()
    if "/" in title and len(phrase_forms(title)) < 2:
        return None
    head = normalize(doc["headword"])
    forms = {head}
    # A directly attested noun phrase can use a regular plural (the facilities).
    if any(entry.get("pos") == ["noun"] and entry["source"]["node"] == sense["source"].get("entry")
           for entry in doc.get("longman", [])):
        if re.search("[^aeiou]y$", head):
            forms.add(head[:-1] + "ies")
        else:
            forms.add(head + ("es" if re.search("(s|x|z|ch|sh)$", head) else "s"))
    tokens = normalize(title.replace("/", " ")).split()
    if (len(words) > 1 and forms.intersection(words)
            and not {"etc", "sb", "sth"} & {w.removesuffix("'s") for w in tokens}
            and len([w for w in words if w.removesuffix("'s") not in {"somebody", "something"}]) >= 2
            and re.fullmatch(r"[\w’' /-]+", title)):
        return title
    return None


def phrase_key(text):
    # Capitalization can distinguish senses, e.g. "the mob" and "the Mob".
    return " ".join(text.replace("’", "'").split())


def phrase_forms(title):
    """Compare alternatives only for matching. Never publish invented headings."""
    key = phrase_key(title)
    slots = [word for word in key.split() if "/" in word]
    if len(slots) > 1:
        # Keep alternatives in their original slots. Never combine them into
        # unattested full phrases or reorder the published title.
        return {" ".join("/".join(sorted(token.split("/")))
                         if re.fullmatch(r"[A-Za-z]+(?:/[A-Za-z]+)+", token) else token
                         for token in key.split())}
    if not slots or not re.fullmatch(r"[A-Za-z]+(?:/[A-Za-z]+)+", slots[0]):
        return {key}
    return {key.replace(slots[0], word) for word in slots[0].split("/")}


def matching_expressions(lex, title):
    """Return all possible destinations and whether any match is only partial."""
    wanted = phrase_forms(title)
    matches = []
    partial = False
    for block in lex.get("expressions", []):
        existing = {key for form in [block["text"], *block.get("variants", [])]
                    for part in form.split("|") for key in phrase_forms(part)}
        if wanted & existing:
            matches.append(block)
            partial = partial or not wanted.issubset(existing)
    return matches, partial


def existing_titles(lex, title):
    # Some sources list complete questions, e.g. "no kidding?/are you kidding?".
    alternatives = re.split(r"(?<=\?)/", title)
    matches = []
    for form in alternatives:
        for key in dict.fromkeys((form, form.rstrip("?"))):
            found, partial = matching_expressions(lex, key)
            if partial:
                return []
            matches.extend(b for b in found if b not in matches)
    return matches


def phrasal_owner(doc, lex, entry):
    # normalize_additions uses a shallow copy of the lexeme with a private
    # expressions list. Compare the Oxford node, not the dictionary object.
    return any(owner["source"]["node"] == lex["source"]["node"]
               and other["source"]["node"] == entry["source"]["node"]
               for owner, other, _, _ in lexeme_pairs(doc))


def addition_route(doc, row, lex):
    """A route only authorizes a destination. The writer must still establish a missing meaning."""
    entry, group, sense = row
    if not matches_pos(lex, entry):
        return None, "词性不匹配"
    if doc["type"] == "phrasal_verb" and not phrasal_owner(doc, lex, entry):
        return None, "短语来源与目标词元不匹配"
    forms = fixed_phrases(group, sense)
    if any(compound_heads(form) for form in forms):
        return None, "复合词须查独立词条"
    if not sense["source"].get("definitions"):
        return None, "缺少独立释义"
    if not forms:
        return "add_sense", "主词义"
    if frame := main_frame(doc, row):
        return "add_sense", "句型 " + frame
    title = phrase_title(doc, group, sense)
    if not title:
        existing = existing_titles(lex, forms[0]) if len(forms) == 1 else []
        if len(existing) == 1:
            return "add_expression", existing[0]["text"]
        if existing:
            return None, "多个已有短语匹配，编纂须核实后直接写在对应已有短语末尾"
        return None, "固定表达标题或归属不明确"
    matches, partial = matching_expressions(lex, title)
    if partial or len(matches) > 1:
        return None, "固定表达与已有标题部分重合或有多个目标"
    return "add_expression", title


def addition_options(doc):
    used = {s["source"]["node"] for *_, s in entries(doc) if s["source"]["book"] == "ldoce6"}
    for code, row in supplements(doc).items():
        if row[2]["source"]["node"] in used:
            yield code, "已增补，不再追加"
            continue
        options = []
        pv = doc["type"] == "phrasal_verb"
        reason = "短语来源与目标词元不匹配" if pv else "无对应词性"
        for i, lex in enumerate(doc["lexemes"], 1):
            if matches_pos(lex, row[0]) and (not pv or phrasal_owner(doc, lex, row[0])):
                op, reason = addition_route(doc, row, lex)
                if op:
                    options.append(f"{reason} {op} 词元{i}")
        if pos := missing_pos(doc, row[0]):
            op, reason = addition_route(doc, row, {"pos": pos})
            if op == "add_sense":
                options.append(f"牛津缺 {pos}，编纂可另增词元，修订限 manual")
            elif op:
                reason = "缺少对应词元"
        yield code, " / ".join(options) or f"不可自动增补（{reason}），核对现义或交审核"


def author_text(doc, hints=()):
    lines = [PROMPT]
    if any(lex.get("expressions") for lex in doc["lexemes"]):
        lines.append('已有短语按原序另放所属词元的 "expressions":[{"senses":[正文]}]，不回传标题。')
    if any(not sections(lex) and (lex.get("expressions") or lex.get("relations")) for lex in doc["lexemes"]):
        lines.append('只有短语或跨条引用的词元仍保留，主词无义时写 "senses":[]。独立成条的内容不在这里编写。')
    if any("senseGroups" in b for lex in doc["lexemes"] for b in [lex, *lex.get("expressions", [])]):
        lines.append("组仅供理解。同一词元或短语的各组按序连续写入同一个 senses。")
    if doc.get("longman"):
        lines.append('只补重要独立缺义。add_sense 和 add_expression 均追加到指定词元 senses 末尾，每义标 "source":"L数字"，'
                     '每个 L 只用一次。程序保留句型、归入短语。只交 source、definition、examples 和必要 notes。')
        if any(missing_pos(doc, e) for e in doc["longman"]):
            lines.append('允许补词性时在 lexemes 末尾追加 {"senses":[…]}，逐义标 source，不填 pos。')
        lines.extend(f"{key} {hint}" for key, hint in addition_options(doc))
    return "\n".join([*lines, "", "分义与用法参考", materials(doc, hints, writing=True)])


def materials(doc, hints=(), *, writing=False):
    seen = set()

    def examples(sense):
        for text in values(sense, "example_en"):
            key = normalize(text)
            if key and key not in seen:
                seen.add(key)
                yield "原书例证 " + text

    lines = ["词头 " + doc["headword"]]
    sources = supplements(doc)
    codes_by_node = {s["source"]["node"]: key for key, (_, _, s) in sources.items()}
    n = 0
    for k, lex in enumerate(doc["lexemes"], 1):
        ipa = ", ".join(x["ipa"] for x in lex.get("pronunciations", {}).get("uk", []))
        lines.append(f"词元{k} {lex['pos']} {ipa} {detail(lex, writing)}")
        if not sections(lex) and not lex.get("expressions") and not lex.get("relations"):
            keys = [key for key, (entry, _, _) in sources.items()
                    if entry["source"]["node"] in lex.get("longmanNodes", [])]
            lines.append("牛津仅有词头。按朗文 " + "、".join(keys) + " 补写本词性正文，每义标 source。")
        lines.extend(boxes(lex, writing))
        for block in [lex, *lex.get("expressions", [])]:
            if block is not lex:
                lines.append("短语 " + block["text"] + " " + detail(block, writing))
                lines.extend(boxes(block, writing))
            for group in sections(block):
                if group is not block:
                    label = group.get("pattern", group.get("label", {}).get("en", ""))
                    lines.append("组 " + (label or "（无标题）") + " " + detail(group, writing))
                    lines.extend(boxes(group, writing))
                for sense in group["senses"]:
                    # During review the merged tree also contains Longman additions.
                    # Never present them as independent Oxford evidence.
                    if sense["source"]["book"] == "ldoce6":
                        code = codes_by_node[sense["source"]["node"]]
                        lines.append(f"正文已增补自 {code}，原义见下方朗文资料。")
                        continue
                    n += 1
                    lines.append(f"O{n} " + detail(sense, writing))
                    lines.extend(examples(sense))
                    lines.extend(boxes(sense, writing))
        if refs := values(lex, "pvref"):
            lines.append("独立成条 " + ", ".join(refs))
        elif not sections(lex):
            for link in lex.get("relations", []):
                lines.append("参见 " + link.get("lookup", link["text"]))
    codes = iter(sources)
    for entry in doc.get("longman", []):
        title = " | ".join(values(entry, "expression_title"))
        lines.append(" ".join(filter(None, ("朗文", ", ".join(entry.get("pos", [])), title, detail(entry, writing)))))
        lines.extend(boxes(entry, writing))
        if not sections(entry):
            lines.extend(values(entry, "reference", "phrasal_verb"))
        for group in sections(entry):
            if group is not entry:
                lines.extend(boxes(group, writing))
            prefix = detail(group, writing) if group is not entry else ""
            for sense in group["senses"]:
                lines.append(next(codes) + " " + " ".join(filter(None, (prefix, detail(sense, writing)))))
                lines.extend(examples(sense))
                lines.extend(boxes(sense, writing))
    if hints:
        lines.append("跨条候选仅供核义，同形异义仍可补。")
        lines.extend("· " + row for row in hints)
    return "\n".join(lines) + "\n"


def add_labels(block):
    for raw in values(block, "label", "region", "register"):
        for text in raw.strip("()").split(", "):
            if "English" in text:
                key = "region"
                if text in ("both British English", "both North American English"):
                    text = text.removeprefix("both ")
            elif text in ("informal", "formal", "rather formal", "spoken", "slang", "literary",
                          "especially spoken", "written", "very informal", "very formal"):
                key = "register"
            elif text in ("old-fashioned", "old use"):
                key = "time"
            elif text in ("disapproving", "ironic", "humorous", "approving"):
                key = "attitude"
            elif text in ("offensive", "taboo"):
                key = "sensitivity"
            else:
                continue
            add(block.setdefault("labels", {}), key, text)


def scope_usage(doc):
    """Keep Oxford header restrictions on their own uses when a child diverges."""
    if not doc.get("structureVersion"):
        return
    for lex in doc["lexemes"]:
        for block in [lex, *lex.get("expressions", [])]:
            if block["source"]["book"] != "oaldpe":
                continue
            rows = [(g, s) for g in sections(block) for s in g["senses"]]
            original = [(g, s) for g, s in rows if s["source"]["book"] == "oaldpe"]
            if not original:
                continue
            for field, keys in (("grammar", ("countability", "number", "transitivity", "position", "voice")),
                                ("labels", ("region", "register", "attitude", "time"))):
                header = block.get(field, {})
                for key in keys:
                    if key not in header:
                        continue
                    # An explicit local value takes precedence. Never rewrite a labelled group
                    # or propagate a restriction into an unrelated supplemental sense.
                    different = any(key in item.get(field, {}) and item[field][key] != header[key]
                                    for g, s in original for item in (g, s) if item is not block)
                    if not different and len(original) == len(rows):
                        continue
                    value = header.pop(key)
                    for group, sense in original:
                        if group is block or key not in group.get(field, {}):
                            sense.setdefault(field, {}).setdefault(key, deepcopy(value))
                if not header:
                    block.pop(field, None)


def origin(block):
    return {k: block["source"][k] for k in ("book", "lookup", "entry", "node", "anchor") if k in block["source"]}


def added_blocks(blocks):
    started = False
    reviewed = False
    for block in blocks:
        if "reviewSources" in block and block["source"]["book"] != "review":
            raise ValueError("仅查证新增的词元可记录独立来源")
        if block["source"]["book"] == "review":
            reviewed = True
            # The first sense anchors the block. A different decision requires
            # its own independent, ordered source record on the lexeme.
            source = block["source"]
            senses = block.get("senses")
            if not senses or senses[0]["source"] != source:
                raise ValueError("查证增补必须有同来源的独立义项")
            separate = [s["source"] for s in senses[1:]
                        if s["source"] != dict(source, node=s["source"].get("node"))]
            if separate != block.get("reviewSources", []) or any(s["book"] != "review" for s in separate):
                raise ValueError("查证增补与独立来源记录不符")
        elif reviewed:
            raise ValueError("查证增补必须放在序列末尾")
        elif block["source"]["book"] == "ldoce6":
            started = True
            yield block
        elif started:
            raise ValueError("增补词元或短语只能放在原有序列末尾")


def distinct_readings(left, right):
    """Separate same-POS homographs only with distinct UK and US readings."""
    for region in ("uk", "us"):
        a, b = [{re.sub(r"[\s/ˈˌ.ː()]", "", item["ipa"]) for item in
                 lex.get("pronunciations", {}).get(region, [])} for lex in (left, right)]
        if not a or not b or "" in a | b or a & b:
            return False
    return True


def separated_longman(doc, lex, entry):
    """Allow a mapped supplement to leave a mixed POS or unrelated inflection table."""
    numeric = lex["pos"] == "noun" and entry.get("pos") == ["number", "noun"]
    if (doc["type"] != "word" or (not numeric and entry.get("pos") != [lex["pos"]]) or not lex.get("senses")
            or "inflections" in lex or "expressions" in lex):
        return False
    sources = {s["source"]["node"]: s["source"] for s in leaves(entry)}
    if any(sources.get(s["source"]["node"]) != s["source"] for s in lex["senses"]):
        return False
    node = entry["source"]["node"]
    parents = [l for l in doc["lexemes"] if l["source"]["book"] == "oaldpe"
               and matches_pos(l, entry)]
    if numeric:
        return (len(parents) == 1 and parents[0]["pos"] == "numeral"
                and node in parents[0].get("longmanNodes", [])
                and all(set(values(s, "grammar")) & {"[countable]", "[uncountable]"}
                        for s in lex["senses"]))
    if parents and all(distinct_readings(lex, other) and node not in other.get("longmanNodes", [])
                       for other in parents):
        return True
    if len(parents) != 1 or node not in parents[0].get("longmanNodes", []):
        return False
    parent = parents[0]
    if parent["pos"] not in values(parent, "pos") or any(
            s["source"].get("entry") == node and s["source"]["book"] == "ldoce6"
            for s in leaves(parent)):
        return False
    if "," in parent["pos"]:
        return any(s["source"]["book"] == "oaldpe" for s in leaves(parent))
    # A source-attested inflected form of a different verb must not inherit
    # the regular paradigm of the headword's own expressions.
    return (lex["pos"] == "verb" and bool(parent.get("inflections")) and bool(parent.get("expressions"))
            and bool(values(parent, "verb_form")) and not list(leaves(parent))
            and all(any(ref and ref != doc["headword"] for ref in values(s, "reference"))
                    for s in lex["senses"]))


def validate_containers(doc):
    sources = {e["source"]["node"]: e for e in doc.get("longman", [])}
    added = set()
    for lex in added_blocks(doc["lexemes"]):
        node = lex["source"]["node"]
        entry = sources.get(node)
        if not entry or origin(lex) != origin(entry) or lex.get("longmanNodes") != [node]:
            raise ValueError("增补词元的朗文来源不符")
        if lex["pos"] in added or (lex["pos"] != missing_pos(doc, entry) and not separated_longman(doc, lex, entry)):
            raise ValueError("增补词元的词性重复、不明确或与朗文不符")
        if not any(s["source"].get("definitions") for s in leaves(lex)):
            raise ValueError("增补词元需要独立的主词义项")
        added.add(lex["pos"])
    for lex in doc["lexemes"]:
        if lex["source"]["book"] == "review":
            for i, other in enumerate(doc["lexemes"], 1):
                if (other is not lex and lex["pos"] in other["pos"].split(", ")
                        and not distinct_readings(lex, other)):
                    raise ValueError(f"查证增补词性重复。已有 {lex['pos']} 词元 {i}，补义用 add {i}，勿重复 pos。"
                                     "同词性异读词元须有独立网页证据及明确不同的英美发音")
        for block in added_blocks(lex.get("expressions", [])):
            matches, partial = matching_expressions(lex, block["text"])
            if block["type"] != "phrase" or partial or len(matches) != 1:
                raise ValueError("增补短语类型不符或标题重复")


def reviewed_title(doc, lex, parent, sense):
    """Manual reviews can retain a single exact title with a directly attested head form."""
    forms = fixed_phrases(parent, sense)
    if (not doc.get("structureVersion") or len(forms) != 1 or compound_heads(forms[0])
            or not sense["source"].get("definitions")):
        return None
    if doc.get("type") == "phrasal_verb":
        # A separable particle can follow the object, but must be present
        # in the attested title in headword order.
        tokens = iter(re.findall(r"[a-z]+", forms[0].casefold()))
        head = doc["headword"].casefold().split()
        nodes = lex.get("longmanNodes", [])
        # In embedded phrasal verbs, the leaf's entry identifies the base
        # verb. The enclosing phrasal node is the one matched by this lexeme.
        matched = sense["source"].get("entry") in nodes or any(
            entry["source"]["node"] in nodes and entry["source"].get("entry") == sense["source"].get("entry")
            and origin(leaf) == origin(sense) and fixed_phrases(group, leaf) == forms
            for entry, group, leaf in supplements(doc).values())
        if (len(head) >= 2 and matched
                and all(token in tokens for token in head)):
            return forms[0]
        return None
    spellings = {doc["headword"].casefold()}
    spellings.update(f["text"].casefold() for slot in lex.get("inflections", {}).values() for f in slot)
    # Missing inflection tables do not invalidate a plural printed verbatim
    # in the matched noun's fixed expression. Never generate a new title.
    if (lex["pos"] == "noun" and sense["source"].get("entry") in lex.get("longmanNodes", [])
            and "plural" not in lex.get("inflections", {})):
        spellings.add(doc["headword"].casefold() + "s")
    if spellings.intersection(re.findall(r"[a-z]+", forms[0].casefold())):
        return forms[0]
    return None


def matching_phrasal_group(doc, lex, row):
    """A printed Longman frame can exactly name an existing Oxford group."""
    entry, parent, sense = row
    titles = fixed_phrases(parent, sense)
    if (doc.get("type") != "phrasal_verb" or len(titles) != 1
            or entry["source"]["node"] not in lex.get("longmanNodes", [])
            or not matches_pos(lex, entry)):
        return None
    matches = [g for g in lex.get("senseGroups", []) if g.get("pattern") == titles[0]]
    if len(matches) != 1:
        return None
    group, = matches
    if (set(group) == {"pattern", "source", "senses"}
            and group["source"]["book"] == "oaldpe"
            and group["senses"][0]["source"]["book"] == "oaldpe"
            and values(group, "expression_title") == titles):
        return group
    return None


def validate_additions(doc):
    """Recheck additions against Longman leaves even after manual edits."""
    validate_containers(doc)
    by_node = {row[2]["source"]["node"]: (key, row) for key, row in supplements(doc).items()}
    used = {}
    reviewed = set()
    last_reviewed_block = None
    # entries() visits each main or expression sequence contiguously.
    last_added_block = None
    for lex, block, group, item in entries(doc):
        source = item["source"]
        new_lex = lex["source"]["book"] == "ldoce6"
        new_phrase = block is not lex and block["source"]["book"] == "ldoce6"
        if source["book"] == "review":
            title = block.get("text") if block is not lex else None
            review_key = (source["node"], lex["pos"])
            if group is not block and (group is not block["senseGroups"][-1]
                                       or set(group) != {"senses"}
                                       or group["senses"][0]["source"]["book"] != "review"):
                raise ValueError("查证增补须使用末尾独立无标题组")
            if (source.get("lookup") != doc["headword"] or source.get("pos") != lex["pos"]
                    or not source.get("reason", "").strip() or not source.get("url", "").startswith("https://")
                    or source.get("title") != title or not item.get("examples")
                    or not item.get("definition") or review_key in reviewed):
                raise ValueError("查证增补的来源、归属或正文不符")
            if title and (block["source"]["book"] != "review" or block["type"] != "phrase"
                          or len(matching_expressions(lex, title)[0]) != 1):
                raise ValueError("查证短语的归属不明或重复")
            reviewed.add(review_key)
            last_reviewed_block = block
            continue
        if block is last_reviewed_block:
            raise ValueError("查证增补必须放在序列末尾")
        if source["book"] != "ldoce6":
            if new_lex or new_phrase:
                raise ValueError("增补词元或短语只能包含朗文增补义")
            if block is last_added_block:
                raise ValueError("朗文增补义只能放在所属序列末尾")
            continue
        node = source["node"]
        if node not in by_node:
            raise ValueError(f"未知的朗文来源节点 {node}")
        key, (entry, parent, sense) = by_node[node]
        if node in used:
            raise ValueError(f"重复的朗文来源 {key}")
        if origin(item) != origin(sense):
            raise ValueError(f"{key} 与底稿中的朗文来源不符")
        if new_lex and origin(lex) != origin(entry):
            raise ValueError(f"{key} 与增补词元的朗文来源不符")
        if entry.get("pos") and not matches_pos(lex, entry):
            raise ValueError(f"{key} 与目标词元 {lex['pos']} 词性不符")
        if doc["type"] == "phrasal_verb" and not phrasal_owner(doc, lex, entry):
            raise ValueError(f"{key} 短语来源与目标词元不匹配")
        if (block is lex and not lex.get("expressions") and not lex.get("relations")
                and sections(lex)[0]["senses"][0]["source"]["book"] == "ldoce6"
                and entry["source"]["node"] not in lex.get("longmanNodes", [])):
            raise ValueError(f"{key} 与仅有词头的词元所匹配的朗文来源不符")
        frame = main_frame(doc, (entry, parent, sense))
        matched = block is lex and group is not block and matching_phrasal_group(
            doc, lex, (entry, parent, sense)) is group
        # Older reviewed phrases can already carry the frame on their heading.
        if frame and not matched:
            if block is lex and {"text": frame} not in item.get("patterns", []):
                raise ValueError(f"{key} 应保留主词义句型 {frame}")
            if block is not lex and doc["type"] != "phrasal_verb":
                raise ValueError(f"{key} 应保留主词义句型 {frame}")
        if block is lex and fixed_phrases(parent, sense) and not frame and not matched:
            raise ValueError(f"{key} 是多词固定表达，不能追加为主词义项")
        if new_phrase:
            owner = sense if values(sense, "fixed_expression") else parent
            title = phrase_title(doc, parent, sense)
            if not title and block.get("titleReview"):
                title = reviewed_title(doc, lex, parent, sense)
            first = block is not last_added_block
            if (not matches_pos(lex, entry) or not title or phrase_key(block["text"]) != phrase_key(title)
                    or first and (origin(block) != origin(owner) or block["text"] != title)):
                raise ValueError(f"{key} 与增补短语的固定表达或来源不符")
        elif block is not lex and fixed_phrases(parent, sense):
            title = phrase_title(doc, parent, sense)
            if not title:
                forms = fixed_phrases(parent, sense)
                if len(forms) != 1 or compound_heads(forms[0]):
                    raise ValueError(f"{key} 固定表达归属不明")
                title = forms[0]
            scoped = (block.get("titleReview") == "分义原题 " + title
                      and {"text": title} in item.get("patterns", [])
                      and title in fixed_phrases(parent, sense)
                      and not existing_titles(lex, title))
            if not scoped and block not in existing_titles(lex, title):
                raise ValueError(f"{key} 与目标短语的固定表达不符")
        if group is not block and not matched:
            groups = block["senseGroups"]
            # A separate reviewed group may follow the final Longman group.
            last = -2 if groups[-1]["senses"][0]["source"]["book"] == "review" else -1
            if (group is not groups[last] or {"label", "pattern", "source"} & group.keys()
                    or group["senses"][0]["source"]["book"] != "ldoce6"):
                raise ValueError(f"{key} 应放在末尾无标题组")
        used[node] = key
        last_added_block = block
    return used


def added_sense(doc, row):
    entry, group, sense = row
    result = {"source": deepcopy(sense["source"])}
    # A child refines its parent's constraint. Do not borrow sibling facts,
    # guesses from text matches, or restrictions scoped to examples/variants.
    constraints = {}
    frame = main_frame(doc, row)
    if doc["type"] == "phrasal_verb" and not fixed_phrases(group, sense):
        titles = values(entry, "expression_title")
        if len(titles) == 1 and titles[0] != doc["headword"] and phrasal_frame(doc["headword"], titles[0]):
            frame = titles[0]
    inherit = not fixed_phrases(group, sense) or (doc.get("structureVersion") and frame)
    scopes = [entry] if len(entry.get("pos", [])) == 1 and inherit else []
    if group is not entry:
        scopes.append(group)
    for scope in [*scopes, sense]:
        for k, v in grammar(values(scope, "grammar")).items():
            if k == "restrictions":
                for item in v:
                    add(constraints, k, item)
            else:
                constraints[k] = v
    if constraints:
        result["grammar"] = constraints
    if frame:
        result["patterns"] = [{"text": frame}]
        if (doc.get("structureVersion") and frame.endswith("ed")
                and frame in ("be " + doc["headword"], "be " + doc["headword"].removesuffix("e") + "ed")):
            result.setdefault("grammar", {}).setdefault("voice", "passive_only")
    add_labels(result)
    if doc.get("structureVersion"):
        for scope in reversed(scopes):
            parent = {"source": scope.get("source", {})}
            add_labels(parent)
            for key, labels in parent.get("labels", {}).items():
                result.setdefault("labels", {}).setdefault(key, labels)
    return result


def require_fields(obj, required, allowed, path):
    if not isinstance(obj, dict) or not required <= obj.keys() <= allowed:
        raise ValueError(f"{path}: 需要 {sorted(required)}，仅允许 {sorted(allowed)}")


def supplement_row(index, row, where):
    key = row.get("source") if isinstance(row, dict) else None
    if not isinstance(key, str) or key not in index:
        raise ValueError(f"{where}: 未知的朗文来源 {key}")
    return index[key]


def new_lexeme(doc, item, index):
    require_fields(item, {"senses"}, {"senses", "notes"}, "增补词元")
    rows = item["senses"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("增补词元需要带 source 的朗文义项")
    entry, _, _ = supplement_row(index, rows[0], "增补词元")
    pos = missing_pos(doc, entry)
    if not pos:
        raise ValueError("只能增补牛津未收且朗文词性明确的词元")
    lex = dict(pos=pos, source=deepcopy(entry["source"]), longmanNodes=[entry["source"]["node"]])
    if "levels" in entry:
        lex["levels"] = {"longman": entry["levels"]}
    return lex


def append_sense(block, target):
    if "senseGroups" not in block:
        block.setdefault("senses", []).append(target)
        return
    groups = block["senseGroups"]
    if groups[-1]["senses"][0]["source"]["book"] != "ldoce6":
        groups.append({"senses": []})
    groups[-1]["senses"].append(target)


def phrase_block(doc, lex, row):
    _, group, sense = row
    title = phrase_title(doc, group, sense)
    if not title:
        op, reason = addition_route(doc, row, lex)
        if op != "add_expression":
            raise ValueError(f"不能自动增补短语，{reason}")
        return existing_titles(lex, fixed_phrases(group, sense)[0])[0]
    matches, partial = matching_expressions(lex, title)
    if partial:
        raise ValueError(f"固定表达 {title} 与已有短语仅部分重合，须核实归属")
    if len(matches) > 1:
        raise ValueError(f"固定表达 {title} 对应多个短语，请指定已有短语")
    if matches:
        return matches[0]
    owner = sense if values(sense, "fixed_expression") else group
    block = dict(type="phrase", text=title, source=origin(owner))
    lex.setdefault("expressions", []).append(block)
    return block


def normalize_additions(doc, raw):
    reply = deepcopy(raw)
    changes = []
    sources = supplements(doc)

    def remove_echo(item, title):
        for key in ("title", "phrase", "expression", "text"):
            if isinstance(item.get(key), str) and phrase_key(item[key]) == phrase_key(title):
                changes.append(dict(tag=key, duplicate=item.pop(key)))

    if not isinstance(reply, dict) or not isinstance(reply.get("lexemes"), list):
        return reply, changes
    for i, (lex, draft) in enumerate(zip(doc["lexemes"], reply["lexemes"]), 1):
        if (not isinstance(draft, dict) or not isinstance(draft.get("senses"), list)
                or not isinstance(draft.get("expressions", []), list)):
            continue
        for block, item in zip(lex.get("expressions", []), draft.get("expressions", [])):
            if isinstance(item, dict):
                remove_echo(item, block["text"])
        # Never remove, reorder, or rewrite any of the original Oxford positions.
        count = len(list(leaves(lex)))
        rows = draft["senses"][:count]
        # Match the same titles merge() will see, including earlier additions.
        routing = dict(lex, expressions=list(lex.get("expressions", [])))
        for j, row in enumerate(draft["senses"][count:], count + 1):
            code = row.get("source") if isinstance(row, dict) else None
            if isinstance(code, str) and code in sources:
                _, group, sense = sources[code]
                title = phrase_title(doc, group, sense)
                op, reason = addition_route(doc, sources[code], routing)
                if title and op == "add_expression":
                    remove_echo(row, title)
                    phrase_block(doc, routing, sources[code])
                elif not op and fixed_phrases(group, sense) and matches_pos(lex, sources[code][0]):
                    require_fields(row, {"source", "definition", "examples"},
                                   {"source", "definition", "examples", "notes"}, f"词元{i} 第{j}义 {code}")
                    changes.append(dict(code=code, lexeme=i, position=j, reason=reason, held=row))
                    continue
            rows.append(row)
        draft["senses"] = rows
    return reply, changes


def merge(doc, reply):
    """Merge a first draft in memory. Never replace an edited editorial."""
    if any("definition" in s for *_, s in entries(doc)):
        raise ValueError("底稿已有正文，请直接编辑 editorial 并重新导出")
    require_fields(reply, {"lexemes"}, {"lexemes"}, "source")
    drafts = reply["lexemes"]
    if not isinstance(drafts, list) or len(drafts) < len(doc["lexemes"]):
        raise ValueError(f"需要 {len(doc['lexemes'])} 个词元")
    index = supplements(doc)
    for lex, other, _, _ in lexeme_pairs(doc):
        if "levels" in other:
            lex.setdefault("levels", {})["longman"] = other["levels"]
        add(lex, "longmanNodes", other["source"]["node"])
    for item in drafts[len(doc["lexemes"]):]:
        doc["lexemes"].append(new_lexeme(doc, item, index))
    for i, (lex, item) in enumerate(zip(doc["lexemes"], drafts), 1):
        path = f"词元{i}"
        require_fields(item, {"senses"}, {"senses", "notes", "expressions"}, path)
        if "notes" in item:
            lex["notes"] = item["notes"]
        expressions = lex.get("expressions", [])
        written = item.get("expressions", [])
        if not isinstance(written, list) or len(written) != len(expressions):
            raise ValueError(f"{path}: 需要 {len(expressions)} 个原有短语")
        # Finish all original sequences before routing fixed phrases to them.
        routed = []
        for block, part in zip([lex, *expressions], [item, *written]):
            where = path + " " + block.get("text", "")
            if block is not lex:
                require_fields(part, {"senses"}, {"senses"}, where)
            add_labels(block)
            for group in block.get("senseGroups", []):
                add_labels(group)
            old = list(leaves(block))
            rows = part["senses"]
            if not isinstance(rows, list) or len(rows) < len(old):
                raise ValueError(f"{where}: 需要完整的 {len(old)} 个原义项")
            for j, row in enumerate(rows):
                required = {"definition", "examples"}
                if j >= len(old):
                    required.add("source")
                location = f"{where} 第{j+1}义"
                if isinstance(row, dict) and isinstance(row.get("source"), str):
                    location += " " + row["source"]
                require_fields(row, required, required | {"notes", "explanation"}, location)
                if j < len(old):
                    target = old[j]
                    add_labels(target)
                else:
                    evidence = supplement_row(index, row, location)
                    target = added_sense(doc, evidence)
                    op, reason = addition_route(doc, evidence, lex)
                    if block is lex and fixed_phrases(*evidence[1:]) and not op:
                        raise ValueError(f"{where} 第{j+1}义 {row['source']} 固定表达不可追加，{reason}，保留原义交审核")
                    if block is lex and op == "add_expression":
                        routed.append((evidence, target))
                    else:
                        append_sense(block, target)
                target.update({k: v for k, v in row.items() if k != "source"})
        if not sections(lex) and not expressions and not lex.get("relations"):
            raise ValueError(f"{path}: 仅有词头，请按匹配的朗文来源补写正文")
        for evidence, target in routed:
            append_sense(phrase_block(doc, lex, evidence), target)
    scope_usage(doc)
    return set(validate_additions(doc).values())


def product(doc):
    # Publishing a revised editorial skips merge. Check provenance before stripping it.
    validate_additions(doc)

    def clean(value):
        if isinstance(value, list):
            return [clean(x) for x in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()
                    if k not in ("source", "reviewSources", "inflectionBase", "longmanCandidates", "longmanNodes", "titleReview")}
        return value
    return clean({k: v for k, v in doc.items() if k not in ("longman", "oxfordHeaders", "structureVersion")})
