"""Summarize one frozen FlashDict audit or editorial run, without model calls."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "flashdict-proofreader/scripts"), str(ROOT / "flashdict-editor/scripts")]
from editor import load_audit, load_revision
from mode_b import entries, product
from recheck import review_results, select_final
from review_queue import routing_report
from render_v4 import render
from word_v4 import EDITORIAL, FINAL, read, write


def table(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, delimiter="\t")
        writer.writerow(header.split())
        writer.writerows(rows)


def costs(work, per_word):
    result = {}
    for path in sorted(work.glob("runs/*/results.jsonl")):
        for line in path.read_text(encoding="utf8").splitlines():
            r = json.loads(line)
            if r.get("requests"):
                totals = result.setdefault(r["action"], Counter())
                totals.update({k: r[k] for k in ("requests", "repairs", "input_tokens", "output_tokens", "missing_usage")})
                totals["tokens"] += r["input_tokens"] + r["output_tokens"]
                per_word.setdefault(r["word"], Counter())[r["action"]] += r["input_tokens"] + r["output_tokens"]
    return result


def verify_publication(folder, name, doc):
    EDITORIAL.validate(doc)
    final = product(doc)
    FINAL.validate(final)
    if read(folder / "dictionary" / (name + ".json")) != final:
        raise ValueError(f"{name} 成品与底稿不一致")
    preview = folder / "preview"
    html = (preview / (name + ".html")).read_text(encoding="utf8")
    snippet = (preview / (name + ".fragment.html")).read_text(encoding="utf8")
    if snippet != render(final) or snippet not in html or not html.endswith("</main></html>"):
        raise ValueError(f"{name} HTML 不一致")


def summarize(work, *, names=None, output=None):
    if names is not None and output is None:
        raise ValueError("分组汇总需要独立报告目录")
    counters = {k: Counter() for k in ("counts", "levels", "priority", "fields", "tasks", "verdict",
                "editorPriority", "acceptedPriority", "appliedPriority", "operations", "blocked", "blockCategories", "teacher", "recheck")}
    counts = counters["counts"]
    per_word = {}
    review, queue, usage = [], [], costs(work, per_word) if names is None else {}
    words = []
    edited = (work / "decisions").is_dir()
    paths = ((work / "editorial").glob("*.json") if names is None else
             (work / "editorial" / name for name in names))
    for path in sorted(paths):
        name = path.stem
        doc, r, a, issues, frozen = load_audit(path)
        word = doc["headword"]
        if (work / "dictionary").is_dir():
            verify_publication(work, name, doc)
        senses = [s for *_, s in entries(doc)]
        counts.update(words=1, senses=len(senses), examples=sum(len(s["examples"]) for s in senses),
                      teaching=sum("explanation" in s for s in senses))
        counts.update(issues=len(issues), wordsWithIssues=int(bool(issues)), findings=len(a["findings"]),
                      overlap=len(r["overlap"]), held=len(r["held"]))
        counts["longmanReviewed"] += sum(k.startswith("L") for k in a["decisions"])
        counters["tasks"].update(v[0] for v in a["decisions"].values())
        for key, row in a["decisions"].items():
            if row[0] == "supplement":
                for target in row[1]:
                    queue.append([word, "supplement", key, target, row[2]])
                    counts["supplementTargets"] += 1
        adopted = None
        if edited:
            new, patches, d = load_revision(work, doc, r, issues, frozen)
            report = read(work / "reports" / path.name)
            verify_publication(work / "revised", name, new)
            counts.update(changedWords=int(new != doc), patches=len(patches), overlapAfter=report["overlapAfter"],
                          risks=len(d["risks"]), newOverlap=len(report["newOverlap"]),
                          sensesAfter=len(list(entries(new))))
            changes, answers = review_results(work, doc, new, patches, d["decisions"])
            for pid in changes:
                verdict, why = answers.get(pid, ("pending", "尚未独立复核"))
                counters["recheck"][verdict] += 1
                if verdict != "better":
                    queue.append([word, "recheck", pid, verdict, why])
            dest = work / "final"
            final_report = dest / "reports" / path.name
            if final_report.exists() or (dest / "editorial" / path.name).exists():
                result, selection = select_final(doc, issues, patches, changes, answers)
                published = read(final_report)
                if (result != read(dest / "editorial" / path.name)
                        or any(published[k] != v for k, v in selection.items())):
                    raise ValueError(f"{word} 定稿与复核不符，请重新 finalize")
                verify_publication(dest, name, result)
                adopted = set(selection["adopted"])
                # A better patch may still have rolled back with a related change.
                for pid in selection["held"]:
                    if pid not in changes or answers.get(pid, [None])[0] == "better":
                        queue.append([word, "recheck", pid, "linked", "关联补丁整组回退，核对原问题"])
                counts.update(finalizedWords=1, finalPatches=len(adopted), finalHeld=len(selection["held"]),
                              finalNewOverlap=len(published["newOverlap"]),
                              finalizedCandidates=len(adopted) + len(selection["held"]))
                for hit in published["newOverlap"]:
                    queue.append([word, "finalOverlap", hit["sense"], hit["field"], hit["match"] + " " + str(hit["node"])])
            revised = {(s["source"]["book"], s["source"]["node"]): s for *_, s in entries(new)}
            for s in senses:
                updated = revised[s["source"]["book"], s["source"]["node"]]
                if s["source"] != updated["source"]:
                    raise ValueError(f"{word} 来源变化")
                if "explanation" in s:
                    old, now = s["explanation"], updated.get("explanation")
                    category = ("removed" if not now else "rewritten" if old["en"] != now["en"]
                                else "unchanged" if old == now else "priorityOnly")
                    counters["teacher"][category] += 1
                    if now and old.get("priority") != now.get("priority"):
                        counts["downgraded" if now["priority"] == "medium" else "upgraded"] += 1
            for pid, patch in patches.items():
                applied = patch["status"] == "applied"
                counters["operations" if applied else "blocked"][patch["operation"]] += 1
                counts["applied" if applied else "blocked"] += 1
                if not applied:
                    counters["blockCategories"][patch["category"]] += 1
                    queue.append([word, patch["category"], pid, ",".join(patch["issues"]), patch["reason"]])
            queue.extend([word, "risk", "", "", risk] for risk in d["risks"])
            if adopted is None:
                queue.extend([word, "overlap", hit["sense"], hit["field"], hit["match"] + " " + str(hit["node"])]
                             for hit in report["newOverlap"])
        cost = per_word.get(word, Counter())
        n_patches = sum(v["status"] == "applied" for v in patches.values()) if edited else 0
        words.append([word, len(senses), len(issues), n_patches, cost["build"], cost["explain"],
                      cost["quiz"], cost["audit"], cost["edit"], cost["recheck"], round(cost["edit"]/n_patches, 1) if n_patches else ""])
        for key, issue in issues.items():
            if key.startswith("F"):
                row = a["findings"][int(key[1:])-1]
                level, priority = row["level"], row.get("qualityPriority", "")
            else:
                val = a["decisions"][key]
                level, priority = val[1], val[2] if len(val) >= 5 else ""
            counters["levels"][level] += 1
            counters["fields"][issue["field"] if key.startswith("F") else key[0]] += 1
            if priority:
                counters["priority"][priority] += 1
            line = [word, key, issue["n"], issue["field"], level, priority, issue["reason"], issue["suggestion"]]
            if edited:
                verdict, impact, reason, ids = d["decisions"][key]
                counters["verdict"][verdict] += 1
                counters["editorPriority"][impact] += 1
                done = bool(ids) and all(patches[i]["status"] == "applied" for i in ids)
                if ids:
                    counts["acceptedIssues"] += 1
                    counters["acceptedPriority"][impact] += 1
                if done:
                    counts["appliedIssues"] += 1
                    counters["appliedPriority"][impact] += 1
                if verdict == "defer" or (verdict == "reject" and level == "verify"
                        and priority == "P0" and issue["field"] in ("sense", "phrase", "structure")):
                    queue.append([word, "defer", key, impact, reason])
                final_status = ""
                if ids and adopted is not None:
                    final_status = "采用" if set(ids) <= adopted else "保留原稿"
                    counts["finalIssues"] += int(set(ids) <= adopted)
                line += [verdict, impact, reason, ",".join(ids), "已应用" if done else "待处理" if ids else "", final_status]
            review.append(line)
    if not counts["words"]:
        raise ValueError("未找到底稿")
    report_dir = output or work / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    header = "词头 编号 原义序 字段 等级 审核优先级 依据 建议"
    table(report_dir / "issues.tsv", header + (" 裁定 裁定优先级 理由 补丁 落地 定稿" if edited else ""), review)
    table(report_dir / "words.tsv", "词头 义项 意见 已应用补丁 编纂用量 讲解用量 反选用量 审核用量 裁定用量 复核用量 单补丁裁定用量", words)
    table(report_dir / "queue.tsv", "词头 类型 编号或义序 关联 复核依据", queue)
    routing_report(work, report_dir)
    for action, total in usage.items():
        total["perWord"] = round(total["tokens"] / counts["words"], 1)
        if action == "edit" and counts["applied"]:
            total["perAppliedPatch"] = round(total["tokens"] / counts["applied"], 1)
    completed = sum(counters["recheck"][k] for k in ("better", "same", "worse", "verify"))
    rates = {}
    for name, num, den in (("acceptedIssues", counts["acceptedIssues"], counts["issues"] if edited else 0),
                           ("appliedIssues", counts["appliedIssues"], counts["acceptedIssues"]),
                           ("appliedPatches", counts["applied"], counts["patches"]),
                           ("betterPatches", counters["recheck"]["better"], completed),
                           ("adoptedPatches", counts["finalPatches"], counts["finalizedCandidates"])):
        rates[name] = dict(numerator=num, denominator=den, rate=num/den if den else None)
    result = {**counters, "rates": rates, "usage": usage}
    write(report_dir / "metrics.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    print(json.dumps(summarize(parser.parse_args().work), ensure_ascii=False, indent=2))
