"""CLI entrypoint for Global News & AI Engineering Daily Briefing."""

import argparse
import json
import logging
import os
import sys
from typing import Any, Dict, List

from channels import CHANNEL_COLLECTORS
from core.config import (
    LOG_FILE,
    get_channel_paths,
    load_dotenv,
    load_profile,
)
from core.dedup import deduplicate_items
from core.fetcher import FullTextFetcher
from core.llm import LLMError, SemanticEditor
from core.memory import EventMemory
from core.models import NewsItem
from core.pool import build_candidate_pool
from core.qa import QualityGate
from core.sender import BriefingRenderer, EmailSender, save_html_archive
from core.state import SendJournalManager, StateManager
from core.time_utils import now_shanghai

logger = logging.getLogger("daily_briefing")


def setup_logging() -> None:
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
        ],
    )


def _save_snapshot(target_dir: str, filename: str, items: List[NewsItem]) -> None:
    os.makedirs(target_dir, exist_ok=True)
    path = os.path.join(target_dir, filename)
    with open(path, "w", encoding="utf-8") as f:
        json.dump([it.to_dict() for it in items], f, ensure_ascii=False, indent=2)


def run_channel(
    channel_id: str,
    dry_run: bool = False,
    force: bool = False,
    mock: bool = False,
) -> Dict[str, Any]:
    if channel_id not in CHANNEL_COLLECTORS:
        raise ValueError(f"Unknown channel: {channel_id}")

    profile = load_profile(channel_id)
    if not profile.get("enabled", True) and not force:
        return {"channel": channel_id, "status": "skipped_disabled"}

    paths = get_channel_paths(channel_id)
    now = now_shanghai()
    run_date = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y%m%d_%H%M%S")

    state_mgr = StateManager(paths["state_file"], paths["history_file"])
    memory = EventMemory(paths["event_memory_file"])
    journal = SendJournalManager(paths["send_journal_file"])

    if not dry_run:
        allowed, reason = journal.can_send(run_date, force=force)
        if not allowed:
            if reason == "recover_commit_only":
                entry = journal.get_run(run_date)
                recovered_ids = entry.get("item_ids", [])
                state_mgr.mark_sent(
                    recovered_ids,
                    {
                        "date": run_date,
                        "channel": channel_id,
                        "status": "recovered_commit",
                        "count": len(recovered_ids),
                    },
                    dry_run=False,
                )
                journal.set_status(run_date, "state_committed")
                return {"channel": channel_id, "status": "recovered_state_committed"}
            logger.info("[%s] Skipping send due to journal state: %s", channel_id, reason)
            return {"channel": channel_id, "status": reason}

    collector_fn = CHANNEL_COLLECTORS[channel_id]
    raw_items, source_health, window_incomplete = collector_fn(profile)

    if dry_run:
        _save_snapshot(paths["drafts_dir"], f"dryrun_snapshot_{stamp}.json", raw_items)
    else:
        _save_snapshot(paths["raw_snapshots_dir"], f"snapshot_{stamp}.json", raw_items)

    unseen = state_mgr.filter_unseen(raw_items)
    deduped = deduplicate_items(unseen)
    candidates, pool_report = build_candidate_pool(deduped, profile)
    logger.info(
        "[%s] Funnel: raw=%d unseen=%d deduped=%d pool=%d sources=%s",
        channel_id,
        len(raw_items),
        len(unseen),
        len(deduped),
        len(candidates),
        pool_report.get("by_source", {}),
    )

    memory_ctx = memory.format_context()
    editor = SemanticEditor()

    try:
        selected, stage1_meta = editor.select_candidates(
            candidates, profile, memory_ctx, mock=mock
        )
    except LLMError as exc:
        logger.error("[%s] Stage 1 LLM failed: %s", channel_id, exc)
        return {"channel": channel_id, "status": "llm_stage1_failed", "error": str(exc)}

    if profile.get("enable_full_text", True) and not mock and selected:
        proxy_sources = {
            src_cfg.get("name", src_key)
            for src_key, src_cfg in profile.get("sources", {}).items()
            if isinstance(src_cfg, dict) and src_cfg.get("use_proxy")
        }
        proxy_sources.update(
            feed.get("name", feed.get("id", ""))
            for feed in profile.get("rss_feeds", [])
            if isinstance(feed, dict) and feed.get("use_proxy") and (feed.get("name") or feed.get("id"))
        )
        fetcher = FullTextFetcher(proxy_sources=proxy_sources)
        fetcher.enrich_items(selected)

    try:
        analyzed, daily_overview = editor.analyze_items(
            selected, profile, memory_ctx, mock=mock
        )
    except LLMError as exc:
        logger.error("[%s] Stage 2 LLM failed: %s", channel_id, exc)
        return {"channel": channel_id, "status": "llm_stage2_failed", "error": str(exc)}

    stage2_report = dict(getattr(editor, "last_stage2_report", {}))
    if selected and not analyzed:
        logger.error("[%s] Stage 2 returned 0 valid items; aborting send.", channel_id)
        return {
            "channel": channel_id,
            "status": "llm_stage2_all_failed",
            "stage2_report": stage2_report,
        }

    qa_gate = QualityGate()
    passed, qa_report = qa_gate.evaluate(analyzed, profile)

    if qa_report.get("rejected"):
        stage2_report["filtered"] = qa_report["rejected"]
        if passed:
            daily_overview = editor.generate_overview(passed, profile, mock=mock)
            stage2_report["overview_regenerated"] = True

    if not passed:
        logger.warning("[%s] No items passed QualityGate; aborting send.", channel_id)
        return {
            "channel": channel_id,
            "status": "no_passed_items",
            "raw_count": len(raw_items),
            "qa_report": qa_report,
        }

    renderer = BriefingRenderer()
    html_content = renderer.render(
        channel_id=channel_id,
        profile=profile,
        items=passed,
        daily_overview=daily_overview,
        source_health=source_health,
        qa_report=qa_report,
        run_date=run_date,
        window_incomplete=window_incomplete,
    )

    draft_filename = f"draft_{stamp}.html"
    draft_path = save_html_archive(html_content, paths["drafts_dir"], draft_filename)

    if dry_run:
        return {
            "channel": channel_id,
            "status": "dry_run_ok",
            "raw_count": len(raw_items),
            "candidate_count": len(candidates),
            "passed_count": len(passed),
            "draft_file": draft_filename,
            "draft_path": draft_path,
            "source_health": source_health,
            "pool_report": pool_report,
            "stage1_meta": stage1_meta,
            "stage2_report": stage2_report,
            "qa_report": qa_report,
        }

    item_ids = [it.id for it in passed]
    subject = f"[{profile.get('display_name', channel_id)}] {run_date} ({len(passed)}条精选)"

    journal.set_status(run_date, "prepared", {"item_ids": item_ids, "draft_file": draft_filename})
    journal.set_status(run_date, "sending")

    try:
        EmailSender().send_html(subject, html_content)
    except Exception as exc:
        logger.error("[%s] SMTP send failed: %s", channel_id, exc)
        return {"channel": channel_id, "status": "smtp_failed", "error": str(exc)}

    journal.set_status(run_date, "sent")
    sent_filename = f"sent_{run_date}_{stamp}.html"
    sent_path = save_html_archive(
        html_content,
        paths["sent_dir"],
        sent_filename,
        latest_path=paths["latest_html_file"],
    )

    state_mgr.mark_sent(
        item_ids,
        {
            "date": run_date,
            "channel": channel_id,
            "status": "sent",
            "count": len(passed),
            "sent_file": sent_filename,
            "source_health": source_health,
        },
        dry_run=False,
    )
    memory.record_sent_items(passed, dry_run=False)
    journal.set_status(run_date, "state_committed", {"sent_file": sent_filename})

    return {
        "channel": channel_id,
        "status": "sent_ok",
        "passed_count": len(passed),
        "sent_path": sent_path,
        "source_health": source_health,
    }


def main() -> int:
    load_dotenv()
    setup_logging()

    parser = argparse.ArgumentParser(description="InfoAutoCollector Multi-Channel Runner")
    parser.add_argument(
        "--channel",
        choices=["global", "ai", "all"],
        default="all",
        help="Channel to run (default: all)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Collect/render draft without SMTP or state mutation")
    parser.add_argument("--force", action="store_true", help="Bypass same-day committed check")
    parser.add_argument("--mock", action="store_true", help="Use deterministic mock LLM output for testing")
    args = parser.parse_args()

    channels = ["global", "ai"] if args.channel == "all" else [args.channel]
    results = []
    for ch in channels:
        res = run_channel(ch, dry_run=args.dry_run, force=args.force, mock=args.mock)
        results.append(res)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
