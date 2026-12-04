"""
wpml/base.py
------------
Shared pieces for the mission writers.

`MissionSpec` bundles a mission's inputs, independent of drone or output format,
so writers take one object instead of a long argument list. `esc` and
`package_kmz` are the XML/zip helpers every writer uses.
"""

import io
import os
import tempfile
import zipfile
from dataclasses import dataclass


@dataclass
class MissionSpec:
    """Everything a writer needs to emit a mission, drone/format independent."""
    waypoints: list                  # [(lon, lat), ...] in WGS84 (flight-line turns)
    altitude_m: float
    speed_ms: float
    finish_action: str               # human label, e.g. 'Return to Home'
    rc_lost_action: str              # human label
    gimbal_pitch: float = -90.0
    mission_name: str = 'FlyPath Mission'
    create_time_ms: int = None       # preserve an existing mission's date, or None
    # Enterprise mapping2d needs the survey boundary and planned overlaps; Pilot 2
    # rebuilds the grid from these. Ignored by the consumer waypoint writer.
    polygon: list = None             # [(lon, lat), ...] survey boundary in WGS84
    side_overlap: float = 0.7        # fraction 0..1
    front_overlap: float = 0.7       # fraction 0..1
    direction_deg: float = 0.0
    margin_m: float = 0.0
    # 'semi' (default): waypoints are flight-line turns; the pilot triggers
    # interval capture manually. 'full': every waypoint is a photo location and
    # the writer adds a takePhoto action to each (full-automatic 2D mapping).
    capture_mode: str = 'semi'
    # Engine-owned ordered actions for this flight. None keeps legacy behavior;
    # a list is serialized exactly by the consumer writer.
    actions: list = None
    # Terrain follow: per-waypoint executeHeight (metres, relative to the launch
    # point) so the drone holds a constant height above ground. None = a single
    # altitude for every waypoint (flat). When set, must match waypoints length.
    heights: list = None
    # Flight-path style for the consumer waypoint writer. True (default) = curved
    # (DJI-native), which survives a save/cloud-sync on the controller. False =
    # straight legs with a stop at each point, which map perfectly straight but
    # get reshuffled by DJI Fly on re-save (issue #13). Ignored by enterprise.
    curved_path: bool = True
    # Per-waypoint aircraft heading in degrees (-180..180], for missions that
    # must face a point, like an orbit around a centre. None = follow the
    # wayline (2D and corridor). When set, must match waypoints length.
    headings: list = None
    # Camera pitch per waypoint (multi-ring orbits); None uses gimbal_pitch.
    gimbal_pitches: list = None
    # ── Enterprise (DJI Pilot 2) only; ignored by the consumer writer ──
    # 'system': a mapping template Pilot 2 lays out itself (area, or linear
    # when `line` is set). 'waypoint': fly exactly these waypoints with a photo
    # at each one.
    enterprise_mode: str = 'system'
    # The selected sensor's label (multi-sensor drones); None = default camera.
    sensor_name: str = None
    # System-mode photo trigger: 'time' or 'distance' (Pilot 2 shootType).
    shoot_type: str = 'time'
    # System-mode corridor: centre line [(lon, lat), ...] and the half-width
    # covered each side (metres). With a line, the route is mappingStrip.
    line: list = None
    buffer_m: float = 0.0
    # System-mode area route planned by the engine's DJI Pilot 2 rules:
    # direction_deg (Pilot 2's clockwise bearing), shoot_interval_s, distance_m
    # and duration_s, written as they are. None derives what it can.
    dji_route: dict = None
    # System-mode area route altitude: 'alt' (above takeoff) or 'agl' (Pilot 2
    # terrain follow, surface follow from its own terrain data).
    altitude_mode: str = 'alt'
    # AGL: the DSM packed into the KMZ, as (file name, GeoTIFF bytes).
    dsm: tuple = None


def esc(text):
    """Minimal XML text escaping."""
    return (text.replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;'))


def package_kmz(filepath, entries):
    """Atomically replace a .kmz with ordered ``(arcname, text)`` entries."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for arc, content in entries:
            zf.writestr(arc, content)
    directory = os.path.dirname(os.path.abspath(filepath))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode='wb', dir=directory, prefix='.flypath-', suffix='.kmz',
                delete=False) as output:
            temporary = output.name
            output.write(buf.getvalue())
        os.replace(temporary, filepath)
        temporary = None
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
