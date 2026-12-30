"""Installed-QGIS check: rejected imports preserve the actual planner."""
import copy
import importlib
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def test_import_preserves_planner():
    try:
        from qgis.core import QgsApplication, QgsProject
        from qgis.gui import QgsMapCanvas
        module = importlib.import_module(Path(__file__).resolve().parents[1].name + '.flypath_dialog')
        sync_module = importlib.import_module(
            Path(__file__).resolve().parents[1].name + '.flypath_sync')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    app = QgsApplication.instance() or QgsApplication([], False)
    app.initQgis()
    canvas = QgsMapCanvas()
    planner = module.FlyPathDialog(SimpleNamespace(mapCanvas=lambda: canvas))
    mission = {'drone_model': module.registry.get('DJI Mini 4 Pro').website_code,
               'polygon': [[51, 13], [51, 13.001], [51.001, 13.001], [51.001, 13]],
               'settings': {'altitude': 80, 'direction': 95}}
    def snapshot():
        return (planner._website_settings(), planner.sameTakeoffCheck.isChecked(),
                planner._survey_polygon.asWkt(),
                planner._source_mode, copy.deepcopy(planner._website_link),
                copy.deepcopy(planner._waypoints), copy.deepcopy(planner._missions),
                copy.deepcopy(planner._terrain_flights),
                list(planner._preview_layer_ids), sorted(QgsProject.instance().mapLayers()),
                canvas.extent().toString())
    try:
        # Opening a consumer mission from the Enterprise platform applies the
        # consumer drone's limits, also for the default one (Mini 4 Pro) that
        # the consumer list already opens on. The saved platform is not touched.
        with patch.object(module, 'QSettings'):
            planner.platformEnterpriseRadio.setChecked(True)
        assert planner.maxWaypointsSpin.maximum() == module._MAX_WAYPOINTS_ENTERPRISE
        assert planner.maxWaypointsSpin.value() == 2000
        planner._apply_website_mission(mission)
        assert planner.platformConsumerRadio.isChecked()
        assert planner.maxWaypointsSpin.maximum() == module._MAX_WAYPOINTS_CONSUMER
        planner._website_link = {'id': 17, 'revision': 2}
        planner.sameTakeoffCheck.setChecked(True)
        terrain_flights = [{'waypoints': [(13, 51)], 'heights': [80]}]
        planner._terrain_flights = terrain_flights
        before = snapshot()
        invalid = [dict(mission, settings={'mapping_style': 'future-survey'}),
                   dict(mission, settings={'altitude': 90, 'split_count': float('nan')}),
                   dict(mission, settings={'launch_offset_m': 51}),
                   dict(mission, settings={'takeoff_reference': 'future'}),
                   dict(mission, settings={'side_overlap': '70'}),
                   dict(mission, settings={'flight_path': 'unknown'}),
                   dict(mission, polygon=[[51, 13], [51.001, 13.001], [51, 13.001], [51.001, 13]]),
                   dict(mission, polygon=[[51, 13]] * 3),
                   dict(mission, polygon=[[91, 13], [51, 13.001], [51.001, 13]]),
                   dict(mission, settings={'reverse_route': True}),
                   dict(mission, waypoints=[[0, float('inf')]])]
        for bad in invalid:
            try:
                planner._apply_website_mission(bad)
            except sync_module.FlypathSyncError:
                pass
            else:
                raise AssertionError('Invalid mission accepted')
            assert snapshot() == before, 'Rejected import mutated the planner'
        # A drone withdrawn from the list is refused with its reason (issue #49).
        try:
            planner._apply_website_mission(dict(mission, drone_model='mini3pro'))
        except sync_module.FlypathSyncError as exc:
            assert 'no waypoint missions' in str(exc), exc
        else:
            raise AssertionError('Withdrawn drone accepted')
        assert snapshot() == before, 'Rejected withdrawn drone mutated the planner'
        with patch.object(planner, '_restore_imported_route', side_effect=RuntimeError('test failure')):
            try:
                planner._apply_website_mission(dict(mission, settings={
                    'altitude': 80, 'direction': 95, 'launch_offset_m': 8,
                    'takeoff_reference': 'per_flight'}))
            except sync_module.FlypathSyncError:
                pass
            else:
                raise AssertionError('Failed import accepted')
        assert planner.launchOffsetSpin.value() == 0
        assert snapshot() == before, 'Failed import did not restore the planner'
        assert planner._terrain_flights is terrain_flights, 'Failed import lost terrain flights'
        adjusted = planner._apply_website_mission(dict(mission, settings={
            'split_count': 1e300, 'split_max_wp': 1e300, 'side_overlap': -1e300}))
        assert adjusted
        assert planner.maxWaypointsSpin.value() == planner.maxWaypointsSpin.maximum()
        assert planner.sideOverlapSpin.value() == planner.sideOverlapSpin.minimum()
        planner._website_link = {'id': 17, 'revision': 2}
        planner._on_clear_preview()
        assert planner._website_link is None, 'A full reset must unlink the website mission'
    finally:
        planner.close()
        canvas.close()
        app.processEvents()


def test_delayed_load_cannot_replace_reset_edited_or_unloaded_planner():
    try:
        from qgis.core import QgsApplication
        from qgis.gui import QgsMapCanvas
        from qgis.PyQt.QtCore import QTimer
        from qgis.PyQt.QtWidgets import QApplication
        package = Path(__file__).resolve().parents[1].name
        module = importlib.import_module(package + '.flypath_dialog')
        controller = importlib.import_module(package + '.website_sync_controller')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    app = QgsApplication.instance() or QgsApplication([], False)
    canvas = QgsMapCanvas()
    planner = module.FlyPathDialog(SimpleNamespace(mapCanvas=lambda: canvas))
    sync = controller.flypath_sync

    def change_rc_lost_action():
        combo = planner.rcLostActionCombo
        combo.setCurrentIndex((combo.currentIndex() + 1) % combo.count())

    try:
        with patch.object(planner, '_web_token', return_value='fake'), \
             patch.object(sync, 'load_base_url', return_value='https://example.test'), \
             patch.object(sync, 'load_token', return_value='fake'), \
             patch.object(sync, 'get_mission', return_value={'id': 42}) as get, \
             patch.object(planner, '_apply_website_mission', return_value=([], '')) as apply, \
             patch.object(controller.QMessageBox, 'information') as notice:
            edits = (planner.altitudeSpin.stepUp, planner.launchOffsetSpin.stepUp, change_rc_lost_action)
            changes = (planner._forget_website_mission, planner._on_clear_preview, *edits, planner.cleanup)
            for change in changes:
                QTimer.singleShot(0, change)
                assert not planner._on_load_from_website(42), change
                assert planner._website_link is None
                apply.assert_not_called()
                if change in edits:
                    assert 'cancelled' in notice.call_args.args[2].lower()
                    notice.reset_mock()
                else:
                    notice.assert_not_called()
                assert QApplication.overrideCursor() is None
            assert get.call_count == len(changes)
    finally:
        planner.close()
        canvas.close()
        app.processEvents()


if __name__ == '__main__':
    test_import_preserves_planner()
    print('Import validation and planner preservation passed')
