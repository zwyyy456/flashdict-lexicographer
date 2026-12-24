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
from mode_b import entries, merge, product, values
from word_v4 import build, prepare, publish, read, write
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
        for book, html in (("oaldpe", OX), ("ldoce6", LM)):
            with closing(sqlite3.connect(self.root / (book + ".sqlite"))) as db:
                extract(db, book, [(b"test", html.encode())])
                db.commit()
        self.reply = dict(lexemes=[dict(senses=[body("试"), body("测"), body("考验", source="L1")],
                                        expressions=[dict(senses=[body("试探")])])])

    def test_prepare_merge_rebuild(self):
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
