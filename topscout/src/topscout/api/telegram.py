"""`POST /telegram/webhook`: updates from Telegram. The request must carry the secret the
webhook was registered with (D7); anything else is a 401, before the body is read."""

from __future__ import annotations

import hmac
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from topscout.core.db import session_scope
from topscout.notify import bot
from topscout.settings import settings

log = logging.getLogger(__name__)
router = APIRouter()


@router.post("/telegram/webhook", include_in_schema=False)
async def webhook(
    request: Request,
    secret: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
) -> Response:
    expected = settings().telegram_webhook_secret
    if not expected or not secret or not hmac.compare_digest(secret, expected):
        raise HTTPException(401, "bad secret")
    update: dict[str, Any] = await request.json()
    try:
        reply = await run_in_threadpool(_handle, update)
    except Exception:  # Telegram retries a failed update: answer 200, log, move on
        log.exception("telegram update %s failed", update.get("update_id"))
        return Response(status_code=200)
    return JSONResponse(reply) if reply else Response(status_code=200)


def _handle(update: dict[str, Any]) -> dict[str, Any] | None:
    with session_scope() as session:
        return bot.handle(session, update, datetime.now(UTC))
