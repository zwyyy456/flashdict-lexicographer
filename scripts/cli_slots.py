"""Share a CLI budget across processes, lending idle slots to later batches."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time


_pool = None
_SHARED = "FLASHDICT_CLI_SHARED_POOL"
_ORDER = ("regular", "guest_regular", "final", "guest_final")


def final_floor(capacity):
    # Keep one upstream slot in small pools, including single-slot test runs.
    return min(2, capacity - 1)


def _claim(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


class Quota:
    """A cooldown belongs to the entire pool. Only its probe can reopen it."""
    def __init__(self, pool=None):
        self.pool = pool
        self.probe = None
        self.state = None
        if pool:
            self.path = pool.folder / "quota.json"

    def read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else None

    def ready(self):
        # Called under the same guard as permit allocation.
        self.state = self.read()
        if not self.state:
            return True
        if self.state["until"] > time.time():
            return False
        self.probe = (self.pool.folder / "quota-probe.lock").open("a")
        if _claim(self.probe):
            return True
        self.release()
        return False

    def release(self):
        if self.probe:
            self.probe.close()
            self.probe = None

    def pause(self, delay):
        if not self.pool:
            return False
        with self.pool.guard():
            old = self.read() or {}
            strikes = min(5, old.get("strikes", 0) + int(bool(self.probe) or not old))
            seconds = max(1, delay) if delay is not None else min(3600, 300 * 2 ** (strikes - 1))
            until = max(old.get("until", 0), time.time() + seconds)
            with NamedTemporaryFile("w", dir=self.pool.folder, delete=False) as tmp:
                json.dump(dict(until=until, strikes=strikes), tmp)
            Path(tmp.name).replace(self.path)
        return True

    def success(self):
        if self.probe:
            with self.pool.guard():
                if self.read() == self.state:
                    self.path.unlink()


class _Pool:
    def __init__(self, work, total, final, *, guest=False):
        if type(total) is not int or total < 1:
            raise ValueError("共享并发上限必须是正整数")
        self.folder = Path(work) / ".cli_slots"
        if guest:
            capacity = self.folder / "capacity"
            if not capacity.is_file() or capacity.read_text() != str(total):
                raise ValueError(f"找不到可复用的 {total} 路并发池：{self.folder}")
        else:
            self.folder.mkdir(parents=True, exist_ok=True)
        self.total = total
        self.role = "final" if final else "regular"
        self.ticket = ("guest_" if guest else "") + self.role
        self.base = total
        self.held = 0
        self.loans = []
        with self.guard():
            capacity = self.folder / "capacity"
            if capacity.exists() and capacity.read_text() != str(total):
                raise ValueError("同一批次的共享并发上限必须一致")
            if not capacity.exists():
                capacity.write_text(str(total))
        self.paths = [self.folder / f"{i:03}.lock" for i in range(total)]

    @contextmanager
    def guard(self):
        # Only serialize allocation and accounting. No model call holds this lock.
        with (self.folder / "guard").open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            yield

    def waiters(self, role):
        for path in self.folder.glob(f"waiting-{role}-*"):
            with path.open("r") as file:
                if _claim(file):
                    # A dead process cannot leave priority claims behind.
                    path.unlink()
                else:
                    yield path

    def waiting(self, role):
        return sum(1 for _ in self.waiters(role))

    def marker(self, role):
        file = NamedTemporaryFile(dir=self.folder, prefix=f"waiting-{role}-")
        fcntl.flock(file, fcntl.LOCK_EX)
        return file

    def usage(self):
        # Called under guard. No other process can acquire or release a permit
        # between the scan and our claim.
        counts = dict(regular=0, final=0)
        free = []
        for path in self.paths:
            with path.open("a+") as file:
                if _claim(file):
                    free.append(path)
                else:
                    file.seek(0)
                    counts[file.read()] += 1
        return counts, free

    def reserve(self, ticket=None):
        counts, free = self.usage()
        if not free:
            return None
        waiting = {role: list(self.waiters(role)) for role in _ORDER}
        finals = waiting["final"] + waiting["guest_final"]
        deficit = max(0, final_floor(self.total) - counts["final"])
        if self.role == "final":
            # Share the floor across batches. Oldest requests go first, even
            # when a busy batch immediately queues the next phase of a word.
            regular = len(waiting["regular"]) + len(waiting["guest_regular"])
            available = min(len(free), max(deficit, len(free) - regular))
            if available == 0:
                return None
            if len(finals) >= available:
                finals.sort(key=lambda p: (p.stat().st_mtime_ns, p.name))
                if ticket is None or Path(ticket.name) not in finals[:available]:
                    return None
        else:
            if self.held >= self.base and any(waiting.values()):
                return None
            if self.ticket == "guest_regular" and waiting["regular"]:
                return None
            available = len(free) - min(deficit, len(finals))
            if available <= 0:
                return None
            # A new retry must not repeatedly win the race against a queued
            # supplement or a different batch waiting in the same class.
            regular = waiting[self.ticket]
            if len(regular) >= available:
                regular.sort(key=lambda p: (p.stat().st_mtime_ns, p.name))
                if ticket is None or Path(ticket.name) not in regular[:available]:
                    return None
        file = free[0].open("a+")
        if not _claim(file):
            file.close()
            return None
        file.truncate(0)
        file.write(self.role)
        file.flush()
        return file

    @contextmanager
    def acquire(self):
        ticket = permit = None
        quota = Quota(self)
        try:
            while True:
                with self.guard():
                    permit = self.reserve(ticket) if quota.ready() else None
                    if permit is not None:
                        # Loans belong to the process, independent of which call
                        # finishes first. Old workers still see regular permits.
                        self.held += 1
                        if self.held > self.base:
                            self.loans.append(self.marker("loan"))
                        if ticket:
                            ticket.close()
                            ticket = None
                        break
                    quota.release()
                    # A speculative call must never queue ahead of actual work.
                    if self.held >= self.base and ticket:
                        ticket.close()
                        ticket = None
                    elif self.held < self.base and ticket is None:
                        ticket = self.marker(self.ticket)
                delay = (quota.state or {}).get("until", 0) - time.time()
                time.sleep(min(5, max(0.1, delay)))
            yield quota
        finally:
            quota.release()
            if ticket or permit:
                with self.guard():
                    if ticket:
                        ticket.close()
                    if permit:
                        if self.loans:
                            self.loans.pop().close()
                        self.held -= 1
                        permit.close()

    def snapshot(self):
        with self.guard():
            counts, free = self.usage()
            active = self.total - len(free)
            borrowed = self.waiting("loan")
            if borrowed:
                counts["borrowed"] = borrowed
            waiting = {role: self.waiting(role) for role in _ORDER}
            quota = Quota(self).read()
            if quota:
                counts["quota_resume_at"] = quota["until"]
            if self.base < self.total:
                queued = sum(waiting.values())
                target = max(self.base, self.held + self.total - active - queued)
                counts.update(main=self.held, base=self.base, target=target, queued=queued)
            return dict(capacity=self.total, active=active, available=self.total - active,
                        waiting_regular=waiting["regular"] + waiting["guest_regular"],
                        waiting_final=waiting["final"] + waiting["guest_final"],
                        **counts)


def configure(work, total=20, *, final=False, share_with=None):
    """Scope the inherited pool to one production directory, including its workers."""
    global _pool
    work = Path(work).resolve()
    owner = None
    if share_with is not None:
        owner = (Path(share_with) / "production").resolve()
    elif _SHARED in os.environ:
        requester, shared = json.loads(os.environ[_SHARED])
        if requester == str(work):
            owner = Path(shared)
    if owner == work:
        raise ValueError("共享目标必须为另一批次")
    _pool = _Pool(owner or work, total, final, guest=owner is not None)
    if share_with is not None:
        os.environ[_SHARED] = json.dumps([str(work), str(owner)])


def snapshot():
    return _pool.snapshot() if _pool else {}


@contextmanager
def elastic_main(base):
    """Only the main group dispatcher may borrow. Restore normal priority for finish."""
    pool = _pool
    if not 1 <= base < pool.total or pool.role != "regular":
        raise ValueError("无效的主编纂基础额度")
    pool.base = base
    try:
        yield
    finally:
        pool.base = pool.total


@contextmanager
def slot(*, final=False):
    pool = _pool
    if pool is None:
        yield Quota()
    else:
        # A mixed finish process may run independent checks alongside editors.
        # Do not change the role of any other thread or create another budget.
        if final and pool.role != "final":
            pool = _Pool(pool.folder.parent, pool.total, True, guest=pool.ticket.startswith("guest_"))
        with pool.acquire() as quota:
            yield quota
