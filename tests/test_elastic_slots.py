"""Exercise the real file-lock priorities without calling Codex."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import tempfile
from threading import Event
import time
from unittest import TestCase
from unittest.mock import patch

import batch
import acceptance
import cli_slots


class ElasticTests(TestCase):
    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.owner = cli_slots._Pool(work, 20, False)
        self.main = cli_slots._Pool(work, 20, False, guest=True)
        self.final = cli_slots._Pool(work, 20, True, guest=True)
        self.enterContext(patch.object(cli_slots, "_pool", self.main))

    def test_full_pool_returns_next_permit_then_expands(self):
        with cli_slots.elastic_main(6), ExitStack() as held:
            calls = [held.enter_context(ExitStack()) for _ in range(20)]
            for stack in calls:
                stack.enter_context(cli_slots.slot())
            state = self.final.snapshot()
            self.assertEqual((state["active"], state["borrowed"]), (20, 14))
            self.assertEqual(acceptance.budget(state, 0), 14)
            entered, release = Event(), Event()

            def verify():
                with self.final.acquire():
                    entered.set()
                    self.assertTrue(release.wait(5))

            with ThreadPoolExecutor(1) as workers:
                job = workers.submit(verify)
                try:
                    for _ in range(200):
                        if cli_slots.snapshot()["waiting_final"]:
                            break
                        time.sleep(.01)
                    self.assertEqual(cli_slots.snapshot()["target"], 19)
                    self.assertFalse(entered.is_set())
                    calls[0].close()  # Even a base call can return a loan.
                    self.assertTrue(entered.wait(3))
                    state = cli_slots.snapshot()
                    self.assertEqual((state["active"], state["main"], state["borrowed"]), (20, 19, 13))
                finally:
                    release.set()
                job.result()
            self.assertEqual(cli_slots.snapshot()["target"], 20)
        self.assertEqual(self.owner.snapshot()["active"], 0)
        self.assertNotIn("borrowed", self.owner.snapshot())
        self.assertNotIn("target", cli_slots.snapshot())

    def test_no_extra_main_permit_ahead_of_any_queue(self):
        with cli_slots.elastic_main(6), ExitStack() as held:
            for _ in range(6):
                held.enter_context(cli_slots.slot())
            for role in cli_slots._ORDER:
                with self.subTest(role=role), self.owner.guard(), self.owner.marker(role):
                    self.assertIsNone(self.main.reserve())
            with self.owner.acquire(), self.final.acquire():
                self.assertEqual(cli_slots.snapshot()["target"], 18)
            with cli_slots.slot():
                self.assertEqual(cli_slots.snapshot()["borrowed"], 1)
