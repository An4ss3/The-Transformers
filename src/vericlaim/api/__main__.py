"""``uv run python -m vericlaim.api``: serve the API on 127.0.0.1:8000 (local only)."""

from __future__ import annotations

import uvicorn


def main() -> None:
    uvicorn.run("vericlaim.api.main:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
