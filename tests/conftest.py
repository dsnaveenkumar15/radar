from functools import lru_cache

import httpx._transports.default as transports
import pytest

from core.db import connect

# Every app under test makes two HTTP clients, and each one read the whole certificate list from disk (0.25 s). Reading it once
# for the session changes no test and saves more than half of the suite's time.
transports.create_ssl_context = lru_cache(maxsize=8)(transports.create_ssl_context)


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "test.db")
    yield c
    c.close()
