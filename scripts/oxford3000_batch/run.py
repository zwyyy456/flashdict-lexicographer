"""Resume Oxford 3000 groups 002–100 with the local Codex CLI."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime, timezone
import sys, os, time, json, fcntl, threading, collections
from types import SimpleNamespace

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
import batch
from group_cli import NO_REPLY, PARTIAL_REPLY, run_group
from word_v4 import write

W = root / "work/oxford3000/production"
scope = W.parent / "words.txt"
groups = {i: (W.parent / "balanced" / f"{i:03}.txt").read_text().splitlines() for i in range(2, 101)}
words = [word for g in groups.values() for word in g]
db = root / "work/structured_vocabulary"
idx = root / "work/phrase_index/phrases.sqlite"
stages = {
    "build": ("gpt-6.1-terra", "medium"),
    "explain": ("gpt-6.1-terra", "medium"),
    "quiz": ("gpt-6.2-sol", "low"),
    "audit": ("gpt-6.2-sol", "high"),
    "edit": ("gpt-6.2-sol", "high"),
    "recheck": ("gpt-6.3-astra", "high"),
}


def now():
    return datetime.now(timezone.utc)


lock_progress = threading.RLock()
active = {}
actions = [*stages, "finalize"]
labels = dict(zip(actions, ["编纂", "讲解", "反选", "审核", "修订", "复核", "定稿"]))
done = {stage: set() for stage in actions}
bad = collections.Counter()
stats = collections.Counter()
group_of = {word: i for i, group in groups.items() for word in group}
args = SimpleNamespace(
    work=W, resume=True, replay=False, dry_run=False, scopes={scope: set(scope.read_text().splitlines())}
)


def account(r):
    if r.get("kind") == "group_usage":
        for name in ("requests", "input_tokens", "cached_tokens", "output_tokens"):
            stats[name] += r.get(name, 0)
        return
    k = (r["action"], r["word"])
    if r["status"] != "failed":
        done[k[0]].add(k[1])
        bad.pop(k, None)
    elif not r.get("error", "").startswith("Codex CLI ") or "unexpected tool" in r.get("error", ""):
        bad[k] += 1
    for name in ("requests", "input_tokens", "cached_tokens", "output_tokens", "repairs"):
        stats[name] += r.get(name, 0)


def progress(message):
    complete = sum(set(ws) <= done["finalize"] for ws in groups.values())
    lines = [
        "# Oxford 3000 · 第 002–100 组",
        "",
        message,
        "",
        *[active[i] for i in sorted(active)],
        "",
        f"已定稿 {len(done['finalize']):,} / {len(words):,} 词，完成 {complete} / {len(groups)} 组。第一组单独保留。",
        "",
        " | ".join(f"{labels[s]} {len(done[s])}" for s in actions),
        "",
        f"Codex CLI 已结束并记录 {stats['requests']:,} 次会话（含第 002 组切换前的逐词调用），输入 {stats['input_tokens']:,}，缓存 {stats['cached_tokens']:,}，输出 {stats['output_tokens']:,} tokens。",
        "",
        "讲解与反选等进度包含按规则无需操作的词。每组每阶段一场 CLI 会话，定稿在本地完成。漏交或失败词按组补跑。",
        "",
        f"更新时间 {now().astimezone().isoformat(timespec='seconds')}",
        "",
    ]
    if bad:
        lines += ["## 未完成项", ""] + [
            f"- {group_of[word]:03} {word} · {labels[stage]} · {n} 次失败"
            for (stage, word), n in bad.items()
        ]
    write(W / "progress.md", "\n".join(lines) + "\n")
    print(now().astimezone().isoformat(timespec="seconds"), message, flush=True)


def run(i, stage, ws):
    start = now()
    folder = W / "runs" / start.strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    jobs = [batch.Job(stage, word, db, idx, scope if stage == "audit" else None) for word in ws]
    counts = collections.Counter()
    cfg = stages.get(stage, (None, None))
    title = f"第 {i:03} 组 · {labels[stage]}"

    def notify(detail):
        with lock_progress:
            active[i] = f"- {title} · {detail}"
            progress(f"{title} · {detail}")

    notify(f"准备 {len(ws)} 词")
    total = batch.Usage()
    blocked = None
    retry_after = None
    with (folder / "results.jsonl").open("x") as log:

        def record(row):
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()
            account(row)

        def on_row(row, usage):
            with lock_progress:
                counts[row["status"]] += 1
                row.update(usage.report({}), model=cfg[0], reasoning_effort=cfg[1], group=i)
                word = row["word"]
                fail = W / "failed" / stage / batch.filename(word)
                if row["status"] == "failed":
                    write(fail, row)
                else:
                    fail.unlink(missing_ok=True)
                record(row)
                notify(f"{counts.total()}/{len(ws)} · {word} {row['status']}")

        if stage == "finalize":
            for job in jobs:
                on_row(*batch.run_job(job, args, None))
        else:
            info, total, blocked = run_group(
                i,
                stage,
                cfg,
                jobs,
                args,
                on_row,
                lambda pending: notify(f"单次 CLI 会话处理 {len(pending)} 词，{cfg[0]} / {cfg[1]}"),
            )
            if info:
                retry_after = info.get("retry_after")
                with lock_progress:
                    with (W / "calls.jsonl").open("a") as f:
                        f.write(json.dumps(info, ensure_ascii=False) + "\n")
                    record(
                        dict(
                            kind="group_usage",
                            group=i,
                            word=f"组{i:03}",
                            action=stage,
                            model=cfg[0],
                            reasoning_effort=cfg[1],
                            **total.report({}),
                        )
                    )
    summary = dict(
        action=stage,
        group=i,
        dry_run=False,
        total=len(ws),
        counts=dict(counts),
        unstarted=len(ws) - counts.total(),
        start=start.isoformat(),
        finish=now().isoformat(),
        seconds=(now() - start).total_seconds(),
        model=cfg[0],
        reasoning_effort=cfg[1],
        **total.report({}),
    )
    write(folder / "summary.json", summary)
    with lock_progress:
        active.pop(i, None)
        progress(f'{title} · 本轮结束，完成 {counts.total()-counts["failed"]}/{len(ws)}')
    return blocked, retry_after


def retry_delay(reason, consecutive, retry_after):
    if reason == PARTIAL_REPLY:
        return 0  # Each partial submission reduces the remaining workload.
    if reason == NO_REPLY:
        return (0, 60, 120, 240, 300)[min(consecutive - 1, 4)]
    if any(k in reason for k in ("usage limit", "usage_limit", "quota")):
        return retry_after or 1800
    if any(k in reason for k in ("rate limit", "rate_limit")):
        return retry_after or 300
    if any(
        k in reason
        for k in (
            "not supported",
            "unexpected argument",
            "not trusted",
            "unrecognized",
            "invalid value",
            "permission denied",
            "model is not available",
            "not logged",
            "unauthorized",
            "operation not permitted",
        )
    ):
        return 3600
    return min(300, 15 * 2 ** min(consecutive - 1, 5))


def process_group(i, attempt):
    ws = groups[i]
    for j, stage in enumerate(actions):
        previous = None
        consecutive = 0
        while True:
            with lock_progress:
                tasks = [
                    word
                    for word in ws
                    if word not in done[stage]
                    and (not j or word in done[actions[j - 1]])
                    and bad[stage, word] < attempt
                ]
            if not tasks:
                break
            blocked, retry_after = run(i, stage, tasks)
            if not blocked:
                break
            with lock_progress:
                if not any(w not in done[stage] and bad[stage, w] < attempt for w in tasks):
                    break
                consecutive = consecutive + 1 if previous == blocked else 1
                previous = blocked
                delay = retry_delay(blocked, consecutive, retry_after)
                when = f"{delay} 秒后自动续跑" if delay else "立即重试未交词"
                msg = f"第 {i:03} 组 · {labels[stage]} · {blocked}，{when}"
                active[i] = msg
                progress(msg)
            if delay:
                time.sleep(delay)
    with lock_progress:
        active.pop(i, None)


def process():
    first = (W.parent / "balanced/001.txt").read_text().splitlines()
    if (
        len(words) != 2951
        or len(group_of) != len(words)
        or set(first) & set(words)
        or set(words + first) != args.scopes[scope]
    ):
        raise ValueError("分组清单不符")
    for log in sorted(W.glob("runs/*/results.jsonl")):
        for line in log.read_text().splitlines():
            account(json.loads(line))
    with ThreadPoolExecutor(max_workers=3) as pool:
        for attempt in range(1, 4):
            list(pool.map(lambda i: process_group(i, attempt), groups))
            if len(done["finalize"]) == len(words):
                break
    if len(done["finalize"]) == len(words):
        progress("全部词头已定稿，正在汇总质量报告")
        from quality_report import summarize

        summarize(W)
        progress("第 002–100 组全部完成。成品位于 final/dictionary，待处理意见位于 reports/queue.tsv。")
    else:
        progress(f"三轮已结束，仍有 {len(words)-len(done['finalize'])} 个词待处理，详情见 failed 目录。")


if __name__ == "__main__":
    os.umask(0o077)
    W.mkdir(parents=True, exist_ok=True)
    with (W / ".batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        process()
