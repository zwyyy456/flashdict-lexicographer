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

    def test_direct_edit_keeps_a_separate_delegated_review_and_can_replay(self):
        from acceptance import Replay
        from production import check_word
        reviewer = self.client.settings
        self.client.settings = Settings(model="gpt-6.2-sol", reasoning_effort="medium")
        self.client.check_settings = reviewer
        cases, _ = rolling.inspect_group(self.work, 1, ["test"])
        with patch("oxford3000_batch.group_cli.delegate_prompts",
                   side_effect=[({"test": json.dumps(answer)}, {}, Usage()) for answer in (FIX, PASS)]) as send:
            result = rolling.process_group(self.work, 1, cases, {"test": self.work}, self.client,
                                           self.db, delegate=False)
            self.assertEqual(result["accepted"], ["test"])
            self.assertEqual([(c.args[1], c.args[2].reasoning_effort, c.kwargs.get("delegate", True))
                              for c in send.call_args_list], [("修订", "medium", False), ("验收", "high", True)])
            _, _, _, cost, err = check_word(self.work, self.work / "release/final", self.work,
                                             "test", cases["test"], self.db, Replay(reviewer))
            self.assertIsNone(err)
            self.assertEqual(cost.requests, 0)
            self.assertEqual(send.call_count, 2)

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

    def test_tail_supplements_borrow_idle_workers_without_duplicate_words(self):
        from threading import Barrier
        targets = [f"extra{i}" for i in range(12)]
        links = [("test", f"Q{i}", word, "why", "proof") for i, word in enumerate(targets)]
        barrier = Barrier(3)
        def compile_group(work, group, incoming, *args):
            barrier.wait(timeout=3)
            return dict(accepted=list(incoming), failed={}, targets=[])
        with patch.object(rolling, "inspect_group", return_value=({}, links + links[:1])), \
                patch.object(rolling, "process_group", return_value=dict(targets=[], accepted=[], failed={})), \
                patch.object(rolling, "process_extras", side_effect=compile_group) as dispatch:
            rolling.watch(self.work, {1: ["test"]}, self.client, 3, self.db, None)
        groups = [list(c.args[2]) for c in dispatch.call_args_list]
        self.assertEqual([len(g) for g in groups], [4, 4, 4])
        self.assertCountEqual(sum(groups, []), targets)
        self.assertEqual(read(self.work / "rolling/progress.json")["accepted"], 12)

    def test_concurrent_retry_once_with_blind_check_and_final_reuse(self):
        import retry_rolling as retry
        groups = {1: ["test"]}
        with patch.object(self.client, "invoke", return_value=("{}", set())):
            rolling.watch(self.work, groups, self.client, 2, self.db, None)
        path = self.work / "rolling/results/001.json"
        original = read(path)
        reason = original["failed"]["test"]
        with patch("oxford3000_batch.group_cli.delegate_prompts",
                   side_effect=[({"test": json.dumps(answer)}, {}, Usage()) for answer in (FIX, PASS)]) as send:
            retry.watch(self.work, groups, self.client, 3, self.db)
            retry.watch(self.work, groups, self.client, 3, self.db)
            self.assertEqual(send.call_count, 2)
            self.assertIn(reason, send.call_args_list[0].args[3]["test"])
            self.assertNotIn(reason, send.call_args_list[1].args[3]["test"])
        self.client.invoke.assert_called_once()
        self.assertIn(reason, self.client.invoke.call_args.args[0])
        self.assertEqual(read(path), original)
        self.assertEqual(read(self.work / "rolling/retry/progress.json")["passed"], ["test"])
        with patch("production.make_client", return_value=self.client):
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 0)
        self.assertEqual(read(self.work / "release/closure.json")["state"], "closed")
        with self.assertRaises(ValueError):
            retry.watch(self.work, groups, self.client, 3, self.db)

    def test_retry_missing_evidence_keeps_pending(self):
        import retry_rolling as retry
        groups = {1: ["test"]}
        self.client.invoke.return_value = ("{}", set())
        with patch("oxford3000_batch.group_cli.delegate_prompts") as send:
            rolling.watch(self.work, groups, self.client, 2, self.db, None)
            retry.watch(self.work, groups, self.client, 3, self.db)
            retry.watch(self.work, groups, self.client, 3, self.db)
            send.assert_not_called()
        self.assertEqual(self.client.invoke.call_count, 2)
        progress = read(self.work / "rolling/retry/progress.json")
        self.assertEqual(progress["pending"], ["test"])
        self.assertFalse(progress["passed"])
        self.assertFalse((self.work / "release/closure.json").exists())

    def test_retry_only_adds_verified_evidence(self):
        cases, _ = rolling.inspect_group(self.work, 1, ["test"])
        jobs = {"test": rolling.prepare_word(self.work, self.work, "test", cases["test"])}
        rolling.research(self.work, 1, jobs, self.client)
        other = URL + "-other"
        self.client.invoke.return_value = (json.dumps({"1": [
            dict(url=other, text="other"), dict(url=URL+"-invented", text="no")]}), {other})
        rolling.research(self.work, 1001, jobs, self.client,
                         feedback={"test": "test 独立验收未通过 Q001 仍需查证"})
        path, = (jobs["test"][2] / "search").glob("*.json")
        self.assertEqual([r["url"] for r in read(path)["notes"]], [URL, other])

    def test_retry_extra_requires_link_and_frozen_owner(self):
        import retry_rolling as retry
        groups = {1: ["test"]}
        links = {"new": [("test", "Q005", "new", "why", "proof")]}
        owner, tasks = retry.tasks_for(self.work, groups, 101, "new", links)
        self.assertIsNone(owner)
        self.assertEqual(list(tasks.values()), [dict(coverage=True, origin="test", question="why", evidence="proof")])
        with self.assertRaises(ValueError):
            retry.tasks_for(self.work, groups, 101, "test", links)
        path = self.work / "release/batches" / rolling.digest(["new"])[:16]
        path.mkdir(parents=True)
        with self.assertRaises(ValueError):
            retry.tasks_for(self.work, groups, 101, "new", links)

    def test_resume_keeps_first_pass_and_supplement_receipts(self):
        from phase_limits import PhaseLimits
        groups = {1: ["test"]}
        links = [("test", "Q001", "extra", "why", "proof")]
        self.client.limits = PhaseLimits(10)
        ready = Mock()
        with patch.object(rolling, "inspect_group", return_value=({}, links)), \
                patch.object(rolling, "process_group", return_value=dict(targets=[], accepted=[], failed={})) as main, \
                patch.object(rolling, "process_extras", return_value=dict(targets=[], accepted=["extra"], failed={})) as extra:
            for _ in range(2):
                rolling.watch(self.work, groups, self.client, 10, self.db, None, ready=ready)
            self.assertEqual(ready.call_count, 2)
            main.assert_called_once()
            extra.assert_called_once()
        status = read(self.work / "rolling/progress.json")
        self.assertEqual((status["capacity"], status["finished"], status["accepted"]), (10, 1, 1))

    def test_specialist_reference_is_visible_to_editor_and_independent_checker(self):
        cases, _ = rolling.inspect_group(self.work, 1, ["test"])
        reference = {"test": {"linked": {"headword": "linked", "definition": "local evidence"}}}
        replies = [({"test": json.dumps(v)}, {}, Usage()) for v in (FIX, PASS)]
        with patch("oxford3000_batch.group_cli.delegate_prompts", side_effect=replies) as send:
            result = rolling.process_group(self.work, 3001, cases, {"test": self.work}, self.client,
                                           self.db, feedback={"test": "prior rejection"}, references=reference)
        self.assertEqual(result["accepted"], ["test"])
        editor, reviewer = [call.args[3]["test"] for call in send.call_args_list]
        self.assertIn("local evidence", editor)
        self.assertIn("local evidence", reviewer)
        self.assertIn("prior rejection", editor)
        self.assertNotIn("prior rejection", reviewer)
        notes, = (self.work / "release/jobs/test/search").glob("*.json")
        self.assertEqual(read(notes)["notes"], [dict(url=URL, text="to try")])
