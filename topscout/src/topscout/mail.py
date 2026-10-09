"""Transactional email through Resend (the owner's choice, 2026-09-24): magic links and the
owner's invites.

Without `TOPSCOUT_RESEND_API_KEY` nothing is sent and the link is logged instead
(development). Tests read `outbox`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from html import escape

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


def send(mail: Mail, client: httpx.Client | None = None) -> bool:
    outbox.append(mail)
    key = settings().resend_api_key
    if not key:
        log.warning("no Resend key: mail to %s not sent (%s)\n%s", mail.to, mail.subject, mail.text)
        return False
    http = client or httpx
    try:
        res = http.post(
            RESEND_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={
                "from": settings().mail_from,
                "to": [mail.to],
                "subject": mail.subject,
                "text": mail.text,
                "html": mail.html,
            },
            timeout=15,
        )
        res.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.error("Resend refused the mail to %s: %s", mail.to, exc)
        return False
