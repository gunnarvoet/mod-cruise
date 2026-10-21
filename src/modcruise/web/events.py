"""Server-sent event sources."""

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path

log = logging.getLogger("modcruise.live")


def _read_current(plan_dir: Path) -> int | None:
    f = plan_dir / "current"
    if not f.exists():
        return None
    text = f.read_text().strip()
    if not text:
        raise ValueError("plan/current is empty")
    return int(text[1:])


async def watch_current(plan_dir: Path, interval: float = 1.0) -> AsyncIterator[dict]:
    """Yield ``{"current_version": n}`` now and whenever ``plan/current`` changes."""
    last = _read_current(plan_dir)
    yield {"current_version": last}
    bad: str | None = None  # the last unreadable-file message, logged once
    while True:
        await asyncio.sleep(interval)
        try:
            now = _read_current(plan_dir)
        except (ValueError, OSError) as e:
            # a hand edit or a partial write by another process: not a version change
            if str(e) != bad:
                bad = str(e)
                log.warning("plan/current unreadable: %s", e)
            continue
        bad = None
        if now != last:
            last = now
            yield {"current_version": now}
