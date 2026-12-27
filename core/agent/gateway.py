# core/agent/gateway.py
"""Every model call goes through here: primary then backup model, usage and cost, budgets checked before each call."""
import threading
import time
from dataclasses import dataclass, field

from core.agent import recorder, timed_http, tracing
from core.agent.breaker import SHARED, is_outage

# USD per million tokens charged when the provider reports no cost and the model has no listed price:
# overcounting keeps the daily cap from failing open.
FALLBACK_PRICE = (1.0, 4.0)
# Longest answer in tokens, by the kind of model. The longest good one on the live sites had about 10,000; without a limit a model
# that repeats itself writes until its own maximum, which can be 900,000.
MAX_ANSWER, MAX_LONG_ANSWER = 16_000, 32_000


class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    max_usd: float
    max_tokens: int
    max_tool_calls: int
    deadline: float                     # time.monotonic() value
    usd: float = 0.0
    tokens: int = 0
    tool_calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)   # scenario threads share one budget

    def check(self) -> None:
        if self.usd >= self.max_usd:
            raise BudgetExceeded("run cost budget reached")
        if self.tokens >= self.max_tokens:
            raise BudgetExceeded("run token budget reached")
        if self.tool_calls >= self.max_tool_calls:
            raise BudgetExceeded("tool call budget reached")
        if time.monotonic() >= self.deadline:
            raise BudgetExceeded("time budget reached")

    def reserve(self, seconds: float) -> None:
        """Time the final report is always allowed, even when investigating used the whole budget."""
        self.deadline = max(self.deadline, time.monotonic() + seconds)

    def add(self, usd: float, tokens: int) -> None:
        with self._lock:
            self.usd += usd
            self.tokens += tokens


def chat_factory(config):
    """Production factory: an OpenAI-compatible chat model on OpenRouter, locked to no-data-collection providers
    that support tool calling. Imported lazily so tests never need the network stack."""
    from langchain_openai import ChatOpenAI

    def make(name: str):
        # Under this name in the body: the SDK would send max_completion_tokens, which no provider of these models lists, and
        # with require_parameters that leaves nobody to answer.
        limit = {"max_tokens": MAX_LONG_ANSWER if name in config.strong_models else MAX_ANSWER}
        # Only the first strong model: a backup further down may be the fast model, which keeps its own depth of thought.
        extra = {"reasoning": {"effort": config.strong_effort}} if config.strong_effort and name in config.strong_models[:1] else {}
        return ChatOpenAI(model=name, api_key=config.api_key, base_url=config.base_url, timeout=60, max_retries=0,
                          http_client=timed_http.client(),       # the total limit; `timeout` counts only silence
                          temperature=0, extra_body={"provider": {"data_collection": "allow" if name in config.public_models else "deny",
                                                                  "require_parameters": True},
                                                     "usage": {"include": True}, **limit, **extra})
    return make


def cost_of(prices: dict, model: str, msg) -> tuple[float, int]:
    """What one reply cost, and its tokens: the provider's own figure when it gives one."""
    usage = getattr(msg, "usage_metadata", None) or {}
    tin, tout = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    reported = ((getattr(msg, "response_metadata", None) or {}).get("token_usage") or {}).get("cost")
    if reported is not None:
        return float(reported), tin + tout
    pin, pout = prices.get(model, FALLBACK_PRICE)
    return tin * pin / 1e6 + tout * pout / 1e6, tin + tout


def _record(at: float, role: str, name: str, backup: bool, system: tuple, messages: list, tools, msg=None, error: str | None = None,
            usd: float = 0.0) -> None:
    """The exact call, for the owner's console: enough to read it and to send it again."""
    rec = recorder.current()
    if rec is None:
        return
    from langchain_core.messages import message_to_dict, messages_to_dict
    from langchain_core.utils.function_calling import convert_to_openai_tool
    usage = getattr(msg, "usage_metadata", None) or {}
    prompt, version, chars = system
    try:
        payload = {"model": name, "role": role, "backup": backup, "error": error, "usd": round(usd, 6), "tokens_in": usage.get("input_tokens"),
                   "tokens_out": usage.get("output_tokens"), "prompt": prompt, "version": version, "prompt_chars": chars,
                   "messages": messages_to_dict(messages), "tools": [convert_to_openai_tool(t) for t in tools or []],
                   "reply": message_to_dict(msg) if msg is not None else None}
    except Exception:                                    # a message that cannot be written down must not end a visitor's run
        return
    rec.add("model", at, (time.time() - at) * 1000, payload)


def _owners_prompt(messages: list) -> tuple[list, tuple]:
    """The messages with the owner's live prompt text in place of the code's, and (prompt id, version, its length)."""
    from langchain_core.messages import SystemMessage

    from core.control import prompts
    rec, first = recorder.current(), messages[0] if messages else None
    if rec is None or not isinstance(first, SystemMessage) or not isinstance(first.content, str):
        return messages, (None, 0, 0)
    found = prompts.find(first.content)
    text, prompt, version = prompts.swap(first.content, rec.prompts)
    chars = len(text) - (len(first.content) - len(found.text)) if found else 0
    return ([SystemMessage(text), *messages[1:]] if version else messages), (prompt, version, chars)


class Gateway:
    def __init__(self, models_by_role, factory, prices, budget: Budget, on_usage, day_guard, breaker=SHARED):
        self.models_by_role, self.factory, self.prices = models_by_role, factory, prices
        self.budget, self.on_usage, self.day_guard = budget, on_usage, day_guard
        self.breaker = breaker                  # None: never skip a model (the benchmark measures each one alone)
        self.failures = 0                       # calls where every model failed (bad key, no credit, provider down)

    def _cost(self, model: str, msg) -> tuple[float, int]:
        return cost_of(self.prices, model, msg)

    def invoke(self, messages: list, tools: list | None = None, role: str = "fast"):
        self.budget.check()
        self.day_guard()
        last_error = "circuit open"
        messages, system = _owners_prompt(messages)
        for i, name in enumerate(self.models_by_role.get(role) or []):
            state = self.breaker.state(name) if self.breaker else None
            if self.breaker and not self.breaker.allow(name):
                continue
            model, at = self.factory(name), time.time()
            with tracing.chat(name, backup=i > 0, breaker=state) as span:
                limit = timed_http.ends.set(time.monotonic() + timed_http.SHORT.get(role, timed_http.LONG))
                try:
                    msg = (model.bind_tools(tools) if tools else model).invoke(messages)
                except BudgetExceeded:
                    raise
                except Exception as exc:             # provider down, rate limited, malformed response: try the backup
                    last_error = type(exc).__name__
                    span.failed(last_error)
                    _record(at, role, name, i > 0, system, messages, tools, error=last_error)
                    if self.breaker:
                        self.breaker.record(name, failed=is_outage(exc))
                    continue
                finally:
                    timed_http.ends.reset(limit)
                if self.breaker:
                    self.breaker.record(name, failed=False)
                usd, tokens = self._cost(name, msg)
                usage = getattr(msg, "usage_metadata", None) or {}
                span.set(cost=usd, tokens_in=usage.get("input_tokens"), tokens_out=usage.get("output_tokens"))
            _record(at, role, name, i > 0, system, messages, tools, msg, usd=usd)
            self.budget.add(usd, tokens)
            provider = str((getattr(msg, "response_metadata", None) or {}).get("model_provider") or "openrouter")
            self.on_usage(name, provider, usd, tokens)
            return msg
        self.failures += 1
        raise RuntimeError(f"all models failed for {role}: {last_error}")   # never echo provider text (may carry request details)
