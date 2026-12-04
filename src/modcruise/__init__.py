"""Research cruise planning and execution.

The library holds the plan data model, the time model, the schedule, zone
checks, bathymetry depth lookup, imports, exports, the time budget, moon
phase, the basemap build, plan-of-the-day rows, the position feeds, the
position log, and the live projection. The web editor and the ship page are
in :mod:`modcruise.web`. See :class:`Cruise` for the directory-backed entry
point.
"""

from importlib.metadata import version

from modcruise import export, importer, moon
from modcruise.bathymetry import Bathymetry, fill_depths
from modcruise.budget import Budget, compute_budget
from modcruise.cruise import Cruise, StaleVersionError
from modcruise.feed import PositionRecord
from modcruise.grid import GridError, GridSidecar
from modcruise.live import Cursor, project
from modcruise.models import (
    Actual,
    Anchor,
    BasemapConfig,
    CruiseConfig,
    FeedConfig,
    GridSpec,
    Hazard,
    LayersConfig,
    Mooring,
    Params,
    Plan,
    Port,
    Position,
    ProjectionConfig,
    Station,
    Tow,
    Waypoint,
    WeatherBlock,
    WorkBlock,
)
from modcruise.pod import plan_of_day
from modcruise.publish import publish_file, publish_grid, publish_track
from modcruise.schedule import Schedule, ScheduleError, compute_schedule, drop_preview
from modcruise.zones import check_zones

__version__ = version("modcruise")

__all__ = [
    "Actual",
    "Anchor",
    "BasemapConfig",
    "Bathymetry",
    "Budget",
    "Cruise",
    "CruiseConfig",
    "Cursor",
    "FeedConfig",
    "GridError",
    "GridSidecar",
    "GridSpec",
    "Hazard",
    "LayersConfig",
    "Mooring",
    "Params",
    "Plan",
    "Port",
    "Position",
    "PositionRecord",
    "ProjectionConfig",
    "Schedule",
    "ScheduleError",
    "StaleVersionError",
    "Station",
    "Tow",
    "Waypoint",
    "WeatherBlock",
    "WorkBlock",
    "check_zones",
    "compute_budget",
    "compute_schedule",
    "drop_preview",
    "export",
    "fill_depths",
    "importer",
    "moon",
    "plan_of_day",
    "project",
    "publish_file",
    "publish_grid",
    "publish_track",
]
