"""Render only validated v4 product data, sharing the FlashDict block markup."""
from html import escape
from itertools import count
from urllib.parse import quote

from export_editorial import sections

FORMS = dict(plural="复数", thirdPersonSingular="三单", past="过去式", pastParticiple="过去分词",
             presentParticiple="现在分词", comparative="比较级", superlative="最高级")
NOTES = dict(common_mistake="易错", distinction="辨析", usage="用法")


def tag(cls, body, element="div"):
    return f'<{element} class="{cls}">{body}</{element}>' if body else ""


def render_explanation(note):
    body = tag("explanation-en", escape(note["en"]))
    if note.get("priority") == "medium":
        return tag("explanation-more", "<summary>查看讲解</summary>" + body, "details")
    # Entries published before display priorities were introduced stay visible.
    return tag("explanation", "<h5>讲解</h5>" + body)


def badges(item):
    result = []
    for k, v in item.get("grammar", {}).items():
        if isinstance(v, list):
            result.extend(v)
        elif k == "gradable":
            result.append("gradable" if v else "not gradable")
        elif v == "both" and k in ("countability", "transitivity"):
            result.append("countable and uncountable" if k == "countability" else "transitive and intransitive")
        else:
            result.append(v.replace("_", " "))
    for terms in item.get("labels", {}).values():
        result.extend(terms)
    levels = item.get("levels", {})
    ox = levels.get("oxford", {})
    if "cefr" in ox:
        result.append(ox["cefr"])
    result.extend(ox.get("wordLists", []))
    for k, n in levels.get("longman", {}).items():
        result.append("●" * n if k == "frequencyBand" else ("S" if k == "spoken" else "W") + str(n))
    return tag("grammar", "".join(f"<span>{escape(t)}</span>" for t in result))


def usage(item):
    result = badges(item)
    for key, name, cls in (("patterns", "句型", "pattern"), ("collocations", "搭配", "collocation")):
        parts = []
        for row in item.get(key, []):
            if row.get("kind") == "group":
                text = row["slot"] + "　" + " / ".join(row["items"]) + (" …" if row.get("truncated") else "")
            else:
                text = row["text"] + " " + row.get("zh", "")
            parts.append(tag(cls, escape(text) + badges(row)))
        if parts:
            result += tag(key, f"<h5>{name}</h5>" + "".join(parts))
    result += tag("usage-notes", "".join(
        tag("usage-note", f'<b>{NOTES[n["type"]]}</b>' + escape(n["zh"])) for n in item.get("notes", [])))
    links = []
    for ref in item.get("relations", []):
        target = quote(ref.get("lookup", ref["text"]), safe="")
        label = {"synonym": "同义词 ", "antonym": "反义词 ", "inflection_of": "原形 "}.get(ref["type"], "")
        links.append(f'{label}<a href="entry://{target}">{escape(ref["text"])}</a>')
    return result + tag("related-senses", " · ".join(links))


def pronunciations(item):
    spans = []
    for region, items in item.get("pronunciations", {}).items():
        parts = ["英" if region == "uk" else "美"]
        for pron in items:
            if label := pron.get("condition", pron.get("form")):
                parts.append(label)
            parts.append("/" + pron["ipa"] + "/")
        spans.append(tag("pronunciation", escape(" ".join(parts)), "span"))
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


def render(doc):
    counter = count(1)
    body = tag("entry-header", tag("headword", escape(doc["headword"]), "h1") +
               tag("variants", escape(" / ".join(doc.get("variants", [])))) + usage(doc), "header")
    for lex in doc["lexemes"]:
        pos = lex["pos"].replace("_", " ")
        head = tag("pos", escape(pos), "h2") + pronunciations(lex)
        forms = "".join(tag("inflection", FORMS[k] + " " + escape(" / ".join(x["text"] for x in vs)))
                        for k, vs in lex.get("inflections", {}).items())
        main = tag("lexeme-header", tag("lexeme-title", head) + tag("inflections", forms) + usage(lex), "header")
        phrases = ""
        for block in [lex, *lex.get("expressions", [])]:
            content = ""
            title = expression_title(block) if block is not lex else ""
            for group in sections(block):
                label = group.get("label", {})
                heading = "　".join(filter(None, [group.get("pattern"), label.get("en"), label.get("zh")]))
                text = ""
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
                    card += tag("sense-number", str(next(counter)), "span")
                    card += tag("def-zh", escape(definition["zh"])) + tag("def-en", escape(definition["en"]))
                    if "explanation" in sense:
                        card += render_explanation(sense["explanation"])
                    examples = "".join(tag("example", tag("ex-en", escape(ex["en"])) +
                                           tag("ex-zh", escape(ex["zh"]))) for ex in sense["examples"])
                    text += tag("sense", card + tag("examples", "<h5>例句</h5>" + examples) + usage(sense), "section")
                if group is not block:
                    text = tag("sense-group", tag("group-heading", escape(heading), "h3") + usage(group) + text)
                content += text
            if block is lex:
                main += content
            else:
                header = tag("expression-text", escape(title), "h3") + pronunciations(block) + usage(block)
                phrases += tag("expression", tag("expression-header", header, "header") + content)
        body += tag("lexeme", main + tag("expressions", phrases))
    return tag("fd-dict entry", body, "article")
