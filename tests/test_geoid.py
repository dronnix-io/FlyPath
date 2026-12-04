"""EGM96 geoid lookups used to write DJI Pilot 2 AGL heights."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from FlyPath import geoid  # noqa: E402


# Expected values: bilinear lookups on NGA's EGM96 15-minute grid.
@pytest.mark.parametrize('lon, lat, expected', [
    (-114.07, 51.05, -16.77),  # Calgary: Pilot 2 showed WGS84 17 m below sea level
    (0.0, 0.0, 17.16),
    (78.0, 5.0, -104.68),      # Indian Ocean low
    (147.0, -6.0, 71.12),      # New Guinea high
    (10.0, 50.0, 48.03),       # Central Europe
])
def test_undulation_matches_egm96(lon, lat, expected):
    assert geoid.undulation(lon, lat) == pytest.approx(expected, abs=0.5)


def test_undulation_wraps_the_dateline_and_reaches_the_poles():
    assert geoid.undulation(180.0, 10.0) == pytest.approx(geoid.undulation(-180.0, 10.0), abs=1e-9)
    assert geoid.undulation(179.99, 10.0) == pytest.approx(geoid.undulation(-179.99, 10.0), abs=0.05)
    assert -40 < geoid.undulation(0.0, 90.0) < 30
    assert -40 < geoid.undulation(0.0, -90.0) < 30


def test_sea_level_becomes_ellipsoid_height():
    assert geoid.ellipsoid_height(-114.07, 51.05, 1100.0) == pytest.approx(
        1100.0 + geoid.undulation(-114.07, 51.05))


def test_rejects_positions_outside_the_world():
    with pytest.raises(ValueError):
        geoid.undulation(0.0, 91.0)
    with pytest.raises(ValueError):
        geoid.undulation(float('nan'), 0.0)


def test_agl_route_heights_are_wgs84_ground_plus_clearance():
    # Reported case: 100 m ground (sea level) and 50 m clearance. In Calgary
    # the WGS84 height is about 17 m lower than the sea-level one.
    points = [(-114.07, 51.05), (-114.06, 51.05)]
    heights = geoid.agl_route_heights(points, [100.0, 120.0], 50.0)
    assert heights == pytest.approx([150.0 + geoid.undulation(*points[0]),
                                     170.0 + geoid.undulation(*points[1])])
    assert heights[0] == pytest.approx(133.2, abs=0.5)
    with pytest.raises(ValueError):
        geoid.agl_route_heights(points, [100.0], 50.0)


def test_dsm_sampler_writes_ellipsoid_heights():
    from FlyPath import dsm_export
    sampler = geoid.ellipsoid_sampler(lambda lon, lat: 1100.0)
    west, north, step, columns, rows = dsm_export.grid((-114.08, 51.04, -114.07, 51.05))
    values = dsm_export.sample_grid(sampler, west, north, step, columns, rows)
    assert set(values) <= {1083, 1084}
