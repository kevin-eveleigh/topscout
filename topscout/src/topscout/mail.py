"""Transactional email through Resend (the owner's choice, 2026-09-24): magic links, the
owner's invites, access requests to the owner, and reminders for users who switched them on
by email.

Without `TOPSCOUT_RESEND_API_KEY` nothing is sent and the link is logged instead
(development). Tests read `outbox`.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from html import escape, unescape

import httpx

from topscout.settings import settings

log = logging.getLogger(__name__)
RESEND_URL = "https://api.resend.com/emails"


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    text: str
    html: str
    sender: str | None = None  # settings().mail_from when None


outbox: list[Mail] = []  # every mail composed in this process (tests read it)


def login_mail(to: str, url: str, purpose: str) -> Mail:
    minutes = settings().login_link_ttl_s // 60
    if purpose == "join":
        subject = "Welkom bij TopScout"
        intro = "Je bent uitgenodigd voor TopScout. Met deze link maak je je account aan"
    else:
        subject = "Je inloglink voor TopScout"
        intro = "Met deze link log je in bij TopScout"
    text = (
        f"{intro}:\n\n{url}\n\n"
        f"De link werkt {minutes} minuten en één keer. "
        "Heb je hier niet om gevraagd? Dan kun je deze mail negeren.\n"
    )
    html = (
        '<div style="font:16px/1.5 system-ui,sans-serif;max-width:32rem">'
        f"<p>{intro}:</p>"
        f'<p><a href="{url}" style="display:inline-block;padding:10px 18px;border-radius:8px;'
        'background:#1f7a3a;color:#fff;text-decoration:none">Open TopScout</a></p>'
        f'<p style="color:#5d665b;font-size:14px">De link werkt {minutes} minuten en één keer. '
        "Heb je hier niet om gevraagd? Dan kun je deze mail negeren.</p></div>"
    )
    return Mail(to, subject, text, html)


def invite_mail(to: str, url: str, league: str) -> Mail:
    """The owner's personal invite from the admin page: a join link that lasts days."""
    days = max(1, settings().invite_link_ttl_s // 86400)
    intro = f"Je bent uitgenodigd voor TopScout, in de groep {league}"
    note = f"De link werkt {days} dagen en één keer. Verlopen? Vraag de beheerder om een nieuwe."
    text = f"{intro}. Met deze link maak je je account aan:\n\n{url}\n\n{note}\n"
    html = (
        '<div style="font:16px/1.5 system-ui,sans-serif;max-width:32rem">'
        f"<p>{escape(intro)}. Met deze link maak je je account aan:</p>"
        f'<p><a href="{escape(url)}" style="display:inline-block;padding:10px 18px;'
        'border-radius:8px;background:#1f7a3a;color:#fff;text-decoration:none">'
        "Maak je account aan</a></p>"
        f'<p style="color:#5d665b;font-size:14px">{escape(note)}</p></div>'
    )
    return Mail(to, "Je bent uitgenodigd voor TopScout", text, html)


def access_request_mail(to: str, email: str) -> Mail:
    """To the owner: an address without an account asked for a sign-in link."""
    admin = settings().admin_url
    url = f"{admin}?tab=users" if admin.startswith("https://") else ""
    intro = "Someone without an account asked for a sign-in link"
    note = (
        "They were not told that they have no account. Invite or dismiss them on the admin "
        "page, under Users. You get this mail once per address."
    )
    text = f"{intro}: {email}\n\n{note}\n" + (f"\n{url}\n" if url else "")
    button = (
        f'<p><a href="{escape(url)}" style="display:inline-block;padding:10px 18px;'
        'border-radius:8px;background:#1f7a3a;color:#fff;text-decoration:none">'
        "Open the admin page</a></p>"
        if url
        else ""
    )
    html = (
        '<div style="font:16px/1.5 system-ui,sans-serif;max-width:32rem">'
        f"<p>{intro}: <b>{escape(email)}</b></p>{button}"
        f'<p style="color:#5d665b;font-size:14px">{note}</p></div>'
    )
    return Mail(to, f"TopScout access request: {email}", text, html)


TAG = re.compile(r"<[^>]+>")
BUTTON = {"accent": "#1f7a3a", "dark": "#111111"}
EMOJI = re.compile(r"^[^\w<]+")  # an icon in front of a message's first line


def reminder_mail(to: str, text: str, buttons: list | None) -> Mail:
    """A notification as mail: the text the Telegram bot sends (its small HTML: <b>, <i>,
    escaped text), the first line as the subject, link buttons as buttons."""
    plain = unescape(TAG.sub("", text))
    subject = EMOJI.sub("", plain.split("\n", 1)[0]).strip()[:120] or "TopScout"
    # A button is (label, url), or (label, url, "dark") for a black one.
    links = [
        (label, url, BUTTON[style[0] if style else "accent"])
        for row in buttons or []
        for label, url, *style in row
        if not url.startswith("cb:")
    ]
    off = settings().public_url.rstrip("/") + "/instellingen"
    footer = "Je krijgt deze mail omdat je herinneringen per e-mail aanzette. Uitzetten kan bij"
    body = plain + "".join(f"\n\n{label}: {url}" for label, url, _ in links)
    html = (
        '<div style="font:16px/1.5 system-ui,sans-serif;max-width:36rem">'
        f"<p>{text.replace(chr(10), '<br>')}</p>"
        + "".join(
            f'<p><a href="{escape(url)}" style="display:inline-block;padding:10px 18px;'
            f'border-radius:8px;background:{color};color:#fff;text-decoration:none">'
            f"{escape(label)}</a></p>"
            for label, url, color in links
        )
        + f'<p style="color:#5d665b;font-size:13px">{footer} '
        f'<a href="{escape(off)}" style="color:#5d665b">Instellingen</a>.</p></div>'
    )
    return Mail(
        to, subject, f"{body}\n\n{footer} Instellingen: {off}\n", html,
        sender=settings().reminder_mail_from,
    )  # fmt: skip


def deliver(mail: Mail, client: httpx.Client | None = None) -> str | None:
    """Send; None on success (or when no key is set, as in development), else the error."""
    outbox.append(mail)
    key = settings().resend_api_key
    if not key:
        log.warning("no Resend key: mail to %s not sent (%s)\n%s", mail.to, mail.subject, mail.text)
        return None
    http = client or httpx
    try:
        res = http.post(
            RESEND_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={
                "from": mail.sender or settings().mail_from,
                "to": [mail.to],
                "subject": mail.subject,
                "text": mail.text,
                "html": mail.html,
            },
            timeout=15,
        )
    except httpx.HTTPError as exc:
        return f"network: {exc}"
    if res.status_code == 429:
        return "rate limited"
    if res.status_code >= 400:
        return f"resend {res.status_code}: {res.text[:200]}"
    return None


def send(mail: Mail, client: httpx.Client | None = None) -> bool:
    """True when sent (login links, invites, access requests: the caller only needs yes or no)."""
    error = deliver(mail, client)
    if error is not None:
        log.error("Resend refused the mail to %s: %s", mail.to, error)
        return False
    return bool(settings().resend_api_key)
