"""
hardware/registry.py
--------------------
Single source of truth for the drones FlyPath supports.

Loads hardware/drones.json once at import, validates every entry, and exposes
lookups. Both the UI (flypath_dialog.py) and the WPML writer read drone data
from here, so a drone is defined in exactly one place.

Bad or incomplete data raises at load time (surfaced by tests/CI), never
silently at the user's runtime.
"""

import json

from .models import Camera, Drone
try:
    from ..flypath_engine.flight_accounting import waypoint_motion
    from ..flypath_engine.profiles import load_drone_profiles
except ImportError:  # standalone tests import hardware as a top-level package
    from flypath_engine.flight_accounting import waypoint_motion
    from flypath_engine.profiles import load_drone_profiles

_VALID_CATEGORIES = ('consumer', 'enterprise')
_REQUIRED_AIRCRAFT = ('drone_enum', 'drone_sub_enum', 'max_speed_ms',
                      'battery_time_min', 'battery_safe_min')
_REQUIRED_CAMERA = ('sensor_width_mm', 'sensor_height_mm', 'focal_length_mm',
                    'image_width_px', 'image_height_px')


def _require(name, section, data, keys):
    missing = [k for k in keys if k not in data]
    if missing:
        raise ValueError(
            f'Drone "{name}": missing {section} field(s): {", ".join(missing)}')


def _build(name, entry):
    """Validate a raw JSON entry and build a Drone, or raise ValueError."""
    category = entry.get('category')
    if category not in _VALID_CATEGORIES:
        raise ValueError(
            f'Drone "{name}": category must be one of {_VALID_CATEGORIES}, '
            f'got {category!r}')
    for key in ('app', 'info'):
        if not entry.get(key):
            raise ValueError(f'Drone "{name}": missing field "{key}"')

    aircraft = entry.get('aircraft', {})
    cam = entry.get('camera', {})
    _require(name, 'aircraft', aircraft, _REQUIRED_AIRCRAFT)
    _require(name, 'camera', cam, _REQUIRED_CAMERA)

    min_speed = float(aircraft.get('min_speed_ms', 1.0))
    max_speed = float(aircraft['max_speed_ms'])
    if min_speed <= 0 or max_speed < min_speed:
        raise ValueError(
            f'Drone "{name}": need 0 < min_speed_ms <= max_speed_ms '
            f'(got min={min_speed}, max={max_speed})')

    camera = _camera(cam)
    # Multi-sensor drones list each capture option; the first is the default
    # camera, so `camera` always matches sensors[0].
    raw_sensors = entry.get('sensors', ())
    for index, raw in enumerate(raw_sensors):
        _require(name, f'sensors[{index}]', raw, _REQUIRED_CAMERA + ('name', 'code'))
    sensors = tuple(_camera(s) for s in raw_sensors)
    if sensors:
        camera = sensors[0]
    return Drone(
        name=name,
        category=category,
        app=entry['app'],
        drone_enum=int(aircraft['drone_enum']),
        drone_sub_enum=int(aircraft['drone_sub_enum']),
        min_speed_ms=min_speed,
        max_speed_ms=max_speed,
        battery_time_min=int(aircraft['battery_time_min']),
        battery_safe_min=int(aircraft['battery_safe_min']),
        camera=camera,
        info=entry['info'],
        verified=entry.get('verified', ''),
        available=bool(entry.get('available', True)),
        signal_range_km=(float(aircraft['signal_range_km'])
                         if 'signal_range_km' in aircraft else None),
        website_code=entry.get('website_code') or None,
        sensors=sensors,
        waypoint_motion=waypoint_motion(aircraft),
    )


def _camera(cam):
    """One Camera (or sensor) from its raw JSON fields."""
    return Camera(
        sensor_width_mm=float(cam['sensor_width_mm']),
        sensor_height_mm=float(cam['sensor_height_mm']),
        focal_length_mm=float(cam['focal_length_mm']),
        image_width_px=int(cam['image_width_px']),
        image_height_px=int(cam['image_height_px']),
        min_shoot_interval_s=float(cam.get('min_shoot_interval_s', 2.0)),
        payload_enum=int(cam.get('payload_enum', 0)),
        payload_sub_enum=int(cam.get('payload_sub_enum', 0)),
        payload_position_index=int(cam.get('payload_position_index', 0)),
        name=cam.get('name', 'Wide'),
        max_speed_ms=(float(cam['max_speed_ms']) if 'max_speed_ms' in cam else None),
        image_format=cam.get('image_format', 'visable'),
        code=cam.get('code') or None,
    )


def _load(path=None):
    if path:
        with open(path, encoding='utf-8') as fh:
            raw = json.load(fh)
    else:
        raw = load_drone_profiles()
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f'{path}: expected a non-empty object of drones.')
    return {name: _build(name, entry) for name, entry in raw.items()}


# Loaded once at import. JSON preserves insertion order, so names() keeps the
# drop-down order defined in drones.json.
_DRONES = _load()


# Drones the engine still has a profile for but this plugin no longer offers,
# with the reason shown when a website mission asks for one. Their profiles
# stay in the engine, so saved results and the website are unaffected.
WITHDRAWN = {
    # No Waypoint flight in DJI Fly on this drone (issue #49).
    'DJI Mini 3 Pro': 'DJI Fly on the Mini 3 Pro has no waypoint missions',
}


def names():
    """Names of drones offered in the UI, in display order.

    Excludes drones flagged available=false (kept in the registry but not shown
    to users yet) and withdrawn ones. Use all_drones()/get() to reach every
    registered drone."""
    return [name for name, d in _DRONES.items() if d.available and name not in WITHDRAWN]


def withdrawn_reason(name):
    """Why this plugin no longer offers a drone, or None if it still does."""
    return WITHDRAWN.get(name)


# Enterprise drones released in this plugin version. The others are listed
# as Coming soon and cannot be chosen; their profiles stay in the engine. The
# Matrice 3TD and 30T wait for the payload codes DJI Pilot 2 uses for their IR
# camera: written with sub 0, Pilot 2 lays their IR routes out as Wide.
RELEASED_ENTERPRISE = ('DJI Matrice 4E', 'DJI Matrice 4T', 'DJI Matrice 4D', 'DJI Matrice 4TD',
                       'DJI Mavic 3E', 'DJI Mavic 3T', 'DJI Mavic 3 Multispectral',
                       'DJI Matrice 3D', 'DJI Matrice 30')


def coming_soon(name):
    """True for an offered enterprise drone not released in this version."""
    return (name in _DRONES and _DRONES[name].category == 'enterprise'
            and name not in RELEASED_ENTERPRISE)


def has(name):
    """True if a drone by this name is registered (available or not)."""
    return name in _DRONES


def get(name):
    """Return the Drone for this name; raises KeyError if unknown."""
    return _DRONES[name]


def all_drones():
    """All Drone objects."""
    return list(_DRONES.values())


def name_for_website_code(code):
    """The drone name for a flypath.io drone code, or None if this plugin does
    not support that drone (used when pulling a mission from the website)."""
    for name, drone in _DRONES.items():
        if drone.website_code and drone.website_code == code:
            return name
    return None
