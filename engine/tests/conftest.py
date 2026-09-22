from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest
import yaml
from hypothesis import HealthCheck, settings

from engine.ruleset import Ruleset, from_mapping, load_ruleset

sys.path.insert(0, str(Path(__file__).parent))

settings.register_profile(
    "default", deadline=None, max_examples=40, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile("default")

RULESET_2026 = Path(__file__).parents[1] / "src" / "engine" / "rulesets" / "2026-27.yaml"


def ruleset_mapping() -> dict:
    return yaml.safe_load(RULESET_2026.read_text())


def mini_mapping() -> dict:
    """A shrunken game (7-player squad) where every lineup can be enumerated."""
    data = copy.deepcopy(ruleset_mapping())
    data["rounds"] = 4
    data["squad"] = {
        "size": 7,
        "positions": {"GK": 1, "DEF": 2, "MID": 2, "FWD": 2},
        "max_per_club": 3,
    }
    data["lineup"] = {
        "starters": 4,
        "bench": 2,
        "tribune": 1,
        "formation": {"GK": [1, 1], "DEF": [1, 2], "MID": [1, 2], "FWD": [0, 1]},
        "auto_subs": False,
    }
    data["scoring"]["super_captain_rounds"] = [4]
    data["halves"] = [
        {**data["halves"][0], "free_rounds": [1, 1], "locked_rounds": [2, 2]},
        {**data["halves"][1], "free_rounds": [3, 3], "locked_rounds": [4, 4]},
    ]
    return data


@pytest.fixture(scope="session")
def rules() -> Ruleset:
    return load_ruleset("2026-27")


@pytest.fixture(scope="session")
def mini_rules() -> Ruleset:
    return from_mapping(mini_mapping())
