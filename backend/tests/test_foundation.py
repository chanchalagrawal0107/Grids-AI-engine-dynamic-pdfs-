from app.auth import create_tenant
from app.db import connect, migrate


def test_health_is_public(client):
    r = client.get("/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_request_id_echoed_or_generated(client):
    assert client.get("/v1/health", headers={"X-Request-Id": "abc-123"}).headers["x-request-id"] == "abc-123"
    assert len(client.get("/v1/health").headers["x-request-id"]) == 36


def test_me_requires_valid_key(client, settings):
    assert client.get("/v1/me").status_code == 401
    assert client.get("/v1/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/v1/me", headers={"Authorization": "Basic x"}).status_code == 401

    conn = connect(settings.db_path)
    tid_a, key_a = create_tenant(conn, "a")
    tid_b, key_b = create_tenant(conn, "b")
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {key_a}"}).json() == {"tenant_id": tid_a, "name": "a"}
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {key_b}"}).json()["tenant_id"] == tid_b


def test_key_is_not_stored_in_plaintext(settings):
    conn = connect(settings.db_path)
    migrate(conn)
    _, key = create_tenant(conn, "x")
    assert key not in [r[0] for r in conn.execute("SELECT api_key_hash FROM tenants")]


def test_migrations_idempotent(settings):
    conn = connect(settings.db_path)
    assert "0001_init.sql" in migrate(conn)
    assert migrate(conn) == []


def test_cors_allows_configured_origin(client):
    r = client.options("/v1/me", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_failed_migration_rolls_back(settings, tmp_path, monkeypatch):
    import pytest
    from app import db

    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_ok.sql").write_text("CREATE TABLE a (x INT);")
    (mig / "0002_bad.sql").write_text("CREATE TABLE b (x INT); INSERT INTO nope VALUES (1);")
    monkeypatch.setattr(db, "MIGRATIONS", mig)
    conn = connect(tmp_path / "m.db")
    with pytest.raises(Exception):
        migrate(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "a" in tables and "b" not in tables
    assert [r[0] for r in conn.execute("SELECT name FROM schema_migrations")] == ["0001_ok.sql"]
