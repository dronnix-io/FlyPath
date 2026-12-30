"""FlyPath website save/load orchestration for the QGIS dialog."""
import datetime

from qgis.PyQt.QtCore import QEventLoop, QObject, QSettings, QThread, Qt, QUrl, pyqtSignal, pyqtSlot
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication,
    QInputDialog,
    QLineEdit,
    QMessageBox,
)
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsMessageLog,
    QgsPointXY,
    QgsProject,
)

from . import flypath_sync
from . import planning_adapter
from . import preview_layers
from . import survey_geometry
from .flypath_sync import FlypathSyncError
from .grid_planner import measure_route, measure_survey_area
from .hardware import registry

try:
    _WaitCursor = Qt.CursorShape.WaitCursor
    _MB_YES = QMessageBox.StandardButton.Yes
    _MB_NO = QMessageBox.StandardButton.No
except AttributeError:
    _WaitCursor = getattr(Qt, 'WaitCursor')
    _MB_YES = getattr(QMessageBox, 'Yes')
    _MB_NO = getattr(QMessageBox, 'No')


class _WebsiteCall(QObject):
    finished = pyqtSignal()

    def __init__(self, work, token):
        super().__init__()
        self.work = work
        self.token = token
        self.result = None
        self.error = None

    @pyqtSlot()
    def run(self):
        try:
            self.result = self.work(self.token)
        except Exception as exc:  # Re-raised on the UI thread below.
            self.error = exc
        self.finished.emit()


class _SyncContext:
    """Keep a single account and local mission across nested Qt event loops."""

    def __init__(self, planner, scope_only=False):
        self.scope_only = scope_only
        self.origin = flypath_sync.load_base_url()
        self.link = getattr(planner, '_website_link', None)
        self.account = self.link.get('account') if self.link and not scope_only else None
        self.generation = getattr(planner, '_sync_generation', None)
        self.connection_generation = getattr(planner, '_sync_connection_generation', None)
        self.missions = getattr(planner, '_missions', None)
        field = getattr(planner, 'missionNameEdit', None)
        self.name = field.text() if field is not None else None
        self.edit_generation = getattr(planner, '_sync_edit_generation', None)

    def edited(self, planner):
        field = getattr(planner, 'missionNameEdit', None)
        return (getattr(planner, '_missions', None) is not self.missions
                or (self.name is not None and field is not None and field.text() != self.name)
                or getattr(planner, '_sync_edit_generation', None) is not self.edit_generation)

    def current(self, planner):
        if (getattr(planner, '_sync_closed', False)
                or getattr(planner, '_sync_connection_generation', None) is not self.connection_generation
                or (not self.scope_only and (
                    getattr(planner, '_sync_generation', None) is not self.generation
                    or getattr(planner, '_website_link', None) is not self.link))):
            return False
        try:
            return (flypath_sync.load_base_url() == self.origin
                    and flypath_sync.account_key(self.origin, flypath_sync.load_token()) == self.account)
        except FlypathSyncError:
            return False


class WebsiteSyncLifecycleMixin:
    """Owns website credentials, linked saves, conflicts, and mission import."""

    def _forget_website_mission(self):
        self._sync_generation = object()  # A reset also replaces an unlinked mission.
        self._website_link = None
        self._update_web_buttons()

    def _current_website_link(self):
        link = getattr(self, '_website_link', None)
        if not link:
            return None
        try:
            scope = flypath_sync.account_key(flypath_sync.load_base_url(), flypath_sync.load_token())
        except FlypathSyncError:
            self._website_link = None
            return None
        if link and link['account'] != scope:
            self._website_link = None
            return None
        return link

    def _remember_website_mission(self, mission, scope=None):
        try:
            if scope is None:
                scope = flypath_sync.account_key(flypath_sync.load_base_url(), flypath_sync.load_token())
        except FlypathSyncError:
            self._website_link = None
            self._update_web_buttons()
            return
        self._website_link = {
            'id': mission.get('id'), 'revision': mission.get('revision'),
            'name': mission.get('name') or 'Mission',
            'project_id': mission.get('project_id'),
            'account': scope,
        }
        self._update_web_buttons()

    def _update_web_buttons(self):
        library = getattr(self, '_mission_library', None)
        if library is not None:
            library.update_buttons()

    def _web_token(self):
        """The token stored on this machine, asking for it once if there is
        none. Returns None when the pilot cancels the prompt."""
        from .flypath_credentials import unlock_storage
        parent = getattr(self, '_mission_library', None) or self
        try:
            origin = flypath_sync.load_base_url()
            unlock_storage()
            token = flypath_sync.load_token()
            if flypath_sync.load_base_url() != origin:
                raise FlypathSyncError('The FlyPath website changed while connecting. Retry Connect account for the new website.')
        except FlypathSyncError as exc:
            QMessageBox.warning(parent, 'FlyPath credentials', str(exc))
            self._update_web_buttons()
            return None
        if token:
            return token
        try:
            password = QLineEdit.EchoMode.Password
        except AttributeError:
            password = getattr(QLineEdit, 'Password')
        token, ok = QInputDialog.getText(
            getattr(self, '_mission_library', None) or self, 'FlyPath Token',
            'Connect to %s.\n\nChoose Plugin token in this website\'s account menu, generate a '
            'token,\nand paste it here. QGIS will store it in its encrypted '
            'authentication vault.\nIf a token expires or is revoked, reconnect '
            'with a new token;\nyour local plan is kept.\n\nToken:' % origin,
            password)
        token = (token or '').strip()
        if not (ok and token):
            return None
        try:
            if flypath_sync.load_base_url() != origin:
                raise FlypathSyncError('The FlyPath website changed while entering the token. Nothing was saved. Retry Connect account for the new website.')
            flypath_sync.save_token(token)
        except FlypathSyncError as exc:
            QMessageBox.warning(parent, 'FlyPath credentials', str(exc))
            self._update_web_buttons()
            return None
        return token

    def _run_web(self, title, work, *, raise_conflict=False, context=None,
                 writing=False, scope_only=False):
        """Run one website call off the UI thread with the sync controls disabled.
        Returns work()'s value, or None when it failed or was cancelled — the
        error is shown as a message box here so flypath_sync stays Qt-free."""
        if getattr(self, '_sync_closed', False):
            return None
        try:
            context = context or _SyncContext(self, scope_only=scope_only)
        except FlypathSyncError as exc:
            QMessageBox.warning(self, title, str(exc))
            return None
        if getattr(self, '_sync_incompatible', False):
            library = getattr(self, '_mission_library', None)
            if library is not None:
                library.show_sync_incompatible()
            else:
                QMessageBox.warning(self, title, flypath_sync.SYNC_MISMATCH_MESSAGE)
            return None
        token = self._web_token()
        if token is None or getattr(self, '_sync_closed', False):
            return None
        library = getattr(self, '_mission_library', None)
        if library is not None:
            library.setEnabled(False)
        QApplication.setOverrideCursor(_WaitCursor)
        try:
            account = flypath_sync.account_key(context.origin, token)
            if context.account is None:
                context.account = account
            if (context.account != account or not context.current(self)
                    or (not context.scope_only and context.edited(self))):
                raise FlypathSyncError('The FlyPath connection or mission changed before sending. '
                                       'No request was made. Check the mission and account, then retry.')
            thread = QThread()
            call = _WebsiteCall(work, token)
            call.moveToThread(thread)
            loop = QEventLoop()
            thread.started.connect(call.run)
            call.finished.connect(thread.quit)
            call.finished.connect(loop.quit)
            thread.start()
            loop.exec()
            thread.wait()
            if not context.current(self):
                # Even errors belong to the old request. In particular a late
                # 401 must never clear credentials for a replacement account.
                closed = getattr(self, '_sync_closed', False)
                if not closed and getattr(self, '_website_link', None) is context.link and context.link:
                    self._current_website_link()
                if writing and call.error is None:
                    notice = ('The mission was saved to the original FlyPath account. '
                              'The current plan was not linked or renamed. '
                              'Refresh My missions in the original account to find the save.')
                    if closed:
                        QgsMessageLog.logMessage(notice, 'FlyPath')
                    else:
                        QMessageBox.information(self, title, notice)
                return None
            if call.error is not None:
                raise call.error
            return call.result
        except FlypathSyncError as exc:
            if exc.status == 426:
                self._sync_incompatible = True
                if library is not None:
                    library.show_sync_incompatible()
                    return None
            if exc.status == 401:
                # The token is gone or was regenerated: forget it so the next
                # attempt asks for the new one instead of failing again.
                self._website_link = None
                try:
                    flypath_sync.save_token('')
                except FlypathSyncError as storage_error:
                    QMessageBox.warning(self, 'FlyPath credentials', str(storage_error))
            if exc.status == 409 and raise_conflict:
                raise
            QMessageBox.warning(self, title, str(exc))
            return None
        finally:
            QApplication.restoreOverrideCursor()
            if not getattr(self, '_sync_closed', False):
                if library is not None:
                    library.setEnabled(True)
                self._update_web_buttons()

    def _on_send_to_website(self, save_as_new=False):
        """Save the linked mission, or explicitly create and link a new one."""
        if self._planning.save_requires_regeneration():
            QMessageBox.warning(
                self, 'Regeneration Required',
                'The saved route no longer matches the editable settings. Choose '
                'Preview to regenerate it before saving to FlyPath.')
            return False
        if not (self._preview_layer_ids and self._missions):
            QMessageBox.information(self, 'Preview First', 'Preview the mission on the map before saving it to FlyPath.')
            return
        link = self._current_website_link()
        updating = bool(link and not save_as_new)
        # The Mission Name is the website name: an Update renames the linked
        # mission when it was renamed here, and a new mission starts from it.
        typed = self.missionNameEdit.text().strip()
        name = (typed or (link['name'] if link else
                          'QGIS ' + datetime.datetime.now().strftime('%Y-%m-%d %H:%M')))
        parent = getattr(self, '_mission_library', None) or self
        try:
            context = _SyncContext(self)
            base_url = context.origin
        except FlypathSyncError as exc:
            QMessageBox.warning(parent, 'FlyPath credentials', str(exc))
            return
        project_id = None
        if not updating:
            from .flypath_library import new_mission_details
            library = self._run_web(
                'FlyPath projects', lambda token: flypath_sync.list_library(base_url, token),
                context=context)
            if library is None:
                return
            details = new_mission_details(
                parent, name + ' copy' if link and name == link['name'] else name,
                library['projects'], project_id=(link or {}).get('project_id'))
            if details is None:
                return
            name, project_id = details
        try:
            payload = self._website_payload(name)
        except FlypathSyncError as exc:
            QMessageBox.warning(parent, 'Cannot Save Mission', str(exc))
            return
        if not updating and project_id is not None:
            payload['project_id'] = project_id
        try:
            result = self._run_web(
                'Save to FlyPath',
                lambda token: flypath_sync.update_mission(base_url, token, link['id'], link['revision'], payload)
                if updating else flypath_sync.push_mission(base_url, token, payload),
                raise_conflict=updating, context=context, writing=True)
        except FlypathSyncError as exc:
            if exc.status != 409:
                raise
            return self._resolve_website_conflict(link)
        if not result:
            return
        self._remember_website_mission(result, context.account)
        if context.edited(self):
            QMessageBox.information(parent, 'Saved to FlyPath',
                                    'Mission saved. Save again to include the changes you made while saving.')
            return True
        # Keep the Mission Name as saved (the Save dialog may have changed it).
        self.missionNameEdit.setText(result.get('name') or name)
        url = flypath_sync.mission_url(result.get('id'), base_url)
        reply = QMessageBox.question(
            parent, 'Saved to FlyPath',
            ('Changes saved to "%s".' if updating else 'New mission "%s" saved.')
            % (result.get('name') or 'Mission') + '\n\nOpen it in your browser?',
            _MB_YES | _MB_NO, _MB_YES)
        if reply == _MB_YES:
            QDesktopServices.openUrl(QUrl(url))
        return True

    def _resolve_website_conflict(self, link):
        from .flypath_library import conflict_choice
        parent = getattr(self, '_mission_library', None) or self
        choice = conflict_choice(parent)
        if choice == 'copy':
            return self._on_send_to_website(save_as_new=True)
        if choice == 'reload':
            answer = QMessageBox.question(
                parent, 'Load Latest Mission',
                'Discard your local edits and load the latest saved mission?',
                _MB_YES | _MB_NO, _MB_NO)
            if answer == _MB_YES:
                return self._on_load_from_website(link['id'])
        return False

    def _website_payload(self, name):
        """The mission as the website's API expects it. Points travel as
        [lat, lon] pairs (the website's own order), the drone as the website's
        own code. Linked saves address the mission by its API URL."""
        kind = self._mission_kind()
        corridor = kind == 'corridor'
        orbit = kind == 'orbit'
        panorama = kind == 'panorama'
        self._check_low_altitude_sync()
        if kind in ('oblique', 'panorama') and self.terrainFollowCheck.isChecked():
            # The website would plan it flat; never present that as this route.
            raise FlypathSyncError(
                'flypath.io does not support %s terrain follow yet. Turn off '
                'Terrain Follow and regenerate, or export locally.'
                % {'oblique': 'Oblique Mapping', 'orbit': 'Orbit',
                   'panorama': 'Panorama'}[kind])
        drone = registry.get(self.droneModelCombo.currentText())
        if not drone.website_code:
            raise FlypathSyncError(
                '%s is not one of the drones flypath.io offers, so this mission '
                'cannot be sent there. Choose another drone, or export a KMZ '
                'instead.' % drone.name)
        try:
            if orbit:
                area = [self._orbit_centre] if self._orbit_centre is not None else []
            elif panorama and not self._panorama_area():
                area = self._panorama_points
            elif corridor:
                area = survey_geometry.line_vertices(self._survey_line, self._survey_line_crs)
            else:
                area = survey_geometry.polygon_vertices(
                    self._survey_polygon, self._survey_polygon_crs)
        except survey_geometry.MultipartLineError as exc:
            raise FlypathSyncError(
                'FlyPath stores one corridor centre line, but this one has %d '
                'separate lines. Send them as separate missions.' % exc.args[0]) from None
        if not area:
            raise FlypathSyncError('This mission has no survey area to send.')
        if not corridor and not orbit and self._planning.request and (not panorama or self._panorama_area()):
            survey_area = self._planning.request.get('survey_area', {})
            if survey_area.get('parts') or survey_area.get('holes'):
                raise FlypathSyncError(
                    'FlyPath website sync cannot yet store polygon holes or '
                    'multiple polygon parts without losing geometry. Export the '
                    'mission locally instead.')
        # ponytail: full-automatic routes are pushed as flown, one point per
        # photo, while the website reads waypoints as flight-line endpoints in
        # pairs. The area and settings it saves regenerate the route correctly
        # there; if the drawn route on the website matters, push turn points.
        waypoints = list(self._waypoints or [])
        payload = {
            'name': name,
            'drone_model': drone.website_code,
            'polygon':   [[lat, lon] for lon, lat in area],
            'waypoints': [[lat, lon] for lon, lat in waypoints],
            'settings':  self._website_settings(),
            'estimates': self._website_estimates(),
            'source_product': 'plugin',
        }
        if self._planning.request and self._planning.result:
            payload['planning_request'] = self._planning.request
            payload['planning_result'] = self._planning.result
        for label, points in (('survey area', area), ('waypoints', waypoints)):
            limit = (flypath_sync.MAX_LARGE_ROUTE_WAYPOINTS
                     if label == 'waypoints' and flypath_sync.allows_large_waypoint_route(payload)
                     else flypath_sync.MAX_MISSION_POINTS)
            if len(points) > limit:
                raise FlypathSyncError(
                    'This mission has %d %s; FlyPath accepts at most %d for this route. '
                    'Enable splitting or use a smaller area to send it.'
                    % (len(points), label, limit))
        return payload

    def _website_settings(self):
        """The mission parameters the website knows, by its own key names.

        Plugin-only settings (GSD, photo interval, gimbal angle,
        DEM choice, takeoff-zone tolerance, corridor mission breaks) are left
        out rather than invented as new server-side keys. Values outside the
        website's own ranges are not clamped here: the server rejects them with
        a message the pilot is shown as-is."""
        kind = self._mission_kind()
        corridor = kind == 'corridor'
        orbit = kind == 'orbit'
        actions = []
        for label, combo, table in (
                ('Finish Action', self.finishActionCombo,
                 flypath_sync.WEBSITE_FINISH_ACTIONS),
                ('RC Lost Action', self.rcLostActionCombo,
                 flypath_sync.WEBSITE_RC_LOST_ACTIONS)):
            code = table.get(combo.currentText())
            if code is None:
                raise FlypathSyncError(
                    'FlyPath has no website equivalent for %s "%s". Choose '
                    'another one to send this mission.'
                    % (label, combo.currentText()))
            actions.append(code)
        settings = {
            'mapping_style':  self._mission_kind(),
            'capture_mode':   self._mission_type(),
            'flight_path':    'curved' if self._path_curved() else 'straight',
            'finish_action':  actions[0],
            'rc_lost_action': actions[1],
            'altitude':       round(self.altitudeSpin.value(), 1),
            'speed':          round(self.speedSpin.value(), 1),
            'side_overlap':   self.sideOverlapSpin.value(),
            'terrain_follow': bool(self.terrainFollowCheck.isChecked()),
            'takeoff_reference': ('shared' if self.sameTakeoffCheck.isChecked()
                                  else 'per_flight'),
            'split_count':    self.splitSpin.value(),
            'split_enabled':  self.splitCheck.isChecked(),
            'auto_direction': self.autoDirectionBtn.isChecked(),
            'reverse_route':  self.reverseRouteCheck.isChecked(),
            'split_max_wp':   self.maxWaypointsSpin.value(),
            'launch_offset_m': (0 if kind == 'panorama' or
                                (self._enterprise_system() and self._altitude_mode() == 'agl') or
                                (orbit and not self.terrainFollowCheck.isChecked())
                                else self.launchOffsetSpin.value()),
        }
        if orbit:
            settings['flight_path'] = 'curved'
            rings = self._orbit_rings_from_ui()
            settings['altitude'] = rings[0][1]
            settings['orbit_radius'] = rings[0][0]
            settings['orbit_tilt'] = rings[0][2]
            split = (self._planning.request or {}).get('split', {})
            settings['split_enabled'] = split.get('enabled') is True
            settings['split_count'] = split.get('requested_flights', 1)
            if len(rings) > 1:
                settings['orbit_rings'] = [
                    {'radius_m': radius, 'altitude_m': altitude,
                     'gimbal_pitch_deg': pitch}
                    for radius, altitude, pitch in rings]
        elif kind == 'panorama':
            settings.update(panorama_layout='area' if self._panorama_area() else 'points',
                            panorama_overlap=self.panoramaOverlapSpin.value(),
                            panorama_nadir=self.panoramaNadirCheck.isChecked(),
                            panorama_spacing=self.panoramaSpacingSpin.value() if self._panorama_area() else 0,
                            terrain_follow=False, split_enabled=False, split_count=1,
                            cross_hatch=False, reverse_route=False)
        elif corridor:
            # The plugin's Buffer is the half-width each side; the website's
            # corridor_width is the full mapped width.
            settings['corridor_width'] = round(self.bufferSpin.value() * 2.0, 1)
            settings['corridor_break_indices'] = sorted(
                vertex for part, vertex in self._corridor_breaks if part == 0)
        else:
            # Flight lines are bidirectional, so a heading and its opposite are
            # the same grid; the website's range stops below 180.
            settings['direction'] = round(self.directionSpin.value() % 180.0, 1)
            settings['margin'] = round(self.marginSpin.value(), 1)
            settings['cross_hatch'] = bool(self.crossHatchCheck.isChecked())
        if kind == 'oblique' and self._enterprise_system():
            settings.update(oblique_pitch=self.obliquePitchSpin.value(), cross_hatch=False)
        elif kind == 'oblique':
            settings.update(oblique_pattern='fast' if self.obliqueFastRadio.isChecked() else 'full',
                            oblique_pitch=self.obliquePitchSpin.value(),
                            oblique_nadir=self.obliqueNadirCheck.isChecked(),
                            cross_hatch=False)
            if self.obliqueCombineCheck.isChecked():
                # Sent only when on, so other oblique missions stay as before.
                settings['oblique_combine_passes'] = True
        if self._mission_type() == 'full' and not orbit and kind != 'panorama':
            # Semi-automatic front overlap is derived from speed and interval,
            # not a setting the pilot chose, so it is not sent as one.
            settings['front_overlap'] = self.frontOverlapSpin.value()
        if self._is_enterprise():
            settings['enterprise_mode'] = self._enterprise_mode()
            if len(registry.get(self.droneModelCombo.currentText()).available_sensors()) > 1:
                settings['sensor_code'] = self._selected_drone().profile_code()
            if self._enterprise_system():
                # DJI Pilot 2 lays out the route: its altitude and photo modes
                # and front overlap are the pilot's settings.
                settings.update(altitude_mode=self._altitude_mode(),
                                shoot_type=self._photo_mode(),
                                front_overlap=self.frontOverlapSpin.value())
        if (self.terrainFollowCheck.isChecked() or settings.get('altitude_mode') == 'agl') and kind != 'panorama':
            settings['terrain_tolerance'] = round(self.terrainToleranceSpin.value(), 1)
        return settings

    def _website_estimates(self):
        """The figures the website's mission card shows, taken from the same
        stats card the pilot just reviewed, so both tools report one number."""
        return {
            'distance_m': int(round(
                self._planning.result['statistics']['route_distance_m']
                if self._planning.result else measure_route(self._waypoints or []))),
            'time':       self.flightTimeLabel.text(),
            'distance':   self.distanceLabel.text(),
            'photos':     self.photosLabel.text(),
            'waypoints':  self.waypointsLabel.text(),
            'batteries':  self.batteriesLabel.text(),
            'area':       self.coverageLabel.text(),
            'area_m2':    (measure_survey_area(self._survey_polygon, self._survey_polygon_crs)
                           if self._mission_kind() == '2d' else None),
            'statistics': (self._planning.result['statistics']
                           if self._planning.result else self._live_statistics),
            'flight_count': len(self._missions or []),
        }

    def _restore_imported_route(self, mission, provenance):
        """Show the saved route without regenerating it under installed profiles."""
        request = mission.get('planning_request')
        result = mission.get('planning_result')
        legacy = mission.get('waypoints') or []

        def restore_estimates():
            estimates = mission.get('estimates') or {}
            if not isinstance(estimates, dict):
                return
            for key, label in (
                    ('time', self.flightTimeLabel),
                    ('distance', self.distanceLabel),
                    ('photos', self.photosLabel),
                    ('batteries', self.batteriesLabel),
                    ('area', self.coverageLabel)):
                value = estimates.get(key)
                if isinstance(value, (str, int, float)):
                    label.setText(str(value))
            statistics = estimates.get('statistics')
            strip_count = statistics.get('strip_count') if isinstance(statistics, dict) else None
            if type(strip_count) is int and strip_count >= 0:
                self.linesLabel.setText(str(strip_count))
            self._show_hud()

        self._on_clear_preview(reset_area=False)
        self._clear_stats()
        self.previewBtn.setText('Preview on Map')
        if result:
            supported, flights = provenance
            self._apply_planning_result(request, result, flights=flights)
            self._planning.preserve_imported_route(supported=supported)
            if self._mission_kind() in ('orbit', '2d') and self.terrainFollowCheck.isChecked():
                self._terrain_flights = self._point_terrain_flights(result)
            if planning_adapter.needs_geometry_update(result):
                self._planning.require_regeneration()
                self._set_info('This saved Fast oblique route needs the geometry correction. '
                               'Choose Regenerate on Map before saving or exporting.')
        elif legacy:
            route = [(float(lon), float(lat)) for lat, lon in legacy]
            settings = mission.get('settings') or {}
            if (settings.get('reverse_route')
                    and settings.get('mapping_style', '2d') in ('2d', 'corridor')):
                # flypath.io keeps a reversed corridor or 2D terrain route as
                # flown but sends it back in its original order, so put it in
                # flown order again. (An orbit's Reverse route is its
                # direction, not this.)
                route.reverse()
            self._waypoints = route
            self._missions = (self._split_missions(route)
                              if self._mission_type() != 'full' else [route])
            if self._mission_kind() == 'corridor' and not self.terrainFollowCheck.isChecked():
                # Empty height caches mark the saved flat flights ready for direct export.
                self._preview_heights = [None] * len(self._missions)
                self._preview_ground = [None] * len(self._missions)
            self._live_waypoints = route
            self._live_missions = self._missions
            self._shot_spacing_m = max(
                self.speedSpin.value() * self.photoIntervalSpin.value(), 0.5)
            restore_estimates()
            self.waypointsLabel.setText(str(sum(map(len, self._missions))))
            self.linesLabel.setText(str(len(route) // 2))
            if self._mission_kind() == 'orbit':
                self._planning.require_regeneration()
                self._set_info('This older orbit route has no verified camera headings. '
                               'Choose Regenerate on Map before saving or exporting.')
            elif self._mission_type() == 'full':
                self._planning.require_regeneration()
                self._set_info('This older Full-auto route has no verified capture '
                               'actions. Choose Regenerate on Map before saving or exporting.')
            else:
                self._set_info('Saved route and estimates. Editing settings requires '
                               'regeneration with the installed planning engine.')
        else:
            self._planning.require_regeneration()
            self.waypointsLabel.setText('0')
            self._set_info('Preview on Map to generate this mission’s route.')
            self.previewBtn.setText('Regenerate on Map')
            self._update_web_buttons()
            return
        self._planning.preserve_imported_route()
        self.previewBtn.setText('Regenerate on Map' if self._planning.regeneration_required
                                else 'Preview on Map')
        if self.terrainFollowCheck.isChecked() and not self._terrain_flights:
            self._terrain_failed = True
        agl = self._enterprise_system() and self._altitude_mode() == 'agl'
        if agl:
            self._terrain_flights = self._agl_terrain_flights()
        if (agl or self._mission_kind() in ('corridor', '2d')) and self._terrain_flights:
            routes = [flight['waypoints'] for flight in self._terrain_flights] if agl else self._missions
            self.waypointsLabel.setText(f"{sum(map(len, routes)):,}")
            self._preview_heights = [flight['heights'] for flight in self._terrain_flights]
            self._preview_ground = [flight['ground'] for flight in self._terrain_flights]
            self._preview_layer_ids = preview_layers.create(
                routes, self._preview_heights, self._preview_ground)
        else:
            self._preview_layer_ids = preview_layers.create(self._missions)
        self._update_web_buttons()
        self.iface.mapCanvas().refresh()

    def _on_load_from_website(self, mission_id):
        """Load a library selection as an independent local copy."""
        try:
            context = _SyncContext(self)
        except FlypathSyncError as exc:
            QMessageBox.warning(self, 'FlyPath credentials', str(exc))
            return
        mission = self._run_web(
            'Load from FlyPath',
            lambda token: flypath_sync.get_mission(context.origin, token, mission_id),
            context=context)
        if mission is None:
            return
        if context.edited(self):
            QMessageBox.information(self, 'Load from FlyPath',
                                    'Load cancelled to keep the changes you made while downloading.')
            return
        try:
            adjusted, recovery_note = self._apply_website_mission(mission)
        except FlypathSyncError as exc:
            QMessageBox.warning(self, 'Cannot Load Mission', str(exc))
            return
        self._remember_website_mission(mission, context.account)
        note = ('\n\n' + recovery_note) if recovery_note else ''
        if adjusted:
            note += ('\n\nThese settings are outside this plugin\'s own range '
                    'and were adjusted to the nearest value it can fly:\n  '
                    + '\n  '.join(adjusted))
        QMessageBox.information(
            self, 'Loaded from FlyPath',
            '"%s" is now a local mission in QGIS.\n\nIt is an independent '
            'working copy linked to FlyPath. Save changes updates this mission; '
            'Save as new creates a separate mission.%s'
            % (mission.get('name') or 'Mission', note))
        return True

    @staticmethod
    def _web_date(updated_at):
        """The website's UTC update time shown in the computer's local time, e.g.
        '2026-01-02T03:04:05.678+00:00' (UTC) -> '2026-01-02 04:04' at UTC+1.

        The server stores timestamps in UTC; here they are converted to the local
        timezone so the My missions list matches the pilot's clock. Falls back to
        the raw value (trimmed) if it cannot be parsed, so display never fails."""
        raw = (updated_at or '').strip()
        if not raw:
            return 'never saved'
        try:
            # fromisoformat rejects a trailing 'Z' before Python 3.11 (QGIS 3), so
            # normalise it; a timestamp with no zone is treated as UTC.
            dt = datetime.datetime.fromisoformat(raw.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.astimezone().strftime('%Y-%m-%d %H:%M')
        except (ValueError, TypeError):
            return raw[:16].replace('T', ' ')

    def _apply_website_mission(self, mission):
        """Apply a library mission while retaining the current one on failure."""
        active_layer = QgsProject.instance().mapLayer(self._survey_area_layer_id) \
            if self._survey_area_layer_id else None
        if (self._draw_tool is not None or self._break_tool is not None
                or self._orbit_tool is not None or self._panorama_tool is not None
                or (active_layer and active_layer.isEditable())):
            raise FlypathSyncError(
                'Finish or cancel the current survey drawing or edit before loading a mission.')
        prepared = self._prepare_website_mission(mission)
        project = QgsProject.instance()
        canvas = self.iface.mapCanvas()
        old_ids = {lid for lid, layer in project.mapLayers().items()
                   if layer.customProperty('flypath_internal')}
        visibility = preview_layers.visibility()
        extent = canvas.extent()
        destination_settings = QSettings('FlyPath', 'FlyPath')
        destination_mode = destination_settings.value('dest_mode')
        state_names = (
            '_waypoints', '_missions', '_shot_spacing_m', '_gen_elevations',
            '_terrain_failed', '_terrain_flights', '_website_link', '_source_mode',
            '_monitored_layer_id',
            '_selected_layer_id', '_split_overridden', '_split_choice_required',
            '_setting_split', '_loading_mission', '_survey_area_layer_id',
            '_break_layer_id', '_corridor_band_layer_id', '_takeoff_layer_id',
            '_contour_layer_id', '_corridor_breaks', '_live_statistics',
            '_current_kind', '_sensor_choice',
        )
        state_names += tuple(name for name in self.__dict__
                             if name.startswith(('_survey_', '_preview_', '_live_', '_orbit_', '_oblique_',
                                                 '_panorama_')))
        state = {name: getattr(self, name) for name in set(state_names)
                 if hasattr(self, name)}
        planning = self._planning.__dict__.copy()
        sensor = self._sensor_name()
        state['_max_waypoints_enterprise'] = self._is_enterprise()
        state['_split_off_for_system'] = getattr(self, '_split_off_for_system', False)
        controls = (
            'platformConsumerRadio', 'platformEnterpriseRadio', 'entSystemRadio', 'entWaypointRadio',
            'altitudeModeCombo', 'photoModeCombo',
            'autoDirectionBtn', 'missionTypeCombo', 'droneModelCombo',
            'captureFullRadio', 'captureSemiRadio', 'pathCurvedRadio',
            'pathStraightRadio', 'finishActionCombo', 'rcLostActionCombo',
            'altitudeSpin', 'launchOffsetSpin', 'speedSpin', 'sideOverlapSpin', 'frontOverlapSpin',
            'marginSpin', 'directionSpin', 'terrainToleranceSpin',
            'maxWaypointsSpin', 'bufferSpin', 'crossHatchCheck',
            'terrainFollowCheck', 'sameTakeoffCheck', 'reverseRouteCheck', 'sourceDrawRadio',
            'sourceLayerRadio', 'sourceSelectionRadio', 'splitCheck', 'splitSpin',
            'layerCombo', 'featureCombo', 'splitPartCombo',
            'showTakeoffZoneBtn', 'showContoursBtn',
            'setBreaksBtn', 'drawPolygonBtn', 'editPolygonBtn',
            'removePolygonBtn', 'photoIntervalSpin', 'gsdSpin',
            'frontOverlapStack', 'destCombo', 'destStack',
            'orbitRadiusSpin', 'orbitTiltSpin', 'drawCircleBtn', 'editCircleBtn',
            'removeCircleBtn', 'orbitRingCombo', 'addRingBtn', 'removeRingBtn',
            'obliqueFastRadio', 'obliqueFullRadio', 'obliquePitchSpin', 'obliqueNadirCheck',
            'obliqueCombineCheck',
            'lowAltitudeCheck',
            'placePointBtn', 'removePointBtn', 'undoPointBtn', 'panoramaOverlapSpin',
            'panoramaNadirCheck', 'panoramaPointsRadio', 'panoramaAreaRadio',
            'panoramaSpacingSpin',
        )
        widgets = {}
        appearance = {}
        ranges = {}
        for name in controls:
            widget = getattr(self, name, None)
            if widget is None:
                continue
            getter = ('isChecked' if hasattr(widget, 'isChecked') else
                      'value' if hasattr(widget, 'value') else 'currentIndex')
            widgets[name] = (getter, getattr(widget, getter)())
            appearance[name] = (widget.isHidden(), widget.isEnabled())
            if hasattr(widget, 'minimum') and hasattr(widget, 'maximum'):
                ranges[name] = (widget.minimum(), widget.maximum())
        combo_items = {name: [(getattr(self, name).itemText(i),
                               getattr(self, name).itemData(i))
                              for i in range(getattr(self, name).count())]
                       for name in ('missionTypeCombo', 'layerCombo', 'featureCombo', 'splitPartCombo',
                                    'orbitRingCombo')}
        form_labels = []
        for form in (self._flight_form, self._organizer_form, self._route_form,
                     self._area_form):
            for name in controls:
                label = form.labelForField(getattr(self, name, None))
                if label is not None and label not in [item[0] for item in form_labels]:
                    form_labels.append((label, label.text(), label.isHidden()))
        labels = {name: getattr(self, name).text() for name in (
            'missionNameEdit', 'flightTimeLabel', 'distanceLabel', 'photosLabel', 'waypointsLabel',
            'linesLabel', 'batteriesLabel', 'coverageLabel', 'corridorLengthLabel',
            'frontOverlapStatLabel', 'areaLabel', 'infoBar', 'previewBtn',
            'showTakeoffZoneBtn', 'showContoursBtn', 'editPolygonBtn',
            'cameraInfoLabel', 'frontOverlapLabel', 'takeoffGsdVarLabel',
            'selectionInfoLabel', 'orbitCentreLabel', 'panoramaPointLabel',
        )}
        feature_caption_hidden = self._featureCaption.isHidden()
        selected = (project.mapLayer(state['_selected_layer_id']).selectedFeatureIds()
                    if state.get('_selected_layer_id') and
                    project.mapLayer(state['_selected_layer_id']) else None)
        self._import_preserved_layer_ids = old_ids
        try:
            with preview_layers.preserve_during_import(old_ids) as deferred:
                result = self._apply_website_mission_contents(mission, prepared)
            preview_layers.remove(deferred)
            return result
        except Exception as exc:
            # Old C++ layer objects were never removed, so their IDs, geometry,
            # renderers and legend state can be restored without recalculation.
            preview_layers.remove(
                lid for lid, layer in project.mapLayers().items()
                if lid not in old_ids and layer.customProperty('flypath_internal'))
            self._disconnect_layer_signals()
            for name, value in state.items():
                setattr(self, name, value)
            if state.get('_monitored_layer_id'):
                monitored = project.mapLayer(state['_monitored_layer_id'])
                if monitored:
                    self._connect_layer_signals(monitored)
            self._planning.__dict__.update(planning)
            blocked = []
            try:
                for name in widgets:
                    widget = getattr(self, name)
                    blocked.append((widget, widget.blockSignals(True)))
                for name, items in combo_items.items():
                    widget = getattr(self, name)
                    widget.clear()
                    for label, data in items:
                        widget.addItem(label, data)
                for name, (minimum, maximum) in ranges.items():
                    getattr(self, name).setRange(minimum, maximum)
                for name, (getter, value) in widgets.items():
                    if name == 'droneModelCombo':
                        # Restore the platform's aircraft list before applying its saved index.
                        self._fill_drone_combo()
                    setter = {'isChecked': 'setChecked', 'value': 'setValue',
                              'currentIndex': 'setCurrentIndex'}[getter]
                    getattr(getattr(self, name), setter)(value)
                self._refresh_sensor_buttons()
                for button in self._sensorButtons:
                    if button.text() == sensor:
                        button.setChecked(True)
                for name, (hidden, enabled) in appearance.items():
                    widget = getattr(self, name)
                    widget.setHidden(hidden)
                    widget.setEnabled(enabled)
            finally:
                for widget, was_blocked in blocked:
                    widget.blockSignals(was_blocked)
            # Rebuild the mission-kind layout from the restored values, so rows
            # and texts that are not listed above (Direction, draw button) match.
            self._apply_kind_layout()
            self._apply_mission_type_capabilities()
            for name, value in labels.items():
                getattr(self, name).setText(value)
            self._set_info(labels['infoBar'])
            self._sourceStack.setCurrentIndex(
                {'layer': 0, 'selection': 1, 'draw': 2}[self._source_mode])
            for label, value, hidden in form_labels:
                label.setText(value)
                label.setHidden(hidden)
            self._featureCaption.setHidden(feature_caption_hidden)
            self.splitSpin.setEnabled(self.splitCheck.isChecked())
            if selected is not None:
                project.mapLayer(self._selected_layer_id).selectByIds(selected)
            preview_layers.restore_visibility(visibility)
            if destination_mode is None:
                destination_settings.remove('dest_mode')
            else:
                destination_settings.setValue('dest_mode', destination_mode)
            canvas.setExtent(extent)
            canvas.refresh()
            self._update_web_buttons()
            if isinstance(exc, FlypathSyncError):
                raise
            raise FlypathSyncError('The mission could not be loaded: %s' % exc) from exc
        finally:
            del self._import_preserved_layer_ids

    def _prepare_website_mission(self, mission):
        """Validate all known import rejection conditions before changing UI state."""
        flypath_sync.validate_mission(mission)
        settings = mission.get('settings') or {}
        if not isinstance(settings, dict):
            raise FlypathSyncError('This mission\'s settings could not be read.')
        try:
            provenance = planning_adapter.validate_mission_provenance(mission)
        except ValueError as exc:
            raise FlypathSyncError('The saved route could not be verified: %s' % exc) from None
        style = settings.get('mapping_style', '2d')
        if style not in flypath_sync.SUPPORTED_MAPPING_STYLES:
            raise FlypathSyncError(
                'This mission is a "%s" survey, which this plugin cannot plan. '
                'Only 2D, corridor, orbit, oblique and panorama missions can be loaded.' % style)
        corridor = style == 'corridor'
        orbit = style == 'orbit'
        panorama = style == 'panorama'
        panorama_points = panorama and settings.get('panorama_layout', 'points') == 'points'
        if (settings.get('reverse_route') and not corridor and not orbit
                and not settings.get('terrain_follow') and not mission.get('planning_result')):
            raise FlypathSyncError(
                'This reversed route cannot be edited by the plugin. Reverse '
                'route is supported for corridors, 2D missions with terrain '
                'follow, and missions planned by the shared engine.')

        drone_name = registry.name_for_website_code(mission.get('drone_model'))
        withdrawn = registry.withdrawn_reason(drone_name)
        if withdrawn:
            raise FlypathSyncError(
                '%s, so FlyPath no longer offers it and this mission cannot be '
                'opened.' % withdrawn)
        if drone_name is None or drone_name not in registry.names():
            raise FlypathSyncError(
                'This mission is planned for a drone this plugin does not '
                'offer, so its settings would not carry over.')
        if registry.coming_soon(drone_name):
            raise FlypathSyncError(
                '%s support is coming in a later FlyPath version, so this mission '
                'cannot be opened yet.' % drone_name)
        enterprise = registry.get(drone_name).category == 'enterprise'
        mode = settings.get('enterprise_mode')
        if mode and not enterprise:
            raise FlypathSyncError('Pilot 2 missions require an enterprise aircraft.')
        if enterprise and style in ('orbit', 'panorama') and mode != 'waypoint':
            raise FlypathSyncError('Orbit and panorama require Pilot 2 Waypoint mode.')
        if enterprise and style == 'oblique' and not mode:
            raise FlypathSyncError('Choose a Pilot 2 mode for the oblique mission.')

        capture = settings.get('capture_mode', 'semi')
        if capture not in ('semi', 'full'):
            raise FlypathSyncError(
                'This mission uses a capture mode this plugin does not know '
                '(%s).' % capture)
        finish = flypath_sync.label_for_code(
            flypath_sync.WEBSITE_FINISH_ACTIONS, settings.get('finish_action', 'goHome'))
        rc_lost = flypath_sync.label_for_code(
            flypath_sync.WEBSITE_RC_LOST_ACTIONS, settings.get('rc_lost_action', 'goBack'))
        for label, code, value in (
                ('finish action', settings.get('finish_action'), finish),
                ('RC lost action', settings.get('rc_lost_action'), rc_lost)):
            if code is not None and value is None:
                raise FlypathSyncError(
                    'This mission uses a %s this plugin does not offer (%s).'
                    % (label, code))

        points = mission.get('polygon') or []
        needed = 1 if orbit or panorama_points else 2 if corridor else 3
        if len(points) < needed:
            raise FlypathSyncError(
                'This mission has no %s yet — draw one on the website first, '
                'or plan it here.'
                % ('centre point' if orbit or panorama_points else 'centre line' if corridor else 'survey area'))
        try:
            vertices = [QgsPointXY(float(lon), float(lat)) for lat, lon in points]
        except (TypeError, ValueError):
            raise FlypathSyncError('This mission\'s survey area could not be read.')

        wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
        geom = (QgsGeometry.fromPointXY(vertices[0]) if orbit
                else QgsGeometry.fromMultiPointXY(vertices) if panorama_points
                else QgsGeometry.fromPolylineXY(vertices) if corridor
                else QgsGeometry.fromPolygonXY([vertices]))
        if (geom.isEmpty() or not geom.isGeosValid()
                or (not orbit and not panorama_points and
                    (geom.length() <= 0 if corridor else geom.area() <= 0))):
            raise FlypathSyncError('This mission has an invalid survey geometry.')

        return settings, provenance, style, drone_name, capture, finish, rc_lost, geom, wgs84

    def _apply_website_mission_contents(self, mission, prepared):
        """Apply validated settings and route as an independent local mission."""
        (settings, provenance, style, drone_name, capture, finish, rc_lost,
         geom, wgs84) = prepared
        corridor = style == 'corridor'
        orbit = style == 'orbit'
        panorama = style == 'panorama'
        recovery_note = ''
        self._loading_mission = True
        self._planning.begin_import()
        # Restore Auto only after loading: intermediate control signals must
        # not optimise the imported heading against the previous survey area.
        self.autoDirectionBtn.setChecked(False)
        self._select_drone(drone_name)          # switches the platform if needed
        system = settings.get('enterprise_mode') == 'system'
        if self._is_enterprise() and not system:
            # Waypoint mode makes Orbit and Panorama available in the list.
            self.entWaypointRadio.setChecked(True)
        self.missionTypeCombo.setCurrentText(
            'Panorama' if panorama else 'Orbit (3D Model)' if orbit else 'Corridor Mapping' if corridor
            else 'Oblique Mapping' if style == 'oblique' else '2D Mapping')
        if self._is_enterprise():
            # Switch to System only after leaving any Waypoint-only mission type.
            if system:
                self.entSystemRadio.setChecked(True)
            for combo, value in ((self.altitudeModeCombo, settings.get('altitude_mode', 'alt')),
                                 (self.photoModeCombo, settings.get('shoot_type', 'time'))):
                index = combo.findData(value)
                if index >= 0:
                    combo.setCurrentIndex(index)
        if panorama:
            (self.panoramaAreaRadio if settings.get('panorama_layout', 'points') == 'area'
             else self.panoramaPointsRadio).setChecked(True)
        self._terrain_flights = None
        if style == 'oblique' and settings.get('enterprise_mode') != 'system':
            (self.obliqueFastRadio if settings['oblique_pattern'] == 'fast'
             else self.obliqueFullRadio).setChecked(True)
            self.obliqueNadirCheck.setChecked(settings['oblique_nadir'])
            self.obliqueCombineCheck.setChecked(settings.get('oblique_combine_passes') is True)
        if orbit:
            self._reset_orbit_rings()
        # The website mission's name becomes the Mission Name, so exports and
        # the next Update use the same name.
        self.missionNameEdit.setText(mission.get('name') or '')
        # A multi-sensor drone (Matrice 4T) plans by the chosen sensor's code,
        # which the saved planning request keeps.
        sensors = registry.get(drone_name).available_sensors()
        request = mission.get('planning_request')
        code = request.get('drone_profile_id') if isinstance(request, dict) else None
        code = settings.get('sensor_code', code)
        sensor = next((s for s in sensors if s.code and s.code == code), None)
        if code == mission.get('drone_model') and sensors:
            # The aircraft profile itself describes the default camera.
            sensor = sensors[0]
        sensor_unknown = len(sensors) > 1 and sensor is None
        sensor_note = ''
        if sensor is not None and len(sensors) > 1:
            # The mission's sensor becomes the pilot's choice. Where Waypoint
            # mode shoots with one camera, a combined option flies as its
            # single camera: Wide + IR as IR on the Mavic 3T (the same thermal
            # camera), RGB + Multispectral as RGB.
            self._sensor_choice = sensor.name
            if not self._select_sensor(sensor.name):
                self._sync_sensor_buttons()
                flown = registry.get(drone_name).sensor_by_name(self._sensor_name()).name
                if flown != sensor.name:
                    sensor_note = ('In Waypoint mode the %s captures with one camera, so '
                                   'this mission\'s sensor changed: %s -> %s. Choose '
                                   'Regenerate on Map before saving or exporting.'
                                   % (drone_name, sensor.name, flown))
        (self.captureFullRadio if capture == 'full'
         else self.captureSemiRadio).setChecked(True)
        if settings.get('flight_path', 'curved') in ('curved', 'straight'):
            (self.pathCurvedRadio if settings.get('flight_path', 'curved') == 'curved'
             else self.pathStraightRadio).setChecked(True)
        if finish:
            self.finishActionCombo.setCurrentText(finish)
        if rc_lost:
            self.rcLostActionCombo.setCurrentText(rc_lost)

        # Spin boxes clamp anything outside their own range, so a value the
        # website allows but this plugin does not lands at the nearest one it
        # can fly. Every such change is collected and reported, so the pilot is
        # never handed a plan quietly different from the one on the website.
        adjusted = []
        fields = [('altitude', self.altitudeSpin, settings.get('altitude')),
                  # Older System AGL saves included the unused ALT offset.
                  ('launch offset', self.launchOffsetSpin,
                   0 if self._altitude_mode() == 'agl' else settings.get('launch_offset_m', 0)),
                  ('speed', self.speedSpin, settings.get('speed')),
                  ('side overlap', self.sideOverlapSpin, settings.get('side_overlap')),
                  ('front overlap', self.frontOverlapSpin, settings.get('front_overlap')),
                  ('margin', self.marginSpin, settings.get('margin', 0)),
                  ('direction', self.directionSpin, settings.get('direction')),
                  ('terrain tolerance', self.terrainToleranceSpin,
                   settings.get('terrain_tolerance',
                                ((mission.get('planning_request') or {}).get('terrain_follow') or {}).get(
                                    'tolerance_m') if corridor and provenance else None)),
                  ('max waypoints', self.maxWaypointsSpin,
                   settings.get('split_max_wp',
                                (mission.get('planning_request') or {}).get('split', {}).get(
                                    'max_waypoints_per_flight') if provenance else None))]
        if orbit:
            fields.extend((('orbit radius', self.orbitRadiusSpin, settings.get('orbit_radius')),
                           ('orbit tilt', self.orbitTiltSpin, settings.get('orbit_tilt'))))
        if style == 'oblique':
            fields.append(('camera angle', self.obliquePitchSpin, settings['oblique_pitch']))
        if panorama:
            fields.extend((('panorama overlap', self.panoramaOverlapSpin,
                            settings.get('panorama_overlap', 30)),
                           ('panorama spacing', self.panoramaSpacingSpin,
                            settings.get('panorama_spacing', 0))))
            self.panoramaNadirCheck.setChecked(settings.get('panorama_nadir', True))
        if isinstance(settings.get('corridor_width'), (int, float)):
            # The website's corridor_width is the full mapped width; the
            # plugin's Buffer is the half-width each side.
            fields.append(('buffer (half of the corridor width)', self.bufferSpin,
                           float(settings['corridor_width']) / 2.0))
        for label, widget, value in fields:
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            bounded = max(widget.minimum(), min(widget.maximum(), value))
            widget.setValue(type(widget.value())(bounded))
            if abs(widget.value() - float(value)) > 1e-6:
                adjusted.append('%s: %g -> %g' % (label, value, widget.value()))
        if orbit and settings.get('orbit_rings'):
            rings = []
            for index, ring in enumerate(settings['orbit_rings'], 1):
                values = []
                for label, widget, key in (
                        ('radius', self.orbitRadiusSpin, 'radius_m'),
                        ('altitude', self.altitudeSpin, 'altitude_m'),
                        ('tilt', self.orbitTiltSpin, 'gimbal_pitch_deg')):
                    value = ring[key]
                    bounded = max(widget.minimum(), min(widget.maximum(), value))
                    converted = type(widget.value())(bounded)
                    if abs(converted - value) > 1e-6:
                        adjusted.append('ring %d %s: %g -> %g' %
                                        (index, label, value, converted))
                    values.append(converted)
                rings.append(tuple(values))
            self._select_orbit_ring(0, rings)
        self.crossHatchCheck.setChecked(bool(settings.get('cross_hatch')))
        blocked = self.sameTakeoffCheck.blockSignals(True)
        self.sameTakeoffCheck.setChecked(settings.get('takeoff_reference') == 'shared')
        self.sameTakeoffCheck.blockSignals(blocked)
        blocked = self.terrainFollowCheck.blockSignals(True)
        self.terrainFollowCheck.setChecked(bool(settings.get('terrain_follow')))
        self.terrainFollowCheck.blockSignals(blocked)
        self._apply_mission_type_capabilities()
        self.reverseRouteCheck.setChecked(bool(settings.get('reverse_route')))

        # A pulled mission is a standalone local copy, like a drawn one: it is
        # not tied to any layer feature, so it uses the Draw source and the same
        # construction path drawing does.
        self.sourceDrawRadio.setChecked(True)
        self._source_mode = 'draw'
        self._apply_source_mode()

        if orbit:
            centre = geom.asPoint()
            self.set_orbit_centre(centre.x(), centre.y())
        elif panorama and not self._panorama_area():
            self.set_panorama_points([(point.x(), point.y()) for point in geom.asMultiPoint()])
        elif corridor:
            self._show_drawn_line(geom, wgs84)
            self._set_survey_line(geom, wgs84)
            self._corridor_breaks = {(0, index) for index in
                                     settings.get('corridor_break_indices', [])}
            self._redraw_break_markers()
        else:
            self._show_drawn_polygon(geom, wgs84)
            self._set_survey_polygon(geom, wgs84)
        # Geometry establishes the split range. An explicit saved choice must
        # override battery defaults even when setValue would emit no signal.
        self._split_overridden = True
        split_enabled = settings.get('split_enabled', False if provenance else None)
        self._setting_split = True
        if panorama:
            self.splitCheck.setChecked(False)
            self._split_choice_required = False
        elif orbit:
            # Saved orbits fly as one; splitting stays on for later edits that
            # need it, as when an orbit is drawn.
            self.splitCheck.setChecked(True)
            self._split_choice_required = False
        elif type(split_enabled) is bool:
            self.splitCheck.setChecked(split_enabled)
            self._split_choice_required = False
        elif mission.get('source_product') == 'plugin':
            self.splitCheck.setChecked(True)
            self._split_choice_required = False
        else:
            self.splitCheck.setChecked(False)
            self._split_choice_required = True
        self._setting_split = False
        self.splitSpin.setEnabled(self.splitCheck.isChecked())
        split_count = settings.get('split_count', 1)
        if split_enabled is False:
            split_count = 1
        if isinstance(split_count, (int, float)) and not isinstance(split_count, bool):
            self.splitSpin.setValue(int(max(self.splitSpin.minimum(),
                                           min(self.splitSpin.maximum(), split_count))))
            if self.splitSpin.value() != split_count:
                adjusted.append('split count: %g -> %g' % (split_count, self.splitSpin.value()))
        self._on_param_changed()
        self.autoDirectionBtn.setChecked(bool(settings.get('auto_direction')))
        self._loading_mission = False
        self._restore_imported_route(mission, provenance)
        if capture == 'full' and mission.get('waypoints') and not mission.get('planning_result'):
            recovery_note = ('This older Full-auto route has no verified capture '
                             'actions. Choose Regenerate on Map before saving or exporting.')
        if sensor_unknown:
            recovery_note =('This saved route does not record which %s sensor it '
                             'used. Check the Sensor, then choose Regenerate on Map '
                             'before saving or exporting.' % drone_name)
        if sensor_note:
            recovery_note = (recovery_note + '\n\n' + sensor_note) if recovery_note else sensor_note
        if adjusted or sensor_unknown or sensor_note:
            self._planning.require_regeneration()
            self.previewBtn.setText('Regenerate on Map')
        if orbit:
            self._zoom_to_website_geometry(
                QgsGeometry.fromPolygonXY([self._orbit_ring_points()]), wgs84)
        else:
            self._zoom_to_website_geometry(geom, wgs84)
        return adjusted, recovery_note

    def _zoom_to_website_geometry(self, geom, crs):
        canvas = self.iface.mapCanvas()
        transform = QgsCoordinateTransform(
            crs, canvas.mapSettings().destinationCrs(), QgsProject.instance())
        extent = transform.transformBoundingBox(geom.boundingBox())
        # Pad both axes, including a straight corridor with zero width/height.
        extent.grow(max(extent.width(), extent.height(), 1e-6) * 0.1)
        canvas.setExtent(extent)
        canvas.refresh()
