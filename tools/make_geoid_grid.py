"""Build geoid_egm96_30min.bin, the EGM96 geoid grid geoid.py reads.

Source: NGA's EGM96 15-minute grid (public domain), as PROJ ships it in
us_nga_egm96_15.tif (proj-data, or a QGIS 3.34 install's share/proj). Every
second node is kept: a 0.5-degree grid from 90 N to 90 S and 180 W to 180 E,
row by row from the north, as zlib-compressed little-endian int16 centimetres.
Bilinear lookups on it stay within 1.8 m of the 15-minute grid.

Run with a Python that has GDAL (for example QGIS's python-qgis.bat):
    python tools/make_geoid_grid.py path/to/us_nga_egm96_15.tif
"""

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEP_DEG = 0.5
ROWS, COLUMNS = 361, 721


def main(source):
    from osgeo import gdal

    dataset = gdal.Open(source)
    west, step, _, north, _, minus_step = dataset.GetGeoTransform()
    band = dataset.GetRasterBand(1)
    values = band.ReadRaster(0, 0, dataset.RasterXSize, dataset.RasterYSize,
                             buf_type=gdal.GDT_Float64)
    grid = struct.unpack(f'<{dataset.RasterXSize * dataset.RasterYSize}d', values)
    # Node centres of the source grid, which are 0.25-degree multiples.
    first_lon, first_lat = west + step / 2, north + minus_step / 2

    def node(lon, lat):
        column = round((lon - first_lon) / step) % dataset.RasterXSize
        row = min(max(round((lat - first_lat) / minus_step), 0), dataset.RasterYSize - 1)
        return grid[row * dataset.RasterXSize + column]

    out = []
    for row in range(ROWS):
        lat = 90 - row * STEP_DEG
        for column in range(COLUMNS):
            lon = -180 + column * STEP_DEG
            out.append(int(round(node(lon, lat) * 100)))
    data = zlib.compress(struct.pack(f'<{len(out)}h', *out), 9)
    (ROOT / 'geoid_egm96_30min.bin').write_bytes(data)
    print('wrote', len(data), 'bytes; Calgary', node(-114.0, 51.0))


if __name__ == '__main__':
    main(sys.argv[1])
