"""The one-time legacy import, on a synthetic database with the real legacy schema."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from topscout.core import models as m
from topscout.legacy import audit, importer

import legacy_fixture


@pytest.fixture
def legacy(tmp_path):
    return legacy_fixture.build(tmp_path / "topcoach.sqlite")


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def by_legacy(session, model, legacy_id):
    return session.scalar(select(model).where(model.legacy_id == legacy_id))


def pool_price(session, legacy_player: int, at: datetime) -> int | None:
    player = by_legacy(session, m.Player, legacy_player)
    return session.scalar(
        select(m.MarketListing.price).where(
            m.MarketListing.player_id == player.id,
            m.MarketListing.valid_from <= at,
            (m.MarketListing.valid_to.is_(None)) | (m.MarketListing.valid_to > at),
        )
    )


def test_imports_every_table_as_legacy(session, legacy):
    report = importer.run(legacy, session)
    assert report.counts == {
        "season": 2, "round": 3, "club": 3, "player": 4, "market_listing": 5, "fixture": 1,
        "appearance": 2, "points_breakdown": 3, "odds_quote": 2, "player_season_stat": 1,
        "club_season_stat": 1, "projection_run": 2, "player_round_projection": 2,
        "backtest_run": 1, "backtest_fold": 1,
    }  # fmt: skip
    assert not report.skipped
    for model in (m.Season, m.Round, m.Player, m.MarketListing, m.Appearance, m.ProjectionRun):
        assert set(session.scalars(select(model.provenance))) == {"legacy_import"}
    assert set(session.scalars(select(m.Season.slug))) == {"2025-26", "2026-27"}


def test_listings_are_point_in_time(session, legacy):
    importer.run(legacy, session)
    assert pool_price(session, 1, datetime(2025, 12, 1, tzinfo=UTC)) == 2_000_000
    assert pool_price(session, 1, datetime(2026, 2, 1, tzinfo=UTC)) == 2_500_000
    # Player 2 left the market on 2026-02-01.
    assert pool_price(session, 2, datetime(2026, 1, 15, tzinfo=UTC)) == 1_500_000
    assert pool_price(session, 2, datetime(2026, 3, 1, tzinfo=UTC)) is None


def test_listing_club_follows_the_season_registration(session, legacy):
    report = importer.run(legacy, session)
    ajax = by_legacy(session, m.Club, 2)
    listing = by_legacy(session, m.MarketListing, 1)  # player 1, 2025-26
    assert listing.club_id == ajax.id  # registered at AJA then, PSV now
    assert "1 listings took the player's current club" in report.notes[0]  # player 2


def test_fixtures_rounds_and_times(session, legacy):
    importer.run(legacy, session)
    fixture = by_legacy(session, m.Fixture, 100)
    assert session.get(m.Round, fixture.round_id).number == 34
    assert fixture.kickoff_at == datetime(2026, 5, 16, 16, tzinfo=UTC)
    round34 = by_legacy(session, m.Round, 11)
    assert round34.scorito_captain_factor == 3 and round34.scorito_market_round_id == 7011
    app1 = by_legacy(session, m.Appearance, 1)
    assert app1.points_total == 87 and app1.started is True
    parts = session.scalars(
        select(m.PointsBreakdown.points).where(m.PointsBreakdown.appearance_id == app1.id)
    )
    assert sorted(parts) == [40, 47]


def test_projection_baseline_links(session, legacy):
    importer.run(legacy, session)
    run = by_legacy(session, m.ProjectionRun, 5)
    assert run.params["data_mode"] == "historical_as_of" and run.model == "legacy-laravel"
    xp = session.scalar(
        select(m.PlayerRoundProjection.xp).where(
            m.PlayerRoundProjection.projection_run_id == run.id
        )
    )
    assert xp == Decimal("12.34")
    fold = session.scalar(select(m.BacktestFold))
    assert fold.projection_run_id == run.id
    assert fold.deadline_at == datetime(2026, 5, 15, 18, tzinfo=UTC)


def test_a_second_import_needs_replace_and_replace_is_idempotent(session, legacy):
    importer.run(legacy, session)
    with pytest.raises(importer.LegacyImportError):
        importer.run(legacy, session)
    before = {t.name: count(session, t) for t in m.Base.metadata.sorted_tables}
    importer.run(legacy, session, replace=True)
    after = {t.name: count(session, t) for t in m.Base.metadata.sorted_tables}
    assert after == before


def test_audit_flags_late_data_and_classifies_folds(session, legacy):
    importer.run(legacy, session)
    result = audit.run(session)
    text = "\n".join(result.lines)
    assert "| 2025-26 | 2 | 1 | 1 | 1 |" in text  # 2 quotes, 1 fetched after the deadline
    assert "| 2025-26 | player | footystats | 1 |" in text and text.count("| 1 |") >= 1
    assert [v.clean for v in result.folds] == [True]
    run = by_legacy(session, m.ProjectionRun, 5)
    run.params = {"data_mode": "live"}
    session.flush()
    flagged = audit.run(session).folds
    assert not flagged[0].clean and "data_mode" in flagged[0].flags[0]


def test_replace_refuses_once_ingest_claimed_rows(session, legacy):
    importer.run(legacy, session)
    session.execute(update(m.Club).values(provenance="scorito"))
    with pytest.raises(importer.LegacyImportError, match="claimed by ingest"):
        importer.run(legacy, session, replace=True)
