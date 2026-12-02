"""Plan, item, parameter, and configuration models.

A plan is an ordered list of items. Every datetime is timezone-aware and
serialized in UTC. Longitudes are normalized into ``[-180, 180)``.
"""

import os
import re
import secrets
import tomllib
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from modcruise import geo
from modcruise.grid import NAME_RE
from modcruise.trackfile import TrackVarStyle

Priority = Literal["essential", "optional"]
ZoneMode = Literal["soft", "hard"]
DepthSource = Literal["grid", "user"]


def _to_utc(d: datetime) -> datetime:
    return d.astimezone(UTC)


def new_id(name: str) -> str:
    """A readable, unique item id: the slugged name plus four random hex characters.

    Examples
    --------
    >>> new_id("OBS 4")  # doctest: +SKIP
    'obs-4-3f9a'
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "item"
    return f"{slug}-{secrets.token_hex(2)}"


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
"""A timezone-aware datetime, normalized to UTC on validation."""


class Position(BaseModel):
    """A geographic position in decimal degrees."""

    lat: float = Field(ge=-90, le=90)
    lon: float

    @field_validator("lon")
    @classmethod
    def _wrap(cls, v: float) -> float:
        return geo.normalize_lon(v)


class WorkBlock(BaseModel):
    """One unit of work at a station.

    Parameters
    ----------
    kind : {"ctd", "micro", "custom"}
    cast_depth : float, optional
        CTD cast depth in m; defaults to water depth minus the bottom altitude.
    bottles : int, optional
        Number of bottle stops; defaults to the cruise parameter.
    profiles : int, optional
        Microstructure profiles; defaults to the cruise parameter.
    hours : float, optional
        Duration of a custom block.
    label : str
        Free text for custom blocks.
    """

    kind: Literal["ctd", "micro", "custom"]
    cast_depth: float | None = None
    bottles: int | None = None
    profiles: int | None = None
    hours: float | None = None
    label: str = ""


class Actual(BaseModel):
    """Actual arrival and departure times recorded at sea."""

    arrived: UtcDatetime | None = None
    departed: UtcDatetime | None = None


class _ItemBase(BaseModel):
    id: str
    name: str
    priority: Priority = "essential"
    daylight_only: bool = False
    extra_hours: float = 0.0
    note: str = ""
    actual: Actual = Field(default_factory=Actual)


class _WorkItem(_ItemBase):
    """An item with work time, which may carry a time window.

    ``start_time`` holds the work until that time: a ship that gets there early
    waits at the item before, as for a fixed port arrival. ``end_time`` fixes the
    departure, so the item's length is whatever time is left. Its work hours
    become a minimum, and an item squeezed below them still ends on time with a
    warning. Either may be set alone.
    """

    start_time: UtcDatetime | None = None
    end_time: UtcDatetime | None = None

    @model_validator(mode="after")
    def _window_order(self) -> "_WorkItem":
        if (
            self.start_time is not None
            and self.end_time is not None
            and self.end_time <= self.start_time
        ):
            raise ValueError("end_time must be after start_time")
        return self


class Port(_ItemBase):
    """Start or end of the cruise. The first port carries the departure time.

    ``arrive`` fixes the arrival at a later port: a plan that gets there early
    waits at the item before it, so the leg ends at that time.
    """

    kind: Literal["port"] = "port"
    position: Position
    depart: UtcDatetime | None = None
    arrive: UtcDatetime | None = None


class Waypoint(_ItemBase):
    """A routing point with no work.

    A pinned waypoint is timed backward from the fixed port arrival after it,
    through any pinned waypoints in between, so it stays close to that arrival.
    """

    kind: Literal["waypoint"] = "waypoint"
    position: Position
    pinned: bool = False


class Station(_WorkItem):
    """A point with one or more work blocks."""

    kind: Literal["station"] = "station"
    position: Position
    depth: float | None = None
    depth_source: DepthSource = "grid"
    depth_grid: str | None = None
    work: list[WorkBlock] = Field(default_factory=list)


class Mooring(_WorkItem):
    """A mooring deployment or recovery with a watch circle."""

    kind: Literal["mooring"] = "mooring"
    position: Position
    depth: float | None = None
    depth_source: DepthSource = "grid"
    depth_grid: str | None = None
    action: Literal["deploy", "recover"]
    mooring_id: str
    watch_radius_nm: float | None = None
    zone_mode: ZoneMode | None = None


class Tow(_WorkItem):
    """A towed section along a straight line.

    ``towed = False`` makes it a line the ship runs with nothing in the water:
    no deploy or recover time, and "line" in place of "tow" and "recover" in the
    plan of the day and on both pages.
    """

    kind: Literal["tow"] = "tow"
    start: Position
    end: Position
    tow_speed_kn: float | None = Field(default=None, gt=0)
    towed: bool = True


class WeatherBlock(_WorkItem):
    """A contingency block of fixed duration with no position."""

    kind: Literal["weather"] = "weather"
    hours: float


class Hazard(_ItemBase):
    """A fixed obstacle, point or polyline, with a standoff distance."""

    kind: Literal["hazard"] = "hazard"
    points: list[Position] = Field(min_length=1)
    standoff_nm: float | None = None
    zone_mode: ZoneMode | None = None


Item = Annotated[
    Port | Waypoint | Station | Mooring | Tow | WeatherBlock | Hazard,
    Field(discriminator="kind"),
]


class CTDParams(BaseModel):
    descent_m_per_min: float = Field(default=60.0, gt=0)
    ascent_m_per_min: float = Field(default=60.0, gt=0)
    slow_zone_m: float = 200.0
    slow_m_per_min: float = Field(default=20.0, gt=0)
    slow_on_ascent: bool = False
    bottle_stop_min: float = 1.0
    bottles: int = 12
    bottom_altitude_m: float = 10.0
    overhead_min: float = 20.0


class MooringParams(BaseModel):
    deploy_hours: float = 6.0
    recover_hours: float = 5.0
    watch_radius_nm: float = 1.0
    zone_mode: ZoneMode = "soft"


class MicroParams(BaseModel):
    profile_min: float = 45.0
    profiles: int = 6


class TowParams(BaseModel):
    speed_kn: float = Field(default=4.0, gt=0)
    deploy_hours: float = 1.0
    recover_hours: float = 1.0


class HazardParams(BaseModel):
    standoff_nm: float = 0.5
    zone_mode: ZoneMode = "hard"


class DaylightParams(BaseModel):
    """Light means the sun above this elevation; -6 degrees is civil twilight."""

    min_sun_elevation_deg: float = -6.0

    @model_validator(mode="before")
    @classmethod
    def _drop_clock_window(cls, data: Any) -> Any:
        """Plans saved before the sun rule carry a local clock window, now unused.

        The old default window (06 to 20 h) is dropped quietly; any other
        window raises a warning, since its warnings now follow the sun.
        """
        if not isinstance(data, dict) or not {"start_hour", "end_hour"} & data.keys():
            return data
        data = dict(data)
        start, end = data.pop("start_hour", 6.0), data.pop("end_hour", 20.0)
        if (start, end) != (6.0, 20.0):
            warnings.warn(
                f"daylight window {start:g} to {end:g} h local is no longer used; light now "
                "means the sun above params.daylight.min_sun_elevation_deg "
                f"({data.get('min_sun_elevation_deg', -6.0):g} deg)",
                stacklevel=2,
            )
        return data


class PodParams(BaseModel):
    lookahead_hours: float = 12.0


class Params(BaseModel):
    """Cruise parameter set for the time model."""

    transit_speed_kn: float = Field(default=10.0, gt=0)
    settle_min: float = 15.0
    ctd: CTDParams = Field(default_factory=CTDParams)
    mooring: MooringParams = Field(default_factory=MooringParams)
    micro: MicroParams = Field(default_factory=MicroParams)
    tow: TowParams = Field(default_factory=TowParams)
    hazard: HazardParams = Field(default_factory=HazardParams)
    daylight: DaylightParams = Field(default_factory=DaylightParams)
    pod: PodParams = Field(default_factory=PodParams)


class Anchor(BaseModel):
    """Override of one item's departure, used to restart the remaining plan from now."""

    item_id: str
    depart: UtcDatetime


class PlanMeta(BaseModel):
    version: int
    author: str
    saved_at: UtcDatetime
    message: str


class Plan(BaseModel):
    """An ordered list of items with the parameters they were planned under."""

    format_version: int = 1
    meta: PlanMeta | None = None
    params: Params = Field(default_factory=Params)
    items: list[Item] = Field(default_factory=list)
    anchor: Anchor | None = None

    @field_validator("format_version")
    @classmethod
    def _known_format(cls, v: int) -> int:
        if v != 1:
            raise ValueError(f"unsupported plan format_version {v}; this library reads version 1")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "Plan":
        seen: set[str] = set()
        for it in self.items:
            if it.id in seen:
                raise ValueError(f"duplicate item id: {it.id}")
            seen.add(it.id)
        if self.anchor is not None and self.anchor.item_id not in seen:
            raise ValueError(f"anchor names unknown item id: {self.anchor.item_id}")
        return self

    def item(self, item_id: str) -> Item:
        """Return the item with the given id.

        Raises
        ------
        KeyError
            If no item has that id.
        """
        for it in self.items:
            if it.id == item_id:
                return it
        raise KeyError(item_id)

    def to_json(self) -> str:
        """Serialize to indented JSON with UTC datetimes."""
        return self.model_dump_json(indent=2)

    @classmethod
    def from_json(cls, text: str) -> "Plan":
        """Parse and validate a plan from JSON text."""
        return cls.model_validate_json(text)


def _expand_path(v: Any) -> Any:
    """Expand ``~`` and environment variables such as ``$HOME`` in a path string."""
    if isinstance(v, str):
        return os.path.expanduser(os.path.expandvars(v))
    return v


class GridSpec(BaseModel):
    """One bathymetry grid in the cruise configuration.

    Parameters
    ----------
    name : str
        Short name reported with every depth taken from this grid.
    path : Path
        netCDF file; relative paths resolve against the cruise directory.
    var : str
        Elevation or depth variable.
    positive_down : bool
        ``True`` when ``var`` is depth positive downward.
    global_ : bool
        The one grid covering the globe, written as ``global`` in TOML.
    """

    model_config = ConfigDict(populate_by_name=True)

    name: str
    path: Annotated[Path, BeforeValidator(_expand_path)]
    var: str = "z"
    positive_down: bool = False
    global_: bool = Field(default=False, alias="global")


class BasemapConfig(BaseModel):
    """The ``[basemap]`` section: tile box, zoom range, and contour defaults."""

    box: list[float] | None = None
    max_zoom: int = 14
    global_max_zoom: int = 6
    contour_interval_m: float = 200.0
    thick_contours_m: list[float] = Field(default_factory=lambda: [1000, 2000, 3000, 4000])
    shore_contour_m: float = 100.0
    colormap: str = "Blues_r"

    @field_validator("box")
    @classmethod
    def _box_order(cls, v: list[float] | None) -> list[float] | None:
        if v is None:
            return v
        if len(v) != 4:
            raise ValueError("box needs four values: west, east, south, north")
        w, e, s, n = v
        if w >= e or s >= n:
            raise ValueError("box must have west < east and south < north")
        return v


FeedKind = Literal["replay", "underway", "udp"]

# Keys of the ``[feed]`` table that belong to one adapter kind only.
FEED_KEYS: dict[str, frozenset[str]] = {
    "replay": frozenset({"path", "speed", "start", "loop"}),
    "underway": frozenset(
        {"ship", "cruise_id", "local_dir", "mount_root", "source", "interval_s", "underway_src"}
    ),
    "udp": frozenset({"host", "port", "sentences"}),
}


class FeedConfig(BaseModel):
    """The ``[feed]`` section: which position adapter runs and how.

    Keys of the other kinds are accepted and ignored; `unused_keys` names them so
    the serve command can warn.
    """

    kind: FeedKind
    log_interval_s: float = 10.0
    stale_after_s: float = 60.0
    # replay
    path: Annotated[Path | None, BeforeValidator(_expand_path)] = None
    speed: float = 1.0
    start: UtcDatetime | None = None
    loop: bool = False
    # underway
    ship: str | None = None
    cruise_id: str | None = None
    local_dir: Annotated[Path | None, BeforeValidator(_expand_path)] = None
    mount_root: Path = Path("/Volumes")
    source: str = "gps"
    interval_s: float = 30.0
    underway_src: Annotated[Path | None, BeforeValidator(_expand_path)] = None
    # udp
    host: str = "0.0.0.0"
    port: int = 10110
    sentences: list[str] = Field(default_factory=lambda: ["GGA", "RMC", "VTG", "HDT", "DPT"])

    @model_validator(mode="after")
    def _required_for_kind(self) -> "FeedConfig":
        if self.kind == "replay" and self.path is None:
            raise ValueError("a replay feed needs path")
        if self.kind == "underway" and None in (self.ship, self.cruise_id, self.local_dir):
            raise ValueError("an underway feed needs ship, cruise_id, and local_dir")
        return self

    def unused_keys(self, given: set[str]) -> list[str]:
        """Names in ``given`` that belong to another adapter kind, sorted."""
        others = set().union(*(v for k, v in FEED_KEYS.items() if k != self.kind))
        return sorted(given & others - FEED_KEYS[self.kind])


class UnderwayLayerConfig(BaseModel):
    """The ``[underway_layer]`` section: the producer of the underway track layer.

    Parameters
    ----------
    name : str
        The layer name, the stem of ``<layers dir>/<name>.nc``.
    ship, cruise_id, local_dir, mount_root, underway_src
        As for the ``underway`` feed. A relative ``local_dir`` resolves against
        the cruise directory.
    gps : str
        The ``underway`` source of the positions.
    interval_s : float
        Seconds between the end of one cycle and the start of the next.
    bin_s : float
        Bin width in seconds for the positions and every variable.
    gap_s : float
        Written into the sidecar: a longer gap breaks the line.
    sources : dict of list of str
        ``underway`` source name to the variables taken from it. A variable may
        be named under one source only.
    vars : dict of TrackVarStyle
        ``[underway_layer.vars.<name>]`` tables with ``title``, ``unit``, ``cmap``,
        ``vmin`` and ``vmax`` for a listed variable. Written into the sidecar every
        cycle, each key given here over the variable's own attributes.
    """

    name: str = "underway"
    ship: str
    cruise_id: str
    local_dir: Annotated[Path, BeforeValidator(_expand_path)]
    mount_root: Annotated[Path, BeforeValidator(_expand_path)] = Path("/Volumes")
    underway_src: Annotated[Path | None, BeforeValidator(_expand_path)] = None
    gps: str = "gps"
    interval_s: float = Field(default=300.0, gt=0)
    bin_s: float = Field(default=60.0, gt=0)
    gap_s: float = Field(default=300.0, gt=0)
    sources: dict[str, list[str]] = Field(min_length=1)
    vars: dict[str, TrackVarStyle] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _vars_listed(self) -> "UnderwayLayerConfig":
        listed = {name for names in self.sources.values() for name in names}
        for name in self.vars:
            if name not in listed:
                raise ValueError(f"vars.{name}: {name} is not listed under any source")
        return self

    @field_validator("name")
    @classmethod
    def _layer_name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(f"layer name {v!r}: use letters, digits, '_', '.', '-'")
        return v

    @field_validator("sources")
    @classmethod
    def _one_source_per_variable(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        seen: dict[str, str] = {}
        for source, names in v.items():
            if not names:
                raise ValueError(f"source {source} lists no variables")
            for name in names:
                if name in ("time", "lat", "lon"):
                    raise ValueError(f"source {source}: {name} is not a variable to take")
                if name in seen:
                    raise ValueError(f"variable {name} named under {seen[name]} and {source}")
                seen[name] = source
        return v


class ProjectionConfig(BaseModel):
    """The ``[projection]`` section: on-station detection and the ETA speed rule."""

    on_station_radius_nm: float = 0.5
    on_station_max_sog_kn: float = 1.0
    on_station_dwell_min: float = 5.0
    sog_floor_kn: float = 2.0
    interval_s: float = 60.0


class LayersConfig(BaseModel):
    """The ``[layers]`` section: the drop folder and how it is watched.

    ``dir`` may be a network mount; it resolves against the cruise directory when
    relative. A new or changed file is read once its size has held for ``settle_s``.
    """

    dir: Path = Path("layers")
    poll_s: float = Field(default=2.0, gt=0)
    settle_s: float = Field(default=4.0, ge=0)
    cache_mb: int = Field(default=512, ge=16)
    max_steps: int = Field(default=200, ge=1)
    max_track_points: int = Field(default=200_000, ge=2)


class CruiseConfig(BaseModel):
    """Contents of ``cruise.toml``."""

    name: str
    ship: str
    cruise_id: str
    utc_offset_hours: float = 0.0
    allowed_end: UtcDatetime | None = None
    mode: Literal["solo", "ship"] = "solo"
    bathymetry: list[GridSpec] = Field(default_factory=list)
    basemap: BasemapConfig = Field(default_factory=BasemapConfig)
    feed: FeedConfig | None = None
    underway_layer: UnderwayLayerConfig | None = None
    projection: ProjectionConfig = Field(default_factory=ProjectionConfig)
    layers: LayersConfig = Field(default_factory=LayersConfig)
    #: Raw key names of the ``[feed]`` table as read from disk, for `FeedConfig.unused_keys`.
    feed_keys: set[str] = Field(default_factory=set, exclude=True)

    @model_validator(mode="after")
    def _one_global(self) -> "CruiseConfig":
        if sum(g.global_ for g in self.bathymetry) > 1:
            raise ValueError("only one bathymetry grid may be global")
        return self

    def grid_paths(self, root: Path) -> list[Path]:
        """Grid files in configuration order, relative paths resolved against ``root``."""
        return [g.path if g.path.is_absolute() else Path(root) / g.path for g in self.bathymetry]


def load_params(path: Path) -> Params:
    """Read ``params.toml``; missing keys take their defaults."""
    with open(path, "rb") as f:
        return Params.model_validate(tomllib.load(f))


def load_config(path: Path) -> CruiseConfig:
    """Read ``cruise.toml``, keeping the raw ``[feed]`` key names in ``feed_keys``."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    feed = data.get("feed")
    if isinstance(feed, dict):
        data["feed_keys"] = set(feed)
    return CruiseConfig.model_validate(data)
