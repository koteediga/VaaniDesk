from fastapi.testclient import TestClient

from src.main import app


def test_health_and_event_endpoints():
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        events = client.get("/api/events")
        assert events.status_code == 200
        assert len(events.json()["events"]) >= 6
