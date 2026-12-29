"""An overlapping batch borrows permits without joining the earlier batch's queues."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

import batch
import cli_slots
from codex_client import environment


class SharedSlotTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.owner = root / "first/production"
        self.guest = root / "next/production"
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(cli_slots._SHARED, None)
        self.enterContext(patch.object(cli_slots, "_pool", None))

    def test_validation_does_not_create_another_pool(self):
        with self.assertRaises(ValueError):
            cli_slots.configure(self.guest, share_with=self.owner.parent)
        self.assertFalse(self.owner.exists())
        with self.assertRaises(ValueError):
            cli_slots.configure(self.guest, share_with=self.guest.parent)
        cli_slots.configure(self.owner, 8)
        with self.assertRaises(ValueError):
            cli_slots.configure(self.guest, share_with=self.owner.parent)
        self.assertNotIn(cli_slots._SHARED, os.environ)
        self.assertFalse(self.guest.exists())

    def test_inherited_across_workers_for_this_batch_only(self):
        cli_slots.configure(self.owner)
        owner = cli_slots._pool
        cli_slots.configure(self.guest, share_with=self.owner.parent)
        child = """
import sys
sys.path.insert(0, sys.argv[1])
import cli_slots
cli_slots.configure(sys.argv[2], final=True)
with cli_slots.slot():
    print(cli_slots.snapshot()['active'], flush=True)
    sys.stdin.readline()
"""
        with cli_slots.slot(), subprocess.Popen(
                [sys.executable, "-B", "-c", child, str(Path(cli_slots.__file__).parent), str(self.guest)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=environment()) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), "2")
                self.assertEqual(owner.snapshot()["regular"], 1)
                self.assertEqual(owner.snapshot()["final"], 1)
                self.assertFalse((self.guest / ".cli_slots").exists())
            finally:
                proc.stdin.close()
                proc.wait(timeout=4)
        cli_slots.configure(self.guest.parent.parent / "third/production")
        with cli_slots.slot():
            self.assertEqual(cli_slots.snapshot()["regular"], 1)
            self.assertEqual(owner.snapshot()["active"], 0)

    def test_guest_waiters_never_block_the_owner(self):
        cli_slots.configure(self.owner)
        owner = cli_slots._pool
        cli_slots.configure(self.owner, final=True)
        owner_final = cli_slots._pool
        cli_slots.configure(self.guest, share_with=self.owner.parent)
        guest = cli_slots._pool
        cli_slots.configure(self.guest, final=True)
        guest_final = cli_slots._pool
        ordered = [owner, owner_final, guest, guest_final]
        for i, pending in enumerate(ordered):
            with self.subTest(pending=pending.ticket), owner.guard():
                with tempfile.NamedTemporaryFile(dir=owner.folder, prefix=f"waiting-{pending.ticket}-") as file:
                    self.assertTrue(cli_slots._claim(file))
                    for j, pool in enumerate(ordered):
                        permit = pool.reserve()
                        if j > i:
                            self.assertIsNone(permit)
                        else:
                            self.assertIsNotNone(permit)
                            permit.close()
        with guest_final.acquire():
            self.assertEqual(owner.snapshot()["final"], 1)
