"""Position feeds: one record type, one adapter per source kind.

Every adapter is an async iterator of `PositionRecord`. `make_feed` picks the
adapter named in the ``[feed]`` section of ``cruise.toml``. Speed over ground is
knots everywhere in ``modcruise``.
"""

from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from modcruise.models import FeedConfig

MS_TO_KN = 1.943844
"""Meters per second to knots."""


def iso_z(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> datetime:
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo is not None else t.replace(tzinfo=UTC)


@dataclass(frozen=True)
class PositionRecord:
    """One fix from a position feed.

    Parameters
    ----------
    time : datetime
        Time of the fix from the source, UTC.
    lat, lon : float
        Decimal degrees, longitude in ``[-180, 180)``.
    sog_kn, cog, heading, depth_m : float or None
        Speed over ground in knots, course and heading in degrees true, water
        depth in meters, where the source has them.
    source : str
        Adapter kind plus the sentence or file name, for example ``udp:GGA``.
    """

    time: datetime
    lat: float
    lon: float
    sog_kn: float | None
    cog: float | None
    heading: float | None
    depth_m: float | None
    source: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["time"] = iso_z(self.time)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "PositionRecord":
        return cls(
            time=parse_iso(d["time"]),
            lat=float(d["lat"]),
            lon=float(d["lon"]),
            sog_kn=_opt(d.get("sog_kn")),
            cog=_opt(d.get("cog")),
            heading=_opt(d.get("heading")),
            depth_m=_opt(d.get("depth_m")),
            source=str(d.get("source", "")),
        )


def _opt(v) -> float | None:
    if v is None or v == "":
        return None
    f = float(v)
    return None if f != f else f


def make_feed(config: FeedConfig, root: Path) -> AsyncIterator[PositionRecord]:
    """The adapter named by ``config.kind``. Relative paths resolve against ``root``."""
    if config.kind == "replay":
        from modcruise.feed.replay import replay

        path = config.path if config.path.is_absolute() else Path(root) / config.path
        return replay(path, speed=config.speed, start=config.start, loop=config.loop)
    if config.kind == "udp":
        from modcruise.feed.udp import listen

        return listen(config.host, config.port, config.sentences)
    if config.kind == "underway":
        from modcruise.feed.underway_feed import import_underway, poll

        import_underway(config.underway_src)  # fail here, not on the first record
        return poll(
            config.ship,
            config.cruise_id,
            config.local_dir,
            config.mount_root,
            source=config.source,
            interval_s=config.interval_s,
            stale_after_s=config.stale_after_s,
            underway_src=config.underway_src,
        )
    raise ValueError(f"unknown feed kind {config.kind!r}")


__all__ = ["MS_TO_KN", "PositionRecord", "iso_z", "make_feed", "parse_iso"]
