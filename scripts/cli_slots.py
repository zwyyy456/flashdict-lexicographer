"""Share one batch's CLI budget across processes, lending idle slots to final checks."""
from contextlib import contextmanager
import fcntl
from pathlib import Path
from tempfile import NamedTemporaryFile
import time


_pool = None


def _claim(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


class _Pool:
    def __init__(self, work, total, final):
        if type(total) is not int or total < 1:
            raise ValueError("共享并发上限必须是正整数")
        self.folder = Path(work) / ".cli_slots"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.total = total
        self.role = "final" if final else "regular"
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

    def reserve(self):
        if self.role == "final" and self.waiting("regular"):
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
                        if ticket:
                            ticket.close()
                            ticket = None
                        break
                    if ticket is None:
                        ticket = NamedTemporaryFile(dir=self.folder, prefix=f"waiting-{self.role}-")
                        fcntl.flock(ticket, fcntl.LOCK_EX)
                time.sleep(0.1)
            yield
        finally:
            if ticket or permit:
                with self.guard():
                    if ticket:
                        ticket.close()
                    if permit:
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
            return dict(capacity=self.total, active=active, available=self.total - active,
                        waiting_regular=self.waiting("regular"), waiting_final=self.waiting("final"),
                        **counts)


def configure(work, total=20, *, final=False):
    """Call once at startup in each participating process, with the same work directory."""
    global _pool
    _pool = _Pool(work, total, final)


def snapshot():
    return _pool.snapshot() if _pool else {}


@contextmanager
def slot():
    if _pool is None:
        yield
    else:
        with _pool.acquire():
            yield
