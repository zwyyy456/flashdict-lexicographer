"""Exercise real per-word validation with simulated local Codex replies."""

import json
from tempfile import TemporaryDirectory
from threading import Barrier
from time import sleep
from unittest import TestCase
from unittest.mock import patch

import batch
import test_batch as fixture
from oxford3000_batch import early_extras, group_cli
from phase_limits import PhaseLimits
from review_queue import digest
from word_v4 import read, write


class EarlyExtrasTests(TestCase):
    setUp = fixture.BatchTests.setUp

    def compile(self, words):
        self.logs = []
        return early_extras.compile_extras(self.work, words, self.work, None, 7, self.logs.append)

    def pending(self, words, limits, parallel):
        self.logs = []
        return early_extras.compile_pending(self.work, words, self.work, None, self.logs.append,
                                            limits=limits, parallel=parallel)

    def test_pending_balances_disjoint_groups_with_shared_limits(self):
        for size, parallel, cap, count in [(10, 6, 3, 3), (17, 3, 4, 5), (3, 20, 20, 3)]:
            words = [f"word{i}" for i in range(size)]
            shared = PhaseLimits(cap)
            barrier = Barrier(min(size, parallel, cap), timeout=5)

            def compile_group(work, members, db, index, group, log, *, limits):
                self.assertIs(limits, shared)
                if group <= barrier.parties:
                    barrier.wait()
                return set(members)

            with patch.object(early_extras, "compile_extras", side_effect=compile_group) as run:
                self.assertEqual(self.pending(words + words[:2], shared, parallel), set(words))
                groups = [c.args[1] for c in run.call_args_list]
                self.assertEqual(len(groups), count)
                self.assertCountEqual([w for members in groups for w in members], words)
                sizes = list(map(len, groups))
                self.assertLessEqual(max(sizes), 4)
                self.assertLessEqual(max(sizes) - min(sizes), 1)

    def test_pending_isolates_validation_on_last_retry_only(self):
        calls = []

        def dispatch(group, stage, model, jobs, args, on_row, on_start):
            calls.append((stage, [j.word for j in jobs]))
            for job in jobs:
                bad = job.word == "bad" or (stage == "build" and job.word == "retry" and len(jobs) > 1)
                row = dict(status="failed", error_type="ValueError", error="缺原文") if bad else dict(status="skipped")
                on_row(dict(job.record(), **row), batch.Usage())
            return {}, batch.Usage(), None

        def finalize(job, options, client):
            return dict(job.record(), status="finalized"), batch.Usage()

        with patch.object(group_cli, "run_group", dispatch), patch.object(early_extras, "frozen"), \
                patch.object(batch, "run_job", finalize):
            words = ["ok", "retry", "bad"]
            self.assertEqual(self.pending(words, PhaseLimits(1), 1), {"ok", "retry"})
        self.assertEqual([ws for stage, ws in calls if stage == "build"],
                         [words, ["retry", "bad"], ["retry"], ["bad"]])
        self.assertTrue(all(ws == ["ok", "retry"] for stage, ws in calls if stage != "build"))

    def test_pending_hard_stop_blocks_queued_groups_and_retries(self):
        shared = PhaseLimits(1)
        with patch.object(group_cli, "run_group", return_value=(
            {"signals": ["quota"]}, batch.Usage(), "Codex CLI quota"
        )) as run:
            with self.assertRaisesRegex(RuntimeError, "额度"):
                self.pending(["a", "b", "c", "d", "e"], shared, 4)
            run.assert_called_once()
            self.assertTrue(shared.blocked)

    def test_delegated_pipeline_and_reuse(self):
        answers = dict(build=fixture.REPLY, explain=[], quiz=[1, 1, 1], audit=fixture.AUDIT)
        calls = []

        def execute(folder, group, stage, cfg, inputs, *, delegate):
            self.assertTrue(delegate)
            self.assertEqual(group, 7)
            self.assertEqual((cfg.model, cfg.reasoning_effort), early_extras.STAGES[stage])
            calls.append(stage)
            for item in inputs:
                write(folder / "out" / (item.key + ".json"), answers[stage])
            return dict(stage=stage), batch.Usage(), None

        # The live CLI uses macOS /private/tmp. Keep the test portable and
        # yield to worker threads even though the HTTP fixture mocks sleep.
        self.sleep.side_effect = lambda _: sleep(0.001)
        with patch.object(group_cli, "execute", execute), patch.object(
            group_cli, "TemporaryDirectory", lambda **_: TemporaryDirectory(dir=self.work)
        ):
            self.assertEqual(self.compile(["test"]), {"test"}, self.logs)
        self.http.assert_not_called()
        self.assertEqual(calls, list(answers))
        folder = self.work / "release/batches" / digest(["test"])[:16]
        self.assertEqual((folder / "scope.txt").read_text(), "test\n")
        self.assertEqual(read(folder / "final/dictionary/test.json")["headword"], "test")
        rows = [json.loads(p.read_text()) for p in sorted(folder.glob("runs/*/results.jsonl"))]
        self.assertEqual([r["action"] for r in rows], [*early_extras.STAGES, "finalize"])
        self.assertEqual(rows[3]["scope"], str(folder / "scope.txt"))
        self.assertFalse((self.work / "editorial").exists())
        with patch.object(group_cli, "run_group", side_effect=AssertionError):
            self.assertEqual(self.compile(["test"]), {"test"})
            write(folder / "final/dictionary/test.json", {})
            with self.assertRaises(ValueError):
                self.compile(["test"])

    def test_retry_only_unfinished_and_keep_scopes_separate(self):
        calls = []

        def run_group(group, stage, model, jobs, args, on_row, on_start):
            calls.append((stage, [j.word for j in jobs]))
            for job in jobs:
                local = args.for_job(job)
                path = self.work / "release/batches" / digest([job.word])[:16]
                self.assertEqual(local.work, path)
                self.assertEqual(local.scopes, {path / "scope.txt": {job.word}})
                if job.word != "missing":
                    status = "failed" if job.word == "invalid" else "skipped"
                    on_row(dict(job.record(), status=status), batch.Usage())
            return {}, batch.Usage(), group_cli.PARTIAL_REPLY if stage == "build" else None

        with patch.object(group_cli, "run_group", run_group), patch.object(early_extras, "frozen") as frozen, \
                patch.object(batch, "run_job", return_value=(dict(word="ok", status="finalized"), batch.Usage())):
            self.assertEqual(self.compile(["ok", "missing", "invalid"]), {"ok"})
            self.assertEqual(calls[:3], [("build", ["ok", "missing", "invalid"]),
                                         ("build", ["missing", "invalid"]), ("build", ["missing", "invalid"])])
            self.assertEqual(calls[3:], [(stage, ["ok"]) for stage in list(early_extras.STAGES)[1:]])
            frozen.assert_called_once_with(self.work / "release/batches" / digest(["ok"])[:16], ["ok"])

    def test_stop_on_quota_without_retrying_or_finalizing(self):
        with patch.object(group_cli, "run_group", return_value=(
            {"signals": ["quota"]}, batch.Usage(), "Codex CLI quota"
        )) as run_group:
            self.assertEqual(self.compile(["test"]), set())
            run_group.assert_called_once()
        self.assertIn("quota", self.logs[-1])
        folder = self.work / "release/batches" / digest(["test"])[:16]
        self.assertFalse((folder / "final").exists())

    def test_retry_hint_is_scoped_to_the_word_stage_and_validation_error(self):
        path = self.work / "failed/audit/test.json"
        row = dict(word="test", action="audit", error_type="ValueError", error="原文片段不符")
        write(path, row)
        self.assertEqual(group_cli.previous_error(self.work, "audit", "test"), row["error"])
        for field, value in (("word", "next"), ("action", "build"), ("error_type", "RuntimeError")):
            write(path, {**row, field: value})
            self.assertEqual(group_cli.previous_error(self.work, "audit", "test"), "")
