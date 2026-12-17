"""
Validation tests for the drone hardware registry (hardware/drones.json).

Pure Python, no QGIS needed. Run with pytest, or directly:
    python tests/test_hardware_registry.py
"""

import math
import os
import sys

# Make the plugin root importable so `hardware` resolves as a top-level package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hardware import registry  # noqa: E402
from hardware.models import Drone, Camera  # noqa: E402

VALID_CATEGORIES = ('consumer', 'enterprise')


def test_registry_loads_drones():
    assert registry.names(), 'registry has no drones'
    for name in registry.names():
        assert isinstance(registry.get(name), Drone)


def test_every_drone_is_complete_and_valid():
    for d in registry.all_drones():
        assert d.name and isinstance(d.name, str)
        assert d.category in VALID_CATEGORIES, f'{d.name}: bad category {d.category}'
        assert d.app, f'{d.name}: missing app'
        assert d.info, f'{d.name}: missing info'
        assert isinstance(d.drone_enum, int)
        assert isinstance(d.drone_sub_enum, int)
        assert d.min_speed_ms > 0, f'{d.name}: min_speed_ms must be positive'
        assert d.max_speed_ms >= d.min_speed_ms, f'{d.name}: max < min speed'
        assert d.battery_time_min > 0, f'{d.name}: battery_time_min must be positive'
        c = d.camera
        assert isinstance(c, Camera)
        for field, val in (
            ('sensor_width_mm', c.sensor_width_mm),
            ('sensor_height_mm', c.sensor_height_mm),
            ('focal_length_mm', c.focal_length_mm),
        ):
            assert val > 0, f'{d.name}: camera.{field} must be positive'
        assert c.image_width_px > 0 and c.image_height_px > 0
        assert c.min_shoot_interval_s > 0, f'{d.name}: min_shoot_interval_s must be positive'


def test_names_are_unique():
    names = registry.names()
    assert len(names) == len(set(names))


def test_known_enum_values_are_stable():
    # Locks the DJI enum values so a bad edit to drones.json is caught.
    assert registry.get('DJI Mini 3 Pro').drone_enum == 97
    assert registry.get('DJI Mini 4 Pro').drone_enum == 68
    assert registry.get('DJI Mini 5 Pro').drone_enum == 68


def test_grid_specs_shape():
    d = registry.get('DJI Mini 4 Pro')
    specs = d.grid_specs()
    assert set(specs) == {'focal_length_mm', 'sensor_width_mm'}
    assert specs['focal_length_mm'] == d.camera.focal_length_mm
    assert specs['sensor_width_mm'] == d.camera.sensor_width_mm


def test_camera_math_matches_legacy_formulas():
    # Reproduces the pre-refactor GSD / footprint formulas exactly.
    c = registry.get('DJI Mini 4 Pro').camera
    alt = 100.0
    expected_gsd = (alt * c.sensor_width_mm * 100.0) / (c.focal_length_mm * c.image_width_px)
    assert math.isclose(c.gsd_cm_per_px(alt), expected_gsd, rel_tol=1e-9)
    assert math.isclose(c.footprint_across(alt), alt * c.sensor_width_mm / c.focal_length_mm)
    assert math.isclose(c.footprint_along(alt), alt * c.sensor_height_mm / c.focal_length_mm)


def test_speed_range():
    assert registry.get('DJI Mini 4 Pro').speed_range() == (1.0, 12.0)
    assert registry.get('DJI Mini 5 Pro').speed_range() == (1.0, 15.0)


def test_ui_lists_only_available_drones():
    # The enterprise drones are offered now that their Pilot 2 codes are
    # confirmed from native missions.
    for name in ('DJI Matrice 4E', 'DJI Matrice 4T', 'DJI Mavic 3 Multispectral'):
        assert name in registry.names()
    # Every name offered in the UI is an available drone.
    assert all(registry.get(n).available for n in registry.names())


def test_mini_3_pro_is_withdrawn():
    # DJI Fly on the Mini 3 Pro has no waypoint missions (issue #49). Its
    # engine profile stays registered but the plugin no longer offers it.
    assert registry.has('DJI Mini 3 Pro')
    assert 'DJI Mini 3 Pro' not in registry.names()
    assert 'waypoint' in registry.withdrawn_reason('DJI Mini 3 Pro')
    assert registry.withdrawn_reason('DJI Mini 4 Pro') is None
    assert not any(registry.withdrawn_reason(name) for name in registry.names())


def test_new_consumer_drones_use_the_shared_mini_enum():
    # Air 3 / Air 3S / Mavic 4 Pro ship selectable, on the assumption that DJI
    # Fly uses a shared consumer enum (68, the value verified on both the Mini 4
    # Pro and Mini 5 Pro). Field reports may prove a model needs its own enum; if
    # one is changed away from the shared value, update this test.
    shared = registry.get('DJI Mini 4 Pro').drone_enum
    assert registry.get('DJI Mini 5 Pro').drone_enum == shared     # the basis (68)
    for name in ('DJI Air 3', 'DJI Air 3S', 'DJI Mavic 4 Pro', 'DJI Mavic 3 Classic', 'DJI Mavic 3 Pro',
                 'DJI Lito X1'):
        assert registry.has(name), f'{name} should be registered'
        d = registry.get(name)
        assert d.available is True, f'{name} should be selectable'
        assert name in registry.names()
        assert d.drone_enum == shared, (
            f'{name} ships with the shared consumer enum ({shared}); update this '
            f'test if a field report forces a model-specific value')


def test_every_drone_maps_to_a_website_drone_code():
    # The website sync (flypath_sync.py) pushes/pulls missions by the website's
    # own drone code, and the shared engine plans by the same code, so every
    # drone (enterprise too) needs one.
    for d in registry.all_drones():
        assert d.website_code, f'{d.name}: missing website_code'
        assert registry.name_for_website_code(d.website_code) == d.name


def test_multi_sensor_enterprise_drones():
    m4t = registry.get('DJI Matrice 4T')
    assert m4t.category == 'enterprise'
    assert [s.name for s in m4t.available_sensors()] == ['Wide', 'IR', 'Wide + IR']
    assert m4t.camera is m4t.sensors[0]
    ir = m4t.sensor_by_name('IR')
    assert (ir.image_format, ir.payload_enum, ir.payload_sub_enum) == ('ir', 89, 2)
    # Pilot 2 lays a route out by the payload sub code: Wide must say 0, or a
    # rebuild in Pilot 2 uses the thermal footprint.
    wide = m4t.sensor_by_name('Wide')
    assert (wide.image_format, wide.payload_enum, wide.payload_sub_enum) == ('visable', 89, 0)
    assert m4t.sensor_by_name('Wide + IR').payload_sub_enum == 2
    assert ir.max_speed_ms == 7.2
    # The engine plans each sensor by its own profile code.
    assert m4t.profile_code('IR') == 'matrice4t-ir'
    assert m4t.profile_code() == 'matrice4t-wide'
    # A single-camera drone plans by the drone's own code.
    m4e = registry.get('DJI Matrice 4E')
    assert m4e.available_sensors() == (m4e.camera,)
    assert m4e.profile_code() == m4e.website_code == 'matrice4e'
    assert registry.get('DJI Mini 4 Pro').profile_code() == 'mini4pro'


def test_matrice_4d_and_4td_codes_follow_pilot2():
    # Checked in DJI Pilot 2 on an RC Plus 2: the 4D keeps drone sub code 0,
    # Pilot 2 writes 1 for the 4TD, and a 4TD Wide route must say payload
    # sub code 0 or a rebuild uses the thermal footprint (as on the 4T).
    m4d = registry.get('DJI Matrice 4D')
    assert (m4d.drone_enum, m4d.drone_sub_enum, m4d.camera.payload_enum,
            m4d.camera.payload_sub_enum) == (100, 0, 98, 0)
    assert m4d.profile_code() == 'matrice4d'
    m4td = registry.get('DJI Matrice 4TD')
    assert (m4td.drone_enum, m4td.drone_sub_enum) == (100, 1)
    assert [s.name for s in m4td.available_sensors()] == ['Wide', 'IR', 'Wide + IR']
    subs = {s.name: (s.image_format, s.payload_enum, s.payload_sub_enum) for s in m4td.sensors}
    assert subs == {'Wide': ('visable', 99, 0), 'IR': ('ir', 99, 2), 'Wide + IR': ('visable,ir', 99, 2)}
    # The 4TD Wide camera is the 4T's: Pilot 2 maps with 12 MP photos.
    wide, m4t_wide = m4td.sensor_by_name('Wide'), registry.get('DJI Matrice 4T').sensor_by_name('Wide')
    for field in ('sensor_width_mm', 'sensor_height_mm', 'focal_length_mm', 'image_width_px', 'image_height_px'):
        assert getattr(wide, field) == getattr(m4t_wide, field), field
    assert m4td.profile_code('IR') == 'matrice4td-ir'


def test_website_codes_are_unique_and_match_the_live_site():
    codes = [d.website_code for d in registry.all_drones() if d.website_code]
    assert len(codes) == len(set(codes)), 'website codes must be unique'
    # The slugs seeded on flypath.io; a rename there needs a matching edit here.
    assert registry.get('DJI Mini 4 Pro').website_code == 'mini4pro'
    assert registry.get('DJI Mavic 3 Classic').website_code == 'mavic3classic'
    assert registry.get('DJI Mavic 3 Pro').website_code == 'mavic3pro'
    assert registry.name_for_website_code('not-a-real-drone') is None


def test_has_and_missing():
    assert registry.has('DJI Mini 4 Pro')
    assert not registry.has('Nonexistent Drone')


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


def test_mavic_3_and_matrice_3_and_30_gsd_follow_pilot2():
    # GSD at 100 m that DJI Pilot 2 showed on an RC Plus 2 (2026-12-15).
    expected = {
        ('DJI Mavic 3E', None): 2.69, ('DJI Matrice 3D', None): 2.69,
        ('DJI Mavic 3 Multispectral', 'RGB'): 2.69,
        ('DJI Mavic 3 Multispectral', 'RGB + Multispectral'): 4.62,
        ('DJI Mavic 3T', 'Wide'): 3.52, ('DJI Matrice 3TD', 'Wide'): 3.52,
        ('DJI Matrice 30', None): 3.56, ('DJI Matrice 30T', 'Wide'): 3.56,
    }
    for (name, sensor), gsd in expected.items():
        drone = registry.get(name)
        camera = drone.sensor_by_name(sensor) if sensor else drone.camera
        assert round(camera.gsd_cm_per_px(100), 2) == gsd, (name, sensor)
    assert registry.get('DJI Mavic 3 Multispectral').drone_sub_enum == 2


def test_released_enterprise_drones():
    enterprise = [name for name in registry.names() if registry.get(name).category == 'enterprise']
    assert [name for name in enterprise if not registry.coming_soon(name)] == [
        'DJI Matrice 4E', 'DJI Matrice 4T', 'DJI Matrice 4D', 'DJI Matrice 4TD',
        'DJI Mavic 3E', 'DJI Mavic 3T', 'DJI Mavic 3 Multispectral',
        'DJI Matrice 3D', 'DJI Matrice 3TD', 'DJI Matrice 30', 'DJI Matrice 30T']
    assert not any(registry.coming_soon(name) for name in enterprise)
    # Consumer drones are all released; unknown names are not "coming soon".
    assert not any(registry.coming_soon(name) for name in registry.names()
                   if registry.get(name).category == 'consumer')
    assert not registry.coming_soon('No such drone')


def test_mavic_3t_thermal_sensors_write_payload_sub_2():
    # DJI Pilot 2 wrote 67 / 2 for IR and for Wide + IR (RC Plus 2, 2026-12-16);
    # with sub 0 it selected the Wide camera only.
    m3t = registry.get('DJI Mavic 3T')
    subs = {s.name: (s.image_format, s.payload_enum, s.payload_sub_enum) for s in m3t.sensors}
    assert subs == {'Wide': ('visable', 67, 0), 'IR': ('ir', 67, 2), 'Wide + IR': ('visable,ir', 67, 2)}


def test_waypoint_routes_offer_wide_ir_where_pilot2_does():
    # DJI Pilot 2 Waypoint routes take Wide and IR together on the Matrice 4T,
    # 4TD, 3TD and 30T (RC Plus 2, 2026-12-17), but one camera on the Mavic 3T
    # (2026-12-16). RGB + Multispectral is a mapping-route option only.
    for name in ('DJI Matrice 4T', 'DJI Matrice 4TD', 'DJI Matrice 3TD', 'DJI Matrice 30T'):
        drone = registry.get(name)
        for waypoint in (False, True):
            assert [s.name for s in drone.available_sensors(waypoint=waypoint)] == [
                'Wide', 'IR', 'Wide + IR'], name
    m3t = registry.get('DJI Mavic 3T')
    assert [s.name for s in m3t.available_sensors()] == ['Wide', 'IR', 'Wide + IR']
    assert [s.name for s in m3t.available_sensors(waypoint=True)] == ['Wide', 'IR']
    m3m = registry.get('DJI Mavic 3 Multispectral')
    assert [s.name for s in m3m.available_sensors()] == ['RGB', 'RGB + Multispectral']
    assert m3m.available_sensors(waypoint=True) == (m3m.camera,)
    assert m3m.camera.name == 'RGB'
    m4e = registry.get('DJI Matrice 4E')
    assert m4e.available_sensors(waypoint=True) == (m4e.camera,)


def test_drones_carry_their_pilot2_waypoint_motion():
    # DJI Pilot 2 times Matrice 30 and 30T waypoint legs at 2.0 m/s2 with a
    # 1.31 s stop and at least 7.98 s per photo point, and Matrice 4D and 4TD
    # legs at 2.56 m/s2, 1.59 s and 6.98 s (RC Plus 2, 2026-12-17); the others
    # keep 3.8 m/s2, 1.7 s and 5.85 s.
    for name in ('DJI Matrice 30', 'DJI Matrice 30T'):
        assert registry.get(name).waypoint_motion == (2.0, 1.31, 7.98), name
    for name in ('DJI Matrice 4D', 'DJI Matrice 4TD'):
        assert registry.get(name).waypoint_motion == (2.56, 1.59, 6.98), name
    for name in ('DJI Matrice 4E', 'DJI Matrice 4T', 'DJI Mavic 3E', 'DJI Matrice 3D', 'DJI Mini 4 Pro'):
        assert registry.get(name).waypoint_motion == (3.8, 1.7, 5.85), name
