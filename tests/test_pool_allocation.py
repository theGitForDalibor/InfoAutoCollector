"""Sprint 2 tests: source-aware candidate pool allocation & GitHub per-repo release dedup."""

import unittest
from collections import Counter

from channels.ai_engineering import _select_repo_releases
from core.dedup import deduplicate_items
from core.models import NewsItem
from core.pool import build_candidate_pool


class TestPoolAllocation(unittest.TestCase):
    def test_short_high_value_source_not_starved_by_long_volume_source(self):
        items = []
        # High-volume long-text source (25 items, 1000 chars each)
        for i in range(25):
            items.append(
                NewsItem(
                    id=f"wscn_{i:02d}",
                    title=f"WSCN Headline {i}",
                    content="A" * 1000,
                    url=f"https://wscn.example.com/{i}",
                    source_name="华尔街见闻",
                    source_tier=1,
                    published_at=f"2026-11-21T12:{i:02d}:00+08:00",
                )
            )
        # Low-volume short-text authoritative source (5 items, 60 chars each)
        for i in range(5):
            items.append(
                NewsItem(
                    id=f"un_{i:02d}",
                    title=f"UN Resolution {i}",
                    content="Short official summary",
                    url=f"https://un.example.org/{i}",
                    source_name="联合国新闻",
                    source_tier=1,
                    published_at=f"2026-11-21T10:{i:02d}:00+08:00",
                )
            )
        # Medium-volume Tier 2 source (6 items)
        for i in range(6):
            items.append(
                NewsItem(
                    id=f"kyodo_{i:02d}",
                    title=f"Kyodo Report {i}",
                    content="Medium summary text",
                    url=f"https://kyodo.example.net/{i}",
                    source_name="共同社",
                    source_tier=2,
                    published_at=f"2026-11-21T09:{i:02d}:00+08:00",
                )
            )

        profile = {
            "candidate_pool_size": 20,
            "pool_config": {"min_per_source": 3, "max_source_share": 0.55},
        }
        pool, report = build_candidate_pool(items, profile)
        counts = Counter(x.source_name for x in pool)

        self.assertLessEqual(len(pool), 20)
        # Short UN News must get all 5 or at least min_per_source=3
        self.assertGreaterEqual(counts["联合国新闻"], 3)
        # Kyodo must get at least min_per_source=3
        self.assertGreaterEqual(counts["共同社"], 3)
        # WSCN capped at int(20 * 0.55) = 11
        self.assertLessEqual(counts["华尔街见闻"], 11)
        # Deterministic output on second call
        pool2, _ = build_candidate_pool(items, profile)
        self.assertEqual([x.id for x in pool], [x.id for x in pool2])

    def test_dynamic_fill_uses_remaining_budget_when_other_sources_small(self):
        items = [
            NewsItem(id=f"s1_{i}", title=f"S1 {i}", content="x", url=f"https://a.com/{i}", source_name="S1", source_tier=1)
            for i in range(15)
        ] + [
            NewsItem(id="s2_0", title="S2 0", content="y", url="https://b.com/0", source_name="S2", source_tier=1)
        ]
        profile = {"candidate_pool_size": 10, "pool_config": {"min_per_source": 2, "max_source_share": 0.9}}
        pool, _ = build_candidate_pool(items, profile)
        self.assertEqual(len(pool), 10)
        counts = Counter(x.source_name for x in pool)
        self.assertEqual(counts["S2"], 1)
        self.assertEqual(counts["S1"], 9)

    def test_cross_source_duplicates_merged_before_pool_allocation(self):
        items = [
            NewsItem(id="a1", title="Federal Reserve cuts interest rates by 25 bps", content="short", url="https://a.com/1", source_name="SourceA", source_tier=1),
            NewsItem(id="b1", title="Federal Reserve cuts interest rates by 25 bps today", content="longer body text", url="https://b.com/1", source_name="SourceB", source_tier=2),
        ]
        deduped = deduplicate_items(items)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].source_name, "SourceA")
        self.assertIn("SourceB", deduped[0].corroboration_sources)

    def test_github_per_repo_release_dedup_keeps_latest_feature_and_security_and_handles_invalid_dates(self):
        latest = NewsItem(
            id="r1",
            title="spring-ai 发布 v2.1.0",
            content="Normal feature release",
            url="https://github.com/spring-projects/spring-ai/releases/tag/v2.1.0",
            source_name="GitHub Releases",
            published_at="2026-11-21T10:00:00+08:00",
        )
        older_trivial_patch = NewsItem(
            id="r2",
            title="spring-ai 发布 v2.0.3",
            content="Bump version and fix typo",
            url="https://github.com/spring-projects/spring-ai/releases/tag/v2.0.3",
            source_name="GitHub Releases",
            published_at="2026-11-20T10:00:00+08:00",
        )
        older_feature = NewsItem(
            id="r3",
            title="spring-ai 发布 v2.0.0",
            content="Major feat: add MCP client architecture and memory support",
            url="https://github.com/spring-projects/spring-ai/releases/tag/v2.0.0",
            source_name="GitHub Releases",
            published_at="2026-11-19T10:00:00+08:00",
        )
        older_security = NewsItem(
            id="r4",
            title="spring-ai 发布 v1.9.9",
            content="Critical security advisory for CVE-2026-1234",
            url="https://github.com/spring-projects/spring-ai/releases/tag/v1.9.9",
            source_name="GitHub Releases",
            published_at="not-a-valid-date",
        )
        # With max_per_repo=2, keeps latest (r1) + substantive feature (r3), skips trivial patch (r2), caps at 2
        kept = _select_repo_releases([older_trivial_patch, latest, older_feature, older_security], max_per_repo=2)
        self.assertEqual([x.id for x in kept], ["r1", "r3"])

        # Invalid date alone does not crash sorting and still keeps latest valid item first
        kept_with_sec = _select_repo_releases([older_security, latest], max_per_repo=2)
        self.assertEqual([x.id for x in kept_with_sec], ["r1", "r4"])


if __name__ == "__main__":
    unittest.main()
