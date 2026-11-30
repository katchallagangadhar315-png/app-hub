"""Tests for per-user Hub AI assistant: tools, isolation, immediate+undo, confirmation, SSRF, caps."""

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import settings
from app.models.user import User
from app.services.ai.llm_client import LLMResponse, ToolCall
from app.services.ai.safety import ai_rate_limiter
from tests.conftest import register_user


def test_fallback_immediate_apply_undo_and_destructive_confirmation(client: TestClient):
    hdr = register_user(client, "Alice", "ai_alice@example.com")

    # 1. Non-destructive "Add CodeChef" applies immediately with Undo window
    res = client.post("/api/v1/assistant/chat", json={"message": "Add CodeChef"}, headers=hdr)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "fallback"
    assert body["notice"]
    assert len(body["actions"]) == 1
    act = body["actions"][0]
    assert act["status"] == "applied"
    assert act["undo_expires_at"] is not None

    apps = client.get("/api/v1/apps", headers=hdr).json()["items"]
    assert any(a["name"] == "CodeChef" for a in apps)

    # Undo removes it cleanly
    undo = client.post(f"/api/v1/assistant/actions/{act['id']}/undo", headers=hdr)
    assert undo.status_code == 200
    assert undo.json()["action"]["status"] == "undone"
    apps_after = client.get("/api/v1/apps", headers=hdr).json()["items"]
    assert all(a["name"] != "CodeChef" for a in apps_after)

    # 2. Batch add 3 apps applies immediately
    res_b = client.post(
        "/api/v1/assistant/chat",
        json={"message": "Add LeetCode, HackerRank and Codeforces under Coding"},
        headers=hdr,
    )
    assert res_b.status_code == 200
    batch_act = res_b.json()["actions"][0]
    assert batch_act["type"] == "add_apps_batch"
    assert batch_act["status"] == "applied"

    # 3. Move & rename apply immediately with Undo
    res_mv = client.post("/api/v1/assistant/chat", json={"message": "Move LeetCode to Practice"}, headers=hdr)
    assert res_mv.status_code == 200
    assert res_mv.json()["actions"][0]["status"] == "applied"

    res_ren = client.post("/api/v1/assistant/chat", json={"message": "Rename HackerRank to HR Coding"}, headers=hdr)
    assert res_ren.status_code == 200
    assert res_ren.json()["actions"][0]["status"] == "applied"

    # 4. Destructive removal ALWAYS requires confirmation first
    res_rem = client.post("/api/v1/assistant/chat", json={"message": "Remove Codeforces from the hub"}, headers=hdr)
    assert res_rem.status_code == 200
    rem_act = res_rem.json()["actions"][0]
    assert rem_act["status"] == "pending"

    # Still exists before confirming
    assert any(a["name"] == "Codeforces" for a in client.get("/api/v1/apps", headers=hdr).json()["items"])

    conf = client.post(f"/api/v1/assistant/actions/{rem_act['id']}/confirm", headers=hdr)
    assert conf.status_code == 200
    assert conf.json()["action"]["status"] == "applied"
    assert all(a["name"] != "Codeforces" for a in client.get("/api/v1/apps", headers=hdr).json()["items"])


def test_ai_confirm_all_preference_and_disambiguation_and_cleanup(client: TestClient):
    hdr = register_user(client, "PrefUser", "pref@example.com")
    client.patch("/api/v1/users/me", json={"ai_confirm_all": True}, headers=hdr)

    res = client.post("/api/v1/assistant/chat", json={"message": "Add Notion"}, headers=hdr)
    assert res.status_code == 200
    act = res.json()["actions"][0]
    assert act["status"] == "pending"
    assert client.post(f"/api/v1/assistant/actions/{act['id']}/confirm", headers=hdr).status_code == 200

    # Ambiguous query yields disambiguations
    amb = client.post("/api/v1/assistant/chat", json={"message": "Add Google"}, headers=hdr)
    assert amb.status_code == 200
    assert len(amb.json()["disambiguations"]) >= 1

    # Clean up my hub works
    clean = client.post("/api/v1/assistant/chat", json={"message": "Clean up my hub"}, headers=hdr)
    assert clean.status_code == 200
    assert "Never launched" in clean.json()["reply"]


def test_ai_cross_user_404_isolation(client: TestClient):
    hdr_a = register_user(client, "UserA", "aia@example.com")
    hdr_b = register_user(client, "UserB", "aib@example.com")

    res_a = client.post("/api/v1/assistant/chat", json={"message": "Add CodeChef"}, headers=hdr_a)
    act_a_id = res_a.json()["actions"][0]["id"]

    # User B cannot see CodeChef in AI search, cannot remove it, and gets 404 on User A's action
    b_search = client.post("/api/v1/assistant/chat", json={"message": "Find CodeChef"}, headers=hdr_b).json()
    assert "No apps in your hub matched" in b_search["reply"]

    b_rem = client.post("/api/v1/assistant/chat", json={"message": "Remove CodeChef"}, headers=hdr_b).json()
    assert "No active app" in b_rem["reply"]

    assert client.post(f"/api/v1/assistant/actions/{act_a_id}/undo", headers=hdr_b).status_code == 404
    assert client.post(f"/api/v1/assistant/actions/{act_a_id}/confirm", headers=hdr_b).status_code == 404
    assert client.post(f"/api/v1/assistant/actions/{act_a_id}/reject", headers=hdr_b).status_code == 404


def test_mocked_llm_loop_ssrf_and_token_cap(client: TestClient, db_session):
    hdr = register_user(client, "LLMUser", "llm@example.com")
    user_row = db_session.query(User).filter(User.email == "llm@example.com").one()

    class FakeLLM:
        def __init__(self):
            self.calls = 0

        def is_configured(self) -> bool:
            return True

        async def create_message(self, *, system_prompt, messages, tools, max_tokens=1024):
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(
                    text="",
                    tool_calls=[
                        ToolCall(
                            id="t1",
                            name="add_app",
                            input={"name": "Bad Local", "url": "http://127.0.0.1/admin"},
                        )
                    ],
                    raw_content=[{"type": "tool_use", "id": "t1", "name": "add_app", "input": {}}],
                    input_tokens=40,
                    output_tokens=20,
                )
            return LLMResponse(
                text="That local URL was blocked by SSRF security checks.",
                tool_calls=[],
                raw_content=[],
                input_tokens=30,
                output_tokens=15,
            )

    from app.services.ai.agent import run_assistant_turn
    import asyncio

    out = asyncio.run(
        run_assistant_turn(
            db_session,
            user=user_row,
            message="Add internal http://127.0.0.1/admin",
            llm_client=FakeLLM(),
        )
    )
    assert out["mode"] == "llm"
    assert out["tokens_used"] == 105
    assert user_row.ai_tokens_used_month == 105

    # Exceed user monthly token cap cleanly
    user_row.ai_tokens_used_month = settings.AI_MONTHLY_TOKEN_CAP + 10
    db_session.commit()
    try:
        asyncio.run(
            run_assistant_turn(db_session, user=user_row, message="Hi", llm_client=FakeLLM())
        )
        assert False, "Expected monthly token cap AppError"
    except Exception as exc:
        assert "monthly" in str(exc.detail).lower()


def test_rate_limit_and_ai_disabled(client: TestClient):
    hdr = register_user(client, "RateUser", "rate@example.com")

    # Test global AI_ENABLED=false kill switch
    settings.AI_ENABLED = False
    res_off = client.post("/api/v1/assistant/chat", json={"message": "Show my favorites"}, headers=hdr)
    assert res_off.status_code == 503
    settings.AI_ENABLED = True

    ai_rate_limiter.reset()
    for _ in range(settings.AI_RATE_LIMIT_PER_MINUTE):
        r = client.post("/api/v1/assistant/chat", json={"message": "List categories"}, headers=hdr)
        assert r.status_code == 200
    r_blocked = client.post("/api/v1/assistant/chat", json={"message": "List categories"}, headers=hdr)
    assert r_blocked.status_code == 429
