"""Queue one ready stage per group, with independent admission and cooldowns."""
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from heapq import heappop, heappush
import time

from oxford3000_batch.group_cli import NO_REPLY, PARTIAL_REPLY
from phase_limits import Window

RATE = ("rate limit", "rate_limit", "http 429", "status 429", "too many requests")
QUOTA = ("usage limit", "usage_limit", "quota")


def retry_delay(reason, consecutive, retry_after):
    if reason == PARTIAL_REPLY:
        return 0  # Each partial submission reduces the remaining workload.
    if reason == NO_REPLY:
        return (0, 60, 120, 240, 300)[min(consecutive - 1, 4)]
    if any(k in reason for k in QUOTA):
        return retry_after or 1800
    if any(k in reason for k in RATE):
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


def stage_caps(actions, parallel, overrides):
    if parallel < 1:
        raise ValueError("--parallel 需为正整数")
    caps = {stage: 1 if stage == "finalize" else parallel for stage in actions}
    for arg in overrides:
        stage, _, raw = arg.partition("=")
        if stage not in caps or not raw.isdecimal() or not 1 <= int(raw) <= parallel:
            raise ValueError(f"环节须为 {', '.join(caps)} 之一，并发上限为 1 至 {parallel}")
        caps[stage] = int(raw)
    return caps


def dispatch(groups, actions, done, bad, parallel, caps, run, log, report, *, capacity=None):
    """Only the scheduler moves groups between queues. Each group has one writer."""
    queues = {s: [] for s in actions}
    windows = {s: Window(caps[s]) for s in actions}
    order = deque(actions)
    active, previous = {}, {}
    counts = Counter()
    retry_at = {}
    failures = Counter()
    paused = set()

    def enqueue(group):
        # Only the first unfinished stage of *each word* is eligible. Group
        # successful peers separately from retries, even on a partial resume.
        batches = {}
        for word in groups[group]:
            stage = next((s for s in actions if word not in done[s]), None)
            key = stage, word
            if stage is None or key in paused or bad[key] >= 3:
                continue
            batches.setdefault((retry_at.get(key, 0), stage), []).append(word)
        if not batches:
            return
        now = time.monotonic()

        def priority(item):
            due, stage = item
            return max(now, due, windows[stage].until), due, -actions.index(stage)

        # Queue just one batch. Its completion re-evaluates all remaining words.
        due, stage = min(batches, key=priority)
        heappush(queues[stage], (max(now, due), group, batches[due, stage]))

    def receive(future):
        stage, group, words = active.pop(future)
        counts[stage] -= 1
        reason, retry_after = future.result()
        window = windows[stage]
        missing = [(stage, word) for word in words if word not in done[stage]]
        key = group, stage
        now = time.monotonic()
        if not reason:
            previous.pop(key, None)
            if not missing:
                window.success()
            else:
                window.failure()
                for item in missing:
                    failures[item] += 1
                    if failures[item] >= 3:
                        paused.add(item)
                        log(f"第 {group:03} 组 {stage} · {item[1]} 连续三次失败，保留待处理")
                    else:
                        retry_at[item] = now + retry_delay("", failures[item], None)
            enqueue(group)
            return
        prior, n = previous.get(key, (None, 0))
        n = n + 1 if prior == reason else 1
        previous[key] = reason, n
        delay = retry_delay(reason, n, retry_after)
        if any(k in reason for k in QUOTA):
            for name in actions:
                if name != "finalize":
                    windows[name].throttle(delay)
        elif any(k in reason for k in RATE):
            window.throttle(delay)
        else:
            window.failure()
        if reason == NO_REPLY and n >= 3:
            paused.update(missing)
            previous.pop(key)
            log(f"第 {group:03} 组 {stage} 连续三次未交稿，保留 {len(missing)} 词待处理")
        else:
            for item in missing:
                retry_at[item] = now + delay
            log(f"第 {group:03} 组 {stage} · {reason} · 并发上限 {window.limit}，等待 {delay} 秒")
        enqueue(group)

    for group in groups:
        enqueue(group)
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        while True:
            now = time.monotonic()
            wake = None
            limit = min(parallel, capacity()) if capacity else parallel
            while len(active) < limit:
                for _ in actions:
                    stage = order[0]
                    order.rotate(-1)
                    window = windows[stage]
                    if not queues[stage] or counts[stage] >= window.limit:
                        continue
                    ready = max(window.until, queues[stage][0][0])
                    if ready > now:
                        wake = ready if wake is None else min(wake, ready)
                        continue
                    _, group, words = heappop(queues[stage])
                    active[pool.submit(run, group, stage, words)] = (stage, group, words)
                    counts[stage] += 1
                    break
                else:
                    break
            report({s: dict(active=counts[s], queued=len(queues[s]), limit=windows[s].limit,
                            cap=caps[s], cooldown=max(0, windows[s].until - now)) for s in actions})
            timeout = None if wake is None else max(0, wake - time.monotonic())
            if active:
                # Other processes can free permits while every main group is busy.
                if capacity:
                    interval = 1 if limit < parallel and any(queues.values()) else 5
                    timeout = min(interval, timeout) if timeout is not None else interval
                completed, _ = wait(active, timeout=timeout, return_when=FIRST_COMPLETED)
                for future in completed:
                    receive(future)
            elif timeout is not None:
                time.sleep(timeout)
            else:
                return
