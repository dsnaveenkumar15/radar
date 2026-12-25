import json
import time

import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

from core.agent import tracing  # noqa: E402
from core.agent.gateway import Budget, Gateway  # noqa: E402
from tests.agent_fakes import ai, scripted_factory  # noqa: E402


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    tracing.setup("test", SimpleSpanProcessor(exporter))
    yield exporter.get_finished_spans
    tracing.stop()


def gateway(script):
    budget = Budget(max_usd=1.0, max_tokens=10**6, max_tool_calls=10, deadline=time.monotonic() + 60)
    return Gateway({"fast": list(script)}, scripted_factory(script), {}, budget, lambda *a: None, lambda: None, breaker=None)


def test_nothing_is_set_up_without_an_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    tracing.setup("test")
    assert tracing._tracer is None
    with tracing.run("a", "m", "id") as span:
        span.set(cost=1.0)
        span.failed("X")


def test_one_run_is_one_trace_with_a_span_for_each_model_attempt(spans):
    gw = gateway({"main": [RuntimeError("secret text")], "backup": [ai("reply", tokens=(100, 20), cost=0.02)]})
    with tracing.run("architect", "public", "private-run-id") as root:
        with tracing.node("draft"):
            gw.invoke(["MARKER in the prompt"])
        root.set(status="done", cost=gw.budget.usd)
    by_name = {s.name: s for s in spans()}
    assert set(by_name) == {"invoke_agent architect", "node draft", "chat main", "chat backup"}
    assert len({s.context.trace_id for s in spans()}) == 1
    assert by_name["chat backup"].parent.span_id == by_name["node draft"].context.span_id
    assert by_name["chat main"].attributes["error.type"] == "RuntimeError"
    chat = by_name["chat backup"].attributes
    assert (chat["app.cost_usd"], chat["gen_ai.usage.input_tokens"], chat["app.backup_used"]) == (0.02, 100, True)


def test_no_span_holds_the_run_id_the_prompt_the_reply_or_an_error_text(spans):
    gw = gateway({"main": [RuntimeError("MARKER in an error")], "backup": [ai("MARKER in a reply")]})
    with pytest.raises(ValueError):
        with tracing.run("architect", "public", "private-run-id"):
            gw.invoke(["MARKER in the prompt"])
            raise ValueError("MARKER in a crash")
    text = json.dumps([json.loads(s.to_json()) for s in spans()])
    assert "MARKER" not in text and "private-run-id" not in text
    assert "ValueError" in text


def test_the_web_app_sends_no_request_traces_of_its_own_because_an_address_can_be_a_private_link(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    from tests.webutil import make_settings
    from web.app import create_app
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setattr(tracing, "setup", lambda *a, **k: None)
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://blueprints.localhost") as client:
        assert client.get("/healthz").status_code == 200
    assert not isinstance(trace.get_tracer_provider(), TracerProvider)
