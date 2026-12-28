"""Requires TEST_DATABASE_URL pointing to a disposable PostgreSQL database."""

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.db import Base
from app.models import Attempt, Draft
from app.provider import MockProvider
from test_workflow import connect, create, login, submit


@pytest.fixture
def postgres_app(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL não configurada; concorrência PostgreSQL não validada")
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if not url.startswith("postgresql+psycopg://"):
        pytest.fail("TEST_DATABASE_URL deve apontar para PostgreSQL")
    schema = "test_" + uuid.uuid4().hex
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("OWNER_USERNAME", "owner")
    monkeypatch.setenv("OWNER_PASSWORD", "owner-password")
    monkeypatch.setenv("OPERATOR_USERNAME", "operator")
    monkeypatch.setenv("OPERATOR_PASSWORD", "operator-password")
    monkeypatch.setenv("DATABASE_URL", url)
    Base.metadata.create_all(engine)
    from app.main import create_app

    app = create_app(engine=engine, provider=MockProvider())
    try:
        with TestClient(app) as client:
            yield app, client, engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_concurrent_requests_send_once_and_survive_app_restart(postgres_app):
    app, client, engine = postgres_app
    assert login(client, "operator").status_code == 303
    draft_id = create(client)
    assert login(client, "owner").status_code == 303
    connect(client)
    assert submit(client, f"/drafts/{draft_id}/approve").status_code == 303
    assert login(client, "operator").status_code == 303

    started = threading.Event()
    release = threading.Event()
    calls = []

    async def publish(*args):
        import asyncio

        calls.append(args)
        started.set()
        await asyncio.to_thread(release.wait, 10)
        return "remote-post"

    app.state.provider.publish = publish
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(submit, client, f"/drafts/{draft_id}/publish", idempotency_key="concurrent")
        try:
            assert started.wait(10)
            duplicate = submit(client, f"/drafts/{draft_id}/publish", idempotency_key="concurrent")
            competing = submit(client, f"/drafts/{draft_id}/publish", idempotency_key="another")
            assert duplicate.status_code == 303
            assert competing.status_code == 409
            with TestClient(app) as owner:
                assert login(owner, "owner").status_code == 303
                assert submit(owner, f"/drafts/{draft_id}/resolve", resolution="not_published").status_code == 409
        finally:
            release.set()
        assert first.result(timeout=10).status_code == 303
    assert len(calls) == 1
    from app.main import create_app

    restarted = create_app(engine=engine, provider=MockProvider())
    with restarted.state.session_factory() as db:
        assert db.get(Draft, draft_id).status == "PUBLISHED"
        assert db.get(Attempt, "concurrent").status == "PUBLISHED"
