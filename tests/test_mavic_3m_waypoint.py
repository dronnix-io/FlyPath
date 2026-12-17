"""The Mavic 3M plans RGB + Multispectral in System mode only: Waypoint mode
offers RGB alone, and a website Waypoint mission keeps or changes its sensor
as expected (installed-QGIS check)."""

import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

AREA_WKT = ('POLYGON((-114.09 51.05, -114.087 51.05, -114.087 51.0515, '
            '-114.09 51.0515, -114.09 51.05))')


class _KeepUserSettings:
    """Restore the user's FlyPath settings (platform, destination) after a test."""

    def __enter__(self):
        from qgis.PyQt.QtCore import QSettings
        self.settings = QSettings('FlyPath', 'FlyPath')
        self.saved = {key: self.settings.value(key) for key in self.settings.allKeys()}

    def __exit__(self, *exc):
        self.settings.clear()
        for key, value in self.saved.items():
            self.settings.setValue(key, value)
        self.settings.sync()


def test_mavic_3m_waypoint_flies_rgb():
    try:
        from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsGeometry
        from qgis.gui import QgsMapCanvas
        package = Path(__file__).resolve().parents[1].name
        dialog = importlib.import_module(package + '.flypath_dialog')
        sync = importlib.import_module(package + '.flypath_sync')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    app = QgsApplication.instance() or QgsApplication([], False)
    app.initQgis()
    with _KeepUserSettings():
        canvas = QgsMapCanvas()
        planner = dialog.FlyPathDialog(SimpleNamespace(mapCanvas=lambda: canvas))
        try:
            planner.show()
            app.processEvents()
            planner.platformEnterpriseRadio.setChecked(True)
            planner.altitudeSpin.setValue(100)
            planner.droneModelCombo.setCurrentText('DJI Mavic 3 Multispectral')
            assert planner.droneModelCombo.currentText() == 'DJI Mavic 3 Multispectral'
            planner.missionTypeCombo.setCurrentText('2D Mapping')
            planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                        QgsCoordinateReferenceSystem('EPSG:4326'))

            planner.entSystemRadio.setChecked(True)
            assert [b.text() for b in planner._sensorButtons] == ['RGB', 'RGB + Multispectral']
            assert planner._select_sensor('RGB + Multispectral')
            assert round(planner.gsdSpin.value(), 2) == 4.62

            # Waypoint mode leaves RGB alone, so the Sensor row hides and the
            # RGB camera plans.
            planner.entWaypointRadio.setChecked(True)
            assert not planner._sensorRow.isVisibleTo(planner)
            assert round(planner.gsdSpin.value(), 2) == 2.69
            planner._on_preview()
            assert planner._planning.request['drone_profile_id'] == 'mavic3m-rgb'
            payload = planner._website_payload('M3M RGB')
            sync.validate_mission(payload)
            assert payload['settings']['sensor_code'] == 'mavic3m-rgb'

            # Back in System mode the RGB + Multispectral choice returns.
            planner.entSystemRadio.setChecked(True)
            assert planner._sensor_name() == 'RGB + Multispectral'
            assert round(planner.gsdSpin.value(), 2) == 4.62

            # A Waypoint RGB mission reopens unchanged.
            adjusted, _note = planner._apply_website_mission(payload)
            assert planner.entWaypointRadio.isChecked()
            assert adjusted == []
            assert planner._planning.export_issue() is None

            # One saved on the website with RGB + Multispectral (and no plan:
            # this panel can no longer plan one in Waypoint mode) flies RGB
            # and must be regenerated.
            payload = dict(payload, planning_request=None, planning_result=None)
            payload['settings'] = dict(payload['settings'], sensor_code='mavic3m-rgb-ms')
            planner.entSystemRadio.setChecked(True)
            adjusted, note = planner._apply_website_mission(payload)
            assert planner.entWaypointRadio.isChecked()
            # Not an out-of-range value: the pilot is told why and what to do.
            assert adjusted == []
            assert 'captures with one camera' in note
            assert 'RGB + Multispectral -> RGB' in note
            assert 'Regenerate on Map before saving or exporting' in note
            assert planner._planning.export_issue() == 'regeneration_required'
            planner.entSystemRadio.setChecked(True)
            assert planner._sensor_name() == 'RGB + Multispectral'
        finally:
            planner.close()
            canvas.close()
            app.processEvents()


if __name__ == '__main__':
    test_mavic_3m_waypoint_flies_rgb()
    print('Mavic 3M Waypoint check passed')
