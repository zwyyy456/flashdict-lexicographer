"""Offline CLI accounting, timeout, and cross-restart budget checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import batch
from codex_client import _run_bounded, CodexClient, SearchBudgetExceeded
from llm import Settings, Usage
import usage_report
from word_v4 import write


def events(text="ok"):
    return "\n".join(map(json.dumps, [
        dict(type="item.completed", item=dict(type="web_search", action=dict(
            type="open_page", url="https://example.org/word"))),
        dict(type="item.completed", item=dict(type="agent_message", text=text)),
        dict(type="turn.completed", usage=dict(input_tokens=100, cached_input_tokens=60, output_tokens=10)),
    ]))


class UsageBudgetTests(TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {}))
        self.enterContext(patch("codex_client.shutil.which", return_value="/fake/codex"))
        self.enterContext(patch("codex_client.require_chatgpt"))
        self.enterContext(patch("codex_client.time.sleep"))
        self.cfg = Settings(model="fake")

    def test_researcher_uses_its_own_model_and_propagates_exhaustion(self):
        usage_report.configure(self.work, 0)
        editor = CodexClient(self.cfg)
        editor.researcher = CodexClient(Settings(model="light"))
        with patch("codex_client.subprocess.run") as run:
            with self.assertRaises(SearchBudgetExceeded):
                editor.search("word", Usage())
        run.assert_not_called()
        self.assertEqual(editor.blocked, editor.researcher.blocked)

    def test_skip_without_requests_is_not_an_unreported_session(self):
        write(self.work / "ag_queue/g001/usage.jsonl", json.dumps(dict(status="skipped")) + "\n")
        report = usage_report.summarize_usage(self.work)
        self.assertEqual(report["total"].get("requests", 0), 0)
        self.assertEqual(report["total"].get("missing_usage", 0), 0)

    def test_rejected_turn_and_retries_count_even_after_restart(self):
        usage_report.configure(self.work, 80)
        rejected = json.dumps(dict(type="item.started", item=dict(type="command_execution"))) + "\n"
        rows = [subprocess.CompletedProcess([], 0, rejected + events(), ""),
                subprocess.CompletedProcess([], 0, events(), "")]
        usage = Usage()
        with patch("codex_client.subprocess.run", side_effect=rows) as run:
            CodexClient(self.cfg).invoke("word", usage, search=True)
            usage_report.configure(self.work)
            self.assertTrue(usage_report.web_exhausted(self.work))
            with self.assertRaises(SearchBudgetExceeded):
                CodexClient(self.cfg).invoke("next", usage, search=True)
            self.assertEqual(run.call_count, 2)
        write(self.work / "rolling/web/abc/raw.json", dict(usage_logged=True, usage=vars(usage)))
        total = usage_report.summarize_usage(self.work)["total"]
        self.assertEqual(total["requests"], 2)
        self.assertEqual((total["input_tokens"], total["uncached_tokens"], total["pages"]), (200, 80, 2))

    def test_timeout_and_failed_session_keep_disclosed_tokens(self):
        usage_report.configure(self.work)
        rows = [subprocess.TimeoutExpired([], 1),
                subprocess.CompletedProcess([], 9, events(), ""),
                subprocess.CompletedProcess([], 0, events(), "")]
        usage = Usage()
        with patch("codex_client.subprocess.run", side_effect=rows):
            CodexClient(self.cfg).invoke("word", usage, search=True)
        report = usage_report.summarize_usage(self.work)
        self.assertEqual(usage.missing_usage, 1)
        self.assertEqual(report["total"]["missing_usage"], 1)
        self.assertEqual(report["total"]["requests"], 3)
        self.assertEqual(report["total"]["uncached_tokens"], 80)

    def test_legacy_counts_include_retries_supplements_and_missing_usage(self):
        write(self.work / "rolling/extras/one.json", dict(call=dict(stage="build", delegated=True,
              usage=[dict(input_tokens=180, cached_input_tokens=80, output_tokens=8)])))
        write(self.work / "rolling/web/abc/raw.json",
              dict(usage=dict(requests=2, input_tokens=220, cached_tokens=120, missing_usage=1)))
        usage_report.start_receipt(self.work, True, "fake", "web")
        report = usage_report.summarize_usage(self.work)
        self.assertEqual(report["total"]["requests"], 4)
        self.assertEqual(report["total"]["missing_usage"], 2)
        self.assertEqual(report["total"]["uncached_tokens"], 200)
        md = usage_report.format_markdown(report)
        for label in ("补编", "网页查证", "缓存", "未缓存输入", "子代理"):
            self.assertIn(label, md)

    def bounded(self, script, *, timeout=3):
        return _run_bounded([sys.executable, "-B", "-u", "-c", script],
                            cwd=self.work, env=os.environ.copy(), input_text="test",
                            timeout=timeout, max_web_actions=1)

    def test_no_stdout_cannot_defeat_timeout(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.bounded("import time; time.sleep(5)", timeout=.1)

    def test_stderr_cannot_deadlock_and_more_actions_abort(self):
        event = events().splitlines()[0]
        script = f"import sys; sys.stderr.write('x' * 500000); print({event!r})"
        result = self.bounded(script)
        self.assertEqual(len(result.stderr), 500000)
        self.assertEqual(result.stdout.strip(), event)
        with self.assertRaises(SearchBudgetExceeded):
            self.bounded(script + f"; print({event!r}); import time; time.sleep(5)")
