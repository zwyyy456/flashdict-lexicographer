"""Resume Oxford 3000 or an isolated random batch with the local Codex CLI."""

import argparse
import subprocess

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime, timezone
import sys, os, time, json, fcntl, threading, collections
from types import SimpleNamespace

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
import batch
import cli_slots
import usage_report
from oxford3000_batch.group_cli import run_group
from oxford3000_batch.stage_queues import dispatch, retry_delay, stage_caps
from random3000 import load_groups
from word_v4 import write

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--random3000", action="store_true", help="使用独立子代理运行随机词表")
parser.add_argument("--batch-dir", type=Path, help="random3000.py 生成的独立批次目录")
parser.add_argument("--share-slots-with", type=Path, metavar="BATCH_DIR",
                    help="共享已有的 20 路并发池，独立复查全池保底 2 路，空闲时借出")
parser.add_argument("--finish", action="store_true", help="整批定稿后继续用 Codex 查证、修订、补编和结案")
parser.add_argument("--max-extra", type=int, default=100, help="提前补编和整批验收共享的新增词头上限")
parser.add_argument("--direct", action="store_true", help="常规修订使用独立 Codex 会话，保留子代理验收")
parser.add_argument("--rolling", type=int, choices=range(21), help="首轮后处理并发组数，默认 10，0 关闭提前处理")
parser.add_argument("--retry-parallel", type=int, choices=range(5), help="提前重试并发组数，默认 4，0 关闭")
parser.add_argument("--publish-and-commit", action="store_true", help="随机批次结案后在 main 分组提交")
parser.add_argument("--parallel", type=int, help="主编纂基础组数，默认 6，单独指定时固定并发上限")
parser.add_argument("--max-parallel", type=int, help="主编纂借用空位后的上限，默认调度范围为 6 至 20 组")
parser.add_argument("--stage-limit", action="append", default=[], metavar="STAGE=N",
                    help="设置单环节并发上限，例如 --stage-limit audit=3，可重复")
parser.add_argument("--max-uncached-tokens", type=int, help="本批新账本的网页未缓存输入上限，续跑沿用")
options = parser.parse_args()
if options.max_extra < 0:
    parser.error("补编上限须为非负整数")
if options.max_uncached_tokens is not None and options.max_uncached_tokens < 0:
    parser.error("网页预算须为非负整数")
random_batch = options.random3000
if not random_batch and (options.parallel is not None or options.max_parallel is not None or options.stage_limit):
    parser.error("--parallel、--max-parallel 和 --stage-limit 仅适用于 --random3000")
if options.max_parallel is None:
    options.max_parallel = options.parallel if options.parallel is not None else 20
if options.parallel is None:
    options.parallel = 6
if not 1 <= options.parallel <= options.max_parallel <= 20:
    parser.error("主编纂需满足 1 ≤ 基础组数 ≤ 并发上限 ≤ 20")
elastic = options.parallel < options.max_parallel
try:
    caps = stage_caps(batch.OPERATIONS, options.max_parallel, options.stage_limit)
except ValueError as exc:
    parser.error(str(exc))
if (options.direct or options.rolling is not None or options.retry_parallel is not None) and not (random_batch and options.finish):
    parser.error("--rolling 和 --retry-parallel 需 --random3000 --finish")
if options.rolling is None:
    options.rolling = 10 if random_batch and options.finish else 0
if options.retry_parallel is None:
    options.retry_parallel = 4 if options.rolling else 0
if options.retry_parallel and not options.rolling:
    parser.error("提前重试需要启用首轮后处理")
if options.publish_and_commit and not (random_batch and options.finish):
    parser.error("自动发布需 --random3000 --finish")
if options.batch_dir and not random_batch:
    parser.error("--batch-dir 仅用于 --random3000")
if options.share_slots_with and not random_batch:
    parser.error("--share-slots-with 仅用于 --random3000")
folder = options.batch_dir or root / "work" / ("random3000" if random_batch else "oxford3000")
W = folder.resolve() / "production"
group_dir = W.parent / ("groups" if random_batch else "balanced")
progress_path = W.parent / "progress.md" if random_batch else W / "progress.md"
published = set()
scope = W.parent / "words.txt"
groups = (load_groups(W.parent)
          if random_batch else {i: (group_dir / f"{i:03}.txt").read_text().splitlines() for i in range(2, 101)})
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
group_of = {word: i for i, group in groups.items() for word in group}
args = SimpleNamespace(
    work=W, delegate=random_batch, resume=True, replay=False, dry_run=False, scopes={scope: set(scope.read_text().splitlines())}
)


def account(r):
    if r.get("kind") == "group_usage":
        return
    k = (r["action"], r["word"])
    if r["status"] != "failed":
        done[k[0]].add(k[1])
        bad.pop(k, None)
    elif not r.get("error", "").startswith("Codex CLI ") or "unexpected tool" in r.get("error", ""):
        bad[k] += 1


usage_refresh = 0
usage_table = ""


def progress(message, *, refresh=False):
    global usage_refresh, usage_table
    if refresh or time.monotonic() >= usage_refresh:
        report = usage_report.summarize_usage(W)
        usage_table = usage_report.format_markdown(report)
        write(W / "usage.json", report)
        usage_refresh = time.monotonic() + 30
    complete = sum(set(ws) <= done["finalize"] for ws in groups.values())
    lines = [
        f"# {W.parent.name} · 第 001–{len(groups):03} 组" if random_batch else "# Oxford 3000 · 第 002–100 组",
        "",
        message,
        "",
        *([f"主编纂基础 {options.parallel} 组，最多 {options.max_parallel} 组 · 后处理上限 {options.rolling} 组 · 重试上限 {options.retry_parallel} 组", ""]
          if random_batch else []),
        *[active[i] for i in sorted(active)],
        "",
        f"已定稿 {len(done['finalize']):,} / {len(words):,} 词，完成 {complete} / {len(groups)} 组。",
        f"已发布 {len(published)} 组。" if options.publish_and_commit else "",
        "",
        " | ".join(f"{labels[s]} {len(done[s])}" for s in actions),
        "",
        "下表每 30 秒刷新一次，含主编纂、后处理、补编及网页查证。",
        "",
        "讲解与反选等进度包含按规则无需操作的词。各阶段按义项数和题面长度分组，本地定稿。只补跑漏交或失败词。",
        "",
        f"更新时间 {now().astimezone().isoformat(timespec='seconds')}",
        "",
    ]
    quota = cli_slots.snapshot().get("quota_resume_at")
    if quota:
        when = datetime.fromtimestamp(quota).astimezone().isoformat(timespec="seconds")
        lines += [f"共享池暂停派发，{when} 起用一项待办探测额度。", ""]
    if bad:
        lines += ["## 未完成项", ""] + [
            f"- {group_of[word]:03} {word} · {labels[stage]} · {n} 次失败"
            for (stage, word), n in bad.items()
        ]
    lines += ["", usage_table]
    write(progress_path, "\n".join(lines) + "\n")
    print(now().astimezone().isoformat(timespec="seconds"), message, flush=True)


def run(i, stage, ws):
    start = now()
    folder = W / "runs" / (start.strftime("%Y%m%dT%H%M%S.%fZ") + f"-{i:03}-{stage}")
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
                if "retry_after" in info and not blocked:
                    blocked = "Codex CLI " + ",".join(info["signals"])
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


def process_oxford_group(i, attempt):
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
    first = [] if random_batch else (group_dir / "001.txt").read_text().splitlines()
    if (
        (not random_batch and len(words) != 2951)
        or len(group_of) != len(words)
        or set(first) & set(words)
        or set(words + first) != args.scopes[scope]
    ):
        raise ValueError("分组清单不符")
    for log in sorted(W.glob("runs/*/results.jsonl")):
        for line in log.read_text().splitlines():
            row = json.loads(line)
            if not row.get("dry_run"):
                account(row)
    if random_batch:
        bad.clear()  # Each explicit restart grants a fresh retry budget.
    progress("已加载分组和本地记录")
    if random_batch:
        def log(message):
            with lock_progress:
                progress(message)

        # Allow rolling workers to reconstruct their queues before lending spare slots.
        ready = time.monotonic() + (10 if options.rolling else 0)

        def capacity():
            slots = cli_slots.snapshot()
            target = options.parallel if time.monotonic() < ready else min(options.max_parallel, slots["target"])
            write(W / "elastic.json", dict(slots, target=target, maximum=options.max_parallel,
                                           updated=now().isoformat()))
            return target

        dispatch(groups, actions, done, bad, options.max_parallel, caps, run, log,
                 lambda state: write(W / "queues.json", state), capacity=capacity if elastic else None)
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for attempt in range(1, 4):
                list(pool.map(lambda i: process_oxford_group(i, attempt), groups))
                if len(done["finalize"]) == len(words):
                    break
    if len(done["finalize"]) == len(words):
        if options.finish:
            progress("整批已定稿，正在核对查证、修订和补编")
            return
        progress("全部词头已定稿，正在汇总质量报告")
        from quality_report import summarize

        summarize(W)
        progress("全部定稿完成。成品位于 production/final/dictionary，待处理意见见 reports/queue.tsv。"
                 if random_batch else "第 002–100 组全部完成。成品位于 final/dictionary，待处理意见位于 reports/queue.tsv。",
                 refresh=True)
    else:
        progress(f"本轮已结束，仍有 {len(words)-len(done['finalize'])} 个词待处理，详情见 failed 目录。", refresh=True)
        raise SystemExit(1)


if __name__ == "__main__":
    from codex_client import environment, require_chatgpt
    require_chatgpt("/opt/homebrew/bin/codex", environment())
    os.umask(0o077)
    W.mkdir(parents=True, exist_ok=True)
    try:
        cli_slots.configure(W, share_with=options.share_slots_with if random_batch else None)
    except ValueError as exc:
        parser.error(str(exc))
    worker = None
    with (W / ".batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        usage_report.configure(W, options.max_uncached_tokens)
        if usage_report.web_exhausted(W):
            raise SystemExit("网页查证预算已用完，暂停派发")
        if options.rolling and not (W / "release/closure.json").exists():
            with (W.parent / "followup.log").open("ab") as log:
                worker = subprocess.Popen(
                    [sys.executable, "-B", "-u", str(root / "scripts/rolling.py"), "--batch-dir", str(W.parent),
                     "--parallel", str(options.rolling), "--retry-parallel", str(options.retry_parallel),
                     "--max-extra", str(options.max_extra), "--acceptance", *(["--direct"] if options.direct else [])],
                    env=environment(), stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT)
        if random_batch and elastic:
            with cli_slots.elastic_main(options.parallel):
                process()
        else:
            process()
    if options.finish:
        while worker and worker.poll() is None:
            try:
                worker.wait(timeout=30)
            except subprocess.TimeoutExpired:
                progress("整批已定稿，正在核对查证、修订和补编", refresh=True)
        if usage_report.web_exhausted(W):
            progress("网页查证预算已用完，暂停派发", refresh=True)
            raise SystemExit(1)
        if worker and worker.returncode:
            progress("提前处理已中断，整批验收将复用已核实结果并补齐剩余任务", refresh=True)
        # batch.main takes the same exclusive lock and verifies the whole word list.
        if batch.main(["finish", "--codex", "--work", str(W), "--words", str(scope), "--index", str(idx),
                       "--teaching", "--resume", "--max-extra", str(options.max_extra)]):
            progress("尚未结案，详见 release/closure.json", refresh=True)
            raise SystemExit(1)
        progress("已结案，交付目录为 release/final", refresh=True)
        if options.publish_and_commit:
            from publish_dictionary import publish_group
            with (W / ".batch.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                release = W / "release"
                manifest = json.loads((release / "closure.json").read_text())
                extra = sorted(set(manifest["versions"]) - set(words))
                targets = dict(groups)
                if extra:
                    targets[max(targets) + 1] = extra
                for i, ws in targets.items():
                    try:
                        commit = publish_group(release, i, ws)
                    except Exception as exc:
                        progress(f"第 {i:03} 组发布暂停，{exc}")
                        raise
                    write(release / "published" / f"{i:03}.json", dict(commit=commit, words=ws))
                    published.add(i)
                    progress(f"第 {i:03} 组已发布并提交")
