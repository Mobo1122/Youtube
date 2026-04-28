from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from pathlib import Path
from typing import Dict, List, Optional, Set

import httpx

from src.models import RedditStory

logger = logging.getLogger(__name__)

# Subreddit tiers for story sourcing
TIER1_SUBREDDITS = [
    "AmItheAsshole",
    "ProRevenge",
    "entitledparents",
    "tifu",
    "relationship_advice",
]

TIER2_SUBREDDITS = [
    "NuclearRevenge",
    "ChoosingBeggars",
    "LetsNotMeet",
    "MaliciousCompliance",
    "TrueOffMyChest",
    "BestofRedditorUpdates",
]

# Theme-to-subreddit mapping for special format episodes.
# Order matters — first key found in the (lowercased) theme wins, so put
# the more specific phrases above the broad ones.
_THEME_SUBREDDITS: Dict[str, List[str]] = {
    # Specific phrases first.
    "malicious compliance": ["MaliciousCompliance", "antiwork", "ProRevenge"],
    "choosing beggars": ["ChoosingBeggars", "entitledparents", "AmItheAsshole"],
    "entitled parents": ["entitledparents", "ChoosingBeggars", "AmItheAsshole"],
    "am i the": ["AmItheAsshole"],
    "tifu": ["tifu"],
    # Single-word aliases.
    "aita": ["AmItheAsshole"],
    "revenge": ["ProRevenge", "NuclearRevenge", "MaliciousCompliance"],
    "work": ["MaliciousCompliance", "ChoosingBeggars", "antiwork"],
    "workplace": ["MaliciousCompliance", "ChoosingBeggars", "antiwork"],
    "antiwork": ["antiwork", "MaliciousCompliance", "ChoosingBeggars"],
    "creepy": ["LetsNotMeet", "nosleep", "Paranormal"],
    "scary": ["LetsNotMeet", "nosleep", "Paranormal"],
    "horror": ["LetsNotMeet", "nosleep", "Paranormal"],
    "paranormal": ["LetsNotMeet", "nosleep", "Paranormal"],
    "relationship": ["relationship_advice", "AmItheAsshole", "TrueOffMyChest"],
    "dating": ["relationship_advice", "AmItheAsshole", "TrueOffMyChest"],
    "entitled": ["entitledparents", "ChoosingBeggars"],
    "roommate": ["AmItheAsshole", "relationship_advice", "TrueOffMyChest"],
    "neighbor": ["AmItheAsshole", "ProRevenge", "MaliciousCompliance"],
    "family": ["AmItheAsshole", "entitledparents", "TrueOffMyChest"],
    "wedding": ["AmItheAsshole", "weddingshaming", "BridezillasStories"],
    "confession": ["TrueOffMyChest", "confession"],
    "update": ["BestofRedditorUpdates"],
}

import os

DEFAULT_USER_AGENT = "MidnightSleepPipeline/1.0 (by /u/midnightsleep)"
PUBLIC_BASE_URL = "https://www.reddit.com"
OAUTH_BASE_URL = "https://oauth.reddit.com"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
MIN_DELAY_SECONDS = 1.0  # Authenticated apps get 100 req/min — much higher than public.


class RedditSourcer:
    """Fetches real Reddit stories.

    Uses the official Reddit OAuth 'installed_client' grant when
    REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET are set in the environment
    (works from any IP, including datacenter IPs that Reddit blocks for
    anonymous JSON access). Falls back to the unauthenticated JSON
    endpoints for local development if creds aren't configured.
    """

    def __init__(
        self,
        min_words: int = 200,
        min_score: int = 50,
        max_stories_per_sub: int = 3,
    ) -> None:
        self.min_words = min_words
        self.min_score = min_score
        self.max_stories_per_sub = max_stories_per_sub
        self._last_request_time = 0.0

        # OAuth credentials (read at construct time so env changes apply per-run)
        self._client_id = os.environ.get("REDDIT_CLIENT_ID", "").strip()
        self._client_secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
        self._user_agent = (
            os.environ.get("REDDIT_USER_AGENT", "").strip() or DEFAULT_USER_AGENT
        )
        self._use_oauth = bool(self._client_id and self._client_secret)
        self._oauth_token: Optional[str] = None

    @property
    def base_url(self) -> str:
        return OAUTH_BASE_URL if self._use_oauth else PUBLIC_BASE_URL

    async def _ensure_token(self, client: httpx.AsyncClient) -> None:
        """Fetch a Reddit OAuth installed_client token if we don't have one."""
        if not self._use_oauth or self._oauth_token:
            return
        resp = await client.post(
            TOKEN_URL,
            auth=(self._client_id, self._client_secret),
            data={
                "grant_type": "https://oauth.reddit.com/grants/installed_client",
                "device_id": "DO_NOT_TRACK_THIS_DEVICE",
            },
            headers={"User-Agent": self._user_agent},
            timeout=20.0,
        )
        resp.raise_for_status()
        self._oauth_token = resp.json()["access_token"]
        logger.info("Reddit OAuth token acquired")

    async def fetch_stories(
        self,
        theme: str,
        target_word_count: int = 19500,
        exclude_ids: Optional[Set[str]] = None,
        channel_config_subs: Optional[Dict] = None,
    ) -> List[RedditStory]:
        """Fetch and filter Reddit stories matching a theme.

        Args:
            theme: Topic/theme string (e.g., "AITA stories", "revenge stories").
            target_word_count: Total words needed (~130 words/min * 150 min).
            exclude_ids: Set of post IDs to skip (deduplication).
            channel_config_subs: Optional dict with subreddits_tier1/tier2 from channel YAML.

        Returns:
            List of RedditStory objects, diversified and ready for script generation.
        """
        exclude = exclude_ids or set()
        subreddits = self._select_subreddits(theme, channel_config_subs)

        logger.info(
            "Fetching Reddit stories for theme '%s' from: %s",
            theme, ", ".join(subreddits),
        )

        all_stories: List[RedditStory] = []

        async with httpx.AsyncClient(
            headers={"User-Agent": self._user_agent},
            timeout=30.0,
            follow_redirects=True,
        ) as client:
            await self._ensure_token(client)
            for sub in subreddits:
                stories = await self._fetch_subreddit_posts(
                    client, sub, sort="top", time_filter="month", limit=50,
                )

                # If not enough from monthly top, try yearly
                if len(stories) < 10:
                    logger.info("Few stories from r/%s monthly, trying yearly", sub)
                    yearly = await self._fetch_subreddit_posts(
                        client, sub, sort="top", time_filter="year", limit=50,
                    )
                    # Merge, dedup by post_id
                    seen = {s.post_id for s in stories}
                    for s in yearly:
                        if s.post_id not in seen:
                            stories.append(s)
                            seen.add(s.post_id)

                # Filter out excluded (already used) posts
                stories = [s for s in stories if s.post_id not in exclude]

                # Apply keyword filter if theme suggests it
                stories = self._filter_by_theme_keywords(stories, theme)

                all_stories.extend(stories)
                logger.info("r/%s: %d stories after filtering", sub, len(stories))

        if not all_stories:
            raise RuntimeError(
                f"No Reddit stories found for theme '{theme}'. "
                "Try a different theme or check your internet connection."
            )

        # Diversify and select stories up to target word count
        selected = self._diversify_stories(all_stories, target_word_count)

        total_words = sum(s.word_count for s in selected)
        logger.info(
            "Selected %d stories (%d words) from %d candidates",
            len(selected), total_words, len(all_stories),
        )

        if total_words < target_word_count * 0.5:
            logger.warning(
                "Only found %d words (target: %d). Video may be shorter than expected.",
                total_words, target_word_count,
            )

        return selected

    async def _fetch_subreddit_posts(
        self,
        client: httpx.AsyncClient,
        subreddit: str,
        sort: str = "top",
        time_filter: str = "month",
        limit: int = 50,
    ) -> List[RedditStory]:
        """Fetch posts from a subreddit. Uses OAuth when configured."""
        # OAuth endpoints don't take .json suffix.
        if self._use_oauth:
            url = f"{self.base_url}/r/{subreddit}/{sort}"
        else:
            url = f"{self.base_url}/r/{subreddit}/{sort}.json"
        params = {"limit": limit, "t": time_filter, "raw_json": 1}
        headers = {}
        if self._use_oauth and self._oauth_token:
            headers["Authorization"] = f"Bearer {self._oauth_token}"

        # Rate limiting
        await self._rate_limit()

        for attempt in range(3):
            try:
                resp = await client.get(url, params=params, headers=headers)

                if resp.status_code == 429:
                    wait = 2 ** (attempt + 1) * 5
                    logger.warning("Rate limited on r/%s, waiting %ds", subreddit, wait)
                    await asyncio.sleep(wait)
                    continue

                if resp.status_code in (403, 404):
                    logger.warning("r/%s returned %d, skipping", subreddit, resp.status_code)
                    return []

                resp.raise_for_status()

                # Check we got JSON, not HTML
                content_type = resp.headers.get("content-type", "")
                if "json" not in content_type:
                    logger.warning("r/%s returned non-JSON (%s), skipping", subreddit, content_type)
                    return []

                data = resp.json()
                posts = data.get("data", {}).get("children", [])

                stories = []
                for post in posts:
                    story = self._parse_post(post.get("data", {}))
                    if story is not None:
                        stories.append(story)

                return stories

            except httpx.HTTPError as e:
                if attempt < 2:
                    wait = 2 ** (attempt + 1)
                    logger.warning("HTTP error on r/%s: %s, retrying in %ds", subreddit, e, wait)
                    await asyncio.sleep(wait)
                else:
                    logger.error("Failed to fetch r/%s after 3 attempts: %s", subreddit, e)
                    return []

        return []

    def _parse_post(self, data: dict) -> Optional[RedditStory]:
        """Parse a Reddit post JSON object into a RedditStory, or None if invalid."""
        # Must be a selftext post
        if not data.get("is_self", False):
            return None

        selftext = data.get("selftext", "").strip()

        # Skip deleted/removed
        if selftext in ("[deleted]", "[removed]", ""):
            return None

        # Skip NSFW
        if data.get("over_18", False):
            return None

        word_count = len(selftext.split())

        # Minimum length
        if word_count < self.min_words:
            return None

        # Minimum score
        score = data.get("score", 0)
        if score < self.min_score:
            return None

        permalink = data.get("permalink", "")
        url = f"https://www.reddit.com{permalink}" if permalink else ""

        return RedditStory(
            subreddit=data.get("subreddit", "unknown"),
            post_id=data.get("id", ""),
            title=data.get("title", "Untitled"),
            author=data.get("author", "u/[deleted]"),
            selftext=selftext,
            score=score,
            url=url,
            created_utc=data.get("created_utc", 0.0),
            word_count=word_count,
        )

    def _select_subreddits(
        self,
        theme: str,
        channel_config_subs: Optional[Dict] = None,
    ) -> List[str]:
        """Select subreddits based on theme keywords."""
        theme_lower = theme.lower()

        # Check for theme keyword matches
        for keyword, subs in _THEME_SUBREDDITS.items():
            if keyword in theme_lower:
                logger.info("Theme '%s' matched keyword '%s' -> %s", theme, keyword, subs)
                return subs

        # No match — use configured or default mix
        if channel_config_subs:
            tier1 = channel_config_subs.get("subreddits_tier1", TIER1_SUBREDDITS)
            tier2 = channel_config_subs.get("subreddits_tier2", TIER2_SUBREDDITS)
        else:
            tier1 = TIER1_SUBREDDITS
            tier2 = TIER2_SUBREDDITS

        # Pick 3 from tier1, 2 from tier2
        selected = random.sample(tier1, min(3, len(tier1)))
        selected += random.sample(tier2, min(2, len(tier2)))
        return selected

    def _filter_by_theme_keywords(
        self, stories: List[RedditStory], theme: str,
    ) -> List[RedditStory]:
        """Optionally filter stories by theme keywords in title/body.

        Only applies for specific themes like 'roommate', 'neighbor', 'wedding'
        where the subreddit is broad (like AITA) but the theme is specific.
        """
        # Keywords that warrant post-level filtering
        specific_keywords = {
            "roommate": ["roommate", "roomie", "housemate", "flatmate"],
            "neighbor": ["neighbor", "neighbour", "next door"],
            "wedding": ["wedding", "bride", "groom", "bridesmaid"],
            "in-law": ["in-law", "mother-in-law", "father-in-law", "mil ", "fil "],
        }

        theme_lower = theme.lower()
        for keyword, search_terms in specific_keywords.items():
            if keyword in theme_lower:
                filtered = [
                    s for s in stories
                    if any(
                        term in s.title.lower() or term in s.selftext.lower()
                        for term in search_terms
                    )
                ]
                if filtered:
                    logger.info(
                        "Theme keyword '%s' filtered %d -> %d stories",
                        keyword, len(stories), len(filtered),
                    )
                    return filtered
                # If filter is too aggressive, return all
                logger.info(
                    "Theme keyword '%s' filtered all stories, keeping originals", keyword,
                )

        return stories

    def _diversify_stories(
        self, stories: List[RedditStory], target_words: int,
    ) -> List[RedditStory]:
        """Select a diverse mix of stories up to target word count."""
        # Sort by score within each subreddit
        by_sub: Dict[str, List[RedditStory]] = {}
        for s in stories:
            by_sub.setdefault(s.subreddit, []).append(s)
        for sub_stories in by_sub.values():
            sub_stories.sort(key=lambda s: s.score, reverse=True)

        # When only 1 subreddit, allow unlimited picks from it
        num_subs = len(by_sub)
        max_per_sub = self.max_stories_per_sub if num_subs > 1 else 999

        # Round-robin pick from subreddits
        selected: List[RedditStory] = []
        sub_counts: Dict[str, int] = {}
        total_words = 0

        max_rounds = max(len(v) for v in by_sub.values()) if by_sub else 0
        sub_names = list(by_sub.keys())
        random.shuffle(sub_names)

        for round_idx in range(max_rounds):
            if total_words >= target_words:
                break
            for sub in sub_names:
                if total_words >= target_words:
                    break
                if sub_counts.get(sub, 0) >= max_per_sub:
                    continue
                sub_list = by_sub[sub]
                if round_idx < len(sub_list):
                    story = sub_list[round_idx]
                    selected.append(story)
                    sub_counts[sub] = sub_counts.get(sub, 0) + 1
                    total_words += story.word_count

        return selected

    async def _rate_limit(self) -> None:
        """Enforce rate limiting between requests."""
        now = time.monotonic()
        elapsed = now - self._last_request_time
        if elapsed < MIN_DELAY_SECONDS:
            wait = MIN_DELAY_SECONDS - elapsed
            await asyncio.sleep(wait)
        self._last_request_time = time.monotonic()

    def save_stories(self, stories: List[RedditStory], path: Path) -> None:
        """Save fetched stories to JSON for audit trail."""
        path.parent.mkdir(parents=True, exist_ok=True)
        data = [s.model_dump() for s in stories]
        path.write_text(json.dumps(data, indent=2, default=str))
        logger.info("Saved %d stories to %s", len(stories), path)

    @staticmethod
    def load_used_post_ids(output_dir: Path, channel_name: str) -> Set[str]:
        """Load previously used post IDs for deduplication."""
        path = output_dir / channel_name / "_used_post_ids.json"
        if path.exists():
            try:
                data = json.loads(path.read_text())
                return set(data)
            except (json.JSONDecodeError, TypeError):
                return set()
        return set()

    @staticmethod
    def save_used_post_ids(
        output_dir: Path, channel_name: str, new_ids: List[str],
    ) -> None:
        """Append new post IDs to the deduplication file."""
        path = output_dir / channel_name / "_used_post_ids.json"
        path.parent.mkdir(parents=True, exist_ok=True)

        existing: List[str] = []
        if path.exists():
            try:
                existing = json.loads(path.read_text())
            except (json.JSONDecodeError, TypeError):
                existing = []

        all_ids = list(set(existing + new_ids))
        path.write_text(json.dumps(all_ids, indent=2))
        logger.info("Saved %d total used post IDs to %s", len(all_ids), path)
