"""Evidence-backed redistribution of existing senses must preserve their original records."""
from copy import deepcopy
import unittest

import batch
from editorial_move import move_sense
from followup import apply_plan
from mode_b import entries, product


def oxford(pos):
    source = dict(book="oaldpe", lookup="test", node=1, facts=[dict(kind="pos", text=pos)])
    sense = dict(source=dict(book="oaldpe", lookup="test", node=2),
                 examples=[dict(en="Test.", zh="测试。")])
    return dict(pos=pos, source=source, pronunciations={"uk": [{"ipa": "test"}]}, senses=[sense])


def document(pos, supplement, count=1):
    entry = dict(source=dict(book="ldoce6", lookup="test", node=100), pos=[supplement],
                 senses=[dict(source=dict(book="ldoce6", lookup="test", entry=100,
                                          node=101+i, definitions={"en": ["test"]}))
                         for i in range(count)])
    extra = dict(source=deepcopy(entry["source"]), pos=supplement,
                 longmanNodes=[100], senses=deepcopy(entry["senses"]))
    for i, sense in enumerate(extra["senses"]):
        sense["examples"] = [dict(en=f"Test {i}.", zh=f"测试 {i}。")]
    return dict(type="word", headword="test", lexemes=[oxford(pos), extra], longman=[entry])


class MoveTests(unittest.TestCase):
    def test_oxford_idiom_changes_lexeme_only_as_a_whole(self):
        from editorial_move import rehome_expressions
        source = dict(book="oaldpe", node=3, entry=1,
                      facts=[dict(kind="expression_title", text="let go")])
        noun, verb = oxford("noun"), oxford("verb")
        verb["source"]["node"] = 4
        first, second = [deepcopy(noun["senses"][0]) for _ in range(2)]
        block = dict(source=source, text="let go", type="idiom", senses=[first, second])
        noun["expressions"] = [block]
        doc = dict(lexemes=[noun, verb])
        selected = {id(first)}
        moves = {id(block): (noun, block, verb, selected)}
        with self.assertRaises(ValueError):
            rehome_expressions(doc, moves)
        selected.add(id(second))
        rehome_expressions(doc, moves)
        self.assertNotIn("expressions", noun)
        self.assertIs(verb["expressions"][0], block)
        self.assertEqual(len(noun["senses"]), 1)

    def test_original_multiword_variant_can_become_a_phrase_once(self):
        lex = oxford("exclamation")
        leaf = deepcopy(lex["senses"][0])
        leaf["source"].update(node=3, facts=[dict(kind="variant", text="no test")])
        lex["senses"].append(leaf)
        doc = dict(headword="test", lexemes=[lex])
        locations = list(entries(doc))
        with self.assertRaises(ValueError):
            move_sense(doc, locations, 2, dict(expression="other test"))
        move_sense(doc, locations, 2, dict(expression="no test"))
        self.assertEqual(len(lex["senses"]), 1)
        self.assertEqual(lex["expressions"][0]["text"], "no test")
        self.assertIs(lex["expressions"][0]["senses"][0], leaf)
        with self.assertRaises(ValueError):
            move_sense(doc, locations, 2, dict(expression="no test"))

    def test_regroup_only_exact_unrestricted_expressions(self):
        doc = document("verb", "verb")
        ox, lm = doc["lexemes"]
        first = dict(type="idiom", text="test me", senses=ox.pop("senses"), source=ox["source"])
        extra = dict(type="phrase", text="test you", senses=lm["senses"], source=lm["source"])
        ox["expressions"] = [first, extra]
        doc["lexemes"] = [ox]
        locations = list(entries(doc))
        with self.assertRaisesRegex(ValueError, "原题"):
            move_sense(doc, locations, 2, dict(phrase=1))
        first.update(text="test me | test you", labels={"register": ["formal"]})
        with self.assertRaisesRegex(ValueError, "标签"):
            move_sense(doc, locations, 2, dict(phrase=1))
        first["senses"][0]["labels"] = first.pop("labels")
        move_sense(doc, locations, 2, dict(phrase=1))
        self.assertIs(first["senses"][1], lm["senses"][0])
        self.assertNotIn("labels", first["senses"][1])
        self.assertEqual(ox["expressions"], [first])
        with self.assertRaises(ValueError):
            move_sense(doc, locations, 2, dict(phrase=1))

    def test_number_headword_only_splits_senses_with_noun_evidence(self):
        doc = document("numeral", "noun", 2)
        primary, extra = doc["lexemes"]
        primary["longmanNodes"] = [100]
        source = doc["longman"][0]
        source["pos"] = ["number", "noun"]
        for item, original in zip(extra["senses"], source["senses"]):
            facts = [dict(kind="grammar", text="[countable]")]
            original["source"]["facts"] = item["source"]["facts"] = facts
        product(doc)
        extra["senses"][1]["source"]["facts"].clear()
        with self.assertRaisesRegex(ValueError, "增补词元"):
            product(doc)

    def test_homograph_needs_distinct_readings_in_both_regions(self):
        doc = document("exclamation", "adverb")
        primary, extra = doc["lexemes"]
        extra["pronunciations"] = {k: [dict(ipa="aɪ")] for k in ("uk", "us")}
        sense = deepcopy(primary["senses"][0])
        sense["source"]["node"] = 3
        primary["senses"].append(sense)
        locations = list(entries(doc))
        fields = dict(pos="adverb", pronunciations={"uk": [dict(ipa="əɪ")]})
        with self.assertRaises(ValueError):
            move_sense(doc, locations, 2, fields)
        fields["pronunciations"]["us"] = [dict(ipa="eɪ")]
        move_sense(doc, locations, 2, fields)
        product(doc)
        self.assertEqual(doc["lexemes"][1]["senses"], [sense])
        extra["pronunciations"]["us"] = [dict(ipa="eɪ")]
        with self.assertRaises(ValueError):
            product(doc)

    def test_oxford_into_existing_supplement_preserves_order(self):
        doc = document("exclamation", "adverb")
        primary, extra = doc["lexemes"]
        sense = deepcopy(primary["senses"][0])
        sense["source"]["node"] = 3
        sense["notes"] = [dict(type="usage", zh="方言")]
        primary["senses"].append(sense)
        expected = deepcopy([sense, *extra["senses"]])
        locations = list(entries(doc))
        move_sense(doc, locations, 2, {"lex": 2})
        product(doc)
        self.assertEqual(extra["senses"], expected)
        self.assertEqual(extra["source"], sense["source"])
        self.assertEqual(extra["longmanNodes"], [100])
        with self.assertRaises(ValueError):
            move_sense(doc, locations, 2, {"lex": 2})

    def test_all_supplements_leave_mixed_pos_or_none_do(self):
        doc = document("exclamation, noun", "noun", 2)
        primary, extra = doc["lexemes"]
        doc["lexemes"].pop()
        primary["longmanNodes"] = [100]
        primary["senses"].extend(deepcopy(extra["senses"]))
        locations = list(entries(doc))
        move_sense(doc, locations, 2, {"pos": "noun"})
        with self.assertRaises(ValueError):
            product(doc)
        move_sense(doc, locations, 3, {"lex": 2})
        product(doc)
        self.assertEqual(doc["lexemes"][1], extra)
        self.assertIn("pronunciations", primary)
        for change in (dict(longmanNodes=[]), dict(pos="noun"), dict(pos="verb, noun")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                bad = deepcopy(doc)
                bad["lexemes"][0].update(change)
                product(bad)

    def test_inflected_form_never_inherits_unrelated_paradigm(self):
        doc = document("verb", "verb")
        parent, extra = doc["lexemes"]
        doc["lexemes"].pop()
        parent["source"]["facts"].append(dict(kind="verb_form", text="past simple tested"))
        parent["inflections"] = dict(past=[dict(text="tested")])
        parent["expressions"] = [dict(text="test well", type="idiom", source=parent["source"],
                                      senses=parent.pop("senses"))]
        for item in (doc["longman"][0], extra):
            item["senses"][0]["source"]["facts"] = [dict(kind="reference", text="other")]
        parent.update(longmanNodes=[100], senses=deepcopy(extra["senses"]))
        move_sense(doc, list(entries(doc)), 1, {"pos": "verb"})
        product(doc)
        self.assertNotIn("senses", parent)
        self.assertIn("inflections", parent)
        self.assertEqual(doc["lexemes"][1], extra)
        doc["lexemes"][1]["senses"][0]["source"]["facts"][0]["text"] = "forged"
        with self.assertRaises(ValueError):
            product(doc)

    def test_interjections_can_combine_only_without_metadata_loss(self):
        doc = document("interjection", "interjection")
        primary, supplement = doc["lexemes"]
        supplement["notes"] = [dict(type="usage", zh="独立说明")]
        original = deepcopy(doc)
        with self.assertRaises(ValueError):
            move_sense(doc, list(entries(doc)), 2, {"lex": 1})
        self.assertEqual(doc, original)
        del supplement["notes"]
        expected = deepcopy(primary["senses"] + supplement["senses"])
        move_sense(doc, list(entries(doc)), 2, {"lex": 1})
        product(doc)
        self.assertEqual(doc["lexemes"], [primary])
        self.assertEqual(primary["senses"], expected)
        self.assertEqual(primary["longmanNodes"], [100])

    def test_new_oxford_pos_requires_distinct_target_and_keeps_explicit_ipa(self):
        doc = document("noun", "adverb")
        primary = doc["lexemes"][0]
        sense = deepcopy(primary["senses"][0])
        sense["source"]["node"] = 3
        primary["senses"].append(sense)
        locations = list(entries(doc))
        with self.assertRaises(ValueError):
            move_sense(doc, locations, 2, {"pos": "adverb"})
        ipa = {"uk": [{"ipa": "test"}]}
        move_sense(doc, locations, 2, {"pos": "verb", "pronunciations": ipa})
        product(doc)
        self.assertEqual(doc["lexemes"][1], dict(pos="verb", pronunciations=ipa,
                                                source=sense["source"], senses=[sense]))

    def test_requires_evidence_valid_identity_and_direct_main_sense(self):
        doc = document("noun", "adverb")
        with self.assertRaisesRegex(ValueError, "独立网页"):
            apply_plan(doc, {"q": {}}, {"q": []},
                       {"q": ["fix", "调整", 0, [["move", 2, {"lex": 1}]]]}, None)
        for index, target in [(0, {"lex": 2}), (True, {"lex": 2}), (2, {"lex": 1}),
                              (1, {"pos": "verb", "source": {}}), (1, {"pos": "unknown"}),
                              (1, {"lex": True}), (1, {"lex": 2}), (1, {"lex": 1})]:
            with self.subTest(index=index, target=target), self.assertRaises(ValueError):
                move_sense(doc, list(entries(doc)), index, target)
        lex = doc["lexemes"][0]
        lex["senseGroups"] = [dict(senses=lex.pop("senses"))]
        with self.assertRaises(ValueError):
            move_sense(doc, list(entries(doc)), 1, {"lex": 2})


if __name__ == "__main__":
    unittest.main()
