"""Exercise the CLI transport and the full editorial chain without a network client."""
import json
import os
from subprocess import CompletedProcess
from unittest import TestCase
from unittest.mock import patch

import batch
import test_batch as fixture
import test_production as flow
from codex_client import CodexClient, UnexpectedTool, evidence, parse_turn
from llm import Settings, Usage
from word_v4 import read


def events(answer, url=None):
    records = []
    if url:
        records.append(dict(type="item.completed", item=dict(
            type="web_search", action=dict(type="open_page", url=url))))
    records.append(dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(answer))))
    records.append(dict(type="turn.completed", usage=dict(input_tokens=10, output_tokens=5, cached_input_tokens=3)))
    return "\n".join(map(json.dumps, records))


class CodexTests(TestCase):
    setUp = fixture.BatchTests.setUp

    def test_all_stages_use_cli_including_search(self):
        queue = iter([events(fixture.REPLY), events(dict(fixture.AUDIT, findings=[flow.ISSUE])),
                      events(flow.DEFER), events([dict(url=flow.URL, text="限定动词")], flow.URL),
                      events(flow.FIX), events(flow.PASS)])
        searches = []

        def cli(cmd, **kwargs):
            self.assertFalse(any(k.startswith("OPENAI_") for k in kwargs["env"]))
            if cmd[1:] == ["login", "status"]:
                return CompletedProcess(cmd, 0, "", "Logged in using ChatGPT")
            self.assertIn("read-only", cmd)
            searches.append('web_search="live"' in cmd)
            return CompletedProcess(cmd, 0, next(queue), "")

        with patch("codex_client.shutil.which", return_value="/fake/codex"), \
                patch("codex_client.subprocess.run", side_effect=cli), \
                patch("codex_client._run_bounded", side_effect=cli), \
                patch("llm.Client", side_effect=AssertionError("unexpected API request")), \
                patch.dict(os.environ, {"OPENAI_MODEL": "other", "OPENAI_BASE_URL": "invalid"}):
            self.assertEqual(batch.main(["produce", "test", "--codex", *self.opts]), 0)
            self.assertEqual(read(self.work / "release/closure.json")["outcomes"], {"已修订": 1})
            self.assertEqual(batch.main(["finish", "test", "--codex", *self.opts]), 0)
        self.assertEqual(searches, [False, False, False, True, False, False])
        self.http.assert_not_called()

    def test_api_login_and_key_file_are_rejected(self):
        with patch("codex_client.shutil.which", return_value="/fake/codex"), \
                patch("codex_client.subprocess.run", return_value=CompletedProcess([], 0, "", "API key")):
            with self.assertRaises(ValueError):
                CodexClient(Settings())
        with self.assertRaises(SystemExit):
            batch.main(["build", "--codex", "--key-file", "secret", "test", *self.opts])
        self.http.assert_not_called()

    def test_search_does_not_trust_links_in_model_text(self):
        note = [dict(url=flow.URL, text="范围")]
        usage = Usage()
        text, pages = parse_turn(events(note, flow.URL + "-other"), usage)
        with self.assertRaises(ValueError):
            evidence(text, pages)
        with self.assertRaises(ValueError):
            evidence(*parse_turn(events(note), usage))
        self.assertEqual((usage.input_tokens, usage.cached_tokens), (20, 6))

    def test_search_retries_in_fresh_directory_and_discards_all_rejected_pages(self):
        url = flow.URL + "-new"
        rejected = json.dumps(dict(type="item.started", item=dict(type="mcp_tool_call"))) + "\n"
        rejected += events([dict(url=flow.URL, text="discard")], flow.URL)
        valid = [dict(url=url, text="verified")]
        responses = [CompletedProcess([], 0, "", "Logged in using ChatGPT"),
                     CompletedProcess([], 0, rejected, ""),
                     CompletedProcess([], 0, events(valid, url), "")]
        usage = Usage()
        with patch("codex_client.shutil.which", return_value="/fake/codex"), \
                patch("codex_client.subprocess.run", side_effect=responses) as run:
            text, pages = CodexClient(Settings()).invoke("查词", usage, search=True)
        self.assertEqual(pages, {url})
        self.assertEqual(evidence(text, pages), valid)
        first, retry = run.call_args_list[1:]
        self.assertNotEqual(first.kwargs["cwd"], retry.kwargs["cwd"])
        self.assertNotIn(flow.URL, retry.kwargs["input"])
        self.assertIn("查词", retry.kwargs["input"])
        for call in (first, retry):
            cmd = call.args[0]
            flags = {feature for flag, feature in zip(cmd, cmd[1:]) if flag == "--disable"}
            self.assertTrue({"shell_tool", "apps", "plugins", "computer_use", "multi_agent"} <= flags)
            self.assertIn('web_search="live"', cmd)
            self.assertIn("--ephemeral", cmd)
        self.assertEqual((usage.requests, usage.input_tokens), (2, 20))

    def test_tool_rejection_is_bounded_and_never_relaxes_nonsearch_policy(self):
        forbidden = json.dumps(dict(type="item.completed", item=dict(type="command_execution"))) + "\n"
        for search, retries, attempts in [(True, 5, 2), (True, 0, 1), (False, 5, 1)]:
            with self.subTest(search=search, retries=retries), \
                    patch("codex_client.shutil.which", return_value="/fake/codex"), \
                    patch("codex_client.require_chatgpt"), \
                    patch("codex_client.subprocess.run", return_value=CompletedProcess(
                        [], 0, forbidden + events([], flow.URL), "")) as run:
                client = CodexClient(Settings(network_retries=retries))
                with self.assertRaisesRegex(UnexpectedTool, "command_execution"):
                    client.invoke("task", Usage(), search=search)
                self.assertEqual(run.call_count, attempts)
        with self.assertRaisesRegex(UnexpectedTool, "web_search"):
            parse_turn(events([], flow.URL), Usage(), search=False)

    def test_incomplete_turn_cannot_supply_evidence(self):
        partial = events([], flow.URL).rsplit("\n", 1)[0]
        with self.assertRaisesRegex(RuntimeError, "未完整交稿"):
            parse_turn(partial, Usage())
