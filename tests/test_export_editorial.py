import json
from pathlib import Path
import sys
import unittest
from urllib.parse import unquote

from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from export_editorial import ASSETS, align, direct_rule, filename, sense_candidates, validator


class EditorialTests(unittest.TestCase):
    def test_filename_roundtrip_on_case_insensitive_volume(self):
        words = ["Polish", "polish", "break in", "break-in", "break%20in", "../a", "à", "a\u0300"]
        names = [filename(w) for w in words]
        self.assertEqual(len(set(n.casefold() for n in names)), len(words))
        self.assertTrue(all(n.isascii() and "/" not in n for n in names))
        self.assertEqual([unquote(n[:-5]) for n in names], words)

    def test_source_evidence_is_not_publishable_content(self):
        edit = validator()
        final = Draft202012Validator(json.loads((ASSETS / "entry.v4.schema.json").read_text(encoding="utf-8")))
        origin = dict(book="oaldpe", lookup="test", node=1)
        definition = dict(en="a check", zh="检验")
        sense = dict(source=dict(origin, node=2, definitions=dict(en=["a check"])))
        lex = dict(pos="noun", source=origin, senseGroups=[dict(senses=[sense])])
        doc = dict(schemaVersion=4, headword="test", type="word", lexemes=[lex])
        edit.validate(doc)
        sense["definition"] = definition
        self.assertFalse(edit.is_valid(doc))
        sense["examples"] = [dict(en="The test took a minute.", zh="检验花了一分钟。")]
        edit.validate(doc)
        self.assertFalse(final.is_valid(doc))
        del lex["source"], sense["source"]
        final.validate(doc)
        self.assertFalse(final.is_valid(dict(doc, lexemes=[dict(lex, senses=[sense])])))
        for extra in (dict(id="s1"), dict(subsenses=[sense]), dict(tier="core"),
                      dict(levels=dict(longman=dict(spoken=1))),
                      dict(collocations=[dict(kind="group", slot="verb", items=["…"])])):
            bad = dict(lex, senses=[dict(sense, **extra)])
            del bad["senseGroups"]
            self.assertFalse(final.is_valid(dict(doc, lexemes=[bad])), extra)

    def test_shared_pattern_does_not_force_alignment(self):
        pattern = dict(kind="pattern", text="borrow something from somebody")
        def sense(i, zh):
            return dict(source=dict(node=i, facts=[pattern], definitions=dict(zh=[zh])))
        first, second = sense(1, "借用"), sense(2, "借钱")
        ox = dict(pos="verb", senses=[first, second])
        lm = dict(pos=["verb"], source=dict(node=3), senses=[sense(4, "借用")])
        align(dict(lexemes=[ox], longman=[lm]))
        self.assertEqual(first["longmanCandidates"], [dict(node=4, basis="gloss", match="借用")])
        self.assertNotIn("longmanNodes", first)
        self.assertNotIn("longmanCandidates", second)

    def test_grouped_expression_needs_independent_meaning_evidence(self):
        ox = dict(pos="verb", senses=[dict(source=dict(node=1))],
                  expressions=[dict(text="go and do something", senses=[
                      dict(source=dict(node=2, definitions=dict(zh=["竟然；居然"])))])])
        child = dict(source=dict(node=4, definitions=dict(zh=["去做某事"])))
        lm = dict(pos=["verb"], source=dict(node=3), senseGroups=[dict(
            source=dict(facts=[dict(kind="fixed_expression", text="go and do something")]),
            senses=[child])])
        doc = dict(lexemes=[ox], longman=[lm])
        candidates = sense_candidates(doc)[4]
        self.assertEqual(set(candidates), {2})
        self.assertIsNone(direct_rule(candidates))
        child["source"]["definitions"]["zh"] = ["竟然﹔倒是"]
        self.assertEqual(direct_rule(sense_candidates(doc)[4]), "expression_gloss")
        ox["senses"][0]["source"]["definitions"] = dict(zh=["倒是"])
        self.assertIsNone(direct_rule(sense_candidates(doc)[4]))

    def test_new_sense_requires_reason_and_excludes_external_match(self):
        check = validator()
        source = dict(book="oaldpe", lookup="turn", node=1)
        decision = dict(kind="new_sense", note="牛奶变酸，不带表语。")
        doc = dict(schemaVersion=4, headword="turn", type="word",
                   lexemes=[dict(pos="verb", source=source, senses=[dict(source=dict(source, node=2))])],
                   longman=[dict(source=dict(source, book="ldoce6"), senses=[
                       dict(source=dict(source, book="ldoce6", node=3), alignment=decision)])])
        check.validate(doc)
        decision["externalOxford"] = [source]
        self.assertFalse(check.is_valid(doc))
        decision.clear()
        decision["kind"] = "review"
        self.assertFalse(check.is_valid(doc))
