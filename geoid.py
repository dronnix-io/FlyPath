"""EGM96 geoid height: the WGS84 ellipsoid height of mean sea level.

DEMs give heights above sea level, while a DJI Pilot 2 AGL route and its DSM
hold WGS84 ellipsoid heights. ellipsoid = sea level + undulation(lon, lat).
The undulation runs from about -107 m to +86 m (about -17 m around Calgary).

The grid is NGA's EGM96 (public domain) at 0.5 degree, built by
tools/make_geoid_grid.py; bilinear lookups stay within 1.8 m of the
15-minute grid. Pure Python, read once on first use.
"""

import math
import struct
import zlib
from array import array
from pathlib import Path

GRID_PATH = Path(__file__).resolve().with_name('geoid_egm96_30min.bin')
STEP_DEG = 0.5
ROWS, COLUMNS = 361, 721

_grid = None


def _values():
    global _grid
    if _grid is None:
        raw = zlib.decompress(GRID_PATH.read_bytes())
        if len(raw) != ROWS * COLUMNS * 2:
            raise ValueError('The geoid grid is damaged.')
        values = array('h')
        values.frombytes(raw)
        if struct.pack('<h', 1) != struct.pack('=h', 1):
            values.byteswap()
        _grid = values
    return _grid


def undulation(lon, lat):
    """EGM96 geoid height (m) above the WGS84 ellipsoid at (lon, lat)."""
    if not (math.isfinite(lon) and math.isfinite(lat)) or not -90 <= lat <= 90:
        raise ValueError('Position is outside the world.')
    grid = _values()
    x = ((lon + 180.0) % 360.0) / STEP_DEG
    y = (90.0 - lat) / STEP_DEG
    column, row = min(int(x), COLUMNS - 2), min(int(y), ROWS - 2)
    fx, fy = x - column, y - row
    top = grid[row * COLUMNS + column] * (1 - fx) + grid[row * COLUMNS + column + 1] * fx
    bottom = (grid[(row + 1) * COLUMNS + column] * (1 - fx)
              + grid[(row + 1) * COLUMNS + column + 1] * fx)
    return (top * (1 - fy) + bottom * fy) / 100.0


def ellipsoid_height(lon, lat, sea_level_m):
    """A height above sea level (a DEM value) as a WGS84 ellipsoid height."""
    return sea_level_m + undulation(lon, lat)


def ellipsoid_sampler(sample):
    """Wrap a DEM `sample(lon, lat)` (sea level) to give ellipsoid heights."""
    def ellipsoid(lon, lat):
        return ellipsoid_height(lon, lat, sample(lon, lat))
    return ellipsoid


def agl_route_heights(points, ground, altitude_m):
    """WGS84 heights of a DJI Pilot 2 AGL route: the ground under each
    (lon, lat) point, from sea level to ellipsoid, plus the clearance."""
    if len(points) != len(ground):
        raise ValueError('Every route point needs its ground height.')
    return [ellipsoid_height(lon, lat, height) + altitude_m
            for (lon, lat), height in zip(points, ground)]
