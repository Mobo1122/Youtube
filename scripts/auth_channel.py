"""Run the YouTube OAuth flow for a single channel — opens a browser.

Usage:
    python -m scripts.auth_channel <channel_name>
    python -m scripts.auth_channel historian_sleep horror_sleep ...

Writes the resulting token to tokens/<channel>.json. Runs locally on your Mac
because the browser flow needs a localhost callback. After tokens are created,
rsync them to the droplet (or rely on the existing fswatch sync).
"""
from __future__ import annotations

import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

# Keep aligned with src.youtube_uploader.SCOPES — tokens are loaded with
# both lists and any mismatch triggers a refresh that fails with invalid_scope.
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def auth_one(channel: str, client_secrets: Path, tokens_dir: Path) -> Path:
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES)
    print(f"\n=== {channel} ===")
    print("A browser will open. Sign in with the Google account that owns")
    print(f"the YouTube channel for '{channel}'. After you grant access, ")
    print("the token will be saved.")
    creds = flow.run_local_server(port=0)
    out = tokens_dir / f"{channel}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(creds.to_json())
    print(f"  → saved {out}")
    return out


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    client_secrets = repo_root / "client_secret.json"
    tokens_dir = repo_root / "tokens"

    if not client_secrets.is_file():
        print(f"client_secret.json not found at {client_secrets}", file=sys.stderr)
        sys.exit(1)

    channels = sys.argv[1:]
    if not channels:
        print("usage: python -m scripts.auth_channel <channel_name> [<channel_name> ...]",
              file=sys.stderr)
        sys.exit(2)

    for ch in channels:
        try:
            auth_one(ch, client_secrets, tokens_dir)
        except KeyboardInterrupt:
            print("\naborted by user")
            sys.exit(130)


if __name__ == "__main__":
    main()
