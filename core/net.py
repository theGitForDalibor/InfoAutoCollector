"""SSRF-safe HTTP/HTTPS networking utilities with streaming decompression caps."""

import gzip
import ipaddress
import json
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any, Dict, Optional

from core.config import get_proxy_url

logger = logging.getLogger("daily_briefing.net")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


class SSRFBlockedError(ValueError):
    """Raised when a URL resolves to a disallowed scheme or non-public IP."""


def _is_public_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        ip_obj = ip_obj.ipv4_mapped
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return False
    return True


def validate_public_url(url: str) -> str:
    """Validate URL scheme (http/https) and ensure DNS resolves only to public IPs."""
    if not url or not isinstance(url, str):
        raise SSRFBlockedError("Empty URL")
    parsed = urllib.parse.urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise SSRFBlockedError(f"Disallowed URL scheme: {scheme!r}")
    hostname = parsed.hostname
    if not hostname:
        raise SSRFBlockedError(f"Missing hostname in URL: {url!r}")

    # Direct IP literal check first
    try:
        ip_literal = ipaddress.ip_address(hostname)
        if not _is_public_ip(ip_literal):
            raise SSRFBlockedError(f"Blocked non-public IP literal: {hostname}")
        return url
    except ValueError:
        pass

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for {hostname}: {exc}") from exc

    if not addr_info:
        raise SSRFBlockedError(f"No addresses resolved for {hostname}")

    for _, _, _, _, sockaddr in addr_info:
        ip_str = sockaddr[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise SSRFBlockedError(f"Invalid resolved IP {ip_str!r}") from exc
        if not _is_public_ip(ip_obj):
            raise SSRFBlockedError(
                f"Blocked non-public resolved IP {ip_str} for host {hostname}"
            )
    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect target against SSRF rules before following."""

    def __init__(self, validate_ssrf: bool = True):
        self.validate_ssrf = validate_ssrf

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        if self.validate_ssrf:
            validate_public_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _decompress_limited(raw: bytes, encoding: str, max_decompressed_bytes: int) -> bytes:
    """Stream-decompress gzip/deflate payloads with a strict output byte cap."""
    enc = (encoding or "").lower()
    is_gzip = "gzip" in enc or raw[:2] == b"\x1f\x8b"
    is_deflate = "deflate" in enc and not is_gzip
    if not (is_gzip or is_deflate):
        if len(raw) > max_decompressed_bytes:
            raise ValueError(f"Payload exceeds max_decompressed_bytes ({max_decompressed_bytes})")
        return raw

    wbits = 16 + zlib.MAX_WBITS if is_gzip else zlib.MAX_WBITS
    decomp = zlib.decompressobj(wbits)
    out = bytearray()
    chunk_size = 65536
    try:
        for i in range(0, len(raw), chunk_size):
            piece = decomp.decompress(raw[i : i + chunk_size], max_decompressed_bytes - len(out) + 1)
            out.extend(piece)
            if len(out) > max_decompressed_bytes:
                raise ValueError(
                    f"Decompressed payload exceeds cap ({max_decompressed_bytes} bytes)"
                )
        tail = decomp.flush(max_decompressed_bytes - len(out) + 1)
        out.extend(tail)
        if len(out) > max_decompressed_bytes:
            raise ValueError(
                f"Decompressed payload exceeds cap ({max_decompressed_bytes} bytes)"
            )
        return bytes(out)
    except zlib.error:
        if is_gzip:
            # Fallback to stdlib gzip only when small enough
            data = gzip.decompress(raw)
            if len(data) > max_decompressed_bytes:
                raise ValueError(
                    f"Decompressed payload exceeds cap ({max_decompressed_bytes} bytes)"
                )
            return data
        raise


def fetch_url(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
    use_proxy: bool = False,
    max_bytes: int = 2 * 1024 * 1024,
    max_decompressed_bytes: int = 4 * 1024 * 1024,
    validate_ssrf: bool = True,
) -> bytes:
    """Fetch URL bytes with SSRF protection, optional proxy, and byte/decompression caps."""
    if validate_ssrf:
        validate_public_url(url)

    merged_headers = dict(DEFAULT_HEADERS)
    if headers:
        merged_headers.update(headers)

    handlers = [_SafeRedirectHandler(validate_ssrf=validate_ssrf)]
    proxy_url = get_proxy_url() if use_proxy else ""
    if use_proxy and proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))

    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=merged_headers)

    with opener.open(req, timeout=timeout) as resp:
        chunks = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response exceeded max_bytes ({max_bytes}) for {url}")
            chunks.append(chunk)
        raw = b"".join(chunks)
        encoding = resp.headers.get("Content-Encoding", "")
        return _decompress_limited(raw, encoding, max_decompressed_bytes)


def fetch_text(
    url: str,
    encoding: str = "utf-8",
    **kwargs: Any,
) -> str:
    data = fetch_url(url, **kwargs)
    return data.decode(encoding, errors="replace")


def fetch_json(url: str, **kwargs: Any) -> Any:
    text = fetch_text(url, **kwargs)
    return json.loads(text)
