# core/agent/timed_http.py
"""A total time limit for one model call. The usual timeout counts only silence, and OpenRouter sends an empty byte every second
or two while a model works. Seen live on 2026-12-27: a model wrote 94,000 tokens for one small step, and the run stood still for
six minutes. The gateway's token limit ends the same thing from the other side."""
import functools
import importlib
import time
from contextvars import ContextVar

import httpx

LONG = 150                                              # seconds; writing a long answer took up to 60 on the live sites
SHORT = {"fast": 45, "victim": 45, "small": 45}         # by role; the longest of these took 9
ends: ContextVar[float | None] = ContextVar("model_call_ends", default=None)      # time.monotonic() value, set by the gateway


def timed(total: float = LONG, http=httpx):
    """A transport that ends a request after `total` seconds, or at `ends` when the gateway has set it. `http` is the library
    of the client it goes into: httpx, or httpx2, which newer OpenAI SDKs use."""
    class Until(http.SyncByteStream):
        def __init__(self, stream, end: float):
            self.stream, self.end = stream, end

        def __iter__(self):
            for chunk in self.stream:
                if time.monotonic() > self.end:
                    raise http.ReadTimeout("the model call took too long")   # the SDK turns it into its timeout error: an outage
                yield chunk

        def close(self) -> None:
            self.stream.close()

    class Timed(http.HTTPTransport):
        def handle_request(self, request):
            end = ends.get() or time.monotonic() + total
            response = super().handle_request(request)
            response.stream = Until(response.stream, end)
            return response
    return Timed()


@functools.cache
def client():
    """The OpenAI SDK's own client with the limit, one for the process. The SDK loads only when a model is called."""
    import openai
    base = next(c for c in openai.DefaultHttpxClient.__mro__ if c.__name__ == "Client")
    return openai.DefaultHttpxClient(transport=timed(http=importlib.import_module(base.__module__.partition(".")[0])))
