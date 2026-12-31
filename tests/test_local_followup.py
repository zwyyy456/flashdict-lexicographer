"""Tests for local-first adjudication, need_web escalation, budgets, and legacy cache reuse."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import batch
import acceptance
import followup
from followup import (
    LEGACY_EDIT,
    NeedWebEvidence,
    apply_plan,
    case_mode,
    resolve,
    save_notes,
    search_request,
)
from llm import Settings, Usage
import production
import rolling
from rolling import BudgetExceeded, SearchBudget, _chunk_by_word
import test_batch as fixture
import test_editorial_move
import test_mode_b
import usage_report
from word_v4 import build, prepare, read, write


class LocalFollowupTests(TestCase):
    setUp = test_mode_b.ModeBTests.setUp
    books = test_mode_b.ModeBTests.books

    def test_evidence_mode_routing_keeps_local_flag_for_overlap_only(self):
        items = {
            "Q001": dict(word="w", stage="第二轮修订", category="原创性复核", note="overlap",
                         records=[dict(raw={"类型": "finalOverlap", "关联": "en", "编号或义序": "1"}, issues=[])]),
            "Q002": dict(word="w", stage="优先修订", category="人工结构调整", note="struct",
                         records=[dict(raw={"类型": "manual", "关联": "F1", "编号或义序": "P1"}, issues=[])]),
            "Q003": dict(word="w", stage="先查证", category="复核结果待判", note="recheck",
                         records=[dict(raw={"类型": "recheck", "关联": "worse", "编号或义序": "P2"}, issues=[])]),
            "Q004": dict(word="w", stage="先查证", category="证据待核", note="risk note",
                         records=[dict(raw={"类型": "risk", "关联": "", "编号或义序": ""}, issues=[])]),
            "Q005": dict(word="w", stage="先查证", category="潜在缺义", note="missing",
                         records=[dict(raw={"类型": "defer", "关联": "P0", "编号或义序": "F2"}, issues=[])]),
            "Q006": dict(word="w", stage="先查证", category="证据待核", note="defer",
                         records=[dict(raw={"类型": "defer", "关联": "P0", "编号或义序": "F3"}, issues=[])]),
        }
        cases = {"w": {}}
        production.route_cases(items, cases, lambda *a: None)
        w = cases["w"]
        self.assertEqual(w["Q001"]["evidence_mode"], "local")
        self.assertTrue(w["Q001"]["local"])
        for k in ("Q002", "Q003", "Q004", "Q006"):
            self.assertEqual(w[k]["evidence_mode"], "auto")
            self.assertFalse(w[k]["local"])
        self.assertEqual(w["Q005"]["evidence_mode"], "web")
        self.assertFalse(w["Q005"]["local"])

    def test_local_structural_merge_and_move_allowed_under_auto_but_add_and_target_still_need_web(self):
        self.books()
        prepare(self.root, "test", self.root)
        reply = deepcopy(fixture.REPLY)
        first, second = reply["lexemes"][0]["senses"]
        second["definition"] = deepcopy(first["definition"])
        second["examples"] = [dict(en="Will you test this?", zh="你来试一下好吗？")]
        doc = build(self.root, "test", reply=reply)[0]

        from mode_b import entries
        auto_case = {"A": dict(evidence_mode="auto", local=False)}
        merge_plan = {"A": ["fix", "两书同义合并", 0, [["merge", 1, {"from": 2}]]]}
        merged = apply_plan(doc, auto_case, {"A": []}, merge_plan, self.root)
        self.assertEqual(len(list(entries(merged))), 2)

        # add and target must NEVER succeed without web citation even under evidence_mode="auto"
        add_plan = {"A": ["fix", "词外新义", 0, [["add", 1, {
            "definition": {"en": "extra", "zh": "额外"},
            "examples": [{"en": "Extra test.", "zh": "额外测试。"}],
        }]]]}
        with self.assertRaisesRegex(ValueError, "缺网页来源"):
            apply_plan(doc, auto_case, {"A": []}, add_plan, self.root)
        target_plan = {"A": ["target", "另一词头", 0, ["test out"]]}
        with self.assertRaisesRegex(ValueError, "未解决或目标无效"):
            apply_plan(doc, auto_case, {"A": []}, target_plan, self.root)

    def test_unverified_structure_and_unsupported_pos_are_rejected(self):
        self.books()
        prepare(self.root, "test", self.root)
        doc = build(self.root, "test", reply=fixture.REPLY)[0]
        cases = {"q": dict(evidence_mode="auto")}
        merge = {"q": ["fix", "重复义", 0, [["merge", 1, {"from": 2}]]]}
        first = next(followup.entries(doc))[-1]
        with patch.dict(first["source"], node=999999), self.assertRaisesRegex(ValueError, "节点"):
            apply_plan(doc, cases, {"q": []}, merge, self.root)
        for layer in ("split", "move", "lex"):
            plan = {"q": ["fix", "调整词性", 0, [[layer, 1, {"pos": "preposition"}]]]}
            with self.subTest(layer=layer), self.assertRaisesRegex(ValueError, "need_web"):
                apply_plan(doc, cases, {"q": []}, plan, self.root)

    def test_no_coverage_without_an_independent_source(self):
        empty = dict(headword="test out", lexemes=[])
        cases = {"q": dict(coverage=True, evidence_mode="auto")}
        self.assertEqual(case_mode(cases["q"]), "web")
        with self.assertRaisesRegex(ValueError, "补编验收"):
            apply_plan(empty, cases, {"q": []}, {"q": ["keep", "已覆盖", 0, []]}, self.root)
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            apply_plan(empty, cases, {"q": [dict(url="http://example.org/test")]},
                       {"q": ["keep", "已覆盖", 1, []]}, self.root)

    def test_escalation_cannot_be_downgraded_after_a_missing_reply(self):
        self.books()
        prepare(self.root, "test", self.root)
        doc = build(self.root, "test", reply=fixture.REPLY)[0]
        folder = self.root / "release/jobs/test"
        prompt = {"Q001": ["need_web", "证据不全", 0, ["核实语域"]]}
        client = SimpleNamespace(backend="codex-cli", defer_web=True, settings=Settings(model="offline"),
                                 complete=Mock(return_value=json.dumps(prompt)))
        for key in ("Q033", "Q488"):
            cases = {key: dict(evidence_mode="auto", question="地域限制")}
            with self.assertRaises(NeedWebEvidence) as caught:
                resolve(doc, cases, self.root, client, Usage(), folder)
            self.assertEqual(caught.exception.items, {key: "核实语域"})
        client.complete.assert_called_once()
        self.assertFalse(list(folder.glob("*/accepted.json")))

    def test_local_interjection_combine_allowed_under_auto(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
        <span class="pos">exclamation</span></div><div class="sense"><span class="def">wait</span></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">test</span>
        <span class="pos">interjection</span></div><div class="sense"><span class="def">surprise</span></div></div>"""
        self.books({"test": ox}, {"test": lm})
        prepare(self.root, "test", self.root)
        before, _ = build(self.root, "test", reply=dict(lexemes=[
            dict(senses=[test_mode_b.body("慢点")]), dict(senses=[test_mode_b.body("哇", source="L1")])]))
        ipa = dict(uk=[dict(ipa="test")], us=[dict(ipa="test")])
        plan_retag = {"M": ["fix", "同读音感叹词本地合并", 0, [
            ["lex", 1, dict(pos="interjection", pronunciations=ipa)],
            ["lex", 2, dict(pronunciations=ipa)],
        ]]}
        combined = apply_plan(before, {"M": dict(evidence_mode="auto")}, {"M": []}, plan_retag, self.root)
        self.assertEqual(len(combined["lexemes"]), 1)

    def test_need_web_escalation_rejected_once_web_exists(self):
        self.books()
        prepare(self.root, "test", self.root)
        doc = build(self.root, "test", reply=fixture.REPLY)[0]
        auto_cases = {"Q001": dict(evidence_mode="auto")}
        with self.assertRaises(NeedWebEvidence) as caught:
            apply_plan(doc, auto_cases, {"Q001": []},
                       {"Q001": ["need_web", "两书无直接依据", 0, ["核实是否作名词使用"]]}, self.root)
        self.assertEqual(caught.exception.items, {"Q001": "核实是否作名词使用"})

        # Once web evidence is already present, need_web must be rejected (use unknown instead).
        with self.assertRaisesRegex(ValueError, "unknown"):
            apply_plan(doc, auto_cases, {"Q001": [dict(url="https://example.org/test", text="note")]},
                       {"Q001": ["need_web", "还想再查", 0, []]}, self.root)

    def test_rolling_process_group_skips_upfront_web_and_escalates_only_need_web(self):
        self.books()
        work = self.root / "work"
        prepare(work, "test", self.root)
        doc = build(work, "test", reply=fixture.REPLY)[0]
        write(work / "final/editorial/test.json", doc)

        cases = {"test": {
            "Q001": dict(question="结构微调", evidence_mode="auto", local=False),
            "Q002": dict(question="核实疑点", evidence_mode="auto", local=False),
        }}
        url = "https://dictionary.example.org/test"
        client = SimpleNamespace(
            backend="codex-cli", blocked=None,
            settings=Settings(model="gpt-6.2-sol", reasoning_effort="medium"),
            check_settings=Settings(model="gpt-6.3-astra", reasoning_effort="medium"),
            invoke=Mock(return_value=(json.dumps({"1": [dict(url=url, text="verified usage")]}), {url})),
        )
        search_client = SimpleNamespace(
            backend="codex-cli", blocked=None,
            settings=Settings(model="gpt-6.1-terra", reasoning_effort="low"),
            invoke=client.invoke,
        )
        need_web_reply = {
            "Q001": ["keep", "两书已达标", 0, []],
            "Q002": ["need_web", "两书未写清", 0, ["核实 Q002 用法"]],
        }
        final_edit = {
            "Q001": ["keep", "两书已达标", 0, []],
            "Q002": ["fix", "按查证修订", 1, [["sense", 1, {"definition": {"en": "to check", "zh": "检测"}}]]],
        }
        final_check = {"Q001": ["pass", "保留合理", 1], "Q002": ["pass", "修订准确", 1]}
        replies = [({"test": json.dumps(r)}, {}, Usage()) for r in (need_web_reply, final_edit, final_check)]
        with patch("oxford3000_batch.group_cli.delegate_prompts", side_effect=replies) as send:
            result = rolling.process_group(work, 1, cases, {"test": work}, client, self.root,
                                           search_client=search_client)
        self.assertEqual(result["accepted"], ["test"])
        self.assertEqual(result["failed"], {})
        # Only 1 targeted web search for Q002 (NOT 2 upfront searches!)
        self.assertEqual(search_client.invoke.call_count, 1)
        prompt = search_client.invoke.call_args.args[0]
        self.assertIn("核实 Q002 用法", prompt)
        self.assertNotIn("结构微调", prompt)
        # Revision used sol/medium, check used astra/medium
        models = [(c.args[1], c.args[2].model, c.args[2].reasoning_effort) for c in send.call_args_list]
        self.assertEqual(models, [
            ("修订", "gpt-6.2-sol", "medium"),
            ("修订", "gpt-6.2-sol", "medium"),
            ("验收", "gpt-6.3-astra", "medium"),
        ])

    def test_chunk_by_word_keeps_same_headword_together_and_budget_stops(self):
        paths = [Path(f"p{i}") for i in range(6)]
        mapping = {paths[0]: "a", paths[1]: "b", paths[2]: "a", paths[3]: "c", paths[4]: "b", paths[5]: "d"}
        chunks = _chunk_by_word(paths, mapping, max_batch=3)
        self.assertEqual([[mapping[p] for p in c] for c in chunks], [["a", "a"], ["b", "b", "c"], ["d"]])

        budget = SearchBudget(max_sessions=1, max_uncached_tokens=100)
        budget.check()
        budget.record(Usage(input_tokens=150, cached_tokens=20, output_tokens=10), pages=2)
        with self.assertRaises(BudgetExceeded):
            budget.check()

    def test_legacy_codex_accepted_replays_under_antigravity_helium_neon_zero_calls(self):
        self.books()
        work = self.root / "work"
        prepare(work, "test", self.root)
        doc = build(work, "test", reply=fixture.REPLY)[0]
        folder = work / "release/jobs/test"
        url = "https://dictionary.example.org/test"
        legacy_origin = ["codex-cli", "gpt-6.2-sol", "high"]
        legacy_case = dict(question="核实", local=False)
        query, path = search_request("test", legacy_case, legacy_origin, folder)
        save_notes(path, legacy_origin, query, [dict(url=url, text="verified")])

        # Build a genuine legacy accepted.json stamped with LEGACY_EDIT & legacy_origin
        from mode_b import materials
        from quality import QUALITY
        from review_queue import digest
        from followup import CHECK, compact, numbered

        ev = {"Q001": [dict(url=url, text="verified")]}
        plan = {"Q001": ["fix", "按查证修订", 1, [["sense", 1, {"definition": {"en": "to check", "zh": "检测"}}]]]}
        candidate = apply_plan(doc, {"Q001": legacy_case}, ev, plan, self.root)
        check = {"Q001": ["pass", "准确", 1]}
        ctx = "\n".join([QUALITY, materials(doc), compact(dict(before=numbered(doc), cases={"Q001": legacy_case}, sources=ev))])
        stamp = digest([legacy_origin, ctx, LEGACY_EDIT, CHECK, doc])
        write(folder / stamp / "accepted.json",
              dict(plan=plan, check=check, stamp=digest([stamp, plan, check, candidate])))

        # Replay under brand-new Antigravity Helium/Neon client with evidence_mode="auto"
        ag_client = acceptance.Replay(Settings(model="Gemini Helium (Medium)", reasoning_effort="medium"))
        ag_client.backend = "antigravity"
        ag_client.check_settings = Settings(model="Gemini Neon (Medium)", reasoning_effort="medium")
        new_cases = {"Q001": dict(legacy_case, evidence_mode="auto")}
        res_doc, res_plan, res_check, res_ev = resolve(doc, new_cases, self.root, ag_client, Usage(), folder)
        self.assertEqual(res_doc, candidate)
        self.assertEqual(res_plan, plan)
        self.assertEqual(res_check, check)
        self.assertEqual(res_ev, ev)

    def test_usage_report_aggregates_all_stages_and_flags_delegation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = root / "production"
            write(prod / "calls.jsonl",
                  json.dumps(dict(stage="audit", model="gpt-6.2-sol", delegated=True,
                                  usage=[dict(input_tokens=1000, cached_input_tokens=800, output_tokens=50)])) + "\n")
            write(prod / "rolling/calls/001.json",
                  dict(stage="修订", model="gpt-6.2-sol", delegated=True,
                       usage=[dict(input_tokens=500, cached_input_tokens=300, output_tokens=40)]))
            write(prod / "rolling/web/abc/raw.json",
                  dict(model="gpt-6.1-terra", opened=["https://a.org/1", "https://b.org/2"],
                       usage=dict(input_tokens=4000, cached_tokens=3000, output_tokens=100)))
            report = usage_report.summarize_usage(root)
            self.assertEqual(report["total"]["input_tokens"], 5500)
            self.assertEqual(report["total"]["uncached_tokens"], 1400)
            self.assertEqual(report["web_metrics"]["total_pages"], 2)
            self.assertEqual(report["total"]["delegated_sessions"], 2)
            md = usage_report.format_markdown(report)
            self.assertIn("网页查证", md)
            self.assertIn("外层子代理调度会话", md)
