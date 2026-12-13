"""Reading articles into claims (slice 7): the LLM call and its failures (R5), the cache
and reparse (R2), the switch and the key (R6), the cost cap, the eval gate (R7, R17,
R26) and re-extraction. Every LLM answer here is a recorded response: no key, no network.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import anthropic
import httpx2
import pytest
from sqlalchemy import func, select

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import news, news_llm, service
from topscout.worker import app as worker_app
from topscout.worker import tasks

import news_world as nw
from news_world import FakeAPI, NoCalls, proposal, response

WED = nw.before(5, 50)
BODY = (
    "Sem Steijn traint dinsdag apart en is onzeker voor het duel met FC Twente. "
    "Hij begint vermoedelijk op de bank.\n\nTrainer Robin van Persie wil geen risico nemen."
)
BENCH = proposal("Steijn", "Hij begint vermoedelijk op de bank")
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(cls, code):
    return cls("x", response=httpx2.Response(code, request=REQUEST), body=None)


@pytest.fixture
def world(session, monkeypatch, tmp_path):
    s = news.settings()
    monkeypatch.setattr(s, "news_enabled", True)
    monkeypatch.setattr(s, "anthropic_api_key", "sk-test")
    monkeypatch.setattr(s, "news_model", "claude-haiku-5-5")
    monkeypatch.setattr(s, "news_monthly_cap_usd", 5.0)
    golden = tmp_path / "labels.json"
    golden.write_text(json.dumps({"version": 1, "articles": []}))
    monkeypatch.setattr(news, "GOLDEN", golden)
    return nw.build(session)


def passing_eval(session, now=WED, **kw):
    values = {
        "prompt_version": news_llm.PROMPT_VERSION,
        "model": "claude-haiku-5-5",
        "labels_hash": news.labels()[1],
        "bar": Decimal("0.9"),
        "passed": True,
        "run_at": now - timedelta(days=1),
        **kw,
    }
    session.add(m.NewsEvalRun(**values))
    session.flush()


def fetched_article(session, world, slug="a", body=BODY, at=WED, src="1908"):
    art = nw.article(session, world.sources[src], slug, discovered=at)
    nw.store_version(session, art, nw.page(body), at)
    assert art.status == "fetched"
    return art


def no_sleep(_):
    pass


# --- the call and its failures (R5) -------------------------------------------------------------


def outcome(*answers):
    sleeps = []
    api = FakeAPI(*answers)
    out = news_llm.extract(api, "claude-haiku-5-5", "msg", sleep=sleeps.append)
    return out, api, sleeps


def test_a_good_answer_is_read_with_the_schema_and_priced():
    out, api, _ = outcome(response([BENCH], usage=(2000, 400)))
    assert out.status == "ok" and out.result == {"claims": [BENCH]}
    (req,) = api.requests
    assert req["output_config"]["format"]["schema"] == news_llm.SCHEMA
    assert req["model"] == "claude-haiku-5-5" and req["timeout"] == 60.0
    assert out.cost("claude-haiku-5-5") == Decimal("0.0004")  # 2000 x 0.10 + 400 x 0.50 per M


@pytest.mark.parametrize(
    "error",
    [
        anthropic.APITimeoutError(request=REQUEST),
        anthropic.APIConnectionError(request=REQUEST),
        status_error(anthropic.RateLimitError, 429),
        status_error(anthropic.InternalServerError, 500),
        status_error(anthropic.APIStatusError, 529),
    ],
)
def test_transient_errors_are_retried_with_backoff_up_to_three_attempts(error):
    out, _, sleeps = outcome(error, response([BENCH]))
    assert out.status == "ok" and out.attempts == 2 and sleeps == [2.0]
    out, api, sleeps = outcome(error, error, error)
    assert out.status == "failed" and out.attempts == 3 and len(api.requests) == 3
    assert sleeps == [2.0, 8.0]


def test_a_client_error_fails_at_once():
    out, api, _ = outcome(status_error(anthropic.BadRequestError, 400))
    assert out.status == "failed" and len(api.requests) == 1 and "HTTP 400" in out.error


def test_a_truncated_answer_is_retried_once_with_a_larger_limit():
    out, api, _ = outcome(response(stop="max_tokens"), response([BENCH]))
    assert out.status == "ok"
    assert [r["max_tokens"] for r in api.requests] == [8_000, 16_000]
    out, api, _ = outcome(response(stop="max_tokens"), response(stop="max_tokens"))
    assert out.status == "failed" and "truncated" in out.error and len(api.requests) == 2


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (response(stop="refusal", category="cyber"), "refusal (cyber)"),
        (response(text='{"claims": [{"player": "Steijn"}]}'), "outside the schema"),
        (response(text='{"claims": [], "extra": 1}'), "outside the schema"),
        (response(text="Steijn zit op de bank"), "not JSON"),
    ],
)
def test_a_refusal_or_an_answer_outside_the_schema_fails_without_retry(answer, error):
    out, api, _ = outcome(answer)
    assert out.status == "failed" and error in out.error and len(api.requests) == 1


# --- the extraction step ----------------------------------------------------------------------


def test_a_good_extraction_stores_claims_and_the_call(session, world):
    passing_eval(session)
    art = fetched_article(session, world)
    api = FakeAPI(response([BENCH]))
    counts = news.extract_pending(session, WED, api=api, sleep=no_sleep)
    assert counts["extracted"] == 1 and art.status == "extracted"
    assert art.extracted_payload_id == art.raw_payload_id
    assert art.extractor_version == f"{news_llm.PROMPT_VERSION}/claude-haiku-5-5"
    (call,) = session.scalars(select(m.NewsExtraction)).all()
    assert (call.status, call.purpose, call.cost_usd) == ("ok", "live", Decimal("0.000270"))
    (claim,) = session.scalars(select(m.NewsClaim)).all()
    assert claim.extraction_id == call.id and claim.value == "bench"
    message = api.requests[0]["messages"][0]["content"]
    assert "Bron: 1908.nl (Feyenoord)" in message and "<article>" in message


def test_the_same_text_is_read_once_per_prompt_and_model(session, world):
    passing_eval(session)
    fetched_article(session, world, "a")
    fetched_article(session, world, "b", src="vi")  # the same text on another site
    api = FakeAPI(response([BENCH]))
    news.extract_pending(session, WED, api=api, sleep=no_sleep)
    assert len(api.requests) == 1
    assert (
        session.scalar(
            select(func.count())
            .select_from(m.NewsArticle)
            .where(m.NewsArticle.status == "extracted")
        )
        == 2
    )


def test_reparse_makes_no_llm_call_and_keeps_the_claims(session, world):
    passing_eval(session)
    fetched_article(session, world)
    news.extract_pending(session, WED, api=FakeAPI(response([BENCH])), sleep=no_sleep)
    before = [(c.id, c.value, c.first_seen_at) for c in session.scalars(select(m.NewsClaim))]
    report = service.reparse(session, "news")
    assert report["failed"] == 0 and report["payloads"] >= 1
    news.extract_pending(session, WED, api=NoCalls(), sleep=no_sleep)  # nothing to read
    after = [(c.id, c.value, c.first_seen_at) for c in session.scalars(select(m.NewsClaim))]
    assert after == before
    assert session.scalar(select(func.count()).select_from(m.NewsExtraction)) == 1


def test_an_article_without_player_or_lineup_words_costs_no_call(session, world):
    passing_eval(session)
    art = fetched_article(session, world, body="De nieuwe stadionplannen zijn gepresenteerd. " * 10)
    news.extract_pending(session, WED, api=NoCalls(), sleep=no_sleep)
    assert art.status == "irrelevant"


def test_a_failed_extraction_is_marked_and_yields_no_claims(session, world):
    passing_eval(session)
    art = fetched_article(session, world)
    news.extract_pending(session, WED, api=FakeAPI(response(stop="refusal")), sleep=no_sleep)
    assert art.status == "extract_failed" and art.extract_error.startswith("refusal")
    assert session.scalar(select(func.count()).select_from(m.NewsClaim)) == 0


def test_failures_piling_up_alert_the_owner_and_a_success_resolves_it(session, world):
    passing_eval(session)
    for slug in "abc":
        fetched_article(session, world, slug, body=BODY + f" ({slug})")
    news.extract_pending(session, WED, api=FakeAPI(*[response(stop="refusal")] * 3), sleep=no_sleep)
    keys = sorted(a.key for a in alerts.open_alerts(session, "news_extract"))
    assert keys == ["recent", f"source:{world.sources['1908'].id}"]
    fetched_article(session, world, "d", body=BODY + " (d)")
    news.extract_pending(session, WED, api=FakeAPI(response([BENCH])), sleep=no_sleep)
    assert alerts.open_alerts(session, "news_extract") == []


# --- the switch, the key, the gate and the cap ---------------------------------------------------


def test_switched_off_every_news_job_is_a_no_op(session, world, monkeypatch):
    monkeypatch.setattr(news.settings(), "news_enabled", False)
    passing_eval(session)
    art = fetched_article(session, world)
    assert news.extract_pending(session, WED, api=NoCalls()) == {}
    assert art.status == "fetched"
    session.commit()
    tasks.news_tick(0)  # returns before touching anything
    session.expire_all()
    assert art.status == "fetched" and alerts.open_alerts(session) == []


def test_without_a_key_articles_wait_and_the_owner_is_told(session, world, monkeypatch):
    monkeypatch.setattr(news.settings(), "anthropic_api_key", "")
    passing_eval(session)
    art = fetched_article(session, world)
    assert news.extract_pending(session, WED, api=NoCalls()) == {"waiting_key": 1}
    assert art.status == "waiting_key"
    (alert,) = alerts.open_alerts(session, "news_key")
    assert alert.severity == "info"
    monkeypatch.setattr(news.settings(), "anthropic_api_key", "sk-test")
    news.extract_pending(session, WED, api=FakeAPI(response([BENCH])), sleep=no_sleep)
    assert art.status == "extracted" and alerts.open_alerts(session, "news_key") == []


@pytest.mark.parametrize(
    "row",
    [
        None,
        {"passed": False},
        {"model": "claude-sonnet-5-5"},
        {"prompt_version": "news-v0"},
        {"labels_hash": "an-older-golden-set"},
    ],
)
def test_live_extraction_waits_without_a_passing_eval_for_this_prompt_model_and_labels(
    session, world, row
):
    if row is not None:
        passing_eval(session, **row)
    art = fetched_article(session, world)
    assert news.extract_pending(session, WED, api=NoCalls()) == {"waiting_eval": 1}
    assert art.status == "waiting_eval"
    passing_eval(session, run_at=WED)  # a passing run for the current versions opens it
    news.extract_pending(session, WED, api=FakeAPI(response([BENCH])), sleep=no_sleep)
    assert art.status == "extracted"


def test_a_changed_golden_set_invalidates_the_last_passing_eval(session, world):
    passing_eval(session)
    assert news.blocked(session, WED) is None
    news.GOLDEN.write_text(json.dumps({"version": 1, "articles": [{"content_hash": "x"}]}))
    assert news.blocked(session, WED) == "waiting_eval"


def spent(session, usd, at=WED):
    session.add(
        m.NewsExtraction(
            text_hash=f"h{usd}",
            prompt_version="news-v1",
            model="claude-haiku-5-5",
            purpose="live",
            status="ok",
            result={"claims": []},
            cost_usd=Decimal(str(usd)),
            created_at=at,
        )
    )
    session.flush()


def test_the_cap_alerts_at_80_percent_and_stops_at_100(session, world):
    passing_eval(session)
    spent(session, 4.10)
    assert news.blocked(session, WED) is None
    (alert,) = alerts.open_alerts(session, "news_budget")
    assert "82%" in alert.summary and alert.severity == "info"
    spent(session, 1.00)
    art = fetched_article(session, world)
    assert news.extract_pending(session, WED, api=NoCalls()) == {"waiting_budget": 1}
    assert art.status == "waiting_budget"
    session.expire_all()  # the alert was updated in SQL
    assert "reached the $5.00 monthly cap" in alerts.open_alerts(session, "news_budget")[0].summary


def test_a_new_month_brings_back_the_budget_and_reads_recent_waiting_articles_newest_first(
    session, world
):
    passing_eval(session)
    spent(session, 6.00, at=WED - timedelta(days=10))  # August's spend
    old = fetched_article(session, world, "old", body=BODY + " oud", at=WED - timedelta(days=6))
    old.status = "waiting_budget"
    a = fetched_article(session, world, "a", body=BODY + " a", at=WED - timedelta(hours=2))
    b = fetched_article(session, world, "b", body=BODY + " b", at=WED - timedelta(hours=1))
    a.status = b.status = "waiting_budget"
    api = FakeAPI(response([BENCH]), response([BENCH]))
    news.extract_pending(session, WED, api=api, sleep=no_sleep)
    assert (a.status, b.status, old.status) == ("extracted", "extracted", "waiting_budget")
    assert b.extracted_at == a.extracted_at  # same run
    first = api.requests[0]["messages"][0]["content"]
    assert first.endswith(" b\n</article>")  # newest first
    assert alerts.open_alerts(session, "news_budget") == []


# --- the eval and re-extraction ------------------------------------------------------------------


def label(session, art, claims):
    raw = session.get(m.RawPayload, art.raw_payload_id)
    return {"content_hash": raw.content_hash, "url": art.url, "claims": claims}


def golden(*articles):
    news.GOLDEN.write_text(json.dumps({"version": 1, "articles": list(articles)}))


def test_the_eval_scores_the_golden_set_and_writes_its_row(session, world):
    steijn = world.player("Sem Steijn").id
    art = fetched_article(session, world)
    golden(label(session, art, [{"player_id": steijn, "value": "bench", "player": "Sem Steijn"}]))
    run = news.run_eval(session, FakeAPI(response([BENCH])), WED, sleep=no_sleep)
    assert run.passed and run.precision == Decimal("1.0000")
    assert run.counts["right"] == 1 and run.labels_hash == news.labels()[1]
    assert "PASSED" in run.report and run.cost_usd > 0
    assert news.blocked(session, WED) is None  # the gate reads this row
    # The eval's call is cached: live extraction of the same text costs nothing more.
    news.extract_pending(session, WED, api=NoCalls(), sleep=no_sleep)
    assert art.status == "extracted"


def test_a_wrong_player_fails_the_eval_whatever_the_precision(session, world):
    hancko = world.player("David Hancko").id
    art = fetched_article(session, world)
    golden(label(session, art, [{"player_id": hancko, "value": "bench"}]))
    run = news.run_eval(session, FakeAPI(response([BENCH])), WED, sleep=no_sleep)
    assert not run.passed and run.counts["wrong_player"] == 1
    assert news.blocked(session, WED) == "waiting_eval"


def test_an_empty_or_unfindable_golden_set_never_passes(session, world):
    assert not news.run_eval(session, NoCalls(), WED).passed
    golden({"content_hash": "0" * 64, "claims": []})
    run = news.run_eval(session, NoCalls(), WED)
    assert not run.passed and run.counts["missing"] == 1


def test_reextract_only_touches_articles_read_by_another_prompt_or_model(session, world):
    passing_eval(session)
    a = fetched_article(session, world, "a")
    b = fetched_article(session, world, "b", body=BODY + " b")
    news.extract_pending(
        session, WED, api=FakeAPI(response([BENCH]), response([BENCH])), sleep=no_sleep
    )
    assert news.reextract_candidates(session) == []
    a.extractor_version = "news-v0/claude-haiku-5-5"
    assert news.reextract_candidates(session) == [a]
    assert news.estimate(session, [a]) > 0
    assert b.extractor_version == news.extractor_version()


# --- retention of the stored pages (2026-12-09) ------------------------------------------------


def test_old_pages_lose_their_body_and_keep_what_they_gave(session, world):
    passing_eval(session)
    steijn = world.player("Sem Steijn").id
    old = fetched_article(session, world, "old")
    kept = fetched_article(session, world, "golden", body=BODY + " g")
    news.extract_pending(
        session, WED, api=FakeAPI(response([BENCH]), response([BENCH])), sleep=no_sleep
    )
    golden(label(session, kept, [{"player_id": steijn, "value": "bench"}]))
    unread = fetched_article(session, world, "unread", body=BODY + " u")  # never read
    later = WED + timedelta(days=31)
    recent = fetched_article(session, world, "recent", body=BODY + " r", at=later)
    claims = session.scalar(select(func.count()).select_from(m.NewsClaim))
    raw = session.get(m.RawPayload, old.raw_payload_id)
    page = raw.body

    assert news.prune_pages(session, later, limit=10)[0] == 1
    session.refresh(raw)
    assert raw.body == b"" and raw.pruned_at == later and raw.content_hash
    for art in (kept, unread, recent):  # the golden set, an unread page, a recent one
        assert session.get(m.RawPayload, art.raw_payload_id).pruned_at is None
    assert old.status == "extracted"
    assert session.scalar(select(func.count()).select_from(m.NewsClaim)) == claims
    assert news.prune_pages(session, later)[0] == 0  # nothing left to do

    # Nothing reads an empty page: a reparse skips it, re-extraction leaves its claims.
    assert service.parse(session, raw.id) is None and raw.parse_error is None
    report = service.reparse(session, "news.article")
    assert report["failed"] == 0 and report["payloads"] == 3
    old.extractor_version = kept.extractor_version = "news-v0/claude-haiku-5-5"
    assert news.reextract_candidates(session) == [kept]

    # The same page fetched again brings its body back.
    nw.store_version(session, old, page, later + timedelta(hours=1))
    session.refresh(raw)
    assert raw.body == page and raw.pruned_at is None


def test_news_tasks_run_on_the_news_queue():
    assert "news" in worker_app.QUEUES
    for name in ("news_tick", "news_test_discovery", "news_resume"):
        assert worker_app.app.tasks[name].queue == "news"
    assert worker_app.app.tasks["prune_news_pages"].queue == "default"


def _walk(schema):
    yield schema
    for value in schema.values():
        if isinstance(value, dict):
            yield from _walk(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield from _walk(item)


def test_the_schema_never_puts_an_enum_under_a_list_type():
    """The API refuses it (2026-10-28: every call of the first eval got HTTP 400,
    "Enum value 'injury' does not match declared type ['string', 'null']")."""
    for node in _walk(news_llm.SCHEMA):
        assert not (isinstance(node.get("type"), list) and "enum" in node), node
    reason = news_llm.CLAIM_FIELDS["reason"]
    assert reason == {
        "anyOf": [{"type": "string", "enum": list(news_llm.REASONS)}, {"type": "null"}]
    }


def test_nullable_fields_accept_null_and_their_values_only():
    ok = proposal(
        "Steijn", "Hij begint vermoedelijk op de bank", reason="injury", observed_day=None
    )
    assert news_llm.valid({"claims": [ok]}) is None
    assert "bad reason" in news_llm.valid({"claims": [{**ok, "reason": "hamstring"}]})
    assert "bad team" in news_llm.valid({"claims": [{**ok, "team": 7}]})
