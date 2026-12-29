"""Per-stage concurrency windows for grouped Codex work."""
from collections import defaultdict, deque
from threading import Condition
import time


class Window:
    """Mutable by the coordinator only, or under the PhaseLimits condition."""
    def __init__(self, cap):
        if type(cap) is not int or cap < 1:
            raise ValueError("并发上限必须是正整数")
        self.cap = self.limit = cap
        self.until = 0.0
        self.streak = self.strikes = 0

    def throttle(self, delay_seconds=None):
        self.limit = max(1, self.limit // 2)
        self.streak = 0
        self.strikes = min(6, self.strikes + 1)
        if delay_seconds is None:
            delay_seconds = min(300, 15 * 2 ** (self.strikes - 1))
        self.until = max(self.until, time.monotonic() + max(0, delay_seconds))

    def failure(self):
        self.streak = 0

    def success(self):
        if time.monotonic() < self.until:
            return
        self.streak += 1
        if self.streak >= 3:
            self.limit = min(self.cap, self.limit + 1)
            self.streak = self.strikes = 0


def _hard(info):
    signals = (info or {}).get("signals") or ()
    return any(s in signals for s in ("not logged", "unauthorized", "model is not available",
                                      "usage limit", "usage_limit", "quota", "insufficient_quota"))


def throttled(info):
    signals = (info or {}).get("signals") or ()
    return not _hard(info) and any(s in signals for s in (
        "rate limit", "rate_limit", "too many requests", "429", "http 429", "status 429"))


class PhaseLimits:
    """One FIFO per phase. No permits are held across calls or during cooldowns."""
    def __init__(self, parallel, log=print, caps=None):
        self.parallel = Window(parallel).cap
        self.log = log
        self.blocked = None
        self._lock = Condition()
        self._windows = {k: Window(v) for k, v in (caps or {}).items()}
        self._waiting = defaultdict(deque)
        self._running = defaultdict(int)

    def snapshot(self):
        with self._lock:
            now = time.monotonic()
            return {k: dict(cap=w.cap, limit=w.limit, active=self._running[k],
                            queued=len(self._waiting[k]), cooldown=max(0, round(w.until - now, 1)))
                    for k, w in self._windows.items()}

    def _enter(self, phase):
        with self._lock:
            if phase not in self._windows:
                self._windows[phase] = Window(self.parallel)
            window = self._windows[phase]
            queue = self._waiting[phase]
            ticket = object()
            queue.append(ticket)
            try:
                while True:
                    if self.blocked:
                        raise RuntimeError(self.blocked)
                    delay = window.until - time.monotonic()
                    if queue[0] is ticket and delay <= 0 and self._running[phase] < window.limit and (
                            sum(self._running.values()) < self.parallel):
                        self._running[phase] += 1
                        return window
                    self._lock.wait(delay if delay > 0 else None)
            finally:
                queue.remove(ticket)
                self._lock.notify_all()

    def call(self, phase, fn, *, info=None, retries=2):
        """Run one operation. A partial reply always returns to its per-word collector."""
        from codex_client import CodexRateLimit
        for attempt in range(retries + 1):
            window = self._enter(phase)
            start = time.monotonic()
            rate = hard = success = False
            delay = None
            try:
                result = fn()
                row = (info(result) if info else None) or {}
                missing = row.get("missing", [])
                failed = bool(missing or row.get("reason") or row.get("code"))
                hard = failed and _hard(row)
                rate = failed and throttled(row)
                delay = row.get("retry_after")
                success = not failed
                if not rate or attempt == retries or not missing or set(missing) != set(row.get("words", ())):
                    return result
            except CodexRateLimit as exc:
                rate, delay = True, exc.retry_after
                if attempt == retries:
                    raise
            finally:
                with self._lock:
                    self._running[phase] -= 1
                    old = window.limit
                    if hard:
                        self.blocked = "Codex 额度、登录或模型不可用，请检查后续跑"
                    if rate:
                        window.throttle(delay)
                    elif success and start >= window.until:
                        window.success()
                    elif not success:
                        window.failure()
                    new = window.limit
                    pause = max(0, window.until - time.monotonic())
                    self._lock.notify_all()
                if rate:
                    self.log(f"{phase} 遇到限流，并发 {old} → {new}，暂停 {pause:.1f} 秒")
                elif new > old:
                    self.log(f"{phase} 连续成功，并发恢复至 {new}")
