"""Slack notification integration for the Production Studio.

Sends real-time event notifications and weekly digest summaries
via Slack incoming webhooks. Fails silently if unconfigured.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from src.studio.calendar import CalendarEntry, ContentCalendar

logger = logging.getLogger(__name__)


class SlackNotifier:
    """Send notifications to a Slack channel via incoming webhook."""

    def __init__(self, webhook_url: Optional[str] = None) -> None:
        self.webhook_url = webhook_url or ""

    @property
    def enabled(self) -> bool:
        return bool(self.webhook_url)

    async def notify(self, event: str, data: Dict[str, Any]) -> None:
        """Send a notification for a pipeline event."""
        if not self.enabled:
            return

        formatters = {
            "planning_complete": self._fmt_planning,
            "video_started": self._fmt_started,
            "video_completed": self._fmt_completed,
            "video_failed": self._fmt_failed,
            "upload_complete": self._fmt_upload,
        }
        fmt = formatters.get(event)
        if fmt is None:
            logger.warning("Unknown notification event: %s", event)
            return

        blocks = fmt(data)
        await self._post(blocks)

    async def send_weekly_digest(self, calendar: ContentCalendar) -> None:
        """Send a weekly production summary."""
        if not self.enabled:
            return

        blocks = self._fmt_digest(calendar)
        await self._post(blocks)

    async def _post(self, blocks: List[Dict]) -> None:
        """POST to the Slack webhook. Fails silently."""
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    self.webhook_url,
                    json={"blocks": blocks},
                )
                if resp.status_code != 200:
                    logger.warning(
                        "Slack webhook returned %d: %s",
                        resp.status_code, resp.text[:200],
                    )
        except Exception as e:
            logger.warning("Slack notification failed: %s", e)

    # ---- Formatters ----

    def _fmt_planning(self, data: Dict) -> List[Dict]:
        count = data.get("count", 0)
        channels = data.get("channels", 0)
        return [
            _header("Planning Complete"),
            _section(f"Planned *{count}* new videos across *{channels}* channels."),
        ]

    def _fmt_started(self, data: Dict) -> List[Dict]:
        return [
            _header("Production Started"),
            _section(
                f"*Channel:* {data.get('channel', '?')}\n"
                f"*Topic:* {data.get('topic', '?')}\n"
                f"*Scheduled:* {data.get('publish_date', '?')}"
            ),
        ]

    def _fmt_completed(self, data: Dict) -> List[Dict]:
        score = data.get("script_score", "?")
        cost = data.get("cost", 0)
        return [
            _header("Video Completed"),
            _section(
                f"*Channel:* {data.get('channel', '?')}\n"
                f"*Topic:* {data.get('topic', '?')}\n"
                f"*Script quality:* {score}\n"
                f"*Cost:* ${cost:.2f}"
            ),
        ]

    def _fmt_failed(self, data: Dict) -> List[Dict]:
        return [
            _header("Production Failed"),
            _section(
                f"*Channel:* {data.get('channel', '?')}\n"
                f"*Topic:* {data.get('topic', '?')}\n"
                f"*Error:* {data.get('error', 'Unknown')}"
            ),
        ]

    def _fmt_upload(self, data: Dict) -> List[Dict]:
        return [
            _header("Upload Complete"),
            _section(
                f"*Channel:* {data.get('channel', '?')}\n"
                f"*Title:* {data.get('title', '?')}\n"
                f"*Scheduled for:* {data.get('publish_date', '?')}\n"
                f"*URL:* {data.get('url', '?')}"
            ),
        ]

    def _fmt_digest(self, calendar: ContentCalendar) -> List[Dict]:
        now = datetime.now(timezone.utc)

        # Stats for the past 7 days
        week_entries = [
            e for e in calendar.entries
            if e.completed_at and _within_days(e.completed_at, 7)
        ]
        total_cost = sum(e.cost_usd for e in week_entries)
        scores = [
            e.quality_scores.script_score
            for e in week_entries
            if e.quality_scores.script_score is not None
        ]
        avg_score = sum(scores) / len(scores) if scores else 0.0

        # Count by status
        scheduled = calendar.get_entries_by_status("scheduled")
        failed = calendar.get_entries_by_status("failed")
        planned = calendar.get_entries_by_status("planned")

        # Channel breakdown
        channels_completed: Dict[str, int] = {}
        for e in week_entries:
            channels_completed[e.channel] = channels_completed.get(e.channel, 0) + 1

        breakdown = "\n".join(
            f"  {ch}: {n} videos" for ch, n in sorted(channels_completed.items())
        ) or "  None"

        # Upcoming schedule
        upcoming = sorted(planned + scheduled, key=lambda e: e.scheduled_publish_date)[:10]
        upcoming_text = "\n".join(
            f"  {e.scheduled_publish_date[:10]} | {e.channel} | {e.topic[:50]}"
            for e in upcoming
        ) or "  Nothing planned"

        blocks = [
            _header(f"Weekly Digest — {now.strftime('%B %d, %Y')}"),
            _section(
                f"*Videos completed:* {len(week_entries)}\n"
                f"*Total cost:* ${total_cost:.2f}\n"
                f"*Avg script quality:* {avg_score:.2f}\n"
                f"*Failed:* {len(failed)}\n"
                f"*Awaiting upload:* {len(scheduled)}"
            ),
            _divider(),
            _section(f"*By channel:*\n```{breakdown}```"),
            _divider(),
            _section(f"*Upcoming schedule:*\n```{upcoming_text}```"),
        ]

        if failed:
            fail_text = "\n".join(
                f"  {e.channel}: {e.topic[:40]} — {e.error_message or 'unknown'}"
                for e in failed
            )
            blocks.append(_divider())
            blocks.append(_section(f"*Failed runs (need attention):*\n```{fail_text}```"))

        return blocks


def _within_days(iso_str: str, days: int) -> bool:
    """Check if an ISO datetime string is within the last N days."""
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).days <= days
    except ValueError:
        return False


# ---- Slack Block Kit helpers ----

def _header(text: str) -> Dict:
    return {"type": "header", "text": {"type": "plain_text", "text": text}}


def _section(text: str) -> Dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def _divider() -> Dict:
    return {"type": "divider"}
