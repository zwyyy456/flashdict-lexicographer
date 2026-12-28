"""Build a single word's writing task, then merge only author-owned fields."""
from copy import deepcopy
import json
import re

from quality import QUALITY
from export_editorial import (ASSETS, add, canonical_pos, facts, grammar, leaves, lexeme_pairs,
                              matches_pos, normalize, sections)

SUPPORTED_POS = set(json.loads((ASSETS / "entry.v4.schema.json").read_text(encoding="utf8"))["$defs"]["pos"]["enum"])

PROMPT = QUALITY + "\n" + """独立编写 FlashDict。只读本题，输出纯 JSON 至 source.json。
{"lexemes":[{"senses":[{"definition":{"zh":"精确中释","en":"简明英文释义"},"examples":[{"en":"能区分本义的原创例句","zh":"自然中译"}]}]}]}
按词元及牛津 O 原序逐义写，不漏、不并、不调序。朗文 L 仅补现有义项、短语、说明和其他词条均未覆盖的独立义，追加到对应 senses 末尾，仅增补义标 "source":"L数字"。搭配、语境或分义粗细不同不增补。
首稿不写 explanation。下笔前先核对全词覆盖。逐项看朗文，已覆盖的保留，含义接近但遗漏重要范围的扩充原义，纯用法差异写入例句或说明，独立缺义才新增。核查词性、固定表达及跨条归属。不能仅凭相似断定完整覆盖。
检查施受双方、方向、否定、过程与结果、可能与必然。删掉条件会让释义包含错误情形时保留，不堆百科细节。
两书用于判定义界。先辨清相邻义的区别，再独立组织中英文。中文优先用自然、精确的对应词，必要时简释。两种语言都要保留对象、范围、程度、条件和语气。
英文优先用 A2–B1 常用词。每义都写能独立理解的简明释义 definition.en，包括短语和习语。用短语概括核心含义，通常 8–18 词，简单概念可更短，准确表达所需时允许更长、用完整句或必要术语。按需说清类别与用途、动作与结果、状态或说话意图。
示范仅供学习写法。
corkscrew → a tool with a metal spiral for pulling corks out of bottles
fold → to bend something so that one part lies over another
take a rain check → to say no to an invitation for now but leave open the chance of accepting later
frankly → used to introduce an honest opinion that may upset someone
每义至少一例，含目标词或屈折形式。原创场景，体现本义与自然搭配，符合语法和语域，译文准确自然。必要时在词元或义项加 notes 数组，元素如 {"type":"usage","zh":"…"}，type 也可用 common_mistake 或 distinction。
逐例反选最贴切的义项，若属于邻义则重写，含混时补区分语境。固定表达展示实际形式。例译核对角色、方向、程度、条件、否定和结果。例句不能仅换姓名、数字或标点。
交稿前逐义修正。中英是否同义，例句能否辨义？避免循环释义、照搬或仅换词、调序、删拼原文。必要术语、固定表达及准确自然的常规短释可保留。准确性优先。只交最终 JSON。"""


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


def missing_pos(doc, entry):
    """Only an explicit, single Longman POS can extend the Oxford inventory."""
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
    """Auto-route only literal titles. Do not expand alternatives or templates."""
    forms = values(sense, "fixed_expression") or values(group, "fixed_expression")
    if len(forms) != 1 or not sense["source"].get("definitions"):
        return None
    title = forms[0]
    words = normalize(title).split()
    head = normalize(doc["headword"])
    forms = {head}
    # A directly attested noun phrase can use a regular plural (the facilities).
    if any(entry.get("pos") == ["noun"] and entry["source"]["node"] == sense["source"].get("entry")
           for entry in doc.get("longman", [])):
        if re.search("[^aeiou]y$", head):
            forms.add(head[:-1] + "ies")
        else:
            forms.add(head + ("es" if re.search("(s|x|z|ch|sh)$", head) else "s"))
    if (len(words) > 1 and forms.intersection(words)
            and not {"etc", "somebody", "something", "sb", "sth"} & {w.removesuffix("'s") for w in words}
            and re.fullmatch(r"[\w’' -]+", title)):
        return title
    return None


def phrase_key(text):
    # Capitalization can distinguish senses, e.g. "the mob" and "the Mob".
    return " ".join(text.replace("’", "'").split())


def matching_expressions(lex, title):
    return [b for b in lex.get("expressions", [])
            if any(phrase_key(part) == phrase_key(title)
                   for form in [b["text"], *b.get("variants", [])] for part in form.split("|"))]


def author_text(doc, hints=()):
    lines = [PROMPT]
    if any(lex.get("expressions") for lex in doc["lexemes"]):
        lines.append('已有短语按原序另放所属词元的 "expressions":[{"senses":[正文]}]，不回传标题。')
    if any(not sections(lex) and (lex.get("expressions") or lex.get("relations")) for lex in doc["lexemes"]):
        lines.append('只有短语或跨条引用的词元仍保留，主词无义时写 "senses":[]。独立成条的内容不在这里编写。')
    if any("senseGroups" in b for lex in doc["lexemes"] for b in [lex, *lex.get("expressions", [])]):
        lines.append("组仅供理解。同一词元或短语的各组按序连续写入同一个 senses。")
    sources = supplements(doc)
    for entry in doc.get("longman", []):
        pos = missing_pos(doc, entry)
        keys = [k for k, (e, g, s) in sources.items()
                if e is entry and not fixed_phrases(g, s) and s["source"].get("definitions")]
        if pos and keys:
            lines.append(f'牛津缺 {pos} 词性。核实 {"、".join(keys)} 的独立用法后，在 lexemes 末尾另加'
                         '一个 {"senses":[…]}，逐义标 source，不填 pos，不并入原词元。')
    if any(fixed_phrases(g, s) for _, g, s in sources.values()):
        lines.append("多词固定表达不算主词义。已有短语的独立缺义补在对应短语末尾，普通搭配只用于例句或说明。没有对应短语且不在以下自动归入清单的固定表达不要追加或自建，留待审核。")
        titles = [f"{k} {title}" for k, (e, g, s) in sources.items()
                  if (title := phrase_title(doc, g, s)) and any(matches_pos(l, e) for l in doc["lexemes"])]
        if titles:
            lines.append("以下短语若有未覆盖的独立含义，带 source 写在所属词元 senses 末尾，程序自动归入短语，"
                         "无需新增 expressions 元素。" + "、".join(titles))
    return "\n".join([*lines, "", "分义与用法参考", materials(doc, hints)])


def materials(doc, hints=()):
    lines = ["词头 " + doc["headword"]]
    sources = supplements(doc)
    codes_by_node = {s["source"]["node"]: key for key, (_, _, s) in sources.items()}
    n = 0
    for k, lex in enumerate(doc["lexemes"], 1):
        ipa = ", ".join(x["ipa"] for x in lex.get("pronunciations", {}).get("uk", []))
        lines.append(f"词元{k} {lex['pos']} {ipa} {detail(lex)}")
        if not sections(lex) and not lex.get("expressions") and not lex.get("relations"):
            keys = [key for key, (entry, _, _) in sources.items()
                    if entry["source"]["node"] in lex.get("longmanNodes", [])]
            lines.append("牛津仅有词头。按朗文 " + "、".join(keys) + " 补写本词性正文，每义标 source。")
        lines.extend(boxes(lex))
        for block in [lex, *lex.get("expressions", [])]:
            if block is not lex:
                lines.append("短语 " + block["text"] + " " + detail(block))
                lines.extend(boxes(block))
            for group in sections(block):
                if group is not block:
                    label = group.get("pattern", group.get("label", {}).get("en", ""))
                    lines.append("组 " + (label or "（无标题）") + " " + detail(group))
                    lines.extend(boxes(group))
                for sense in group["senses"]:
                    # During review the merged tree also contains Longman additions.
                    # Never present them as independent Oxford evidence.
                    if sense["source"]["book"] == "ldoce6":
                        code = codes_by_node[sense["source"]["node"]]
                        lines.append(f"正文已增补自 {code}，原义见下方朗文资料。")
                        continue
                    n += 1
                    lines.append(f"O{n} " + detail(sense))
                    lines.extend(boxes(sense))
        if refs := values(lex, "pvref"):
            lines.append("独立成条 " + ", ".join(refs))
        elif not sections(lex):
            for link in lex.get("relations", []):
                lines.append("参见 " + link.get("lookup", link["text"]))
    codes = iter(sources)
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


def origin(block):
    return {k: block["source"][k] for k in ("book", "lookup", "entry", "node", "anchor") if k in block["source"]}


def added_blocks(blocks):
    started = False
    for block in blocks:
        if block["source"]["book"] == "ldoce6":
            started = True
            yield block
        elif started:
            raise ValueError("增补词元或短语只能放在原有序列末尾")


def validate_containers(doc):
    sources = {e["source"]["node"]: e for e in doc.get("longman", [])}
    added = set()
    for lex in added_blocks(doc["lexemes"]):
        node = lex["source"]["node"]
        entry = sources.get(node)
        if not entry or origin(lex) != origin(entry) or lex.get("longmanNodes") != [node]:
            raise ValueError("增补词元的朗文来源不符")
        if lex["pos"] != missing_pos(doc, entry) or lex["pos"] in added:
            raise ValueError("增补词元的词性重复、不明确或与朗文不符")
        if not any(s["source"].get("definitions") for s in leaves(lex)):
            raise ValueError("增补词元需要独立的主词义项")
        added.add(lex["pos"])
    for lex in doc["lexemes"]:
        for block in added_blocks(lex.get("expressions", [])):
            if block["type"] != "phrase" or len(matching_expressions(lex, block["text"])) != 1:
                raise ValueError("增补短语类型不符或标题重复")


def validate_additions(doc):
    """Recheck additions against Longman leaves even after manual edits."""
    validate_containers(doc)
    by_node = {row[2]["source"]["node"]: (key, row) for key, row in supplements(doc).items()}
    used = {}
    # entries() visits each main or expression sequence contiguously.
    last_added_block = None
    for lex, block, group, item in entries(doc):
        source = item["source"]
        new_lex = lex["source"]["book"] == "ldoce6"
        new_phrase = block is not lex and block["source"]["book"] == "ldoce6"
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
        if (block is lex and not lex.get("expressions") and not lex.get("relations")
                and sections(lex)[0]["senses"][0]["source"]["book"] == "ldoce6"
                and entry["source"]["node"] not in lex.get("longmanNodes", [])):
            raise ValueError(f"{key} 与仅有词头的词元所匹配的朗文来源不符")
        if block is lex and fixed_phrases(parent, sense):
            raise ValueError(f"{key} 是多词固定表达，不能追加为主词义项")
        if new_phrase:
            owner = sense if values(sense, "fixed_expression") else parent
            title = phrase_title(doc, parent, sense)
            first = block is not last_added_block
            if (not matches_pos(lex, entry) or not title or phrase_key(block["text"]) != phrase_key(title)
                    or first and (origin(block) != origin(owner) or block["text"] != title)):
                raise ValueError(f"{key} 与增补短语的固定表达或来源不符")
        elif block is not lex and (title := phrase_title(doc, parent, sense)):
            if block not in matching_expressions(lex, title):
                raise ValueError(f"{key} 与目标短语的固定表达不符")
        if group is not block:
            if (group is not block["senseGroups"][-1] or {"label", "pattern", "source"} & group.keys()
                    or group["senses"][0]["source"]["book"] != "ldoce6"):
                raise ValueError(f"{key} 应放在末尾无标题组")
        used[node] = key
        last_added_block = block
    return used


def added_sense(row):
    entry, group, sense = row
    result = {"source": deepcopy(sense["source"])}
    # A child refines its parent's constraint. Do not borrow sibling facts,
    # guesses from text matches, or restrictions scoped to examples/variants.
    constraints = {}
    scopes = [entry] if len(entry.get("pos", [])) == 1 and not fixed_phrases(group, sense) else []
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
        raise ValueError("多词固定表达缺少明确标题或释义，不能自动增补短语")
    matches = matching_expressions(lex, title)
    if len(matches) > 1:
        raise ValueError(f"固定表达 {title} 对应多个短语，请指定已有短语")
    if matches:
        return matches[0]
    owner = sense if values(sense, "fixed_expression") else group
    block = dict(type="phrase", text=title, source=origin(owner))
    lex.setdefault("expressions", []).append(block)
    return block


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
                require_fields(row, required, required | {"notes", "explanation"}, f"{where} 第{j+1}义")
                if j < len(old):
                    target = old[j]
                    add_labels(target)
                else:
                    evidence = supplement_row(index, row, where)
                    target = added_sense(evidence)
                    if block is lex and fixed_phrases(*evidence[1:]):
                        routed.append((evidence, target))
                    else:
                        append_sense(block, target)
                target.update({k: v for k, v in row.items() if k != "source"})
        if not sections(lex) and not expressions and not lex.get("relations"):
            raise ValueError(f"{path}: 仅有词头，请按匹配的朗文来源补写正文")
        for evidence, target in routed:
            append_sense(phrase_block(doc, lex, evidence), target)
    return set(validate_additions(doc).values())


def product(doc):
    # Publishing a revised editorial skips merge. Check provenance before stripping it.
    validate_additions(doc)

    def clean(value):
        if isinstance(value, list):
            return [clean(x) for x in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()
                    if k not in ("source", "inflectionBase", "longmanCandidates", "longmanNodes")}
        return value
    return clean({k: v for k, v in doc.items() if k not in ("longman", "oxfordHeaders")})
