"""Research cruise planning and execution.

The library holds the plan data model, the time model, the schedule, zone
checks, bathymetry depth lookup, imports, exports, the time budget, moon
phase, the basemap build, and plan-of-the-day rows. The web editor is in
:mod:`modcruise.web`. See
:class:`Cruise` for the directory-backed entry point.
"""

from modcruise import export, importer, moon
from modcruise.bathymetry import Bathymetry, fill_depths
from modcruise.budget import Budget, compute_budget
from modcruise.cruise import Cruise, StaleVersionError
from modcruise.models import (
    Actual,
    Anchor,
    BasemapConfig,
    CruiseConfig,
    GridSpec,
    Hazard,
    Mooring,
    Params,
    Plan,
    Port,
    Position,
    Station,
    Tow,
    Waypoint,
    WeatherBlock,
    WorkBlock,
)
from modcruise.pod import plan_of_day
from modcruise.schedule import Schedule, ScheduleError, compute_schedule, drop_preview
from modcruise.zones import check_zones

__version__ = "0.1.0"

__all__ = [
    "Actual",
    "Anchor",
    "BasemapConfig",
    "Bathymetry",
    "Budget",
    "Cruise",
    "CruiseConfig",
    "GridSpec",
    "Hazard",
    "Mooring",
    "Params",
    "Plan",
    "Port",
    "Position",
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
]
