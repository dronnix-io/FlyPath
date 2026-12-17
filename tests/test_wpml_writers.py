"""
Tests for the WPML writer package (wpml/).

Pure Python, no QGIS. Run with pytest, or directly:
    python tests/test_wpml_writers.py
"""

import os
import sys
import tempfile
import zipfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hardware import registry              # noqa: E402
from hardware.models import Camera, Drone  # noqa: E402
from wpml import MissionSpec, write_mission  # noqa: E402
from wpml import factory                   # noqa: E402
from wpml.base import package_kmz          # noqa: E402

WPS = [(-114.0, 51.0), (-114.0, 51.001), (-113.999, 51.001), (-113.999, 51.0)]


def _spec(**kw):
    base = dict(waypoints=WPS, altitude_m=100.0, speed_ms=5.0,
                finish_action='Return to Home', rc_lost_action='Return to Home',
                gimbal_pitch=-90, mission_name='Test', create_time_ms=1700000000000)
    base.update(kw)
    return MissionSpec(**base)


def _write(drone, spec):
    path = os.path.join(tempfile.mkdtemp(), 'm.kmz')
    write_mission(drone, spec, path)
    return path


def test_consumer_kmz_structure_and_enum():
    drone = registry.get('DJI Mini 4 Pro')
    path = _write(drone, _spec())
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        assert names == {'wpmz/template.kml', 'wpmz/waylines.wpml'}
        tpl = z.read('wpmz/template.kml').decode('utf-8')
    assert 'http://www.uav.com/wpmz/1.0.2' in tpl
    assert f'<wpml:droneEnumValue>{drone.drone_enum}</wpml:droneEnumValue>' in tpl
    assert '<wpml:templateType>waypoint</wpml:templateType>' in tpl


def test_enum_follows_the_drone():
    for name in ('DJI Mini 3 Pro', 'DJI Mini 4 Pro', 'DJI Mini 5 Pro'):
        drone = registry.get(name)
        path = _write(drone, _spec())
        with zipfile.ZipFile(path) as z:
            tpl = z.read('wpmz/template.kml').decode('utf-8')
        assert f'<wpml:droneEnumValue>{drone.drone_enum}</wpml:droneEnumValue>' in tpl


def test_empty_waypoints_raises():
    drone = registry.get('DJI Mini 4 Pro')
    try:
        _write(drone, _spec(waypoints=[]))
        assert False, 'expected ValueError for empty waypoints'
    except ValueError:
        pass


def test_factory_rejects_unknown_category():
    fake = Drone(name='X', category='spaceship', app='?',
                 drone_enum=0, drone_sub_enum=0, max_speed_ms=5, battery_time_min=10,
                 camera=Camera(1, 1, 1, 100, 100), info='x')
    try:
        write_mission(fake, _spec(), os.path.join(tempfile.mkdtemp(), 'm.kmz'))
        assert False, 'expected ValueError for unknown category'
    except ValueError:
        pass


def test_factory_uses_the_drone_profile_code():
    drone = registry.get('DJI Mini 4 Pro')
    spec = _spec()
    with patch('wpml.factory.export_kmz', return_value=b'kmz bytes') as export:
        path = _write(drone, spec)
    export.assert_called_once_with(drone.website_code, spec)
    with open(path, 'rb') as saved:
        assert saved.read() == b'kmz bytes'


def test_factory_rejects_drone_without_engine_profile():
    from dataclasses import replace
    drone = replace(registry.get('DJI Mini 4 Pro'), website_code=None)
    try:
        _write(drone, _spec())
    except ValueError as exc:
        assert 'engine profile' in str(exc)
    else:
        raise AssertionError('drone without an engine profile must be rejected')


def test_failed_replace_preserves_existing_kmz():
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, 'mission.kmz')
        original = b'existing mission'
        with open(path, 'wb') as output:
            output.write(original)

        with patch('wpml.base.os.replace', side_effect=OSError('disk unavailable')):
            try:
                package_kmz(path, [('mission.txt', 'new mission')])
                assert False, 'expected the replacement to fail'
            except OSError:
                pass

        with open(path, 'rb') as saved:
            assert saved.read() == original
        assert os.listdir(directory) == ['mission.kmz']


def test_consumer_is_registered():
    assert 'consumer' in factory._WRITERS


# ── Straight flight lines (turn mode) ───────────────────────────────────────

def test_curved_path_is_the_default():
    # Curved (DJI-native) is the default: continuity turn mode + useStraightLine 0,
    # so the mission survives a controller re-save without reshuffling (issue #13).
    drone = registry.get('DJI Mini 4 Pro')
    for spec in (_spec(), _spec(capture_mode='full')):
        path = _write(drone, spec)
        with zipfile.ZipFile(path) as z:
            wl = z.read('wpmz/waylines.wpml').decode('utf-8')
        assert 'toPointAndPassWithContinuityCurvature' in wl
        assert 'toPointAndStopWithDiscontinuityCurvature' not in wl
        assert '<wpml:useStraightLine>0</wpml:useStraightLine>' in wl
        assert '<wpml:useStraightLine>1</wpml:useStraightLine>' not in wl


def test_straight_path_when_selected():
    # curved_path=False keeps the dead-straight legs with a stop at each point
    # (best mapping geometry, but DJI reshuffles it on re-save).
    drone = registry.get('DJI Mini 4 Pro')
    for spec in (_spec(curved_path=False), _spec(capture_mode='full', curved_path=False)):
        path = _write(drone, spec)
        with zipfile.ZipFile(path) as z:
            wl = z.read('wpmz/waylines.wpml').decode('utf-8')
        assert 'toPointAndStopWithDiscontinuityCurvature' in wl
        assert 'toPointAndPassWithContinuityCurvature' not in wl
        assert '<wpml:useStraightLine>1</wpml:useStraightLine>' in wl
        assert '<wpml:useStraightLine>0</wpml:useStraightLine>' not in wl


# ── Terrain follow (per-waypoint executeHeight) ─────────────────────────────

def test_flat_uses_single_execute_height():
    drone = registry.get('DJI Mini 4 Pro')
    path = _write(drone, _spec(altitude_m=100.0))     # heights=None (flat)
    with zipfile.ZipFile(path) as z:
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    assert wl.count('<wpml:executeHeight>100.0</wpml:executeHeight>') == len(WPS)


def test_terrain_heights_written_per_waypoint():
    drone = registry.get('DJI Mini 4 Pro')
    heights = [100.0, 112.5, 130.0, 105.0]            # one per waypoint (len WPS == 4)
    path = _write(drone, _spec(altitude_m=100.0, heights=heights))
    with zipfile.ZipFile(path) as z:
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    for h in heights:
        assert f'<wpml:executeHeight>{h:.1f}</wpml:executeHeight>' in wl
    assert '<wpml:executeHeightMode>relativeToStartPoint</wpml:executeHeightMode>' in wl


def test_terrain_heights_length_mismatch_raises():
    drone = registry.get('DJI Mini 4 Pro')
    try:
        _write(drone, _spec(heights=[100.0, 110.0]))  # only 2 for 4 waypoints
        assert False, 'expected ValueError for mismatched heights'
    except ValueError:
        pass


# ── Full-automatic capture (takePhoto per waypoint) ─────────────────────────

def test_without_headings_the_aircraft_follows_the_wayline():
    drone = registry.get('DJI Mini 4 Pro')
    with zipfile.ZipFile(_write(drone, _spec())) as z:
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    assert wl.count('<wpml:waypointHeadingMode>followWayline</wpml:waypointHeadingMode>') == len(WPS)
    assert 'smoothTransition' not in wl
    assert wl.count('<wpml:waypointHeadingAngleEnable>0</wpml:waypointHeadingAngleEnable>') == len(WPS)


def test_headings_turn_the_aircraft_per_waypoint():
    # Orbit missions face the centre: each waypoint carries its own heading.
    drone = registry.get('DJI Mini 4 Pro')
    headings = [180.0, -90.0, 0.0, 90.5]
    with zipfile.ZipFile(_write(drone, _spec(headings=headings, gimbal_pitch=-35))) as z:
        tpl = z.read('wpmz/template.kml').decode('utf-8')
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    for text in (tpl, wl):
        assert text.count('<wpml:waypointHeadingMode>smoothTransition</wpml:waypointHeadingMode>') == len(WPS)
        assert text.count('<wpml:waypointHeadingAngleEnable>1</wpml:waypointHeadingAngleEnable>') == len(WPS)
        for heading in ('180.0', '-90.0', '0.0', '90.5'):
            assert f'<wpml:waypointHeadingAngle>{heading}</wpml:waypointHeadingAngle>' in text
        assert text.count('<wpml:waypointGimbalPitchAngle>-35</wpml:waypointGimbalPitchAngle>') == len(WPS)


def test_headings_length_mismatch_raises():
    drone = registry.get('DJI Mini 4 Pro')
    try:
        _write(drone, _spec(headings=[0.0]))
    except ValueError:
        pass
    else:
        raise AssertionError('mismatched headings must be rejected')


def test_semi_auto_has_no_take_photo():
    drone = registry.get('DJI Mini 4 Pro')
    path = _write(drone, _spec())                     # capture_mode defaults to 'semi'
    with zipfile.ZipFile(path) as z:
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    assert 'takePhoto' not in wl


def test_full_auto_takes_a_photo_at_every_waypoint():
    drone = registry.get('DJI Mini 4 Pro')
    path = _write(drone, _spec(capture_mode='full'))
    with zipfile.ZipFile(path) as z:
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    assert wl.count('<wpml:actionActuatorFunc>takePhoto</wpml:actionActuatorFunc>') == len(WPS)
    # Waypoint 0 keeps its gimbal action alongside the photo action.
    assert 'gimbalRotate' in wl
    # Action group ids stay unique (no duplicate <actionGroupId>N</...>).
    import re
    ids = re.findall(r'<wpml:actionGroupId>(\d+)</wpml:actionGroupId>', wl)
    assert len(ids) == len(set(ids)), f'duplicate action group ids: {ids}'


def test_template_kml_carries_the_waypoints():
    # Regression for issue #13: the waypoints must live in template.kml too, not
    # only in waylines.wpml. DJI Fly rebuilds the mission from template.kml on
    # save/cloud-sync; if the template has no waypoints the re-saved path is
    # scrambled. Both files must hold the same waypoint count.
    drone = registry.get('DJI Mini 5 Pro')
    for spec in (_spec(), _spec(capture_mode='full')):
        path = _write(drone, spec)
        with zipfile.ZipFile(path) as z:
            tpl = z.read('wpmz/template.kml').decode('utf-8')
            wl = z.read('wpmz/waylines.wpml').decode('utf-8')
        assert tpl.count('<Placemark>') == len(WPS), 'template.kml missing waypoints'
        assert tpl.count('<wpml:index>') == len(WPS)
        assert '<coordinates>' in tpl
        assert tpl.count('<Placemark>') == wl.count('<Placemark>'), \
            'template.kml and waylines.wpml must hold the same waypoints'


def test_full_auto_first_photo_waits_for_gimbal_nadir():
    # Regression for issue #8: the opening frame was captured while the gimbal
    # was still rotating to -90, so it came out oblique. The first waypoint must
    # rotate the gimbal and take the photo in one 'sequence' group, gimbal first,
    # with an explicit settle time, so the shutter fires only once at nadir.
    drone = registry.get('DJI Mini 4 Pro')
    path = _write(drone, _spec(capture_mode='full'))
    with zipfile.ZipFile(path) as z:
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')

    # The gimbal is set exactly once, at the first waypoint.
    assert wl.count('<wpml:actionActuatorFunc>gimbalRotate</wpml:actionActuatorFunc>') == 1

    # Isolate the first action group (waypoint 0) and check the ordering there.
    start = wl.index('<wpml:actionGroup>')
    first_group = wl[start:wl.index('</wpml:actionGroup>', start)]
    assert '<wpml:actionGroupMode>sequence</wpml:actionGroupMode>' in first_group
    assert '<wpml:gimbalRotateTimeEnable>1</wpml:gimbalRotateTimeEnable>' in first_group
    gimbal_at = first_group.index('gimbalRotate')
    photo_at = first_group.index('takePhoto')
    assert gimbal_at < photo_at, 'first photo must come after the gimbal rotate'


# ── Enterprise (mapping2d) ──────────────────────────────────────────────────

def _ent_spec(**kw):
    poly = [(-114.070, 51.051), (-114.068, 51.051),
            (-114.068, 51.049), (-114.070, 51.049)]
    base = dict(waypoints=WPS, altitude_m=90.0, speed_ms=8.0,
                finish_action='Return to Home', rc_lost_action='Return to Home',
                gimbal_pitch=-90, mission_name='Ent', create_time_ms=1700000000000,
                polygon=poly, side_overlap=0.75, front_overlap=0.75,
                direction_deg=0.0, margin_m=0.0)
    base.update(kw)
    return MissionSpec(**base)


def test_enterprise_is_registered():
    assert 'enterprise' in factory._WRITERS


def test_enterprise_mapping2d_structure():
    drone = registry.get('DJI Matrice 4E')
    assert drone.category == 'enterprise'
    path = _write(drone, _ent_spec())
    with zipfile.ZipFile(path) as z:
        assert set(z.namelist()) == {'wpmz/template.kml', 'wpmz/waylines.wpml'}
        tpl = z.read('wpmz/template.kml').decode('utf-8')
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
    assert 'http://www.dji.com/wpmz/1.0.6' in tpl
    assert '<wpml:templateType>mapping2d</wpml:templateType>' in tpl
    assert f'<wpml:droneEnumValue>{drone.drone_enum}</wpml:droneEnumValue>' in tpl
    assert (f'<wpml:payloadEnumValue>{drone.camera.payload_enum}'
            f'</wpml:payloadEnumValue>') in tpl
    assert '<Polygon>' in tpl
    assert '<wpml:orthoCameraOverlapH>75</wpml:orthoCameraOverlapH>' in tpl
    assert 'startTimeLapse' in wl


# DJI WPML codes: (drone enum, drone sub enum, payload enum). The Matrice 4T
# writes drone sub 1, as Pilot 2 does on save; 0 is the Matrice 4E.
NEW_ENTERPRISE_DRONES = {
    'DJI Matrice 4E': (99, 0, 88), 'DJI Matrice 4T': (99, 1, 89),
    'DJI Matrice 4D': (100, 0, 98), 'DJI Matrice 4TD': (100, 1, 99),
    'DJI Mavic 3E': (77, 0, 66), 'DJI Mavic 3T': (77, 1, 67),
    'DJI Mavic 3 Multispectral': (77, 2, 68),
    'DJI Matrice 3D': (91, 0, 80), 'DJI Matrice 3TD': (91, 1, 81),
    'DJI Matrice 30': (67, 0, 52), 'DJI Matrice 30T': (67, 1, 53),
}


def test_new_enterprise_drones_write_their_dji_codes():
    for name, (enum, sub, payload) in NEW_ENTERPRISE_DRONES.items():
        drone = registry.get(name)
        assert drone.category == 'enterprise' and name in registry.names()
        for sensor in drone.available_sensors():
            for mode in ('system', 'waypoint'):
                path = _write(drone, _ent_spec(
                    enterprise_mode=mode, sensor_name=sensor.name,
                    capture_mode='full' if mode == 'waypoint' else 'semi'))
                with zipfile.ZipFile(path) as z:
                    tpl = z.read('wpmz/template.kml').decode('utf-8')
                    wl = z.read('wpmz/waylines.wpml').decode('utf-8')
                for text in (tpl, wl):
                    assert f'<wpml:droneEnumValue>{enum}</wpml:droneEnumValue>' in text, (name, mode)
                    assert f'<wpml:droneSubEnumValue>{sub}</wpml:droneSubEnumValue>' in text, (name, mode)
                assert f'<wpml:payloadEnumValue>{payload}</wpml:payloadEnumValue>' in tpl, (name, mode)
                assert sensor.image_format in tpl + wl, (name, sensor.name, mode)


def test_enterprise_requires_polygon():
    drone = registry.get('DJI Matrice 4E')
    try:
        _write(drone, _ent_spec(polygon=None))
        assert False, 'expected ValueError without a polygon'
    except ValueError:
        pass


def _ent_files(drone_name='DJI Matrice 4E', **kw):
    path = _write(registry.get(drone_name), _ent_spec(**kw))
    with zipfile.ZipFile(path) as z:
        return (z.read('wpmz/template.kml').decode('utf-8'),
                z.read('wpmz/waylines.wpml').decode('utf-8'))


def _tags(text, tag):
    import re
    return re.findall(rf'<wpml:{tag}>([^<]*)</wpml:{tag}>', text)


def test_system_route_turns_without_stopping_like_pilot2():
    """Native Pilot 2 routes stop only at the first and last point."""
    _, wl = _ent_files()
    stop = 'toPointAndStopWithDiscontinuityCurvature'
    assert _tags(wl, 'waypointTurnMode') == [stop] + ['coordinateTurn'] * (len(WPS) - 2) + [stop]
    assert _tags(wl, 'waypointTurnDampingDist') == ['0'] + ['10'] * (len(WPS) - 2) + ['0']
    # Each point faces the next one; the last has no heading.
    assert _tags(wl, 'waypointHeadingAngleEnable') == ['1'] * (len(WPS) - 1) + ['0']
    # The last point stops the interval capture and unlocks the gimbal.
    last = wl.rsplit('<Placemark>', 1)[1]
    assert 'reachPoint' in last and 'stopTimeLapse' in last and 'gimbalAngleUnlock' in last


def test_system_turn_damping_is_a_third_of_a_short_leg():
    """Pilot 2 damps a coordinated turn by a third of the shorter neighbouring
    leg, up to 10 m."""
    short = [(-114.0, 51.0), (-114.0, 51.001), (-113.9997, 51.001), (-113.9997, 51.0)]   # ~21 m connector
    _, wl = _ent_files(waypoints=short)
    damping = [float(value) for value in _tags(wl, 'waypointTurnDampingDist')]
    assert damping[0] == damping[-1] == 0
    assert abs(damping[1] - 21.0 / 3) < 0.1 and damping[2] == damping[1]


def test_system_distance_interval_shot_like_pilot2():
    _, wl = _ent_files(shoot_type='distance')
    assert 'multipleDistance' in wl and 'startContinuousShooting' in wl
    assert 'startTimeLapse' not in wl and 'multipleTiming' not in wl
    last = wl.rsplit('<Placemark>', 1)[1]
    assert 'stopContinuousShooting' in last and 'gimbalAngleUnlock' in last


def test_system_corridor_is_a_pilot2_linear_route():
    """Pilot 2's own linear routes: direction 0 and no takeoff reference."""
    tpl, wl = _ent_files(polygon=None, line=WPS[:2], buffer_m=50.0)
    assert _tags(tpl, 'templateType') == ['mappingStrip']
    assert _tags(tpl, 'direction') == ['0']
    assert _tags(tpl, 'leftExtend') == _tags(tpl, 'rightExtend') == ['50']
    assert 'takeOffRefPoint' not in tpl


def test_system_corridor_agl_follows_the_terrain():
    """A linear route in AGL: Pilot 2's surface follow, the packed DSM and
    WGS84 heights, as for an area route."""
    dsm = ('251126120000_FlyPathDSM.tif', b'II*\x00fake-tiff')
    heights = [1190.0, 1195.0, 1201.0, 1188.0]
    path = _write(registry.get('DJI Matrice 4E'),
                  _ent_spec(polygon=None, line=WPS[:2], buffer_m=50.0,
                            altitude_mode='agl', heights=heights, dsm=dsm))
    with zipfile.ZipFile(path) as z:
        tpl = z.read('wpmz/template.kml').decode('utf-8')
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
        assert z.read('wpmz/res/dsm/251126120000_FlyPathDSM.tif') == dsm[1]
    assert _tags(tpl, 'templateType') == ['mappingStrip']
    assert _tags(tpl, 'surfaceFollowModeEnable') == ['1']
    assert _tags(tpl, 'dsmFile') == ['wpmz/res/dsm/251126120000_FlyPathDSM.tif']
    assert _tags(wl, 'executeHeightMode') == ['WGS84']
    assert _tags(wl, 'executeHeight') == ['1190', '1195', '1201', '1188']


def test_system_smart_oblique_like_pilot2():
    """Smart Oblique: the area route with its gimbal pitch; each piece cycles
    its views at its own speed and each line end stops them."""
    points = [
        {'position': WPS[0], 'speed_m_s': 8.0, 'views': [], 'line_end': False},
        {'position': WPS[1], 'speed_m_s': 5.9, 'views': [(-90, 0, 0.0), (-45, -45, 0.0)], 'line_end': False},
        {'position': WPS[2], 'speed_m_s': 8.0, 'views': [], 'line_end': True},
        {'position': WPS[3], 'speed_m_s': 8.0, 'views': [], 'line_end': False},
    ]
    route = {'direction_deg': 0, 'gimbal_pitch_deg': -60, 'oblique_points': points,
             'distance_m': 300.0, 'duration_s': 60.0}
    tpl, wl = _ent_files(dji_route=route)
    assert _tags(tpl, 'smartObliqueEnable') == ['1']
    assert _tags(tpl, 'smartObliqueGimbalPitch') == ['-60']
    assert 'TimeLapse' not in wl and 'multipleTiming' not in wl
    assert _tags(wl, 'waypointSpeed') == ['8', '5.9', '8', '8']
    assert _tags(wl, 'smartObliqueEulerPitch') == ['-90', '-45']
    assert _tags(wl, 'smartObliqueEulerYaw') == ['0', '-45']
    third = wl.split('<Placemark>')[3]
    assert 'stopSmartOblique' in third and 'gimbalAngleUnlock' in third
    # The start points the camera straight down.
    start = wl.split('<wpml:startActionGroup>')[1]
    assert '<wpml:gimbalPitchRotateAngle>-90<' in start


def test_system_direction_is_pilot2_clockwise_bearing():
    """FlyPath's direction is counter-clockwise; Pilot 2 reads a clockwise
    bearing, so the same lines need the mirrored value."""
    for flypath, dji in ((0, 0), (30, 330), (90, 270), (107.4, 253), (359.9, 0)):
        tpl, _ = _ent_files(direction_deg=flypath)
        assert _tags(tpl, 'direction') == [str(dji)], flypath


def test_system_route_writes_the_engine_pilot2_values():
    route = {'direction_deg': 12, 'shoot_interval_s': 6.375907,
             'distance_m': 1633.25, 'duration_s': 320.5}
    tpl, wl = _ent_files(dji_route=route)
    assert _tags(tpl, 'direction') == ['12']
    assert _tags(wl, 'minShootInterval') == ['6.375907']
    assert '6.375907' in _tags(wl, 'actionTriggerParam')
    assert _tags(wl, 'distance') == ['1633.25'] and _tags(wl, 'duration') == ['320.5']


def test_system_interval_keeps_full_precision():
    """Pilot 2 writes the interval unrounded; rounding to 0.1 s shifts the overlap."""
    drone = registry.get('DJI Matrice 4E')
    _, wl = _ent_files()
    expected = drone.camera.footprint_along(90.0) * (1 - 0.75) / 8.0
    assert abs(float(_tags(wl, 'minShootInterval')[0]) - expected) < 1e-6


def test_enterprise_speed_keeps_its_decimals():
    """Pilot 2 takes fractional speeds; rounding sent 7.5 m/s as 8 and 0.1 as 0."""
    for mode, capture in (('system', 'semi'), ('waypoint', 'full')):
        for speed in (0.1, 7.5, 21.0):
            tpl, wl = _ent_files(enterprise_mode=mode, capture_mode=capture, speed_ms=speed)
            expected = {0.1: '0.1', 7.5: '7.5', 21.0: '21'}[speed]
            assert set(_tags(tpl + wl, 'autoFlightSpeed')) == {expected}, (mode, speed)
            assert set(_tags(wl, 'waypointSpeed')) == {expected}, (mode, speed)


def test_system_agl_writes_pilot2_terrain_follow():
    """AGL is Pilot 2's surface follow, written as in its own area routes."""
    tpl, _ = _ent_files(altitude_mode='agl')
    assert _tags(tpl, 'surfaceFollowModeEnable') == ['1']
    assert _tags(tpl, 'isRealtimeSurfaceFollow') == ['0']
    assert _tags(tpl, 'surfaceRelativeHeight') == ['90']
    assert _tags(tpl, 'heightMode') == ['relativeToStartPoint']
    tpl, _ = _ent_files()
    assert 'surfaceFollowModeEnable' not in tpl


def test_system_agl_route_carries_its_terrain_heights_and_dsm():
    """FlyPath's AGL route: per-point WGS84 heights (DSM ground + altitude), as
    Pilot 2 writes its own AGL routes, and the DSM packed in the KMZ where
    Pilot 2 keeps its own, so Pilot 2 needs no download."""
    heights = [1190.0, 1196.5, 1201.25, 1188.0]
    dsm = ('251125120000_FlyPathDSM.tif', b'II*\x00fake-tiff')
    path = _write(registry.get('DJI Matrice 4E'),
                  _ent_spec(altitude_mode='agl', heights=heights, dsm=dsm))
    with zipfile.ZipFile(path) as z:
        tpl = z.read('wpmz/template.kml').decode('utf-8')
        wl = z.read('wpmz/waylines.wpml').decode('utf-8')
        packed = z.read('wpmz/res/dsm/251125120000_FlyPathDSM.tif')
    assert packed == dsm[1]
    assert _tags(tpl, 'dsmFile') == ['wpmz/res/dsm/251125120000_FlyPathDSM.tif']
    assert _tags(tpl, 'surfaceFollowModeEnable') == ['1']
    assert _tags(wl, 'executeHeight') == ['1190', '1196.5', '1201.25', '1188']
    assert _tags(wl, 'executeHeightMode') == ['WGS84']
    # The template keeps Pilot 2's own heightMode for an AGL route.
    assert _tags(tpl, 'heightMode') == ['relativeToStartPoint']


def test_system_alt_route_stays_relative_to_takeoff():
    _, wl = _ent_files()
    assert _tags(wl, 'executeHeightMode') == ['relativeToStartPoint']


def test_system_heights_must_match_the_route():
    try:
        _write(registry.get('DJI Matrice 4E'), _ent_spec(altitude_mode='agl', heights=[90.0]))
        assert False, 'expected ValueError'
    except ValueError:
        pass


def test_waypoint_mode_still_stops_at_every_point():
    _, wl = _ent_files(enterprise_mode='waypoint', capture_mode='full')
    assert 'coordinateTurn' not in wl


def test_waypoint_mode_is_written_as_pilot2_saves_it():
    """An RC Plus 2 import and save (2026-12-01) rewrote FlyPath's waypoint
    mission this way; writing it so means Pilot 2 flies what FlyPath sent."""
    tpl, wl = _ent_files(enterprise_mode='waypoint', capture_mode='full')
    assert 'startActionGroup' not in wl
    assert set(_tags(tpl + wl, 'useStraightLine')) == {'0'}
    assert _tags(tpl, 'globalUseStraightLine') == ['0']
    assert set(_tags(tpl + wl, 'waylineAvoidLimitAreaMode')) == {'0'}
    assert _tags(tpl, 'positioningType') == ['GPS']
    funcs = _tags(wl, 'actionActuatorFunc')
    photos = funcs.count('takePhoto')
    assert photos and funcs.count('focus') == photos
    assert all(funcs[i - 1] == 'focus' for i, f in enumerate(funcs) if f == 'takePhoto')
    # Without a start action group the first waypoint turns the camera.
    assert funcs[0] == 'gimbalRotate'
    assert 'focus' not in _tags(tpl, 'actionActuatorFunc')


def test_system_mode_keeps_its_start_actions():
    tpl, wl = _ent_files()
    assert 'startActionGroup' in wl
    assert set(_tags(tpl + wl, 'waylineAvoidLimitAreaMode')) == {'1'}


def test_matrice_30_system_route_takes_timed_photos_like_pilot2():
    """Pilot 2 writes Matrice 30 and 30T area routes with no start action
    group and no focus, and takes the timed photos as takePhoto on a
    multipleTiming trigger, with nothing to stop at the end (RC Plus 2,
    2026-12-17)."""
    for name in ('DJI Matrice 30', 'DJI Matrice 30T'):
        _, wl = _ent_files(name)
        assert 'startActionGroup' not in wl, name
        assert _tags(wl, 'actionActuatorFunc') == ['gimbalRotate', 'takePhoto'], name
        assert _tags(wl, 'actionTriggerType') == ['multipleTiming'], name
        assert _tags(wl, 'actionGroupEndIndex') == [str(len(WPS) - 1)], name
        assert _tags(wl, 'gimbalYawRotateEnable') == ['1'], name
        assert 'actionGroup' not in wl.rsplit('<Placemark>', 1)[1], name
        # The photo interval is the camera's, as the other drones write it.
        assert float(_tags(wl, 'actionTriggerParam')[0]) > 0
    # Distance Interval Shot keeps its continuous shooting (no Pilot 2 sample
    # yet), without the start actions.
    _, wl = _ent_files('DJI Matrice 30', shoot_type='distance')
    assert 'startContinuousShooting' in wl and 'startActionGroup' not in wl
    # The other drones keep the time lapse and the start actions.
    for name in ('DJI Matrice 4E', 'DJI Mavic 3E', 'DJI Matrice 3D'):
        _, wl = _ent_files(name)
        assert 'startActionGroup' in wl and 'startTimeLapse' in wl, name


def test_matrice_30_waypoint_photos_have_no_focus():
    """Pilot 2 saves Matrice 30 and 30T waypoint missions without a focus
    before each photo (RC Plus 2, 2026-12-17)."""
    for name in ('DJI Matrice 30', 'DJI Matrice 30T'):
        _, wl = _ent_files(name, enterprise_mode='waypoint', capture_mode='full')
        funcs = _tags(wl, 'actionActuatorFunc')
        assert funcs.count('takePhoto') == len(WPS) and 'focus' not in funcs, name


def test_consumer_ignores_enterprise_fields():
    # A consumer drone with enterprise fields set still emits the waypoint format.
    drone = registry.get('DJI Mini 4 Pro')
    path = _write(drone, _ent_spec())   # has polygon/overlaps, but consumer drone
    with zipfile.ZipFile(path) as z:
        tpl = z.read('wpmz/template.kml').decode('utf-8')
    assert 'http://www.uav.com/wpmz/1.0.2' in tpl
    assert '<wpml:templateType>waypoint</wpml:templateType>' in tpl


if __name__ == '__main__':
    fns = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f'PASS  {fn.__name__}')
        except AssertionError as exc:
            failed += 1
            print(f'FAIL  {fn.__name__}: {exc}')
    print(f'\n{len(fns) - failed}/{len(fns)} passed')
    sys.exit(1 if failed else 0)
