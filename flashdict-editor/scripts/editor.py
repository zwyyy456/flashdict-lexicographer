"""Use only frozen audit artifacts. Write all derived files to separate directories."""
from hashlib import sha256
import json

from decision_contract import issues_for, overlap_field, task, validate_plan
from export_editorial import filename
from mode_b import entries, product
from patches import apply
from pipeline import fingerprint, generate
from proofread import overlap
from render_v4 import render
from word_v4 import EDITORIAL, FINAL, parse_json, publish, read, write


def hits(doc, matches):
    rows = list(entries(doc))
    for r in matches:
        s = rows[r["sense"]-1][-1]
        key = overlap_field(r["field"])
        if key.startswith("examples["):
            text = s["examples"][int(key.split("[")[1].split("]")[0])]["en"]
        else:
            text = s["explanation"]["en"] if key == "explanation" else s["definition"][key]
        yield (s["source"]["book"], s["source"]["node"], key, r["book"], r["node"], text)


def audit_snapshot(path):
    checks = path.parent.parent / "checks"
    files = [path, checks / (path.stem + ".review.json"), checks / (path.stem + ".findings.json"),
             checks / (path.stem + ".audit.txt")]
    contents = [p.read_bytes() for p in files]
    return {p.name: sha256(data).hexdigest() for p, data in zip(files, contents)}, contents


def load_audit(path):
    """Editing and reporting must use the same reviewed version of the word."""
    frozen, (draft, evidence, findings, prompt) = audit_snapshot(path)
    doc = parse_json(draft)
    EDITORIAL.validate(doc)
    word = doc["headword"]
    if filename(word) != path.name:
        raise ValueError(f"{word} 词头和文件不符")
    FINAL.validate(product(doc))
    report, audit = parse_json(evidence), parse_json(findings)
    text = prompt.decode("utf8")
    if fingerprint(text) != audit["prompt"] or json.dumps(report, ensure_ascii=False) not in text:
        raise ValueError(f"{word} 审核题面已变化")
    if audit["version"] == 2:
        # v2 saved prompt hashes but no editorial hash. Compare the embedded snapshot.
        lines = text.splitlines()
        embedded = parse_json(lines[lines.index(f"词头 {word}，成品义项如下") + 1])
        rows = list(entries(doc))
        if len(embedded) != len(rows) or any(
                r["book"] != s["source"]["book"] or r["node"] != s["source"]["node"]
                or any(r.get(k) != s.get(k) for k in ("definition", "examples", "explanation"))
                or r["notes"] != s.get("notes", [])
                for r, (*_, s) in zip(embedded, rows)):
            raise ValueError(f"{word} v2 题面与底稿不符")
    elif audit.get("editorial") != frozen[path.name]:
        raise ValueError(f"{word} 底稿与审核版本不符")
    issues = issues_for(doc, report, audit)
    return doc, report, audit, issues, frozen


def edit_task(doc, report, issues, frozen):
    prompt = task(doc, report, issues)
    return prompt, dict(inputs=frozen, prompt=fingerprint(prompt))


def load_revision(work, doc, r, issues, frozen):
    """Replay only a plan bound to the current audit and published candidate."""
    word = doc["headword"]
    path = work / "editorial" / filename(word)
    name = path.stem
    d = read(work / "decisions" / path.name)
    saved_patches = read(work / "patches" / path.name)
    saved = read(work / "jobs" / name / "edit/plan.json")
    _, stamp = edit_task(doc, r, issues, frozen)
    if saved["stamp"] != stamp or any(
            row.get(k) != v for row in (d, saved_patches) for k, v in stamp.items()):
        raise ValueError(f"{word} 裁定或补丁与当前审核输入不符")
    plan = saved["plan"]
    patches = saved_patches["patches"]
    refs = validate_plan(plan, word, issues)
    new, records = apply(doc, plan["patches"], refs, issues)
    if (new != read(work / "revised/editorial" / path.name) or records != patches
            or d["decisions"] != plan["decisions"] or d["risks"] != plan["risks"]):
        raise ValueError(f"{word} 重放不一致")
    if read(work / "revised/dictionary" / path.name) != product(new):
        raise ValueError(f"{word} 候选成品与重放不一致")
    return new, patches, d


def overlap_changes(doc, updated, report, db):
    after = overlap(updated, db)
    before = set(hits(doc, report["overlap"]))
    new = [r for r, h in zip(after, hits(updated, after)) if h not in before]
    return dict(newOverlap=new, overlapBefore=len(before), overlapAfter=len(after))


def publish_copy(dest, path, updated, frozen):
    name, stem = path.name, path.stem
    final = product(updated)
    EDITORIAL.validate(updated)
    FINAL.validate(final)
    if audit_snapshot(path)[0] != frozen:
        raise ValueError("审核输入已变化，未发布")
    write(dest / "editorial" / name, updated)
    publish(dest, final)
    snippet = render(final)
    if (read(dest / "dictionary" / name) != final
            or (dest / "preview" / (stem + ".fragment.html")).read_text() != snippet
            or snippet not in (dest / "preview" / (stem + ".html")).read_text()):
        raise ValueError("发布内容不一致")


def edit_word(work, word, db, index, resume, client, usage, *, replay=False):
    path = work / "editorial" / filename(word)
    stem, name = path.stem, path.name
    job = work / "jobs" / stem / "edit"
    doc, report, _, issues, frozen = load_audit(path)
    prompt, stamp = edit_task(doc, report, issues, frozen)
    checkpoint = job / "plan.json"
    saved = read(checkpoint) if checkpoint.exists() else None
    if saved and (not resume or saved["stamp"] != stamp):
        raise ValueError("已有裁定或输入已变更，使用相同输入续跑或另建目录")
    write(job / "prompt.txt", prompt)
    if replay and not saved:
        raise ValueError("没有本地方案")
    if client is None and not replay:
        return dict(status="prepared", issues=len(issues))

    def preflight(plan, can_retry):
        refs = validate_plan(plan, word, issues)
        updated, records = apply(doc, plan["patches"], refs, issues)
        errors = dict.fromkeys(p["reason"] for p in records.values() if p.get("category") in ("invalid", "scope"))
        if errors and can_retry:
            raise ValueError("限原目标修正格式或缩小范围，必要时 partial 或 manual。" + "。".join(errors))
        return plan, updated, records

    def accept(prepared):
        write(checkpoint, dict(stamp=stamp, plan=prepared[0]))
        return prepared

    if saved:
        plan, updated, records = preflight(saved["plan"], False)
    elif not issues:
        empty = dict(headword=word, decisions={}, patches={}, risks=[])
        plan, updated, records = accept(preflight(empty, False))
    else:
        plan, updated, records = generate(client, usage, prompt, job, accept, preflight=preflight)
    changes = overlap_changes(doc, updated, report, db)
    publish_copy(work / "revised", path, updated, frozen)
    blocked = [p for p, r in records.items() if r["status"] != "applied"]
    write(work / "patches" / name, dict(**stamp, patches=records))
    write(work / "decisions" / name, dict(**stamp, headword=word, decisions=plan["decisions"], risks=plan["risks"]))
    write(work / "reports" / name, dict(headword=word, blocked=blocked,
          deferred=[k for k, v in plan["decisions"].items() if v[0] == "defer"], risks=plan["risks"],
          **changes))
    return dict(status="replayed" if replay else ("skipped" if saved else "edited"), issues=len(issues), blocked=len(blocked),
                applied=len(records)-len(blocked), newOverlap=len(changes["newOverlap"]))
