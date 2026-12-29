import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.db import Base, make_engine
from app.models import Attempt, Connection, Draft, Event
from app.provider import MockProvider, ProviderExpired, ProviderRejected, ProviderUnknown


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("OWNER_USERNAME", "owner")
    monkeypatch.setenv("OWNER_PASSWORD", "owner-password")
    monkeypatch.setenv("OPERATOR_USERNAME", "operator")
    monkeypatch.setenv("OPERATOR_PASSWORD", "operator-password")
    engine = make_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(engine)
    from app.main import create_app

    app = create_app(engine=engine, provider=MockProvider())
    with TestClient(app) as client:
        yield app, client
    engine.dispose()


def csrf(client, path="/login"):
    response = client.get(path)
    assert response.status_code == 200
    match = re.search(r'name=["\']csrf_token["\'][^>]*value=["\']([^"\']+)', response.text)
    assert match, response.text
    return match.group(1)


def login(client, username):
    token = csrf(client)
    return client.post("/login", data={"username": username, "password": f"{username}-password", "csrf_token": token}, follow_redirects=False)


def submit(client, path, **fields):
    return client.post(path, data={"csrf_token": csrf(client, "/"), **fields}, follow_redirects=False)


def create(client, text="Texto de teste"):
    response = submit(client, "/drafts", text=text)
    assert response.status_code == 303
    return int(response.headers["location"].rsplit("/", 1)[1])


def connect(client):
    response = client.get("/auth/linkedin", follow_redirects=False)
    assert response.status_code == 303
    callback = client.get(response.headers["location"], follow_redirects=False)
    assert callback.status_code == 303


def prepare(app_client):
    app, client = app_client
    assert login(client, "operator").status_code == 303
    draft_id = create(client)
    assert login(client, "owner").status_code == 303
    connect(client)
    assert submit(client, f"/drafts/{draft_id}/approve").status_code == 303
    assert login(client, "operator").status_code == 303
    return app, client, draft_id


def test_private_auth_roles_and_csrf(app_client):
    _, client = app_client
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/").status_code == 403
    assert client.post("/login", data={"username": "owner", "password": "owner-password"}).status_code == 403
    token = csrf(client)
    client.post("/login", data={"username": "owner", "password": "wrong", "csrf_token": token})
    assert client.get("/").status_code == 403
    assert login(client, "operator").status_code == 303
    assert client.get("/auth/linkedin").status_code == 403
    draft_id = create(client)
    assert "Registrar aprovação externa" not in client.get(f"/drafts/{draft_id}").text
    assert submit(client, f"/drafts/{draft_id}/approve").status_code == 403
    assert login(client, "owner").status_code == 303
    assert submit(client, "/drafts", text="sem autorização").status_code == 403
    assert client.get("/auth/linkedin/callback?code=mock&state=invalid").status_code == 400
    assert client.get("/openapi.json").status_code == 404


def test_approval_invalidated_by_edit(app_client):
    app, client, draft_id = prepare(app_client)
    assert submit(client, f"/drafts/{draft_id}/edit", text="Texto alterado").status_code == 303
    assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="edit-key").status_code == 409
    with app.state.session_factory() as db:
        draft = db.get(Draft, draft_id)
        assert draft.status == "DRAFT"
        assert draft.approved_text is None
        assert draft.version == 2


def test_success_and_duplicate_are_persisted(app_client):
    app, client, draft_id = prepare(app_client)
    for _ in range(2):
        assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="same-key").status_code == 303
    with app.state.session_factory() as db:
        assert db.get(Draft, draft_id).status == "PUBLISHED"
        assert db.get(Attempt, "same-key").status == "PUBLISHED"
        assert db.query(Attempt).count() == 1
        assert db.query(Event).filter(Event.draft_id == draft_id).count() >= 3
        connection = db.get(Connection, 1)
        assert "mock-access-token" not in connection.encrypted_token
    another = create(client)
    assert submit(client, f"/drafts/{another}/publish", idempotency_key="same-key").status_code == 409


@pytest.mark.parametrize(("error", "expected"), [(ProviderExpired, "FAILED"), (ProviderRejected, "FAILED"), (ProviderUnknown, "UNKNOWN")])
def test_provider_failure_does_not_retry_automatically(app_client, error, expected):
    app, client, draft_id = prepare(app_client)
    calls = []

    async def fail(*args):
        calls.append(args)
        raise error("simulated")

    app.state.provider.publish = fail
    assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="failure").status_code == 303
    assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="new-key").status_code == 409
    assert len(calls) == 1
    with app.state.session_factory() as db:
        assert db.get(Draft, draft_id).status == expected
    if expected == "UNKNOWN":
        assert submit(client, f"/drafts/{draft_id}/resolve", resolution="not_published").status_code == 403
        assert login(client, "owner").status_code == 303
        assert submit(client, f"/drafts/{draft_id}/resolve", resolution="not_published").status_code == 303
        with app.state.session_factory() as db:
            assert db.get(Draft, draft_id).status == "APPROVED"


def test_expired_token_cannot_publish(app_client):
    app, client, draft_id = prepare(app_client)
    with app.state.session_factory.begin() as db:
        db.get(Connection, 1).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="expired").status_code == 409
    with app.state.session_factory() as db:
        assert db.get(Draft, draft_id).status == "APPROVED"
        assert db.get(Attempt, "expired") is None


def test_operator_external_approval(app_client, monkeypatch):
    original, _ = app_client
    monkeypatch.setenv("OPERATOR_CAN_APPROVE", "true")
    from app.main import create_app

    app = create_app(engine=original.state.session_factory.kw["bind"], provider=MockProvider())
    with TestClient(app) as client:
        assert login(client, "operator").status_code == 303
        draft_id = create(client)
        assert client.get("/auth/linkedin").status_code == 403
        assert submit(client, f"/drafts/{draft_id}/approve", version="1", external_confirmation="yes").status_code == 409
        assert login(client, "owner").status_code == 303
        connect(client)
        assert login(client, "operator").status_code == 303
        assert "Registrar aprovação externa" in client.get(f"/drafts/{draft_id}").text
        assert client.post(f"/drafts/{draft_id}/approve", data={"version": "1", "external_confirmation": "yes"}).status_code == 403
        assert submit(client, f"/drafts/{draft_id}/approve", version="1").status_code == 400
        assert submit(client, f"/drafts/{draft_id}/edit", text="Versão atual").status_code == 303
        assert submit(client, f"/drafts/{draft_id}/approve", version="1", external_confirmation="yes").status_code == 409
        assert submit(client, f"/drafts/{draft_id}/approve", version="2", external_confirmation="yes").status_code == 303
        with app.state.session_factory() as db:
            draft = db.get(Draft, draft_id)
            assert (draft.approved_version, draft.approved_text, draft.approved_subject) == (2, "Versão atual", db.get(Connection, 1).subject)
            assert "não verificada pela API" in db.query(Event).filter(Event.draft_id == draft_id).order_by(Event.id.desc()).first().action
        assert submit(client, f"/drafts/{draft_id}/approve", version="2", external_confirmation="yes").status_code == 409
        with app.state.session_factory.begin() as db:
            db.get(Connection, 1).subject = "outro-perfil"
        assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="wrong-profile").status_code == 409
        with app.state.session_factory.begin() as db:
            db.get(Connection, 1).subject = db.get(Draft, draft_id).approved_subject
        assert submit(client, f"/drafts/{draft_id}/edit", text="Nova versão").status_code == 303
        assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="edited").status_code == 409
        assert submit(client, f"/drafts/{draft_id}/approve", version="3", external_confirmation="yes").status_code == 303
        assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="external").status_code == 303
        assert submit(client, f"/drafts/{draft_id}/publish", idempotency_key="external").status_code == 303
        with app.state.session_factory() as db:
            assert db.get(Draft, draft_id).status == "PUBLISHED"
            assert db.query(Attempt).count() == 1
