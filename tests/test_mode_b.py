"""Exercise the v4 file boundary with small, local dictionary records."""
from contextlib import closing, redirect_stderr
from copy import deepcopy
from io import StringIO
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "flashdict-proofreader/scripts"))
from extract_structure import extract
from export_editorial import grammar, repair_verb_table
from extract_phrase_links import SCHEMA, assemble, read_source
import proofread
import word_v4
from mode_b import addition_options, entries, merge, product, scope_usage, supplements, values
from word_v4 import EDITORIAL, FINAL, build, prepare, publish, read, write
from proofread import audit, review


OX = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
<span class="pos">verb</span></div>
<div class="shcut-g"><li class="sense"><span class="def">to try</span>
<span class="inflections">(plural <span class="inflected_form">tests</span>)</span></li></div>
<div class="shcut-g"><li class="sense"><span class="def">to check</span></li></div>
<span class="idm-g"><span class="idm">test the water</span>
<li class="sense"><span class="def">to assess interest</span></li></span></div>"""
LM = """<div><span class="entry"><span class="entryhead"><span class="hwd">test</span>
<span class="pos">verb</span><span class="gram">[transitive]</span></span>
<span class="sense"><span class="gram">[no passive]</span>
<span class="subsense"><span class="def">to challenge</span></span>
<span class="subsense"><span class="gram">[intransitive]</span></span></span>
<span class="sense"><span class="lexunit">test for</span></span>
<span class="runon"><span class="deriv">testing</span><span class="gram">[uncountable]</span>
</span></span></div>"""


def body(text, **extra):
    return dict(definition=dict(zh=text, en="to check"),
                examples=[dict(en="We test this daily.", zh="我们每天都测。")], **extra)


class ModeBTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reply = dict(lexemes=[dict(senses=[body("试"), body("测"), body("考验", source="L1")],
                                        expressions=[dict(senses=[body("试探")])])])

    def books(self, ox=None, lm=None):
        for book, pages in (("oaldpe", ox or {"test": OX}), ("ldoce6", lm or {"test": LM})):
            with closing(sqlite3.connect(self.root / (book + ".sqlite"))) as db:
                extract(db, book, [(key.encode(), text.encode()) for key, text in pages.items()])
                db.commit()

    def test_duplicate_ing_rows_move_with_ipa_only_for_regular_pairs(self):
        ing = dict(text="racing", pronunciations={"uk": [{"ipa": "ˈreɪsɪŋ"}]})
        rows = [dict(text="raced"), ing]
        forms = dict(past=rows, pastParticiple=deepcopy(rows))
        for other in (dict(past=rows), dict(forms, presentParticiple=[ing]),
                      dict(forms, pastParticiple=[dict(text="raced")])):
            before = deepcopy(other)
            repair_verb_table("race", other)
            self.assertEqual(other, before)
        repair_verb_table("race", forms)
        self.assertEqual(forms, dict(past=rows[:1], pastParticiple=rows[:1], presentParticiple=[ing]))

    def test_local_pos_separates_uses_but_ignores_nested_labels(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
        <span class="pos">adjective</span><span class="grammar">[only before noun]</span></div>
        <div class="sense"><span class="x"><span class="pos">verb</span></span></div>
        <div class="sense"><span class="v">the test</span><span class="pos">noun</span></div>
        <div class="sense"><span class="v">-tested</span><span class="use">(in adjectives )</span></div>
        </div>"""
        self.books({"test": ox})
        doc = prepare(self.root, "test", self.root)
        adj, noun, suffix = doc["lexemes"]
        self.assertEqual([adj["pos"], noun["pos"], suffix["pos"]], ["adjective", "noun", "combining_form"])
        self.assertEqual(adj["grammar"]["position"], "only_before_noun")
        for lex, form in [(noun, "the test"), (suffix, "-tested")]:
            self.assertNotIn("grammar", lex)
            self.assertEqual(lex["senses"][0]["patterns"], [{"text": form}])

    def test_inflection_pointer_has_no_unrelated_verb_content(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
        <span class="pos">verb</span><span class="grammar">[transitive]</span></div>
        <div class="sense"><span class="def">to try</span></div>
        <div class="sense"><span class="xrefs" xt="ptof">
        <a class="Ref" href="entry://other#one">past tense of other</a></span></div></div>"""
        self.books({"test": ox})
        doc = prepare(self.root, "test", self.root)
        main, pointer = doc["lexemes"]
        self.assertEqual(pointer["relations"], [dict(type="inflection_of", text="other")])
        self.assertNotIn("grammar", pointer)
        self.assertIn("grammar", main)
        self.assertNotIn("词元2", dict(addition_options(doc))["L1"])

    def test_scoped_defaults_preserve_explicit_values_and_legacy_documents(self):
        self.assertEqual(grammar(["[plural]"]), {"number": "plural_only"})
        self.assertNotIn("number", grammar(["[uncountable, plural]"]))
        self.books()
        doc = prepare(self.root, "test", self.root)
        lex = doc["lexemes"][0]
        lex["grammar"] = {"transitivity": "intransitive"}
        lex["labels"] = {"region": ["British English"], "sensitivity": ["offensive"]}
        list(entries(doc))[1][-1]["labels"] = {"region": ["North American English"]}
        legacy = deepcopy(doc)
        del legacy["structureVersion"]
        merge(legacy, self.reply)
        self.assertIn("grammar", legacy["lexemes"][0])
        merge(doc, self.reply)
        self.assertNotIn("structureVersion", product(doc))
        first, second, extra, phrase = [s for *_, s in entries(doc)]
        self.assertEqual(lex["labels"], {"sensitivity": ["offensive"]})
        self.assertNotIn("grammar", lex)
        self.assertEqual(first["labels"]["region"], ["British English"])
        self.assertEqual(second["labels"]["region"], ["North American English"])
        self.assertEqual(first["grammar"]["transitivity"], "intransitive")
        self.assertEqual(extra["grammar"]["transitivity"], "transitive")
        self.assertNotIn("labels", extra)
        self.assertNotIn("grammar", phrase)
        before = deepcopy(doc)
        scope_usage(doc)
        self.assertEqual(doc, before)

    def test_reviewed_additions_keep_evidence_out_of_the_dictionary(self):
        self.books(ox={"test": OX.replace('<div class="shcut-g">', '').replace('</li></div>', '</li>')})
        doc = prepare(self.root, "test", self.root)
        merge(doc, self.reply)
        source = dict(book="review", lookup="test", node=5, pos="verb",
                      url="https://example.org/test", reason="查证动词")
        senses = doc["lexemes"][0]["senses"]
        senses.append(body("补义", source=source))
        EDITORIAL.validate(doc)
        result = product(doc)
        FINAL.validate(result)
        self.assertEqual(result["lexemes"][0]["senses"][-1], body("补义"))
        for key, value in [("lookup", "other"), ("pos", "noun"), ("url", ""), ("reason", " ")]:
            with patch.dict(source, {key: value}), self.assertRaisesRegex(ValueError, "查证"):
                product(doc)
        senses.append(deepcopy(senses[-1]))
        with self.assertRaisesRegex(ValueError, "查证"):
            product(doc)
        senses.pop()
        senses.insert(0, senses.pop())
        with self.assertRaisesRegex(ValueError, "末尾"):
            product(doc)

    def test_reviewed_sense_in_grouped_entry_has_its_own_final_group(self):
        self.books()
        doc = prepare(self.root, "test", self.root)
        merge(doc, self.reply)
        source = dict(book="review", lookup="test", node=3, pos="verb",
                      url="https://example.org/test", reason="核实新义")
        groups = doc["lexemes"][0]["senseGroups"]
        group = dict(senses=[body("新义", source=source)])
        groups.append(group)
        EDITORIAL.validate(doc)
        FINAL.validate(product(doc))
        with patch.dict(group, pattern="other"), self.assertRaisesRegex(ValueError, "无标题组"):
            product(doc)
        groups.insert(0, groups.pop())
        with self.assertRaisesRegex(ValueError, "末尾"):
            product(doc)

    def test_reviewed_new_pos_and_phrase_are_bound_to_source(self):
        self.books()
        doc = prepare(self.root, "test", self.root)
        merge(doc, self.reply)
        source = dict(book="review", lookup="test", node=9, pos="noun",
                      url="https://example.org/test", reason="查证名词")
        lex = dict(source=source, pos="noun", senses=[body("检查", source=source)])
        doc["lexemes"].append(lex)
        phrase = dict(source=dict(source, title="final test", node=10), type="phrase", text="final test")
        phrase["senses"] = [body("最后检查", source=phrase["source"])]
        lex["expressions"] = [phrase]
        EDITORIAL.validate(doc)
        FINAL.validate(product(doc))
        with patch.dict(phrase, text="other test"), self.assertRaisesRegex(ValueError, "查证"):
            product(doc)
        with patch.dict(lex, pos="verb"), self.assertRaisesRegex(ValueError, "重复"):
            product(doc)
        lex["senses"][0]["source"] = dict(source, node=23)
        with self.assertRaisesRegex(ValueError, "同来源"):
            product(doc)

    def test_manual_title_needs_exact_source_and_stays_editorial(self):
        from mode_b import added_sense, origin
        lm = LM.replace("test for</span>", 'test (something) now</span><span class="def">do this</span>')
        self.books(lm={"test": lm})
        doc = prepare(self.root, "test", self.root)
        merge(doc, self.reply)
        row = supplements(doc)["L3"]
        sense = added_sense(doc, row)
        sense.update(body("新义"))
        block = dict(source=origin(row[2]), type="phrase", text="test (something) now", senses=[sense])
        doc["lexemes"][0]["expressions"].append(block)
        with self.assertRaisesRegex(ValueError, "固定表达"):
            product(doc)
        block["titleReview"] = "原书标题含可选宾语，已核对词头和词性"
        EDITORIAL.validate(doc)
        entry = product(doc)
        FINAL.validate(entry)
        self.assertNotIn("titleReview", entry["lexemes"][0]["expressions"][-1])
        block["text"] = "test now"
        with self.assertRaisesRegex(ValueError, "固定表达"):
            product(doc)

    def test_scoped_longman_title_must_remain_on_the_correct_leaf(self):
        from mode_b import added_sense
        title = "test (something) now"
        lm = LM.replace("test for</span>", title + '</span><span class="def">do this</span>')
        self.books(lm={"test": lm})
        doc = prepare(self.root, "test", self.root)
        merge(doc, self.reply)
        sense = added_sense(doc, supplements(doc)["L3"])
        sense.update(body("新义"), patterns=[{"text": title}])
        block = doc["lexemes"][0]["expressions"][0]
        block["senses"].append(sense)
        with self.assertRaisesRegex(ValueError, "固定表达"):
            product(doc)
        block["titleReview"] = "分义原题 " + title
        self.assertNotIn("titleReview", product(doc)["lexemes"][0]["expressions"][0])
        sense["patterns"][0]["text"] = "test now"
        with self.assertRaisesRegex(ValueError, "固定表达"):
            product(doc)

    def test_reviewed_particle_title_requires_the_same_source_and_word_order(self):
        from mode_b import reviewed_title
        doc = dict(type="phrasal_verb", headword="get off", structureVersion=1)
        lex = dict(longmanNodes=[5])
        fact = dict(kind="fixed_expression", text="get somebody off")
        sense = dict(source=dict(entry=5, facts=[fact], definitions={"en": ["a definition"]}))
        self.assertEqual(reviewed_title(doc, lex, {}, sense), "get somebody off")
        self.assertIsNone(reviewed_title(doc, dict(longmanNodes=[4]), {}, sense))
        for text in ("off you get", "get somebody on"):
            fact["text"] = text
            self.assertIsNone(reviewed_title(doc, lex, {}, sense))

    def test_phrasal_group_needs_exact_spelling_and_unrestricted_oxford_frame(self):
        from mode_b import matching_phrasal_group
        title = "run over something"
        doc = dict(type="phrasal_verb")
        group = dict(pattern=title, source=dict(book="oaldpe", facts=[dict(kind="expression_title", text=title)]),
                     senses=[dict(source=dict(book="oaldpe"))])
        lex = dict(pos="verb", senseGroups=[group], longmanNodes=[1])
        row = (dict(pos=["verb"], source=dict(node=1)), {},
               dict(source=dict(facts=[dict(kind="fixed_expression", text=title)])))
        self.assertIs(matching_phrasal_group(doc, lex, row), group)
        with patch.dict(group, pattern="run somebody over"):
            self.assertIsNone(matching_phrasal_group(doc, lex, row))
        with patch.dict(group, labels={"register": ["formal"]}):
            self.assertIsNone(matching_phrasal_group(doc, lex, row))
        self.assertIsNone(matching_phrasal_group(doc, dict(lex, longmanNodes=[2]), row))

    def test_embedded_phrasal_heading_cannot_use_a_siblings_sense(self):
        from mode_b import reviewed_title
        fact = dict(kind="fixed_expression", text="play somebody along")
        leaf = dict(source=dict(node=21, entry=10, facts=[fact], definitions={"en": ["deceive"]}))
        nested = dict(source=dict(node=20, entry=10), senses=[leaf])
        doc = dict(type="phrasal_verb", headword="play along", structureVersion=1, longman=[nested])
        lex = dict(longmanNodes=[20])
        self.assertEqual(reviewed_title(doc, lex, {}, leaf), fact["text"])
        self.assertIsNone(reviewed_title(doc, dict(longmanNodes=[30]), {}, leaf))
        self.assertIsNone(reviewed_title(doc, lex, {}, dict(source=dict(leaf["source"], node=22))))

    def test_missing_pos_frames_require_matching_title_and_source_pos(self):
        from mode_b import added_sense, main_frame, missing_pos
        lex = dict(pos="adjective", source=dict(book="oaldpe"))
        doc = dict(type="word", headword="test", structureVersion=1, lexemes=[lex])
        fact = dict(kind="fixed_expression", text="play test")
        sense = dict(source=dict(definitions=["a game"], facts=[fact]))
        entry = dict(pos=["noun"], senses=[sense])
        row = (entry, entry, sense)
        self.assertEqual(main_frame(doc, row), "play test")
        lex["pos"] = "noun"
        self.assertIsNone(main_frame(doc, row))
        entry["pos"] = ["verb"]
        fact["text"] = "be tested"
        self.assertEqual(added_sense(doc, row)["grammar"]["voice"], "passive_only")
        fact["text"] = "be retested"
        self.assertIsNone(main_frame(doc, row))
        entry["pos"] = ["adjective", "adverb"]
        self.assertEqual(missing_pos(doc, entry), "adjective, adverb")
        lex["pos"] = "adjective"
        self.assertEqual(missing_pos(doc, entry), "adverb")
        entry["senses"].append(sense)
        self.assertIsNone(missing_pos(doc, entry))

    def test_attested_article_frame_can_supply_missing_noun(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
        <span class="pos">adjective</span></div><div class="sense"></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">test</span>
        <span class="pos">noun</span></div><div class="sense"><span class="lexunit">the test</span>
        <span class="def">a trial</span></div></div>"""
        self.books({"test": ox}, {"test": lm})
        doc = prepare(self.root, "test", self.root)
        self.assertIn("牛津缺 noun", dict(addition_options(doc))["L1"])
        merge(doc, dict(lexemes=[dict(senses=[body("测试的")]), dict(senses=[body("试验", source="L1")])]))
        noun = doc["lexemes"][1]
        self.assertEqual(noun["senses"][0].pop("patterns"), [dict(text="the test")])
        with self.assertRaisesRegex(ValueError, "句型"):
            product(doc)

    def test_regional_pair_and_cross_pos_synonym(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
        <span class="pos">adjective</span><span class="v">tested</span>
        <span class="labels">(both British English)</span></div>
        <div class="sense"><span class="xrefs" xt="syn"><a class="Ref" href="entry://try#one">
        <span class="xr-g"><span class="xh">try</span></span></a></span></div></div>"""
        self.books({"test": ox, "try": OX.replace("test</h1>", "try</h1>")})
        doc = prepare(self.root, "test", self.root)
        merge(doc, dict(lexemes=[dict(senses=[body("测试的")])]))
        lex = doc["lexemes"][0]
        self.assertEqual(doc["variants"], ["tested"])
        self.assertEqual(lex["labels"]["region"], ["British English"])
        self.assertNotIn("relations", lex["senses"][0])
        self.assertTrue(values(lex["senses"][0], "syn"))

    def test_present_participle_frame_requires_attested_spelling(self):
        self.books(lm={"test": LM.replace("test for</span>",
                                          "be testing</span><span class='def'>to be difficult</span>")})
        doc = prepare(self.root, "test", self.root)
        lex = doc["lexemes"][0]
        self.assertNotIn("add_sense", dict(addition_options(doc))["L3"])
        lex["inflections"] = {"presentParticiple": [dict(text="testing")]}
        self.assertIn("add_sense", dict(addition_options(doc))["L3"])
        self.reply["lexemes"][0]["senses"].append(body("有难度", source="L3"))
        merge(doc, self.reply)
        extra = lex["senseGroups"][-1]["senses"][-1]
        self.assertEqual(extra["patterns"], [dict(text="be testing")])

    def test_proofreader_flags_ambiguous_aliases_and_shared_tables(self):
        self.books()
        doc = prepare(self.root, "test", self.root)
        merge(doc, self.reply)
        lex = doc["lexemes"][0]
        for *_, sense in list(entries(doc))[:2]:
            sense["collocations"] = [dict(kind="group", slot="noun", items=["object"])]
        phrase = lex["expressions"][0]
        phrase["text"] = "try/test the water"
        lex["expressions"].append(dict(deepcopy(phrase), text="test/try the water"))
        hints = proofread.check(doc, self.root)["structureHints"]
        self.assertTrue(any("搭配表" in h for h in hints))
        self.assertTrue(any("短语变体" in h for h in hints))
        self.assertEqual(len(lex["expressions"]), 2)

    def test_prepare_merge_rebuild(self):
        self.books()
        doc = prepare(self.root, "test", self.root)
        job = self.root / "jobs/test"
        text = (job / "author.txt").read_text(encoding="utf8")
        self.assertNotIn("uncountable", text)
        self.assertEqual(values(doc["longman"][0], "run_on"), ["testing"])
        self.assertEqual(values(next(entries(doc))[-1], "inflection"), ["tests"])
        write(job / "source.json", self.reply)
        self.assertNotIn("longmanCandidates", doc["lexemes"][0])
        edited, used = build(self.root, "test")
        self.assertEqual(used, {"L1"})
        self.assertFalse((self.root / "checks").exists())
        report = audit(self.root, edited, self.root)
        prompt = (self.root / "checks/test.audit.txt").read_text(encoding="utf8")
        self.assertIn("正文已增补自 L1", prompt)
        self.assertIn("O3 to assess interest", prompt)
        self.assertNotIn("O4 ", prompt)
        self.assertIn('"publishedUsage":', prompt)
        self.assertIn('"transitivity": "transitive"', prompt)
        self.assertEqual(report["additions"][0]["source"], "L1")
        self.assertTrue(any(x["match"] == "exact" for x in report["overlap"]))
        self.assertFalse(report["longman"][0]["candidates"])
        self.assertEqual(edited, read(self.root / "editorial/test.json"))
        published = read(self.root / "dictionary/test.json")
        self.assertNotIn("longman", published)
        self.assertNotIn("source", published["lexemes"][0])
        self.assertNotIn("inflections", published["lexemes"][0])
        senses = [s for *_, s in entries(published)]
        self.assertEqual([s["definition"]["zh"] for s in senses], ["试", "测", "考验", "试探"])
        self.assertEqual(senses[2]["grammar"], dict(transitivity="transitive", voice="no_passive"))
        with self.assertRaises(FileExistsError):
            prepare(self.root, "test", self.root)
        with self.assertRaisesRegex(ValueError, "已有正文"):
            build(self.root, "test")
        review(self.root, edited, "quiz")
        next(entries(edited))[-1]["definition"]["zh"] = "试用"
        publish(self.root, product(edited))
        self.assertIn("试用", (self.root / "preview/test.html").read_text(encoding="utf8"))
        with self.assertRaisesRegex(ValueError, "不一致"):
            review(self.root, edited, "score")

    def test_optional_explanation_follows_definition_in_main_extra_and_phrase(self):
        self.books()
        prepare(self.root, "test", self.root)
        item = self.reply["lexemes"][0]
        item["senses"][0]["explanation"] = {"en": "A < B & C"}
        item["senses"][2]["explanation"] = {"en": "to challenge"}
        item["expressions"][0]["senses"][0]["explanation"] = {"en": "to assess interest"}
        edited, _ = build(self.root, "test", reply=self.reply)
        final = read(self.root / "dictionary/test.json")
        self.assertEqual(product(edited), final)
        self.assertNotIn("explanation", list(entries(final))[1][-1])
        page = (self.root / "preview/test.fragment.html").read_text()
        self.assertEqual(page.count('class="explanation-en"'), 3)
        self.assertLess(page.index('class="def-en"'), page.index("A &lt; B &amp; C"))
        self.assertLess(page.index("A &lt; B &amp; C"), page.index('class="examples"'))
        report = audit(self.root, edited, self.root)
        self.assertEqual({h["sense"] for h in report["overlap"] if h["field"] == "explanation"}, {3, 4})
        self.assertIn('"explanation": {"en": "A < B & C"}', (self.root / "checks/test.audit.txt").read_text())

    def test_explanation_cannot_replace_definition_or_include_extra_fields(self):
        self.books()
        doc = prepare(self.root, "test", self.root)
        next(entries(doc))[-1]["explanation"] = {"en": "This needs a definition."}
        self.assertFalse(EDITORIAL.is_valid(doc))
        edited, _ = build(self.root, "test", reply=self.reply)
        for value in ("text", {}, {"en": "  "}, {"zh": "讲解"}, {"en": "Text", "zh": "讲解"},
                      {"en": "Text", "priority": "low"}, {"priority": "high"}):
            with self.subTest(value=value):
                next(entries(edited))[-1]["explanation"] = value
                self.assertFalse(EDITORIAL.is_valid(edited))
                self.assertFalse(FINAL.is_valid(product(edited)))

    def test_audit_exposes_published_patterns_collocations_and_labels(self):
        lex = {"labels": {"attitude": ["approving"]}}
        sense = {"patterns": [{"text": "without delay"}],
                 "collocations": [{"kind": "group", "slot": "phrases", "items": ["the chemist’s"]}],
                 "source": {"book": "oaldpe"}}
        fields = proofread.published_usage(lex, lex, lex, sense)
        self.assertEqual(fields["lexeme"], lex)
        self.assertEqual(set(fields["sense"]), {"patterns", "collocations"})
        self.assertEqual(set(fields), {"lexeme", "sense"})

    def test_reject_unowned_fields_missing_rows_and_ambiguous_additions(self):
        self.books()
        doc = prepare(self.root, "test", self.root)
        item = self.reply["lexemes"][0]
        for rows in ([body("试")], [body("试", grammar={}), body("测")],
                     [*item["senses"], body("重复", source="L1")],
                     [*item["senses"], body("未知", source="L99")],
                     [*item["senses"], body("短语", source="L3")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                merge(deepcopy(doc), dict(lexemes=[dict(item, senses=rows)]))
        item["senses"][-1]["source"] = "L2"
        merge(doc, self.reply)
        self.assertEqual(doc["lexemes"][0]["senseGroups"][-1]["senses"][0]["grammar"],
                         dict(transitivity="intransitive", voice="no_passive"))

    def test_phrase_only_lexeme_and_reference_only_evidence(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">light</h1>
        <span class="pos">adverb</span></div><div class="idm-g"><span class="idm">travel light</span>
        <div class="sense"><span class="def">with little luggage</span></div></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">light</span></div>
        <a class="crossref" href="entry://travel">see travel light</a></div>"""
        self.books({"light": ox}, {"light": lm, "test": LM})
        doc = prepare(self.root, "light", self.root)
        self.assertEqual(supplements(doc), {})
        job = self.root / "jobs/light"
        self.assertIn("see travel light", (job / "author.txt").read_text())
        write(job / "source.json", dict(lexemes=[dict(senses=[], expressions=[dict(senses=[body("轻装")])])]))
        edited, _ = build(self.root, "light")
        self.assertNotIn("senses", edited["lexemes"][0])
        self.assertEqual(len(list(entries(edited))), 1)
        self.assertIn("travel light", (self.root / "preview/light.html").read_text())
        del edited["longman"][0]["source"]["facts"]
        self.assertFalse(EDITORIAL.is_valid(edited))
        del edited["lexemes"][0]["expressions"]
        self.assertFalse(FINAL.is_valid(product(edited)))

    def test_reference_only_oxford_lexeme(self):
        ref = """<div class="entry"><div class="webtop"><h1 class="headword">tear</h1>
        <span class="pos">verb</span></div><ul class="pvrefs"><li>
        <a class="Ref" href="entry://tear-up#second"><span class="xh">tear up</span><span
        class="xhm">2</span></a></li></ul></div>"""
        self.books({"tear": ref, "test": OX})
        doc = prepare(self.root, "tear", self.root)
        job = self.root / "jobs/tear"
        self.assertIn("独立成条 tear up", (job / "author.txt").read_text())
        write(job / "source.json", dict(lexemes=[dict(senses=[])]))
        edited, _ = build(self.root, "tear")
        self.assertEqual(list(entries(edited)), [])
        facts = edited["lexemes"][0]["source"]["facts"]
        self.assertEqual([f["targets"] for f in facts if f["kind"] == "pvref"], [["tear-up#second"]])
        page = (self.root / "preview/tear.html").read_text()
        self.assertIn('href="entry://tear%20up"', page)
        self.assertNotIn('class="sense"', page)
        with self.assertRaisesRegex(ValueError, "已有正文"):
            build(self.root, "tear")
        doc["lexemes"][0]["relations"][0]["type"] = "see_also"
        self.assertFalse(EDITORIAL.is_valid(doc))
        self.assertFalse(FINAL.is_valid(product(doc)))

    def test_additions_use_separate_main_and_expression_sequences(self):
        self.books(lm={"test": LM.replace("test for", "test the water")})
        prepare(self.root, "test", self.root)
        self.reply["lexemes"][0]["expressions"][0]["senses"].append(body("试水", source="L3"))
        write(self.root / "jobs/test/source.json", self.reply)
        doc, used = build(self.root, "test")
        self.assertEqual(used, {"L1", "L3"})
        report = audit(self.root, doc, self.root)
        self.assertEqual([(r["sense"], r["source"]) for r in report["additions"]], [(3, "L1"), (5, "L3")])
        doc["lexemes"][0]["expressions"][0]["senses"].reverse()
        with self.assertRaisesRegex(ValueError, "末尾"):
            product(doc)

    def test_fixed_subsenses_share_a_phrase_and_keep_their_own_register(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">asleep</h1>
        <span class="pos">adjective</span></div><div class="sense"><span class="def">sleeping</span>
        </div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">asleep</span>
        <span class="pos">adjective</span><span class="gram">[not before noun]</span></div>
        <div class="sense"><span class="lexunit">fall asleep</span>
        <div class="subsense"><span class="def">start sleeping</span></div>
        <div class="subsense"><span class="registerlab">literary</span>
        <span class="def">die</span></div></div></div>"""
        self.books({"asleep": ox}, {"asleep": lm})
        prepare(self.root, "asleep", self.root)
        self.assertIn("L2 fall asleep", (self.root / "jobs/asleep/author.txt").read_text())
        reply = dict(lexemes=[dict(senses=[body("睡着的"), body("入睡", source="L1"), body("长眠", source="L2")])])
        edited, used = build(self.root, "asleep", reply=reply)
        self.assertEqual(used, {"L1", "L2"})
        lex, = product(edited)["lexemes"]
        self.assertEqual(len(lex["senses"]), 1)
        phrase, = lex["expressions"]
        self.assertEqual(phrase["text"], "fall asleep")
        self.assertNotIn("source", phrase)
        first, second = phrase["senses"]
        self.assertNotIn("labels", first)
        self.assertNotIn("grammar", second)
        self.assertEqual(second["labels"]["register"], ["literary"])
        self.assertEqual(second["definition"]["zh"], "长眠")
        self.assertEqual(len(audit(self.root, edited, self.root)["additions"]), 2)
        edited["lexemes"][0]["expressions"][0]["text"] = "half asleep"
        with self.assertRaisesRegex(ValueError, "固定表达"):
            product(edited)

    def test_routed_fixed_expression_reuses_existing_title_after_oxford_rows(self):
        lm = LM.replace("test for</span>", 'test the water</span><span class="def">try it first</span>')
        self.books(lm={"test": lm})
        doc = prepare(self.root, "test", self.root)
        self.reply["lexemes"][0]["senses"].append(body("试水", source="L3"))
        merge(doc, self.reply)
        phrase, = product(doc)["lexemes"][0]["expressions"]
        self.assertEqual([s["definition"]["zh"] for s in phrase["senses"]], ["试探", "试水"])

    def test_case_distinguishes_phrases_and_alternatives_are_not_invented(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">mob</h1>
        <span class="pos">noun</span></div><div class="sense"><span class="def">a crowd</span></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">mob</span>
        <span class="pos">noun</span></div>""" + "".join(
            f'<div class="sense"><span class="lexunit">{title}</span><span class="def">a group</span></div>'
            for title in ("the Mob", "the mob", "a/the mob")) + "</div>"
        self.books({"mob": ox}, {"mob": lm})
        doc = prepare(self.root, "mob", self.root)
        rows = [body("人群"), body("黑手党", source="L1"), body("民众", source="L2")]
        with self.assertRaisesRegex(ValueError, "固定表达"):
            merge(deepcopy(doc), dict(lexemes=[dict(senses=[*rows, body("不明", source="L3")])]))
        merge(doc, dict(lexemes=[dict(senses=rows)]))
        self.assertEqual([b["text"] for b in product(doc)["lexemes"][0]["expressions"]], ["the Mob", "the mob"])

    def test_shared_slash_title_is_one_sourced_expression(self):
        title = "bob/dunk/dip for apples"
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">apple</h1>
        <span class="pos">noun</span></div><div class="sense"><span class="def">fruit</span></div></div>"""
        lm = f"""<div class="entry"><div class="entryhead"><span class="hwd">apple</span>
        <span class="pos">noun</span></div><div class="sense"><span class="lexunit">{title}</span>
        <span class="def">play a game</span></div></div>"""
        self.books({"apple": ox}, {"apple": lm})
        draft = prepare(self.root, "apple", self.root)
        prompt = (self.root / "jobs/apple/author.txt").read_text()
        self.assertIn("L1 " + title, prompt.split("分义与用法参考")[0])
        from mode_b import author_text, phrase_block
        lex = draft["lexemes"][0]
        lex["expressions"] = [dict(text="dip for apples", senses=[])]
        self.assertNotIn("L1 " + title, author_text(draft).split("分义与用法参考")[0])
        with self.assertRaisesRegex(ValueError, "部分重合"):
            phrase_block(draft, lex, supplements(draft)["L1"])
        reply = dict(lexemes=[dict(senses=[body("苹果"), body("咬苹果", source="L1")])])
        doc, used = build(self.root, "apple", reply=reply)
        self.assertEqual(used, {"L1"})
        block, = doc["lexemes"][0]["expressions"]
        self.assertEqual(block["text"], title)
        self.assertIn(title, (self.root / "preview/apple.html").read_text())
        block["text"] = "bob for apples"
        with self.assertRaisesRegex(ValueError, "固定表达"):
            product(doc)

    def test_partial_overlap_between_new_phrases_is_held_for_audit(self):
        titles = ["high watermark", "high/low watermark"]
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">watermark</h1>
        <span class="pos">noun</span></div><div class="sense"><span class="def">mark</span></div></div>"""
        lm = '<div class="entry"><div class="entryhead"><span class="hwd">watermark</span><span class="pos">noun</span></div>'
        lm += "".join(f'<div class="sense"><span class="lexunit">{title}</span>'
                      '<span class="def">level</span></div>' for title in titles) + '</div>'
        self.books({"watermark": ox}, {"watermark": lm})
        prepare(self.root, "watermark", self.root)
        rows = [body("水印"), body("高潮线", source="L1"), body("潮线", source="L2")]
        doc, used = build(self.root, "watermark", reply=dict(lexemes=[dict(senses=rows)]))
        self.assertEqual(used, {"L1"})
        self.assertEqual(doc["lexemes"][0]["expressions"][0]["text"], titles[0])
        self.assertEqual(audit(self.root, doc, self.root, scope={"watermark"})["held"], ["L2"])

    def test_source_routing_keeps_frames_and_holds_compounds_for_other_entries(self):
        from audit_contract import longman_decision
        compound = OX.replace("test", "pre-test").replace("verb", "noun")
        titles = ["test $50/£2,000 etc", "put somebody to the test", "pre-test/post-test", "test ...?"]
        forms = "".join(f'<span class="sense"><span class="lexunit">{title}</span>'
                        '<span class="def">meaning</span></span>' for title in titles)
        lm = LM.replace('<span class="sense"><span class="lexunit">test for</span></span>', forms)
        self.books({"test": OX, "pre-test": compound}, {"test": lm})
        prepare(self.root, "test", self.root)
        draft = self.reply["lexemes"][0]
        draft["expressions"][0]["title"] = "test the water"
        draft["senses"].extend(body(t, source=f"L{i}") for i, t in enumerate(titles, 3))
        doc, used = build(self.root, "test", reply=self.reply)
        self.assertEqual(used, {"L1", "L3", "L4"})
        lex = doc["lexemes"][0]
        self.assertEqual(lex["expressions"][-1]["text"], titles[1])
        self.assertEqual(lex["senseGroups"][-1]["senses"][-1]["patterns"], [dict(text=titles[0])])
        report = audit(self.root, doc, self.root, scope={"test"})
        self.assertEqual(report["held"], ["L5", "L6"])
        refs = report["crossReferences"]
        self.assertEqual([(r["headword"], r["pos"], r["inScope"], r["compiled"]) for r in refs],
                         [("pre-test", ["noun"], False, False)])
        longman_decision("L5", ["supplement", ["pre-test"], "来源支持"], 4, refs)
        with self.assertRaisesRegex(ValueError, "成品义"):
            longman_decision("L5", ["elsewhere", "pre-test", "链接"], 4, refs)
        lex["senseGroups"][-1]["senses"][-1].pop("patterns")
        with self.assertRaisesRegex(ValueError, "句型"):
            product(doc)

    def test_missing_pos_is_sourced_from_a_single_longman_entry(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">familiar</h1>
        <span class="pos">adjective</span></div><div class="sense"><span class="def">known</span>
        </div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">familiar</span>
        <span class="pos">noun</span><span class="gram">[countable]</span></div>
        <div class="sense"><span class="def">a magical animal</span></div></div>"""
        self.books({"familiar": ox}, {"familiar": lm})
        doc = prepare(self.root, "familiar", self.root)
        self.assertIn("牛津缺 noun", (self.root / "jobs/familiar/author.txt").read_text())
        adjective = dict(senses=[body("熟悉的")])
        noun = dict(senses=[body("魔宠", source="L1")])
        reply = dict(lexemes=[adjective, noun])
        for extra in (dict(senses=[]), dict(senses=[body("无来源")]), dict(noun, pos="noun")):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                merge(deepcopy(doc), dict(lexemes=[adjective, extra]))
        for pos in ([], ["noun", "verb"], ["adjective"], ["phrasal verb"]):
            draft = deepcopy(doc)
            draft["longman"][0]["pos"] = pos
            with self.subTest(pos=pos), self.assertRaisesRegex(ValueError, "词性"):
                merge(draft, reply)
        mixed = deepcopy(doc)
        other = deepcopy(mixed["longman"][0])
        other["source"]["node"] += 100
        other["senses"][0]["source"]["node"] += 100
        mixed["longman"].append(other)
        another = body("另一个名词", source="L2")
        with self.assertRaisesRegex(ValueError, "来源不符"):
            merge(deepcopy(mixed), dict(lexemes=[adjective, dict(senses=[*noun["senses"], another])]))
        with self.assertRaisesRegex(ValueError, "词性重复"):
            merge(mixed, dict(lexemes=[adjective, noun, dict(senses=[another])]))
        edited, used = build(self.root, "familiar", reply=reply)
        self.assertEqual(used, {"L1"})
        published = product(edited)
        self.assertEqual([l["pos"] for l in published["lexemes"]], ["adjective", "noun"])
        added = published["lexemes"][1]
        self.assertNotIn("source", added)
        self.assertNotIn("longmanNodes", added)
        self.assertEqual(added["senses"][0]["grammar"], {"countability": "countable"})
        report = audit(self.root, edited, self.root)
        self.assertEqual(report["additions"][0]["sense"], 2)
        self.assertFalse(report["longman"][0]["candidates"])
        edited["lexemes"].reverse()
        with self.assertRaisesRegex(ValueError, "末尾"):
            product(edited)
        edited["lexemes"].reverse()
        edited["lexemes"][1]["pos"] = "verb"
        with self.assertRaisesRegex(ValueError, "词性"):
            audit(self.root, edited, self.root)

    def test_revised_additions_checked_before_publish_and_audit(self):
        self.books()
        prepare(self.root, "test", self.root)
        write(self.root / "jobs/test/source.json", self.reply)
        edited, _ = build(self.root, "test")
        path = self.root / "editorial/test.json"
        output = self.root / "dictionary/test.json"
        original = output.read_bytes()
        for problem in ("重复", "未知", "词性", "固定表达", "末尾", "来源不符"):
            with self.subTest(problem=problem):
                doc = deepcopy(edited)
                lex = doc["lexemes"][0]
                groups = lex["senseGroups"]
                extra = groups[-1]["senses"][0]
                if problem == "重复":
                    lex["expressions"][0]["senses"].append(extra)
                elif problem == "未知":
                    extra["source"]["node"] = 9999
                elif problem == "词性":
                    lex["pos"] = "noun"
                elif problem == "固定表达":
                    extra["source"] = supplements(doc)["L3"][2]["source"]
                elif problem == "末尾":
                    groups.insert(0, groups.pop())
                else:
                    extra["source"]["lookup"] = "wrong"
                EDITORIAL.validate(doc)
                write(path, doc)
                for cli, action in ((word_v4, "publish"), (proofread, "audit")):
                    args = ["cmd", "--work", str(self.root), "--db", str(self.root), action, "test"]
                    with patch.object(sys, "argv", args), redirect_stderr(StringIO()) as log:
                        self.assertEqual(cli.main(), 1)
                    self.assertIn(problem, log.getvalue())
                self.assertEqual(original, output.read_bytes())
                self.assertFalse((self.root / "checks").exists())

    def test_phrasal_verb_shared_page_and_embedded_longman_senses(self):
        base = OX.replace("test</h1>", 'take<span class="hm">1</span></h1>').replace(
            '</div>', '<span class="pvrefs"><a class="Ref" href="entry://take-off#pv">take off</a></span></div>', 1)
        phrase = """<div class="entry"><div class="webtop"><h1 class="headword">take off</h1>
        <span class="pos">phrasal verb</span></div><div class="pv-g"><span class="pv">take off</span>
        <div class="sense"><span class="def">leave the ground</span></div></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">take</span></div>
        <div class="phrvbentry"><span class="phrvbhwd">take off</span>
        <div class="sense"><span class="def">start flying</span></div></div></div>"""
        other = phrase.replace("take off", "put on").replace("leave the ground", "start wearing")
        self.books({"take": base, "take-off": phrase + OX.replace("test</h1>", "take-off</h1>"),
                    "put-on": other + OX}, {"take": lm})
        doc = prepare(self.root, "take off", self.root)
        self.assertEqual(doc["type"], "phrasal_verb")
        lex, = doc["lexemes"]
        self.assertEqual(lex["source"]["lookup"], "take-off")
        self.assertEqual(lex["inflectionBase"]["lookup"], "take")
        self.assertEqual(lex["senseGroups"][0]["pattern"], "take off")
        self.assertEqual(list(supplements(doc)), ["L1"])
        merge(doc, dict(lexemes=[dict(senses=[body("起飞")])]))
        index = self.root / "phrases.sqlite"
        with closing(sqlite3.connect(index)) as db:
            db.executescript(SCHEMA)
            read_source(self.root / "oaldpe.sqlite", db, "oaldpe")
            target, = db.execute("SELECT node FROM phrase WHERE lookup='put-on' AND kind='phrasal_verb'").fetchone()
            db.execute("INSERT INTO reference VALUES('oaldpe','take-off',1,1,?,'put-on',NULL,?,'anchor')",
                       (target, target))
            node = doc["longman"][0]["source"]["node"]
            for book, key, target, page, at in [
                    ("oaldpe", "take-off", 2, "take-off", 2),
                    ("ldoce6", "take", 1, "away", node + 1),
                    ("ldoce6", "take", 2, "unrelated", node - 1),
                    ("ldoce6", "take-off", 3, "wrong-book", 1)]:
                db.execute("INSERT INTO phrase VALUES(?,?,?,?,?,?,?,?,?)",
                           (book, target, page, target, page, "idiom", page, target, None))
                db.execute("INSERT INTO reference VALUES(?,?,?,?,?,?,?,?,?)",
                           (book, key, 1, at, target, page, None, target, "anchor"))
            assemble(db)
        refs = audit(self.root, doc, self.root, index)["crossReferences"]
        self.assertEqual([(r["book"], r["lookup"]) for r in refs],
                         [("ldoce6", "away"), ("oaldpe", "put-on")])
        self.assertEqual(refs[0]["meanings"], [])
        meaning, = refs[1]["meanings"]
        self.assertEqual(meaning["en"], ["start wearing"])

    def test_compound_pos_and_form_references(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">fast</h1>
        <span class="pos">adjective, adverb</span></div>
        <div class="sense"><span class="xrefs" xt="defat">quick</span></div></div>"""
        self.books({"fast": ox}, {"fast": LM.replace("test</span>", "fast</span>").replace(
            'class="pos">verb', 'class="pos">adverb')})
        doc = prepare(self.root, "fast", self.root)
        self.assertIn("O1 释义见 quick", (self.root / "jobs/fast/author.txt").read_text())
        reply = dict(lexemes=[dict(senses=[body("快"), body("牢固地", source="L1")])])
        merge(doc, reply)
        FINAL.validate(product(doc))
        self.assertEqual(doc["lexemes"][0]["pos"], "adjective, adverb")

    def test_oxford_relation_belongs_to_its_sense_only(self):
        ref = """<span class="xrefs" xt="opp"><a class="Ref" href="entry://pass-by#one">
                 <span class="xr-g"><span class="xh">pass by</span></span></a></span>"""
        ox = OX.replace("to try</span>", "to try</span>" + ref).replace(
            "to check</span>", 'to check</span><span class="x">' + ref + '</span>')
        self.books({"test": ox})
        prepare(self.root, "test", self.root)
        build(self.root, "test", reply=self.reply)
        senses = [s for *_, s in entries(read(self.root / "dictionary/test.json"))]
        self.assertEqual(senses[0]["relations"], [dict(type="antonym", text="pass by", lookup="pass-by")])
        self.assertNotIn("relations", senses[1])
        self.assertIn('反义词 <a href="entry://pass-by">pass by</a>', (self.root / "preview/test.html").read_text())

    def test_author_receives_scoped_examples(self):
        ox = OX.replace("to try</span>", """to try</span>
            <span class="x">We <span class="cl">test it</span> daily.</span>
            <span class="x">They <span class="cl">test it</span> now.</span>
            <span class="x">We <span class="cl">test for</span> leaks.</span>
            <span class="x">We <span class="cl">test against</span> a rule.</span>""")
        lm = LM.replace("to challenge</span>", """to challenge</span>
            <span class="example"><span class="expen">We test it daily.</span></span>""")
        self.books({"test": ox}, {"test": lm})
        doc = prepare(self.root, "test", self.root)
        text = (self.root / "jobs/test/author.txt").read_text()
        self.assertEqual(text.count("原书例证 We test it daily."), 1)
        self.assertIn("原书例证 We test for leaks.", text)
        self.assertNotIn("They test it now.", text)
        self.assertNotIn("test against a rule", text)
        self.reply["lexemes"][0]["senses"].pop()
        build(self.root, "test", reply=self.reply)
        self.assertNotIn("test for leaks", (self.root / "dictionary/test.json").read_text())
        self.assertIn("example_en", [f["kind"] for f in next(entries(doc))[-1]["source"]["facts"]])

    def test_empty_longman_markup_and_local_expression_pronunciation(self):
        ox = OX.replace('<span class="pos">verb</span>',
                        '<span class="pos">adjective</span><span class="pos">determiner</span>')
        ox = ox.replace('<span class="idm">test the water</span>', """
            <div class="webtop"><span class="idm">test the water</span>
            <span class="phonetics"><div class="phons_br"><span class="phon">/test/</span>
            <span class="phon">/test2/</span></div></span></div>""")
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">test</span>
            <span class="pos"> </span></div><div class="collobox"><span class="collo"> </span>
            <span class="collo">test case</span></div><div class="sense">
            <div class="grambox"><span class="badexa"></span><span class="badexa">error</span>
            </div></div></div>"""
        self.books({"test": ox}, {"test": lm})
        doc = prepare(self.root, "test", self.root)
        entry, = doc["longman"]
        self.assertNotIn("pos", entry)
        self.assertEqual([t["text"] for t in entry["source"]["terms"]], ["test case"])
        text = (self.root / "jobs/test/author.txt").read_text()
        self.assertNotIn("test case", text)
        self.assertIn("误例勿仿 error", text)
        box, = entry["senses"][0]["source"]["boxes"]
        self.assertEqual([e["text"] for e in box["errors"]], ["error"])
        self.reply["lexemes"][0]["senses"].pop()
        write(self.root / "jobs/test/source.json", self.reply)
        build(self.root, "test")
        lex, = read(self.root / "dictionary/test.json")["lexemes"]
        self.assertEqual(lex["pos"], "adjective, determiner")
        self.assertNotIn("pronunciations", lex)
        self.assertEqual(lex["expressions"][0]["pronunciations"]["uk"], [{"ipa": "test"}, {"ipa": "test2"}])
        self.assertIn("/test/ /test2/", (self.root / "preview/test.html").read_text())

    def test_untitled_frames_keep_senses_and_do_not_promote_variants(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test out</h1>
            <span class="pos">phrasal verb</span></div><div class="pv-g">
            <span class="v">test something</span><div class="sense"></div></div>
            <div class="pv-g"><span class="pv">test it out</span><div class="sense"></div></div></div>"""
        self.books({"test-out": ox})
        doc = prepare(self.root, "test out", self.root)
        first, second = doc["lexemes"][0]["senseGroups"]
        self.assertNotIn("pattern", first)
        self.assertEqual(values(first, "variant"), ["test something"])
        self.assertEqual(second["pattern"], "test it out")
        self.assertEqual(len(list(entries(doc))), 2)

    def test_header_only_phrasal_links_require_a_unique_attested_frame(self):
        def header(word, content=""):
            return (f'<div class="entry"><div class="webtop"><h1 class="headword">{word}</h1>'
                    f'<span class="pos">phrasal verb</span></div>{content}</div>')
        ox = OX.replace('class="def">to try', 'class="cf">test something at/on somebody')
        empty = '<div class="pv-g"><span class="pv">test away/off (for something)</span></div>'
        other = '<div class="pv-g"><span class="pv">test off/away (for something)</span><div class="sense"></div></div>'
        self.books({"test": ox, "test-at": header("test at"), "test-of": header("test of"),
                    "test-away": header("test away", empty), "test-off": header("test off", other)})
        for word, target in [("test at", "test"), ("test away", "test off")]:
            doc = prepare(self.root, word, self.root)
            merge(doc, {"lexemes": [{"senses": []}]})
            FINAL.validate(product(doc))
            ref, = doc["lexemes"][0]["relations"]
            self.assertEqual(ref.get("lookup", ref["text"]), target)
            self.assertFalse(list(entries(doc)))
        with self.assertRaises(word_v4.ValidationError):
            prepare(self.root, "test of", self.root)

    def test_duplicate_headers_and_abbreviation_expansion(self):
        header = '<div class="entry"><div class="webtop"><h1 class="headword">test</h1><span class="pos">verb</span></div></div>'
        abbr = """<div class="entry"><div class="webtop"><h1 class="headword">ET</h1>
            <span class="pos">abbreviation</span><span class="xrefs" xt="eq">=
            <a class="Ref" href="entry://example-term">example term</a></span></div></div>"""
        self.books({"test": OX + header, "et": abbr})
        doc = prepare(self.root, "test", self.root)
        self.assertEqual(len(doc["lexemes"]), 1)
        self.assertEqual(len(doc["oxfordHeaders"]), 1)
        self.assertNotIn("oxfordHeaders", product(doc))
        abbr = prepare(self.root, "ET", self.root)
        FINAL.validate(product(abbr))
        self.assertEqual(abbr["lexemes"][0]["relations"], [dict(type="expansion", text="example term")])

    def test_missing_oxford_pos_content_requires_longman_body(self):
        ox = """<div class="entry"><div class="webtop"><h1 class="headword">test</h1>
            <span class="pos">verb</span></div></div>"""
        self.books({"test": ox, "other": OX.replace("test</h1>", "other</h1>")})
        doc = prepare(self.root, "test", self.root)
        self.assertFalse(FINAL.is_valid(product(doc)))
        with self.assertRaisesRegex(ValueError, "补写正文"):
            merge(deepcopy(doc), {"lexemes": [{"senses": []}]})
        merge(doc, {"lexemes": [{"senses": [body("考验", source="L1")]}]})
        FINAL.validate(product(doc))
        self.assertEqual(doc["lexemes"][0]["senses"][0]["source"], supplements(doc)["L1"][2]["source"])
        doc["lexemes"][0]["longmanNodes"] = [99999]
        with self.assertRaisesRegex(ValueError, "来源不符"):
            product(doc)
