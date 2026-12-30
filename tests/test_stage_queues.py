"""Scheduling with in-memory group checkpoints, no model or network calls."""
from collections import Counter
from threading import Barrier
import time
from unittest import TestCase
from unittest.mock import patch

import batch
from oxford3000_batch.stage_queues import dispatch, stage_caps, NO_REPLY, PARTIAL_REPLY


class StageTests(TestCase):
    actions = ["build", "audit", "finalize"]

    def setUp(self):
        self.done = {stage: set() for stage in self.actions}
        self.bad = Counter()
        self.history = []
        self.messages = []

    def start(self, groups, run, parallel=3, caps=()):
        dispatch(groups, self.actions, self.done, self.bad, parallel,
                 stage_caps(self.actions, parallel, caps), run, self.messages.append, self.history.append)

    def test_invalid_caps(self):
        for arg in ("audit=0", "typo=1", "audit", "build=4"):
            with self.assertRaises(ValueError):
                stage_caps(self.actions, 3, [arg])
        with self.assertRaises(ValueError):
            stage_caps(self.actions, 0, [])

    def test_independent_limits_and_resume(self):
        self.done["build"].update(["a", "b", "c"])
        self.done["audit"].update(["a", "b"])
        groups = {1: ["a"], 2: ["b"], 3: ["c"], 4: ["d"], 5: ["e"]}
        barrier = Barrier(3)
        seen = set()

        def run(i, stage, words):
            if stage not in seen:
                seen.add(stage)
                barrier.wait(timeout=3)
            j = self.actions.index(stage)
            if j:
                self.assertTrue(set(groups[i]) <= self.done[self.actions[j-1]])
            self.assertFalse(set(words) & self.done[stage])
            self.done[stage].update(words)
            return None, None

        self.start(groups, run, caps=["build=1"])
        self.assertEqual(self.done["finalize"], set("abcde"))
        self.assertEqual([row["active"] for row in self.history[0].values()], [1, 1, 1])
        for state in self.history:
            self.assertLessEqual(sum(i["active"] for i in state.values()), 3)
            self.assertTrue(all(i["active"] <= i["cap"] for i in state.values()))

    def test_partial_and_exhausted_words(self):
        calls = []

        def run(i, stage, words):
            calls.append((i, stage, words))
            if words == ["a", "b"]:
                self.done[stage].add("a")
                return PARTIAL_REPLY, None
            if words == ["b"]:
                self.bad[stage, "b"] += 1
            else:
                self.done[stage].update(words)
            return None, None

        with patch("oxford3000_batch.stage_queues.retry_delay", return_value=0):
            self.start({1: ["a", "b"], 2: ["c"]}, run)
        self.assertEqual(self.done["finalize"], {"a", "c"})
        self.assertEqual([(s, ws) for i, s, ws in calls if i == 1],
                         [("build", ["a", "b"]), ("audit", ["a"]), ("finalize", ["a"])]
                         + [("build", ["b"])] * 3)

    def test_failed_audit_has_backoff_without_blocking_the_other_29_words(self):
        peers = [f"word{i}" for i in range(29)]
        group = ["cave", *peers]
        self.done["build"].update(group)
        calls = []

        def run(i, stage, words):
            calls.append((stage, words, time.monotonic()))
            if stage == "audit" and len(calls) == 1:
                self.bad[stage, "cave"] += 1
                self.done[stage].update(peers)
            else:
                self.done[stage].update(words)
            return None, None

        with patch("oxford3000_batch.stage_queues.retry_delay", return_value=0.05):
            self.start({1: group}, run)
        self.assertEqual([(s, ws) for s, ws, _ in calls], [
            ("audit", group), ("finalize", peers), ("audit", ["cave"]), ("finalize", ["cave"])])
        self.assertGreaterEqual(calls[2][2] - calls[0][2], 0.05)
        self.assertEqual(self.done["finalize"], set(group))
        self.assertTrue(all(sum(s["active"] for s in row.values()) <= 1 for row in self.history))

    def test_resume_partially_complete_group_with_persistent_missing_reply(self):
        self.done["build"].update(["a", "b", "c"])
        self.done["audit"].update(["a", "b"])
        self.done["finalize"].add("a")
        calls = []

        def run(i, stage, words):
            calls.append((stage, words))
            if stage == "audit":
                return NO_REPLY, None
            self.done[stage].update(words)
            return None, None

        with patch("oxford3000_batch.stage_queues.retry_delay", return_value=0):
            self.start({1: ["a", "b", "c"]}, run)
        self.assertEqual(calls, [("finalize", ["b"])] + [("audit", ["c"])] * 3)
        self.assertEqual(self.done["finalize"], {"a", "b"})

    def test_throttle_and_recovery_without_blocking_other_stage(self):
        self.done["build"].add("b")
        calls = []

        def run(i, stage, words):
            calls.append((i, stage, time.monotonic()))
            if len(calls) == 1:
                return "Codex CLI status 429", 0.05
            self.done[stage].update(words)
            return None, None

        self.start({1: ["a"], 2: ["b"], 3: ["c"], 4: ["d"]}, run, parallel=1)
        self.assertEqual(calls[1][:2], (2, "audit"))
        self.assertGreaterEqual(min(t for _, s, t in calls[1:] if s == "build") - calls[0][2], 0.05)
        self.history.clear()
        calls.clear()
        self.start({i: [str(i)] for i in range(12)}, run, parallel=4)
        self.assertIn(2, [s["build"]["limit"] for s in self.history])
        self.assertEqual(self.history[-1]["build"]["limit"], 4)
        self.assertTrue(all(s["audit"]["limit"] == 4 for s in self.history))

    def test_quota_cools_all_remote_stages_but_allows_finalization(self):
        self.done["build"].update(["b", "c"])
        self.done["audit"].add("c")
        calls = []

        def run(i, stage, words):
            calls.append((i, stage))
            if len(calls) == 1:
                return "Codex CLI usage_limit", 0.05
            self.done[stage].update(words)
            return None, None

        self.start({1: ["a"], 2: ["b"], 3: ["c"]}, run, parallel=1)
        self.assertEqual(calls[1], (3, "finalize"))
        self.assertEqual(self.done["finalize"], set("abc"))

    def test_missing_reply_is_bounded(self):
        with patch("oxford3000_batch.stage_queues.retry_delay", return_value=0):
            self.start({1: ["a"]}, lambda *_: (NO_REPLY, None))
        self.assertEqual(len(self.messages), 3)
        self.assertFalse(self.done["finalize"])

    def test_spare_capacity_is_used_before_first_group_finishes(self):
        paired = Barrier(2, timeout=4)
        limits = iter([1, 2])

        def run(i, stage, words):
            if stage == "build":
                paired.wait()
            self.done[stage].update(words)
            return None, None

        dispatch({1: ["a"], 2: ["b"]}, self.actions, self.done, self.bad, 2,
                 stage_caps(self.actions, 2, ["audit=1"]), run, self.messages.append,
                 self.history.append, capacity=lambda: next(limits, 1))
        self.assertEqual([s["build"]["active"] for s in self.history[:2]], [1, 2])
        self.assertTrue(all(s["audit"]["active"] <= 1 for s in self.history))
        self.assertEqual(self.done["finalize"], {"a", "b"})

    def test_future_batch_defaults_and_explicit_override(self):
        from pathlib import Path
        import runpy
        import sys
        import tempfile
        root = Path(batch.__file__).resolve().parent
        script = root / "scripts/oxford3000_batch/run.py"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "groups").mkdir()
            words = [f"word{i}\n" for i in range(3000)]
            for i in range(100):
                (folder / "groups" / f"{i+1:03}.txt").write_text("".join(words[30*i:30*i+30]))
            (folder / "words.txt").write_text("".join(words))
            args = [str(script), "--batch-dir", tmp, "--random3000", "--finish"]
            with patch("sys.argv", args), patch("sys.path", list(sys.path)):
                options = runpy.run_path(str(script))["options"]
            self.assertEqual((options.parallel, options.rolling, options.retry_parallel), (6, 10, 4))
            self.assertEqual(options.max_parallel, 20)
            with patch("sys.argv", [*args, "--parallel", "3"]), patch("sys.path", list(sys.path)):
                options = runpy.run_path(str(script))["options"]
            self.assertEqual((options.parallel, options.max_parallel), (3, 3))
            with patch("sys.argv", [*args, "--rolling", "0"]), patch("sys.path", list(sys.path)):
                options = runpy.run_path(str(script))["options"]
            self.assertEqual((options.rolling, options.retry_parallel), (0, 0))
