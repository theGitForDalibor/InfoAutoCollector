"""HTML Jinja2 rendering, draft/sent archiving, and SMTP delivery."""

import logging
import os
import smtplib
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, List

from jinja2 import Environment, FileSystemLoader, select_autoescape

from core.config import TEMPLATES_DIR, load_smtp_config
from core.models import NewsItem
from core.time_utils import now_shanghai

logger = logging.getLogger("daily_briefing.sender")


class BriefingRenderer:
    """Renders channel briefings via templates/briefing.html."""

    def __init__(self, templates_dir: str = TEMPLATES_DIR):
        self.env = Environment(
            loader=FileSystemLoader(templates_dir),
            autoescape=select_autoescape(["html", "xml"]),
        )

    def render(
        self,
        channel_id: str,
        profile: Dict[str, Any],
        items: List[NewsItem],
        daily_overview: str,
        source_health: Dict[str, Any],
        qa_report: Dict[str, Any],
        run_date: str,
        window_incomplete: bool = False,
    ) -> str:
        template = self.env.get_template("briefing.html")
        grouped: Dict[str, List[NewsItem]] = {}
        for item in items:
            cat = item.category or "综合"
            grouped.setdefault(cat, []).append(item)

        return template.render(
            channel_id=channel_id,
            display_name=profile.get("display_name", channel_id),
            subtitle=profile.get("description", ""),
            accent_color=profile.get("accent_color", "#1d4ed8"),
            run_date=run_date,
            generated_at=now_shanghai().strftime("%Y-%m-%d %H:%M:%S %Z"),
            daily_overview=daily_overview,
            items=items,
            grouped_items=grouped,
            source_health=source_health,
            qa_report=qa_report,
            window_incomplete=window_incomplete,
        )


def save_html_archive(
    html_content: str,
    target_dir: str,
    filename: str,
    latest_path: str | None = None,
) -> str:
    os.makedirs(target_dir, exist_ok=True)
    out_path = os.path.join(target_dir, filename)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    if latest_path:
        os.makedirs(os.path.dirname(latest_path), exist_ok=True)
        with open(latest_path, "w", encoding="utf-8") as f:
            f.write(html_content)
    return out_path


class EmailSender:
    """Sends rendered HTML briefings via SMTP."""

    def __init__(self, config: Dict[str, Any] | None = None):
        self.cfg = config or load_smtp_config()

    def send_html(self, subject: str, html_content: str, recipient: str | None = None) -> None:
        to_addr = (recipient or self.cfg.get("recipient") or "").strip()
        smtp_server = self.cfg.get("smtp_server", "")
        smtp_port = int(self.cfg.get("smtp_port", 465))
        smtp_user = self.cfg.get("smtp_user", "")
        smtp_password = self.cfg.get("smtp_password", "")

        if not (smtp_server and smtp_user and smtp_password and to_addr):
            raise RuntimeError("Incomplete SMTP configuration (SMTP_SERVER/USER/PASSWORD/EMAIL_RECIPIENT)")

        msg = MIMEMultipart("alternative")
        msg["Subject"] = Header(subject, "utf-8")
        msg["From"] = formataddr(("InfoAutoCollector", smtp_user))
        msg["To"] = to_addr
        msg.attach(MIMEText(html_content, "html", "utf-8"))

        if self.cfg.get("use_ssl", True):
            with smtplib.SMTP_SSL(smtp_server, smtp_port, timeout=30) as server:
                server.login(smtp_user, smtp_password)
                server.sendmail(smtp_user, [to_addr], msg.as_string())
        else:
            with smtplib.SMTP(smtp_server, smtp_port, timeout=30) as server:
                if self.cfg.get("use_tls", False):
                    server.starttls()
                server.login(smtp_user, smtp_password)
                server.sendmail(smtp_user, [to_addr], msg.as_string())
        logger.info("Sent email %r to %s", subject, to_addr)
