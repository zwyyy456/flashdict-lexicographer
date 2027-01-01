"""Check finished groups ahead of the release barrier. Only finish can close a batch."""
import argparse
from collections import defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
import fcntl
from pathlib import Path
import time

import rolling
import cli_slots
from phase_limits import PhaseLimits
from followup import case_variants
from production import check_word, route_cases
from retry_rolling import sources, tasks_for
from review_queue import collect, digest
from word_v4 import filename, read, write


class Replay:
    """Never start paid work from the local validation pool."""
    backend = "codex-cli"

    def __init__(self, settings):
        self.settings = settings

    def complete(self, *args):
        raise ValueError("尚无可复用的独立验收结果")

    def search(self, *args):
        raise ValueError("尚无可复用的查证记录")


def occupied(path):
    with path.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def budget(slots, active):
    """Queue demand even when upstream occupies the entire shared pool."""
    upstream = slots["regular"] - slots.get("borrowed", 0)
    spare = slots["capacity"] - upstream - slots["waiting_regular"]
    return max(0, max(cli_slots.final_floor(slots["capacity"]), spare) - active)


def watch(work, groups, client, db, parallel=20, *, retry=True):
    base = work / "rolling"
    out = base / "acceptance"
    words = [w for members in groups.values() for w in members]
    if (not words or len(words) != len(set(words)) or
            (work.parent / "words.txt").read_text().splitlines() != words or
            read(base / "plan.json") != dict(words=digest(words), groups=digest(groups))):
        raise ValueError("无法核对验收词表和分组")
    if (work / "release/closure.json").exists():
        raise ValueError("整批验收已接管")
    write(out / "plan.json", dict(words=digest(words), parallel=parallel))
    reports, deferred, scheduled, finished = {}, {}, {}, {}
    local, difficult = deque(), deque()
    running, checking = {}, {}
    replay = Replay(client.settings)
    serial = 2000

    def queue(group, word, owner, cases, reason=None):
        if word in scheduled:
            raise ValueError(f"{word} 出现在两个验收组中")
        scheduled[word] = group
        item = (word, owner, cases, reason)
        if reason:
            path = out / "receipts" / filename(word)
            if path.exists():
                saved = read(path)
                if any(saved.get("input") == digest([group, word, variant, reason])
                       for variant in case_variants(cases)):
                    if saved.get("error"):
                        finished[word] = saved
                    else:
                        # Recheck a completed review locally on restart before
                        # spending any more of the shared review capacity.
                        local.append(item)
                    return
            difficult.append(item)
        else:
            local.append(item)

    def scan(upstream):
        new = {}
        for p in sorted((base / "results").glob("*.json")):
            i = int(p.stem)
            if i not in reports:
                new[i] = reports[i] = read(p)
        links = None
        for i, row in new.items():
            if "accepted" not in row:
                continue  # Broken groups remain for whole-batch reconciliation.
            failed = row["failed"]
            cases = defaultdict(dict)
            if i in groups:
                members = groups[i]
                items = collect(work, reports=base / "groups" / f"{i:03}")
                route_cases(items, cases, lambda *args: None)
                if set(cases) != set(row["accepted"]) | set(failed):
                    raise ValueError(f"第 {i} 组事项与回执不一致")
            else:
                if links is None:
                    links = sources(work, groups, reports)
                members = [*row["accepted"], *failed]
            for word in members:
                owner = work
                if i not in groups:
                    try:
                        owner, cases[word] = tasks_for(work, groups, i, word, links)
                    except (OSError, ValueError, KeyError) as exc:
                        rolling.log(f"补编 {word} 留待整批核对，{exc}")
                        continue
                if word in failed and retry:
                    deferred[word] = i, owner, cases[word], failed[word]
                else:
                    queue(i, word, owner, cases[word], failed.get(word))
        for word, (i, owner, cases, why) in list(deferred.items()):
            receipt = base / "retry/results" / filename(word)
            if receipt.exists():
                result = read(receipt)
                if (result["group"], result["word"], result["original"]) != (i, word, why):
                    continue
                why = result["failed"]
            elif upstream:
                continue
            queue(i, word, owner, cases, why)
            del deferred[word]

    def validate(item, error=None):
        word, owner, cases, reason = item
        version = proof = None
        if not error:
            _, version, proof, _, error = check_word(work, out / "staged", owner, word, cases, db, replay)
        group = scheduled[word]
        row = dict(group=group, word=word, input=digest([group, word, cases, reason]),
                   version=version, proof=proof, error=error)
        write(out / "receipts" / filename(word), row)
        return row

    def adjudicate(number, items):
        cases = {w: tasks for w, _, tasks, _ in items}
        owners = {w: owner for w, owner, _, _ in items}
        reasons = {w: reason for w, _, _, reason in items}
        rolling.log(f"第 {number} 组独立复查 {list(cases)}")
        result = rolling.process_group(work, number, cases, owners, client, db, feedback=reasons)
        return {item[0]: validate(item, result["failed"].get(item[0])) for item in items}

    def progress():
        slots = cli_slots.snapshot()
        active = [w for words_in_call in running.values() for w in words_in_call]
        errors = sorted(w for w, r in finished.items() if r["error"])
        passed = {w for w, r in finished.items() if not r["error"]}
        complete = sum(set(members) <= passed for members in groups.values())
        original = len(passed.intersection(words))
        extra = len(passed) - original
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        write(out / "progress.json", dict(slots=slots, groups=complete, passed=original, extra=extra,
                                         waitingRetry=len(deferred), active=active,
                                         queued=len(difficult), pending=errors, updated=stamp))
        write(work.parent / "acceptance.md", "\n".join([
            f"# {work.parent.name} · 分组验收", "",
            f"逐词验收通过 {original:,} / {len(words):,} 词，整组通过 {complete} / {len(groups)} 组，另有补编通过 {extra} 词。",
            f"Codex 占用 {slots['active']} / {slots['capacity']} 路，其中上游 {slots['regular']} 路"
            f"（含主编纂借用 {slots.get('borrowed', 0)} 路），验收 {slots['final']} 路。",
            f"等待重试回执 {len(deferred)} 词，独立复查已派发 {len(active)} 词（含等待名额），排队 {len(difficult)} 词。",
            f"留待整批复查 {len(errors)} 词。", "、".join(errors), "",
            "跨词条依赖、版本和未解决事项由整批验收核对。结案以 production/release/closure.json 为准。", stamp, ""]))

    with ThreadPoolExecutor(max_workers=4) as cpu, ThreadPoolExecutor(max_workers=parallel) as remote:
        last_scan = last_status = 0
        while True:
            now = time.monotonic()
            if now - last_scan >= 5 or not last_scan:
                upstream = occupied(work / ".rolling.lock") or occupied(work / ".retry.lock")
                scan(upstream)
                last_scan = now
            while local and len(checking) < 4:
                item = local.popleft()
                checking[cpu.submit(validate, item)] = item[0]
            if client.blocked or client.limits.blocked:
                raise RuntimeError(client.blocked or client.limits.blocked)
            if difficult and len(running) < parallel:
                free = budget(cli_slots.snapshot(), len(running))
                for _ in range(min(free, parallel - len(running), len(difficult))):
                    serial += 1
                    if not difficult:
                        break
                    items = [difficult.popleft()]
                    while difficult and len(items) < 4 and sum(len(x[2]) for x in items) + len(difficult[0][2]) <= 6:
                        items.append(difficult.popleft())
                    running[remote.submit(adjudicate, serial, items)] = [x[0] for x in items]
            if now - last_status >= 5:
                progress()
                last_status = now
            if not running and not checking:
                if not upstream and not difficult:
                    break
                time.sleep(2)
                continue
            ready, _ = wait([*checking, *running], timeout=2, return_when=FIRST_COMPLETED)
            for future in ready:
                remote_call = future in running
                handled = running.pop(future) if remote_call else [checking.pop(future)]
                try:
                    result = future.result()
                    finished.update(result if remote_call else {handled[0]: result})
                except Exception as exc:
                    for word in handled:
                        finished[word] = dict(error=str(exc)[:300] or type(exc).__name__)
                        rolling.log(f"{word} 留待整批复查，{str(exc)[:160]}")
    progress()
    rolling.log("分组验收已移交整批核对")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-dir", type=Path, required=True)
    parser.add_argument("--no-retry", action="store_true")
    args = parser.parse_args()
    folder = args.batch_dir.resolve()
    work = folder / "production"
    groups = {int(p.stem): p.read_text().splitlines() for p in sorted((folder / "groups").glob("*.txt"))}
    with (work / ".acceptance.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cli_slots.configure(work, 20, final=True)
        rolling.usage_report.configure(work)
        client = rolling.CodexClient(rolling.Settings(model="gpt-6.2-sol", reasoning_effort="high", timeout_seconds=600))
        client.limits = PhaseLimits(20, log=rolling.log)
        rolling.attach_researcher(client)
        watch(work, groups, client, rolling.ROOT / "work/structured_vocabulary", retry=not args.no_retry)
