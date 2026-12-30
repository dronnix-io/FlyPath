"""
flypath_sync.py
---------------
Talks to the FlyPath website's plugin API: push the mission just planned in QGIS
into the pilot's account as a new draft, list the missions already there, and
pull one back down to keep planning it locally.

Pure Python (stdlib `urllib.request` + `json`, the same approach terrain.py uses
for the elevation tiles), with no QGIS or Qt import at module level, so it is
unit-testable outside a QGIS runtime like the rest of tests/. The dialog layer
owns every message box; this module only raises FlypathSyncError with a message
that is already fit to show to the pilot.

The personal access token is pasted once from the website's Plugin token dialog. It is
kept in QGIS's encrypted authentication vault and only ever leaves it as an
`Authorization: Token <value>` request header — never in a URL, a body, a log
line, the QGIS project file or an exported mission.
"""

import hashlib
import http.client
import json
import ipaddress
import math
import re
import time
from email.utils import parsedate_to_datetime
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE_URL = 'https://flypath.io'

MAX_MISSION_POINTS = 2000
# Matches the shared engine's planning.MAX_ROUTE_WAYPOINTS. Keep this module
# importable on its own, without loading the vendored planning engine.
MAX_LARGE_ROUTE_WAYPOINTS = 7961
# 2 MiB also accommodates thousands of metadata rows from the unpaginated list
# API. Do not silently truncate that list; reject oversized replies explicitly.
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_MISSION_DETAIL_BYTES = 8 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
MAX_JSON_DEPTH = 32

# The website controller runs these calls on a worker thread. The timeout still
# bounds cleanup and how long the controls remain busy on a dead connection.
TIMEOUT_S = 20
MISSION_DETAIL_TIMEOUT_S = 60
SYNC_API_VERSION = 1
SYNC_VERSION_HEADER = 'X-FlyPath-Sync-Version'
SYNC_CAPABILITIES_HEADER = 'X-FlyPath-Sync-Capabilities'
SUPPORTED_MAPPING_STYLES = ('2d', 'corridor', 'orbit', 'oblique', 'panorama')
SYNC_MISMATCH_MESSAGE = ('Website sync is incompatible with this FlyPath plugin. '
                         'Update the plugin to reconnect.')

NO_TOKEN_MESSAGE = (           # nosec B105
    'No FlyPath token set.\n\n'
    'Sign in at flypath.io, choose Plugin token in your account menu, generate a token, and paste '
    'it here.'
)

# Plugin label -> the website's own code for the same action. The plugin's
# 'Continue mission' RC-lost choice has no website equivalent, so it is absent
# here and the push refuses rather than quietly sending a different action.
WEBSITE_FINISH_ACTIONS = {
    'Return to Home':        'goHome',
    'Hover in place':        'noAction',
    'Land at last waypoint': 'autoLand',
}
WEBSITE_RC_LOST_ACTIONS = {
    'Return to Home':   'goBack',
    'Hover in place':   'hover',
    'Land immediately': 'landing',
}


class FlypathSyncError(Exception):
    """A push/pull failed. `message` is written to be shown to the user as-is;
    `status` is the HTTP status when the server answered, else None."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def label_for_code(website_codes, code):
    """Reverse of the WEBSITE_* maps: the plugin's label for a website code, or
    None when the website sent one this plugin does not offer."""
    for label, value in website_codes.items():
        if value == code:
            return label
    return None


def mission_url(mission_id, base_url=DEFAULT_BASE_URL):
    """Where the pilot can open a pushed mission on the website."""
    return '%s/planner/?mission=%s' % (_root(base_url), mission_id)


def push_mission(base_url, token, payload):
    """POST a mission into the account the token belongs to. Always creates a
    new draft (the API drops any `id`), so a push can never overwrite a mission
    that already exists there. Returns the API's {'ok', 'id', 'name'}."""
    return _call(base_url, token, '', data=payload)


def account_key(base_url, token):
    """Session-only scope for a mission link; never retain the raw token."""
    return (_root(base_url), hashlib.sha256(token.strip().encode('utf-8')).hexdigest())


def update_mission(base_url, token, mission_id, revision, payload):
    """Update a linked mission; 409 leaves both versions intact."""
    if type(mission_id) is not int or mission_id < 1:
        raise FlypathSyncError('This mission has no usable FlyPath id. Load it again.')
    if type(revision) is not int or revision < 1:
        raise FlypathSyncError('This mission has no revision. Update the website and load it again before saving changes.')
    return _call(base_url, token, '%s/' % mission_id,
                 data={**payload, 'revision': revision}, method='PATCH')


def list_missions(base_url, token):
    """The account's missions as [{'id', 'name', 'updated_at'}, ...], newest
    first (the API's own order)."""
    return list_library(base_url, token)['missions']


def list_library(base_url, token):
    """Missions and owned projects; older websites return a standalone library."""
    payload = _call(base_url, token, '')
    missions = payload.get('missions')
    projects = payload.get('projects', [])
    if not isinstance(projects, list):
        raise FlypathSyncError('FlyPath sent an invalid project list.')
    project_ids = set()
    for project in projects:
        if (not isinstance(project, dict) or type(project.get('id')) is not int
                or project['id'] < 1 or project['id'] in project_ids
                or not isinstance(project.get('name'), str)):
            raise FlypathSyncError('FlyPath sent invalid project metadata.')
        project_ids.add(project['id'])
    if not isinstance(missions, list):
        raise FlypathSyncError('FlyPath sent an invalid mission list.')
    for mission in missions:
        if not isinstance(mission, dict) or type(mission.get('id')) is not int or mission['id'] < 1:
            raise FlypathSyncError('FlyPath listed a mission without a usable id.')
        for key in ('name', 'display_name', 'updated_at'):
            if mission.get(key) is not None and not isinstance(mission[key], str):
                raise FlypathSyncError('FlyPath sent invalid mission metadata.')
        project_id = mission.get('project_id')
        if project_id is not None and (type(project_id) is not int or project_id not in project_ids):
            raise FlypathSyncError('FlyPath listed a mission with an invalid project.')
    return {'missions': missions, 'projects': projects}


def get_mission(base_url, token, mission_id):
    """One mission's full plan: {'id', 'name', 'drone_model', 'polygon',
    'waypoints', 'settings', 'estimates'}."""
    if type(mission_id) is not int or mission_id < 1:
        raise FlypathSyncError('FlyPath listed a mission without a usable id.')
    payload = _call(base_url, token, '%s/' % mission_id)
    mission = payload.get('mission')
    if not isinstance(mission, dict):
        raise FlypathSyncError('FlyPath sent a mission this plugin could not read.')
    validate_mission(mission)
    return mission


def allows_large_waypoint_route(mission):
    """Whether a saved enterprise Waypoint route is split into valid flights."""
    if not isinstance(mission, dict):
        return False
    settings = mission.get('settings')
    if not isinstance(settings, dict) or settings.get('enterprise_mode') != 'waypoint':
        return False
    request = mission.get('planning_request')
    result = mission.get('planning_result')
    if not isinstance(request, dict) or not request or not isinstance(result, dict):
        return False
    route = result.get('route')
    rows = route.get('waypoints') if isinstance(route, dict) else None
    flights = result.get('flights')
    points = mission.get('waypoints')
    if (not isinstance(rows, list) or not isinstance(points, list)
            or len(rows) != len(points) or not MAX_MISSION_POINTS < len(rows) <= MAX_LARGE_ROUTE_WAYPOINTS
            or not isinstance(flights, list) or len(flights) < 2):
        return False
    previous_end = None
    for flight in flights:
        if not isinstance(flight, dict):
            return False
        start = flight.get('route_start_waypoint_index')
        end = flight.get('route_end_waypoint_index')
        if (type(start) is not int or type(end) is not int or not 0 <= start <= end < len(rows)
                or end - start + 1 > MAX_MISSION_POINTS
                or (previous_end is not None and start not in (previous_end, previous_end + 1))):
            return False
        previous_end = end
    return flights[0]['route_start_waypoint_index'] == 0 and previous_end == len(rows) - 1


def _validate_json(value, depth=0):
    if depth > MAX_JSON_DEPTH:
        raise ValueError('JSON nesting is too deep')
    if isinstance(value, dict):
        for item in value.values():
            _validate_json(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate_json(item, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError('JSON numbers must be finite')


def validate_mission(mission):
    """Validate downloaded fields before the dialog touches any planner state.

    Missing optional fields retain legacy defaults. Finite numeric settings
    retain the dialog's documented clamping, including fractional counts.
    Geometry topology and available drones are checked by QGIS before applying.
    """
    try:
        _validate_json(mission)
        if not isinstance(mission, dict):
            raise ValueError()
        for key in ('id', 'revision'):
            if key in mission and (type(mission[key]) is not int or mission[key] < 1):
                raise ValueError()
        project_id = mission.get('project_id')
        if project_id is not None and (type(project_id) is not int or project_id < 1):
            raise ValueError()
        for key in ('name', 'drone_model'):
            if mission.get(key) is not None and not isinstance(mission[key], str):
                raise ValueError()
        # Existing website missions have blank provenance after migration.
        if mission.get('source_product') not in (None, '', 'plugin', 'website'):
            raise ValueError()
        for key in ('planning_request', 'planning_result'):
            if mission.get(key) is not None and not isinstance(mission[key], dict):
                raise ValueError()
        large_route = allows_large_waypoint_route(mission)
        for key in ('polygon', 'waypoints'):
            points = mission.get(key, [])
            limit = MAX_LARGE_ROUTE_WAYPOINTS if key == 'waypoints' and large_route else MAX_MISSION_POINTS
            if not isinstance(points, list) or len(points) > limit:
                raise ValueError()
            for point in points:
                if not isinstance(point, list) or len(point) != 2:
                    raise ValueError()
                for value, limit in zip(point, (90, 180)):
                    if type(value) not in (int, float) or not -limit <= value <= limit:
                        raise ValueError()
        settings = mission.get('settings', {})
        if not isinstance(settings, dict):
            raise ValueError()
        if settings.get('mapping_style', '2d') not in SUPPORTED_MAPPING_STYLES:
            raise FlypathSyncError('Unsupported in this plugin. Open on website to edit this mission.')
        enums = {'capture_mode': ('semi', 'full'),
                 'oblique_pattern': ('fast', 'full'),
                 'panorama_layout': ('points', 'area'),
                 'takeoff_reference': ('shared', 'per_flight'),
                 'flight_path': ('straight', 'curved'),
                 'enterprise_mode': ('system', 'waypoint'),
                 'altitude_mode': ('alt', 'agl'),
                 'shoot_type': ('time', 'distance'),
                 'finish_action': tuple(WEBSITE_FINISH_ACTIONS.values()),
                 'rc_lost_action': tuple(WEBSITE_RC_LOST_ACTIONS.values())}
        for key, choices in enums.items():
            if key in settings and settings[key] not in choices:
                # Absent action choices historically arrive as null.
                if key not in ('finish_action', 'rc_lost_action') or settings[key] is not None:
                    raise ValueError()
        for key in ('cross_hatch', 'terrain_follow', 'split_enabled',
                    'auto_direction', 'reverse_route', 'oblique_nadir', 'panorama_nadir',
                    'oblique_combine_passes'):
            if key in settings and type(settings[key]) is not bool:
                raise ValueError()
        for key in ('altitude', 'speed', 'side_overlap', 'front_overlap', 'margin',
                    'direction', 'terrain_tolerance', 'split_max_wp',
                    'corridor_width', 'split_count', 'orbit_radius', 'orbit_tilt', 'oblique_pitch',
                    'panorama_overlap', 'panorama_spacing'):
            if settings.get(key) is not None and (type(settings[key]) not in (int, float)
                                    or not math.isfinite(settings[key])):
                raise ValueError()
        if settings.get('mapping_style') == 'corridor':
            breaks = settings.get('corridor_break_indices', [])
            line = mission.get('polygon') or []
            if (not isinstance(breaks, list)
                    or any(type(index) is not int or not 0 < index < len(line) - 1
                           for index in breaks)
                    or breaks != sorted(set(breaks))):
                raise ValueError()
        launch_offset = settings.get('launch_offset_m', 0)
        if (type(launch_offset) not in (int, float) or not math.isfinite(launch_offset)
                or not -50 <= launch_offset <= 50
                or (settings.get('mapping_style') == 'panorama' and launch_offset != 0)
                or (settings.get('mapping_style') == 'orbit'
                    and not settings.get('terrain_follow', False) and launch_offset != 0)):
            raise ValueError()
        if 'orbit_rings' in settings and settings.get('mapping_style') != 'orbit':
            raise ValueError()
        if settings.get('mapping_style') == 'panorama':
            layout = settings.get('panorama_layout', 'points')
            if (len(mission.get('polygon', [])) < (1 if layout == 'points' else 3)
                    or (layout == 'points' and len(mission['polygon']) > 50)
                    or settings.get('capture_mode', 'full') != 'full'
                    or settings.get('terrain_follow', False)
                    or settings.get('cross_hatch', False)
                    or settings.get('reverse_route', False)
                    or settings.get('split_enabled', False)
                    or not 20 <= settings.get('panorama_overlap', 30) <= 70
                    or not 0 <= settings.get('panorama_spacing', 0) <= 5000):
                raise ValueError()
        if 'oblique_combine_passes' in settings and settings.get('mapping_style') != 'oblique':
            raise ValueError()
        system = settings.get('enterprise_mode') == 'system'
        if settings.get('enterprise_mode') == 'waypoint' and settings.get('capture_mode') != 'full':
            raise ValueError()
        if ('altitude_mode' in settings or 'shoot_type' in settings) and not system:
            raise ValueError()
        if system and settings.get('mapping_style', '2d') not in ('2d', 'corridor', 'oblique'):
            raise ValueError()
        if settings.get('mapping_style') == 'oblique':
            if (settings.get('terrain_follow') or settings.get('cross_hatch')
                    or (mission.get('waypoints') and not (
                        mission.get('planning_request') and mission.get('planning_result')))):
                raise ValueError()
            pitch = settings.get('oblique_pitch')
            if type(pitch) not in (int, float):
                raise ValueError()
            if system:
                if (not -80 <= pitch <= -45 or settings.get('split_enabled')
                        or settings.get('shoot_type', 'time') != 'time'
                        or settings.get('capture_mode', 'semi') != 'semi'
                        or {'oblique_pattern', 'oblique_nadir', 'oblique_combine_passes'} & settings.keys()):
                    raise ValueError()
            elif (settings.get('oblique_pattern') not in ('fast', 'full')
                  or type(settings.get('oblique_nadir')) is not bool
                  or not -85 <= pitch <= -20):
                raise ValueError()
        if settings.get('mapping_style') == 'orbit':
            rings = settings.get('orbit_rings')
            if rings is not None:
                if not isinstance(rings, list) or not 1 <= len(rings) <= 3:
                    raise ValueError()
                for ring in rings:
                    if (not isinstance(ring, dict)
                            or set(ring) != {'radius_m', 'altitude_m', 'gimbal_pitch_deg'}
                            or any(type(value) not in (int, float) or not math.isfinite(value)
                                   for value in ring.values())
                            or not 5 <= ring['radius_m'] <= 2000
                            or not 10 <= ring['altitude_m'] <= 500
                            or not -90 <= ring['gimbal_pitch_deg'] <= 0):
                        raise ValueError()
                first = rings[0]
                if (first['radius_m'] != settings.get('orbit_radius')
                        or first['altitude_m'] != settings.get('altitude')
                        or first['gimbal_pitch_deg'] != settings.get('orbit_tilt')):
                    raise ValueError()
            if (len(mission.get('polygon', [])) != 1
                    or not 5 <= settings.get('orbit_radius', 0) <= 2000
                    or not -90 <= settings.get('orbit_tilt', 1) <= 0
                    or not 10 <= settings.get('altitude', 0) <= 500
                    or settings.get('flight_path', 'curved') != 'curved'
                    or type(settings.get('split_count', 1)) is not int
                    or not 1 <= settings.get('split_count', 1) <= 99
                    or (not settings.get('split_enabled', False)
                        and settings.get('split_count', 1) != 1)
                    or settings.get('cross_hatch', False)):
                raise ValueError()
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise FlypathSyncError('FlyPath sent invalid mission geometry or settings.') from None


# ── QGIS credential vault (lazy imports keep network tests QGIS-free) ──

def load_token():
    """Read this origin's protected credential, migrating legacy settings."""
    if __package__:
        from .flypath_credentials import load_token as load
    else:
        from flypath_credentials import load_token as load
    return load()


def save_token(token):
    """Store in the encrypted vault, or forget local access with ''."""
    if __package__:
        from .flypath_credentials import save_token as save
    else:
        from flypath_credentials import save_token as save
    return save(token)


def load_base_url():
    """The validated HTTPS origin associated with the connection."""
    if __package__:
        from .flypath_credentials import load_base_url as load
    else:
        from flypath_credentials import load_base_url as load
    return load()


# ── HTTP ─────────────────────────────────────────────────────────────────────

def _root(base_url):
    """Canonical HTTPS origin shared with credential binding; never a URL path."""
    try:
        value = base_url or DEFAULT_BASE_URL
        if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError()
        parsed = urllib.parse.urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.netloc or parsed.username is not None
                or parsed.password is not None or parsed.path not in ('', '/')
                or '?' in value or '#' in value or '\\' in value):
            raise ValueError()
        host = parsed.hostname
        if not host or '%' in host:
            raise ValueError()
        if not re.fullmatch(r'(?:\[[0-9a-fA-F:.]+\]|[^:\[\]]+)(?::[0-9]+)?', parsed.netloc):
            raise ValueError()
        if ':' in host:
            host = '[' + ipaddress.IPv6Address(host).compressed + ']'
        else:
            host = host.encode('idna').decode('ascii').lower().rstrip('.')
            if len(host) > 253 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
                                      for part in host.split('.')):
                raise ValueError()
            if re.fullmatch(r'[0-9.]+', host):
                host = str(ipaddress.IPv4Address(host))
        port = parsed.port
        if parsed.netloc.endswith(':') or port == 0:
            raise ValueError()
        return 'https://' + host + (':%d' % port if port not in (None, 443) else '')
    except (ValueError, UnicodeError):
        raise FlypathSyncError('The FlyPath address must be a valid HTTPS origin without credentials, path, query or fragment.') from None


def _api_url(base_url, path):
    return '%s/api/missions/%s' % (_root(base_url), path)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect())


def _read_json(response, limit):
    body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError('response exceeds the size limit')
    payload = json.loads(body.decode('utf-8'))
    _validate_json(payload)
    return payload


def _call(base_url, token, path, data=None, method=None):
    """One API call. A body means POST, no body means GET. Returns the decoded
    JSON object, raising FlypathSyncError on anything else."""
    if not (token or '').strip():
        raise FlypathSyncError(NO_TOKEN_MESSAGE)
    if data is not None:
        # Check before writing: an older website may ignore our version header.
        _call(base_url, token, '')

    url = _api_url(base_url, path)
    headers = {'Authorization': 'Token %s' % token.strip(),
               'Accept': 'application/json',
               SYNC_VERSION_HEADER: str(SYNC_API_VERSION),
               SYNC_CAPABILITIES_HEADER: 'launch-offset-v1,takeoff-reference-v1,orbit-terrain-v1,large-waypoint-routes-v1'}
    body = None
    if data is not None:
        try:
            body = json.dumps(data, allow_nan=False).encode('utf-8')
        except (ValueError, TypeError, RecursionError):
            raise FlypathSyncError('This mission could not be encoded as JSON.') from None
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method=method or ('POST' if body else 'GET'))
    detail = data is None and re.fullmatch(r'[1-9][0-9]*/', path) is not None
    large_upload = data is not None and allows_large_waypoint_route(data)
    try:
        timeout = MISSION_DETAIL_TIMEOUT_S if detail or large_upload else TIMEOUT_S
        with _opener.open(request, timeout=timeout) as response:
            payload = _read_json(response, MAX_MISSION_DETAIL_BYTES if detail else MAX_RESPONSE_BYTES)
            server_version = response.getheader(SYNC_VERSION_HEADER, '1')
    except urllib.error.HTTPError as exc:
        try:
            message = _server_message(exc)
        finally:
            exc.close()
        raise FlypathSyncError(message.replace(token.strip(), '[redacted]'), status=exc.code) from None
    except urllib.error.URLError as exc:
        raise FlypathSyncError(
            'Could not reach FlyPath (%s).\n\nCheck your internet connection '
            'and try again.' % str(exc.reason).replace(token.strip(), '[redacted]')) from None
    except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
        raise FlypathSyncError('FlyPath did not answer properly (%s).' %
                               str(exc).replace(token.strip(), '[redacted]')) from None

    if server_version != str(SYNC_API_VERSION):
        raise FlypathSyncError(SYNC_MISMATCH_MESSAGE, status=426)
    if not isinstance(payload, dict) or payload.get('ok') is not True:
        raise FlypathSyncError(
            (_error_text(payload) or 'FlyPath rejected the request.').replace(token.strip(), '[redacted]'))
    return payload


def _server_message(exc):
    """The server's own error text for a non-2xx reply, so a validation
    rejection reads the same in QGIS as it would in the browser."""
    try:
        payload = _read_json(exc, MAX_ERROR_BYTES)
    except Exception:                          # noqa: BLE001 - any unreadable body
        payload = None
    text = _error_text(payload)
    if exc.code == 429:
        value = exc.headers.get('Retry-After', '')
        try:
            delay = int(value) if re.fullmatch(r'[0-9]+', value) else parsedate_to_datetime(value).timestamp() - time.time()
            seconds = max(0, math.ceil(delay))
        except (ValueError, TypeError, OverflowError):
            seconds = 0
        duration = []
        minutes, remainder = divmod(seconds, 60)
        if minutes:
            duration.append('%s minute%s' % (minutes, '' if minutes == 1 else 's'))
        if remainder:
            duration.append('%s second%s' % (remainder, '' if remainder == 1 else 's'))
        wait = 'Wait %s before retrying.' % ' '.join(duration) if duration else 'Wait a moment, then retry.'
        return '%s %s' % (text or 'Sync is temporarily paused.', wait)
    if text:
        return text
    if exc.code == 401:
        return ('FlyPath rejected the token. Generate a new one on the website '
                'Plugin token dialog and paste it in again.')
    return 'FlyPath returned an error (HTTP %s).' % exc.code


def _error_text(payload):
    if isinstance(payload, dict):
        error = payload.get('error')
        if isinstance(error, str) and error.strip():
            return error.strip()
    return ''
