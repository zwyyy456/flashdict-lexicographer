"""Use only frozen audit artifacts. Write all derived files to separate directories."""
from hashlib import sha256
import json

from decision_contract import issues_for, task, validate_plan
from export_editorial import filename
from mode_b import entries, product
from patches import apply
from pipeline import editorial, fingerprint, generate
from proofread import overlap
from render_v4 import render
from word_v4 import FINAL, publish, read, write


def hits(doc, matches):
    rows = list(entries(doc))
    for r in matches:
        s = rows[r["sense"]-1][-1]
        key = r["field"]
        if key.startswith("example "):
            text = s["examples"][int(key.split()[1])-1]["en"]
        else:
            text = s["explanation"]["en"] if key == "explanation" else s["definition"][key]
        yield (s["source"]["book"], s["source"]["node"], key, r["book"], r["node"], text)


def edit_word(work, word, db, index, resume, client, usage, *, replay=False):
    path = work / "editorial" / filename(word)
    stem, name = path.stem, path.name
    checks = work / "checks"
    job = work / "jobs" / stem / "edit"
    inputs = [path, checks / (stem + ".review.json"), checks / (stem + ".findings.json"),
              checks / (stem + ".audit.txt")]
    def snapshot():
        return {p.name: sha256(p.read_bytes()).hexdigest() for p in inputs}
    frozen = snapshot()
    doc = editorial(path, word)
    FINAL.validate(product(doc))
    report, audit = map(read, inputs[1:3])
    text = inputs[3].read_text(encoding="utf8")
    if fingerprint(text) != audit["prompt"] or json.dumps(report, ensure_ascii=False) not in text:
        raise ValueError("审核题面已变化")
    if audit["version"] == 2:
        # v2 saved prompt hashes but no editorial hash. Compare the embedded snapshot.
        lines = inputs[3].read_text(encoding="utf8").splitlines()
        embedded = json.loads(lines[lines.index(f"词头 {word}，成品义项如下") + 1])
        rows = list(entries(doc))
        if len(embedded) != len(rows) or any(
                r["book"] != s["source"]["book"] or r["node"] != s["source"]["node"]
                or any(r.get(k) != s.get(k) for k in ("definition", "examples", "explanation"))
                or r["notes"] != s.get("notes", [])
                for r, (*_, s) in zip(embedded, rows)):
            raise ValueError("v2 题面与底稿不符")
    elif audit.get("editorial") != frozen[name]:
        raise ValueError("底稿与审核版本不符")
    issues = issues_for(doc, report, audit)
    prompt = task(doc, report, issues)
    stamp = dict(inputs=frozen, prompt=fingerprint(prompt))
    checkpoint = job / "plan.json"
    saved = read(checkpoint) if checkpoint.exists() else None
    if saved and (not resume or saved["stamp"] != stamp):
        raise ValueError("已有裁定或输入已变更，使用相同输入续跑或另建目录")
    write(job / "prompt.txt", prompt)
    if replay and not saved:
        raise ValueError("没有本地方案")
    if client is None and not replay:
        return dict(status="prepared", issues=len(issues))

    def accept(plan):
        validate_plan(plan, word, issues)
        write(checkpoint, dict(stamp=stamp, plan=plan))
        return plan

    if saved:
        plan = saved["plan"]
    elif not issues:
        plan = accept(dict(headword=word, decisions={}, patches={}, risks=[]))
    else:
        plan = generate(client, usage, prompt, job, accept)
    refs = validate_plan(plan, word, issues)
    updated, records = apply(doc, plan["patches"], refs, issues)
    final = product(updated)
    FINAL.validate(final)
    after = overlap(updated, db)
    before = set(hits(doc, report["overlap"]))
    new = [r for r, h in zip(after, hits(updated, after)) if h not in before]
    if snapshot() != frozen:
        raise ValueError("审核输入已变化，未发布")
    dest = work / "revised"
    write(dest / "editorial" / name, updated)
    publish(dest, final)
    snippet = render(final)
    if (read(dest / "dictionary" / name) != final
            or (dest / "preview" / (stem + ".fragment.html")).read_text() != snippet
            or snippet not in (dest / "preview" / (stem + ".html")).read_text()):
        raise ValueError("发布内容不一致")
    blocked = [p for p, r in records.items() if r["status"] != "applied"]
    write(work / "patches" / name, dict(**stamp, patches=records))
    write(work / "decisions" / name, dict(**stamp, headword=word, decisions=plan["decisions"], risks=plan["risks"]))
    write(work / "reports" / name, dict(headword=word, newOverlap=new, blocked=blocked,
          deferred=[k for k, v in plan["decisions"].items() if v[0] == "defer"], risks=plan["risks"],
          overlapBefore=len(before), overlapAfter=len(after)))
    return dict(status="replayed" if replay else ("skipped" if saved else "edited"), issues=len(issues), blocked=len(blocked),
                applied=len(records)-len(blocked), newOverlap=len(new))
