"""Keep ordinary trading-day tests independent of the host calendar."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest


@pytest.fixture(autouse=True)
def normal_store_clock(monkeypatch):
    # Date-specific tests override app.agent._store_now, the public test hook.
    from app import agent
    from app.agent_rules import store

    now = datetime(2026, 11, 23, 10, tzinfo=ZoneInfo(agent.STORE_TIMEZONE))
    monkeypatch.setattr(store, "_default_store_now", lambda: now)
