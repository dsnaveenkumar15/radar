# core/agent/breaker.py
"""Circuit breaker for model calls: a model that fails three times in a row is skipped for a minute, then gets one trial."""
import threading
import time


def is_outage(exc: Exception) -> bool:
    """The provider is unreachable or overloaded. A rejected request (other 4xx) or an unusable reply is not an outage."""
    code = getattr(exc, "status_code", None)
    if code is None and exc.args and isinstance(exc.args[0], dict):
        code = exc.args[0].get("code")              # an error object in a 200 reply: langchain-openai raises ValueError(dict)
    if isinstance(code, int):
        return code in (408, 429) or code >= 500
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    return any(c.__name__ in ("APIConnectionError", "TransportError") for c in type(exc).__mro__)    # openai, httpx


class Breaker:
    """ponytail: state in this process, fine for one web container per app; move it to Redis if web ever runs more copies."""

    def __init__(self, failures: int = 3, cooldown: float = 60, clock=time.monotonic):
        self.failures, self.cooldown, self.clock = failures, cooldown, clock
        self._state: dict[str, tuple[int, float]] = {}      # model -> (failures in a row, closed again at)
        self._lock = threading.Lock()

    def state(self, name: str) -> str:
        count, until = self._state.get(name, (0, 0.0))
        return "closed" if count < self.failures else "open" if self.clock() < until else "half_open"

    def allow(self, name: str) -> bool:
        """False while the model is skipped. After the cooldown the first caller gets the trial and the others keep
        skipping for one more cooldown, so a trial that never reports back cannot block the model for good."""
        with self._lock:
            state = self.state(name)
            if state == "half_open":
                self._state[name] = (self._state[name][0], self.clock() + self.cooldown)
            return state != "open"

    def record(self, name: str, failed: bool) -> None:
        with self._lock:
            if failed:
                self._state[name] = (self._state.get(name, (0, 0.0))[0] + 1, self.clock() + self.cooldown)
            else:
                self._state.pop(name, None)


SHARED = Breaker()                                          # one per process: every run learns from the others
