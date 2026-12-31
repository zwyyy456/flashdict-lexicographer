"""A previously accepted source can acquire an incoming obligation in a later wave."""
import json
from unittest import TestCase

import batch
from production import ready_words
import test_batch as fixture
import test_mode_b
from test_production import DEFER, ISSUE, reply, search
from word_v4 import read


class OrderingTests(TestCase):
    def test_defer_targets_until_source_is_checked_without_blocking_cycles(self):
        cases = {"a": {"1": dict(coverage=True, origin="b")},
                 "b": {"2": dict(coverage=True, origin="c")}}
        self.assertEqual(ready_words({"a", "b", "c", "d"}, cases), ["c", "d"])
        self.assertEqual(ready_words({"a", "b"}, cases), ["b"])
        self.assertEqual(ready_words({"a"}, cases), ["a"])
        cases["c"] = {"3": dict(coverage=True, origin="a")}
        self.assertEqual(ready_words(set(cases), cases), ["a", "b", "c"])


class RouteExpansionTests(TestCase):
    def setUp(self):
        fixture.BatchTests.setUp(self)
        self.root = self.work / "books"
        self.root.mkdir()
        self.opts[3] = str(self.root)
        words = ("probe", "test")
        books = [{w: html.replace("test", w) for w in words} for html in (test_mode_b.OX, test_mode_b.LM)]
        test_mode_b.ModeBTests.books(self, *books)
        initial = iter([reply(fixture.REPLY) for _ in words]
                       + [reply(dict(fixture.AUDIT, findings=[ISSUE])) for _ in words]
                       + [reply(dict(DEFER, headword=w)) for w in words])
        self.scopes = []
        self.targets = ["test out", "test for"]

        def answer(req, **kwargs):
            if req.full_url.endswith("/responses"):
                return search()
            prompt = json.loads(req.data)["messages"][0]["content"]
            data = next((json.loads(line) for line in prompt.splitlines() if line.startswith('{"before":')), None)
            if not data:
                return next(initial)
            word = data["before"]["headword"]
            cases = data["cases"]
            if prompt.startswith("独立验收"):
                return reply({k: ["pass", "义项已核对", 1] for k in cases})
            if word == "probe":
                return reply({k: ["target", "由主词覆盖", 1, ["test"]] for k in cases})
            if word == "test":
                scope, targets = ("最初范围", ["test out"]) if len(cases) == 1 else ("补全范围", self.targets)
                return reply({k: ["keep", "当前义项覆盖", 1, []] if case.get("coverage")
                              else ["target", scope, 1, targets] for k, case in cases.items()})
            self.scopes.append((word, next(iter(cases.values()))["question"]))
            sense = dict(pos="verb", definition=dict(en="to examine a product", zh="测试产品"),
                         examples=[dict(en="We tested out the app.", zh="我们试用了应用。")])
            return reply({k: ["fix", "补入短语动词", 1, [["entry", 0, {"type": "phrasal_verb"}],
                                                        ["add", 0, sense]]] for k in cases})
        self.http.side_effect = answer

    def flow(self, expected):
        code = batch.main(["produce", "probe", "test", *self.opts, "--resume", "--concurrency", "1"])
        manifest = read(self.work / "release/closure.json")
        self.assertEqual(code, expected, manifest)
        return manifest

    def test_expanded_route_rechecks_old_and_new_targets_and_resumes(self):
        manifest = self.flow(0)
        self.assertEqual(manifest["state"], "closed")
        self.assertEqual(manifest["dependencies"], {"probe": ["test"], "test": self.targets})
        self.assertEqual(manifest["outcomes"], {"已补编": 2})
        self.assertCountEqual(self.scopes, [("test out", "补全范围"), ("test for", "补全范围")])
        count = self.http.call_count
        self.assertEqual(self.flow(0)["versions"], manifest["versions"])
        self.assertEqual(self.http.call_count, count)

    def test_target_withdrawal_still_blocks_closure(self):
        self.targets = ["test for"]
        manifest = self.flow(1)
        self.assertEqual(manifest["state"], "pending")
        self.assertIn("补编归属不一致", manifest["error"])

    def test_same_target_receives_latest_scope_after_new_obligation(self):
        self.targets = ["test out"]
        manifest = self.flow(0)
        self.assertEqual(manifest["dependencies"]["test"], self.targets)
        self.assertEqual(self.scopes, [("test out", "补全范围")])
