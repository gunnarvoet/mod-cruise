"""Server-sent event sources."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path


def _read_current(plan_dir: Path) -> int | None:
    f = plan_dir / "current"
    if not f.exists():
        return None
    text = f.read_text().strip()
    return int(text[1:]) if text else None


async def watch_current(plan_dir: Path, interval: float = 1.0) -> AsyncIterator[dict]:
    """Yield ``{"current_version": n}`` now and whenever ``plan/current`` changes."""
    last = _read_current(plan_dir)
    yield {"current_version": last}
    while True:
        await asyncio.sleep(interval)
        now = _read_current(plan_dir)
        if now != last:
            last = now
            yield {"current_version": now}
