"""Local scheduler and CLI event tests. Never start Codex or sleep through backoff."""
from concurrent.futures import ThreadPoolExecutor
import json
from subprocess import CompletedProcess
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

import batch
from codex_client import CodexClient, CodexRateLimit
from llm import Settings, Usage
from phase_limits import PhaseLimits, Window, throttled


class PhaseTests(TestCase):
    def test_backoff_and_recovery(self):
        w = Window(10)
        with patch("phase_limits.time.monotonic", return_value=10) as clock:
            w.throttle(40)
            self.assertEqual((w.limit, w.until), (5, 50))
            w.throttle(3)
            self.assertEqual((w.limit, w.until), (2, 50))
            for _ in range(6):
                w.success()
            self.assertEqual(w.limit, 2)
            clock.return_value = 51
            w.success()
            w.failure()
            w.success()
            w.success()
            self.assertEqual(w.limit, 2)
            w.success()
            self.assertEqual(w.limit, 3)
            for _ in range(30):
                w.success()
            self.assertEqual(w.limit, 10)
            w.throttle()
            self.assertEqual(w.until, 66)

    def test_blocking_one_phase_leaves_other_phase_free(self):
        gate = PhaseLimits(2, caps={"edit": 1})
        arrived, release = Event(), Event()

        def first():
            arrived.set()
            release.wait(timeout=5)

        with ThreadPoolExecutor(max_workers=3) as pool:
            worker = pool.submit(gate.call, "edit", first)
            try:
                self.assertTrue(arrived.wait(timeout=2))
                second = pool.submit(gate.call, "edit", lambda: 2)
                third = pool.submit(gate.call, "audit", lambda: 3)
                self.assertEqual(third.result(timeout=2), 3)
                self.assertFalse(second.done())
                self.assertEqual(gate.snapshot()["edit"]["active"], 1)
            finally:
                release.set()
            worker.result(timeout=2)
            self.assertEqual(second.result(timeout=2), 2)
        self.assertEqual(gate.snapshot()["edit"]["active"], 0)

    def test_group_retries_only_empty_and_never_partial_or_successful(self):
        gate = PhaseLimits(10, log=Mock())
        full = dict(signals=["rate_limit"], missing=["a", "b"], words=["a", "b"], retry_after=0)
        partial = dict(full, missing=["a"])
        fn = Mock(side_effect=[full, partial])
        self.assertEqual(gate.call("edit", fn, info=lambda r: r), partial)
        self.assertEqual(fn.call_count, 2)
        self.assertEqual(gate.snapshot()["edit"]["limit"], 2)
        succeeded = dict(full, missing=[])
        reply = Mock(return_value=succeeded)
        gate.call("edit", reply, info=lambda r: r)
        reply.assert_called_once()
        self.assertEqual(gate.snapshot()["edit"]["limit"], 2)
        self.assertFalse(throttled(dict(signals=["quota", "429"])))
        refused = dict(full, signals=["quota"])
        self.assertEqual(gate.call("edit", lambda: refused, info=lambda r: r), refused)
        with self.assertRaises(RuntimeError):
            gate.call("audit", lambda: None)

    def test_exception_retries_bounded_and_permits_released(self):
        gate = PhaseLimits(4, log=Mock())
        fn = Mock(side_effect=CodexRateLimit(0))
        with self.assertRaises(CodexRateLimit):
            gate.call("search", fn, retries=2)
        self.assertEqual(fn.call_count, 3)
        self.assertEqual(gate.snapshot()["search"]["limit"], 1)
        with self.assertRaises(ValueError):
            gate.call("search", Mock(side_effect=ValueError("no")))
        self.assertEqual(gate.snapshot()["search"]["active"], 0)
        self.assertEqual(gate.call("edit", lambda: 42), 42)
        self.assertEqual(gate.snapshot()["edit"]["limit"], 4)

    def test_search_distinguishes_rate_quota_and_answer_content(self):
        success = "\n".join(map(json.dumps, [
            dict(type="item.completed", item=dict(type="agent_message", text="429 usage_limit")),
            dict(type="turn.completed", usage={})]))
        responses = [
            CompletedProcess([], 0, "", "Logged in using ChatGPT"),
            CompletedProcess([], 1, "", "HTTP 429 Too Many Requests Retry-After: 17"),
            CompletedProcess([], 0, json.dumps({"type": "turn.failed", "error": {
                "code": "rate_limit_exceeded", "retry_after_seconds": 21}}), ""),
            CompletedProcess([], 0, success, ""),
            CompletedProcess([], 1, "", "HTTP 429 insufficient_quota"),
        ]
        with patch("codex_client.shutil.which", return_value="/fake/codex"), \
                patch("codex_client.subprocess.run", side_effect=responses):
            client = CodexClient(Settings())
            usage = Usage()
            for delay in (17, 21):
                with self.assertRaises(CodexRateLimit) as raised:
                    client.invoke("test", usage, search=True)
                self.assertEqual(raised.exception.retry_after, delay)
                self.assertIsNone(client.blocked)
            self.assertEqual(client.invoke("test", usage, search=True)[0], "429 usage_limit")
            with self.assertRaises(RuntimeError):
                client.invoke("test", usage, search=True)
            self.assertTrue(client.blocked)
            self.assertEqual(usage.requests, 4)
