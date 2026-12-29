"""Apply authorized, source-bound field updates on a private copy."""
from copy import deepcopy

from jsonschema import ValidationError

from mode_b import (added_sense, addition_route, append_sense, entries, phrase_block,
                    product, require_fields, scope_usage, supplements)
from word_v4 import EDITORIAL, FINAL

USAGE = {"notes", "grammar", "labels", "patterns", "collocations"}
ADDITIONS = ("add_sense", "add_expression")


class ManualRequired(ValueError):
    """No automated patch is permitted for this group."""


class ScopeError(ValueError):
    """The change exceeds or misses the associated review target."""


def source_id(obj):
    source = obj["source"]
    return {k: source[k] for k in ("book", "node")}


def change(doc, rows, patch, keys, issues):
    op, n, value = patch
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
        allowed, reason = addition_route(doc, row, lex)
        if not allowed and not any(addition_route(doc, row, other)[0] for other in doc["lexemes"]):
            raise ManualRequired(f"{code} {reason}，需人工核实归属")
        if allowed != op:
            raise ScopeError(f"{code} 第 {n} 义 {reason}，请用 {allowed or '正确词元'}")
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


def covers(key, issue, op, n, value, old):
    """Check the actual change against one of the patch's linked issues."""
    if issue["n"] not in (0, n):
        return False
    field = issue["field"]
    if key.startswith("R"):
        if field.startswith("examples["):
            return (op == "replace_example" and field == f"examples[{value['index']}].en"
                    and "en" in value and value["en"] != old["en"])
        if field in ("en", "zh"):
            return op == "replace_definition" and field in value and value[field] != old[field]
        return field == "explanation" and (op == "remove_explanation" or (
            op == "replace_explanation" and value["en"] != old["en"]))
    # A translation can change with its counterpart, never instead of the flagged text.
    target = issue.get("target", "")
    if target.startswith("examples["):
        if op != "replace_example" or target.split(".")[0] != f"examples[{value['index']}]":
            return False
    elif target.startswith("definition") and op != "replace_definition":
        return False
    elif target == "explanation.en":
        return field in ("explanation", "originality") and (op == "remove_explanation" or (
            op == "replace_explanation" and value["en"] != old["en"]))
    elif target == "explanation.priority":
        return field in ("priority", "explanation") and op == "set_priority"
    lang = target.split(".")[-1]
    if lang in ("en", "zh") and (lang not in value or old[lang] == value[lang]):
        return False
    if op in ADDITIONS:
        return field in ("sense", "phrase") and issue.get("action") != "merge"
    if op == "set_priority":
        return field in ("priority", "explanation")
    if field == "priority":
        return False
    if field == "usage":
        return op == "update_usage"
    if field == "example":
        return op == "replace_example"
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
        yield group, keys


def apply(doc, patches, refs, issues):
    current = deepcopy(doc)
    rows = list(entries(current))
    records, used = {}, set()
    for pid, (op, n, value) in patches.items():
        item = records[pid] = dict(operation=op, sense=n, value=value, issues=refs[pid])
        if 1 <= n <= len(rows):
            item["source"] = source_id(rows[n-1][-1])
    for group, keys in components(refs):
        # Preserve original ordinal targets across insertions and roll back the group on error.
        trial, targets = deepcopy((current, rows))
        changed = set()
        covered = set()
        try:
            manual = next((p for p in group if patches[p][0] == "manual"), None)
            if manual:
                pid = manual
                raise ManualRequired(f"结构建议 {patches[pid][2]}")
            for pid in group:
                op, n, value = patches[pid]
                if any(issues[k]["field"] == "structure" for k in refs[pid]):
                    raise ScopeError("结构调整须人工处理，请用 manual")
                old, fields = change(trial, targets, patches[pid], refs[pid], issues)
                matched = {k for k in refs[pid] if covers(k, issues[k], op, n, value, old)}
                if not matched:
                    raise ScopeError(f"意见 {refs[pid]} 未授权第 {n} 义的 {op} 或没有修改目标字段")
                covered.update(matched)
                if (used | changed).intersection(fields):
                    raise ValueError("同一字段冲突")
                records[pid]["before"] = old
                changed.update(fields)
            if keys - covered:
                raise ScopeError(f"关联补丁未覆盖审核目标 {sorted(keys - covered)}")
            scope_usage(trial)
            EDITORIAL.validate(trial)
            FINAL.validate(product(trial))
        except (ValidationError, ValueError, TypeError, KeyError, IndexError) as e:
            category = "manual" if isinstance(e, ManualRequired) else "scope" if isinstance(e, ScopeError) else "invalid"
            detail = f"{e.json_path} {e.message}" if isinstance(e, ValidationError) else str(e)
            reason = f"{pid} {detail[:250]}"
            for p in group:
                records[p].update(status="blocked", category=category, reason=reason)
            continue
        current, rows = trial, targets
        used.update(changed)
        for p in group:
            records[p]["status"] = "applied"
    return current, records
