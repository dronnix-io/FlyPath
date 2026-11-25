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


def test_samples_round_to_metres_and_fill_gaps():
    calls = []

    def sample(lon, lat):
        calls.append((lon, lat))
        if len(calls) == 2:
            raise ValueError('outside the DEM')
        return 1085.4 + len(calls)

    values = dsm_export.sample_grid(sample, -114.0, 51.0, 0.001, 2, 2)
    assert values == [1086, 1086, 1088, 1089]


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
