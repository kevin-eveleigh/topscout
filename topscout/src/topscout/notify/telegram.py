"""The Telegram bot (the launch channel): linking, sending, and the webhook's commands.

- **Linking:** the web app asks for a one-time code (hashed here, 30 minutes) and opens
  `t.me/<bot>?start=<code>`; the bot's `/start <code>` binds that chat to the user.
- **Webhook** (`POST /telegram/webhook`): Telegram echoes the secret it was registered
  with in `X-Telegram-Bot-Api-Secret-Token` (D7). Replies go back in the webhook
  response itself (one Bot API method per update), so answering a command needs no
  outbound call.
- **Sending** (the outbox): `sendMessage` over HTTPS. Without a bot token nothing leaves
  the box; `sent` records what would have (tests read it).
"""

from __future__ import annotations

import html
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.core.tokens import digest
from topscout.settings import settings

log = logging.getLogger(__name__)
API = "https://api.telegram.org"
LINK_TTL = timedelta(minutes=30)


@dataclass(frozen=True)
class Sent:
    chat_id: int
    text: str
    buttons: list | None


sent: list[Sent] = []  # every message this process sent or would have sent


def esc(text: Any) -> str:
    return html.escape(str(text), quote=False)


def new_link_code(session: Session, user_id: int, now: datetime) -> tuple[str, datetime]:
    code = secrets.token_urlsafe(18)  # 24 characters of [A-Za-z0-9_-], fits /start
    link = session.get(m.TelegramLink, user_id)
    if link is None:
        link = m.TelegramLink(user_id=user_id)
        session.add(link)
    link.link_code_hash = digest(code)
    link.code_expires_at = now + LINK_TTL
    session.flush()
    return code, link.code_expires_at


def bind(session: Session, code: str, chat_id: int, username: str | None, now: datetime):
    """Bind a chat to the user whose code this is. Returns the user or None."""
    if not code or len(code) > 64:
        return None
    link = session.scalar(
        select(m.TelegramLink).where(m.TelegramLink.link_code_hash == digest(code))
    )
    if link is None or link.code_expires_at is None or link.code_expires_at <= now:
        return None
    other = session.scalar(
        select(m.TelegramLink).where(
            m.TelegramLink.chat_id == chat_id, m.TelegramLink.user_id != link.user_id
        )
    )
    if other is not None:  # this chat was someone else's: it moves to the new user
        other.chat_id = None
        other.linked_at = None
        session.flush()
    link.chat_id = chat_id
    link.username = (username or "")[:64] or None
    link.linked_at = now
    link.blocked_at = None
    link.link_code_hash = None
    link.code_expires_at = None
    session.flush()
    return session.get(m.AppUser, link.user_id)


def user_for_chat(session: Session, chat_id: int) -> m.AppUser | None:
    link = session.scalar(select(m.TelegramLink).where(m.TelegramLink.chat_id == chat_id))
    return session.get(m.AppUser, link.user_id) if link else None


def chat_of(session: Session, user_id: int | None) -> int | None:
    if user_id is None:
        return None
    link = session.get(m.TelegramLink, user_id)
    if link is None or link.chat_id is None or link.blocked_at is not None:
        return None
    return link.chat_id


def _markup(buttons: list | None) -> dict | None:
    """Rows of (label, url | "cb:<data>") into an inline keyboard. A style after them
    (a mail's black button) means nothing here."""
    if not buttons:
        return None
    rows = []
    for row in buttons:
        rows.append([
            {"text": label, "callback_data": target[3:]} if target.startswith("cb:")
            else {"text": label, "url": target}
            for label, target, *_ in row
        ])  # fmt: skip
    return {"inline_keyboard": rows}


def message(chat_id: int, text: str, buttons: list | None = None) -> dict[str, Any]:
    body = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True}}  # fmt: skip
    markup = _markup(buttons)
    if markup:
        body["reply_markup"] = markup
    return body


def send(chat_id: int, text: str, buttons: list | None = None, client=None) -> str | None:
    """None on success, else an error; "cancel:blocked" when the user blocked the bot."""
    sent.append(Sent(chat_id, text, buttons))
    token = settings().telegram_bot_token
    if not token:
        log.info("no Telegram token: message to %s not sent:\n%s", chat_id, text)
        return None
    http = client or httpx
    try:
        res = http.post(
            f"{API}/bot{token}/sendMessage", json=message(chat_id, text, buttons), timeout=15
        )
    except httpx.HTTPError as exc:
        return f"network: {exc}"
    if res.status_code == 403:
        return "cancel:blocked"
    if res.status_code == 429:
        return "rate limited"
    if res.status_code >= 400:
        return f"telegram {res.status_code}: {res.text[:200]}"
    return None


def mark_blocked(session: Session, chat_id: int, now: datetime) -> None:
    link = session.scalar(select(m.TelegramLink).where(m.TelegramLink.chat_id == chat_id))
    if link is not None:
        link.blocked_at = now


def set_webhook(url: str, client=None) -> dict:
    """Register the webhook with its secret (the owner runs this once after a token is set)."""
    s = settings()
    if not (s.telegram_bot_token and s.telegram_webhook_secret):
        raise SystemExit(
            "set TOPSCOUT_TELEGRAM_BOT_TOKEN and TOPSCOUT_TELEGRAM_WEBHOOK_SECRET first"
        )
    http = client or httpx
    res = http.post(
        f"{API}/bot{s.telegram_bot_token}/setWebhook",
        json={
            "url": url,
            "secret_token": s.telegram_webhook_secret,
            "allowed_updates": ["message", "callback_query"],
            "drop_pending_updates": True,
        },
        timeout=15,
    )
    return res.json()


def parse_json(text: str) -> dict | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
