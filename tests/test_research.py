"""Bounded, evidence-backed rechecks without CLI or network calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import batch
import rolling
from followup import cached_notes, save_notes, search_request
from review_queue import digest
from llm import Settings
from word_v4 import read, write


class ResearchTests(TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.work / "release/jobs/test"
        self.origin = ["codex-cli", "model", "high"]
        self.client = SimpleNamespace(backend="codex-cli", invoke=Mock(),
                                      settings=Settings(model="model", reasoning_effort="high"))
        lex = dict(pos="verb", senses=[dict(definition=dict(en="try")), dict(definition=dict(en="assess"))])
        self.doc = dict(headword="test", lexemes=[lex])
        self.first = dict(question="first issue")
        self.second = dict(question="second issue")
        self.tasks = dict(first=self.first, second=self.second)
        self.old = dict(url="https://example.org/one", text="verified before")
        self.new = dict(url="https://example.org/two", text="verified now")

    def run_research(self, **kw):
        jobs = {"test": (self.doc, self.tasks, self.folder)}
        return rolling.research(self.work, 1, jobs, self.client, **kw)

    def path(self, case):
        return search_request("test", case, self.origin, self.folder)[1]

    def archive(self, case):
        query, path = search_request("test", case, self.origin, self.folder)
        archived = self.folder / "stamp/0/attempt" / path.name
        save_notes(archived, self.origin, query, [self.old])
        write(archived.parent / "unresolved.json", {})
        return archived

    def test_coverage_reuses_only_a_verified_target_page_without_owning_the_path(self):
        parent = self.folder.parent / "parent"
        case = dict(coverage=True, origin="parent", question="cover this", evidence="https://example.org/test")
        notes = [dict(url=case["evidence"], text="confirmed scope")]
        query, path = search_request("parent", self.first, self.origin, parent)
        save_notes(path, self.origin, query, notes)
        lookup = lambda: cached_notes("test", case, self.origin, self.folder)
        self.assertEqual(lookup(), (None, None))
        plan = {"Q001": ["target", case["question"], 1, ["test"]]}
        check = {"Q001": ["pass", "verified", 0]}
        write(parent / "job/accepted.json", dict(plan=plan, check=check, stamp=digest(["job", plan, check, self.doc])))
        write(self.work / "rolling/candidates/parent.json",
              dict(editorial=self.doc, decisions=plan, evidence={"Q001": notes}))
        self.assertEqual(lookup(), (notes, None))
        case["evidence"] = "https://example.org/parent"
        self.assertEqual(lookup(), (None, None))
        case["evidence"] = notes[0]["url"]
        write(path, dict(read(path), stamp="invalid"))
        with self.assertRaisesRegex(ValueError, "来源校验失败"):
            lookup()

    def test_partial_response_only_retries_missing_item_and_verifies_its_own_pages(self):
        self.client.invoke.side_effect = [
            (json.dumps({"1": [self.old], "2": [self.new]}), {self.old["url"]}),
            (json.dumps({"1": [self.old, self.new]}), {self.new["url"]}),
        ]
        self.assertEqual(self.run_research(), (2, 2))
        self.assertEqual(read(self.path(self.first))["notes"], [self.old])
        self.assertEqual(read(self.path(self.second))["notes"], [self.new])
        self.assertEqual(self.client.invoke.call_count, 2)
        retry = self.client.invoke.call_args.args[0]
        self.assertNotIn("first issue", retry)
        self.assertIn("second issue", retry)

    def test_invalid_group_reply_is_bounded_and_missing_item_remains_missing(self):
        self.client.invoke.side_effect = [
            ("not JSON", set()), ("{}", set()),
            (json.dumps({"1": [self.new]}), {self.new["url"]}),
        ]
        self.assertEqual(self.run_research(), (1, 2))
        self.assertFalse(self.path(self.first).exists())
        self.assertEqual(read(self.path(self.second))["notes"], [self.new])
        self.assertEqual(self.client.invoke.call_count, 3)

    def test_targeted_search_preserves_other_archived_receipts_and_matches_local_ids(self):
        self.first.update(coverage=True)
        self.second.update(coverage=True, question="a different issue", targets=[2])
        self.tasks["local"] = dict(local=True)
        archived = self.archive(self.first)
        self.archive(self.second)
        self.client.invoke.return_value = json.dumps({"1": [self.new]}), {self.new["url"]}
        result = self.run_research(feedback={"test": "Q002 证据不足"}, refresh=True)
        self.assertEqual(result, (1, 1))
        self.assertEqual(read(self.path(self.first)), read(archived))
        self.assertEqual(read(self.path(self.second))["notes"], [self.old, self.new])
        prompt = self.client.invoke.call_args.args[0]
        self.assertNotIn("first issue", prompt)
        self.assertIn("assess", prompt)
        self.assertNotIn('"try"', prompt)
        self.assertIn(self.old["url"], prompt)

    def test_archived_gap_needs_new_visited_evidence(self):
        self.archive(self.first)
        self.archive(self.second)
        self.client.invoke.return_value = json.dumps({"1": [self.new]}), set()
        self.assertEqual(self.run_research(feedback={"test": "Q002 证据不足"}, refresh=True), (0, 1))
        self.assertTrue(self.path(self.first).exists())
        self.assertFalse(self.path(self.second).exists())

    def test_prior_notes_preserve_active_order_and_recover_distinct_archived_sources(self):
        archive = self.archive(self.first)
        query, path = search_request("test", self.first, self.origin, self.folder)
        another = self.folder / "other/0/attempt" / path.name
        third = dict(url="https://example.org/three", text="another page")
        save_notes(another, self.origin, query, [self.new, third])
        write(another.parent / "unresolved.json", {})
        save_notes(path, self.origin, query, [self.new])
        notes = rolling._prior_notes(path, self.origin, query)
        self.assertEqual(notes[0], self.new)
        self.assertCountEqual(notes, [self.old, self.new, third])
        self.assertEqual(read(path)["notes"], [self.new])
        self.assertEqual(read(archive)["notes"], [self.old])

    def test_corrupt_archive_is_never_restored_or_overwritten(self):
        archive = self.archive(self.first)
        write(archive, dict(read(archive), notes=[self.new]))
        with self.assertRaisesRegex(ValueError, "来源校验失败"):
            self.run_research(feedback={"test": "Q002 证据不足"}, refresh=True)
        self.assertFalse(self.path(self.first).exists())
        self.client.invoke.assert_not_called()

    def test_local_number_does_not_shadow_escalated_ledger_key(self):
        self.tasks = {"Q002": dict(self.first, evidence_mode="auto"),
                      "Q015": dict(self.second, evidence_mode="auto")}
        self.client.invoke.return_value = (json.dumps({"1": [self.new]}), {self.new["url"]})
        self.assertEqual(self.run_research(only_keys={"test": {"Q002": "specific"}}), (1, 1))
        self.assertIn("first issue", self.client.invoke.call_args.args[0])
        self.assertNotIn("second issue", self.client.invoke.call_args.args[0])

    def test_repair_feedback_alone_does_not_force_all_auto_items_online(self):
        self.tasks = {k: dict(v, evidence_mode="auto") for k, v in self.tasks.items()}
        self.assertEqual(self.run_research(feedback={"test": "结构校验失败"}, refresh=True), (0, 0))
        self.client.invoke.assert_not_called()

    def test_reuse_old_verified_search_across_new_model(self):
        query, path = search_request("test", self.first, ["codex-cli", "gpt-6.2-sol", "high"], self.folder)
        save_notes(path, ["codex-cli", "gpt-6.2-sol", "high"], query, [self.old])
        self.tasks = {"Q034": dict(self.first, evidence_mode="web")}
        self.assertEqual(self.run_research(), (0, 0))
        self.client.invoke.assert_not_called()

    def test_escalated_lookup_runs_alongside_other_words_check(self):
        import threading
        from unittest.mock import patch
        from followup import CHECK, NeedWebEvidence
        from llm import Usage

        checking, evidence_ready = threading.Event(), threading.Event()
        jobs = {w: ({"headword": w}, {}, self.folder / w) for w in ("first", "second")}

        def lookup(items):
            self.assertEqual(items, {"first": {"Q032": "resolve scope"}})
            self.assertTrue(checking.wait(2))
            evidence_ready.set()

        def resolve(doc, cases, db, agent, usage, folder):
            if agent.word == "first":
                if not evidence_ready.is_set():
                    raise NeedWebEvidence({"Q032": "resolve scope"})
                return "cited"
            return agent.complete([{"content": CHECK}], usage)

        def check(group, stage, cfg, prompts):
            self.assertEqual(list(prompts), ["second"])
            checking.set()
            self.assertTrue(evidence_ready.wait(2))
            return {"second": "passed"}, {}, Usage()

        with patch("rolling.resolve", side_effect=resolve), \
                patch("oxford3000_batch.group_cli.delegate_prompts", side_effect=check):
            result, failed = rolling.revise(self.work, 1, jobs, self.client.settings,
                                            self.work, escalate=lookup)
        self.assertEqual(failed, {})
        self.assertEqual(result, {"first": "cited", "second": "passed"})
