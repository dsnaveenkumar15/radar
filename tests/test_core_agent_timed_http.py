"""A provider that keeps the connection open with empty bytes while the model does not come to an end: the call must end and the backup must take over."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core.agent import timed_http
from core.agent.breaker import Breaker
from core.agent.config import load_agent_config
from core.agent.gateway import Budget, Gateway, chat_factory


@pytest.fixture
def provider():
    """"stuck" sends a space every 50 ms for 5 seconds; "slow" does so for 0.3 seconds and then answers, as OpenRouter does."""
    timed_http.client()                                  # load the SDK now, so its seconds are not counted below
    import langchain_openai  # noqa: F401

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            name = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            answer = {"id": "1", "object": "chat.completion", "created": 1, "model": name, "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": f"from {name}"}}]}
            try:
                for _ in range(100 if name == "stuck" else 6):
                    self.wfile.write(b"1\r\n \r\n")
                    self.wfile.flush()
                    time.sleep(0.05)
                body = json.dumps(answer).encode()
                self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body))
            except OSError:
                pass                                     # the client hung up, as it should

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def gateway(url, breaker, *models):
    cfg = load_agent_config("AGENT_", {"OPENROUTER_API_KEY": "k", "AGENT_FAST_MODELS": ",".join(models)})
    cfg.base_url = url
    return Gateway({"fast": list(models)}, chat_factory(cfg), {}, Budget(1, 10**6, 9, time.monotonic() + 60), lambda *a: None, lambda: None, breaker)


def test_a_stuck_model_is_left_and_the_backup_answers(provider, monkeypatch):
    monkeypatch.setitem(timed_http.SHORT, "fast", 0.6)
    breaker, started = Breaker(failures=1), time.monotonic()
    assert gateway(provider, breaker, "stuck", "slow").invoke([("user", "hi")]).content == "from slow"
    assert time.monotonic() - started < 3 and breaker.state("stuck") == "open" and breaker.state("slow") == "closed"


def test_a_stuck_model_without_a_backup_is_an_error_and_not_a_wait(provider, monkeypatch):
    monkeypatch.setitem(timed_http.SHORT, "fast", 0.4)
    with pytest.raises(RuntimeError, match="TimeoutError"):
        gateway(provider, Breaker(), "stuck").invoke([("user", "hi")])


def test_the_limit_of_one_call_does_not_stay_for_the_next():
    assert timed_http.ends.get() is None


def test_the_batch_and_ask_client_has_a_total_limit_too(provider):
    import httpx

    from core.llm import BackendError, Prompt
    from core.openrouter import OpenRouterBackend
    backend = OpenRouterBackend("stuck", "k", provider, client=httpx.Client(timeout=30, transport=timed_http.timed(0.4)))
    with pytest.raises(BackendError, match="ReadTimeout"):
        backend(Prompt(task="t", version="1", system="s", user="u"), {"type": "object"})
