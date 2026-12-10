"""A polite HTTP client: identifies itself, honours robots.txt, rate-limits per host and retries transient errors.

It never tries to get around bot protection. A ``403`` is reported as :class:`AccessDenied` so the caller can tell
the user to run that crawler from a normal network instead.
"""

from __future__ import annotations

import logging
import os
import ssl
import time
import urllib.error
import urllib.request
import urllib.robotparser
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

log = logging.getLogger("finstock.http")


def _ssl_context() -> ssl.SSLContext:
    """Verify certificates against the operating system's trust store when ``truststore`` is installed: Python's
    own CA file can lag behind (e.g. it lacks the Sectigo root the ECB's data API chains to). Verification is
    never turned off."""
    try:
        import truststore
    except ImportError:  # pragma: no cover
        return ssl.create_default_context()
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


USER_AGENT_ENV = "FINSTOCK_USER_AGENT"
# SEC asks automated clients to identify themselves with a contact address
# (https://www.sec.gov/os/accessing-edgar-data); set FINSTOCK_USER_AGENT to e.g. "finstock you@example.com".
DEFAULT_USER_AGENT = "finstock/0.1 (personal research; set FINSTOCK_USER_AGENT)"


def retry_after(value: str | None, default: float) -> float:
    """Seconds to wait from a ``Retry-After`` header: a number of seconds or an HTTP date; ``default`` otherwise."""
    if not value:
        return default
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return default
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


class FetchError(RuntimeError):
    pass


class AccessDenied(FetchError):
    """The site refused the request (403) or robots.txt disallows the path."""


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    content: bytes
    content_type: str


class Fetcher:
    def __init__(
        self,
        user_agent: str | None = None,
        min_interval: float = 0.5,
        retries: int = 3,
        timeout: float = 60.0,
        respect_robots: bool = True,
    ) -> None:
        self.user_agent = user_agent or os.environ.get(USER_AGENT_ENV) or DEFAULT_USER_AGENT
        self.min_interval = min_interval
        self.retries = retries
        self.timeout = timeout
        self.respect_robots = respect_robots
        self._last: dict[str, float] = {}
        self._delay: dict[str, float] = {}  # host -> robots.txt Crawl-delay in seconds
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._ssl = _ssl_context()

    def _allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                raw = self._raw(f"{base}/robots.txt")
                rp.parse(raw.content.decode("utf-8", "replace").splitlines())
            except AccessDenied:
                rp = None  # robots.txt itself is blocked: the site will refuse everything else too
            except FetchError:
                rp.parse([])  # no robots.txt: everything allowed
            self._robots[base] = rp
            delay = rp.crawl_delay(self.user_agent) if rp is not None else None
            if delay:
                self._delay[parts.netloc] = float(delay)
        rp = self._robots[base]
        if rp is None:
            raise AccessDenied(f"{base} refuses automated requests from this network (robots.txt returned 403)")
        return rp.can_fetch(self.user_agent, url)

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            # robots.txt Crawl-delay where the site sets one (investor.starbucks.com: 10 seconds)
            delay = max(self.min_interval, self._delay.get(host, 0.0)) - (time.monotonic() - last)
            if delay > 0:
                time.sleep(delay)
        self._last[host] = time.monotonic()

    def _raw(self, url: str, headers: dict[str, str] | None = None) -> Response:
        host = urlsplit(url).netloc
        req = urllib.request.Request(  # noqa: S310 - only http(s) URLs from crawlers
            url, headers={"User-Agent": self.user_agent, "Accept-Encoding": "identity", **(headers or {})}
        )
        for attempt in range(self.retries + 1):
            self._wait(host)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl) as resp:  # noqa: S310
                    return Response(url, resp.status, resp.read(), resp.headers.get("Content-Type", ""))
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    raise AccessDenied(f"{url}: 403 Forbidden") from exc
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    pause = retry_after(exc.headers.get("Retry-After"), default=2 ** (attempt + 1))
                    log.warning("%s: HTTP %s, retrying in %.0fs", url, exc.code, pause)
                    time.sleep(min(pause, 60))
                    continue
                raise FetchError(f"{url}: HTTP {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt < self.retries:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise FetchError(f"{url}: {exc}") from exc
        raise FetchError(f"{url}: giving up")  # pragma: no cover

    def get(self, url: str, headers: dict[str, str] | None = None) -> Response:
        """GET ``url``. ``headers`` are sent with this request only (e.g. an API key in ``Authorization``, which
        keeps it out of URLs and logs)."""
        if urlsplit(url).scheme not in ("http", "https"):
            raise FetchError(f"refusing non-HTTP URL {url}")
        if not self._allowed(url):
            raise AccessDenied(f"robots.txt disallows {url}")
        return self._raw(url, headers)
