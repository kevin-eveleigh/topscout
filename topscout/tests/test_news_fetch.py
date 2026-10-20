"""News fetching (slice 7): the URL guard (R1), robots.txt, and the article reader."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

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
