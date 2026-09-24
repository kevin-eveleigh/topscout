"""Sign-in (T7, D15): magic links, sessions, invites and import tokens.

- **Magic links** are single use and expire after `login_link_ttl_s`; only a SHA-256
  of the token is stored. The link opens a page that *posts* the token, so a mail
  scanner that prefetches links can't burn it.
- A link for an unknown address is only made with a valid **invite code** (a `join`
  link); using it creates the user, their league membership and their team. Everyone
  else is told the same thing whether or not the address is known.
- **Sessions** live in a cookie holding a random token (hashed here), for
  `session_days`, refreshed as they are used.
- **Import tokens** are import-only, one active per user, for the direct-POST
  bookmarklet (D7).

Tokens carry 256 random bits, so a fast hash is enough and lookups by hash are exact.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.core.tokens import digest
from topscout.settings import settings

LOGIN_PREFIX = "tsl_"
SESSION_PREFIX = "tss_"
IMPORT_PREFIX = "tsu_"
# At most this many links per address per hour (a guard against mail bombing).
LINKS_PER_HOUR = 5
SESSION_TOUCH = timedelta(hours=1)


def _now() -> datetime:
    return datetime.now(UTC)


def normalize_email(email: str) -> str | None:
    value = (email or "").strip().lower()
    if len(value) > 254 or value.count("@") != 1:
        return None
    local, domain = value.split("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        return None
    if any(c.isspace() for c in value):
        return None
    return value


def _new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def _valid_shape(token: str | None, prefix: str) -> bool:
    return bool(token) and token.startswith(prefix) and len(token) <= 128


# --- invites -------------------------------------------------------------------------------


def invite_code() -> str:
    """Ten characters from an alphabet without look-alikes (about 50 bits)."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


def open_league(session: Session, code: str | None) -> m.League | None:
    """The league an invite code joins, or None when the code is unknown, closed or full."""
    if not code or len(code) > 32:
        return None
    league = session.scalar(select(m.League).where(m.League.invite_code == code.strip().lower()))
    if league is None or league.invites_closed_at is not None:
        return None
    members = session.scalar(
        select(func.count())
        .select_from(m.LeagueMember)
        .where(m.LeagueMember.league_id == league.id)
    )
    return league if members < league.max_members else None


# --- magic links ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    token: str
    purpose: str
    email: str


class LinkRefused(Exception):
    """Why no link was made, in words the requester may see."""


def request_link(
    session: Session,
    email: str,
    *,
    invite: str | None = None,
    requested_from: str | None = None,
    now: datetime | None = None,
) -> Link | None:
    """A magic link for this address, or None when there is none to give (unknown
    address and no invite). Raises `LinkRefused` for an address or invite that is
    plainly wrong, and when the address asked too often."""
    now = now or _now()
    address = normalize_email(email)
    if address is None:
        raise LinkRefused("Dat is geen geldig e-mailadres.")
    recent = session.scalar(
        select(func.count())
        .select_from(m.LoginToken)
        .where(m.LoginToken.email == address, m.LoginToken.created_at > now - timedelta(hours=1))
    )
    if recent >= LINKS_PER_HOUR:
        raise LinkRefused("Te veel aanvragen voor dit adres. Probeer het over een uur opnieuw.")
    user = session.scalar(select(m.AppUser).where(m.AppUser.email == address))
    league = None
    if user is not None:
        if user.disabled_at is not None:
            return None
        purpose = "login"
    else:
        if invite is None:
            return None
        league = open_league(session, invite)
        if league is None:
            raise LinkRefused("Deze uitnodiging is niet (meer) geldig.")
        purpose = "join"
    token = _new_token(LOGIN_PREFIX)
    session.add(
        m.LoginToken(
            token_hash=digest(token),
            purpose=purpose,
            email=address,
            user_id=user.id if user else None,
            league_id=league.id if league else None,
            created_at=now,
            expires_at=now + timedelta(seconds=settings().login_link_ttl_s),
            requested_from=(requested_from or "")[:64] or None,
        )
    )
    session.flush()
    return Link(token, purpose, address)


class LinkError(Exception):
    """A magic link that can't be used: `code` is invalid, used or expired."""

    MESSAGES = {  # noqa: RUF012
        "invalid": "Deze inloglink klopt niet. Vraag een nieuwe aan.",
        "used": "Deze inloglink is al gebruikt. Vraag een nieuwe aan.",
        "expired": "Deze inloglink is verlopen. Vraag een nieuwe aan.",
        "closed": "Deze uitnodiging is niet meer geldig.",
    }

    def __init__(self, code: str):
        super().__init__(self.MESSAGES[code])
        self.code = code


def use_link(
    session: Session, token: str | None, *, now: datetime | None = None
) -> tuple[m.AppUser, bool]:
    """Consume a magic link: its user, and whether the link created it (`join`)."""
    now = now or _now()
    if not _valid_shape(token, LOGIN_PREFIX):
        raise LinkError("invalid")
    row = session.scalar(
        select(m.LoginToken).where(m.LoginToken.token_hash == digest(token)).with_for_update()
    )
    if row is None:
        raise LinkError("invalid")
    if row.used_at is not None:
        raise LinkError("used")
    if row.expires_at <= now:
        raise LinkError("expired")
    row.used_at = now
    user = session.scalar(select(m.AppUser).where(m.AppUser.email == row.email))
    created = user is None
    if user is None:
        if row.purpose != "join" or row.league_id is None:
            raise LinkError("invalid")
        league = session.get(m.League, row.league_id)
        if league is None or open_league(session, league.invite_code) is None:
            raise LinkError("closed")
        user = create_user(session, row.email)
        session.add(m.LeagueMember(league_id=league.id, user_id=user.id))
    elif user.disabled_at is not None:
        raise LinkError("invalid")
    user.last_login_at = now
    session.flush()
    return user, created


def create_user(
    session: Session, email: str, *, owner: bool = False, name: str | None = None
) -> m.AppUser:
    address = normalize_email(email)
    if address is None:
        raise ValueError(f"not an email address: {email!r}")
    user = m.AppUser(email=address, is_owner=owner, display_name=name)
    session.add(user)
    session.flush()
    session.add(m.NotificationPref(user_id=user.id))
    session.flush()
    return user


# --- sessions ------------------------------------------------------------------------------


def start_session(
    session: Session, user: m.AppUser, *, user_agent: str | None = None, now: datetime | None = None
) -> str:
    now = now or _now()
    token = _new_token(SESSION_PREFIX)
    session.add(
        m.UserSession(
            user_id=user.id,
            token_hash=digest(token),
            created_at=now,
            expires_at=now + timedelta(days=settings().session_days),
            last_seen_at=now,
            user_agent=(user_agent or "")[:256] or None,
        )
    )
    session.flush()
    return token


def session_user(
    session: Session, token: str | None, *, now: datetime | None = None
) -> m.AppUser | None:
    """The signed-in user for a session cookie, sliding its expiry as it is used."""
    now = now or _now()
    if not _valid_shape(token, SESSION_PREFIX):
        return None
    row = session.scalar(
        select(m.UserSession).where(
            m.UserSession.token_hash == digest(token),
            m.UserSession.revoked_at.is_(None),
            m.UserSession.expires_at > now,
        )
    )
    if row is None:
        return None
    user = session.get(m.AppUser, row.user_id)
    if user is None or user.disabled_at is not None:
        return None
    if now - row.last_seen_at >= SESSION_TOUCH:
        row.last_seen_at = now
        row.expires_at = now + timedelta(days=settings().session_days)
    return user


def end_session(session: Session, token: str | None, *, now: datetime | None = None) -> None:
    if _valid_shape(token, SESSION_PREFIX):
        session.execute(
            update(m.UserSession)
            .where(m.UserSession.token_hash == digest(token), m.UserSession.revoked_at.is_(None))
            .values(revoked_at=now or _now())
        )


# --- import tokens -------------------------------------------------------------------------


def rotate_import_token(session: Session, user: m.AppUser, *, now: datetime | None = None) -> str:
    """A new import token for this user; any earlier one stops working. Shown once."""
    now = now or _now()
    revoke_import_tokens(session, user, now=now)
    token = _new_token(IMPORT_PREFIX)
    session.add(m.ImportToken(user_id=user.id, token_hash=digest(token), created_at=now))
    session.flush()
    return token


def revoke_import_tokens(session: Session, user: m.AppUser, *, now: datetime | None = None) -> int:
    return session.execute(
        update(m.ImportToken)
        .where(m.ImportToken.user_id == user.id, m.ImportToken.revoked_at.is_(None))
        .values(revoked_at=now or _now())
    ).rowcount


def import_user(
    session: Session, token: str | None, *, now: datetime | None = None
) -> m.AppUser | None:
    if not _valid_shape(token, IMPORT_PREFIX):
        return None
    row = session.scalar(
        select(m.ImportToken).where(
            m.ImportToken.token_hash == digest(token), m.ImportToken.revoked_at.is_(None)
        )
    )
    if row is None:
        return None
    user = session.get(m.AppUser, row.user_id)
    if user is None or user.disabled_at is not None:
        return None
    row.last_used_at = now or _now()
    return user


def has_import_token(session: Session, user: m.AppUser) -> bool:
    return bool(
        session.scalar(
            select(func.count())
            .select_from(m.ImportToken)
            .where(m.ImportToken.user_id == user.id, m.ImportToken.revoked_at.is_(None))
        )
    )
