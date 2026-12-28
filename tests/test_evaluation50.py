"""Check the v4 word lists without generating jobs for holdout words."""
import csv
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL = HERE / "evaluation50"


class Evaluation50(unittest.TestCase):
    def test_strata_and_isolation(self):
        ordinary = (HERE / "ordinary20.txt").read_text(encoding="utf8").split()
        self.assertEqual(len(ordinary), 20)
        self.assertEqual(len(set(ordinary)), 20)
        seen = set()
        for split, size in [("dev", 8), ("holdout", 2)]:
            with (EVAL / (split + ".tsv")).open(encoding="utf8", newline="") as f:
                reader = csv.DictReader(f, delimiter="\t")
                self.assertEqual(reader.fieldnames, ["group", "word", "core", "phrases", "grammar"])
                rows = list(reader)
            groups = ("basic", "poly", "large", "function", "edge")
            self.assertEqual(Counter(r["group"] for r in rows), dict.fromkeys(groups, size))
            if split == "holdout":
                seen.update(ordinary)
            for row in rows:
                self.assertTrue(row["word"].strip())
                self.assertNotIn(row["word"], seen)
                seen.add(row["word"])
                for field in ("core", "phrases", "grammar"):
                    points = row[field].split("|")
                    self.assertTrue(all(p.strip() for p in points), row)
                    self.assertEqual(len(points), len(set(points)), row)
