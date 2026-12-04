"""AGL System terrain follow, run from the dialog source without Qt."""

import ast
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _dialog_method(name, namespace):
    tree = ast.parse((ROOT / 'flypath_dialog.py').read_text(encoding='utf-8'))
    dialog = next(node for node in tree.body
                  if isinstance(node, ast.ClassDef) and node.name == 'FlyPathDialog')
    method = next(node for node in dialog.body
                  if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(ROOT / 'flypath_dialog.py'),
                 'exec'), namespace)
    return namespace[name]


def _terrain_namespace():
    import importlib.util
    spec = importlib.util.spec_from_file_location('flypath_terrain_test', ROOT / 'terrain.py')
    terrain = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(terrain)
    return {'densify_by_terrain': terrain.densify_by_terrain,
            'heights_above_takeoff': terrain.heights_above_takeoff,
            '_AGL_MAX_POINTS': 4000, '_TerrainError': RuntimeError}


@pytest.mark.parametrize('route', [
    # Reported case: a leg in second place (a corridor pass after a bend,
    # or a Smart Oblique pass) with 100 m ground at both ends.
    [(0.0, 0.0), (0.0, 0.001), (0.01, 0.001), (0.01, 0.002)],
    # And a 2D connector leg.
    [(0.0, 0.0), (0.01, 0.0), (0.01, 0.001), (0.0, 0.001)],
])
def test_agl_samples_every_flown_leg(route):
    # A 200 m ridge across the middle of the second leg, 100 m elsewhere;
    # the other legs pass at least 55 m from it.
    middle = ((route[1][0] + route[2][0]) / 2, (route[1][1] + route[2][1]) / 2)

    def ground(lon, lat):
        near = math.hypot(lon - middle[0], lat - middle[1]) * 111_320 < 30
        return 300.0 if near else 100.0

    namespace = _terrain_namespace()
    method = _dialog_method('_agl_terrain_flights', namespace)
    dialog = SimpleNamespace(
        _missions=[route], _terrain=SimpleNamespace(sample=ground),
        terrainToleranceSpin=SimpleNamespace(value=lambda: 5.0),
        altitudeSpin=SimpleNamespace(value=lambda: 100.0),
        _block_terrain_export=lambda exc: pytest.fail(str(exc)))
    flights = method(dialog)
    assert max(flights[0]['ground']) == 300.0
