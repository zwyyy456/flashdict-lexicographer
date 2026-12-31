"""Redistribute sourced senses without discarding a title or extending a label."""
from copy import deepcopy

from export_editorial import SUPPORTED_POS, matches_pos
from mode_b import append_sense, distinct_readings, existing_titles, origin, values


def rehome_expressions(candidate, moves):
    """Move a complete Oxford idiom after its duplicate senses have been merged."""
    for lex, block, target, selected in moves.values():
        if (not all(any(l is x for x in candidate["lexemes"]) for l in (lex, target))
                or not any(b is block for b in lex.get("expressions", []))
                or {lex["pos"], target["pos"]} != {"noun", "verb"}
                or any(obj["source"]["book"] != "oaldpe" for obj in (lex, block, target))
                or block["source"].get("entry") != lex["source"]["node"]
                or any(l.get("labels") or l.get("grammar") for l in (lex, target))
                or block["type"] != "idiom" or values(block, "expression_title") != [block["text"]]
                or not block.get("senses") or selected != {id(s) for s in block["senses"]}
                or any(s["source"]["book"] != "oaldpe" for s in block["senses"])
                or any(existing_titles(target, part.strip()) for part in block["text"].split("|"))):
            raise ValueError("须完整移动同一牛津习语，保留原题和各义，目标词元中不可重复")
        lex["expressions"] = [b for b in lex["expressions"] if b is not block]
        if not lex["expressions"]:
            del lex["expressions"]
        blocks = target.setdefault("expressions", [])
        at = next((i for i, item in enumerate(blocks) if item["source"]["book"] != "oaldpe"), len(blocks))
        blocks.insert(at, block)


def move_phrase(locations, row, target):
    """Rehome a single Longman addition under its attested Oxford expression."""
    if type(target) is not int or not 1 <= target <= len(locations):
        raise ValueError("目标短语义序无效")
    lex, block, group, sense = row
    other, dest, _, _ = locations[target - 1]
    blocks = lex.get("expressions", [])
    if (other is not lex or dest is block or group is not block
            or any(not any(b is item for b in blocks) for item in (block, dest))
            or dest["source"]["book"] != "oaldpe" or block["source"]["book"] != "ldoce6"
            or sense["source"]["book"] != "ldoce6" or block.get("type") != "phrase"
            or len(block.get("senses", [])) != 1 or block["senses"][0] is not sense
            or set(block) - {"text", "source", "type", "senses"}
            or set(dest) - {"text", "source", "type", "senses", "senseGroups", "variants"}):
        raise ValueError("限同词元单义朗文短语移到牛津原题，先逐义核对并保留共有标签")
    remaining = [b for b in blocks if b is not block]
    matches = existing_titles(dict(expressions=remaining), block["text"])
    if len(matches) != 1 or matches[0] is not dest:
        raise ValueError("目标短语须唯一且完整保留朗文原题")
    lex["expressions"] = remaining
    append_sense(dest, sense)


def move_sense(candidate, locations, index, fields):
    """Use original sense identities and current lexeme positions for successive moves."""
    if type(index) is not int or not 1 <= index <= len(locations) or not isinstance(fields, dict):
        raise ValueError("移动须指定有效的原义序及目标")
    lex, block, group, sense = locations[index - 1]
    if fields.keys() == {"phrase"}:
        return move_phrase(locations, locations[index - 1], fields["phrase"])
    lexemes = candidate["lexemes"]
    old = lex.get("senses", [])
    source = sense["source"]
    if (lex is not block or group is not lex or not any(item is lex for item in lexemes)
            or not any(item is sense for item in old) or source["book"] not in ("oaldpe", "ldoce6")):
        raise ValueError("只能移动仍在原处的未分组主词义")
    if fields.keys() == {"expression"}:
        title = fields["expression"]
        if (source["book"] != "oaldpe" or len(old) < 2 or not isinstance(title, str)
                or len(title.split()) < 2 or values(sense, "variant") != [title]
                or candidate["headword"].casefold() not in title.casefold().split()
                or existing_titles(lex, title)):
            raise ValueError("短语须对应原书唯一的多词变体且未重复收录")
        old.pop(next(i for i, item in enumerate(old) if item is sense))
        expressions = lex.setdefault("expressions", [])
        at = next((i for i, b in enumerate(expressions) if b["source"]["book"] != "oaldpe"), len(expressions))
        expressions.insert(at, dict(type="phrase", text=title, source=origin(sense), senses=[sense]))
        return
    entry = None
    if source["book"] == "ldoce6":
        entry = next((e for e in candidate["longman"] if e["source"]["node"] == source["entry"]), None)
        if entry is None:
            raise ValueError("移动义缺少朗文来源")

    new = "pos" in fields
    if new:
        if (fields.keys() - {"pos", "pronunciations"} or not isinstance(fields["pos"], str)
                or fields["pos"] not in SUPPORTED_POS or lex["source"]["book"] != "oaldpe"):
            raise ValueError("新词元只接受有据词性和可选发音，须从牛津词元分出")
        if entry and source["entry"] not in lex.get("longmanNodes", []):
            raise ValueError("原词元未匹配该朗文词头")
        if not entry and any(fields["pos"] in item["pos"].split(", ") and
                             not distinct_readings(fields, item) for item in lexemes):
            raise ValueError("已有此词性，请直接指定目标词元号")
        target = dict(deepcopy(fields), source=deepcopy(entry["source"]) if entry else origin(sense))
    elif (fields.keys() == {"lex"} and type(fields["lex"]) is int
          and 1 <= fields["lex"] <= len(lexemes)):
        target = lexemes[fields["lex"] - 1]
        if target is lex or "senseGroups" in target or target["source"]["book"] == "review":
            raise ValueError("目标须是另一个未分组的原书词元")
    else:
        raise ValueError("移动目标须为词元号 lex 或新词性 pos")

    if entry and (not matches_pos(target, entry) or
                  (target["source"]["book"] == "ldoce6" and origin(target) != origin(entry))):
        raise ValueError("朗文义和目标词元的词性或来源不符")
    # A bare Longman supplement can disappear after its final sense moves.
    # Do not discard independent metadata or orphan Oxford headers.
    remove = len(old) == 1 and not lex.get("expressions")
    reanchor = not entry and target["source"]["book"] == "ldoce6"
    displaced = lex if remove else target if reanchor else None
    if displaced and displaced["source"]["book"] == "ldoce6" and not any(
            all(e["source"].get(k) == v for k, v in displaced["source"].items())
            for e in candidate["longman"]):
        raise ValueError("不能丢失朗文原始记录以外的词头信息")
    if remove and (new or lex["source"]["book"] != "ldoce6" or
                   any(target.get(k) != value for k, value in lex.items()
                       if k not in {"senses", "source", "pos", "longmanNodes"})):
        raise ValueError("不能移空原词元或丢失其独立信息")
    old.pop(next(i for i, item in enumerate(old) if item is sense))
    if remove:
        lexemes.remove(lex)
    elif not old:
        del lex["senses"]

    if reanchor:
        # A mixed lexeme is anchored by its Oxford sense. Keep the mapped
        # Longman entry and all its sense-level provenance intact.
        target["source"] = origin(sense)
        lexemes.remove(target)
        new = True
    if new:
        allowed = {"oaldpe"} if not entry else {"oaldpe", "ldoce6"}
        at = next((i for i, l in enumerate(lexemes) if l["source"]["book"] not in allowed), len(lexemes))
        lexemes.insert(at, target)
    rows = target.setdefault("senses", [])
    if entry:
        nodes = target.setdefault("longmanNodes", [])
        if source["entry"] not in nodes:
            nodes.append(source["entry"])
    allowed = {"oaldpe", "ldoce6"} if entry else {"oaldpe"}
    at = next((i for i, row in enumerate(rows) if row["source"]["book"] not in allowed), len(rows))
    rows.insert(at, sense)
