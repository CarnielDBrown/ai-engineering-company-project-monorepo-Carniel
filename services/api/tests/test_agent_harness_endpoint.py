from conftest import auth_headers, login, register


def test_guardrail_summary_requires_authentication(client):
    response = client.get("/agent/guardrails/summary")

    assert response.status_code == 401


def test_guardrail_summary_returns_counts_without_event_content(client, monkeypatch):
    from agent_harness import GUARDRAILS

    GUARDRAILS.reset()
    GUARDRAILS.record("security", "blocked", "instruction_change_attempt")
    register(client)

    response = client.get(
        "/agent/guardrails/summary",
        headers=auth_headers(login(client)),
    )

    assert response.status_code == 200
    assert response.json() == {"structural": 0,
                               "content": 0, "security": 1, "total": 1}
    assert "instruction_change_attempt" not in response.text
    GUARDRAILS.reset()
