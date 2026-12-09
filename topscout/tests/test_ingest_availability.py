"""Availability signals from Scorito and the two server-reachable sites, on real pages,
plus the odds API kickoff cross-check (T8 groundwork)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.parsers.availability import Blessures, FcUpdate
from topscout.ingest.resolve import Players, match_name, normalize

from payloads import body, ingest, load

MARKET = ("market_structure", "teams", "team_players", "prices_0903")
S = m.AvailabilitySignal


def signals(session, source: str):
    return session.scalars(select(S).where(S.source == source).order_by(S.id)).all()


def test_blessures_page_reads_as_structured_entries():
    entries = Blessures().parse(body("blessures"), {})
    assert len(entries) == 75
    first = entries[0]
    assert (first.name, first.club_code, first.status, first.play_probability) == (
        "Cameron Peupion", "ADO", "out", Decimal("0.000"),
    )  # fmt: skip
    assert (first.reason, first.detail, first.expected_return.isoformat()) == (
        "injury", "knieblessure", "2026-11-07",
    )  # fmt: skip
    adingra = next(e for e in entries if e.name == "Simon Adingra")
    assert (adingra.status, adingra.play_probability) == ("doubtful", Decimal("0.250"))
    assert {e.club_code for e in entries} >= {"AJA", "PSV", "FEY", "AZ"}  # "AZA" mapped


def test_the_redesigned_blessures_page_reads_the_same():
    """The site's redesign of 2026-12-09: no "Status" label and no club code on the cards;
    the club is the heading of the card's section. The same 88 players as the day before."""
    entries = Blessures().parse(body("blessures_1209"), {})
    assert len(entries) == 88
    assert all(e.club_code for e in entries)  # every heading maps to a club
    by = {e.name: e for e in entries}
    barany = by["Donát Bárány"]
    assert (barany.club_code, barany.status, barany.play_probability, barany.reason) == (
        "ADO", "out", Decimal("0.000"), "other",  # no injury word in "gebroken arm"
    )  # fmt: skip
    assert (barany.detail, barany.expected_return.isoformat()) == ("gebroken arm", "2027-01-10")
    assert (by["Daley Blind"].status, by["Daley Blind"].play_probability) == (
        "doubtful", Decimal("0.500"),
    )  # fmt: skip
    assert (by["Dani de Wit"].status, by["Dani de Wit"].reason) == ("available", "suspension")
    assert by["Tobias Storm"].club_code == "NEC"  # "N.E.C. Nijmegen"
    assert by["Luka Reischl"].expected_return is None  # "Onbekend"
    # A link with a dot ("/jeremiah-st.-juste-1319") was skipped until version 6.
    assert (by["Jeremiah St. Juste"].club_code, by["Jeremiah St. Juste"].source_key) == (
        "FEY", "1319",
    )  # fmt: skip


def test_fcupdate_page_reads_its_json_ld_list():
    entries = FcUpdate().parse(body("fcupdate"), {})
    assert len(entries) == 81
    assert all(e.club_code for e in entries)  # every team slug maps to a club
    peupion = entries[0]
    assert (peupion.name, peupion.status, peupion.reason) == ("Cameron Peupion", "out", "injury")
    assert peupion.expected_return.isoformat() == "2026-11-07"
    assert {e.status for e in entries} == {"out", "doubtful"}
    # "Sinds 04-04-2026, Verwacht terug 03-01-2026": a typo on the page, so no date.
    assert next(e for e in entries if e.name == "Jerdy Schouten").expected_return is None


def test_web_sources_match_market_players(session):
    ingest(session, *MARKET, "blessures", "fcupdate")
    for source, total in (("blessuresenschorsingen", 75), ("fcupdate", 81)):
        rows = signals(session, source)
        assert len(rows) == total
        matched = [r for r in rows if r.player_id is not None]
        # Non-market players (youth, reserves) stay unmatched and show up in admin.
        assert len(matched) / total > 0.6, (source, len(matched))
        assert all(r.raw_payload_id and r.parser_version and r.provenance == source for r in rows)
    pepi = session.scalar(select(m.Player).where(m.Player.name == "Ricardo Pepi"))
    assert pepi is None or all(r.player_id != pepi.id for r in signals(session, "fcupdate"))


def test_name_matching_is_conservative(session):
    ingest(session, *MARKET)
    season = session.scalar(select(m.Season))
    players = Players(session, season.id, datetime(2026, 9, 21, tzinfo=UTC))
    ajax = players.club("AJA")
    assert players.match("Steven Berghuis", ajax) is not None
    assert players.match("S. Berghuis", ajax) == players.match("Steven Berghuis", ajax)
    assert players.match("Nobody Atall", ajax) is None
    # The market's "Iván Márquez Álvarez"; both sites drop the second surname (2026-09-25).
    fortuna = players.club("FOR")
    marquez = players.match("Iván Márquez Álvarez", fortuna)
    assert marquez is not None and players.match("Ivan Márquez", fortuna) == marquez
    assert normalize("Álex Pozo") == "alex pozo" and normalize("M. Šín") == "m sin"


def test_a_short_first_name_that_ends_the_market_name_matches():
    """blessuresenschorsingen lists N.E.C.'s Ayodele Thomas as "Dele Thomas" (2026-10)."""
    rows = [(1, ["ayodele", "thomas"], 6), (2, ["nigel", "thomas"], 9), (3, ["dele", "alli"], 6)]
    assert match_name(rows, "Dele Thomas", 6) == 1
    assert match_name(rows, "Dele Thomas", None) == 1
    assert match_name(rows, "Gel Thomas", 9) == 2  # "Nigel": the rule is generic
    assert match_name(rows, "El Thomas", 6) is None  # two letters is too short to trust
    # Two players it could be: no guess.
    assert match_name([*rows, (4, ["kodele", "thomas"], 6)], "Dele Thomas", 6) is None


def test_names_written_without_their_letters_match():
    """sportsgambler spells out the letters it can't write (2026-11): ø and ö as "oe", æ
    as "ae", ü as "ue"; and the market itself sometimes drops one (Roaldsøy)."""
    names = ["Elias Sørensen", "Isak Hansen-Aaröen", "Sondre Ørjasæter", "Jan Bürger",
             "Alwande Roaldsoy", "Mats Rots"]  # fmt: skip
    rows = [(i, normalize(n).split(), 13) for i, n in enumerate(names, 1)]
    assert match_name(rows, "Elias Soerensen", 13) == 1
    assert match_name(rows, "Isak Hansen-Aaroeen", 13) == 2
    assert match_name(rows, "Sondre Oerjasaeter", 13) == 3
    assert match_name(rows, "Jan Buerger", 13) == 4
    assert match_name(rows, "Alwande Roaldsoey", 13) == 5
    assert match_name(rows, "Mats Roots", 13) == 6  # doubled letters fold too
    assert match_name(rows, "Elias Soerensen", None) == 1  # also without a club
    # As written beats spelled loosely: no fold when the name is there as it is.
    both = [*rows, (7, ["jan", "buerger"], 13)]
    assert match_name(both, "Jan Buerger", 13) == 7


def test_a_name_cut_after_three_words_matches():
    """sportsgambler's bench prints an initial and two words of a long name (2026-11)."""
    rows = [
        (1, normalize("Tobias van den Elshout").split(), 2),
        (2, normalize("Lucas Vennegoor of Hesselink").split(), 8),
        (3, normalize("Eric da Silva Moreira").split(), 12),
        (4, normalize("Ilano Silva Timas").split(), 12),
        (5, normalize("Jadiel Pereira da Gama").split(), 13),
        (6, normalize("Shaqueel van Persie").split(), 2),
    ]
    assert match_name(rows, "T. van den", 2) == 1
    assert match_name(rows, "L. Vennegoor of", 8) == 2
    assert match_name(rows, "E. da Silva", 12) == 3
    assert match_name(rows, "J. Pereira da", 13) == 5
    assert match_name(rows, "S. van den", 2) is None  # the initial must fit too
    # Two players the cut name could be: no guess.
    twins = [*rows, (7, normalize("Thomas van den Berg").split(), 2)]
    assert match_name(twins, "T. van den", 2) is None


def test_one_letter_off_matches_in_his_own_club_only():
    rows = [
        (1, normalize("Jalen Hawkins").split(), 19),
        (2, normalize("Viktor Tsygankov").split(), 1),
        (3, normalize("Jalen Hawkins").split(), 5),  # a namesake elsewhere
        (4, normalize("Mees Hilgers").split(), 4),
    ]
    assert match_name(rows, "Jalen Hawkings", 19) == 1
    assert match_name(rows, "Viktor Tsigankov", 1) == 2
    assert match_name(rows, "Viktor Tsigankov", 9) is None  # not across clubs
    assert match_name(rows, "Viktor Tsigankov", None) is None  # nor without a club
    assert match_name(rows, "Jalen Hawkings", None) is None
    assert match_name(rows, "Mees Eppink", 4) is None  # another player, not a typo
    assert match_name(rows, "Mees Hilger", 4) == 4
    assert match_name(rows, "Mees Hil", 4) is None  # surname too short to trust a typo


def test_availability_is_a_change_stream(session):
    ingest(session, *MARKET, "availability_7343")
    first = signals(session, "scorito")
    assert first and {r.status for r in first} <= {"available", "doubtful", "out"}
    assert {r.round_id for r in first} == {
        session.scalar(select(m.Round.id).where(m.Round.number == 4))
    }

    # The same list a day later: nothing new, only last_seen moves (and no re-parse).
    later = datetime.fromisoformat(load("availability_7343").fetched_at.isoformat()) + timedelta(
        days=1
    )
    again = service.store(session, load("availability_7343", fetched_at=later), "test")
    assert not again.needs_parse
    assert len(signals(session, "scorito")) == len(first)

    # A player drops off Scorito's list: he gets an "available" row.
    data = json.loads(body("availability_7343"))
    out = next(r for r in data["Content"] if r["availabilityStatus"] == 2)
    data["Content"] = [r for r in data["Content"] if r is not out]
    changed = load("availability_7343", fetched_at=later, content=json.dumps(data).encode())
    stored = service.store(session, changed, "test")
    report = service.parse(session, stored.raw_payload_id)
    assert report.counts["cleared"] == 1 and report.counts["changed"] == 0
    player = session.scalar(
        select(m.Player.id).where(m.Player.scorito_player_id == out["playerId"])
    )
    history = session.scalars(
        select(S.status).where(S.player_id == player).order_by(S.observed_at)
    ).all()
    assert history == ["out", "available"]


def test_reparse_rebuilds_the_stream(session):
    ingest(session, *MARKET, "availability_7343", "blessures")
    before = session.scalar(select(func.count()).select_from(S))
    report = service.reparse(session, "blessuresenschorsingen")
    assert report["failed"] == 0
    assert session.scalar(select(func.count()).select_from(S)) == before


def test_odds_events_cross_check_the_deadline(session):
    """Round 8's first match per the odds API kicks off at 18:00 on 10-09, Scorito's
    deadline. A deadline after it, or a moved kickoff, raises an owner alert."""
    ingest(session, "market_structure", "teams")
    season = session.scalar(select(m.Season))
    r8 = session.scalar(select(m.Round).where(m.Round.number == 8))
    clubs = {c.short_name: c.id for c in session.scalars(select(m.Club))}
    kickoff = datetime(2026, 10, 9, 18, tzinfo=UTC)
    session.add(
        m.Fixture(
            season_id=season.id, round_id=r8.id, home_club_id=clubs["PSV"],
            away_club_id=clubs["HEE"], kickoff_at=kickoff, status="scheduled",
            scorito_match_id=1, provenance="scorito",
        )
    )  # fmt: skip
    session.flush()
    ingest(session, "odds_events")
    assert alerts.open_alerts(session) == []

    r8.deadline_at = kickoff + timedelta(hours=1)  # a deadline after the first kickoff
    session.flush()
    later = load("odds_events").fetched_at + timedelta(hours=1)
    stored = service.store(session, load("odds_events", fetched_at=later), "test")
    service.parse(session, stored.raw_payload_id)
    assert [(a.kind, a.key) for a in alerts.open_alerts(session)] == [
        ("deadline_after_kickoff", "round:8")
    ]


def test_names_rematch_when_the_market_pool_arrives(session):
    """An injury page parsed before the player list: unmatched, then matched once the
    market pool arrives, without waiting for the page to change."""
    ingest(session, "market_structure", "teams", "blessures")
    assert all(r.player_id is None for r in signals(session, "blessuresenschorsingen"))
    ingest(session, "team_players", "prices_0903")
    latest = session.execute(
        select(S.subject, S.status)
        .distinct(S.subject)
        .order_by(S.subject, S.observed_at.desc(), S.id.desc())
        .where(S.source == "blessuresenschorsingen")
    ).all()
    listed = [subject for subject, status in latest if status != "available"]
    assert sum(subject.startswith("player:") for subject in listed) > 60


def test_the_status_comes_from_the_pill_never_from_the_role_label(caplog):
    """2026-10-16 16:07: Donát Bárány's card had an empty status pill (doubtful, shown only
    by the Twijfelgeval icon), so the text after "Status" was his role, "Rotatiespeler",
    and that failed the whole page. The role (Basis-, Rotatie-, Reserve-, Sterspeler) says
    how much he plays, nothing about fitness."""
    card = (
        '<a href="/{slug}-{id}"><img alt="{icon}"/><span>{club} · AAN</span>'
        "<strong>{name}</strong><span>- {detail}</span><span>Status</span>"
        '<span class="rounded-full px-2 py-0.5 text-tiny">{pill}</span><span>{detail}</span>'
        '<div><img alt="{role}"/><span>{role}</span></div><span>|</span><span>AAN</span></a>'
    )
    cards = (
        ("Donat Barany", "ADO", "Twijfelgeval", "", "", "Rotatiespeler"),
        ("Steven Berghuis", "AJA", "Blessure", "OUT", "niet fit", "Basisspeler"),
        ("Ryan Metu", "GRO", "Twijfelgeval", "50%", "niet fit", "Rotatiespeler"),
        ("Odd One", "PSV", "Iets nieuws", "", "", "Sterspeler"),  # a shape we can't read
    )
    page = "<html><body>" + "".join(
        card.format(slug=n.lower().replace(" ", "-"), id=i, name=n, club=c, icon=ic, pill=pl,
                    detail=d, role=r)
        for i, (n, c, ic, pl, d, r) in enumerate(cards, 1)
    ) + "</body></html>"  # fmt: skip
    caplog.set_level("WARNING", logger="topscout.ingest.parsers.availability")
    got = {e.name: (e.status, e.play_probability) for e in Blessures().parse(page.encode(), {})}
    assert got == {
        "Donat Barany": ("doubtful", None),
        "Steven Berghuis": ("out", Decimal("0.000")),
        "Ryan Metu": ("doubtful", Decimal("0.500")),
    }
    assert any("Odd One" in r.message for r in caplog.records)  # skipped, with a warning
