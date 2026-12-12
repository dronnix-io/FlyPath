"""The Matrice 4T is offered, plans by its chosen sensor and keeps that sensor
through a flypath.io round trip (installed-QGIS check)."""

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


def test_matrice_4t_plans_and_reopens_with_its_sensor():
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
            # The Matrice 4T is a normal, selectable entry now.
            index = planner.droneModelCombo.findText('DJI Matrice 4T')
            assert index >= 0, 'the Matrice 4T is not offered'
            assert planner.droneModelCombo.model().item(index).isEnabled()
            planner.droneModelCombo.setCurrentIndex(index)
            assert [b.text() for b in planner._sensorButtons] == ['Wide', 'IR', 'Wide + IR']
            assert planner._sensorRow.isVisibleTo(planner)
            # Pilot 2 maps the Wide camera with 12 MP photos: 3.56 cm/px at
            # 100 m, coarser than the Matrice 4E's 2.69.
            planner.altitudeSpin.setValue(100)
            assert planner._select_sensor('Wide')
            assert round(planner.gsdSpin.value(), 2) == 3.56
            planner.droneModelCombo.setCurrentText('DJI Matrice 4E')
            assert round(planner.gsdSpin.value(), 2) == 2.69
            planner.droneModelCombo.setCurrentIndex(index)
            planner.missionTypeCombo.setCurrentText('2D Mapping')
            planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                        QgsCoordinateReferenceSystem('EPSG:4326'))

            codes = {'Wide': 'matrice4t-wide', 'IR': 'matrice4t-ir',
                     'Wide + IR': 'matrice4t-wide-ir'}
            for mode in (planner.entSystemRadio, planner.entWaypointRadio):
                mode.setChecked(True)
                for sensor in ('IR', 'Wide + IR'):
                    assert planner._select_sensor(sensor)
                    planner._on_preview()
                    assert planner._planning.request['drone_profile_id'] == codes[sensor]
                    payload = planner._website_payload('M4T %s' % sensor)
                    sync.validate_mission(payload)
                    assert payload['drone_model'] == 'matrice4t'
                    assert payload['settings']['sensor_code'] == codes[sensor]
                    # Opened again while the panel shows another sensor.
                    planner._select_sensor('Wide')
                    planner._apply_website_mission(payload)
                    assert planner._sensor_name() == sensor
                    assert planner._planning.request['drone_profile_id'] == codes[sensor]
                    assert planner._planning.export_issue() is None

            # A saved route that does not say which sensor it used must be
            # regenerated after the pilot checks the Sensor.
            planner.entWaypointRadio.setChecked(True)
            planner._select_sensor('IR')
            planner._on_preview()
            payload = planner._website_payload('M4T no sensor')
            payload = dict(payload, planning_request=None, planning_result=None)
            del payload['settings']['sensor_code']
            _adjusted, note = planner._apply_website_mission(payload)
            assert 'sensor' in note
            assert planner._planning.export_issue() == 'regeneration_required'
        finally:
            planner.close()
            canvas.close()
            app.processEvents()


if __name__ == '__main__':
    test_matrice_4t_plans_and_reopens_with_its_sensor()
    print('Matrice 4T check passed')
