"""The Gemini provider, offline: a local HTTP server stands in for Google's
OpenAI-compatible endpoint, so the request that would be sent and the handling of each
kind of answer are tested without a key or a network."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from dqp.config import SummaryConfig
from dqp.pipeline import run
from dqp.summary import make_client
from dqp.summary.llm import GEMINI_URL, LLMError
from test_summary import GOOD, setup, summary_json


class FakeGemini:
    """Answers POST /v1beta/openai/chat/completions with the next queued reply."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append({"path": self.path, "auth": self.headers.get("authorization"), "body": body})
                status, payload = outer.replies.pop(0)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1beta/openai"

    def close(self):
        self.server.shutdown()


def answer(text, finish="stop"):
    return 200, {"choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
                 "model": "gemini-flash-lite-latest"}


@pytest.fixture
def gemini(monkeypatch):
    import dqp.summary.llm as llm
    monkeypatch.setattr(llm, "WAITS", (0, 0, 0))             # no real waiting in tests
    servers = []

    def start(*replies):
        s = FakeGemini(*replies)
        servers.append(s)
        return s
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    yield start
    for s in servers:
        s.close()


def test_auto_picks_gemini_last_and_with_its_defaults(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    client, why = make_client(SummaryConfig())
    assert client.provider == "gemini" and client.model == "gemini-flash-lite-latest"
    assert client.url == GEMINI_URL + "/chat/completions" and "$GEMINI_API_KEY" in why
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert make_client(SummaryConfig())[0].provider == "anthropic"             # order: Anthropic, OpenAI, Gemini
    assert make_client(SummaryConfig(provider="gemini"))[0].provider == "gemini"


def test_the_request_and_a_good_answer(gemini, tmp_path):
    g = gemini(answer(GOOD))
    log = run(setup(tmp_path, summary={"provider": "gemini", "base_url": g.url,
                                       "key_columns": {"prices": ["price"]}}))
    s = summary_json(log)
    assert s["source"] == "llm" and s["model"] == "gemini:gemini-flash-lite-latest"
    assert "Missing months: 2 (2024-04, 2024-06)" in log["summary_text"]
    req = g.requests[0]
    assert req["path"] == "/v1beta/openai/chat/completions" and req["auth"] == "Bearer test-key"
    body = req["body"]
    assert body["model"] == "gemini-flash-lite-latest" and body["reasoning_effort"] == "low" and body["temperature"] == 0
    assert body["max_tokens"] >= 8000                    # thinking counts against it
    sent = json.dumps(body)
    assert "2024-01,100" not in sent and "Source: example" not in sent          # no data rows, only the fact pack


@pytest.mark.parametrize("reply, why", [
    (answer("", "stop"), "empty answer"),
    (answer("## Summary\nhalf a sent", "length"), "cut off at the token limit"),
    ((429, {"error": {"code": 429, "message": "Resource has been exhausted (e.g. check quota)."}}), "HTTP 429"),
    ((400, {"error": {"code": 400, "message": "API key not valid."}}), "API key not valid"),
    ((200, {"candidates": []}), "unexpected response"),
])
def test_every_failure_falls_back_to_the_template_and_says_why(gemini, tmp_path, reply, why):
    g = gemini(*[reply] * 8)                              # every try gets the same
    log = run(setup(tmp_path, summary={"provider": "gemini", "base_url": g.url,
                                       "key_columns": {"prices": ["price"]}}))
    s = summary_json(log)
    assert s["source"] == "template" and why in json.dumps(s)
    assert "{{" not in log["summary_text"]


def test_the_client_itself_raises_on_a_cut_off_answer(gemini):
    g = gemini(answer("partial", "length"))
    client, _ = make_client(SummaryConfig(provider="gemini", base_url=g.url))
    with pytest.raises(LLMError, match="cut off"):
        client.complete("s", "u")


def test_a_busy_model_is_asked_again(gemini, monkeypatch):
    import dqp.summary.llm as llm
    monkeypatch.setattr(llm, "WAITS", (0, 0, 0))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    busy = (503, {"error": {"code": 503, "message": "This model is currently experiencing high demand."}})
    g = gemini(busy, busy, answer("fine"))
    client, _ = make_client(SummaryConfig(provider="gemini", base_url=g.url))
    assert client.complete("s", "u") == "fine" and len(g.requests) == 3


def test_a_wrong_key_is_not_asked_again(gemini, monkeypatch):
    import dqp.summary.llm as llm
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    g = gemini((400, {"error": {"code": 400, "message": "API key not valid."}}))
    client, _ = make_client(SummaryConfig(provider="gemini", base_url=g.url))
    with pytest.raises(LLMError, match="API key not valid"):
        client.complete("s", "u")
    assert len(g.requests) == 1


def test_still_busy_after_every_try_says_so(gemini, monkeypatch):
    import dqp.summary.llm as llm
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    busy = (503, {"error": {"code": 503, "message": "high demand"}})
    g = gemini(*[busy] * 4)
    client, _ = make_client(SummaryConfig(provider="gemini", base_url=g.url))
    with pytest.raises(LLMError, match=r"HTTP 503 .* \(after 4 tries\)"):
        client.complete("s", "u")


def test_a_used_up_daily_quota_is_not_asked_again(gemini):
    gone = (429, {"error": {"code": 429, "message": "You exceeded your current quota, please check your plan. "
                                                     "quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"}})
    g = gemini(gone, gone)
    client, _ = make_client(SummaryConfig(provider="gemini", base_url=g.url))
    with pytest.raises(LLMError, match="exceeded your current quota"):
        client.complete("s", "u")
    assert len(g.requests) == 1                              # each try could count against the day


def test_the_model_that_answered_is_recorded(gemini, tmp_path):
    g = gemini((200, {"choices": [{"finish_reason": "stop", "message": {"content": GOOD}}],
                      "model": "gemini-3.5-flash-lite-002"}))
    log = run(setup(tmp_path, summary={"provider": "gemini", "base_url": g.url, "key_columns": {"prices": ["price"]}}))
    s = summary_json(log)
    assert s["model"] == "gemini:gemini-flash-lite-latest" and s["served_model"] == "gemini-3.5-flash-lite-002"
