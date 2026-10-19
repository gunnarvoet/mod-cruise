from datetime import date

import pytest

from modcruise import moon


def test_since_syzygy_scales_half_cycle():
    assert moon.since_syzygy_days(3.0) == pytest.approx(3.0 * 29.530589 / 28.0)
    assert moon.since_syzygy_days(16.0) == pytest.approx(2.0 * 29.530589 / 28.0)


def test_info_has_glyph_and_phase_range():
    m = moon.info(date(2026, 11, 15))
    assert 0.0 <= m.phase < 28.0
    assert len(m.glyph) == 1
    assert m.since_syzygy == pytest.approx(moon.since_syzygy_days(m.phase))


def test_glyph_by_phase():
    assert moon.glyph_for(0.0) == "\U0001f311"  # new moon
    assert moon.glyph_for(14.0) == "\U0001f315"  # full moon
    assert moon.glyph_for(27.9) == "\U0001f311"  # wraps back to new
