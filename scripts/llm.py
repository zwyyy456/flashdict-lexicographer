"""Stateless editing and cited web research with a shared rate limit."""
from dataclasses import dataclass, field
from http.client import HTTPException
import json
import math
import os
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


@dataclass(frozen=True)
class Settings:
    base_url: str = "https://api.openai.com/v1"
    model: str = ""
    reasoning_effort: str = ""
    concurrency: int = 3
    requests_per_minute: int = 30
    timeout_seconds: int = 180
    network_retries: int = 2
    repair_retries: int = 1
    pricing: dict = field(default_factory=dict)

    def __post_init__(self):
        for name in ("concurrency", "requests_per_minute", "timeout_seconds",
                     "network_retries", "repair_retries"):
            value = getattr(self, name)
            minimum = 0 if name.endswith("_retries") else 1
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} 需要大于等于 {minimum} 的整数")
        if not all(isinstance(s, str) for s in (self.model, self.base_url, self.reasoning_effort)):
            raise ValueError("model、base_url 和 reasoning_effort 必须是字符串")
        url = urlsplit(self.base_url)
        local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        if (not url.hostname or url.username is not None or url.query or url.fragment
                or (url.scheme != "https" and not local)):
            raise ValueError("base_url 需要 HTTPS 地址或本机 HTTP 地址，不含凭据、查询参数和片段")
        rates = self.pricing
        if not isinstance(rates, dict) or (rates and (
                not {"input", "output"} <= rates.keys() <= {"input", "output", "cached_input"}
                or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in rates.values()))):
            raise ValueError("pricing 需要非负的 input、output 单价，可选 cached_input")


@dataclass
class Usage:
    requests: int = 0
    repairs: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    missing_usage: int = 0

    def record(self, usage):
        if isinstance(usage, dict):
            details = usage.get("prompt_tokens_details") or {}
            cached = details.get("cached_tokens", 0) if isinstance(details, dict) else None
            inp, out = usage.get("prompt_tokens"), usage.get("completion_tokens")
            if all(type(n) is int and n >= 0 for n in (inp, out, cached)) and cached <= inp:
                self.input_tokens += inp
                self.cached_tokens += cached
                self.output_tokens += out
                return
        self.missing_usage += 1

    def report(self, rates):
        cost = None
        if rates and not self.missing_usage:
            cost = ((self.input_tokens - self.cached_tokens) * rates["input"]
                    + self.cached_tokens * rates.get("cached_input", rates["input"])
                    + self.output_tokens * rates["output"]) / 1_000_000
        return dict(vars(self), estimated_usd=cost)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def make_client(args, settings):
    if getattr(args, "codex", False):
        from codex_client import CodexClient
        return CodexClient(settings)
    return Client(settings, args.key_file)


class Client:
    def __init__(self, settings, key_file=None):
        self.settings = settings
        self.key = (key_file.read_text(encoding="utf-8-sig") if key_file is not None
                    else os.environ.get("OPENAI_API_KEY", "")).strip()
        if not self.key or not settings.model.strip():
            raise ValueError("请提供密钥（OPENAI_API_KEY 或 --key-file）和模型名（--model 或 OPENAI_MODEL）")
        if not all(33 <= ord(c) <= 126 for c in self.key):
            raise ValueError("OPENAI_API_KEY 格式错误")
        self.lock = threading.Lock()
        self.next_request = 0.0
        self.blocked = None

    def wait(self):
        with self.lock:
            delay = self.next_request - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            if self.blocked:
                raise RuntimeError(self.blocked)
            self.next_request = time.monotonic() + 60 / self.settings.requests_per_minute

    def post(self, endpoint, payload, usage):
        cfg = self.settings
        data = json.dumps(payload, ensure_ascii=False).encode()
        req = Request(cfg.base_url.rstrip("/") + endpoint, data=data,
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key})
        for attempt in range(cfg.network_retries + 1):
            self.wait()
            usage.requests += 1
            delay = min(2 ** attempt, 60)
            try:
                with build_opener(NoRedirect).open(req, timeout=cfg.timeout_seconds) as response:
                    raw = response.read()
                break
            except HTTPError as exc:
                # Never print server bodies or request headers (may contain credentials).
                exc.close()
                if exc.code in (401, 403, 404):
                    self.blocked = f"API HTTP {exc.code}"
                if (exc.code not in (408, 429) and not 500 <= exc.code < 600) or attempt == cfg.network_retries:
                    raise RuntimeError(f"API HTTP {exc.code}") from None
                retry = exc.headers.get("Retry-After", "")
                if retry.isdigit():
                    delay = max(delay, int(retry))
            except (OSError, HTTPException) as exc:
                usage.missing_usage += 1
                if attempt == cfg.network_retries:
                    raise RuntimeError(f"API 连接失败或超时 ({type(exc).__name__})") from None
            time.sleep(delay)
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            usage.missing_usage += 1
            raise RuntimeError("API 未返回 JSON 对象")
        return body

    def search(self, prompt, usage):
        body = self.post("/responses", dict(model=self.settings.model, input=prompt,
                         tools=[dict(type="web_search")], tool_choice="required", store=False), usage)
        counts = body.get("usage") or {}
        usage.record(dict(prompt_tokens=counts.get("input_tokens"), completion_tokens=counts.get("output_tokens"),
                          prompt_tokens_details=counts.get("input_tokens_details")))
        output = body.get("output") or []
        if body.get("status") != "completed" or not any(
                o.get("type") == "web_search_call" and o.get("status") == "completed" for o in output):
            raise ValueError("独立检索未完成")
        notes = []
        for message in output:
            if message.get("type") != "message":
                continue
            for part in message["content"]:
                if part.get("type") != "output_text" or not part["text"].strip():
                    continue
                for citation in part.get("annotations", []):
                    if citation.get("type") != "url_citation":
                        continue
                    url = citation["url"]
                    address = urlsplit(url)
                    if (address.scheme == "https" and address.hostname and address.username is None
                            and address.path.strip("/") and not any(c.isspace() for c in url)):
                        notes.append(dict(url=url, text=part["text"]))
        if not notes:
            raise ValueError("检索没有可核实的网页引用")
        return notes

    def complete(self, messages, usage):
        cfg = self.settings
        payload = dict(model=cfg.model, messages=messages)
        if cfg.reasoning_effort:
            payload["reasoning_effort"] = cfg.reasoning_effort
        body = self.post("/chat/completions", payload, usage)
        usage.record(body.get("usage"))
        try:
            choice = body["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("API 响应不符合 Chat Completions 格式") from None
        if choice.get("finish_reason") == "length":
            raise RuntimeError("模型输出已截断，请检查输出限制")
        if not isinstance(text, str) or not text.strip() or choice.get("finish_reason") not in (None, "stop"):
            raise RuntimeError("未收到完整文本，请检查模型拒答或过滤情况")
        return text
