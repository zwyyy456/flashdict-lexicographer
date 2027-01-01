"""Merge a cited duplicate by frozen ordinal. The original and plan retain both sources."""
from mode_b import entries, phrase_forms, values


def _covers(retained, other):
    if isinstance(retained, dict) and isinstance(other, dict):
        return all(k in retained and _covers(retained[k], v) for k, v in other.items())
    if isinstance(retained, list) and isinstance(other, list):
        return all(v in retained for v in other)
    return retained == other


def _check_metadata(other, scopes, ignored):
    for key, value in other.items():
        if key not in ignored and not any(_covers(s.get(key), value) for s in scopes):
            raise ValueError(f"合并前须将 {key} 的用法或限制完整保留在目标义或其所属层级")


def _location(locations, current, index):
    if type(index) is not int or not 1 <= index <= len(locations):
        raise ValueError("合并义序越界")
    row = locations[index - 1]
    if not any(all(a is b for a, b in zip(pos, row)) for pos in current):
        raise ValueError("合并目标已被移除或移动")
    return row


def _patterns(value):
    if not isinstance(value, str):
        raise ValueError("合并句型须为文本")
    # Alternate spellings in a slot can be listed in reverse order. Keep
    # slot boundaries, order and spelling in the published pattern.
    def slot(token):
        parts = token.split("/")
        return tuple(sorted(parts)) if all(p.isalpha() for p in parts) else (token,)
    return {tuple(slot(t) for t in p.split()) for p in value.split("|")}


def _duplicate_idiom(retained, removed):
    """An Oxford idiom can be indexed under both the noun and the verb."""
    lex, block, group, keep = retained
    other, phrase, section, drop = removed
    if lex is other or not lex.get("senses") or not other.get("senses"):
        return False
    if (block is not group or phrase is not section
            or {lex.get("pos"), other.get("pos")} != {"noun", "verb"}
            or not block.get("text") or phrase_forms(block["text"]) != phrase_forms(phrase.get("text", ""))
            or any(item.get("labels") or item.get("grammar") for item in (lex, other))):
        return False
    for parent, item, _, sense in (retained, removed):
        if (item.get("type") != "idiom" or len(item["senses"]) != 1
                or set(item) != {"type", "senses", "text", "source"}
                or item["source"]["book"] != "oaldpe" or sense["source"]["book"] != "oaldpe"
                or values(item, "expression_title") != [item["text"]]
                or item["source"].get("entry") != parent["source"]["node"]):
            return False
    return bool(keep["source"].get("definitions")
                and keep["source"]["definitions"] == drop["source"].get("definitions"))


def merge_senses(candidate, locations, index, fields):
    """Validate the shape before touching the candidate. Semantic approval is a separate check."""
    if not isinstance(fields, dict) or fields.keys() != {"from"}:
        raise ValueError("merge 只接受 from 原义序")
    current = list(entries(candidate))
    retained = _location(locations, current, index)
    lex, block, group, keep = retained
    removed = _location(locations, current, fields["from"])
    other, phrase, section, drop = removed
    duplicate_idiom = _duplicate_idiom(retained, removed)
    if (index >= fields["from"] and not duplicate_idiom) or keep is drop:
        raise ValueError("合并须保留原序在前的义项")
    source = drop["source"]
    if (keep["source"]["book"] != "oaldpe" or source["book"] not in ("oaldpe", "ldoce6")
            or (source["book"], source["node"]) == ("oaldpe", keep["source"]["node"])):
        raise ValueError("合并须保留牛津原义，且两个来源独立")
    for sense in (keep, drop):
        definition = sense.get("definition")
        if not isinstance(definition, dict) or not all(
                isinstance(definition.get(k), str) and definition[k].strip() for k in ("en", "zh")):
            raise ValueError("合并须保留完整双语释义")
    if source["book"] == "oaldpe" and keep["definition"] != drop["definition"]:
        raise ValueError("两条牛津义项须有相同的双语释义，不能按部分相似的释文合并")
    if not any(keep["definition"][k] == drop["definition"][k]
               for k in ("en", "zh")):
        raise ValueError("合并须有相同中释或英释，先核实并完整保留共同义及适用范围")
    _check_metadata(drop, retained, {"source", "definition", "examples", "longmanNodes"})
    if other is not lex and not duplicate_idiom:
        # A supplementary numeral may duplicate the noun's quantifying use,
        # and a Longman interjection may duplicate an Oxford exclamation/interjection.
        linking = (lex["pos"] == "linking_verb" and other["pos"] == "verb"
                   and any(row.get("pos") == ["verb"] and row["source"]["node"] == source.get("entry")
                           and "[linking verb]" in values(row, "grammar") for row in candidate.get("longman", [])))
        same_role = (linking or (lex["pos"] == "noun" and other["pos"] == "numeral")
                     or (lex["pos"] in ("exclamation", "interjection") and other["pos"] == "interjection"))
        if not (same_role and other["source"]["book"] == source["book"] == "ldoce6"
                and block is lex and phrase is section is other
                and (len(section["senses"]) == 1 or linking or other["pos"] == "interjection")
                and not other.get("expressions") and other.get("longmanNodes")):
            raise ValueError("不可合并独立词元")
        if other["pos"] == "interjection" and "labels" in other:
            _check_metadata({"labels": other["labels"]}, [lex, keep], set())
            _check_metadata(other, [lex], {"source", "pos", "senses", "longmanNodes", "levels", "labels"})
        else:
            _check_metadata(other, [lex], {"source", "pos", "senses", "longmanNodes", "levels"})
        for key, value in other.get("levels", {}).items():
            if lex.get("levels", {}).get(key, value) != value:
                raise ValueError("跨词元合并的分级信息冲突")
    elif block is not phrase:
        if phrase is other:
            raise ValueError("不能将主词义并入短语")
        if block is lex:
            # An attested nominal construction can become an explicit usage pattern.
            patterns = keep.get("patterns", [])
            if not (lex.get("pos") == "noun" and source["book"] == "ldoce6"
                    and phrase.get("type") == "phrase" and isinstance(patterns, list)
                    and any(isinstance(p, dict) and p.get("text") == phrase["text"] for p in patterns)):
                raise ValueError("合并名词短语须在目标义 patterns 中保留原句型")
        elif block["type"] != phrase["type"] or phrase_forms(block["text"]) != phrase_forms(phrase["text"]):
            raise ValueError("合并的短语须有相同类型和相同完整变体")
        _check_metadata(phrase, retained, {"source", "text", "type", "senses", "senseGroups"})
    if section is not group and section is not phrase:
        if "pattern" in section:
            frames = _patterns(group.get("pattern", ""))
            if candidate.get("type") == "phrasal_verb" and block is phrase is lex and group is not lex:
                for frame in group.get("patterns", []):
                    if isinstance(frame, dict) and set(frame) == {"text"}:
                        frames.update(_patterns(frame["text"]))
            if not _patterns(section["pattern"]) <= frames:
                raise ValueError("目标组须在主句型或 group.patterns 中保留原句型")
        _check_metadata(section, retained, {"source", "senses", "pattern"})

    # Never erase a parent that still carries other senses or independent expressions.
    remove_block = len(section["senses"]) == 1 and len(phrase.get("senseGroups", [section])) == 1
    if remove_block and phrase is lex:
        raise ValueError("不可移除词元全部主词义")
    for example in drop["examples"]:
        if example not in keep["examples"]:
            keep["examples"].append(example)
    nodes = [*keep.get("longmanNodes", []), *drop.get("longmanNodes", [])]
    if source["book"] == "ldoce6":
        nodes.append(source["node"])
    if nodes:
        keep["longmanNodes"] = list(dict.fromkeys(nodes))
    if duplicate_idiom:
        other["expressions"] = [b for b in other["expressions"] if b is not phrase]
        if not other["expressions"]:
            del other["expressions"]
    elif other is not lex:
        lex["longmanNodes"] = list(dict.fromkeys([*lex.get("longmanNodes", []), *other["longmanNodes"]]))
        if "levels" in other:
            lex.setdefault("levels", {}).update(other["levels"])
        if remove_block:
            candidate["lexemes"] = [item for item in candidate["lexemes"] if item is not other]
        else:
            section["senses"] = [s for s in section["senses"] if s is not drop]
    elif remove_block:
        lex["expressions"] = [p for p in lex["expressions"] if p is not phrase]
        if not lex["expressions"]:
            del lex["expressions"]
    elif len(section["senses"]) == 1:
        phrase["senseGroups"] = [g for g in phrase["senseGroups"] if g is not section]
    else:
        section["senses"] = [s for s in section["senses"] if s is not drop]
