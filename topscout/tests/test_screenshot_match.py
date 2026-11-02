"""Matching what the model read off a Scorito tile to the market (owner, 2026-11-02): the
surname, then the position, then the bold club or either club in the match."""

from __future__ import annotations

from topscout.coach.screenshot import Candidate, fold, match_one

MARKET = [
    Candidate(1, "Lewis Schouten", "AZ", "AZ", "DEF", 1),
    Candidate(2, "Jerdy Schouten", "PSV", "PSV", "DEF", 1),
    Candidate(3, "Victor Edvardsen", "GAE", "Go Ahead Eagles", "MID", 1),
    Candidate(4, "Oliver Edvardsen", "AJA", "Ajax", "FWD", 1),
    Candidate(5, "Rafik el Arguioui", "CAM", "SC Cambuur", "MID", 1),
    Candidate(6, "Guus Til", "PSV", "PSV", "MID", 1),
    Candidate(7, "Mateo Chávez", "AZ", "AZ", "DEF", 1),
]


def tile(name, position, club, match="", section="basis"):
    return {"name": name, "position": position, "club": club, "match": match,
            "section": section, "captain": False}  # fmt: skip


def test_the_club_tells_namesakes_apart():
    assert match_one(MARKET, tile("Schouten", "V", "AZ", "AZ - GRO")).player.player_id == 1
    # The bold club misread, but the match still names only one of them.
    assert match_one(MARKET, tile("Schouten", "V", "GRO", "PSV - GRO")).player.player_id == 2
    assert match_one(MARKET, tile("Edvardsen", "M", "GAE")).player.player_id == 3
    both = match_one(MARKET, tile("Schouten", "V", "UTR", "UTR - TWE"))
    assert both.status == "ambiguous" and {c.player_id for c in both.candidates} == {1, 2}


def test_accents_initials_and_a_misread_surname():
    assert fold("G. Til") == "til" and fold("Chávez") == "chavez"
    assert match_one(MARKET, tile("G. Til", "M", "PSV")).player.player_id == 6
    assert match_one(MARKET, tile("Chavez", "V", "AZ")).player.player_id == 7
    assert match_one(MARKET, tile("el Arguiou", "M", "CAM")).player.player_id == 5
    assert match_one(MARKET, tile("Nobody", "A", "PSV")).status == "missing"


def test_one_call_reads_all_screenshots():
    from types import SimpleNamespace as NS

    import pytest

    from topscout.coach.screenshot import ReadError, read

    class Api:
        def __init__(self, stop, text):
            self.sent, self.stop, self.text = None, stop, text
            self.messages = self

        def create(self, **kw):
            self.sent = kw
            return NS(stop_reason=self.stop, content=[NS(type="text", text=self.text)],
                      usage=NS(input_tokens=7874, output_tokens=2034))  # fmt: skip

    api = Api("end_turn", '{"round": 12, "players": [{"name": "Til"}]}')
    got = read(api, "claude-haiku-5-5", [("image/png", "aGk="), ("image/png", "aGk=")])
    assert got.round == 12 and got.players == [{"name": "Til"}]
    images = [c for c in api.sent["messages"][0]["content"] if c["type"] == "image"]
    assert len(images) == 2 and api.sent["output_config"]["format"]["type"] == "json_schema"
    with pytest.raises(ReadError):
        read(Api("max_tokens", "{"), "claude-haiku-5-5", [("image/png", "aGk=")])
