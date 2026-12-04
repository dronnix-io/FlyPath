"""QGIS checks for survey geometry serialization."""

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def test_survey_geometry_shapes():
    try:
        from qgis.core import QgsCoordinateReferenceSystem, QgsGeometry
        from FlyPath import survey_geometry
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc

    crs = QgsCoordinateReferenceSystem('EPSG:4326')
    polygon = QgsGeometry.fromWkt(
        'POLYGON((10 20,12 20,12 22,10 22,10 20),'
        '(10.5 20.5,11 20.5,11 21,10.5 20.5))')
    area = survey_geometry.planning_area(polygon, crs)
    assert len(area['exterior']) == 4
    assert len(area['holes']) == 1 and len(area['holes'][0]) == 3
    assert survey_geometry.polygon_vertices(polygon, crs) == [
        (10.0, 20.0), (12.0, 20.0), (12.0, 22.0), (10.0, 22.0)]

    line = QgsGeometry.fromWkt('LINESTRING(10 20,11 21)')
    assert survey_geometry.line_vertices(line, crs) == [(10.0, 20.0), (11.0, 21.0)]
    closed_line = QgsGeometry.fromWkt('LINESTRING(10 20,11 21,10 20)')
    assert survey_geometry.line_vertices(closed_line, crs) == [
        (10.0, 20.0), (11.0, 21.0), (10.0, 20.0)]
    multipart = QgsGeometry.fromWkt(
        'MULTILINESTRING((10 20,11 21),(12 22,13 23))')
    try:
        survey_geometry.line_vertices(multipart, crs)
        assert False, 'expected disconnected corridor rejection'
    except survey_geometry.MultipartLineError as exc:
        assert exc.args == (2,)


def test_system_area_refuses_holes_and_extra_parts():
    # Reported: a polygon with one hole gave a System route with 11 strips
    # across the hole, export allowed.
    try:
        from qgis.core import QgsCoordinateReferenceSystem, QgsGeometry
        from FlyPath import survey_geometry
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc

    crs = QgsCoordinateReferenceSystem('EPSG:4326')
    plain = QgsGeometry.fromWkt('POLYGON((10 20,12 20,12 22,10 22,10 20))')
    assert survey_geometry.single_polygon_vertices(plain, crs) == [
        (10.0, 20.0), (12.0, 20.0), (12.0, 22.0), (10.0, 22.0)]
    single_part = QgsGeometry.fromWkt('MULTIPOLYGON(((10 20,12 20,12 22,10 22,10 20)))')
    assert len(survey_geometry.single_polygon_vertices(single_part, crs)) == 4
    holed = QgsGeometry.fromWkt(
        'POLYGON((10 20,12 20,12 22,10 22,10 20),'
        '(10.5 20.5,11 20.5,11 21,10.5 20.5))')
    two_parts = QgsGeometry.fromWkt(
        'MULTIPOLYGON(((10 20,11 20,11 21,10 20)),((12 22,13 22,13 23,12 22)))')
    for geometry, words in ((holed, '1. Remove the holes'), (two_parts, '2 separate parts')):
        try:
            survey_geometry.single_polygon_vertices(geometry, crs)
            assert False, 'expected the System area to be refused'
        except ValueError as exc:
            assert words in str(exc)


if __name__ == '__main__':
    test_survey_geometry_shapes()
    test_system_area_refuses_holes_and_extra_parts()
    print('Survey geometry check passed')
