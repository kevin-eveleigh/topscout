"""The fetch side of the news layer (slice 7): requests, the URL guard, and robots.txt.

News URLs come from other people's websites (RSS feeds, sitemaps, listing pages), and
this box reaches the owner's home LAN (the FRITZ!Box tunnel), the tailnet and its own
admin API. So every news request goes through the guard (R1):

- https only, to the source's own host (its www. twin included) or a host listed on it;
- the host is resolved and every address must be public: loopback, private (RFC 1918),
  link-local, CGNAT 100.64/10, IPv6 ULA and link-local, multicast and reserved are
  refused. The request then connects to the address that was checked (the TLS name
  stays the host's), so a second DNS answer can't swap in an internal one;
- redirects are followed by hand, at most 3 hops, each hop checked the same way;
- a response over 5 MB is refused.

robots.txt is read per RFC 9309: a 2xx body applies, a 4xx means no rules, a 5xx or no
answer means "don't fetch now". Polite volume is the caller's job (worker/tasks.py).

DB-free like the rest of `ingest.sources` (an import-linter contract).
"""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterable
from datetime import timedelta
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import SplitResult, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from topscout.ingest.sources.base import (
    TIMEOUT,
    USER_AGENT,
    Blocked,
    Fetched,
    FetchError,
    NotFound,
    Request,
    now,
)

LISTING = "news.listing"
ARTICLE = "news.article"
ROBOTS = "news.robots"

MAX_BYTES = 5_000_000
MAX_REDIRECTS = 3
ROBOTS_TTL = timedelta(hours=24)
CGNAT = ip_network("100.64.0.0/10")

Resolver = Callable[[str], list[str]]


class Refused(FetchError):
    """The guard refused the URL or its answer: nothing was (or will be) stored."""


class HTTPStatus(FetchError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def listing(source_id: int, url: str) -> Request:
    return Request(LISTING, url, {"source_id": source_id})


def article(source_id: int, article_id: int, url: str) -> Request:
    return Request(ARTICLE, url, {"source_id": source_id, "article_id": article_id})


def robots(host: str) -> Request:
    return Request(ROBOTS, f"https://{host}/robots.txt", {"host": host})


def allowed_hosts(base_url: str, extra: Iterable[str] = ()) -> frozenset[str]:
    """The source's own host and its www. twin, plus the hosts listed on the source."""
    host = (urlsplit(base_url).hostname or "").lower()
    twin = host.removeprefix("www.") if host.startswith("www.") else f"www.{host}"
    return frozenset({host, twin, *(h.strip().lower() for h in extra if h.strip())}) - {""}


def check_url(url: str, hosts: frozenset[str]) -> SplitResult:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise Refused(f"not a URL: {url[:200]}") from exc
    if parts.scheme != "https":
        raise Refused(f"not https: {url[:200]}")
    if parts.username or parts.password:
        raise Refused(f"credentials in the URL: {parts.hostname}")
    if port not in (None, 443):
        raise Refused(f"port {port} on {parts.hostname}")
    if (parts.hostname or "").lower() not in hosts:
        raise Refused(f"{parts.hostname} is not one of this source's hosts")
    return parts


def public(address: str) -> bool:
    ip: IPv4Address | IPv6Address = ip_address(address)
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global is False for loopback, RFC 1918, link-local, CGNAT, ULA and reserved
    # ranges; multicast and CGNAT are named as well, so the rule reads as written.
    return ip.is_global and not ip.is_multicast and ip not in CGNAT


def resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"{host}: DNS {exc.strerror}") from exc
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def checked_address(host: str, resolver: Resolver) -> str:
    addresses = resolver(host)
    if not addresses:
        raise Refused(f"{host} has no address")
    for address in addresses:
        if not public(address):
            raise Refused(f"{host} resolves to a non-public address ({address})")
    return addresses[0]


def _pinned(parts: SplitResult, address: str) -> str:
    netloc = f"[{address}]" if ":" in address else address
    return urlunsplit(("https", netloc, parts.path or "/", parts.query, ""))


def client() -> httpx.Client:
    """No automatic redirects: the guard follows them itself."""
    return httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=False)


def fetch(
    request: Request,
    hosts: frozenset[str],
    http: httpx.Client,
    *,
    resolver: Resolver = resolve,
    max_bytes: int = MAX_BYTES,
) -> Fetched:
    """GET one news request through the guard. Raises `Refused` when the guard says no,
    `NotFound` on a 404, `Blocked` on a bot challenge and `FetchError` otherwise."""
    url = request.url
    for _ in range(MAX_REDIRECTS + 1):
        parts = check_url(url, hosts)
        host = parts.hostname or ""
        address = checked_address(host, resolver)
        try:
            with http.stream(
                "GET",
                _pinned(parts, address),
                headers={"Host": host, "User-Agent": USER_AGENT},
                extensions={"sni_hostname": host},
            ) as res:
                if res.is_redirect:
                    location = res.headers.get("location")
                    if not location:
                        raise FetchError(
                            f"{request.adapter}: HTTP {res.status_code} without Location"
                        )
                    url = urljoin(url, location)
                    continue
                content_type = (
                    res.headers.get("content-type", "").split(";")[0].strip()
                    or "application/octet-stream"
                )
                if res.status_code in (403, 429, 503) and "text/html" in content_type:
                    raise Blocked(
                        f"{request.adapter}: HTTP {res.status_code} challenge from {host}"
                    )
                if res.status_code == 404:
                    raise NotFound(f"{request.adapter}: HTTP 404")
                if res.status_code >= 400:
                    raise HTTPStatus(f"{request.adapter}: HTTP {res.status_code}", res.status_code)
                declared = res.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    raise Refused(f"{host}: {int(declared)} bytes, over the {max_bytes} cap")
                body = bytearray()
                for chunk in res.iter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise Refused(f"{host}: over the {max_bytes}-byte cap")
        except httpx.HTTPError as exc:
            raise FetchError(f"{request.adapter}: {type(exc).__name__}") from exc
        return Fetched(
            adapter=request.adapter,
            endpoint=request.endpoint,
            params=request.params,
            body=bytes(body),
            content_type=content_type,
            fetched_at=now(),
        )
    raise Refused(f"{request.adapter}: more than {MAX_REDIRECTS} redirects")


# --- robots.txt ---------------------------------------------------------------------------------


def robots_verdict(status: int | None, body: str | None, url: str) -> str:
    """`allow`, `disallow` or `unavailable` (a 5xx or no answer: don't fetch now, and
    don't pause the source over it either)."""
    if status is None or status >= 500:
        return "unavailable"
    if status >= 400:
        return "allow"  # RFC 9309: an unavailable robots.txt sets no rules
    parser = RobotFileParser()
    parser.parse((body or "").splitlines())
    return "allow" if parser.can_fetch(USER_AGENT, url) else "disallow"


def fetch_robots(
    host: str, hosts: frozenset[str], http: httpx.Client, *, resolver: Resolver = resolve
) -> tuple[int | None, str | None, str | None]:
    """(status, body, error) of a host's robots.txt, through the same guard."""
    try:
        fetched = fetch(robots(host), hosts | {host}, http, resolver=resolver, max_bytes=500_000)
    except NotFound:
        return 404, None, None
    except HTTPStatus as exc:
        return exc.status, None, str(exc)
    except FetchError as exc:  # refused, a bot challenge, no answer
        return None, None, str(exc)
    return 200, fetched.body.decode("utf-8", "replace"), None
