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


def _layer_stamps(layers_dir: Path) -> tuple:
    if not layers_dir.is_dir():
        return ()
    return tuple(
        sorted((p.parent.name, p.stat().st_mtime_ns) for p in layers_dir.glob("*/manifest.toml"))
    )


async def watch_layers(layers_dir: Path, interval: float = 1.0) -> AsyncIterator[tuple]:
    """Yield the layer manifest stamps whenever one is added, removed, or rewritten."""
    last = _layer_stamps(layers_dir)
    while True:
        await asyncio.sleep(interval)
        now = _layer_stamps(layers_dir)
        if now != last:
            last = now
            yield now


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
