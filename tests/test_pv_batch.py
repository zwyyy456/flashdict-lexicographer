from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pv_batch import brief, digest, plan
from random3000 import load_groups
from word_v4 import write


def row(word, **fields):
    return dict(dict(target=word, task=word, priority="P1", references=[dict(empty=False)],
                     decision="新增", local_matches=[], reason="提示"), **fields)


class PhraseBatchTests(unittest.TestCase):
    def test_family_not_split_and_reuse_not_scheduled(self):
        rows = [row(f"a {i}") for i in range(29)]
        rows += [row("act on"), row("act upon", task="act on"), row("wait for"),
                 row("cozy up to", priority="R", decision="复用词条")]
        data = plan(rows)
        self.assertEqual(data["words"][29:], ["wait for", "act on", "act upon"])
        self.assertEqual(data["reuse"], ["cozy up to"])
        self.assertEqual(brief(rows[-3], data["families"]["act on"]), {"同组另编": ["act on"]})
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "pv-plan.json", data)
            write(root / "selection.json", dict(kind="phrasal_verbs", selected=32, plan=digest(data)))
            write(root / "words.txt", "\n".join(data["words"]))
            write(root / "groups/001.txt", "\n".join(data["words"][:30]))
            write(root / "groups/002.txt", "\n".join(data["words"][30:]))
            write(root / "sources.json", dict.fromkeys(data["words"]))
            self.assertEqual(load_groups(root)[2], ["act on", "act upon"])
            write(root / "sources.json", dict.fromkeys(data["words"][:-1]))
            with self.assertRaises(ValueError):
                load_groups(root)

    def test_reject_missing_family_head_and_duplicate(self):
        with self.assertRaises(ValueError):
            plan([row("run past", task="run by")])
        with self.assertRaises(ValueError):
            plan([row("tear up"), row("tear up")])
