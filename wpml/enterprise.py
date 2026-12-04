"""
wpml/enterprise.py
------------------
Mission writer for DJI enterprise drones flown from DJI Pilot 2 (Matrice 4E,
4T, 4D and 4TD, Matrice 3D and 3TD, Matrice 30 and 30T, Mavic 3E, 3T and 3
Multispectral).

Native WPML, namespace http://www.dji.com/wpmz/1.0.6. Two kinds of mission:

System mode (spec.enterprise_mode == 'system'): a DJI mapping template that
Pilot 2 lays out itself. An area route (templateType mapping2d) carries the
survey polygon and the planned overlaps; a corridor (spec.line set) is a linear
route (mappingStrip) with the centre line and the buffer each side. The
waylines hold the flight-line turn points with an interval capture.

Waypoint mode (spec.enterprise_mode == 'waypoint'): a waypoint mission
(templateType waypoint) that flies exactly FlyPath's waypoints, stops at each
one and runs its photo actions. Engine-planned flights (orbit, panorama,
oblique, terrain follow) also carry their per-waypoint heights, headings and
camera pitches.

The structure follows native Pilot 2 missions read from an RC Plus 2. The
drone, payload and lens codes come from the drone profiles; the selected sensor
(spec.sensor_name) picks the payload and lens.
"""

import math
import time

from .base import esc, package_kmz

_NS = 'http://www.dji.com/wpmz/1.0.6'

_FINISH_ACTION = {
    'Return to Home':         'goHome',
    'Hover in place':         'hover',
    'Land at last waypoint':  'autoLand',
}

_RC_LOST_ACTION = {
    'Return to Home':   ('executeLostAction', 'goBack'),
    'Hover in place':   ('executeLostAction', 'hover'),
    'Land immediately': ('executeLostAction', 'landing'),
    'Continue mission': ('goContinue',        'goBack'),
}


def _sel_cam(drone, spec):
    """The sensor the mission uses: the one named in the spec, else the default."""
    if getattr(spec, 'sensor_name', None):
        return drone.sensor_by_name(spec.sensor_name)
    return drone.camera


def _num(value):
    """A number written without a trailing .0 (-45, not -45.0; -37.5 stays)."""
    value = float(value)
    return str(int(value)) if value.is_integer() else f'{value:.1f}'


def _decimal(value, places=6):
    """A number with up to `places` decimals and no trailing zeros."""
    text = f'{float(value):.{places}f}'.rstrip('0').rstrip('.')
    return '0' if text in ('', '-0') else text


def _dji_direction(spec):
    """The area-route direction Pilot 2 reads: the flight-line bearing in whole
    degrees, clockwise from true north. The engine resolves it for a planned
    route; otherwise FlyPath's counter-clockwise direction is mirrored."""
    value = (spec.dji_route or {}).get('direction_deg')
    if value is None:
        value = (-float(spec.direction_deg)) % 360
    return int(math.floor(float(value) + 0.5)) % 360


# DJI Pilot 2 measures routes on a sphere of this radius.
_SPHERE_R = 6_371_000.0


def _haversine(start, end):
    """Metres between two (lon, lat) points on Pilot 2's sphere."""
    (lon1, lat1), (lon2, lat2) = start, end
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    h = (math.sin((phi2 - phi1) / 2) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * _SPHERE_R * math.asin(math.sqrt(min(1.0, h)))


def _turn_dampings(points):
    """Pilot 2's coordinated-turn damping at each point: a third of the
    shorter neighbouring leg, up to 10 m (0 at the stopping ends)."""
    legs = [_haversine(a, b) for a, b in zip(points, points[1:])]
    return [0.0] + [min(10.0, min(legs[i - 1], legs[i]) / 3)
                    for i in range(1, len(points) - 1)] + [0.0]


def _bearing(start, end):
    """Initial bearing from start to end, degrees in (-180, 180]."""
    (lon1, lat1), (lon2, lat2) = start, end
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    return math.degrees(math.atan2(x, y))


def write(drone, spec, filepath):
    """Write an enterprise (DJI Pilot 2) KMZ for `drone` following `spec`.

    Raises
    ------
    ValueError  if spec has no waypoints, or System mode has no survey geometry
    """
    if not spec.waypoints:
        raise ValueError('No waypoints provided — define a survey area first.')
    ts_ms = int(spec.create_time_ms) if spec.create_time_ms else int(time.time() * 1000)
    if spec.enterprise_mode == 'waypoint':
        _write_waypoint_mission(drone, spec, filepath, ts_ms)
        return
    corridor = bool(spec.line)
    if not corridor and not spec.polygon:
        raise ValueError('Enterprise mapping missions need a survey polygon or line.')
    if spec.heights is not None and len(spec.heights) != len(spec.waypoints):
        raise ValueError('Terrain heights must match the route waypoints.')
    cam = _sel_cam(drone, spec)

    # Photo interval along the lines: the engine's Pilot 2 value when the route
    # was planned by it, else from the camera footprint and the front overlap.
    route = spec.dji_route or {}
    shoot_interval = route.get('shoot_interval_s')
    if shoot_interval is None:
        footprint_along = cam.footprint_along(spec.altitude_m)
        photo_spacing = footprint_along * (1.0 - spec.front_overlap)
        shoot_interval = (max(photo_spacing / spec.speed_ms, 0.5)
                          if spec.speed_ms > 0 else 0.5)

    front_pct = int(round(spec.front_overlap * 100))
    side_pct = int(round(spec.side_overlap * 100))

    # Launch reference point (template.kml only). Pilot 2 starts a rebuilt area
    # route at the line end nearest it. The engine gives it for a planned route
    # (moved to the new start of a reversed one); otherwise it is the centroid
    # of the survey geometry.
    geom = spec.line if corridor else spec.polygon
    reference = (spec.dji_route or {}).get('takeoff_reference')
    if reference:
        ref_lat, ref_lon = reference['latitude_deg'], reference['longitude_deg']
    else:
        ref_lat = sum(lat for _, lat in geom) / len(geom)
        ref_lon = sum(lon for lon, _ in geom) / len(geom)
    take_off_ref = f'{ref_lat:.6f},{ref_lon:.6f},0.000000'
    # Pilot 2's own linear routes carry no takeoff reference point.
    template_config = _mission_config_xml(drone, spec, None if corridor else take_off_ref)
    waylines_config = _mission_config_xml(drone, spec)
    if corridor:
        template = _template_kml_strip(drone, spec, template_config, ts_ms,
                                       front_pct, side_pct)
    else:
        template = _template_kml(drone, spec, template_config, ts_ms,
                                 front_pct, side_pct)
    waylines = _waylines_wpml(drone, spec, waylines_config, shoot_interval)

    entries = [('wpmz/template.kml',  template), ('wpmz/waylines.wpml', waylines)]
    if _dsm_path(spec):
        entries.append((_dsm_path(spec), spec.dsm[1]))
    package_kmz(filepath, entries)


# ── Waypoint mode ──────────────────────────────────────────────────────────

def _write_waypoint_mission(drone, spec, filepath, ts_ms):
    """A Pilot 2 waypoint mission: every waypoint in both files, each with its
    photo actions, flown point to point with a stop at each one."""
    cam = _sel_cam(drone, spec)
    pts = spec.waypoints
    n = len(pts)
    for label, values in (('Terrain heights', spec.heights),
                          ('Waypoint headings', spec.headings),
                          ('Waypoint camera pitches', spec.gimbal_pitches)):
        if values is not None and len(values) != n:
            raise ValueError(f'{label} do not match the waypoints.')
    lat0 = sum(lat for _, lat in pts) / n
    lon0 = sum(lon for lon, _ in pts) / n
    # Written as Pilot 2 saves its own waypoint missions, so an import and a
    # save in Pilot 2 change nothing: no limit-area avoidance, curved
    # (useStraightLine 0) legs, which still run straight as the drone stops at
    # every waypoint, and in waylines.wpml a focus before each photo.
    template_config = _mission_config_xml(drone, spec, f'{lat0:.6f},{lon0:.6f},0.000000',
                                          avoid_limit_areas=False)
    waylines_config = _mission_config_xml(drone, spec, avoid_limit_areas=False)
    p = cam.payload_position_index
    groups = _waypoint_action_groups(cam, spec)
    wayline_groups = _waypoint_action_groups(cam, spec, focus=True)

    def point(i):
        height = spec.heights[i] if spec.heights is not None else None
        heading = spec.headings[i] if spec.headings is not None else None
        pitch = spec.gimbal_pitches[i] if spec.gimbal_pitches is not None else None
        return height, heading, pitch

    template_marks = '\n'.join(
        _template_waypoint(i, lon, lat, spec.altitude_m, spec.speed_ms, groups[i], *point(i))
        for i, (lon, lat) in enumerate(pts))
    wayline_marks = '\n'.join(
        _placemark(i, lon, lat, spec.altitude_m, spec.speed_ms,
                   ('\n' + wayline_groups[i]) if wayline_groups[i] else '', *point(i))
        for i, (lon, lat) in enumerate(pts))
    pitch_mode = 'usePointSetting' if spec.gimbal_pitches is not None else 'manual'
    template = f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="{_NS}">
  <Document>
    <wpml:createTime>{ts_ms}</wpml:createTime>
    <wpml:updateTime>{ts_ms}</wpml:updateTime>
{template_config}
    <Folder>
      <wpml:templateType>waypoint</wpml:templateType>
      <wpml:templateId>0</wpml:templateId>
      <wpml:waylineCoordinateSysParam>
        <wpml:coordinateMode>WGS84</wpml:coordinateMode>
        <wpml:heightMode>relativeToStartPoint</wpml:heightMode>
        <wpml:positioningType>GPS</wpml:positioningType>
      </wpml:waylineCoordinateSysParam>
      <wpml:autoFlightSpeed>{_decimal(spec.speed_ms)}</wpml:autoFlightSpeed>
      <wpml:globalHeight>{spec.altitude_m:.0f}</wpml:globalHeight>
      <wpml:caliFlightEnable>0</wpml:caliFlightEnable>
      <wpml:gimbalPitchMode>{pitch_mode}</wpml:gimbalPitchMode>
      <wpml:globalWaypointHeadingParam>
        <wpml:waypointHeadingMode>followWayline</wpml:waypointHeadingMode>
        <wpml:waypointHeadingAngle>0</wpml:waypointHeadingAngle>
        <wpml:waypointPoiPoint>0.000000,0.000000,0.000000</wpml:waypointPoiPoint>
        <wpml:waypointHeadingPoiIndex>0</wpml:waypointHeadingPoiIndex>
      </wpml:globalWaypointHeadingParam>
      <wpml:globalWaypointTurnMode>toPointAndStopWithDiscontinuityCurvature</wpml:globalWaypointTurnMode>
      <wpml:globalUseStraightLine>0</wpml:globalUseStraightLine>
{template_marks}
      <wpml:payloadParam>
        <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
        <wpml:imageFormat>{cam.image_format}</wpml:imageFormat>
      </wpml:payloadParam>
    </Folder>
  </Document>
</kml>
'''
    waylines = f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="{_NS}">
  <Document>
{waylines_config}
    <Folder>
      <wpml:templateId>0</wpml:templateId>
      <wpml:executeHeightMode>relativeToStartPoint</wpml:executeHeightMode>
      <wpml:waylineId>0</wpml:waylineId>
      <wpml:distance>0</wpml:distance>
      <wpml:duration>0</wpml:duration>
      <wpml:autoFlightSpeed>{_decimal(spec.speed_ms)}</wpml:autoFlightSpeed>
      <wpml:realTimeFollowSurfaceByFov>0</wpml:realTimeFollowSurfaceByFov>
{wayline_marks}
    </Folder>
  </Document>
</kml>
'''
    package_kmz(filepath, [
        ('wpmz/template.kml', template),
        ('wpmz/waylines.wpml', waylines),
    ])


def _waypoint_action_groups(cam, spec, focus=False):
    """One action-group block per waypoint ('' for none). Engine-planned
    flights (spec.actions) keep their exact actions; otherwise every waypoint
    takes a photo. The first waypoint always turns the camera to the mission
    pitch first (there is no start action group). With `focus`, each photo
    follows Pilot 2's centre-area focus, as Pilot 2 writes waylines.wpml."""
    n = len(spec.waypoints)
    if spec.actions is None:
        planned = {i: [{'type': 'take_photo'}] for i in range(n)}
    else:
        planned = {i: [] for i in range(n)}
        for action in spec.actions:
            index = action.get('waypoint_index') if isinstance(action, dict) else None
            if type(index) is not int or index not in planned:
                raise ValueError('Planned action does not match the flight waypoints.')
            planned[index].append(action)
    if not any(action.get('type') == 'rotate_camera' for action in planned[0]):
        planned[0].insert(0, {'type': 'rotate_camera', 'pitch_deg': spec.gimbal_pitch})
    return [_planned_group(i, cam, planned[i], spec.gimbal_pitch, focus) if planned[i] else ''
            for i in range(n)]


def _planned_group(index, cam, actions, gimbal_pitch, focus=False):
    """The actions at one waypoint, run in order when it is reached."""
    p = cam.payload_position_index
    blocks = []
    for action in actions:
        kind = action.get('type')
        action_id = len(blocks)
        if kind == 'rotate_camera':
            blocks.append(_gimbal_rotate_action(action_id, action.get('pitch_deg', gimbal_pitch), p,
                                                waypoint=True))
        elif kind == 'hover':
            blocks.append(f'''          <wpml:action>
            <wpml:actionId>{action_id}</wpml:actionId>
            <wpml:actionActuatorFunc>hover</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:hoverTime>{_decimal(action['duration_s'], 1)}</wpml:hoverTime>
            </wpml:actionActuatorFuncParam>
          </wpml:action>''')
        elif kind == 'take_photo':
            if focus:
                blocks.append(_focus_action(action_id, p))
            blocks.append(_take_photo_action(len(blocks), cam))
        else:
            raise ValueError('Unsupported planned action: %s.' % kind)
    return _action_group(index, '\n'.join(blocks))


def _focus_action(action_id, p):
    """Pilot 2's focus before a waypoint photo: the centre half of the frame."""
    return f'''          <wpml:action>
            <wpml:actionId>{action_id}</wpml:actionId>
            <wpml:actionActuatorFunc>focus</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:focusX>0.25</wpml:focusX>
              <wpml:focusY>0.25</wpml:focusY>
              <wpml:focusRegionWidth>0.5</wpml:focusRegionWidth>
              <wpml:focusRegionHeight>0.5</wpml:focusRegionHeight>
              <wpml:isPointFocus>0</wpml:isPointFocus>
              <wpml:isInfiniteFocus>0</wpml:isInfiniteFocus>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
              <wpml:isCalibrationFocus>0</wpml:isCalibrationFocus>
            </wpml:actionActuatorFuncParam>
          </wpml:action>'''


def _take_photo_action(action_id, cam):
    """takePhoto with the sensor's lens, so Pilot 2 saves the right photos
    (VIS, IR or both)."""
    return f'''          <wpml:action>
            <wpml:actionId>{action_id}</wpml:actionId>
            <wpml:actionActuatorFunc>takePhoto</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
              <wpml:useGlobalPayloadLensIndex>0</wpml:useGlobalPayloadLensIndex>
              <wpml:payloadLensIndex>{cam.image_format}</wpml:payloadLensIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>'''


def _action_group(index, body):
    return f'''        <wpml:actionGroup>
          <wpml:actionGroupId>{index}</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>{index}</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>reachPoint</wpml:actionTriggerType>
          </wpml:actionTrigger>
{body}
        </wpml:actionGroup>'''


def _heading_param(heading, indent):
    """waypointHeadingParam: follow the wayline, or turn smoothly to a fixed
    heading at this waypoint (an orbit faces its centre)."""
    pad = ' ' * indent
    if heading is None:     # as Pilot 2 writes it
        return f'''{pad}<wpml:waypointHeadingParam>
{pad}  <wpml:waypointHeadingMode>followWayline</wpml:waypointHeadingMode>
{pad}  <wpml:waypointHeadingAngle>0</wpml:waypointHeadingAngle>
{pad}  <wpml:waypointPoiPoint>0.000000,0.000000,0.000000</wpml:waypointPoiPoint>
{pad}  <wpml:waypointHeadingAngleEnable>0</wpml:waypointHeadingAngleEnable>
{pad}  <wpml:waypointHeadingPoiIndex>0</wpml:waypointHeadingPoiIndex>
{pad}</wpml:waypointHeadingParam>'''
    return f'''{pad}<wpml:waypointHeadingParam>
{pad}  <wpml:waypointHeadingMode>smoothTransition</wpml:waypointHeadingMode>
{pad}  <wpml:waypointHeadingAngle>{float(heading):.1f}</wpml:waypointHeadingAngle>
{pad}  <wpml:waypointPoiPoint>0.000000,0.000000,0.000000</wpml:waypointPoiPoint>
{pad}  <wpml:waypointHeadingAngleEnable>1</wpml:waypointHeadingAngleEnable>
{pad}  <wpml:waypointHeadingPathMode>followBadArc</wpml:waypointHeadingPathMode>
{pad}  <wpml:waypointHeadingPoiIndex>0</wpml:waypointHeadingPoiIndex>
{pad}</wpml:waypointHeadingParam>'''


def _template_waypoint(idx, lon, lat, alt, speed, action_group,
                       height=None, heading=None, pitch=None):
    """One waypoint Placemark of a waypoint template. Global height and heading
    apply unless this waypoint has its own (terrain follow, orbit)."""
    h = f'{alt:.0f}' if height is None else f'{float(height):.1f}'
    heading_xml = ('        <wpml:useGlobalHeadingParam>1</wpml:useGlobalHeadingParam>'
                   if heading is None else
                   '        <wpml:useGlobalHeadingParam>0</wpml:useGlobalHeadingParam>\n'
                   + _heading_param(heading, 8))
    pitch_xml = ('' if pitch is None else
                 f'\n        <wpml:gimbalPitchAngle>{_num(pitch)}</wpml:gimbalPitchAngle>')
    return f'''      <Placemark>
        <Point>
          <coordinates>{lon:.12f},{lat:.12f}</coordinates>
        </Point>
        <wpml:index>{idx}</wpml:index>
        <wpml:ellipsoidHeight>{h}</wpml:ellipsoidHeight>
        <wpml:height>{h}</wpml:height>
        <wpml:useGlobalHeight>{1 if height is None else 0}</wpml:useGlobalHeight>
        <wpml:useGlobalSpeed>1</wpml:useGlobalSpeed>
{heading_xml}
        <wpml:useGlobalTurnParam>1</wpml:useGlobalTurnParam>
        <wpml:useStraightLine>0</wpml:useStraightLine>{pitch_xml}
{action_group}
        <wpml:isRisky>0</wpml:isRisky>
      </Placemark>'''


# ── Shared blocks ──────────────────────────────────────────────────────────

def _mission_config_xml(drone, spec, take_off_ref=None, avoid_limit_areas=True):
    cam = _sel_cam(drone, spec)
    finish_action = _FINISH_ACTION.get(spec.finish_action, 'goHome')
    exit_on_rc_lost, rc_lost_action = _RC_LOST_ACTION.get(
        spec.rc_lost_action, ('executeLostAction', 'goBack'))
    # takeOffRefPoint (the planned launch point) appears only in template.kml, not
    # in waylines.wpml, matching a native Pilot 2 mapping2d mission.
    ref = (f'\n      <wpml:takeOffRefPoint>{take_off_ref}</wpml:takeOffRefPoint>'
           if take_off_ref else '')
    return f'''    <wpml:missionConfig>
      <wpml:flyToWaylineMode>safely</wpml:flyToWaylineMode>
      <wpml:finishAction>{finish_action}</wpml:finishAction>
      <wpml:exitOnRCLost>{exit_on_rc_lost}</wpml:exitOnRCLost>
      <wpml:executeRCLostAction>{rc_lost_action}</wpml:executeRCLostAction>
      <wpml:takeOffSecurityHeight>{spec.altitude_m:.0f}</wpml:takeOffSecurityHeight>{ref}
      <wpml:globalTransitionalSpeed>{_decimal(spec.speed_ms)}</wpml:globalTransitionalSpeed>
      <wpml:droneInfo>
        <wpml:droneEnumValue>{drone.drone_enum}</wpml:droneEnumValue>
        <wpml:droneSubEnumValue>{drone.drone_sub_enum}</wpml:droneSubEnumValue>
      </wpml:droneInfo>
      <wpml:waylineAvoidLimitAreaMode>{1 if avoid_limit_areas else 0}</wpml:waylineAvoidLimitAreaMode>
      <wpml:payloadInfo>
        <wpml:payloadEnumValue>{cam.payload_enum}</wpml:payloadEnumValue>
        <wpml:payloadSubEnumValue>{cam.payload_sub_enum}</wpml:payloadSubEnumValue>
        <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
      </wpml:payloadInfo>
    </wpml:missionConfig>'''


# ── System mode templates ──────────────────────────────────────────────────

def _surface_follow_xml(spec):
    """AGL: Pilot 2's terrain follow (surface follow), with the DSM packed in
    the KMZ, as in its own routes. Empty for ALT."""
    if spec.altitude_mode != 'agl':
        return ''
    dsm = (f"""
        <wpml:dsmFile>{_dsm_path(spec)}</wpml:dsmFile>""" if _dsm_path(spec) else '')
    return f"""
        <wpml:surfaceFollowModeEnable>1</wpml:surfaceFollowModeEnable>
        <wpml:isRealtimeSurfaceFollow>0</wpml:isRealtimeSurfaceFollow>
        <wpml:surfaceRelativeHeight>{spec.altitude_m:.0f}</wpml:surfaceRelativeHeight>{dsm}"""


def _template_kml(drone, spec, mission_config, ts_ms, front_pct, side_pct):
    cam = _sel_cam(drone, spec)
    # Smart Oblique: the same area route with the oblique gimbal pitch.
    oblique_pitch = (spec.dji_route or {}).get('gimbal_pitch_deg')
    coords = '\n'.join(f'                {lon:.9f},{lat:.9f},0'
                       for lon, lat in spec.polygon)
    alt = spec.altitude_m
    surface = _surface_follow_xml(spec)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="{_NS}">
  <Document>
    <wpml:author>{esc(spec.mission_name)}</wpml:author>
    <wpml:createTime>{ts_ms}</wpml:createTime>
    <wpml:updateTime>{ts_ms}</wpml:updateTime>
{mission_config}
    <Folder>
      <wpml:templateType>mapping2d</wpml:templateType>
      <wpml:templateId>0</wpml:templateId>
      <wpml:waylineCoordinateSysParam>
        <wpml:coordinateMode>WGS84</wpml:coordinateMode>
        <wpml:heightMode>relativeToStartPoint</wpml:heightMode>
        <wpml:globalShootHeight>{alt:.0f}</wpml:globalShootHeight>{surface}
      </wpml:waylineCoordinateSysParam>
      <wpml:autoFlightSpeed>{_decimal(spec.speed_ms)}</wpml:autoFlightSpeed>
      <Placemark>
        <wpml:caliFlightEnable>0</wpml:caliFlightEnable>
        <wpml:elevationOptimizeEnable>0</wpml:elevationOptimizeEnable>
        <wpml:smartObliqueEnable>{1 if oblique_pitch is not None else 0}</wpml:smartObliqueEnable>
        <wpml:quickOrthoMappingEnable>0</wpml:quickOrthoMappingEnable>
        <wpml:facadeWaylineEnable>0</wpml:facadeWaylineEnable>
        <wpml:isLookAtSceneSet>0</wpml:isLookAtSceneSet>
        <wpml:smartObliqueGimbalPitch>{_num(-45 if oblique_pitch is None else oblique_pitch)}</wpml:smartObliqueGimbalPitch>
        <wpml:shootType>{'distance' if spec.shoot_type == 'distance' else 'time'}</wpml:shootType>
        <wpml:direction>{_dji_direction(spec)}</wpml:direction>
        <wpml:margin>{spec.margin_m:.0f}</wpml:margin>
        <wpml:efficiencyFlightModeEnable>0</wpml:efficiencyFlightModeEnable>
        <wpml:doubleGridWaylineEnable>0</wpml:doubleGridWaylineEnable>
        <wpml:overlap>
          <wpml:orthoLidarOverlapH>{front_pct}</wpml:orthoLidarOverlapH>
          <wpml:orthoLidarOverlapW>{side_pct}</wpml:orthoLidarOverlapW>
          <wpml:orthoCameraOverlapH>{front_pct}</wpml:orthoCameraOverlapH>
          <wpml:orthoCameraOverlapW>{side_pct}</wpml:orthoCameraOverlapW>
        </wpml:overlap>
        <Polygon>
          <outerBoundaryIs>
            <LinearRing>
              <coordinates>
{coords}
              </coordinates>
            </LinearRing>
          </outerBoundaryIs>
        </Polygon>
        <wpml:ellipsoidHeight>{alt:.0f}</wpml:ellipsoidHeight>
        <wpml:height>{alt:.0f}</wpml:height>
      </Placemark>
      <wpml:payloadParam>
        <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
        <wpml:dewarpingEnable>0</wpml:dewarpingEnable>
        <wpml:returnMode>singleReturnFirst</wpml:returnMode>
        <wpml:samplingRate>240000</wpml:samplingRate>
        <wpml:scanningMode>nonRepetitive</wpml:scanningMode>
        <wpml:modelColoringEnable>0</wpml:modelColoringEnable>
        <wpml:imageFormat>{cam.image_format}</wpml:imageFormat>
      </wpml:payloadParam>
    </Folder>
  </Document>
</kml>
'''


def _template_kml_strip(drone, spec, mission_config, ts_ms, front_pct, side_pct):
    """template.kml for a linear (corridor) route: templateType mappingStrip.

    Carries the centre LineString plus leftExtend/rightExtend (the buffer covered
    each side) and both overlaps. Pilot 2 rebuilds the strip passes from these."""
    cam = _sel_cam(drone, spec)
    coords = '\n'.join(f'                {lon:.9f},{lat:.9f},0'
                       for lon, lat in spec.line)
    alt = spec.altitude_m
    extend = spec.buffer_m
    shoot = 'distance' if spec.shoot_type == 'distance' else 'time'
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="{_NS}">
  <Document>
    <wpml:author>{esc(spec.mission_name)}</wpml:author>
    <wpml:createTime>{ts_ms}</wpml:createTime>
    <wpml:updateTime>{ts_ms}</wpml:updateTime>
{mission_config}
    <Folder>
      <wpml:templateType>mappingStrip</wpml:templateType>
      <wpml:templateId>0</wpml:templateId>
      <wpml:waylineCoordinateSysParam>
        <wpml:coordinateMode>WGS84</wpml:coordinateMode>
        <wpml:heightMode>relativeToStartPoint</wpml:heightMode>
        <wpml:globalShootHeight>{alt:.0f}</wpml:globalShootHeight>{_surface_follow_xml(spec)}
      </wpml:waylineCoordinateSysParam>
      <wpml:autoFlightSpeed>{_decimal(spec.speed_ms)}</wpml:autoFlightSpeed>
      <Placemark>
        <wpml:caliFlightEnable>0</wpml:caliFlightEnable>
        <wpml:elevationOptimizeEnable>0</wpml:elevationOptimizeEnable>
        <wpml:quickOrthoMappingEnable>0</wpml:quickOrthoMappingEnable>
        <wpml:shootType>{shoot}</wpml:shootType>
        <wpml:direction>0</wpml:direction>
        <wpml:singleLineEnable>0</wpml:singleLineEnable>
        <wpml:cuttingDistance>1000</wpml:cuttingDistance>
        <wpml:boundaryOptimEnable>0</wpml:boundaryOptimEnable>
        <wpml:leftExtend>{extend:.0f}</wpml:leftExtend>
        <wpml:rightExtend>{extend:.0f}</wpml:rightExtend>
        <wpml:includeCenterEnable>0</wpml:includeCenterEnable>
        <wpml:efficiencyFlightModeEnable>0</wpml:efficiencyFlightModeEnable>
        <wpml:overlap>
          <wpml:orthoLidarOverlapH>{front_pct}</wpml:orthoLidarOverlapH>
          <wpml:orthoLidarOverlapW>{side_pct}</wpml:orthoLidarOverlapW>
          <wpml:orthoCameraOverlapH>{front_pct}</wpml:orthoCameraOverlapH>
          <wpml:orthoCameraOverlapW>{side_pct}</wpml:orthoCameraOverlapW>
        </wpml:overlap>
        <LineString>
          <coordinates>
{coords}
          </coordinates>
        </LineString>
        <wpml:ellipsoidHeight>{alt:.0f}</wpml:ellipsoidHeight>
        <wpml:height>{alt:.0f}</wpml:height>
        <wpml:stripMergedRegions>[]</wpml:stripMergedRegions>
        <wpml:stripUseTemplateAltitude>0</wpml:stripUseTemplateAltitude>
      </Placemark>
      <wpml:payloadParam>
        <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
        <wpml:dewarpingEnable>0</wpml:dewarpingEnable>
        <wpml:returnMode>singleReturnFirst</wpml:returnMode>
        <wpml:samplingRate>240000</wpml:samplingRate>
        <wpml:scanningMode>nonRepetitive</wpml:scanningMode>
        <wpml:modelColoringEnable>0</wpml:modelColoringEnable>
        <wpml:imageFormat>{cam.image_format}</wpml:imageFormat>
      </wpml:payloadParam>
    </Folder>
  </Document>
</kml>
'''


def _start_action_group(cam, gimbal_pitch):
    return f'''      <wpml:startActionGroup>
        <wpml:action>
          <wpml:actionId>0</wpml:actionId>
          <wpml:actionActuatorFunc>gimbalRotate</wpml:actionActuatorFunc>
          <wpml:actionActuatorFuncParam>
            <wpml:gimbalHeadingYawBase>aircraft</wpml:gimbalHeadingYawBase>
            <wpml:gimbalRotateMode>absoluteAngle</wpml:gimbalRotateMode>
            <wpml:gimbalPitchRotateEnable>1</wpml:gimbalPitchRotateEnable>
            <wpml:gimbalPitchRotateAngle>{gimbal_pitch:.0f}</wpml:gimbalPitchRotateAngle>
            <wpml:gimbalRollRotateEnable>0</wpml:gimbalRollRotateEnable>
            <wpml:gimbalRollRotateAngle>0</wpml:gimbalRollRotateAngle>
            <wpml:gimbalYawRotateEnable>1</wpml:gimbalYawRotateEnable>
            <wpml:gimbalYawRotateAngle>0</wpml:gimbalYawRotateAngle>
            <wpml:gimbalRotateTimeEnable>0</wpml:gimbalRotateTimeEnable>
            <wpml:gimbalRotateTime>10</wpml:gimbalRotateTime>
            <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
          </wpml:actionActuatorFuncParam>
        </wpml:action>
        <wpml:action>
          <wpml:actionId>1</wpml:actionId>
          <wpml:actionActuatorFunc>hover</wpml:actionActuatorFunc>
          <wpml:actionActuatorFuncParam>
            <wpml:hoverTime>0.5</wpml:hoverTime>
          </wpml:actionActuatorFuncParam>
        </wpml:action>
        <wpml:action>
          <wpml:actionId>2</wpml:actionId>
          <wpml:actionActuatorFunc>setFocusType</wpml:actionActuatorFunc>
          <wpml:actionActuatorFuncParam>
            <wpml:cameraFocusType>manual</wpml:cameraFocusType>
            <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
          </wpml:actionActuatorFuncParam>
        </wpml:action>
        <wpml:action>
          <wpml:actionId>3</wpml:actionId>
          <wpml:actionActuatorFunc>focus</wpml:actionActuatorFunc>
          <wpml:actionActuatorFuncParam>
            <wpml:focusX>0</wpml:focusX>
            <wpml:focusY>0</wpml:focusY>
            <wpml:focusRegionWidth>0</wpml:focusRegionWidth>
            <wpml:focusRegionHeight>0</wpml:focusRegionHeight>
            <wpml:isPointFocus>0</wpml:isPointFocus>
            <wpml:isInfiniteFocus>1</wpml:isInfiniteFocus>
            <wpml:payloadPositionIndex>{cam.payload_position_index}</wpml:payloadPositionIndex>
            <wpml:isCalibrationFocus>0</wpml:isCalibrationFocus>
          </wpml:actionActuatorFuncParam>
        </wpml:action>
        <wpml:action>
          <wpml:actionId>4</wpml:actionId>
          <wpml:actionActuatorFunc>hover</wpml:actionActuatorFunc>
          <wpml:actionActuatorFuncParam>
            <wpml:hoverTime>1</wpml:hoverTime>
          </wpml:actionActuatorFuncParam>
        </wpml:action>
      </wpml:startActionGroup>'''


def _gimbal_rotate_action(action_id, pitch, p, waypoint=False):
    """A gimbalRotate action block, as used inside the photo groups. In a
    waypoint mission it has no yaw base and a rotate time of 0, as Pilot 2
    writes it."""
    yaw_base = ('' if waypoint else
                '\n              <wpml:gimbalHeadingYawBase>aircraft</wpml:gimbalHeadingYawBase>')
    return f'''          <wpml:action>
            <wpml:actionId>{action_id}</wpml:actionId>
            <wpml:actionActuatorFunc>gimbalRotate</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>{yaw_base}
              <wpml:gimbalRotateMode>absoluteAngle</wpml:gimbalRotateMode>
              <wpml:gimbalPitchRotateEnable>1</wpml:gimbalPitchRotateEnable>
              <wpml:gimbalPitchRotateAngle>{_num(pitch)}</wpml:gimbalPitchRotateAngle>
              <wpml:gimbalRollRotateEnable>0</wpml:gimbalRollRotateEnable>
              <wpml:gimbalRollRotateAngle>0</wpml:gimbalRollRotateAngle>
              <wpml:gimbalYawRotateEnable>0</wpml:gimbalYawRotateEnable>
              <wpml:gimbalYawRotateAngle>0</wpml:gimbalYawRotateAngle>
              <wpml:gimbalRotateTimeEnable>0</wpml:gimbalRotateTimeEnable>
              <wpml:gimbalRotateTime>{0 if waypoint else 10}</wpml:gimbalRotateTime>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>'''


def _photo_action_group(cam, last_index, shoot_interval, gimbal_pitch):
    """The two per-point action groups a native mapping2d mission places on the
    first waypoint: a betweenAdjacentPoints group (lock gimbal, hold nadir, start
    the interval capture) and a multipleTiming group, at the same interval, that
    re-asserts nadir."""
    p = cam.payload_position_index
    interval = _decimal(shoot_interval)
    return f'''        <wpml:actionGroup>
          <wpml:actionGroupId>0</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>0</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{last_index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>betweenAdjacentPoints</wpml:actionTriggerType>
          </wpml:actionTrigger>
          <wpml:action>
            <wpml:actionId>0</wpml:actionId>
            <wpml:actionActuatorFunc>gimbalAngleLock</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
{_gimbal_rotate_action(1, gimbal_pitch, p)}
          <wpml:action>
            <wpml:actionId>2</wpml:actionId>
            <wpml:actionActuatorFunc>startTimeLapse</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
              <wpml:useGlobalPayloadLensIndex>0</wpml:useGlobalPayloadLensIndex>
              <wpml:payloadLensIndex>{cam.image_format}</wpml:payloadLensIndex>
              <wpml:minShootInterval>{interval}</wpml:minShootInterval>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
        </wpml:actionGroup>
        <wpml:actionGroup>
          <wpml:actionGroupId>1</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>0</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{last_index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>multipleTiming</wpml:actionTriggerType>
            <wpml:actionTriggerParam>{interval}</wpml:actionTriggerParam>
          </wpml:actionTrigger>
{_gimbal_rotate_action(0, gimbal_pitch, p)}
        </wpml:actionGroup>'''


def _oblique_points(spec):
    """Smart Oblique values for every route point, or None for another route.
    Terrain points (AGL) added inside a piece fly its views and speed."""
    planned = (spec.dji_route or {}).get('oblique_points')
    if not planned:
        return None
    out, index, last = [], 0, None
    for lon, lat in spec.waypoints:
        if index < len(planned) and _haversine((lon, lat), planned[index]['position']) < 0.01:
            last = planned[index]
            out.append(last)
            index += 1
        else:
            out.append({'speed_m_s': last['speed_m_s'] if last else spec.speed_ms,
                        'views': last['views'] if last and not last['line_end'] else [],
                        'line_end': False})
    return out


def _oblique_view_group(group_id, index, views, p):
    """Lock the gimbal and cycle `views` from point `index` to the next."""
    points = '\n'.join(f'''              <wpml:smartObliquePoint>
                <wpml:smartObliqueRunningTime>0</wpml:smartObliqueRunningTime>
                <wpml:smartObliqueStayTime>{_decimal(stay, 9)}</wpml:smartObliqueStayTime>
                <wpml:smartObliqueEulerPitch>{_num(pitch)}</wpml:smartObliqueEulerPitch>
                <wpml:smartObliqueEulerRoll>0</wpml:smartObliqueEulerRoll>
                <wpml:smartObliqueEulerYaw>{_num(yaw)}</wpml:smartObliqueEulerYaw>
              </wpml:smartObliquePoint>''' for pitch, yaw, stay in views)
    return f'''        <wpml:actionGroup>
          <wpml:actionGroupId>{group_id}</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>{index}</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{index + 1}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>betweenAdjacentPoints</wpml:actionTriggerType>
          </wpml:actionTrigger>
          <wpml:action>
            <wpml:actionId>0</wpml:actionId>
            <wpml:actionActuatorFunc>gimbalAngleLock</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
          <wpml:action>
            <wpml:actionId>1</wpml:actionId>
            <wpml:actionActuatorFunc>startSmartOblique</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:smartObliqueCycleMode>unlimited</wpml:smartObliqueCycleMode>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
{points}
            </wpml:actionActuatorFuncParam>
          </wpml:action>
        </wpml:actionGroup>'''


def _oblique_stop_group(group_id, index, p):
    """At a line end: stop the view cycle and unlock the gimbal."""
    return f'''        <wpml:actionGroup>
          <wpml:actionGroupId>{group_id}</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>{index}</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>reachPoint</wpml:actionTriggerType>
          </wpml:actionTrigger>
          <wpml:action>
            <wpml:actionId>0</wpml:actionId>
            <wpml:actionActuatorFunc>stopSmartOblique</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
          <wpml:action>
            <wpml:actionId>1</wpml:actionId>
            <wpml:actionActuatorFunc>gimbalAngleUnlock</wpml:actionActuatorFunc>
          </wpml:action>
        </wpml:actionGroup>'''


def _waylines_oblique(drone, spec, mission_config, oblique, dampings):
    """waylines.wpml for a Smart Oblique route, as Pilot 2 writes its own: no
    timed capture; each piece cycles its gimbal views at its own speed, and
    each line end stops them."""
    cam = _sel_cam(drone, spec)
    p = cam.payload_position_index
    pts = spec.waypoints
    last = len(pts) - 1
    route = spec.dji_route or {}
    blocks, group_id = [], 0
    for i, (lon, lat) in enumerate(pts):
        groups = ''
        point = oblique[i]
        if point['views'] and i < last:
            groups += '\n' + _oblique_view_group(group_id, i, point['views'], p)
            group_id += 1
        if point['line_end']:
            groups += '\n' + _oblique_stop_group(group_id, i, p)
            group_id += 1
        heading = _bearing(pts[i], pts[i + 1]) if i < last else None
        height = spec.heights[i] if spec.heights else spec.altitude_m
        blocks.append(_route_placemark(i, lon, lat, height, point['speed_m_s'],
                                       groups, heading, stop=i in (0, last),
                                       damping=dampings[i]))
    marks = '\n'.join(blocks)
    height_mode = ('WGS84' if spec.altitude_mode == 'agl' and spec.heights
                   else 'relativeToStartPoint')
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="{_NS}">
  <Document>
{mission_config}
    <Folder>
      <wpml:templateId>0</wpml:templateId>
      <wpml:executeHeightMode>{height_mode}</wpml:executeHeightMode>
      <wpml:waylineId>0</wpml:waylineId>
      <wpml:distance>{_decimal(route.get('distance_m', 0))}</wpml:distance>
      <wpml:duration>{_decimal(route.get('duration_s', 0))}</wpml:duration>
      <wpml:autoFlightSpeed>{_decimal(spec.speed_ms)}</wpml:autoFlightSpeed>
{_start_action_group(cam, -90)}
      <wpml:realTimeFollowSurfaceByFov>0</wpml:realTimeFollowSurfaceByFov>
{marks}
    </Folder>
  </Document>
</kml>
'''


def _distance_photo_groups(cam, last_index, photo_spacing, gimbal_pitch):
    """Distance Interval Shot, as Pilot 2 writes it: lock the gimbal between
    points, and every `photo_spacing` metres hold nadir and shoot."""
    p = cam.payload_position_index
    rotate = _gimbal_rotate_action(0, gimbal_pitch, p).replace(
        '<wpml:gimbalYawRotateEnable>0<', '<wpml:gimbalYawRotateEnable>1<')
    return f'''        <wpml:actionGroup>
          <wpml:actionGroupId>0</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>0</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{last_index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>betweenAdjacentPoints</wpml:actionTriggerType>
          </wpml:actionTrigger>
          <wpml:action>
            <wpml:actionId>0</wpml:actionId>
            <wpml:actionActuatorFunc>gimbalAngleLock</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
        </wpml:actionGroup>
        <wpml:actionGroup>
          <wpml:actionGroupId>1</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>0</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{last_index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>multipleDistance</wpml:actionTriggerType>
            <wpml:actionTriggerParam>{_decimal(photo_spacing)}</wpml:actionTriggerParam>
          </wpml:actionTrigger>
{rotate}
          <wpml:action>
            <wpml:actionId>1</wpml:actionId>
            <wpml:actionActuatorFunc>startContinuousShooting</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
              <wpml:useGlobalPayloadLensIndex>0</wpml:useGlobalPayloadLensIndex>
              <wpml:payloadLensIndex>{cam.image_format}</wpml:payloadLensIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
        </wpml:actionGroup>'''


def _stop_capture_group(cam, last_index, continuous=False):
    """The reachPoint group a native route places on its last waypoint: stop
    the interval (or distance) capture and unlock the gimbal."""
    p = cam.payload_position_index
    stop = 'stopContinuousShooting' if continuous else 'stopTimeLapse'
    return f'''        <wpml:actionGroup>
          <wpml:actionGroupId>2</wpml:actionGroupId>
          <wpml:actionGroupStartIndex>{last_index}</wpml:actionGroupStartIndex>
          <wpml:actionGroupEndIndex>{last_index}</wpml:actionGroupEndIndex>
          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>
          <wpml:actionTrigger>
            <wpml:actionTriggerType>reachPoint</wpml:actionTriggerType>
          </wpml:actionTrigger>
          <wpml:action>
            <wpml:actionId>0</wpml:actionId>
            <wpml:actionActuatorFunc>{stop}</wpml:actionActuatorFunc>
            <wpml:actionActuatorFuncParam>
              <wpml:payloadPositionIndex>{p}</wpml:payloadPositionIndex>
              <wpml:payloadLensIndex>{cam.image_format}</wpml:payloadLensIndex>
            </wpml:actionActuatorFuncParam>
          </wpml:action>
          <wpml:action>
            <wpml:actionId>1</wpml:actionId>
            <wpml:actionActuatorFunc>gimbalAngleUnlock</wpml:actionActuatorFunc>
          </wpml:action>
        </wpml:actionGroup>'''


def _placemark(idx, lon, lat, alt, speed, action_groups_xml,
               height=None, heading=None, pitch=None):
    """One executed waypoint in a Waypoint-mode waylines.wpml. A waypoint may
    carry its own height (terrain follow), heading (orbit) and camera pitch."""
    h = f'{alt:.0f}' if height is None else f'{float(height):.1f}'
    return f'''      <Placemark>
        <Point>
          <coordinates>{lon:.12f},{lat:.12f}</coordinates>
        </Point>
        <wpml:index>{idx}</wpml:index>
        <wpml:executeHeight>{h}</wpml:executeHeight>
        <wpml:waypointSpeed>{_decimal(speed)}</wpml:waypointSpeed>
{_heading_param(heading, 8)}
        <wpml:waypointTurnParam>
          <wpml:waypointTurnMode>toPointAndStopWithDiscontinuityCurvature</wpml:waypointTurnMode>
          <wpml:waypointTurnDampingDist>0</wpml:waypointTurnDampingDist>
        </wpml:waypointTurnParam>
        <wpml:useStraightLine>0</wpml:useStraightLine>{action_groups_xml}
        <wpml:waypointGimbalHeadingParam>
          <wpml:waypointGimbalPitchAngle>{0 if pitch is None else _num(pitch)}</wpml:waypointGimbalPitchAngle>
          <wpml:waypointGimbalYawAngle>0</wpml:waypointGimbalYawAngle>
        </wpml:waypointGimbalHeadingParam>
        <wpml:isRisky>0</wpml:isRisky>
        <wpml:waypointWorkType>0</wpml:waypointWorkType>
      </Placemark>'''


def _dsm_path(spec):
    """Where an AGL route's DSM goes in the KMZ (as Pilot 2 stores its own), or
    None without one."""
    if spec.altitude_mode != 'agl' or not spec.dsm:
        return None
    return 'wpmz/res/dsm/' + spec.dsm[0]


def _route_placemark(idx, lon, lat, alt, speed, action_groups_xml, heading, stop, damping=10.0):
    """One System-mode route point in waylines.wpml, as Pilot 2 writes its own:
    the first and last points stop, the others are coordinated turns, and each
    point faces the next one (the last has no heading)."""
    turn = (('toPointAndStopWithDiscontinuityCurvature', 0) if stop
            else ('coordinateTurn', _decimal(damping)))
    angle, enabled = ('0', 0) if heading is None else (_decimal(heading), 1)
    return f'''      <Placemark>
        <Point>
          <coordinates>{lon:.12f},{lat:.12f}</coordinates>
        </Point>
        <wpml:index>{idx}</wpml:index>
        <wpml:executeHeight>{_decimal(alt, 2)}</wpml:executeHeight>
        <wpml:waypointSpeed>{_decimal(speed)}</wpml:waypointSpeed>
        <wpml:waypointHeadingParam>
          <wpml:waypointHeadingMode>followWayline</wpml:waypointHeadingMode>
          <wpml:waypointHeadingAngle>{angle}</wpml:waypointHeadingAngle>
          <wpml:waypointPoiPoint>0.000000,0.000000,0.000000</wpml:waypointPoiPoint>
          <wpml:waypointHeadingAngleEnable>{enabled}</wpml:waypointHeadingAngleEnable>
          <wpml:waypointHeadingPathMode>followBadArc</wpml:waypointHeadingPathMode>
          <wpml:waypointHeadingPoiIndex>0</wpml:waypointHeadingPoiIndex>
        </wpml:waypointHeadingParam>
        <wpml:waypointTurnParam>
          <wpml:waypointTurnMode>{turn[0]}</wpml:waypointTurnMode>
          <wpml:waypointTurnDampingDist>{turn[1]}</wpml:waypointTurnDampingDist>
        </wpml:waypointTurnParam>
        <wpml:useStraightLine>1</wpml:useStraightLine>{action_groups_xml}
        <wpml:waypointGimbalHeadingParam>
          <wpml:waypointGimbalPitchAngle>0</wpml:waypointGimbalPitchAngle>
          <wpml:waypointGimbalYawAngle>0</wpml:waypointGimbalYawAngle>
        </wpml:waypointGimbalHeadingParam>
        <wpml:isRisky>0</wpml:isRisky>
        <wpml:waypointWorkType>0</wpml:waypointWorkType>
      </Placemark>'''


def _waylines_wpml(drone, spec, mission_config, shoot_interval):
    """waylines.wpml for a System route, in the form Pilot 2 writes for its own
    area and linear routes. Distance and duration are Pilot 2's estimates when
    the engine planned the route, else 0 (Pilot 2 fills them on its next save)."""
    cam = _sel_cam(drone, spec)
    pts = spec.waypoints
    last = len(pts) - 1
    route = spec.dji_route or {}
    dampings = _turn_dampings(pts)
    oblique = _oblique_points(spec)
    if oblique is not None:
        return _waylines_oblique(drone, spec, mission_config, oblique, dampings)
    distance_shoot = spec.shoot_type == 'distance'
    photo_spacing = route.get('shot_spacing_m') or (
        cam.footprint_along(spec.altitude_m) * (1.0 - spec.front_overlap))
    blocks = []
    for i, (lon, lat) in enumerate(pts):
        groups = ''
        if i == 0:
            groups += '\n' + (_distance_photo_groups(cam, last, photo_spacing, spec.gimbal_pitch)
                               if distance_shoot else
                               _photo_action_group(cam, last, shoot_interval, spec.gimbal_pitch))
        if i == last and last > 0:
            groups += '\n' + _stop_capture_group(cam, last, continuous=distance_shoot)
        heading = _bearing(pts[i], pts[i + 1]) if i < last else None
        # Terrain follow (AGL): each point's own WGS84 height (ground + altitude).
        height = spec.heights[i] if spec.heights else spec.altitude_m
        blocks.append(_route_placemark(i, lon, lat, height, spec.speed_ms,
                                       groups, heading, stop=i in (0, last),
                                       damping=dampings[i]))
    marks = '\n'.join(blocks)
    # Pilot 2 reads an AGL route's heights as WGS84 (its own AGL routes are
    # DSM ground + altitude); relative heights would sit about 1 km too low.
    height_mode = ('WGS84' if spec.altitude_mode == 'agl' and spec.heights
                   else 'relativeToStartPoint')
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="{_NS}">
  <Document>
{mission_config}
    <Folder>
      <wpml:templateId>0</wpml:templateId>
      <wpml:executeHeightMode>{height_mode}</wpml:executeHeightMode>
      <wpml:waylineId>0</wpml:waylineId>
      <wpml:distance>{_decimal(route.get('distance_m', 0))}</wpml:distance>
      <wpml:duration>{_decimal(route.get('duration_s', 0))}</wpml:duration>
      <wpml:autoFlightSpeed>{_decimal(spec.speed_ms)}</wpml:autoFlightSpeed>
{_start_action_group(cam, spec.gimbal_pitch)}
      <wpml:realTimeFollowSurfaceByFov>0</wpml:realTimeFollowSurfaceByFov>
{marks}
    </Folder>
  </Document>
</kml>
'''
