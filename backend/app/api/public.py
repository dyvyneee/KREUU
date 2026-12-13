"""Public website forms and the team's sign-up dashboard API.

Public (kreuu.org forms)            POST /api/v1/waitlist | /api/v1/partners | /api/v1/feedback | /api/v1/setups
Team only (header X-Admin-Token)    GET  /api/v1/admin/stats
                                    GET  /api/v1/admin/signups?kind=waitlist|partner|feedback|setup|account
                                    GET  /api/v1/admin/signups.csv?kind=...

Errors always look like {"error": "Human-readable message"}, which the website shows as-is.
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.database import get_db
from app.services import signups as svc

router = APIRouter(prefix="/api/v1", tags=["Website sign-ups"])


def get_settings() -> Settings:
    return Settings()


_limiter: svc.RateLimiter | None = None


def limiter(settings: Settings) -> svc.RateLimiter:
    global _limiter
    if _limiter is None or _limiter.limit != settings.PUBLIC_FORM_RATE_LIMIT:
        _limiter = svc.RateLimiter(settings.PUBLIC_FORM_RATE_LIMIT)
    return _limiter


def err(message: str, status: int = 422) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


async def _submit(kind: str, request: Request, background: BackgroundTasks, db: AsyncSession,
                  settings: Settings):
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0]
    if not limiter(settings).allow(ip.strip()):
        return err("Too many submissions. Please wait a minute and try again.", 429)
    data = await _body(request)
    if _clean_honeypot(data):
        return JSONResponse({"ok": True}, status_code=201)  # bots fill hidden fields: pretend it worked
    try:
        cleaned = svc.clean_submission(kind, data)
    except svc.FormError as e:
        return err(str(e))
    row, created = await svc.save(db, kind, cleaned)
    public = svc.to_public(row)
    if created:
        background.add_task(svc.notify, settings, kind, public)
    return public


def _clean_honeypot(data: dict) -> bool:
    return bool(str(data.get("website") or data.get("company_url") or "").strip())


@router.post("/waitlist", status_code=201)
async def waitlist(request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                   settings: Settings = Depends(get_settings)):
    out = await _submit("waitlist", request, background, db, settings)
    return out if isinstance(out, JSONResponse) else {"ok": True}


@router.post("/partners", status_code=201)
async def partners(request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                   settings: Settings = Depends(get_settings)):
    out = await _submit("partner", request, background, db, settings)
    return out if isinstance(out, JSONResponse) else {"ok": True}


@router.post("/feedback", status_code=201)
async def feedback(request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                   settings: Settings = Depends(get_settings)):
    out = await _submit("feedback", request, background, db, settings)
    return out if isinstance(out, JSONResponse) else {"ok": True}


@router.post("/setups", status_code=201)
async def setups(request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                 settings: Settings = Depends(get_settings)):
    """The website's 'Get started' flow: saves the group's choices and returns install links."""
    out = await _submit("setup", request, background, db, settings)
    if isinstance(out, JSONResponse):
        return out
    links = svc.install_links(settings, out["id"])
    app = out["data"].get("app", "discord")
    link = links.get(f"{app}_url", "")
    return {"setup_id": out["id"], "code": out["id"][:12], "link": link, **links}


# ------------------------------------------------------------------ team dashboard
def require_admin(request: Request, settings: Settings = Depends(get_settings)) -> None:
    if not settings.ADMIN_TOKEN:
        raise HTTPException(503, "The sign-up dashboard is switched off. Set ADMIN_TOKEN on the server to turn it on.")
    given = request.headers.get("x-admin-token", "")
    if not hmac.compare_digest(given.encode(), settings.ADMIN_TOKEN.encode()):
        raise HTTPException(401, "Wrong admin token.")


@router.get("/admin/stats", dependencies=[Depends(require_admin)])
async def admin_stats(db: AsyncSession = Depends(get_db)):
    return await svc.stats(db)


async def _rows(db: AsyncSession, kind: str | None, limit: int) -> list[dict]:
    if kind == "account":
        return [svc.user_public(u) for u in await svc.list_users(db, limit)]
    if kind and kind not in svc.SIGNUP_KINDS:
        return []
    return [svc.to_public(r) for r in await svc.list_signups(db, kind, limit)]


@router.get("/admin/signups", dependencies=[Depends(require_admin)])
async def admin_signups(kind: str | None = None, limit: int = 500, db: AsyncSession = Depends(get_db)):
    return {"items": await _rows(db, kind, limit)}


@router.get("/admin/signups.csv", dependencies=[Depends(require_admin)])
async def admin_signups_csv(kind: str | None = None, db: AsyncSession = Depends(get_db)):
    rows = await _rows(db, kind, 5000)
    name = f"kreuu-{kind or 'signups'}.csv"
    return Response(svc.to_csv(rows), media_type="text/csv",
                    headers={"content-disposition": f'attachment; filename="{name}"'})
