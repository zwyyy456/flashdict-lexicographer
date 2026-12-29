"""Staged acceptance reuses valid work, never the old case IDs or a stale product."""
from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import batch
import production
import rolling
import test_batch as fixture
import test_rolling
from review_queue import digest
from test_production import FIX, PASS, URL
from word_v4 import read, write


class FinalReplayTests(TestCase):
    cli = fixture.BatchTests.cli

    def setUp(self):
        test_rolling.RollingTests.setUp(self)
        self.folder = self.work / "rolling/acceptance"
        self.staged = self.folder / "staged"
        self.dest = self.work / "release/final"
        cases, _ = rolling.inspect_group(self.work, 1, ["test"])
        self.cases = {"Q132": cases["test"]["Q001"]}
        self.client.search = Mock(return_value=[dict(url=URL, text="to try")])
        self.client.complete = Mock(side_effect=[json.dumps(FIX), json.dumps(PASS)])

    def stage(self):
        outcome, version, proof, cost, err = production.check_word(
            self.work, self.staged, self.work, "test", self.cases, self.db, self.client)
        self.assertIsNone(err)
        self.assertEqual(set(outcome[0]), {"Q132"})
        self.assertEqual(digest(production.verified(self.staged, "test.json", proof=proof)), version)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.work / "release/closure.json").exists())
        self.client.search.side_effect = AssertionError("must use validated evidence")
        self.client.complete.side_effect = AssertionError("must use accepted plan")

    def test_replay_renumbers_and_rechecks_evidence_at_full_concurrency(self):
        self.stage()
        write(self.folder / "plan.json", dict(words=digest(["test"]), parallel=20))
        with patch("production.make_client", return_value=self.client) as create, \
                patch("production.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pool, \
                patch("production.publish", side_effect=AssertionError("valid staged preview should be reused")):
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 0)
        pool.assert_called_once_with(max_workers=20)
        self.assertEqual(create.call_args.args[1].concurrency, 20)
        self.assertEqual(self.client.complete.call_count, 2)
        self.client.search.assert_called_once()
        self.assertEqual(set(read(self.dest / "reports/test.json")["verification"]), {"Q001"})
        manifest = read(self.work / "release/closure.json")
        self.assertEqual(manifest["state"], "closed")
        self.assertEqual(manifest["outcomes"], {"已修订": 1})
        self.assertEqual(production.verified(self.dest, "test.json", proof=manifest["proofs"]["test.json"]),
                         read(self.staged / "dictionary/test.json"))

    def test_rebuilds_stale_preview_and_ignores_edited_staged_files(self):
        self.stage()
        write(self.staged / "preview/test.html", "<script>unverified</script>")
        write(self.staged / "dictionary/test.json", {})
        write(self.staged / "reports/test.json", {})
        with patch("production.publish", wraps=production.publish) as render:
            result = production.check_word(self.work, self.dest, self.work, "test",
                                           self.cases, self.db, self.client)
        self.assertIsNone(result[-1])
        render.assert_called_once()
        self.assertNotIn("unverified", (self.dest / "preview/test.html").read_text())

    def test_corrupt_evidence_blocks_even_after_staging(self):
        self.stage()
        note, = (self.work / "release/jobs/test/search").glob("*.json")
        write(note, dict(read(note), notes=[dict(url=URL, text="edited")]))
        with patch("production.make_client", return_value=self.client):
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 1)
        self.assertEqual(read(self.work / "release/closure.json")["state"], "pending")

    def test_admission_is_scoped_and_bounded(self):
        for words, n in ((["test"], 21), (["test"], 0), (["test"], True), (["other"], 20)):
            write(self.folder / "plan.json", dict(words=digest(words), parallel=n))
            with self.assertRaises(SystemExit):
                batch.main(["finish", "test", "--codex", *self.opts])
        self.assertFalse((self.work / "release/closure.json").exists())
        self.stage()
        write(self.folder / "plan.json", dict(words=digest(["test"]), parallel=20))
        with patch("production.make_client", return_value=self.client) as create:
            self.assertEqual(batch.main(["finish", "test", "--codex", "--concurrency", "2", *self.opts]), 0)
        self.assertEqual(create.call_args.args[1].concurrency, 2)
