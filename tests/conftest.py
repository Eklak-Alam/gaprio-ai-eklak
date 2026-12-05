from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Tests never read the developer's .env or talk to real services
os.environ.setdefault("SERVICE_TOKEN", "test-token")


@pytest.fixture
def redis():
    import fakeredis

    return fakeredis.FakeAsyncRedis(decode_responses=True)
