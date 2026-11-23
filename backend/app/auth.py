"""Dashboard login: a 6-digit code sent to the contractor's own WhatsApp, then a session cookie.

- Codes and session tokens are stored only as HMAC-SHA256 hashes (keyed by AUTH_SECRET).
- Asking for a code never reveals whether a number is registered: unknown numbers get the same answer
  and no message.
- A code expires after LOGIN_CODE_MINUTES, burns after LOGIN_CODE_ATTEMPTS wrong guesses, and works once.
  At most LOGIN_CODES_PER_HOUR codes per number.
- Delivery: free-form text inside the contractor's 24 h window (they messaged us recently), else the
  `login_otp` AUTHENTICATION template. Local dev (ENVIRONMENT=dev, no WA_ACCESS_TOKEN): logged instead.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Cookie, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import Contractor, DashboardSession, LoginCode
from app.whatsapp import templates as tpl
from app.whatsapp.client import Messenger

log = logging.getLogger(__name__)

COOKIE = "vq_session"
CSW = timedelta(hours=23, minutes=30)  # same margin as app.conversation


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _hash(*parts: str) -> str:
    return hmac.new(settings.auth_secret.encode(), "|".join(parts).encode(), hashlib.sha256).hexdigest()


def cookie_secure() -> bool:
    if settings.cookie_secure is not None:
        return settings.cookie_secure
    return settings.public_base_url.startswith("https://")


async def request_code(db: Session, wa: Messenger, phone: str) -> None:
    """Send a login code if `phone` is a registered contractor. Raises AuthError(429) when rate limited."""
    c = db.scalar(select(Contractor).where(Contractor.wa_phone == phone))
    if c is None:
        log.info("login code asked for an unregistered number")
        return
    now = _now()
    recent = db.scalar(select(func.count()).select_from(LoginCode)
                       .where(LoginCode.phone == phone, LoginCode.created_at > now - timedelta(hours=1)))
    if recent >= settings.login_codes_per_hour:
        raise AuthError(429, "Too many codes. Try again in an hour.")
    code = f"{secrets.randbelow(10**6):06d}"
    # Older unused codes stop working: only the newest message is the right one
    for old in db.scalars(select(LoginCode).where(LoginCode.phone == phone, LoginCode.used_at.is_(None))):
        old.used_at = now
    db.add(LoginCode(phone=phone, code_hash=_hash(phone, code),
                     expires_at=now + timedelta(minutes=settings.login_code_minutes)))
    db.commit()
    if not settings.wa_access_token and settings.environment == "dev":
        # Local development without WhatsApp: the code goes to the server log instead
        log.warning("DEV login code for %s: %s (no WA_ACCESS_TOKEN set, nothing sent)", phone, code)
        return
    if c.last_inbound_at and now - _aware(c.last_inbound_at) < CSW:
        await wa.send_text(phone, f"🔐 Dashboard login code: *{code}*\n"
                                  f"{settings.login_code_minutes} minute mein expire hoga. Yeh code kisi ko mat bataiye.")
    else:
        await wa.send_template(phone, tpl.LOGIN_OTP, settings.wa_template_lang, tpl.login_otp_components(code))


def verify_code(db: Session, phone: str, code: str) -> str:
    """Check the newest live code for `phone`; on success create a session and return its raw token."""
    now = _now()
    row = db.scalar(select(LoginCode).where(LoginCode.phone == phone, LoginCode.used_at.is_(None))
                    .order_by(LoginCode.id.desc()).limit(1))
    if row is None or _aware(row.expires_at) < now or row.attempts >= settings.login_code_attempts:
        raise AuthError(400, "Code expired. Ask for a new one.")
    if not hmac.compare_digest(row.code_hash, _hash(phone, code.strip())):
        row.attempts += 1
        db.commit()
        raise AuthError(400, "Wrong code.")
    c = db.scalar(select(Contractor).where(Contractor.wa_phone == phone))
    if c is None:  # deleted between request and verify
        raise AuthError(400, "Code expired. Ask for a new one.")
    row.used_at = now
    token = secrets.token_urlsafe(32)
    db.add(DashboardSession(token_hash=_hash("session", token), contractor_id=c.id,
                            expires_at=now + timedelta(days=settings.session_days)))
    db.execute(delete(DashboardSession).where(DashboardSession.expires_at < now))  # housekeeping
    db.commit()
    return token


def logout(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(DashboardSession).where(DashboardSession.token_hash == _hash("session", token)))
        db.commit()


def contractor_for(db: Session, token: str | None) -> Contractor | None:
    if not token:
        return None
    s = db.scalar(select(DashboardSession).where(DashboardSession.token_hash == _hash("session", token)))
    if s is None or _aware(s.expires_at) < _now():
        return None
    return db.get(Contractor, s.contractor_id)


def current_contractor_id(vq_session: str | None = Cookie(default=None)) -> int:
    """FastAPI dependency: the logged-in contractor's id, else 401."""
    with SessionLocal() as db:
        c = contractor_for(db, vq_session)
        if c is None:
            raise HTTPException(401, "not logged in")
        return c.id
