"""FastAPI app for the Midnight Control UI."""
from __future__ import annotations

from pathlib import Path

import yaml
from fastapi import FastAPI

from src.studio._paths import PROJECT_ROOT

CHANNELS_DIR: Path = PROJECT_ROOT / "channels"

app = FastAPI(title="Midnight Control API", version="0.1.0")


@app.get("/api/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/api/channels")
def list_channels() -> list[dict]:
    out: list[dict] = []
    if not CHANNELS_DIR.is_dir():
        return out
    for yaml_path in sorted(CHANNELS_DIR.glob("*.yaml")):
        if yaml_path.stem == "example":
            continue
        data = yaml.safe_load(yaml_path.read_text()) or {}
        out.append({
            "name": data.get("name", yaml_path.stem),
            "display_name": data.get("display_name", yaml_path.stem),
            "video_length_minutes": data.get("video_length_minutes"),
        })
    return out
