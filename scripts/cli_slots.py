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
_ORDER = ("regular", "final", "guest_regular", "guest_final")


def _claim(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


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
        # Existing workers read only regular/final in the numbered files. Guest
        # waiters need distinct names so they cannot block the owner's final pass.
        self.ticket = ("guest_" if guest else "") + self.role
        self.before = _ORDER[:_ORDER.index(self.ticket)]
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

    def waiting(self, role):
        count = 0
        for path in self.folder.glob(f"waiting-{role}-*"):
            with path.open("r") as file:
                if _claim(file):
                    # A dead process cannot leave priority claims behind.
                    path.unlink()
                else:
                    count += 1
        return count

    def marker(self, role):
        file = NamedTemporaryFile(dir=self.folder, prefix=f"waiting-{role}-")
        fcntl.flock(file, fcntl.LOCK_EX)
        return file

    def reserve(self):
        priority = _ORDER if self.held >= self.base else self.before
        if any(self.waiting(role) for role in priority):
            return None
        for path in self.paths:
            file = path.open("a+")
            if _claim(file):
                file.truncate(0)
                file.write(self.role)
                file.flush()
                return file
            file.close()
        return None

    @contextmanager
    def acquire(self):
        ticket = permit = None
        try:
            while True:
                with self.guard():
                    permit = self.reserve()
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
                    # A speculative call must never queue ahead of actual work.
                    if self.held >= self.base and ticket:
                        ticket.close()
                        ticket = None
                    elif self.held < self.base and ticket is None:
                        ticket = self.marker(self.ticket)
                time.sleep(0.1)
            yield
        finally:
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
            counts = dict(regular=0, final=0)
            for path in self.paths:
                with path.open("a+") as file:
                    if not _claim(file):
                        file.seek(0)
                        counts[file.read()] += 1
            active = sum(counts.values())
            guest = self.ticket != self.role
            borrowed = self.waiting("loan")
            if borrowed:
                counts["borrowed"] = borrowed
            waiting = {role: self.waiting(role) for role in _ORDER}
            if self.base < self.total:
                queued = sum(waiting.values())
                target = max(self.base, self.held + self.total - active - queued)
                counts.update(main=self.held, base=self.base, target=target, queued=queued)
            return dict(capacity=self.total, active=active, available=self.total - active,
                        waiting_regular=waiting["regular"] + (waiting["guest_regular"] if guest else 0),
                        waiting_final=waiting["final"] + (waiting["guest_final"] if guest else 0),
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
def slot():
    if _pool is None:
        yield
    else:
        with _pool.acquire():
            yield
