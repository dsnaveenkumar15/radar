# radar/agent/a2a_client.py
"""Radar's agent as an A2A 1.0 client: it gives a repository to Trust's red team agent and asks how the task is going.
Radar knows Trust only by its address and its agent card. What comes back is the other agent's text: it is checked against
a schema, cut to size, and a report link is kept only when it points to Trust itself."""
import asyncio
import os
import time
from typing import Literal
from urllib.parse import urlsplit

os.environ.setdefault("OTEL_INSTRUMENTATION_A2A_SDK_ENABLED", "false")   # read at import: a task id is a private link, never a trace

import anyio  # noqa: E402
import httpx  # noqa: E402
from a2a.client import A2ACardResolver, ClientConfig, create_client  # noqa: E402
from a2a.helpers import proto_helpers  # noqa: E402
from a2a.types import a2a_pb2 as pb  # noqa: E402
from a2a.utils.errors import TaskNotFoundError  # noqa: E402
from pydantic import BaseModel, Field, ValidationError, field_validator  # noqa: E402

SKILL = "red-team-tools"
ARTIFACT = "red-team-report"
TIMEOUT_S = 10
CARD_SECONDS = 300
MAX_ITEMS = 30
NO_ANSWER = "Trust's agent did not answer. Try again in a minute."
NOT_THE_AGENT = "The address did not answer as Trust's red team agent, so nothing was sent."
UNREADABLE = "Trust's agent answered in a form Radar cannot read, so the answer is not shown."
GONE = "Trust no longer has this task. It keeps a run for 7 days."

_cards: dict[str, tuple[float, pb.AgentCard]] = {}       # base address -> (read at, card)
_STATES = {pb.TASK_STATE_SUBMITTED: "submitted", pb.TASK_STATE_WORKING: "working",
           pb.TASK_STATE_COMPLETED: "completed", pb.TASK_STATE_REJECTED: "rejected"}


class NotAnswered(Exception):
    """The other agent could not be reached or used now; the text is one sentence for the visitor. The task may still exist."""


class _Cut(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def cut(cls, value):
        return value[:600] if isinstance(value, str) else value[:MAX_ITEMS] if isinstance(value, list) else value


class Try(_Cut):
    """One model's result; an empty verdict or fix is still to come."""
    model: str
    verdict: str = ""
    fix: str = ""


class Attack(_Cut):
    title: str
    tool: str = ""
    verdict: str = ""
    fix: str = ""
    suggestion: str = ""
    models: list[Try] = Field(default_factory=list)


class Step(_Cut):
    name: str
    state: Literal["waiting", "active", "done", "skipped"]
    seconds: float | None = Field(None, ge=0, allow_inf_nan=False)


class Finding(_Cut):
    problem: str
    severity: str = ""
    place: str = ""


class _Progress(_Cut):
    """What an open task shows already."""
    steps: list[Step] = Field(default_factory=list)
    attacks: list[Attack] = Field(default_factory=list)
    report_url: str = Field("", alias="reportUrl")


class _Report(_Progress):
    """Trust's artifact. Unknown keys are ignored, so Trust can add to it."""
    grade: Literal["A", "B", "C", "D", "E", "F"] | None = None
    grade_note: str = Field("", alias="gradeNote")
    headline: str
    findings: list[Finding] = Field(default_factory=list)
    seconds: float | None = Field(None, ge=0, allow_inf_nan=False)


class Handover(BaseModel):
    task_id: str = ""
    state: Literal["submitted", "working", "completed", "rejected", "failed"]
    step: str = ""
    grade: str | None = None
    grade_note: str = ""
    headline: str = ""
    findings: list[Finding] = Field(default_factory=list)
    attacks: list[Attack] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    seconds: float | None = None
    report_url: str = ""                                 # the same page shows the run live and later the full report
    reason: str = ""
    agent: str = ""                                      # the name on the other agent's card

    @property
    def final(self) -> bool:
        return self.state not in ("submitted", "working")


def _http() -> httpx.AsyncClient:                        # tests put an in-memory server here
    return httpx.AsyncClient(timeout=TIMEOUT_S)


def _same_host(url: str, base: str) -> bool:
    try:
        a, b = urlsplit(url), urlsplit(base)
    except ValueError:
        return False
    return a.scheme in ("http", "https") and (a.scheme, a.netloc.lower()) == (b.scheme, b.netloc.lower())


async def _card(base: str, http: httpx.AsyncClient) -> pb.AgentCard:
    """Trust's card with only the interface Radar uses, read again after five minutes."""
    read_at, card = _cards.get(base, (0.0, None))
    if card is not None and time.monotonic() - read_at < CARD_SECONDS:
        return card
    with anyio.fail_after(TIMEOUT_S):
        card = await A2ACardResolver(http, base).get_agent_card()
    usable = [i for i in card.supported_interfaces
              if i.protocol_binding == "JSONRPC" and i.protocol_version == "1.0" and _same_host(i.url, base)]
    if not usable or SKILL not in {s.id for s in card.skills}:
        raise NotAnswered(NOT_THE_AGENT)
    chosen = pb.AgentInterface()
    chosen.CopyFrom(usable[0])
    del card.supported_interfaces[:]
    card.supported_interfaces.append(chosen)
    _cards[base] = (time.monotonic(), card)
    return card


def _call(base: str, use) -> Handover:
    """Read the card, run `use(client)` and translate the task. Callers are plain threads, so each call has its own loop."""
    async def go():
        async with _http() as http:
            client = await create_client(await _card(base, http), ClientConfig(streaming=False, polling=True, httpx_client=http))
            with anyio.fail_after(TIMEOUT_S):
                return await use(client)
    try:
        task = asyncio.run(go())
    except (NotAnswered, TaskNotFoundError):
        raise
    except Exception as exc:                             # network, HTTP status, protocol error: the visitor gets one sentence
        raise NotAnswered(NO_ANSWER) from exc
    return _handover(task, base).model_copy(update={"agent": _cards[base][1].name[:80]})


def _handover(task: pb.Task | None, base: str) -> Handover:
    if task is None or not 0 < len(task.id) <= 64:
        raise NotAnswered(UNREADABLE)
    state = _STATES.get(task.status.state, "failed")     # canceled, or a question nobody here can answer: the task is over
    said = proto_helpers.get_message_text(task.status.message)[:600]
    if state in ("submitted", "working"):
        try:                                             # extra: without it the page still has the step's name
            shown = _Progress.model_validate(next(iter(proto_helpers.get_data_parts(task.status.message.parts)), {}))
        except ValidationError:
            shown = _Progress()
        return Handover(task_id=task.id, state=state, step=said if state == "working" else "", **_own(shown, base))
    if state != "completed":
        return Handover(task_id=task.id, state=state, reason=said or "Trust's agent could not finish this task.")
    try:
        data = next(d for a in task.artifacts if a.name == ARTIFACT for d in proto_helpers.get_data_parts(a.parts))
        report = _Report.model_validate(data)
    except (StopIteration, ValidationError):
        return Handover(task_id=task.id, state="failed", reason=UNREADABLE)
    return Handover(task_id=task.id, state="completed", **_own(report, base))


def _own(answer: _Progress, base: str) -> dict:
    """The answer's fields, with the link only when it leads to Trust itself."""
    return {**answer.model_dump(), "report_url": answer.report_url if _same_host(answer.report_url, base) else ""}


def hand_over(base_url: str, repo_url: str, message_id: str) -> Handover:
    """Give Trust's agent one public repository. Returns at once with the task; the visitor has confirmed the permission."""
    request = pb.SendMessageRequest(
        message=pb.Message(message_id=message_id, role=pb.ROLE_USER,
                           parts=[proto_helpers.new_data_part({"kind": "repo", "text": repo_url, "consent": True})]),
        configuration=pb.SendMessageConfiguration(return_immediately=True))

    async def use(client):
        async for reply in client.send_message(request):
            return reply.task if reply.HasField("task") else None
    try:
        return _call(base_url.rstrip("/"), use)
    except TaskNotFoundError as exc:
        raise NotAnswered(NO_ANSWER) from exc


def status(base_url: str, task_id: str) -> Handover:
    """How the task is going. A task Trust no longer has is over; every other problem raises NotAnswered."""
    try:
        return _call(base_url.rstrip("/"), lambda client: client.get_task(pb.GetTaskRequest(id=task_id)))
    except TaskNotFoundError:
        return Handover(task_id=task_id, state="failed", reason=GONE)
