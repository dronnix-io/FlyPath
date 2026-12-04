"""Battery count of a Pilot 2 System route out of one battery's reach."""

import ast
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from FlyPath import planning_adapter  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _launch_too_far():
    tree = ast.parse((ROOT / 'flypath_dialog.py').read_text(encoding='utf-8'))
    node = next(node for node in tree.body
                if isinstance(node, ast.FunctionDef) and node.name == '_launch_too_far')
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'flypath_dialog.py', 'exec'), namespace)
    return namespace['_launch_too_far']


def _area_request(**changes):
    area = json.loads((ROOT / 'tests/shared_engine/fixtures/reported-mission-126-input.json')
                      .read_text())['survey_area']['exterior']
    request = planning_adapter.build_enterprise_area_request(
        exterior=[(p['longitude_deg'], p['latitude_deg']) for p in area],
        drone_profile_id='matrice4e', altitude_m=80, speed_m_s=10, side_overlap_ratio=.7,
        front_overlap_ratio=.8, margin_m=0, automatic_direction=False, direction_deg=0,
        shoot_type='time', finish_action='Return to Home')
    request.update(changes)
    return request


def test_a_far_takeoff_warns_and_still_exports():
    far = {'latitude_deg': 52.0, 'longitude_deg': -114.0}
    result = planning_adapter.plan(_area_request(launch=far))
    assert _launch_too_far()(result)
    assert result['validation']['export_allowed'] is True
    assert result['statistics']['batteries_needed'] >= 1
    assert not _launch_too_far()(planning_adapter.plan(_area_request()))
