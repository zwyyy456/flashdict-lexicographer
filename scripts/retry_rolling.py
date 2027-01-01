"""Retry finished rolling groups once, while the first pass continues."""
import argparse
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
import fcntl
from pathlib import Path
import time

import rolling
from production import route_cases
from review_queue import collect, digest
from word_v4 import filename, read, write


def sources(work, groups, reports):
    """Rebuild actual dependencies from completed routing tables, including extra words."""
    links = defaultdict(list)
    for i in groups:
        folder = work / "rolling/groups" / f"{i:03}"
        if (folder / "routing.tsv").exists():
            items = collect(work, reports=folder)
            route_cases(items, defaultdict(dict), lambda *row: links[row[2]].append(row))
    for report in reports.values():
        for row in report.get("targets", []):
            links[row[2]].append(row)
    return links


def tasks_for(work, groups, group, word, links):
    cases = defaultdict(dict)
    if group in groups:
        if word not in groups[group]:
            raise ValueError("词头与原组不符")
        items = collect(work, reports=work / "rolling/groups" / f"{group:03}")
        route_cases(items, cases, lambda *args: None)
        owner = work
    else:
        if any(word in words for words in groups.values()) or not links.get(word):
            raise ValueError("补编词头缺少对应关系")
        owner = work / "release/batches" / digest([word])[:16]
        if owner.exists():
            if not (owner / "final/reports" / filename(word)).exists():
                raise ValueError("补编词头未定稿")
            route_cases(collect(owner), cases, lambda *args: None)
        else:
            owner = None
        for source, key, target, why, proof in links[word]:
            cases[word]["C" + digest([source, key])[:16]] = dict(
                coverage=True, origin=source, question=why, evidence=proof)
    if not cases.get(word):
        raise ValueError("没有可核对的意见")
    return owner, cases[word]


def priority(reason):
    if "回稿校验失败" in reason:
        return "改稿"
    if "尚缺独立网页" in reason:
        return "补查来源"
    return "针对性复查"


def running(work):
    with (work / ".rolling.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def watch(work, groups, client, parallel, db):
    folder = work / "rolling"
    plan = read(folder / "plan.json")
    if plan["groups"] != digest(groups) or plan["words"] != digest((work.parent / "words.txt").read_text().splitlines()):
        raise ValueError("原词表或分组已变动")
    if (work / "release/closure.json").exists():
        raise ValueError("总验收已接管")
    root = folder / "retry"
    limits = getattr(client, "limits", None)
    reports, waiting, active, seen, done = {}, {}, {}, {}, {}
    batch = max([1000] + [int(p.name.split("-")[0]) for p in (folder / "calls").glob("[0-9]*-*.json")])

    def save(word, error, targets=()):
        group, reason = seen[word]
        row = dict(group=group, word=word, original=reason, failed=error, targets=targets)
        write(root / "results" / filename(word), row)
        done[word] = row

    def scan():
        links = None
        for path in sorted((folder / "results").glob("*.json")):
            i = int(path.stem)
            if i in reports:
                continue
            reports[i] = read(path)
        for i, report in reports.items():
            for word, reason in report.get("failed", {}).items():
                if word in seen or word == f"group-{i}":
                    continue
                seen[word] = (i, reason)
                receipt = root / "results" / filename(word)
                if receipt.exists():
                    row = read(receipt)
                    if (row["group"], row["original"]) == seen[word]:
                        done[word] = row
                        continue
                if i not in groups and links is None:
                    links = sources(work, groups, reports)
                try:
                    waiting[word] = tasks_for(work, groups, i, word, links)
                except (OSError, ValueError, KeyError) as exc:
                    save(word, str(exc))

    def progress():
        passed = sorted(w for w, row in done.items() if not row["failed"])
        pending = sorted(done.keys() - set(passed))
        current = {str(i): ws for i, ws in active.values()}
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        write(root / "progress.json", dict(capacity=parallel, phases=limits.snapshot() if limits else {},
                                           total=len(seen), passed=passed, pending=pending,
                                           active=current, queued=list(waiting), updated=stamp))
        lines = [f"# {work.parent.name} · 并行重试", "",
                 f"首轮未通过 {len(seen)} 词，重试通过 {len(passed)} 词，仍需整批复查 {len(pending)} 词。",
                 f"并发上限 {parallel} 组，正在处理 {sum(map(len, current.values()))} 词，排队 {len(waiting)} 词。", ""]
        for i, words in current.items():
            lines.append(f"- 第 {i} 组 · " + "、".join(words))
        if pending:
            lines.extend(["", "待整批复查的词头", "、".join(pending)])
        lines.extend(["", "首轮统计见 followup.md。最终以整批结案记录为准。", stamp, ""])
        write(work.parent / "retry.md", "\n".join(lines))

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        while True:
            upstream = running(work)
            scan()
            if client.blocked or (limits and limits.blocked):
                raise RuntimeError(client.blocked or limits.blocked)
            while waiting and len(active) < parallel:
                buckets = defaultdict(list)
                for word in waiting:
                    buckets[priority(seen[word][1])].append(word)
                busy = {priority(seen[ws[0]][1]) for _, ws in active.values()}
                kind = min(buckets, key=lambda k: (k in busy, k != "改稿", -len(buckets[k])))
                words = buckets[kind][:4]
                batch += 1
                owners, cases = {}, {}
                for word in words:
                    owners[word], cases[word] = waiting.pop(word)
                rolling.log(f"重试第 {batch} 组 {kind} {words}")
                job = pool.submit(rolling.process_group, work, batch, cases, owners, client, db,
                                  feedback={w: seen[w][1] for w in words})
                active[job] = batch, words
            progress()
            if not active:
                if not upstream:
                    break
                time.sleep(20)
                continue
            finished, _ = wait(active, timeout=15, return_when=FIRST_COMPLETED)
            for job in finished:
                i, words = active.pop(job)
                try:
                    result = job.result()
                except Exception as exc:
                    result = dict(accepted=[], failed={w: str(exc)[:500] or type(exc).__name__ for w in words}, targets=[])
                    rolling.log(f"第 {i} 组重试异常 {str(exc)[:120]}")
                for w in words:
                    error = None if w in result["accepted"] else result["failed"].get(w, "未交稿")
                    save(w, error, [row for row in result["targets"] if row[0] == w])
    rolling.log("本批提前重试结束，验收结果供整批使用")


if __name__ == "__main__":
    import cli_slots
    from phase_limits import PhaseLimits
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-dir", type=Path, required=True)
    parser.add_argument("--parallel", type=int, default=3, choices=range(1, 5))
    args = parser.parse_args()
    directory = args.batch_dir.resolve()
    work = directory / "production"
    cli_slots.configure(work)
    rolling.usage_report.configure(work)
    groups = {int(p.stem): p.read_text().splitlines() for p in sorted((directory / "groups").glob("*.txt"))}
    with (work / ".retry.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        client = rolling.CodexClient(rolling.Settings(model="gpt-6.2-sol", reasoning_effort="high", timeout_seconds=600))
        client.limits = PhaseLimits(args.parallel, log=rolling.log)
        rolling.attach_researcher(client)
        watch(work, groups, client, args.parallel, rolling.ROOT / "work/structured_vocabulary")
