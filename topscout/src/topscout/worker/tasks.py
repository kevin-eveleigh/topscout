"""Worker tasks.

- `heartbeat` (alerts): the dead-man switch (D5).
- `parse_payload` (default): parse what `/ingest` stored, one at a time, in upload order.
- Server-side sources (default): blessuresenschorsingen.nl, fcupdate.nl, the odds API,
  sportsgambler's lineups and FotMob's expected goals, fetched from this box on a
  schedule (design: Constraints).
- `check_freshness` and `notify_owner` (alerts): stale data and other owner alerts go
  to the owner's Telegram (slice 5), and still to healthchecks.io's owner-alerts check.
- `notify_tick` (alerts, every minute): plan reminders keyed on (round, deadline),
  detect availability changes, plan captain alerts from confirmed lineups, and send what
  is due from the outbox.
- `watch_queues` (alerts, every minute): free the jobs a dead worker left `doing` (a
  reboot, a deploy's SIGKILL) and alert the owner when a queue backs up. Every periodic
  task has a queueing lock, so a stuck queue holds one tick of it, not hundreds.
- `build_projections` (default): a new immutable projection run when the model's inputs
  changed, and once in the hour before each deadline (slice 4). A new run queues a
  `recommend_team` job (solve) for every team. In the two hours before a deadline, a
  parsed lineup triggers the check at once instead of waiting for the next tick.
- `news_tick` (news, every 5 minutes, slice 7): discover due sources, fetch due articles
  through the URL guard, read new versions into claims. Off unless
  TOPSCOUT_NEWS_ENABLED. The admin's "Test discovery" and Resume run here too, as
  one-off jobs carrying the source's revision (R20, R28).
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select

from topscout import mail
from topscout.coach import calculator, recommend, results, teams
from topscout.core import alerts, auth, jobs
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.core.models import Fixture, GoldenSubSearch, RawPayload, Season, Team
from topscout.ingest import freshness, news, parity, resolve, service
from topscout.ingest.parsers.fotmob import league_matches
from topscout.ingest.parsers.lineups import cards, is_placeholder
from topscout.ingest.sources import base, scorito, web
from topscout.ingest.sources import news as news_fetch
from topscout.notify import outbox, plan, render, telegram
from topscout.projections import live
from topscout.settings import settings
from topscout.worker.app import app

log = logging.getLogger(__name__)

# Parsing these can change what the ruleset parity check sees.
PARITY_INPUTS = {scorito.MARKET_STRUCTURE, scorito.GAME_PHASES, scorito.ROUND_ENRICHED}
# Sources whose parse can bring a lineup (confirmed ones arrive 30-60 min before kickoff).
LINEUP_INPUTS = {web.SPORTSGAMBLER_LINEUP, scorito.MATCH_OVERVIEW}
URGENT_WINDOW = timedelta(hours=2)


def periodic(cron: str, *, queue: str, name: str, lock: str | None = None):
    """A periodic task with at most one tick waiting: a queueing lock named after it.
    While its queue is stuck, the scheduler skips a new tick instead of piling it up
    behind the first (741 `news_tick`s did, 2026-11-04 to 11-06), so an unblocked queue
    runs the task once, not hundreds of times."""

    def wrap(fn):
        task = app.task(queue=queue, name=name, lock=lock, queueing_lock=name)(fn)
        return app.periodic(cron=cron, periodic_id=name)(task)

    return wrap


def ping(url: str, client: httpx.Client | None = None, *, body: str | None = None) -> bool:
    """One ping to healthchecks.io. Failure is logged, never raised: the missing ping IS
    the alarm, and a retry storm would only delay the next scheduled one."""
    try:
        http = client or httpx
        res = http.post(url, content=body, timeout=10) if body else http.get(url, timeout=10)
        res.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.warning("healthchecks ping failed: %s", exc)
        return False


@periodic(settings().heartbeat_cron, queue="alerts", name="heartbeat")
def heartbeat(timestamp: int) -> None:
    url = settings().healthchecks_ping_url
    if url:
        ping(url)
    else:
        log.info("heartbeat at %s (no ping URL configured)", timestamp)


@app.task(queue="default", name="parse_payload")
def parse_payload(raw_payload_id: int) -> None:
    with session_scope() as session:
        report = service.parse(session, raw_payload_id)
        source = session.get(RawPayload, raw_payload_id).source
        if report is not None and source in PARITY_INPUTS:
            parity.run(session)
        if report is not None:
            after_parse(session, source, datetime.now(UTC))
    log.info("parsed #%s %s: %s", raw_payload_id, source, report and report.as_dict())


def fetch_and_parse(request: base.Request, *, expect_json: bool = True) -> dict:
    """Fetch one server-reachable source, store it raw, parse it. A fetch failure is
    logged; the freshness check turns a lasting one into an owner alert."""
    with base.client() as http:
        fetched = base.fetch(request, http, expect_json=expect_json)
    with session_scope() as session:
        stored = service.store(session, fetched, "worker")
        report = service.parse(session, stored.raw_payload_id) if stored.needs_parse else None
        if report is not None:
            after_parse(session, request.adapter, datetime.now(UTC))
    return {
        "adapter": request.adapter,
        "raw_payload_id": stored.raw_payload_id,
        "created": stored.created,
        "report": report and report.as_dict(),
    }


def _source(request: base.Request, expect_json: bool) -> None:
    if not settings().fetch_sources:
        log.info("server-side fetching is off: skipping %s", request.adapter)
        return
    if request.adapter in settings().paused:
        log.info("%s is paused (TOPSCOUT_PAUSED_SOURCES): skipping", request.adapter)
        return
    try:
        log.info("fetched %s", fetch_and_parse(request, expect_json=expect_json))
    except base.FetchError as exc:
        log.warning("fetch failed: %s", exc)


@periodic("7,37 * * * *", queue="default", name="fetch_blessures")
def fetch_blessures(timestamp: int) -> None:
    _source(web.blessures(), expect_json=False)


@periodic("22 * * * *", queue="default", name="fetch_fcupdate")
def fetch_fcupdate(timestamp: int) -> None:
    _source(web.fcupdate(), expect_json=False)


def sportsgambler_due(session, now: datetime) -> list[base.Request]:
    """What to fetch from sportsgambler now. Its list carries kickoffs weeks ahead (the
    server-side calendar check); its match pages carry predicted lineups, and confirmed
    lineups with the bench about an hour before kickoff."""
    seen = func.coalesce(RawPayload.last_seen_at, RawPayload.fetched_at)

    def last(endpoint: str) -> datetime | None:
        return session.scalar(select(func.max(seen)).where(RawPayload.endpoint == endpoint))

    soon = session.scalars(
        select(Fixture.kickoff_at).where(
            Fixture.kickoff_at > now - timedelta(minutes=15),
            Fixture.kickoff_at <= now + timedelta(hours=2),
        )
    ).all()
    list_ttl = (
        timedelta(minutes=10) if any(not is_placeholder(k) for k in soon) else timedelta(hours=2)
    )
    due = []
    listing = web.sportsgambler_list()
    list_seen = last(listing.endpoint)
    if list_seen is None or now - list_seen >= list_ttl:
        due.append(listing)
    latest = session.scalars(
        select(RawPayload.body)
        .where(RawPayload.source == web.SPORTSGAMBLER_LIST, RawPayload.parse_error.is_(None))
        .order_by(seen.desc())
        .limit(1)
    ).first()
    for card in cards(latest) if latest else []:
        if card.sportsgambler_id is None or card.status is None:
            continue
        kickoff = card.kickoff(now)
        if not now - timedelta(hours=3) <= kickoff <= now + timedelta(days=7):
            continue
        request = web.sportsgambler_lineup(
            card.sportsgambler_id, card.home, card.away, kickoff.isoformat()
        )
        fetched = last(request.endpoint)
        if kickoff - timedelta(minutes=75) <= now <= kickoff + timedelta(minutes=15):
            ttl = timedelta(minutes=10)  # confirmed lineups appear in this window
        elif kickoff > now:
            ttl = timedelta(hours=12)
        else:
            ttl = None  # played: once more after kickoff, then never
        if fetched is None or (ttl and now - fetched >= ttl) or (ttl is None and fetched < kickoff):
            due.append(request)
    return due[:13]  # the list and at most a round of match pages per run


@periodic("*/10 * * * *", queue="default", name="fetch_sportsgambler")
def fetch_sportsgambler(timestamp: int) -> None:
    if not settings().fetch_sources:
        return
    for _ in range(2):  # the list first, then the match pages it names
        with session_scope() as session:
            due = sportsgambler_due(session, datetime.now(UTC))
        if not due:
            return
        for i, request in enumerate(due):
            if i:
                time.sleep(2)
            _source(request, expect_json=False)
        if due[0].adapter != web.SPORTSGAMBLER_LIST:
            return


FOTMOB_LIST_TTL = timedelta(hours=6)
FOTMOB_FIRST = timedelta(hours=3)  # after kickoff: the match is over and its xG is out
FOTMOB_AGAIN = timedelta(days=2)  # one more fetch, for Opta's late corrections
FOTMOB_PER_RUN = 20


def fotmob_due(session, now: datetime) -> list[base.Request]:
    """What to fetch from FotMob now: each season's match list (the newest season's
    every 6 hours, an older one once), then each finished match 3 hours after kickoff
    and once more 2 days after, then never. At most 20 matches a run, newest first, so
    a backfill trickles in. A payload counts by its params, not its URL: the API's
    (up to 2026-12-10) and the pages' share them."""
    seen = func.coalesce(RawPayload.last_seen_at, RawPayload.fetched_at)
    years = session.scalars(select(Season.year_start).order_by(Season.year_start.desc())).all()
    lists, kickoffs = [], {}
    for year in years:
        request = web.fotmob_league(year)
        same = (RawPayload.source == request.adapter) & (
            RawPayload.params_hash == request.params_hash
        )
        last = session.scalar(select(func.max(seen)).where(same))
        if last is None or (year == years[0] and now - last >= FOTMOB_LIST_TTL):
            lists.append(request)
        latest = session.scalars(
            select(RawPayload.body)
            .where(same, RawPayload.parse_error.is_(None))
            .order_by(seen.desc())
            .limit(1)
        ).first()
        for match in league_matches(latest) if latest else []:
            if match["finished"] and match["kickoff"]:
                kickoffs[match["match_id"]] = match["kickoff"]
    fetched = dict(
        session.execute(
            select(RawPayload.params_hash, func.max(seen))
            .where(RawPayload.source == web.FOTMOB_MATCH)
            .group_by(RawPayload.params_hash)
        ).all()
    )
    matches = []
    for match_id, kickoff in sorted(kickoffs.items(), key=lambda kv: (kv[1], kv[0]), reverse=True):
        request = web.fotmob_match(match_id)
        last = fetched.get(request.params_hash)
        if last is None:
            due = now >= kickoff + FOTMOB_FIRST
        else:
            due = last < kickoff + FOTMOB_AGAIN <= now
        if due:
            matches.append(request)
    return lists + matches[:FOTMOB_PER_RUN]


@periodic("4,34 * * * *", queue="default", name="fetch_fotmob")
def fetch_fotmob(timestamp: int) -> None:
    if not settings().fetch_sources:
        return
    for _ in range(2):  # the lists first, then the matches they name
        with session_scope() as session:
            due = fotmob_due(session, datetime.now(UTC))
        if not due:
            return
        for i, request in enumerate(due):
            if i:
                time.sleep(2)
            _source(request, expect_json=False)  # pages, not the API
        if due[0].adapter != web.FOTMOB_LEAGUE:
            return


@periodic("15 */6 * * *", queue="default", name="fetch_odds_events")
def fetch_odds_events(timestamp: int) -> None:
    """Free of quota: kickoff times for the next round, the T8 cross-check."""
    key = settings().odds_api_key
    if key:
        _source(web.odds_events(key), expect_json=True)


@periodic("45 9,17 * * *", queue="default", name="fetch_odds_quotes")
def fetch_odds_quotes(timestamp: int) -> None:
    """Costs quota (2 credits per call); off unless TOPSCOUT_ODDS_QUOTES_ENABLED."""
    s = settings()
    if not (s.fetch_sources and s.odds_api_key and s.odds_quotes_enabled):
        return
    try:
        stored = fetch_and_parse(web.odds_events(s.odds_api_key))  # stored raw too (D4)
    except base.FetchError as exc:
        log.warning("fetch failed: %s", exc)
        return
    with session_scope() as session:
        events = json.loads(session.get(RawPayload, stored["raw_payload_id"]).body)
    ids = [e["id"] for e in events]
    if ids:
        _source(web.odds_quotes(s.odds_api_key, ids), expect_json=True)


@periodic("*/30 * * * *", queue="alerts", name="check_freshness")
def check_freshness(timestamp: int) -> None:
    with session_scope() as session:
        freshness.check(session)
        resolve.check(session, datetime.now(UTC))


# Consecutive failed checks of the public site (worker memory; a restart starts at 0).
_site_failures = 0
SITE_FAILURES_TO_ALERT = 2


def check_site(now: datetime, client=None) -> bool:
    """Is the public site answering through Caddy? The heartbeat never goes through
    Caddy, so without this a dead proxy went unnoticed for 7 hours (2026-09-25). Two
    failures in a row open a critical owner alert (Telegram, and healthchecks.io's
    owner-alerts check); a success resolves it."""
    global _site_failures
    url = settings().public_url.rstrip("/") + "/healthz"
    try:
        res = (client or httpx).get(url, timeout=15)
        ok = res.status_code < 500
        problem = f"HTTP {res.status_code}"
    except httpx.HTTPError as exc:
        ok, problem = False, type(exc).__name__
    with session_scope() as session:
        if ok:
            _site_failures = 0
            alerts.resolve(session, "site_down", "public", now=now)
            return True
        _site_failures += 1
        if _site_failures >= SITE_FAILURES_TO_ALERT:
            alerts.raise_alert(
                session, "site_down", "public",
                f"{url} is not answering ({problem}); check Caddy on the box",
                severity="critical", now=now,
            )  # fmt: skip
    return False


@periodic("*/5 * * * *", queue="alerts", name="check_public_site")
def check_public_site(timestamp: int) -> None:
    if settings().fetch_sources:  # off in tests and local development
        check_site(datetime.now(UTC))


@periodic("*/15 * * * *", queue="alerts", name="notify_owner")
def notify_owner(timestamp: int) -> None:
    """Success while no owner alert is open; /fail with the list when one is. healthchecks
    emails the owner when the check goes down. `notify_tick` also sends each alert to the
    owner's Telegram (slice 5)."""
    url = settings().healthchecks_alerts_ping_url
    with session_scope() as session:
        # Acknowledged alerts stay open (and on the admin page) but don't fail the check.
        open_ = alerts.open_alerts(session, unacknowledged=True)
        summary = "\n".join(f"[{a.severity}] {a.kind}: {a.summary}" for a in open_)
        if url:
            ping(f"{url}/fail", body=summary) if open_ else ping(url)
        for a in open_:
            if a.notified_at is None:
                a.notified_at = a.last_seen_at
            if a.severity == "info":
                # A notice (a deadline or kickoff moved): sent once, then it stops failing
                # the check. A changed summary makes it a new notice again.
                a.acknowledged_at = a.last_seen_at
    if open_:
        log.warning("%d open owner alert(s):\n%s", len(open_), summary)


# One-off tasks a dead worker may leave `doing` that are safe to run again (once): a
# parse is one transaction (a crash leaves nothing behind), a recommendation and a
# projection refresh give the same answer from the same inputs (D9), and a golden-sub
# search only runs while it is still "queued". Every other stalled job fails.
RETRY_WHEN_STALLED = frozenset(
    {"parse_payload", "refresh_projections", "recommend_team", "golden_sub_search"}
)
NOTICE_KEPT = timedelta(days=1)


def watch(now: datetime) -> dict[str, list]:
    """The queues' watchdog (2026-11-04: a reboot left `news_tick` 114250 `doing`, its
    lock held the news queue for 2.5 days, and only /healthz said so).

    1. Free the jobs a dead worker left `doing` (`jobs.recover_stalled`), and tell the
       owner once (an info notice, resolved a day later).
    2. A queue whose oldest due job has waited past `queue_lag_max_s` opens a warning
       for that queue; it resolves when the queue catches up. The alerts queue can't
       report on itself: if it is the stuck one, the dead-man heartbeat stops (D5)."""
    s = settings()
    with session_scope() as session:
        recovered = jobs.recover_stalled(
            session, after_s=s.stalled_job_after_s, retry=RETRY_WHEN_STALLED
        )
        if recovered:
            alerts.raise_alert(
                session, "stalled_jobs", "workers",
                f"Recovered {len(recovered)} job(s) a dead worker left running (a reboot or "
                f"a deploy killed it): {', '.join(map(str, recovered))}",
                severity="info", details={"jobs": [r.job_id for r in recovered]}, now=now,
            )  # fmt: skip
        else:
            for a in alerts.open_alerts(session, "stalled_jobs"):
                if now - a.last_seen_at >= NOTICE_KEPT:
                    alerts.resolve(session, a.kind, a.key, now=now)
    for r in recovered:
        log.warning("stalled job recovered: %s", r)
    backed_up = []
    limit = s.queue_lag_max_s
    with session_scope() as session:
        for queue, (wait, waiting) in sorted(jobs.queue_lag(session).items()):
            if wait <= limit:
                continue
            backed_up.append(queue)
            # A summary that stays the same while the queue is stuck: one message, not
            # one a minute (a changed summary is news, notify/plan.plan_ops).
            alerts.raise_alert(
                session, "queue_backlog", queue,
                f"The {queue} queue is backed up: a job has waited more than {limit // 60} "
                f"min. Check `docker compose -f compose.prod.yaml logs worker-{queue}`. "
                "/healthz answers 503 until it clears, so a deploy would roll back.",
                details={"oldest_wait_s": round(wait), "waiting": waiting}, now=now,
            )  # fmt: skip
        alerts.resolve(session, "queue_backlog", keep=set(backed_up), now=now)
    return {"recovered": recovered, "backed_up": backed_up}


@periodic("* * * * *", queue="alerts", name="watch_queues")
def watch_queues(timestamp: int) -> None:
    watch(datetime.now(UTC))


def after_parse(session, source: str, now: datetime) -> None:
    """A lineup parsed close to a deadline refreshes projections now: the T-30 alert and
    the last recommendation must see it (not 10 minutes later)."""
    if source not in LINEUP_INPUTS:
        return
    rnd = teams.next_round(session, now)
    if rnd is None or rnd.deadline_at - now > URGENT_WINDOW:
        return
    if not jobs.queued(session, "refresh_projections", {}):
        jobs.defer(session, "default", "refresh_projections", {}, lock="projections")


def _refresh(now: datetime) -> None:
    with session_scope() as session:
        run = live.refresh(session, now)
        if run is None:
            return
        log.info(
            "projection run #%s as of %s for rounds %s", run.id, run.as_of,
            run.params["target_rounds"],
        )  # fmt: skip
        queue_recommendations(session, run.season_id)


def queue_recommendations(session, season_id: int) -> int:
    ids = recommend.teams_to_recommend(session, season_id)
    for team_id in ids:
        teams.queue_advice(session, team_id)
    return len(ids)


@periodic("* * * * *", queue="alerts", name="notify_tick", lock="notify")
def notify_tick(timestamp: int) -> None:
    tick(datetime.now(UTC))


def tick(now: datetime) -> dict[str, int]:
    """One pass of the alert loop; the fake-clock tests drive it with their own `now`."""
    with session_scope() as session:
        planned = plan.plan_reminders(session, now) + plan.plan_deadline_moves(session, now)
        changes = plan.detect_availability(session, now)
        planned += plan.fan_out_availability(session, now) + plan.plan_ops(session, now)
        planned += plan.plan_captains(session, now) + plan.plan_captain_news(session, now)
        planned += plan.plan_advice_changes(session, now)
    with session_scope() as session:

        def deliver(row, text, buttons):
            if row.channel == "email":
                to = plan.email_of(session, row.user_id)
                if to is None:
                    return "cancel:no_channel"
                return mail.deliver(mail.reminder_mail(to, text, buttons))
            chat = telegram.chat_of(session, row.user_id)
            if chat is None:
                return "cancel:no_channel"
            error = telegram.send(chat, text, buttons)
            if error == "cancel:blocked":
                telegram.mark_blocked(session, chat, now)
            return error

        counts = outbox.send_due(session, now, render.render, deliver)
    if planned or changes or any(counts.values()):
        log.info("notify: planned %d, availability changes %d, %s", planned, changes, counts)
    return {"planned": planned, "changes": changes, **counts}


@periodic("*/10 * * * *", queue="default", name="build_projections", lock="projections")
def build_projections(timestamp: int) -> None:
    _refresh(datetime.now(UTC))


@app.task(queue="default", name="refresh_projections", lock="projections")
def refresh_projections() -> None:
    _refresh(datetime.now(UTC))


@app.task(queue="solve", name="recommend_team")
def recommend_team(team_id: int) -> None:
    """This team's recommendation for the next round from the latest run (D9: the same
    run and roster give the same answer, so a repeat is harmless)."""
    now = datetime.now(UTC)
    with session_scope() as session:
        team = session.get(Team, team_id)
        rnd = teams.next_round(session, now)
        if team is None or rnd is None or rnd.season_id != team.season_id:
            return
        run = live.latest(session, team.season_id)
        if run is None:
            return
        rec = recommend.recommend(session, team, rnd, run, now)
        if rec is not None:
            log.info("team %s round %s: recommendation #%s (run #%s)", team_id, rnd.number,
                     rec.id, run.id)  # fmt: skip


@periodic("5 * * * *", queue="default", name="recommend_all")
def recommend_all(timestamp: int) -> None:
    """Hourly safety net: every team gets checked against the latest run, even if a
    queued job was lost."""
    now = datetime.now(UTC)
    with session_scope() as session:
        season = teams.current_season(session, now)
        if season is not None:
            queue_recommendations(session, season.id)


@app.task(queue="solve", name="golden_sub_search")
def golden_sub_search(search_id: int) -> None:
    """The golden-sub calculator's "Zoek de beste met mijn schattingen" (coach/calculator):
    the advice's own solve on the user's guessed returns, for that user only."""
    try:
        with session_scope() as session:
            calculator.run_search(session, search_id, datetime.now(UTC))
    except Exception:
        log.exception("golden-sub search %s failed", search_id)
        with session_scope() as session:
            search = session.get(GoldenSubSearch, search_id)
            if search is not None:
                search.status, search.finished_at = "failed", datetime.now(UTC)


@periodic("50 4 * * *", queue="default", name="forget_golden_sub_searches")
def forget_golden_sub_searches(timestamp: int) -> None:
    """A search result is kept for a day (docs/web.md)."""
    with session_scope() as session:
        calculator.forget_searches(session, datetime.now(UTC))


@periodic("55 4 * * *", queue="default", name="forget_access_requests")
def forget_access_requests(timestamp: int) -> None:
    """Addresses of people without an account are kept 30 days after their last attempt."""
    with session_scope() as session:
        deleted = auth.forget_access_requests(session, datetime.now(UTC))
    if deleted:
        log.info("deleted %d old access request(s)", deleted)


@periodic("40 4 * * *", queue="default", name="prune_projections")
def prune_projections(timestamp: int) -> None:
    with session_scope() as session:
        deleted = live.prune(session, datetime.now(UTC))
    if deleted:
        log.info("pruned %d superseded projection run(s)", deleted)


@periodic("10 5 * * *", queue="default", name="prune_news_pages")
def prune_news_pages(timestamp: int) -> None:
    """Retention for the stored news pages (`news.prune_pages`), in small transactions."""
    pages = held = 0
    while True:
        with session_scope() as session:
            n, size = news.prune_pages(session, datetime.now(UTC))
        pages, held = pages + n, held + size
        if n < 200:
            break
    if pages:
        log.info("pruned %d news page(s), %d MB", pages, held // 1_000_000)


@periodic("25 * * * *", queue="default", name="score_rounds")
def score_rounds(timestamp: int) -> None:
    """Each user's recent rounds against the official points, and what was recommended."""
    with session_scope() as session:
        n = results.score_recent(session, datetime.now(UTC))
    if n:
        log.info("scored %d round selection(s)", n)


# --- the news layer (slice 7) -----------------------------------------------------------------


def news_cycle(now: datetime, *, http=None, api=None, sleep=time.sleep, resolver=None) -> Counter:
    """One pass of the news worker: discovery, article fetches, then extraction. Each
    source and article commits on its own, so one failure doesn't undo the rest."""
    counts: Counter = Counter()
    kw = {"resolver": resolver} if resolver else {}
    pacer = news.Pacer(sleep)
    if settings().fetch_sources:
        client = http or news_fetch.client()
        try:
            with session_scope() as session:
                ids = [s.id for s in news.due_sources(session, now)]
            for source_id in ids:
                with session_scope() as session:
                    source = session.get(m.NewsSource, source_id)
                    result = news.discover(session, source, client, now, pacer=pacer, **kw)
                counts["discovery_failed" if "error" in result else "discovered"] += 1
            with session_scope() as session:
                ids = [a.id for a in news.due_articles(session, now)]
            for article_id in ids:
                with session_scope() as session:
                    art = session.get(m.NewsArticle, article_id)
                    counts[
                        f"fetch:{news.fetch_article(session, art, client, now, pacer=pacer, **kw)}"
                    ] += 1
        finally:
            if http is None:
                client.close()
    with session_scope() as session:
        for key, n in news.extract_pending(session, now, api=api, sleep=sleep).items():
            counts[f"extract:{key}"] = n
    return counts


@periodic("*/5 * * * *", queue="news", name="news_tick", lock="news")
def news_tick(timestamp: int) -> None:
    if not settings().news_enabled:
        return
    counts = news_cycle(datetime.now(UTC))
    if counts:
        log.info("news: %s", counts)


@app.task(queue="news", name="news_test_discovery", lock="news")
def news_test_discovery(source_id: int, revision: int) -> None:
    """The admin's "Test discovery": one discovery through the worker's own path (R20)."""
    with news_fetch.client() as http, session_scope() as session:
        result = news.test_discovery(session, source_id, revision, http, datetime.now(UTC))
    log.info("news test discovery for source %s: %s", source_id, result)


@app.task(queue="news", name="news_resume", lock="news")
def news_resume(source_id: int, revision: int) -> None:
    """The admin's Resume: robots.txt again, then resume if nothing changed (R20, R28)."""
    with news_fetch.client() as http, session_scope() as session:
        outcome = news.resume(session, source_id, revision, http, datetime.now(UTC))
    log.info("news resume for source %s: %s", source_id, outcome)
