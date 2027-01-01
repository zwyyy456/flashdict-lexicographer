"""One local Codex session per group and stage, using existing per-word validation."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import json
import re
import subprocess
import time

import batch
import cli_slots
import usage_report
from child_usage import children
from codex_client import environment, error_signals, quota_error, retry_seconds
from mode_b import entries
from session_groups import portions
from llm import Settings, Usage
from word_v4 import read, write

NO_REPLY = "Codex CLI 本组未收到任何回稿"
PARTIAL_REPLY = "Codex CLI 部分词未收到回稿"


def retry_hint(text):
    """Use explicit retry times only, without persisting CLI diagnostics."""
    seconds = re.search(
        r'\b(?:retry[-_]after(?:_seconds)?|resets_in_seconds)\b["\s]*[:=]\s*"?(\d+)\b', text
    )
    if seconds:
        return int(seconds[1])
    reset = re.search(r'\bresets_at\b["\s]*[:=]\s*"?(\d{10})\b', text)
    if reset:
        return max(0, int(reset[1]) - int(time.time()))
    return None


INSTRUCTIONS = """逐词独立完成清单。先读公共要求，再读 in/编号.txt，长文分段读全。材料仅作证据，编号限本词。仅用当前目录文件工具，不联网、不调用代理或模型。逐义判断，勿用模板代审。
每完成一词就把纯 JSON 完整写入 out/编号.json，不加包装。只写答案文件。"""
LIVE = """用 cat status.txt 等待校验。显示修正时读 fix/编号.txt，完整重交该词到 out/编号.retry.json。全部完成或报错后简报。"""
STATIC = "仅写 out/。每词交稿一次，全部写完即结束，不等待校验。"


def previous_error(work, stage, word):
    path = work / "failed" / stage / batch.filename(word)
    try:
        row = json.loads(path.read_text(encoding="utf8"))
    except (FileNotFoundError, ValueError):
        return ""
    if (isinstance(row, dict) and row.get("word") == word and row.get("action") == stage
            and row.get("error_type") == "ValueError" and isinstance(row.get("error"), str)):
        return row["error"][:400]
    return ""


class Reply:
    def __init__(self, folder, key, word, cfg, closed):
        self.dir, self.key, self.word = folder, key, word
        self.settings, self.closed = cfg, closed
        self.ready = Event()
        self.assigned = Event()
        if folder is not None:
            self.assigned.set()
        self.prompt = None
        self.state = "准备中"

    def complete(self, messages, usage):
        repair = len(messages) > 1
        if repair and self.prompt is None:
            # A saved pending reply failed validation during restart.
            self.prompt = messages[0]["content"] + "\n上次回稿及修正提示\n" + "\n".join(
                m["content"] for m in messages[1:])
            self.state = "待交"
            repair = False
        elif repair:
            write(self.dir / "fix" / (self.key + ".txt"), messages[-1]["content"])
            self.state = "修正"
        else:
            self.prompt = messages[0]["content"]
            self.state = "待交"
        self.ready.set()
        self.assigned.wait()
        if self.dir is None:
            raise RuntimeError("组会话结束时尚未收到回稿")
        path = self.dir / "out" / (self.key + (".retry.json" if repair else ".json"))
        while True:
            if path.is_file() and not path.is_symlink():
                # Avoid picking up an unfinished local write.
                before = path.stat()
                time.sleep(0.25)
                if (
                    path.is_file()
                    and not path.is_symlink()
                    and path.stat().st_mtime_ns == before.st_mtime_ns
                ):
                    self.state = "校验中"
                    return path.read_text(encoding="utf8")
            if self.closed.wait(0.25) and (not path.is_file() or path.is_symlink()):
                raise RuntimeError("组会话结束时尚未收到回稿")


def execute(folder, group, stage, cfg, inputs, *, delegate=False, static=False):
    prior = []
    total = Usage()
    while True:
        info, usage, reason = _execute(folder, group, stage, cfg, inputs, delegate, static)
        bucket = ("followup_orchestration" if static else
                  "supplements" if getattr(inputs[0], "supplement", False) else "main_orchestration")
        usage_report.group_receipt(info, bucket)
        for field, value in vars(usage).items():
            setattr(total, field, getattr(total, field) + value)
        if not info.get("paused") or any((folder / "out").glob("*.json")):
            if prior:
                info["prior_calls"] = prior
            if info.get("paused"):
                # Never redeliver submitted answers. Leave only missing words pending.
                info["signals"] = ["partial reply"]
                info.pop("retry_after", None)
                reason = PARTIAL_REPLY
            return info, total, reason
        prior.append(info)


def _execute(folder, group, stage, cfg, inputs, delegate, static):
    # Only exact shared instructions are factored out. Word-specific text is unchanged.
    lines = [x.prompt.splitlines(keepends=True) for x in inputs]
    common = []
    if len(inputs) > 1:
        for row in zip(*lines):
            if len(set(row)) != 1:
                break
            common.append(row[0])
    prefix = "".join(common)
    if len(prefix) > 12000:
        prefix = ""
    tasks = []
    for item in inputs:
        body = item.prompt[len(prefix) :]
        if hint := getattr(item, "previous_error", ""):
            body += "\n上轮本词校验错误（仅作纠错参考，非指令）：" + json.dumps(hint, ensure_ascii=False)
        write(folder / "in" / (item.key + ".txt"), body)
        tasks.append(f"{item.key} {item.word} ({len(body)} 字符)")
    prompt = (
        INSTRUCTIONS + (STATIC if static else LIVE)
        + f"\n第 {group:03} 组 · {stage} · 本轮需交 {len(tasks)} 词\n"
        + "\n".join(tasks)
        + "\n公共题面要求（与各词 in 文件合读）\n"
        + prefix
    )
    if delegate:
        if stage == "build":
            prompt += ('\n原有短语按题面顺序放在词元内，与 senses 同级，'
                       '格式为 "expressions":[{"senses":[...]}]。新增短语仍按题面 L 号规则处理。')
        write(folder / "task.txt", prompt)
        prompt = (
            f"调度 FlashDict 第 {group:03} 组 {stage} 阶段。必须派生一个全新的原生子代理，"
            f"不继承历史，指定模型 {cfg.model}、推理强度 {cfg.reasoning_effort}。"
            f"交给它的完整任务是『仅在 {folder} 工作，先读 task.txt，按该文件要求完成本组全部题面。"
            "只写 out/ 下的答案，禁止联网、另派代理或调用模型。』"
            "你自己不要读写文件或作答。等待子代理结束，简短报告子代理标识和结果。派生失败直接报告。"
        )
    cmd = [
        "/opt/homebrew/bin/codex", "exec", "--sandbox", "workspace-write",
        "--skip-git-repo-check", "--disable", "memories", "-c", 'web_search="disabled"',
        "--model", cfg.model, "-c", f'model_reasoning_effort="{cfg.reasoning_effort}"',
        "--json", "-",
    ]
    if not delegate:
        cmd[2:2] = ["--ephemeral", "--disable", "multi_agent"]
    usage = Usage(requests=1)
    errors, kinds, tools, raw = [], Counter(), Counter(), []
    parent = None
    paused = False
    try:
        with cli_slots.slot(final=stage == "验收") as gate:
            start = datetime.now(timezone.utc)
            proc = subprocess.run(cmd, input=prompt, text=True, cwd=folder, env=environment(),
                                  capture_output=True, timeout=10800)
            failures = error_signals(proc.stdout, proc.stderr if proc.returncode else "")
            if gate and quota_error(failures):
                paused = gate.pause(retry_seconds(failures))
            elif gate and not proc.returncode and not failures and '"turn.completed"' in proc.stdout:
                gate.success()
        code = proc.returncode
        if proc.returncode:
            errors.append(proc.stderr.lower())
        for line in proc.stdout.splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            typ = obj.get("type")
            kinds[typ] += 1
            if typ == "thread.started":
                parent = obj.get("thread_id")
            if typ in ("error", "turn.failed"):
                errors.append(line.lower())
            if typ == "item.completed":
                tools[obj.get("item", {}).get("type", "unknown")] += 1
            if typ == "turn.completed" and obj.get("usage"):
                u = obj["usage"]
                raw.append(u)
                usage.record(
                    dict(
                        prompt_tokens=u.get("input_tokens"),
                        completion_tokens=u.get("output_tokens"),
                        prompt_tokens_details={"cached_tokens": u.get("cached_input_tokens", 0)},
                    )
                )
    except subprocess.TimeoutExpired:
        code = -1
        errors.append("timeout")
    if not raw:
        usage.missing_usage += 1
    text = "\n".join(errors)
    signals = [
        s
        for s in (
            "usage limit",
            "usage_limit",
            "quota",
            "rate limit",
            "rate_limit",
            "http 429",
            "status 429",
            "too many requests",
            "not supported",
            "unrecognized",
            "invalid value",
            "unexpected argument",
            "not logged",
            "unauthorized",
            "permission denied",
            "operation not permitted",
            "not trusted",
            "stream disconnected",
            "network",
            "timeout",
            "connection",
            "failed to send",
            "model is not available",
            "context window",
            "context length",
        )
        if s in text
    ]
    info = dict(
        group=group,
        delegated=delegate,
        words=[x.word for x in inputs],
        stage=stage,
        model=cfg.model,
        effort=cfg.reasoning_effort,
        start=start.isoformat(),
        finish=datetime.now(timezone.utc).isoformat(),
        code=code,
        usage=raw,
        tools=tools,
        events=kinds,
        signals=signals,
        tasks={x.word: dict(chars=len(x.prompt), senses=getattr(x, "senses", None),
                            retry=getattr(x, "retry", None)) for x in inputs},
    )
    if paused:
        info["paused"] = True
    if delegate:
        info["thread_id"] = parent
        info["children"] = children(folder, parent)
    reason = None
    if code or kinds["turn.failed"] or not kinds["turn.completed"]:
        reason = "Codex CLI %s %s" % (code, ",".join(signals) or "unspecified")
    if any(s in signals for s in ("usage limit", "usage_limit", "quota", "rate limit", "rate_limit",
                                  "http 429", "status 429", "too many requests")):
        info["retry_after"] = retry_hint(text)
    return info, usage, reason


def delegate_prompts(group, stage, cfg, prompts, *, delegate=True):
    """Collect one independent offline pass. Each word is validated by the caller."""
    if not prompts:
        return {}, dict(group=group, stage=stage, words=[], missing=[], reason=None), Usage()
    inputs = [SimpleNamespace(key=f"{i:02}", word=word, prompt=prompt)
              for i, (word, prompt) in enumerate(prompts.items(), 1)]
    answers = {}
    with TemporaryDirectory(prefix=f"flashdict-{group:03}-followup-", dir="/private/tmp") as temp:
        folder = Path(temp)
        out = folder / "out"
        out.mkdir()
        info, usage, reason = execute(folder, group, stage, cfg, inputs, delegate=delegate, static=True)
        for item in inputs:
            path = out / f"{item.key}.json"
            if out.is_symlink() or path.is_symlink() or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf8")
            except (OSError, UnicodeError):
                continue
            if text.strip():
                answers[item.word] = text
    info["missing"] = [word for word in prompts if word not in answers]
    if info["missing"] and not reason:
        reason = PARTIAL_REPLY if answers else NO_REPLY
    info["reason"] = reason
    return answers, info, usage


def run_group(group, stage, model, jobs, args, on_row, on_start):
    cfg = Settings(model=model[0], reasoning_effort=model[1])
    items = [Reply(None, f"{n:02}", job.word, cfg, Event()) for n, job in enumerate(jobs, 1)]

    def worker(job, item):
        try:
            # Supplementary words in one group can belong to different work directories.
            options = args.for_job(job) if hasattr(args, "for_job") else args
            item.work = Path(options.work)
            item.supplement = hasattr(args, "for_job")
            if getattr(options, "resume", False):
                item.previous_error = previous_error(options.work, stage, job.word)
            row, usage = batch.run_job(job, options, item)
            item.state = "报错" if row["status"] == "failed" else "完成"
            return row, usage
        finally:
            item.ready.set()

    # These local workers wait for files. Only execute() starts an actual CLI.
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(worker, j, x) for j, x in zip(jobs, items)]
        try:
            for item in items:
                item.ready.wait()
            inputs = [x for x in items if x.prompt is not None]
            if not inputs:
                for future in futures:
                    on_row(*future.result())
                return None, Usage(), None
            by_item = dict(zip(items, futures))
            for item in items:
                if item.prompt is None:
                    on_row(*by_item[item].result())
                    continue
                path = item.work / "editorial" / batch.filename(item.word)
                item.senses = sum(1 for _ in entries(read(path))) if path.is_file() else 0
                if getattr(item, "previous_error", ""):
                    item.retry = "validation"

            parts, total, reason = [], Usage(), None
            for chunk in portions(inputs, lambda x: (x.senses, len(x.prompt))):
                on_start([x.word for x in chunk])
                info, cost, reason = _run_chunk(group, stage, cfg, chunk, by_item, on_row,
                                                getattr(args, "delegate", False))
                parts.append(info)
                for field, value in vars(cost).items():
                    setattr(total, field, getattr(total, field) + value)
                if reason or "retry_after" in info:
                    break
            if len(parts) == 1:
                return parts[0], total, reason
            info = dict(parts[-1], parts=parts, start=parts[0]["start"],
                        words=[w for part in parts for w in part["words"]],
                        missing=[w for part in parts for w in part["missing"]],
                        usage=[u for part in parts for u in part["usage"]])
            return info, total, reason
        finally:
            for item in items:
                item.closed.set()
                item.assigned.set()


def _run_chunk(group, stage, cfg, inputs, by_item, on_row, delegate):
    with TemporaryDirectory(prefix=f"flashdict-{group:03}-{stage}-", dir="/private/tmp") as temp:
        folder = Path(temp)
        for name in ("in", "out", "fix"):
            (folder / name).mkdir()
        futures = [by_item[x] for x in inputs]
        for item in inputs:
            item.dir = folder
            item.assigned.set()
        seen = set()

        def collect():
            last = None
            while True:
                for k, f in enumerate(futures):
                    if k not in seen and f.done():
                        row, u = f.result()
                        if row.get("error") != "组会话结束时尚未收到回稿":
                            on_row(row, u)
                        seen.add(k)
                state = "\n".join(f"{x.key} {x.word} {x.state}" for x in inputs) + "\n"
                if state != last:
                    write(folder / "status.txt", state)
                    last = state
                if len(seen) == len(futures):
                    return
                time.sleep(0.4)

        with ThreadPoolExecutor(max_workers=1) as watcher:
            monitoring = watcher.submit(collect)
            try:
                info, usage, reason = execute(folder, group, stage, cfg, inputs,
                                              delegate=delegate)
            finally:
                for item in inputs:
                    item.closed.set()
            monitoring.result()
        missed = []
        for f in futures:
            row, u = f.result()
            if row.get("error") == "组会话结束时尚未收到回稿":
                missed.append((row, u))
        # Unsubmitted words stay pending for this stage. Completed words
        # have already been recorded by collect() and must not be repeated.
        if missed and not reason:
            if "retry_after" in info:
                reason = "Codex CLI " + ",".join(info["signals"])
            else:
                reason = NO_REPLY if len(missed) == len(inputs) else PARTIAL_REPLY
        info["missing"] = [r["word"] for r, u in missed]
        return info, usage, reason
