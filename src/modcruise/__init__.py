"""Research cruise planning and execution.

The library holds the plan data model, the time model, the schedule, zone
checks, bathymetry depth lookup, exports, and plan-of-the-day rows. See
:class:`Cruise` for the directory-backed entry point.
"""

from modcruise import export
from modcruise.bathymetry import Bathymetry, fill_depths
from modcruise.cruise import Cruise, StaleVersionError
from modcruise.models import (
    Actual,
    Anchor,
    CruiseConfig,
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
    "Bathymetry",
    "Cruise",
    "CruiseConfig",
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
    "compute_schedule",
    "drop_preview",
    "export",
    "fill_depths",
    "plan_of_day",
]
