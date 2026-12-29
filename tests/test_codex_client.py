"""Exercise the CLI transport and the full editorial chain without a network client."""
import json
import os
from subprocess import CompletedProcess
from unittest import TestCase
from unittest.mock import patch

import batch
import test_batch as fixture
import test_production as flow
from codex_client import CodexClient, evidence, parse_turn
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
