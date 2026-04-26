"""Dump the FastAPI OpenAPI spec for Next.js type generation."""
from __future__ import annotations

import json
from pathlib import Path

from src.ui_api.main import app


def main() -> Path:
    out = Path(__file__).resolve().parents[1] / "ui" / "web" / "openapi.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), indent=2))
    print(f"OpenAPI spec → {out}")
    return out


if __name__ == "__main__":
    main()
