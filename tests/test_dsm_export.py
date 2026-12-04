"""The DSM FlyPath packs into an AGL (terrain follow) DJI Pilot 2 route."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dsm_export  # noqa: E402


BOUNDS = (-114.1250, 51.0712, -114.1208, 51.0740)   # west, south, east, north


def test_grid_covers_the_area_and_a_margin_at_one_arc_second():
    west, north, step, columns, rows = dsm_export.grid(BOUNDS)
    assert step == pytest.approx(1 / 3600)
    assert west < BOUNDS[0] and north > BOUNDS[3]
    assert west + columns * step > BOUNDS[2] and north - rows * step < BOUNDS[1]
    # About 300 m of ground around the area.
    assert (BOUNDS[1] - (north - rows * step)) * 111_320 == pytest.approx(300, abs=35)


def test_large_areas_get_coarser_pixels():
    west, north, step, columns, rows = dsm_export.grid((-115.0, 50.0, -114.0, 51.0))
    assert columns * rows <= dsm_export.MAX_SAMPLES
    assert step > 1 / 3600


def test_samples_round_to_metres_and_keep_margin_gaps():
    calls = []

    def sample(lon, lat):
        calls.append((lon, lat))
        if len(calls) == 2:
            raise ValueError('outside the DEM')
        return 1085.4 + len(calls)

    values = dsm_export.sample_grid(sample, -114.0, 51.0, 0.001, 2, 2)
    assert values == [1086, dsm_export.NODATA, 1088, 1089]


def test_a_gap_under_the_flight_area_is_an_error():
    # Reported: one valid sample and eight missing gave nine equal heights.
    def sample(lon, lat):
        return 1100.0 if (lon, lat) == (-113.9995, 50.9995) else float('nan')

    flight_area = (-114.0, 50.997, -113.997, 51.0)
    with pytest.raises(ValueError, match='8 points under the flight area'):
        dsm_export.sample_grid(sample, -114.0, 51.0, 0.001, 3, 3, required=flight_area)


def test_only_margin_gaps_are_allowed():
    # The flight area is the north-west pixel; the pixels touching it count
    # too, so the 2 x 2 north-west corner needs data and the rest may not.
    flight_area = (-114.0, 50.999, -113.999, 51.0)

    def sample(lon, lat):
        return 1100.0 if lon < -113.998 and lat > 50.998 else None

    values = dsm_export.sample_grid(sample, -114.0, 51.0, 0.001, 4, 4, required=flight_area)
    assert values.count(1100) == 4 and values.count(dsm_export.NODATA) == 12


def test_no_terrain_at_all_is_an_error():
    def sample(lon, lat):
        raise ValueError('no data')

    with pytest.raises(ValueError):
        dsm_export.sample_grid(sample, -114.0, 51.0, 0.001, 2, 2)


def test_geotiff_matches_pilot2_dsm_format():
    gdal = pytest.importorskip('osgeo.gdal')
    data = dsm_export.build(lambda lon, lat: 1000 + (lat - 51) * 1000, BOUNDS)
    path = '/vsimem/test_flypath_dsm.tif'
    gdal.FileFromMemBuffer(path, data)
    try:
        dataset = gdal.Open(path)
        assert dataset.RasterCount == 1
        assert gdal.GetDataTypeName(dataset.GetRasterBand(1).DataType) == 'Int16'
        assert 'WGS 84' in dataset.GetProjection()
        assert dataset.GetGeoTransform()[1] == pytest.approx(1 / 3600)
    finally:
        dataset = None
        gdal.Unlink(path)


def test_geotiff_marks_margin_gaps_as_nodata():
    gdal = pytest.importorskip('osgeo.gdal')
    values = [1100, dsm_export.NODATA, 1101, 1102]
    data = dsm_export.geotiff_bytes(values, -114.0, 51.0, 0.001, 2, 2)
    path = '/vsimem/test_flypath_dsm_gaps.tif'
    gdal.FileFromMemBuffer(path, data)
    try:
        dataset = gdal.Open(path)
        assert dataset.GetRasterBand(1).GetNoDataValue() == dsm_export.NODATA
    finally:
        dataset = None
        gdal.Unlink(path)
