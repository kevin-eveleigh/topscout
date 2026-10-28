"""News fetching (slice 7): the URL guard (R1), robots.txt, and the article reader."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import news as pipeline
from topscout.ingest.sources import article, news
from topscout.ingest.sources.base import Blocked, NotFound

HOSTS = news.allowed_hosts("https://www.1908.nl", ["cdn.1908.nl"])
PUBLIC = "93.184.216.34"


def resolver(table: dict[str, list[str]] | None = None):
    table = {"www.1908.nl": [PUBLIC], "1908.nl": [PUBLIC], "cdn.1908.nl": [PUBLIC], **(table or {})}
    return lambda host: table.get(host, [])


def http(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def ok(body=b"<html>ok</html>", **headers):
    return httpx.Response(200, content=body, headers={"content-type": "text/html", **headers})


def get(url: str, handler=lambda r: ok(), table=None, **kw):
    req = news.article(1, 2, url)
    return news.fetch(req, HOSTS, http(handler), resolver=resolver(table), **kw)


def test_the_sources_own_host_its_www_twin_and_listed_hosts_are_allowed():
    assert sorted(HOSTS) == ["1908.nl", "cdn.1908.nl", "www.1908.nl"]
    for url in ("https://www.1908.nl/a", "https://1908.nl/a", "https://cdn.1908.nl/a"):
        assert get(url).body == b"<html>ok</html>"


@pytest.mark.parametrize(
    "url",
    [
        "http://www.1908.nl/a",  # not https
        "https://www.voetbalprimeur.nl/a",  # another host
        "https://www.1908.nl:8443/a",  # another port
        "https://user:pw@www.1908.nl/a",  # credentials
        "file:///etc/passwd",
        "https://1908.nl.evil.example/a",
    ],
)
def test_urls_outside_the_rules_are_refused_before_any_request(url):
    def never(request):
        raise AssertionError("no request may be sent")

    with pytest.raises(news.Refused):
        get(url, never)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",  # loopback (the admin API)
        "10.0.0.5",
        "172.18.0.1",  # the docker bridge
        "192.168.178.27",  # the airco bridge on the home LAN, over the fritz tunnel
        "169.254.169.254",  # link-local (cloud metadata)
        "100.75.142.55",  # the tailnet (CGNAT 100.64/10)
        "0.0.0.0",
        "224.0.0.1",  # multicast
        "::1",
        "fd7a:115c:a1e0::1",  # IPv6 ULA (tailscale's range)
        "fe80::1",  # IPv6 link-local
        "::ffff:192.168.1.1",  # IPv4-mapped private
    ],
)
def test_a_host_resolving_to_a_non_public_address_is_refused(address):
    with pytest.raises(news.Refused, match="non-public"):
        get("https://www.1908.nl/a", table={"www.1908.nl": [address]})


def test_one_private_address_among_public_ones_is_enough_to_refuse():
    with pytest.raises(news.Refused):
        get("https://www.1908.nl/a", table={"www.1908.nl": [PUBLIC, "10.1.2.3"]})


def test_the_request_goes_to_the_checked_address_with_the_hosts_name():
    seen = []

    def handler(request):
        seen.append(request)
        return ok()

    get("https://www.1908.nl/nieuws/steijn?x=1", handler)
    (req,) = seen
    assert req.url.host == PUBLIC and req.url.path == "/nieuws/steijn" and req.url.query == b"x=1"
    assert req.headers["host"] == "www.1908.nl"
    assert req.extensions["sni_hostname"] == "www.1908.nl"
    assert "TopScout" in req.headers["user-agent"]


def redirects(*locations: str):
    hops = iter(locations)

    def handler(request):
        nxt = next(hops, None)
        if nxt is None:
            return ok(b"final")
        return httpx.Response(302, headers={"location": nxt})

    return handler


def test_redirects_are_followed_by_hand_and_each_hop_is_checked():
    assert get("https://www.1908.nl/a", redirects("/b", "https://1908.nl/c")).body == b"final"
    with pytest.raises(news.Refused, match="non-public"):
        get(
            "https://www.1908.nl/a",
            redirects("https://cdn.1908.nl/x"),
            table={"cdn.1908.nl": ["192.168.178.1"]},
        )
    with pytest.raises(news.Refused, match="not one of"):
        get("https://www.1908.nl/a", redirects("https://127.0.0.1.nip.io/admin"))
    with pytest.raises(news.Refused, match="not https"):
        get("https://www.1908.nl/a", redirects("http://www.1908.nl/b"))


def test_at_most_three_redirects():
    assert get("https://www.1908.nl/a", redirects("/b", "/c", "/d")).body == b"final"
    with pytest.raises(news.Refused, match="redirects"):
        get("https://www.1908.nl/a", redirects("/b", "/c", "/d", "/e"))


def test_responses_over_the_cap_are_refused():
    with pytest.raises(news.Refused, match="cap"):
        get("https://www.1908.nl/a", lambda r: ok(b"x" * 101), max_bytes=100)
    with pytest.raises(news.Refused, match="cap"):  # declared too large: not even read
        get("https://www.1908.nl/a", lambda r: ok(b"x", **{"content-length": "6000000"}))
    assert get("https://www.1908.nl/a", lambda r: ok(b"x" * 100), max_bytes=100).body == b"x" * 100


def test_http_errors_are_raised_as_the_usual_fetch_errors():
    with pytest.raises(NotFound):
        get("https://www.1908.nl/a", lambda r: httpx.Response(404))
    with pytest.raises(Blocked):
        get(
            "https://www.1908.nl/a",
            lambda r: httpx.Response(403, headers={"content-type": "text/html"}, content=b"x"),
        )


# --- robots.txt -------------------------------------------------------------------------------

ROBOTS = "User-agent: *\nDisallow: /zoeken\n\nUser-agent: TopScout\nDisallow: /premium/\n"


@pytest.mark.parametrize(
    ("status", "body", "path", "verdict"),
    [
        (200, ROBOTS, "/nieuws/steijn", "allow"),
        (200, ROBOTS, "/premium/x", "disallow"),  # our own group
        (200, "User-agent: *\nDisallow: /\n", "/nieuws/x", "disallow"),
        (200, "", "/nieuws/x", "allow"),
        (404, None, "/nieuws/x", "allow"),  # RFC 9309: no robots.txt, no rules
        (503, None, "/nieuws/x", "unavailable"),
        (None, None, "/nieuws/x", "unavailable"),  # no answer at all
    ],
)
def test_robots_verdicts(status, body, path, verdict):
    assert news.robots_verdict(status, body, f"https://www.1908.nl{path}") == verdict


# --- the article reader -------------------------------------------------------------------------


def test_the_reader_takes_title_time_and_body_from_json_ld_first():
    body = (
        '<html><head><script type="application/ld+json">'
        '{"@context":"https://schema.org","@graph":[{"@type":"WebPage"},'
        '{"@type":"NewsArticle","headline":"Steijn onzeker",'
        '"datePublished":"2026-10-20T09:15:00+02:00"}]}'
        "</script></head><body><nav>Menu</nav><article><h1>Steijn onzeker</h1>"
        f"<p>{'Steijn traint apart. ' * 20}</p></article></body></html>"
    ).encode()
    art = article.extract(body)
    assert art.title == "Steijn onzeker"
    assert art.published_at.isoformat() == "2026-10-20T07:15:00+00:00"
    assert art.has_body and "Menu" not in art.text
    assert art.text.startswith("Steijn onzeker\n\nSteijn traint apart.")


def test_a_naive_published_time_is_amsterdam_time():
    body = b'<meta property="article:published_time" content="2026-10-20T09:15">'
    assert article.extract(body).published_at.isoformat() == "2026-10-20T07:15:00+00:00"


def test_without_an_article_body_the_page_text_stands_in():
    art = article.extract(b"<html><body><div>Steijn</div><div>op de bank</div></body></html>")
    assert not art.has_body and art.text == "Steijn\nop de bank"


# --- the robots.txt cache (DB) ------------------------------------------------------------------

T0 = datetime(2026, 10, 20, 10, tzinfo=UTC)


def counting(status=200, body=ROBOTS):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if status == 200:
            return httpx.Response(
                200, content=body.encode(), headers={"content-type": "text/plain"}
            )
        return httpx.Response(status)

    return calls, handler


def test_robots_is_fetched_once_a_day_per_host(session):
    calls, handler = counting()
    url = "https://www.1908.nl/nieuws/steijn"
    for at in (T0, T0 + timedelta(hours=23)):
        assert (
            pipeline.robots(session, url, HOSTS, http(handler), at, resolver=resolver()) == "allow"
        )
    assert calls == ["/robots.txt"]
    blocked = "https://www.1908.nl/premium/x"
    later = T0 + timedelta(hours=24)
    assert (
        pipeline.robots(session, blocked, HOSTS, http(handler), later, resolver=resolver())
        == "disallow"
    )
    assert calls == ["/robots.txt", "/robots.txt"]


def test_an_unanswered_robots_is_asked_again_after_an_hour_and_blocks_meanwhile(session):
    calls, handler = counting(status=503)
    url = "https://www.1908.nl/nieuws/steijn"
    for at in (T0, T0 + timedelta(minutes=30)):
        verdict = pipeline.robots(session, url, HOSTS, http(handler), at, resolver=resolver())
        assert verdict == "unavailable"
    assert len(calls) == 1
    pipeline.robots(
        session, url, HOSTS, http(handler), T0 + timedelta(hours=1), resolver=resolver()
    )
    assert len(calls) == 2


def test_a_disallow_pauses_the_source_and_tells_the_owner(session):
    source = make_source(session, enabled=True)
    pipeline.pause_for_robots(session, source, "https://www.1908.nl/premium/x", T0)
    assert (source.enabled, source.paused_reason, source.revision) == (False, "robots", 2)
    (alert,) = alerts.open_alerts(session, "news_robots")
    assert alert.severity == "info" and "robots.txt disallows" in alert.summary


def make_source(session, **kw) -> m.NewsSource:
    values = {
        "name": "1908.nl",
        "base_url": "https://www.1908.nl",
        "kind": "club_blog",
        "discovery": "rss",
        "discovery_url": "https://www.1908.nl/feed",
        "created_at": T0,
        "updated_at": T0,
        **kw,
    }
    source = m.NewsSource(**values)
    session.add(source)
    session.flush()
    return source


# --- discovery and article fetching (DB) --------------------------------------------------------

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>1908.nl</title>
<item><title>Steijn onzeker</title><link>https://www.1908.nl/nieuws/steijn-onzeker?utm_source=rss</link>
<pubDate>Tue, 20 Oct 2026 08:00:00 +0200</pubDate></item>
<item><title>Oud nieuws</title><link>https://www.1908.nl/nieuws/oud-nieuws-123</link>
<pubDate>Tue, 06 Oct 2026 08:00:00 +0200</pubDate></item>
<item><title>Elders</title><link>https://www.voetbalprimeur.nl/nieuws/elders-1</link></item>
<item><title>Intern</title><link>https://192.168.178.27/admin</link></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Hancko fit</title><link rel="alternate" href="https://www.1908.nl/nieuws/hancko-fit"/>
<published>2026-10-20T09:00:00+02:00</published></entry></feed>"""

SITEMAP = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
<url><loc>https://www.1908.nl/nieuws/timber-ziek</loc><news:news>
<news:publication_date>2026-10-20T10:00:00+02:00</news:publication_date>
<news:title>Timber ziek</news:title></news:news></url></urlset>"""

LISTING = """<html><body><nav><a href="/nieuws/menu-item-123">Menu</a></nav>
<a href="/">Home</a><a href="/tag/eredivisie">Tag</a>
<a href="/nieuws/ueda-in-de-basis">Ueda in de basis</a>
<a href="https://www.1908.nl/nieuws/2026/10/20/12345">Training</a></body></html>"""


def parse_links(body: str):
    from topscout.ingest.parsers.news import entries

    return [e.url for e in entries(body.encode(), "https://www.1908.nl/nieuws")]


def test_feeds_sitemaps_and_listing_pages_give_article_links():
    assert parse_links(RSS)[:2] == [
        "https://www.1908.nl/nieuws/steijn-onzeker?utm_source=rss",
        "https://www.1908.nl/nieuws/oud-nieuws-123",
    ]
    assert parse_links(ATOM) == ["https://www.1908.nl/nieuws/hancko-fit"]
    assert parse_links(SITEMAP) == ["https://www.1908.nl/nieuws/timber-ziek"]
    assert parse_links(LISTING) == [
        "/nieuws/ueda-in-de-basis",
        "https://www.1908.nl/nieuws/2026/10/20/12345",
    ]


@pytest.mark.parametrize(
    "body",
    [
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel/></rss>',
        '<?xml version="1.0"?><rss><channel><item>',
        '<?xml version="1.0"?><sitemapindex><sitemap><loc>x</loc></sitemap></sitemapindex>',
    ],
)
def test_entities_broken_feeds_and_sitemap_indexes_are_parse_errors(body):
    from topscout.ingest.parsers.base import ParseError

    with pytest.raises(ParseError):
        parse_links(body)


def feed_handler(
    feed=RSS,
    article=b"<html><article><p>" + b"Steijn traint apart. " * 20 + b"</p></article></html>",
):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, content=b"User-agent: *\nDisallow: /premium/\n")
        if request.url.path == "/feed":
            return httpx.Response(
                200, content=feed.encode(), headers={"content-type": "application/rss+xml"}
            )
        return ok(article)

    return handler


NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    """Fetches are stamped with the test's time, as they are with the real one."""
    at = {"now": NOW}
    monkeypatch.setattr(news, "now", lambda: at["now"])
    return at


def test_discovery_stores_the_feed_and_queues_recent_articles_on_the_sources_hosts(session, clock):
    source = make_source(session, enabled=True)
    result = pipeline.discover(
        session,
        source,
        http(feed_handler()),
        NOW,
        pacer=pipeline.Pacer(lambda s: None),
        resolver=resolver(),
    )
    # Two links on the source's own host; the old post isn't queued, other hosts never are.
    assert result["links"] == 2 and result["new_articles"] == 1
    (art,) = session.scalars(select(m.NewsArticle)).all()
    assert art.url == "https://www.1908.nl/nieuws/steijn-onzeker"  # tracking stripped
    assert (art.status, art.next_fetch_at, art.title) == ("pending", NOW, "Steijn onzeker")
    assert source.last_discovery_at == NOW and source.discovery_error is None
    again = pipeline.discover(
        session,
        source,
        http(feed_handler()),
        NOW + timedelta(hours=1),
        pacer=pipeline.Pacer(lambda s: None),
        resolver=resolver(),
    )
    assert again["new_articles"] == 0


def test_a_failing_discovery_is_recorded_on_the_source(session):
    source = make_source(session, enabled=True)
    broken = feed_handler(feed="<?xml version='1.0'?><rss><channel><item>")
    result = pipeline.discover(
        session,
        source,
        http(broken),
        NOW,
        pacer=pipeline.Pacer(lambda s: None),
        resolver=resolver(),
    )
    assert "malformed XML" in result["error"]
    assert source.discovery_failing_since == NOW and source.last_discovery_at is None


def test_a_robots_disallow_on_discovery_pauses_the_source(session):
    source = make_source(session, enabled=True, discovery_url="https://www.1908.nl/premium/feed")
    pipeline.discover(
        session,
        source,
        http(feed_handler()),
        NOW,
        pacer=pipeline.Pacer(lambda s: None),
        resolver=resolver(),
    )
    assert (source.enabled, source.paused_reason) == (False, "robots")


def test_due_sources_follow_their_interval_and_skip_paused_and_dropped_ones(session):
    on = make_source(
        session,
        enabled=True,
        interval_min=45,
        last_discovery_attempt_at=NOW - timedelta(minutes=50),
    )
    make_source(
        session,
        name="soon",
        enabled=True,
        interval_min=45,
        last_discovery_attempt_at=NOW - timedelta(minutes=10),
    )
    make_source(session, name="off", enabled=False)
    make_source(session, name="dropped", enabled=True, trust="dropped")
    assert pipeline.due_sources(session, NOW) == [on]


def test_an_article_is_fetched_at_discovery_and_once_more_six_hours_later(session, clock):
    source = make_source(session, enabled=True)
    pipeline.discover(
        session,
        source,
        http(feed_handler()),
        NOW,
        pacer=pipeline.Pacer(lambda s: None),
        resolver=resolver(),
    )
    (art,) = pipeline.due_articles(session, NOW)
    assert (
        pipeline.fetch_article(
            session,
            art,
            http(feed_handler()),
            NOW,
            pacer=pipeline.Pacer(lambda s: None),
            resolver=resolver(),
        )
        == "new"
    )
    assert (art.fetches, art.status, art.first_seen_at) == (1, "fetched", art.last_fetched_at)
    assert art.next_fetch_at == art.first_seen_at + timedelta(hours=6)
    first_seen = art.first_seen_at
    assert pipeline.due_articles(session, NOW + timedelta(hours=5)) == []
    later = NOW + timedelta(hours=6, minutes=5)
    clock["now"] = later
    (again,) = pipeline.due_articles(session, later)
    # The same body: a duplicate, which moves only last_seen and keeps the first-seen time.
    assert (
        pipeline.fetch_article(
            session,
            again,
            http(feed_handler()),
            later,
            pacer=pipeline.Pacer(lambda s: None),
            resolver=resolver(),
        )
        == "same"
    )
    assert (art.fetches, art.next_fetch_at, art.first_seen_at) == (2, None, first_seen)
    assert (
        session.scalar(
            select(func.count())
            .select_from(m.RawPayload)
            .where(m.RawPayload.source == news.ARTICLE)
        )
        == 1
    )


def test_a_refused_article_url_is_never_fetched(session):
    source = make_source(session, enabled=True)
    art = m.NewsArticle(
        source_id=source.id, url="https://www.1908.nl/x", discovered_at=NOW, next_fetch_at=NOW
    )
    session.add(art)
    session.flush()
    table = {"www.1908.nl": ["10.0.0.8"]}
    outcome = pipeline.fetch_article(
        session,
        art,
        http(feed_handler()),
        NOW,
        pacer=pipeline.Pacer(lambda s: None),
        resolver=resolver(table),
    )
    assert outcome == "refused" and art.status == "fetch_failed" and art.next_fetch_at is None


def test_the_pacer_spaces_requests_to_one_host():
    clock = iter([0.0, 1.0, 4.0, 10.0])
    slept = []
    pacer = pipeline.Pacer(slept.append, lambda: next(clock))
    for url in ("https://www.1908.nl/a", "https://www.1908.nl/b", "https://www.vi.nl/c"):
        pacer.wait(url)
    assert slept == [2.0]


# --- the admin's queued jobs (R20, R28) ---------------------------------------------------------


def test_test_discovery_keeps_its_result_with_the_revision_it_tested(session):
    source = make_source(session, enabled=False, revision=3)
    pipeline.test_discovery(session, source.id, 3, http(feed_handler()), NOW, resolver=resolver())
    assert source.test_result["revision"] == 3 and source.test_result["links"] == 2
    assert source.enabled is False  # a test never switches collection on


def test_resume_rechecks_robots_and_applies_only_for_the_same_revision(session):
    source = make_source(
        session, enabled=False, paused_reason="robots", revision=5, resume_requested_at=NOW
    )
    assert (
        pipeline.resume(session, source.id, 5, http(feed_handler()), NOW, resolver=resolver())
        == "resumed"
    )
    assert (source.enabled, source.paused_reason, source.revision) == (True, None, 6)
    assert source.resume_result["revision"] == 6  # not shown as "for an older version"


def test_resume_then_pause_stays_paused(session):
    source = make_source(
        session, enabled=False, paused_reason="owner", revision=5, resume_requested_at=NOW
    )
    pipeline.bump(source, NOW)  # the owner pressed Pause again before the job ran
    source.resume_requested_at = None
    assert (
        pipeline.resume(session, source.id, 5, http(feed_handler()), NOW, resolver=resolver())
        == "superseded"
    )
    assert source.enabled is False and source.resume_result["outcome"] == "superseded"


def test_resume_is_refused_while_robots_still_disallows(session):
    source = make_source(
        session,
        enabled=False,
        paused_reason="robots",
        revision=2,
        resume_requested_at=NOW,
        discovery_url="https://www.1908.nl/premium/feed",
    )
    assert (
        pipeline.resume(session, source.id, 2, http(feed_handler()), NOW, resolver=resolver())
        == "refused"
    )
    assert source.enabled is False and "disallows" in source.resume_result["reason"]


def test_paragraphs_written_as_classed_divs_are_the_body():
    """AjaxShowTime (2026-10): no <article>, no <p>; the text sits in div.paragraph-content
    and div.heading-content blocks, and the JSON-LD articleBody is only the teaser."""
    para = "Ryan Gravenberch en Jorrel Hato treffen elkaar woensdagavond in de League Cup. " * 3
    body = (
        '<html><head><script type="application/ld+json">{"@type":"NewsArticle",'
        '"headline":"Buitenland","articleBody":"Ajax komt deze week niet in actie."}</script>'
        '</head><body><div class="menu">Home Nieuws</div><div class="gap-4 grid">'
        '<div class="first:font-bold paragraph-content">Ajax komt deze week niet in actie.</div>'
        '<h2 class="heading-content">Woensdag 28 oktober</h2>'
        f'<div class="md:text-lg paragraph-content">{para}</div></div></body></html>'
    ).encode()
    art = article.extract(body)
    assert art.has_body and "Home Nieuws" not in art.text
    assert art.body.split("\n\n") == [
        "Ajax komt deze week niet in actie.",
        "Woensdag 28 oktober",
        para.strip(),
    ]


def test_an_article_frame_without_an_article_tag_is_the_body_without_its_comments():
    """FCUpdate (2026-10): the story is div#article-frame of paragraph panels outside any
    <article>, while the sidebar's teasers are <article>s; tags and comments trail it."""
    story = "Feyenoord voert waarschijnlijk drie wijzigingen door tegen Real Betis. " * 4
    body = (
        '<html><body><div id="article-frame"><div class="title">Vermoedelijke opstelling</div>'
        f'<div class="paragraph-panel"><div class="inner"><p>{story}</p></div></div>'
        '<aside class="readMoreContainer">Lees ook: iets anders over Ajax</aside>'
        '<div class="bottomTags"><ul><li>Feyenoord</li><li>Betis</li></ul></div>'
        '<div class="comments_holder"><p>Je moet ingelogd zijn om te reageren.</p></div></div>'
        '<div class="sidebar"><article><p>Teaser over PSV.</p></article></div></body></html>'
    ).encode()
    art = article.extract(body)
    assert art.has_body and art.body == story.strip()
