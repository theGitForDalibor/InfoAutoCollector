"""Channel collector registry."""

from typing import Any, Callable, Dict, List, Tuple

from channels.ai_engineering import collect_ai_engineering
from channels.global_news import collect_global_news
from core.models import NewsItem

CollectorFn = Callable[[Dict[str, Any]], Tuple[List[NewsItem], Dict[str, Any], bool]]

CHANNEL_COLLECTORS: Dict[str, CollectorFn] = {
    "global": collect_global_news,
    "ai": collect_ai_engineering,
}
