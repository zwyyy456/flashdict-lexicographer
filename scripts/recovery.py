"""Reopen only failed words, keeping independent evidence, editing and verification."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from time import time_ns

from followup import FIELDS
from word_v4 import write

GUIDE = """核实原建议，不照抄失败方案。独立词头用 target，列出各词头及各自应补的义，系统另编并逐词验证实际正文。
coverage 只处理本词，必须有实际义项。对有据部分作最小实改，保留其他信息；不得因缺证据强行通过。
层字段见下。relations 用 [{"type":"variant","text":"…"}]，说明用 notes:[{"type":"usage","zh":"…"}]。
inflections 各槽为 [{"text":"…"}]，pronunciations 的 uk/us 各为 [{"ipa":"…","condition":"适用义项"}]。
add 只用 sense 字段和可选 title；新词性首义 add 0 加 pos，后续同来源义用新词元序号，不重复 pos。"""
GUIDE += "\n" + "；".join(f"{layer} {','.join(sorted(fields))}" for layer, fields in FIELDS.items())


def groups(words, cases, limit=3):
    group = []
    size = 0
    for word in sorted(words):
        if group and (len(group) == limit or size + len(cases[word]) > 6):
            yield group
            group, size = [], 0
        group.append(word)
        size += len(cases[word])
    if group:
        yield group


def repair_group(root, number, words, cases, owners, errors, client, db, *, refresh=True):
    import rolling
    jobs = {w: rolling.prepare_word(root, owners[w], w, cases[w]) for w in words}
    hints = {w: str(errors[w])[:700] for w in words}
    rolling.log(f"专项第 {number} 组核实 {words}")
    try:
        rolling.research(root, number, jobs, client, feedback=hints if refresh else None, refresh=refresh)
    except (RuntimeError, ValueError) as exc:
        rolling.log(f"第 {number} 组补查未完成，仍须逐项校验证据：{str(exc)[:150]}")
    if client.blocked or client.limits.blocked:
        raise RuntimeError(client.blocked or client.limits.blocked)
    results, failed = rolling.revise(root, number, jobs, client.settings, db, limits=client.limits,
                                     feedback={w: hints[w] + "\n" + GUIDE for w in words})
    row = dict(words=words, accepted=sorted(results), failed=failed)
    write(root / "rolling/recovery/results" / f"{number}.json", row)
    rolling.log(f"专项第 {number} 组独立验收通过 {sorted(results)}，未通过 {sorted(failed)}")
    return row


def recover(root, pending, cases, owners, failures, client, db, parallel, replay, progress):
    """Re-check successful repairs with the original cases and publication validators."""
    import rolling
    from acceptance import Replay
    candidates = {w for w in pending if w in failures and cases.get(w)}
    for attempt, limit in enumerate((3, 1), 1):
        if not candidates or client.blocked or client.limits.blocked:
            return
        # A failed integrity check must not be replaced by a newly generated decision.
        eligible = [w for w in candidates if not any(s in failures[w] for s in
                    ("校验失败：来源", "验收记录不符", "来源校验失败", "版本变化", "题面已变化", "请先归档"))]
        if not eligible:
            return
        jobs = list(groups(eligible, cases, limit))
        number = time_ns()
        progress(attempt, len(eligible))
        with ThreadPoolExecutor(max_workers=min(parallel, len(jobs))) as pool:
            tasks = {pool.submit(repair_group, root, number + i, group, cases, owners,
                                 {w: failures[w] for w in group}, client, db): group
                     for i, group in enumerate(jobs)}
            for task in as_completed(tasks):
                group = tasks[task]
                try:
                    result = task.result()
                except Exception as exc:
                    rolling.log(f"专项组 {group} 未完成，保留原问题 {str(exc)[:200]}")
                    continue
                failures.update(result["failed"])
                for word in result["accepted"]:
                    replay(word, Replay(client.settings))
                progress(attempt, len(candidates.intersection(failures)))
        candidates.intersection_update(failures)
