"""The claim rules (slice 7): types, quotes, names, fixtures, copies, runs, withdrawals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from topscout.core import models as m
from topscout.ingest import news, news_claims

import news_world as nw
from news_world import proposal

WED = nw.before(5, 50)  # Wednesday 2 Sep 16:00 UTC, before round 5 (Fri 18:00)
BODY = (
    "Sem Steijn traint dinsdag apart en is onzeker voor het duel met FC Twente. "
    "Hij begint vermoedelijk op de bank.\n\n"
    "Trainer Robin van Persie wil geen risico nemen.\n\n"
    "David Hancko keert terug in de selectie. Ayase Ueda staat zondag gewoon in de basis.\n\n"
    "Bij AZ is Troy Parrott geschorst voor het duel met PSV."
)


@pytest.fixture
def world(session):
    return nw.build(session)


def read(session, world, claims, *, at=WED, body=BODY, src="1908", slug="a", published=None):
    art = nw.article(session, world.sources[src], slug, discovered=at)
    raw = nw.store_version(session, art, nw.page(body, published=published), at)
    art.extractor_version = "news-v1/test"
    v = news.version_of(session, art, raw)
    counts = news_claims.apply(session, v, None, {"claims": claims}, at)
    return art, counts


def claims(session, **where):
    stmt = select(m.NewsClaim).order_by(m.NewsClaim.id)
    for k, v in where.items():
        stmt = stmt.where(getattr(m.NewsClaim, k) == v)
    return session.scalars(stmt).all()


def rejected(session):
    return session.scalars(select(m.NewsClaimRejected).order_by(m.NewsClaimRejected.id)).all()


@pytest.mark.parametrize(
    ("obs", "reason", "value", "kind"),
    [
        ("absent", "injury", "out", "availability"),
        ("absent", None, "out", "availability"),  # an absence without a reason: other
        ("uncertain", "injury", "doubtful", "availability"),
        ("fit_again", None, "available", "availability"),
        ("named_starter", None, "start", "role"),
        ("named_bench", "rotation", "bench", "role"),
        ("left_out", "rotation", "not_in_squad", "role"),
    ],
)
def test_each_observation_type_maps_to_one_value(session, world, obs, reason, value, kind):
    read(
        session,
        world,
        [proposal("Steijn", "Hij begint vermoedelijk op de bank", obs, reason=reason)],
    )
    (c,) = claims(session)
    assert (c.value, c.kind) == (value, kind)
    assert c.fixture_id == world.fixture(5, 0).id
    assert c.player_id == world.player("Sem Steijn").id
    assert c.reason == (reason or ("other" if value == "out" else None))


def test_an_absence_for_rotation_is_not_an_absence(session, world):
    read(
        session,
        world,
        [proposal("Steijn", "Hij begint vermoedelijk op de bank", "absent", reason="rotation")],
    )
    assert claims(session) == []
    assert [r.reason for r in rejected(session)] == ["unsupported_value"]


def test_the_quote_is_compared_normalised_and_must_be_in_the_text(session, world):
    loose = "  sem STEIJN traint dinsdag   apart  "
    read(
        session,
        world,
        [
            proposal("Sem Steijn", loose, "uncertain"),
            proposal("Sem Steijn", "Steijn is geblesseerd", "absent"),
        ],
    )
    (c,) = claims(session)
    assert c.value == "doubtful"
    assert [r.reason for r in rejected(session)] == ["quote_not_found"]


def test_typographic_quotes_in_the_page_match_straight_ones():
    page = news_claims.norm_text("Van Persie: “Hij begint op de bank.”")
    assert news_claims.norm_text('hij begint op de bank."') in page


def test_the_players_name_must_be_at_the_quote(session, world):
    # "Hij begint vermoedelijk op de bank" follows Steijn's sentence: adjacent, accepted.
    # Hancko is named two sentences further on: not at that quote, rejected.
    read(
        session,
        world,
        [
            proposal("Steijn", "Hij begint vermoedelijk op de bank"),
            proposal("Hancko", "Hij begint vermoedelijk op de bank"),
        ],
    )
    assert [c.player_id for c in claims(session)] == [world.player("Sem Steijn").id]
    (r,) = rejected(session)
    assert r.reason == "unmatched_player" and "not at the quote" in r.detail


def test_an_unknown_or_ambiguous_name_is_dropped(session, world):
    world.pw.players[(0, 8)].name = "Jan Steijn"  # a second Steijn at Feyenoord
    session.flush()
    read(
        session,
        world,
        [
            proposal("Steijn", "Hij begint vermoedelijk op de bank"),
            proposal("Messi", "Hij begint vermoedelijk op de bank"),
        ],
    )
    assert claims(session) == []
    assert [r.reason for r in rejected(session)] == ["unmatched_player", "unmatched_player"]


def test_a_general_source_matches_players_of_any_club(session, world):
    read(
        session,
        world,
        [proposal("Troy Parrott", "Troy Parrott geschorst", "absent", reason="suspension")],
        src="vi",
    )
    (c,) = claims(session)
    assert c.player_id == world.player("Troy Parrott").id
    assert c.fixture_id == world.fixture(5, 1).id  # AZ - PSV on Sunday


def test_a_club_source_can_name_an_opponents_player(session, world):
    read(
        session,
        world,
        [proposal("Parrott", "Troy Parrott geschorst", "absent", reason="suspension", team="AZ")],
    )
    assert claims(session)[0].player_id == world.player("Troy Parrott").id


# --- the fixture rule -------------------------------------------------------------------------

SAT = nw.deadline(5) + timedelta(hours=15)  # Saturday 5 Sep 09:00 UTC: Feyenoord played Friday


def test_a_named_match_is_the_fixture(session, world):
    read(
        session,
        world,
        [
            proposal(
                "Steijn", "onzeker voor het duel met FC Twente", "uncertain", opponent="FC Twente"
            )
        ],
    )
    assert claims(session)[0].fixture_id == world.fixture(5, 0).id


def test_a_sunday_morning_report_goes_to_sundays_match(session, world):
    sunday = nw.deadline(5) + timedelta(hours=37)  # Sunday 07:00 UTC, AZ - PSV at 10:00
    body = "Troy Parrott begint vanmiddag op de bank tegen PSV. Meer volgt."
    read(
        session,
        world,
        [proposal("Parrott", "Troy Parrott begint vanmiddag op de bank")],
        src="vi",
        body=body,
        at=sunday,
    )
    assert claims(session)[0].fixture_id == world.fixture(5, 1).id


def test_an_injury_in_a_played_match_carries_to_the_next_one(session, world):
    body = "Sem Steijn raakte gisteren geblesseerd aan zijn enkel en mist het volgende duel."
    read(
        session,
        world,
        [
            proposal(
                "Steijn",
                "Sem Steijn raakte gisteren geblesseerd",
                "absent",
                reason="injury",
                observed_day="yesterday",
            )
        ],
        body=body,
        at=SAT,
        published=SAT,
    )
    (c,) = claims(session)
    assert c.fixture_id == world.fixture(6, 0).id
    assert c.observed_on.isoformat() == "2026-09-04"


def test_a_report_about_a_played_match_is_no_prediction(session, world):
    body = "Sem Steijn zat gisteren tegen FC Twente niet bij de selectie. Een verrassing."
    read(
        session,
        world,
        [
            proposal(
                "Steijn",
                "Sem Steijn zat gisteren tegen FC Twente niet bij de selectie",
                "left_out",
                opponent="FC Twente",
                about_played_match=True,
                observed_day="yesterday",
            )
        ],
        body=body,
        at=SAT,
        published=SAT,
    )
    assert claims(session) == []
    assert [r.reason for r in rejected(session)] == ["past_match"]


def test_a_preview_first_seen_after_kickoff_is_about_that_match(session, world):
    """Not the return fixture against the same club, and its "next match" was that one."""
    assert world.fixture(5, 0).kickoff_at < SAT
    body = "Sem Steijn begint tegen FC Twente op de bank. Hancko is geblesseerd en mist het duel."
    read(
        session,
        world,
        [
            proposal(
                "Steijn",
                "Sem Steijn begint tegen FC Twente op de bank",
                opponent="FC Twente",
                about_next_match=True,
            ),
            proposal(
                "Hancko",
                "Hancko is geblesseerd en mist het duel",
                "absent",
                reason="injury",
                opponent="FC Twente",
                about_next_match=True,
            ),
        ],
        body=body,
        at=SAT,
    )
    assert [r.reason for r in rejected(session)] == ["past_match"]
    (c,) = claims(session)
    assert (c.player_id, c.fixture_id) == (world.player("David Hancko").id, world.fixture(6, 0).id)


def test_an_explicit_word_about_the_next_match_carries_forward(session, world):
    body = "Sem Steijn zat gisteren op de bank en blijft dat volgende week ook, zegt de trainer."
    read(
        session,
        world,
        [
            proposal(
                "Steijn",
                "Sem Steijn zat gisteren op de bank en blijft dat volgende week ook",
                about_played_match=True,
                about_next_match=True,
            )
        ],
        body=body,
        at=SAT,
        published=SAT,
    )
    assert claims(session)[0].fixture_id == world.fixture(6, 0).id


def test_a_fixture_more_than_five_days_ahead_is_held(session, world):
    body = "Sem Steijn begint vermoedelijk op de bank, zo verwacht men in De Kuip."
    read(
        session,
        world,
        [proposal("Steijn", "Sem Steijn begint vermoedelijk op de bank")],
        body=body,
        at=SAT,
        published=SAT,
    )
    (c,) = claims(session)
    assert (c.status, c.hold_reason, c.fixture_id) == ("held", "too_far", world.fixture(6, 0).id)


def test_another_competition_is_held(session, world):
    read(
        session,
        world,
        [proposal("Steijn", "Hij begint vermoedelijk op de bank", competition="cup")],
    )
    assert claims(session)[0].hold_reason == "other_competition"


def test_an_opponent_outside_the_league_is_another_competition(session, world):
    read(
        session,
        world,
        [proposal("Steijn", "Hij begint vermoedelijk op de bank", opponent="Atalanta Bergamo")],
    )
    assert claims(session)[0].hold_reason == "other_competition"


def test_no_fixture_after_the_season(session, world):
    late = datetime(2027, 7, 1, 10, tzinfo=UTC)
    read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")], at=late)
    assert [r.reason for r in rejected(session)] == ["no_fixture"]


def test_ordering_uses_a_plausible_published_time_else_first_seen(session, world):
    read(
        session,
        world,
        [proposal("Steijn", "Hij begint vermoedelijk op de bank")],
        published=WED - timedelta(hours=3),
    )
    read(
        session,
        world,
        [proposal("Hancko", "David Hancko keert terug in de selectie", "fit_again")],
        slug="b",
        published=WED - timedelta(days=3),
    )
    first, second = claims(session)
    assert first.ordering_at == WED - timedelta(hours=3) and first.first_seen_at == WED
    assert second.ordering_at == WED  # published 3 days before we saw it: not plausible
    assert first.available_at == WED and first.published_at == WED - timedelta(hours=3)


# --- copies, runs and withdrawals ---------------------------------------------------------------


def test_a_credited_copy_points_at_the_original(session, world):
    read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    body = "Volgens 1908.nl staat Sem Steijn zondag niet in de basis maar op de bank."
    read(
        session,
        world,
        [
            proposal(
                "Steijn", "Sem Steijn zondag niet in de basis maar op de bank", credits="1908.nl"
            )
        ],
        src="vi",
        body=body,
        at=WED + timedelta(hours=4),
    )
    original, copy = claims(session)
    assert (copy.original_claim_id, copy.copy_evidence) == (original.id, "credit")


def test_a_near_verbatim_quote_is_a_copy_and_a_rewording_is_independent(session, world):
    read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    verbatim = "Sem Steijn: hij begint vermoedelijk op de bank."
    read(
        session,
        world,
        [proposal("Steijn", "Sem Steijn: hij begint vermoedelijk op de bank")],
        src="vi",
        slug="b",
        body=verbatim,
        at=WED + timedelta(hours=1),
    )
    own = "Wij zagen Sem Steijn op de training bij de reserves; een basisplaats zit er niet in."
    read(
        session,
        world,
        [proposal("Steijn", "een basisplaats zit er niet in")],
        src="vi",
        slug="c",
        body=own,
        at=WED + timedelta(hours=2),
    )
    _, verbatim_copy, independent = claims(session)
    assert verbatim_copy.copy_evidence == "quote"
    assert independent.original_claim_id is None


def test_a_link_to_the_earlier_article_is_a_copy(session, world):
    art, _ = read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    body = "Sem Steijn begint op de bank tegen FC Twente, meldt een clubsite."
    a2 = nw.article(session, world.sources["vi"], "b", discovered=WED + timedelta(hours=1))
    raw = nw.store_version(session, a2, nw.page(body, links=[art.url]), WED + timedelta(hours=1))
    a2.extractor_version = "news-v1/test"
    v = news.version_of(session, a2, raw)
    news_claims.apply(
        session,
        v,
        None,
        {"claims": [proposal("Steijn", "Sem Steijn begint op de bank")]},
        WED + timedelta(hours=1),
    )
    assert claims(session)[1].copy_evidence == "link"


def test_a_later_different_value_from_the_same_source_supersedes_per_kind(session, world):
    read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    body = "Sem Steijn traint weer mee. Sem Steijn staat zondag gewoon in de basis."
    read(
        session,
        world,
        [proposal("Steijn", "Sem Steijn traint weer mee", "fit_again")],
        slug="b",
        body=body,
        at=WED + timedelta(hours=5),
    )
    bench, fit = claims(session)
    assert (bench.status, fit.status) == ("active", "active")  # different kinds (R11)
    read(
        session,
        world,
        [proposal("Steijn", "Sem Steijn staat zondag gewoon in de basis", "named_starter")],
        slug="c",
        body=body,
        at=WED + timedelta(hours=8),
    )
    session.expire_all()
    bench, fit, start = claims(session)
    assert (bench.status, bench.superseded_by_id) == ("superseded", start.id)
    assert fit.status == start.status == "active"


def test_the_same_value_again_is_a_run_not_a_supersession(session, world):
    read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    read(
        session,
        world,
        [proposal("Steijn", "Hij begint vermoedelijk op de bank")],
        slug="b",
        at=WED + timedelta(hours=20),
    )
    assert [c.status for c in claims(session)] == ["active", "active"]


def test_an_edit_that_removes_the_quote_withdraws_the_claim(session, world):
    art, _ = read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    later = WED + timedelta(hours=6)
    edited = BODY.replace(" Hij begint vermoedelijk op de bank.", "")
    raw = nw.store_version(session, art, nw.page(edited), later)
    v = news.version_of(session, art, raw)
    counts = news_claims.apply(session, v, None, {"claims": []}, later + timedelta(minutes=5))
    (c,) = claims(session)
    assert counts["withdrawn"] == 1
    assert (c.status, c.withdrawn_at) == ("withdrawn", later)


def reread_edited(session, art, claims_found):
    """A copy-edit elsewhere in the article, read again: the re-read returns `claims_found`."""
    later = WED + timedelta(hours=6)
    edited = BODY.replace("wil geen risico nemen", "neemt geen enkel risico")
    raw = nw.store_version(session, art, nw.page(edited), later)
    v = news.version_of(session, art, raw)
    return news_claims.apply(
        session, v, None, {"claims": claims_found}, later + timedelta(minutes=5)
    )


def test_a_reread_that_misses_a_quote_still_in_the_article_keeps_the_claim(session, world):
    """The outlet still says it, so it is not withdrawn (owner, 2026-11-27: a second LLM
    read that skips a sentence is not the outlet taking it back)."""
    art, _ = read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    counts = reread_edited(session, art, [])
    (c,) = claims(session)
    assert counts["withdrawn"] == 0
    assert (c.status, c.withdrawn_at, c.first_seen_at) == ("active", None, WED)


def test_a_reread_quoting_the_same_statement_differently_adds_no_second_claim(session, world):
    art, _ = read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    counts = reread_edited(session, art, [proposal("Steijn", "begint vermoedelijk op de bank")])
    (c,) = claims(session)
    assert (counts["new"], counts["kept"], counts["withdrawn"]) == (0, 1, 0)
    assert (c.status, c.quote, c.first_seen_at) == (
        "active",
        "Hij begint vermoedelijk op de bank",
        WED,
    )


def test_an_update_keeps_the_earlier_claims_times_and_dates_the_new_one(session, world):
    art, _ = read(session, world, [proposal("Steijn", "Hij begint vermoedelijk op de bank")])
    later = WED + timedelta(hours=6)
    updated = BODY + "\n\nUpdate: Quinten Timber is ziek en mist het duel."
    raw = nw.store_version(session, art, nw.page(updated), later)
    v = news.version_of(session, art, raw)
    news_claims.apply(
        session,
        v,
        None,
        {
            "claims": [
                proposal("Steijn", "Hij begint vermoedelijk op de bank"),
                proposal("Timber", "Quinten Timber is ziek", "absent", reason="illness"),
            ]
        },
        later,
    )
    old, new = claims(session)
    assert (old.first_seen_at, old.raw_payload_id) == (
        WED,
        art.extracted_payload_id or old.raw_payload_id,
    )
    assert new.first_seen_at == later and new.raw_payload_id == raw.id


def test_a_rejection_is_stored_once_and_never_becomes_a_claim(session, world):
    bad = [proposal("Messi", "Hij begint vermoedelijk op de bank")]
    art, _ = read(session, world, bad)
    v = news.version_of(session, art, session.get(m.RawPayload, art.raw_payload_id))
    news_claims.apply(session, v, None, {"claims": bad}, WED)  # the same extraction again
    assert session.scalar(select(func.count()).select_from(m.NewsClaimRejected)) == 1
    assert claims(session) == []
