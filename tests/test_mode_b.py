"""Exercise the v4 file boundary with small, local dictionary records."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "flashdict-proofreader/scripts"))
from extract_structure import extract
from mode_b import entries, merge, product, supplements, values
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

    def test_phrasal_verb_shared_page_and_embedded_longman_senses(self):
        base = OX.replace("test</h1>", 'take<span class="hm">1</span></h1>').replace(
            '</div>', '<span class="pvrefs"><a class="Ref" href="entry://take-off#pv">take off</a></span></div>', 1)
        phrase = """<div class="entry"><div class="webtop"><h1 class="headword">take off</h1>
        <span class="pos">phrasal verb</span></div><div class="pv-g"><span class="pv">take off</span>
        <div class="sense"><span class="def">leave the ground</span></div></div></div>"""
        lm = """<div class="entry"><div class="entryhead"><span class="hwd">take</span></div>
        <div class="phrvbentry"><span class="phrvbhwd">take off</span>
        <div class="sense"><span class="def">start flying</span></div></div></div>"""
        self.books({"take": base, "take-off": phrase + OX.replace("test</h1>", "take-off</h1>")}, {"take": lm})
        doc = prepare(self.root, "take off", self.root)
        self.assertEqual(doc["type"], "phrasal_verb")
        lex, = doc["lexemes"]
        self.assertEqual(lex["source"]["lookup"], "take-off")
        self.assertEqual(lex["inflectionBase"]["lookup"], "take")
        self.assertEqual(lex["senseGroups"][0]["pattern"], "take off")
        self.assertEqual(list(supplements(doc)), ["L1"])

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
