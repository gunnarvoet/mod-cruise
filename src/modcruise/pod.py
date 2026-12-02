"""Plan-of-the-day rows for a printable table.

The day runs from local midnight to local midnight plus a lookahead. Each
scheduled item gives one row, preceded by a transit row when the ship
steams to it, and by a free-time row when it waits for a fixed arrival.
Tows give a start and an end row. Item rows carry the item's note; a tow
carries it on its start row only. ``to_latex`` writes the rows as a
standalone LaTeX document for further editing.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from modcruise import geo
from modcruise.models import Mooring, Plan, Position, Station, Tow, WeatherBlock
from modcruise.schedule import Schedule
from modcruise.timemodel import cast_depth


@dataclass
class PodRow:
    time: datetime
    item_id: str | None
    label: str
    work: str
    lat: str
    lon: str
    depth: str
    duration_hours: float | None
    transit: bool
    note: str = ""


def _work_text(plan: Plan, item_id: str) -> str:
    it = plan.item(item_id)
    if isinstance(it, Station):
        parts = []
        for b in it.work:
            if b.kind == "ctd":
                d = cast_depth(b, it.depth, plan.params.ctd)
                parts.append("CTD" if d is None else f"CTD to {d:.0f} m")
            elif b.kind == "micro":
                n = plan.params.micro.profiles if b.profiles is None else b.profiles
                parts.append(f"micro {n} profiles")
            else:
                parts.append(f"custom: {b.label}" if b.label else "custom")
        return ", ".join(parts) if parts else "station"
    if isinstance(it, Mooring):
        return f"mooring {it.action}"
    if isinstance(it, WeatherBlock):
        return "weather contingency"
    if isinstance(it, Tow) and not it.towed:
        return "line"
    return it.kind


def _coords(p: Position | None, fmt: geo.CoordFormat) -> tuple[str, str]:
    if p is None:
        return "", ""
    return geo.format_lat(p.lat, fmt), geo.format_lon(p.lon, fmt)


def plan_of_day(
    schedule: Schedule,
    plan: Plan,
    day: date,
    lookahead_hours: float,
    coord_format: geo.CoordFormat,
    utc_offset_hours: float,
) -> list[PodRow]:
    """Rows for the local day plus lookahead.

    Parameters
    ----------
    schedule : Schedule
    plan : Plan
        The plan the schedule was computed from, for depths and work text.
    day : date
        Local calendar day.
    lookahead_hours : float
        Hours past the following local midnight to include.
    coord_format : {"dm", "decimal"}
    utc_offset_hours : float
        Local clock offset from UTC.
    """
    tz = timedelta(hours=utc_offset_hours)
    start = datetime(day.year, day.month, day.day, tzinfo=UTC) - tz
    end = start + timedelta(hours=24 + lookahead_hours)

    rows: list[PodRow] = []
    prev_depart: datetime | None = None
    for i, r in enumerate(schedule.rows):
        in_window = start <= r.arrive < end
        if in_window and r.distance_nm > 0 and prev_depart is not None:
            rows.append(
                PodRow(
                    time=prev_depart,
                    item_id=None,
                    label="→",
                    work=f"transit {r.distance_nm:.0f} nm",
                    lat="",
                    lon="",
                    depth="",
                    duration_hours=r.steam_hours,
                    transit=True,
                )
            )
        item = plan.item(r.item_id)
        busy_end = r.depart - timedelta(hours=r.idle_hours)
        if isinstance(item, Tow):
            if in_window:
                speed = plan.params.tow.speed_kn if item.tow_speed_kn is None else item.tow_speed_kn
                length = geo.distance_nm(item.start.lat, item.start.lon, item.end.lat, item.end.lon)
                lat, lon = _coords(item.start, coord_format)
                rows.append(
                    PodRow(
                        r.arrive,
                        r.item_id,
                        f"{r.name} start",
                        f"{'tow' if item.towed else 'line'} at {speed:.1f} kn, {length:.0f} nm",
                        lat,
                        lon,
                        "",
                        r.work_hours,
                        False,
                        item.note,
                    )
                )
            if start <= busy_end < end:
                lat, lon = _coords(item.end, coord_format)
                end_text = "recover" if item.towed else "end of line"
                rows.append(
                    PodRow(
                        busy_end, r.item_id, f"{r.name} end", end_text, lat, lon, "", None, False
                    )
                )
        elif in_window or r.arrive < start < busy_end:
            # an item already under way at the window start shows from the window
            # start, with the hours it has left
            lat, lon = _coords(r.arrive_position, coord_format)
            depth = ""
            if isinstance(item, Station | Mooring) and item.depth is not None:
                depth = f"{item.depth:.0f} m"
            note = item.note
            if in_window:
                t, hours = r.arrive, r.work_hours
            else:
                t, hours = start, (busy_end - start).total_seconds() / 3600.0
                since = f"under way since {r.arrive.astimezone(UTC):%d %b %H:%M}"
                note = f"{since}; {note}" if note.strip() else since
            rows.append(
                PodRow(
                    t,
                    r.item_id,
                    r.name,
                    _work_text(plan, r.item_id),
                    lat,
                    lon,
                    depth,
                    hours,
                    False,
                    note,
                )
            )
        # a wait that only overlaps the window still shows, from the window start
        if r.idle_hours > 0 and busy_end < end and r.depart > start:
            t = max(busy_end, start)
            nxt = schedule.rows[i + 1].name if i + 1 < len(schedule.rows) else ""
            rows.append(
                PodRow(
                    time=t,
                    item_id=None,
                    label="free",
                    work=f"free time before {nxt}",
                    lat="",
                    lon="",
                    depth="",
                    duration_hours=(r.depart - t).total_seconds() / 3600.0,
                    transit=True,
                )
            )
        prev_depart = r.depart
    return rows


def heading(
    day: date,
    ship: str,
    cruise_id: str,
    version: int | None,
    saved_at: datetime | None,
    utc_offset_hours: float,
) -> tuple[str, str]:
    """Title and meta line of the plan of the day, as the web page shows them."""
    title = f"Plan of the day — {day.strftime('%a')} {day.isoformat()}"
    off = utc_offset_hours
    off_text = "local = UTC" if off == 0 else f"local = UTC{'+' if off > 0 else '−'}{abs(off):g}"
    meta = f"{ship} · cruise {cruise_id} · plan v{'?' if version is None else version}"
    if saved_at is not None:
        meta += f" ({saved_at.astimezone(UTC).strftime('%H:%M')} UTC)"
    return title, f"{meta} · times UTC · {off_text}"


_TEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "°": r"\textdegree{}",
    "→": r"$\rightarrow$",
    "−": r"$-$",
    "—": "---",
    "·": r"$\cdot$",
    # typographic quotes and primes, which pdflatex's T1 tables do not hold
    # math primes: a text ' after a prime would pair into a closing double quote
    "′": r"$'$",
    "″": r"$''$",
    "‘": "`",
    "’": "'",
    "“": "``",
    "”": "''",
    "–": "--",
    "…": r"\ldots{}",
    "×": r"$\times$",
    "±": r"$\pm$",
    "µ": r"$\mu$",
    "μ": r"$\mu$",
    "≈": r"$\approx$",
    "≤": r"$\leq$",
    "≥": r"$\geq$",
}


def tex_escape(text: str) -> str:
    """Escape LaTeX specials and map the non-ASCII symbols the rows use."""
    return "".join(_TEX_ESCAPES.get(c, c) for c in text)


def _tex_lines(text: str) -> str:
    return r" \\ ".join(tex_escape(line) for line in text.strip().splitlines())


def to_latex(
    rows: list[PodRow],
    title: str,
    meta: str,
    notes: str = "",
    item_notes: bool = False,
) -> str:
    """A standalone LaTeX document with the plan-of-the-day table.

    Parameters
    ----------
    rows : list of PodRow
    title : str
    meta : str
        The line under the title: ship, cruise, plan version, time zone.
    notes : str
        The day's notes, printed under the table.
    item_notes : bool
        Print item notes as a line under their rows. Notes left out and rows
        without a note get a commented-out ``\\itemnote`` line to fill in.
    """
    body = []
    for r in rows:
        dur = "" if r.duration_hours is None else f"{r.duration_hours:.1f} h"
        cells = [
            r.time.astimezone(UTC).strftime("%H:%M"),
            r.label,
            r.work,
            r.lat,
            r.lon,
            r.depth,
            dur,
        ]
        line = " & ".join(tex_escape(c) for c in cells) + r" \\"
        if r.transit:
            line = r"\rowcolor{transit}" + line
        body.append(line)
        note = r"\itemnote{" + r"\newline ".join(map(tex_escape, r.note.strip().splitlines())) + "}"
        body.append(note if item_notes and r.note.strip() else "% " + note)
    notes_tex = _tex_lines(notes) if notes.strip() else r"\vspace{3\baselineskip}"
    return "\n".join(
        [
            r"\documentclass[10pt]{article}",
            r"\usepackage[T1]{fontenc}",
            r"\usepackage[a4paper,margin=15mm]{geometry}",
            r"\usepackage{xltabular,booktabs}",
            r"\usepackage[table]{xcolor}",
            r"\definecolor{transit}{gray}{0.93}",
            r"\pagestyle{empty}",
            r"\setlength{\parindent}{0pt}",
            r"\setlength{\LTleft}{0pt}",
            r"\newlength{\timewidth}",
            r"\newlength{\notewidth}",
            r"% a note row under an item, spanning all columns but the time",
            r"\newcommand{\itemnote}[1]{&\multicolumn{6}{>{\itshape}p{\notewidth}@{}}{#1}\\}",
            r"\begin{document}",
            r"{\large\bfseries " + tex_escape(title) + r"}\\[2pt]",
            r"{\small\color{darkgray} " + tex_escape(meta) + r"}",
            r"\medskip",
            r"{\small",
            r"\settowidth{\timewidth}{00:00}",
            r"\setlength{\notewidth}{\dimexpr\linewidth-\timewidth-2\tabcolsep\relax}",
            r"% item notes: edit the \itemnote lines, uncomment a % \itemnote{} to add one",
            r"\begin{xltabular}{\linewidth}{@{}p{\timewidth}lXllrr@{}}",
            r"\toprule",
            r"time & item & work & lat & lon & depth & dur \\",
            r"\midrule",
            r"\endhead",
            *body,
            r"\bottomrule",
            r"\end{xltabular}}",
            r"\textbf{Notes:} " + notes_tex,
            r"\end{document}",
            "",
        ]
    )
