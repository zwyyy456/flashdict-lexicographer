import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from extract_phrase_links import SCHEMA, assemble, norm


class PhraseLinksTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)

    def phrase(self, book, node, owner, title, *aliases):
        self.db.execute("INSERT INTO phrase VALUES(?,?,?,?,?,?,?,?,?)",
                        (book, node, owner, node, owner, "idiom" if book == "oaldpe"
                         else "fixed_expression", title, node, None))
        for form in (title, *aliases):
            self.db.execute("INSERT INTO form VALUES(?,?,?,?,?)",
                            (book, node, form, norm(form), "title" if form == title else "alias"))

    def test_exact_destinations_win_over_aliases_and_keep_duplicate_owners(self):
        self.phrase("ldoce6", 1, "be", "be that as it may")
        self.phrase("ldoce6", 2, "may", "be that as it may")
        self.phrase("ldoce6", 3, "other", "another form", "be that as it may")
        self.db.executemany("INSERT INTO sidebar VALUES('as',? ,?,'be that as it may','[]')",
                            [(10, 11), (12, 13)])
        assemble(self.db)
        self.assertEqual(self.db.execute("SELECT occurrences,targets FROM sidebar_result").fetchall(),
                         [(2, 2)])
        self.assertEqual(self.db.execute("SELECT target FROM sidebar_target ORDER BY target").fetchall(),
                         [(1,), (2,)])

    def test_surface_and_reverse_links_are_distinct_from_meaning(self):
        self.phrase("ldoce6", 1, "well", "as well as something/somebody", "as well as")
        self.phrase("oaldpe", 1, "well", "as well (as somebody/something)", "as well as")
        self.phrase("ldoce6", 2, "go", "going, going, gone!")
        self.phrase("oaldpe", 2, "gone", "going, going, gone")
        self.phrase("ldoce6", 3, "step", "in somebody’s shoes", "in 's shoes")
        self.db.executemany("INSERT INTO headword VALUES('ldoce6',?,1,?)",
                            [(x, x) for x in ("IN", "in", "S", "somebody", "shoe")])
        self.db.execute("INSERT INTO word_alias VALUES('ldoce6','shoe','shoes')")
        assemble(self.db)
        self.assertEqual(self.db.execute("SELECT form,both_titles FROM shared").fetchall(),
                         [("as well as", 0)])
        self.assertEqual(self.db.execute("SELECT lm,ox FROM punctuation_candidate").fetchall(), [(2, 2)])
        self.assertEqual(self.db.execute("SELECT source FROM component ORDER BY source").fetchall(),
                         [("in",), ("shoe",)])
