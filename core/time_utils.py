"""Timezone, datetime parsing, HTML cleanup, and ID helpers."""

import email.utils
import hashlib
import html
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

SHANGHAI_TZ = timezone(timedelta(hours=8))

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def now_shanghai() -> datetime:
    return datetime.now(SHANGHAI_TZ)


def parse_datetime(raw: Any) -> Optional[datetime]:
    """Parse Unix timestamps, ISO-8601 strings, RFC-2822 dates, or common date formats."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        dt = raw
        if dt.tzinfo is None:
            return dt.replace(tzinfo=SHANGHAI_TZ)
        return dt.astimezone(SHANGHAI_TZ)

    if isinstance(raw, (int, float)):
        ts = float(raw)
        if ts > 1e12:
            ts /= 1000.0
        if ts <= 0:
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(SHANGHAI_TZ)

    text = str(raw).strip()
    if not text:
        return None

    if text.isdigit():
        return parse_datetime(int(text))

    # ISO-8601
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=SHANGHAI_TZ)
        return dt.astimezone(SHANGHAI_TZ)
    except ValueError:
        pass

    # RFC 2822 (RSS / Atom / HTTP)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=SHANGHAI_TZ)
            return dt.astimezone(SHANGHAI_TZ)
    except (TypeError, ValueError):
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text[:19], fmt)
            return dt.replace(tzinfo=SHANGHAI_TZ)
        except ValueError:
            continue

    return None


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = html.unescape(raw_html)
    text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def generate_id(prefix: str, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"
