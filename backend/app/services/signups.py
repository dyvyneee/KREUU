"""Website sign-ups: waitlist, partner requests, suggestions and group setups.

Everything a visitor submits on kreuu.org is cleaned, saved to the `signups` table and,
if SMTP is configured, announced by email to NOTIFY_EMAIL (e.g. hello@kreuu.org) so the
team sees new sign-ups straight away. The team reviews them on /app/admin.html.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
import smtplib
import ssl
import time
import urllib.parse
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.signup import SIGNUP_KINDS, Signup
from app.models.user import User

log = logging.getLogger("kreuu.signups")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
APPS = ("discord", "telegram")
PERSONAS = ("guide", "challenger", "hype", "warm", "researcher", "scribe", "coach", "padi")


class FormError(ValueError):
    """A visitor-facing validation message."""


def _clean(value, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _email(data: dict, required: bool = True) -> str:
    email = _clean(data.get("email"), 320).lower()
    if (required or email) and not EMAIL_RE.match(email):
        raise FormError("Enter a valid email address.")
    return email


# --------------------------------------------------------------------- validation
def clean_submission(kind: str, data: dict) -> dict:
    """Return {email, name, source, data} ready to save, or raise FormError."""
    if kind not in SIGNUP_KINDS:
        raise FormError("Unknown form.")
    name = _clean(data.get("name"), 100)
    source = _clean(data.get("source"), 60)
    if kind == "waitlist":
        if data.get("consent") is False:
            raise FormError("Please agree to the privacy policy to join.")
        email = _email(data)
        extra = {"role": _clean(data.get("role"), 80), "app": _clean(data.get("app"), 40)}
    elif kind == "partner":
        email = _email(data)
        if not name:
            raise FormError("Tell us your name.")
        message = _clean(data.get("message"), 2000)
        if len(message) < 10:
            raise FormError("Tell us a little about how you'd like to work with us.")
        extra = {"organisation": _clean(data.get("organisation"), 120), "message": message}
    elif kind == "feedback":
        email = _email(data, required=False)
        message = _clean(data.get("message"), 3000)
        if len(message) < 5:
            raise FormError("Write your suggestion before sending.")
        extra = {"message": message}
    else:  # setup: someone setting KREUU up for their group from the website
        email = _email(data)
        app = _clean(data.get("app"), 20).lower() or "discord"
        if app not in APPS:
            raise FormError("KREUU works on Discord and Telegram right now. More apps are coming soon.")
        group = _clean(data.get("group_name"), 100)
        if not group:
            raise FormError("Give your group a name.")
        persona = _clean(data.get("persona"), 30).lower()
        extra = {"app": app, "group_name": group, "group_type": _clean(data.get("group_type"), 40),
                 "persona": persona if persona in PERSONAS else "guide",
                 "speak": _clean(data.get("speak"), 30), "memory": data.get("memory") is not False,
                 "helps": [_clean(h, 40) for h in (data.get("helps") or []) if isinstance(h, str)][:10]}
    return {"email": email or None, "name": name or None, "source": source or None,
            "data": {k: v for k, v in extra.items() if v not in ("", None, [])}}


def install_links(settings: Settings, setup_id: str) -> dict:
    """Real 'add KREUU to your group' links, when the bots are configured."""
    links = {}
    if settings.DISCORD_APPLICATION_ID:
        links["discord_url"] = "https://discord.com/oauth2/authorize?" + urllib.parse.urlencode({
            "client_id": settings.DISCORD_APPLICATION_ID, "scope": "bot applications.commands",
            "permissions": "277562379328", "state": setup_id})
    if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_BOT_USERNAME:
        links["telegram_url"] = f"https://t.me/{settings.TELEGRAM_BOT_USERNAME.lstrip('@')}?startgroup={setup_id}"
    return links


# --------------------------------------------------------------------- storage
async def save(db: AsyncSession, kind: str, cleaned: dict) -> tuple[Signup, bool]:
    """Returns (row, created). Joining the waitlist twice doesn't make a second entry."""
    if kind == "waitlist" and cleaned["email"]:
        existing = await db.scalar(select(Signup).where(Signup.kind == "waitlist", Signup.email == cleaned["email"]))
        if existing:
            return existing, False
    row = Signup(kind=kind, **cleaned)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row, True


async def list_signups(db: AsyncSession, kind: str | None = None, limit: int = 500) -> list[Signup]:
    q = select(Signup).order_by(Signup.created_at.desc()).limit(min(max(limit, 1), 5000))
    if kind:
        q = q.where(Signup.kind == kind)
    return list((await db.scalars(q)).all())


async def list_users(db: AsyncSession, limit: int = 500) -> list[User]:
    q = select(User).order_by(User.created_at.desc()).limit(min(max(limit, 1), 5000))
    return list((await db.scalars(q)).all())


async def stats(db: AsyncSession) -> dict:
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    out: dict[str, dict] = {k: {"total": 0, "last_7_days": 0} for k in SIGNUP_KINDS}
    for kind, total in (await db.execute(select(Signup.kind, func.count()).group_by(Signup.kind))).all():
        out.setdefault(kind, {"total": 0, "last_7_days": 0})["total"] = total
    recent = select(Signup.kind, func.count()).where(Signup.created_at >= week_ago).group_by(Signup.kind)
    for kind, total in (await db.execute(recent)).all():
        out.setdefault(kind, {"total": 0, "last_7_days": 0})["last_7_days"] = total
    users_total = await db.scalar(select(func.count()).select_from(User)) or 0
    users_recent = await db.scalar(select(func.count()).select_from(User).where(User.created_at >= week_ago)) or 0
    out["accounts"] = {"total": users_total, "last_7_days": users_recent}
    return out


def to_public(row: Signup) -> dict:
    return {"id": str(row.id), "kind": row.kind, "email": row.email, "name": row.name, "source": row.source,
            "data": row.data or {}, "created_at": row.created_at.isoformat() if row.created_at else None}


def user_public(user: User) -> dict:
    return {"id": str(user.id), "kind": "account", "email": user.email, "name": user.display_name,
            "source": "register", "data": {"active": bool(user.is_active)},
            "created_at": user.created_at.isoformat() if user.created_at else None}


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    keys = sorted({k for r in rows for k in (r.get("data") or {})})
    w = csv.writer(buf)
    w.writerow(["created_at", "kind", "email", "name", "source", *keys])
    for r in rows:
        d = r.get("data") or {}
        w.writerow([_cell(r["created_at"]), _cell(r["kind"]), _cell(r["email"]), _cell(r["name"]),
                    _cell(r["source"]), *[_cell(d.get(k)) for k in keys]])
    return buf.getvalue()


def _cell(v) -> str:
    v = ", ".join(map(str, v)) if isinstance(v, list) else ("" if v is None else str(v))
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v   # stop spreadsheet formula injection


# --------------------------------------------------------------------- email alerts
LABEL = {"waitlist": "joined the waitlist", "partner": "wants to partner", "feedback": "sent a suggestion",
         "setup": "set KREUU up for a group", "account": "created an account"}


def notification(kind: str, row: dict) -> tuple[str, str]:
    who = row.get("name") or row.get("email") or "Someone"
    subject = f"KREUU: {who} {LABEL.get(kind, kind)}"
    lines = [f"{who} {LABEL.get(kind, kind)} on kreuu.org.", "",
             f"Email: {row.get('email') or '(not given)'}"]
    for k, v in (row.get("data") or {}).items():
        lines.append(f"{k.replace('_', ' ').capitalize()}: {', '.join(v) if isinstance(v, list) else v}")
    lines += ["", "See everyone who signed up: https://kreuu.org/app/admin.html"]
    return subject, "\n".join(lines)


def send_email(settings: Settings, subject: str, body: str, reply_to: str | None = None) -> bool:
    if not (settings.NOTIFY_EMAIL and settings.SMTP_USER and settings.SMTP_PASSWORD):
        return False
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, settings.SMTP_USER, settings.NOTIFY_EMAIL
    if reply_to and EMAIL_RE.match(reply_to):
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    try:
        if settings.SMTP_PORT == 465:
            with smtplib.SMTP_SSL(settings.SMTP_HOST, 465, context=ssl.create_default_context(), timeout=20) as s:
                s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                s.send_message(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                s.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError) as exc:  # never break a sign-up because email failed
        log.warning("sign-up email not sent: %s", exc)
        return False


async def notify(settings: Settings, kind: str, row: dict) -> None:
    subject, body = notification(kind, row)
    await asyncio.to_thread(send_email, settings, subject, body, row.get("email"))


# --------------------------------------------------------------------- anti-spam
class RateLimiter:
    """At most `limit` submissions per IP per minute. In memory: fine for one web process."""

    def __init__(self, limit: int = 10, window: float = 60.0):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        if len(self.hits) > 10000:
            self.hits.clear()
        return True
