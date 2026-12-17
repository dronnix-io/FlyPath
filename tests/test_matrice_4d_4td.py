"""The Matrice 4D and 4TD are offered, plan with the cameras DJI Pilot 2 uses
and keep their sensor through a flypath.io round trip (installed-QGIS check)."""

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


def test_matrice_4d_and_4td_plan_and_reopen():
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
            for name in ('DJI Matrice 4D', 'DJI Matrice 4TD'):
                index = planner.droneModelCombo.findText(name)
                assert index >= 0, '%s is not offered' % name
                assert planner.droneModelCombo.model().item(index).isEnabled(), name

            # GSD at 100 m as DJI Pilot 2 shows it on the RC Plus 2.
            planner.droneModelCombo.setCurrentText('DJI Matrice 4D')
            assert not planner._sensorRow.isVisibleTo(planner)
            assert round(planner.gsdSpin.value(), 2) == 2.69
            planner.droneModelCombo.setCurrentText('DJI Matrice 4TD')
            assert [b.text() for b in planner._sensorButtons] == ['Wide', 'IR', 'Wide + IR']
            for sensor, gsd in (('Wide', 3.56), ('IR', 10.0), ('Wide + IR', 10.0)):
                assert planner._select_sensor(sensor)
                assert round(planner.gsdSpin.value(), 2) == gsd, sensor

            planner.missionTypeCombo.setCurrentText('2D Mapping')
            planner._set_survey_polygon(QgsGeometry.fromWkt(AREA_WKT),
                                        QgsCoordinateReferenceSystem('EPSG:4326'))
            codes = {'Wide': 'matrice4td-wide', 'IR': 'matrice4td-ir', 'Wide + IR': 'matrice4td-wide-ir'}
            for mode in (planner.entSystemRadio, planner.entWaypointRadio):
                mode.setChecked(True)
                planner.droneModelCombo.setCurrentText('DJI Matrice 4D')
                planner._on_preview()
                payload = planner._website_payload('M4D')
                sync.validate_mission(payload)
                assert payload['drone_model'] == 'matrice4d'
                assert planner._planning.request['drone_profile_id'] == 'matrice4d'
                planner.droneModelCombo.setCurrentText('DJI Matrice 4TD')
                for sensor in ('Wide', 'IR'):
                    assert planner._select_sensor(sensor)
                    planner._on_preview()
                    assert planner._planning.request['drone_profile_id'] == codes[sensor]
                    payload = planner._website_payload('M4TD %s' % sensor)
                    sync.validate_mission(payload)
                    assert payload['drone_model'] == 'matrice4td'
                    assert payload['settings']['sensor_code'] == codes[sensor]
                    # Opened again while the panel shows another sensor.
                    assert planner._select_sensor('IR' if sensor == 'Wide' else 'Wide')
                    planner._apply_website_mission(payload)
                    assert planner._sensor_name() == sensor
                    assert planner._planning.request['drone_profile_id'] == codes[sensor]
                    assert planner._planning.export_issue() is None
        finally:
            planner.close()
            canvas.close()
            app.processEvents()


if __name__ == '__main__':
    test_matrice_4d_and_4td_plan_and_reopen()
    print('Matrice 4D and 4TD check passed')
