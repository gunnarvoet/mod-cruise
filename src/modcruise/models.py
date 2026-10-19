"""Plan, item, parameter, and configuration models.

A plan is an ordered list of items. Every datetime is timezone-aware and
serialized in UTC. Longitudes are normalized into ``[-180, 180)``.
"""

import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    field_validator,
    model_validator,
)

from modcruise import geo

Priority = Literal["essential", "optional"]
ZoneMode = Literal["soft", "hard"]
DepthSource = Literal["grid", "user"]


def _to_utc(d: datetime) -> datetime:
    return d.astimezone(UTC)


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


class Port(_ItemBase):
    """Start or end of the cruise. The first port carries the departure time."""

    kind: Literal["port"] = "port"
    position: Position
    depart: UtcDatetime | None = None


class Waypoint(_ItemBase):
    """A routing point with no work."""

    kind: Literal["waypoint"] = "waypoint"
    position: Position


class Station(_ItemBase):
    """A point with one or more work blocks."""

    kind: Literal["station"] = "station"
    position: Position
    depth: float | None = None
    depth_source: DepthSource = "grid"
    work: list[WorkBlock] = Field(default_factory=list)


class Mooring(_ItemBase):
    """A mooring deployment or recovery with a watch circle."""

    kind: Literal["mooring"] = "mooring"
    position: Position
    depth: float | None = None
    depth_source: DepthSource = "grid"
    action: Literal["deploy", "recover"]
    mooring_id: str
    watch_radius_nm: float | None = None
    zone_mode: ZoneMode | None = None


class Tow(_ItemBase):
    """A towed section along a straight line."""

    kind: Literal["tow"] = "tow"
    start: Position
    end: Position
    tow_speed_kn: float | None = None


class WeatherBlock(_ItemBase):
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
    descent_m_per_min: float = 60.0
    ascent_m_per_min: float = 60.0
    slow_zone_m: float = 200.0
    slow_m_per_min: float = 20.0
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
    speed_kn: float = 4.0
    deploy_hours: float = 1.0
    recover_hours: float = 1.0


class HazardParams(BaseModel):
    standoff_nm: float = 0.5
    zone_mode: ZoneMode = "hard"


class DaylightParams(BaseModel):
    """Daylight window as local clock hours, used only for warnings."""

    start_hour: float = 6.0
    end_hour: float = 20.0


class PodParams(BaseModel):
    lookahead_hours: float = 12.0


class Params(BaseModel):
    """Cruise parameter set for the time model."""

    transit_speed_kn: float = 10.0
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


class CruiseConfig(BaseModel):
    """Contents of ``cruise.toml``."""

    name: str
    ship: str
    cruise_id: str
    utc_offset_hours: float = 0.0
    allowed_end: UtcDatetime | None = None
    mode: Literal["solo", "ship"] = "solo"


def load_params(path: Path) -> Params:
    """Read ``params.toml``; missing keys take their defaults."""
    with open(path, "rb") as f:
        return Params.model_validate(tomllib.load(f))


def load_config(path: Path) -> CruiseConfig:
    """Read ``cruise.toml``."""
    with open(path, "rb") as f:
        return CruiseConfig.model_validate(tomllib.load(f))
