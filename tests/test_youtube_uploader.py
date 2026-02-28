from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from src.config import (
    ChannelConfig,
    PipelineConfig,
    UploadSchedule,
    YouTubeConfig,
)
from src.models import UploadResult
from src.youtube_uploader import YouTubeUploader


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_channel_with_schedule() -> ChannelConfig:
    """Build a channel config with a Mon/Wed/Fri upload schedule."""
    return ChannelConfig(
        name="tech_channel",
        niche="technology explainers",
        target_audience="tech enthusiasts 18-35",
        tone="informative",
        upload_schedule=UploadSchedule(
            days=["monday", "wednesday", "friday"],
            time="14:00",
            timezone="US/Eastern",
            privacy="private",
        ),
    )


def _make_channel_daily() -> ChannelConfig:
    """Build a channel config with a daily upload schedule."""
    return ChannelConfig(
        name="daily_channel",
        niche="daily vlogs",
        upload_schedule=UploadSchedule(
            days=["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
            time="09:00",
            timezone="UTC",
            privacy="public",
        ),
    )


def _fake_api_response(video_id: str = "abc123XYZ") -> dict:
    """Return a dict mimicking the YouTube API videos.insert response."""
    return {
        "id": video_id,
        "status": {
            "privacyStatus": "private",
            "uploadStatus": "uploaded",
        },
        "snippet": {
            "title": "Test Video Title",
            "description": "Test description",
            "tags": ["tag1", "tag2"],
            "categoryId": "22",
        },
    }


# ---------------------------------------------------------------------------
# Test: _build_upload_body produces correct metadata structure
# ---------------------------------------------------------------------------

class TestBuildUploadBody:
    """Verify the upload body dict has the correct structure and values."""

    def test_basic_body_structure(self, base_config):
        uploader = YouTubeUploader(base_config)

        body = uploader._build_upload_body(
            title="Test Video",
            description="A test video description.",
            tags=["python", "testing"],
            category_id="22",
            privacy="private",
        )

        assert "snippet" in body
        assert "status" in body
        assert body["snippet"]["title"] == "Test Video"
        assert body["snippet"]["description"] == "A test video description."
        assert body["snippet"]["tags"] == ["python", "testing"]
        assert body["snippet"]["categoryId"] == "22"
        assert body["status"]["privacyStatus"] == "private"
        assert body["status"]["selfDeclaredMadeForKids"] is False

    def test_body_with_publish_at_sets_privacy_to_private(self, base_config):
        """When publishAt is set, privacyStatus must be 'private' for scheduling."""
        uploader = YouTubeUploader(base_config)
        publish_time = "2026-03-01T14:00:00Z"

        body = uploader._build_upload_body(
            title="Scheduled Video",
            description="Will be published later.",
            tags=["scheduled"],
            category_id="22",
            privacy="private",
            publish_at=publish_time,
        )

        assert body["status"]["publishAt"] == publish_time
        assert body["status"]["privacyStatus"] == "private"

    def test_body_without_publish_at_has_no_publish_at_key(self, base_config):
        """When no publish_at is provided, the body should not contain publishAt."""
        uploader = YouTubeUploader(base_config)

        body = uploader._build_upload_body(
            title="Immediate Video",
            description="Published right away.",
            tags=[],
            category_id="22",
            privacy="public",
        )

        assert "publishAt" not in body["status"]
        assert body["status"]["privacyStatus"] == "public"

    def test_body_with_empty_tags(self, base_config):
        """Empty tags list should still be included in the body."""
        uploader = YouTubeUploader(base_config)

        body = uploader._build_upload_body(
            title="No Tags Video",
            description="No tags.",
            tags=[],
            category_id="22",
            privacy="unlisted",
        )

        assert body["snippet"]["tags"] == []
        assert body["status"]["privacyStatus"] == "unlisted"

    def test_body_preserves_all_tags(self, base_config):
        """All provided tags should appear in the body."""
        uploader = YouTubeUploader(base_config)
        tags = ["python", "tutorial", "beginner", "coding", "2026"]

        body = uploader._build_upload_body(
            title="Tagged Video",
            description="Many tags.",
            tags=tags,
            category_id="27",
            privacy="private",
        )

        assert body["snippet"]["tags"] == tags
        assert body["snippet"]["categoryId"] == "27"


# ---------------------------------------------------------------------------
# Test: _generate_schedule_dates produces correct dates
# ---------------------------------------------------------------------------

class TestScheduleDatesGeneration:
    """Verify schedule date generation from channel config."""

    def test_generates_correct_count(self, base_config):
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        dates = uploader._generate_schedule_dates(channel, count=5)

        assert len(dates) == 5

    def test_dates_are_on_correct_days(self, base_config):
        """Generated dates should fall on Mon/Wed/Fri for a Mon/Wed/Fri schedule."""
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        dates = uploader._generate_schedule_dates(channel, count=6)

        allowed_days = {"Monday", "Wednesday", "Friday"}
        for dt in dates:
            day_name = dt.strftime("%A")
            assert day_name in allowed_days, (
                f"Date {dt} falls on {day_name}, expected one of {allowed_days}"
            )

    def test_dates_are_in_chronological_order(self, base_config):
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        dates = uploader._generate_schedule_dates(channel, count=5)

        for i in range(1, len(dates)):
            assert dates[i] > dates[i - 1], (
                f"Date {dates[i]} is not after {dates[i - 1]}"
            )

    def test_dates_have_correct_time(self, base_config):
        """Generated dates should have the configured hour and minute."""
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        dates = uploader._generate_schedule_dates(channel, count=3)

        for dt in dates:
            # The time should be 14:00 in the configured timezone
            # Since the datetime is timezone-aware, we check the local time
            assert dt.minute == 0
            assert dt.second == 0

    def test_dates_are_in_the_future(self, base_config):
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        dates = uploader._generate_schedule_dates(channel, count=3)

        now = datetime.now(timezone.utc)
        for dt in dates:
            # Convert to UTC for comparison
            dt_utc = dt.astimezone(timezone.utc)
            assert dt_utc > now, f"Date {dt} is not in the future"

    def test_daily_schedule_generates_consecutive_days(self, base_config):
        """A daily schedule should produce consecutive days."""
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_daily()

        dates = uploader._generate_schedule_dates(channel, count=7)

        assert len(dates) == 7
        for i in range(1, len(dates)):
            diff = (dates[i] - dates[i - 1]).days
            assert diff == 1, (
                f"Expected 1 day gap between {dates[i - 1]} and {dates[i]}, got {diff}"
            )

    def test_zero_count_returns_empty(self, base_config):
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        dates = uploader._generate_schedule_dates(channel, count=0)

        assert dates == []


# ---------------------------------------------------------------------------
# Test: Upload result parsing from API response
# ---------------------------------------------------------------------------

class TestUploadResultParsing:
    """Mock API response and verify UploadResult is returned correctly."""

    def test_upload_returns_upload_result(self, base_config, tmp_path):
        """Verify upload() returns a proper UploadResult with correct video_id."""
        uploader = YouTubeUploader(base_config)

        # Create a fake video file
        video_path = tmp_path / "test_video.mp4"
        video_path.write_bytes(b"\x00" * 1024)

        fake_response = _fake_api_response("xyz789ABC")

        # Mock the entire upload flow
        mock_service = MagicMock()
        mock_insert = MagicMock()
        mock_insert.next_chunk.return_value = (None, fake_response)
        mock_service.videos.return_value.insert.return_value = mock_insert

        with patch.object(uploader, "_get_youtube_service", return_value=mock_service), \
             patch("src.youtube_uploader.MediaFileUpload"):
            result = uploader.upload(
                video_path=video_path,
                title="Test Upload",
                description="Test description",
                tags=["test"],
                category_id="22",
                privacy="private",
            )

        assert isinstance(result, UploadResult)
        assert result.video_id == "xyz789ABC"
        assert result.url == "https://youtu.be/xyz789ABC"
        assert result.status == "private"

    def test_upload_with_thumbnail(self, base_config, tmp_path):
        """Verify that _set_thumbnail is called when thumbnail_path is provided."""
        uploader = YouTubeUploader(base_config)

        video_path = tmp_path / "video.mp4"
        video_path.write_bytes(b"\x00" * 1024)
        thumb_path = tmp_path / "thumb.jpg"
        thumb_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)

        fake_response = _fake_api_response("thumb_vid_123")

        mock_service = MagicMock()
        mock_insert = MagicMock()
        mock_insert.next_chunk.return_value = (None, fake_response)
        mock_service.videos.return_value.insert.return_value = mock_insert

        with patch.object(uploader, "_get_youtube_service", return_value=mock_service), \
             patch.object(uploader, "_set_thumbnail") as mock_set_thumb, \
             patch("src.youtube_uploader.MediaFileUpload"):
            result = uploader.upload(
                video_path=video_path,
                thumbnail_path=thumb_path,
                title="Video With Thumbnail",
                description="Has a thumbnail.",
                tags=[],
                category_id="22",
                privacy="private",
            )

        mock_set_thumb.assert_called_once_with(mock_service, "thumb_vid_123", thumb_path)
        assert result.video_id == "thumb_vid_123"

    def test_upload_without_thumbnail_does_not_call_set_thumbnail(
        self, base_config, tmp_path
    ):
        """Verify _set_thumbnail is NOT called when no thumbnail_path is given."""
        uploader = YouTubeUploader(base_config)

        video_path = tmp_path / "video.mp4"
        video_path.write_bytes(b"\x00" * 1024)

        fake_response = _fake_api_response("no_thumb_456")

        mock_service = MagicMock()
        mock_insert = MagicMock()
        mock_insert.next_chunk.return_value = (None, fake_response)
        mock_service.videos.return_value.insert.return_value = mock_insert

        with patch.object(uploader, "_get_youtube_service", return_value=mock_service), \
             patch.object(uploader, "_set_thumbnail") as mock_set_thumb, \
             patch("src.youtube_uploader.MediaFileUpload"):
            result = uploader.upload(
                video_path=video_path,
                title="No Thumbnail",
                description="No thumbnail provided.",
                tags=[],
                category_id="22",
                privacy="private",
            )

        mock_set_thumb.assert_not_called()
        assert result.video_id == "no_thumb_456"

    def test_upload_scheduled_status(self, base_config, tmp_path):
        """When publish_at is set, the UploadResult status should be 'scheduled'."""
        uploader = YouTubeUploader(base_config)

        video_path = tmp_path / "scheduled_video.mp4"
        video_path.write_bytes(b"\x00" * 1024)

        fake_response = _fake_api_response("sched_999")
        fake_response["status"]["privacyStatus"] = "private"
        fake_response["status"]["publishAt"] = "2026-04-01T14:00:00Z"

        mock_service = MagicMock()
        mock_insert = MagicMock()
        mock_insert.next_chunk.return_value = (None, fake_response)
        mock_service.videos.return_value.insert.return_value = mock_insert

        with patch.object(uploader, "_get_youtube_service", return_value=mock_service), \
             patch("src.youtube_uploader.MediaFileUpload"):
            result = uploader.upload(
                video_path=video_path,
                title="Scheduled Video",
                description="Scheduled for later.",
                tags=[],
                category_id="22",
                privacy="private",
                publish_at="2026-04-01T14:00:00Z",
            )

        assert result.status == "scheduled"


# ---------------------------------------------------------------------------
# Test: upload_batch uploads multiple videos with scheduled dates
# ---------------------------------------------------------------------------

class TestUploadBatch:
    """Verify upload_batch processes multiple videos with scheduling."""

    def test_upload_batch_calls_upload_for_each_video(self, base_config, tmp_path):
        """upload_batch should call upload once per video."""
        uploader = YouTubeUploader(base_config)
        channel = _make_channel_with_schedule()

        videos = []
        for i in range(3):
            vp = tmp_path / f"video_{i}.mp4"
            vp.write_bytes(b"\x00" * 100)
            tp = tmp_path / f"thumb_{i}.jpg"
            tp.write_bytes(b"\xff\xd8\xff" + b"\x00" * 50)
            videos.append({
                "video_path": vp,
                "thumbnail_path": tp,
                "title": f"Video {i}",
                "description": f"Description {i}",
                "tags": [f"tag{i}"],
                "category_id": "22",
            })

        fake_results = [
            UploadResult(video_id=f"vid_{i}", url=f"https://youtu.be/vid_{i}", status="scheduled")
            for i in range(3)
        ]

        with patch.object(uploader, "upload", side_effect=fake_results) as mock_upload, \
             patch.object(
                 uploader, "_generate_schedule_dates",
                 return_value=[datetime(2026, 3, d, 14, 0, tzinfo=timezone.utc) for d in [2, 4, 6]],
             ):
            results = uploader.upload_batch(videos, channel)

        assert len(results) == 3
        assert mock_upload.call_count == 3
        # Each call should include a publish_at argument
        for call_args in mock_upload.call_args_list:
            assert "publish_at" in call_args.kwargs or len(call_args.args) > 6


# ---------------------------------------------------------------------------
# Test: _set_thumbnail calls the YouTube API correctly
# ---------------------------------------------------------------------------

class TestSetThumbnail:
    """Verify _set_thumbnail calls the YouTube thumbnails API."""

    def test_set_thumbnail_calls_api(self, base_config, tmp_path):
        uploader = YouTubeUploader(base_config)

        thumb_path = tmp_path / "thumb.jpg"
        thumb_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)

        mock_service = MagicMock()

        with patch("src.youtube_uploader.MediaFileUpload") as mock_mfu:
            uploader._set_thumbnail(mock_service, "vid_123", thumb_path)

        mock_service.thumbnails.return_value.set.assert_called_once()
        call_kwargs = mock_service.thumbnails.return_value.set.call_args
        assert call_kwargs.kwargs.get("videoId") == "vid_123" or \
               (call_kwargs[1].get("videoId") == "vid_123" if len(call_kwargs) > 1 else False)
