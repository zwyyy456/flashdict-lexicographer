"""Collect CLI receipts and enforce a resumable, per-batch web allowance."""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
from uuid import uuid4


_scope = ContextVar("usage_scope", default=({}, None))


@contextmanager
def scope(tasks, phase=None):
    token = _scope.set((tasks, phase))
    try:
        yield
    finally:
        _scope.reset(token)


def configure(work, max_uncached_tokens=None):
    """Workers and retries share a directory. No implicit reset on restart."""
    work = Path(work).resolve()
    if max_uncached_tokens is not None:
        from word_v4 import write
        if type(max_uncached_tokens) is not int or max_uncached_tokens < 0:
            raise ValueError("网页预算须为非负整数")
        write(work / "rolling/usage/web_limit.json", dict(max_uncached_tokens=max_uncached_tokens))
    os.environ["FLASHDICT_USAGE_DIR"] = str(work)


def _read(path):
    return json.loads(path.read_text(encoding="utf8"))


def web_exhausted(work):
    """Only sessions tracked since enabling the new ledger count against this cap."""
    ledger = Path(work) / "rolling/usage"
    path = ledger / "web_limit.json"
    if not path.exists():
        return False
    limit = _read(path)["max_uncached_tokens"]
    return sum(_read(p)["uncached_tokens"] for p in ledger.glob("web-*.json")) >= limit


def group_receipt(row, bucket):
    """Record each physical turn before another chunk or a long cooldown."""
    work = os.environ.get("FLASHDICT_USAGE_DIR")
    if work:
        from word_v4 import write
        row["call_id"] = uuid4().hex
        path = Path(work) / "rolling/usage" / f"group-{row['call_id']}.json"
        write(path, dict(row, bucket=bucket))


def start_receipt(work, search, model, phase):
    from word_v4 import write
    kind = "web" if search else "direct"
    path = Path(work) / "rolling/usage" / f"{kind}-{uuid4().hex}.json"
    # An interrupted worker must remain visible even without a turn.completed event.
    tasks, action = _scope.get()
    tasks = {w: dict(task) for w, task in tasks.items()}
    row = dict(model=model, phase=action or phase, tasks=tasks, search=search, requests=1, uncached_tokens=0,
               missing_usage=1, status="pending")
    write(path, row)
    return path, row


def finish_receipt(receipt, usage, pages, status):
    from word_v4 import write
    path, row = receipt
    row.update(input_tokens=usage.input_tokens, cached_tokens=usage.cached_tokens,
               uncached_tokens=usage.input_tokens - usage.cached_tokens, output_tokens=usage.output_tokens,
               pages=pages, missing_usage=usage.missing_usage, status=status)
    write(path, row)


def _rows(path):
    if path.exists():
        with path.open(encoding="utf8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)


LABELS = {
    "main_orchestration": "主编纂",
    "followup_orchestration": "后处理",
    "supplements": "补编",
    "web_research": "网页查证",
    "antigravity_queue": "Antigravity 队列",
}


def summarize_usage(batch_dir):
    root = Path(batch_dir).resolve()
    prod = root / "production" if (root / "production").is_dir() else root
    rolling = prod / "rolling"
    buckets = {key: Counter() for key in LABELS}
    by_stage = {}
    web_max_input = 0
    children, parents, calls = set(), set(), set()
    child_stats, wrapper_stats = Counter(), Counter()
    word_stats, by_retry, by_size = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    expensive = []

    def attribute(row, stage, stats):
        tasks = row.get("tasks") or {}
        words = list(tasks) or row.get("words") or []
        if not words:
            return
        reasons = {task.get("retry") or "initial" for task in tasks.values()}
        if row.get("paused") or row.get("status") == "quota":
            reasons = {"quota"}
        if reasons:
            by_retry[next(iter(reasons)) if len(reasons) == 1 else "mixed"].update(stats)
        counts = [task.get("senses") for task in tasks.values()]
        if counts and all(type(n) is int for n in counts):
            largest = max(counts)
            band = next((label for upper, label in ((2, "0–2"), (5, "3–5"), (10, "6–10"),
                                                      (20, "11–20")) if largest <= upper), "21+")
            by_size[band].update(stats)
        for word in words:
            data = word_stats[word]
            task = tasks.get(word, {})
            data["calls"] += 1
            data["prompt_chars"] += task.get("chars", 0)
            data["max_senses"] = max(data["max_senses"], task.get("senses") or 0)
            if task.get("retry"):
                data["retries"] += 1
            if len(words) == 1:
                data["single_uncached_tokens"] += stats["uncached_tokens"]
                data["single_output_tokens"] += stats["output_tokens"]
            else:
                data["shared_calls"] += 1
        expensive.append(dict(stage=stage, words=words, uncached_tokens=stats["uncached_tokens"],
                              output_tokens=stats["output_tokens"], reasons=sorted(reasons)))

    def add(bucket, stage, row, *, delegated=0):
        nonlocal web_max_input
        inp = row.get("input_tokens") or 0
        cached = row.get("cached_tokens") or 0
        out = row.get("output_tokens") or 0
        missing = row.get("missing_usage", int(row.get("input_tokens") is None))
        stats = dict(requests=row.get("requests", 1), input_tokens=inp, cached_tokens=cached,
                     uncached_tokens=max(0, inp-cached), output_tokens=out, pages=row.get("pages", 0),
                     delegated_sessions=delegated, missing_usage=missing)
        buckets[bucket].update(stats)
        by_stage.setdefault(stage, Counter()).update(stats)
        if bucket == "web_research":
            web_max_input = max(web_max_input, inp)
        return stats

    def group(bucket, prefix, row):
        if row.get("parts"):
            for part in row["parts"]:
                group(bucket, prefix, part)
            return
        for earlier in row.get("prior_calls", []):
            group(bucket, prefix, earlier)
        if row.get("call_id"):
            if row["call_id"] in calls:
                return
            calls.add(row["call_id"])
        if row.get("thread_id"):
            if row["thread_id"] in parents:
                return
            parents.add(row["thread_id"])
        parts = row.get("usage") or []
        totals = dict(input_tokens=sum(u.get("input_tokens") or 0 for u in parts),
                      cached_tokens=sum(u.get("cached_input_tokens") or 0 for u in parts),
                      output_tokens=sum(u.get("output_tokens") or 0 for u in parts),
                      missing_usage=int(not parts or any(u.get("input_tokens") is None for u in parts)))
        stage = f"{prefix}:{row.get('stage', 'unknown')}:{row.get('model', '')}"
        stats = Counter(add(bucket, stage, totals, delegated=int(bool(row.get("delegated")))))
        if row.get("delegated"):
            wrapper_stats.update(stats)
            if not row.get("children"):
                child_stats["unmatched_parents"] += 1
            for child in row.get("children", []):
                if child["id"] in children:
                    continue
                children.add(child["id"])
                usage = child.get("usage") or {}
                delta = add(bucket, stage + ":child", dict(usage, cached_tokens=usage.get("cached_input_tokens")))
                child_stats.update(delta)
                stats.update(delta)
        attribute(row, stage, stats)

    for row in _rows(prod / "calls.jsonl"):
        group("main_orchestration", "main", row)
    for path in (rolling / "calls").glob("*.json"):
        group("followup_orchestration", "followup", _read(path))
    for path in (rolling / "extras").glob("*.json"):
        group("supplements", "extra", _read(path)["call"])

    # Group summaries can lag a completed chunk or never arrive after interruption.
    for path in (rolling / "usage").glob("group-*.json"):
        if path.stem[6:] not in calls:
            row = _read(path)
            bucket = row["bucket"]
            prefix = {"main_orchestration": "main", "followup_orchestration": "followup",
                      "supplements": "extra"}[bucket]
            group(bucket, prefix, row)

    # Legacy raw files cover completed searches only. New receipts include failures
    # and repeated attempts with the same prompt, which overwrite the raw file.
    for path in (rolling / "web").glob("*/raw.json"):
        row = _read(path)
        if not row.get("usage_logged"):
            add("web_research", f"web:{row.get('model') or 'codex-web'}",
                dict(row.get("usage") or {}, pages=len(row.get("opened") or [])))
    for pattern in ("web-*.json", "direct-*.json"):
        for path in (rolling / "usage").glob(pattern):
            row = _read(path)
            stage = f"{row['phase']}:{row['model']}"
            bucket = "web_research" if row["search"] else "followup_orchestration"
            if row["phase"].startswith("main:"):
                bucket = "main_orchestration"
            elif row["phase"].startswith("extra:"):
                bucket = "supplements"
            attribute(row, stage, add(bucket, stage, row))

    for path in (prod / "ag_queue").glob("**/usage.jsonl"):
        for row in _rows(path):
            if row.get("status") == "skipped" or row.get("requests") == 0:
                continue
            add("antigravity_queue", f"ag:{row.get('phase', 'unknown')}:{row.get('model', '')}", row)

    total = Counter()
    for bucket in buckets.values():
        total.update(bucket)
    web = buckets["web_research"]
    n = web["requests"]
    notes = []
    if total["delegated_sessions"]:
        notes.append(f"外层调度 {total['delegated_sessions']} 次，已关联子代理 {len(children)} 个，"
                     f"另有 {child_stats['unmatched_parents']} 次调度未匹配子代理。缺失用量不估算。")
    if total["missing_usage"]:
        notes.append(f"{total['missing_usage']} 次会话尚无完整用量，含执行中或中断的请求。")
    limit = rolling / "usage/web_limit.json"
    if limit.exists():
        notes.append(f"新账本网页未缓存输入预算 {_read(limit)['max_uncached_tokens']:,}，"
                     "按会话回执停止新查证，已发出的请求仍可能超过预算。")
    return dict(batch=str(root), summary={k: dict(v) for k, v in buckets.items()}, total=dict(total),
                by_stage={k: dict(v) for k, v in sorted(by_stage.items())},
                children=dict(child_stats), wrappers=dict(wrapper_stats), by_word=dict(word_stats),
                by_retry=dict(by_retry), by_max_senses=dict(by_size),
                top_sessions=sorted(expensive, key=lambda row: -row["uncached_tokens"])[:20],
                web_metrics=dict(sessions=n, total_pages=web["pages"],
                                 avg_pages=round(web["pages"]/n, 2) if n else 0,
                                 avg_input_tokens=round(web["input_tokens"]/n, 1) if n else 0,
                                 max_input_tokens=web_max_input), notes=notes)


def format_markdown(report):
    lines = [
        f"## Token 用量 · {Path(report['batch']).name}",
        "",
        "| 环节 | 会话 | 输入（含缓存） | 缓存 | 未缓存输入 | 输出 | 打开网页 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    def add(label, row):
        keys = ("requests", "input_tokens", "cached_tokens", "uncached_tokens", "output_tokens", "pages")
        lines.append(f"| {label} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |")

    for key, label in LABELS.items():
        row = report["summary"][key]
        if row.get("requests"):
            add(label, row)
    add("**合计**", report["total"])
    lines += ["", "仅汇总已记录的 CLI 用量。历史查证仅有保留的回执，不能据此推算账户余额。"]
    if report.get("children", {}).get("requests"):
        lines.append(f"其中子代理未缓存输入 {report['children']['uncached_tokens']:,}，"
                     f"外层调度 {report['wrappers']['uncached_tokens']:,}，均已计入合计。")
    if report.get("top_sessions"):
        lines += ["", "未缓存输入最高的会话（多词合计）", ""]
        for item in report["top_sessions"][:5]:
            lines.append(f"- {item['stage']} · {item['uncached_tokens']:,} · {'、'.join(item['words'])}")
        lines.append("")
    for note in report["notes"]:
        lines.append(f"> {note}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch_dir", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = summarize_usage(args.batch_dir)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(report), end="")


if __name__ == "__main__":
    main()
