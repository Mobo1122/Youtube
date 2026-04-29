from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

try:
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
except ImportError:  # pragma: no cover
    Credentials = None  # type: ignore[assignment, misc]
    build = None  # type: ignore[assignment]
    MediaFileUpload = None  # type: ignore[assignment, misc]

from src.config import ChannelConfig, PipelineConfig
from src.models import UploadResult

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    # Read-only scope so we can call channels.list(mine=True) before upload
    # and verify the token is bound to the expected brand channel. Without
    # this, uploads silently land on whichever channel the user happened to
    # pick at the OAuth brand-account chooser.
    "https://www.googleapis.com/auth/youtube.readonly",
    # Analytics scope for scripts/fetch_yt_metrics.py.
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


class ChannelMismatchError(RuntimeError):
    """Raised when the OAuth token is bound to a different YouTube channel
    than the one configured for this pipeline run."""

# Chunk size for resumable uploads (10 MB)
UPLOAD_CHUNK_SIZE = 1024 * 1024 * 10

# Map of day names to weekday integers (Monday=0 ... Sunday=6)
_DAY_NAME_TO_WEEKDAY: Dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


class YouTubeUploader:
    """Uploads videos to YouTube via the YouTube Data API v3.

    Supports single uploads with optional thumbnail setting, as well as
    batch uploads with scheduled publish dates based on a channel's
    upload schedule configuration.
    """

    def __init__(self, config: PipelineConfig, channel: Optional[ChannelConfig] = None) -> None:
        self.config = config
        self.channel = channel
        self._credentials = None
        self._channel_verified = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def upload(
        self,
        video_path: Path,
        title: str,
        description: str,
        tags: List[str],
        category_id: str,
        privacy: str,
        thumbnail_path: Optional[Path] = None,
        publish_at: Optional[str] = None,
    ) -> UploadResult:
        """Upload a single video to YouTube using resumable upload.

        Args:
            video_path: Path to the video file to upload.
            title: Video title.
            description: Video description.
            tags: List of video tags.
            category_id: YouTube category ID (e.g. "22" for People & Blogs).
            privacy: Privacy status ("private", "public", "unlisted").
            thumbnail_path: Optional path to a thumbnail image to set.
            publish_at: Optional ISO 8601 publish date for scheduled videos.

        Returns:
            UploadResult with the video_id, url, and status.
        """
        service = self._get_youtube_service()

        body = self._build_upload_body(
            title=title,
            description=description,
            tags=tags,
            category_id=category_id,
            privacy=privacy,
            publish_at=publish_at,
        )

        media = MediaFileUpload(
            str(video_path),
            chunksize=UPLOAD_CHUNK_SIZE,
            resumable=True,
        )

        logger.info("Starting upload for '%s' (%s)", title, video_path)

        request = service.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                logger.info(
                    "Upload progress: %.1f%%", status.progress() * 100
                )

        video_id = response["id"]
        logger.info("Upload complete. Video ID: %s", video_id)

        # Set thumbnail if provided
        if thumbnail_path is not None:
            try:
                self._set_thumbnail(service, video_id, thumbnail_path)
            except Exception as exc:
                logger.warning(
                    "Failed to set thumbnail for %s: %s. "
                    "You may need to verify your channel for custom thumbnails.",
                    video_id,
                    exc,
                )

        # Determine the result status
        if publish_at:
            result_status = "scheduled"
        else:
            result_status = response.get("status", {}).get(
                "privacyStatus", privacy
            )

        return UploadResult(
            video_id=video_id,
            url=f"https://youtu.be/{video_id}",
            status=result_status,
        )

    def upload_batch(
        self,
        videos: List[Dict],
        channel: ChannelConfig,
    ) -> List[UploadResult]:
        """Upload multiple videos with scheduled publish dates.

        Each video dict should contain keys matching the upload() parameters:
        video_path, title, description, tags, category_id, and optionally
        thumbnail_path.

        Publish dates are generated from the channel's upload schedule config.

        Args:
            videos: List of video parameter dicts.
            channel: Channel config with upload schedule.

        Returns:
            List of UploadResult objects, one per video.
        """
        schedule_dates = self._generate_schedule_dates(channel, count=len(videos))
        results: List[UploadResult] = []

        for i, video_info in enumerate(videos):
            publish_at_str = schedule_dates[i].strftime("%Y-%m-%dT%H:%M:%SZ")

            logger.info(
                "Uploading batch video %d/%d: '%s' scheduled for %s",
                i + 1,
                len(videos),
                video_info.get("title", "Untitled"),
                publish_at_str,
            )

            result = self.upload(
                video_path=video_info["video_path"],
                title=video_info["title"],
                description=video_info["description"],
                tags=video_info.get("tags", []),
                category_id=video_info.get(
                    "category_id", self.config.youtube.default_category_id
                ),
                privacy=channel.upload_schedule.privacy,
                thumbnail_path=video_info.get("thumbnail_path"),
                publish_at=publish_at_str,
            )

            results.append(result)

        return results

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _set_thumbnail(
        self,
        service: object,
        video_id: str,
        thumbnail_path: Path,
    ) -> None:
        """Set a custom thumbnail for an uploaded video.

        YouTube's thumbnail endpoint occasionally returns 403
        "thumbnail can't be set / not properly authorized" for the first
        several seconds after a fresh upload — the video isn't yet
        registered in the channel's content set. We retry with backoff.
        """
        import time as _t

        logger.info(
            "Setting thumbnail for video %s from %s", video_id, thumbnail_path
        )

        delays = [0, 5, 10, 20, 40]  # seconds between attempts
        last_err: Optional[Exception] = None
        for attempt, delay in enumerate(delays):
            if delay:
                _t.sleep(delay)
            try:
                media = MediaFileUpload(str(thumbnail_path))
                service.thumbnails().set(
                    videoId=video_id,
                    media_body=media,
                ).execute()
                logger.info(
                    "Thumbnail set on attempt %d/%d for video %s",
                    attempt + 1, len(delays), video_id,
                )
                return
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                # Only retry on the eventually-consistent 403; other errors are real.
                if "forbidden" in msg or "thumbnail can't be set" in msg or "403" in msg:
                    logger.info(
                        "Thumbnail attempt %d/%d returned 403, retrying in %ds",
                        attempt + 1, len(delays),
                        delays[attempt + 1] if attempt + 1 < len(delays) else 0,
                    )
                    continue
                raise
        # Out of retries — log and continue (don't fail the whole run).
        logger.warning(
            "Failed to set thumbnail for %s after %d attempts: %s. "
            "You may need to verify your channel for custom thumbnails.",
            video_id, len(delays), last_err,
        )

    def _build_upload_body(
        self,
        title: str,
        description: str,
        tags: List[str],
        category_id: str,
        privacy: str,
        publish_at: Optional[str] = None,
    ) -> dict:
        """Build the request body for a YouTube video upload.

        Args:
            title: Video title.
            description: Video description.
            tags: List of tags.
            category_id: YouTube category ID string.
            privacy: Privacy status string.
            publish_at: Optional ISO 8601 datetime for scheduled publishing.

        Returns:
            Dict suitable for the videos().insert() body parameter.
        """
        body: Dict = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": tags,
                "categoryId": category_id,
            },
            "status": {
                "privacyStatus": privacy,
                "selfDeclaredMadeForKids": False,
            },
        }

        if publish_at:
            body["status"]["publishAt"] = publish_at

        return body

    def _generate_schedule_dates(
        self,
        channel: ChannelConfig,
        count: int,
    ) -> List[datetime]:
        """Generate publish dates based on the channel's upload schedule.

        Finds the next N dates that fall on the configured days of the week,
        starting from tomorrow, with the configured time and timezone.

        Args:
            channel: Channel config with upload_schedule settings.
            count: Number of schedule dates to generate.

        Returns:
            List of timezone-aware datetime objects in chronological order.
        """
        if count <= 0:
            return []

        schedule = channel.upload_schedule

        # Parse the configured time
        hour, minute = (int(x) for x in schedule.time.split(":"))

        # Resolve the timezone
        try:
            import zoneinfo
            tz = zoneinfo.ZoneInfo(schedule.timezone)
        except ImportError:
            # Python 3.8 fallback — use pytz if available
            try:
                import pytz
                tz = pytz.timezone(schedule.timezone)
            except ImportError:
                logger.warning(
                    "No timezone library available, using UTC for schedule"
                )
                tz = timezone.utc

        # Determine allowed weekdays from the schedule config
        allowed_weekdays = set()
        for day_name in schedule.days:
            weekday = _DAY_NAME_TO_WEEKDAY.get(day_name.lower())
            if weekday is not None:
                allowed_weekdays.add(weekday)

        # Start from tomorrow in the target timezone
        now_in_tz = datetime.now(tz)
        current_date = now_in_tz.date() + timedelta(days=1)

        dates: List[datetime] = []
        # Safety limit to avoid infinite loop
        max_iterations = count * 10 + 30

        iterations = 0
        while len(dates) < count and iterations < max_iterations:
            if current_date.weekday() in allowed_weekdays:
                dt = datetime(
                    year=current_date.year,
                    month=current_date.month,
                    day=current_date.day,
                    hour=hour,
                    minute=minute,
                    second=0,
                    tzinfo=tz,
                )
                dates.append(dt)
            current_date += timedelta(days=1)
            iterations += 1

        return dates

    def _authenticate(self) -> Credentials:
        """Authenticate with the YouTube API using OAuth2.

        Uses per-channel token files when a channel config is provided,
        so each YouTube channel gets its own OAuth credentials.  This
        ensures uploads go to the correct channel.

        Returns:
            Valid Google OAuth2 Credentials.
        """
        if self.channel and self.channel.youtube_channel_id:
            token_path = Path("tokens") / f"{self.channel.name}.json"
        else:
            token_path = Path(self.config.youtube.token_path)
        client_secrets_path = Path(self.config.youtube.client_secrets_path)

        creds: Optional[Credentials] = None

        # Try loading saved token
        if token_path.exists():
            try:
                creds = Credentials.from_authorized_user_file(
                    str(token_path), SCOPES
                )
                logger.info("Loaded credentials from %s", token_path)
            except Exception as exc:
                logger.warning(
                    "Failed to load saved credentials: %s", exc
                )
                creds = None

        # If no valid credentials, run the OAuth2 flow
        if creds is None or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                from google.auth.transport.requests import Request
                logger.info("Refreshing expired credentials")
                creds.refresh(Request())
            else:
                logger.info(
                    "Running OAuth2 flow from %s", client_secrets_path
                )
                from google_auth_oauthlib.flow import InstalledAppFlow
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(client_secrets_path), SCOPES
                )
                creds = flow.run_local_server(port=0)

            # Save the credentials for next time
            token_path.parent.mkdir(parents=True, exist_ok=True)
            with open(token_path, "w") as f:
                f.write(creds.to_json())
            logger.info("Saved credentials to %s", token_path)

        self._credentials = creds
        return creds

    def _get_youtube_service(self) -> object:
        """Return an authenticated YouTube API service resource.

        Lazily authenticates on first call and caches the credentials.
        Verifies that the token is bound to the configured channel so a
        misconfigured OAuth flow cannot silently upload to the wrong place.

        Returns:
            A googleapiclient Resource for the YouTube Data API v3.
        """
        if self._credentials is None:
            self._authenticate()

        service = build("youtube", "v3", credentials=self._credentials)
        self._verify_channel_binding(service)
        return service

    def _verify_channel_binding(self, service: object) -> None:
        """Abort the upload if the token is bound to a different channel
        than ``self.channel.youtube_channel_id`` (when both are configured).
        """
        if not self.channel or not getattr(self.channel, "youtube_channel_id", None):
            return  # No expectation set; can't verify.
        if self._channel_verified:
            return
        try:
            resp = service.channels().list(part="snippet", mine=True).execute()  # type: ignore[attr-defined]
        except Exception as exc:
            logger.warning("Could not verify channel binding: %s", exc)
            return  # Don't block uploads if the verification call fails for a transient reason.
        items = resp.get("items", []) if isinstance(resp, dict) else []
        if not items:
            return
        actual_id = items[0].get("id")
        actual_title = items[0].get("snippet", {}).get("title", "?")
        expected_id = self.channel.youtube_channel_id
        if actual_id != expected_id:
            raise ChannelMismatchError(
                f"Token at tokens/{self.channel.name}.json is bound to YouTube "
                f"channel {actual_id!r} ({actual_title!r}) but config expects "
                f"{expected_id!r}. Re-OAuth and select the matching brand channel "
                f"during the Google account picker."
            )
        logger.info(
            "Channel binding verified: token => %s (%s)", actual_id, actual_title,
        )
        self._channel_verified = True
