"""Build a single word's writing task, then merge only author-owned fields."""
from copy import deepcopy

from export_editorial import add, facts, grammar, leaves, lexeme_pairs, matches_pos, sections

PROMPT = """独立编写 FlashDict。只读本题，输出纯 JSON 至 source.json。按词元及 O 原顺序逐义写，不能漏、并、调序。
{"lexemes":[{"senses":[{"definition":{"zh":"精确中释","en":"简明英文释义"},"examples":[{"en":"能区分本义的原创例句","zh":"自然中译"}]}]}]}
每义至少一例，含目标词或屈折。另拟场景，不套改来源。遵守语法语域，自然融入搭配句型。仅必要时义项或词元加 notes 数组，元素为 {"type":"usage","zh":"…"}，type 也可用 common_mistake 或 distinction。
朗文 L 仅参考。确有缺义时只在对应 senses 末尾补写，并只给增补义加 "source":"L数字"。
交稿前逐义自检，直接修正，只交最终 JSON，不附检查记录或其他字段。
1. 中英文释义一致，范围、程度、对象和限制条件相符。
2. 每条例句自然、明确地体现目标义项，译文准确。
3. 如有朗文增补义，确认其含义独立，已有义项、短语、用法说明或其他词条均未覆盖。仅搭配、语境或分义粗细不同不增补。"""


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


def detail(block):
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
    for group in block.get("collocations", []):
        if group["kind"] == "group":
            parts.append(group["slot"] + " " + ", ".join(group["items"]))
        else:
            parts.append(group["text"])
    return " · ".join(dict.fromkeys(parts))


def boxes(block):
    source = block.get("source", {})
    for box in source.get("boxes", []):
        if box.get("lines"):
            yield box["type"] + " " + " ".join(box["lines"])
        if box.get("errors"):
            yield "误例勿仿 " + " / ".join(e["text"] for e in box["errors"])
    if source.get("terms"):
        yield "搭配 " + " | ".join(t["text"] for t in source["terms"])


def fixed_phrases(group, sense):
    forms = values(sense, "fixed_expression") or values(group, "fixed_expression")
    return [form for form in forms if len(form.split()) > 1]


def author_text(doc, hints=()):
    lines = [PROMPT]
    if any(lex.get("expressions") for lex in doc["lexemes"]):
        lines.append('已有短语按原序另放所属词元的 "expressions":[{"senses":[正文]}]，不回传标题。')
    if any(not sections(lex) for lex in doc["lexemes"]):
        lines.append('只有短语的词元仍保留，主词无义时写 "senses":[]。')
    if any("senseGroups" in b for lex in doc["lexemes"] for b in [lex, *lex.get("expressions", [])]):
        lines.append("组仅供理解。同一词元或短语的各组按序连续写入同一个 senses。")
    if any(fixed_phrases(g, s) for _, g, s in supplements(doc).values()):
        lines.append("朗文多词固定表达只用于例句、说明或已有短语。")
    return "\n".join([*lines, materials(doc, hints)])


def materials(doc, hints=()):
    lines = ["词头 " + doc["headword"]]
    n = 0
    for k, lex in enumerate(doc["lexemes"], 1):
        ipa = ", ".join(x["ipa"] for x in lex.get("pronunciations", {}).get("uk", []))
        lines.append(f"词元{k} {lex['pos']} {ipa} {detail(lex)}")
        lines.extend(boxes(lex))
        for block in [lex, *lex.get("expressions", [])]:
            if block is not lex:
                lines.append("短语 " + block["text"] + " " + detail(block))
                lines.extend(boxes(block))
            for group in sections(block):
                if group is not block:
                    label = group.get("pattern", group.get("label", {}).get("en", ""))
                    lines.append("组 " + label + " " + detail(group))
                    lines.extend(boxes(group))
                for sense in group["senses"]:
                    n += 1
                    lines.append(f"O{n} " + detail(sense))
                    lines.extend(boxes(sense))
        if refs := values(lex, "pvref"):
            lines.append("独立成条 " + ", ".join(refs))
    codes = iter(supplements(doc))
    for entry in doc.get("longman", []):
        lines.append("朗文 " + ", ".join(entry.get("pos", [])) + " " + detail(entry))
        lines.extend(boxes(entry))
        if not sections(entry):
            lines.extend(values(entry, "reference", "phrasal_verb"))
        for group in sections(entry):
            if group is not entry:
                lines.extend(boxes(group))
            prefix = detail(group) if group is not entry else ""
            for sense in group["senses"]:
                lines.append(next(codes) + " " + " ".join(filter(None, (prefix, detail(sense)))))
                lines.extend(boxes(sense))
    if hints:
        lines.append("跨条候选仅供核义，同形异义仍可补。")
        lines.extend("· " + row for row in hints)
    return "\n".join(lines) + "\n"


def add_labels(block):
    for raw in values(block, "label", "region", "register"):
        for text in raw.strip("()").split(", "):
            if "English" in text:
                key = "region"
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


def added_sense(lex, row):
    entry, group, sense = row
    if entry.get("pos") and not matches_pos(lex, entry):
        raise ValueError(f"朗文来源与目标词元 {lex['pos']} 词性不符")
    result = {"source": deepcopy(sense["source"])}
    # A child refines its parent's constraint. Do not borrow sibling facts,
    # guesses from text matches, or restrictions scoped to examples/variants.
    constraints = {}
    scopes = [entry] if len(entry.get("pos", [])) == 1 else []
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
    add_labels(result)
    return result


def require_fields(obj, required, allowed, path):
    if not isinstance(obj, dict) or not required <= obj.keys() <= allowed:
        raise ValueError(f"{path}: 需要 {sorted(required)}，仅允许 {sorted(allowed)}")


def merge(doc, reply):
    """Merge a first draft in memory. Never replace an edited editorial."""
    if any("definition" in s for *_, s in entries(doc)):
        raise ValueError("底稿已有正文，请直接编辑 editorial 并重新导出")
    require_fields(reply, {"lexemes"}, {"lexemes"}, "source")
    drafts = reply["lexemes"]
    if not isinstance(drafts, list) or len(drafts) != len(doc["lexemes"]):
        raise ValueError(f"需要 {len(doc['lexemes'])} 个词元")
    index = supplements(doc)
    used = set()
    for lex, other, _, _ in lexeme_pairs(doc):
        if "levels" in other:
            lex.setdefault("levels", {})["longman"] = other["levels"]
        add(lex, "longmanNodes", other["source"]["node"])
    for i, (lex, item) in enumerate(zip(doc["lexemes"], drafts), 1):
        path = f"词元{i}"
        require_fields(item, {"senses"}, {"senses", "notes", "expressions"}, path)
        if "notes" in item:
            lex["notes"] = item["notes"]
        expressions = lex.get("expressions", [])
        written = item.get("expressions", [])
        if not isinstance(written, list) or len(written) != len(expressions):
            raise ValueError(f"{path}: 需要 {len(expressions)} 个原有短语")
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
            extra = []
            for j, row in enumerate(rows):
                required = {"definition", "examples"}
                if j >= len(old):
                    required.add("source")
                require_fields(row, required, required | {"notes"}, f"{where} 第{j+1}义")
                if j < len(old):
                    target = old[j]
                    add_labels(target)
                else:
                    key = row["source"]
                    if not isinstance(key, str) or key not in index or key in used:
                        raise ValueError(f"{where}: 未知或重复的朗文来源 {key}")
                    _, group, sense = index[key]
                    if block is lex and fixed_phrases(group, sense):
                        raise ValueError(f"{key} 是多词固定表达，不能追加为主词义项")
                    target = added_sense(lex, index[key])
                    used.add(key)
                    extra.append(target)
                target.update({k: v for k, v in row.items() if k != "source"})
            if extra:
                if "senseGroups" in block:
                    block["senseGroups"].append({"senses": extra})
                else:
                    block.setdefault("senses", []).extend(extra)
    return used


def product(doc):
    def clean(value):
        if isinstance(value, list):
            return [clean(x) for x in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()
                    if k not in ("source", "inflectionBase", "longmanCandidates", "longmanNodes")}
        return value
    return clean({k: v for k, v in doc.items() if k != "longman"})
