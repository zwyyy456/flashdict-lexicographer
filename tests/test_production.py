"""Run complete batches against the test databases and a simulated HTTP service."""
from io import BytesIO
import json
from unittest import TestCase

import batch
import test_batch as fixture
from llm import Client, Settings, Usage
from publish_dictionary import publish
from review_queue import rows
from word_v4 import read, write

reply = fixture.response
URL = "https://dictionary.example.org/test"
WORDING = dict(n=1, field="definition", target="definition.zh", evidence=["O1"],
             original="试", level="verify", qualityPriority="P0", reason="核对范围", suggestion="查证")
ISSUE = dict(WORDING, n=0, field="sense", target="entry", original="未收")
DEFER = dict(headword="test", decisions={"F1": ["defer", "P0", "需独立证据", []]}, patches={}, risks=[])
FIX = {"Q001": ["fix", "仅表示尝试", 1, [["sense", 1, {"definition": {"en": "to check", "zh": "尝试"}}]]]}
PASS = {"Q001": ["pass", "已限定范围", 1]}


def search(url=URL):
    part = dict(type="output_text", text="Verb, to try something.", annotations=[
        dict(type="url_citation", url=url)] if url else [])
    return BytesIO(json.dumps(dict(status="completed", output=[
        dict(type="web_search_call", status="completed"), dict(type="message", content=[part])],
        usage=dict(input_tokens=6, output_tokens=7))).encode())


def initial():
    return [reply(fixture.REPLY), reply(dict(fixture.AUDIT, findings=[ISSUE])), reply(DEFER)]


class ProductionTests(TestCase):
    setUp = fixture.BatchTests.setUp

    def flow(self, *flags, action="produce", expected=0):
        status = batch.main([action, "test", *self.opts, *flags])
        if "--dry-run" in flags:
            self.assertEqual(status, expected)
            return
        self.release = self.work / "release"
        receipt = read(self.release / "closure.json")
        self.assertEqual(status, expected, receipt)
        self.assertEqual(receipt["state"], "pending" if expected else "closed")
        return receipt

    def test_no_findings_and_dry_run(self):
        self.flow("--dry-run")
        self.assertFalse((self.work / "release").exists())
        self.http.side_effect = [reply(fixture.REPLY), reply(fixture.AUDIT)]
        self.assertEqual(self.flow()["outcomes"], {})
        self.assertEqual(self.http.call_count, 2)
        self.flow("--resume")
        self.assertEqual(self.http.call_count, 2)

    def test_evidence_revision_resume_and_publication(self):
        self.http.side_effect = [*initial(), search(), reply(FIX), reply(PASS)]
        self.assertEqual(self.flow()["outcomes"], {"已修订": 1})
        self.assertTrue(self.http.call_args_list[3].args[0].full_url.endswith("/responses"))
        self.assertIn("web_search", self.http.call_args_list[3].args[0].data.decode())
        path = "final/dictionary/test.json"
        self.assertNotEqual(read(self.release / path), read(self.work / path))
        ledger = self.work / "closure/ledger.json"
        saved = read(ledger)
        self.assertEqual(saved["history"][0]["event"]["evidence"], URL)
        self.assertEqual(rows(self.work / "closure/pending.tsv"), [])
        self.flow(action="finish")
        self.assertEqual(read(ledger), saved)
        self.assertEqual(self.http.call_count, 6)
        publish(self.release, self.work / "published")
        write(self.release / path, read(self.work / path))
        with self.assertRaises(ValueError):
            publish(self.release, self.work / "published")

    def test_deferred_definition_is_checked_locally_unless_escalated(self):
        audit = reply(dict(fixture.AUDIT, findings=[WORDING]))
        keep = {"Q001": ["keep", "两书已核实此义", 0, []]}
        self.http.side_effect = [reply(fixture.REPLY), audit, reply(DEFER), reply(keep), reply(PASS)]
        self.assertEqual(self.flow()["outcomes"], {"已保留": 1})
        self.assertEqual(self.http.call_count, 5)
        self.assertFalse(any(call.args[0].full_url.endswith("/responses") for call in self.http.call_args_list))
        self.flow(action="finish")
        self.assertEqual(self.http.call_count, 5)

    def test_prior_editor_decision_is_revalidated_on_resume(self):
        from unittest.mock import patch
        import followup
        self.http.side_effect = [*initial(), search(), reply(FIX), reply(PASS)]
        with patch.object(followup, "EDIT", followup.PREVIOUS_EDIT):
            receipt = self.flow()
        self.assertEqual(self.flow(action="finish")["versions"], receipt["versions"])
        self.assertEqual(self.http.call_count, 6)
        saved = next((self.release / "jobs/test").glob("*/accepted.json"))
        write(saved, dict(read(saved), stamp="invalid"))
        self.assertIn("验收记录不符", self.flow(action="finish", expected=1)["error"])

    def test_missing_source_remains_open_then_resumes(self):
        self.http.side_effect = [*initial(), search(None)]
        self.flow(expected=1)
        self.assertEqual(len(rows(self.work / "closure/pending.tsv")), 1)
        for work in (self.work, self.release):
            with self.assertRaises(ValueError):
                publish(work, self.work / "published")
        self.http.side_effect = [search(), reply({"Q001": ["keep", "限另一变体", 1, []]}), reply(PASS)]
        self.assertEqual(self.flow("--resume")["outcomes"], {"已保留": 1})

    def test_does_not_accept_model_supplied_sources_or_silent_noops(self):
        for change in ({"source": {}}, {"definition": {"en": "to check", "zh": "试"}}):
            plan = {"Q001": ["fix", "实改", 1, [["sense", 1, change]]]}
            self.http.side_effect = [*initial(), search(), reply(plan), reply(plan)] if "source" in change else [
                reply(plan), reply(plan)]
            self.flow("--resume", expected=1)
            self.assertFalse((self.release / "final/dictionary/test.json").exists())

    def test_independent_failure_revises_once_and_then_blocks(self):
        fail = {"Q001": ["fail", "仍缺限定", 1]}
        self.http.side_effect = [*initial(), search(), reply(FIX), reply(fail), reply(FIX), reply(fail)]
        self.flow(expected=1)
        self.assertIn("仍缺限定", self.http.call_args_list[-2].args[0].data.decode())
        self.assertNotIn("仍缺限定", self.http.call_args.args[0].data.decode())
        self.assertEqual(read(self.work / "closure/ledger.json")["history"], [])
        self.assertFalse((self.release / "final/dictionary/test.json").exists())

    def test_cross_entry_actual_sense_and_source(self):
        self.cross_entry_flow(["test out"])

    def test_one_decision_requires_both_target_versions(self):
        self.cross_entry_flow(["test out", "test for"])

    def cross_entry_flow(self, targets):
        def service(req, **kwargs):
            if req.full_url.endswith("/responses"):
                return search()
            prompt = json.loads(req.data)["messages"][0]["content"]
            if '"coverage":true' in prompt:
                key = json.loads(next(s for s in prompt.splitlines() if s.startswith('{"before":')))["cases"]
                sense = dict(pos="verb", definition=dict(en="to see how well something works", zh="试用"),
                             examples=[dict(en="They tested out the app.", zh="他们试用了这款应用。")])
                row = ["pass", "第1义明确覆盖", 1] if prompt.startswith("独立验收") else [
                    "fix", "独立短语动词", 1, [["entry", 0, {"type": "phrasal_verb"}], ["add", 0, sense]]]
                return reply({k: row for k in key})
            return next(original)
        original = iter([*initial(), reply({"Q001": ["target", "归属短语动词", 1, targets]}), reply(PASS)])
        self.http.side_effect = service
        receipt = self.flow()
        self.assertEqual(receipt["extra"], len(targets))
        self.assertEqual(receipt["dependencies"]["test"], targets)
        self.assertEqual(receipt["outcomes"], {"已补编": 1})
        target = read(self.release / "final/editorial/test%20out.json")
        self.assertEqual(target["lexemes"][0]["source"]["url"], URL)
        self.flow("--resume")
        self.assertEqual(len(read(self.work / "closure/ledger.json")["history"]), 2)
        report = self.release / "final/reports" / batch.filename(targets[-1])
        write(report, dict(read(report), sources={}))
        with self.assertRaisesRegex(ValueError, "证据已变化"):
            publish(self.release, self.work / "published", ["test"])

    def test_search_requires_actual_tool_completion_and_https(self):
        client = Client(Settings(model="demo"))
        for bad in [None, "http://dictionary.example/test", "https://example.org", "https://name@host/test"]:
            self.http.return_value = search(bad)
            with self.assertRaises(ValueError):
                client.search("test", Usage())
        self.http.return_value = reply(URL)
        with self.assertRaises(ValueError):
            client.search("test", Usage())

    def test_two_supplements_one_target_runs_full_pipeline_and_checks_both(self):
        from test_mode_b import ModeBTests, LM, OX
        self.root = self.work / "db"
        self.root.mkdir()
        self.opts[3] = str(self.root)
        compound = OX.replace("test", "pre-test").replace("verb", "noun")
        forms = '<span class="sense"><span class="lexunit">pre-test/post-test</span><span class="def">meaning</span></span>'
        lm = LM.replace('<span class="sense"><span class="lexunit">test for</span></span>', forms * 2)
        ModeBTests.books(self, {"test": OX, "pre-test": compound}, {"test": lm})
        decisions = dict(fixture.AUDIT["decisions"])
        for key in ("L3", "L4"):
            decisions[key] = ["supplement", ["pre-test"], key + " 目标名词"]
        secondary = {k: v for k, v in decisions.items() if k.startswith("R")}
        queue = iter([reply(fixture.REPLY), reply(dict(findings=[], decisions=decisions)),
                      reply(fixture.REPLY), reply(dict(findings=[], decisions=secondary)), search(), search()])

        def service(req, **kwargs):
            res = next(queue, None)
            if res:
                return res
            prompt = json.loads(req.data)["messages"][0]["content"]
            keys = json.loads(next(s for s in prompt.splitlines() if s.startswith('{"before":')))["cases"]
            self.assertEqual(len(keys), 2)
            answer = ["pass", "已覆盖", 1] if prompt.startswith("独立验收") else ["keep", "目标义", 1, []]
            return reply({k: answer for k in keys})
        self.http.side_effect = service
        receipt = self.flow("--max-extra", "0", expected=1)
        self.assertIn("上限", receipt["error"])
        receipt = self.flow("--resume")
        self.assertEqual(receipt["outcomes"], {"已补编": 2})
        self.assertEqual(receipt["extra"], 1)
        self.assertEqual(len(receipt["batches"]), 2)
        self.assertEqual(len(rows(self.work / "closure/expansion.tsv")), 1)
        self.assertEqual(self.http.call_count, 8)
        self.flow("--resume")
        self.assertEqual(self.http.call_count, 8)

    def test_uncertain_research_is_reopened_without_coercing_a_decision(self):
        self.http.side_effect = [*initial(), search(), reply({"Q001": ["unknown", "网页不支持", 1, []]})]
        self.assertIn("证据不足", self.flow(expected=1)["error"])
        self.assertEqual(self.http.call_count, 5)
        self.http.side_effect = [search(), reply(FIX), reply(PASS)]
        self.flow("--resume")
        self.assertEqual(self.http.call_count, 8)

    def test_grouped_addition_and_wrong_target_rejection(self):
        from followup import apply_plan, verdicts
        self.http.side_effect = [reply(fixture.REPLY), reply(fixture.AUDIT)]
        self.flow()
        before = read(self.work / "final/editorial/test.json")
        sources = {"A": [{"url": URL}]}
        new = dict(definition=dict(en="to find out whether something works", zh="测试"),
                   examples=[dict(en="I tested it on Monday.", zh="我周一测试过它。")])
        after = apply_plan(before, {"A": {}}, sources, {"A": ["fix", "补义", 1, [["add", 1, new]]]}, self.work)
        group = after["lexemes"][0]["senseGroups"][-1]
        self.assertEqual(set(group), {"senses"})
        self.assertEqual(group["senses"][0]["source"]["url"], URL)
        with self.assertRaisesRegex(ValueError, "所指义项"):
            apply_plan(before, {"A": {"targets": [2]}}, sources, {"A": FIX["Q001"]}, self.work)
        with self.assertRaises(ValueError):
            verdicts({"A": ["pass", "同名", 0]}, {"A": {"coverage": True}}, before)

    def test_group_title_and_new_lexeme_pronunciation_keep_their_scope(self):
        from followup import apply_plan
        self.http.side_effect = [reply(fixture.REPLY), reply(fixture.AUDIT)]
        self.flow()
        before = read(self.work / "final/editorial/test.json")
        pronunciation = {"uk": [{"ipa": "test"}]}
        title = dict(en="check a result", zh="检验结果")
        noun = dict(pos="noun", pronunciations=pronunciation,
                    definition=dict(en="a task to assess a skill", zh="测验"),
                    examples=[dict(en="The test starts soon.", zh="测验即将开始。")])
        sources = {"A": [{"url": URL}]}
        changes = [["group", 1, {"label": title}], ["add", 0, noun]]
        after = apply_plan(before, {"A": {}}, sources, {"A": ["fix", "查证", 1, changes]}, self.work)
        self.assertEqual(after["lexemes"][0]["senseGroups"][0]["label"], title)
        lex = after["lexemes"][-1]
        self.assertEqual(lex["pronunciations"], pronunciation)
        self.assertNotIn("pronunciations", lex["senses"][0])
        with self.assertRaisesRegex(ValueError, "未授权字段"):
            apply_plan(before, {"A": {}}, sources, {"A": ["fix", "错层", 1,
                       [["add", 1, {"pronunciations": pronunciation}]]]}, self.work)

    def test_equal_polish_rolls_back_without_search(self):
        plan = dict(headword="test", decisions={"F1": ["accept", "P2", "可读性", ["P1"]]},
                    patches={"P1": ["replace_definition", 1, {"zh": "尝试"}]}, risks=[])
        audit = dict(fixture.AUDIT, findings=[dict(WORDING, level="improve", qualityPriority="P2")])
        self.http.side_effect = [reply(fixture.REPLY), reply(audit), reply(plan), reply({"P1": ["same", "等效"]})]
        self.assertEqual(self.flow()["outcomes"], {"已关闭": 1})
        self.assertEqual(self.http.call_count, 4)
        self.assertEqual(read(self.release / "final/dictionary/test.json"), read(self.work / "dictionary/test.json"))

    def test_important_missing_sense_is_checked_even_after_rejection(self):
        issue = dict(ISSUE, n=0, field="sense", target="entry", original="未收")
        plan = dict(DEFER, decisions={"F1": ["reject", "P2", "疑似重复", []]})
        self.http.side_effect = [reply(fixture.REPLY), reply(dict(fixture.AUDIT, findings=[issue])),
                                 reply(plan), search(), reply({"Q001": ["keep", "原第1义覆盖", 1, []]}), reply(PASS)]
        self.assertEqual(self.flow()["outcomes"], {"已保留": 1})
        self.assertEqual(self.http.call_count, 6)

    def test_pos_split_does_not_copy_header_or_drop_sources(self):
        from followup import apply_plan, entries
        self.http.side_effect = [reply(fixture.REPLY), reply(fixture.AUDIT)]
        self.flow()
        before = read(self.work / "final/editorial/test.json")
        lex = before["lexemes"][0]
        lex["senses"] = [g["senses"][0] for g in lex.pop("senseGroups")]
        lex["grammar"] = dict(transitivity="transitive")
        sources = {"A": [{"url": URL}]}
        after = apply_plan(before, {"A": {}}, sources, {"A": ["fix", "异词性", 1,
                           [["split", 1, {"pos": "noun"}]]]}, self.work)
        self.assertNotIn("grammar", after["lexemes"][-1])
        self.assertEqual(len(list(entries(before))), len(list(entries(after))))
        self.assertEqual(after["lexemes"][-1]["senses"][0], lex["senses"][0])
