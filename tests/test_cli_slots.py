"""The batch CLI budget must work across independent interpreters and worker threads."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import time
from unittest import TestCase
from unittest.mock import patch

import batch
import cli_slots
from codex_client import CodexClient
from llm import Settings, Usage
from oxford3000_batch import group_cli


CHILD = """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import cli_slots
work = Path(sys.argv[2])
cli_slots.configure(work, 1, final=sys.argv[3] == "final")
with cli_slots.slot():
    (work / sys.argv[4]).touch()
    sys.stdin.readline()
"""


class SlotTests(TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(cli_slots, "_pool", None))

    def child(self, name, role):
        process = subprocess.Popen([sys.executable, "-B", "-c", CHILD,
                                    str(Path(cli_slots.__file__).parent), str(self.work), role, name],
                                   stdin=subprocess.PIPE)
        def close():
            process.stdin.close()
            process.wait(timeout=4)
        self.addCleanup(close)
        return process

    def until(self, check):
        deadline = time.monotonic() + 6
        while not check():
            if time.monotonic() >= deadline:
                self.fail(str(cli_slots.snapshot()))
            time.sleep(.02)

    def test_disabled_and_cross_thread_accounting(self):
        with cli_slots.slot():
            self.assertEqual(cli_slots.snapshot(), {})
        self.assertFalse((self.work / ".cli_slots").exists())
        cli_slots.configure(self.work, 2, final=True)
        held, release = Barrier(3), Barrier(3)
        def worker():
            with cli_slots.slot():
                held.wait(timeout=3)
                release.wait(timeout=3)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(worker) for _ in range(2)]
            held.wait(timeout=3)
            state = cli_slots.snapshot()
            release.wait(timeout=3)
            self.assertEqual(state, dict(capacity=2, active=2, available=0, final=2, regular=0,
                                         waiting_regular=0, waiting_final=0))
            for job in jobs:
                job.result()
        self.assertEqual(cli_slots.snapshot()["available"], 2)
        with self.assertRaises(ValueError):
            cli_slots.configure(self.work, 3)

    def test_mixed_finish_uses_one_budget_and_only_checks_take_final_slots(self):
        cli_slots.configure(self.work, 3)
        with cli_slots.slot():
            with cli_slots.slot(final=True):
                with cli_slots.slot():
                    s = cli_slots.snapshot()
                    self.assertEqual((s["active"], s["regular"], s["final"]), (3, 2, 1))
            self.assertEqual(cli_slots.snapshot()["final"], 0)
        self.assertEqual(cli_slots.snapshot()["available"], 3)

    def test_regular_precedes_waiting_final_and_crashed_holder_releases(self):
        cli_slots.configure(self.work, 1, final=True)
        with cli_slots.slot():
            final = self.child("borrower", "final")
            self.until(lambda: cli_slots.snapshot()["waiting_final"] == 1)
            regular = self.child("primary", "regular")
            self.until(lambda: cli_slots.snapshot()["waiting_regular"] == 1)
        self.until(lambda: (self.work / "primary").exists())
        self.assertFalse((self.work / "borrower").exists())
        self.assertEqual(cli_slots.snapshot()["regular"], 1)
        regular.kill()
        regular.wait(timeout=3)
        self.until(lambda: (self.work / "borrower").exists())
        self.assertEqual(cli_slots.snapshot()["final"], 1)
        final.stdin.close()
        self.assertEqual(final.wait(timeout=3), 0)
        self.assertEqual(cli_slots.snapshot()["active"], 0)

    def test_queued_regular_task_precedes_a_new_retry(self):
        pool = cli_slots._Pool(self.work, 1, False)
        with pool.guard(), pool.marker("regular") as ticket:
            self.assertIsNone(pool.reserve())
            with pool.reserve(ticket) as permit:
                self.assertIsNotNone(permit)

    def test_dead_waiter_does_not_prevent_borrowing(self):
        cli_slots.configure(self.work, 1, final=True)
        with cli_slots.slot():
            waiting = self.child("gone", "regular")
            self.until(lambda: cli_slots.snapshot()["waiting_regular"] == 1)
            waiting.kill()
            waiting.wait(timeout=3)
            self.assertEqual(cli_slots.snapshot()["waiting_regular"], 0)
        with cli_slots.slot():
            self.assertEqual(cli_slots.snapshot()["active"], 1)

    def test_transport_slots_cover_only_exec_and_release_on_error(self):
        cli_slots.configure(self.work, 1)
        cfg = Settings(model="test", network_retries=0)
        seen = []
        def call(cmd, **kwargs):
            seen.append((cmd[1], cli_slots.snapshot()["regular"]))
            if cmd[1] == "login":
                return subprocess.CompletedProcess(cmd, 0, "Logged in using ChatGPT", "")
            raise subprocess.TimeoutExpired(cmd, 1)
        with patch("codex_client.shutil.which", return_value="/fake/codex"), \
                patch("subprocess.run", side_effect=call):
            client = CodexClient(cfg)
            with self.assertRaises(RuntimeError):
                client.invoke("query", Usage(), search=True)
            self.assertEqual(cli_slots.snapshot()["active"], 0)
            group_cli.delegate_prompts(1, "edit", cfg, {"word": "prompt"})
            self.assertEqual(cli_slots.snapshot()["active"], 0)
        self.assertEqual(seen, [("login", 0), ("exec", 1), ("exec", 1)])
