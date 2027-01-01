"""Case checkpoints accelerate drafting. Only followup's whole-word receipt can release a word."""
from collections import Counter
import json
import re

from mode_b import entries, supplements
from review_queue import digest
from word_v4 import read, write

FOCUS = "局部修订，仅改指定原义。保留原编号，邻义只作对照。"
WHOLE = "whole"


def header(obj):
    return {k: v for k, v in obj.items() if k not in (
        "senses", "senseGroups", "expressions", "lexemes", "longman", "oxfordHeaders")}


def vicinity(case):
    targets = case.get("targets")
    if not targets or case.get("coverage"):
        return set()
    if not case.get("local") and any(issue.get("字段") not in (
            "definition", "example", "explanation", "originality", "en", "zh")
            or not int(issue.get("原义序") or 0) for issue in case.get("issues", [])):
        return set()
    return {i for n in targets for i in (n - 1, n, n + 1) if i > 0}


def local_rows(doc, indices):
    numbers = {id(lex): i for i, lex in enumerate(doc["lexemes"], 1)}
    for n, (lex, block, group, sense) in enumerate(entries(doc), 1):
        if n not in indices:
            continue
        row = dict(n=n, lex=numbers[id(lex)], parent=header(lex), sense=sense)
        if block is not lex:
            row["phrase"] = header(block)
        if group is not block:
            row["group"] = header(group)
        yield row


def focused(doc, cases):
    scopes = [vicinity(case) for case in cases.values()]
    if not scopes or not all(scopes):
        return None
    selected = set.union(*scopes)
    cited = set(re.findall(r"(?<![A-Za-z0-9])[OL][1-9]\d*", json.dumps(cases, ensure_ascii=False)))
    codes = {}
    for n, (*_, sense) in enumerate(entries(doc), 1):
        if sense["source"]["book"] == "oaldpe":
            codes[n] = f"O{len(codes) + 1}"
            if codes[n] in cited:
                selected.add(n)
    rows = list(local_rows(doc, selected))
    if not rows or len(rows) >= sum(1 for _ in entries(doc)):
        return None
    nodes = set()
    parents = {}
    for row in rows:
        if row["n"] in codes:
            row["oxford"] = codes[row["n"]]
        parents[row["lex"]] = row.pop("parent")
        sense = row["sense"]
        nodes.update(sense.get("longmanNodes", []))
        if sense["source"]["book"] == "ldoce6":
            nodes.add(sense["source"]["node"])
    sources = {code: [header(lex), header(group) if group is not lex else {}, sense]
               for code, (lex, group, sense) in supplements(doc).items()
               if code in cited or sense["source"]["node"] in nodes}
    return dict(entry=header(doc), lexemes=parents, rows=rows, longman=sources)


def independent(case, row):
    return bool(vicinity(case)) and (row[0] == "keep" or (
        row[0] == "fix" and all(layer == "sense" and n in case["targets"] for layer, n, _ in row[3])))


def verification_scope(candidate, case, row, verdict):
    if not independent(case, row) or verdict[2] not in case["targets"]:
        return None
    # Citations to other Oxford ordinals may depend on distant candidate senses.
    if re.search(r"(?<![A-Za-z0-9])O[1-9]\d*", json.dumps(case, ensure_ascii=False)):
        return digest(candidate)
    return digest([header(candidate), list(local_rows(candidate, vicinity(case)))])


class Checkpoints:
    def __init__(self, folder, protocol, doc, cases, evidence):
        self.cases = cases
        origin, *rules = protocol
        self.origin = origin
        base = digest([rules, doc])
        self.paths = {}
        seen = Counter()
        for k, case in cases.items():
            key = digest([base, case, evidence[k]])
            self.paths[k] = folder / "drafts" / f"{key}-{seen[key]}.json"
            seen[key] += 1
        self.saved = {}
        for k, path in self.paths.items():
            if path.is_file():
                data = read(path)
                if data.pop("stamp", None) != digest([path.stem, data]):
                    raise ValueError("事项草稿校验失败，请先归档")
                self.saved[k] = data

    def forget(self, keys):
        for k in list(keys):
            self.saved.pop(k, None)
            self.paths[k].unlink(missing_ok=True)

    def store(self, k, row, candidate=None, check=None):
        data = dict(plan=row, origin=self.origin)
        if check and check[0] == "pass":
            data.update(check=check, scope=verification_scope(candidate, self.cases[k], row, check))
        path = self.paths[k]
        write(path, dict(data, stamp=digest([path.stem, data])))
        self.saved[k] = data

    def passed(self, candidate, plan):
        # Any operation beyond individual sense fields requires a fresh full review.
        if any(row[0] == "fix" and any(op[0] != "sense" for op in row[3]) for row in plan.values()):
            return {}
        passed = {}
        for k, data in self.saved.items():
            if data.get("origin") == self.origin and data.get("scope") and data["plan"] == plan[k]:
                if data["scope"] == verification_scope(candidate, self.cases[k], plan[k], data["check"]):
                    passed[k] = data["check"]
        return passed
