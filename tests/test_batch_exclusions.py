"""Batch reservations, supplementary headwords and case-insensitive sampling."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import batch
from random3000 import batch_exclusions, candidates
from word_v4 import filename, read, write


class BatchExclusionsTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.old = self.root / "old"
        self.second = self.root / "second"
        self.dictionary = self.root / "dictionary"

    def test_reservations_are_a_union_of_all_known_sources(self):
        write(self.old / "words.txt", "\ufeffAlpha\nBETA\n")
        rolling = self.old / "production/rolling"
        release = self.old / "production/release"
        write(rolling / "progress.json", dict(extra=["Alpha", "Gamma"]))
        write(rolling / "results/001.json", dict(targets=[["x", "Q001", "Delta", "why", "url"]]))
        write(rolling / "retry/results/x.json", dict(targets=[["y", "Q002", "Zeta", "why", "url"]]))
        write(release / "batches/123/scope.txt", "Epsilon\n")
        write(release / "closure.json", dict(versions={"Theta": "version"}))
        write(release / "final/dictionary" / filename("Eta"), {})
        write(self.old / "close/expansion/final/dictionary" / filename("Old Word"), {})
        self.assertEqual(batch_exclusions(self.old),
                         set("alpha beta gamma delta zeta epsilon theta eta".split()) | {"old word"})

    def test_repeated_exclusions_snapshot_and_replay(self):
        write(self.dictionary / filename("Existing"), {})
        write(self.old / "words.txt", "ONE\n")
        write(self.second / "words.txt", "two\n")
        universe = {"existing", "oxford", "one", "two", "three", "four"}
        snapshot = {}
        with patch("random3000.connect"), patch("random3000.records", return_value=[(1, "OXFORD")]), \
                patch("random3000.plain", return_value=universe):
            pool = candidates(self.root, self.dictionary, exclude=[self.old, self.second], snapshot=snapshot)
        self.assertEqual(pool, ["four", "three"])
        self.assertEqual(snapshot["batches"], [str(self.old), str(self.second)])
        write(self.root / "exclusions.json", snapshot)
        write(self.second / "words.txt", "two\nfour\n")
        self.assertEqual(pool, sorted(universe - set(read(self.root / "exclusions.json")["excluded"])))

    def test_unknown_batch_cannot_silently_lose_exclusions(self):
        with self.assertRaises(FileNotFoundError):
            batch_exclusions(self.old)
