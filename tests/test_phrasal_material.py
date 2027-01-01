"""Resolve phrasal lookup forms against tiny, locally generated source trees."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from export_editorial import lexeme_pairs, word_draft
from extract_phrase_links import SCHEMA
from extract_structure import extract
from mode_b import author_text


def ox_entry(word, content, pos="verb", hm=""):
    return f"""<div class="entry" hm="{hm}"><div class="webtop">
    <h1 class="headword">{word}</h1><span class="pos">{pos}</span></div>{content}</div>"""


def ox_phrase(word, number=""):
    return ox_entry(word, f"""<div class="pv-g"><span class="pv">{word}</span>
        <div class="sense"><span class="def">sense {number}</span></div></div>""",
                    "phrasal verb", number)


def lm_phrase(base, title, meaning, ipa=""):
    return f"""<div class="entry"><div class="entryhead"><span class="hwd">{base}</span>
    <span class="pron">{ipa}</span><span class="pos">verb</span></div>
    <div class="phrvbentry" id="{meaning}"><span class="phrvbhwd">{title}</span>
    <div class="sense"><span class="def">{meaning}</span></div></div></div>"""


class PhrasalMaterialTests(unittest.TestCase):
    def database(self, book=None, records=()):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        if book:
            with redirect_stdout(StringIO()):
                extract(db, book, [(key.encode(), body.encode()) for key, body in records])
        return db

    def test_index_and_redirect_recover_slot_without_homograph(self):
        ox = self.database("oaldpe", [("time-out", ox_phrase("time out"))])
        lm = self.database("ldoce6", [
            ("time", lm_phrase("time", "time something ↔ out", "expire")),
            ("time out", '<div class="entry"><div class="entryhead"><span class="hwd">time out</span>'
             '<span class="pos">noun</span></div><div class="sense">a break</div></div>'),
            ("time out", "@@@LINK=time something out"),
            ("time something out", '<a class="crossRef" href="entry://time#expire">more</a>')])
        idx = self.database()
        idx.executescript(SCHEMA)
        node, root = lm.execute("SELECT id,entry_id FROM nodes WHERE kind='phrasal_verb'").fetchone()
        idx.execute("INSERT INTO phrase VALUES ('ldoce6',?,'time',?,'time','phrasal_verb',?,NULL,NULL)",
                    (node, root, "time something ↔ out"))
        for origin in ("alias", "query"):
            idx.execute("INSERT INTO form VALUES ('ldoce6',?,'time out','time out',?)", (node, origin))
        doc = word_draft(ox, lm, "time out", idx)
        self.assertEqual(doc, word_draft(ox, lm, "time out"))
        self.assertEqual([e["source"]["node"] for e in doc["longman"]], [node])
        self.assertIn("expire", author_text(doc))
        idx.execute("UPDATE phrase SET entry=entry+1")
        with self.assertRaisesRegex(ValueError, "索引"):
            word_draft(ox, lm, "time out", idx)

    def test_explicit_ref_selects_base_even_after_negation(self):
        base = ox_entry("care", '<div class="pvrefs"><a class="Ref" href="entry://not-care-for">'
                        'not care for</a></div>')
        ox = self.database("oaldpe", [("care", base), ("not-care-for", ox_phrase("not care for"))])
        lm = self.database("ldoce6", [("care", lm_phrase("care", "not care for", "dislike"))])
        doc = word_draft(ox, lm, "not care for")
        self.assertEqual(doc["lexemes"][0]["inflectionBase"]["lookup"], "care")
        self.assertEqual(doc["longman"][0]["source"]["lookup"], "care")

    def test_numbered_pvrefs_match_by_base_reading_not_longman_order(self):
        def base(number, ipa):
            return ox_entry("tear", f"""<span class="phon">{ipa}</span><div class="pvrefs">
            <a class="Ref" href="entry://tear-up#stale">tear up<span class="xhm">{number}</span></a></div>""")
        ox = self.database("oaldpe", [
            ("tear", base(1, "/teə(r)/") + base(2, "/tɪə(r)/")),
            ("tear-up", ox_phrase("tear up", "1") + ox_phrase("tear up", "2"))])
        lm = self.database("ldoce6", [
            ("tear", lm_phrase("tear", "tear up", "cry", "tiə")
             + lm_phrase("tear", "tear something up", "rip", "teə")),
            ("tear up", "@@@LINK=tear something up"),
            ("tear something up", '<a class="crossRef" href="entry://tear#rip">more</a>')])
        doc = word_draft(ox, lm, "tear up")
        self.assertEqual([entry["senses"][0]["source"]["definitions"]["en"][0]
                          for _, entry, _, _ in lexeme_pairs(doc)], ["rip", "cry"])
