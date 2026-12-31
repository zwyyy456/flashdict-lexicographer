"""End-to-end replay of a failed final review with independent Codex groups."""
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from unittest import TestCase
from unittest.mock import Mock, patch

import batch
import recovery
import test_rolling
from phase_limits import PhaseLimits
from review_queue import digest, rows
from test_production import FIX, PASS, URL
from llm import Usage
from word_v4 import read, write


class DisputedSourceTests(TestCase):
    def setUp(self):
        self.db = Path(self.enterContext(TemporaryDirectory()))
        for name in ("ldoce6", "oaldpe"):
            with closing(sqlite3.connect(self.db / (name + ".sqlite"))) as conn:
                conn.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY,parent_id,last_id,kind,value)")
                conn.executemany("INSERT INTO nodes VALUES(?,?,?,?,?)", [
                    (10, 1, 13, "sense", None), (11, 10, 11, "pattern", "test something"),
                    (12, 10, 12, "label", "formal"), (13, 12, 13, "example_en", name),
                    (14, 1, 14, "label", "unrelated")])
                conn.commit()

    def test_original_ordinal_and_parent_survive_older_export(self):
        def leaf(book):
            return dict(source=dict(book=book, node=10, facts=[dict(kind="label")]))
        doc = dict(lexemes=[dict(senses=[leaf("ldoce6"), leaf("oaldpe")])],
                   longman=[dict(senses=[leaf("ldoce6")])])
        data, = recovery.disputed_sources(doc, "O1 L1", self.db).values()
        self.assertEqual(set(data), {"O1", "L1"})
        self.assertEqual(data["O1"], [10, [[11, 10, "pattern", "test something"],
                                           [12, 10, "label", "formal"], [13, 12, "example_en", "oaldpe"]]])
        self.assertEqual(data["L1"][1][-1][-1], "ldoce6")
        self.assertEqual(recovery.disputed_sources(doc, "O10 L10", self.db), {})

    def test_unmentioned_links_do_not_trigger_export(self):
        links = [dict(type="phrasal_verb", text=t) for t in ("draw down", "draw up")]
        doc = dict(lexemes=[dict(relations=links)])
        source = dict(node=42, definitions=dict(en=["reduce"]))
        ref = dict(lexemes=[dict(senses=[dict(source=source)])])
        with patch("export_editorial.word_draft", return_value=ref) as draft:
            data, = recovery.disputed_sources(doc, "补编 draw down", self.db).values()
        self.assertEqual(data, {"draw down": [[42, None, ["reduce"]]]})
        self.assertEqual(draft.call_count, 1)
        self.assertEqual(draft.call_args.args[-1], "draw down")


class RecoveryTests(TestCase):
    cli = test_rolling.RollingTests.cli

    def setUp(self):
        test_rolling.RollingTests.setUp(self)
        self.client.limits = PhaseLimits(2)
        self.client.search = Mock(return_value=[dict(url=URL, text="to try")])
        self.client.complete = Mock(side_effect=ValueError("首次验收失败"))
        self.enterContext(patch("production.make_client", return_value=self.client))
        self.send = self.enterContext(patch("oxford3000_batch.group_cli.delegate_prompts"))
        self.manifest = self.work / "release/closure.json"
        write(self.work / "rolling/plan.json", dict(words=digest(["test"])))

    def finish(self, expected):
        self.assertEqual(batch.main(["finish", "test", "--codex", "--resume", *self.opts]), expected)
        return read(self.manifest)

    def test_blind_acceptance_then_replay_and_settle(self):
        self.send.side_effect = [({"test": json.dumps(answer)}, {}, Usage()) for answer in (FIX, PASS)]
        result = self.finish(0)
        self.assertEqual(result["state"], "closed")
        self.assertEqual(rows(self.work / "closure/pending.tsv"), [])
        self.assertEqual([c.args[1] for c in self.send.call_args_list], ["修订", "验收"])
        self.assertIn("首次验收失败", self.send.call_args_list[0].args[3]["test"])
        self.assertNotIn("首次验收失败", self.send.call_args_list[1].args[3]["test"])
        self.assertEqual(self.client.invoke.call_count, 1)
        self.assertEqual(self.finish(0)["versions"], result["versions"])
        self.assertEqual(self.send.call_count, 2)

    def test_no_evidence_stays_pending_with_bounded_retries(self):
        self.client.invoke.return_value = ("{}", set())
        self.client.search.side_effect = ValueError("缺来源")
        result = self.finish(1)
        self.assertEqual(result["state"], "pending")
        self.assertIn("test", result["failures"])
        self.assertEqual(self.client.invoke.call_count, 2)
        self.send.assert_not_called()
        self.assertTrue(rows(self.work / "closure/pending.tsv"))

    def test_repairs_are_replayed_and_not_trusted_on_their_own(self):
        with patch("recovery.repair_group", return_value=dict(accepted=["test"], failed={})) as repair:
            result = self.finish(1)
        self.assertEqual(result["state"], "pending")
        self.assertEqual(repair.call_count, 2)
        self.assertIn("test", result["failures"])

    def test_failed_target_requires_its_own_coverage_and_version(self):
        target = "try out"
        plan = {"Q001": ["target", "独立词头试用义", 1, [target]]}
        self.send.side_effect = [({"test": json.dumps(answer)}, {}, Usage()) for answer in (plan, PASS)]
        with patch("production.has_entry", return_value=False):
            result = self.finish(1)
        self.assertIn(target, result["failures"])
        self.assertEqual(result["state"], "pending")
        self.assertTrue(rows(self.work / "closure/pending.tsv"))
        self.assertIn("归属", self.send.call_args_list[1].args[3]["test"])

    def test_recovery_groups_stay_within_word_and_case_limits(self):
        cases = dict(a=[0]*5, b=[0]*2, c=[0], d=[0], e=[0])
        self.assertEqual(list(recovery.groups(cases, cases)), [["a"], ["b", "c", "d"], ["e"]])

    def test_numbered_reference_is_bound_to_page_number_and_parent(self):
        con = self.enterContext(closing(sqlite3.connect(":memory:")))
        con.executescript("""
            CREATE TABLE nodes(id INTEGER PRIMARY KEY, last_id INTEGER, parent_id INTEGER, entry_id INTEGER,
                               kind TEXT, value TEXT);
            CREATE TABLE pages(first_id INTEGER, last_id INTEGER, lookup TEXT, type TEXT);
            INSERT INTO pages VALUES(10,19,'test','entry'), (20,29,'other','entry');
            INSERT INTO nodes VALUES(1,5,NULL,1,'entry',NULL),
              (2,2,1,1,'reference_headword','test'), (3,3,1,1,'reference_homonym','2'),
              (4,4,8,1,'reference_headword','other'), (5,5,9,1,'reference_homonym','2'),
              (10,10,10,10,'homonym','1'), (11,11,10,10,'definition_en','first'),
              (12,12,12,12,'homonym','2'), (13,13,12,12,'definition_en','second'),
              (20,20,20,20,'homonym','2'), (21,21,20,20,'definition_en','unrelated');
        """)
        self.assertEqual(list(recovery.numbered_references(con, 1)),
                         [dict(lookup="test", number="2", entry=12, firstDefinition="second")])

    def test_final_specialist_check_is_bounded_and_passes_through_original_validators(self):
        original = recovery.repair_group
        calls = []

        def fail_twice(*args):
            calls.append(args[5]["test"])
            if len(calls) < 3:
                return dict(accepted=[], failed={"test": "Q001 证据不足"})
            return original(*args)

        self.send.side_effect = [({"test": json.dumps(answer)}, {}, Usage()) for answer in (FIX, PASS)]
        with patch("recovery.repair_group", side_effect=fail_twice):
            self.assertEqual(self.finish(0)["state"], "closed")
        self.assertEqual(len(calls), 3)
        self.assertIn("专项裁定", calls[2])
        self.assertEqual(rows(self.work / "closure/pending.tsv"), [])

    def test_wrong_layer_and_empty_target_get_specific_repair_hints(self):
        from followup import apply_plan, verdicts
        from pipeline import explain, FINAL
        from jsonschema import ValidationError
        empty = dict(headword="extra", lexemes=[])
        plan = {"Q001": ["fix", "补词形", 0, [["entry", 0, {"inflections": {}}]]]}
        with self.assertRaisesRegex(ValueError, "entry 不可修改.*inflections.*variants"):
            apply_plan(empty, {"Q001": {}}, {"Q001": []}, plan, self.work)
        with self.assertRaisesRegex(ValueError, "补编须用 fail 和 0"):
            verdicts({"Q001": ["pass", "有链接", 0]}, {"Q001": {"coverage": True}}, empty)
        entry = read(self.work / "final/dictionary/test.json")
        entry["lexemes"][0]["relations"] = [dict(type="variant", text="test", word="test")]
        with self.assertRaises(ValidationError) as caught:
            FINAL.validate(entry)
        self.assertIn("可用字段 ['lookup', 'text', 'type']", explain(caught.exception))
