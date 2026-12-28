"""Exercise the public CLI against tiny local databases and a fake HTTP transport."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

if sys.version_info < (3, 11):
    raise unittest.SkipTest("batch.py requires Python 3.11+")

import batch
from extract_structure import extract
from llm import Client, Settings, Usage
from mode_b import entries
from test_mode_b import LM, OX, body
from word_v4 import read, write


REPLY = dict(lexemes=[dict(senses=[body("试"), body("测")],
                           expressions=[dict(senses=[body("试探")])])])
AUDIT = dict(findings=[], decisions={f"R{i}": ["keep", "none", None, "基本短释", ""] for i in range(1, 4)})


AUDIT["decisions"].update(L1=["covered", 1], L2=["covered", 2], L3=["covered", 3])


def response(value):
    text = value if isinstance(value, str) else json.dumps(value)
    data = dict(choices=[dict(message=dict(content=text), finish_reason="stop")],
                usage=dict(prompt_tokens=10, completion_tokens=6, prompt_tokens_details=dict(cached_tokens=4)))
    return BytesIO(json.dumps(data).encode())


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        for book, html in [("oaldpe", OX), ("ldoce6", LM)]:
            with closing(sqlite3.connect(self.work / (book + ".sqlite"))) as db:
                extract(db, book, [(b"test", html.encode())])
                db.commit()
        config = self.work / "config.toml"
        write(config, 'model="fake"\n[pricing]\ninput=2\ncached_input=1\noutput=4\n')
        self.opts = ["--work", str(self.work), "--db", str(self.work), "--config", str(config)]
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "dummy-secret"}, clear=True))
        self.http = self.enterContext(patch("llm.build_opener")).return_value.open
        self.sleep = self.enterContext(patch("llm.time.sleep"))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))

    def cli(self, *args, code=0):
        self.assertEqual(batch.main([*args, *self.opts]), code)
        return read(sorted((self.work / "runs").glob("*/summary.json"))[-1])

    def test_teaching_is_optional_and_only_appends_to_selected_senses(self):
        row = {"n": 3, "en": "No water is needed.", "priority": "high"}
        self.http.side_effect = [response(REPLY), response([row])]
        self.cli("build", "test")
        path = self.work / "dictionary/test.json"
        core = read(path)
        self.assertNotIn("explanation", json.dumps(core))
        self.cli("explain", "test", "--dry-run")
        self.assertEqual(self.http.call_count, 1)
        prompt = (self.work / "jobs/test/explain/prompt.txt").read_text()
        self.assertNotIn('"source"', prompt)
        self.assertNotIn("to assess interest", prompt)
        self.assertIn("test the water", prompt)
        self.assertEqual(self.cli("explain", "test")["counts"], {"explained": 1})
        result = read(path)
        phrase = result["lexemes"][0]["expressions"][0]["senses"][0]
        self.assertEqual(phrase.pop("explanation"), {"en": "No water is needed.", "priority": "high"})
        self.assertEqual(result, core)
        self.assertEqual(read(self.work / "jobs/test/source.json"), REPLY)
        self.assertIn("No water is needed.", (self.work / "preview/test.html").read_text())
        for command in ("explain", "build"):
            self.assertEqual(self.cli(command, "test", "--resume")["counts"], {"skipped": 1})
        self.assertEqual(self.http.call_count, 2)

    def test_invalid_teaching_reply_never_partially_changes_dictionary(self):
        row = {"n": 1, "en": "An extra detail.", "priority": "medium"}
        self.http.side_effect = [response(REPLY), response([row, row]),
                                 response([dict(row, definition={})]), response([])]
        self.cli("build", "test")
        paths = [self.work / f / "test.json" for f in ("editorial", "dictionary")]
        before = [p.read_bytes() for p in paths]
        self.cli("explain", "test", code=1)
        self.assertEqual(self.cli("retry")["counts"], {"explained": 1})
        self.assertEqual(self.cli("explain", "test", "--resume")["requests"], 0)
        self.assertEqual(before, [p.read_bytes() for p in paths])

    def test_interrupted_teaching_publish_resumes_without_new_request(self):
        row = {"n": 1, "en": "An extra detail.", "priority": "medium"}
        self.http.side_effect = [response(REPLY), response([row])]
        self.cli("build", "test")
        with patch("pipeline.publish", side_effect=OSError("disk")):
            self.cli("explain", "test", code=1)
        self.assertEqual(self.cli("retry")["counts"], {"published": 1})
        self.assertIn("An extra detail.", (self.work / "preview/test.html").read_text())
        self.assertEqual(self.http.call_count, 2)

    def test_teaching_does_not_overwrite_an_edit_during_generation(self):
        self.http.return_value = response(REPLY)
        self.cli("build", "test")
        path = self.work / "editorial/test.json"
        output = self.work / "dictionary/test.json"
        before = output.read_bytes()
        revised = read(path)
        first = next(entries(revised))[-1]
        first["definition"]["en"] = "a revised definition"

        def revise(*args, **kwargs):
            write(path, revised)
            return response([{"n": 1, "en": "An outdated explanation.", "priority": "high"}])

        self.http.side_effect = revise
        self.cli("explain", "test", code=1)
        self.assertEqual(read(path), revised)
        self.assertEqual(output.read_bytes(), before)
        self.cli("explain", "test", "--resume", code=1)
        self.assertEqual(self.http.call_count, 2)

    def test_core_rejects_teaching_and_teacher_preserves_existing_notes(self):
        row = {"n": 1, "en": "An extra detail.", "priority": "medium"}
        augmented = json.loads(json.dumps(REPLY))
        augmented["lexemes"][0]["senses"][0]["explanation"] = {"en": "Unrequested."}
        self.http.side_effect = [response(augmented), response(REPLY), response([row]),
                                 response([dict(row, en="Overwrite.")]), response([dict(row, n=0)])]
        self.assertEqual(self.cli("build", "test")["repairs"], 1)
        self.cli("explain", "test")
        path = self.work / "dictionary/test.json"
        before = path.read_bytes()
        self.cli("explain", "test", code=1)
        self.assertEqual(path.read_bytes(), before)

    def test_priority_is_required_on_new_replies_and_drives_both_previews(self):
        high = {"n": 1, "en": "Always visible.", "priority": "high"}
        extra = {"n": 3, "en": "A < B & C"}
        self.http.side_effect = [response(REPLY), response([high, extra]),
                                 response([high, dict(extra, priority="low")]),
                                 response([high, dict(extra, priority="medium")])]
        self.cli("build", "test")
        path = self.work / "dictionary/test.json"
        before = path.read_bytes()
        self.cli("explain", "test", code=1)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.cli("retry")["counts"], {"explained": 1})
        for folder in ("editorial", "dictionary"):
            senses = [s for *_, s in entries(read(self.work / folder / "test.json"))]
            self.assertEqual(senses[0]["explanation"]["priority"], "high")
            self.assertNotIn("explanation", senses[1])
            self.assertEqual(senses[2]["explanation"]["priority"], "medium")
        for suffix in (".html", ".fragment.html"):
            page = (self.work / "preview" / ("test" + suffix)).read_text()
            self.assertEqual(page.count('<details class="explanation-more">'), 1)
            self.assertIn('<div class="explanation-en">Always visible.</div>', page)
            self.assertIn('<div class="explanation-en">A &lt; B &amp; C</div></details>', page)
            self.assertLess(page.index("Always visible."), page.index("<details"))
        self.assertEqual(self.cli("explain", "test", "--resume")["requests"], 0)

    def test_preparation_repair_stats_and_resume(self):
        words = self.work / "words"
        write(words, "\ufefftest\n\ntest\n")
        with patch.dict(os.environ, {}, clear=True):
            self.cli("build", "--words", str(words), "--dry-run")
            self.http.assert_not_called()
        self.http.side_effect = [response({"lexemes": []}), response(REPLY)]
        result = self.cli("build", "test", "--resume")
        self.assertEqual(result["counts"], {"built": 1})
        self.assertEqual((result["repairs"], result["requests"]), (1, 2))
        self.assertEqual(result["input_tokens"], 20)
        self.assertAlmostEqual(result["estimated_usd"], 0.000080)
        req = self.http.call_args_list[0].args[0]
        self.assertEqual(req.full_url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer dummy-secret")
        payload = json.loads(req.data)
        self.assertEqual(len(payload["messages"]), 1)
        self.assertEqual(payload["model"], "fake")
        author = (self.work / "jobs/test/author.txt").read_text(encoding="utf8")
        self.assertEqual(payload["messages"][0]["content"],
                         author.replace("输出纯 JSON 至 source.json", "直接返回纯 JSON", 1))
        messages = json.loads(self.http.call_args.args[0].data)["messages"]
        self.assertEqual(messages[0], payload["messages"][0])
        self.assertIn("需要 1 个词元", messages[-1]["content"])
        self.assertEqual(read(self.work / "jobs/test/source.json"), REPLY)
        self.assertEqual(self.cli("build", "test", "--resume")["counts"], {"skipped": 1})
        (self.work / "preview/test.html").unlink()
        self.assertEqual(self.cli("build", "test", "--resume")["counts"], {"published": 1})
        self.assertTrue((self.work / "preview/test.html").exists())
        self.assertEqual(self.http.call_count, 2)

    def test_failed_replies_do_not_publish_and_retry_is_selective(self):
        self.http.side_effect = [response("not json"), response(None), response(REPLY)]
        self.cli("build", "test", code=1)
        self.assertTrue((self.work / "jobs/test/build/rejected.json").is_file())
        for output in ("jobs/test/source.json", "dictionary/test.json"):
            self.assertFalse((self.work / output).exists())
        self.assertEqual(self.cli("retry")["counts"], {"built": 1})
        self.assertFalse((self.work / "failed/build/test.json").exists())
        self.cli("retry")
        self.assertEqual(self.http.call_count, 3)

    def test_audit_rejects_invalid_sense_number_and_preserves_editorial(self):
        row = dict(n=1, field="definition", level="verify", original="试", qualityPriority="P0", target="definition.zh", evidence=["O1"],
                   reason="两义界限不清", suggestion="核对原书对象")
        decisions = AUDIT["decisions"]
        def report(*rows):
            return response(dict(findings=rows, decisions=decisions))
        self.http.side_effect = [response(REPLY), report(dict(row, n=4)), report(row), report(), report()]
        self.cli("build", "test")
        paths = [self.work / folder / "test.json" for folder in ("dictionary", "editorial")]
        snapshot = [p.read_bytes() for p in paths]
        self.assertEqual(self.cli("audit", "test")["repairs"], 1)
        self.assertEqual(snapshot, [p.read_bytes() for p in paths])
        file = self.work / "checks/test.findings.json"
        self.assertEqual(read(file)["findings"], [row])
        self.assertEqual(read(file)["decisions"], decisions)
        self.assertEqual(self.cli("audit", "test", "--resume")["counts"], {"skipped": 1})
        doc = read(paths[1])
        doc["lexemes"][0]["senseGroups"][0]["senses"][0]["definition"]["zh"] = "尝试"
        write(paths[1], doc)
        self.assertEqual(self.cli("audit", "test", "--resume")["counts"], {"audited": 1})
        self.assertEqual(read(file)["findings"], [])
        self.assertEqual(self.cli("audit", "test", "--resume", "--reasoning-effort", "high")["counts"],
                         {"audited": 1})

    def test_audit_requires_held_and_overlap_decisions_once_each(self):
        self.http.return_value = response(REPLY)
        self.cli("build", "test")
        write(self.work / "held.tsv", "headword\tsource\ntest\tL1\ntest\tL1\nother\tL99\n")
        self.cli("audit", "test", "--dry-run")
        evidence = read(self.work / "checks/test.review.json")
        self.assertEqual(evidence["held"], ["L1"])
        self.assertTrue(all(x["reference"] == "to check" for x in evidence["overlap"]))
        prompt = (self.work / "checks/test.audit.txt").read_text()
        self.assertIn("L1", prompt)
        self.assertNotIn("L99", prompt)
        decisions = {x["id"]: ["keep", "none", None, "短释", ""] for x in evidence["overlap"]}
        missing = dict(findings=[], decisions=decisions)
        fixed = dict(findings=[], decisions=dict(AUDIT["decisions"], L1=["verify", "verify", "P0", "归属不明", "核对短语"]))
        self.http.side_effect = [response(missing), response(fixed)]
        self.assertEqual(self.cli("audit", "test")["repairs"], 1)
        self.assertEqual(read(self.work / "checks/test.findings.json")["decisions"], fixed["decisions"])
        sent = json.loads(self.http.call_args.args[0].data)["messages"][0]["content"]
        self.assertEqual(sent, prompt)
        write(self.work / "held.tsv", "headword\tsource\ntest\tL99\n")
        self.cli("audit", "test", code=1)
        self.assertEqual(self.http.call_count, 3)

    def test_audit_contract_rejects_mismatched_levels_and_unknown_ids(self):
        from audit_contract import validate_audit
        evidence = dict(overlap=[], longman=[dict(source="L2")], held=[])
        for action in (["keep", "none", None, "理由", ""], ["add", "verify", "理由", "建议"],
                       ["merge", "error", "理由", ""], ["verify", "verify", " ", "核实"]):
            with self.subTest(action=action), self.assertRaises(ValueError):
                validate_audit(dict(findings=[], decisions={"L2": action}), 1, evidence)
        with self.assertRaises(ValueError):
            validate_audit(dict(findings=[], decisions={"L3": ["add", "error", "证据", "建议"]}), 1, evidence)
        validate_audit(dict(findings=[], decisions={}), 0, dict(overlap=[], longman=[], held=[]))

    def test_valid_manual_source_is_reused_invalid_one_is_protected(self):
        self.cli("build", "test", "--dry-run")
        path = self.work / "jobs/test/source.json"
        write(path, "unfinished")
        self.cli("build", "test", "--resume", code=1)
        self.assertEqual(path.read_text(), "unfinished")
        write(path, REPLY)
        self.assertEqual(self.cli("retry")["counts"], {"built": 1})
        self.http.assert_not_called()

    def test_interrupted_validation_resumes_from_saved_response(self):
        self.http.return_value = response(REPLY)
        with patch("pipeline.build", side_effect=OSError("disk full")):
            self.cli("build", "test", code=1)
        self.assertEqual(self.cli("retry")["counts"], {"built": 1})
        self.http.assert_called_once()

    def test_pending_audit_only_resumes_with_original_model_and_effort(self):
        self.http.side_effect = [response(REPLY), response(AUDIT)]
        self.cli("build", "test")
        findings = self.work / "checks/test.findings.json"
        pending = self.work / "jobs/test/audit/pending.json"

        def interrupt(path, value):
            if path == findings:
                raise OSError("disk full")
            write(path, value)

        args = ["audit", "test", "--resume"]
        with patch("proofread.write", side_effect=interrupt):
            self.cli(*args, code=1)
        saved = read(pending)
        for option in ("--model", "--reasoning-effort"):
            self.cli(*args, option, "other", code=1)
            self.assertFalse(findings.exists())
            self.assertEqual(read(pending), saved)
        write(pending, {k: saved[k] for k in ("prompt", "text")})
        self.cli(*args, code=1)
        write(pending, saved)
        self.assertEqual(self.cli(*args)["counts"], {"audited": 1})
        self.assertEqual(read(findings)["model"], "fake")
        self.assertEqual(self.http.call_count, 2)

    def test_missing_prompt_is_rebuilt_and_mismatched_prompt_is_not_sent(self):
        self.cli("build", "test", "--dry-run")
        author = self.work / "jobs/test/author.txt"
        original = author.read_bytes()
        author.unlink()
        self.cli("build", "test", "--resume", "--dry-run")
        self.assertEqual(author.read_bytes(), original)
        write(author, "词头 another")
        self.cli("build", "test", "--resume", code=1)
        self.http.assert_not_called()

    def test_transient_http_error_and_secret_handling(self):
        self.http.side_effect = [HTTPError("url", 429, "busy", {"Retry-After": "5"}, None),
                                 response(REPLY), HTTPError("url", 401, "dummy-secret", {}, None)]
        self.assertEqual(self.cli("build", "test")["requests"], 2)
        self.sleep.assert_any_call(5)
        self.assertEqual(self.cli("audit", "test", code=1)["requests"], 1)
        failed = read(self.work / "failed/audit/test.json")
        self.assertEqual(failed["error"], "API HTTP 401")
        self.assertNotIn("dummy-secret", json.dumps(failed))

    def test_auth_failure_stops_new_submissions(self):
        self.http.side_effect = HTTPError("url", 401, "bad key", {}, None)
        report = self.cli("build", "test", "next", "--concurrency", "1", code=1)
        self.assertEqual(report["unstarted"], 1)
        self.assertEqual(report["success_rate"], 0)
        self.http.assert_called_once()

    def test_retry_builds_before_auditing_the_same_word(self):
        self.http.side_effect = [response({}), response({}), response(REPLY), response(AUDIT)]
        self.cli("build", "test", code=1)
        self.cli("audit", "test", code=1)
        self.assertEqual(self.cli("retry")["counts"], {"built": 1, "audited": 1})
        self.assertTrue((self.work / "checks/test.findings.json").is_file())

    def test_transport_timeout_and_truncated_output_do_not_trigger_repairs(self):
        self.http.side_effect = [TimeoutError(), TimeoutError(), TimeoutError(),
                                 BytesIO(b'{"choices":[{"finish_reason":"length","message":{"content":"{"}}]}')]
        result = self.cli("build", "test", code=1)
        self.assertEqual(result["requests"], 3)
        self.assertIsNone(result["estimated_usd"])
        result = self.cli("retry", code=1)
        self.assertEqual(result["requests"], 1)
        self.assertEqual(result["repairs"], 0)
        self.assertFalse((self.work / "jobs/test/source.json").exists())

    def test_config_and_missing_usage(self):
        for kwargs in [dict(concurrency=0), dict(repair_retries=-1), dict(pricing={"output": 2}),
                       dict(base_url="http://example.org/v1")]:
            with self.assertRaises(ValueError):
                Settings(**kwargs)
        usage = Usage()
        usage.record(None)
        self.assertIsNone(usage.report({"input": 2, "output": 1})["estimated_usd"])
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            Client(Settings(model="configured"))

    def test_key_file_and_independent_model_settings(self):
        key = self.work / ".codex-key"
        write(key, "file-only-test-secret\n")
        self.http.side_effect = [response(REPLY), response(AUDIT)]
        for action, model in [("build", "author"), ("audit", "reviewer")]:
            summary = self.cli(action, "test", "--key-file", str(key),
                               "--model", model, "--reasoning-effort", "medium")
            request = self.http.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer file-only-test-secret")
            payload = json.loads(request.data)
            for record in (payload, summary):
                self.assertEqual(record["model"], model)
                self.assertEqual(record["reasoning_effort"], "medium")
        for path in (self.work / "runs").glob("*/*"):
            self.assertNotIn("file-only-test-secret", path.read_text())
