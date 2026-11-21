"""Sprint 3 tests: SSRF proxy boundaries, transient retries, and Hacker News / source fixes."""

import ssl
import unittest
import urllib.error
import urllib.request
from io import BytesIO
from unittest.mock import MagicMock, patch

from channels.ai_engineering import _fetch_hn_ai, build_hn_algolia_url
from core.net import SSRFBlockedError, _SafeRedirectHandler, fetch_url, validate_public_url


class TestNetProxyAndRetry(unittest.TestCase):
    @patch("core.net.socket.getaddrinfo")
    def test_direct_allows_http_and_https_public_domains(self, mock_dns):
        mock_dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
        self.assertEqual(validate_public_url("https://example.com/a", via_proxy=False), "https://example.com/a")
        self.assertEqual(validate_public_url("http://example.com/b", via_proxy=False), "http://example.com/b")

    def test_blocks_private_ipv4_ipv6_loopback_and_reserved_literals_even_via_proxy(self):
        blocked = [
            "http://127.0.0.1/admin",
            "http://10.0.0.1/",
            "http://172.16.0.5/",
            "http://192.168.1.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.100.100.200/latest/meta-data/",
            "http://[::1]/",
            "http://[fd00::1]/",
            "http://[fe80::1]/",
            "http://localhost/admin",
            "http://metadata.google.internal/",
        ]
        for url in blocked:
            for via_proxy in (False, True):
                with self.assertRaises(SSRFBlockedError, msg=f"{url} via_proxy={via_proxy}"):
                    validate_public_url(url, via_proxy=via_proxy)

    @patch("core.net.socket.getaddrinfo")
    def test_fail_closed_ssrf_proxy_fake_ip_mixed_dns_and_special_ipv6(self, mock_dns):
        import os
        import socket

        # 1. Special-purpose IPv6 (2001::/32) MUST be blocked by default even when via_proxy=True
        mock_dns.return_value = [(10, 1, 6, "", ("2001::6ca0:a63d", 443, 0, 0))]
        for vp in (False, True):
            with self.assertRaises(SSRFBlockedError):
                validate_public_url("https://huggingface.co/blog/feed.xml", via_proxy=vp)

        # 2. Only explicitly configured PROXY_FAKE_IP_RANGES are recognized as Fake-IP when via_proxy=True
        os.environ["PROXY_FAKE_IP_RANGES"] = "198.18.0.0/15"
        try:
            mock_dns.return_value = [(2, 1, 6, "", ("198.18.0.55", 443))]
            self.assertEqual(
                validate_public_url("https://huggingface.co/blog/feed.xml", via_proxy=True),
                "https://huggingface.co/blog/feed.xml",
            )
            with self.assertRaises(SSRFBlockedError):
                validate_public_url("https://huggingface.co/blog/feed.xml", via_proxy=False)
            # Non-fake-ip special IPv6 is STILL blocked even with PROXY_FAKE_IP_RANGES set
            mock_dns.return_value = [(10, 1, 6, "", ("2001::6ca0:a63d", 443, 0, 0))]
            with self.assertRaises(SSRFBlockedError):
                validate_public_url("https://huggingface.co/blog/feed.xml", via_proxy=True)
        finally:
            os.environ.pop("PROXY_FAKE_IP_RANGES", None)

        # 3. Mixed public + non-public DNS results MUST be blocked
        mock_dns.return_value = [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("10.0.0.5", 443)),
        ]
        for vp in (False, True):
            with self.assertRaises(SSRFBlockedError):
                validate_public_url("https://dual.example.com/", via_proxy=vp)

        # 4. DNS failure or empty DNS result MUST fail closed in both direct and proxy modes
        mock_dns.side_effect = socket.gaierror("Name not resolved")
        for vp in (False, True):
            with self.assertRaises(SSRFBlockedError):
                validate_public_url("https://unresolved.example.com/", via_proxy=vp)

        mock_dns.side_effect = None
        mock_dns.return_value = []
        for vp in (False, True):
            with self.assertRaises(SSRFBlockedError):
                validate_public_url("https://empty.example.com/", via_proxy=vp)

    def test_redirect_handler_blocks_all_private_and_ipv6_targets(self):
        for vp in (False, True):
            handler = _SafeRedirectHandler(validate_ssrf=True, via_proxy=vp)
            req = urllib.request.Request("https://example.com/1")
            for target in (
                "http://127.0.0.1/admin",
                "http://10.0.0.1/secret",
                "http://192.168.1.1/",
                "http://[::1]/",
                "http://[fe80::1]/",
                "http://169.254.169.254/latest",
                "file:///etc/passwd",
            ):
                with self.assertRaises(SSRFBlockedError, msg=f"{target} via_proxy={vp}"):
                    handler.redirect_request(req, None, 302, "Found", {}, target)

    @patch("core.net.validate_public_url", return_value="https://blog.google/rss/")
    @patch("core.net.urllib.request.build_opener")
    def test_transient_ssl_error_retries_then_succeeds_while_http_404_does_not_retry(self, mock_opener_fn, _):
        resp_ok = MagicMock()
        resp_ok.__enter__.return_value = resp_ok
        resp_ok.read.side_effect = [b"<rss></rss>", b""]
        resp_ok.headers = {}

        opener = MagicMock()
        opener.open.side_effect = [ssl.SSLEOFError("EOF occurred"), resp_ok]
        mock_opener_fn.return_value = opener

        data = fetch_url("https://blog.google/rss/", retries=1)
        self.assertEqual(data, b"<rss></rss>")
        self.assertEqual(opener.open.call_count, 2)

        # HTTP 404 must NOT retry
        opener.open.reset_mock()
        opener.open.side_effect = urllib.error.HTTPError(
            "https://blog.google/rss/", 404, "Not Found", {}, BytesIO(b"")
        )
        with self.assertRaises(urllib.error.HTTPError):
            fetch_url("https://blog.google/rss/", retries=2)
        self.assertEqual(opener.open.call_count, 1)


class TestHackerNewsFix(unittest.TestCase):
    def test_hn_algolia_url_contains_numeric_timestamp_filter(self):
        url = build_hn_algolia_url(window_hours=48, min_points=15, hits_per_page=50)
        self.assertIn("tags=story", url)
        self.assertIn("numericFilters=created_at_i", url)
        self.assertIn("points%3E15", url)

    @patch("channels.ai_engineering.fetch_json")
    def test_hn_multi_query_dedup_body_relevance_low_point_recall_and_window(self, mock_fetch):
        from core.time_utils import now_shanghai
        recent_iso = now_shanghai().isoformat()
        mock_fetch.side_effect = [
            # Query 1 (high-point stories): one unrelated bread post, one old post, one duplicate ID
            {
                "hits": [
                    {"objectID": "1", "title": "ClawDOS: An AI coding agent for DOS", "url": "https://a.com/1", "points": 56, "num_comments": 12, "created_at": recent_iso},
                    {"objectID": "2", "title": "Best sourdough bread recipe", "url": "https://a.com/2", "points": 120, "num_comments": 40, "created_at": recent_iso},
                    {"objectID": "3", "title": "Old LLM post from 2025", "url": "https://a.com/3", "points": 90, "num_comments": 10, "created_at": "2025-01-01T00:00:00Z"},
                ]
            },
            # Query 2 (low-point AI query): duplicate objectID=1 + low-point title-neutral body-relevant item
            {
                "hits": [
                    {"objectID": "1", "title": "ClawDOS: An AI coding agent for DOS", "url": "https://a.com/1", "points": 56, "num_comments": 12, "created_at": recent_iso},
                    {"objectID": "4", "title": "Show HN: Fast local server", "story_text": "Built an open-source MCP and LLM agent runner", "url": "https://a.com/4", "points": 5, "num_comments": 3, "created_at": recent_iso},
                ]
            },
            # Query 3: empty
            {"hits": []},
        ]
        items = _fetch_hn_ai({"max_items": 20, "tier": 2}, window_hours=48)
        self.assertEqual(len(items), 2)
        self.assertEqual([x.raw_data["objectID"] for x in items], ["1", "4"])

        # Empty valid responses return []
        mock_fetch.side_effect = None
        mock_fetch.return_value = {"hits": []}
        self.assertEqual(_fetch_hn_ai({"max_items": 20, "tier": 2}, window_hours=48), [])

        # All queries failing propagates exception so source_health marks error
        mock_fetch.side_effect = RuntimeError("timeout")
        with self.assertRaises(RuntimeError):
            _fetch_hn_ai({"max_items": 20, "tier": 2}, window_hours=48)

    def test_rss_content_encoded_extracted_when_description_missing(self):
        from channels.ai_engineering import _parse_feed_entries
        from core.time_utils import now_shanghai

        pub_rfc = now_shanghai().strftime("%a, %d %b %Y %H:%M:%S %z")
        xml_sample = f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss xmlns:content="http://purl.org/rss/1.0/modules/content/" version="2.0">
          <channel>
            <item>
              <title>Spring AI 2.1.0 GA</title>
              <link>https://spring.io/blog/2026/11/20/spring-ai-2-1-0</link>
              <pubDate>{pub_rfc}</pubDate>
              <content:encoded>&lt;p&gt;Spring AI 2.1.0 adds MCP 2026-07-28 support.&lt;/p&gt;</content:encoded>
            </item>
          </channel>
        </rss>"""
        parsed = _parse_feed_entries(
            xml_sample,
            source_name="Spring Releases",
            category="框架与工具发布",
            tier=1,
            window_hours=48,
            max_items=5,
        )
        self.assertEqual(len(parsed), 1)
        self.assertIn("MCP 2026-07-28", parsed[0].content)

    def test_wscn_noise_filter_drops_entertainment_but_keeps_macro(self):
        from channels.global_news import _is_wscn_noise

        self.assertTrue(_is_wscn_noise("《GTA6》带动PS5价格持续上涨", "Pro版本涨至1.6万元"))
        self.assertTrue(_is_wscn_noise("某品牌汽车开启全国大规模交付", "单月交付破万"))
        self.assertFalse(_is_wscn_noise("美联储主席谈利率路径与关税冲击", "市场关注后续CPI数据"))
        self.assertFalse(_is_wscn_noise("国产算力芯片完成新版大模型适配", "涉及游戏与视频推理场景"))


if __name__ == "__main__":
    unittest.main()
