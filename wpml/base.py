"""
wpml/base.py
------------
Plugin inputs and file storage for the engine WPML exporter.

`MissionSpec` bundles a mission's inputs, independent of drone or output format,
so the exporter takes one object instead of a long argument list. The file
helpers replace a mission atomically after serialization succeeds.
"""

import os
import tempfile

__all__ = ["MissionSpec", "package_kmz", "save_kmz"]

try:
    from ..flypath_engine.wpml import MissionSpec, package_kmz as _engine_package_kmz
except ImportError:  # Standalone imports in the pure-Python test suite.
    from flypath_engine.wpml import MissionSpec, package_kmz as _engine_package_kmz


def package_kmz(filepath, entries):
    """Atomically replace a .kmz with ordered ``(arcname, text)`` entries."""
    save_kmz(filepath, _engine_package_kmz(entries))


def save_kmz(filepath, content):
    """Atomically replace a mission file with already serialized KMZ bytes."""
    directory = os.path.dirname(os.path.abspath(filepath))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode='wb', dir=directory, prefix='.flypath-', suffix='.kmz',
                delete=False) as output:
            temporary = output.name
            output.write(content)
        os.replace(temporary, filepath)
        temporary = None
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
