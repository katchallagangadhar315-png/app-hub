"""Tests for authentication, user profile, account deletion, and removal of admin/role endpoints."""

from fastapi.testclient import TestClient

from app.core.config import settings
from tests.conftest import auth_headers, register_user


def test_register_login_and_no_roles(client: TestClient):
    res = client.post(
        "/api/v1/auth/register",
        json={"name": "Alice User", "email": "alice@example.com", "password": "Password123!"},
    )
    assert res.status_code == 201
    data = res.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert "role" not in data["user"]
    assert data["user"]["email"] == "alice@example.com"

    # Starter categories are automatically created for the new user
    hdr = {"Authorization": f"Bearer {data['access_token']}"}
    cats = client.get("/api/v1/categories", headers=hdr).json()
    assert len(cats) >= 3

    # Sign in & refresh
    hdr2 = auth_headers(client, "alice@example.com", "Password123!")
    assert client.get("/api/v1/users/me", headers=hdr2).status_code == 200
    ref = client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert ref.status_code == 200
    assert "access_token" in ref.json()


def test_removed_admin_routes_return_404(client: TestClient):
    hdr = register_user(client, "Bob", "bob@example.com")
    assert client.get("/api/v1/admin/users", headers=hdr).status_code == 404
    assert client.get("/api/v1/admin/settings", headers=hdr).status_code == 404
    assert client.get("/api/v1/groups", headers=hdr).status_code == 404
    assert client.get("/api/v1/access-requests", headers=hdr).status_code == 404


def test_registration_toggle(client: TestClient):
    settings.ALLOW_SELF_REGISTRATION = False
    try:
        res = client.post(
            "/api/v1/auth/register",
            json={"name": "Blocked", "email": "blocked@example.com", "password": "Password123!"},
        )
        assert res.status_code == 403
    finally:
        settings.ALLOW_SELF_REGISTRATION = True


def test_password_change_and_reset_flow(client: TestClient):
    hdr = register_user(client, "Carol", "carol@example.com", "Password123!")

    bad = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "WrongPassword1!", "new_password": "NewPassword456!"},
        headers=hdr,
    )
    assert bad.status_code == 400

    ok = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "Password123!", "new_password": "NewPassword456!"},
        headers=hdr,
    )
    assert ok.status_code == 200

    hdr_new = auth_headers(client, "carol@example.com", "NewPassword456!")
    assert client.get("/api/v1/users/me", headers=hdr_new).status_code == 200

    forgot = client.post("/api/v1/auth/forgot-password", json={"email": "carol@example.com"})
    assert forgot.status_code == 200


def test_profile_preferences_and_account_deletion(client: TestClient):
    hdr = register_user(client, "Dave", "dave@example.com", "Password123!")
    client.post("/api/v1/apps", json={"name": "Dave App", "url": "https://example.org"}, headers=hdr)

    upd = client.patch(
        "/api/v1/users/me",
        json={"name": "Dave Updated", "theme": "dark", "view_mode": "list", "ai_confirm_all": True},
        headers=hdr,
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["name"] == "Dave Updated"
    assert body["theme"] == "dark"
    assert body["view_mode"] == "list"
    assert body["ai_confirm_all"] is True

    # Delete account cascades cleanly
    del_res = client.delete("/api/v1/users/me", headers=hdr)
    assert del_res.status_code == 204
    assert client.get("/api/v1/users/me", headers=hdr).status_code == 401
    login_fail = client.post("/api/v1/auth/login", json={"email": "dave@example.com", "password": "Password123!"})
    assert login_fail.status_code == 401


def test_health_auth_config_and_cors_preflight(client: TestClient):
    health = client.get("/api/v1/health", headers={"Origin": "http://localhost:5500"})
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # Unknown /api/* route always returns JSON 404, not HTML
    api_404 = client.get("/api/x")
    assert api_404.status_code == 404
    assert "application/json" in api_404.headers.get("content-type", "")

    cfg = client.get("/api/v1/auth/config")
    assert cfg.status_code == 200
    body = cfg.json()
    assert "app_name" in body
    assert "allow_registration" in body
    assert "allow_self_registration" in body

    from app.core.config import settings
    if "http://localhost:5500" in settings.cors_origins_list:
        preflight = client.options(
            "/api/v1/auth/login",
            headers={
                "Origin": "http://localhost:5500",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5500"


def test_production_config_validation_and_database_url_normalization():
    import pytest
    from pydantic import ValidationError
    from app.core.config import Settings, normalize_database_url

    assert normalize_database_url("postgres://u:p@host:5432/db") == "postgresql+psycopg2://u:p@host:5432/db"
    assert normalize_database_url("postgresql://u:p@host:5432/db") == "postgresql+psycopg2://u:p@host:5432/db"
    assert normalize_database_url("sqlite:///./app_hub.db") == "sqlite:///./app_hub.db"

    with pytest.raises(ValidationError):
        Settings(ENVIRONMENT="production", SECRET_KEY="change-me-to-a-long-random-secret-key-in-production")

    prod = Settings(ENVIRONMENT="production", SECRET_KEY="x" * 40, ENABLE_DOCS=False)
    assert prod.docs_enabled is False
    assert Settings(ENVIRONMENT="production", SECRET_KEY="x" * 40, ENABLE_DOCS=True).docs_enabled is True
