"""A single cited decision can add several senses without sharing node IDs."""
from unittest import TestCase
from unittest.mock import patch

import test_batch as fixture
from followup import apply_plan
from mode_b import product
from word_v4 import read


class ReviewedSensesTests(TestCase):
    setUp = fixture.BatchTests.setUp

    def reviewed(self):
        self.http.side_effect = [fixture.response(fixture.REPLY)]
        fixture.BatchTests.cli(self, "build", "test")
        before = read(self.work / "editorial/test.json")
        changes = [
            ["add", 0, dict(pos="noun", definition=dict(en="a short exam", zh="测验"),
                            examples=[dict(en="I passed my driving test.", zh="我通过了驾考。")])],
            ["add", 2, dict(definition=dict(en="a difficult situation", zh="考验"),
                            examples=[dict(en="It was a test of patience.", zh="那是对耐心的考验。")])],
            ["add", 2, dict(title="the acid test", definition=dict(en="a decisive trial", zh="决定性考验"),
                            examples=[dict(en="Tomorrow is the acid test.", zh="明天是决定性考验。")])],
            ["add", 2, dict(title="the acid test", definition=dict(en="a chemical test", zh="酸性试验"),
                            examples=[dict(en="The gold passed the acid test.", zh="黄金通过了酸性试验。")])],
        ]
        return apply_plan(before, {"A": {}}, {"A": [{"url": "https://example.org/test"}]},
                          {"A": ["fix", "查证多义", 1, changes]}, self.work)

    def test_new_pos_and_new_phrase_preserve_distinct_nodes(self):
        doc = self.reviewed()
        noun = doc["lexemes"][-1]
        phrase, = noun["expressions"]
        self.assertEqual([s["source"]["node"] for s in noun["senses"] + phrase["senses"]], [1, 2, 3, 4])
        entry = product(doc)["lexemes"][-1]
        self.assertEqual(len(entry["senses"]), 2)
        self.assertEqual(len(entry["expressions"][0]["senses"]), 2)

    def test_changed_source_and_reused_node_still_fail(self):
        doc = self.reviewed()
        noun = doc["lexemes"][-1]
        for block in [noun, noun["expressions"][0]]:
            first, second = block["senses"]
            for change in (dict(url="https://example.org/other"), dict(reason="其他裁定"),
                           dict(book="oaldpe"), dict(node=first["source"]["node"])):
                with self.subTest(change=change), patch.dict(second["source"], change):
                    with self.assertRaisesRegex(ValueError, "查证"):
                        product(doc)
