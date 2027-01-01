"""Render only validated v4 product data, sharing the FlashDict block markup."""
from html import escape
from itertools import count
import re
from urllib.parse import quote

from export_editorial import sections

FORMS = dict(plural="复数", thirdPersonSingular="三单", past="过去式", pastParticiple="过去分词",
             presentParticiple="现在分词", comparative="比较级", superlative="最高级")
NOTES = dict(common_mistake="易错", distinction="辨析", usage="用法")
REL_LABELS = dict(
    synonym="同义词", antonym="反义词", phrasal_verb="短语动词", variant="变体",
    inflection_of="原形", see_also="参见", compare="比较", expression="相关短语",
    expansion="全称", derived="派生",
)
PRON_COND = {
    "strong": "强读", "weak": "弱读", "before vowels": "元音前",
    "before names": "人名前", "and finally": "词尾",
}

GRAMMAR = {
    "countable": "可数", "uncountable": "不可数", "countable and uncountable": "可数或不可数",
    "transitive": "及物", "intransitive": "不及物", "transitive and intransitive": "及物或不及物",
    "singular only": "只用单数", "plural only": "只用复数", "usually singular": "通常单数",
    "usually plural": "通常复数", "no passive": "无被动式", "passive only": "只用被动式",
    "often passive": "常用被动式", "usually passive": "通常用被动式",
    "only before noun": "仅用于名词前", "not before noun": "不用于名词前", "after noun": "用于名词后",
    "usually before noun": "通常用于名词前", "not usually before noun": "通常不用于名词前",
    "before noun": "用于名词前", "only after verb": "仅用于动词后",
    "countable + singular or plural verb": "可数；接单或复数动词",
    "singular + singular or plural verb": "单数；接单或复数动词",
    "uncountable + singular or plural verb": "不可数；接单或复数动词",
    "countable + usually singular verb": "可数；通常接单数动词",
    "singular or plural verb": "接单或复数动词",
    "intransitive always + adverb/preposition": "不及物；常接副词/介词",
    "transitive always + adverb/preposition": "及物；常接副词/介词",
    "always + adverb/preposition": "常接副词/介词",
    "intransitive usually + adverb/preposition": "不及物；通常接副词/介词",
    "countable usually singular": "可数；通常单数",
    "countable usually plural": "可数；通常复数",
    "also used in the plural": "亦用复数",
    "no comparative": "无比较级",
    "linking verb": "系动词",
    "sentence adverb": "句子副词",
    "usually negative": "通常用于否定句",
    "usually in negatives": "通常用于否定句",
    "in questions and negatives": "用于疑问句和否定句",
    "transitive usually in questions and negatives": "及物；通常用于疑问句和否定句",
    "not in progressive": "不用进行时",
    "not usually in progressive": "通常不用进行时",
    "transitive not in progressive": "及物；不用进行时",
    "intransitive usually in progressive": "不及物；通常用进行时",
    "plural": "复数",
    "uncountable noun": "不可数名词",
    "uncountable or singular": "不可数或单数",
    "in compounds": "用于复合词",
    "gradable": "有等级变化",
    "not gradable": "无等级变化",
    "used as subject or object": "作主语或宾语",
    "used as the subject of a verb": "作动词主语",
}

LABELS = {
    # Register
    "informal": "非正式", "formal": "正式", "literary": "文学", "slang": "俚语",
    "spoken": "口语", "written": "书面", "specialist": "专业", "technical": "术语",
    "rather formal": "较正式", "rather informal": "较非正式", "very informal": "极非正式",
    "especially spoken": "尤口语", "especially literary": "尤文学",
    "non-standard": "非标准", "dialect": "方言", "saying": "谚语", "trademark": "商标",
    "not polite": "不礼貌",
    # Region
    "British English": "英式", "North American English": "北美",
    "American English": "美式", "US English": "美式", "US": "美式",
    "Australian English": "澳式", "New Zealand English": "新西兰",
    "Canadian English": "加拿大", "Indian English": "印度英语",
    "South African English": "南非英语", "Scottish English": "苏格兰",
    "Irish English": "爱尔兰", "Welsh English": "威尔士",
    "Northern British English": "英格兰北部", "South-East Asian English": "东南亚英语",
    "East African English": "东非英语",
    "especially British English": "尤英", "especially North American English": "尤北美",
    "especially American English": "尤美", "especially US English": "尤美",
    "mainly US English": "主美", "especially Australian English": "尤澳",
    "especially Scottish English": "尤苏格兰", "especially Indian English": "尤印度英语",
    "especially South African English": "尤南非英语",
    "both British English": "均英式", "both North American English": "均北美",
    "both especially British English": "均尤英", "both especially North American English": "均尤北美",
    "all British English": "全英式", "all North American English": "全北美",
    "British English also": "英式亦作",
    # Time
    "old-fashioned": "旧式", "old use": "古旧", "dated": "过时",
    "becoming old-fashioned": "渐旧", "old-fashioned in British English": "英式旧式",
    # Attitude
    "disapproving": "贬义", "approving": "褒义", "humorous": "幽默", "ironic": "反语",
    "usually disapproving": "通常贬义", "often disapproving": "常含贬义",
    "sometimes disapproving": "有时贬义", "usually approving": "通常褒义",
    "often humorous": "常含幽默",
    # Sensitivity
    "offensive": "冒犯", "taboo": "禁忌", "vulgar": "粗俗", "sometimes offensive": "有时冒犯",
    # Domain
    "law": "法律", "computing": "计算机", "medical": "医学", "medicine": "医学",
    "grammar": "语法", "biology": "生物", "physics": "物理", "linguistics": "语言学",
    "mathematics": "数学", "finance": "金融", "chemistry": "化学", "phonetics": "语音学",
    "business": "商业", "accounting": "会计", "logic": "逻辑", "science": "科学",
    "electronics": "电子", "anatomy": "解剖", "banking": "银行", "psychology": "心理学",
    "gaming": "游戏", "computer security": "网络安全", "pharmacology": "药理学",
    "baseball": "棒球", "music": "音乐", "geology": "地质",
}

WARN_LABELS = {"offensive", "taboo", "vulgar", "sometimes offensive", "not polite"}

COLLOCATION_SLOTS = {
    "preposition": "介词", "adjective": "形容词", "adverb": "副词",
    "verbs": "动词", "verb": "动词", "phrases": "短语",
    "nouns": "名词", "noun": "名词", "modifier": "修饰语",
}

COL_TEMPLATE_RE = re.compile(
    r"^.+?\b(?:is|are) used ("
    r"with these nouns as the subject|"
    r"with these nouns as the object|"
    r"before these nouns|"
    r"after these nouns|"
    r"with these nouns|"
    r"with these adjectives|"
    r"with these verbs"
    r"):$"
)
COL_TEMPLATE_MAP = {
    "with these nouns as the subject": "常作主语",
    "with these nouns as the object": "常作宾语",
    "before these nouns": "修饰名词",
    "after these nouns": "用于名词后",
    "with these nouns": "搭配名词",
    "with these adjectives": "搭配形容词",
    "with these verbs": "搭配动词",
}

PLACEHOLDER_TOKENS = {
    "something", "somebody", "sb", "sth", "one's", "someone", "someone's",
    "yourself", "myself", "himself", "herself", "themselves", "ourselves",
    "doing", "etc.", "etc",
}
SEPARABLE_PARTICLES = {
    "up", "down", "out", "in", "off", "on", "away", "back", "over",
    "through", "around", "about", "aside", "apart", "along", "together",
    "forth", "by", "into", "onto", "to", "from", "with", "for",
}
BE_FORMS = {"be", "am", "is", "are", "was", "were", "being", "been"}
PRONOUN_OBJ = (
    r"me|you|him|her|it|us|them|myself|yourself|himself|herself|itself|"
    r"ourselves|themselves|this|that|these|those|one|someone|somebody|something"
)
NON_CLAUSE_WORD = (
    r"(?!(?:and|or|but|that|which|who|whom|whose|because|when|while|if|"
    r"though|although|before|after|until|unless|where|than|as|"
    r"is|are|was|were|be|been|being|have|has|had|do|does|did|will|would|can|could|should|may|might|must)\b)"
    r"[A-Za-z0-9'’-]+"
)


def tag(cls, body, element="div", *, attrs=""):
    if not body:
        return ""
    return f'<{element}{attrs} class="{cls}">{body}</{element}>'


def translate_label(term):
    if term in LABELS:
        return LABELS[term]
    if " or " in term:
        parts = term.split(" or ")
        if all(p in LABELS for p in parts):
            return "或".join(LABELS[p] for p in parts)
    if term.startswith("especially ") and term[11:] in LABELS:
        return "尤" + LABELS[term[11:]]
    return term


def format_slot(slot):
    """Simplify standard Longman/Oxford slot descriptions for web display."""
    if slot in COLLOCATION_SLOTS:
        return COLLOCATION_SLOTS[slot], False
    m = COL_TEMPLATE_RE.match(slot)
    if m:
        return COL_TEMPLATE_MAP[m.group(1)], False
    return slot, slot.endswith(":") or len(slot) > 18


def render_explanation(note, *, web=False):
    body = tag("explanation-en", escape(note["en"]))
    if note.get("priority") == "medium":
        label = "讲解" if web else "查看讲解"
        return tag("explanation-more", f"<summary>{label}</summary>" + body, "details")
    # Entries published before display priorities were introduced stay visible.
    return tag("explanation", "<h5>讲解</h5>" + body)


def badges(item, *, web=False, parents=()):
    spans = []
    for k, v in item.get("grammar", {}).items():
        if isinstance(v, list):
            terms = v
        elif k == "gradable":
            terms = ["gradable" if v else "not gradable"]
        elif v == "both" and k in ("countability", "transitivity"):
            terms = ["countable and uncountable" if k == "countability" else "transitive and intransitive"]
        else:
            terms = [v.replace("_", " ")]
        for t in terms:
            text = GRAMMAR.get(t, t) if web else t
            spans.append(f"<span>{escape(text)}</span>")
    for cat, terms in item.get("labels", {}).items():
        for t in terms:
            if web:
                text = translate_label(t)
                cls = ' class="badge-warn"' if cat == "sensitivity" or t in WARN_LABELS else ""
                spans.append(f"<span{cls}>{escape(text)}</span>")
            else:
                spans.append(f"<span>{escape(t)}</span>")
    levels = item.get("levels", {})
    ox = levels.get("oxford", {})
    inherited_cefr = None
    inherited_wl = set()
    inherited_lm = {}
    if web and parents:
        for p in parents:
            lv = p.get("levels", {})
            pox = lv.get("oxford", {})
            if "cefr" in pox:
                inherited_cefr = pox["cefr"]
            inherited_wl.update(pox.get("wordLists", []))
            inherited_lm.update(lv.get("longman", {}))
    lvl_cls = ' class="badge-level"' if web else ""
    if "cefr" in ox and ox["cefr"] != inherited_cefr:
        spans.append(f"<span{lvl_cls}>{escape(ox['cefr'])}</span>")
    for t in ox.get("wordLists", []):
        if t not in inherited_wl:
            spans.append(f"<span{lvl_cls}>{escape(t)}</span>")
    for k, n in levels.get("longman", {}).items():
        if inherited_lm.get(k) == n:
            continue
        t = "●" * n if k == "frequencyBand" else ("S" if k == "spoken" else "W") + str(n)
        spans.append(f"<span{lvl_cls}>{escape(t)}</span>")
    return tag("grammar", "".join(spans))


def usage_rows(item, key, name, cls, link, *, limit=None):
    parts = []
    for row in item.get(key, []):
        if row.get("kind") == "group":
            text = " / ".join(row["items"]) + (" …" if row.get("truncated") else "")
            if link:
                slot_text, is_long = format_slot(row["slot"])
                row_cls = f"{cls} {cls}-long" if is_long else cls
                parts.append(tag(row_cls, tag("slot", escape(slot_text), "span") +
                                 tag("values", escape(text), "span") + badges(row, web=True)))
                continue
            text = row["slot"] + "　" + text
            parts.append(tag(cls, escape(text) + badges(row, web=False)))
        else:
            if link:
                body = escape(row["text"])
                if row.get("zh"):
                    body += " " + tag("pat-zh", escape(row["zh"]), "span")
                parts.append(tag(cls, body + badges(row, web=True)))
            else:
                text = row["text"] + " " + row.get("zh", "")
                parts.append(tag(cls, escape(text) + badges(row, web=False)))
    if not parts:
        return ""
    if link and limit and len(parts) > limit:
        head = "".join(parts[:limit])
        rest = "".join(parts[limit:])
        extra_count = len(parts) - limit
        tail = tag("patterns-more", f"<summary>其余 {extra_count} 个{name}</summary>" + rest, "details")
        return tag(key, f"<h5>{name}</h5>" + head + tail)
    return tag(key, f"<h5>{name}</h5>" + "".join(parts))


def render_relations(item, link):
    rels = item.get("relations", [])
    if not rels:
        return ""
    if not link:
        links = []
        for ref in rels:
            word = ref.get("lookup", ref["text"])
            target = "entry://" + quote(word, safe="")
            label = {"synonym": "同义词 ", "antonym": "反义词 ", "inflection_of": "原形 "}.get(ref["type"], "")
            links.append(label + f'<a href="{escape(target)}">{escape(ref["text"])}</a>')
        return tag("related-senses", " · ".join(links))

    collapse = len(rels) >= 6 and bool(sections(item) or item.get("expressions"))
    all_pv = all(r["type"] == "phrasal_verb" for r in rels)

    def fmt_ref(ref):
        word = ref.get("lookup", ref["text"])
        target = link(word)
        text = escape(ref["text"])
        return f'<a href="{escape(target)}">{text}</a>' if target else f'<span class="rel-plain">{text}</span>'

    if collapse and all_pv:
        inner = tag("related-senses", " · ".join(fmt_ref(r) for r in rels))
        return tag("relations-more", f"<summary>短语动词 · {len(rels)}</summary>" + inner, "details")

    grouped = {}
    for ref in rels:
        grouped.setdefault(ref["type"], []).append(fmt_ref(ref))
    groups_html = []
    for rtype, items in grouped.items():
        label = REL_LABELS.get(rtype, "相关")
        groups_html.append(tag("rel-group", tag("rel-label", escape(label), "span") + " · ".join(items), "span"))
    relations = tag("related-senses", "".join(groups_html))
    if collapse:
        return tag("relations-more", f"<summary>相关词条 · {len(rels)}</summary>" + relations, "details")
    return relations


def usage(item, link=None, *, show_badges=True, show_patterns=True, pattern_limit=None):
    result = badges(item, web=bool(link)) if show_badges else ""
    if show_patterns:
        result += usage_rows(item, "patterns", "句型", "pattern", link, limit=pattern_limit)
    result += usage_rows(item, "collocations", "搭配", "collocation", link)
    notes, extra = [], []
    for note in item.get("notes", []):
        kind = note["type"]
        text = escape(note["zh"])
        if link and kind == "usage":
            extra.append(tag("usage-note", text))
        else:
            notes.append(tag("usage-note", f"<b>{NOTES[kind]}</b>" + text))
    if extra:
        notes.append(tag("usage-more", "<summary>用法</summary>" + "".join(extra), "details"))
    result += tag("usage-notes", "".join(notes))
    return result + render_relations(item, link)


def pronunciations(item, *, web=False):
    spans = []
    for region, items in item.get("pronunciations", {}).items():
        if not web:
            parts = ["英" if region == "uk" else "美"]
            for pron in items:
                if label := pron.get("condition", pron.get("form")):
                    parts.append(label)
                parts.append("/" + pron["ipa"] + "/")
            spans.append(tag("pronunciation", escape(" ".join(parts)), "span"))
        else:
            parts = [tag("pron-region", "英" if region == "uk" else "美", "span")]
            for pron in items:
                if label := pron.get("condition", pron.get("form")):
                    parts.append(tag("pron-cond", escape(PRON_COND.get(label, label)), "small"))
                parts.append(tag("ipa", "/" + escape(pron["ipa"]) + "/", "span"))
            spans.append(tag("pronunciation", " ".join(parts), "span"))
    return "".join(spans)


def expression_title(block):
    # Keep search aliases in JSON without repeating permutations of the same slots.
    title = block["text"]
    slots = [set(token.split("/")) for token in title.split()]
    shown = [title]
    for variant in block.get("variants", []):
        words = variant.split()
        if len(words) != len(slots) or any(not set(w.split("/")) <= s for w, s in zip(words, slots)):
            shown.append(variant)
    return " | ".join(shown)


def web_forms(lex):
    rows = []
    forms = lex.get("inflections", {})
    shared = forms.get("past") == forms.get("pastParticiple")
    for kind, values in forms.items():
        if shared and kind == "pastParticiple":
            continue
        label = "过去式 / 过去分词" if shared and kind == "past" else FORMS[kind]
        parts = []
        for item in values:
            word = escape(item["text"]) + {"mainly_us": "（美）", "mainly_uk": "（英）"}.get(item.get("region"), "")
            ipa = pronunciations(item, web=True)
            if ipa:
                word = tag("form", '<summary title="点击查看读音">' + word + "</summary>"
                           + tag("form-prons", ipa), "details")
            parts.append(word)
        rows.append(tag("inflection", "<small>" + label + "</small>" + " / ".join(parts)))
    return "".join(rows)


def _regular_verb_forms(base):
    low = base.lower()
    forms = {low}
    if not low.isalpha() or len(low) < 2:
        return forms
    if low.endswith("y") and low[-2] not in "aeiou":
        forms.update({low[:-1] + "ies", low[:-1] + "ied", low + "ing"})
    elif low.endswith(("s", "x", "z", "ch", "sh", "o")):
        forms.update({low + "es", low + "ed", low + "ing"})
    elif low.endswith("e") and not low.endswith("ee"):
        forms.update({low + "s", low + "d", low[:-1] + "ing"})
    else:
        forms.update({low + "s", low + "ed", low + "ing"})
    return forms


def _verb_forms_for(base, verb_forms):
    low = base.lower()
    if low == "be":
        return BE_FORMS
    if verb_forms and low in verb_forms:
        return verb_forms[low]
    return _regular_verb_forms(low)


def _mark_split(pattern, sentence):
    return "".join(tag("target", escape(part), "mark") if i % 2 else escape(part)
                   for i, part in enumerate(pattern.split(sentence)))


def _is_separable_phrasal(headword, lex, sense):
    tokens = [t.lower() for t in headword.split()]
    if len(tokens) < 2:
        return False
    if any(t in PLACEHOLDER_TOKENS for t in tokens):
        return True
    if tokens[1] in SEPARABLE_PARTICLES:
        return True
    particle = re.escape(tokens[-1])
    pat_list = list(lex.get("patterns", []))
    if sense:
        pat_list.extend(sense.get("patterns", []))
    sep_re = re.compile(
        r"\b(?:somebody|something|sb|sth|yourself|myself|himself|herself|themselves|one's)\b.*\b" + particle + r"\b",
        re.IGNORECASE,
    )
    return any(sep_re.search(p.get("text", "")) for p in pat_list)


def _phrasal_patterns(headword, variants, verb_forms):
    contiguous_parts = []
    separable_specs = []
    for phrase in [headword, *variants]:
        raw_tokens = phrase.split()
        if len(raw_tokens) < 2:
            continue
        # Strip inline placeholders like "align yourself with" -> verb="align", tail="with" (separable)
        clean = [t for t in raw_tokens if t.lower() not in PLACEHOLDER_TOKENS]
        if len(clean) < 2:
            continue
        vforms = sorted(_verb_forms_for(clean[0], verb_forms), key=len, reverse=True)
        vpat = "(?:" + "|".join(map(re.escape, vforms)) + ")"
        tail = r"\s+".join(map(re.escape, clean[1:]))
        contiguous_parts.append(vpat + r"\s+" + tail)
        separable_specs.append((vpat, tail))
    contig = (re.compile(r"(?<!\w)(" + "|".join(contiguous_parts) + r")(?!\w)", re.IGNORECASE)
              if contiguous_parts else None)
    seps = [
        re.compile(
            r"(?<!\w)(" + vpat + r")(\s+(?:(?:" + PRONOUN_OBJ + r")|"
            + NON_CLAUSE_WORD + r"(?:\s+" + NON_CLAUSE_WORD + r"){0,3})\s+)(" + tail + r")(?!\w)",
            re.IGNORECASE,
        )
        for vpat, tail in separable_specs
    ]
    return contig, seps


def _expression_pattern(block, verb_forms):
    candidates = []
    for raw in [block["text"], *block.get("variants", [])]:
        if any(ch in raw for ch in ("/", "(", ")", "…", "...")):
            continue
        tokens = raw.split()
        if len(tokens) < 2:
            continue
        if any(t.strip(",.;:!?").lower() in PLACEHOLDER_TOKENS for t in tokens):
            continue
        first = tokens[0]
        rest = r"\s+".join(map(re.escape, tokens[1:]))
        if verb_forms and first.lower() in verb_forms:
            vforms = sorted(verb_forms[first.lower()], key=len, reverse=True)
            vpat = "(?:" + "|".join(map(re.escape, vforms)) + ")"
            candidates.append(vpat + r"\s+" + rest)
        else:
            candidates.append(re.escape(first) + r"\s+" + rest)
    if not candidates:
        return None
    candidates.sort(key=len, reverse=True)
    return re.compile(r"(?<!\w)(" + "|".join(candidates) + r")(?!\w)", re.IGNORECASE)


def highlighter(doc, lex, *, verb_forms=None):
    words = {doc["headword"], *doc.get("variants", [])}
    words.update(item["text"] for group in lex.get("inflections", {}).values() for item in group)
    base_pat = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, sorted(words, key=len, reverse=True))) +
                          r")(?!\w)", re.IGNORECASE)
    pv_contig, pv_seps = ((None, []) if doc.get("type") != "phrasal_verb"
                          else _phrasal_patterns(doc["headword"], doc.get("variants", []), verb_forms))

    def highlight(sentence, *, sense=None, expr_pat=None):
        if expr_pat and expr_pat.search(sentence):
            return _mark_split(expr_pat, sentence)
        if pv_contig:
            if pv_contig.search(sentence):
                return _mark_split(pv_contig, sentence)
            if _is_separable_phrasal(doc["headword"], lex, sense):
                for sep_re in pv_seps:
                    m = sep_re.search(sentence)
                    if m:
                        out, pos = [], 0
                        for hit in sep_re.finditer(sentence):
                            out.append(escape(sentence[pos:hit.start()]))
                            out.append(tag("target", escape(hit.group(1)), "mark"))
                            out.append(escape(hit.group(2)))
                            out.append(tag("target", escape(hit.group(3)), "mark"))
                            pos = hit.end()
                        out.append(escape(sentence[pos:]))
                        return "".join(out)
        return _mark_split(base_pat, sentence)

    return highlight


def render(doc, *, link=None, verb_forms=None):
    """Pass a URL resolver for the web reader. Default markup remains extractable by FlashDict."""
    counter = count(1)
    lex_counter = count(1)
    expr_counter = count(1)
    group_counter = count(1)
    body = tag("entry-header", tag("headword", escape(doc["headword"]), "h1") +
               tag("variants", escape(" / ".join(doc.get("variants", [])))) + usage(doc, link), "header")
    for lex in doc["lexemes"]:
        lex_id = f' id="l{next(lex_counter)}"' if link else ""
        example_hl = highlighter(doc, lex, verb_forms=verb_forms) if link else None
        pos = lex["pos"].replace("_", " ")
        head = tag("pos", escape(pos), "h2") + pronunciations(lex, web=bool(link))
        forms = "".join(tag("inflection", FORMS[k] + " " + escape(" / ".join(x["text"] for x in vs)))
                        for k, vs in lex.get("inflections", {}).items())
        if link:
            head += badges(lex, web=True)
            forms = web_forms(lex)
        main = tag("lexeme-header", tag("lexeme-title", head) + tag("inflections", forms)
                   + usage(lex, link, show_badges=not link), "header")
        phrases = ""
        for block in [lex, *lex.get("expressions", [])]:
            content = ""
            title = expression_title(block) if block is not lex else ""
            expr_pat = _expression_pattern(block, verb_forms) if (link and block is not lex) else None
            for group in sections(block):
                label = group.get("label", {})
                heading = "　".join(filter(None, [group.get("pattern"), label.get("en"), label.get("zh")]))
                text = ""
                sense_parents = (lex,) if block is lex else (lex, block)
                if group is not block:
                    sense_parents = (*sense_parents, group)
                for sense in group["senses"]:
                    definition = sense["definition"]
                    # Standalone cards keep ancestor shells but lose their sibling headers.
                    context = " · ".join(filter(None, (pos, title, heading)))
                    shared = badges(lex)
                    if block is not lex:
                        shared += badges(block)
                    if group is not block:
                        shared += badges(group)
                    card = tag("card-context", escape(context) + shared)
                    sense_num = next(counter)
                    sense_id = f' id="s{sense_num}"' if link else ""
                    card += tag("sense-number", str(sense_num), "span")
                    zh = tag("def-zh", escape(definition["zh"]))
                    if link:
                        # Keep metadata outside .def-zh so the outline and copied definition stay clean.
                        zh = tag("sense-title", zh + badges(sense, web=True, parents=sense_parents))
                    card += zh + tag("def-en", escape(definition["en"]))
                    explanation = sense.get("explanation")
                    later = link and explanation and explanation.get("priority") == "medium"
                    if explanation and not later:
                        card += render_explanation(explanation, web=bool(link))
                    if link:
                        # Keep patterns consistently between definition and examples; fold long lists.
                        card += usage_rows(sense, "patterns", "句型", "pattern", link, limit=3)
                    examples = "".join(
                        tag("example",
                            tag("ex-en", example_hl(ex["en"], sense=sense, expr_pat=expr_pat) if example_hl else escape(ex["en"]))
                            + tag("ex-zh", escape(ex["zh"])))
                        for ex in sense["examples"]
                    )
                    card += tag("examples", "<h5>例句</h5>" + examples)
                    if later:
                        card += render_explanation(explanation, web=True)
                    card += usage(sense, link, show_badges=not link, show_patterns=not link)
                    text += tag("sense", card, "section", attrs=sense_id)
                if group is not block:
                    title_row = tag("group-heading", escape(heading), "h3")
                    group_id = f' id="g{next(group_counter)}"' if (link and title_row) else ""
                    group_parents = (lex,) if block is lex else (lex, block)
                    if link and title_row:
                        title_row = tag("group-title", title_row + badges(group, web=True, parents=group_parents))
                    text = tag("sense-group", title_row + usage(group, link, show_badges=not (link and title_row)) + text, attrs=group_id)
                content += text
            if block is lex:
                main += content
            else:
                expr_id = f' id="e{next(expr_counter)}"' if link else ""
                header = tag("expression-text", escape(title), "h3")
                if link:
                    header = tag("expression-title", header + badges(block, web=True, parents=(lex,)))
                header += pronunciations(block, web=bool(link)) + usage(block, link, show_badges=not link)
                phrases += tag("expression", tag("expression-header", header, "header") + content, attrs=expr_id)
        if phrases and link:
            phrases = tag("expressions-heading", "短语与习语", "h3") + phrases
        body += tag("lexeme", main + tag("expressions", phrases), attrs=lex_id)
    return tag("fd-dict entry", body, "article")
