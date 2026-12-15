"""Choose a supported DJI format and save engine-generated WPML."""

from .base import save_kmz

try:
    from ..flypath_engine.wpml import export_kmz
except ImportError:  # Standalone imports in the pure-Python test suite.
    from flypath_engine.wpml import export_kmz


_WRITERS = {'consumer': export_kmz, 'enterprise': export_kmz}


def write_mission(drone, spec, filepath):
    """Export a mission for a registered drone, then replace the file atomically."""
    if drone.category not in _WRITERS:
        raise ValueError(
            f'No mission writer for drone category {drone.category!r} '
            f'({drone.name}).')
    if not drone.website_code:
        raise ValueError(f'No engine profile for drone {drone.name!r}.')
    save_kmz(filepath, export_kmz(drone.website_code, spec))
