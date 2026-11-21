"""Global News channel collector (WSCN, Sina Global/Diplomacy, UN News, Kyodo, Jiemian)."""

import logging
import xml.etree.ElementTree as ET
from datetime import timedelta
from typing import Any, Dict, List, Tuple

from core.models import NewsItem
from core.net import fetch_json, fetch_url
from core.time_utils import clean_html, generate_id, now_shanghai, parse_datetime

logger = logging.getLogger("daily_briefing.channels.global")


def _within_window(pub_dt, window_hours: int) -> bool:
    if pub_dt is None:
        return True
    now = now_shanghai()
    if pub_dt > now + timedelta(hours=1):
        return False
    return pub_dt >= now - timedelta(hours=window_hours)


_WSCN_NOISE_KEYWORDS = (
    "gta6",
    "ps5",
    "游戏",
    "票房",
    "演唱会",
    "综艺",
    "明星",
    "体育",
    "首金",
    "大乐透",
    "双色球",
    "开启交付",
    "大规模交付",
    "大定",
    "涨停",
    "跌停",
    "龙虎榜",
)
_WSCN_MACRO_OVERRIDE = (
    "央行",
    "美联储",
    "利率",
    "关税",
    "制裁",
    "停火",
    "外交",
    "峰会",
    "芯片",
    "算力",
    "能源",
    "原油",
    "黄金",
    "国债",
    "gdp",
    "cpi",
)


def _is_wscn_noise(title: str, content: str) -> bool:
    text = f"{title} {content}".lower()
    if any(mk in text for mk in _WSCN_MACRO_OVERRIDE):
        return False
    return any(nk in text for nk in _WSCN_NOISE_KEYWORDS)


def _fetch_wscn(cfg: Dict[str, Any], window_hours: int) -> Tuple[List[NewsItem], bool]:
    items: List[NewsItem] = []
    max_pages = int(cfg.get("max_pages", 6))
    max_items = int(cfg.get("max_items", 60))
    use_proxy = bool(cfg.get("use_proxy", False))
    cursor = ""
    seen_cursors = set()
    cutoff = now_shanghai() - timedelta(hours=window_hours)
    reached_cutoff = False

    for _ in range(max_pages):
        url = (
            "https://api-one-wscn.awtmt.com/apiv1/content/lives"
            f"?channel=global-channel&client=pc&limit=20&cursor={cursor}"
        )
        data = fetch_json(url, timeout=15, use_proxy=use_proxy)
        block = (data or {}).get("data") or {}
        rows = block.get("items") or []
        if not rows:
            reached_cutoff = True
            break
        for row in rows:
            pub_dt = parse_datetime(row.get("display_time"))
            if pub_dt and pub_dt < cutoff:
                reached_cutoff = True
                continue
            if not _within_window(pub_dt, window_hours):
                continue
            title = clean_html(row.get("title") or "")
            content = clean_html(row.get("content_text") or row.get("content") or "")
            if not title:
                title = content[:72]
            if _is_wscn_noise(title, content):
                continue
            link = row.get("uri") or f"https://wallstreetcn.com/live/global/{row.get('id', '')}"
            items.append(
                NewsItem(
                    id=generate_id("wscn", f"{row.get('id', '')}:{link}"),
                    title=title,
                    content=content,
                    url=link,
                    source_name="华尔街见闻",
                    source_tier=int(cfg.get("tier", 1)),
                    category="宏观金融",
                    published_at=pub_dt.isoformat() if pub_dt else "",
                    collected_at=now_shanghai().isoformat(),
                )
            )
            if len(items) >= max_items:
                break
        if len(items) >= max_items or reached_cutoff:
            break
        next_cursor = str(block.get("next_cursor") or "")
        if not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    window_incomplete = not reached_cutoff and len(items) < max_items
    return items, window_incomplete


def _fetch_sina_roll(
    cfg: Dict[str, Any],
    source_name: str,
    category: str,
    lid: str,
    window_hours: int,
) -> Tuple[List[NewsItem], bool]:
    items: List[NewsItem] = []
    max_pages = int(cfg.get("max_pages", 4))
    max_items = int(cfg.get("max_items", 40))
    use_proxy = bool(cfg.get("use_proxy", False))
    cutoff = now_shanghai() - timedelta(hours=window_hours)
    reached_cutoff = False

    for page in range(1, max_pages + 1):
        url = (
            "https://feed.mix.sina.com.cn/api/roll/get"
            f"?pageid=153&lid={lid}&k=&num=25&page={page}"
        )
        data = fetch_json(url, timeout=15, use_proxy=use_proxy)
        rows = ((data or {}).get("result") or {}).get("data") or []
        if not rows:
            reached_cutoff = True
            break
        for row in rows:
            pub_dt = parse_datetime(row.get("ctime"))
            if pub_dt and pub_dt < cutoff:
                reached_cutoff = True
                continue
            if not _within_window(pub_dt, window_hours):
                continue
            title = clean_html(row.get("title") or "")
            link = row.get("url") or ""
            intro = clean_html(row.get("intro") or row.get("summary") or "")
            if not title or not link:
                continue
            items.append(
                NewsItem(
                    id=generate_id("sina", link),
                    title=title,
                    content=intro,
                    url=link,
                    source_name=source_name,
                    source_tier=int(cfg.get("tier", 2)),
                    category=category,
                    published_at=pub_dt.isoformat() if pub_dt else "",
                    collected_at=now_shanghai().isoformat(),
                )
            )
            if len(items) >= max_items:
                break
        if len(items) >= max_items or reached_cutoff:
            break

    window_incomplete = not reached_cutoff and len(items) < max_items
    return items, window_incomplete


def _fetch_rss_feed(
    url: str,
    source_name: str,
    category: str,
    cfg: Dict[str, Any],
    window_hours: int,
) -> Tuple[List[NewsItem], bool]:
    max_items = int(cfg.get("max_items", 25))
    use_proxy = bool(cfg.get("use_proxy", False))
    xml_bytes = fetch_url(url, timeout=15, use_proxy=use_proxy, retries=1)
    root = ET.fromstring(xml_bytes)
    items: List[NewsItem] = []

    for node in root.findall(".//item"):
        title = clean_html(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        desc = clean_html(node.findtext("description") or "")
        pub_dt = parse_datetime(node.findtext("pubDate"))
        if not _within_window(pub_dt, window_hours):
            continue
        if not title or not link:
            continue
        items.append(
            NewsItem(
                id=generate_id("rss", link),
                title=title,
                content=desc[:800],
                url=link,
                source_name=source_name,
                source_tier=int(cfg.get("tier", 1)),
                category=category,
                published_at=pub_dt.isoformat() if pub_dt else "",
                collected_at=now_shanghai().isoformat(),
            )
        )
        if len(items) >= max_items:
            break
    return items, False


def collect_global_news(
    profile: Dict[str, Any],
) -> Tuple[List[NewsItem], Dict[str, Any], bool]:
    """Collect global news serially across configured sources."""
    sources_cfg = profile.get("sources", {})
    window_hours = int(profile.get("window_hours", 36))
    all_items: List[NewsItem] = []
    source_health: Dict[str, Any] = {}
    any_incomplete = False

    runners = {
        "wscn_global": lambda c: _fetch_wscn(c, window_hours),
        "cnbc_world": lambda c: _fetch_rss_feed(
            "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100727362",
            "CNBC World",
            "地缘政治",
            c,
            window_hours,
        ),
        "cnbc_economy": lambda c: _fetch_rss_feed(
            "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
            "CNBC Economy",
            "宏观金融",
            c,
            window_hours,
        ),
        "npr_world": lambda c: _fetch_rss_feed(
            "https://feeds.npr.org/1004/rss.xml",
            "NPR World",
            "国际外交",
            c,
            window_hours,
        ),
        "chinanews_world": lambda c: _fetch_rss_feed(
            "https://www.chinanews.com.cn/rss/world.xml",
            "中新网国际",
            "地缘政治",
            c,
            window_hours,
        ),
        "chinanews_finance": lambda c: _fetch_rss_feed(
            "https://www.chinanews.com.cn/rss/finance.xml",
            "中新网财经",
            "宏观金融",
            c,
            window_hours,
        ),
        "un_news": lambda c: _fetch_rss_feed(
            "https://news.un.org/feed/subscribe/zh/news/all/rss.xml",
            "联合国新闻",
            "国际外交",
            c,
            window_hours,
        ),
        "kyodo_news": lambda c: _fetch_rss_feed(
            "https://china.kyodonews.net/rss/news.xml",
            "共同社",
            "亚太外交",
            c,
            window_hours,
        ),
        "sina_finance": lambda c: _fetch_sina_roll(c, "新浪财经", "宏观金融", "2510", window_hours),
        "sina_world": lambda c: _fetch_sina_roll(c, "新浪国际", "地缘政治", "2511", window_hours),
    }

    for src_key, runner in runners.items():
        cfg = sources_cfg.get(src_key)
        if cfg is None or not cfg.get("enabled", True):
            if cfg is not None:
                source_health[src_key] = {"status": "disabled", "count": 0}
            continue
        try:
            fetched, incomplete = runner(cfg)
            all_items.extend(fetched)
            if incomplete:
                any_incomplete = True
            if src_key in ("sina_finance", "sina_world") and not fetched:
                source_health[src_key] = {
                    "status": "unavailable_stale_upstream",
                    "count": 0,
                    "error": "Sina roll API returned historical articles outside window",
                }
            else:
                source_health[src_key] = {
                    "status": "incomplete" if incomplete else "ok",
                    "count": len(fetched),
                }
        except Exception as exc:
            logger.warning("Source %s failed: %s", src_key, exc)
            any_incomplete = True
            source_health[src_key] = {
                "status": "error",
                "count": 0,
                "error": str(exc)[:180],
            }

    return all_items, source_health, any_incomplete
