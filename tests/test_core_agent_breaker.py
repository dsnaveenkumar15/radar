import time

import pytest

pytest.importorskip("langchain_core")

from core.agent.breaker import Breaker, is_outage  # noqa: E402
from core.agent.gateway import Budget, Gateway  # noqa: E402
from tests.agent_fakes import ai  # noqa: E402


class Down(Exception):
    status_code = 503


class Rejected(Exception):
    status_code = 400


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def gateway(breaker, answers):
    """`answers[model]()` returns a message or raises; `calls` lists the models that were really called."""
    calls = []

    class Model:
        def __init__(self, name):
            self.name = name

        def invoke(self, messages):
            calls.append(self.name)
            return answers[self.name]()
    budget = Budget(max_usd=1.0, max_tokens=10**6, max_tool_calls=100, deadline=time.monotonic() + 60)
    return Gateway({"fast": list(answers)}, Model, {}, budget, lambda *a: None, lambda: None, breaker=breaker), calls


def fail(exc):
    def answer():
        raise exc
    return answer


def test_the_fourth_call_skips_a_dead_model_and_one_trial_follows_after_a_minute():
    clock = Clock()
    gw, calls = gateway(Breaker(clock=clock), {"main": fail(Down()), "backup": lambda: ai("ok")})
    for _ in range(3):
        assert gw.invoke([]).content == "ok"
    assert calls == ["main", "backup"] * 3
    calls.clear()
    gw.invoke([])
    assert calls == ["backup"]
    clock.now += 61
    calls.clear()
    gw.invoke([])
    gw.invoke([])
    assert calls == ["main", "backup", "backup"]                 # exactly one trial, then open again


def test_a_trial_that_works_closes_the_breaker():
    clock, health = Clock(), {"up": False}

    def main():
        if not health["up"]:
            raise Down()
        return ai("main")
    gw, calls = gateway(Breaker(clock=clock), {"main": main, "backup": lambda: ai("ok")})
    for _ in range(4):
        gw.invoke([])
    health["up"] = True
    clock.now += 61
    assert gw.invoke([]).content == "main" and gw.invoke([]).content == "main"


def test_only_one_caller_gets_the_trial():
    clock = Clock()
    b = Breaker(clock=clock)
    for _ in range(3):
        b.record("m", failed=True)
    clock.now += 61
    assert [b.allow("m") for _ in range(4)] == [True, False, False, False]


def test_a_rejected_request_is_not_an_outage_and_resets_the_count():
    b = Breaker()
    gw, calls = gateway(b, {"main": fail(Rejected()), "backup": lambda: ai("ok")})
    for _ in range(5):
        gw.invoke([])
    assert calls.count("main") == 5
    b.record("x", True), b.record("x", True), b.record("x", False), b.record("x", True)
    assert b.state("x") == "closed"


def test_every_model_open_raises_the_usual_error():
    b = Breaker()
    for _ in range(3):
        b.record("only", failed=True)
    gw, calls = gateway(b, {"only": lambda: ai("x")})
    with pytest.raises(RuntimeError, match="all models failed for fast"):
        gw.invoke([])
    assert calls == [] and gw.failures == 1


def test_without_a_breaker_no_model_is_ever_skipped():
    gw, calls = gateway(None, {"main": fail(Down()), "backup": lambda: ai("ok")})
    for _ in range(5):
        gw.invoke([])
    assert calls.count("main") == 5


def test_what_counts_as_an_outage():
    import httpx
    import openai
    request = httpx.Request("POST", "http://x")
    assert is_outage(openai.APITimeoutError(request)) and is_outage(httpx.ReadTimeout("t")) and is_outage(TimeoutError())
    assert is_outage(ValueError({"message": "upstream", "code": 502})) and is_outage(ValueError({"code": 429}))
    assert not is_outage(ValueError({"code": 400})) and not is_outage(ValueError("bad reply")) and not is_outage(KeyError("choices"))
