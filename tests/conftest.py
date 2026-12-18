"""Shared test fixtures: a fixed date, a fixed clock, a temporary state folder and a fake phone."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import ROOT, load_yaml
from app.main import app, get_service
from app.service import ShiftService
from app.store import Store

TZ = ZoneInfo("America/New_York")
ANCHOR = date(2027, 1, 13)                       # "today" in the sample data
NOW = datetime(2027, 1, 14, 5, 0, tzinfo=TZ)     # 5 a.m. tomorrow: two hours before the 7 a.m. shift
CALLOFF_SHIFT = "SH036"                          # Maria Lopez, tomorrow 07:00-15:00, Memory Care


class FakeDialer:
    """Stands in for Retell: records who we 'called' and returns fake call IDs."""
    def __init__(self):
        self.calls = []

    def __call__(self, to_number, agent_id, variables, metadata):
        self.calls.append({"to": to_number, "agent": agent_id, "vars": variables, "meta": metadata})
        return f"call_{len(self.calls)}"


@pytest.fixture
def cfg():
    return load_yaml("ranking.yaml")


@pytest.fixture
def policy():
    return load_yaml("policy.yaml")


@pytest.fixture
def store(tmp_path):
    return Store(ROOT / "data", tmp_path / "state", TZ, ANCHOR)


@pytest.fixture
def dialer():
    return FakeDialer()


@pytest.fixture
def service(store, cfg, policy, dialer):
    return ShiftService(store, cfg, policy, dialer, outbound_agent_id="agent_out",
                        supervisor_agent_id="agent_sup", supervisor_phone="+15550109999",
                        clock=lambda: NOW)


@pytest.fixture
def client(service):
    app.dependency_overrides[get_service] = lambda: service
    yield TestClient(app)
    app.dependency_overrides.clear()


def fn(client, name, args, call_id="inbound_1", from_number="+15550100001"):
    """Send a request shaped exactly like Retell's custom-function call."""
    body = {"name": name, "call": {"call_id": call_id, "from_number": from_number}, "args": args}
    return client.post(f"/functions/{name}", json=body)
