"""What the bot does with an update. Each handler returns the one Bot API method to send
back in the webhook response (or None).

- `/start <code>`: link this chat to the user who asked for the code in the web app.
- `/week` (or `/advies`): this round's advice and whether it's synced.
- `/stop`: unlink this chat.
- The "Advies gebruikt" button (`use:<recommendation id>`): record that the user fielded
  the recommendation.
- A pasted sync payload (JSON): for friends who copied it on a phone browser.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from topscout.coach import selection, sync, teams
from topscout.coach.recommend import latest
from topscout.core import models as m
from topscout.notify import telegram
from topscout.notify.render import _advice_lines, app_url, when

HELP = (
    "Ik ben de TopScout-bot. Ik stuur je de herinnering voor de deadline, het laatste "
    "nieuws over je spelers en een half uur voor de deadline wie er speelt.\n\n"
    "/advies – het advies voor deze ronde\n/stop – ontkoppel deze chat"
)


def _reply(chat_id: int, text: str, buttons: list | None = None) -> dict[str, Any]:
    return {"method": "sendMessage", **telegram.message(chat_id, text, buttons)}


def handle(session: Session, update: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    if "callback_query" in update:
        return _callback(session, update["callback_query"], now)
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id, text = chat.get("id"), (msg.get("text") or "").strip()
    if not isinstance(chat_id, int) or chat.get("type") != "private" or not text:
        return None
    if text.startswith("/start"):
        code = text[6:].strip()
        if not code:
            user = telegram.user_for_chat(session, chat_id)
            if user is not None:
                return _reply(chat_id, "Deze chat is al gekoppeld. " + HELP)
            return _reply(chat_id, "Koppel je account via TopScout → Instellingen → Telegram.",
                          [[("Open TopScout", app_url("/settings"))]])  # fmt: skip
        user = telegram.bind(session, code, chat_id, (msg.get("from") or {}).get("username"), now)
        if user is None:
            return _reply(
                chat_id,
                "Deze koppelcode is verlopen of klopt niet. Vraag een nieuwe aan in TopScout.",
            )
        return _reply(chat_id, "Gekoppeld ✓\n\n" + HELP)
    user = telegram.user_for_chat(session, chat_id)
    if user is None:
        return _reply(
            chat_id,
            "Deze chat is niet gekoppeld. Ga naar TopScout → Instellingen → Telegram.",
            [[("Open TopScout", app_url("/settings"))]],
        )
    if text.startswith("/stop"):
        link = session.get(m.TelegramLink, user.id)
        link.chat_id, link.linked_at = None, None
        return _reply(chat_id, "Ontkoppeld. Je krijgt geen berichten meer.")
    if text.startswith(("/week", "/advies", "/lineup")):
        return _reply(chat_id, *_week(session, user.id, now))
    if text.startswith("{"):
        payload = telegram.parse_json(text)
        if payload is None:
            return _reply(chat_id, "Dat is geen geldige JSON.")
        try:
            result = sync.apply(session, user.id, payload, "telegram", now)
        except sync.SyncError as exc:
            return _reply(chat_id, f"Niet gelukt: {telegram.esc(exc)}")
        state = "voorlopig (voor de deadline)" if result.status == "submitted" else "definitief"
        return _reply(chat_id, f"Opstelling voor speelronde {result.round} ontvangen: {state}.")
    return _reply(chat_id, HELP)


def _week(session: Session, user_id: int, now: datetime) -> tuple[str, list]:
    rnd = teams.next_round(session, now)
    if rnd is None:
        return "Er is geen speelronde gepland.", []
    team = teams.team_for(session, user_id, rnd.season_id)
    rec = latest(session, team.id, rnd.id)
    lines = [f"<b>Speelronde {rnd.number}</b>: deadline {when(rnd.deadline_at)}.", ""]
    lines += _advice_lines(session, rec)
    buttons = [[("Open TopScout", app_url("/"))]]
    if rec is not None and rec.status == "ok":
        buttons.insert(0, [("Advies gebruikt ✓", f"cb:use:{rec.id}")])
    return "\n".join(lines), buttons


def _callback(session: Session, query: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    answer = {"method": "answerCallbackQuery", "callback_query_id": query.get("id")}
    chat_id = ((query.get("message") or {}).get("chat") or {}).get("id")
    user = telegram.user_for_chat(session, chat_id) if isinstance(chat_id, int) else None
    data = query.get("data") or ""
    if user is None:
        return {**answer, "text": "Deze chat is niet gekoppeld."}
    if data.startswith("use:") and data[4:].isdigit():
        try:
            sel = selection.use_recommendation(session, user.id, int(data[4:]), now)
        except sync.SyncError as exc:
            return {**answer, "text": str(exc), "show_alert": True}
        rnd = session.get(m.Round, sel.round_id)
        return {**answer, "text": f"Genoteerd: advies gebruikt voor speelronde {rnd.number} ✓"}
    return {**answer}
