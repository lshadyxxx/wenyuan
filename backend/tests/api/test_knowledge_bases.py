from support.knowledge_bases import client
import pytest
from fastapi.testclient import TestClient


def test_knowledge_base_can_be_created_listed_and_retrieved(client: TestClient) -> None:
    response = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "  运营规则  ", "description": "跨境团队的操作手册"},
    )

    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "运营规则"
    assert created["description"] == "跨境团队的操作手册"
    assert created["type"] == "document"
    assert created["processing_defaults"] == {}

    listed = client.get("/api/v1/knowledge-bases")
    retrieved = client.get(f"/api/v1/knowledge-bases/{created['id']}")

    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [created["id"]]
    assert retrieved.status_code == 200
    assert retrieved.json() == created


def test_duplicate_active_name_returns_stable_conflict_and_keeps_data(
    client: TestClient,
) -> None:
    first = client.post("/api/v1/knowledge-bases", json={"name": "售后政策"})
    duplicate = client.post("/api/v1/knowledge-bases", json={"name": " 售后政策 "})

    assert first.status_code == 201
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "knowledge_base_name_conflict"
    assert duplicate.json()["request_id"]
    assert len(client.get("/api/v1/knowledge-bases").json()) == 1


@pytest.mark.parametrize(
    ("payload", "expected_location"),
    [
        ({"name": "   "}, "name"),
        ({"name": "a" * 101}, "name"),
        ({"name": "有效名称", "description": "x" * 2001}, "description"),
        ({"name": "FAQ", "type": "faq"}, "type"),
    ],
)
def test_invalid_knowledge_base_input_returns_safe_validation_error(
    client: TestClient, payload: dict[str, str], expected_location: str
) -> None:
    response = client.post("/api/v1/knowledge-bases", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["request_id"]
    assert expected_location in str(body["details"])
    assert "input" not in body["details"]


def test_missing_knowledge_base_returns_stable_not_found(client: TestClient) -> None:
    response = client.get(
        "/api/v1/knowledge-bases/00000000-0000-0000-0000-000000000099"
    )

    assert response.status_code == 404
    assert response.json()["code"] == "knowledge_base_not_found"
    assert response.json()["request_id"]
