"""Recheck source bindings and structural constraints for final-stage repairs."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import test_batch as fixture
import test_mode_b
from followup import apply_plan
from mode_b import entries, product
from test_mode_b import body
from word_v4 import build, prepare


def readings(ipa):
    return dict(uk=[dict(ipa=ipa)], us=[dict(ipa=ipa)])


class StructuralRepairTests(TestCase):
    setUp = test_mode_b.ModeBTests.setUp
    books = test_mode_b.ModeBTests.books

    def original(self):
        self.books()
        prepare(self.root, "test", self.root)
        return build(self.root, "test", reply=fixture.REPLY)[0]

    def repair(self, doc, *plans):
        answer = {str(i): ["fix", f"查证{i}", 1, changes] for i, changes in enumerate(plans)}
        evidence = {k: [dict(url=f"https://example.org/{k}")] for k in answer}
        return apply_plan(doc, {k: {} for k in answer}, evidence, answer, self.root)

    def test_independent_citations_share_one_new_pos_without_losing_sources(self):
        before = self.original()
        plans = [[["add", 0, dict(body(zh, pos="noun"), definition=dict(zh=zh, en=en))]]
                 for zh, en in (("测验", "a brief exam"), ("考验", "a demanding situation"))]
        doc = self.repair(before, *plans)
        self.assertEqual(doc, self.repair(before, *plans))
        self.assertEqual(len(doc["lexemes"]), 2)
        noun = doc["lexemes"][1]
        first, second = [s["source"] for s in noun["senses"]]
        self.assertEqual(first["url"], "https://example.org/0")
        self.assertEqual(second["url"], "https://example.org/1")
        self.assertEqual(noun["reviewSources"], [second])
        self.assertNotIn("reviewSources", product(doc)["lexemes"][1])
        for record in (second, noun["reviewSources"][0]):
            with patch.dict(record, url="https://example.org/changed"), self.assertRaisesRegex(ValueError, "来源"):
                product(doc)
        with patch.dict(noun, reviewSources=[]), self.assertRaisesRegex(ValueError, "来源"):
            product(doc)
        with self.assertRaisesRegex(ValueError, "不可修改"):
            self.repair(before, [["lex", 1, {"reviewSources": [second]}]])

    def test_same_pos_homograph_requires_distinct_readings_in_both_accents(self):
        before = self.original()
        before["lexemes"][0]["pronunciations"] = readings("teːst")
        addition = body("验明", pos="verb", pronunciations=readings("tiːst"))
        addition["definition"]["en"] = "to confirm the identity of someone"
        doc = self.repair(before, [["add", 0, addition]])
        self.assertEqual([lex["pos"] for lex in product(doc)["lexemes"]], ["verb", "verb"])
        for ipa in (readings("/ˈtest/"), dict(uk=[dict(ipa="tiːst")]),
                    dict(uk=[dict(ipa="tiːst")], us=[dict(ipa="teːst")])):
            with patch.dict(doc["lexemes"][1], pronunciations=ipa), self.assertRaisesRegex(ValueError, "重复"):
                product(doc)

    def test_equivalent_interjection_headers_merge_only_when_scopes_agree(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
        <span class="pos">exclamation</span></div><div class="sense"><span class="def">wait</span></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">test</span>
        <span class="pos">interjection</span></div><div class="sense"><span class="def">surprise</span></div></div>"""
        self.books({"test": ox}, {"test": lm})
        prepare(self.root, "test", self.root)
        before, _ = build(self.root, "test", reply=dict(lexemes=[
            dict(senses=[body("慢点")]), dict(senses=[body("哇", source="L1")])]))
        before_sources = [s["source"] for *_, s in entries(before)]
        changes = [["lex", 1, dict(pos="interjection", pronunciations=readings("test"))],
                   ["lex", 2, dict(pronunciations=readings("test"))]]
        doc = self.repair(before, changes)
        lex, = doc["lexemes"]
        self.assertEqual(lex["longmanNodes"], before["lexemes"][1]["longmanNodes"])
        self.assertEqual([s["source"] for *_, s in entries(doc)], before_sources)
        with self.assertRaisesRegex(ValueError, "感叹词"):
            self.repair(before, changes[:1])
        limited = deepcopy(before)
        limited["lexemes"][1]["notes"] = [dict(type="usage", zh="仅口语")]
        with self.assertRaisesRegex(ValueError, "感叹词"):
            self.repair(limited, changes)

    def test_keep_examples_and_distinguish_patterns_from_bilingual_labels(self):
        doc = self.original()
        for op in (["group", 1, {"label": "test for"}], ["sense", 1, {"examples": []}]):
            with self.assertRaisesRegex(ValueError, "group.pattern"):
                self.repair(doc, [op])

    def test_phrase_title_alias_uses_the_same_validation_and_keeps_the_signed_plan(self):
        doc = self.original()
        original = doc["lexemes"][0]["expressions"][0]["text"]
        replacement = original + " | test the waters"
        op = ["phrase", 3, {"title": replacement}]
        expected = self.repair(doc, [["phrase", 3, {"text": replacement}]])
        self.assertEqual(self.repair(doc, [op]), expected)
        self.assertEqual(op[2], {"title": replacement})
        with self.assertRaisesRegex(ValueError, "不可修改"):
            self.repair(doc, [["phrase", 3, {"title": replacement, "text": original}]])
        with self.assertRaisesRegex(ValueError, "未实改"):
            self.repair(doc, [["phrase", 3, {"title": original}]])
        with self.assertRaisesRegex(ValueError, "缺少对应"):
            self.repair(doc, [["phrase", 1, {"title": replacement}]])
