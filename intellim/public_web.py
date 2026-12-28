"""Bounded, public-only HTML reads for untrusted discovery suggestions."""

import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx


def public_url(raw, domain=None):
    if not raw or len(raw) > 1024 or "\\" in raw or any(ord(c) < 32 for c in raw):
        raise ValueError("Invalid public URL")
    parts = urlsplit(raw)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or parts.netloc.lower() not in (host, host + ":443")
        or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", host)
        or host.endswith((".internal", ".localhost", ".local", ".invalid", ".test"))
        or (domain and host != domain and not host.endswith("." + domain))
    ):
        raise ValueError("Expected a public HTTPS page on the same domain")
    return str(httpx.URL("https://" + host + (parts.path or "/")))


def domain_of(url):
    return urlsplit(public_url(url)).hostname.removeprefix("www.")


def public_ip(host, attempt=0):
    addresses = [
        ipaddress.ip_address(row[4][0])
        for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or (ip.version == 6 and ip.ipv4_mapped)
        for ip in addresses
    ):
        raise ValueError("Non-public destination")
    # Try another validated CDN address when one edge resets the connection.
    choices = (
        list(dict.fromkeys(ip for ip in addresses if ip.version == 4)) or addresses
    )
    return str(choices[attempt % len(choices)])


def read_page(url, domain):
    for attempt in range(3):
        try:
            return read_once(url, domain, attempt)
        except (httpx.ConnectError, httpx.ReadError, httpx.TimeoutException) as exc:
            if attempt == 2 or "CERTIFICATE_VERIFY_FAILED" in str(exc):
                raise


def read_once(url, domain, attempt):
    for _ in range(4):
        url = public_url(url, domain)
        target = httpx.URL(url)
        # Pin the checked address for this request. Keep certificate checks and Host
        # bound to the original name, and validate every redirect independently.
        address = public_ip(target.host, attempt)
        with (
            httpx.Client(
                timeout=8,
                trust_env=False,
            ) as client,
            client.stream(
                "GET",
                target.copy_with(host=address),
                headers={
                    "Host": target.host,
                    "User-Agent": "IntelliM-Radar/1.0",
                    "Accept": "text/html",
                    "Accept-Encoding": "identity",
                },
                extensions={"sni_hostname": target.host},
            ) as response,
        ):
            if response.has_redirect_location:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            if "html" not in response.headers.get("content-type", "").lower():
                raise ValueError("Expected HTML")
            content = bytearray()
            for chunk in response.iter_bytes(65536):
                content.extend(chunk)
                if len(content) > 5_000_000:
                    raise ValueError("Page too large")
            return url, content.decode("utf8", errors="replace")
    raise ValueError("Too many redirects")
