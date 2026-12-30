import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import batch
from audit_contract import validate_audit
from decision_contract import issues_for, validate_plan
from editor import edit_word
from llm import Usage
from mode_b import entries, phrase_title
from patches import apply
from pipeline import audit_word, explain_word, teacher_text
from quality import QUALITY
from quality_report import summarize
from recover_held import held_text, recover
from test_batch import AUDIT, REPLY
from test_mode_b import ModeBTests as _Fixture
from word_v4 import build, parse_json, prepare, read, write

books = _Fixture.books
del _Fixture


class EditorTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        books(self)
        prepare(self.root, "test", self.root)
        self.doc, _ = build(self.root, "test", reply=REPLY)
        self.issue = dict(n=1, level="verify", field="definition", target="definition.zh",
                          evidence=["O1"], qualityPriority="P0", original="试", reason="核对", suggestion="尝试")
        self.issues = {"F1": self.issue}
        self.plan = dict(headword="test", decisions={"F1": ["accept", "P0", "O1 支持", ["P1"]]},
                         patches={"P1": ["replace_definition", 1, {"zh": "尝试"}]}, risks=[])

    def review(self, audit, plan):
        self.client = Mock()
        self.client.settings.repair_retries = 0
        self.client.settings.model = "mock"
        self.client.settings.reasoning_effort = "high"
        self.client.complete.side_effect = [json.dumps(audit), json.dumps(plan)]
        args = self.root, "test", self.root, None, True, self.client, Usage()
        audit_word(*args)
        edit_word(*args)
        return args

    def test_editor_replays_without_new_request(self):
        args = self.review(dict(AUDIT, findings=[self.issue]), self.plan)
        self.assertEqual(edit_word(*args)["status"], "skipped")
        self.assertEqual(self.client.complete.call_count, 2)
        self.assertEqual(read(self.root / "editorial/test.json"), self.doc)
        new = read(self.root / "revised/editorial/test.json")
        self.assertEqual(next(entries(new))[-1]["definition"]["zh"], "尝试")
        for path in ("jobs/test/author.txt", "checks/test.audit.txt", "jobs/test/edit/prompt.txt"):
            self.assertIn(QUALITY, (self.root / path).read_text())
        self.assertIn(QUALITY, teacher_text(new))
        self.assertNotIn('"qualityPriority"', (self.root / "jobs/test/edit/prompt.txt").read_text())
        next(entries(new))[-1]["definition"]["zh"] = "旧版"
        write(self.root / "editorial/test.json", new)
        with self.assertRaises(ValueError):
            edit_word(*args)

    def test_shared_patch_must_cover_each_accepted_issue(self):
        self.plan["decisions"]["F2"] = ["partial", "P1", "第二义也需要修订", ["P1"]]
        self.review(dict(AUDIT, findings=[self.issue, dict(self.issue, n=2, original="测")]), self.plan)
        metrics = summarize(self.root)
        self.assertEqual(metrics["counts"]["blocked"], 1)
        self.assertFalse(metrics["appliedPriority"])
        self.assertIn("F1,F2", (self.root / "reports/queue.tsv").read_text())
        self.assertEqual(read(self.root / "revised/editorial/test.json"), self.doc)

        issues = dict(self.issues, F2=dict(self.issue, target="definition.en"))
        self.plan["patches"]["P1"][2]["en"] = "to try"
        refs = validate_plan(self.plan, "test", issues)
        _, records = apply(self.doc, self.plan["patches"], refs, issues)
        self.assertEqual(records["P1"]["status"], "applied")

    def test_example_overlap_requires_changed_english(self):
        issues = {"R1": dict(n=1, field="examples[0].en")}
        example = next(entries(self.doc))[-1]["examples"][0]
        for en in ({}, {"en": example["en"]}, {"en": "We tested the alarm."}):
            value = dict(index=0, zh="我们测试了警报器。", **en)
            patch = {"P1": ["replace_example", 1, value]}
            updated, records = apply(self.doc, patch, {"P1": ["R1"]}, issues)
            changed = value.get("en", example["en"]) != example["en"]
            self.assertEqual(records["P1"]["status"] == "applied", changed)
            self.assertEqual(updated != self.doc, changed)

    def test_summary_rejects_changed_findings_and_post_audit_teaching(self):
        args = self.review(dict(AUDIT, findings=[self.issue]), self.plan)
        self.assertEqual(summarize(self.root)["appliedPriority"], {"P0": 1})
        path = self.root / "checks/test.findings.json"
        original = read(path)
        write(path, dict(original, findings=[dict(self.issue, reason="重新审核")]))
        with self.assertRaisesRegex(ValueError, "裁定"):
            summarize(self.root)
        write(path, original)
        self.client.complete.side_effect = [json.dumps([dict(n=1, en="A new note.", priority="medium")])]
        explain_word(*args)
        with self.assertRaisesRegex(ValueError, "底稿与审核"):
            summarize(self.root)

    def test_missing_rejected_or_orphan(self):
        for value in ({}, {"F1": ["reject", "P0", "x", ["P1"]]},
                      {"F1": ["defer", "P0", "x", []]}, {"F1": ["partial", "P0", "x", []]}):
            with self.assertRaises(ValueError):
                validate_plan(dict(self.plan, decisions=value), "test", self.issues)

    def test_atomic_and_unauthorized(self):
        for bad in (["update_usage", 1, {"source": {}}], ["replace_definition", 2, {"en": "bad"}],
                    ["replace_definition", 1, {"en": ""}], ["remove_sense", 1, None]):
            updated, records = apply(self.doc, dict(self.plan["patches"], P2=bad),
                                     {"P1": ["F1"], "P2": ["F1"]}, self.issues)
            self.assertEqual(self.doc, updated)
            self.assertTrue(all(r["status"] == "blocked" for r in records.values()))

    def test_evidence_and_version(self):
        report = dict(headword="test", overlap=[], held=[], longman=[dict(source=f"L{i}") for i in range(1, 4)])
        for extra in (dict(evidence=["L99"]), dict(target="examples[1].zh"), dict(qualityPriority="high")):
            with self.assertRaises(ValueError):
                validate_audit(dict(findings=[dict(self.issue, **extra)], decisions={}), 3, report, doc=self.doc)
        old = {k: v for k, v in self.issue.items() if k not in ("target", "qualityPriority", "evidence")}
        data = dict(headword="test", version=2, findings=[old], decisions={})
        self.assertEqual(issues_for(self.doc, report, data)["F1"]["level"], "verify")

    def test_audit_distinguishes_link_from_actual_phrase(self):
        from proofread import audit_prompt, check
        self.doc["lexemes"][0]["relations"] = [{"type": "phrasal_verb", "text": "test out"}]
        report = check(self.doc, self.root)
        lines = audit_prompt(self.doc, report).splitlines()
        rows = json.loads(lines[lines.index("词头 test，成品义项如下") + 1])
        self.assertNotIn("phrase", rows[0])
        self.assertEqual(rows[2]["phrase"], "test the water")

        def validate(**extra):
            validate_audit(dict(AUDIT, findings=[dict(self.issue, **extra)]), 3, report, doc=self.doc)

        with self.assertRaisesRegex(ValueError, "主词义.*target=sense"):
            validate(field="phrase", target="phrase", original="test out")
        with self.assertRaisesRegex(ValueError, "原文片段"):
            validate(field="structure", target="sense", original="test out")
        validate(field="structure", target="sense", original="试")
        validate(field="usage", target="usage", original="test out")
        validate(n=3, field="phrase", target="phrase", original="test the water")
        validate(n=0, field="phrase", target="entry", original="未收")

    def test_full_coverage_and_editor_handoff_without_held(self):
        from proofread import check
        from decision_contract import task
        report = dict(check(self.doc, self.root), held=[])
        merge = ["merge", "improve", "P1", "范围过窄", "补足对象", 2]
        data = dict(AUDIT, headword="test", version=4, findings=[self.issue],
                    decisions=dict(AUDIT["decisions"], L1=merge, L2=["omit", "纯引用"],
                                   L3=["verify", "verify", "P0", "归属不明", "查证"]))
        issues = issues_for(self.doc, report, data)
        self.assertEqual(issues["L1"]["n"], 2)
        self.assertEqual(issues["L1"]["action"], "merge")
        self.assertEqual(issues["L3"]["level"], "verify")
        self.assertEqual(issues["F1"]["level"], "verify")
        self.assertNotIn("L2", issues)
        self.assertNotIn('"qualityPriority"', task(self.doc, report, issues))
        for extra in (dict(field="usage"), dict(original="不存在"), dict(target="definition.en")):
            with self.assertRaises(ValueError):
                issues_for(self.doc, report, dict(data, findings=[dict(self.issue, **extra)]))
        for bad in (["covered", 4], ["covered", True], merge[:-1], ["elsewhere", "other", ""]):
            with self.assertRaises(ValueError):
                issues_for(self.doc, report, dict(data, decisions=dict(data["decisions"], L1=bad)))
        del data["decisions"]["L2"]
        with self.assertRaisesRegex(ValueError, "L2"):
            issues_for(self.doc, report, data)

    def test_structure_is_manual_even_when_patch_is_shared(self):
        issues = dict(self.issues, F2=dict(n=1, field="structure", target="sense"))
        updated, records = apply(self.doc, self.plan["patches"], {"P1": ["F1", "F2"]}, issues)
        self.assertEqual(updated, self.doc)
        self.assertEqual(records["P1"]["status"], "blocked")

    def test_source_bound_addition_preserves_later_target(self):
        issues = {"L1": dict(n=0, field="sense"), "F1": dict(n=3, field="definition")}
        extra = dict(source="L1", definition=dict(en="to challenge", zh="考验"),
                     examples=[dict(en="This tested his skill.", zh="这考验了他的能力。")])
        patches = {"P1": ["add_sense", 1, extra], "P2": ["replace_definition", 3, {"zh": "试探反应"}]}
        doc, records = apply(self.doc, patches, {"P1": ["L1"], "P2": ["F1"]}, issues)
        senses = [s for *_, s in entries(doc)]
        self.assertEqual([s["definition"]["zh"] for s in senses], ["试", "测", "考验", "试探反应"])
        self.assertEqual(records["P2"]["source"]["node"], senses[3]["source"]["node"])
        from recheck import recheck_task
        _, targets = recheck_task(self.doc, doc, records, {})
        self.assertIsNone(targets["P1"]["before"])
        self.assertEqual(targets["P1"]["after"], 3)
        self.assertEqual(targets["P2"]["after"], 4)
        for bad in ("L9", "L1"):
            same, result = apply(doc, {"P1": ["add_sense", 1, dict(extra, source=bad)]}, {"P1": ["L1"]}, issues)
            self.assertEqual(same, doc)
            self.assertEqual(result["P1"]["status"], "blocked")

    def test_usage_patch_moves_conflicting_header_to_unmodified_senses(self):
        self.doc["lexemes"][0]["grammar"] = {"transitivity": "intransitive"}
        patches = {"P1": ["update_usage", 1, {"grammar": {"transitivity": "both"}}]}
        issues = {"F1": dict(n=1, field="usage")}
        doc, records = apply(self.doc, patches, {"P1": ["F1"]}, issues)
        self.assertEqual(records["P1"]["status"], "applied")
        self.assertNotIn("grammar", doc["lexemes"][0])
        self.assertEqual([s.get("grammar", {}).get("transitivity") for *_, s in entries(doc)],
                         ["both", "intransitive", None])
        self.assertIn("grammar", self.doc["lexemes"][0])

    def test_example_index_and_usage_scope(self):
        issues = {"F1": dict(n=1, field="example", target="examples[0].zh"), "F2": dict(n=2, field="usage")}
        patches = {"P1": ["replace_example", 1, {"index": 0, "zh": "每天测试。"}],
                   "P2": ["update_usage", 2, {"source": None}]}
        doc, records = apply(self.doc, patches, {"P1": ["F1"], "P2": ["F2"]}, issues)
        self.assertEqual(next(entries(doc))[-1]["examples"][0]["zh"], "每天测试。")
        self.assertEqual(records["P2"]["status"], "blocked")

    def test_preserve_held_columns_and_deduplicate(self):
        path = self.root / "held.tsv"
        write(path, "source\theadword\tinfo\nL1\ttest\told\n")
        new = held_text(path, "test", [dict(code=k, held={}) for k in ("L1", "L2", "L2")])
        self.assertEqual(new.splitlines(), ["source\theadword\tinfo", "L1\ttest\told", "L2\ttest\t"])

    def test_recover_echo_only_when_prompt_matches(self):
        from pipeline import fingerprint
        folder = self.root / "another"
        prepare(folder, "test", self.root)
        job = folder / "jobs/test"
        prompt = (job / "author.txt").read_text().replace("输出纯 JSON 至 source.json", "直接返回纯 JSON", 1)
        raw = json.loads(json.dumps(REPLY))
        raw["lexemes"][0]["expressions"][0]["title"] = "test the water"
        rejected = job / "build/rejected.json"
        write(folder / "failed/build/test.json", dict(word="test", error="回稿校验失败"))
        write(rejected, dict(text=json.dumps(raw), prompt="stale"))
        with self.assertRaises(ValueError):
            recover(folder, "test", True)
        duplicate = json.dumps(raw).replace('"zh":', '"zh":"discarded","zh":', 1)
        write(rejected, dict(text=duplicate, prompt=fingerprint(prompt)))
        with self.assertRaisesRegex(ValueError, "重复键"):
            recover(folder, "test", True)
        for path in ("recovery/test.json", "held.tsv", "dictionary/test.json", "jobs/test/source.json"):
            self.assertFalse((folder / path).exists())
        write(rejected, dict(text=json.dumps(raw), prompt=fingerprint(prompt)))
        self.assertEqual(recover(folder, "test", False), ["重复标题"])
        self.assertFalse((job / "source.json").exists())
        recover(folder, "test", True)
        self.assertEqual(read(job / "source.json"), REPLY)
        self.assertEqual(read(folder / "recovery/test.json")["rejected"], read(rejected))

    def test_language_target(self):
        patch = {"P1": ["replace_definition", 1, {"en": "to try"}]}
        doc, report = apply(self.doc, patch, {"P1": ["F1"]}, self.issues)
        self.assertEqual(self.doc, doc)
        self.assertEqual(report["P1"]["status"], "blocked")

    def test_duplicate_issue_id(self):
        with self.assertRaises(ValueError):
            parse_json('{"decisions":{"F1":[],"F1":[]}}')

    def test_plural_phrase_requires_attested_noun(self):
        d = dict(headword="facility", longman=[dict(pos=["noun"], source=dict(node=1))])
        sense = dict(source=dict(entry=1, definitions=dict(en=["restroom"]),
                                 facts=[dict(kind="fixed_expression", text="the facilities")]))
        self.assertEqual(phrase_title(d, {}, sense), "the facilities")
        d["longman"][0]["pos"] = ["verb"]
        self.assertIsNone(phrase_title(d, {}, sense))
