"""
hardware/models.py
------------------
Typed model for a drone and its integrated camera.

Every drone FlyPath supports has one fixed camera built into the aircraft
(consumer DJI Mini bodies, and enterprise bodies such as the Matrice 4E that
ship with their own mapping camera). There are no swappable payloads, so a
drone is fully described by its aircraft data plus that one camera.

These are plain dataclasses with no QGIS dependency, so they can be imported
and unit-tested outside a QGIS runtime.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Camera:
    """The camera integrated into a drone."""
    sensor_width_mm: float
    sensor_height_mm: float
    focal_length_mm: float
    image_width_px: int
    image_height_px: int
    # Minimum time (s) the camera needs between shots. It bounds fly-through
    # capture speed, and in full-automatic flight-time estimates no leg
    # between photos is shorter. ~2 s for the 12 MP Minis; confirm per drone.
    min_shoot_interval_s: float = 2.0
    # DJI payload identifiers, used by the enterprise (Pilot 2) WPML writer.
    # Consumer missions do not emit a payload block, so these stay at 0 there.
    payload_enum: int = 0
    payload_sub_enum: int = 0
    payload_position_index: int = 0
    # Label shown on the Sensor buttons (e.g. 'Wide', 'IR', 'Wide + IR',
    # 'RGB + Multispectral').
    # Single-camera drones keep the default.
    name: str = 'Wide'
    # Max flight speed (m/s) while this sensor captures, which can be lower
    # than the drone's own max (thermal or multispectral must fly slower).
    # None means the drone's max applies.
    max_speed_ms: float = None
    # DJI lens string this sensor captures, written into enterprise missions as
    # imageFormat and payloadLensIndex ('visable', 'ir', 'visable,ir',
    # 'visable,narrow_band'). Ignored by the consumer writer.
    image_format: str = 'visable'
    # The engine profile code that plans with this sensor (e.g. 'matrice4t-ir').
    # None for a single-camera drone, which plans with the drone's own code.
    code: str = None

    def footprint_across(self, altitude_m):
        """Ground footprint width (m) across the flight direction at altitude."""
        return altitude_m * self.sensor_width_mm / self.focal_length_mm

    def footprint_along(self, altitude_m):
        """Ground footprint length (m) along the flight direction at altitude."""
        return altitude_m * self.sensor_height_mm / self.focal_length_mm

    def gsd_cm_per_px(self, altitude_m):
        """Ground sample distance (cm/px) at the given altitude."""
        return (altitude_m * self.sensor_width_mm * 100.0) / (
            self.focal_length_mm * self.image_width_px)


def _combined(camera):
    """True for a capture option that saves photos from two cameras together:
    Wide + IR (imageFormat 'visable,ir' or 'wide,ir') or RGB + Multispectral
    ('visable,narrow_band')."""
    return len(camera.image_format.split(',')) > 1


# Drones whose DJI Pilot 2 Waypoint routes shoot with one camera: Pilot 2 offers
# no Wide + IR there and drops the second lens from a route on save (Mavic 3T,
# RC Plus 2, 2026-12-16). The Matrice 4T, 4TD, 3TD and 30T offer both cameras.
WAYPOINT_ONE_CAMERA = ('DJI Mavic 3T',)


@dataclass(frozen=True)
class Drone:
    """A drone body plus its integrated camera."""
    name: str
    category: str          # 'consumer' | 'enterprise'
    app: str               # 'DJI Fly' | 'DJI Pilot 2'
    drone_enum: int
    drone_sub_enum: int
    max_speed_ms: float
    battery_time_min: int
    camera: Camera
    info: str
    battery_safe_min: int = 0
    # Slowest allowed waypoint speed. Optional in the data (defaults to 1 m/s)
    # because not every drone documents a minimum.
    min_speed_ms: float = 1.0
    verified: str = ''
    # Whether the drone is offered in the UI. Kept in the registry (and tested)
    # even when False, so unfinished/unverified drones stay in the code but out
    # of the user's drop-down until they're ready.
    available: bool = True
    # Max transmission (signal) range in km under FCC, from DJI specs. Used to
    # bound the takeoff zone so the pilot stays within range. None = unknown.
    signal_range_km: float = None
    # The flypath.io DroneConfig.code for the same drone, used when a mission is
    # pushed to or pulled from the website (flypath_sync.py). None for a drone
    # the website does not offer, which makes the sync refuse rather than guess.
    website_code: str = None
    # Every selectable sensor, in display order. Empty means a single camera
    # (`camera`). Multi-sensor enterprise drones (Matrice 4T, Mavic 3M) list
    # each capture option; `camera` is always the first one.
    sensors: tuple = ()
    # DJI Pilot 2's waypoint motion, (acceleration m/s2, stop s, minimum per
    # photo point s), from the engine (flight_accounting.waypoint_motion): the
    # shared rule, or the profile's own pilot2_timing (Matrice 30 and 30T,
    # Matrice 4D and 4TD). None means the shared rule.
    waypoint_motion: tuple = None

    def available_sensors(self, waypoint=False):
        """All sensors as a tuple, always at least the default `camera`.

        With `waypoint`, only what a DJI Pilot 2 Waypoint route can shoot:
        every single camera, and Wide + IR where Pilot 2 offers both cameras
        (not on the drones in WAYPOINT_ONE_CAMERA). RGB + Multispectral is a
        mapping-route option only."""
        sensors = self.sensors if self.sensors else (self.camera,)
        if waypoint:
            sensors = tuple(s for s in sensors if self._waypoint_shoots(s))
        return sensors

    def _waypoint_shoots(self, sensor):
        """Whether a Pilot 2 Waypoint route can capture with this sensor."""
        if not _combined(sensor):
            return True
        return ('ir' in sensor.image_format.split(',')
                and self.name not in WAYPOINT_ONE_CAMERA)

    def sensor_by_name(self, name):
        """The sensor with this label, or the default `camera`."""
        for sensor in self.available_sensors():
            if sensor.name == name:
                return sensor
        return self.camera

    def profile_code(self, sensor_name=None):
        """The engine profile code that plans this drone with the named sensor:
        the sensor's own code for a multi-sensor drone, else the drone's."""
        sensor = self.sensor_by_name(sensor_name) if sensor_name else self.camera
        return sensor.code or self.website_code

    def speed_range(self):
        """(min, max) waypoint speed in m/s for this drone."""
        return self.min_speed_ms, self.max_speed_ms

    def grid_specs(self):
        """Minimal dict consumed by grid_planner.generate_flight_grid."""
        return {
            'focal_length_mm': self.camera.focal_length_mm,
            'sensor_width_mm': self.camera.sensor_width_mm,
        }
