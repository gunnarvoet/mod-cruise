"""NMEA 0183 sentence parsing and merging into position records.

GGA and RMC give time and position (RMC also date, speed, and course), VTG speed
and course, HDT heading, DPT depth. A record is produced on each position
sentence with the latest values of the others.
"""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta

from modcruise.feed import PositionRecord

log = logging.getLogger("modcruise.feed")

# Minimum field counts after the sentence type, per type we read.
MIN_FIELDS = {"GGA": 10, "RMC": 10, "VTG": 8, "HDT": 2, "DPT": 2}


def _checksum_ok(body: str, given: str) -> bool:
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    try:
        return cs == int(given[:2], 16)
    except ValueError:
        return False


def parse_line(line: str) -> tuple[str, list[str]] | None:
    """Split one sentence into its type (without the talker) and its fields.

    Returns ``None`` for a line without ``$``, a wrong checksum when ``*`` is
    present, or fewer fields than the type needs.
    """
    line = line.strip()
    if not line.startswith("$"):
        return None
    body = line[1:]
    if "*" in body:
        body, _, given = body.partition("*")
        if not _checksum_ok(body, given):
            return None
    parts = body.split(",")
    head = parts[0]
    if len(head) < 3:
        return None
    kind = head[-3:]
    fields = parts[1:]
    if len(fields) < MIN_FIELDS.get(kind, 0):
        return None
    return kind, fields


def _coord(value: str, hemi: str, width: int) -> float | None:
    """``ddmm.mmmm`` (width 2) or ``dddmm.mmmm`` (width 3) with a hemisphere letter.

    None unless the degrees are zero padded to ``width`` digits and the letter is
    one of N S E W: an unpadded field would be read with the digits shifted.
    """
    if not value or hemi not in ("N", "S", "E", "W"):
        return None
    if len(value.split(".")[0]) != width + 2:
        return None
    try:
        deg = float(value[:width])
        minutes = float(value[width:])
    except ValueError:
        return None
    out = deg + minutes / 60.0
    return -out if hemi in ("S", "W") else out


def _hms(value: str) -> time | None:
    if len(value) < 6:
        return None
    try:
        h, m = int(value[0:2]), int(value[2:4])
        s = float(value[4:])
        whole = int(s)  # raises on nan and inf
        micro = round((s - whole) * 1e6)
        if micro >= 1_000_000:  # the fraction rounded up to a full second
            whole += 1
            micro -= 1_000_000
        # second 60 (leap second) and hour 24 are valid NMEA that time() cannot hold
        return time(h, m, whole, micro)
    except (ValueError, OverflowError):
        return None


def _float(value: str) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


class Merger:
    """Combine sentences of several types into position records.

    Parameters
    ----------
    sentences : list of str
        Sentence types to read; others are ignored.
    now : callable, optional
        The current UTC time, for the date of a GGA fix (which has none) and for
        placing a fix on the right side of midnight. Replaced in tests.
    """

    def __init__(self, sentences: list[str], now: Callable[[], datetime] | None = None) -> None:
        self.sentences = set(sentences)
        self._now = now or (lambda: datetime.now(UTC))
        self.sog_kn: float | None = None
        self.cog: float | None = None
        self.heading: float | None = None
        self.depth_m: float | None = None
        self.rmc_date: date | None = None
        self._bad_coord: str | None = None  # the last rejected coordinate, logged once

    def _warn_coord(self, fields: list[str]) -> None:
        """Log a position field the parser refuses, once per distinct value.

        A receiver that omits the zero padding or the hemisphere letter would
        otherwise give no fix and no clue: the page shows a stale feed only.
        """
        if not any(fields):
            return  # no fix in the sentence, nothing to report
        text = ",".join(fields)
        if text != self._bad_coord:
            log.warning("coordinate refused (needs ddmm.m,N and dddmm.m,E zero padded): %s", text)
            self._bad_coord = text

    def _day(self) -> date:
        """The date for a fix that has none of its own.

        The last RMC date while it is within a day of the clock, else the clock's date.
        An RMC date that never expired froze a GGA-only feed after day one: every fix was
        stamped a day old, the midnight correction spans one day only, and the stale
        records were dropped.
        """
        today = self._now().date()
        if self.rmc_date is not None and abs((self.rmc_date - today).days) <= 1:
            return self.rmc_date
        return today

    def feed(self, line: str) -> PositionRecord | None:
        parsed = parse_line(line)
        if parsed is None:
            return None
        kind, f = parsed
        if kind not in self.sentences:
            return None
        if kind == "VTG":
            if f[0]:
                self.cog = _float(f[0])
            if f[4]:
                self.sog_kn = _float(f[4])
            return None
        if kind == "HDT":
            if f[0]:
                self.heading = _float(f[0])
            return None
        if kind == "DPT":
            if f[0]:
                depth = _float(f[0])
                # a positive offset is transducer to waterline, so it makes a water depth;
                # a negative one is to the keel and is left out
                offset = _float(f[1]) if len(f) > 1 else None
                if depth is not None and offset is not None and offset > 0:
                    depth += offset
                self.depth_m = depth
            return None
        if kind == "GGA":
            if f[5] in ("", "0"):
                return None
            lat, lon = _coord(f[1], f[2], 2), _coord(f[3], f[4], 3)
            clock = _hms(f[0])
            if lat is None or lon is None:
                self._warn_coord(f[1:5])
                return None
            if clock is None:
                return None
            day = self._day()
            return self._record(day, clock, lat, lon, "GGA", dated=False)
        if kind == "RMC":
            if f[1] != "A":
                return None
            lat, lon = _coord(f[2], f[3], 2), _coord(f[4], f[5], 3)
            clock = _hms(f[0])
            if lat is None or lon is None:
                self._warn_coord(f[2:6])
                return None
            if clock is None:
                return None
            if f[6]:
                self.sog_kn = _float(f[6])
            if f[7]:
                self.cog = _float(f[7])
            dated = False
            if len(f[8]) == 6:
                try:
                    self.rmc_date = date(2000 + int(f[8][4:6]), int(f[8][2:4]), int(f[8][0:2]))
                    dated = True
                except ValueError:
                    pass
            # a sentence carrying its own date keeps it whatever the clock says
            day = self.rmc_date if dated else self._day()
            return self._record(day, clock, lat, lon, "RMC", dated=dated)
        return None

    def _record(
        self, day: date, clock: time, lat: float, lon: float, kind: str, dated: bool
    ) -> PositionRecord:
        t = datetime.combine(day, clock, tzinfo=UTC)
        # The date of a GGA fix comes from the clock or from the last RMC, so a fix on
        # the other side of midnight lands a day off: a fix stamped 23:59:58 arriving at
        # 00:00:03 reads a day ahead, one stamped 00:00:05 while the date is still
        # yesterday's reads a day behind. Move it by one day when it is off by more than
        # 12 h and less than 36 h. A sentence carrying its own date is left alone.
        if not dated:
            off = t - self._now()
            if timedelta(hours=12) < off < timedelta(hours=36):
                t -= timedelta(days=1)
            elif timedelta(hours=-36) < off < timedelta(hours=-12):
                t += timedelta(days=1)
        return PositionRecord(
            time=t,
            lat=lat,
            lon=lon,
            sog_kn=self.sog_kn,
            cog=self.cog,
            heading=self.heading,
            depth_m=self.depth_m,
            source=f"udp:{kind}",
        )
