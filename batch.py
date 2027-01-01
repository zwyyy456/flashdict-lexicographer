# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.18,<5"]
# ///
"""produce 自动编纂至结案，finish 从整批定稿接续。也可单独运行各阶段。"""
import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sys
import time
import tomllib

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "flashdict-proofreader/scripts"),
                str(ROOT / "flashdict-editor/scripts")]
from editor import edit_word
from recheck import finalize_word, recheck_word
from export_editorial import filename
from llm import Settings, Usage, make_client
from pipeline import audit_word, compile_word, explain, explain_word, quiz_word
from word_v4 import read, write

OPERATIONS = {"build": compile_word, "explain": explain_word, "quiz": quiz_word, "audit": audit_word, "edit": edit_word,
              "recheck": recheck_word, "finalize": finalize_word}


@dataclass(frozen=True)
class Job:
    action: str
    word: str
    db: Path
    index: Path | None
    scope: Path | None = None

    def record(self):
        return dict(action=self.action, word=self.word, db=str(self.db),
                    index=str(self.index) if self.index else None, scope=str(self.scope) if self.scope else None)


def jobs(args):
    if args.action == "retry":
        if args.headwords or args.words:
            raise ValueError("retry 从工作目录读取失败记录，无需再传词表")
        for action in OPERATIONS:
            for path in sorted((args.work / "failed" / action).glob("*.json")):
                row = read(path)
                yield Job(action, row["word"], args.db or Path(row["db"]),
                          args.index or (Path(row["index"]) if row["index"] else None),
                          args.scope or (Path(row["scope"]) if row.get("scope") else None))
        return
    words = list(args.headwords)
    if args.words:
        words.extend(args.words.read_text(encoding="utf-8-sig").splitlines())
    words = dict.fromkeys(w.strip() for w in words if w.strip())
    if not words:
        raise ValueError("请给出词头或用 --words 指定每行一个词头的文件")
    for word in words:
        yield Job(args.action, word, args.db or ROOT / "work/structured_vocabulary", args.index,
                  (args.scope or args.words) if args.action == "audit" else None)


def run_job(job, args, client):
    import usage_report
    stage = "extra" if "batches" in Path(args.work).parts else "main"
    retry = "retry" if getattr(args, "action", None) == "retry" else None
    with usage_report.scope({job.word: dict(retry=retry)}, f"{stage}:{job.action}"):
        return _run_job(job, args, client)


def _run_job(job, args, client):
    start = time.monotonic()
    usage = Usage()
    operation = OPERATIONS[job.action]
    try:
        resume = args.resume or (args.action == "retry" and job.action in ("build", "explain", "quiz", "edit", "recheck"))
        if job.action == "finalize":
            result = finalize_word(args.work, job.word, job.db, dry_run=args.dry_run)
        elif job.action == "audit":
            scope = args.scopes[job.scope] if job.scope else None
            result = audit_word(args.work, job.word, job.db, job.index, resume, client, usage, scope=scope)
        elif args.replay:
            result = edit_word(args.work, job.word, job.db, job.index, True, None, usage, replay=True)
        else:
            result = operation(args.work, job.word, job.db, job.index, resume, client, usage)
    except Exception as exc:
        # A broken word must not discard the other workers' results.
        result = dict(status="failed", error=explain(exc), error_type=type(exc).__name__)
    result.update(job.record(), seconds=round(time.monotonic() - start, 3))
    return result, usage


def completed(tasks, args, client, concurrency):
    # Bound queued work even for a full dictionary. Stop scheduling on interruption.
    tasks = iter(tasks)
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        active = set()
        while True:
            while len(active) < concurrency and not (client and client.blocked) and (job := next(tasks, None)):
                active.add(pool.submit(run_job, job, args, client))
            if not active:
                return
            done, active = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                yield future.result()


def run(args, settings):
    start = time.monotonic()
    tasks = list(jobs(args))
    if not tasks:
        print("没有待重试的失败词。")
        return 0
    args.scopes = {p: {word.strip() for word in p.read_text(encoding="utf-8-sig").splitlines()}
                   for p in {job.scope for job in tasks if job.scope}}
    local = all(job.action == "finalize" for job in tasks)
    client = None if args.dry_run or args.replay or local else make_client(args, settings)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    folder = args.work / "runs" / stamp
    folder.mkdir(parents=True)
    counts, total = Counter(), Usage()
    # Retry in dependency order for jobs on the same headword.
    results = (result for action in OPERATIONS
               for result in completed((job for job in tasks if job.action == action),
                                       args, client, settings.concurrency))
    with (folder / "results.jsonl").open("x", encoding="utf8") as log:
        for i, (row, usage) in enumerate(results, 1):
            status = row["status"]
            counts[status] += 1
            for name, value in vars(usage).items():
                setattr(total, name, getattr(total, name) + value)
            row.update(usage.report(settings.pricing))
            if row["action"] != "finalize":
                row.update(model=settings.model, reasoning_effort=settings.reasoning_effort)
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()
            if not args.dry_run and not args.replay:
                failure = args.work / "failed" / row["action"] / filename(row["word"])
                if status == "failed":
                    write(failure, row)
                else:
                    failure.unlink(missing_ok=True)
            print(f"[{i}/{len(tasks)}] {row['action']} {row['word']} {status}",
                  row.get("error", ""), flush=True)
    attempted = counts.total() - counts["skipped"]
    summary = dict(action=args.action, dry_run=args.dry_run, model=None if local else settings.model,
                   reasoning_effort=None if local else settings.reasoning_effort,
                   total=len(tasks), counts=dict(counts), unstarted=len(tasks) - counts.total(),
                   success_rate=(attempted - counts["failed"]) / attempted if attempted else None,
                   seconds=round(time.monotonic() - start, 3), **total.report(settings.pricing))
    write(folder / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    print(folder / "summary.json")
    if summary["unstarted"]:
        print("已停止提交新任务。请检查密钥、权限、模型和地址，再用原命令加 --resume 续跑。", file=sys.stderr)
    return int(bool(counts["failed"] or summary["unstarted"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=[*OPERATIONS, "retry", "produce", "finish"])
    parser.add_argument("headwords", nargs="*")
    parser.add_argument("--words", type=Path, help="UTF-8 词表，每行一个词头")
    parser.add_argument("--config", type=Path, default=ROOT / "config.toml")
    parser.add_argument("--codex", action="store_true", help="仅使用已登录 ChatGPT 的 Codex CLI，禁止 API 回退")
    parser.add_argument("--key-file", type=Path, help="单行密钥文件，优先于 OPENAI_API_KEY")
    parser.add_argument("--model", help="本次运行的模型名")
    parser.add_argument("--reasoning-effort", help="模型推理强度，如 medium")
    parser.add_argument("--work", type=Path, default=ROOT / "work/batch")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--scope", type=Path, help="audit 编纂范围词表，默认沿用 --words")
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--resume", action="store_true", help="复用已有任务，跳过已完成项")
    parser.add_argument("--teaching", action="store_true", help="整批生产时增加讲解和例句反选")
    parser.add_argument("--max-extra", type=int, default=100, help="额外补编的词头上限，默认 100")
    parser.add_argument("--dry-run", action="store_true", help="只准备本地题面，不调用模型")
    parser.add_argument("--replay", action="store_true", help="edit 仅使用已保存的裁定方案离线重建候选")
    args = parser.parse_intermixed_args(argv)
    if args.codex and args.key_file:
        parser.error("--codex 不接受 --key-file")
    if args.max_extra < 0 or (args.teaching and args.action not in ("produce", "finish")):
        parser.error("--max-extra 须非负，--teaching 仅用于 produce 或 finish")
    if args.replay and (args.action != "edit" or args.dry_run):
        parser.error("--replay 仅用于 edit，不能和 --dry-run 同用")
    try:
        options = tomllib.loads(args.config.read_text(encoding="utf8"))
        if args.codex:
            options.update(model="gpt-6.2-sol", reasoning_effort="high", pricing={})
        else:
            for key in ("model", "base_url"):
                if "OPENAI_" + key.upper() in os.environ:
                    options[key] = os.environ["OPENAI_" + key.upper()]
        for key in ("model", "reasoning_effort", "concurrency"):
            if getattr(args, key) is not None:
                options[key] = getattr(args, key)
        settings = Settings(**options)
        if args.words:
            args.words = args.words.resolve()
        if args.scope:
            if args.action not in ("audit", "retry"):
                parser.error("--scope 仅供 audit 或 retry 使用")
            args.scope = args.scope.resolve()
        if args.db:
            args.db = args.db.resolve()
        if args.index:
            args.index = args.index.resolve()
        args.work.mkdir(parents=True, exist_ok=True)
        with (args.work / ".batch.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("工作目录已有批处理在运行")
            if args.action in ("produce", "finish"):
                from production import produce
                return produce(args, settings, run)
            if args.codex and not args.dry_run and not args.replay:
                import cli_slots
                import usage_report
                cli_slots.configure(args.work)
                usage_report.configure(args.work)
            return run(args, settings)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
