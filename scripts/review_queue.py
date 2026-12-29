# /// script
# requires-python = ">=3.9"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""Track post-publication decisions without modifying the frozen batch or dictionary."""
import argparse
import csv
from collections import Counter, defaultdict
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from word_v4 import FINAL, ROOT, filename, read, write

ACTIONS = {"优先修订": "待修订", "第二轮修订": "待修订", "先查证": "待查证",
           "本轮略过": "待关闭", "另行补编": "待补编"}
SOURCES = {"manual": "人工结构调整", "risk": "编辑补充风险", "recheck": "改稿未通过复核",
           "defer": "证据不足，暂缓", "finalOverlap": "定稿新增重合", "supplement": "跨词条补编"}
HEADER = ["事项号", "词头", "阶段", "分类", "状态", "原始序号", "处理意见", "处理结果", "证据"]


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def table(path, header, data):
    stream = StringIO()
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(header)
    writer.writerows(data)
    write(path, "\ufeff" + stream.getvalue())


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def route(record, held, issues):
    kind, ref = record["类型"], record["关联"]
    if kind == "supplement":
        return "另行补编", "跨条覆盖"
    if kind == "manual":
        return "优先修订", "人工结构调整"
    if kind == "recheck":
        if held and ref == "same" and issues and all(
                r["等级"] == "improve" and r.get("定稿") == "保留原稿" for r in issues):
            return "本轮略过", "等效改稿已回退"
        if held and any(r["等级"] == "error" for r in issues):
            return "第二轮修订", "改稿回退，原问题待修"
        return "先查证", "复核结果待判"
    if kind in ("finalOverlap", "overlap"):
        return "第二轮修订", "原创性复核"
    if kind == "defer" and any(r["字段"] in ("sense", "phrase", "L") for r in issues):
        return "先查证", "潜在缺义"
    return "先查证", "证据待核"


def collect(work, analysis=None, *, reports=None):
    reports = reports or work / "reports"
    raw = rows(reports / "queue.tsv")
    indexed = defaultdict(list)
    for issue in rows(reports / "issues.tsv"):
        for patch in issue.get("补丁", "").split(","):
            if patch:
                indexed[issue["词头"], patch].append(issue)
        indexed[issue["词头"], issue["编号"]].append(issue)
    curated = {}
    if analysis:
        for r in rows(analysis):
            i = int(r["队列序号"])
            if i in curated or not r["事项号"].strip():
                raise ValueError(f"分类表编号异常 {i}")
            curated[i] = r
        if set(curated) != set(range(1, len(raw) + 1)):
            raise ValueError("分类表与原始队列的序号不一致")
    items = {}
    for i, r in enumerate(raw, 1):
        word, code = r["词头"], r["编号或义序"]
        report = work / "final/reports" / filename(word)
        issues = indexed[word, code]
        held = r["类型"] == "recheck" and report.is_file() and code in read(report)["held"]
        stage, category = route(r, held, issues)
        key, note = f"Q{i:03}", r["复核依据"]
        if curated:
            c = curated[i]
            if (c["词头"], c["记录来源"], c["编号或义序"], c["原关联"], c["原队列理由"]) != (
                    word, SOURCES.get(r["类型"]), code, r["关联"], r["复核依据"]):
                raise ValueError(f"分类表与原始记录不符 {i}")
            key, stage, category, note = (c[k] for k in ("事项号", "建议", "问题", "处理意见"))
        item = items.setdefault(key, dict(word=word, stage=stage, category=category, note=note, records=[]))
        if stage not in ACTIONS or (item["word"], item["stage"], item["category"]) != (word, stage, category):
            raise ValueError(f"事项分组冲突 {key}")
        item["records"].append(dict(index=i, raw=r, held=held, issues=issues))
    return items


def routing_report(work, reports=None):
    """Give every new batch a conservative first pass, without closing anything."""
    items = collect(work, reports=reports)
    table((reports or work / "reports") / "routing.tsv", ["事项号", "词头", "建议", "问题", "依据"],
          ([key, item["word"], item["stage"], item["category"], item["note"]]
           for key, item in items.items()))


def decision(item, event, work, dictionary, previous=None):
    """Only explicit, evidence-backed decisions close items. Research never publishes."""
    action = event["action"]
    if not event["reason"].strip():
        raise ValueError("须说明处理依据")
    stage = item["stage"]
    reviewable = stage == "先查证" or ACTIONS[stage] == "待修订"
    result = {"event": event, "item": digest(item)}
    if action == "skip" and stage == "本轮略过":
        result["status"] = "已关闭"
    elif action == "retain" and reviewable:
        prior = previous or {}
        check = prior.get("research", prior.get("event", {}))
        if (check.get("action") != "research" or check["outcome"] not in ("建议保留", "证据不足")
                or event["evidence"] != check["evidence"]):
            raise ValueError("保留原稿须关联查证结论")
        current = read(dictionary / filename(item["word"]))
        FINAL.validate(current)
        if current["headword"] != item["word"] or event["digest"] != digest(current):
            raise ValueError("保留的成品版本不符")
        result.update(status="已保留", research=check)
    elif action == "complete" and (stage == "另行补编" or reviewable):
        prior = previous or {}
        plan = prior.get("plan", prior.get("event", {}))
        if (plan.get("action") != "expand" or not isinstance(event.get("published"), dict)
                or set(event["published"]) != set(plan["targets"]) or not event["evidence"].strip()):
            raise ValueError("须逐项核对全部补编目标")
        for target, expected in event["published"].items():
            entry = read(dictionary / filename(target))
            FINAL.validate(entry)
            if entry["headword"] != target or digest(entry) != expected:
                raise ValueError(f"{target} 补编成品版本不符")
        result.update(status="已补编", plan=plan)
    elif ((action == "fix" and ACTIONS[stage] == "待修订")
          or (action == "adjudicate" and stage == "先查证")):
        if action == "adjudicate":
            prior = previous or {}
            evidence = prior.get("research", prior.get("event", {}))
            if (evidence.get("action") != "research" or evidence.get("outcome") == "证据不足"
                    or event["evidence"] != evidence["evidence"]):
                raise ValueError("须关联已完成的独立查证")
            result["research"] = evidence
        name = filename(item["word"])
        before = read(work / "final/dictionary" / name)
        current = read(dictionary / name)
        FINAL.validate(current)
        if (current["headword"] != item["word"] or before == current or
                event["digest"] != digest(current) or not event["evidence"].strip()):
            raise ValueError(f"{name} 未修订、证据缺失或已换版")
        result.update(status="已修订", before=digest(before))
        for target, expected in event.get("linked", {}).items():
            linked = read(dictionary / filename(target))
            FINAL.validate(linked)
            if (linked["headword"] != target or digest(linked) != expected
                    or not any(r.get("lookup", r["text"]) == target for r in current.get("relations", []))):
                raise ValueError(f"{target} 关联词条或版本不符")
    elif action == "expand" and (stage == "另行补编" or (reviewable and event.get("evidence", "").strip())):
        targets = event["targets"]
        if not isinstance(targets, list) or not targets or not all(
                isinstance(t, str) and " ".join(t.split()) == t and t for t in targets):
            raise ValueError("需提供独立目标")
        result["status"] = "已列入扩充"
    elif action == "research" and reviewable:
        outcome = event["outcome"]
        if outcome not in ("证据不足", "建议修订", "建议保留"):
            raise ValueError("查证结论无效")
        if not all(event.get(k, "").strip() for k in ("reviewer", "evidence", "scope")):
            raise ValueError("须提供独立查证人、来源及适用范围")
        result["status"] = "待查证" if outcome == "证据不足" else "待裁定"
    else:
        raise ValueError(f"{stage} 不接受 {action}")
    return result


def refresh(work, out, dictionary, analysis=None, events=()):
    items = collect(work, analysis)
    ledger = out / "ledger.json"
    state = read(ledger) if ledger.exists() else {"history": []}
    current = {}
    for record in state["history"]:
        key = record["event"]["id"]
        if key not in items or record["item"] != digest(items[key]):
            raise ValueError(f"{key} 原始记录已变化，请另建批次")
        current[key] = record
    seen = set()
    for event in events:
        key = event["id"]
        if key not in items or key in seen:
            raise ValueError(f"未知或重复事项 {key}")
        seen.add(key)
        record = decision(items[key], event, work, dictionary, current.get(key))
        if current.get(key) != record:
            state["history"].append(record)
            current[key] = record

    tasks = []
    data, research, expansion = [], [], defaultdict(list)
    statuses = {}
    for key, item in items.items():
        word, stage = item["word"], item["stage"]
        record = current.get(key, {})
        event = record.get("event", {})
        status = record.get("status", ACTIONS[stage])
        versions = []
        if status in ("已修订", "已保留"):
            versions = [(word, event["digest"]), *event.get("linked", {}).items()]
        elif status == "已补编":
            versions = event["published"].items()
        for target, expected in versions:
            path = dictionary / filename(target)
            if not path.is_file() or digest(read(path)) != expected:
                status = "词条已变化，待复核"
        statuses[key] = status
        sources = item["records"]
        data.append([key, word, stage, item["category"], status, ",".join(str(s["index"]) for s in sources),
                     item["note"], event.get("reason", ""), event.get("evidence", "")])
        if stage == "先查证" or "research" in record or event.get("action") == "research":
            evidence = list(dict.fromkeys(text for s in sources for text in
                            [s["raw"]["复核依据"], *(i["依据"] for i in s["issues"])] if text))
            check = record.get("research", event)
            research.append([key, word, item["category"], status, " / ".join(evidence),
                             *(check.get(k, "") for k in ("reviewer", "evidence", "scope", "outcome", "reason")),
                             event["reason"] if "research" in record else ""])
            if item["category"] == "潜在缺义" and status == "待查证":
                tasks.append(dict(id=key, word=word, questions=evidence,
                                  previous=event.get("reason", ""), action="research"))
        plan = record.get("plan", event)
        for target in plan["targets"] if plan.get("action") == "expand" else []:
            if key not in expansion[target]:
                expansion[target].append(key)
    counts = dict(Counter(row[4] for row in data))
    write(ledger, state)
    write(out / "research-tasks.json", tasks)
    table(out / "items.tsv", HEADER, data)
    table(out / "pending.tsv", HEADER, [r for r in data if r[4] not in ("已关闭", "已修订", "已保留", "已补编")])
    table(out / "research.tsv", ["事项号", "词头", "分类", "状态", "待核问题", "查证人", "独立证据",
                                 "适用范围", "结论", "理由", "裁定"], research)
    table(out / "expansion.tsv", ["目标", "事项号", "来源词头", "进度", "补编范围"],
          ([t, ",".join(keys), ",".join(sorted({items[k]["word"] for k in keys})),
            "已补编" if all(statuses[k] == "已补编" for k in keys) else
            "已有同名词条，核对义项" if (dictionary / filename(t)).exists() else "待补编",
            " / ".join(dict.fromkeys(current[k].get("plan", current[k]["event"])["reason"] for k in keys))]
           for t, keys in sorted(expansion.items())))
    write(out / "targets.txt", "".join(t + "\n" for t in sorted(expansion) if not (dictionary / filename(t)).exists()))
    summary = dict(records=sum(len(item["records"]) for item in items.values()),
                   items=len(items), status=counts, targets=len(expansion))
    write(out / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dictionary", type=Path, default=ROOT / "dictionary")
    parser.add_argument("--analysis", type=Path)
    parser.add_argument("--events", type=Path)
    args = parser.parse_args()
    print(refresh(args.work, args.out, args.dictionary, args.analysis, read(args.events) if args.events else []))
