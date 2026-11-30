"""Tests for per-user apps, strict 404 ownership isolation, catalog picker, trash, stats, import/export."""

import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.services.ai.url_resolver import load_known_apps
from tests.conftest import register_user


def test_known_apps_catalog_has_200_plus_items(client: TestClient):
    items = load_known_apps()
    assert len(items) >= 200
    hdr = register_user(client, "Alice", "alice@example.com")
    res = client.get("/api/v1/catalog?q=codechef", headers=hdr)
    assert res.status_code == 200
    matches = res.json()
    assert len(matches) >= 1
    cid = matches[0]["id"]

    added = client.post(f"/api/v1/catalog/{cid}/add", headers=hdr)
    assert added.status_code == 201
    assert added.json()["name"] == matches[0]["name"]

    dup = client.post(f"/api/v1/catalog/{cid}/add", headers=hdr)
    assert dup.status_code == 409


def test_strict_404_cross_user_isolation(client: TestClient):
    hdr_a = register_user(client, "User A", "usera@example.com")
    hdr_b = register_user(client, "User B", "userb@example.com")

    cat_a = client.post("/api/v1/categories", json={"name": "PrivateCat", "color": "#4f46e5"}, headers=hdr_a).json()
    app_a = client.post(
        "/api/v1/apps",
        json={"name": "Secret Tool", "url": "https://example.com/secret", "category_id": cat_a["id"]},
        headers=hdr_a,
    ).json()

    # User B receives 404 (not 403) across EVERY app/category/favorite route
    assert client.get(f"/api/v1/apps/{app_a['id']}", headers=hdr_b).status_code == 404
    assert client.patch(f"/api/v1/apps/{app_a['id']}", json={"name": "Stolen"}, headers=hdr_b).status_code == 404
    assert client.delete(f"/api/v1/apps/{app_a['id']}", headers=hdr_b).status_code == 404
    assert client.post(f"/api/v1/apps/{app_a['id']}/restore", headers=hdr_b).status_code == 404
    assert client.post(f"/api/v1/apps/{app_a['id']}/launch", headers=hdr_b).status_code == 404
    assert client.post(f"/api/v1/favorites/{app_a['id']}", headers=hdr_b).status_code == 404
    assert client.delete(f"/api/v1/favorites/{app_a['id']}", headers=hdr_b).status_code == 404
    assert client.patch(f"/api/v1/categories/{cat_a['id']}", json={"name": "Hack"}, headers=hdr_b).status_code == 404
    assert client.delete(f"/api/v1/categories/{cat_a['id']}", headers=hdr_b).status_code == 404

    # User B's list/stats/export contain none of User A's items
    b_apps = client.get("/api/v1/apps", headers=hdr_b).json()["items"]
    assert all(a["id"] != app_a["id"] for a in b_apps)
    b_stats = client.get("/api/v1/stats/me", headers=hdr_b).json()
    assert b_stats["total_apps"] == 0


def test_per_user_unique_url_allows_different_users_same_url(client: TestClient):
    hdr_a = register_user(client, "Alice", "alice2@example.com")
    hdr_b = register_user(client, "Bob", "bob2@example.com")

    r1 = client.post("/api/v1/apps", json={"name": "GitHub", "url": "https://github.com"}, headers=hdr_a)
    assert r1.status_code == 201

    # Duplicate inside same user's hub -> 409
    r_dup = client.post("/api/v1/apps", json={"name": "GitHub Mirror", "url": "https://GITHUB.com"}, headers=hdr_a)
    assert r_dup.status_code == 409

    # Same URL in User B's hub -> 201 OK
    r2 = client.post("/api/v1/apps", json={"name": "GitHub", "url": "https://github.com"}, headers=hdr_b)
    assert r2.status_code == 201


def test_trash_restore_reorder_and_export_import(client: TestClient):
    hdr = register_user(client, "Organizer", "org@example.com")
    a1 = client.post("/api/v1/apps", json={"name": "Alpha", "url": "https://alpha.example.org"}, headers=hdr).json()
    a2 = client.post("/api/v1/apps", json={"name": "Beta", "url": "https://beta.example.org"}, headers=hdr).json()

    # Reorder
    reordered = client.post("/api/v1/apps/reorder", json={"ordered_ids": [a2["id"], a1["id"]]}, headers=hdr)
    assert reordered.status_code == 200
    assert [a["name"] for a in reordered.json()] == ["Beta", "Alpha"]

    # Launch Alpha + favorite
    assert client.post(f"/api/v1/apps/{a1['id']}/launch", headers=hdr).status_code == 200
    assert client.post(f"/api/v1/favorites/{a1['id']}", headers=hdr).status_code in (200, 201)

    # Personal stats check
    stats = client.get("/api/v1/stats/me", headers=hdr).json()
    assert stats["total_apps"] == 2
    assert stats["total_launches"] == 1
    assert stats["favorites_count"] == 1
    assert any(u["name"] == "Beta" for u in stats["never_used_apps"])

    # Soft delete Alpha -> Trash -> Restore
    assert client.delete(f"/api/v1/apps/{a1['id']}", headers=hdr).status_code == 204
    trash = client.get("/api/v1/apps/trash", headers=hdr).json()
    assert len(trash) == 1 and trash[0]["id"] == a1["id"]

    restored = client.post(f"/api/v1/apps/{a1['id']}/restore", headers=hdr)
    assert restored.status_code == 200
    assert restored.json()["deleted_at"] is None

    # Export JSON
    exported = client.get("/api/v1/hub/export", headers=hdr)
    assert exported.status_code == 200
    bundle = exported.json()
    assert len(bundle["apps"]) == 2

    # Import into another user's hub
    hdr_b = register_user(client, "Importer", "importer@example.com")
    imp = client.post(
        "/api/v1/hub/import",
        files={"file": ("hub.json", json.dumps(bundle).encode("utf-8"), "application/json")},
        headers=hdr_b,
    )
    assert imp.status_code == 200
    assert imp.json()["created_apps"] == 2


def test_ssrf_url_blocked_on_manual_add(client: TestClient):
    hdr = register_user(client, "Sec", "sec@example.com")
    with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 80))]):
        res = client.post("/api/v1/apps", json={"name": "Meta", "url": "http://169.254.169.254/latest"}, headers=hdr)
        assert res.status_code == 400
        res2 = client.post("/api/v1/apps", json={"name": "Internal", "url": "https://internal.example.com"}, headers=hdr)
        assert res2.status_code == 400
