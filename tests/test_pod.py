from datetime import UTC, date, datetime, timedelta

import pytest

from modcruise import models as m
from modcruise.pod import heading, plan_of_day, tex_escape, to_latex
from modcruise.schedule import compute_schedule


def _plan(depart=datetime(2027, 3, 1, 22, tzinfo=UTC)):
    return m.Plan(
        items=[
            m.Port(id="p0", name="P", position=m.Position(lat=0, lon=0), depart=depart),
            m.Station(
                id="s01",
                name="S01",
                position=m.Position(lat=1, lon=0),
                depth=1010,
                work=[m.WorkBlock(kind="ctd")],
            ),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )


def test_rows_in_window_with_transits():
    plan = _plan()
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 12.0, "dm", -1.0)
    assert [r.label for r in rows] == ["→", "S01", "→", "P"]
    assert rows[0].transit and rows[0].work == "transit 60 nm"
    assert rows[1].work == "CTD to 1000 m"
    assert rows[1].lat == "01° 00.00' N" and rows[1].depth == "1010 m"


def test_departure_row_excluded_before_window():
    plan = _plan()
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 12.0, "decimal", -1.0)
    assert all(r.item_id != "p0" for r in rows)


def test_lookahead_includes_next_day_item():
    # depart at 20:00Z March 2: S01 arrives 02:00Z March 3, inside a 12 h lookahead past 01:00Z
    plan = _plan(depart=datetime(2027, 3, 2, 20, tzinfo=UTC))
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 12.0, "decimal", -1.0)
    assert "S01" in [r.label for r in rows]


def test_zero_lookahead_excludes_next_day_item():
    plan = _plan(depart=datetime(2027, 3, 2, 20, tzinfo=UTC))
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 0.0, "decimal", -1.0)
    assert "S01" not in [r.label for r in rows]


def test_tow_gives_start_and_end_rows():
    plan = m.Plan(
        items=[
            m.Port(
                id="p0",
                name="P",
                position=m.Position(lat=0, lon=0),
                depart=datetime(2027, 3, 2, 8, tzinfo=UTC),
            ),
            m.Tow(id="t1", name="T1", start=m.Position(lat=1, lon=0), end=m.Position(lat=1, lon=1)),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 24.0, "decimal", 0.0)
    labels = [r.label for r in rows]
    assert "T1 start" in labels and "T1 end" in labels
    assert rows[labels.index("T1 start")].work == "tow at 4.0 kn, 60 nm"
    assert rows[labels.index("T1 end")].work == "recover"


def test_line_rows_say_line_and_end_of_line():
    plan = m.Plan(
        items=[
            m.Port(
                id="p0",
                name="P",
                position=m.Position(lat=0, lon=0),
                depart=datetime(2027, 3, 2, 8, tzinfo=UTC),
            ),
            m.Tow(
                id="t1",
                name="T1",
                start=m.Position(lat=1, lon=0),
                end=m.Position(lat=1, lon=1),
                towed=False,
            ),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 24.0, "decimal", 0.0)
    labels = [r.label for r in rows]
    assert rows[labels.index("T1 start")].work == "line at 4.0 kn, 60 nm"
    assert rows[labels.index("T1 end")].work == "end of line"
    assert all("tow" not in r.work and "recover" not in r.work for r in rows)


def test_window_independent_of_stored_offset():
    from datetime import timedelta, timezone

    plus1 = timezone(timedelta(hours=1))
    # same instant as the default fixture's 22:00Z, stored with a +01:00 offset
    plan = _plan(depart=datetime(2027, 3, 1, 23, tzinfo=plus1))
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 12.0, "dm", -1.0)
    assert [r.label for r in rows] == ["→", "S01", "→", "P"]


def test_weather_block_row_has_no_position():
    plan = m.Plan(
        items=[
            m.Port(
                id="p0",
                name="P",
                position=m.Position(lat=0, lon=0),
                depart=datetime(2027, 3, 2, 8, tzinfo=UTC),
            ),
            m.WeatherBlock(id="wx", name="WX", hours=12),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 0.0, "decimal", 0.0)
    wx = [r for r in rows if r.label == "WX"][0]
    assert wx.work == "weather contingency" and wx.lat == "" and wx.duration_hours == 12.0


def test_free_time_row_before_transit():
    plan = _plan()
    plan.items[-1].arrive = datetime(2027, 3, 2, 18, tzinfo=UTC)
    s = compute_schedule(plan)
    rows = plan_of_day(s, plan, date(2027, 3, 2), 12.0, "dm", 0.0)
    labels = [r.label for r in rows]
    k = labels.index("free")
    assert labels[k - 1 :] == ["S01", "free", "→", "P"]
    stn = s.rows[1]
    assert rows[k].work == "free time before P"
    assert rows[k].time == stn.depart - timedelta(hours=stn.idle_hours)
    assert rows[k].duration_hours == pytest.approx(stn.idle_hours)
    assert rows[k + 1].time == stn.depart


def test_free_time_spanning_the_day_shows_from_its_start():
    plan = _plan()
    plan.items[-1].arrive = datetime(2027, 3, 5, tzinfo=UTC)
    s = compute_schedule(plan)
    rows = plan_of_day(s, plan, date(2027, 3, 3), 0.0, "dm", 0.0)
    assert [r.label for r in rows] == ["free"]
    assert rows[0].time == datetime(2027, 3, 3, tzinfo=UTC)
    assert rows[0].duration_hours == pytest.approx(
        (s.rows[1].depart - rows[0].time).total_seconds() / 3600
    )


def test_item_note_on_item_row_only():
    plan = _plan()
    plan.items[1].note = "check the winch"
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 12.0, "dm", -1.0)
    assert [r.note for r in rows] == ["", "check the winch", "", ""]


def test_tow_note_on_start_row():
    plan = m.Plan(
        items=[
            m.Port(
                id="p0",
                name="P",
                position=m.Position(lat=0, lon=0),
                depart=datetime(2027, 3, 2, 8, tzinfo=UTC),
            ),
            m.Tow(
                id="t1",
                name="T1",
                start=m.Position(lat=1, lon=0),
                end=m.Position(lat=1, lon=1),
                note="slow turns",
            ),
            m.Port(id="p1", name="P", position=m.Position(lat=0, lon=0)),
        ]
    )
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 24.0, "decimal", 0.0)
    notes = {r.label: r.note for r in rows}
    assert notes["T1 start"] == "slow turns" and notes["T1 end"] == ""


def test_tex_escape_specials_and_symbols():
    assert tex_escape("A&B 5% #1 x_y") == r"A\&B 5\% \#1 x\_y"
    assert tex_escape("01° 00.00' N") == r"01\textdegree{} 00.00' N"
    assert tex_escape("→") == r"$\rightarrow$"
    assert tex_escape("32° 33.0′ N, 16″") == r"32\textdegree{} 33.0$'$ N, 16$''$"
    # a prime followed by an ASCII apostrophe used to read as a closing double quote
    assert tex_escape("41′'s") == r"41$'$'s"
    assert (
        tex_escape("a–b … 2×3 ±1 ≤ ≥ ≈ µ “q” ‘s’")
        == r"a--b \ldots{} 2$\times$3 $\pm$1 $\leq$ $\geq$ $\approx$ $\mu$ ``q'' `s'"
    )


def test_heading_matches_web_page():
    title, meta = heading(date(2027, 3, 2), "RRS Test", "T01", 3, None, -8.0)
    assert title == "Plan of the day — Tue 2027-03-02"
    assert meta == "RRS Test · cruise T01 · plan v3 · times UTC · local = UTC−8"


def test_to_latex_table_and_notes():
    plan = _plan()
    plan.items[1].note = "check the winch\nspare CTD"
    rows = plan_of_day(compute_schedule(plan), plan, date(2027, 3, 2), 12.0, "dm", -1.0)
    tex = to_latex(rows, "Plan of the day", "meta", notes="first light\nsecond")
    assert tex.startswith(r"\documentclass") and tex.rstrip().endswith(r"\end{document}")
    assert r"S01 & CTD to 1000 m & 01\textdegree{} 00.00' N" in tex
    assert r"\rowcolor{transit}" in tex
    assert r"\textbf{Notes:} first light \\ second" in tex
    # notes left out stay in the file, commented, for editing
    assert r"% \itemnote{check the winch\newline spare CTD}" in tex
    assert tex.count("\n" + r"% \itemnote{}" + "\n") == len(rows) - 1
    tex = to_latex(rows, "Plan of the day", "meta", item_notes=True)
    assert "\n" + r"\itemnote{check the winch\newline spare CTD}" in tex


def test_item_under_way_at_window_start_shows_remaining_hours():
    # S01 arrives 03:00Z March 2 and works into the next day's window
    plan = _plan(depart=datetime(2027, 3, 1, 21, tzinfo=UTC))
    s = compute_schedule(plan)
    row = next(r for r in s.rows if r.item_id == "s01")
    day_start = datetime(2027, 3, 2, 4, tzinfo=UTC)
    assert row.arrive < day_start < row.depart  # the test plan straddles the start
    rows = plan_of_day(s, plan, date(2027, 3, 2), 12.0, "dm", -4.0)
    ongoing = next(r for r in rows if r.item_id == "s01")
    assert ongoing.time == day_start
    assert ongoing.work == "CTD to 1000 m"
    assert ongoing.note == "under way since 02 Mar 03:00"
    busy_end = row.depart - timedelta(hours=row.idle_hours)
    assert ongoing.duration_hours == pytest.approx((busy_end - day_start).total_seconds() / 3600)
