"""Tests for SSRF protection, redirect validation, and gzip decompression caps."""

import gzip
import unittest
from unittest.mock import patch

from core.net import SSRFBlockedError, _SafeRedirectHandler, _decompress_limited, validate_public_url


class TestNetSSRF(unittest.TestCase):
    def test_blocks_disallowed_schemes(self):
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com/a", ""):
            with self.assertRaises(SSRFBlockedError):
                validate_public_url(bad)

    def test_blocks_private_loopback_cgnat_literals(self):
        blocked = [
            "http://127.0.0.1/admin",
            "http://10.0.0.1/",
            "http://172.16.0.5/",
            "http://192.168.1.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.100.100.200/latest/meta-data/",
            "http://[::1]/",
        ]
        for url in blocked:
            with self.assertRaises(SSRFBlockedError, msg=url):
                validate_public_url(url)

    @patch("core.net.socket.getaddrinfo")
    def test_blocks_dns_resolving_to_private_ip(self, mock_dns):
        mock_dns.return_value = [(2, 1, 6, "", ("192.168.10.5", 80))]
        with self.assertRaises(SSRFBlockedError):
            validate_public_url("https://evil.example.com/path")

    @patch("core.net.socket.getaddrinfo")
    def test_allows_public_ip_resolution(self, mock_dns):
        mock_dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
        self.assertEqual(
            validate_public_url("https://example.com/news"),
            "https://example.com/news",
        )

    def test_redirect_handler_blocks_private_target(self):
        import urllib.request

        handler = _SafeRedirectHandler(validate_ssrf=True)
        req = urllib.request.Request("https://example.com/start")
        with self.assertRaises(SSRFBlockedError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1:8080/secret")

    def test_gzip_decompression_cap_blocks_bomb(self):
        payload = b"A" * (512 * 1024)
        compressed = gzip.compress(payload)
        with self.assertRaises(ValueError):
            _decompress_limited(compressed, "gzip", max_decompressed_bytes=64 * 1024)

    def test_gzip_decompression_allows_within_cap(self):
        payload = b"hello daily briefing" * 100
        compressed = gzip.compress(payload)
        out = _decompress_limited(compressed, "gzip", max_decompressed_bytes=64 * 1024)
        self.assertEqual(out, payload)


if __name__ == "__main__":
    unittest.main()
