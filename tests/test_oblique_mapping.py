"""Oblique Mapping through the installed QGIS planner (no network)."""

import importlib
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

AREA_WKT = ('POLYGON((-114.09 51.05, -114.087 51.05, -114.087 51.0515, '
            '-114.09 51.0515, -114.09 51.05))')


class _KeepUserSettings:
    """Restore the user's FlyPath settings (export folder, destination) after a test."""

    def __enter__(self):
        from qgis.PyQt.QtCore import QSettings
        self.settings = QSettings('FlyPath', 'FlyPath')
        self.saved = {key: self.settings.value(key) for key in self.settings.allKeys()}

    def __exit__(self, *exc):
        self.settings.clear()
        for key, value in self.saved.items():
            self.settings.setValue(key, value)
        self.settings.sync()


def test_oblique_mapping_plans_labels_and_exports_each_pass():
    try:
        importlib.import_module('qgis.PyQt.QtCore')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    with _KeepUserSettings():
        _test_oblique_mapping()


def _values(wpml, tag):
    return [text.split('<')[0] for text in wpml.split('<wpml:%s>' % tag)[1:]]


def _test_oblique_mapping():
    try:
        from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsGeometry
        from qgis.gui import QgsMapCanvas
        package = Path(__file__).resolve().parents[1].name
        dialog = importlib.import_module(package + '.flypath_dialog')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    app = QgsApplication.instance() or QgsApplication([], False)
    app.initQgis()
    canvas = QgsMapCanvas()
    planner = dialog.FlyPathDialog(SimpleNamespace(mapCanvas=lambda: canvas))
    try:
        planner.show()
        app.processEvents()
        # Every mission type starts with Draw as the survey area source.
        for kind in ('2D Mapping', 'Corridor Mapping', 'Oblique Mapping'):
            planner.missionTypeCombo.setCurrentText(kind)
            assert planner.sourceDrawRadio.isChecked(), kind
            assert planner._source_mode == 'draw' and planner._sourceStack.currentIndex() == 2, kind
        planner.droneModelCombo.setCurrentText('DJI Mini 4 Pro')
        planner.missionTypeCombo.setCurrentText('Oblique Mapping')
        assert planner._mission_kind() == 'oblique'
        # The 2D grid controls plus the pattern, camera angle and nadir pass;
        # reverse route and terrain follow apply, cross-hatch does not.
        for widget in (planner._obliquePatternRow, planner.obliquePitchSpin,
                       planner.obliqueNadirCheck, planner._dirRow, planner.marginSpin,
                       planner.reverseRouteCheck, planner.terrainFollowCheck):
            assert widget.isVisibleTo(planner), widget
        for widget in (planner.crossHatchCheck, planner.bufferSpin):
            assert not widget.isVisibleTo(planner), widget
        assert planner.obliquePitchSpin.value() == -45
        assert planner.obliqueFastRadio.isChecked()

        planner.obliqueFullRadio.setChecked(True)
        planner.captureFullRadio.setChecked(True)
        planner.altitudeSpin.setValue(60)
        planner.obliquePitchSpin.setValue(-55)
        planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                    QgsCoordinateReferenceSystem('EPSG:4326'))
        planner._on_preview()
        request, result = planner._planning.request, planner._planning.result
        assert request['operation'] == 'plan_oblique'
        assert request['gimbal_pitch_deg'] == -55 and request['include_nadir'] is True
        assert request['pattern'] == 'full'
        assert result['validation']['export_allowed'], result['validation']
        passes = result['oblique']['passes']
        assert [p['kind'] for p in passes] == ['nadir', 'forward', 'right', 'back', 'left']
        flights = result['flights']
        assert len(planner._missions) == len(flights)
        # Batteries count whole flights packed by their time.
        batteries = dialog._batteries_for(flights)
        assert planner.batteriesLabel.text() == (str(batteries) if batteries == len(flights)
                                                 else f'{batteries} ({len(flights)} flights)')
        labels = [planner.splitPartCombo.itemText(i) for i in range(planner.splitPartCombo.count())]
        rows = result['route']['waypoints']
        assert len(labels) == len(flights)
        # Flights follow the battery (engine 2.4.0), so one may fly more than
        # one pass; its label names every pass it flies, in order.
        assert '(Nadir' in labels[0]
        joined = ' + '.join(labels)
        for way in ('N', 'E', 'S', 'W'):
            assert 'Facing %s' % way in joined, labels

        # Each flight is its own KMZ: the nadir pass faces along its lines,
        # the oblique passes hold their heading with the camera at -55.
        folder = tempfile.mkdtemp()
        planner.destCombo.setCurrentIndex(planner.destCombo.findData('local'))
        planner.localFolderEdit.setText(folder)
        path = str(Path(folder) / 'oblique.kmz')
        with patch.object(dialog.QFileDialog, 'getSaveFileName', return_value=(path, '')), \
                patch.object(dialog.QMessageBox, 'information', return_value=dialog._MB_NO), \
                patch.object(dialog.QMessageBox, 'warning') as warning, \
                patch.object(dialog.QMessageBox, 'critical') as critical:
            planner._on_export()
        assert not warning.called and not critical.called
        files = sorted(Path(folder).glob('*.kmz'))
        assert len(files) == len(flights)
        rows = result['route']['waypoints']
        for kmz, flight in zip(files, flights):
            with zipfile.ZipFile(kmz) as archive:
                wpml = archive.read('wpmz/waylines.wpml').decode('utf-8')
            start = flight['route_start_waypoint_index']
            rotations = [float(value) for value in _values(wpml, 'gimbalPitchRotateAngle')]
            assert len(_values(wpml, 'executeHeight')) == flight['waypoint_count']
            assert rotations[0] == passes[rows[start]['pass_index']]['gimbal_pitch_deg']
            # Each waypoint flies its own pass: a flight may span passes.
            marks = wpml.split('<Placemark>')[1:]
            assert len(marks) == flight['waypoint_count']
            for offset, mark in enumerate(marks):
                survey_pass = passes[rows[start + offset]['pass_index']]
                mode = _values(mark, 'waypointHeadingMode')[0]
                pitch = float(_values(mark, 'waypointGimbalPitchAngle')[0])
                if survey_pass['kind'] == 'nadir':
                    assert mode == 'followWayline' and pitch == -90.0
                else:
                    heading = float(_values(mark, 'waypointHeadingAngle')[0])
                    assert mode == 'smoothTransition' and pitch == -55.0
                    assert heading == round(survey_pass['heading_deg'], 1)

        mission = planner._website_payload('Oblique')
        assert mission['settings']['oblique_pattern'] == 'full'
        assert mission['settings']['oblique_pitch'] == -55
        assert mission['settings']['oblique_nadir'] is True
        saved = deepcopy(mission['planning_result'])
        with patch.object(planner, '_plan_shared', side_effect=AssertionError('regenerated')):
            adjusted, note = planner._apply_website_mission(mission)
        assert not adjusted and not note
        assert planner._mission_kind() == 'oblique'
        assert planner.obliqueFullRadio.isChecked()
        assert planner.obliquePitchSpin.value() == -55
        assert planner._planning.result == saved
        assert planner._website_payload('Oblique again')['planning_result'] == saved

        # Fast flies the nadir pass and two crossing grids facing along their
        # lines, exported without a held heading.
        planner.obliqueFastRadio.setChecked(True)
        assert planner._planning.save_requires_regeneration()
        planner._on_preview()
        result = planner._planning.result
        passes = result['oblique']['passes']
        assert [p['kind'] for p in passes] == ['nadir', 'grid', 'cross_grid']
        # The flights' names list the passes they fly.
        names = ' + '.join(planner._oblique_flight_passes(len(result['flights'])))
        assert 'Grid' in names and 'Cross grid' in names
        folder = tempfile.mkdtemp()
        planner.localFolderEdit.setText(folder)
        path = str(Path(folder) / 'fast.kmz')
        with patch.object(dialog.QFileDialog, 'getSaveFileName', return_value=(path, '')),                 patch.object(dialog.QMessageBox, 'information', return_value=dialog._MB_NO),                 patch.object(dialog.QMessageBox, 'warning') as warning,                 patch.object(dialog.QMessageBox, 'critical') as critical:
            planner._on_export()
        assert not warning.called and not critical.called
        files = sorted(Path(folder).glob('*.kmz'))
        assert len(files) == len(result['flights'])
        rows = result['route']['waypoints']
        for kmz, flight in zip(files, result['flights']):
            with zipfile.ZipFile(kmz) as archive:
                wpml = archive.read('wpmz/waylines.wpml').decode('utf-8')
            start = flight['route_start_waypoint_index']
            assert set(_values(wpml, 'waypointHeadingMode')) == {'followWayline'}
            # Each waypoint has its own pass's camera pitch.
            pitches = [float(value) for value in _values(wpml, 'waypointGimbalPitchAngle')]
            assert pitches == [float(passes[rows[start + offset]['pass_index']]['gimbal_pitch_deg'])
                               for offset in range(flight['waypoint_count'])]
        assert {p['gimbal_pitch_deg'] for p in passes[1:]} == {-55}

        # Reverse route flies each pass from its other end.
        forward_rows = planner._planning.result['route']['waypoints']
        planner.reverseRouteCheck.setChecked(True)
        assert planner._planning.request['reverse_route'] is True
        reverse = planner._planning.result
        assert reverse['oblique']['reverse_route'] is True
        for ahead, back in zip(result['oblique']['passes'], reverse['oblique']['passes']):
            assert (reverse['route']['waypoints'][back['start_waypoint_index']]['position']
                    == forward_rows[ahead['end_waypoint_index']]['position'])
        planner.reverseRouteCheck.setChecked(False)

        # Changing the nadir pass or the camera angle re-plans at once.
        planner.obliqueNadirCheck.setChecked(False)
        assert [p['kind'] for p in planner._planning.result['oblique']['passes']] == [
            'grid', 'cross_grid']
        planner.obliquePitchSpin.setValue(-40)
        assert planner._planning.result['oblique']['gimbal_pitch_deg'] == -40

        legacy = planner._website_payload('Saved Fast oblique')
        legacy['planning_request']['contract_version'] = 1
        legacy['planning_result'] = dialog.planning_adapter.plan(
            legacy['planning_request'], engine_version='1.4.0')
        legacy['waypoints'] = [[row['position']['latitude_deg'], row['position']['longitude_deg']]
                               for row in legacy['planning_result']['route']['waypoints']]
        with patch.object(planner, '_plan_shared', side_effect=AssertionError('regenerated')):
            planner._apply_website_mission(legacy)
        assert planner._planning.result == legacy['planning_result']
        assert planner._planning.export_issue() == 'regeneration_required'
        assert planner.previewBtn.text() == 'Regenerate on Map'
        with patch.object(planner, '_export_local') as export, patch.object(dialog.QMessageBox, 'warning'):
            planner._on_export()
        export.assert_not_called()
        planner._on_preview()
        assert planner._planning.result['engine_version'] == '2.5.1'
        assert planner._planning.result['contract_version'] == 2
        assert not planner._planning.save_requires_regeneration()
        assert planner._website_payload('Updated Fast oblique')['planning_result']['engine_version'] == '2.5.1'

        # Back in 2D Mapping the oblique rows hide and terrain follow returns.
        planner.missionTypeCombo.setCurrentText('2D Mapping')
        assert not planner.obliquePitchSpin.isVisibleTo(planner)
        assert not planner.obliqueNadirCheck.isVisibleTo(planner)
        assert planner.terrainFollowCheck.isVisibleTo(planner)
    finally:
        planner.close()
        canvas.close()
        app.processEvents()


def test_smart_oblique_sync_restores_pilot_views_and_pitch():
    try:
        from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsGeometry
        from qgis.gui import QgsMapCanvas
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    package = Path(__file__).resolve().parents[1].name
    dialog = importlib.import_module(package + '.flypath_dialog')
    sync = importlib.import_module(package + '.flypath_sync')
    app = QgsApplication.instance() or QgsApplication([], False)
    app.initQgis()
    with _KeepUserSettings():
        canvas = QgsMapCanvas()
        planner = dialog.FlyPathDialog(SimpleNamespace(mapCanvas=lambda: canvas))
        try:
            planner._select_drone('DJI Matrice 4T')
            planner.entSystemRadio.setChecked(True)
            planner._select_sensor('Wide')
            planner.photoModeCombo.setCurrentIndex(planner.photoModeCombo.findData('distance'))
            planner.missionTypeCombo.setCurrentText('Oblique Mapping')
            planner.altitudeModeCombo.setCurrentIndex(planner.altitudeModeCombo.findData('alt'))
            planner.altitudeSpin.setValue(80)
            planner.speedSpin.setValue(6)
            planner.obliquePitchSpin.setValue(-60)
            planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                        QgsCoordinateReferenceSystem('EPSG:4326'))
            planner._on_preview()
            mission = planner._website_payload('Smart Oblique')
            sync.validate_mission(mission)
            settings = mission['settings']
            assert settings['oblique_pitch'] == -60
            assert settings['shoot_type'] == 'time'
            with tempfile.TemporaryDirectory() as folder:
                path = str(Path(folder) / 'smart.kmz')
                dialog.mission_export.write_kmz(
                    path, planner._export_settings(), planner._waypoints, 'Smart Oblique')
                with zipfile.ZipFile(path) as archive:
                    assert b'<wpml:shootType>time</wpml:shootType>' in archive.read('wpmz/template.kml')
            assert not {'oblique_nadir', 'oblique_pattern', 'oblique_combine_passes'} & settings.keys()
            assert mission['planning_request']['operation'] == 'plan_enterprise_oblique'
            views = deepcopy(planner._dji_route()['oblique_points'])
            planner._select_sensor('IR')
            planner._on_preview()
            thermal = planner._website_payload('IR')
            assert thermal['settings']['sensor_code'] == 'matrice4t-ir'
            assert thermal['planning_request']['drone_profile_id'] == 'matrice4t-ir'
            planner._select_sensor('Wide')
            planner._apply_website_mission(thermal)
            assert planner._sensor_name() == 'IR'

            def check_failed_import(incoming):
                def snapshot():
                    return (planner.missionNameEdit.text(), planner._is_enterprise(),
                            planner.droneModelCombo.currentText(), planner._sensor_name(),
                            planner._enterprise_mode(), planner._mission_kind(),
                            planner.altitudeModeCombo.currentData(), planner.photoModeCombo.currentData(),
                            planner._website_settings(), planner._planning.result)
                before = snapshot()
                with patch.object(planner, '_restore_imported_route', side_effect=RuntimeError('test failure')):
                    with unittest.TestCase().assertRaisesRegex(sync.FlypathSyncError, 'test failure'):
                        planner._apply_website_mission(incoming)
                assert snapshot() == before

            consumer = {'name': 'Consumer', 'drone_model': 'mini4pro',
                        'settings': {'altitude': 80}, 'polygon': mission['polygon']}
            check_failed_import(consumer)
            planner._apply_website_mission(consumer)
            planner.entWaypointRadio.setChecked(True)
            planner.missionTypeCombo.setCurrentText('Orbit (3D Model)')
            check_failed_import(mission)
            adjusted, note = planner._apply_website_mission(mission)
            assert not adjusted and not note
            assert planner._enterprise_system() and planner._mission_kind() == 'oblique'
            assert planner._sensor_name() == 'Wide'
            assert planner.obliquePitchSpin.value() == -60
            assert planner._dji_route()['oblique_points'] == views
            assert planner._planning.export_issue() is None
            again = planner._website_payload('Reopened')
            for key in ('planning_result', 'planning_request', 'waypoints'):
                assert again[key] == mission[key]

            # A website-generated plan can name the aircraft's default profile.
            request = mission['planning_request']
            request['drone_profile_id'] = mission['drone_model']
            mission['planning_result'] = dialog.planning_adapter.plan(request)
            planner._select_sensor('IR')
            adjusted, note = planner._apply_website_mission(mission)
            assert not adjusted and not note
            assert planner._sensor_name() == 'Wide'
            assert planner._planning.export_issue() is None
            planner.launchOffsetSpin.setValue(8)
            planner.altitudeModeCombo.setCurrentIndex(planner.altitudeModeCombo.findData('agl'))
            assert not planner.launchOffsetSpin.isEnabled()
            # AGL shows its Terrain Tolerance, also after the layout a drone
            # or mode change re-applies.
            assert planner.terrainToleranceSpin.isVisibleTo(planner)
            planner._apply_drone_capabilities()
            assert planner.terrainToleranceSpin.isVisibleTo(planner)
            with patch.object(planner._terrain, 'sample', return_value=125.0):
                planner._on_preview()
                terrain = planner._website_payload('Terrain')
                sync.validate_mission(terrain)
                assert terrain['settings']['altitude_mode'] == 'agl'
                assert terrain['settings']['terrain_tolerance'] == planner.terrainToleranceSpin.value()
                assert terrain['settings']['launch_offset_m'] == 0
                terrain['settings']['launch_offset_m'] = 8  # Legacy System AGL save.
                sync.validate_mission(terrain)
                planner._apply_website_mission(terrain)
                assert planner.launchOffsetSpin.value() == 0
                assert planner._website_payload('Reopened')['settings']['launch_offset_m'] == 0
                assert planner._terrain_flights[0]['ground'][0] == 125
                assert planner._planning.export_issue() is None

            # Waypoint mode keeps the engine's full-auto route and samples
            # terrain locally at the planned photo positions.
            planner.entWaypointRadio.setChecked(True)
            planner.missionTypeCombo.setCurrentText('2D Mapping')
            assert planner.launchOffsetSpin.isEnabled()
            planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                        QgsCoordinateReferenceSystem('EPSG:4326'))
            with patch.object(planner._terrain, 'sample', return_value=125.0):
                planner.terrainFollowCheck.setChecked(True)
                planner._on_preview()
                ground = [flight['ground'] for flight in planner._terrain_flights]
                assert planner._preview_ground == ground
                with patch.object(planner, '_redraw_preview_layers') as redraw:
                    planner._sync_preview()
                assert redraw.call_args.args[2] == ground
                waypoint = planner._website_payload('Waypoint')
                sync.validate_mission(waypoint)
                assert waypoint['settings']['enterprise_mode'] == 'waypoint'
                assert waypoint['settings']['capture_mode'] == 'full'
                assert 'shoot_type' not in waypoint['settings']
                assert waypoint['planning_request']['operation'] == 'plan_2d'
                planner.entSystemRadio.setChecked(True)
                planner._apply_website_mission(waypoint)
                assert planner._enterprise_mode() == 'waypoint'
                assert planner._terrain_flights[0]['ground'][0] == 125
                assert planner._planning.export_issue() is None
        finally:
            planner.close()
            canvas.close()
            app.processEvents()


class _Flat:
    """Level ground at 1,000 m."""

    def sample(self, lon, lat):
        return 1000.0

    def clear(self):
        pass


class _Slope:
    """Ground that rises 20 m for every 0.001 degrees of latitude northwards."""

    def sample(self, lon, lat):
        return 1000.0 + (lat - 51.05) * 20000.0

    def clear(self):
        pass


def test_oblique_terrain_follow_uses_the_higher_ground():
    try:
        importlib.import_module('qgis.PyQt.QtCore')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    with _KeepUserSettings():
        _test_oblique_terrain_follow()


def _test_oblique_terrain_follow():
    try:
        from pyproj import Geod
        from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsGeometry
        from qgis.gui import QgsMapCanvas
        package = Path(__file__).resolve().parents[1].name
        dialog = importlib.import_module(package + '.flypath_dialog')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    geod = Geod(ellps='WGS84')
    slope = _Slope()
    app = QgsApplication.instance() or QgsApplication([], False)
    app.initQgis()
    canvas = QgsMapCanvas()
    planner = dialog.FlyPathDialog(SimpleNamespace(mapCanvas=lambda: canvas))
    try:
        planner.show()
        app.processEvents()
        planner.droneModelCombo.setCurrentText('DJI Mini 4 Pro')
        planner.missionTypeCombo.setCurrentText('Oblique Mapping')
        planner.captureFullRadio.setChecked(True)
        planner.obliqueFullRadio.setChecked(True)
        planner.altitudeSpin.setValue(60)
        planner.sameTakeoffCheck.setChecked(False)
        planner._terrain = slope
        planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                    QgsCoordinateReferenceSystem('EPSG:4326'))
        planner.reverseRouteCheck.setChecked(True)
        planner.terrainFollowCheck.setChecked(True)
        # Terrain follow is offered for oblique and keeps Reverse route.
        assert planner.terrainFollowCheck.isVisibleTo(planner)
        assert planner.reverseRouteCheck.isChecked() and planner.reverseRouteCheck.isEnabled()
        assert not planner.terrainToleranceSpin.isVisibleTo(planner)
        planner._on_preview()
        result = planner._planning.result
        rows = result['route']['waypoints']
        passes = result['oblique']['passes']
        offset = result['oblique']['offset_m']
        terrain = planner._terrain_flights
        assert len(terrain) == len(result['flights'])
        for flight, plan in zip(result['flights'], terrain):
            start, end = flight['route_start_waypoint_index'], flight['route_end_waypoint_index']
            # Full automatic keeps the photo waypoints and sets their heights.
            assert len(plan['waypoints']) == len(plan['heights']) == end - start + 1
            base = slope.sample(rows[start]['position']['longitude_deg'], rows[start]['position']['latitude_deg'])
            for row, height in zip(rows[start:end + 1], plan['heights']):
                lon, lat = row['position']['longitude_deg'], row['position']['latitude_deg']
                survey_pass = passes[row['pass_index']]
                ground = slope.sample(lon, lat)
                if survey_pass['kind'] != 'nadir':
                    target = geod.fwd(lon, lat, survey_pass['heading_deg'], offset)
                    ground = max(ground, slope.sample(target[0], target[1]))
                assert height == round(60 + ground - base, 1)
        # The north-facing pass looks up the slope, so it flies higher than the
        # ground below it alone would ask for.
        north = next(index for index, p in enumerate(passes)
                     if p['heading_deg'] is not None and abs(p['heading_deg']) < 45)
        first = passes[north]['start_waypoint_index']
        flight = next(index for index, f in enumerate(result['flights'])
                      if f['route_start_waypoint_index'] <= first <= f['route_end_waypoint_index'])
        start = result['flights'][flight]['route_start_waypoint_index']
        lon, lat = rows[first]['position']['longitude_deg'], rows[first]['position']['latitude_deg']
        base = slope.sample(rows[start]['position']['longitude_deg'], rows[start]['position']['latitude_deg'])
        own = 60 + slope.sample(lon, lat) - base
        assert terrain[flight]['heights'][first - start] > own + 20000.0 * offset / 111_200 - 1
        # The exported flight carries those heights.
        settings = planner._export_settings(planning_consumed(planner, flight))
        assert settings.heights == tuple(terrain[flight]['heights'])

        # Semi-automatic works like 2D Mapping: waypoints are added along a leg
        # only where the ground changes by more than the terrain tolerance.
        # A flight may now fly several passes, which then share one waypoint
        # budget, so give the added waypoints room.
        planner.maxWaypointsSpin.setValue(200)
        planner.captureSemiRadio.setChecked(True)
        assert planner.terrainToleranceSpin.isVisibleTo(planner)
        planner._on_preview()
        assert 'densify_m' not in planner._planning.request
        result = planner._planning.result
        terrain = planner._terrain_flights
        engine_points = sum(f['waypoint_count'] for f in result['flights'])
        added = sum(len(plan['waypoints']) for plan in terrain)
        assert added > engine_points
        assert all(len(plan['waypoints']) <= planner.maxWaypointsSpin.value() for plan in terrain)
        # The map preview and the waypoint count show the added waypoints.
        from qgis.core import QgsProject
        assert planner._missions == [plan['waypoints'] for plan in terrain]
        assert planner.waypointsLabel.text() == f'{added:,}'
        layers = [QgsProject.instance().mapLayer(layer_id) for layer_id in planner._preview_layer_ids]
        assert max(layer.featureCount() for layer in layers if layer is not None) == added
        # A coarser tolerance adds fewer waypoints; flat ground adds none.
        planner.terrainToleranceSpin.setValue(20)
        coarse = sum(len(plan['waypoints']) for plan in planner._terrain_flights)
        assert engine_points < coarse < added
        planner._terrain = _Flat()
        planner._on_preview()
        assert sum(len(plan['waypoints']) for plan in planner._terrain_flights) == sum(
            f['waypoint_count'] for f in planner._planning.result['flights'])
        # Each exported flight matches its terrain waypoints, heading and tilt.
        consumed = planning_consumed(planner, len(result['flights']) - 1)
        settings = planner._export_settings(consumed)
        count = len(planner._terrain_flights[-1]['waypoints'])
        assert len(settings.heights) == count and len(settings.gimbal_pitches) == count

        FlypathSyncError = importlib.import_module(package + '.flypath_sync').FlypathSyncError
        with unittest.TestCase().assertRaisesRegex(FlypathSyncError, 'terrain follow'):
            planner._website_payload('Terrain oblique')
        with patch.object(dialog, 'densify_by_terrain', side_effect=ValueError('waypoint limit')), \
                patch.object(dialog.QMessageBox, 'warning') as warning:
            planner._on_preview()
            assert planner._terrain_failed and planner._terrain_flights is None
            planner._on_export()
        assert warning.called

        # Off again, no terrain waypoints.
        planner.terrainFollowCheck.setChecked(False)
        assert planner._terrain_flights is None
    finally:
        planner.close()
        canvas.close()
        app.processEvents()


def planning_consumed(planner, index):
    package = Path(__file__).resolve().parents[1].name
    adapter = importlib.import_module(package + '.planning_adapter')
    return adapter.consume_result(planner._planning.request, planner._planning.result)[index]
