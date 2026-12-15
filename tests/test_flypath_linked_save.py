"""QGIS-runtime regression for linked saves and conflict choices; no network."""
import importlib
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace, MethodType
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _NameField:
    """Stands in for the Mission Name line edit."""

    def __init__(self):
        self._text = ''

    def text(self):
        return self._text

    def setText(self, text):
        self._text = text


def test_linked_save():
    package = Path(__file__).resolve().parents[1].name
    try:
        module = importlib.import_module(package + '.flypath_dialog')
        library = importlib.import_module(package + '.flypath_library')
        controller = importlib.import_module(package + '.website_sync_controller')
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc
    sync = controller.flypath_sync
    planner = SimpleNamespace(
        _planning=module.PlanningLifecycle(),
        _website_link=None, _preview_layer_ids=['preview'], _missions=[[1]],
        _update_web_buttons=lambda: None,
        _website_payload=lambda name: {'name': name, 'settings': {'altitude': 80}},
        _run_web=lambda title, work, **kwargs: work('token-a'),
        _apply_website_mission=lambda mission: ([], ''),
        _mission_kind=lambda: '2d',
        missionNameEdit=_NameField(),
    )
    for name in ('_current_website_link', '_remember_website_mission',
                 '_on_send_to_website', '_resolve_website_conflict', '_on_load_from_website', '_forget_website_mission'):
        setattr(planner, name, MethodType(getattr(module.FlyPathDialog, name), planner))
    with patch.object(sync, 'load_token', return_value='token-a') as token, \
         patch.object(sync, 'load_base_url', return_value='https://example.test'), \
         patch.object(sync, 'push_mission', return_value={'id': 7, 'revision': 1, 'name': 'Survey', 'project_id': 2}) as create, \
         patch.object(sync, 'update_mission', return_value={'id': 7, 'revision': 2, 'name': 'Survey', 'project_id': 2}) as update, \
         patch.object(sync, 'list_library', return_value={'missions': [], 'projects': [{'id': 2, 'name': 'Survey'}]}) as projects, \
         patch.object(library, 'new_mission_details', return_value=('Survey', 2)) as details, \
         patch.object(controller.QMessageBox, 'question', return_value=controller._MB_NO) as question, \
         patch.object(controller.QMessageBox, 'information'), \
         patch.object(controller.QMessageBox, 'warning'), \
         patch.object(library, 'conflict_choice', return_value=None) as choice:
        assert planner._on_send_to_website()
        assert planner._website_link['id'] == 7
        assert planner._website_link['project_id'] == 2
        assert create.call_args.args[2]['project_id'] == 2
        assert planner._on_send_to_website()
        assert projects.call_count == 1, 'Linked updates do not load project choices'
        assert 'project_id' not in update.call_args.args[4], 'Updates cannot move missions'
        assert create.call_count == 1, 'Repeat save must update, not create'
        assert update.call_args.args[2:4] == (7, 1)
        assert planner._website_link['revision'] == 2
        assert planner.missionNameEdit.text() == 'Survey', 'The saved name fills Mission Name'

        # Renaming the mission here renames it on the website on Update.
        planner.missionNameEdit.setText('Renamed')
        update.return_value = {'id': 7, 'revision': 3, 'name': 'Renamed', 'project_id': 2}
        assert planner._on_send_to_website()
        assert update.call_args.args[4]['name'] == 'Renamed'
        assert planner._website_link['name'] == 'Renamed'

        previous = planner._website_link.copy()
        update.side_effect = sync.FlypathSyncError('Changed elsewhere', status=409)
        assert not planner._on_send_to_website()
        assert planner._website_link == previous
        assert planner._missions == [[1]]
        assert create.call_count == 1

        choice.return_value = 'reload'
        with patch.object(planner, '_on_load_from_website', return_value=True) as load:
            assert not planner._on_send_to_website()
            load.assert_not_called()  # default answer preserves local edits
            question.return_value = controller._MB_YES
            assert planner._on_send_to_website()
            load.assert_called_once_with(7)
        question.return_value = controller._MB_NO

        choice.return_value = 'copy'
        create.return_value = {'id': 8, 'revision': 1, 'name': 'Survey copy'}
        assert planner._on_send_to_website()
        assert create.call_count == 2
        assert planner._website_link['id'] == 8
        assert details.call_args.kwargs['project_id'] == 2, 'A copy starts in the linked project'

        previous = planner._website_link.copy()
        details.return_value = None
        assert not planner._on_send_to_website(save_as_new=True)
        assert create.call_count == 2
        assert planner._website_link == previous, 'Cancelling keeps the linked mission'
        details.return_value = ('Standalone copy', None)
        assert planner._on_send_to_website(save_as_new=True)
        assert 'project_id' not in create.call_args.args[2]

        projects.return_value = None
        assert not planner._on_send_to_website(save_as_new=True)
        assert create.call_count == 3, 'Failed project lookup must not create a mission'

        # Opening a mission establishes its ID/revision for the next edit.
        with patch.object(sync, 'get_mission', return_value={'id': 9, 'revision': 6, 'name': 'Opened'}):
            assert planner._on_load_from_website(9)
            assert planner._website_link['id'] == 9
            assert planner._website_link['revision'] == 6

        planner._forget_website_mission()
        assert planner._website_link is None
        planner._remember_website_mission({'id': 9, 'revision': 6, 'name': 'Opened'})
        token.return_value = 'token-b'
        assert planner._current_website_link() is None, 'Never update a link under another account'


def _concurrent_save(*, linked=True, failure=None, reset_local=False,
                     change_account=True, replace_link=False, edit_local=False):
    """Change the UI state while the real website worker is waiting."""
    package = Path(__file__).resolve().parents[1].name
    try:
        module = importlib.import_module(package + '.flypath_dialog')
        library = importlib.import_module(package + '.flypath_library')
        controller = importlib.import_module(package + '.website_sync_controller')
        from qgis.PyQt.QtCore import QTimer
    except ImportError as exc:
        raise unittest.SkipTest('Requires a configured QGIS Python runtime') from exc

    credentials = {'token': 'token-a'}
    released = threading.Event()
    worker_ids = []
    main_thread = threading.get_ident()
    result = {'id': 7, 'revision': 2 if linked else 1,
              'name': 'Saved mission', 'project_id': 2}
    planner = SimpleNamespace(
        _planning=module.PlanningLifecycle(),
        _website_link=None, _preview_layer_ids=['preview'], _missions=[[1]],
        _update_web_buttons=lambda: None,
        _website_payload=lambda name: {'name': name, 'settings': {'altitude': 80}},
        _web_token=lambda: credentials['token'],
        _mission_kind=lambda: '2d',
        missionNameEdit=_NameField(),
    )
    planner.missionNameEdit.setText('Local mission')
    for name in ('_run_web', '_current_website_link', '_remember_website_mission',
                 '_forget_website_mission', '_on_send_to_website', '_resolve_website_conflict'):
        setattr(planner, name, MethodType(getattr(controller.WebsiteSyncLifecycleMixin, name), planner))

    def network_write(_base_url, _token, *_args):
        worker_ids.append(threading.get_ident())
        assert released.wait(3), 'UI callback did not release the website worker'
        if failure is not None:
            raise failure
        return result

    def change_during_write():
        if reset_local:
            planner._forget_website_mission()
            planner._preview_layer_ids = []
            planner._missions = []
            planner.missionNameEdit.setText('New local mission')
        elif replace_link:
            planner._remember_website_mission(
                {'id': 99, 'revision': 4, 'name': 'Different mission', 'project_id': 2})
        elif edit_local:
            planner._sync_edit_generation = object()
            planner._missions = [[2]]
            planner.missionNameEdit.setText('Newer local name')
        elif change_account:
            credentials['token'] = 'token-b'
        released.set()

    def choose_new_mission(*_args, **_kwargs):
        QTimer.singleShot(0, change_during_write)
        return 'Saved mission', 2

    with patch.object(controller.flypath_sync, 'load_token', side_effect=lambda: credentials['token']), \
         patch.object(controller.flypath_sync, 'load_base_url', return_value='https://example.test'), \
         patch.object(controller.flypath_sync, 'save_token') as save_token, \
         patch.object(controller.flypath_sync, 'update_mission', side_effect=network_write) as update, \
         patch.object(controller.flypath_sync, 'push_mission', side_effect=network_write) as create, \
         patch.object(controller.flypath_sync, 'list_library', return_value={'projects': []}), \
         patch.object(library, 'new_mission_details', side_effect=choose_new_mission), \
         patch.object(library, 'conflict_choice') as conflict_choice, \
         patch.object(controller.QMessageBox, 'question', return_value=controller._MB_NO) as question, \
         patch.object(controller.QMessageBox, 'information') as information, \
         patch.object(controller.QMessageBox, 'warning') as warning:
        if linked:
            planner._remember_website_mission({'id': 7, 'revision': 1,
                                               'name': 'Local mission', 'project_id': 2})
            if not reset_local:
                QTimer.singleShot(0, change_during_write)
        saved = planner._on_send_to_website()
        assert worker_ids and worker_ids[0] != main_thread, 'Network write must run in QThread'
        return SimpleNamespace(planner=planner, credentials=credentials, saved=saved,
                               save_token=save_token, update=update, create=create,
                               question=question, information=information, warning=warning,
                               conflict_choice=conflict_choice)


def test_linked_save_discards_success_after_account_change():
    state = _concurrent_save()
    assert not state.saved
    assert state.planner._website_link is None
    assert state.planner.missionNameEdit.text() == 'Local mission'
    assert state.credentials['token'] == 'token-b'
    state.save_token.assert_not_called()
    state.update.assert_called_once()
    state.question.assert_not_called()
    notices = [str(arg) for call in state.warning.call_args_list + state.information.call_args_list
               for arg in call.args]
    assert any('saved' in notice.lower() for notice in notices), 'Completed remote write must be reported'


def test_linked_save_preserves_replacement_token_after_late_unauthorized():
    package = Path(__file__).resolve().parents[1].name
    sync = importlib.import_module(package + '.flypath_sync')
    state = _concurrent_save(failure=sync.FlypathSyncError('Expired token', status=401))
    assert not state.saved
    assert state.credentials['token'] == 'token-b'
    state.save_token.assert_not_called()
    assert state.planner._website_link is None
    state.question.assert_not_called()


def test_create_discards_success_after_local_reset():
    state = _concurrent_save(linked=False, reset_local=True)
    assert not state.saved
    assert state.planner._website_link is None
    assert state.planner.missionNameEdit.text() == 'New local mission'
    state.create.assert_called_once()
    state.question.assert_not_called()
    notices = [str(arg) for call in state.warning.call_args_list + state.information.call_args_list
               for arg in call.args]
    assert any('saved' in notice.lower() for notice in notices), 'Completed remote create must be reported'


def test_linked_save_applies_success_when_context_is_unchanged():
    state = _concurrent_save(change_account=False)
    assert state.saved is True
    assert state.planner._website_link['id'] == 7
    assert state.planner._website_link['revision'] == 2
    assert state.planner.missionNameEdit.text() == 'Saved mission'
    state.update.assert_called_once()
    state.question.assert_called_once()
    state.save_token.assert_not_called()


def test_linked_save_keeps_edits_and_advances_revision():
    state = _concurrent_save(change_account=False, edit_local=True)
    assert state.saved is True
    assert state.planner._website_link['id'] == 7
    assert state.planner._website_link['revision'] == 2
    assert state.planner._missions == [[2]]
    assert state.planner.missionNameEdit.text() == 'Newer local name'
    state.question.assert_not_called()
    assert any('Save again' in str(arg) for call in state.information.call_args_list
               for arg in call.args)
    package = Path(__file__).resolve().parents[1].name
    controller = importlib.import_module(package + '.website_sync_controller')
    with patch.object(controller.flypath_sync, 'load_token', return_value='token-a'), \
         patch.object(controller.flypath_sync, 'load_base_url', return_value='https://example.test'), \
         patch.object(controller.flypath_sync, 'update_mission', return_value={
             'id': 7, 'revision': 3, 'name': 'Newer local name'}) as update, \
         patch.object(controller.QMessageBox, 'question', return_value=controller._MB_NO):
        assert state.planner._on_send_to_website()
    assert update.call_args.args[3] == 2


def test_first_save_keeps_edits_and_links_created_mission():
    state = _concurrent_save(linked=False, change_account=False, edit_local=True)
    assert state.saved is True
    assert state.planner._website_link['id'] == 7
    assert state.planner._website_link['revision'] == 1
    assert state.planner.missionNameEdit.text() == 'Newer local name'
    state.create.assert_called_once()
    state.question.assert_not_called()


def test_linked_save_discards_success_after_link_replacement():
    state = _concurrent_save(change_account=False, replace_link=True)
    assert not state.saved
    assert state.planner._website_link['id'] == 99
    assert state.planner._website_link['revision'] == 4
    assert state.planner.missionNameEdit.text() == 'Local mission'
    state.question.assert_not_called()


def test_linked_save_ignores_late_conflict_after_account_change():
    package = Path(__file__).resolve().parents[1].name
    sync = importlib.import_module(package + '.flypath_sync')
    state = _concurrent_save(failure=sync.FlypathSyncError('Changed elsewhere', status=409))
    assert not state.saved
    state.conflict_choice.assert_not_called()
    assert state.credentials['token'] == 'token-b'
    state.save_token.assert_not_called()


def test_linked_save_ignores_late_incompatibility_after_account_change():
    package = Path(__file__).resolve().parents[1].name
    sync = importlib.import_module(package + '.flypath_sync')
    state = _concurrent_save(failure=sync.FlypathSyncError('Version mismatch', status=426))
    assert not state.saved
    assert not getattr(state.planner, '_sync_incompatible', False)
    assert state.credentials['token'] == 'token-b'
    state.save_token.assert_not_called()


if __name__ == '__main__':
    test_linked_save()
    print('Linked mission save check passed')
