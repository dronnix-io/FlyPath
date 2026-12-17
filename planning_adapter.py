"""Thin QGIS-plugin adapter for the versioned shared planning contract."""

import math
import re

from .flypath_engine.planning import (
    DIRECTION_CONVENTION, PlanningError as _PlanningError, plan_2d, waypoint_limit_cap,
)
from .flypath_engine.precision import CANONICAL_CONTRACT_VERSION as CONTRACT_VERSION
from .flypath_engine.oblique import plan_oblique
from .flypath_engine.orbit import plan_orbit
from .flypath_engine.panorama import AUTO_SPACING_PER_ALTITUDE, plan_panorama
from .flypath_engine.corridor import plan_corridor, corridor_sample_points as _corridor_sample_points
from .flypath_engine.enterprise import (
    DIRECTION_CONVENTION as DJI_DIRECTION_CONVENTION, plan_enterprise_area, plan_enterprise_oblique,
    plan_enterprise_strip,
)
from .flypath_engine.profiles import PROFILE_VERSION, drone_profile, load_drone_profiles
from .flypath_engine.flight_accounting import REPLAY_ENGINE_VERSIONS
from .terrain import heights_above_takeoff


PlanningError = _PlanningError
# Saved Fast oblique results use their original engine geometry during validation.
SUPPORTED_ENGINE_VERSIONS = ('0.4.0', '1.0.0', '1.1.0', '1.2.0', '1.3.0', '1.4.0', '1.4.1', '2.0.0',
                             '2.1.0', '2.2.0', '2.3.0', '2.4.0', '2.4.1', '2.5.0', '2.5.1')
CONTRACT_2_ENGINE_VERSIONS = ('2.0.0', '2.1.0', '2.2.0', '2.3.0', '2.4.0', '2.4.1', '2.5.0', '2.5.1')   # the releases that plan contract 2
SUPPORTED_CONTRACT_VERSIONS = (1, CONTRACT_VERSION)
ORBIT_MIN_ENGINE_VERSION = (1, 2, 0)   # the first engine release with plan_orbit
ORBIT_RINGS_MIN_ENGINE_VERSION = (1, 3, 0)
OBLIQUE_MIN_ENGINE_VERSION = (1, 4, 0)   # the first engine release with plan_oblique
PANORAMA_MIN_ENGINE_VERSION = (2, 1, 0)  # the first engine release with plan_panorama
CORRIDOR_MIN_ENGINE_VERSION = (2, 3, 0)
# Area panoramas: the engine's default point spacing, as a multiple of the altitude.
PANORAMA_AUTO_SPACING_PER_ALTITUDE = AUTO_SPACING_PER_ALTITUDE


def _orbit_capable(version, minimum=ORBIT_MIN_ENGINE_VERSION):
    """True for an explicitly supported Orbit release at or above minimum."""
    return (isinstance(version, str)
            and version in SUPPORTED_ENGINE_VERSIONS
            and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version) is not None
            and tuple(int(part) for part in version.split('.')) >= minimum)


FINISH_ACTIONS = {
    'Return to Home': 'return_to_home',
    'Hover in place': 'hover',
    'Land at last waypoint': 'land',
}
WEBSITE_FINISH_ACTIONS = {
    'goHome': 'return_to_home', 'noAction': 'hover', 'autoLand': 'land',
}


def build_request(*, survey_area, drone_profile_id, altitude_m, speed_m_s,
                  side_overlap_ratio, margin_m, automatic_direction,
                  direction_deg, capture_mode, front_overlap_ratio,
                  turn_style, finish_action, split_enabled,
                  requested_flights, max_waypoints_per_flight,
                  cross_hatch=False, reverse_route=False, locations=None):
    """Translate current plugin controls into one engine request."""
    capture = {'mode': 'full_auto' if capture_mode == 'full' else 'semi_auto'}
    if capture['mode'] == 'full_auto':
        capture['front_overlap_ratio'] = front_overlap_ratio
    request = {
        'contract_version': CONTRACT_VERSION,
        'operation': 'plan_2d',
        'mapping_style': '2d',
        'survey_area': survey_area,
        'drone_profile_id': drone_profile_id,
        'profile_version': PROFILE_VERSION,
        'altitude_m': altitude_m,
        'speed_m_s': speed_m_s,
        'side_overlap_ratio': side_overlap_ratio,
        'margin_m': margin_m,
        'direction': {
            'mode': 'automatic' if automatic_direction else 'manual',
            'convention': DIRECTION_CONVENTION,
            'value_deg': direction_deg,
        },
        'capture': capture,
        'turn_style': turn_style,
        'finish_action': FINISH_ACTIONS[finish_action],
        'split': {
            'enabled': bool(split_enabled),
            'requested_flights': requested_flights,
            'max_waypoints_per_flight': max_waypoints_per_flight,
        },
        'cross_hatch': bool(cross_hatch),
        'reverse_route': bool(reverse_route),
        'terrain_follow': False,
    }
    if locations is not None:
        request['locations'] = locations
    return request


def dji_direction(direction_deg):
    """FlyPath's direction (counter-clockwise from north) as the whole-degree
    clockwise bearing DJI Pilot 2 uses for the same lines."""
    return int(math.floor((-float(direction_deg)) % 360 + 0.5)) % 360


def flypath_direction(dji_direction_deg):
    """A DJI Pilot 2 bearing as FlyPath's counter-clockwise direction (0..179)."""
    return float((-int(dji_direction_deg)) % 180)


def build_enterprise_area_request(*, exterior, drone_profile_id, altitude_m, speed_m_s,
                                  side_overlap_ratio, front_overlap_ratio, margin_m,
                                  automatic_direction, direction_deg, shoot_type,
                                  finish_action, reverse_route=False):
    """An enterprise System 2D request for the engine's DJI Pilot 2 rules.

    `exterior` is the survey polygon's outer ring as (lon, lat) pairs: a Pilot 2
    area route carries one polygon without holes, the same one written to the
    KMZ. `direction_deg` is FlyPath's direction; it is sent as Pilot 2's."""
    direction = {'mode': 'automatic' if automatic_direction else 'manual',
                 'convention': DJI_DIRECTION_CONVENTION}
    if not automatic_direction:
        direction['value_deg'] = dji_direction(direction_deg)
    return {
        'contract_version': CONTRACT_VERSION,
        'operation': 'plan_enterprise_area',
        'mapping_style': '2d',
        'survey_area': {'exterior': [{'latitude_deg': lat, 'longitude_deg': lon}
                                     for lon, lat in exterior]},
        'drone_profile_id': drone_profile_id,
        'profile_version': PROFILE_VERSION,
        'altitude_m': altitude_m,
        'speed_m_s': speed_m_s,
        'side_overlap_ratio': side_overlap_ratio,
        'margin_m': margin_m,
        'direction': direction,
        'capture': {'mode': 'dji_interval', 'shoot_type': shoot_type,
                    'front_overlap_ratio': front_overlap_ratio},
        'finish_action': FINISH_ACTIONS[finish_action],
        'reverse_route': bool(reverse_route),
    }


def build_corridor_request(*, centre_line, width_m, break_indices,
                           drone_profile_id, altitude_m, speed_m_s,
                           side_overlap_ratio, capture_mode, front_overlap_ratio,
                           turn_style, finish_action, split_enabled,
                           requested_flights, max_waypoints_per_flight,
                           reverse_route, locations=None):
    """Translate the plugin's full-width corridor controls to contract 2."""
    capture = {'mode': 'full_auto' if capture_mode == 'full' else 'semi_auto'}
    if capture['mode'] == 'full_auto':
        capture['front_overlap_ratio'] = front_overlap_ratio
    request = {
        'contract_version': CONTRACT_VERSION,
        'operation': 'plan_corridor',
        'mapping_style': 'corridor',
        'centre_line': centre_line,
        'width_m': width_m,
        'break_indices': break_indices,
        'drone_profile_id': drone_profile_id,
        'profile_version': PROFILE_VERSION,
        'altitude_m': altitude_m,
        'speed_m_s': speed_m_s,
        'side_overlap_ratio': side_overlap_ratio,
        'capture': capture,
        'turn_style': turn_style,
        'finish_action': FINISH_ACTIONS[finish_action],
        'split': {
            'enabled': bool(split_enabled),
            'requested_flights': requested_flights,
            'max_waypoints_per_flight': max_waypoints_per_flight,
        },
        'reverse_route': bool(reverse_route),
    }
    if locations is not None:
        request['locations'] = locations
    return request


def build_orbit_request(*, centre, drone_profile_id, clockwise, speed_m_s, capture_mode,
                        side_overlap_ratio, finish_action, max_waypoints_per_flight,
                        radius_m=None, altitude_m=None, gimbal_pitch_deg=None, rings=None,
                        split_enabled=False, requested_flights=1):
    """Translate the orbit controls into one engine request.

    `centre` is (lon, lat) in WGS84. Give one ring as radius, altitude and pitch,
    or `rings` as (radius_m, altitude_m, gimbal_pitch_deg) tuples flown in order.
    A single ring always uses the single-ring request, so its result stays the
    one flypath.io and earlier plugins verify. Full auto sets the photo spacing
    from the side overlap; semi auto follows speed and the photo interval.
    Splitting divides the rings into flights (engine 1.3.0 and newer)."""
    capture = {'mode': 'full_auto' if capture_mode == 'full' else 'semi_auto'}
    if capture['mode'] == 'full_auto':
        capture['side_overlap_ratio'] = side_overlap_ratio
    if rings is not None and len(rings) == 1:
        (radius_m, altitude_m, gimbal_pitch_deg), rings = rings[0], None
    shape = ({'rings': [{'radius_m': radius, 'altitude_m': altitude, 'gimbal_pitch_deg': pitch}
                        for radius, altitude, pitch in rings]}
             if rings is not None else
             {'radius_m': radius_m, 'altitude_m': altitude_m, 'gimbal_pitch_deg': gimbal_pitch_deg})
    return {
        'contract_version': CONTRACT_VERSION,
        'operation': 'plan_orbit',
        'mapping_style': 'orbit',
        'drone_profile_id': drone_profile_id,
        'profile_version': PROFILE_VERSION,
        'centre': {'latitude_deg': centre[1], 'longitude_deg': centre[0]},
        **shape,
        'direction': 'clockwise' if clockwise else 'counterclockwise',
        'speed_m_s': speed_m_s,
        'capture': capture,
        'finish_action': FINISH_ACTIONS[finish_action],
        'split': ({'enabled': True, 'requested_flights': requested_flights,
                   'max_waypoints_per_flight': max_waypoints_per_flight} if split_enabled else
                  {'enabled': False, 'max_waypoints_per_flight': max_waypoints_per_flight}),
        'terrain_follow': False,
    }


def build_oblique_request(*, gimbal_pitch_deg, include_nadir, pattern='fast', combine_passes=False,
                          **controls):
    """Translate the oblique controls into one engine request.

    The survey, overlap, direction, capture, path and split controls are the 2D
    ones; the pattern, camera pitch and optional nadir pass are oblique's own.
    'full' flies four oblique passes, one facing each side; 'fast' flies two
    crossing grids facing along their lines. The nadir pass comes first when
    included. Reverse route flies each pass from its other end. Cross-hatch
    and per-flight locations do not apply. Each pass flies as its own
    flights unless `combine_passes`, when flights carry whole passes as long
    as a battery and the waypoint limit last (sent only when on)."""
    request = build_request(**controls)
    request.pop('cross_hatch')
    locations = request.get('locations')
    if isinstance(locations, dict) and 'per_flight' in locations:
        request.pop('locations')
    request.update(operation='plan_oblique', mapping_style='oblique',
                   gimbal_pitch_deg=gimbal_pitch_deg, include_nadir=bool(include_nadir),
                   pattern=pattern)
    if combine_passes:
        request['split']['combine_passes'] = True
    return request


def build_panorama_request(*, drone_profile_id, altitude_m, speed_m_s, overlap_ratio,
                           include_nadir, finish_action, max_waypoints_per_flight=200,
                           points=None, survey_area=None, point_spacing_m=None,
                           turn_style='curved'):
    """Translate the panorama controls into one engine request.

    Give `points` as (lon, lat) in WGS84, flown in order, or a `survey_area`
    for the engine to place points over, `point_spacing_m` apart (None for
    its default, the altitude). Every photo has its own waypoint,
    so the capture mode is always full automatic; the overlap applies around
    each camera row and between rows. Flights are cut between panoramas to
    fit the waypoint limit and one battery. `turn_style` is the Flight Path,
    'curved' or 'straight'."""
    if survey_area is not None:
        place = {'survey_area': survey_area}
        if point_spacing_m is not None:
            place['point_spacing_m'] = point_spacing_m
    else:
        place = {'points': [{'latitude_deg': lat, 'longitude_deg': lon} for lon, lat in points]}
    return {
        'contract_version': CONTRACT_VERSION,
        'operation': 'plan_panorama',
        'mapping_style': 'panorama',
        'drone_profile_id': drone_profile_id,
        'profile_version': PROFILE_VERSION,
        **place,
        'altitude_m': altitude_m,
        'speed_m_s': speed_m_s,
        'capture': {'mode': 'full_auto', 'overlap_ratio': overlap_ratio},
        'include_nadir': bool(include_nadir),
        'finish_action': FINISH_ACTIONS[finish_action],
        'split': {'max_waypoints_per_flight': max_waypoints_per_flight},
        'turn_style': turn_style,
        'terrain_follow': False,
    }


def build_enterprise_oblique_request(*, gimbal_pitch_deg, **area):
    """An enterprise System Smart Oblique request: the System area request with
    the oblique gimbal pitch (negative degrees)."""
    request = build_enterprise_area_request(**area)
    request['operation'] = 'plan_enterprise_oblique'
    request['gimbal_pitch_deg'] = float(gimbal_pitch_deg)
    return request


def build_enterprise_strip_request(*, centre_line, drone_profile_id, altitude_m, speed_m_s,
                                   side_overlap_ratio, front_overlap_ratio, extend_m,
                                   shoot_type, finish_action):
    """An enterprise System corridor request for the engine's DJI Pilot 2
    linear-route rules. `centre_line` is (lon, lat) pairs; `extend_m` is the
    corridor half-width, covered on each side of the line."""
    return {
        'contract_version': CONTRACT_VERSION,
        'operation': 'plan_enterprise_strip',
        'mapping_style': 'corridor',
        'centre_line': [{'latitude_deg': lat, 'longitude_deg': lon} for lon, lat in centre_line],
        'left_extend_m': extend_m,
        'right_extend_m': extend_m,
        'drone_profile_id': drone_profile_id,
        'profile_version': PROFILE_VERSION,
        'altitude_m': altitude_m,
        'speed_m_s': speed_m_s,
        'side_overlap_ratio': side_overlap_ratio,
        'capture': {'mode': 'dji_interval', 'shoot_type': shoot_type,
                    'front_overlap_ratio': front_overlap_ratio},
        'finish_action': FINISH_ACTIONS[finish_action],
    }


def plan(request, *, engine_version=None):
    """Run the bundled engine; consumers validate the returned result once.
    `engine_version` replays a saved result with that engine's rules."""
    if request.get('operation') == 'plan_orbit':
        return plan_orbit(request, engine_version=engine_version)
    if request.get('operation') == 'plan_panorama':
        return plan_panorama(request, engine_version=engine_version)
    if request.get('operation') == 'plan_oblique':
        return plan_oblique(request, engine_version=engine_version)
    if request.get('operation') == 'plan_corridor':
        return plan_corridor(request, engine_version=engine_version)
    if request.get('operation') == 'plan_enterprise_area':
        return plan_enterprise_area(request)
    if request.get('operation') == 'plan_enterprise_strip':
        return plan_enterprise_strip(request)
    if request.get('operation') == 'plan_enterprise_oblique':
        return plan_enterprise_oblique(request)
    return plan_2d(request, engine_version=engine_version)


def corridor_sample_points(request):
    """Expose the engine's deterministic terrain lookup positions to QGIS."""
    return _corridor_sample_points(request)


def corridor_flights_with_heights(request, result, *, takeoff_reference='per_flight'):
    """Prepare export heights from saved elevations without sampling terrain again."""
    rows = result['route']['waypoints']
    grounds = [row.get('ground_elevation_m') for row in rows]
    if not grounds or all(value is None for value in grounds):
        return None
    if any(not _finite(value) for value in grounds):
        raise ValueError('The saved corridor terrain elevations are incomplete.')
    points = [(row['position']['longitude_deg'], row['position']['latitude_deg'])
              for row in rows]
    altitude = request['altitude_m']
    if takeoff_reference not in ('shared', 'per_flight'):
        raise ValueError('The corridor takeoff reference is invalid.')
    plans = []
    for flight in result['flights']:
        start = flight['route_start_waypoint_index']
        end = flight['route_end_waypoint_index']
        base = grounds[0] if takeoff_reference == 'shared' else grounds[start]
        plans.append({
            'waypoints': points[start:end + 1],
            'ground': grounds[start:end + 1],
            'heights': heights_above_takeoff(
                grounds[start:end + 1], altitude, base=base),
        })
    return plans


def needs_geometry_update(result):
    return (result.get('operation') == 'plan_oblique'
            and result.get('engine_version') == '1.4.0'
            and result.get('oblique', {}).get('pattern') == 'fast')


def consume_result(request, result, *, require_supported=True,
                   legacy_waypoints=None):
    """Return ordered flight dictionaries after checking saved-result integrity."""
    if not isinstance(result, dict) or not isinstance(request, dict):
        raise ValueError('The saved planning request or result is missing.')
    if request.get('contract_version') == 2 and result.get('engine_version') not in CONTRACT_2_ENGINE_VERSIONS:
        raise ValueError('This saved engine version does not support the planning contract.')
    if require_supported and (request.get('contract_version') not in SUPPORTED_CONTRACT_VERSIONS
                              or result.get('contract_version') != request.get('contract_version')):
        raise ValueError('This saved planning contract version is not supported.')
    if require_supported and result.get('engine_version') not in SUPPORTED_ENGINE_VERSIONS:
        raise ValueError('This saved engine version is not supported.')
    if request.get('operation') == 'plan_orbit' and (
            result.get('operation') != 'plan_orbit'
            or not _orbit_capable(result.get('engine_version'))):
        raise ValueError('This saved orbit engine version is not supported.')
    oblique = request.get('operation') == 'plan_oblique'
    if oblique and (result.get('operation') != 'plan_oblique'
                    or not _orbit_capable(result.get('engine_version'), OBLIQUE_MIN_ENGINE_VERSION)):
        raise ValueError('This saved oblique engine version is not supported.')
    panorama = request.get('operation') == 'plan_panorama'
    if panorama and (result.get('operation') != 'plan_panorama'
                     or not _orbit_capable(result.get('engine_version'), PANORAMA_MIN_ENGINE_VERSION)):
        raise ValueError('This saved panorama engine version is not supported.')
    corridor = request.get('operation') == 'plan_corridor'
    if corridor and (result.get('operation') != 'plan_corridor'
                     or not _orbit_capable(result.get('engine_version'), CORRIDOR_MIN_ENGINE_VERSION)
                     or request.get('contract_version') != 2):
        raise ValueError('This saved corridor engine version is not supported.')
    if any(result.get(key) != request.get(key)
           for key in ('profile_version', 'drone_profile_id')):
        raise ValueError('The saved planning result does not match its request.')
    capture = result.get('capture')
    statistics = result.get('statistics')
    validation = result.get('validation')
    if (not isinstance(capture, dict)
            or capture.get('mode') != request.get('capture', {}).get('mode')
            or not _finite(capture.get('profile_interval_s'), positive=True)
            or not _finite(capture.get('shot_spacing_m'), positive=True)):
        raise ValueError('The saved capture result is invalid.')
    numeric_stats = ('survey_area_m2', 'route_distance_m', 'known_distance_m',
                     'known_estimated_seconds')
    integer_stats = ('photo_count', 'strip_count', 'waypoint_count', 'battery_count')
    if (not isinstance(statistics, dict)
            or any(not _finite(statistics.get(key), minimum=0) for key in numeric_stats)
            or any(type(statistics.get(key)) is not int or statistics[key] < 0
                   for key in integer_stats)
            or type(statistics.get('estimates_complete')) is not bool
            or statistics.get('photo_count_kind') not in ('actions', 'estimate')):
        raise ValueError('The saved planning statistics are invalid.')
    errors = validation.get('errors') if isinstance(validation, dict) else None
    if (type(validation.get('export_allowed')) is not bool
            if isinstance(validation, dict) else True) or not isinstance(errors, list) or any(
                not isinstance(error, dict) or not isinstance(error.get('code'), str)
                or not isinstance(error.get('message'), str) for error in errors):
        raise ValueError('The saved export validation is invalid.')
    route = result.get('route')
    rows = route.get('waypoints') if isinstance(route, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('The saved planning result has no route.')
    points = []
    for index, row in enumerate(rows):
        position = row.get('position') if isinstance(row, dict) else None
        if (not isinstance(row, dict) or row.get('index') != index
                or not isinstance(position, dict)
                or type(position.get('latitude_deg')) not in (int, float)
                or type(position.get('longitude_deg')) not in (int, float)
                or not math.isfinite(position['latitude_deg'])
                or not -90 <= position['latitude_deg'] <= 90
                or not math.isfinite(position['longitude_deg'])
                or not -180 <= position['longitude_deg'] <= 180):
            raise ValueError('The saved planning route is invalid.')
        points.append((float(position['longitude_deg']),
                       float(position['latitude_deg'])))
    if legacy_waypoints:
        expected = [(float(lon), float(lat)) for lat, lon in legacy_waypoints]
        if len(expected) != len(points) or any(
                abs(a - b) > 1e-9 for pair, saved in zip(points, expected)
                for a, b in zip(pair, saved)):
            raise ValueError('The saved route does not match the planning result.')
    # Orbit routes carry a heading per waypoint (facing the centre); 2D does not.
    # Oblique passes hold one heading each, and its nadir pass has none.
    raw_headings = [row.get('heading_deg') for row in rows]
    headings = None
    if any(value is not None for value in raw_headings):
        if any((value is not None or not oblique)
               and (not _finite(value) or not -180 <= value <= 180) for value in raw_headings):
            raise ValueError('The saved route headings are invalid.')
        headings = [None if value is None else float(value) for value in raw_headings]
    # Multi-ring orbits also give each waypoint its own altitude.
    raw_altitudes = [row.get('altitude_m') for row in rows]
    altitudes = None
    if any(value is not None for value in raw_altitudes):
        if any(not _finite(value, positive=True) or value > 500 for value in raw_altitudes):
            raise ValueError('The saved route altitudes are invalid.')
        altitudes = [float(value) for value in raw_altitudes]
    flights = result.get('flights')
    if not isinstance(flights, list) or not flights:
        raise ValueError('The saved planning result has no flights.')
    # Adjacent flights share their seam waypoint, except orbit flights that
    # split between rings, oblique flights between passes and panorama flights
    # between points, or corridor flights between centre-line groups: the next
    # one starts at its ring's, pass's, point's or group's
    # first waypoint.
    orbit = request.get('operation') == 'plan_orbit'
    consumed = []
    previous_end = None
    for index, flight in enumerate(flights):
        if not isinstance(flight, dict) or flight.get('index') != index:
            raise ValueError('The saved flight list is invalid.')
        start = flight.get('route_start_waypoint_index')
        end = flight.get('route_end_waypoint_index')
        if (type(start) is not int or type(end) is not int or not 0 <= start <= end < len(points)
                or (previous_end is not None and start != previous_end
                    and not (start == previous_end + 1
                             and ((orbit and 'ring_start' in (rows[start].get('roles') or ()))
                                  or (oblique and 'pass_start' in (rows[start].get('roles') or ()))
                                  or (panorama and 'point_start' in (rows[start].get('roles') or ()))
                                  or (corridor and 'corridor_group_start' in (rows[start].get('roles') or ())))))):
            raise ValueError('The saved flight boundaries are invalid.')
        actions = flight.get('actions')
        if not isinstance(actions, list) or any(
                not isinstance(action, dict)
                or action.get('type') not in ('rotate_camera', 'hover', 'take_photo')
                or type(action.get('waypoint_index')) is not int
                or not start <= action['waypoint_index'] <= end
                or (action['type'] == 'hover'
                    and (type(action.get('duration_s')) not in (int, float)
                         or not math.isfinite(action['duration_s'])
                         or action['duration_s'] < 0))
                or (action['type'] == 'rotate_camera'
                    and (not _finite(action.get('pitch_deg'))
                         or not -180 <= action['pitch_deg'] <= 180))
                for action in actions):
            raise ValueError('The saved flight actions are invalid.')
        flight_headings = headings[start:end + 1] if headings else None
        if flight_headings and all(value is None for value in flight_headings):
            flight_headings = None          # an oblique nadir pass faces along its lines
        consumed.append({
            'waypoints': points[start:end + 1],
            'actions': [{**action, 'waypoint_index': action['waypoint_index'] - start}
                        for action in actions],
            'headings': flight_headings,
            'heights': altitudes[start:end + 1] if altitudes else None,
            'gimbal_pitches': (_pitch_per_waypoint(actions, start, end)
                               if altitudes or oblique or panorama else None),
            'flight': flight,
        })
        previous_end = end
    if consumed[0]['flight']['route_start_waypoint_index'] != 0 or previous_end != len(points) - 1:
        raise ValueError('The saved flights do not cover the route.')
    strips = route.get('strips')
    photo_actions = sum(action['type'] == 'take_photo'
                        for flight in consumed for action in flight['actions'])
    if (not isinstance(strips, list)
            or statistics['waypoint_count'] != len(points)
            or statistics['battery_count'] != len(consumed)
            or statistics['strip_count'] != len(strips)
            or (capture['mode'] == 'full_auto'
                and statistics['photo_count'] != photo_actions)):
        raise ValueError('The saved planning statistics do not match its route.')
    return consumed


def _waypoint_cap(profile_code):
    """Most waypoints per flight for a drone: 2,000 for an enterprise drone
    (DJI Pilot 2), else 200."""
    try:
        return waypoint_limit_cap(drone_profile(profile_code)[1])
    except (KeyError, TypeError):
        return 200


def _saved_profile_id(mission, request):
    """The profile a saved request planned with, when it belongs to the
    mission's drone: the drone's own code, or the code of one of its sensors
    (a Matrice 4T IR route plans as 'matrice4t-ir'). Anything else returns
    the drone code, so a request for another drone is still refused."""
    model = mission.get('drone_model')
    profile = request.get('drone_profile_id')
    for entry in load_drone_profiles().values():
        if entry.get('website_code') == model:
            if profile in {sensor.get('code') for sensor in entry.get('sensors', ())}:
                return profile
            break
    return model


def validate_mission_provenance(mission):
    """Validate a saved plan once and return its compatibility and flights."""
    result = mission.get('planning_result')
    request = mission.get('planning_request')
    settings = mission.get('settings') or {}
    if 'sensor_code' in settings:
        model = mission.get('drone_model')
        sensors = next((entry.get('sensors', ()) for entry in load_drone_profiles().values()
                        if entry.get('website_code') == model), ())
        code = settings['sensor_code']
        if not isinstance(code, str) or not any(sensor.get('code') == code for sensor in sensors):
            raise ValueError('This sensor does not belong to the selected aircraft.')
        if isinstance(request, dict) and request:
            planned = request.get('drone_profile_id')
            if planned != code and not (planned == model and sensors[0]['code'] == code):
                raise ValueError('The saved sensor does not match the planned route.')
    if not result:
        return None
    # The website may omit fixed defaults; its waypoint limit can vary by policy.
    split_request = request.get('split') if isinstance(request, dict) else None
    split_max_wp = settings.get('split_max_wp',
                                split_request.get('max_waypoints_per_flight')
                                if isinstance(split_request, dict) else None)
    if split_max_wp is None and settings.get('enterprise_mode') == 'system' and 'split_max_wp' not in settings:
        # System routes have no split request or configurable per-flight cap.
        split_max_wp = _waypoint_cap(mission.get('drone_model'))
    if type(split_max_wp) is not int or not 2 <= split_max_wp <= _waypoint_cap(mission.get('drone_model')):
        raise ValueError('The saved maximum waypoint count is invalid.')
    finish_action = settings.get('finish_action', 'goHome')
    oblique = settings.get('mapping_style') == 'oblique'
    panorama = settings.get('mapping_style') == 'panorama'
    corridor = settings.get('mapping_style') == 'corridor'
    if not isinstance(request, dict):
        raise ValueError('The saved planning request is missing.')
    system = (str(request.get('operation', '')).startswith('plan_enterprise_')
              or settings.get('enterprise_mode') == 'system')
    if oblique and not system and not _orbit_capable(result.get('engine_version'),
                                                     OBLIQUE_MIN_ENGINE_VERSION):
        raise ValueError('This saved oblique engine version is not supported.')
    if system:
        _validate_system_request(mission, request, settings)
    elif corridor:
        if not _orbit_capable(result.get('engine_version'), CORRIDOR_MIN_ENGINE_VERSION):
            raise ValueError('This saved corridor engine version is not supported.')
        expected = {
            'operation': 'plan_corridor',
            'mapping_style': 'corridor',
            'drone_profile_id': _saved_profile_id(mission, request),
            'width_m': settings.get('corridor_width'),
            'altitude_m': settings.get('altitude'),
            'speed_m_s': settings.get('speed'),
            'side_overlap_ratio': _ratio(settings.get('side_overlap')),
            'turn_style': settings.get('flight_path', 'curved'),
            'finish_action': WEBSITE_FINISH_ACTIONS.get(finish_action),
            'reverse_route': bool(settings.get('reverse_route')),
        }
        if any(request.get(key) != value for key, value in expected.items()):
            raise ValueError('The saved corridor request does not match the mission settings.')
        if request.get('break_indices', []) != settings.get('corridor_break_indices', []):
            raise ValueError('The saved corridor breaks do not match the mission settings.')
        line = request.get('centre_line')
        geometry = ([[point.get('latitude_deg'), point.get('longitude_deg')]
                     for point in line] if isinstance(line, list)
                    and all(isinstance(point, dict) for point in line) else None)
        if geometry != (mission.get('polygon') or []):
            raise ValueError('The saved corridor line does not match the mission geometry.')
        capture = request.get('capture')
        full = settings.get('capture_mode') == 'full'
        if (not isinstance(capture, dict)
                or capture.get('mode') != ('full_auto' if full else 'semi_auto')
                or (full and capture.get('front_overlap_ratio') !=
                    _ratio(settings.get('front_overlap')))):
            raise ValueError('The saved corridor capture does not match the mission settings.')
        split = request.get('split')
        enabled = settings.get('split_enabled', False)
        if (not isinstance(split, dict) or split.get('enabled') is not enabled
                or split.get('max_waypoints_per_flight') != split_max_wp
                or (enabled and split.get('requested_flights') != settings.get('split_count', 1))
                or (not enabled and split.get('requested_flights') != 1)):
            raise ValueError('The saved corridor split does not match the mission settings.')
        terrain = request.get('terrain_follow')
        if bool(settings.get('terrain_follow')):
            if (not isinstance(terrain, dict)
                    or terrain.get('tolerance_m') != settings.get(
                        'terrain_tolerance', terrain.get('tolerance_m'))):
                raise ValueError('The saved corridor terrain does not match the mission settings.')
        elif terrain not in (None, False):
            raise ValueError('The saved corridor terrain does not match the mission settings.')
    elif panorama:
        if not _orbit_capable(result.get('engine_version'), PANORAMA_MIN_ENGINE_VERSION):
            raise ValueError('This saved panorama engine version is not supported.')
        expected = {
            'operation': 'plan_panorama',
            'mapping_style': 'panorama',
            'drone_profile_id': _saved_profile_id(mission, request),
            'altitude_m': settings.get('altitude'),
            'speed_m_s': settings.get('speed'),
            'turn_style': settings.get('flight_path', 'curved'),
            'finish_action': WEBSITE_FINISH_ACTIONS.get(finish_action),
            'include_nadir': settings.get('panorama_nadir', True),
            'terrain_follow': False,
        }
        if any(request.get(key) != value for key, value in expected.items()):
            raise ValueError('The saved panorama request does not match the mission settings.')
        if (request.get('capture') != {'mode': 'full_auto',
                                       'overlap_ratio': _ratio(settings.get('panorama_overlap', 30))}
                or request.get('split') != {'max_waypoints_per_flight': split_max_wp}):
            raise ValueError('The saved panorama capture or split does not match the mission settings.')
        polygon = mission.get('polygon') or []
        layout = settings.get('panorama_layout', 'points')
        if layout == 'points':
            points = request.get('points')
            geometry = ([[point.get('latitude_deg'), point.get('longitude_deg')]
                         for point in points] if isinstance(points, list)
                        and all(isinstance(point, dict) for point in points) else None)
            if geometry != polygon or 'survey_area' in request:
                raise ValueError('The saved panorama points do not match the mission geometry.')
        else:
            area = request.get('survey_area')
            exterior = area.get('exterior') if isinstance(area, dict) else None
            geometry = ([[point.get('latitude_deg'), point.get('longitude_deg')]
                         for point in exterior] if isinstance(exterior, list)
                        and all(isinstance(point, dict) for point in exterior) else None)
            spacing = request.get('point_spacing_m', 0) or 0
            if (geometry != polygon or 'points' in request
                    or (isinstance(area, dict) and (area.get('holes') or area.get('parts')))
                    or spacing != settings.get('panorama_spacing', 0)):
                raise ValueError('The saved panorama area does not match the mission geometry.')
    elif settings.get('mapping_style') == 'orbit':
        if not _orbit_capable(result.get('engine_version')):
            raise ValueError('This saved orbit engine version is not supported.')
        rings = settings.get('orbit_rings') or [{
            'radius_m': settings.get('orbit_radius'),
            'altitude_m': settings.get('altitude'),
            'gimbal_pitch_deg': settings.get('orbit_tilt'),
        }]
        request_split = request.get('split')
        if (len(rings) > 1 or (isinstance(request_split, dict)
                              and request_split.get('enabled') is True)) and not _orbit_capable(
                result.get('engine_version'), ORBIT_RINGS_MIN_ENGINE_VERSION):
            raise ValueError('This saved orbit needs planning engine 1.3.0 or newer.')
        expected = {
            'operation': 'plan_orbit',
            'mapping_style': 'orbit',
            'drone_profile_id': _saved_profile_id(mission, request),
            'centre': dict(zip(('latitude_deg', 'longitude_deg'),
                               (mission.get('polygon') or [[None, None]])[0])),
            'speed_m_s': settings.get('speed'),
            'direction': 'counterclockwise' if settings.get('reverse_route') else 'clockwise',
            'finish_action': WEBSITE_FINISH_ACTIONS.get(finish_action),
            'terrain_follow': False,
        }
        if any(request.get(key) != value for key, value in expected.items()):
            raise ValueError('The saved orbit request does not match the mission settings.')
        if len(rings) == 1:
            if (request.get('rings') is not None or any(
                    request.get(key) != value for key, value in rings[0].items())):
                raise ValueError('The saved orbit rings do not match the mission settings.')
        elif (request.get('rings') != rings or any(
                key in request for key in ('radius_m', 'altitude_m', 'gimbal_pitch_deg'))):
            raise ValueError('The saved orbit rings do not match the mission settings.')
        capture = request.get('capture')
        full = settings.get('capture_mode') == 'full'
        if (not isinstance(capture, dict)
                or capture.get('mode') != ('full_auto' if full else 'semi_auto')
                or (full and capture.get('side_overlap_ratio') != _ratio(settings.get('side_overlap')))):
            raise ValueError('The saved orbit capture does not match the mission settings.')
        split = request.get('split')
        enabled = settings.get('split_enabled', False)
        request_enabled = split.get('enabled') if isinstance(split, dict) else None
        # The website can save the checked split preference even when an orbit
        # fitting one flight has an unsplit planning request.
        preference_only = (enabled is True and settings.get('split_count', 1) == 1
                           and request_enabled is False)
        if (not isinstance(split, dict) or (request_enabled is not enabled and not preference_only)
                or split.get('max_waypoints_per_flight') != split_max_wp
                or (request_enabled and split.get('requested_flights') != settings.get('split_count', 1))
                or (not request_enabled and 'requested_flights' in split)):
            raise ValueError('The saved orbit split does not match the mission settings.')
    else:
        expected = {
            'mapping_style': settings.get('mapping_style', '2d'),
            'drone_profile_id': _saved_profile_id(mission, request),
            'altitude_m': settings.get('altitude'),
            'speed_m_s': settings.get('speed'),
            'side_overlap_ratio': _ratio(settings.get('side_overlap')),
            'margin_m': settings.get('margin', 0),
            'turn_style': settings.get('flight_path', 'curved'),
            'finish_action': WEBSITE_FINISH_ACTIONS.get(finish_action),
            'cross_hatch': bool(settings.get('cross_hatch')),
            'reverse_route': bool(settings.get('reverse_route')),
            # Waypoint 2D samples the flown photo positions after planning.
            'terrain_follow': bool(settings.get('terrain_follow')) and settings.get('enterprise_mode') != 'waypoint',
        }
        if oblique:
            if settings.get('terrain_follow') or settings.get('cross_hatch'):
                raise ValueError('Oblique website missions do not support terrain or cross-hatch.')
            expected.pop('cross_hatch')
            expected.update(operation='plan_oblique',
                            pattern=settings.get('oblique_pattern'),
                            gimbal_pitch_deg=settings.get('oblique_pitch'),
                            include_nadir=settings.get('oblique_nadir'))
        if any(request.get(key) != value for key, value in expected.items()):
            raise ValueError('The saved planning request does not match the mission settings.')
        capture = request.get('capture')
        expected_mode = 'full_auto' if settings.get('capture_mode') == 'full' else 'semi_auto'
        if not isinstance(capture, dict) or capture.get('mode') != expected_mode:
            raise ValueError('The saved capture request does not match the mission settings.')
        if expected_mode == 'full_auto' and capture.get('front_overlap_ratio') != _ratio(settings.get('front_overlap')):
            raise ValueError('The saved overlap request does not match the mission settings.')
        split = request.get('split')
        enabled = settings.get('split_enabled', False)
        combine = oblique and settings.get('oblique_combine_passes', False)
        if (not isinstance(split, dict) or split.get('enabled') is not enabled
                or split.get('max_waypoints_per_flight') != split_max_wp
                or (enabled and split.get('requested_flights') != settings.get('split_count', 1))
                or (not enabled and split.get('requested_flights') != 1)
                or split.get('combine_passes', False) is not combine):
            raise ValueError('The saved split request does not match the mission settings.')
        direction = request.get('direction')
        automatic = bool(settings.get('auto_direction'))
        if (not isinstance(direction, dict)
                or direction.get('mode') != ('automatic' if automatic else 'manual')
                or (not automatic and direction.get('value_deg') != settings.get('direction'))):
            raise ValueError('The saved direction request does not match the mission settings.')
        area = request.get('survey_area')
        exterior = area.get('exterior') if isinstance(area, dict) else None
        polygon = mission.get('polygon') or []
        request_polygon = ([[point.get('latitude_deg'), point.get('longitude_deg')]
                            for point in exterior] if isinstance(exterior, list) else None)
        if request_polygon != polygon:
            raise ValueError('The saved planning area does not match the mission geometry.')
    flights = consume_result(request, result, require_supported=False,
                             legacy_waypoints=mission.get('waypoints') or None)
    if settings.get('mapping_style') == 'orbit' and any(
            flight['headings'] is None for flight in flights):
        raise ValueError('The saved orbit route is invalid.')
    supported = (request.get('contract_version') in SUPPORTED_CONTRACT_VERSIONS
                 and result.get('contract_version') == request.get('contract_version')
                 and result.get('engine_version') in SUPPORTED_ENGINE_VERSIONS)
    # Replay with the rules of the engine that saved it (2.4.0 changed the
    # full-auto time and the oblique flights).
    replay_version = (result['engine_version']
                      if supported and result['engine_version'] in REPLAY_ENGINE_VERSIONS else None)
    if supported and not results_match(
            {**plan(request, engine_version=replay_version), 'engine_version': result['engine_version']}, result):
        kind = 'orbit' if settings.get('mapping_style') == 'orbit' else 'planning'
        raise ValueError('The saved %s result does not match its request.' % kind)
    return supported, flights


ENTERPRISE_SYSTEM_OPERATIONS = {
    '2d': 'plan_enterprise_area',
    'corridor': 'plan_enterprise_strip',
    'oblique': 'plan_enterprise_oblique',
}


def _validate_system_request(mission, request, settings):
    """A saved DJI Pilot 2 System route against the mission
    settings it was saved with. Its request has its own fields: no split,
    turn style, cross-hatch or terrain follow."""
    style = settings.get('mapping_style', '2d')
    if style not in ENTERPRISE_SYSTEM_OPERATIONS:
        raise ValueError('flypath.io stores DJI Pilot 2 System routes for 2D, corridor and Smart Oblique only.')
    if settings.get('enterprise_mode') != 'system':
        raise ValueError('The saved System route does not match the mission settings.')
    expected = {
        'operation': ENTERPRISE_SYSTEM_OPERATIONS[style],
        'mapping_style': '2d' if style == 'oblique' else style,
        'drone_profile_id': _saved_profile_id(mission, request),
        'altitude_m': settings.get('altitude'),
        'speed_m_s': settings.get('speed'),
        'side_overlap_ratio': _ratio(settings.get('side_overlap')),
        'finish_action': WEBSITE_FINISH_ACTIONS.get(settings.get('finish_action', 'goHome')),
        'capture': {'mode': 'dji_interval', 'shoot_type': settings.get('shoot_type', 'time'),
                    'front_overlap_ratio': _ratio(settings.get('front_overlap'))},
    }
    if style == 'oblique':
        expected['gimbal_pitch_deg'] = settings.get('oblique_pitch')
    geometry = mission.get('polygon') or []
    if style == 'corridor':
        half = settings.get('corridor_width')
        half = half / 2.0 if type(half) in (int, float) else None
        expected.update(left_extend_m=half, right_extend_m=half)
        line = request.get('centre_line')
        saved = ([[point.get('latitude_deg'), point.get('longitude_deg')] for point in line]
                 if isinstance(line, list) and all(isinstance(point, dict) for point in line)
                 else None)
    else:
        expected.update(margin_m=settings.get('margin', 0),
                        reverse_route=bool(settings.get('reverse_route')))
        area = request.get('survey_area')
        exterior = area.get('exterior') if isinstance(area, dict) else None
        saved = ([[point.get('latitude_deg'), point.get('longitude_deg')] for point in exterior]
                 if isinstance(exterior, list) and all(isinstance(point, dict) for point in exterior)
                 else None)
        direction = request.get('direction')
        automatic = bool(settings.get('auto_direction'))
        value = settings.get('direction')
        # The website keeps the direction below 180; the lines are the same
        # both ways, so compare Pilot 2's bearing modulo 180.
        if (not isinstance(direction, dict)
                or direction.get('mode') != ('automatic' if automatic else 'manual')
                or direction.get('convention') != DJI_DIRECTION_CONVENTION
                or (not automatic and (type(value) not in (int, float)
                                       or type(direction.get('value_deg')) is not int
                                       or direction['value_deg'] % 180 != dji_direction(value) % 180))):
            raise ValueError('The saved System direction does not match the mission settings.')
    if any(request.get(key) != value for key, value in expected.items()):
        raise ValueError('The saved System route does not match the mission settings.')
    if saved != geometry:
        raise ValueError('The saved System route does not match the mission geometry.')


def results_match(first, second):
    """Compare saved provenance exactly, without treating flags as numbers."""
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(
            results_match(first[key], second[key]) for key in first)
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(
            results_match(a, b) for a, b in zip(first, second))
    numbers = (int, float)
    if (isinstance(first, numbers) and isinstance(second, numbers)
            and not isinstance(first, bool) and not isinstance(second, bool)):
        return first == second
    return type(first) is type(second) and first == second


def _pitch_per_waypoint(actions, start, end):
    """The camera pitch in force at each waypoint, from the rotate actions."""
    rotations = {action['waypoint_index']: float(action['pitch_deg'])
                 for action in actions if action['type'] == 'rotate_camera'}
    if start not in rotations:
        raise ValueError('The saved flight does not set the camera at its start.')
    pitches, current = [], None
    for index in range(start, end + 1):
        current = rotations.get(index, current)
        pitches.append(current)
    return pitches


def _ratio(value):
    return value / 100.0 if type(value) in (int, float) else None


def _finite(value, *, minimum=None, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        return False
    if positive and value <= 0:
        return False
    return minimum is None or value >= minimum
