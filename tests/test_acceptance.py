"""An early check can stage a candidate, but cannot settle the batch."""
import json
from unittest import TestCase
from unittest.mock import patch

import batch
import acceptance
import retry_rolling
import rolling
import test_batch
import test_rolling
from phase_limits import PhaseLimits
from test_production import FIX, PASS
from llm import Usage
from word_v4 import read, write


class AcceptanceTests(TestCase):
    cli = test_batch.BatchTests.cli

    def setUp(self):
        test_rolling.RollingTests.setUp(self)
        self.groups = {1: ["test"]}
        self.client.limits = PhaseLimits(20)
        self.enterContext(patch("cli_slots.snapshot", return_value={
            "regular": 19, "final": 0, "active": 19, "capacity": 20, "waiting_regular": 0}))
        self.folder = self.work / "rolling/acceptance"

    def check(self):
        acceptance.watch(self.work, self.groups, self.client, self.db)
        self.assertFalse((self.work / "release/closure.json").exists())
        self.assertFalse((self.work / "release/final").exists())
        return read(self.folder / "progress.json")

    def test_replay_does_not_buy_a_second_review(self):
        replies = [({"test": json.dumps(v)}, {}, Usage()) for v in (FIX, PASS)]
        with patch("oxford3000_batch.group_cli.delegate_prompts", side_effect=replies) as send:
            rolling.watch(self.work, self.groups, self.client, 1, self.db, None)
            self.assertEqual(self.check()["groups"], 1)
            self.assertEqual(self.check()["passed"], 1)
            self.assertEqual(send.call_count, 2)
            self.client.invoke.assert_called_once()
        self.assertTrue((self.folder / "staged/stamps/test.json").exists())

    def test_retry_must_finish_before_acceptance(self):
        with patch.object(self.client, "invoke", return_value=("{}", set())):
            rolling.watch(self.work, self.groups, self.client, 1, self.db, None)
            retry_rolling.watch(self.work, self.groups, self.client, 1, self.db)
        retry = self.work / "rolling/retry/results/test.json"
        receipt = read(retry)
        self.assertTrue(receipt["failed"])
        replies = [({"test": json.dumps(v)}, {}, Usage()) for v in (FIX, PASS)]
        with patch("oxford3000_batch.group_cli.delegate_prompts", side_effect=replies) as send:
            self.assertEqual(self.check()["passed"], 1)
            self.assertEqual(send.call_count, 2)
        self.assertEqual(receipt, read(retry))
        with patch("rolling.process_group", side_effect=AssertionError("duplicate review")):
            self.assertEqual(self.check()["passed"], 1)
        with patch("production.make_client", return_value=self.client):
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 0)
        self.assertEqual(read(self.work / "release/closure.json")["state"], "closed")

    def test_failed_check_stays_pending_and_restart_does_not_loop(self):
        self.client.invoke.return_value = ("{}", set())
        rolling.watch(self.work, self.groups, self.client, 1, self.db, None)
        retry_rolling.watch(self.work, self.groups, self.client, 1, self.db)
        self.assertEqual(self.check()["pending"], ["test"])
        self.assertEqual(self.check()["passed"], 0)
        self.assertEqual(self.client.invoke.call_count, 3)

    def test_finish_retries_cache_miss_after_local_replay_without_new_search(self):
        import followup
        replies = [({"test": json.dumps(v)}, {}, Usage()) for v in (FIX, PASS)]
        with patch("oxford3000_batch.group_cli.delegate_prompts", side_effect=replies):
            rolling.watch(self.work, self.groups, self.client, 1, self.db, None)
        lookup = followup._find_cached_accepted
        calls = []

        def appear_on_retry(*args):
            calls.append(True)
            return lookup(*args) if len(calls) > 1 else None

        with patch("production.make_client", return_value=self.client), \
                patch("followup._find_cached_accepted", side_effect=appear_on_retry):
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 0)
        self.assertEqual(len(calls), 2)
        self.client.invoke.assert_called_once()
        self.assertFalse(hasattr(self.client, "replay_only"))

    def test_queue_at_least_two_reviews_even_when_saturated(self):
        slots = dict(capacity=20, regular=18, waiting_regular=0)
        self.assertEqual(acceptance.budget(slots, 0), 2)
        self.assertEqual(acceptance.budget(slots, 2), 0)
        self.assertEqual(acceptance.budget(dict(slots, regular=4), 2), 14)
        self.assertEqual(acceptance.budget(dict(slots, waiting_regular=3), 1), 1)
        self.assertEqual(acceptance.budget(dict(slots, regular=20, waiting_regular=9), 0), 2)
        self.assertEqual(acceptance.budget(dict(slots, regular=20, waiting_regular=9), 2), 0)
        self.assertEqual(acceptance.budget(dict(slots, regular=0), 0), 20)
