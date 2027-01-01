"""Source-bound authoring and publication of separable phrasal verbs."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from mode_b import addition_options, added_sense, author_text, main_frame, merge, product, supplements


def draft():
    doc = dict(type="phrasal_verb", structureVersion=1, headword="tear up", lexemes=[], longman=[])
    for node, title in [(10, "tear something ↔ up"), (20, "tear up")]:
        doc["lexemes"].append(dict(
            source=dict(book="oaldpe", node=node), pos="verb",
            longmanCandidates=[dict(node=node+1, basis="expression", match="tear up")],
            senses=[dict(source=dict(book="oaldpe", node=node+2))]))
        doc["longman"].append(dict(
            source=dict(book="ldoce6", node=node+1, facts=[dict(kind="expression_title", text=title)]),
            pos=["verb"], senses=[dict(source=dict(book="ldoce6", node=node+3, definitions=dict(en=["test"])))]))
    return doc


class PhrasalAuthoringTests(unittest.TestCase):
    def test_title_and_permissions_reach_the_correct_homograph(self):
        doc = draft()
        self.assertIn("朗文 verb tear something ↔ up", author_text(doc))
        self.assertEqual(dict(addition_options(doc)), {"L1": "主词义 add_sense 词元1", "L2": "主词义 add_sense 词元2"})
        body = dict(definition=dict(zh="测试", en="test"), examples=[dict(en="test", zh="测试")])
        merge(doc, dict(lexemes=[dict(senses=[body, dict(body, source="L1")]), dict(senses=[body])]))
        first, second = doc["lexemes"]
        added = product(doc)["lexemes"][0]["senses"][-1]
        self.assertEqual(added["patterns"], [dict(text="tear something ↔ up")])
        second["senses"].append(first["senses"].pop())
        with self.assertRaisesRegex(ValueError, "短语来源"):
            product(doc)

    def test_only_attested_object_slots_can_split_the_head(self):
        doc = draft()
        row = supplements(doc)["L1"]
        fact = dict(kind="fixed_expression", text="tear somebody/something ↔ up")
        row[2]["source"]["facts"] = [fact]
        self.assertEqual(main_frame(doc, row), fact["text"])
        self.assertEqual(added_sense(doc, row)["patterns"], [dict(text=fact["text"])])
        for text in ("up something tear", "tear somebody down", "tear it up", "tear up a contract"):
            fact["text"] = text
            self.assertIsNone(main_frame(doc, row))
            self.assertNotIn("patterns", added_sense(doc, row))
