"""Cited duplicate repairs keep the first source and all distinct examples."""
from copy import deepcopy
from unittest import TestCase

import test_batch as fixture
import test_mode_b
from editorial_merge import merge_senses
from followup import apply_plan
from mode_b import entries, product
from word_v4 import build, prepare


def sense(n, book="oaldpe", **fields):
    return dict(source=dict(book=book, node=n), definition=dict(en="to check", zh="试"),
                examples=[dict(en=f"Test {n}.", zh=f"测试{n}。")], **fields)


class MergeTests(TestCase):
    setUp = test_mode_b.ModeBTests.setUp
    books = test_mode_b.ModeBTests.books

    def test_cited_replay_keeps_original_and_validates_product(self):
        self.books()
        prepare(self.root, "test", self.root)
        reply = deepcopy(fixture.REPLY)
        first, second = reply["lexemes"][0]["senses"]
        second["definition"] = deepcopy(first["definition"])
        second["examples"] = [dict(en="Will you test this?", zh="你来试一下好吗？")]
        doc = build(self.root, "test", reply=reply)[0]
        before = deepcopy(doc)

        def replay(evidence):
            plan = {"A": ["fix", "核实为重复义", len(evidence), [["merge", 1, {"from": 2}]]]}
            return apply_plan(doc, {"A": {}}, {"A": evidence}, plan, self.root)

        with self.assertRaisesRegex(ValueError, "依据"):
            replay([])
        evidence = [dict(url="https://example.org/test")]
        result = replay(evidence)
        self.assertEqual(doc, before)
        self.assertEqual(result, replay(evidence))
        a, b, expression = [s for *_, s in entries(doc)]
        kept, unchanged = [s for *_, s in entries(result)]
        self.assertEqual(kept, dict(a, examples=a["examples"] + b["examples"]))
        self.assertEqual(unchanged, expression)
        self.assertEqual(len(list(entries(product(result)))), 2)

    def test_original_ordinals_survive_pruning_and_fail_closed_on_reuse(self):
        groups = [dict(pattern="in | into", senses=[sense(1), sense(2)]),
                  dict(pattern="in", senses=[sense(3), sense(4), sense(5)])]
        doc = dict(lexemes=[dict(pos="verb", senseGroups=groups)])
        locations = list(entries(doc))
        merge_senses(doc, locations, 1, {"from": 3})
        merge_senses(doc, locations, 2, {"from": 4})
        self.assertEqual([s["source"]["node"] for *_, s in entries(doc)], [1, 2, 5])
        with self.assertRaisesRegex(ValueError, "移除"):
            merge_senses(doc, locations, 1, {"from": 4})
        groups[1]["pattern"] = "out"
        with self.assertRaisesRegex(ValueError, "句型"):
            merge_senses(doc, locations, 1, {"from": 5})
        groups[1]["pattern"] = "into"
        merge_senses(doc, locations, 1, {"from": 5})
        self.assertEqual(doc["lexemes"][0]["senseGroups"], groups[:1])

    def test_duplicate_idiom_can_keep_the_verb_without_deleting_the_noun(self):
        def lexeme(pos, node):
            leaf = sense(node + 2)
            leaf["source"]["definitions"] = {"en": ["to check"]}
            source = dict(book="oaldpe", node=node + 1, entry=node,
                          facts=[dict(kind="expression_title", text="test the test")])
            phrase = dict(text="test the test", type="idiom", source=source, senses=[leaf])
            return dict(pos=pos, source=dict(book="oaldpe", node=node),
                        senses=[sense(node)], expressions=[phrase])
        doc = dict(lexemes=[lexeme("noun", 1), lexeme("verb", 4)])
        locations = list(entries(doc))
        earlier = locations[1][-1]
        earlier["source"]["definitions"]["en"] = ["another meaning"]
        with self.assertRaises(ValueError):
            merge_senses(doc, locations, 4, {"from": 2})
        earlier["source"]["definitions"]["en"] = ["to check"]
        merge_senses(doc, locations, 4, {"from": 2})
        self.assertEqual([s["source"]["node"] for *_, s in entries(doc)], [1, 4, 6])
        self.assertIn(earlier["examples"][0], locations[-1][-1]["examples"])

    def test_alternatives_may_reverse_only_in_the_same_slot(self):
        groups = [dict(pattern="a/b with/against", senses=[sense(1)]),
                  dict(pattern="against/with a/b", senses=[sense(2)])]
        doc = dict(lexemes=[dict(pos="verb", senseGroups=groups)])
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "句型"):
            merge_senses(doc, locations, 1, {"from": 2})
        groups[1]["pattern"] = "a/b against/with"
        merge_senses(doc, locations, 1, {"from": 2})
        self.assertEqual(groups[0]["pattern"], "a/b with/against")
        self.assertEqual(len(list(entries(doc))), 1)

    def test_no_loss_of_qualifiers_variants_or_sibling_phrases(self):
        a = dict(type="idiom", text="bet the farm/ranch", senses=[sense(1)])
        b = dict(type="idiom", text="bet the ranch", senses=[sense(2)])
        c = dict(type="idiom", text="another phrase", senses=[sense(3)])
        lex = dict(pos="noun", senses=[sense(0)], expressions=[a, b, c])
        doc = dict(lexemes=[lex])
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "变体"):
            merge_senses(doc, locations, 2, {"from": 3})
        b.update(text="bet the ranch/farm", labels={"register": ["formal"]})
        with self.assertRaisesRegex(ValueError, "labels"):
            merge_senses(doc, locations, 2, {"from": 3})
        a["labels"] = deepcopy(b["labels"])
        merge_senses(doc, locations, 2, {"from": 3})
        self.assertEqual(lex["expressions"], [a, c])

    def test_nominal_phrase_requires_explicit_construction(self):
        phrase = dict(type="phrase", text="a houseful of something", senses=[sense(2, "ldoce6")])
        lex = dict(pos="noun", senses=[sense(1)], expressions=[phrase])
        doc = dict(lexemes=[lex])
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "patterns"):
            merge_senses(doc, locations, 1, {"from": 2})
        lex["senses"][0]["patterns"] = [dict(text=phrase["text"])]
        merge_senses(doc, locations, 1, {"from": 2})
        self.assertNotIn("expressions", lex)
        self.assertEqual(lex["senses"][0]["longmanNodes"], [2])

    def test_interjection_region_can_be_retained_on_the_matching_sense(self):
        first = dict(pos="interjection", senses=[sense(1), sense(2)])
        second = dict(pos="interjection", source=dict(book="ldoce6", node=12), longmanNodes=[12],
                      senses=[sense(3, "ldoce6")], labels={"region": ["American English"]})
        doc = dict(lexemes=[first, second])
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "labels"):
            merge_senses(doc, locations, 1, {"from": 3})
        first["senses"][0]["labels"] = deepcopy(second["labels"])
        merge_senses(doc, locations, 1, {"from": 3})
        self.assertEqual(doc["lexemes"], [first])
        self.assertNotIn("labels", first["senses"][1])

    def test_numeral_keeps_ordered_nodes_and_examples(self):
        keep = sense(1, longmanNodes=[7])
        drop = sense(2, "ldoce6", longmanNodes=[7, 8])
        drop["examples"].extend(keep["examples"])
        lex = dict(pos="noun", senses=[keep], longmanNodes=[11])
        numeral = dict(pos="numeral", senses=[drop], source=dict(book="ldoce6", node=12),
                       longmanNodes=[12], expressions=[dict(senses=[sense(3)])])
        doc = dict(lexemes=[lex, numeral])
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "独立词元"):
            merge_senses(doc, locations, 1, {"from": 2})
        del numeral["expressions"]
        merge_senses(doc, locations, 1, {"from": 2})
        self.assertEqual(doc["lexemes"], [lex])
        self.assertEqual(lex["longmanNodes"], [11, 12])
        self.assertEqual(keep["longmanNodes"], [7, 8, 2])
        self.assertEqual(keep["examples"], sense(1)["examples"] + sense(2)["examples"])

    def test_linking_verb_requires_source_grammar_and_keeps_the_other_senses(self):
        keep = dict(pos="linking_verb", senses=[sense(1), sense(2)], levels={"oxford": {"cefr": "A2"}})
        other = dict(pos="verb", source=dict(book="ldoce6", node=13), longmanNodes=[13],
                     senses=[sense(3, "ldoce6"), sense(4, "ldoce6")], levels={"longman": {"spoken": 1}})
        for s in other["senses"]:
            s["source"]["entry"] = 13
        row = dict(pos=["verb"], source=dict(node=13, facts=[]))
        doc = dict(lexemes=[keep, other], longman=[row])
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "独立词元"):
            merge_senses(doc, locations, 1, {"from": 3})
        row["source"]["facts"].append(dict(kind="grammar", text="[linking verb]"))
        merge_senses(doc, locations, 1, {"from": 3})
        self.assertEqual(other["senses"], [locations[3][-1]])
        self.assertEqual(len(doc["lexemes"]), 2)
        merge_senses(doc, locations, 2, {"from": 4})
        self.assertEqual(doc["lexemes"], [keep])
        self.assertEqual(set(keep["levels"]), {"oxford", "longman"})
        self.assertEqual(keep["senses"][1]["longmanNodes"], [4])

    def test_reject_bad_references_disparate_meanings_and_review_sources(self):
        for ordinal, fields in [(1, {"from": True}), (0, {"from": 2}), (1, {"from": 3}),
                                (1, {"from": 2, "source": {}}), (2, {"from": 1}), (1, {"from": 1})]:
            doc = dict(lexemes=[dict(senses=[sense(1), sense(2)])])
            with self.assertRaises(ValueError):
                merge_senses(doc, list(entries(doc)), ordinal, fields)
        for drop in (sense(1), sense(2, "review"), dict(sense(2), definition=dict(en="to check", zh="测"))):
            doc = dict(lexemes=[dict(senses=[sense(1), drop])])
            before = deepcopy(doc)
            with self.assertRaises(ValueError):
                merge_senses(doc, list(entries(doc)), 1, {"from": 2})
            self.assertEqual(doc, before)
