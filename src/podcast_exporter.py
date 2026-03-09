from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom.minidom import parseString

from src.config import ChannelConfig
from src.models import VideoAssets, VideoScript

logger = logging.getLogger(__name__)

# Channel display names for podcast metadata
_CHANNEL_NAMES = {
    "reddit_sleep": "Midnight Redditor",
    "philosophy_sleep": "Midnight Philosopher",
    "horror_sleep": "Midnight True Crime",
    "mythology_sleep": "Midnight Mythologer",
    "science_sleep": "Midnight Scientist",
    "historian_sleep": "Midnight Historian",
    "history_sleep": "History Explained",
}


class PodcastExporter:
    """Exports video audio as podcast MP3 and maintains an RSS feed.

    Extracts the audio track from the assembled video, converts to MP3,
    and generates/updates an RSS XML feed compatible with Spotify, Apple
    Podcasts, and other podcast platforms.
    """

    def __init__(self, base_url: str = "") -> None:
        """Initialize the exporter.

        Args:
            base_url: Public URL where podcast MP3 files are hosted.
                      Used in RSS feed enclosure URLs. Leave empty if
                      files will be uploaded to Spotify for Creators directly.
        """
        self.base_url = base_url.rstrip("/")

    async def export(
        self,
        video_assets: VideoAssets,
        script: VideoScript,
        dirs: Dict[str, Path],
    ) -> Path:
        """Extract audio from assembled video and save as MP3.

        Args:
            video_assets: VideoAssets with the assembled video path.
            script: VideoScript for metadata (title used in filename).
            dirs: Output directory mapping.

        Returns:
            Path to the exported MP3 file.
        """
        podcast_dir = dirs.get("podcast") or dirs["root"] / "podcast"
        podcast_dir.mkdir(parents=True, exist_ok=True)

        # Sanitize title for filename
        safe_title = "".join(
            c if c.isalnum() or c in " -_" else "" for c in script.title
        ).strip().replace(" ", "_").lower()
        mp3_path = podcast_dir / f"{safe_title}.mp3"

        await self._extract_audio(video_assets.assembled_path, mp3_path)

        logger.info("Podcast audio exported: %s", mp3_path)
        return mp3_path

    def generate_rss(
        self,
        channel: ChannelConfig,
        episodes: List[Dict],
        output_path: Path,
    ) -> Path:
        """Generate or overwrite an RSS XML feed for the podcast.

        Args:
            channel: Channel config for podcast metadata.
            episodes: List of episode dicts with keys:
                - title: Episode title
                - description: Episode description
                - mp3_path: Path to the MP3 file
                - duration_seconds: Duration in seconds
                - pub_date: Optional publication date string (RFC 2822)
            output_path: Where to write the RSS XML file.

        Returns:
            Path to the generated RSS file.
        """
        display_name = _CHANNEL_NAMES.get(channel.name, channel.name)

        rss = Element("rss", version="2.0")
        rss.set("xmlns:itunes", "http://www.itunes.com/dtds/podcast-1.0.dtd")

        ch = SubElement(rss, "channel")
        SubElement(ch, "title").text = display_name
        SubElement(ch, "description").text = (
            f"Sleep stories and calming narratives from {display_name}. "
            f"Niche: {channel.niche}. "
            f"New episodes every week."
        )
        SubElement(ch, "language").text = "en"
        SubElement(ch, "itunes:category", text=channel.niche or "Sleep")
        SubElement(ch, "itunes:explicit").text = "no"
        SubElement(ch, "itunes:author").text = display_name

        for ep in episodes:
            item = SubElement(ch, "item")
            SubElement(item, "title").text = ep["title"]
            SubElement(item, "description").text = ep.get("description", "")

            # Enclosure (the MP3 file)
            mp3_path = Path(ep["mp3_path"])
            file_size = mp3_path.stat().st_size if mp3_path.exists() else 0
            if self.base_url:
                url = f"{self.base_url}/{mp3_path.name}"
            else:
                url = str(mp3_path)
            SubElement(item, "enclosure", url=url, length=str(file_size), type="audio/mpeg")

            # Duration in HH:MM:SS
            dur = int(ep.get("duration_seconds", 0))
            h, m, s = dur // 3600, (dur % 3600) // 60, dur % 60
            SubElement(item, "itunes:duration").text = f"{h:02d}:{m:02d}:{s:02d}"

            # Publication date
            pub_date = ep.get("pub_date") or datetime.now(timezone.utc).strftime(
                "%a, %d %b %Y %H:%M:%S +0000"
            )
            SubElement(item, "pubDate").text = pub_date

        # Pretty-print XML
        raw_xml = tostring(rss, encoding="unicode")
        pretty_xml = parseString(raw_xml).toprettyxml(indent="  ", encoding="utf-8")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(pretty_xml)

        logger.info("RSS feed generated: %s (%d episodes)", output_path, len(episodes))
        return output_path

    async def _extract_audio(self, video_path: Path, output_path: Path) -> None:
        """Extract audio from video file and save as MP3 using ffmpeg.

        Uses asyncio.create_subprocess_exec with an explicit argument list
        to avoid shell injection.

        Args:
            video_path: Input video file.
            output_path: Destination MP3 file.
        """
        cmd = [
            "ffmpeg", "-y",
            "-i", str(video_path),
            "-vn",
            "-acodec", "libmp3lame",
            "-ab", "192k",
            "-ar", "44100",
            str(output_path),
        ]

        logger.info("Extracting audio to %s", output_path)

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            raise RuntimeError(
                f"ffmpeg audio extraction failed: {stderr.decode()}"
            )

        logger.info("Audio extraction complete: %s", output_path)
