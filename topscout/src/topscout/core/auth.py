"""Sign-in (T7, D15): magic links, sessions, invites and import tokens.

- **Magic links** are single use and expire after `login_link_ttl_s`; only a SHA-256
  of the token is stored. The link opens a page that *posts* the token, so a mail
  scanner that prefetches links can't burn it.
- A link for an unknown address is only made with a valid **invite code** (a `join`
  link); using it creates the user, their league membership and their team. Everyone
  else is told the same thing whether or not the address is known.
- An unknown address without an invite becomes an **access request**: the owner is mailed
  once and invites or dismisses it on the admin page.
- **Sessions** live in a cookie holding a random token (hashed here), for
  `session_days`, refreshed as they are used.
- **Import tokens** are import-only, one active per user, for the direct-POST
  bookmarklet (D7).
- The owner **manages users and leagues** from the admin page: personal invites (a `join`
  link that lasts `invite_link_ttl_s`), disable, enable and delete; leagues and who is in
  them.

Tokens carry 256 random bits, so a fast hash is enough and lookups by hash are exact.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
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
# Access requests come from a public form, so both the table and the owner's mail are
# bounded (Resend's daily quota is shared with the sign-in links).
MAX_ACCESS_REQUESTS = 200
ACCESS_MAILS_PER_DAY = 10
KEEP_ACCESS_REQUESTS = timedelta(days=30)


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


# --- access requests -----------------------------------------------------------------------


def note_access_request(session: Session, email: str, *, now: datetime | None = None) -> str | None:
    """Remember an address `request_link` had no link for. Returns the address when the
    owner should be mailed: its first attempt, at most `ACCESS_MAILS_PER_DAY` a day.

    Not noted: an address with an account (a disabled one) or with an open invite."""
    now = now or _now()
    address = normalize_email(email)
    if address is None:
        return None
    if session.scalar(select(m.AppUser.id).where(m.AppUser.email == address)) is not None:
        return None
    if any(t.email == address for t in open_invites(session, now=now)):
        return None
    R = m.AccessRequest
    again = session.execute(
        update(R)
        .where(R.email == address)
        .values(attempts=R.attempts + 1, last_requested_at=now)
        .execution_options(synchronize_session=False)
    )
    if again.rowcount:
        return None
    if session.scalar(select(func.count()).select_from(R)) >= MAX_ACCESS_REQUESTS:
        return None
    mailed = session.scalar(
        select(func.count()).select_from(R).where(R.notified_at > now - timedelta(days=1))
    )
    notify = mailed < ACCESS_MAILS_PER_DAY
    new = session.scalar(
        insert(R)
        .values(
            email=address,
            first_requested_at=now,
            last_requested_at=now,
            notified_at=now if notify else None,
        )
        .on_conflict_do_nothing(index_elements=[R.email])  # the same address, twice at once
        .returning(R.id)
    )
    return address if notify and new is not None else None


def access_requests(session: Session) -> list[m.AccessRequest]:
    """The requests waiting for the owner, latest attempt first."""
    R = m.AccessRequest
    return list(
        session.scalars(
            select(R).where(R.dismissed_at.is_(None)).order_by(R.last_requested_at.desc(), R.id)
        )
    )


def dismiss_access_request(
    session: Session, request_id: int, *, now: datetime | None = None
) -> str | None:
    """Off the list, and a new attempt doesn't bring it back or mail again while the row
    is kept. Returns the address, or None when the request is gone."""
    row = session.get(m.AccessRequest, request_id)
    if row is None or row.dismissed_at is not None:
        return None
    row.dismissed_at = now or _now()
    session.flush()
    return row.email


def _settle_access_request(session: Session, address: str) -> None:
    session.execute(delete(m.AccessRequest).where(m.AccessRequest.email == address))


def forget_access_requests(session: Session, now: datetime) -> int:
    """Deletes requests, dismissed ones too, 30 days after their last attempt."""
    return session.execute(
        delete(m.AccessRequest).where(
            m.AccessRequest.last_requested_at < now - KEEP_ACCESS_REQUESTS
        )
    ).rowcount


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
    _settle_access_request(session, address)
    session.flush()
    return user


# --- the owner's user and league management (the admin page) -------------------------------

ADMIN_INVITE = "admin"  # `requested_from` of a personal invite made on the admin page


class Refused(Exception):
    """Why the owner can't do this to an address, a user or a league, in words for the
    admin page."""


def invite(session: Session, email: str, league: m.League, *, now: datetime | None = None) -> Link:
    """A personal `join` link for this address, valid for `invite_link_ttl_s`. Using it
    goes through `use_link` like any join link, so the league must still be open then."""
    now = now or _now()
    address = normalize_email(email)
    if address is None:
        raise Refused("That is not an email address.")
    if session.scalar(select(m.AppUser.id).where(m.AppUser.email == address)) is not None:
        raise Refused(f"{address} already has an account.")
    token = _new_token(LOGIN_PREFIX)
    session.add(
        m.LoginToken(
            token_hash=digest(token),
            purpose="join",
            email=address,
            league_id=league.id,
            created_at=now,
            expires_at=now + timedelta(seconds=settings().invite_link_ttl_s),
            requested_from=ADMIN_INVITE,
        )
    )
    _settle_access_request(session, address)
    session.flush()
    return Link(token, "join", address)


def open_invites(session: Session, *, now: datetime | None = None) -> list[m.LoginToken]:
    """Join links not used yet and not expired: the owner's invites and join-page requests."""
    now = now or _now()
    return list(
        session.scalars(
            select(m.LoginToken)
            .where(
                m.LoginToken.purpose == "join",
                m.LoginToken.used_at.is_(None),
                m.LoginToken.expires_at > now,
            )
            .order_by(m.LoginToken.created_at.desc())
        )
    )


def revoke_invite(session: Session, token_id: int, *, now: datetime | None = None) -> bool:
    return bool(
        session.execute(
            update(m.LoginToken)
            .where(
                m.LoginToken.id == token_id,
                m.LoginToken.purpose == "join",
                m.LoginToken.used_at.is_(None),
            )
            .values(expires_at=now or _now())
        ).rowcount
    )


def _not_the_owner(user: m.AppUser, action: str) -> None:
    if user.is_owner:
        raise Refused(f"The owner can't be {action}.")


def disable_user(session: Session, user: m.AppUser, *, now: datetime | None = None) -> None:
    """Locks the user out at once: sign-in links, sessions and the import token all check
    `disabled_at`; their sessions are also revoked, so enabling means signing in again."""
    _not_the_owner(user, "disabled")
    now = now or _now()
    user.disabled_at = user.disabled_at or now
    session.execute(
        update(m.UserSession)
        .where(m.UserSession.user_id == user.id, m.UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    session.flush()


def enable_user(session: Session, user: m.AppUser) -> None:
    user.disabled_at = None
    session.flush()


def delete_user(session: Session, user: m.AppUser) -> None:
    """Removes the user and everything of theirs (every per-user row cascades)."""
    _not_the_owner(user, "deleted")
    if session.scalar(select(m.League.id).where(m.League.owner_user_id == user.id)) is not None:
        raise Refused(f"{user.email} owns a league; deleting them would delete it.")
    session.delete(user)
    session.flush()


MAX_LEAGUE_SIZE = 500


def _members(session: Session, league: m.League) -> int:
    return session.scalar(
        select(func.count())
        .select_from(m.LeagueMember)
        .where(m.LeagueMember.league_id == league.id)
    )


def _league_fields(name: str, max_members: int) -> str:
    name = " ".join((name or "").split())
    if not name or len(name) > 64:
        raise Refused("A league needs a name of at most 64 characters.")
    if not 1 <= max_members <= MAX_LEAGUE_SIZE:
        raise Refused(f"The member limit is a number from 1 to {MAX_LEAGUE_SIZE}.")
    return name


def create_league(session: Session, name: str, max_members: int = 12) -> m.League:
    """A new league owned by the owner, who is its first member."""
    name = _league_fields(name, max_members)
    owner = session.scalar(select(m.AppUser).where(m.AppUser.is_owner.is_(True)))
    if owner is None:
        raise Refused("Create the owner first: topscout user create --email ... --owner")
    league = m.League(
        name=name, invite_code=invite_code(), owner_user_id=owner.id, max_members=max_members
    )
    session.add(league)
    session.flush()
    session.add(m.LeagueMember(league_id=league.id, user_id=owner.id))
    session.flush()
    return league


def update_league(session: Session, league: m.League, name: str, max_members: int) -> None:
    name = _league_fields(name, max_members)
    members = _members(session, league)
    if max_members < members:
        raise Refused(f"{league.name} has {members} members; the limit can't be lower.")
    league.name, league.max_members = name, max_members
    session.flush()


def set_league_open(
    session: Session, league: m.League, is_open: bool, *, now: datetime | None = None
) -> None:
    league.invites_closed_at = None if is_open else (league.invites_closed_at or now or _now())
    session.flush()


def renew_league_code(session: Session, league: m.League) -> str:
    """A new join code: the old link stops working (personal invites keep working)."""
    league.invite_code = invite_code()
    session.flush()
    return league.invite_code


def delete_league(session: Session, league: m.League) -> None:
    """Removes the league, its memberships and its open invites; accounts stay."""
    session.delete(league)
    session.flush()


def add_member(session: Session, league: m.League, user: m.AppUser) -> None:
    if session.get(m.LeagueMember, (league.id, user.id)) is not None:
        raise Refused(f"{user.email} is already in {league.name}.")
    if _members(session, league) >= league.max_members:
        raise Refused(f"{league.name} is full ({league.max_members} members).")
    session.add(m.LeagueMember(league_id=league.id, user_id=user.id))
    session.flush()


def remove_member(session: Session, league: m.League, user: m.AppUser) -> None:
    """Takes the user out of the league; their account and data stay."""
    if user.id == league.owner_user_id:
        raise Refused(f"{user.email} owns {league.name} and stays in it.")
    row = session.get(m.LeagueMember, (league.id, user.id))
    if row is None:
        raise Refused(f"{user.email} is not in {league.name}.")
    session.delete(row)
    session.flush()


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
