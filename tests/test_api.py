import os

os.environ["DATABASE_URL"] = "sqlite:///./test-api.db"
os.environ["ADMIN_TOKEN"] = "test-token"
from fastapi.testclient import TestClient
from app.main import app
import pytest


def test_auth_ingest_search():
    with TestClient(app) as c:
        assert c.post("/ingest/seed").status_code == 401
        h = {"Authorization": "Bearer test-token"}
        assert c.post("/ingest/seed", headers=h).status_code == 200
        assert c.post("/ingest/seed", headers=h).json()["embeddings"] == 0
        result = c.get("/search", params={"q": "python", "remote": True}).json()
        assert result["results"] and all(r["job"]["remote"] for r in result["results"])
        assert c.get("/search", params={"q": "x", "mode": "invalid"}).status_code == 422
        assert c.get("/jobs", params={"limit": -1}).status_code == 422
        first_page = c.get("/jobs", params={"limit": 2}).json()
        second_page = c.get("/jobs", params={"limit": 2, "offset": 2}).json()
        assert len(first_page) == len(second_page) == 2
        assert first_page + second_page == c.get("/jobs", params={"limit": 4}).json()
        assert (
            c.post("/saved-searches", headers=h, json={"query": "python"}).status_code
            == 200
        )
        assert c.get("/saved-searches", headers=h).json()
        assert c.get("/").status_code == 200


@pytest.mark.parametrize("path", ["/search", "/search/explain"])
def test_saved_profile_requires_operator_access(path):
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test-token"}
        profile = client.post("/profiles", headers=headers, json={"skills": ["python"]})
        assert profile.status_code == 200
        query = {"q": "engineer", "profile_id": profile.json()["id"]}
        authorized = client.get(path, params=query, headers=headers)
        assert authorized.status_code == 200
        assert authorized.headers["Cache-Control"] == "private, no-store"
        for denied_headers in ({}, {"Authorization": "Bearer wrong-token"}):
            denied = client.get(path, params=query, headers=denied_headers)
            assert denied.status_code == 401
            assert denied.headers["Cache-Control"] == "private, no-store"
        assert client.get(path, params={"q": "engineer"}).status_code == 200
