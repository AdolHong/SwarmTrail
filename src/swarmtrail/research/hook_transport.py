"""SSRF-resistant transport for approved webhook callbacks."""

import asyncio
import ipaddress
import os
from pathlib import Path
import stat
import re
import socket

import aiohttp
from yarl import URL
from aiohttp.resolver import ThreadedResolver


_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)
_URL = re.compile(r"https://([^/?#]+)(/[^#]*)\Z", re.ASCII)


def _valid_host(host: str) -> bool:
    if not host or len(host) > 253 or host.endswith("."):
        return False
    labels = host.split(".")
    if len(labels) < 2 or any(not _LABEL.fullmatch(label) for label in labels):
        return False
    # Disallow legacy numeric IPv4 spellings and numeric final labels.
    if not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]*[a-z0-9]", labels[-1]):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return False


def _public_numeric(address: str) -> bool:
    try:
        socket.inet_pton(socket.AF_INET6 if ":" in address else socket.AF_INET, address)
        ip = ipaddress.ip_address(address)
    except (OSError, ValueError):
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip not in ipaddress.ip_network("2000::/3") or ip.sixtofour or ip.teredo:
            return False
        if any(ip in ipaddress.ip_network(block) for block in ("2001::/23","3fff::/20")):
            return False
    return (ip.is_global and not ip.is_multicast and not ip.is_unspecified
            and not ip.is_loopback and not ip.is_link_local and not ip.is_reserved)


class _PublicResolver(ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        records = await super().resolve(host, port, family)
        if not records or any(not _public_numeric(record["host"]) for record in records):
            raise OSError("DNS resolution rejected")
        return [dict(record, flags=record.get("flags", 0) | socket.AI_NUMERICHOST)
                for record in records]


class HostNotApproved(ValueError):
    """A well-formed HTTPS destination outside the operator's explicit pin."""


def _read_host(path):
    # Open on every check, including retries. No renaming race or stale allowlist.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            st = os.fstat(stream.fileno())
            if (st.st_mode != stat.S_IFREG | 0o600 or st.st_uid != os.geteuid() or st.st_nlink != 1):
                raise HostNotApproved("private callback pin required")
            value = stream.read(256).decode("ascii").removesuffix("\n")
    except (OSError, UnicodeError):
        raise HostNotApproved("callback pin unavailable") from None
    if not _valid_host(value):
        raise HostNotApproved("invalid callback pin")
    return value


class WebhookTransport:
    def __init__(self, host: str | Path):
        if not isinstance(host, Path) and (not isinstance(host, str) or not host.isascii()
                                          or host != host.lower() or not _valid_host(host)):
            raise ValueError("invalid trusted host")
        self.host = host

    def validate(self, url: str) -> None:
        if not isinstance(url, str) or not url.isascii() or len(url) > 2048:
            raise ValueError("invalid webhook URL")
        if any(ord(ch) <= 0x20 or ord(ch) == 0x7f for ch in url) or "\\" in url:
            raise ValueError("invalid webhook URL")
        match = _URL.fullmatch(url)
        if not match or re.search(r"%(?![a-fA-F0-9]{2})|%(?:0a|0d|00|5c)", url, re.I):
            raise ValueError("invalid webhook URL")
        authority, path = match.groups()
        if not path or not _valid_host(authority):
            raise ValueError("invalid webhook URL")
        expected = _read_host(self.host) if isinstance(self.host, Path) else self.host
        if authority != expected:
            raise HostNotApproved("unapproved callback host")

    async def __call__(self, url: str, body: bytes, headers: dict) -> tuple[int, bytes]:
        self.validate(url)
        verification = str(headers.get("webhook-id", "")).startswith("verify_")
        timeout = aiohttp.ClientTimeout(total=8)
        connector = aiohttp.TCPConnector(resolver=_PublicResolver(), use_dns_cache=False, force_close=True)
        try:
            async with aiohttp.ClientSession(
                connector=connector, connector_owner=True, trust_env=False,
                cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
                timeout=timeout,
            ) as session:
                async with session.post(
                    URL(url, encoded=True), data=body, headers=headers, allow_redirects=False,
                    max_line_size=8190, max_field_size=8190,
                ) as response:
                    if verification and 200 <= response.status < 300:
                        try:
                            await response.content.readexactly(4097)
                        except asyncio.IncompleteReadError as incomplete:
                            return response.status, incomplete.partial
                        raise ValueError("oversized verification response")
                    return response.status, b""
        except asyncio.TimeoutError:
            raise TimeoutError("webhook request timed out") from None
        except (aiohttp.ClientError, OSError):
            raise OSError("webhook request failed") from None
