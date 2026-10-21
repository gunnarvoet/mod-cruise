import asyncio
import socket
from datetime import UTC, date, datetime, time

import pytest

from modcruise.feed.nmea import Merger, _hms, parse_line
from modcruise.feed.udp import listen

GGA = "$GPGGA,143207.00,3241.2000,N,01652.8000,W,1,09,0.9,12.3,M,45.0,M,,*"
RMC_OK = "$GPRMC,143208.00,A,3241.2000,N,01652.8000,W,9.8,284.5,261025,,,A"
RMC_VOID = "$GPRMC,143207.00,V,3241.2000,N,01652.8000,W,9.8,284.5,261025,,,A"


def with_checksum(s):
    body = s[1 : s.index("*")]
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"${body}*{cs:02X}"


def test_parse_line_checksum_and_fields():
    assert parse_line(with_checksum(GGA))[0] == "GGA"
    good = with_checksum(GGA)
    bad = good[:-1] + ("0" if good[-1] != "0" else "1")
    assert parse_line(bad) is None  # wrong checksum
    assert parse_line("$GPGGA,143207.00,3241.2000") is None  # truncated
    assert parse_line("GPGGA,1,2,3") is None  # no $
    assert parse_line("$HEHDT,285.0,T") == ("HDT", ["285.0", "T"])


def test_merger_merges_position_speed_heading_depth():
    now = lambda: datetime(2025, 10, 26, 14, 32, 9, tzinfo=UTC)  # noqa: E731
    m = Merger(["GGA", "RMC", "VTG", "HDT", "DPT"], now=now)
    assert m.feed("$HEHDT,285.0,T") is None
    assert m.feed("$GPVTG,284.5,T,,M,9.8,N,18.1,K") is None
    assert m.feed("$SDDPT,4120.0,0.0") is None
    r = m.feed(with_checksum(GGA))
    assert (r.lat, r.lon) == pytest.approx((32.6867, -16.88), abs=1e-4)
    assert r.time == datetime(2025, 10, 26, 14, 32, 7, tzinfo=UTC)
    assert (r.sog_kn, r.cog, r.heading, r.depth_m) == (9.8, 284.5, 285.0, 4120.0)
    assert r.source == "udp:GGA"


def test_dpt_offset_to_the_waterline_is_added():
    m = Merger(["GGA", "DPT"])
    m.feed("$SDDPT,4120.0,3.5")  # positive offset: transducer to waterline, water depth
    assert m.feed(with_checksum(GGA)).depth_m == 4123.5
    m.feed("$SDDPT,4120.0,-2.0")  # negative offset: to the keel, not a water depth
    assert m.feed(with_checksum(GGA)).depth_m == 4120.0
    m.feed("$SDDPT,4120.0,")
    assert m.feed(with_checksum(GGA)).depth_m == 4120.0


def test_merger_rmc_sets_date_and_drops_void():
    # the clock is on the RMC's day: the GGA that follows takes the RMC date
    m = Merger(["GGA", "RMC"], now=lambda: datetime(2025, 10, 26, 14, 32, tzinfo=UTC))
    assert m.feed(RMC_VOID) is None
    r = m.feed(RMC_OK)
    assert r.time.date() == date(2025, 10, 26) and r.sog_kn == 9.8 and r.source == "udp:RMC"
    assert m.feed(with_checksum(GGA)).time.date() == date(2025, 10, 26)


def test_merger_gga_date_across_midnight_without_rmc():
    # system clock still on the 26th, fix stamped just after midnight: it is the 27th
    m = Merger(["GGA"], now=lambda: datetime(2025, 10, 26, 23, 59, 58, tzinfo=UTC))
    r = m.feed("$GPGGA,000005.00,3241.2000,N,01652.8000,W,1,09,0.9,12.3,M,45.0,M,,")
    assert r.time == datetime(2025, 10, 27, 0, 0, 5, tzinfo=UTC)
    # system clock just past midnight, fix stamped just before: it is still the 26th
    m = Merger(["GGA"], now=lambda: datetime(2025, 10, 27, 0, 0, 3, tzinfo=UTC))
    r = m.feed("$GPGGA,235958.00,3241.2000,N,01652.8000,W,1,09,0.9,12.3,M,45.0,M,,")
    assert r.time == datetime(2025, 10, 26, 23, 59, 58, tzinfo=UTC)


def test_merger_gga_after_midnight_with_a_stale_rmc_date():
    m = Merger(["GGA", "RMC"], now=lambda: datetime(2025, 10, 27, 0, 0, 6, tzinfo=UTC))
    m.feed("$GPRMC,235958.00,A,3241.2000,N,01652.8000,W,9.8,284.5,261025,,,A")  # dated the 26th
    r = m.feed("$GPGGA,000005.00,3241.2000,N,01652.8000,W,1,09,0.9,12.3,M,45.0,M,,")
    assert r.time == datetime(2025, 10, 27, 0, 0, 5, tzinfo=UTC)


def test_merger_ignores_types_not_listed_and_empty_fields():
    m = Merger(["GGA"])
    assert m.feed(RMC_OK) is None
    assert m.feed("$GPGGA,143207.00,,,,,1,09,0.9,12.3,M,45.0,M,,") is None  # empty lat
    assert m.feed("$GPGGA,143207.00,3241.2000,N,01652.8000,W,0,09,0.9,12.3,M,45.0,M,,") is None


async def test_udp_listen_yields_records():
    gen = listen("127.0.0.1", 0, ["GGA", "HDT"])
    first = asyncio.ensure_future(gen.__anext__())
    await asyncio.sleep(0.05)
    port = gen.port
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    payload = b"garbage\r\n$HEHDT,285.0,T\r\n" + with_checksum(GGA).encode() + b"\r\n"
    sock.sendto(payload, ("127.0.0.1", port))
    r = await asyncio.wait_for(first, 2)
    assert r.heading == 285.0 and r.lat == pytest.approx(32.6867, abs=1e-4)
    await gen.aclose()
    sock.close()


@pytest.mark.parametrize(
    "value, expected",
    [
        ("143207.00", time(14, 32, 7)),
        ("143207.9999996", time(14, 32, 8)),  # microseconds round to a full second
        ("235960.00", None),  # leap second: dropped, never raised
        ("235959.9999999", None),  # the microsecond carry reaches second 60: dropped too
        ("240000.00", None),
        ("1432nan", None),
        ("1432inf", None),
        ("1432", None),
        ("14x207.00", None),
    ],
)
def test_hms_edge_cases(value, expected):
    assert _hms(value) == expected


def test_merger_drops_a_bad_time_and_keeps_the_next_sentence():
    m = Merger(["GGA", "RMC"], now=lambda: datetime(2025, 10, 26, 14, 32, tzinfo=UTC))
    assert m.feed("$GPGGA,235960.00,3241.2000,N,01652.8000,W,1,09,0.9,12.3,M,45.0,M,,") is None
    assert m.feed(with_checksum(GGA)) is not None


@pytest.mark.parametrize(
    "value, hemi, width, expected",
    [
        ("3241.2000", "N", 2, 32.6867),
        ("01652.8000", "W", 3, -16.88),
        ("941.2000", "N", 2, None),  # not zero padded
        ("1652.8000", "W", 3, None),
        ("3241.2000", "X", 2, None),  # not a hemisphere
    ],
)
def test_coord_requires_padding_and_a_hemisphere(value, hemi, width, expected):
    from modcruise.feed.nmea import _coord

    got = _coord(value, hemi, width)
    assert got == (expected if expected is None else pytest.approx(expected, abs=1e-3))


async def test_udp_connection_lost_surfaces_as_an_error():
    gen = listen("127.0.0.1", 0, ["GGA"])
    first = asyncio.ensure_future(gen.__anext__())
    await asyncio.sleep(0.05)
    gen._transport.get_protocol().connection_lost(OSError("endpoint closed"))
    with pytest.raises(OSError, match="endpoint closed"):
        await asyncio.wait_for(first, 2)
    assert gen._transport is None


def test_rejected_coordinate_is_logged_once(caplog):
    m = Merger(["GGA"], now=lambda: datetime(2025, 10, 26, 14, 32, tzinfo=UTC))
    bad = with_checksum("$GPGGA,143207.00,3241.2000,N,1652.8000,W,1,09,0.9,12.3,M,45.0,M,,*")
    with caplog.at_level("WARNING", logger="modcruise.feed"):
        assert m.feed(bad) is None and m.feed(bad) is None
        assert m.feed(with_checksum(GGA)) is not None
    hits = [r for r in caplog.records if "coordinate" in r.message]
    assert len(hits) == 1 and "1652.8000" in hits[0].message


def test_merger_gga_two_days_after_the_last_rmc_uses_the_clock():
    # GGA-only after day one: the RMC date from the 26th must not stamp the 28th's fixes
    clock = [datetime(2025, 10, 26, 10, 0, 0, tzinfo=UTC)]
    m = Merger(["GGA", "RMC"], now=lambda: clock[0])
    m.feed("$GPRMC,100000.00,A,3241.2000,N,01652.8000,W,9.8,284.5,261025,,,A")
    clock[0] = datetime(2025, 10, 28, 10, 0, 0, tzinfo=UTC)
    r = m.feed("$GPGGA,100005.00,3241.2000,N,01652.8000,W,1,09,0.9,12.3,M,45.0,M,,")
    assert r.time == datetime(2025, 10, 28, 10, 0, 5, tzinfo=UTC)


def test_merger_rmc_without_a_date_two_days_after_the_last_dated_rmc_uses_the_clock():
    clock = [datetime(2025, 10, 26, 10, 0, 0, tzinfo=UTC)]
    m = Merger(["RMC"], now=lambda: clock[0])
    m.feed("$GPRMC,100000.00,A,3241.2000,N,01652.8000,W,9.8,284.5,261025,,,A")
    clock[0] = datetime(2025, 10, 28, 10, 0, 0, tzinfo=UTC)
    r = m.feed("$GPRMC,100005.00,A,3241.2000,N,01652.8000,W,9.8,284.5,,,,A")
    assert r.time == datetime(2025, 10, 28, 10, 0, 5, tzinfo=UTC)


async def test_udp_feed_rebinds_after_an_error_without_a_second_error():
    gen = listen("127.0.0.1", 0, ["GGA"])
    first = asyncio.ensure_future(gen.__anext__())
    await asyncio.sleep(0.05)
    gen._transport.get_protocol().connection_lost(OSError("endpoint closed"))
    with pytest.raises(OSError, match="endpoint closed"):
        await asyncio.wait_for(first, 2)
    second = asyncio.ensure_future(gen.__anext__())  # rebinds; the old close must not surface
    await asyncio.sleep(0.05)
    assert not second.done()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.sendto(with_checksum(GGA).encode() + b"\r\n", ("127.0.0.1", gen.port))
    r = await asyncio.wait_for(second, 2)
    assert r.lat == pytest.approx(32.6867, abs=1e-4)
    await gen.aclose()
    sock.close()
