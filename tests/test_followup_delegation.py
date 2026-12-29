"""Static follow-up groups must never expect interactive status or lose partial replies."""
import json
from subprocess import CompletedProcess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import batch
from llm import Settings, Usage
from oxford3000_batch import group_cli


class FollowupDelegationTests(unittest.TestCase):
    cfg = Settings(model="offline", reasoning_effort="high")

    def test_static_group_dispatch_and_partial_collection(self):
        prompts = {"alpha": "common\nfirst", "beta": "common\nsecond", "gamma": "common\nthird"}

        def dispatch(cmd, *, cwd, input, env, **kwargs):
            self.assertIn("子代理", input)
            self.assertNotIn("common", input)
            self.assertIn('web_search="disabled"', cmd)
            self.assertNotIn("OPENAI_API_KEY", env)
            task = (cwd / "task.txt").read_text()
            self.assertIn("common", task)
            self.assertNotIn("status.txt", task)
            self.assertFalse((cwd / "status.txt").exists())
            self.assertEqual((cwd / "in/02.txt").read_text(), "second")
            (cwd / "out/02.json").write_text('{"n":2}\n')
            (cwd / "out/03.json").symlink_to(cwd / "out/02.json")
            event = {"type": "turn.completed", "usage": {"input_tokens": 44, "output_tokens": 3}}
            return CompletedProcess(cmd, 0, json.dumps(event), "")

        with patch.dict("os.environ", {"OPENAI_API_KEY": "unused"}), \
                patch.object(group_cli.subprocess, "run", side_effect=dispatch):
            answers, info, usage = group_cli.delegate_prompts(3, "edit", self.cfg, prompts)
        self.assertEqual(answers, {"beta": '{"n":2}\n'})
        self.assertEqual(info["missing"], ["alpha", "gamma"])
        self.assertEqual(info["reason"], group_cli.PARTIAL_REPLY)
        self.assertEqual((usage.requests, usage.input_tokens), (1, 44))

    def test_empty_group_no_call_and_failed_session_keeps_raw_files(self):
        def fail(cmd, *, cwd, **kwargs):
            (cwd / "out/01.json").write_text("not JSON")
            (cwd / "out/02.json").write_bytes(b"\xff")
            return CompletedProcess(cmd, 1, "", "network")

        with patch.object(group_cli.subprocess, "run", side_effect=fail) as run:
            self.assertEqual(group_cli.delegate_prompts(1, "verify", self.cfg, {})[2].requests, 0)
            answers, info, _ = group_cli.delegate_prompts(1, "verify", self.cfg, {"a": "1", "b": "2"})
            run.assert_called_once()
        self.assertEqual(answers, {"a": "not JSON"})
        self.assertEqual(info["missing"], ["b"])
        self.assertIn("network", info["reason"])

    def test_individual_work_roots_for_shared_supplement_group(self):
        jobs = [SimpleNamespace(word=w) for w in ("one", "two")]
        args = SimpleNamespace(for_job=lambda job: SimpleNamespace(work=job.word))

        def cached(job, options, client):
            self.assertEqual(job.word, options.work)
            return {"word": job.word, "status": "skipped"}, Usage()

        rows = []
        with patch.object(batch, "run_job", side_effect=cached), patch.object(group_cli, "execute") as execute:
            group_cli.run_group(1, "build", ("mock", "medium"), jobs, args,
                                lambda row, usage: rows.append(row["word"]), lambda words: None)
            execute.assert_not_called()
        self.assertEqual(rows, ["one", "two"])
