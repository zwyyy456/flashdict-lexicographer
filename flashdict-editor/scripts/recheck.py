"""Independently compare original and candidate without showing earlier verdicts."""
import json

from editor import load_audit, load_revision, overlap_changes, publish_copy
from patches import apply, components
from export_editorial import filename
from mode_b import entries, materials, product
from pipeline import fingerprint, generate
from quality import QUALITY
from word_v4 import read, write


RULES = """独立复核两版 FlashDict 词条。仅按两书证据和学习效果比较，不预设候选更好，不改稿。
原稿与候选各自从 1 编义序。before、after 指各版义序，新增义的 before 为 null。例句下标从 0 开始。
逐项对照改前改后的必要条件与可能情形。逐个核实短语变体，单一形式的句型、语气或义界不能直接推及整组。判断是否改善原义和中英对应，有无新增误导、例译偏差、邻义混淆、限制丢失、重复增补或照搬。删除讲解时检查是否丢失必要辨析。
只返回 JSON 对象，每个待核编号恰好一次，值为 [结论,简短中文证据与影响]。better 解决实质问题且没有引入新问题。same 未见实质改善，包括两版均达标、仅润色或可选增补。worse 引入实质问题。仅有影响验收的疑点且证据不足才用 verify。"""


def recheck_task(doc, new, patches, decisions):
    targets = {}
    positions = {(s["source"]["book"], s["source"]["node"]): i
                 for i, (*_, s) in enumerate(entries(new), 1)}
    for pid, patch in patches.items():
        op = patch["operation"]
        if patch["status"] != "applied" or op == "set_priority":
            continue
        if op == "update_usage" and not any(decisions[k][1] in ("P0", "P1") for k in patch["issues"]):
            continue
        if op == "replace_explanation" and patch["before"]["en"] == patch["value"]["en"]:
            continue
        added = op in ("add_sense", "add_expression")
        origin = patch["before"]["origin"] if added else patch["source"]
        target = dict(before=None if added else patch["sense"], after=positions[origin["book"], origin["node"]],
                      operation=op)
        if op == "replace_example":
            target["index"] = patch["value"]["index"]
        targets[pid] = target
    if not targets:
        return "", targets

    def numbered(entry):
        result = product(entry)
        for i, (*_, sense) in enumerate(entries(result), 1):
            sense["n"] = i
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))

    return "\n".join([QUALITY, RULES, "原稿", numbered(doc), "候选", numbered(new),
                      materials(doc), "待核", json.dumps(targets)]), targets


def validate_results(answers, targets):
    if not isinstance(answers, dict) or answers.keys() != targets.keys():
        raise ValueError(f"须逐项复核 {list(targets)}")
    for pid, row in answers.items():
        if (not isinstance(row, list) or len(row) != 2 or row[0] not in ("better", "same", "worse", "verify")
                or not isinstance(row[1], str) or not row[1].strip()):
            raise ValueError(f"{pid} 复核结论或依据不符")
    return answers


def checked_results(saved, prompt, targets):
    if saved["prompt"] != fingerprint(prompt):
        raise ValueError("复核结果与当前修订不符，请重新执行 recheck")
    return validate_results(saved["results"], targets)


def recheck_word(work, word, db, index, resume, client, usage):
    path = work / "editorial" / filename(word)
    job = work / "jobs" / path.stem / "recheck"
    result = work / "checks" / (path.stem + ".recheck.json")

    def prepare():
        doc, report, _, issues, frozen = load_audit(path)
        new, patches, d = load_revision(work, doc, report, issues, frozen)
        return recheck_task(doc, new, patches, d["decisions"])

    prompt, targets = prepare()
    if not targets:
        return dict(status="skipped", changes=0)
    digest = fingerprint(prompt)
    if resume and result.exists():
        saved = read(result)
        if saved["prompt"] == digest and (client is None or (
                saved["model"], saved["effort"]) == (client.settings.model, client.settings.reasoning_effort)):
            checked_results(saved, prompt, targets)
            return dict(status="skipped", changes=len(targets))
    write(job / "prompt.txt", prompt)
    if client is None:
        return dict(status="prepared", changes=len(targets), prompt_chars=len(prompt))

    def accept(answers):
        validate_results(answers, targets)
        if prepare()[0] != prompt:
            raise RuntimeError("复核期间原稿或候选已变化，请重新复核")
        write(result, dict(headword=word, prompt=digest, model=client.settings.model,
                           effort=client.settings.reasoning_effort, results=answers))
        return dict(status="rechecked", changes=len(targets), concerns=sum(v[0] != "better" for v in answers.values()))

    return generate(client, usage, prompt, job, accept)


def review_results(work, doc, new, patches, decisions):
    prompt, targets = recheck_task(doc, new, patches, decisions)
    path = work / "checks" / (filename(doc["headword"])[:-5] + ".recheck.json")
    if not targets or not path.exists():
        return targets, {}
    saved = read(path)
    if saved["headword"] != doc["headword"]:
        raise ValueError("复核词头不符")
    return targets, checked_results(saved, prompt, targets)


def select_final(doc, issues, patches, targets, answers):
    """Replay complete approved components against original ordinals, never reverse individual edits."""
    refs = {pid: p["issues"] for pid, p in patches.items() if p["status"] == "applied"}
    held = {}
    for group, _ in components(refs):
        concerns = {pid: answers.get(pid, ["pending", "尚未独立复核"]) for pid in group
                    if pid in targets and answers.get(pid, ["pending"])[0] != "better"}
        if concerns:
            for pid in group:
                held[pid] = concerns
    selected = {pid: keys for pid, keys in refs.items() if pid not in held}
    operations = {pid: [p["operation"], p["sense"], p["value"]]
                  for pid, p in patches.items() if pid in selected}
    result, replay = apply(doc, operations, selected, issues)
    for pid, record in replay.items():
        if record != patches[pid]:
            raise ValueError(f"{pid} 独立重放与候选不一致，须重新裁定")
    return result, dict(adopted=list(selected), held=held,
                        blocked=[pid for pid in patches if pid not in refs])


def finalize_word(work, word, db, *, dry_run=False):
    path = work / "editorial" / filename(word)
    doc, report, _, issues, frozen = load_audit(path)
    new, patches, d = load_revision(work, doc, report, issues, frozen)
    targets, answers = review_results(work, doc, new, patches, d["decisions"])
    result, selection = select_final(doc, issues, patches, targets, answers)
    changes = overlap_changes(doc, result, report, db)
    if not dry_run:
        dest = work / "final"
        publish_copy(dest, path, result, frozen)
        write(dest / "reports" / path.name, dict(headword=word, **selection, **changes))
    return dict(status="prepared" if dry_run else "finalized", **{k: len(v) for k, v in selection.items()},
                newOverlap=len(changes["newOverlap"]))
