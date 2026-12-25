"""The co-coach API the web app reads (slice 5): who you are, this week, your team's
sync, the squad picker, and settings. Everything is scoped to the signed-in user.

Two ways in for a sync:
- `POST /api/sync`, with the session cookie: the web app posts what the bookmarklet
  handed it in the URL fragment (proposal 8), or what the user pasted.
- `POST /api/import`, with the user's import token: the bookmarklet posts straight from
  scorito.com (D7: CORS for scorito.com only, rate-limited, import-only).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_serializer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.ruleset import POSITIONS
from topscout.api import deps
from topscout.api.deps import Viewer, current_user, throttle
from topscout.coach import (
    calculator,
    lineup,
    rebuild,
    round_selection,
    screenshot,
    selection,
    sync,
    teams,
)
from topscout.coach.week import history_view, lineup_view, week_view
from topscout.core import auth, jobs
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.notify import news as newsfeed
from topscout.settings import settings

router = APIRouter(prefix="/api", tags=["coach"])
SCORITO_ORIGINS = {"https://www.scorito.com", "https://scorito.com"}


def _now() -> datetime:
    return datetime.now(UTC)


# --- who you are ---------------------------------------------------------------------------


class Me(BaseModel):
    user_id: int
    email: str
    name: str | None
    is_owner: bool
    telegram_linked: bool
    telegram_prompt_dismissed: bool
    email_reminders: bool
    has_team: bool
    last_synced_at: datetime | None
    league: str | None
    invite_code: str | None = None
    reads_screenshots: bool = False  # the screenshot import, on when there is an API key


@router.get("/me", response_model=Me)
def me(user: Viewer = Depends(current_user)) -> Me:
    now = _now()
    with session_scope() as session:
        season = teams.current_season(session, now)
        team = (
            session.scalar(
                select(m.Team).where(m.Team.user_id == user.id, m.Team.season_id == season.id)
            )
            if season
            else None
        )
        has_roster = team is not None and teams.current_roster(session, team.id) is not None
        link = session.get(m.TelegramLink, user.id)
        account = session.get(m.AppUser, user.id)
        pref = session.get(m.NotificationPref, user.id)
        league = session.scalar(
            select(m.League)
            .join(m.LeagueMember, m.LeagueMember.league_id == m.League.id)
            .where(m.LeagueMember.user_id == user.id)
            .order_by(m.League.id)
            .limit(1)
        )
        return Me(
            user_id=user.id,
            email=user.email,
            name=user.display_name,
            is_owner=user.is_owner,
            telegram_linked=bool(link and link.chat_id and not link.blocked_at),
            telegram_prompt_dismissed=account.telegram_prompt_dismissed_at is not None,
            email_reminders=bool(pref and pref.email),
            has_team=has_roster,
            last_synced_at=team.last_synced_at if team else None,
            league=league.name if league else None,
            invite_code=league.invite_code if league and league.owner_user_id == user.id else None,
            reads_screenshots=bool(settings().anthropic_api_key),
        )


# --- the rules the web app validates against (it never hard-codes one) -----------------------


class Ruleset(BaseModel):
    season: str
    version: int
    content_hash: str
    squad_size: int
    positions: dict[str, int]
    max_per_club: int
    starters: int
    bench: int
    tribune: int
    formation: dict[str, tuple[int, int]]
    captain_factor: int
    super_captain_factor: int
    super_captain_rounds: list[int]
    match_of_the_week: dict[str, Any]


@router.get("/ruleset", response_model=Ruleset)
def ruleset() -> Ruleset:
    with session_scope() as session:
        season = teams.current_season(session, _now())
        if season is None:
            raise HTTPException(404, "Geen seizoen actief.")
        r = teams.ruleset_for(session, season.id)
    return Ruleset(
        season=r.season,
        version=r.version,
        content_hash=r.content_hash,
        squad_size=r.squad_size,
        positions=r.positions,
        max_per_club=r.max_per_club,
        starters=r.starters,
        bench=r.bench,
        tribune=r.tribune,
        formation=r.formation_bounds,
        captain_factor=r.captain_factor,
        super_captain_factor=r.super_captain_factor,
        super_captain_rounds=sorted(r.super_captain_rounds),
        match_of_the_week=dict(r.match_of_the_week),
    )


# --- this week -----------------------------------------------------------------------------


class FixtureLine(BaseModel):
    opponent: str
    home: bool
    kickoff_at: datetime | None
    p_start: float | None = None
    attack: float | None = None
    clean_sheet: float | None = None
    result: float | None = None


class BreakdownMatch(BaseModel):
    kickoff_at: datetime
    opponent: str
    home: bool
    role: str  # S (started), I (came on), - (didn't play)
    weight: float


class BreakdownPriorSeason(BaseModel):
    matches: int
    starts: float
    subs: float
    weight: float


class BreakdownPrice(BaseModel):
    start: float
    sub: float
    k: float


class BreakdownWeighted(BaseModel):
    starts: float
    subs: float
    total: float


class BreakdownPart(BaseModel):
    part: str  # attack | clean_sheet | conceded | result | base
    own: float | None
    prior: float
    blended: float
    factor: float
    value: float


class BreakdownPoints(BaseModel):
    n: float
    parts: list[BreakdownPart]


class BreakdownSituation(BaseModel):
    raw_start: float  # before the fitted situation factors
    raw_sub: float
    labels: list[str]


class Breakdown(BaseModel):
    """How the expected points were built (coach/explain.py)."""

    start_chance: float
    sub_chance: float
    base_start: float
    base_sub: float
    pts_start: float
    pts_sub: float
    range: list[float]  # [10th, 90th percentile]
    decay: float
    matches: list[BreakdownMatch]
    prior_season: BreakdownPriorSeason | None
    price_prior: BreakdownPrice
    weighted: BreakdownWeighted
    rate_k: float
    per_start: BreakdownPoints
    per_sub: BreakdownPoints
    situation: BreakdownSituation | None = None


class LineupNote(BaseModel):
    """What a club's lineup said about him for one of his matches, as the model used it."""

    kind: str  # confirmed | predicted
    role: str  # starting | bench | absent


class PlayerLine(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    role: str | None = None  # xi | bench | tribune
    captain: bool = False
    xp: float | None = None
    p_start: float | None = None
    vs_normal: float | None = None  # points if he starts in this match against his normal one
    availability: str | None = None
    lineup_notes: list[LineupNote] = Field(default_factory=list)  # one per match with a lineup
    on_market: bool = True
    fixtures: list[FixtureLine] = Field(default_factory=list)
    breakdown: Breakdown | None = None


class Prediction(BaseModel):
    home_club: str
    away_club: str
    kickoff_at: datetime | None
    home: int
    away: int
    p_outcome: float | None = None
    p_exact: float | None = None
    expected_points: float | None = None


class SwapAvailability(BaseModel):
    status: str  # out | doubtful
    reason: str | None
    expected_return: date | None


class SwapPlayer(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    availability: SwapAvailability | None = None


class Swap(BaseModel):
    round: int
    out: SwapPlayer
    in_: SwapPlayer = Field(alias="in")


class TransferOption(BaseModel):
    gain_points: float
    exact: bool
    swaps: list[Swap]


class TransferOut(BaseModel):
    count: int  # golden subs this half
    subs_left: int
    subs_used_known: bool
    bonus: int
    exact: bool  # whether "keep" is proven, when there are no options
    recomputing: bool = False  # solved for another count of subs used: re-solve queued
    options: list[TransferOption]  # best first; empty: keep the bonuses


class RecommendationOut(BaseModel):
    id: int
    status: str
    created_at: datetime
    checked_at: datetime
    data_as_of: datetime | None
    expected_points: float | None
    captain_factor: int | None
    changed_since_seen: bool
    players: list[PlayerLine]
    prediction: Prediction | None
    transfer: TransferOut | None = None


class Score(BaseModel):
    home: int = Field(ge=0, le=20)
    away: int = Field(ge=0, le=20)


class Difference(BaseModel):
    """A player whose role or captaincy differs between the entry and the advice."""

    player_id: int
    name: str
    club: str | None
    position: str
    role: str  # xi | bench | tribune, as entered
    captain: bool
    advice_role: str
    advice_captain: bool
    points: float | None = None  # what he counted as entered; None while still to play
    advice_points: float | None = None  # what he counted in the advice
    expected: float | None = None  # his expected points as entered (a round still to play)
    advice_expected: float | None = None  # and in the advice


class PredictionDifference(BaseModel):
    mine: Score | None
    advice: Score | None
    expected: float | None = None  # expected points of your prediction (a round still to play)
    advice_expected: float | None = None


class ExpectedTotals(BaseModel):
    """Both lineups' expected points this round, prediction included."""

    mine: float
    advice: float


class Comparison(BaseModel):
    same: bool  # lineup, captain and prediction all as the advice: "advies gebruikt"
    players: list[Difference]
    prediction: PredictionDifference | None
    expected: ExpectedTotals | None = None  # a round still to play


class SelectionOut(BaseModel):
    status: str
    source: str | None  # sync | manual
    submitted_at: datetime | None
    locked_at: datetime | None
    updated_at: datetime | None = None
    roles_known: bool
    players: list[PlayerLine]
    prediction: dict[str, int] | None
    matches_recommendation: bool | None
    differences: Comparison | None = None
    advice_changed: bool = False  # entered by hand, then the advice changed


class AvailabilityOut(BaseModel):
    player_id: int
    name: str
    club: str | None = None
    status: str
    reason: str | None
    expected_return: str | None
    changed_at: datetime


class PastAdvicePlayer(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    role: str  # xi | bench
    captain: bool
    points: float | None  # what he counted; None while his club still has to play


class PastAdvice(BaseModel):
    players: list[PastAdvicePlayer]
    prediction: Prediction | None
    score: list[int] | None  # the match of the week's score: final, or so far while live
    live: bool = False  # the score is so far, not final
    prediction_points: int | None = None  # on that score: so far while live


class RoundResult(BaseModel):
    round: int
    status: str
    done: bool  # every match played (or definitive), whatever the selection's status
    unconfirmed: bool
    points_actual: float | None
    prediction_points: int | None
    recommended_points: float | None
    recommended_prediction_points: int | None
    advice: PastAdvice | None = None
    entered: bool = False  # a lineup is known (entered by hand or synced)
    source: str | None = None  # sync | manual
    prediction_points_live: int | None = None  # the entered prediction, on the score so far
    differences: Comparison | None = None  # the entry against the advice, with points


class NewsClaimLine(BaseModel):
    id: int
    source: str
    trusted: bool  # no "gerucht" label
    kind: str  # availability | role
    value: str  # out | doubtful | available | start | bench | not_in_squad
    reason: str | None
    quote: str
    url: str
    at: datetime
    withdrawn_at: datetime | None
    mark: str | None  # right | wrong against the confirmed lineup; None: no mark


class NewsHistoryLine(BaseModel):
    source: str
    kind: str
    value: str
    reason: str | None
    at: datetime


class NewsBlock(BaseModel):
    player_id: int
    name: str
    club: str | None
    fixture_id: int
    opponent: str
    home: bool
    kickoff_at: datetime
    # The confirmed lineup's verdict (core.lineups): starting | bench | absent | not_starting;
    # None before.
    confirmed: str | None
    clash: bool
    claims: list[NewsClaimLine]
    history: list[NewsHistoryLine]


class NewsGroup(BaseModel):
    round: int
    ongoing: bool  # "Speelronde N · nog te spelen"
    blocks: list[NewsBlock]


class NewsFeed(BaseModel):
    """Opstellingsnieuws (slice 7): reports from the media, never in the advice."""

    checked_at: datetime | None  # "bronnen bekeken om"
    stale: bool  # "Niet alle bronnen bijgewerkt sinds …"
    counts: dict[str, int]  # player id -> current reports ("2 berichten ↓")
    groups: list[NewsGroup]


# --- the weekly rebuild (slice 8, round mode; docs/designs/weekly-draft.md) ------------------


class RebuildPlayer(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    price: int | None = None


class RebuildRisen(RebuildPlayer):
    old_price: int
    new_price: int


class RebuildBase(BaseModel):
    round: int | None  # "je 18 van ronde 17"
    known: bool  # False: no 18 known, every place is a buy
    corrected: bool  # "aanpassen" replaced it
    emptied: bool = False  # the half's first free round: Scorito emptied every team (W22)
    risen: list[RebuildRisen]  # dropped by Scorito after a price rise (R12, W23)


class RebuildReason(BaseModel):
    kind: str  # departed | availability | choice | gain | buy | risen
    text: str | None
    status: str | None = None  # out | doubtful (availability)


class RebuildChange(BaseModel):
    out: RebuildPlayer | None
    in_: RebuildPlayer | None = Field(alias="in")
    dropped: RebuildPlayer | None = None  # a koop row's player Scorito dropped
    again: bool = False  # the player bought was in your 18 of the last round ("weer", W22)
    net: int
    reason: RebuildReason


class RebuildChoice(BaseModel):
    player: RebuildPlayer
    choice: str  # lock | block
    round: int | None  # set in this round ("uit ronde 17")
    hand_pick_for: int | None = None


class RebuildAvailability(BaseModel):
    status: str
    reason: str | None
    expected_return: str | None


class RebuildShirt(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    role: str | None
    captain: bool
    xp: float
    price: int
    p_start: float | None = None
    vs_normal: float | None = None
    fixtures: list[FixtureLine] = Field(default_factory=list)
    availability: RebuildAvailability | None = None
    choice: str | None = None
    in_base: bool
    departed: bool = False


class RebuildSummary(BaseModel):
    changes: int
    gain: int | None  # expected points against the base 18
    expected: float
    cost: int
    budget: int


class RebuildStep(BaseModel):
    out: RebuildPlayer | None
    in_: RebuildPlayer = Field(alias="in")
    net: int
    done: bool
    money_after: int | None
    fits_now: bool  # False: only after a cheaper step (amber)
    reason: RebuildReason | None = None


class RebuildChecklist(BaseModel):
    money_start: int
    steps: list[RebuildStep]
    done: int
    total: int
    extra: dict[str, bool]  # lineup, captain, prediction


class RebuildAdopted(BaseModel):
    at: str | None
    squad: list[int]


class RebuildBanner(BaseModel):
    at: datetime | None
    reason: str
    changes: list[RebuildChange]
    gain: int
    squad: list[int]


class RebuildBroken(BaseModel):
    message: str
    players: list[int]


class Rebuild(BaseModel):
    round: int
    last_free_round: int
    deadline_at: datetime | None
    state: str  # ready | before_prices | no_projections
    message: str | None = None
    budget: int
    revision: int
    stale: bool = False  # the last good draft, "niet bijgewerkt"
    broken: list[RebuildBroken] = []
    base: RebuildBase | None = None
    choices: list[RebuildChoice] = []
    notes: list[str] = []
    lineup_cleared: bool = False
    players: list[RebuildShirt] = []
    summary: RebuildSummary | None = None
    changes: list[RebuildChange] = []
    checklist: RebuildChecklist | None = None
    adopted: RebuildAdopted | None = None
    banner: RebuildBanner | None = None
    prediction: Prediction | None = None  # the Wedstrijd van de week (W27)


class SquadLocks(BaseModel):
    """This round's deadline locks the squad for these rounds."""

    first_round: int
    last_round: int


class Week(BaseModel):
    round: int | None
    deadline_at: datetime | None
    deadline_moved_from: datetime | None
    captain_factor: int | None
    has_team: bool
    last_synced_at: datetime | None
    squad_updated_at: datetime | None
    recommendation: RecommendationOut | None
    selection: SelectionOut | None
    availability: list[AvailabilityOut]
    last_round: RoundResult | None
    # Only while the news layer is open to this user; otherwise the key is absent, so the
    # payload is exactly what it was before slice 7 (R22).
    news: NewsFeed | None = None
    # Only in a free round (slice 8, W14); otherwise absent, as before (R7).
    rebuild: Rebuild | None = None
    # Only before the deadline that locks the squad (round 22 in 2026-27); otherwise absent.
    squad_locks: SquadLocks | None = None

    @model_serializer(mode="wrap")
    def _without_news(self, handler):
        data = handler(self)
        if self.news is None:
            data.pop("news", None)
        if self.rebuild is None:
            data.pop("rebuild", None)
        if self.squad_locks is None:
            data.pop("squad_locks", None)
        return data


@router.get("/week", response_model=Week)
def week(user: Viewer = Depends(current_user)) -> Week:
    with session_scope() as session:
        return Week(**week_view(session, user.id, _now()))


class Seen(BaseModel):
    recommendation_id: int


@router.post("/week/seen", status_code=204)
def seen(body: Seen, user: Viewer = Depends(current_user)) -> Response:
    with session_scope() as session:
        rec = session.get(m.Recommendation, body.recommendation_id)
        if rec is None or rec.user_id != user.id:
            raise HTTPException(404, "Onbekend advies.")
        team = session.get(m.Team, rec.team_id)
        rnd = session.get(m.Round, rec.round_id)
        round_selection.seen(session, team, rnd, rec, _now())
    return Response(status_code=204)


# --- what you fielded (owner, 2026-10-26) -----------------------------------------------------


class LineupPlayer(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    role: str | None  # as entered, else as advised
    captain: bool
    advice_role: str | None
    advice_captain: bool
    xp: float | None = None
    p_start: float | None = None
    vs_normal: float | None = None  # points if he starts in this match against his normal one
    fixtures: list[FixtureLine] = Field(default_factory=list)


class MatchOfTheWeek(BaseModel):
    home_club: str
    away_club: str
    kickoff_at: datetime | None


class Lineup(BaseModel):
    round: int
    deadline_at: datetime
    deadline_passed: bool
    entered: bool
    source: str | None
    updated_at: datetime | None
    has_advice: bool
    players: list[LineupPlayer]
    prediction: Score | None
    advice_prediction: Score | None
    match: MatchOfTheWeek | None
    differences: Comparison | None


class LineupIn(BaseModel):
    xi: list[int]
    bench: list[int]
    captain_player_id: int
    prediction: Score | None = None


class HistoryRound(BaseModel):
    round: int
    done: bool
    entered: bool
    has_advice: bool  # without one (before you had a team) there is nothing to enter from
    source: str | None
    unconfirmed: bool
    same_as_advice: bool | None
    points: float | None  # lineup + prediction, as entered
    advice_points: float | None
    differences: Comparison | None


class History(BaseModel):
    season: str
    rounds: list[HistoryRound]  # newest first
    compared: int  # finished rounds with both scores: the season comparison's rounds
    advice_used: int
    points: float | None
    advice_points: float | None


def _round(session: Session, user_id: int, number: int) -> tuple[m.Team, m.Round]:
    found = lineup.round_of(session, user_id, number, _now())
    if found is None:
        raise HTTPException(404, "Deze ronde kun je (nog) niet invullen.")
    return found


@router.get("/rounds", response_model=History)
def rounds(user: Viewer = Depends(current_user)) -> History:
    with session_scope() as session:
        season = teams.current_season(session, _now())
        team = season and session.scalar(
            select(m.Team).where(m.Team.user_id == user.id, m.Team.season_id == season.id)
        )
        if not team:
            raise HTTPException(404, "Geen team dit seizoen.")
        return History(**history_view(session, team, _now()))


@router.get("/rounds/{number}/lineup", response_model=Lineup)
def get_lineup(number: int, user: Viewer = Depends(current_user)) -> Lineup:
    with session_scope() as session:
        team, rnd = _round(session, user.id, number)
        return Lineup(**lineup_view(session, team, rnd, _now()))


@router.put("/rounds/{number}/lineup", response_model=Lineup)
def put_lineup(number: int, body: LineupIn, user: Viewer = Depends(current_user)) -> Lineup:
    with session_scope() as session:  # an error rolls back
        team, rnd = _round(session, user.id, number)
        pred = body.prediction.model_dump() if body.prediction else None
        try:
            lineup.save(
                session, team, rnd, body.xi, body.bench, body.captain_player_id, pred, _now()
            )
        except lineup.LineupError as exc:
            raise HTTPException(422, str(exc)) from None
        return Lineup(**lineup_view(session, team, rnd, _now()))


@router.post("/rounds/{number}/lineup/advice", response_model=Lineup)
def use_advice(number: int, user: Viewer = Depends(current_user)) -> Lineup:
    with session_scope() as session:
        team, rnd = _round(session, user.id, number)
        try:
            lineup.use_advice(session, team, rnd, _now())
        except lineup.LineupError as exc:
            raise HTTPException(422, str(exc)) from None
        return Lineup(**lineup_view(session, team, rnd, _now()))


@router.delete("/rounds/{number}/lineup", status_code=204)
def clear_lineup(number: int, user: Viewer = Depends(current_user)) -> Response:
    with session_scope() as session:
        team, rnd = _round(session, user.id, number)
        lineup.clear(session, team, rnd, _now())
    return Response(status_code=204)


# --- sync ----------------------------------------------------------------------------------


class SyncIn(BaseModel):
    payload: dict[str, Any]
    via: Literal["bookmarklet", "paste"] = "bookmarklet"


class SyncOut(BaseModel):
    round: int
    status: str
    duplicate: bool
    roster_created: bool
    roles_known: bool
    notes: list[str]


def _apply_sync(user_id: int, payload: dict[str, Any], via: str) -> SyncOut:
    if len(json.dumps(payload)) > sync.MAX_BYTES:
        raise HTTPException(413, "Te groot.")
    now = _now()
    error = None
    with session_scope() as session:
        try:
            result = sync.apply(session, user_id, payload, via, now)  # queues a re-solve
        except sync.SyncError as exc:  # the upload stays recorded with its error
            error = str(exc)
    if error:
        raise HTTPException(422, error)
    return SyncOut(**{k: v for k, v in result.as_dict().items() if k != "sync_id"})


@router.post("/sync", response_model=SyncOut, dependencies=[Depends(throttle)])
def sync_team(body: SyncIn, user: Viewer = Depends(current_user)) -> SyncOut:
    return _apply_sync(user.id, body.payload, body.via)


def _cors(request: Request, response: Response) -> None:
    origin = request.headers.get("origin")
    if origin in SCORITO_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"


@router.options("/import", include_in_schema=False)
def import_preflight(request: Request) -> Response:
    response = Response(status_code=204)
    if request.headers.get("origin") in SCORITO_ORIGINS:
        _cors(request, response)
        response.headers["Access-Control-Allow-Methods"] = "POST"
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        response.headers["Access-Control-Max-Age"] = "600"
    return response


@router.post("/import", response_model=SyncOut, dependencies=[Depends(throttle)])
def import_team(
    body: dict[str, Any],
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
) -> SyncOut:
    """The direct-POST bookmarklet: import-only, per-user token (D7)."""
    origin = request.headers.get("origin")
    if origin and origin not in SCORITO_ORIGINS:
        raise HTTPException(403, "origin not allowed")
    token = (
        authorization[7:].strip()
        if authorization and authorization[:7].lower() == "bearer "
        else None
    )
    with session_scope() as session:
        user = auth.import_user(session, token)
        user_id = user.id if user else None
    if user_id is None:
        raise HTTPException(401, "Ongeldige of ingetrokken importsleutel.")
    _cors(request, response)
    return _apply_sync(user_id, body, "post")


# --- the squad picker ----------------------------------------------------------------------


class MarketPlayer(BaseModel):
    player_id: int
    name: str
    club: str
    club_name: str = ""
    position: str
    price: int


@router.get("/players", response_model=list[MarketPlayer])
def players(
    q: str = "", position: str | None = None, user: Viewer = Depends(current_user)
) -> list[MarketPlayer]:
    now = _now()
    with session_scope() as session:
        season = teams.current_season(session, now)
        if season is None:
            return []
        ML = m.MarketListing
        stmt = (
            select(
                ML.player_id, m.Player.name, m.Club.short_name, m.Club.name, ML.position, ML.price
            )
            .join(m.Player, m.Player.id == ML.player_id)
            .join(m.Club, m.Club.id == ML.club_id)
            .where(
                ML.season_id == season.id,
                ML.valid_from <= now,
                (ML.valid_to.is_(None)) | (ML.valid_to > now),
            )
            .order_by(ML.price.desc(), m.Player.name)
        )
        if q.strip():
            like = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                func.lower(m.Player.name).like(like) | func.lower(m.Club.short_name).like(like)
            )
        if position in POSITIONS:
            stmt = stmt.where(ML.position == position)
        return [MarketPlayer(player_id=r[0], name=r[1], club=r[2], club_name=r[3],
                             position=r[4], price=r[5])
                for r in session.execute(stmt)]  # fmt: skip


class SquadIn(BaseModel):
    player_ids: list[int] = Field(max_length=30)
    # "aanpassen" on the weekly rebuild: these 18 also become the base it counts from (R3).
    rebuild_base: bool = False


@router.post("/team/squad", response_model=Week)
def set_squad(body: SquadIn, user: Viewer = Depends(current_user)) -> Week:
    now = _now()
    try:
        with session_scope() as session:
            roster, _ = selection.set_squad(session, user.id, body.player_ids, now)
            if body.rebuild_base and (opened := rebuild.open_round(session, now)):
                team = session.get(m.Team, roster.team_id)
                ctx = _rb(lambda: rebuild.context(session, team, opened[0], now))
                rebuild.set_base(ctx, roster.id)
            return Week(**week_view(session, user.id, now))
    except sync.SyncError as exc:
        raise HTTPException(422, str(exc)) from exc


# --- the weekly rebuild's writes and taps ---------------------------------------------------


def _rb(fn):
    try:
        return fn()
    except rebuild.Stale as exc:
        raise HTTPException(409, {"message": exc.message, "code": "stale"}) from exc
    except rebuild.Refused as exc:
        raise HTTPException(409, str(exc)) from exc


def _rebuild_ctx(session: Session, user_id: int, now: datetime) -> rebuild.Ctx:
    opened = rebuild.open_round(session, now)
    if opened is None:
        raise HTTPException(409, "Nu geen vrije wissels.")
    rnd, _ = opened
    team = session.scalar(
        select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == rnd.season_id)
    )
    if team is None:
        raise HTTPException(409, "Kies eerst je 18 spelers.")
    return _rb(lambda: rebuild.context(session, team, rnd, now))


def _rebuild_out(session: Session, ctx: rebuild.Ctx, now: datetime) -> Rebuild:
    session.flush()
    return Rebuild(**rebuild.view(session, ctx.team, ctx.rnd, now))


@router.get("/rebuild", response_model=Rebuild)
def get_rebuild(user: Viewer = Depends(current_user)) -> Rebuild:
    now = _now()
    with session_scope() as session:
        opened = rebuild.open_round(session, now)
        if opened is None:
            raise HTTPException(409, "Nu geen vrije wissels.")
        team = session.scalar(
            select(m.Team).where(m.Team.user_id == user.id, m.Team.season_id == opened[0].season_id)
        )
        if team is None:
            raise HTTPException(409, "Kies eerst je 18 spelers.")
        return Rebuild(**rebuild.view(session, team, opened[0], now))


class ChoiceIn(BaseModel):
    player_id: int
    choice: Literal["lock", "free", "block"]
    revision: int


@router.post("/rebuild/choice", response_model=Rebuild)
def rebuild_choice(body: ChoiceIn, user: Viewer = Depends(current_user)) -> Rebuild:
    """Altijd kiezen · Vrij · Nooit kiezen (W7, W18)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        _rb(lambda: rebuild.set_choice(ctx, body.player_id, body.choice, body.revision))
        return _rebuild_out(session, ctx, now)


class PickIn(BaseModel):
    tapped: int
    pick: int
    revision: int


@router.post("/rebuild/pick", response_model=Rebuild)
def rebuild_pick(body: PickIn, user: Viewer = Depends(current_user)) -> Rebuild:
    """ "Zelf een ander kiezen": the pick in, the tapped player out (W20, R5)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        _rb(lambda: rebuild.hand_pick(ctx, body.tapped, body.pick, body.revision))
        return _rebuild_out(session, ctx, now)


class TickIn(BaseModel):
    out: int | None
    in_: int = Field(alias="in")
    done: bool
    revision: int


@router.post("/rebuild/tick", response_model=Rebuild)
def rebuild_tick(body: TickIn, user: Viewer = Depends(current_user)) -> Rebuild:
    """A change done in Scorito (W5, R9)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        _rb(lambda: rebuild.tick(ctx, body.out, body.in_, body.done, body.revision))
        return _rebuild_out(session, ctx, now)


class StepIn(BaseModel):
    name: Literal["lineup", "captain", "prediction"]
    done: bool
    revision: int


@router.post("/rebuild/step", response_model=Rebuild)
def rebuild_step(body: StepIn, user: Viewer = Depends(current_user)) -> Rebuild:
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        _rb(lambda: rebuild.step(ctx, body.name, body.done, body.revision))
        return _rebuild_out(session, ctx, now)


class AdoptIn(BaseModel):
    revision: int
    squad: list[int] = Field(max_length=18)


@router.post("/rebuild/adopt", response_model=Week)
def rebuild_adopt(body: AdoptIn, user: Viewer = Depends(current_user)) -> Week:
    """ "Alles overnemen" / "Gebruiken" (W6, W9): the shown 18 becomes your squad."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        _rb(lambda: rebuild.adopt(ctx, body.revision, body.squad, _now))
        session.flush()
        return Week(**week_view(session, user.id, _now()))


class RebuildSwapOption(RebuildPlayer):
    xp: float
    fits: bool
    why_not: str | None = None  # "past niet in het budget", "al 4 van AJA"


@router.get("/rebuild/swap", response_model=list[RebuildSwapOption])
def rebuild_swap_options(out: int, user: Viewer = Depends(current_user)) -> list[RebuildSwapOption]:
    """Je 18 wijzigen: who can come in for this player (Erin, W26)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        return [RebuildSwapOption(**o) for o in _rb(lambda: rebuild.swap_options(ctx, out))]


class SwapIn(BaseModel):
    out: int
    in_: int = Field(alias="in")
    revision: int


@router.post("/rebuild/swap", response_model=Week)
def rebuild_swap(body: SwapIn, user: Viewer = Depends(current_user)) -> Week:
    """Je 18 wijzigen: one out, one in, as done in Scorito (W26)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        _rb(lambda: rebuild.swap(ctx, body.out, body.in_, body.revision, _now))
        session.flush()
        return Week(**week_view(session, user.id, _now()))


class RebuildSwapPlayer(RebuildPlayer):
    coming: bool  # comes in with this choice (else he goes out)


class RebuildCostSide(BaseModel):
    status: str  # ok | impossible | time_limit
    points: int | None
    swap: list[RebuildSwapPlayer]


class RebuildCost(BaseModel):
    player: int
    in_free: bool  # in the best 18 without his own choice
    include: RebuildCostSide  # Altijd kiezen
    exclude: RebuildCostSide  # Nooit kiezen


@router.get("/rebuild/cost", response_model=RebuildCost)
def rebuild_cost(player: int, user: Viewer = Depends(current_user)) -> RebuildCost:
    """What Altijd and Nooit kiezen cost for this player, on tap (R8)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        return RebuildCost(**_rb(lambda: rebuild.cost(ctx, player)))


class RebuildCandidate(RebuildPlayer):
    points: int | None  # expected points less than the best 18


@router.get("/rebuild/candidates", response_model=list[RebuildCandidate])
def rebuild_candidates(player: int, user: Viewer = Depends(current_user)) -> list[RebuildCandidate]:
    """ "Zelf een ander kiezen": five replacements with their exact cost (R5, R8)."""
    now = _now()
    with session_scope() as session:
        ctx = _rebuild_ctx(session, user.id, now)
        return [RebuildCandidate(**c) for c in _rb(lambda: rebuild.candidates(ctx, player))]


# --- your team from Scorito screenshots (owner, 2026-11-02) ----------------------------------


class ScreenshotImage(BaseModel):
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    data: str = Field(max_length=4_000_000)  # base64; the web app scales them down first


class ScreenshotIn(BaseModel):
    images: list[ScreenshotImage] = Field(min_length=1, max_length=3)


class ReadPlayer(BaseModel):
    name: str  # as read
    position: str
    club: str
    section: Literal["basis", "bank", "tribune"]
    captain: bool
    status: Literal["ok", "ambiguous", "missing"]
    player: MarketPlayer | None
    candidates: list[MarketPlayer]


class ScreenshotOut(BaseModel):
    round: int | None  # as read; often not on them
    players: list[ReadPlayer]


def _market_player(c: screenshot.Candidate) -> MarketPlayer:
    return MarketPlayer(player_id=c.player_id, name=c.name, club=c.club, club_name=c.club_name,
                        position=c.position, price=c.price)  # fmt: skip


@router.post("/team/screenshot", response_model=ScreenshotOut)
def read_screenshots(body: ScreenshotIn, user: Viewer = Depends(current_user)) -> ScreenshotOut:
    """Reads the team; saves nothing (the squad is saved with /team/squad, a round's lineup
    by its editor). The images are not kept."""
    key = settings().anthropic_api_key
    if not key:
        raise HTTPException(503, "Screenshots lezen staat uit.")
    wait = deps.screenshot_reads.take(str(user.id))
    if wait:
        raise HTTPException(
            429, f"Je liet net al een paar keer screenshots lezen. Probeer het over "
            f"{max(1, round(wait / 60))} minuten opnieuw.",
            headers={"Retry-After": str(max(1, round(wait)))},
        )  # fmt: skip
    images = [(i.media_type, i.data) for i in body.images]
    try:
        got = screenshot.read(screenshot.client(key), settings().screenshot_model, images)
        with session_scope() as session:
            result = screenshot.match(session, got, _now())
    except screenshot.ReadError as exc:
        raise HTTPException(422, str(exc)) from None
    return ScreenshotOut(
        round=result.round,
        players=[
            ReadPlayer(
                name=x.name, position=x.position, club=x.club, section=x.section,
                captain=x.captain, status=x.status,
                player=_market_player(x.player) if x.player else None,
                candidates=[_market_player(c) for c in x.candidates],
            )
            for x in result.matches
        ],
    )  # fmt: skip


class GoldenSubsIn(BaseModel):
    used: int = Field(ge=0)


@router.put("/team/golden-subs", response_model=Week)
def set_golden_subs(body: GoldenSubsIn, user: Viewer = Depends(current_user)) -> Week:
    """How many golden subs the user used this half (each one forfeits its bonus). The
    advice re-solves for the subs left."""
    now = _now()
    with session_scope() as session:
        rnd = teams.next_round(session, now)
        team = (
            session.scalar(
                select(m.Team).where(m.Team.user_id == user.id, m.Team.season_id == rnd.season_id)
            )
            if rnd
            else None
        )
        if team is None:
            raise HTTPException(404, "Geen team voor deze speelronde.")
        try:
            teams.say_golden_subs_used(session, team, body.used, rnd)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        session.flush()
        return Week(**week_view(session, user.id, now))


# --- the golden-sub calculator ("Wissel doorrekenen", docs/web.md) ---------------------------


class CalcPlayer(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    price: int | None
    points: float | None  # next round to the end of the half, with the guessed returns
    availability: SwapAvailability | None = None


class CalcSwap(BaseModel):
    round: int
    out: int
    in_: int = Field(alias="in")


class CalcPlan(BaseModel):
    kind: Literal["advice", "search"]
    rank: int
    gain_points: float
    swaps: list[CalcSwap]
    loadable: bool  # every swap in the next round
    fresh: bool = True  # a search made for these guesses (else greyed: search again)


class CalcInjured(BaseModel):
    player_id: int
    guessed: bool
    back: int | None  # with `guessed`: back in this round; None = out to the end


class CalcSearch(BaseModel):
    status: Literal["queued", "done", "failed"]
    fresh: bool


class GoldenSubPlan(BaseModel):
    round: int
    horizon: list[int]
    count: int
    subs_left: int
    subs_used_known: bool
    bonus: int
    data_as_of: datetime
    outs: list[int]
    ins: list[int]
    open: dict[str, int]  # places the outs opened that no in fills yet, by position
    complete: bool
    issues: list[str]
    keep_points: float  # lineup points plus the bonus of every unused sub
    plan_points: float | None
    gain_points: float | None
    squad: list[int]
    injured: list[CalcInjured]
    compare: list[CalcPlan]
    search: CalcSearch | None
    players: list[CalcPlayer]


class PlanIn(BaseModel):
    outs: list[int] = Field(default_factory=list, max_length=5)
    ins: list[int] = Field(default_factory=list, max_length=5)
    returns: dict[int, int | None] = Field(default_factory=dict)  # player -> back in round


class CandidatesIn(PlanIn):
    position: Literal["GK", "DEF", "MID", "FWD"]
    q: str = Field("", max_length=40)


class Candidate(BaseModel):
    player_id: int
    name: str
    club: str | None
    position: str
    price: int
    points: float
    reason: str | None  # why he breaks the budget or club limit with the rest of the plan


class SearchIn(BaseModel):
    returns: dict[int, int | None]


def _calc(fn):
    try:
        return fn()
    except calculator.NotAvailable as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/team/golden-subs/plan", response_model=GoldenSubPlan)
def golden_sub_plan(body: PlanIn, user: Viewer = Depends(current_user)) -> GoldenSubPlan:
    """A golden-sub plan scored against keeping the bonuses, with the user's own guesses
    at injured players' returns (this calculation only)."""
    with session_scope() as session:
        return GoldenSubPlan(**_calc(lambda: calculator.evaluate(
            session, user.id, _now(), body.outs, body.ins, body.returns
        )))  # fmt: skip


@router.post("/team/golden-subs/candidates", response_model=list[Candidate])
def golden_sub_candidates(
    body: CandidatesIn, user: Viewer = Depends(current_user)
) -> list[Candidate]:
    with session_scope() as session:
        rows = _calc(lambda: calculator.candidates(
            session, user.id, _now(), body.outs, body.ins, body.returns, body.position, body.q
        ))  # fmt: skip
        return [Candidate(**r) for r in rows]


@router.post("/team/golden-subs/search", response_model=CalcSearch)
def golden_sub_search(body: SearchIn, user: Viewer = Depends(current_user)) -> CalcSearch:
    """Queue the advice's own solve on these guesses (one per user, kept for a day)."""
    with session_scope() as session:
        try:
            search = _calc(lambda: calculator.start_search(session, user.id, _now(), body.returns))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        args = {"search_id": search.id}
        if search.status == "queued" and not jobs.queued(session, "golden_sub_search", args):
            jobs.defer(session, "solve", "golden_sub_search", args, lock=f"team-{search.team_id}")
        return CalcSearch(status=search.status, fresh=True)


class DoneIn(BaseModel):
    outs: list[int] = Field(max_length=5)
    ins: list[int] = Field(max_length=5)


@router.post("/team/golden-subs/done", response_model=Week)
def golden_sub_done(body: DoneIn, user: Viewer = Depends(current_user)) -> Week:
    """ "Ik heb dit gedaan" (owner, 2026-10-17): the golden subs made in Scorito become the
    squad, and count as used. A later sync still wins."""
    now = _now()
    with session_scope() as session:
        try:
            _calc(lambda: calculator.record(session, user.id, now, body.outs, body.ins))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Week(**week_view(session, user.id, now))


# --- settings ------------------------------------------------------------------------------


class Prefs(BaseModel):
    nudge: bool = True
    final_call: bool = True
    availability: bool = True
    deadline_moves: bool = True
    captain: bool = True
    # The captain early warning from trusted news sources (slice 7).
    captain_news: bool = True
    # The advice you were sent changed before the deadline (2026-11-21).
    advice_changes: bool = True
    email: bool = False  # the messages above by email too (Telegram: once linked)


class SettingsOut(BaseModel):
    telegram_linked: bool
    telegram_username: str | None
    telegram_bot: str | None
    has_import_token: bool
    prefs: Prefs
    # Whether this user sees the news layer (TOPSCOUT_NEWS_ENABLED and _FEED), so the
    # early warning's switch shows only then.
    news: bool = False


@router.get("/settings", response_model=SettingsOut)
def get_settings(user: Viewer = Depends(current_user)) -> SettingsOut:
    with session_scope() as session:
        return _settings(session, user.id)


def _settings(session: Session, user_id: int) -> SettingsOut:
    link = session.get(m.TelegramLink, user_id)
    pref = session.get(m.NotificationPref, user_id)
    return SettingsOut(
        telegram_linked=bool(link and link.chat_id and not link.blocked_at),
        telegram_username=link.username if link else None,
        telegram_bot=settings().telegram_bot_username or None,
        has_import_token=auth.has_import_token(session, session.get(m.AppUser, user_id)),
        # No row yet: every switch at its default (the row is made on the first change).
        prefs=Prefs.model_validate(pref, from_attributes=True) if pref else Prefs(),
        news=newsfeed.visible_to(session, user_id),
    )


@router.put("/settings/prefs", response_model=SettingsOut)
def set_prefs(body: Prefs, user: Viewer = Depends(current_user)) -> SettingsOut:
    with session_scope() as session:
        pref = session.get(m.NotificationPref, user.id)
        if pref is None:
            pref = m.NotificationPref(user_id=user.id)
            session.add(pref)
        for key, value in body.model_dump().items():
            setattr(pref, key, value)
        session.flush()
        return _settings(session, user.id)


class NewToken(BaseModel):
    token: str


@router.post("/settings/import-token", response_model=NewToken)
def new_import_token(user: Viewer = Depends(current_user)) -> NewToken:
    """A new import token (the old one stops working). Shown once."""
    with session_scope() as session:
        return NewToken(token=auth.rotate_import_token(session, session.get(m.AppUser, user.id)))


@router.delete("/settings/import-token", status_code=204)
def revoke_import_token(user: Viewer = Depends(current_user)) -> Response:
    with session_scope() as session:
        auth.revoke_import_tokens(session, session.get(m.AppUser, user.id))
    return Response(status_code=204)


class TelegramLinkOut(BaseModel):
    url: str
    expires_at: datetime


@router.post("/settings/telegram", response_model=TelegramLinkOut)
def link_telegram(user: Viewer = Depends(current_user)) -> TelegramLinkOut:
    from topscout.notify import telegram

    bot = settings().telegram_bot_username
    if not bot:
        raise HTTPException(503, "Telegram is nog niet ingesteld.")
    with session_scope() as session:
        code, expires = telegram.new_link_code(session, user.id, _now())
    return TelegramLinkOut(url=f"https://t.me/{bot}?start={code}", expires_at=expires)


@router.post("/settings/telegram/dismiss", status_code=204)
def dismiss_telegram_prompt(user: Viewer = Depends(current_user)) -> Response:
    """Hide "Koppel Telegram" on the week page; linking stays in Instellingen."""
    with session_scope() as session:
        session.get(m.AppUser, user.id).telegram_prompt_dismissed_at = _now()
    return Response(status_code=204)


@router.delete("/settings/telegram", status_code=204)
def unlink_telegram(user: Viewer = Depends(current_user)) -> Response:
    with session_scope() as session:
        link = session.get(m.TelegramLink, user.id)
        if link is not None:
            link.chat_id = None
            link.linked_at = None
    return Response(status_code=204)
