"""Website sign-ups (waitlist, partners, suggestions, setups) and the team dashboard API."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest.importorskip("aiosqlite")

from app.api import public  # noqa: E402
from app.db.database import Base, get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.signup import Signup  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import signups as svc  # noqa: E402

TOKEN = "t" * 40


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("KREUU_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("KREUU_CHECKPOINTER", "memory")
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("DISCORD_APPLICATION_ID", "1579646513347436596")
    monkeypatch.setenv("PUBLIC_FORM_RATE_LIMIT", "100")
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    public._limiter = None
    sent = []
    monkeypatch.setattr(svc, "send_email", lambda settings, subject, body, reply_to=None: sent.append(subject) or True)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    session = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=[Signup.__table__, User.__table__])
    asyncio.run(setup())

    async def override_db():
        async with session() as s:
            yield s

    app = create_app()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as c:
        c.sent = sent
        c.session = session
        yield c


ADMIN = {"x-admin-token": TOKEN}


def test_waitlist_saves_dedupes_and_alerts_once(client):
    assert client.post("/api/v1/waitlist", json={"email": "Ada@Example.com", "name": "Ada", "consent": True}).status_code == 201
    assert client.post("/api/v1/waitlist", json={"email": "ada@example.com"}).status_code == 201
    items = client.get("/api/v1/admin/signups?kind=waitlist", headers=ADMIN).json()["items"]
    assert [i["email"] for i in items] == ["ada@example.com"]
    assert client.sent == ["KREUU: Ada joined the waitlist"]


def test_validation_messages_match_the_website(client):
    r = client.post("/api/v1/waitlist", json={"email": "nope"})
    assert r.status_code == 422 and r.json() == {"error": "Enter a valid email address."}
    r = client.post("/api/v1/partners", json={"name": "T", "email": "t@x.co", "message": "hi"})
    assert r.json()["error"].startswith("Tell us a little")
    assert client.post("/api/v1/feedback", json={"message": "Add WhatsApp please"}).status_code == 201


def test_setups_are_saved_with_real_install_link(client):
    r = client.post("/api/v1/setups", json={"name": "Dyvyne", "email": "d@x.co", "app": "discord",
                                            "group_name": "Final year crew", "persona": "padi"})
    assert r.status_code == 201
    body = r.json()
    assert body["link"].startswith("https://discord.com/oauth2/authorize?client_id=1579646513347436596")
    assert f"state={body['setup_id']}" in body["link"]
    saved = client.get("/api/v1/admin/signups?kind=setup", headers=ADMIN).json()["items"][0]
    assert saved["data"]["group_name"] == "Final year crew" and saved["data"]["persona"] == "padi"
    assert client.post("/api/v1/setups", json={"email": "d@x.co", "app": "whatsapp", "group_name": "x"}).status_code == 422


def test_admin_needs_the_token(client):
    assert client.get("/api/v1/admin/stats").status_code == 401
    assert client.get("/api/v1/admin/stats", headers={"x-admin-token": "wrong"}).status_code == 401


def test_stats_accounts_and_csv(client):
    client.post("/api/v1/waitlist", json={"email": "a@x.co"})
    client.post("/api/v1/partners", json={"name": "=HYPERLINK(1)", "email": "p@x.co", "message": "Let's pilot it together"})

    async def add_user():
        async with client.session() as s:
            s.add(User(id=uuid.uuid4(), email="u@x.co", display_name="Uche", hashed_password="x"))
            await s.commit()
    asyncio.run(add_user())

    stats = client.get("/api/v1/admin/stats", headers=ADMIN).json()
    assert stats["waitlist"]["total"] == 1 and stats["partner"]["total"] == 1 and stats["accounts"]["total"] == 1
    accounts = client.get("/api/v1/admin/signups?kind=account", headers=ADMIN).json()["items"]
    assert accounts[0]["email"] == "u@x.co" and accounts[0]["name"] == "Uche"
    csv_text = client.get("/api/v1/admin/signups.csv", headers=ADMIN).text
    assert csv_text.startswith("created_at,kind,email,name,source") and "'=HYPERLINK(1)" in csv_text


def test_rate_limit_and_honeypot(client, monkeypatch):
    public._limiter = svc.RateLimiter(2)
    monkeypatch.setenv("PUBLIC_FORM_RATE_LIMIT", "2")
    assert client.post("/api/v1/waitlist", json={"email": "b1@x.co"}).status_code == 201
    assert client.post("/api/v1/waitlist", json={"email": "b2@x.co", "website": "spam.biz"}).status_code == 201
    assert client.post("/api/v1/waitlist", json={"email": "b3@x.co"}).status_code == 429
    emails = [i["email"] for i in client.get("/api/v1/admin/signups?kind=waitlist", headers=ADMIN).json()["items"]]
    assert emails == ["b1@x.co"]                       # the bot's submission was not saved


def test_dashboard_off_without_token(client, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN")
    assert client.get("/api/v1/admin/stats", headers=ADMIN).status_code == 503


def test_notification_text():
    subject, body = svc.notification("setup", {"name": "Dyvyne", "email": "d@x.co",
                                               "data": {"group_name": "Crew", "helps": ["summarise", "decisions"]}})
    assert subject == "KREUU: Dyvyne set KREUU up for a group"
    assert "Group name: Crew" in body and "Helps: summarise, decisions" in body and "admin.html" in body
