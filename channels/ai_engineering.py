"""AI & Engineering channel collector (GitHub Releases, AI Blogs RSS/Atom, HN, arXiv)."""

import logging
import os
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import timedelta
from typing import Any, Dict, List, Tuple

from core.models import NewsItem
from core.net import fetch_json, fetch_text
from core.time_utils import clean_html, generate_id, now_shanghai, parse_datetime

logger = logging.getLogger("daily_briefing.channels.ai")

_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def _within_window(pub_dt, window_hours: int) -> bool:
    if pub_dt is None:
        return True
    now = now_shanghai()
    if pub_dt > now + timedelta(hours=1):
        return False
    return pub_dt >= now - timedelta(hours=window_hours)


_IMPORTANT_RELEASE_KEYWORDS = (
    "security",
    "cve-",
    "vulnerability",
    "breaking change",
    "breaking:",
    "critical",
    "advisory",
    "hotfix",
    "feat",
    "feature",
    "support",
    "architect",
    "major",
    "performance",
    "memory",
    "mcp",
    "bugfix",
    "fix:",
    "fixes",
)
_TRIVIAL_RELEASE_KEYWORDS = ("typo", "bump version", "chore:", "docs:", "readme")


def _safe_pub_timestamp(item: NewsItem) -> float:
    try:
        dt = parse_datetime(item.published_at)
        return dt.timestamp() if dt is not None else 0.0
    except Exception:
        return 0.0


def _is_substantive_release(item: NewsItem) -> bool:
    haystack = f"{item.title} {item.content}".lower()
    if any(kw in haystack for kw in _IMPORTANT_RELEASE_KEYWORDS):
        return True
    if len((item.content or "").strip()) >= 120 and not any(
        tk in haystack for tk in _TRIVIAL_RELEASE_KEYWORDS
    ):
        return True
    return False


def _select_repo_releases(repo_items: List[NewsItem], max_per_repo: int = 2) -> List[NewsItem]:
    """Prefer latest release per repo; keep up to max_per_repo if older ones carry substantive changes."""
    if not repo_items:
        return []
    cap = max(1, int(max_per_repo))
    indexed = list(enumerate(repo_items))
    # Sort descending by valid timestamp while preserving original API order when timestamps are missing/invalid
    indexed.sort(key=lambda pair: (-_safe_pub_timestamp(pair[1]), pair[0]))
    ordered = [pair[1] for pair in indexed]

    kept = [ordered[0]]
    for older in ordered[1:]:
        if len(kept) >= cap:
            break
        if _is_substantive_release(older):
            kept.append(older)
    return kept


def _fetch_github_releases(cfg: Dict[str, Any], repos: List[str], window_hours: int) -> List[NewsItem]:
    items: List[NewsItem] = []
    use_proxy = bool(cfg.get("use_proxy", False))
    headers = {"Accept": "application/vnd.github+json"}
    gh_token = os.getenv("GITHUB_TOKEN", "").strip()
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    for repo in repos:
        url = f"https://api.github.com/repos/{repo}/releases?per_page=3"
        try:
            releases = fetch_json(url, headers=headers, timeout=12, use_proxy=use_proxy)
        except Exception as exc:
            logger.debug("GitHub releases failed for %s: %s", repo, exc)
            continue
        if not isinstance(releases, list):
            continue
        repo_items: List[NewsItem] = []
        for rel in releases:
            if rel.get("draft"):
                continue
            pub_dt = parse_datetime(rel.get("published_at") or rel.get("created_at"))
            if not _within_window(pub_dt, window_hours):
                continue
            tag = rel.get("tag_name") or ""
            title = f"{repo} 发布 {rel.get('name') or tag}".strip()
            link = rel.get("html_url") or f"https://github.com/{repo}/releases"
            body = clean_html(rel.get("body") or "")[:900]
            repo_items.append(
                NewsItem(
                    id=generate_id("gh", f"{repo}:{tag}:{link}"),
                    title=title,
                    content=body,
                    url=link,
                    source_name="GitHub Releases",
                    source_tier=int(cfg.get("tier", 1)),
                    category="框架与工具发布",
                    published_at=pub_dt.isoformat() if pub_dt else "",
                    collected_at=now_shanghai().isoformat(),
                )
            )
        items.extend(_select_repo_releases(repo_items, max_per_repo=int(cfg.get("max_per_repo", 2))))
    return items


_RSS_CONTENT_NS = {"content": "http://purl.org/rss/1.0/modules/content/"}


def _parse_feed_entries(
    xml_text: str,
    source_name: str,
    category: str,
    tier: int,
    window_hours: int,
    max_items: int,
) -> List[NewsItem]:
    root = ET.fromstring(xml_text)
    items: List[NewsItem] = []

    # RSS 2.0 (supports both <description> and <content:encoded>)
    for node in root.findall(".//item"):
        title = clean_html(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        raw_desc = (
            node.findtext("description")
            or node.findtext("content:encoded", default="", namespaces=_RSS_CONTENT_NS)
            or ""
        )
        desc = clean_html(raw_desc)
        pub_dt = parse_datetime(node.findtext("pubDate"))
        if not _within_window(pub_dt, window_hours) or not title or not link:
            continue
        items.append(
            NewsItem(
                id=generate_id("aifeed", link),
                title=title,
                content=desc[:900],
                url=link,
                source_name=source_name,
                source_tier=tier,
                category=category,
                published_at=pub_dt.isoformat() if pub_dt else "",
                collected_at=now_shanghai().isoformat(),
            )
        )
        if len(items) >= max_items:
            return items

    # Atom
    for entry in root.findall(".//atom:entry", _ATOM_NS):
        title = clean_html(entry.findtext("atom:title", default="", namespaces=_ATOM_NS))
        link_el = entry.find("atom:link[@rel='alternate']", _ATOM_NS) or entry.find("atom:link", _ATOM_NS)
        link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        summary = clean_html(
            entry.findtext("atom:summary", default="", namespaces=_ATOM_NS)
            or entry.findtext("atom:content", default="", namespaces=_ATOM_NS)
        )
        pub_dt = parse_datetime(
            entry.findtext("atom:updated", default="", namespaces=_ATOM_NS)
            or entry.findtext("atom:published", default="", namespaces=_ATOM_NS)
        )
        if not _within_window(pub_dt, window_hours) or not title or not link:
            continue
        items.append(
            NewsItem(
                id=generate_id("aifeed", link),
                title=title,
                content=summary[:900],
                url=link,
                source_name=source_name,
                source_tier=tier,
                category=category,
                published_at=pub_dt.isoformat() if pub_dt else "",
                collected_at=now_shanghai().isoformat(),
            )
        )
        if len(items) >= max_items:
            break
    return items


_HN_AI_KEYWORDS = (
    "ai",
    "llm",
    "agent",
    "gpt",
    "claude",
    "gemini",
    "deepseek",
    "openai",
    "anthropic",
    "model",
    "mcp",
    "rag",
    "langchain",
    "langgraph",
    "vllm",
    "ollama",
    "coding",
    "inference",
    "benchmark",
    "eval",
)


def build_hn_algolia_url(
    window_hours: int,
    min_points: int = 15,
    hits_per_page: int = 30,
    query: str = "",
) -> str:
    cutoff_ts = int(now_shanghai().timestamp() - window_hours * 3600)
    filter_expr = f"created_at_i>{cutoff_ts},points>{min_points}" if min_points > 0 else f"created_at_i>{cutoff_ts}"
    numeric_filters = urllib.parse.quote(filter_expr)
    q_part = f"&query={urllib.parse.quote(query)}" if query else ""
    return (
        "https://hn.algolia.com/api/v1/search_by_date"
        f"?tags=story{q_part}&numericFilters={numeric_filters}&hitsPerPage={hits_per_page}"
    )


def _is_hn_ai_relevant(title: str, body_text: str = "", url: str = "") -> bool:
    combined = f" {(title or '').lower()} {(body_text or '').lower()} {(url or '').lower()} "
    for kw in _HN_AI_KEYWORDS:
        if len(kw) <= 3:
            if (
                f" {kw} " in combined
                or f"{kw}:" in combined
                or f"({kw})" in combined
                or f"{kw}-" in combined
                or f"/{kw}" in combined
            ):
                return True
        elif kw in combined:
            return True
    return False


def _fetch_hn_ai(cfg: Dict[str, Any], window_hours: int) -> List[NewsItem]:
    max_items = int(cfg.get("max_items", 20))
    min_points = int(cfg.get("min_points", 15))
    use_proxy = bool(cfg.get("use_proxy", False))

    urls = [
        build_hn_algolia_url(window_hours=window_hours, min_points=min_points, hits_per_page=30, query=""),
        build_hn_algolia_url(window_hours=window_hours, min_points=0, hits_per_page=25, query="AI agent LLM MCP"),
        build_hn_algolia_url(window_hours=window_hours, min_points=0, hits_per_page=25, query="RAG coding agent vLLM LangGraph"),
    ]

    hits_by_id: Dict[str, Dict[str, Any]] = {}
    succeeded_queries = 0
    last_exc: Exception | None = None

    for url in urls:
        try:
            data = fetch_json(url, timeout=12, use_proxy=use_proxy, retries=1)
            succeeded_queries += 1
            for hit in (data or {}).get("hits") or []:
                oid = str(hit.get("objectID") or "").strip()
                if oid and oid not in hits_by_id:
                    hits_by_id[oid] = hit
        except Exception as exc:
            last_exc = exc
            logger.warning("HN Algolia query failed (%s): %s", url, exc)

    if succeeded_queries == 0 and last_exc is not None:
        raise last_exc

    ranked: List[Tuple[int, NewsItem]] = []
    for oid, hit in hits_by_id.items():
        pub_dt = parse_datetime(hit.get("created_at"))
        if not _within_window(pub_dt, window_hours):
            continue
        title = clean_html(hit.get("title") or "")
        story_text = clean_html(hit.get("story_text") or "")
        link = hit.get("url") or f"https://news.ycombinator.com/item?id={oid}"
        if not title or not _is_hn_ai_relevant(title, story_text, link):
            continue
        points = int(hit.get("points") or 0)
        comments = int(hit.get("num_comments") or 0)
        snippet = f" ({story_text[:240]})" if story_text else ""
        ranked.append(
            (
                points + comments * 2,
                NewsItem(
                    id=generate_id("hn", oid or link),
                    title=title,
                    content=f"Hacker News 讨论：{points} points, {comments} comments.{snippet}",
                    url=link,
                    source_name="Hacker News",
                    source_tier=int(cfg.get("tier", 2)),
                    category="工程社区讨论",
                    published_at=pub_dt.isoformat() if pub_dt else "",
                    collected_at=now_shanghai().isoformat(),
                    raw_data={"points": points, "comments": comments, "objectID": oid},
                ),
            )
        )

    ranked.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [pair[1] for pair in ranked[:max_items]]


def _fetch_arxiv(cfg: Dict[str, Any], window_hours: int) -> List[NewsItem]:
    max_items = int(cfg.get("max_items", 15))
    use_proxy = bool(cfg.get("use_proxy", False))
    url = (
        "https://export.arxiv.org/api/query"
        "?search_query=cat:cs.AI+OR+cat:cs.CL&sortBy=submittedDate&sortOrder=descending"
        f"&max_results={max_items}"
    )
    xml_text = fetch_text(url, timeout=15, use_proxy=use_proxy)
    return _parse_feed_entries(
        xml_text,
        source_name="arXiv cs.AI/CL",
        category="前沿论文",
        tier=int(cfg.get("tier", 2)),
        window_hours=window_hours,
        max_items=max_items,
    )


def collect_ai_engineering(
    profile: Dict[str, Any],
) -> Tuple[List[NewsItem], Dict[str, Any], bool]:
    """Collect AI & Engineering updates serially based on profile configuration."""
    sources_cfg = profile.get("sources", {})
    window_hours = int(profile.get("window_hours", 48))
    all_items: List[NewsItem] = []
    source_health: Dict[str, Any] = {}
    any_incomplete = False

    # 1. GitHub Releases
    gh_cfg = sources_cfg.get("github_releases", {"enabled": True})
    if gh_cfg.get("enabled", True):
        try:
            repos = profile.get("github_repos", [])
            fetched = _fetch_github_releases(gh_cfg, repos, window_hours)
            all_items.extend(fetched)
            source_health["github_releases"] = {"status": "ok", "count": len(fetched)}
        except Exception as exc:
            any_incomplete = True
            source_health["github_releases"] = {"status": "error", "count": 0, "error": str(exc)[:180]}
    else:
        source_health["github_releases"] = {"status": "disabled", "count": 0}

    # 2. RSS/Atom AI Blogs
    blogs_cfg = sources_cfg.get("rss_blogs", {"enabled": True})
    if blogs_cfg.get("enabled", True):
        blog_count = 0
        blog_errors = 0
        for feed in profile.get("rss_feeds", []):
            if not feed.get("enabled", True):
                continue
            try:
                xml_text = fetch_text(
                    feed["url"],
                    timeout=15,
                    use_proxy=bool(feed.get("use_proxy", False)),
                )
                parsed = _parse_feed_entries(
                    xml_text,
                    source_name=feed.get("name", feed.get("id", "AI Blog")),
                    category=feed.get("category", "官方博客与研究"),
                    tier=int(blogs_cfg.get("tier", 1)),
                    window_hours=window_hours,
                    max_items=int(blogs_cfg.get("max_items_per_feed", 8)),
                )
                all_items.extend(parsed)
                blog_count += len(parsed)
            except Exception as exc:
                blog_errors += 1
                logger.warning("AI RSS feed %s failed: %s", feed.get("id"), exc)
        source_health["rss_blogs"] = {
            "status": "partial" if blog_errors else "ok",
            "count": blog_count,
            "errors": blog_errors,
        }
    else:
        source_health["rss_blogs"] = {"status": "disabled", "count": 0}

    # 3. Hacker News
    hn_cfg = sources_cfg.get("hacker_news", {"enabled": True})
    if hn_cfg.get("enabled", True):
        try:
            fetched = _fetch_hn_ai(hn_cfg, window_hours)
            all_items.extend(fetched)
            source_health["hacker_news"] = {"status": "ok", "count": len(fetched)}
        except Exception as exc:
            any_incomplete = True
            source_health["hacker_news"] = {"status": "error", "count": 0, "error": str(exc)[:180]}
    else:
        source_health["hacker_news"] = {"status": "disabled", "count": 0}

    # 4. arXiv
    arxiv_cfg = sources_cfg.get("arxiv", {"enabled": True})
    if arxiv_cfg.get("enabled", True):
        try:
            fetched = _fetch_arxiv(arxiv_cfg, window_hours)
            all_items.extend(fetched)
            source_health["arxiv"] = {"status": "ok", "count": len(fetched)}
        except Exception as exc:
            any_incomplete = True
            source_health["arxiv"] = {"status": "error", "count": 0, "error": str(exc)[:180]}
    else:
        source_health["arxiv"] = {"status": "disabled", "count": 0}

    return all_items, source_health, any_incomplete
