"""DJI WPML adapter. `write_mission` saves the engine's serialized KMZ;
`MissionSpec` carries the mission inputs."""

from .base import MissionSpec
from .factory import write_mission

__all__ = ['MissionSpec', 'write_mission']
