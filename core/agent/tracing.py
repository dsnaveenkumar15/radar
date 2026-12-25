# core/agent/tracing.py
"""OpenTelemetry spans of agent runs, for the owner only. Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set.

A span never holds a prompt, a reply, a tool argument or result, a repository name, a visitor address or the run id (the
run id is the private result link). Callers can only pass what the functions below accept. The GenAI attribute names are
still marked "Development" upstream, so all of them live here. The provider is not registered globally: libraries that
trace on their own (the MCP SDK does) stay silent."""
import hashlib
import os
from contextlib import contextmanager

from core.agent import recorder

_tracer = None


def setup(service: str, processor=None) -> None:
    """Start exporting when an endpoint is configured. Tests pass their own processor."""
    global _tracer
    if processor is None and not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    if processor is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        processor = BatchSpanProcessor(OTLPSpanExporter(timeout=5))
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(processor)
    _tracer = provider.get_tracer("core.agent")


def stop() -> None:
    global _tracer
    _tracer = None


class _Span:
    def __init__(self, span=None):
        self._span = span

    def set(self, **attributes) -> None:
        if self._span is not None:
            self._span.set_attributes({NAMES[k]: v for k, v in attributes.items() if v is not None})

    def failed(self, error_type: str) -> None:
        """Only the error's type: its text may carry request details."""
        if self._span is not None:
            from opentelemetry.trace import Status, StatusCode
            self._span.set_attribute("error.type", error_type)
            self._span.set_status(Status(StatusCode.ERROR))


NAMES = {"operation": "gen_ai.operation.name", "agent": "gen_ai.agent.name", "model": "gen_ai.request.model",
         "tokens_in": "gen_ai.usage.input_tokens", "tokens_out": "gen_ai.usage.output_tokens", "tool": "gen_ai.tool.name",
         "node": "app.node", "mode": "app.run.mode", "status": "app.run.status", "run": "app.run.hash", "cost": "app.cost_usd",
         "backup": "app.backup_used", "breaker": "app.breaker.state", "source": "app.tool.source"}


@contextmanager
def _span(name: str, **attributes):
    if _tracer is None:
        yield _Span()
        return
    with _tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as raw:
        span = _Span(raw)
        span.set(**attributes)
        try:
            yield span
        except Exception as exc:
            span.failed(type(exc).__name__)
            raise


def run(agent: str, mode: str, run_id: str):
    return _span(f"invoke_agent {agent}", operation="invoke_agent", agent=agent, mode=mode,
                 run=hashlib.sha256(run_id.encode()).hexdigest()[:12])


@contextmanager
def node(name: str):
    """The span of one step; the owner's recorder learns the step's name too."""
    with recorder.step(name), _span(f"node {name}", node=name) as span:
        yield span


def chat(model: str, backup: bool, breaker: str | None):
    return _span(f"chat {model}", operation="chat", model=model, backup=backup, breaker=breaker)


def tool(name: str, source: str):
    """`name` must be one of the app's own tool names: a model can invent a name that carries text."""
    return _span(f"execute_tool {name}", operation="execute_tool", tool=name, source=source)
