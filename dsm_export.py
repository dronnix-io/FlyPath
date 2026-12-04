"""A DSM for DJI Pilot 2 terrain follow (AGL), in the form Pilot 2 stores the
terrain files it downloads: a single-band GeoTIFF in WGS 84 latitude/longitude,
whole-metre elevations (Int16), about 1 arc-second per pixel. The flight
area must be fully covered; margin pixels without data are NODATA."""

import math
import struct
import uuid

STEP_DEG = 1.0 / 3600.0          # 1 arc-second, as Pilot 2's ASTER GDEM files
MARGIN_M = 300.0                 # ground around the survey area
MAX_SAMPLES = 250_000            # coarser pixels beyond this, to keep export quick
NODATA = -32768                  # Int16 value of a pixel the terrain source cannot give


def grid(bounds, margin_m=MARGIN_M, step_deg=STEP_DEG, max_samples=MAX_SAMPLES):
    """(west, north, step_deg, columns, rows) of a DSM grid covering `bounds`
    (west, south, east, north in degrees) plus `margin_m` all round."""
    west, south, east, north = bounds
    lat_margin = margin_m / 111_320.0
    lon_margin = margin_m / (111_320.0 * max(0.05, math.cos(math.radians((south + north) / 2))))
    west, east = west - lon_margin, east + lon_margin
    south, north = south - lat_margin, north + lat_margin
    step = step_deg
    while True:
        columns = max(2, math.ceil((east - west) / step))
        rows = max(2, math.ceil((north - south) / step))
        if columns * rows <= max_samples:
            return west, north, step, columns, rows
        step *= 2


def sample_grid(sample, west, north, step, columns, rows, required=None):
    """Elevations (rounded metres) at each pixel centre, row by row from the
    north. ValueError when the terrain source has no value for a pixel over
    `required` (west, south, east, north: the flight area, one pixel wider
    all round), or for no pixel at all. A gap elsewhere, in the margin, stays
    a gap (NODATA) rather than a made-up flat ground."""
    values, gaps = [], 0
    for row in range(rows):
        lat = north - (row + 0.5) * step
        for column in range(columns):
            lon = west + (column + 0.5) * step
            try:
                value = sample(lon, lat)
            except Exception:
                value = None
            if value is None or not math.isfinite(value):
                values.append(NODATA)
                if required is not None and _inside(lon, lat, required, step):
                    gaps += 1
            else:
                values.append(max(NODATA + 1, min(32767, int(round(value)))))
    if all(value == NODATA for value in values):
        raise ValueError('The terrain data does not cover the survey area.')
    if gaps:
        raise ValueError(
            'The terrain data has no value at %d point%s under the flight area, so FlyPath '
            'cannot follow the ground there. Use a DEM layer that covers the whole route, '
            'or the online terrain.' % (gaps, '' if gaps == 1 else 's'))
    return values


def _inside(lon, lat, bounds, margin_deg):
    west, south, east, north = bounds
    return (west - margin_deg <= lon <= east + margin_deg
            and south - margin_deg <= lat <= north + margin_deg)


def geotiff_bytes(values, west, north, step, columns, rows):
    """The grid as an Int16 GeoTIFF in EPSG:4326, returned as bytes."""
    from osgeo import gdal, osr

    path = f'/vsimem/flypath_dsm_{uuid.uuid4().hex}.tif'
    dataset = gdal.GetDriverByName('GTiff').Create(path, columns, rows, 1, gdal.GDT_Int16)
    try:
        dataset.SetGeoTransform((west, step, 0.0, north, 0.0, -step))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        dataset.SetProjection(srs.ExportToWkt())
        clipped = [max(NODATA, min(32767, value)) for value in values]
        if NODATA in clipped:
            dataset.GetRasterBand(1).SetNoDataValue(NODATA)
        dataset.GetRasterBand(1).WriteRaster(
            0, 0, columns, rows, struct.pack(f'<{len(clipped)}h', *clipped))
        dataset.FlushCache()
        dataset = None
        handle = gdal.VSIFOpenL(path, 'rb')
        try:
            gdal.VSIFSeekL(handle, 0, 2)
            size = gdal.VSIFTellL(handle)
            gdal.VSIFSeekL(handle, 0, 0)
            return bytes(gdal.VSIFReadL(1, size, handle))
        finally:
            gdal.VSIFCloseL(handle)
    finally:
        dataset = None
        gdal.Unlink(path)


def build(sample, bounds):
    """GeoTIFF bytes of the terrain around `bounds` (the flight area), sampled
    with `sample(lon, lat)`. ValueError when the flight area has a gap."""
    west, north, step, columns, rows = grid(bounds)
    values = sample_grid(sample, west, north, step, columns, rows, required=bounds)
    return geotiff_bytes(values, west, north, step, columns, rows)
