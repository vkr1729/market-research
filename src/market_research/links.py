"""Open a cited page safely and check that it says what the essay claims."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import unicodedata
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

MAX_BYTES, MAX_HOPS, TIMEOUT = 3_000_000, 5, 15
AGENT = "Mozilla/5.0 (compatible; link-check/1.0)"  # generic on purpose: no name, no email


def _resolve(host: str) -> list[str]:
    return [i[4][0].split("%", 1)[0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]


def public_url(url: str, resolve: Callable[[str], list[str]] | None = None) -> bool:
    """True only when every address behind the host is on the public internet. An unknown host is not public."""
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in url):
        return False
    try:
        p = urlsplit(url)
        if p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None or p.port not in (None, 443):
            return False
        nat64 = ipaddress.ip_network("64:ff9b::/96")
        addrs = (resolve or _resolve)(p.hostname)
        if not addrs:
            return False
        for a in addrs:
            ip = ipaddress.ip_address(a)
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                return False
            if isinstance(ip, ipaddress.IPv6Address) and ip in nat64:
                return False
        return True
    except (ValueError, OSError):
        return False


def normal(text: str) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(text)).translate(
        {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2010: "-", 0x2011: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-", 0x2212: "-", 0xAD: None})
    return re.sub(r"\s+", " ", text).strip().casefold()


def has_quote(page: str, quote: str) -> bool:
    visible = re.sub(r"(?s)<[^>]+>", " ", re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", page))
    want = normal(quote).strip(" .\"'")
    squeeze = lambda s: re.sub(r"\s+([,.;:%)])", r"\1", normal(s))  # noqa: E731 — tags removed mid-word leave gaps
    return bool(want) and (want in squeeze(visible) or want in normal(re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), page)))


def check_link(url: str, quote: str, get: Callable[..., Any], resolve: Callable[[str], list[str]] | None = None) -> tuple[str, str]:
    """('verified' | 'quote_missing' | 'blocked' | 'dead' | 'refused', final url). `get` is requests.get."""
    for _ in range(MAX_HOPS + 1):
        if not public_url(url, resolve):
            return "refused", url
        try:
            with get(url, timeout=TIMEOUT, stream=True, allow_redirects=False, headers={"User-Agent": AGENT}) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = r.headers.get("Location")
                    if not loc:
                        return "blocked", url
                    url = urljoin(url, loc)
                    continue
                if 300 <= r.status_code < 400:
                    return "blocked", url
                if r.status_code in (404, 410):
                    return "dead", url
                if r.status_code >= 400:
                    return "blocked", url
                body = b""
                for chunk in r.iter_content(65536):
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                ctype = str(r.headers.get("Content-Type") or "")
                charset = None
                if m := re.search(r"charset=([^\s;]+)", ctype, re.I):
                    charset = m.group(1).strip("\"'")
                elif r.encoding and r.encoding.lower() != "iso-8859-1":
                    charset = r.encoding
                try:
                    decoded = body.decode(charset or "utf-8", "replace")
                except LookupError:
                    decoded = body.decode("utf-8", "replace")
                return ("verified" if has_quote(decoded, quote) else "quote_missing"), url
        except OSError:  # requests' own exceptions are OSErrors: timeout, TLS or connection trouble
            return "blocked", url
    return "blocked", url
