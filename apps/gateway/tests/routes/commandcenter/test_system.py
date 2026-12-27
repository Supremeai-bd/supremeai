from .conftest import ADMIN_HEADERS, client


def test_commandcenter_system_config():
    resp = client.get("/admin-api/commandcenter/system/config", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    # বাংলা (Dynamic Audit crack 2): POST এখন আসল ConfigService-এ লেখে —
    # registry-বহির্ভূত key fail-closed 422 (আগে ভুয়া 200 "updated" ছিল)।
    post_resp = client.post(
        "/admin-api/commandcenter/system/config",
        json={"key": "test_key", "value": "test_val"},
        headers=ADMIN_HEADERS,
    )
    assert post_resp.status_code == 422


def test_commandcenter_system_flags(monkeypatch):
    # বাংলা (Dynamic Audit crack 2): GET/POST এখন feature_flags টেবিলে আসল
    # read/write — fake DB দিয়ে contract যাচাই (আগে stub [] + fake "updated")।
    from core.api.routes.admin_dashboard import endpoints_flags as ef

    class _Query:
        def select(self, *args):
            return self

        def execute(self):
            return type("R", (), {"data": [{"feature_name": "test_flag", "enabled": True}]})()

    monkeypatch.setattr(ef, "_require_db", lambda: object())
    monkeypatch.setattr(ef, "_flags_table", lambda db: _Query())
    monkeypatch.setattr(
        ef,
        "upsert_feature_flag",
        lambda payload, *, actor: {"status": "success", "flag": {"name": payload["name"]}},
    )
    resp = client.get("/admin-api/commandcenter/system/flags", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json()[0]["name"] == "test_flag"
    post_resp = client.post(
        "/admin-api/commandcenter/system/flags",
        json={"flag": "test_flag", "enabled": True},
        headers=ADMIN_HEADERS,
    )
    assert post_resp.status_code == 200


def test_commandcenter_system_backups():
    resp = client.get("/admin-api/commandcenter/system/backups", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    post_resp = client.post("/admin-api/commandcenter/system/backups", headers=ADMIN_HEADERS)
    assert post_resp.status_code == 200
    restore_resp = client.post(
        "/admin-api/commandcenter/system/backups/b1/restore", headers=ADMIN_HEADERS
    )
    assert restore_resp.status_code == 200


def test_commandcenter_system_deploy_gate():
    resp = client.get("/admin-api/commandcenter/system/deploy-gate", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert "status" in resp.json()
    post_resp = client.post(
        "/admin-api/commandcenter/system/deploy-gate",
        json={"locked": True, "reason": "test"},
        headers=ADMIN_HEADERS,
    )
    assert post_resp.status_code == 200
