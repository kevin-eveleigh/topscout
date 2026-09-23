from __future__ import annotations

import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

from engine.ruleset import Ruleset, from_mapping, load_ruleset

sys.path.insert(0, str(Path(__file__).parent))

from ruleset_data import mini_mapping

settings.register_profile(
    "default", deadline=None, max_examples=40, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile("default")


@pytest.fixture(scope="session")
def rules() -> Ruleset:
    return load_ruleset("2026-27")


@pytest.fixture(scope="session")
def mini_rules() -> Ruleset:
    return from_mapping(mini_mapping())
