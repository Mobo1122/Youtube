from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import AsyncMock, patch
from xml.etree.ElementTree import parse as xml_parse

import pytest

from src.config import ChannelConfig
from src.models import VideoAssets, VideoScript
from src.podcast_exporter import PodcastExporter


def _make_script() -> VideoScript:
    return VideoScript(
        title="The Fall of Ancient Rome",
        description="A calming sleep story about Rome.",
        tags=["sleep", "rome"],
        script_segments=[
            {
                "segment_index": 0,
                "narration_text": "Long ago...",
                "visual_description": "test",
                "duration_estimate_seconds": 300.0,
            }
        ],
        thumbnail_concept="Roman ruins",
        estimated_total_duration=300.0,
    )


def _make_channel() -> ChannelConfig:
    return ChannelConfig(
        name="philosophy_sleep",
        niche="philosophy and wisdom",
        target_audience="adults",
        tone="calm",
    )


class TestPodcastExport:
    @pytest.mark.asyncio
    async def test_export_creates_mp3(self, tmp_path):
        # Create a fake video file
        video_path = tmp_path / "video" / "assembled.mp4"
        video_path.parent.mkdir(parents=True)
        video_path.write_bytes(b"fake video data")

        assets = VideoAssets(
            assembled_path=video_path,
            total_duration_seconds=300.0,
        )
        script = _make_script()
        dirs = {"root": tmp_path, "video": tmp_path / "video"}

        exporter = PodcastExporter()

        with patch.object(
            exporter, "_extract_audio", new_callable=AsyncMock
        ) as mock_extract:
            # Simulate ffmpeg creating the file
            async def fake_extract(video, output):
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"fake mp3 data")

            mock_extract.side_effect = fake_extract

            mp3_path = await exporter.export(assets, script, dirs)

        assert mp3_path.exists()
        assert mp3_path.suffix == ".mp3"
        assert "fall_of_ancient_rome" in mp3_path.name
        mock_extract.assert_called_once()

    @pytest.mark.asyncio
    async def test_export_sanitizes_filename(self, tmp_path):
        video_path = tmp_path / "assembled.mp4"
        video_path.write_bytes(b"data")

        assets = VideoAssets(assembled_path=video_path, total_duration_seconds=100.0)
        script = _make_script()
        script.title = "What's the #1 Secret? (Revealed!)"
        dirs = {"root": tmp_path}

        exporter = PodcastExporter()

        with patch.object(exporter, "_extract_audio", new_callable=AsyncMock) as mock:
            async def fake(v, o):
                o.parent.mkdir(parents=True, exist_ok=True)
                o.write_bytes(b"data")
            mock.side_effect = fake

            mp3_path = await exporter.export(assets, script, dirs)

        # Should not contain special chars
        assert "?" not in mp3_path.name
        assert "#" not in mp3_path.name
        assert "(" not in mp3_path.name


class TestRSSGeneration:
    def test_generates_valid_xml(self, tmp_path):
        channel = _make_channel()
        mp3_path = tmp_path / "episode.mp3"
        mp3_path.write_bytes(b"x" * 1000)

        episodes = [
            {
                "title": "The Fall of Rome",
                "description": "A sleep story about Rome",
                "mp3_path": str(mp3_path),
                "duration_seconds": 9000,
            }
        ]

        exporter = PodcastExporter(base_url="https://example.com/podcast")
        rss_path = tmp_path / "feed.xml"
        exporter.generate_rss(channel, episodes, rss_path)

        assert rss_path.exists()
        content = rss_path.read_text()
        assert "<rss" in content
        assert "The Fall of Rome" in content

    def test_includes_channel_metadata(self, tmp_path):
        channel = _make_channel()
        mp3_path = tmp_path / "ep.mp3"
        mp3_path.write_bytes(b"data")

        episodes = [
            {
                "title": "Test Episode",
                "description": "Test",
                "mp3_path": str(mp3_path),
                "duration_seconds": 100,
            }
        ]

        exporter = PodcastExporter()
        rss_path = tmp_path / "feed.xml"
        exporter.generate_rss(channel, episodes, rss_path)

        content = rss_path.read_text()
        assert "Midnight Philosopher" in content

    def test_duration_formatted_correctly(self, tmp_path):
        channel = _make_channel()
        mp3_path = tmp_path / "ep.mp3"
        mp3_path.write_bytes(b"data")

        episodes = [
            {
                "title": "Test",
                "description": "Test",
                "mp3_path": str(mp3_path),
                "duration_seconds": 9061,  # 2:31:01
            }
        ]

        exporter = PodcastExporter()
        rss_path = tmp_path / "feed.xml"
        exporter.generate_rss(channel, episodes, rss_path)

        content = rss_path.read_text()
        assert "02:31:01" in content

    def test_base_url_in_enclosure(self, tmp_path):
        channel = _make_channel()
        mp3_path = tmp_path / "episode.mp3"
        mp3_path.write_bytes(b"data")

        episodes = [
            {
                "title": "Test",
                "description": "Test",
                "mp3_path": str(mp3_path),
                "duration_seconds": 100,
            }
        ]

        exporter = PodcastExporter(base_url="https://cdn.example.com/audio")
        rss_path = tmp_path / "feed.xml"
        exporter.generate_rss(channel, episodes, rss_path)

        content = rss_path.read_text()
        assert "https://cdn.example.com/audio/episode.mp3" in content

    def test_multiple_episodes(self, tmp_path):
        channel = _make_channel()

        episodes = []
        for i in range(3):
            mp3 = tmp_path / f"ep{i}.mp3"
            mp3.write_bytes(b"data")
            episodes.append({
                "title": f"Episode {i}",
                "description": f"Desc {i}",
                "mp3_path": str(mp3),
                "duration_seconds": 300,
            })

        exporter = PodcastExporter()
        rss_path = tmp_path / "feed.xml"
        exporter.generate_rss(channel, episodes, rss_path)

        content = rss_path.read_text()
        assert "Episode 0" in content
        assert "Episode 1" in content
        assert "Episode 2" in content
