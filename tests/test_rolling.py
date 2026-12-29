"""Early work is isolated, evidence-bound, and reusable by the release process."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import batch
import test_batch as fixture
import rolling
from llm import Settings, Usage
from test_production import FIX, PASS, URL, initial
from word_v4 import read, write


class RollingTests(TestCase):
    cli = fixture.BatchTests.cli

    def setUp(self):
        fixture.BatchTests.setUp(self)
        self.db = self.work
        self.work = self.db / "production"
        self.opts[1] = str(self.work)
        self.http.side_effect = initial()
        for stage in ("build", "audit", "edit", "recheck", "finalize"):
            self.cli(stage, "test")
        write(self.db / "words.txt", "test\n")
        self.client = SimpleNamespace(backend="codex-cli", blocked=None,
                                      settings=Settings(model="gpt-6.2-sol", reasoning_effort="high"))
        self.client.invoke = Mock(return_value=(json.dumps({"1": [
            dict(url=URL, text="to try"), dict(url=URL+"-unvisited", text="irrelevant")]}), {URL}))

    def test_reuse_after_ledger_renumbering(self):
        original = read(self.work / "final/editorial/test.json")
        cases, links = rolling.inspect_group(self.work, 1, ["test"])
        self.assertEqual(links, [])
        self.assertFalse((self.work / "reports/queue.tsv").exists())
        task = {"Q132": cases["test"]["Q001"]}
        jobs = {"test": rolling.prepare_word(self.work, self.work, "test", task)}
        self.assertEqual(rolling.research(self.work, 1, jobs, self.client), (1, 1))
        with patch("oxford3000_batch.group_cli.delegate_prompts",
                   side_effect=[({"test": json.dumps(answer)}, {}, Usage()) for answer in (FIX, PASS)]) as send:
            results, failures = rolling.revise(self.work, 1, jobs, self.client.settings, self.db)
            self.assertEqual(failures, {})
            self.assertEqual([c.args[1] for c in send.call_args_list], ["修订", "验收"])
            self.assertEqual(results["test"][3], {"Q132": [dict(url=URL, text="to try")]})
            rolling.watch(self.work, {1: ["test"]}, self.client, 2, self.db, None)
            self.assertEqual(send.call_count, 2)
            self.client.invoke.assert_called_once()
        self.assertEqual(read(self.work / "rolling/progress.json")["accepted"], 1)
        self.assertEqual(read(self.work / "final/editorial/test.json"), original)
        self.assertFalse((self.work / "release/final").exists())
        with patch("production.make_client", return_value=self.client):
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 0)
        receipt = read(self.work / "release/closure.json")
        self.assertEqual(receipt["outcomes"], {"已修订": 1})
        self.assertEqual(receipt["state"], "closed")

    def test_missing_evidence_not_accepted(self):
        self.client.invoke.return_value = (json.dumps({"1": [dict(url=URL, text="guess")]}), set())
        with patch("oxford3000_batch.group_cli.delegate_prompts") as send:
            rolling.watch(self.work, {1: ["test"]}, self.client, 2, self.db, None)
            send.assert_not_called()
        result = read(self.work / "rolling/results/001.json")
        self.assertIn("test", result["failed"])
        self.assertFalse(result["accepted"])
        self.assertFalse((self.work / "release/closure.json").exists())

    def test_excludes_unfinished_groups_and_original_targets(self):
        write(self.db / "words.txt", "test\nlater\n")
        links = [("test", "Q001", "later", "why", "proof"), ("test", "Q002", "new", "why", "proof")]
        with patch.object(rolling, "inspect_group", return_value=({}, links)) as inspect, \
                patch.object(rolling, "process_extras", return_value=dict(targets=[], accepted=["new"])) as extra:
            rolling.watch(self.work, {1: ["test"], 2: ["later"]}, self.client, 2, self.db, None)
            inspect.assert_called_once_with(self.work, 1, ["test"])
            extra.assert_called_once()
            self.assertEqual(extra.call_args.args[2], {"new": [links[1]]})
