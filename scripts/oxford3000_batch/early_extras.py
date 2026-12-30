"""Compile supplementary headwords in reusable single-word batches."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import batch
from oxford3000_batch import group_cli
from production import frozen
from review_queue import digest
from word_v4 import write


STAGES = {
    "build": ("gpt-6.1-terra", "medium"),
    "explain": ("gpt-6.1-terra", "medium"),
    "quiz": ("gpt-6.2-sol", "low"),
    "audit": ("gpt-6.2-sol", "high"),
    "edit": ("gpt-6.2-sol", "high"),
    "recheck": ("gpt-6.3-astra", "high"),
}


def compile_pending(work, words, db, index, log, *, limits, parallel):
    """Share the existing stage windows and CLI pool across disjoint finish groups."""
    words = list(dict.fromkeys(words))
    if not words:
        return set()
    if type(parallel) is not int or parallel < 1 or limits is None:
        raise ValueError("补编需要正整数并发上限和共享限流器")
    if any(not w or w != " ".join(w.split()) for w in words):
        raise ValueError("补编词头不规范")
    workers = min(parallel, limits.parallel, len(words))
    # Striding balances the last few groups and bounds each CLI session to four words.
    count = max(workers, (len(words) + 3) // 4)

    def compile_group(i):
        if limits.blocked:
            raise RuntimeError(limits.blocked)
        return compile_extras(work, words[i::count], db, index, i + 1, log, limits=limits)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        completed = set().union(*pool.map(compile_group, range(count)))
    if limits.blocked:
        raise RuntimeError(limits.blocked)
    return completed


def compile_extras(work, words, db, index, group, log, *, limits=None):
    """Delegate each stage as a group, advancing only words that passed it."""
    words = list(dict.fromkeys(words))
    if len(words) > 30 or any(not w or w != " ".join(w.split()) for w in words):
        raise ValueError("补编每组最多 30 个规范词头")
    folders = {w: work / "release/batches" / digest([w])[:16] for w in words}
    scopes = {w: folder / "scope.txt" for w, folder in folders.items()}
    completed = set()
    for word, folder in folders.items():
        scope = scopes[word]
        if scope.exists() and scope.read_text(encoding="utf8").splitlines() != [word]:
            raise ValueError(f"{scope} 与补编词头不符")
        if not scope.exists():
            write(scope, word + "\n")
        if (folder / "final/reports" / batch.filename(word)).is_file():
            frozen(folder, [word])
            completed.add(word)

    def for_job(job):
        return SimpleNamespace(work=folders[job.word], resume=True, replay=False, dry_run=False,
                               scopes={scopes[job.word]: {job.word}})

    args = SimpleNamespace(delegate=True, for_job=for_job)
    active = [w for w in words if w not in completed]
    for stage, model in [*STAGES.items(), ("finalize", (None, None))]:
        passed = set()
        queue = deque([(1, active)])
        while queue:
            attempt, pending = queue.popleft()
            invalid = set()
            jobs = [batch.Job(stage, w, db, index, scopes[w] if stage == "audit" else None)
                    for w in pending]
            if not jobs:
                break
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            run = f"{stamp}-{group:03}-{stage}"

            def on_row(row, usage):
                word = row["word"]
                row.update(usage.report({}), group=group, model=model[0], reasoning_effort=model[1])
                folder = folders[word]
                write(folder / "runs" / run / "results.jsonl", json.dumps(row, ensure_ascii=False) + "\n")
                failure = folder / "failed" / stage / batch.filename(word)
                if row["status"] in ("failed", "prepared"):
                    write(failure, row)
                    if row.get("error_type") in ("ValueError", "ValidationError"):
                        invalid.add(word)
                    log(f"补编 {word} {stage} 未完成，{row.get('error', row['status'])}")
                else:
                    failure.unlink(missing_ok=True)
                    passed.add(word)

            if stage == "finalize":
                for job in jobs:
                    on_row(*batch.run_job(job, for_job(job), None))
                break
            def dispatch():
                return group_cli.run_group(
                    group, stage, model, jobs, args, on_row,
                    lambda ws: log(f"补编第 {group:03} 组 {stage} 第 {attempt} 次处理 {len(ws)} 词"),
                )

            info, usage, reason = (limits.call(stage, dispatch, retries=0,
                                              info=lambda result: dict(result[0] or {}, reason=result[2]))
                                   if limits else dispatch())
            if info:
                write(work / "rolling/extras" / f"{run}.json",
                      dict(call=info, reason=reason, usage=usage.report({})))
            if reason:
                log(f"补编第 {group:03} 组 {stage} {reason}")
                from phase_limits import throttled
                if reason not in (group_cli.NO_REPLY, group_cli.PARTIAL_REPLY) and not (limits and throttled(info)):
                    return completed
            if attempt < 3:
                remaining = [w for w in pending if w not in passed]
                # Use the existing final attempt for isolated validation repairs.
                if attempt == 2 and invalid:
                    queue.extend((3, [w]) for w in remaining if w in invalid)
                    remaining = [w for w in remaining if w not in invalid]
                if remaining:
                    queue.append((attempt + 1, remaining))
        active = [w for w in active if w in passed]
        if not active:
            break
    for word in active:
        frozen(folders[word], [word])
        completed.add(word)
    return completed
