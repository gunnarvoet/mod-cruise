"""Moon phase as a spring and neap indicator.

Astronomical only. Spring tide lags new and full moon by a day or two
depending on place, so this says when the forcing peaks, not when the
tide at a station peaks.
"""

from dataclasses import dataclass
from datetime import date

from astral import moon as _astral_moon

SYNODIC_DAYS = 29.530589
PHASE_SCALE = 28.0
"""astral reports the phase on a 0 to 28 scale: 0 new, 7 first quarter, 14 full, 21 last."""

_GLYPHS = "\U0001f311\U0001f312\U0001f313\U0001f314\U0001f315\U0001f316\U0001f317\U0001f318"


@dataclass
class MoonInfo:
    phase: float
    """Days into the cycle on astral's 0 to 28 scale."""
    since_syzygy: float
    """Days since the last new or full moon."""
    glyph: str


def phase_days(d: date) -> float:
    """Moon phase for a date on astral's 0 to 28 scale."""
    return float(_astral_moon.phase(d))


def since_syzygy_days(phase: float) -> float:
    """Days since the last new or full moon, from a phase on the 0 to 28 scale."""
    return (phase % (PHASE_SCALE / 2)) * SYNODIC_DAYS / PHASE_SCALE


def glyph_for(phase: float) -> str:
    """One of the eight Unicode moon phase characters, nearest to the phase."""
    return _GLYPHS[round(phase / (PHASE_SCALE / 8)) % 8]


def info(d: date) -> MoonInfo:
    """Phase, days since syzygy, and glyph for a date."""
    p = phase_days(d)
    return MoonInfo(phase=p, since_syzygy=since_syzygy_days(p), glyph=glyph_for(p))
