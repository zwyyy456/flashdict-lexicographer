"""Apply authorized, source-bound field updates on a private copy."""
from copy import deepcopy

from jsonschema import ValidationError

from mode_b import (added_sense, append_sense, entries, fixed_phrases, phrase_block,
                    product, require_fields, supplements)
from word_v4 import EDITORIAL, FINAL

USAGE = {"notes", "grammar", "labels", "patterns", "collocations"}
ADDITIONS = ("add_sense", "add_expression")


def source_id(obj):
    source = obj["source"]
    return {k: source[k] for k in ("book", "node")}


def change(doc, rows, patch, keys, issues):
    op, n, value = patch
    if op == "manual":
        raise ValueError(f"结构建议 {value}")
    if not 1 <= n <= len(rows) or all(issues[k]["n"] not in (0, n) for k in keys):
        raise ValueError("原义序越界或与审核意见不符")
    lex, block, group, sense = rows[n-1]
    if op in ADDITIONS:
        require_fields(value, {"source", "definition", "examples"}, {"source", "definition", "examples"}, op)
        code = value["source"]
        row = supplements(doc).get(code)
        if (not row or not row[2]["source"].get("definitions")
                or any(k.startswith("L") and k != code for k in keys)):
            raise ValueError("缺少对应的朗文来源")
        if bool(fixed_phrases(*row[1:])) != (op == "add_expression"):
            raise ValueError("固定表达归属待复核")
        new = added_sense(doc, row)
        new.update(definition=value["definition"], examples=value["examples"])
        if any(s["definition"] == new["definition"] for *_, s in entries(doc)):
            raise ValueError("已有相同释义")
        dest = phrase_block(doc, lex, row) if op == "add_expression" else lex
        append_sense(dest, new)
        return {"destination": source_id(lex), "origin": source_id(new)}, [("add", code)]
    if op in ("replace_definition", "replace_example"):
        example = op == "replace_example"
        required = {"index"} if example else set()
        require_fields(value, required, required | {"zh", "en"}, op)
        j = value.get("index")
        if example and (type(j) is not int or not 0 <= j < len(sense["examples"])):
            raise ValueError("例句下标错误")
        target = sense["examples"][j] if example else sense["definition"]
        old = deepcopy(target)
        fields = [(n, op, j, k) for k in value.keys() - required if target[k] != value[k]]
        target.update({k: value[k] for k in value.keys() - required})
    elif op == "update_usage":
        require_fields(value, set(), USAGE, op)
        old = {k: sense.get(k) for k in value}
        fields = [(n, k) for k in value if value[k] != old[k]]
        for k, v in value.items():
            if v is None:
                sense.pop(k, None)
            else:
                sense[k] = v
    elif op in ("replace_explanation", "remove_explanation", "set_priority") and "explanation" in sense:
        old = deepcopy(sense["explanation"])
        if op == "remove_explanation" and value is None:
            del sense["explanation"]
        elif op == "set_priority" and value in ("high", "medium"):
            sense["explanation"]["priority"] = value
        else:
            if op != "replace_explanation":
                raise ValueError("讲解操作不符")
            require_fields(value, {"priority", "en"}, {"priority", "en"}, op)
            sense["explanation"] = value
        fields = [(n, "explanation")] if old != sense.get("explanation") else []
    else:
        raise ValueError("未经授权的操作或目标不存在")
    if not fields:
        raise ValueError("补丁未改变内容")
    return old, fields


def permits(key, issue, op, n, value, sense):
    if issue["n"] not in (0, n):
        return False
    field = issue["field"]
    # A translation can change with its counterpart, never instead of the flagged text.
    target = issue.get("target", "")
    lang = target.split(".")[-1]
    if op == "replace_definition" and field in ("en", "zh"):
        lang = field
    if op in ("replace_definition", "replace_example") and lang in ("en", "zh"):
        if not isinstance(value, dict) or lang not in value:
            return False
        old = sense["definition"] if op == "replace_definition" else sense["examples"][value["index"]]
        if old[lang] == value[lang]:
            return False
    if key.startswith("R"):
        if field.startswith("example "):
            return (op == "replace_example" and isinstance(value, dict)
                    and value.get("index") == int(field.split()[1])-1)
        if field in ("en", "zh"):
            return op == "replace_definition" and isinstance(value, dict) and field in value
        return field == "explanation" and op in ("replace_explanation", "remove_explanation")
    if op in ADDITIONS:
        return field in ("sense", "phrase")
    if op == "set_priority":
        return field in ("priority", "explanation")
    if field == "priority":
        return False
    if field == "usage":
        return op == "update_usage"
    if field == "example":
        target = issue.get("target", "")
        return (op == "replace_example" and isinstance(value, dict)
                and (not target.startswith("examples[") or target.split("]")[0] == f"examples[{value.get('index')}"))
    if field == "explanation":
        return op in ("replace_explanation", "remove_explanation")
    if field == "definition":
        return op == "replace_definition"
    return field in ("sense", "phrase", "originality")


def components(refs):
    """Shared patches or decisions form an indivisible group."""
    remaining = list(refs)
    while remaining:
        group = [remaining.pop(0)]
        keys = set(refs[group[0]])
        while more := [p for p in remaining if keys.intersection(refs[p])]:
            for p in more:
                remaining.remove(p)
                group.append(p)
                keys.update(refs[p])
        yield group


def apply(doc, patches, refs, issues):
    current = deepcopy(doc)
    rows = list(entries(current))
    records, used = {}, set()
    for pid, (op, n, value) in patches.items():
        item = records[pid] = dict(operation=op, sense=n, value=value, issues=refs[pid])
        if 1 <= n <= len(rows):
            item["source"] = source_id(rows[n-1][-1])
    for group in components(refs):
        # Preserve original ordinal targets across insertions and roll back the group on error.
        trial, targets = deepcopy((current, rows))
        changed = set()
        try:
            for pid in group:
                op, n, value = patches[pid]
                if op != "manual" and (not 1 <= n <= len(targets) or not any(
                        permits(k, issues[k], op, n, value, targets[n-1][-1]) for k in refs[pid])):
                    raise ValueError("审核目标未授权该义序或操作")
                old, fields = change(trial, targets, patches[pid], refs[pid], issues)
                if (used | changed).intersection(fields):
                    raise ValueError("同一字段冲突")
                records[pid]["before"] = old
                changed.update(fields)
            EDITORIAL.validate(trial)
            FINAL.validate(product(trial))
        except (ValidationError, ValueError, TypeError, KeyError, IndexError) as e:
            reason = f"{pid} {str(e)[:250]}"
            for p in group:
                records[p].update(status="blocked_by_structure", reason=reason)
            continue
        current, rows = trial, targets
        used.update(changed)
        for p in group:
            records[p]["status"] = "applied"
    return current, records
