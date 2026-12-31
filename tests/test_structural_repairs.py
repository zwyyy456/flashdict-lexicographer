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

    def test_phrase_variant_must_reappear_on_a_child(self):
        doc = self.original()
        n, phrase = next((i, b) for i, (l, b, _, _) in enumerate(entries(doc), 1) if l is not b)
        phrase["variants"] = ["test something now"]
        move = ["phrase", n, dict(variants=None)]
        with self.assertRaisesRegex(ValueError, "完整保留"):
            self.repair(doc, [move])
        result = self.repair(doc, [move, ["sense", n, dict(patterns=[dict(text="test something now")])]])
        revised = list(entries(result))[n-1][1]
        self.assertNotIn("variants", revised)
        self.assertNotIn("titleReview", revised)

    def test_interjection_keeps_spoken_and_informal_separate_from_other_senses(self):
        from followup import combine_interjections
        first = dict(pos="interjection", pronunciations=readings("a"), source=dict(book="oaldpe"), senses=[{}])
        extra = dict(pos="interjection", pronunciations=readings("a"), source=dict(book="ldoce6"),
                     labels={"register": ["informal"]}, longmanNodes=[1], expressions=[dict(text="no thanks")],
                     senses=[dict(labels={"register": ["spoken"]})])
        doc = dict(lexemes=[first, extra])
        combine_interjections(doc, {id(first)})
        self.assertEqual(len(doc["lexemes"]), 1)
        self.assertNotIn("labels", first["senses"][0])
        self.assertEqual(first["senses"][1]["labels"]["register"], ["spoken", "informal"])
        self.assertEqual(first["expressions"][0]["labels"]["register"], ["informal"])

    def test_original_plural_in_fixed_title_requires_matched_noun(self):
        from mode_b import reviewed_title
        doc = dict(headword="test", structureVersion=1)
        lex = dict(pos="noun", longmanNodes=[1])
        sense = dict(source=dict(entry=1, definitions={"en": ["test"]},
                                 facts=[dict(kind="fixed_expression", text="pass (all) the tests")]))
        self.assertEqual(reviewed_title(doc, lex, {}, sense), "pass (all) the tests")
        for unrelated in (dict(lex, pos="verb"), dict(lex, longmanNodes=[2])):
            self.assertIsNone(reviewed_title(doc, unrelated, {}, sense))

    def test_split_combining_form_requires_original_group_heading(self):
        from followup import split_pos
        sense = dict(source=dict(book="oaldpe", node=1))
        group = dict(source=dict(node=2, facts=[dict(kind="signpost", text="-tested")]),
                     label={"en": "-tested"}, senses=[sense])
        lex = dict(pos="noun", senseGroups=[group, dict(senses=[dict(source=dict(node=3))])],
                   inflections=dict(plural=[dict(text="tests")]))
        doc = dict(lexemes=[lex])
        with patch("followup._source_draft", return_value=deepcopy(doc)):
            with patch.dict(group["label"], en="-other"), self.assertRaisesRegex(ValueError, "原书"):
                split_pos(doc, next(entries(doc)), dict(pos="combining_form"), None)
            split_pos(doc, next(entries(doc)), dict(pos="combining_form"), None)
        self.assertEqual(doc["lexemes"][1]["senseGroups"], [group])
        self.assertNotIn("inflections", doc["lexemes"][1])

    def test_adopt_uses_only_a_valid_unused_longman_node(self):
        from mode_b import supplements
        doc = self.original()
        fields = body("考验", source="L1")
        fields["definition"]["en"] = "to put someone's skill to a demanding test"
        fields["examples"] = [dict(en="The final climb tested our patience.", zh="最后一段爬坡考验了我们的耐心。")]

        def resolve(before, data, mode="auto"):
            return apply_plan(before, {"q": {"evidence_mode": mode}}, {"q": []},
                              {"q": ["fix", "朗文原义", 0, [["adopt", 1, data]]]}, self.root)

        before = deepcopy(doc)
        updated = resolve(doc, fields)
        self.assertEqual(before, doc)
        added, = [s for *_, s in entries(updated) if s["source"]["book"] == "ldoce6"]
        self.assertEqual(added["source"], supplements(doc)["L1"][2]["source"])
        self.assertEqual(added["definition"], fields["definition"])
        web = ["add", 1, dict(body("另义"), definition=dict(en="to measure a result", zh="测量"))]
        for changes in ([web, ["adopt", 1, fields]], [["adopt", 1, fields], web]):
            combined = self.repair(doc, changes)
            sources = [s["source"]["book"] for l, b, _, s in entries(combined) if b is l]
            self.assertEqual(sources[-2:], ["ldoce6", "review"])
        with self.assertRaisesRegex(ValueError, "已采纳"):
            resolve(updated, fields)
        for data in (dict(fields, source="L999"), dict(fields, source={"node": 1}),
                     dict(fields, title="unrelated"), dict(fields, source="L3")):
            with self.assertRaises(ValueError):
                resolve(doc, data)
        with self.assertRaises(ValueError):
            resolve(doc, fields, "local")
        supplements(doc)["L1"][2]["source"]["node"] = 999999
        with self.assertRaisesRegex(ValueError, "节点"):
            resolve(doc, fields)

    def test_reviewed_title_is_extracted_from_the_original_book(self):
        from mode_b import supplements
        lm = test_mode_b.LM.replace("test for</span>", 'test (something) now</span><span class="def">do this</span>')
        self.books(lm={"test": lm})
        prepare(self.root, "test", self.root)
        doc = build(self.root, "test", reply=fixture.REPLY)[0]
        doc.pop("structureVersion")
        fields = body("立即测试", source="L3", titleReview="原题含可选宾语，与动词词元对应")
        fields["definition"]["en"] = "to find out at once whether something works"
        plan = [["adopt", 1, fields]]
        updated = self.repair(doc, plan)
        self.assertNotIn("structureVersion", doc)
        phrase = product(updated)["lexemes"][0]["expressions"][-1]
        self.assertEqual(phrase["text"], "test (something) now")
        self.assertNotIn("titleReview", phrase)
        web = [["add", 1, dict(body("试探限度"), title="test the limits",
                                definition=dict(en="to see how far one can go", zh="试探限度"))]]
        combined = self.repair(doc, web, plan)
        expressions = combined["lexemes"][0]["expressions"]
        self.assertEqual([p["text"] for p in expressions[-2:]], ["test (something) now", "test the limits"])
        self.assertEqual(expressions[-1]["source"]["url"], "https://example.org/0")
        supplements(doc)["L3"][2]["source"]["definitions"]["en"] = ["different"]
        with self.assertRaisesRegex(ValueError, "朗文原题"):
            self.repair(doc, plan)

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
        tagged = deepcopy(before)
        a, b = tagged["lexemes"]
        a.update(levels={"oxford": {"cefr": "A2"}}, labels={"register": ["informal"]})
        b.update(levels={"longman": {"frequencyBand": 1}}, labels={"time": ["old-fashioned"]})
        combined, = self.repair(tagged, changes)["lexemes"]
        self.assertEqual(combined["levels"], {**a["levels"], **b["levels"]})
        self.assertNotIn("labels", combined)
        self.assertEqual([s["labels"] for s in combined["senses"]], [a["labels"], b["labels"]])

    def test_same_pos_split_requires_a_verified_inflection_of_another_word(self):
        doc = self.original()
        lex = doc["lexemes"][0]
        lex["senses"] = [s for g in lex.pop("senseGroups") for s in g["senses"]]
        lex["inflections"] = {"past": [{"text": "tested"}]}
        source = next(entries(doc))[-1]["source"]
        source["facts"] = [dict(node=9, kind="ptof", text="past tense of other", targets=["other#other"])]
        with self.assertRaisesRegex(ValueError, "其他动词"):
            self.repair(doc, [["split", 1, {"pos": "verb"}]])
        with patch("followup._source_draft", return_value=doc):
            result = self.repair(doc, [["split", 1, {"pos": "verb"}]])
        self.assertNotIn("inflections", result["lexemes"][1])
        self.assertEqual(result["lexemes"][1]["senses"][0]["source"], source)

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
