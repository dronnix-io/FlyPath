import contextlib
import dataclasses
import datetime
import math
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tempfile

from pyproj import Geod

from qgis.PyQt.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
    QGroupBox, QScrollArea, QFrame,
    QLabel, QLineEdit, QPushButton, QComboBox,
    QAbstractSpinBox, QSpinBox, QDoubleSpinBox, QCheckBox, QButtonGroup,
    QMessageBox, QFileDialog, QApplication,
    QStackedWidget, QDialog, QTreeWidget, QTreeWidgetItem, QDialogButtonBox,
    QGraphicsView, QGraphicsScene, QLayout, QSizePolicy,
)
from qgis.PyQt.QtCore import (
    Qt, QObject, QEvent, QSettings, QSize, QPointF, QRectF, QUrl, pyqtSignal,
)
from qgis.PyQt.QtGui import (
    QColor, QFont, QPixmap, QPainter, QPainterPath, QPen, QPolygonF, QImage,
    QDesktopServices, QIcon,
)
from qgis.PyQt.QtNetwork import QNetworkRequest, QNetworkReply

try:
    _AlignLeft    = Qt.AlignmentFlag.AlignLeft
    _AlignRight   = Qt.AlignmentFlag.AlignRight
    _AlignVCenter = Qt.AlignmentFlag.AlignVCenter
    _AlignCenter  = Qt.AlignmentFlag.AlignCenter
    _EventEnter   = QEvent.Type.Enter
    _EventLeave   = QEvent.Type.Leave
    _EventResize  = QEvent.Type.Resize
    _WA_MouseTransparent = Qt.WidgetAttribute.WA_TransparentForMouseEvents
    _FrameNoFrame = QFrame.Shape.NoFrame
    _FontBold     = QFont.Weight.Bold
    _WaitCursor   = Qt.CursorShape.WaitCursor
    _PointingCursor = Qt.CursorShape.PointingHandCursor
    _KeepAspect   = Qt.AspectRatioMode.KeepAspectRatio
    _SmoothTrans  = Qt.TransformationMode.SmoothTransformation
    _ScrollHandDrag  = QGraphicsView.DragMode.ScrollHandDrag
    _AnchorUnderMouse = QGraphicsView.ViewportAnchor.AnchorUnderMouse
    _Antialias    = QPainter.RenderHint.Antialiasing
    _RoundCap     = Qt.PenCapStyle.RoundCap
    _RoundJoin    = Qt.PenJoinStyle.RoundJoin
    _NoPen        = Qt.PenStyle.NoPen
    _MB_YES       = QMessageBox.StandardButton.Yes
    _MB_NO        = QMessageBox.StandardButton.No
    _DBB_OK       = QDialogButtonBox.StandardButton.Ok
    _DBB_CANCEL   = QDialogButtonBox.StandardButton.Cancel
    _UA_HEADER    = QNetworkRequest.KnownHeaders.UserAgentHeader
    _NET_NO_ERROR = QNetworkReply.NetworkError.NoError
    _IMG_RGB32    = QImage.Format.Format_RGB32
    _SP_IGNORED   = QSizePolicy.Policy.Ignored
    _SP_PREFERRED = QSizePolicy.Policy.Preferred
    _SP_FIXED     = QSizePolicy.Policy.Fixed
    _LabelRole    = QFormLayout.ItemRole.LabelRole
except AttributeError:
    # Old PyQt5 without scoped enums; fetch unscoped names dynamically so the
    # scoped forms above remain the only static enum references in the file.
    _AlignLeft    = getattr(Qt, 'AlignLeft')
    _AlignRight   = getattr(Qt, 'AlignRight')
    _AlignVCenter = getattr(Qt, 'AlignVCenter')
    _AlignCenter  = getattr(Qt, 'AlignCenter')
    _EventEnter   = getattr(QEvent, 'Enter')
    _EventLeave   = getattr(QEvent, 'Leave')
    _EventResize  = getattr(QEvent, 'Resize')
    _WA_MouseTransparent = getattr(Qt, 'WA_TransparentForMouseEvents')
    _FrameNoFrame = getattr(QFrame, 'NoFrame')
    _FontBold     = getattr(QFont, 'Bold')
    _WaitCursor   = getattr(Qt, 'WaitCursor')
    _PointingCursor = getattr(Qt, 'PointingHandCursor')
    _KeepAspect   = getattr(Qt, 'KeepAspectRatio')
    _SmoothTrans  = getattr(Qt, 'SmoothTransformation')
    _ScrollHandDrag   = getattr(QGraphicsView, 'ScrollHandDrag')
    _AnchorUnderMouse = getattr(QGraphicsView, 'AnchorUnderMouse')
    _Antialias    = getattr(QPainter, 'Antialiasing')
    _RoundCap     = getattr(Qt, 'RoundCap')
    _RoundJoin    = getattr(Qt, 'RoundJoin')
    _NoPen        = getattr(Qt, 'NoPen')
    _MB_YES       = getattr(QMessageBox, 'Yes')
    _MB_NO        = getattr(QMessageBox, 'No')
    _DBB_OK       = getattr(QDialogButtonBox, 'Ok')
    _DBB_CANCEL   = getattr(QDialogButtonBox, 'Cancel')
    _UA_HEADER    = getattr(QNetworkRequest, 'UserAgentHeader')
    _NET_NO_ERROR = getattr(QNetworkReply, 'NoError')
    _IMG_RGB32    = getattr(QImage, 'Format_RGB32')
    _SP_IGNORED   = getattr(QSizePolicy, 'Ignored')
    _SP_PREFERRED = getattr(QSizePolicy, 'Preferred')
    _SP_FIXED     = getattr(QSizePolicy, 'Fixed')
    _LabelRole    = getattr(QFormLayout, 'LabelRole')

from qgis.core import (
    Qgis,
    QgsProject,
    QgsWkbTypes,
    QgsRasterLayer,
    QgsGeometry,
    QgsPointXY,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsNetworkAccessManager,
)
from .grid_planner import (
    generate_flight_grid, find_optimal_direction, measure_route,
    measure_survey_area, _utm_crs_for,
)
from .flypath_engine.route import split_by_waypoint_count, split_waypoints
from .flypath_engine.statistics import mission_statistics
from .flypath_engine.wpml import system_route
from .flypath_engine.flight_accounting import DEFAULT_MOTION, waypoint_point_seconds
from .corridor_planner import generate_corridor_route
from .corridor_geometry import compute_pass_offsets
from .takeoff_zone import gsd_variance_pct
from .contours import contour_segments, nice_levels
from .map_tools import drop_flypath_tool
from .terrain import (
    TERRARIUM_URL, ZOOM, TILE_SIZE, tile_coords, elevation_from_rgb,
    sample_elevations, densify_by_terrain, heights_above_takeoff,
)
from .hardware import registry
from . import form_rows, planning_adapter
from . import controller_storage
from . import dsm_export
from . import geoid
from . import survey_geometry
from . import takeoff_adapter
from . import mission_export
from . import preview_layers
from . import map_overlays
from .planning_lifecycle import PlanningLifecycle
from .survey_controller import SurveyLifecycleMixin
from .website_sync_controller import WebsiteSyncLifecycleMixin
from .orbit_controller import ORBIT_LABEL, OrbitMixin
from .panorama_controller import PANORAMA_LABEL, PanoramaMixin
from .low_altitude_controller import LowAltitudeMixin

OBLIQUE_LABEL = 'Oblique Mapping'
MISSION_TYPES = ('2D Mapping', OBLIQUE_LABEL, 'Corridor Mapping', ORBIT_LABEL, PANORAMA_LABEL)
# DJI Pilot 2's own routes (area, Smart Oblique, linear): System mode.
SYSTEM_MISSION_TYPES = MISSION_TYPES[:3]
_GEOD = Geod(ellps='WGS84')
_COMPASS = ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')
_OBLIQUE_PASS_NAMES = {'nadir': 'Nadir', 'grid': 'Grid', 'cross_grid': 'Cross grid'}
# Terrain points an AGL System route may gain; Pilot 2 takes long routes.
_AGL_MAX_POINTS = 4000


def _batteries_for(flights):
    """Batteries the planned flights need, flown in order: one battery flies
    whole flights until the next would take it past its usable time (each
    flight already fits one battery on its own)."""
    batteries, used = 0, None
    for flight in flights:
        seconds = flight['known_estimated_seconds']
        if used is None or used + seconds > flight['usable_battery_seconds']:
            batteries, used = batteries + 1, seconds
        else:
            used += seconds
    return batteries


def _waypoint_sources(originals, points):
    """For each of `points` (the originals with waypoints added between them),
    the index of the original waypoint whose leg it is on."""
    sources, next_index = [], 0
    for point in points:
        if next_index < len(originals) and point == originals[next_index]:
            next_index += 1
        sources.append(max(0, next_index - 1))
    return sources


def _motion(drone):
    """The drone's DJI Pilot 2 waypoint motion, (acceleration m/s2, stop s,
    minimum per photo point s)."""
    return drone.waypoint_motion or DEFAULT_MOTION


def _full_auto_seconds(missions, speed, interval, motion=DEFAULT_MOTION):
    """Full-auto flight time of (lon, lat) missions: the start hover (3 s)
    plus each leg by the engine's stop rule with the drone's `motion`, never
    less than the camera's shot interval nor the engine's minimum per photo
    point."""
    return math.fsum(
        3.0 + math.fsum(waypoint_point_seconds(measure_route(points[i:i + 2]), speed, interval,
                                               motion=motion)
                        for i in range(len(points) - 1))
        for points in missions if points)


def _format_duration(seconds):
    seconds = max(0, round(seconds))
    return f'{seconds // 60}m {seconds % 60}s' if seconds >= 60 else f'{seconds}s'


def _format_distance(meters):
    meters = max(0, meters)
    if meters >= 1000:
        decimals = 2 if meters < 10000 else 1
        return f'{meters / 1000:.{decimals}f} km'
    return f'{round(meters)} m'

try:
    _PolygonGeometry = QgsWkbTypes.GeometryType.PolygonGeometry
    _LineGeometry    = QgsWkbTypes.GeometryType.LineGeometry
except AttributeError:
    _PolygonGeometry = getattr(QgsWkbTypes, 'PolygonGeometry')
    _LineGeometry    = getattr(QgsWkbTypes, 'LineGeometry')

# Buffer style for the illustrative corridor band: rounded ends, mitred corners
# (sharp, matching the centre line's angles) rather than rounded corners.
try:
    _BAND_CAP_ROUND  = Qgis.EndCapStyle.Round
    _BAND_JOIN_MITER = Qgis.JoinStyle.Miter
except AttributeError:                       # pragma: no cover - older QGIS
    _BAND_CAP_ROUND  = getattr(Qgis, 'EndCapStyleRound', 1)
    _BAND_JOIN_MITER = getattr(Qgis, 'JoinStyleMiter', 2)

# Colour raster band types to keep out of the DEM list. XYZ/WMS basemaps (e.g.
# Google Satellite) report bandCount() == 1 with an ARGB32 band, so they pass a
# plain single-band check; excluding these data types drops them.
try:
    _COLOR_RASTER_TYPES = (Qgis.DataType.ARGB32, Qgis.DataType.ARGB32_Premultiplied)
except AttributeError:                       # pragma: no cover - older QGIS
    _COLOR_RASTER_TYPES = (getattr(Qgis, 'ARGB32', 12),
                           getattr(Qgis, 'ARGB32_Premultiplied', 13))


def _launch_too_far(result):
    """True when a Pilot 2 System route is out of one battery's reach from its
    planned takeoff point (still flyable: Pilot 2 resumes after a swap)."""
    return any(warning.get('code') == 'launch_too_far' for warning in result.get('warnings') or ())


def _same_camera_sensor(drone, name, sensors):
    """The name of the offered sensor that plans with the same camera as the
    sensor `name` (IR for Wide + IR), or None."""
    if drone is None or name is None:
        return None
    wanted = drone.sensor_by_name(name)
    if wanted.name != name:
        return None
    optics = (wanted.sensor_width_mm, wanted.sensor_height_mm, wanted.focal_length_mm,
              wanted.image_width_px)
    return next((s.name for s in sensors if (s.sensor_width_mm, s.sensor_height_mm,
                                              s.focal_length_mm, s.image_width_px) == optics),
                None)


class _TerrainError(Exception):
    """Elevation data could not be fetched or decoded."""


class _TerrainSampler:
    """Samples ground elevation from the free AWS Terrarium DEM tiles.

    Tiles are fetched over the network and held in memory only (never written to
    disk); a survey spans a handful of tiles, so the footprint is tiny. Held for
    the session and dropped on clear(); a failed tile is remembered so a dead
    network is not retried on every keystroke."""

    def __init__(self):
        self._tiles = {}                 # (x, y) -> QImage, or None if it failed

    def clear(self):
        self._tiles.clear()

    def sample(self, lon, lat):
        """Ground elevation (m) at a (lon, lat) point. Raises _TerrainError if
        the covering tile cannot be fetched/decoded."""
        x, y, px, py = tile_coords(lat, lon, ZOOM)
        key = (x, y)
        if key in self._tiles:
            image = self._tiles[key]
            if image is None:
                raise _TerrainError('Elevation data is currently unavailable.')
        else:
            try:
                image = self._fetch_tile(x, y)
            except _TerrainError:
                if len(self._tiles) < 256:
                    self._tiles[key] = None      # remember the failure
                raise
            if len(self._tiles) >= 64:           # backstop against a runaway grid
                self._tiles.clear()
            self._tiles[key] = image
        rgb = image.pixel(px, py)
        return elevation_from_rgb((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF)

    def _fetch_tile(self, x, y):
        request = QNetworkRequest(QUrl(TERRARIUM_URL.format(z=ZOOM, x=x, y=y)))
        request.setHeader(_UA_HEADER, 'FlyPath')
        with contextlib.suppress(AttributeError):
            request.setTransferTimeout(10000)    # ms; Qt 5.15+/6 only
        reply = QgsNetworkAccessManager.blockingGet(request)
        if reply.error() != _NET_NO_ERROR:
            raise _TerrainError('Elevation data is currently unavailable.')
        image = QImage()
        if (not image.loadFromData(bytes(reply.content()))
                or image.width() != TILE_SIZE or image.height() != TILE_SIZE):
            raise _TerrainError('Elevation tile could not be decoded.')
        return image.convertToFormat(_IMG_RGB32)

class _TerrainLayerSampler:
    def __init__(self, layer):
        self._layer = layer
        if self._layer is not None:
            wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
            self._layer_dp = self._layer.dataProvider()
            self._layer_xform = QgsCoordinateTransform(wgs84, self._layer_dp.crs(), QgsProject.instance())

    def clear(self):
        pass

    def sample(self, lon, lat):
        if self._layer is None:
            raise _TerrainError('No Elevation layer available.')
        elev, rv = self._layer_dp.sample(self._layer_xform.transform(QgsPointXY(lon, lat)),1)
        if not rv:
            raise _TerrainError('Waypoint is outside the selected DEM layer.')
        if elev is None or not math.isfinite(elev):
            raise _TerrainError('The selected DEM layer has no data under the route.')
        return elev

# ── MTP PowerShell exit codes ─────────────────────────────────────────────
_MTP_EXIT_NAV_FAIL      = 1   # could not navigate path to waypoint folder
_MTP_EXIT_UUID_MISSING  = 3   # UUID folder gone between script 1 and script 2
_MTP_EXIT_UUID_NO_OPEN  = 4   # UUID folder exists but GetFolder returned None

# Run PowerShell silently — no console window flashes on screen (Windows only;
# 0 elsewhere so the creationflags argument stays valid on every platform).
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# Belt-and-suspenders alongside CREATE_NO_WINDOW: force the window hidden.
try:
    _STARTUPINFO = subprocess.STARTUPINFO()
    _STARTUPINFO.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _STARTUPINFO.wShowWindow = 0   # SW_HIDE
except Exception:
    _STARTUPINFO = None

# ── Silent MTP copy via IFileOperation ────────────────────────────────────
# Shell.CopyHere ignores FOF_NOCONFIRMATION/FOF_SILENT for MTP devices, so it
# always shows a progress window and a "replace this file?" prompt. The modern
# IFileOperation API honours those flags and overwrites silently and instantly.
# Bind the destination from the live Shell object's PIDL (MTP parsing paths are
# rejected by SHCreateItemFromParsingName).
_IFILEOP_CS = r'''using System;
using System.Runtime.InteropServices;
namespace FlyPathIFO {
  [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IShellItem {
    void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
    void GetParent(out IShellItem ppsi);
    void GetDisplayName(uint sigdnName, out IntPtr ppszName);
    void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
    void Compare(IShellItem psi, uint hint, out int piOrder);
  }
  [ComImport, Guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IFileOperation {
    uint Advise(IntPtr pfops, out uint pdwCookie);
    void Unadvise(uint dwCookie);
    void SetOperationFlags(uint dwOperationFlags);
    void SetProgressMessage([MarshalAs(UnmanagedType.LPWStr)] string pszMessage);
    void SetProgressDialog(IntPtr popd);
    void SetProperties(IntPtr pproparray);
    void SetOwnerWindow(IntPtr hwndOwner);
    void ApplyPropertiesToItem(IShellItem psiItem);
    void ApplyPropertiesToItems(IntPtr punkItems);
    void RenameItem(IShellItem psiItem, [MarshalAs(UnmanagedType.LPWStr)] string pszNewName, IntPtr pfopsItem);
    void RenameItems(IntPtr pUnkItems, [MarshalAs(UnmanagedType.LPWStr)] string pszNewName);
    void MoveItem(IShellItem psiItem, IShellItem psiDestinationFolder, [MarshalAs(UnmanagedType.LPWStr)] string pszNewName, IntPtr pfopsItem);
    void MoveItems(IntPtr punkItems, IShellItem psiDestinationFolder);
    void CopyItem(IShellItem psiItem, IShellItem psiDestinationFolder, [MarshalAs(UnmanagedType.LPWStr)] string pszCopyName, IntPtr pfopsItem);
    void CopyItems(IntPtr punkItems, IShellItem psiDestinationFolder);
    void DeleteItem(IShellItem psiItem, IntPtr pfopsItem);
    void DeleteItems(IntPtr punkItems);
    void NewItem(IShellItem psiDestinationFolder, uint dwFileAttributes, [MarshalAs(UnmanagedType.LPWStr)] string pszName, [MarshalAs(UnmanagedType.LPWStr)] string pszTemplateName, IntPtr pfopsItem);
    void PerformOperations();
    void GetAnyOperationsAborted([MarshalAs(UnmanagedType.Bool)] out bool pfAnyOperationsAborted);
  }
  public static class Op {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHCreateItemFromParsingName([MarshalAs(UnmanagedType.LPWStr)] string pszPath, IntPtr pbc, [In] ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);
    [DllImport("shell32.dll", PreserveSig = false)]
    static extern void SHGetIDListFromObject([MarshalAs(UnmanagedType.IUnknown)] object punk, out IntPtr ppidl);
    [DllImport("shell32.dll", PreserveSig = false)]
    static extern void SHCreateItemFromIDList(IntPtr pidl, [In] ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);
    static Guid IID = new Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe");
    static Guid CLSID = new Guid("3ad05575-8857-4850-9277-11b85bdb8e09");
    static IFileOperation New() {
      var op = (IFileOperation)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID));
      op.SetOperationFlags(1556); // FOF_SILENT|FOF_NOCONFIRMATION|FOF_NOERRORUI|FOF_NOCONFIRMMKDIR
      return op;
    }
    static IShellItem FromObject(object o) {
      IntPtr pidl; SHGetIDListFromObject(o, out pidl);
      Guid g = IID; IShellItem si; SHCreateItemFromIDList(pidl, ref g, out si);
      Marshal.FreeCoTaskMem(pidl);
      return si;
    }
    public static string CopyTo(string srcFile, object destFolderObj, string copyName) {
      string step = "src";
      try {
        Guid a = IID; IShellItem src; SHCreateItemFromParsingName(srcFile, IntPtr.Zero, ref a, out src);
        step = "dst"; IShellItem dst = FromObject(destFolderObj);
        step = "copy"; var op = New(); op.CopyItem(src, dst, copyName, IntPtr.Zero); op.PerformOperations();
        Marshal.ReleaseComObject(op);
        return "OK";
      } catch (Exception e) { return "ERR@" + step + ": " + e.Message; }
    }
  }
}'''

_IFILEOP_PS = "Add-Type -Language CSharp -TypeDefinition @'\n" + _IFILEOP_CS + "\n'@\n"

# ── Battery reserve ───────────────────────────────────────────────────────
# Fraction of each battery held in reserve when estimating how many batteries a
# mission needs. Manufacturer "battery_time_min" figures are ideal hover-to-empty
# numbers with no wind, turnarounds, or landing margin, so mapping plans are made
# against usable time = rated * (1 - reserve).
# Drone and camera specifications live in hardware/drones.json and are read via
# `registry` (see the hardware package).
_BATTERY_RESERVE = 0.30

# Full-automatic capture stops at every photo waypoint: each leg is timed by
# the engine's stop rule (speed up, brake, stop; see _full_auto_seconds).
# Default waypoints per mission, the same for every mission type and set
# whenever the platform changes: DJI Fly (consumer) caps a mission near 200,
# DJI Pilot 2 (enterprise) at 2,000. User adjustable.
_DEFAULT_MAX_WAYPOINTS = 100
_DEFAULT_MAX_WAYPOINTS_ENTERPRISE = 2000
# Most waypoints one mission may take: DJI Fly about 200, DJI Pilot 2
# (enterprise drones) 2,000 (the engine's limits).
_MAX_WAYPOINTS_CONSUMER = 200
_MAX_WAYPOINTS_ENTERPRISE = 2000

# ── Dark stylesheet (Litchi-inspired) ─────────────────────────────────────
STYLESHEET = """
QWidget {
    background-color: #1E2128;
    color: #D0D0D0;
    font-size: 11px;
    font-family: "Segoe UI", Arial, sans-serif;
}
/* Plain labels paint no background of their own, so the field captions
   ("Mission Type", "Capture", "Drone", ...) blend into whatever is behind
   them (the section card, or the panel) instead of showing a mismatched box.
   Labels that need a background set it via their own objectName rule, which is
   more specific and still wins. */
QLabel { background-color: transparent; }
/* Field labels ("Altitude", "Drone", ...) in a clear sky blue, bold (the
   same weight on Qt 5 and Qt 6), so they read sharply and apart from the
   white values beside them. */
QLabel#formLabel, QLabel#inlineFormLabel { color: #9CC4F2; font-weight: normal; }
QGroupBox {
    background-color: #202430;
    border: 1px solid #454A57;
    border-radius: 5px;
    margin-top: 10px;
    padding-top: 8px;
    font-weight: bold;
    color: #7FB3E8;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 8px;
    padding: 0 4px;
}
/* Per-section colour coding: a distinct hue per group for the title and border,
   so the growing list of sections is easy to tell apart at a glance. */
QGroupBox#missionGroup   { border-color: #3F6FA8; color: #7FB3E8; }
QGroupBox#areaGroup      { border-color: #3E8E63; color: #7FD69C; }
QGroupBox#flightGroup    { border-color: #A6772F; color: #F0B45A; }
QGroupBox#organizerGroup { border-color: #6E52A6; color: #B98CFF; }
/* Mission splitting: an inset card inside Adv. Mission Organizers. */
QFrame#splitCard {
    background-color: #252336; border: 1px solid #3E3460;
    border-left: 3px solid #8E6BE0; border-radius: 4px;
}
QLabel#subsectionLabel { color: #B98CFF; font-size: 9px; font-weight: bold; }
QGroupBox#safetyGroup    { border-color: #A65454; color: #F08A8A; }
QGroupBox#takeoffGroup   { border-color: #37847A; color: #5FD0C0; }
QGroupBox#exportGroup    { border-color: #9C5C86; color: #E79AD0; }
QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox {
    background-color: #2A2D35;
    border: 1px solid #3A3D45;
    border-radius: 3px;
    padding: 3px 6px;
    color: #F2F4F8;
    selection-background-color: #2D6DB5;
}
QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #2D6DB5;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
    background-color: #3A3D45;
    border-radius: 0 3px 3px 0;
}
QComboBox::drop-down:hover { background-color: #4A4D55; }
QComboBox::down-arrow { image: url(ARROW_DOWN_PATH); width: 10px; height: 6px; }
QComboBox QAbstractItemView {
    background-color: #2A2D35;
    border: 1px solid #3A3D45;
    selection-background-color: #2D6DB5;
    color: #E0E0E0;
    outline: none;
}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button,
QSpinBox::up-button,       QSpinBox::down-button {
    background-color: #3A3D45; border: none; width: 16px;
}
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover,
QSpinBox::up-button:hover,       QSpinBox::down-button:hover {
    background-color: #4A4D55;
}
QDoubleSpinBox::up-arrow, QSpinBox::up-arrow {
    image: url(ARROW_UP_PATH); width: 8px; height: 5px;
}
QDoubleSpinBox::down-arrow, QSpinBox::down-arrow {
    image: url(ARROW_DOWN_PATH); width: 8px; height: 5px;
}
QCheckBox {
    color: #EEF1F5;
    spacing: 6px;
    background-color: transparent;
}
QCheckBox::indicator {
    width: 14px; height: 14px;
    border: 1px solid #D0D0D0;
    border-radius: 3px;
    background-color: #2A2D35;
}
QCheckBox::indicator:hover { border: 1px solid #7FB3E8; }
QCheckBox::indicator:checked {
    background-color: #2D6DB5;
    border: 1px solid #7FB3E8;
}
QRadioButton {
    color: #EEF1F5;
    spacing: 6px;
}
QRadioButton::indicator {
    width: 14px; height: 14px;
    border: 1px solid #D0D0D0;
    border-radius: 8px;
    background-color: #2A2D35;
}
QRadioButton::indicator:hover { border: 1px solid #7FB3E8; }
QRadioButton::indicator:checked {
    background-color: #2D6DB5;
    border: 1px solid #7FB3E8;
}
QPushButton {
    background-color: #2D6DB5;
    color: white; border: none; border-radius: 4px;
    padding: 5px 10px; font-weight: bold;
}
QPushButton:hover   { background-color: #3A7EC6; }
QPushButton:pressed { background-color: #1F5A9E; }
QPushButton:disabled { background-color: #3A3D45; color: #77797F; }
/* Segmented toggles (Capture, Flight Path, Source): a rounded track with
   the chosen option as a pill in its section's colour. Only whole-corner rounding
   is used, which Qt 5 and Qt 6 both draw. */
QFrame#segmentBox {
    background-color: #23262E; border: 1px solid #3F4450; border-radius: 12px;
}
QPushButton[segment] {
    background-color: transparent; color: #C8CCD4;
    border: none; border-radius: 10px; padding: 3px 12px; font-weight: bold;
}
QPushButton[segment]:hover { background-color: #343844; color: #FFFFFF; }
QPushButton[segment]:checked {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3A80CC, stop:1 #2D6DB5);
    color: #FFFFFF;
}
/* The chosen pill takes its section's colour. */
QGroupBox#missionGroup QPushButton[segment]:checked {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #94C2F0, stop:1 #7FB3E8);
    color: #0F1A2A;
}
QGroupBox#areaGroup QPushButton[segment]:checked {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #95E2B0, stop:1 #7FD69C);
    color: #0F1A2A;
}
QGroupBox#flightGroup QPushButton[segment]:checked {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F5C47A, stop:1 #F0B45A);
    color: #1A1405;
}
QPushButton#exportBtn {
    background-color: #F0A500; color: #1A1A1A; font-size: 12px;
}
QPushButton#exportBtn:hover   { background-color: #FFB520; }
QPushButton#exportBtn:pressed { background-color: #D09000; }

QPushButton#previewBtn {
    color: white; border: none; border-radius: 18px;
    padding: 0 16px; font-size: 12px; font-weight: bold;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2D6DB5, stop:1 #1FA3A0);
}
QPushButton#previewBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3A80CC, stop:1 #27B8B4);
}
QPushButton#previewBtn:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #245A96, stop:1 #188783);
}
QPushButton#previewBtn[stale="true"] {
    color: #1A1A1A;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #F0A500, stop:1 #F07A2A);
}
QPushButton#previewBtn[stale="true"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FFB520, stop:1 #FF8A3A);
}
QPushButton#clearPreviewBtn {
    background-color: #23262D; border: 1px solid #4A4F5A; border-radius: 18px;
    padding: 0;
}
QPushButton#clearPreviewBtn:hover   { background-color: #3A1F22; border-color: #C0505A; }
QPushButton#clearPreviewBtn:pressed { background-color: #4A2428; }
QPushButton#drawPolygonBtn, QPushButton#drawCircleBtn, QPushButton#addRingBtn {
    background-color: #1E3A1E; color: #80C880;
    border: 1px solid #2E5A2E; font-weight: bold;
}
QPushButton#drawPolygonBtn:hover, QPushButton#drawCircleBtn:hover,
QPushButton#addRingBtn:hover { background-color: #2A4D2A; }
QPushButton#addRingBtn:disabled { background-color: #2A2D35; color: #6A6D75; border: 1px solid #3A3D45; }
QPushButton#drawPolygonBtn:checked, QPushButton#drawCircleBtn:checked {
    background-color: #2A6A2A; border: 1px solid #40A040; color: #AAFAAA;
}
QPushButton#autoDirectionBtn {
    background-color: #3A3D45; color: #D0D0D0;
    font-weight: normal; font-size: 10px; padding: 3px 6px;
}
QPushButton#autoDirectionBtn:hover { background-color: #4A4D55; }
QPushButton#autoDirectionBtn:checked { background-color: #2A6A2A; color: #AAFAAA; }
QPushButton#removePolygonBtn, QPushButton#removeCircleBtn, QPushButton#removeRingBtn {
    background-color: #5A2020; color: #FF8888;
    border: 1px solid #7A3030; border-radius: 3px;
    font-weight: bold; padding: 3px 6px;
}
QPushButton#removePolygonBtn:hover, QPushButton#removeCircleBtn:hover,
QPushButton#removeRingBtn:hover { background-color: #7A2525; color: #FFAAAA; }
QPushButton#editPolygonBtn, QPushButton#editCircleBtn,
QPushButton#editCircleBtn:checked {
    background-color: #203A5A; color: #88BBFF;
    border: 1px solid #305A7A; border-radius: 3px;
    font-weight: bold; padding: 3px 6px;
}
QPushButton#editPolygonBtn:hover, QPushButton#editCircleBtn:hover { background-color: #254A7A; color: #AACCFF; }
QPushButton#useSelectionBtn {
    background-color: #2A3A2A; color: #80C880;
    border: 1px solid #3A5A3A; border-radius: 3px;
    font-weight: normal; padding: 4px 8px;
}
QPushButton#useSelectionBtn:hover { background-color: #354535; color: #AAFAAA; }
QScrollArea { border: none; background-color: transparent; }
QScrollBar:vertical {
    background-color: #2A2D35; width: 7px; border-radius: 3px;
}
QScrollBar::handle:vertical {
    background-color: #4A4D55; border-radius: 3px; min-height: 20px;
}
QScrollBar::handle:vertical:hover  { background-color: #5A5D65; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QLabel#areaLabel,
QLabel#frontOverlapLabel,
QLabel#flightTimeLabel, QLabel#distanceLabel, QLabel#photosLabel,
QLabel#linesLabel, QLabel#batteriesLabel, QLabel#coverageLabel {
    color: #F0A500; font-weight: bold;
}
QLabel#selectionInfo { color: #8A93A0; font-size: 11px; }
QLabel#frontOverlapWarnLabel {
    color: #E05050; font-weight: bold;
}
QLabel#lowAltitudeWarnLabel { color: #FF5A5A; font-weight: bold; }
QLabel#cameraInfoLabel { color: #7FB3E8; font-size: 10px; }
QWidget#actionBar {
    border-top: 1px solid #3A3D45; background-color: #181B22;
}
QPushButton#rcBrowseBtn {
    background-color: #2A3A4A; color: #7FB3E8;
    font-weight: normal; font-size: 10px; padding: 3px 6px;
    border-radius: 3px; border: 1px solid #3A5A7A;
}
QPushButton#rcBrowseBtn:hover { background-color: #354A5E; }
QLabel#rcThumb {
    color: #6A7686;
    font-size: 10px;
    background-color: #15181E;
    border: 1px solid #2A2D35;
    border-radius: 3px;
    padding: 2px;
}
QLabel#infoBar {
    color: #7FB3E8;
    font-size: 10px;
    padding: 4px 8px 4px 10px;
    background-color: #1A1D24;
    border-top: 1px solid #2A2D35;
    border-left: 3px solid #2D6DB5;
}
QLabel#infoBarIdle {
    color: #4A5568;
    font-size: 10px;
    padding: 4px 8px 4px 10px;
    background-color: #1A1D24;
    border-top: 1px solid #2A2D35;
    border-left: 3px solid #3A3D45;
}
QWidget#linksFooter {
    border-top: 1px solid #2A2D35;
    background-color: #15181E;
}
QPushButton#footerRepo {
    color: #C9D1D9; background-color: transparent;
    border: none; font-size: 11px; font-weight: bold;
    padding: 1px 2px; text-align: left;
}
QPushButton#footerRepo:hover { color: #FFFFFF; }
QPushButton#footerLink {
    color: #8A93A0; background-color: transparent;
    border: none; font-size: 10px; padding: 1px 6px;
    text-align: left;
}
QPushButton#footerLink:hover { color: #F0A500; }
QPushButton#footerSite {
    color: #7FB3E8; background-color: transparent;
    border: none; font-size: 10px; padding: 1px 2px;
    text-align: left;
}
QPushButton#footerSite:hover { color: #A9D0FF; }
"""


_INFO_IDLE = 'ⓘ  Hover over any field to see what it does.'

# Community links shown in the panel footer. FlyPath is free and open-source, so
# issue reports and contributions are how it grows; these open in the system
# browser. The repo header links to GitHub; a separate link points to the site.
_REPO_URL     = 'https://github.com/dronnix-io/FlyPath'
_BUG_URL      = _REPO_URL + '/issues/new?template=bug_report.yml'
_FEATURE_URL  = _REPO_URL + '/issues/new?template=feature_request.yml'
_CONTRIB_URL  = _REPO_URL + '/blob/main/CONTRIBUTING.md'
_README_URL   = _REPO_URL + '#readme'
_SITE_URL     = 'https://flypath.io/?utm_source=qgis&utm_medium=plugin&utm_campaign=web_planner'

# ── Map preview colour constants ───────────────────────────────────────────
_COLOR_START_MARKER = preview_layers.START_COLOR
_COLOR_END_MARKER = preview_layers.END_COLOR


_RC_THUMB_SIZE = QSize(192, 108)    # 16:9 preview beside the mission picker
_RC_FOLDER_HINT = ('The RC waypoint folder FlyPath writes the mission into: %s. '
                   'Set by Detect RC or Locate….')


class _HoverFilter(QObject):
    """Event filter that writes a hint to a shared info label on mouse enter/leave."""

    def __init__(self, label, text, parent=None, on_change=None):
        super().__init__(parent)
        self._label = label
        self._text  = text
        self._on_change = on_change

    def eventFilter(self, obj, event):
        if event.type() == _EventEnter:
            self._label.setObjectName('infoBar')
            self._label.setStyleSheet('')   # re-apply via object name
            self._label.setText('ⓘ  ' + self._text)
            self._label.style().unpolish(self._label)
            self._label.style().polish(self._label)
            if self._on_change:
                self._on_change()
        elif event.type() == _EventLeave:
            self._label.setObjectName('infoBarIdle')
            self._label.setStyleSheet('')
            self._label.setText(_INFO_IDLE)
            self._label.style().unpolish(self._label)
            self._label.style().polish(self._label)
            if self._on_change:
                self._on_change()
        return False   # never consume the event


# Item-data roles for the shell browser (plain ints: binding-agnostic, and
# Qt.UserRole is always 0x0100).
_ROLE_PARTS  = 256   # the list of folder names from "This PC" to this item
_ROLE_LOADED = 257   # whether this item's children have been fetched yet


class _RcFolderBrowser(QDialog):
    """
    A folder picker that browses the Windows shell namespace, so it can reach
    MTP devices (the DJI RC) which the standard folder dialog cannot show.

    Children are loaded lazily (one shell scan per expand) via the supplied
    list_children(parts) -> [name, ...] callable.
    """

    def __init__(self, list_children, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Select the RC waypoint folder')
        self._list_children = list_children

        v = QVBoxLayout(self)
        hint = QLabel(
            'Browse to the waypoint folder, then click Select. On the RC it is:'
            '\nDJI RC › Internal shared storage › Android › data '
            '› dji.go.v5 › files › waypoint'
        )
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemExpanded.connect(self._on_expand)
        self.tree.currentItemChanged.connect(self._on_sel)
        v.addWidget(self.tree, 1)

        buttons = QDialogButtonBox(_DBB_OK | _DBB_CANCEL)
        self._ok = buttons.button(_DBB_OK)
        self._ok.setText('Select')
        self._ok.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

        self.resize(440, 480)
        self._add_children(None, [])   # populate "This PC"

    def _add_children(self, parent_item, parts):
        QApplication.setOverrideCursor(_WaitCursor)
        try:
            names = self._list_children(parts)
        except Exception:
            names = []
        finally:
            QApplication.restoreOverrideCursor()
        for name in names:
            path, _, label = name.partition('\0')
            item = QTreeWidgetItem([label or path])
            item.setData(0, _ROLE_PARTS, parts + [path])
            item.setData(0, _ROLE_LOADED, False)
            item.addChild(QTreeWidgetItem(['…']))   # dummy → shows arrow
            if parent_item is None:
                self.tree.addTopLevelItem(item)
            else:
                parent_item.addChild(item)

    def _on_expand(self, item):
        if item.data(0, _ROLE_LOADED):
            return
        item.setData(0, _ROLE_LOADED, True)
        item.takeChildren()                       # drop the dummy
        self._add_children(item, item.data(0, _ROLE_PARTS))

    def _on_sel(self, current, _previous):
        self._ok.setEnabled(bool(current) and current.data(0, _ROLE_PARTS) is not None)

    def selected_parts(self):
        item = self.tree.currentItem()
        return item.data(0, _ROLE_PARTS) if item else None


class _SegmentButton(QPushButton):
    """One choice of a segmented toggle: a checkable button that, in an
    exclusive QButtonGroup, behaves like a radio button."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setCursor(_PointingCursor)


def _segmented(*radios):
    """Join choice buttons into one segmented toggle: a rounded track with the
    chosen option as a filled pill. Their button groups keep one checked."""
    box = QFrame()       # a frame, so Qt 5 also rounds the track
    box.setObjectName('segmentBox')
    layout = QHBoxLayout(box)
    layout.setContentsMargins(2, 2, 2, 2)     # the track shows around the pill
    layout.setSpacing(2)
    for index, radio in enumerate(radios):
        place = ('only' if len(radios) == 1 else 'first' if index == 0
                 else 'last' if index == len(radios) - 1 else 'middle')
        radio.setProperty('segment', place)
        radio.style().unpolish(radio)     # apply the segment rules now
        radio.style().polish(radio)
        layout.addWidget(radio)
    return box


def _drawn_icon(draw, color, size=18):
    """An icon drawn with the painter (at 3x, for sharp scaling) in `color`."""
    pixmap = QPixmap(size * 3, size * 3)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(_Antialias, True)
        painter.scale(3, 3)
        draw(painter, QColor(color))
    finally:
        painter.end()
    return QIcon(pixmap)


def _round_pen(color, width):
    pen = QPen(color, width)
    pen.setCapStyle(_RoundCap)
    pen.setJoinStyle(_RoundJoin)
    return pen


def _draw_route(painter, color):
    """A flight path: a zig-zag survey line with its waypoints."""
    points = [QPointF(3, 14), QPointF(7, 5), QPointF(11, 13), QPointF(15, 4)]
    painter.setPen(_round_pen(color, 1.8))
    painter.drawPolyline(QPolygonF(points))
    painter.setPen(_NoPen)
    painter.setBrush(color)
    for point in points:
        painter.drawEllipse(point, 1.9, 1.9)


def _draw_refresh(painter, color):
    """A circular arrow, for Regenerate on Map."""
    painter.setPen(_round_pen(color, 1.9))
    painter.drawArc(QRectF(3.5, 3.5, 11, 11), 40 * 16, 280 * 16)
    painter.setPen(_NoPen)
    painter.setBrush(color)
    tip = QPainterPath(QPointF(14.8, 2.5))
    tip.lineTo(QPointF(15.5, 8.0))
    tip.lineTo(QPointF(10.6, 6.3))
    tip.closeSubpath()
    painter.drawPath(tip)


def _draw_bin(painter, color):
    """A waste bin, for Clear Preview."""
    painter.setPen(_round_pen(color, 1.6))
    painter.drawLine(QPointF(3.5, 5), QPointF(14.5, 5))
    painter.drawPolyline(QPolygonF([QPointF(7, 5), QPointF(7.6, 3),
                                    QPointF(10.4, 3), QPointF(11, 5)]))
    painter.drawPolyline(QPolygonF([QPointF(5, 5), QPointF(6, 15),
                                    QPointF(12, 15), QPointF(13, 5)]))
    painter.drawLine(QPointF(9, 7.5), QPointF(9, 12.5))


def style_tabs(tabs):
    """Planner and My missions: traditional tabs with clear contrast. The
    chosen tab is bright with a blue accent along its top; the other is
    muted and brightens on hover."""
    bar = tabs.tabBar()
    bar.setExpanding(False)
    # Bold through the font, not only the stylesheet: the tab width is measured
    # from the bar's font, so a stylesheet-only bold clipped the last letter.
    font = bar.font()
    font.setBold(True)
    bar.setFont(font)
    tabs.setStyleSheet(tabs.styleSheet() + _TAB_STYLE)


_TAB_STYLE = """
QTabWidget::pane { border: 1px solid #343843; top: -1px; background-color: #1E2128; }
QTabBar::tab {
    background-color: #262A33; color: #A8B0BE;
    font-weight: bold; padding: 5px 16px; margin-right: 2px;
    border: 1px solid #343843; border-bottom: none;
    border-top-left-radius: 5px; border-top-right-radius: 5px;
}
QTabBar::tab:hover { background-color: #2E333E; color: #E6EAF0; }
QTabBar::tab:selected {
    background-color: #1E2128; color: #FFFFFF;
    border-top: 2px solid #3F9BFF;
}
QTabBar::tab:!selected { margin-top: 2px; }
"""


class _PreviewButton(QPushButton):
    """Preview on Map, a gradient pill with a flight-path icon. It turns
    amber with a refresh icon while it reads Regenerate on Map, so an
    out-of-date plan stands out."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setText(text)          # sets the matching icon and state too

    def setText(self, text):
        super().setText(text)
        stale = text.startswith('Regenerate')
        self.setIcon(_drawn_icon(_draw_refresh if stale else _draw_route,
                                 '#1A1A1A' if stale else '#FFFFFF'))
        self.setProperty('stale', stale)
        self.style().unpolish(self)
        self.style().polish(self)


class _ClearButton(QPushButton):
    """Clear Preview as a round bin that turns red on hover."""

    def __init__(self, parent=None):
        super().__init__('', parent)
        self._icons = (_drawn_icon(_draw_bin, '#C8CCD4'), _drawn_icon(_draw_bin, '#FF9A9A'))
        self.setIcon(self._icons[0])

    def enterEvent(self, event):
        self.setIcon(self._icons[1])
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setIcon(self._icons[0])
        super().leaveEvent(event)


class _ClickableLabel(QLabel):
    """A QLabel that emits `clicked` when it holds an image and is pressed."""
    clicked = pyqtSignal()

    def mousePressEvent(self, event):
        pm = self.pixmap()
        if pm is not None and not pm.isNull():
            self.clicked.emit()
        super().mousePressEvent(event)


class _ZoomView(QGraphicsView):
    """QGraphicsView with mouse-wheel zoom (drag-to-pan is set by the caller)."""

    def wheelEvent(self, event):
        factor = 1.25 if event.angleDelta().y() > 0 else 1 / 1.25
        self.scale(factor, factor)


class _ThumbnailViewer(QDialog):
    """A resizable window showing the full mission image with zoom and pan."""

    def __init__(self, image_path, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        self._view = _ZoomView()
        self._view.setDragMode(_ScrollHandDrag)
        self._view.setTransformationAnchor(_AnchorUnderMouse)
        scene = QGraphicsScene(self)
        self._item = scene.addPixmap(QPixmap(image_path))
        self._item.setTransformationMode(_SmoothTrans)
        self._view.setScene(scene)
        layout.addWidget(self._view, 1)

        hint = QLabel('Scroll to zoom  ·  drag to pan')
        hint.setAlignment(_AlignCenter)
        layout.addWidget(hint)

    def showEvent(self, event):
        super().showEvent(event)
        self._view.fitInView(self._item, _KeepAspect)


class FlyPathDialog(SurveyLifecycleMixin, WebsiteSyncLifecycleMixin, OrbitMixin, PanoramaMixin,
                    LowAltitudeMixin, QWidget):

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface

        # State
        self._website_link = None  # session-only: id, revision and account scope
        self._hud                = None   # flight-stats card overlaid on the map
        self._info_hud           = None   # info/hint card overlaid under the stats
        self._terrain            = _TerrainSampler()  # in-memory DEM, no disk cache
        self._terrain_warned     = False  # only warn once when elevation is down
        self._live_elevations    = None   # ground elevations parallel to _live_waypoints
        self._live_heights       = None   # per-mission flight heights for the preview
        self._live_ground        = None   # per-mission ground elevations for the preview
        self._gen_elevations     = None   # elevations from the last _generate_waypoints
        self._survey_polygon     = None
        self._survey_polygon_crs = None
        self._survey_line        = None   # corridor centre line (Corridor Mapping)
        self._survey_line_crs    = None
        self._corridor_band_layer_id = None  # illustrative buffered-corridor overlay
        self._corridor_breaks    = set()  # {(part_idx, vert_idx)} mission-break vertices
        self._break_layer_id     = None   # markers for the chosen break vertices
        self._break_tool         = None   # active vertex-pick map tool
        self._current_kind       = '2d'   # tracks Mission Type for kind switches
        self._orbit_init_state()
        self._panorama_init_state()
        self._draw_tool          = None
        self._selected_layer_id  = None   # layer carrying the current map selection
        self._monitored_layer_id = None   # layer whose edit signals we're connected to
        self._prev_map_tool      = None
        self._syncing_selection  = False  # guard: prevent selectByIds re-entrance
        self._survey_area_layer_id = None  # temporary drawn-polygon layer
        self._preview_layer_ids  = []     # [path_line_id, waypoints_id]
        self._waypoints          = []
        self._shot_spacing_m     = 0.0
        self._missions           = []     # last previewed plan, split into sub-missions
        self._live_waypoints     = None   # last grid computed for stats/live sync
        self._live_missions      = None   # last grid split by the current split count
        self._planning = PlanningLifecycle()
        self._preview_heights    = []     # committed preview values parallel to missions
        self._preview_ground     = []
        self._split_choice_required = False
        self._terrain_failed     = False
        self._terrain_flights    = None   # per-flight terrain waypoints and heights (oblique, orbit, panorama)
        self._loading_mission    = False
        self._split_overridden   = False  # user typed a split count; stop auto-tracking
        self._setting_split      = False  # guard: programmatic splitSpin.setValue()
        self._rc_waypoint_path   = None   # detected RC waypoint folder display path
        self._thumb_dir          = None   # session cache for pulled RC mission thumbnails
        self._current_thumb_full = None   # full-res preview path for the zoom viewer
        self._render_cache       = {}     # uuid -> rendered waypoint preview path
        self._takeoff_layer_id   = None   # map layer id of the takeoff-zone overlay
        self._contour_layer_id   = None   # map layer id of the DEM contour overlay
        self._source_mode        = 'draw'   # survey-area source: layer|selection|draw

        self._build_ui()
        self._tag_form_labels()
        # Collapse hidden rows from here on, so gaps stay even on Qt 5.
        for form in (self._mission_form, self._area_form, self._flight_form,
                     self._organizer_form, self._route_form):
            form_rows.track(form)
        self._setup_combos()
        self._connect_signals()
        QgsProject.instance().cleared.connect(self._forget_website_mission)
        self._update_camera_info()
        self._apply_speed_range()
        self._apply_drone_capabilities()
        self._apply_source_mode()
        self._update_gsd()
        self._update_interval()
        self._update_takeoff_gsd_var()
        self._fit_panel_width()

    def _tag_form_labels(self):
        """Name every form label, so the stylesheet can colour labels apart
        from the values beside them."""
        for form in self.findChildren(QFormLayout):
            for row in range(form.rowCount()):
                item = form.itemAt(row, _LabelRole)
                label = item.widget() if item is not None else None
                if isinstance(label, QLabel) and not label.objectName():
                    label.setObjectName('formLabel')
                    # Qt 6 may have styled it already: apply the label rule now.
                    label.style().unpolish(label)
                    label.style().polish(label)

    def _fit_panel_width(self):
        """Let the dock shrink only down to the natural minimum width of its
        content (where the two-column sections still fit), not smaller. The
        scroll area would otherwise let the content be squeezed indefinitely.

        Runs once the panel is filled in (dropdown items, read-outs), since
        those widen it. Widgets are styled lazily, on first show; measured
        before that, Qt 5 sizes them with the default style, far wider than
        the panel's own."""
        content = self._scroll_content
        self.ensurePolished()
        self._fit_spin_boxes()
        for widget in self.findChildren(QWidget):      # drop the unstyled sizes
            widget.updateGeometry()
        for layout in self.findChildren(QLayout):
            layout.invalidate()
        content.layout().activate()
        # + vertical scrollbar allowance so the content is not clipped at min;
        # small floor guards against a degenerate hint before the first show.
        min_w = content.minimumSizeHint().width() + 10
        self.setMinimumWidth(max(min_w, 260))

    # ── Hover-hint helper ─────────────────────────────────────────────────

    def _set_oblique_pitch_range(self, system):
        """Pilot 2 Smart Oblique takes -80 to -45; every other mode keeps
        -85 to -20 and gets back the angle it had before System mode."""
        spin = self.obliquePitchSpin
        if system:
            if getattr(self, '_pitch_before_system', None) is None:
                self._pitch_before_system = spin.value()
            spin.setRange(-80, -45)
            return
        spin.setRange(-85, -20)
        saved = getattr(self, '_pitch_before_system', None)
        self._pitch_before_system = None
        if saved is not None:
            spin.setValue(saved)

    def _tip(self, widget, text):
        """Attach a hover hint to widget — shown in the info bar, not as a tooltip."""
        widget.setToolTip('')   # disable floating tooltip
        f = _HoverFilter(self.infoBar, text, parent=widget,
                         on_change=self._refresh_info_hud)
        widget.installEventFilter(f)

    # ── UI construction ───────────────────────────────────────────────────

    def _build_ui(self):
        plugin_dir = os.path.dirname(os.path.abspath(__file__))
        arrow_down = os.path.join(plugin_dir, 'arrow_down.svg').replace('\\', '/')
        arrow_up   = os.path.join(plugin_dir, 'arrow_up.svg').replace('\\', '/')
        self.setStyleSheet(
            STYLESHEET
            .replace('ARROW_DOWN_PATH', arrow_down)
            .replace('ARROW_UP_PATH',   arrow_up)
        )

        outer = QVBoxLayout(self)
        outer.setSpacing(0)
        outer.setContentsMargins(0, 0, 0, 0)

        # Scrollable form area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(_FrameNoFrame)

        content = QWidget()
        scroll_layout = QVBoxLayout(content)
        scroll_layout.setSpacing(8)    # gaps between the section cards
        scroll_layout.setContentsMargins(6, 6, 6, 6)

        # Info label must exist before group builders call self._tip(). It no
        # longer lives in the panel: it is placed in a HUD card on the map canvas
        # (under the Mission Stats card) by _build_info_hud().
        self.infoBar = QLabel(_INFO_IDLE)
        self.infoBar.setObjectName('infoBarIdle')
        self.infoBar.setWordWrap(True)

        # Mission Setup and Survey Area across the panel, then two columns:
        # Flight Parameters and Safety Actions (left) beside Adv. Mission
        # Organizers and Takeoff Zone (right).
        scroll_layout.addWidget(self._build_mission_group())
        scroll_layout.addWidget(self._build_area_group())

        params_row = QHBoxLayout()
        params_row.setSpacing(6)

        # Gimbal angle and photo interval are fixed for 2D mapping and do not
        # affect the waypoints, so they are kept internally rather than shown.
        self._init_internal_camera_widgets()

        flight_col = QVBoxLayout()
        flight_col.setSpacing(8)
        flight_col.addWidget(self._build_flight_group())
        self._safetyGroup = self._build_advanced_group()
        flight_col.addWidget(self._safetyGroup)
        flight_col.addStretch()
        self._flight_col = flight_col

        # Right column: how the grid becomes deliverable missions, then where
        # to take off from.
        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        right_col.addWidget(self._build_organizer_group())
        right_col.addWidget(self._build_takeoff_group())
        right_col.addStretch()
        self._right_col = right_col

        params_row.addLayout(flight_col, 1)
        params_row.addLayout(right_col, 1)
        scroll_layout.addLayout(params_row)

        # Statistics live in a HUD card overlaid on the map canvas (outside the
        # panel), shown when a plan exists. Built here so the stat labels exist
        # for _update_stats. The info/hint card sits just under it.
        # Drawing only starts from a Draw button: turn off a FlyPath tool an
        # earlier copy of the plugin left on the map.
        drop_flypath_tool(self.iface.mapCanvas())
        self._hud = self._build_stats_hud()
        self._info_hud = self._build_info_hud()
        scroll_layout.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        outer.addWidget(self._build_action_bar())
        outer.addWidget(self._build_links_footer())

        self._scroll_content = content

    def _build_mission_group(self):
        group = QGroupBox('Mission Setup')
        group.setObjectName('missionGroup')
        form  = QFormLayout(group)
        self._mission_form = form   # kept so hidden rows collapse evenly
        form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        form.setSpacing(6)

        # Mission Name: one name for the mission everywhere: the KMZ file name,
        # the mission in My missions on flypath.io, and in DJI Pilot 2.
        self.missionNameEdit = QLineEdit()
        self.missionNameEdit.setPlaceholderText('e.g. North field trial')
        self._tip(self.missionNameEdit,
            'The mission\'s name. It names the KMZ file, the mission in My '
            'missions on flypath.io, and for enterprise drones the mission in DJI '
            'Pilot 2. Renaming a mission linked to flypath.io renames it there on '
            'the next Update.')
        form.addRow('Mission Name', self.missionNameEdit)

        # Platform: Consumer (DJI Fly) or Enterprise (DJI Pilot 2). It filters
        # the Drone list and the controller destination.
        self.platformConsumerRadio = _SegmentButton('Consumer')
        self.platformEnterpriseRadio = _SegmentButton('Enterprise')
        self.platformConsumerRadio.setChecked(True)
        self._platformGroup = QButtonGroup(self)
        self._platformGroup.addButton(self.platformConsumerRadio)
        self._platformGroup.addButton(self.platformEnterpriseRadio)
        self._tip(self.platformConsumerRadio,
            'Consumer drones (DJI Fly: Mini, Air, Mavic) fly the waypoint '
            'missions FlyPath plans.')
        self._tip(self.platformEnterpriseRadio,
            'Enterprise drones (DJI Pilot 2: Matrice 4, Matrice 3D, Matrice 30 '
            'and Mavic 3 Enterprise series) fly a DJI mapping route (System) '
            'or FlyPath\'s '
            'waypoints (Waypoint).')
        # Enterprise mission mode, beside Platform: System (DJI Pilot 2 lays
        # out its own mapping route: 2D, Smart Oblique or linear) or Waypoint
        # (Pilot 2 flies FlyPath's waypoints). It sets the Mission Type list.
        self.entSystemRadio = _SegmentButton('System')
        self.entWaypointRadio = _SegmentButton('Waypoint')
        self.entSystemRadio.setChecked(True)
        self._entModeGroup = QButtonGroup(self)
        self._entModeGroup.addButton(self.entSystemRadio)
        self._entModeGroup.addButton(self.entWaypointRadio)
        self._tip(self.entSystemRadio,
            'System: DJI Pilot 2 lays out the flight lines itself from a DJI '
            'mapping route (an area route for 2D Mapping, Smart Oblique for '
            'Oblique Mapping, a linear route for Corridor Mapping). Orbit and '
            'Panorama are in Waypoint mode.')
        self._tip(self.entWaypointRadio,
            'Waypoint: DJI Pilot 2 flies FlyPath\'s waypoints and takes a photo '
            'at each one, like a consumer full-automatic mission. Every mission '
            'type is available.')
        platform_row = QWidget()
        platform_layout = QHBoxLayout(platform_row)
        platform_layout.setContentsMargins(0, 0, 0, 0)
        platform_layout.setSpacing(8)
        platform_layout.addWidget(_segmented(self.platformConsumerRadio,
                                             self.platformEnterpriseRadio))
        platform_layout.addSpacing(10)
        self._entModeRow = QWidget()   # shown for enterprise only
        ent_mode_layout = QHBoxLayout(self._entModeRow)
        ent_mode_layout.setContentsMargins(0, 0, 0, 0)
        ent_mode_layout.setSpacing(8)
        mode_caption = QLabel('Mode')
        mode_caption.setObjectName('inlineFormLabel')
        ent_mode_layout.addWidget(mode_caption)
        ent_mode_layout.addWidget(_segmented(self.entSystemRadio, self.entWaypointRadio))
        self._entModeRow.setVisible(False)   # consumer by default
        platform_layout.addWidget(self._entModeRow)
        platform_layout.addStretch()
        form.addRow('Platform', platform_row)

        self.missionTypeCombo = QComboBox()
        self.missionTypeCombo.addItems(list(MISSION_TYPES))
        self._tip(self.missionTypeCombo,
            'The kind of mission to plan. 2D Mapping flies a grid over a survey '
            'polygon. Oblique Mapping flies that grid with a tilted camera, once '
            'facing each side, for 3D models of an area. Corridor Mapping follows '
            'a centre line (roads, pipelines, rivers) and covers a buffer each '
            'side. Orbit (3D Model) circles a centre point, facing it with a '
            'tilted camera, for 3D models. Panorama takes photos all around one '
            'point, for a stitched 360° panorama.')
        form.addRow('Mission Type', self.missionTypeCombo)

        # Capture mode for mapping missions: how the camera is triggered.
        self.captureSemiRadio = _SegmentButton('Semi')
        self.captureFullRadio = _SegmentButton('Full')
        self.captureSemiRadio.setChecked(True)
        self._captureGroup = QButtonGroup(self)
        self._captureGroup.addButton(self.captureSemiRadio)
        self._captureGroup.addButton(self.captureFullRadio)
        self._tip(self.captureSemiRadio,
            'Semi-automatic: flies a grid of flight lines; you set the camera to '
            'interval capture before takeoff.')
        self._tip(self.captureFullRadio,
            'Full-automatic: places a waypoint at every photo and the drone '
            'shoots automatically (stop-and-shoot), so no manual interval is '
            'needed. Slower and uses more battery because the drone stops at '
            'each photo.')
        # Flight Path: how the drone connects waypoints. DJI Fly reshuffles a
        # straight-line mission if it is saved or cloud-synced on the controller
        # (issue #13), so Curved is the recommended default.
        self.pathCurvedRadio = _SegmentButton('Curved')
        self.pathStraightRadio = _SegmentButton('Straight')
        self.pathCurvedRadio.setChecked(True)
        self._pathGroup = QButtonGroup(self)
        self._pathGroup.addButton(self.pathCurvedRadio)
        self._pathGroup.addButton(self.pathStraightRadio)
        self._tip(self.pathCurvedRadio,
            "Curved (recommended): DJI Fly's native flight path. The mission "
            'survives a save or cloud-sync on the controller unchanged. At photo '
            'spacing the flight lines stay essentially straight and only the '
            'turnarounds curve.')
        self._tip(self.pathStraightRadio,
            'Straight: dead-straight flight lines with a stop at each point (best '
            'mapping geometry). DJI Fly reconnects the waypoints out of order if '
            'you save or cloud-sync the mission on the controller, so use this '
            'only when you will not re-save it there.')

        # Capture and Flight Path share one line; orbits hide the path part.
        capture_row = QWidget()
        capture_layout = QHBoxLayout(capture_row)
        capture_layout.setContentsMargins(0, 0, 0, 0)
        capture_layout.setSpacing(8)
        self._captureToggle = _segmented(self.captureSemiRadio, self.captureFullRadio)
        capture_layout.addWidget(self._captureToggle)
        capture_layout.addSpacing(10)
        self._pathRow = QWidget()
        path_layout = QHBoxLayout(self._pathRow)
        path_layout.setContentsMargins(0, 0, 0, 0)
        path_layout.setSpacing(8)
        path_caption = QLabel('Flight Path')
        self._pathCaption = path_caption   # hidden when the row is the path alone
        path_caption.setObjectName('inlineFormLabel')
        path_layout.addWidget(path_caption)
        path_layout.addWidget(_segmented(self.pathCurvedRadio, self.pathStraightRadio))
        capture_layout.addWidget(self._pathRow)
        capture_layout.addStretch()
        self._captureRow = capture_row
        form.addRow('Capture', capture_row)

        self.droneModelCombo = QComboBox()
        self._tip(self.droneModelCombo,
            'Your drone model — determines camera sensor specs, '
            'maximum speed, and battery endurance used in all calculations.')
        form.addRow('Drone', self.droneModelCombo)

        # Sensor: shown only for drones with more than one capture option
        # (Matrice 4T: Wide, IR, Wide + IR). It sets the GSD and spacing and the
        # lens written into the mission. Buttons are rebuilt per drone and per
        # enterprise mode: Waypoint mode leaves out the combined options (Wide +
        # IR, RGB + Multispectral).
        self._sensorGroup = QButtonGroup(self)
        self._sensorButtons = []
        # The sensor the pilot last chose, restored when it is offered again
        # (a combined option after a switch to Waypoint mode and back).
        self._sensor_choice = None
        self._sensorRow = QWidget()
        self._sensorLayout = QHBoxLayout(self._sensorRow)
        self._sensorLayout.setContentsMargins(0, 0, 0, 0)
        self._sensorLayout.addStretch()
        self._sensorBox = None
        form.addRow('Sensor', self._sensorRow)
        self._set_row_visible(form, self._sensorRow, False)

        self.cameraInfoLabel = QLabel('—')
        self.cameraInfoLabel.setObjectName('cameraInfoLabel')
        self._tip(self.cameraInfoLabel,
            'Camera sensor summary for the selected drone. '
            'Used to calculate GSD, footprint size, and photo interval.')
        form.addRow('Camera', self.cameraInfoLabel)

        return group

    def _build_area_group(self):
        group = QGroupBox('Survey Area')
        group.setObjectName('areaGroup')
        form  = QFormLayout(group)
        self._area_form = form   # kept so corridor mode can relabel the Area row
        form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        form.setSpacing(6)

        # Source: use an existing polygon (layer / selection) or draw one. Only
        # the fields for the chosen source are shown, keeping the section compact.
        self.sourceLayerRadio     = _SegmentButton('Layer')
        self.sourceSelectionRadio = _SegmentButton('Selection')
        self.sourceDrawRadio      = _SegmentButton('Draw')
        self.sourceDrawRadio.setChecked(True)    # drawing is the default source
        self._sourceGroup = QButtonGroup(self)
        self._sourceGroup.addButton(self.sourceLayerRadio)
        self._sourceGroup.addButton(self.sourceSelectionRadio)
        self._sourceGroup.addButton(self.sourceDrawRadio)
        self._tip(self.sourceLayerRadio,
            'Use an existing area from a polygon layer in the project.')
        self._tip(self.sourceSelectionRadio,
            'Adopt the polygon currently selected in QGIS. Select a feature on '
            'the map first, then use the button below.')
        self._tip(self.sourceDrawRadio,
            'Draw the survey area directly on the map.')
        source_row = QWidget()
        source_layout = QHBoxLayout(source_row)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(_segmented(
            self.sourceLayerRadio, self.sourceSelectionRadio, self.sourceDrawRadio))
        source_layout.addStretch()
        self._sourceRow = source_row   # kept so orbit mode can hide it
        form.addRow('Source', source_row)

        # From-layer: the layer and its feature (FID) picker share one line.
        self.layerCombo = QComboBox()
        self._tip(self.layerCombo,
            'Select a polygon layer from the QGIS project. Only polygon layers '
            'are listed. For a multi-feature layer, pick the feature beside it.')
        self.featureCombo = QComboBox()
        self.featureCombo.setVisible(False)
        self._tip(self.featureCombo,
            'Which feature of the layer to use as the survey area, when the '
            'layer has more than one.')
        self._featureLabel = None   # the feature picker shares the Layer row now
        self._layerRow = QWidget()
        layer_layout = QHBoxLayout(self._layerRow)
        layer_layout.setContentsMargins(0, 0, 0, 0)
        layer_layout.setSpacing(4)
        layer_layout.addWidget(self.layerCombo, 3)
        self._featureCaption = QLabel('Feature')
        self._featureCaption.setObjectName('inlineFormLabel')
        self._featureCaption.setVisible(False)   # only when a feature picker shows
        layer_layout.addWidget(self._featureCaption)
        layer_layout.addWidget(self.featureCombo, 2)

        self.useSelectionBtn = QPushButton('Use QGIS Selection')
        self.useSelectionBtn.setObjectName('useSelectionBtn')
        self._tip(self.useSelectionBtn,
            'Adopt the polygon currently selected with the QGIS selection tool. '
            'Exactly one polygon must be selected across all layers.')
        self.selectionInfoLabel = QLabel('— none selected —')
        self.selectionInfoLabel.setObjectName('selectionInfo')
        self._tip(self.selectionInfoLabel,
            'The layer and feature ID adopted from the current QGIS selection.')
        self._selectionRow = QWidget()
        sel_layout = QHBoxLayout(self._selectionRow)
        sel_layout.setContentsMargins(0, 0, 0, 0)
        sel_layout.setSpacing(6)
        sel_layout.addWidget(self.selectionInfoLabel, 1)   # left of the button
        sel_layout.addWidget(self.useSelectionBtn)

        # Draw: draw / edit / remove.
        self.drawPolygonBtn = QPushButton('Draw Polygon on Map')
        self.drawPolygonBtn.setObjectName('drawPolygonBtn')
        self.drawPolygonBtn.setCheckable(True)
        self._tip(self.drawPolygonBtn,
            'Activate the polygon drawing tool. '
            'Left-click to place vertices, right-click or double-click to finish, '
            'Backspace to undo the last vertex, Escape to cancel.')

        self.editPolygonBtn = QPushButton('✎ Edit')
        self.editPolygonBtn.setObjectName('editPolygonBtn')
        self._tip(self.editPolygonBtn,
            'Edit the drawn polygon: drag a vertex to move it, click an edge '
            'to add a vertex, or select a vertex and press Delete to remove '
            'it. Click Finish when done.')
        self.editPolygonBtn.setVisible(False)

        self.removePolygonBtn = QPushButton('✕ Remove')
        self.removePolygonBtn.setObjectName('removePolygonBtn')
        self._tip(self.removePolygonBtn,
            'Remove the drawn polygon and reset the survey area.')
        self.removePolygonBtn.setVisible(False)

        self._drawRow = QWidget()
        draw_layout = QHBoxLayout(self._drawRow)
        draw_layout.setContentsMargins(0, 0, 0, 0)
        draw_layout.setSpacing(4)
        draw_layout.addWidget(self.drawPolygonBtn, 2)
        draw_layout.addWidget(self.editPolygonBtn, 1)
        draw_layout.addWidget(self.removePolygonBtn, 1)
        form_rows.fit_to_row(self.drawPolygonBtn, self.editPolygonBtn, self.removePolygonBtn)

        # All three sources share ONE stacked row, so the control that appears
        # under Source is always at the same position and only its content
        # swaps. (Separate form rows drift, because hidden QFormLayout rows do
        # not collapse identically.) The row takes the shown page's height.
        self._sourceStack = QStackedWidget()
        self._sourceStack.addWidget(self._layerRow)      # index 0 = Layer
        self._sourceStack.addWidget(self._selectionRow)  # index 1 = Selection
        self._sourceStack.addWidget(self._drawRow)       # index 2 = Draw
        # Pin the stacked row's height so it never stretches to absorb the space
        # freed when the Export section is short (Save to computer). Otherwise the
        # Survey Area grew taller in that mode, opening a gap under Source.
        self._sourceStack.setSizePolicy(_SP_PREFERRED, _SP_FIXED)
        self._sourceStack.currentChanged.connect(self._fit_source_stack)
        self._fit_source_stack()
        # A labelled row ("Layer" for the Layer source), so its box starts and
        # ends where the DEM box does.
        form.addRow('Layer', self._sourceStack)
        self._fit_source_stack()
        self._build_orbit_area_row(form)   # orbit centre, hidden until Orbit
        self._build_panorama_area_row(form)   # panorama point, hidden until Panorama

        # DEM feeds terrain follow, the takeoff zone and the contours, so it is
        # shown for both sources.
        self.demCombo = QComboBox()
        self._tip(self.demCombo,
            'Elevation source used for terrain follow and the takeoff zone. '
            'Pick a raster layer with ground elevations in band 1 for accurate, '
            'high-resolution results; with none, an online ~30 m global source '
            'is used, which is coarser and noisier for tight tolerances.')
        form.addRow('DEM', self.demCombo)

        # Keep every source's controls the same height, so the row that appears
        # under Source looks identical (same position and height) whether the
        # source is Layer, Selection or Draw.
        for _w in (self.layerCombo, self.featureCombo, self.useSelectionBtn,
                   self.drawPolygonBtn, self.editPolygonBtn, self.removePolygonBtn):
            _w.setMinimumHeight(28)

        # The area read-out is not shown here (it duplicates Coverage in the
        # Mission Stats card). The label object is kept, hidden, so the many
        # places that update it stay valid.
        self.areaLabel = QLabel('—', group)
        self.areaLabel.setObjectName('areaLabel')
        self.areaLabel.setVisible(False)

        return group

    def _build_flight_group(self):
        group = QGroupBox('Flight Parameters')
        group.setObjectName('flightGroup')
        form  = QFormLayout(group)
        self._flight_form = form   # kept so mission-type logic can hide rows
        form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        form.setSpacing(6)

        self.altitudeSpin = QDoubleSpinBox()
        self.altitudeSpin.setRange(30.0, 500.0)
        self.altitudeSpin.setValue(100.0)
        self.altitudeSpin.setSingleStep(5.0)
        self.altitudeSpin.setDecimals(1)
        self.altitudeSpin.setSuffix(' m')
        self._tip(self.altitudeSpin,
            'Flight altitude above ground level (AGL). '
            'Higher altitude → wider coverage per photo but lower resolution (larger GSD). '
            'Lower altitude → sharper images but more flight lines and longer mission time.')
        form.addRow('Altitude', self.altitudeSpin)
        self._build_low_altitude_rows(form)   # opt-in below the usual minimum

        self.gsdSpin = QDoubleSpinBox()
        self.gsdSpin.setRange(0.10, 20.0)
        self.gsdSpin.setValue(1.0)
        self.gsdSpin.setSingleStep(0.1)
        self.gsdSpin.setDecimals(2)
        self.gsdSpin.setSuffix(' cm/px')
        self._tip(self.gsdSpin,
            'Ground Sampling Distance: the real-world size of one pixel in your photos. '
            'Smaller GSD means higher resolution. Linked to altitude, so changing one '
            'updates the other (and the flight path when you preview).')
        form.addRow('GSD', self.gsdSpin)

        self.sideOverlapSpin = QSpinBox()
        self.sideOverlapSpin.setRange(50, 95)
        self.sideOverlapSpin.setValue(70)
        self.sideOverlapSpin.setSuffix(' %')
        self._tip(self.sideOverlapSpin,
            'How much adjacent flight lines overlap each other. '
            'Higher → fewer gaps, better stitching, but more flight lines. '
            'Recommended: 60–75% for flat terrain, 70–80% for hilly terrain.')
        form.addRow('Side Overlap', self.sideOverlapSpin)

        # Front (along-track) overlap sits with Side Overlap since both are
        # overlap settings. It is one row that swaps content by mode via a
        # stacked widget: a derived read-out in semi-automatic, a direct input in
        # full-automatic. (One row, so hiding a mode leaves no blank gap.)
        self.frontOverlapSpin = QSpinBox()
        self.frontOverlapSpin.setRange(50, 95)
        self.frontOverlapSpin.setValue(70)
        self.frontOverlapSpin.setSingleStep(5)
        self.frontOverlapSpin.setSuffix(' %')
        self._tip(self.frontOverlapSpin,
            'Target front (along-track) overlap between consecutive photos. '
            'A waypoint is placed every footprint x (1 - overlap) metres along '
            'each line. Aim for 75-85% for mapping, 85-90% for 3D models.')

        self.frontOverlapLabel = QLabel('—')
        self.frontOverlapLabel.setObjectName('frontOverlapLabel')
        self.frontOverlapLabel.setAlignment(_AlignLeft | _AlignVCenter)
        self._tip(self.frontOverlapLabel,
            'Calculated front overlap between consecutive photos along the flight line. '
            'Based on speed, interval, altitude and drone sensor. '
            'Aim for 75–85% for mapping, 85–90% for 3D models. '
            'Reduce speed or increase interval to raise overlap.')

        self.frontOverlapStack = QStackedWidget()
        self.frontOverlapStack.addWidget(self.frontOverlapLabel)   # index 0: semi
        self.frontOverlapStack.addWidget(self.frontOverlapSpin)    # index 1: full
        self.frontOverlapStack.setSizePolicy(_SP_PREFERRED, _SP_FIXED)
        form.addRow('Front Overlap', self.frontOverlapStack)

        # Photo Mode (enterprise System mode): how DJI Pilot 2 triggers photos
        # along each line (its shootType). Pilot 2 sets the spacing from the
        # front overlap.
        self.photoModeCombo = QComboBox()
        self.photoModeCombo.addItem('Timed interval', 'time')
        self.photoModeCombo.addItem('Distance interval', 'distance')
        self._tip(self.photoModeCombo,
            'How DJI Pilot 2 triggers the camera along each line: on a timed '
            'interval or every set distance. Pilot 2 sets the spacing from the '
            'front overlap.')
        form.addRow('Photo Mode', self.photoModeCombo)
        self._set_row_visible(form, self.photoModeCombo, False)   # consumer by default

        self.speedSpin = QDoubleSpinBox()
        self.speedSpin.setRange(1.0, 12.0)
        self.speedSpin.setValue(5.0)
        self.speedSpin.setSingleStep(0.5)
        self.speedSpin.setDecimals(1)
        self.speedSpin.setSuffix(' m/s')
        self._tip(self.speedSpin,
            'Drone flight speed during the mission. '
            'Higher speed → shorter mission time but may cause motion blur. '
            'Keep speed low enough for your shutter speed at the chosen altitude.')
        form.addRow('Speed', self.speedSpin)

        # Direction row: spinbox + Auto button side by side
        dir_widget = QWidget()
        dir_layout = QHBoxLayout(dir_widget)
        dir_layout.setContentsMargins(0, 0, 0, 0)
        dir_layout.setSpacing(4)

        self.directionSpin = QDoubleSpinBox()
        self.directionSpin.setRange(0.0, 359.9)
        self.directionSpin.setValue(0.0)
        self.directionSpin.setSingleStep(1.0)
        self.directionSpin.setDecimals(1)
        self.directionSpin.setSuffix(' °')
        self.directionSpin.setWrapping(True)
        self._tip(self.directionSpin,
            'Flight line direction in degrees clockwise from North. '
            '0° = North–South lines, 90° = East–West lines. '
            'Align with the longest axis of the polygon to minimise turns.')

        self.autoDirectionBtn = QPushButton('Auto')
        self.autoDirectionBtn.setObjectName('autoDirectionBtn')
        self.autoDirectionBtn.setCheckable(True)
        self.autoDirectionBtn.setFixedWidth(52)
        self._tip(self.autoDirectionBtn,
            'Keep flight direction automatic as parameters change. '
            'Click again or edit the angle to use a manual direction.')

        dir_layout.addWidget(self.directionSpin)
        dir_layout.addWidget(self.autoDirectionBtn)
        self._dirRow = dir_widget   # kept so corridor mode can hide the row
        form.addRow('Direction', dir_widget)

        self.marginSpin = QDoubleSpinBox()
        self.marginSpin.setRange(0.0, 200.0)
        self.marginSpin.setValue(0.0)
        self.marginSpin.setSingleStep(5.0)
        self.marginSpin.setDecimals(1)
        self.marginSpin.setSuffix(' m')
        self._tip(self.marginSpin,
            'Buffer distance added around the survey polygon boundary. '
            'Ensures full photo coverage at the edges. '
            'Typically 0–50 m depending on altitude and terrain.')
        form.addRow('Margin', self.marginSpin)

        # Oblique Mapping only: the pass pattern, the camera angle of the
        # oblique passes, and an optional nadir pass flown first, like 2D Mapping.
        self.obliqueFastRadio = _SegmentButton('Fast')
        self.obliqueFullRadio = _SegmentButton('Full')
        self.obliqueFastRadio.setChecked(True)
        self._obliquePatternGroup = QButtonGroup(self)
        self._obliquePatternGroup.addButton(self.obliqueFastRadio)
        self._obliquePatternGroup.addButton(self.obliqueFullRadio)
        self._tip(self.obliqueFastRadio,
            'Fast: two crossing grids with the tilted camera facing along each '
            'line, so neighbouring lines photograph opposite sides. About half '
            'the flight time of Full, and the drone always flies forwards.')
        self._tip(self.obliqueFullRadio,
            'Full: four passes, each with the camera facing one side (like DJI '
            "Pilot 2's oblique routes). More photos from every side for the best "
            '3D models; the drone holds its heading, so it flies some lines '
            'sideways or backwards.')
        self._obliquePatternRow = QWidget()
        pattern_layout = QHBoxLayout(self._obliquePatternRow)
        pattern_layout.setContentsMargins(0, 0, 0, 0)
        pattern_layout.addWidget(_segmented(self.obliqueFastRadio, self.obliqueFullRadio))
        pattern_layout.addStretch()
        form.addRow('Pattern', self._obliquePatternRow)

        self.obliquePitchSpin = QSpinBox()
        self.obliquePitchSpin.setRange(-85, -20)
        self.obliquePitchSpin.setValue(-45)
        self.obliquePitchSpin.setSingleStep(5)
        self.obliquePitchSpin.setSuffix(' °')
        self._tip(self.obliquePitchSpin,
            'Camera angle of the oblique passes. -90° would look straight down; '
            'angles from -45° to -60° suit 3D models. Each oblique pass is moved '
            'out from the area so the photo centres still land inside it. '
            'DJI Pilot 2 Smart Oblique (System mode) takes -80° to -45°, which '
            'Pilot 2 shows as 10° to 45°.')
        form.addRow('Camera Angle', self.obliquePitchSpin)
        self.obliqueNadirCheck = QCheckBox('Fly a nadir pass')
        self.obliqueNadirCheck.setChecked(True)
        self._tip(self.obliqueNadirCheck,
            'Fly the area once with the camera straight down before the four '
            'oblique passes. It adds a sharp top view and roughly a fifth more '
            'flight time.')
        form.addRow('Nadir Pass', self.obliqueNadirCheck)
        for widget in (self._obliquePatternRow, self.obliquePitchSpin, self.obliqueNadirCheck):
            self._set_row_visible(form, widget, False)

        # Corridor Mapping only: half-width covered each side of the centre line.
        # Hidden in 2D Mapping (shown in place of Direction/Margin for corridors).
        self.bufferSpin = QDoubleSpinBox()
        self.bufferSpin.setRange(1.0, 500.0)
        self.bufferSpin.setValue(10.0)
        self.bufferSpin.setSingleStep(1.0)
        self.bufferSpin.setDecimals(1)
        self.bufferSpin.setSuffix(' m')
        self._tip(self.bufferSpin,
            'Corridor half-width: how far to map on EACH side of the centre '
            'line (total mapped width is twice this). FlyPath adds parallel '
            'passes automatically to cover it at the current altitude/overlap.')
        form.addRow('Buffer', self.bufferSpin)
        self._set_row_visible(form, self.bufferSpin, False)

        self._build_orbit_flight_rows(form)   # radius, tilt, direction; Orbit only
        self._build_panorama_flight_rows(form)   # overlap, nadir; Panorama only

        return group

    def _build_organizer_group(self):
        """Adv. Mission Organizers — how the planned grid is turned into the
        deliverable mission files: how many to split it into, the per-mission
        waypoint cap, and whether to add a perpendicular cross-hatch pass."""
        group = QGroupBox('Adv. Mission Organizers')
        group.setObjectName('organizerGroup')
        self._organizerGroup = group   # hidden when nothing in it applies
        section = QVBoxLayout(group)
        section.setSpacing(8)

        # Mission splitting: an inset card, so its settings read as one set.
        split_card = QFrame()
        split_card.setObjectName('splitCard')
        card_layout = QVBoxLayout(split_card)
        card_layout.setContentsMargins(8, 6, 8, 8)
        card_layout.setSpacing(6)
        split_title = QLabel('MISSION SPLITTING')
        split_title.setObjectName('subsectionLabel')
        card_layout.addWidget(split_title)
        form = QFormLayout()
        self._organizer_form = form   # kept so capability logic can hide rows
        form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        form.setSpacing(6)
        card_layout.addLayout(form)
        section.addWidget(split_card)
        self._splitCard = split_card   # hidden in enterprise System mode

        self.splitSpin = QSpinBox()
        self.splitSpin.setRange(1, 99)
        self.splitSpin.setValue(1)
        self._tip(self.splitSpin,
            'Minimum number of separate missions to split the survey into, each '
            'flown on its own battery and exported as its own KMZ file. Defaults '
            'to the estimated number of batteries; raise it to fly more, smaller '
            'missions. In full-automatic mode this is a minimum: the Max '
            'Waypoints cap may create more missions than this, never fewer.')
        self.splitCheck = QCheckBox('Enable splitting')
        self.splitCheck.setChecked(True)
        self._tip(self.splitCheck,
            'Allow the planner to add flights when battery or waypoint limits '
            'require them. Turn this off to request one flight; export is blocked '
            'when that flight cannot satisfy the limits.')
        form.addRow(self.splitCheck)
        form.addRow('Minimum Flights', self.splitSpin)

        self.maxWaypointsSpin = QSpinBox()
        self.maxWaypointsSpin.setRange(2, _MAX_WAYPOINTS_CONSUMER)
        self.maxWaypointsSpin.setValue(_DEFAULT_MAX_WAYPOINTS)
        self._tip(self.maxWaypointsSpin,
            'Maximum waypoints per mission. DJI Fly caps a mission at about 200 '
            'waypoints and DJI Pilot 2 (enterprise drones) at 2,000, so the '
            'survey is split so no mission exceeds this. '
            'Full-automatic places one waypoint per photo; semi-automatic uses '
            'two per flight line. Lower it for shorter, more manageable missions.')
        form.addRow('Max Waypoints', self.maxWaypointsSpin)

        # Oblique only: passes share a mission (split only at the battery and
        # Max Waypoints limits) instead of each pass flying on its own.
        self.obliqueCombineCheck = QCheckBox('Combine passes')
        self.obliqueCombineCheck.setChecked(False)
        self._tip(self.obliqueCombineCheck,
            'Off: every pass (nadir, each side or each grid) is its own mission, '
            'so each mission is one part of the oblique capture. On: the passes '
            'fly together in one mission, split only where a battery or Max '
            'Waypoints runs out; the camera turns at the start of each pass.')
        form.addRow(self.obliqueCombineCheck)
        self._set_row_visible(form, self.obliqueCombineCheck, False)

        # Corridor only: place mission breaks on centre-line vertices. Combines
        # with Min Flights (an automatic split by line) and the Max Waypoints cap.
        self.setBreaksBtn = QPushButton('Set Mission Breaks')
        self.setBreaksBtn.setObjectName('setBreaksBtn')
        self.setBreaksBtn.setCheckable(True)
        self._tip(self.setBreaksBtn,
            'Corridor only. Click a centre-line vertex to break the mission there '
            '(click again to remove it). Breaks combine with Min Flights (an '
            'automatic split by line) and the Max Waypoints cap.')
        form.addRow('', self.setBreaksBtn)
        # Corridor-only control: hidden on load (2D Mapping is the default);
        # _apply_corridor_layout reveals it when Corridor Mapping is selected.
        self._set_row_visible(form, self.setBreaksBtn, False)

        # Route options: independent of splitting.
        route_title = QLabel('ROUTE OPTIONS')
        route_title.setObjectName('subsectionLabel')
        self._routeTitle = route_title   # hidden when no route option applies
        section.addWidget(route_title)
        form = QFormLayout()
        self._route_form = form       # kept so capability logic can hide rows
        form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        form.setSpacing(6)
        section.addLayout(form)

        self.crossHatchCheck = QCheckBox('Cross-hatch')
        self._tip(self.crossHatchCheck,
            'Fly the grid, then fly it again perpendicular to the flight '
            'direction. The double coverage improves 3D reconstruction and, for '
            'LiDAR, point-cloud stability. It roughly doubles flight time, photos '
            'and battery use.')
        self.reverseRouteCheck = QCheckBox('Reverse route')
        self._tip(self.reverseRouteCheck,
            'Start the mission from the opposite end. 2D and Corridor Mapping '
            'fly the whole route backwards, from where it used to end; in '
            'Oblique Mapping each pass starts from its other end. It works '
            'with terrain follow: heights are measured from the new start. '
            'An enterprise System area route moves its takeoff reference to '
            'the new start, so DJI Pilot 2 starts there too.')
        self.terrainFollowCheck = QCheckBox('Terrain follow')
        self._tip(self.terrainFollowCheck,
            'Vary each waypoint height to hold a constant height above ground, '
            'using free global elevation data sampled on the fly (nothing is '
            'saved to disk). Full-automatic sets a height at every photo; '
            'semi-automatic adds waypoints along the flight lines where the '
            'ground rises or falls by more than the tolerance. Orbits and '
            'panoramas set a height at every waypoint. It follows the '
            'bare-earth terrain, not trees or buildings, so keep a safe margin.')
        # Route options: Cross-hatch and Reverse route on one line, Terrain
        # follow under them, so they fit the column without widening the panel.
        # Add the layouts directly (not wrapped in a QWidget) so no background
        # is painted behind the checkboxes; they then blend into the section
        # card like the other controls. Spanning both columns also left-aligns
        # them with the labelled rows (Max Waypoints, etc.).
        cover_layout = QVBoxLayout()
        cover_layout.setContentsMargins(0, 0, 0, 0)
        cover_layout.setSpacing(6)
        pair_layout = QHBoxLayout()
        pair_layout.setSpacing(12)
        pair_layout.addWidget(self.crossHatchCheck)
        pair_layout.addWidget(self.reverseRouteCheck)
        pair_layout.addStretch()
        cover_layout.addLayout(pair_layout)
        cover_layout.addWidget(self.terrainFollowCheck)
        form.addRow(cover_layout)

        # Enterprise System 2D: how DJI Pilot 2 holds the altitude. It takes
        # the place of Terrain follow, which System mode hides; AGL is terrain
        # follow built by FlyPath.
        self.altitudeModeCombo = QComboBox()
        self.altitudeModeCombo.addItem('ALT: above takeoff', 'alt')
        self.altitudeModeCombo.addItem('AGL: terrain follow', 'agl')
        self._tip(self.altitudeModeCombo,
            'How DJI Pilot 2 holds the altitude. ALT: the altitude is above the '
            'takeoff point and the route is flat. AGL: terrain follow; FlyPath '
            'adds points along the lines where the ground moves more than the '
            'Terrain Tolerance and sets each one the altitude above the ground, '
            'from the DEM (or online elevation tiles without one). The mission '
            'carries a DSM of the area, so Pilot 2 needs no download. The '
            'stats are for the flat route.')
        form.addRow('Altitude Mode', self.altitudeModeCombo)
        self._set_row_visible(form, self.altitudeModeCombo, False)   # System 2D only

        self.terrainToleranceSpin = QDoubleSpinBox()
        self.terrainToleranceSpin.setRange(1.0, 100.0)
        self.terrainToleranceSpin.setValue(5.0)
        self.terrainToleranceSpin.setSingleStep(1.0)
        self.terrainToleranceSpin.setDecimals(0)
        self.terrainToleranceSpin.setSuffix(' m')
        self._tip(self.terrainToleranceSpin,
            'Semi-automatic terrain follow adds a waypoint whenever the ground '
            'has risen or fallen by more than this since the last waypoint. '
            'Smaller means tighter terrain following and more waypoints.')
        form.addRow('Terrain Tolerance', self.terrainToleranceSpin)

        return group

    def _init_internal_camera_widgets(self):
        """Camera settings are constant for 2D mapping and do not change the
        waypoints or flight route, so they are kept as internal (non-UI) widgets
        rather than a Camera Settings section:
          - Gimbal Angle stays nadir (-90 degrees), written into every mission.
          - Photo Interval holds the shutter floor, feeding the semi-auto front
            overlap read-out and photo-count estimate.
        Both remain live objects so the existing read sites keep working."""
        self.gimbalAngleSpin = QSpinBox()
        self.gimbalAngleSpin.setRange(-90, -30)
        self.gimbalAngleSpin.setValue(-90)

        self.photoIntervalSpin = QDoubleSpinBox()
        self.photoIntervalSpin.setRange(2.0, 60.0)
        self.photoIntervalSpin.setValue(2.0)

    def _build_advanced_group(self):
        group = QGroupBox('Safety Actions')
        group.setObjectName('safetyGroup')
        form  = QFormLayout(group)
        form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        form.setSpacing(6)

        self.finishActionCombo = QComboBox()
        self._tip(self.finishActionCombo,
            'What the drone does after the last waypoint. '
            'Return to Home: flies back and lands at takeoff. '
            'Hover: holds position at the last waypoint. '
            'Land: lands immediately at the last waypoint.')
        form.addRow('Finish', self.finishActionCombo)

        self.rcLostActionCombo = QComboBox()
        self._tip(self.rcLostActionCombo,
            'What the drone does if the RC signal is lost during the mission. '
            'Return to Home: flies back to takeoff point. '
            'Hover: holds position and waits for signal. '
            'Land: lands immediately at current position. '
            'Continue: keeps flying the mission regardless.')
        form.addRow('RC Lost', self.rcLostActionCombo)

        return group

    def _build_takeoff_group(self):
        """Takeoff Zone controls: find the ground a pilot can launch from to keep
        a repeat mission at the same altitude (and GSD) every flight.

        Consumer DJI missions fly relative to the takeoff point, so launching
        from ground at a different elevation shifts the whole mission's height
        above ground. Within a fixed radius of the first waypoint this highlights
        the ground whose elevation matches the first waypoint's, within the
        tolerance: a full circle on flat ground, and the matching part of that
        circle where the terrain rises or falls."""
        group = QGroupBox('Takeoff Zone')
        group.setObjectName('takeoffGroup')
        self._takeoffGroup = group   # kept so orbit mode can hide it
        self._tip(group,
            'Ground within %d m of the first waypoint at its elevation, so '
            'repeat flights keep the same altitude and GSD. A full circle on '
            'flat ground; the matching-elevation part where the terrain changes. '
            'Preview a mission and pick a DEM first.' % int(self._TAKEOFF_RADIUS_M))
        outer = QVBoxLayout(group)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(5)

        # ── Contours: show/hide toggle, and where to draw them ──
        self.showContoursBtn = QPushButton('Show Contours')
        self.showContoursBtn.setObjectName('showContoursBtn')
        self.showContoursBtn.setCheckable(True)
        self._tip(self.showContoursBtn,
            'Toggle DEM elevation contours over the chosen extent, one line per '
            'elevation-tolerance step, so you can see how the terrain shapes the '
            'takeoff zone. Click again to hide them.')
        self.contourExtentCombo = QComboBox()
        self.contourExtentCombo.addItem('Survey area', 'survey')
        self.contourExtentCombo.addItem('Takeoff circles', 'circles')
        self._tip(self.contourExtentCombo,
            'Where to draw the DEM contours: across the whole survey area for '
            'terrain context, or only inside the takeoff circles. The contour '
            'interval matches the elevation tolerance below.')
        # ── Show Takeoff Zone, then its settings as labelled rows ──
        self.showTakeoffZoneBtn = QPushButton('Show Takeoff Zone')
        self.showTakeoffZoneBtn.setObjectName('showTakeoffZoneBtn')
        self.showTakeoffZoneBtn.setCheckable(True)
        self._tip(self.showTakeoffZoneBtn,
            'Toggle the takeoff-zone overlay: sample the DEM around the first '
            'waypoint and highlight the ground that keeps the mission at the same '
            'altitude within the tolerance. Click again to hide it.')

        self.takeoffToleranceSpin = QDoubleSpinBox()
        self.takeoffToleranceSpin.setRange(0.1, 50.0)
        self.takeoffToleranceSpin.setValue(2.0)
        self.takeoffToleranceSpin.setSingleStep(0.5)
        self.takeoffToleranceSpin.setDecimals(1)
        self.takeoffToleranceSpin.setSuffix(' m')
        self._tip(self.takeoffToleranceSpin,
            'How far the takeoff ground elevation may differ from the mission '
            'start. A tighter tolerance keeps the GSD more consistent between '
            'flights but leaves a smaller takeoff area.')
        self.takeoffGsdVarLabel = QLabel('—')
        self.takeoffGsdVarLabel.setObjectName('takeoffGsdVarLabel')
        self._tip(self.takeoffGsdVarLabel,
            'The GSD change this tolerance allows at the current altitude. '
            'Smaller is better when comparing maps between flights.')
        # The two overlay toggles, one per line, fill the column.
        outer.addWidget(self.showTakeoffZoneBtn)
        outer.addWidget(self.showContoursBtn)

        # ── Same takeoff for all splits, then Launch Offset ──
        self.sameTakeoffCheck = QCheckBox('Same takeoff for all splits')
        self.sameTakeoffCheck.setChecked(True)
        self._tip(self.sameTakeoffCheck,
            'For split missions with terrain follow on. When on, every split is '
            'referenced to the original mission first waypoint, so if you launch '
            'all splits from one fixed takeoff point they hold the same height '
            'above ground and keep a consistent GSD. Turn it off when you launch '
            'each split from its own starting point, so each split is referenced '
            'to its own first waypoint instead.')

        self.launchOffsetSpin = QDoubleSpinBox()
        self.launchOffsetSpin.setRange(-50.0, 50.0)
        self.launchOffsetSpin.setValue(0.0)
        self.launchOffsetSpin.setSingleStep(0.5)
        self.launchOffsetSpin.setDecimals(1)
        self.launchOffsetSpin.setSuffix(' m')
        self._tip(self.launchOffsetSpin,
            'Height of your actual takeoff spot relative to the ground at the '
            'reference first waypoint (for example about 2 m from a car roof, or '
            'the elevation difference when you launch from a single fixed point). '
            'It shifts every waypoint height so the real height above ground '
            'matches the plan, without changing the GSD, overlap or flight lines. '
            'Positive when your takeoff is higher than the reference, negative '
            'when lower. Leave at 0 for a ground launch at the first waypoint.')

        # Tolerance, its GSD variance and the launch offset as labelled rows,
        # then the split option, so the section stays narrow.
        settings_form = QFormLayout()
        self._takeoff_form = settings_form   # orbits and panoramas hide GSD Variance
        settings_form.setContentsMargins(0, 2, 0, 0)
        settings_form.setLabelAlignment(_AlignLeft | _AlignVCenter)
        settings_form.setSpacing(6)
        settings_form.addRow('Contours', self.contourExtentCombo)
        settings_form.addRow('Tolerance', self.takeoffToleranceSpin)
        settings_form.addRow('GSD Variance', self.takeoffGsdVarLabel)
        settings_form.addRow('Launch Offset', self.launchOffsetSpin)
        outer.addLayout(settings_form)
        outer.addWidget(self.sameTakeoffCheck)

        return group

    def _place_safety_group(self):
        """Keep the columns even: Safety Actions sits under Flight Parameters
        beside the Takeoff Zone, and moves under the Organizers when the
        Takeoff Zone is hidden (orbits)."""
        column = self._right_col if self._takeoffGroup.isHidden() else self._flight_col
        if column.indexOf(self._safetyGroup) >= 0:
            return
        for other in (self._flight_col, self._right_col):
            other.removeWidget(self._safetyGroup)
        column.insertWidget(column.count() - 1, self._safetyGroup)   # above the stretch

    def _fit_source_stack(self, _index=None):
        """Size the source row to the shown page only, so the two-line Draw
        page does not leave a gap under the Layer and Selection pages."""
        stack = self._sourceStack
        for index in range(stack.count()):
            policy = _SP_PREFERRED if index == stack.currentIndex() else _SP_IGNORED
            stack.widget(index).setSizePolicy(policy, policy)
        stack.updateGeometry()
        # The row is labelled for the Layer source only.
        form = getattr(self, '_area_form', None)
        label = self._row_label(form, stack) if form is not None else None
        if label is not None:
            label.setText('Layer' if stack.currentIndex() == 0 else '')

    def _fit_spin_boxes(self):
        """Size number boxes to their longest value, not Qt's estimate.

        Qt 6 asks for about twice the width a box needs, which widened the
        panel. The width allows for the stylesheet's padding, border and the
        16 px step buttons, and is never more than Qt's own minimum."""
        for spin in self.findChildren(QAbstractSpinBox):
            if isinstance(spin, QDoubleSpinBox):
                texts = ['%.*f' % (spin.decimals(), value)
                         for value in (spin.minimum(), spin.maximum())]
            elif isinstance(spin, QSpinBox):
                texts = [str(spin.minimum()), str(spin.maximum())]
            else:
                continue
            metrics = spin.fontMetrics()
            text = max((metrics.horizontalAdvance(spin.prefix() + value + spin.suffix())
                        for value in texts + [spin.specialValueText()]))
            needed = text + 2 * 6 + 2 + 16 + 6   # padding, border, buttons, cursor
            spin.setMinimumWidth(min(spin.minimumSizeHint().width(), needed))

    def _build_stats_hud(self):
        """Flight-stats HUD: a compact, semi-transparent card overlaid on a
        corner of the map canvas, shown only when a plan exists. Sits by the
        flight lines, keeps the panel and toolbars free, and never shrinks the
        map. It is click-through so it never blocks map interaction. Creates the
        same label attributes _update_stats writes to."""
        self.coverageLabel = QLabel('—')
        self.coverageLabel.setObjectName('coverageLabel')
        self.coverageLabel.hide()
        fields = [
            ('flightTimeLabel', 'Flight Time',
             'Estimated total flight duration based on path length and speed. '
             'Does not include takeoff, landing, or battery swap time.'),
            ('batteriesLabel',  'Batteries',
             'Estimated battery charges needed for the mission. Planned against a '
             f'{int(round(_BATTERY_RESERVE * 100))}% reserve, so usable time per '
             f'battery is {int(round((1 - _BATTERY_RESERVE) * 100))}% of the '
             'drone\'s rated endurance, leaving margin for wind, turnarounds and '
             'a safe return.'),
            ('distanceLabel',   'Distance',
             'Total distance the drone will fly along all flight lines.'),
            ('corridorLengthLabel', 'Corridor Length',
             'Total length of the corridor centre line (corridor missions only).'),
            ('waypointsLabel',  'Waypoints',
             'Total waypoints in the mission: turn points in semi-automatic, one '
             'per photo in full-automatic. DJI Fly caps a mission near 200 and '
             'DJI Pilot 2 at 2,000, so the survey is split to stay under the '
             'Max Waypoints value.'),
            ('photosLabel',     'Photos',
             'Estimated number of photos the camera will take during the mission.'),
            ('frontOverlapStatLabel', 'Front Overlap',
             'Along-track overlap between consecutive photos.'),
            ('linesLabel',      'Strips',
             'Number of parallel flight strips needed to cover the survey area.'),
        ]
        canvas = self.iface.mapCanvas()
        try:
            hud = QFrame(canvas)                  # child of the map canvas
        except TypeError:
            hud = QFrame()                        # headless / mock fallback
        hud.setObjectName('flypathHud')
        hud.setAttribute(_WA_MouseTransparent, True)   # clicks pass to the map
        grid = QGridLayout(hud)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(7)
        title = QLabel('Mission Stats')
        title.setObjectName('hudTitle')
        grid.addWidget(title, 0, 0)
        self._hudContext = QLabel('—')
        self._hudContext.setObjectName('hudContext')
        self._hudContext.setAlignment(_AlignRight | _AlignVCenter)
        grid.addWidget(self._hudContext, 0, 1)
        self._hudCaptions = {}
        for i, (attr, caption, tip) in enumerate(fields):
            cap = QLabel(f'{caption}')          # single column: one stat per row
            cap.setObjectName('hudCaption')
            val = QLabel('—')
            val.setObjectName(attr)
            val.setToolTip(tip)
            setattr(self, attr, val)
            self._hudCaptions[attr] = cap
            grid.addWidget(cap, 1 + i, 0)
            grid.addWidget(val, 1 + i, 1)
        # Corridor length applies only to corridor missions; hidden otherwise.
        self._set_hud_length_visible(False)
        hud.setStyleSheet(
            '#flypathHud { background-color: rgba(24, 27, 34, 0.88); '
            'border: 1px solid #3A3D45; border-radius: 7px; }'
            '#flypathHud QLabel { color: #C7CBD1; font-size: 13px; }'
            '#flypathHud QLabel#hudTitle { color: #7FB3E8; font-weight: bold; '
            'font-size: 13px; padding-bottom: 2px; }'
            '#flypathHud QLabel#hudContext { color: #8A93A0; font-size: 11px; }'
            '#flypathHud QLabel#flightTimeLabel, #flypathHud QLabel#distanceLabel, '
            '#flypathHud QLabel#linesLabel, #flypathHud QLabel#frontOverlapStatLabel, '
            '#flypathHud QLabel#waypointsLabel, #flypathHud QLabel#photosLabel, '
            '#flypathHud QLabel#batteriesLabel, #flypathHud QLabel#corridorLengthLabel '
            '{ color: #F0A500; font-weight: bold; }'
        )
        hud.hide()
        if hasattr(canvas, 'installEventFilter'):
            try:
                canvas.installEventFilter(self)   # reposition on canvas resize
            except TypeError:
                pass
        return hud

    def _set_hud_length_visible(self, visible):
        """Show or hide the Corridor Length stat (value + caption) in the HUD."""
        self.corridorLengthLabel.setVisible(visible)
        cap = self._hudCaptions.get('corridorLengthLabel')
        if cap is not None:
            cap.setVisible(visible)

    # ── Flight-stats HUD placement / visibility ───────────────────────────

    def _position_hud(self):
        """Pin the HUD to the top-right corner of the map canvas."""
        canvas = self.iface.mapCanvas()
        if not self._hud or not hasattr(canvas, 'width'):
            return
        self._hud.adjustSize()
        margin = 12
        x = canvas.width() - self._hud.width() - margin
        self._hud.move(max(margin, int(x)), margin)

    def _show_hud(self):
        if self._hud and self.isVisible():
            # An orbit has no front overlap or nadir GSD: it reports the side
            # overlap between neighbouring photos around the ring instead.
            orbit = self._mission_kind() == 'orbit'
            panorama = self._mission_kind() == 'panorama'
            context = [self.coverageLabel.text()]
            if not orbit and not panorama:
                context.append(f'{self.gsdSpin.value():.2f} cm')
            self._hudContext.setText(' · '.join(value for value in context if value != '—'))
            if self._mission_type() == 'full' or self._enterprise_system():
                spin = (self.sideOverlapSpin if orbit else self.panoramaOverlapSpin if panorama
                        else self.frontOverlapSpin)
                overlap = f'{spin.value()}%'
            else:
                overlap = self.frontOverlapLabel.text().split()[0]
                overlap = overlap if overlap == '—' else f'{overlap}%'
            self.frontOverlapStatLabel.setText(overlap)
            self._hudCaptions['frontOverlapStatLabel'].setText(
                'Side Overlap' if orbit else 'Photo Overlap' if panorama else 'Front Overlap')
            # DJI Pilot 2 lays out a System route's turn points itself and does
            # not list them, so the waypoint count is left out.
            system = self._enterprise_system()
            self.waypointsLabel.setVisible(not system)
            self._hudCaptions['waypointsLabel'].setVisible(not system)
            if not hasattr(self, '_batteries_tip'):
                self._batteries_tip = self.batteriesLabel.toolTip()
            self.batteriesLabel.setToolTip(
                'A close estimate of the batteries DJI Pilot 2 needs: each one '
                'climbs, flies to the route or to where the last one stopped, '
                'flies home and lands, within the usable battery time. Pilot 2 '
                'resumes the route after a swap. Wind and temperature change '
                'real use.' if system else self._batteries_tip)
            self._position_hud()
            self._hud.show()
            self._hud.raise_()
            self._position_info_hud()   # info card sits under the stats card
            if self._info_hud:
                self._info_hud.raise_()

    def _hide_hud(self):
        if self._hud:
            self._hud.hide()
            self._position_info_hud()   # reclaim the stats card's space

    def eventFilter(self, obj, event):
        if (obj is self.iface.mapCanvas() and event.type() == _EventResize):
            if self._hud and self._hud.isVisible():
                self._position_hud()
            if self._info_hud and self._info_hud.isVisible():
                self._position_info_hud()
        return super().eventFilter(obj, event)

    # ── Info / hint HUD (under the Mission Stats card) ─────────────────────

    _INFO_HUD_WIDTH = 260

    def _build_info_hud(self):
        """Info/hint HUD: a card overlaid on the map canvas, just under the
        Mission Stats card, holding the info label that _tip() and status
        messages write to. Moving it out of the panel frees vertical space as the
        panel grows. Click-through, so it never blocks the map."""
        canvas = self.iface.mapCanvas()
        try:
            hud = QFrame(canvas)                  # child of the map canvas
        except TypeError:
            hud = QFrame()                        # headless / mock fallback
        hud.setObjectName('flypathInfoHud')
        hud.setAttribute(_WA_MouseTransparent, True)
        hud.setFixedWidth(self._INFO_HUD_WIDTH)
        lay = QVBoxLayout(hud)
        self._INFO_HUD_MARGINS = (14, 10, 14, 10)
        lay.setContentsMargins(*self._INFO_HUD_MARGINS)
        # Set a real font (not just a stylesheet font-size): heightForWidth uses
        # the widget's QFont metrics, so the card height matches the drawn text.
        self.infoBar.setFont(QFont('Segoe UI', 10))
        lay.addWidget(self.infoBar)              # reparents the label into the card
        hud.setStyleSheet(
            '#flypathInfoHud { background-color: rgba(24, 27, 34, 0.88); '
            'border: 1px solid #3A3D45; border-radius: 7px; }'
            '#flypathInfoHud QLabel#infoBar { color: #7FB3E8; '
            'background: transparent; border: none; padding: 0; }'
            '#flypathInfoHud QLabel#infoBarIdle { color: #8A93A0; '
            'background: transparent; border: none; padding: 0; }'
        )
        hud.hide()
        return hud

    def _position_info_hud(self):
        """Pin the info card to the top-right of the map, just below the stats
        card when it is showing, otherwise where the stats card would sit. Sizes
        the card to fit the wrapped text (adjustSize does not reliably honour a
        word-wrapped label's height), so no line is clipped."""
        canvas = self.iface.mapCanvas()
        if not self._info_hud or not hasattr(canvas, 'width'):
            return
        left, top, right, bottom = self._INFO_HUD_MARGINS
        inner = self._INFO_HUD_WIDTH - left - right
        text_h = self.infoBar.heightForWidth(inner)
        if text_h <= 0:
            text_h = self.infoBar.sizeHint().height()
        # + margins + a few px for the card border/rounding, so nothing clips.
        self._info_hud.setFixedHeight(text_h + top + bottom + 5)
        margin = 12
        x = canvas.width() - self._info_hud.width() - margin
        if self._hud and not self._hud.isHidden():
            y = self._hud.y() + self._hud.height() + 8
        else:
            y = margin
        self._info_hud.move(max(margin, int(x)), int(y))

    def _refresh_info_hud(self):
        """Re-fit the info card to its current text (its height changes as hints
        wrap to different lengths) and reposition it."""
        if self._info_hud and self._info_hud.isVisible():
            self._position_info_hud()

    def _show_info_hud(self):
        if self._info_hud and self.isVisible():
            self._position_info_hud()
            self._info_hud.show()
            self._info_hud.raise_()

    def _hide_info_hud(self):
        if self._info_hud:
            self._info_hud.hide()

    def _set_info(self, text):
        """Set the info-card text (idle style for the idle prompt, active blue
        otherwise) and re-fit the card to the new content."""
        self.infoBar.setObjectName('infoBarIdle' if text == _INFO_IDLE
                                   else 'infoBar')
        self.infoBar.setStyleSheet('')
        self.infoBar.setText(text)
        self.infoBar.style().unpolish(self.infoBar)
        self.infoBar.style().polish(self.infoBar)
        self._refresh_info_hud()

    def _build_preview_row(self):
        """The Preview on Map / Clear Preview buttons as a plain row (no card),
        pinned in the action bar so they are always reachable without scrolling,
        and kept separate from the Export card below."""
        row = QWidget()
        row.setObjectName('previewRow')
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)

        self.previewBtn = _PreviewButton('Preview on Map')
        self.previewBtn.setObjectName('previewBtn')
        self.previewBtn.setFixedHeight(36)
        self.previewBtn.setIconSize(QSize(18, 18))
        self._tip(self.previewBtn,
            'Generate the flight grid and display the waypoint path '
            'on the QGIS map canvas for review before exporting.')

        # A round bin beside the pill; the hint names it.
        self.clearPreviewBtn = _ClearButton()
        self.clearPreviewBtn.setObjectName('clearPreviewBtn')
        self.clearPreviewBtn.setFixedSize(36, 36)
        self.clearPreviewBtn.setIconSize(QSize(18, 18))
        self._tip(self.clearPreviewBtn,
            'Clear Preview: remove the flight path preview layers from the '
            'map and reset the survey area selection.')

        row_layout.addWidget(self.previewBtn, 1)
        row_layout.addWidget(self.clearPreviewBtn)
        return row

    def _footer_link(self, text, tip, url, object_name='footerLink', icon=None):
        """One flat, borderless link for the footer. Opens `url` in the system
        browser. `icon` is an optional QIcon shown before the text."""
        btn = QPushButton(text)
        btn.setObjectName(object_name)
        btn.setFlat(True)
        btn.setCursor(_PointingCursor)
        btn.setToolTip(tip)
        if icon is not None:
            btn.setIcon(icon)
            btn.setIconSize(QSize(15, 15))
        btn.clicked.connect(
            lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u)))
        return btn

    def _build_links_footer(self):
        """A slim community-links strip pinned at the very bottom of the panel.

        FlyPath is free and open-source, so this gives users a one-click path to
        the project: a GitHub section (report a bug, request a feature,
        contribute, read the docs, and the repo itself, marked with the GitHub
        mark so it is unmistakable) and a link to the flypath.io website. Styled
        as flat borderless links so it reads as a footer and leaves the mission
        controls above it untouched. Each link opens in the system browser."""
        plugin_dir = os.path.dirname(os.path.abspath(__file__))
        gh_icon = QIcon(os.path.join(plugin_dir, 'github.svg'))
        fp_icon = QIcon(os.path.join(plugin_dir, 'icon.svg'))

        footer = QWidget()
        footer.setObjectName('linksFooter')
        row = QHBoxLayout(footer)
        row.setContentsMargins(8, 4, 8, 5)
        row.setSpacing(2)

        # GitHub mark + short label, itself a link to the repo, names the group.
        row.addWidget(self._footer_link(
            ' GitHub', 'Open the FlyPath repository on GitHub',
            _REPO_URL, object_name='footerRepo', icon=gh_icon))
        for label, tip, url in [
            ('Bug',        'Report a bug',           _BUG_URL),
            ('Feature',    'Request a feature',      _FEATURE_URL),
            ('Contribute', 'How to contribute',      _CONTRIB_URL),
            ('Docs',       'Read the documentation', _README_URL),
        ]:
            row.addWidget(self._footer_link(label, tip, url))
        row.addStretch()
        # The project website, pinned to the right end of the same line.
        row.addWidget(self._footer_link(
            ' flypath.io', 'Visit the FlyPath website', _SITE_URL,
            object_name='footerSite', icon=fp_icon))
        return footer

    def _build_action_bar(self):
        bar = QWidget()
        bar.setObjectName('actionBar')
        layout = QVBoxLayout(bar)
        layout.setSpacing(6)
        layout.setContentsMargins(8, 6, 8, 10)

        settings = QSettings('FlyPath', 'FlyPath')

        # Preview / Clear pinned here (outside the scroll) so they are always
        # reachable without scrolling, above the separate Export card.
        layout.addWidget(self._build_preview_row())

        # ── Export card ───────────────────────────────────────────────────────
        export_group = QGroupBox('Export Mission')
        export_group.setObjectName('exportGroup')
        export_layout = QVBoxLayout(export_group)
        export_layout.setSpacing(6)
        export_layout.setContentsMargins(8, 8, 8, 8)

        # Destination selector
        dest_row = QWidget()
        dest_layout = QHBoxLayout(dest_row)
        dest_layout.setContentsMargins(0, 0, 0, 0)
        dest_layout.setSpacing(4)

        self.destCombo = QComboBox()
        self.destCombo.addItem('Save to computer', 'local')
        self.destCombo.addItem('Send to DJI RC',   'rc')
        self.destCombo.addItem('Send to DJI RC Plus (Pilot 2)', 'rc_ent')
        self._tip(self.destCombo,
            'Choose where the mission goes: a folder on this computer, '
            'directly onto a connected DJI RC (consumer), or the Download folder '
            'of a DJI Pilot 2 controller (enterprise).')

        dest_label = QLabel('Destination')
        dest_label.setObjectName('formLabel')
        dest_layout.addWidget(dest_label)
        dest_layout.addWidget(self.destCombo, 1)
        export_layout.addWidget(dest_row)

        # Local / RC panels swapped by the selector. The RC panel's Detect and
        # Locate buttons sit on the Destination line, shown for the RC only.
        self.destStack = QStackedWidget()
        self.destStack.addWidget(self._build_local_dest_panel(settings))
        self.destStack.addWidget(self._build_rc_dest_panel())
        self.destStack.addWidget(self._build_rc_ent_dest_panel())
        dest_layout.addWidget(self.rcRefreshBtn)
        dest_layout.addWidget(self.rcManualBtn)
        export_layout.addWidget(self.destStack)

        # Export button (label adapts to the chosen destination)
        self.exportBtn = QPushButton('Export KMZ')
        self.exportBtn.setObjectName('exportBtn')
        self.exportBtn.setMinimumHeight(36)
        self._tip(self.exportBtn,
            'Save the mission to the chosen folder, or replace the selected '
            'mission on the RC, depending on the destination above.')
        export_layout.addWidget(self.exportBtn)

        layout.addWidget(export_group)

        # Restore the last-used destination; Send to DJI RC on first use.
        mode = settings.value('dest_mode', 'rc')
        idx  = self.destCombo.findData(mode)
        self.destCombo.setCurrentIndex(idx if idx >= 0 else 0)
        self.destStack.setCurrentIndex(self.destCombo.currentIndex())
        self._show_rc_buttons()
        self._fit_dest_stack()
        self._update_export_button()

        return bar

    def _show_rc_buttons(self):
        """Detect RC and Locate… sit on the Destination line, for the RC only."""
        rc = self.destCombo.currentData() == 'rc'
        self.rcRefreshBtn.setVisible(rc)
        self.rcManualBtn.setVisible(rc)

    def _build_rc_ent_dest_panel(self):
        """Enterprise destination: copy the KMZ to the DJI Pilot 2 controller's
        Download folder over USB; Pilot 2 imports it from there."""
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        note = QLabel(
            'Connect the RC Plus by USB. FlyPath copies the mission to its '
            'Download folder; import it in DJI Pilot 2. A mission with the same '
            'name is never overwritten.')
        note.setObjectName('selectionInfo')
        note.setWordWrap(True)
        v.addWidget(note)
        return panel

    def _build_local_dest_panel(self, settings):
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self.localFolderEdit = QLineEdit()
        self.localFolderEdit.setPlaceholderText('Folder to save the .kmz file…')
        self.localFolderEdit.setText(
            settings.value('local_export_dir', os.path.expanduser('~'))
        )
        self._tip(self.localFolderEdit,
            'Folder on this computer where the mission .kmz file will be saved.')

        self.localBrowseBtn = QPushButton('Browse…')
        self.localBrowseBtn.setObjectName('rcBrowseBtn')
        self.localBrowseBtn.setFixedWidth(64)
        self._tip(self.localBrowseBtn,
            'Choose the folder to save the mission file in.')

        row.addWidget(self.localFolderEdit)
        row.addWidget(self.localBrowseBtn)
        v.addLayout(row)
        return panel

    def _build_rc_dest_panel(self):
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        # The two ways to find the RC; placed on the Destination line.
        self.rcRefreshBtn = QPushButton('⟳ Detect RC')
        self.rcRefreshBtn.setMinimumHeight(25)
        self._tip(self.rcRefreshBtn,
            'Automatically find the DJI RC, whether it is connected over USB '
            'or shows up as a removable drive, and list its missions.')

        self.rcManualBtn = QPushButton('Locate…')
        self.rcManualBtn.setObjectName('rcBrowseBtn')
        self.rcManualBtn.setMinimumHeight(25)
        self._tip(self.rcManualBtn,
            'Locate the waypoint folder yourself: browse This PC, including the '
            'RC and any drives. Use this if Detect RC did not find it.')

        # One status line; the chosen waypoint folder shows in its hover hint.
        self.rcStatusLabel = QLabel('Press Detect RC to find your controller')
        self.rcStatusLabel.setObjectName('rcStatusLabel')
        self.rcStatusLabel.setWordWrap(True)
        self._tip(self.rcStatusLabel, _RC_FOLDER_HINT % 'none selected yet')
        v.addWidget(self.rcStatusLabel)
        self.rcTargetEdit = QLineEdit()     # kept for the chosen folder, not shown
        self.rcTargetEdit.setReadOnly(True)

        # When the survey is split, choose which part goes into the RC slot.
        # The RC replaces one mission at a time, so parts are sent one by one.
        self.splitPartRow = QWidget()
        part_layout = QHBoxLayout(self.splitPartRow)
        part_layout.setContentsMargins(0, 0, 0, 0)
        part_layout.setSpacing(4)
        part_label = QLabel('Mission part')
        part_label.setObjectName('formLabel')
        self.splitPartCombo = QComboBox()
        self._tip(self.splitPartCombo,
            'Which split mission to send into the selected RC slot. The RC '
            'replaces one mission at a time, so send each part in turn, each '
            'into its own RC mission.')
        part_layout.addWidget(part_label)
        part_layout.addWidget(self.splitPartCombo, 1)
        self.splitPartRow.setVisible(False)

        self.rcMissionCombo = QComboBox()
        self._tip(self.rcMissionCombo,
            'The mission on the RC that will be replaced when you export. '
            'Match it by date with what you see in DJI Fly. FlyPath replaces '
            'an existing mission: to add a new one, create it in DJI Fly first, '
            'then Detect RC.')

        # DJI's own map snapshot of the selected mission, so you can see what
        # you are about to replace. Click to open a zoomable full-size viewer.
        self.rcThumbLabel = _ClickableLabel('')
        self.rcThumbLabel.setObjectName('rcThumb')
        self.rcThumbLabel.setAlignment(_AlignCenter)
        self.rcThumbLabel.setFixedSize(_RC_THUMB_SIZE)
        self.rcThumbLabel.setWordWrap(True)
        self.rcThumbLabel.setVisible(False)     # shown once a mission is picked
        self._tip(self.rcThumbLabel,
            'Flight path of the selected mission, drawn from its waypoints so it '
            'always matches the RC. Click it to open a larger, zoomable view.')

        # The part and the RC mission on the left, its preview on the right.
        pick_row = QHBoxLayout()
        pick_row.setContentsMargins(0, 0, 0, 0)
        pick_row.setSpacing(6)
        pickers = QVBoxLayout()
        pickers.setSpacing(4)
        pickers.addWidget(self.splitPartRow)
        pickers.addWidget(self.rcMissionCombo)
        pickers.addStretch()
        pick_row.addLayout(pickers, 1)
        pick_row.addWidget(self.rcThumbLabel)
        v.addLayout(pick_row)
        return panel

    # ── Combo population ──────────────────────────────────────────────────

    def _setup_combos(self):
        # The last platform is remembered; its drones fill the Drone list.
        if QSettings('FlyPath', 'FlyPath').value('platform', 'consumer') == 'enterprise':
            self.platformEnterpriseRadio.setChecked(True)
        self._fill_drone_combo()
        self._refresh_sensor_buttons()


        self.finishActionCombo.addItems([
            'Return to Home',
            'Hover in place',
            'Land at last waypoint',
        ])
        self.rcLostActionCombo.addItems([
            'Return to Home',
            'Hover in place',
            'Land immediately',
            'Continue mission',
        ])
        self._refresh_layer_combo()
        self._refresh_dem_combo()

    def _refresh_layer_combo(self, _=None):
        # Corridor Mapping needs line layers; 2D Mapping needs polygon layers.
        target_geom = (_LineGeometry if self._mission_kind() == 'corridor'
                       else _PolygonGeometry)
        previously_selected = self.layerCombo.currentData()
        self.layerCombo.blockSignals(True)
        self.layerCombo.clear()
        self.layerCombo.addItem('— none —', None)
        for layer in QgsProject.instance().mapLayers().values():
            if (hasattr(layer, 'wkbType') and
                    QgsWkbTypes.geometryType(layer.wkbType()) ==
                    target_geom and
                    not layer.customProperty('flypath_internal')):
                self.layerCombo.addItem(layer.name(), layer.id())
        # Restore previous selection if the layer still exists
        idx = self.layerCombo.findData(previously_selected)
        self.layerCombo.setCurrentIndex(idx if idx >= 0 else 0)
        self.layerCombo.blockSignals(False)

    def _refresh_dem_combo(self, _=None):
        previously_selected = self.demCombo.currentData()
        self.demCombo.blockSignals(True)
        self.demCombo.clear()
        self.demCombo.addItem('— none —', None)
        for layer in QgsProject.instance().mapLayers().values():
            if not (isinstance(layer, QgsRasterLayer) and layer.isValid()):
                continue
            dp = layer.dataProvider()
            # A DEM is a single elevation band. Exclude multi-band rasters and
            # single-band colour rasters (XYZ/WMS basemaps report one ARGB32 band).
            if (layer.bandCount() == 1 and dp is not None
                    and dp.dataType(1) not in _COLOR_RASTER_TYPES):
                self.demCombo.addItem(layer.name(), layer.id())
        # Restore previous selection if the DEM still exists
        idx = self.demCombo.findData(previously_selected)
        self.demCombo.setCurrentIndex(idx if idx >= 0 else 0)
        self.demCombo.blockSignals(False)

    # ── Signal wiring ─────────────────────────────────────────────────────

    def _connect_signals(self):
        # Refresh layer combo when layers are added/removed
        QgsProject.instance().layersAdded.connect(self._refresh_layer_combo)
        QgsProject.instance().layersRemoved.connect(self._refresh_layer_combo)
        QgsProject.instance().layersAdded.connect(self._refresh_dem_combo)
        QgsProject.instance().layersRemoved.connect(self._refresh_dem_combo)

        self.missionTypeCombo.currentIndexChanged.connect(self._on_mission_type_changed)
        self.platformEnterpriseRadio.toggled.connect(self._on_platform_changed)
        self.entSystemRadio.toggled.connect(self._on_enterprise_mode_changed)
        self._sensorGroup.buttonClicked.connect(self._on_sensor_changed)
        self.photoModeCombo.currentIndexChanged.connect(self._on_param_changed)
        self.altitudeModeCombo.currentIndexChanged.connect(self._on_altitude_mode_changed)
        self._orbit_connect_signals()
        self._panorama_connect_signals()
        self._low_altitude_connect_signals()
        self.captureSemiRadio.toggled.connect(self._on_mission_type_changed)
        self.frontOverlapSpin.valueChanged.connect(self._on_param_changed)
        self.maxWaypointsSpin.valueChanged.connect(self._on_param_changed)
        self.droneModelCombo.currentIndexChanged.connect(self._on_drone_changed)
        self.altitudeSpin.valueChanged.connect(self._on_param_changed)
        self.gsdSpin.valueChanged.connect(self._on_gsd_changed)
        self.sideOverlapSpin.valueChanged.connect(self._on_param_changed)
        self.marginSpin.valueChanged.connect(self._on_param_changed)
        self.speedSpin.valueChanged.connect(self._on_param_changed)
        self.directionSpin.valueChanged.connect(self._on_direction_changed)
        self.bufferSpin.valueChanged.connect(lambda _value: self._show_corridor_band())   # band follows the buffer
        self.bufferSpin.valueChanged.connect(self._on_param_changed)
        self.obliquePitchSpin.valueChanged.connect(self._on_param_changed)
        self.obliqueNadirCheck.toggled.connect(self._on_param_changed)
        self.obliqueCombineCheck.toggled.connect(self._on_param_changed)
        self.obliqueFastRadio.toggled.connect(self._on_param_changed)
        self.setBreaksBtn.toggled.connect(self._on_set_breaks_toggled)
        self.crossHatchCheck.toggled.connect(self._on_param_changed)
        self.reverseRouteCheck.toggled.connect(self._on_param_changed)
        self.pathStraightRadio.toggled.connect(self._on_param_changed)
        self.finishActionCombo.currentIndexChanged.connect(self._on_param_changed)
        self.rcLostActionCombo.currentIndexChanged.connect(self._on_sync_setting_changed)
        self.launchOffsetSpin.valueChanged.connect(self._on_sync_setting_changed)
        self.sameTakeoffCheck.toggled.connect(self._on_param_changed)
        self.sameTakeoffCheck.toggled.connect(self._refresh_takeoff_zone_if_shown)
        self.terrainFollowCheck.toggled.connect(self._on_terrain_toggled)
        self.terrainToleranceSpin.valueChanged.connect(self._on_param_changed)
        self.splitSpin.valueChanged.connect(self._on_split_changed)
        self.splitCheck.toggled.connect(self._on_split_enabled)
        self._sourceGroup.buttonClicked.connect(self._on_source_mode_changed)
        self.layerCombo.currentIndexChanged.connect(self._on_layer_changed)
        self.demCombo.currentIndexChanged.connect(self._on_dem_changed)
        self.takeoffToleranceSpin.valueChanged.connect(self._update_takeoff_gsd_var)
        self.altitudeSpin.valueChanged.connect(self._update_takeoff_gsd_var)
        self.showTakeoffZoneBtn.toggled.connect(self._on_toggle_takeoff_zone)
        self.showContoursBtn.toggled.connect(self._on_toggle_contours)
        self.featureCombo.currentIndexChanged.connect(self._on_feature_changed)
        self.useSelectionBtn.clicked.connect(self._on_use_qgis_selection)
        self.destCombo.currentIndexChanged.connect(self._on_destination_changed)
        self.localBrowseBtn.clicked.connect(self._pick_local_export_folder)
        self.localFolderEdit.textChanged.connect(self._on_local_folder_changed)
        self.rcRefreshBtn.clicked.connect(self._on_refresh_rc_missions)
        self.rcManualBtn.clicked.connect(self._on_locate_folder_manually)
        self.rcMissionCombo.currentIndexChanged.connect(self._on_rc_mission_selected)
        self.splitPartCombo.currentIndexChanged.connect(self._update_export_button)
        self.rcThumbLabel.clicked.connect(self._open_thumbnail_viewer)
        self.drawPolygonBtn.clicked.connect(self._on_draw_polygon)
        self.editPolygonBtn.clicked.connect(self._on_edit_polygon)
        self.removePolygonBtn.clicked.connect(self._on_remove_drawn_polygon)
        self.autoDirectionBtn.clicked.connect(self._on_param_changed)
        self.previewBtn.clicked.connect(self._on_preview)
        self.clearPreviewBtn.clicked.connect(self._on_clear_preview)
        self.exportBtn.clicked.connect(self._on_export)

    def _on_param_changed(self):
        self._on_sync_setting_changed()
        if self._planning.settings_changed():
            self.previewBtn.setText('Regenerate on Map')
            self._update_gsd()
            self._update_interval()
            return
        if self.autoDirectionBtn.isChecked() and self._mission_kind() in ('2d', 'oblique'):
            self._on_auto_direction()
        self._update_gsd()
        self._update_interval()
        self._update_stats()
        # If a preview is already on the map, keep it live-synced to the new
        # parameters instead of clearing it. Does nothing when no preview shown.
        self._sync_preview()

    def _on_sync_setting_changed(self):
        self._sync_edit_generation = object()

    def _on_direction_changed(self):
        self.autoDirectionBtn.setChecked(False)
        self._on_param_changed()

    def _on_split_changed(self):
        # Ignore the change we make ourselves when the default tracks the
        # battery estimate; only a real user edit stops the auto-tracking.
        if self._setting_split:
            return
        self._split_overridden = True
        self._on_param_changed()
        self._refresh_split_part_combo()

    def _on_split_enabled(self, checked):
        self.splitSpin.setEnabled(checked)
        if not self._setting_split:
            self._split_overridden = True
            self._split_choice_required = False
        self._on_param_changed()

    # ── Drone / camera ────────────────────────────────────────────────────

    def _on_drone_changed(self):
        self._refresh_sensor_buttons()
        self._update_camera_info()
        self._apply_speed_range()
        self._apply_drone_capabilities()
        self._on_param_changed()

    def _apply_drone_capabilities(self):
        """Adapt the panel to the selected drone's platform: consumer (DJI Fly)
        or enterprise (DJI Pilot 2, System or Waypoint mode). See
        _apply_platform_layout for what each one shows."""
        if not registry.has(self.droneModelCombo.currentText()):
            return
        self._apply_kind_layout()
        # Rows that depend on the mission type (full vs semi automatic).
        self._apply_mission_type_capabilities()

    # ── Mission type (semi- / full-automatic 2D mapping) ──────────────────

    def _mission_type(self):
        """'full' for full-automatic capture (a waypoint per photo), else 'semi'.
        A panorama, and an enterprise Waypoint mission, always has a waypoint
        per photo; an enterprise System route is planned as flight lines."""
        if self._mission_kind() == 'panorama':
            return 'full'
        if self._is_enterprise():
            return 'full' if self._enterprise_mode() == 'waypoint' else 'semi'
        return 'full' if self.captureFullRadio.isChecked() else 'semi'

    # ── Platform and enterprise (DJI Pilot 2) ─────────────────────────────

    def _is_enterprise(self):
        """True when the selected drone is an enterprise (DJI Pilot 2) one."""
        name = self.droneModelCombo.currentText()
        return registry.has(name) and registry.get(name).category == 'enterprise'

    def _enterprise_mode(self):
        """'system' (a DJI mapping route Pilot 2 lays out) or 'waypoint'."""
        return 'waypoint' if self.entWaypointRadio.isChecked() else 'system'

    def _enterprise_system(self):
        """True for an enterprise drone in System mode."""
        return self._is_enterprise() and self._enterprise_mode() == 'system'

    def _sensor_name(self):
        """The chosen sensor's label, or None for a single-camera drone."""
        button = self._sensorGroup.checkedButton()
        return button.text() if button is not None else None

    def _selected_drone(self):
        """The selected drone seen through its chosen sensor: that sensor's
        camera, and the speed capped by the sensor's own limit."""
        drone = registry.get(self.droneModelCombo.currentText())
        sensor = drone.sensor_by_name(self._sensor_name())
        max_speed = drone.max_speed_ms
        if sensor.max_speed_ms is not None:
            max_speed = max(drone.min_speed_ms, min(max_speed, sensor.max_speed_ms))
        if sensor is drone.camera and max_speed == drone.max_speed_ms:
            return drone
        return dataclasses.replace(drone, camera=sensor, max_speed_ms=max_speed)

    def _fill_drone_combo(self):
        """List the drones of the chosen platform, keeping the current one when
        it belongs to it. Unreleased enterprise drones follow, marked Coming
        soon, and cannot be chosen."""
        enterprise = self.platformEnterpriseRadio.isChecked()
        category = 'enterprise' if enterprise else 'consumer'
        names = [name for name in registry.names()
                 if registry.get(name).category == category]
        soon = [name for name in names if registry.coming_soon(name)]
        names = [name for name in names if name not in soon]
        previous = self.droneModelCombo.currentText()
        blocked = self.droneModelCombo.blockSignals(True)
        self.droneModelCombo.clear()
        self.droneModelCombo.addItems(names)
        model = self.droneModelCombo.model()
        for name in soon:
            self.droneModelCombo.addItem('%s - (Coming soon)' % name)
            item = model.item(self.droneModelCombo.count() - 1)
            item.setEnabled(False)
            item.setToolTip('%s support is coming in a later FlyPath version.' % name)
        default = 'DJI Matrice 4E' if enterprise else 'DJI Mini 4 Pro'
        self.droneModelCombo.setCurrentText(previous if previous in names else
                                            default if default in names else
                                            (names[0] if names else ''))
        self.droneModelCombo.blockSignals(blocked)

    def _select_drone(self, name):
        """Select a drone by name, switching the platform to its category."""
        if not registry.has(name):
            return
        enterprise = registry.get(name).category == 'enterprise'
        radio = self.platformEnterpriseRadio if enterprise else self.platformConsumerRadio
        switched = not radio.isChecked()
        if switched:
            blocked = self._platformGroup.blockSignals(True)
            for button in (self.platformConsumerRadio, self.platformEnterpriseRadio):
                button.blockSignals(True)
            radio.setChecked(True)
            for button in (self.platformConsumerRadio, self.platformEnterpriseRadio):
                button.blockSignals(False)
            self._platformGroup.blockSignals(blocked)
            self._fill_drone_combo()
        previous = self.droneModelCombo.currentText()
        self.droneModelCombo.setCurrentText(name)
        if switched and previous == name:
            # The new platform's list already opened on this drone, so no
            # change signal fires: apply its limits (Max Waypoints, speed) here.
            self._on_drone_changed()

    def _on_platform_changed(self, _=None):
        QSettings('FlyPath', 'FlyPath').setValue(
            'platform', 'enterprise' if self.platformEnterpriseRadio.isChecked() else 'consumer')
        self._fill_drone_combo()
        self._on_drone_changed()

    def _on_altitude_mode_changed(self, _=None):
        self._apply_kind_layout()
        self._on_param_changed()

    def _on_enterprise_mode_changed(self, _=None):
        self._sync_sensor_buttons()
        self._apply_kind_layout()
        self._apply_mission_type_capabilities()
        self._on_param_changed()

    def _sync_sensor_buttons(self):
        """Offer the sensors of the current enterprise mode, and apply the
        camera when that changed the chosen sensor (Wide + IR to IR on a
        Mavic 3T Waypoint route)."""
        before = self._sensor_name()
        self._refresh_sensor_buttons()
        if self._sensor_name() != before:
            self._update_camera_info()
            self._apply_speed_range()

    def _refresh_sensor_buttons(self):
        """Rebuild the Sensor buttons for the selected drone and mode, keeping
        the chosen sensor when it is offered. In Waypoint mode RGB +
        Multispectral flies as RGB, the only option left, so the row hides, and
        on a Mavic 3T Wide + IR flies as IR (the same thermal camera); both
        come back in System mode. The row shows only for drones with more than
        one capture option."""
        name = self.droneModelCombo.currentText()
        drone = registry.get(name) if registry.has(name) else None
        waypoint = (drone is not None and drone.category == 'enterprise'
                    and self._enterprise_mode() == 'waypoint')
        sensors = drone.available_sensors(waypoint=waypoint) if drone else ()
        previous = self._sensor_name()
        for button in self._sensorButtons:
            self._sensorGroup.removeButton(button)
        if self._sensorBox is not None:
            self._sensorLayout.removeWidget(self._sensorBox)
            self._sensorBox.deleteLater()
            self._sensorBox = None
        self._sensorButtons = []
        if len(sensors) > 1:
            for sensor in sensors:
                button = _SegmentButton(sensor.name)
                self._tip(button,
                    'The camera to plan and capture with. It sets the GSD and '
                    'line spacing, and the photos DJI Pilot 2 saves. A combined '
                    'option plans by its narrower camera so both overlap.')
                self._sensorGroup.addButton(button)
                self._sensorButtons.append(button)
            texts = [b.text() for b in self._sensorButtons]
            wanted = self._sensor_choice or previous
            if wanted not in texts:
                wanted = _same_camera_sensor(drone, wanted, sensors)
            if wanted not in texts:
                wanted = previous if previous in texts else texts[0]
            self._sensorButtons[texts.index(wanted)].setChecked(True)
            self._sensorBox = _segmented(*self._sensorButtons)
            self._sensorLayout.insertWidget(0, self._sensorBox)
        self._set_row_visible(self._mission_form, self._sensorRow, len(sensors) > 1)

    def _on_sensor_changed(self, _=None):
        self._sensor_choice = self._sensor_name()
        self._update_camera_info()
        self._apply_speed_range()
        self._on_param_changed()

    def _select_sensor(self, name):
        """Choose a sensor by its label. False when the drone has no such
        sensor button (a single-camera drone, or an unknown label)."""
        button = next((b for b in self._sensorButtons if b.text() == name), None)
        if button is None:
            return False
        if not button.isChecked():
            button.setChecked(True)
            self._on_sensor_changed()
        return True

    def _altitude_mode(self):
        """Pilot 2 altitude mode of an enterprise System area route (2D or Smart
        Oblique): 'alt' (above takeoff) or 'agl' (terrain follow); 'alt' for
        every other mission."""
        if not (self._enterprise_system() and self._mission_kind() in ('2d', 'oblique', 'corridor')):
            return 'alt'
        return self.altitudeModeCombo.currentData() or 'alt'

    def _photo_mode(self):
        """Pilot 2 shootType for System mode: 'time' or 'distance'."""
        if self._enterprise_system() and self._mission_kind() == 'oblique':
            return 'time'
        return self.photoModeCombo.currentData() or 'time'

    def _apply_platform_layout(self):
        """Show the controls of the selected platform. Runs after the mission
        kind's own layout, so the enterprise rules win.

        Enterprise hides Capture and Flight Path and shows Mode beside
        Platform. System mode lists 2D, Oblique and Corridor only (DJI's area,
        Smart Oblique and linear routes); Waypoint lists every kind. In System mode Pilot 2 lays out one route itself, so
        splitting, Max Waypoints, reverse route and terrain follow do not apply,
        and Photo Mode is its setting. Reverse stays for an area route; Pilot 2
        has no cross-hatch for one."""
        enterprise = self._is_enterprise()
        self._refresh_mission_types()
        kind = self._mission_kind()
        ent_system = enterprise and self._enterprise_mode() == 'system'

        self._set_row_visible(self._mission_form, self._captureRow, not enterprise)
        self._entModeRow.setVisible(enterprise)
        self.maxWaypointsSpin.setMaximum(
            _MAX_WAYPOINTS_ENTERPRISE if enterprise else _MAX_WAYPOINTS_CONSUMER)
        if enterprise != getattr(self, '_max_waypoints_enterprise', False):
            # A new platform starts from its own default.
            self._max_waypoints_enterprise = enterprise
            self.maxWaypointsSpin.setValue(
                _DEFAULT_MAX_WAYPOINTS_ENTERPRISE if enterprise else _DEFAULT_MAX_WAYPOINTS)
        # Smart Oblique shoots on its own view cycle: no Photo Mode.
        self._set_row_visible(self._flight_form, self.photoModeCombo,
                              ent_system and kind != 'oblique')
        self._set_row_visible(self._route_form, self.altitudeModeCombo,
                              ent_system and kind in ('2d', 'oblique', 'corridor'))
        self.launchOffsetSpin.setEnabled(self._altitude_mode() != 'agl')

        splitting = not ent_system and kind != 'panorama'
        self._set_row_visible(self._organizer_form, self.splitCheck, splitting)
        self._set_row_visible(self._organizer_form, self.splitSpin, splitting)
        self._set_row_visible(self._organizer_form, self.maxWaypointsSpin, not ent_system)
        self._set_row_visible(self._organizer_form, self.obliqueCombineCheck,
                              not ent_system and kind == 'oblique')
        # DJI Pilot 2 flies a System route as one mission and has no splitting
        # for it, so the whole Mission Splitting card goes; Waypoint keeps it.
        self._splitCard.setVisible(not ent_system)
        # One mission has no splits to share a takeoff; the setting is kept
        # for the other modes.
        self.sameTakeoffCheck.setVisible(not ent_system)
        if not ent_system:
            self._set_oblique_pitch_range(system=False)
        if not ent_system and getattr(self, '_split_off_for_system', False):
            # Leaving System mode restores the splitting it turned off.
            self._split_off_for_system = False
            self._setting_split = True
            self.splitCheck.setChecked(True)
            self._setting_split = False
        if ent_system:
            if self.splitCheck.isChecked():
                self._split_off_for_system = True
            self._setting_split = True
            self.splitCheck.setChecked(False)
            self.splitSpin.blockSignals(True)
            self.splitSpin.setValue(1)
            self.splitSpin.blockSignals(False)
            self._setting_split = False
            self._split_overridden = False
            # Reverse stays for an area route: FlyPath moves the takeoff
            # reference point to the new start, where Pilot 2 then starts.
            checks = ((self.terrainFollowCheck,) if kind in ('2d', 'oblique')
                      else (self.reverseRouteCheck, self.terrainFollowCheck))
            for check in checks:
                check.setChecked(False)
                check.setVisible(False)
            # DJI Pilot 2 has no cross-hatch for a 2D area route.
            self.crossHatchCheck.setChecked(False)
            self.crossHatchCheck.setVisible(False)
            # Nor mission breaks for a linear route: it is one mission.
            if self.setBreaksBtn.isChecked():
                self.setBreaksBtn.setChecked(False)
            self._set_row_visible(self._organizer_form, self.setBreaksBtn, False)
            self._set_row_visible(self._route_form, self.terrainToleranceSpin,
                                  self._altitude_mode() == 'agl')
            # Smart Oblique has one pitch setting; Pilot 2 picks the views.
            # Pilot 2 accepts 10 to 45 degrees from vertical: -80 to -45.
            self._set_oblique_pitch_range(system=kind == 'oblique')
            if kind == 'oblique':
                self._set_row_visible(self._flight_form, self._obliquePatternRow, False)
                self._set_row_visible(self._flight_form, self.obliqueNadirCheck, False)

        # The Route Options heading shows only when an option under it does,
        # and the whole box only when it holds something (not a System
        # corridor, which Pilot 2 flies as one mission with no options).
        route_options = any(
            not widget.isHidden() for widget in (
                self.crossHatchCheck, self.reverseRouteCheck, self.terrainFollowCheck,
                self.altitudeModeCombo))
        self._routeTitle.setVisible(route_options)
        self._organizerGroup.setVisible(route_options or not self._splitCard.isHidden())

        self._apply_destination_options(not enterprise)

    def _apply_destination_options(self, consumer):
        """Offer the controller destination of the platform: Send to DJI RC
        (DJI Fly) for consumer, Send to DJI RC Plus (Pilot 2) for enterprise.
        The other is hidden; Save to computer replaces it if it was chosen."""
        view = self.destCombo.view()
        for data, available in (('rc', consumer), ('rc_ent', not consumer)):
            index = self.destCombo.findData(data)
            if index < 0:
                continue
            item = self.destCombo.model().item(index)
            if item is not None:
                item.setEnabled(available)
            view.setRowHidden(index, not available)
            if not available and self.destCombo.currentData() == data:
                # The pilot chose a controller: offer this platform's one.
                other = self.destCombo.findData('rc' if consumer else 'rc_ent')
                self.destCombo.setCurrentIndex(
                    other if other >= 0 else self.destCombo.findData('local'))

    def _path_curved(self):
        """True if the user picked the curved (DJI-native) flight-path style."""
        return self.pathCurvedRadio.isChecked()

    def _refresh_mission_types(self):
        """List the mission types of the chosen mode: System offers Pilot 2's
        own routes (2D, Smart Oblique, linear), every other mode all types. A
        type the list drops falls back to 2D Mapping; a mission being loaded
        keeps its type and flies as Waypoint instead."""
        combo = self.missionTypeCombo
        current = combo.currentText()
        system = self._enterprise_system()
        if system and current not in SYSTEM_MISSION_TYPES and self._loading_mission:
            for button in (self.entSystemRadio, self.entWaypointRadio):
                button.blockSignals(True)
            self.entWaypointRadio.setChecked(True)
            for button in (self.entSystemRadio, self.entWaypointRadio):
                button.blockSignals(False)
            self._sync_sensor_buttons()
            system = False
        wanted = SYSTEM_MISSION_TYPES if system else MISSION_TYPES
        if tuple(combo.itemText(i) for i in range(combo.count())) == wanted:
            return
        blocked = combo.blockSignals(True)
        combo.clear()
        combo.addItems(list(wanted))
        combo.setCurrentText(current if current in wanted else wanted[0])
        combo.blockSignals(blocked)
        if combo.currentText() != current:
            self._on_mission_type_changed()

    def _mission_kind(self):
        """'corridor', 'orbit', 'oblique', 'panorama', or '2d' (the default 2D grid)."""
        text = self.missionTypeCombo.currentText()
        if text == 'Corridor Mapping':
            return 'corridor'
        if text == ORBIT_LABEL:
            return 'orbit'
        if text == PANORAMA_LABEL:
            return 'panorama'
        if text == OBLIQUE_LABEL:
            return 'oblique'
        return '2d'

    def _on_mission_type_changed(self):
        # This also fires on the semi/full capture toggle, so only reset the
        # survey area when the top-level mission KIND actually changes.
        kind = self._mission_kind()
        if kind != self._current_kind:
            self._current_kind = kind
            self._apply_corridor_layout()
        self._apply_mission_type_capabilities()
        self._on_param_changed()

    def _draw_btn_default_text(self):
        return ('Draw Line on Map' if self._mission_kind() == 'corridor'
                else 'Draw Polygon on Map')

    def _apply_corridor_layout(self):
        """Reconfigure the panel for the selected mission kind, then reset the
        survey area: a polygon is not valid input for a corridor (and vice
        versa), so the layer list is repopulated for the new geometry type."""
        self._apply_kind_layout()
        kind = self._mission_kind()
        if kind == 'orbit':
            self._switch_panorama_mode(False)
            self._switch_orbit_mode(True)
        else:
            self._switch_orbit_mode(False)
            self._switch_panorama_mode(kind == 'panorama')
        self._on_clear_preview(reset_area=True)
        self._refresh_layer_combo()

    def _apply_kind_layout(self):
        """Show the controls of the selected mission kind, without touching the
        survey area. Corridor Mapping swaps the polygon survey area for a line
        + buffer, hides Direction/Auto and Cross-hatch, and reports corridor
        length instead of area. 2D Mapping is restored to its original layout."""
        kind = self._mission_kind()
        corridor = kind == 'corridor'
        mapping_2d = kind == '2d'
        oblique = kind == 'oblique'
        grid = mapping_2d or oblique

        # Flight Parameters: Direction/Margin (2D, oblique) vs Buffer (corridor)
        self._set_row_visible(self._flight_form, self._dirRow, grid)
        self._set_row_visible(self._flight_form, self.marginSpin, grid)
        self._set_row_visible(self._flight_form, self.bufferSpin, corridor)
        self._set_row_visible(self._flight_form, self._obliquePatternRow, oblique)
        self._set_row_visible(self._flight_form, self.obliquePitchSpin, oblique)
        self._set_row_visible(self._flight_form, self.obliqueNadirCheck, oblique)

        # Adv. Mission Organizers: cross-hatch is meaningless for a corridor; the
        # Mission Breaks tool only applies to corridors. Split Missions is a
        # minimum-flight count in both modes; corridor labels it 'Min Flights'.
        # The route options share a row, so hide only the 2D-only cross-hatch
        # for corridors (reverse route and terrain follow work with corridors).
        self.crossHatchCheck.setVisible(mapping_2d)
        self.reverseRouteCheck.setVisible(grid or corridor)
        # Every kind has terrain follow; enterprise System mode hides it below
        # (Altitude Mode takes its place), so show it again for the others.
        self.terrainFollowCheck.setVisible(True)
        if not mapping_2d:
            self.crossHatchCheck.setChecked(False)
        self._set_row_visible(self._organizer_form, self.setBreaksBtn, corridor)
        split_lbl = self._row_label(self._organizer_form, self.splitSpin)
        if split_lbl is not None:
            split_lbl.setText('Min Flights' if corridor else 'Split Missions')
        if not corridor and self.setBreaksBtn.isChecked():
            self.setBreaksBtn.setChecked(False)   # leaving corridor turns the tool off

        # Survey Area group: relabel the read-out row and the draw button
        lbl = self._row_label(self._area_form, self.areaLabel)
        if lbl is not None:
            lbl.setText('Length' if corridor else 'Area')
        self.areaLabel.setToolTip('Total length of the corridor centre line.'
                                  if corridor
                                  else 'Total area of the survey polygon in hectares.')
        self._set_hud_length_visible(corridor)   # length stat is corridor-only
        self.drawPolygonBtn.setText(self._draw_btn_default_text())
        self.layerCombo.setToolTip(
            'Select a line layer for the corridor centre line. Only line layers '
            'are listed.' if corridor else
            'Select a polygon layer from the QGIS project. Only polygon layers '
            'are listed.')

        # Orbit swaps the survey area for a centre point and its own controls.
        # Reverse route works with terrain follow in every kind: 2D and
        # corridor routes are reversed before their terrain heights, and the
        # other kinds' heights are set on the reversed engine route.
        self._apply_panorama_layout(False)
        self._apply_orbit_layout(kind == 'orbit')
        if kind == 'panorama':
            self._apply_panorama_layout(True)
        self._apply_altitude_minimum()   # the kind's minimum, or the low-altitude one
        self._refresh_low_altitude_warning()
        self._apply_platform_layout()    # enterprise rules over the kind's layout
        self._place_safety_group()

    # ── Corridor mission breaks (manual line grouping) ────────────────────










    @staticmethod
    def _set_row_visible(form, widget, visible):
        """Show/hide a QFormLayout row (its field widget and its label)."""
        form_rows.set_visible(form, widget, visible)

    @staticmethod
    def _row_label(form, widget):
        """A row's label widget, also while a hidden row is out of the form."""
        return form_rows.label(form, widget)

    def _apply_mission_type_capabilities(self):
        """Swap the panel between semi- and full-automatic layouts.

        The Front Overlap row (under Side Overlap in Flight Parameters) shows a
        derived read-out in semi-automatic and a direct input in full-automatic.
        Max Waypoints applies to both modes, so it stays visible."""
        full = self._mission_type() == 'full'
        # Enterprise System mode takes front overlap as a real Pilot 2 setting.
        self.frontOverlapStack.setCurrentIndex(1 if full or self._is_enterprise() else 0)
        # The terrain tolerance only densifies in semi-automatic (full already has
        # a waypoint per photo); show it when terrain follow is on in semi mode.
        # Orbit and panorama routes are not densified: an orbit has a waypoint
        # at least every 15 m, and a panorama one at each of its points. A
        # System route with Altitude Mode AGL uses it too (its terrain follow
        # box stays off), also after a drone or mode change.
        self._set_row_visible(self._route_form, self.terrainToleranceSpin,
                              self._altitude_mode() == 'agl'
                              or (self.terrainFollowCheck.isChecked() and not full
                                  and self._mission_kind() not in ('orbit', 'panorama')))
        # The DEM feeds both terrain follow and the takeoff zone, so it stays
        # available even when terrain follow is off.
        self._set_row_visible(self._area_form, self.demCombo, True)
        if self._mission_kind() == 'orbit':
            self._apply_orbit_capabilities(full)
        elif self._mission_kind() == 'panorama':
            self._apply_panorama_capabilities()
        else:
            self._restore_mapping_overlap_rows()

    # ── Terrain follow ────────────────────────────────────────────────────

    def _on_terrain_toggled(self):
        # Reverse route (an orbit's direction) stays as it is: it works with
        # terrain follow in every mission kind.
        # Retry a fresh network the next time it is turned on, and re-apply.
        self._terrain.clear()
        self._terrain_warned = False
        if self._mission_kind() in ('orbit', 'panorama'):
            self._apply_kind_layout()   # the Takeoff Zone shows with terrain follow
        self._apply_mission_type_capabilities()
        self._on_param_changed()

    def _apply_terrain(self, waypoints):
        """When terrain follow is on, return (waypoints, elevations): the route
        densified where the ground moves (semi) or sampled as-is (full). Returns
        (waypoints, None) when off, or on an elevation failure (falls back to a
        flat mission and warns once)."""
        if not self.terrainFollowCheck.isChecked() or not waypoints:
            self._terrain_failed = False
            return waypoints, None
        try:
            if self._mission_type() == 'full':
                result = waypoints, sample_elevations(waypoints, self._terrain.sample)
            else:
                result = densify_by_terrain(
                    waypoints, self._terrain.sample,
                    self.terrainToleranceSpin.value(),
                    all_legs=self._mission_kind() == 'corridor')
            self._terrain_failed = False
            return result
        except (_TerrainError, ValueError) as exc:
            self._terrain_failed = True
            if not self._terrain_warned:
                self._terrain_warned = True
                QMessageBox.warning(
                    self, 'Terrain data unavailable',
                    f'{exc}\n\nThe flat route can still be previewed, but export '
                    'is blocked until terrain data is available. Check your '
                    'connection and toggle Terrain Follow again to retry.')
            return waypoints, None

    def _oblique_terrain_flights(self, result):
        """With terrain follow on, each oblique flight's waypoints and their
        heights above its takeoff point, or None when off or not oblique.

        A tilted camera looks at ground ahead of the drone, offset by the pass
        offset along the way it faces: the held heading of a Full pass, or the
        way the drone flies on a Fast pass. Each waypoint keeps the altitude
        above the higher of that ground and the ground below the drone, so the
        photo distance follows the terrain without the drone getting low over
        rising ground. A nadir pass looks straight down.

        Full-automatic sets a height at every photo waypoint. Semi-automatic
        works like 2D Mapping: it adds a waypoint along a leg only where that
        ground has changed by more than the terrain tolerance, and relaxes the
        tolerance if a flight would pass Max Waypoints. Takeoff is at each
        flight's first waypoint, or the mission's first with Same takeoff for
        all splits. On an elevation failure export is blocked and the pilot is
        warned once."""
        if (result.get('operation') != 'plan_oblique'
                or not self.terrainFollowCheck.isChecked()):
            self._terrain_failed = False
            return None
        rows = result['route']['waypoints']
        passes = result['oblique']['passes']
        offset = result['oblique']['offset_m']
        below = self._terrain.sample
        full = self._mission_type() == 'full'
        altitude = self.altitudeSpin.value()
        flights = []
        try:
            shared = below(rows[0]['position']['longitude_deg'], rows[0]['position']['latitude_deg'])
            for flight in result['flights']:
                start, end = flight['route_start_waypoint_index'], flight['route_end_waypoint_index']
                originals = [(row['position']['longitude_deg'], row['position']['latitude_deg'])
                             for row in rows[start:end + 1]]
                points = list(originals)
                # A flight may run on from one pass into the next (engine 2.4.0).
                point_passes = [passes[row['pass_index']] for row in rows[start:end + 1]]
                # Where each waypoint's camera looks: a Full pass holds its
                # heading; Fast passes face the way they fly, along the leg
                # from the waypoint (or into it, at a pass's or flight's end).
                looks = []
                for index, survey_pass in enumerate(point_passes):
                    if survey_pass['heading_deg'] is not None:
                        looks.append(survey_pass['heading_deg'])
                        continue
                    leg = (index if index + 1 < len(points) and point_passes[index + 1] is survey_pass
                           else index - 1)
                    looks.append(_GEOD.inv(points[leg][0], points[leg][1],
                                           points[leg + 1][0], points[leg + 1][1])[0]
                                 if leg >= 0 else 0.0)

                def ground(lon, lat, leg, point_passes=point_passes, looks=looks):
                    at = min(leg, len(point_passes) - 1)
                    if point_passes[at]['kind'] == 'nadir':
                        return below(lon, lat)
                    ahead = _GEOD.fwd(lon, lat, looks[at], offset)
                    return max(below(lon, lat), below(ahead[0], ahead[1]))

                if full:
                    elevations = [ground(lon, lat, index) for index, (lon, lat) in enumerate(points)]
                else:
                    points, elevations = densify_by_terrain(
                        points, below, self.terrainToleranceSpin.value(),
                        max_points=self.maxWaypointsSpin.value(), all_legs=True,
                        leg_sample=ground)
                base = (shared if self.sameTakeoffCheck.isChecked()
                        else below(points[0][0], points[0][1]))
                flights.append({'waypoints': points,
                                'heights': heights_above_takeoff(elevations, altitude, base=base),
                                'sources': _waypoint_sources(originals, points)})
            self._terrain_failed = False
        except (_TerrainError, ValueError) as exc:
            self._block_terrain_export(exc)
            return None
        return flights

    def _point_terrain_flights(self, result):
        """With terrain follow on, each 2D Waypoint, orbit or panorama flight's waypoints and
        their heights above its takeoff point, or None when off.

        Each orbit waypoint keeps its altitude above the ground below it, as
        in 2D Mapping, so a ring follows the ground around the object and
        never gets low over rising ground. A multi-ring orbit keeps each
        ring's own altitude. A panorama point's laps are only a few metres
        across, so all its photos are taken at one height: the altitude above
        the ground at the point. No waypoints are added, so the
        headings, camera tilts and photo actions stay as planned: an orbit has
        a waypoint at least every 15 m, and a panorama climbs or descends in a
        straight line between its points. Takeoff is at each flight's first
        waypoint, or the mission's first with Same takeoff for all splits. On
        an elevation failure export is blocked and the pilot is warned once."""
        if (result.get('operation', 'plan_2d') not in ('plan_orbit', 'plan_panorama', 'plan_2d')
                or not self.terrainFollowCheck.isChecked()):
            self._terrain_failed = False
            return None
        rows = result['route']['waypoints']
        points = [(row['position']['longitude_deg'], row['position']['latitude_deg'])
                  for row in rows]
        places = points
        if result.get('operation') == 'plan_panorama':
            centres = [(point['centre']['longitude_deg'], point['centre']['latitude_deg'])
                       for point in result['panorama']['points']]
            places = [centres[row['point_index']] for row in rows]
        altitude = self.altitudeSpin.value()
        altitudes = [row.get('altitude_m') or altitude for row in rows]
        ground = {}
        try:
            for place in places:
                if place not in ground:
                    ground[place] = self._terrain.sample(*place)
            elevations = [ground[place] for place in places]
            flights = []
            for flight in result['flights']:
                start, end = flight['route_start_waypoint_index'], flight['route_end_waypoint_index']
                base = elevations[0] if self.sameTakeoffCheck.isChecked() else elevations[start]
                flights.append({'waypoints': points[start:end + 1],
                                'ground': elevations[start:end + 1],
                                'heights': heights_above_takeoff(
                                    elevations[start:end + 1], altitudes[start:end + 1], base=base)})
            self._terrain_failed = False
        except (_TerrainError, ValueError) as exc:
            self._block_terrain_export(exc)
            return None
        return flights

    def _agl_terrain_flights(self):
        """Terrain follow for an AGL System route, as Terrain follow does it:
        points added along every leg Pilot 2 flies wherever the ground moves
        more than the tolerance, with the ground under each point and (for
        the preview) its height above the first point. Every leg, not every
        other one: corridor bends and Smart Oblique passes do not alternate
        line and connector, and connectors are flown at the AGL height too.
        The export writes ground + altitude as WGS84 heights, as Pilot 2 does.
        From the DEM layer, or the online tiles without one. None, with
        export blocked, when the terrain cannot be read."""
        route = [point for flight in (self._missions or []) for point in flight]
        if len(route) < 2:
            return None
        try:
            points, ground = densify_by_terrain(
                route, self._terrain.sample, self.terrainToleranceSpin.value(),
                max_points=_AGL_MAX_POINTS, all_legs=True)
            self._terrain_failed = False
        except (_TerrainError, ValueError) as exc:
            self._block_terrain_export(exc)
            return None
        return [{'waypoints': points, 'ground': ground,
                 'heights': heights_above_takeoff(ground, self.altitudeSpin.value())}]

    def _agl_dsm(self):
        """The DSM packed into an AGL System route: the same terrain source
        sampled around the planned route (area, oblique or corridor) in Pilot
        2's DSM format. Pilot 2 reads its values as WGS84 ellipsoid heights,
        so the DEM's sea-level heights are converted."""
        route = [point for flight in (self._missions or []) for point in flight]
        if not route:
            route = survey_geometry.polygon_vertices(self._survey_polygon, self._survey_polygon_crs)
        lons = [lon for lon, _ in route]
        lats = [lat for _, lat in route]
        data = dsm_export.build(geoid.ellipsoid_sampler(self._terrain.sample),
                                (min(lons), min(lats), max(lons), max(lats)))
        return (datetime.datetime.now().strftime('%y%m%d%H%M%S') + '_FlyPathDSM.tif', data)

    def _block_terrain_export(self, exc):
        """Mark terrain follow as failed, so export is blocked, and warn once."""
        self._terrain_failed = True
        if not self._terrain_warned:
            self._terrain_warned = True
            QMessageBox.warning(
                self, 'Terrain Export Blocked',
                f'{exc}\n\nThe flat route can still be previewed, but export '
                'is blocked until terrain following can be prepared. '
                'Resolve the issue and preview again to retry.')

    def _update_camera_info(self):
        drone = self.droneModelCombo.currentText()
        self.cameraInfoLabel.setText(
            registry.get(drone).info if registry.has(drone) else '—'
        )
        if registry.has(drone):
            interval = self._selected_drone().camera.min_shoot_interval_s
            self.photoIntervalSpin.setRange(interval, interval)
            self.photoIntervalSpin.setValue(interval)

    def _apply_speed_range(self):
        """Set the Speed control's limits to the selected drone's own range.

        The min/max come from hardware/drones.json, so adding a drone with a
        different speed envelope needs no code change. Signals are blocked while
        the range moves; the caller recomputes stats afterwards (setRange clamps
        the current value into the new range automatically)."""
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return
        lo, hi = self._selected_drone().speed_range()   # a sensor may cap the max
        self.speedSpin.blockSignals(True)
        self.speedSpin.setRange(lo, hi)
        self.speedSpin.blockSignals(False)

    # ── GSD ───────────────────────────────────────────────────────────────

    def _calc_gsd(self):
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return None
        return round(
            self._selected_drone().camera.gsd_cm_per_px(self.altitudeSpin.value()), 2
        )

    def _calc_altitude_from_gsd(self):
        """Inverse of _calc_gsd: altitude (m) needed to reach the current GSD."""
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return None
        cam = self._selected_drone().camera
        gsd = self.gsdSpin.value()
        if gsd <= 0:
            return None
        return (gsd * cam.focal_length_mm * cam.image_width_px) / (cam.sensor_width_mm * 100.0)

    def _update_gsd(self):
        """Refresh the GSD field from the current altitude (altitude drives GSD)."""
        gsd = self._calc_gsd()
        if gsd is None:
            return
        self.gsdSpin.blockSignals(True)
        self.gsdSpin.setValue(gsd)
        self.gsdSpin.blockSignals(False)

    def _on_gsd_changed(self):
        """User edited GSD: set altitude accordingly, clamped to its range."""
        alt = self._calc_altitude_from_gsd()
        if alt is None:
            return
        alt = max(self.altitudeSpin.minimum(), min(self.altitudeSpin.maximum(), alt))
        self.altitudeSpin.blockSignals(True)
        self.altitudeSpin.setValue(alt)
        self.altitudeSpin.blockSignals(False)
        # Reflect the clamped/rounded altitude back into GSD and refresh everything
        # downstream (footprint, interval, stats, preview) via the shared handler.
        self._on_param_changed()

    # ── Footprint & trigger interval ──────────────────────────────────────

    def _footprint(self):
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return None, None
        cam = self._selected_drone().camera
        alt = self.altitudeSpin.value()
        return cam.footprint_across(alt), cam.footprint_along(alt)

    def _full_auto_spacing(self):
        """Along-track distance between photo waypoints in full-automatic mode:
        footprint_along x (1 - front overlap). None if the drone/altitude is not
        resolved yet."""
        _, footprint_along = self._footprint()
        if not footprint_along:
            return None
        front = self.frontOverlapSpin.value() / 100.0
        return max(footprint_along * (1.0 - front), 0.5)

    def _update_interval(self):
        # Full-automatic: Shot Spacing and the derived Front Overlap are hidden
        # (front overlap is a direct input), so there is nothing to recompute.
        if self._mission_type() == 'full':
            return
        _, fh = self._footprint()
        spd = self.speedSpin.value()
        interval = self.photoIntervalSpin.value()
        if fh is None or spd <= 0 or interval <= 0:
            self.frontOverlapLabel.setText('—')
            self.frontOverlapLabel.setObjectName('frontOverlapLabel')
            self.frontOverlapLabel.style().unpolish(self.frontOverlapLabel)
            self.frontOverlapLabel.style().polish(self.frontOverlapLabel)
            return
        actual_spacing = spd * interval
        overlap_pct = (1.0 - actual_spacing / fh) * 100.0
        # Show the aircraft's minimum shutter interval alongside the value, so
        # the pilot knows the floor the Photo Interval must respect.
        drone = self.droneModelCombo.currentText()
        min_int = (self._selected_drone().camera.min_shoot_interval_s
                   if registry.has(drone) else None)
        tail = f'   ·   min {min_int:g} s' if min_int else ''
        if overlap_pct < 60:
            self.frontOverlapLabel.setText(f'{overlap_pct:.0f} %  — too low{tail}')
            self.frontOverlapLabel.setObjectName('frontOverlapWarnLabel')
        elif overlap_pct < 70:
            self.frontOverlapLabel.setText(f'{overlap_pct:.0f} %  — marginal{tail}')
            self.frontOverlapLabel.setObjectName('frontOverlapWarnLabel')
        else:
            self.frontOverlapLabel.setText(f'{overlap_pct:.0f} %{tail}')
            self.frontOverlapLabel.setObjectName('frontOverlapLabel')
        self.frontOverlapLabel.style().unpolish(self.frontOverlapLabel)
        self.frontOverlapLabel.style().polish(self.frontOverlapLabel)

    # ── QGIS selection sync ───────────────────────────────────────────────


    # ── Survey area ───────────────────────────────────────────────────────


    def _on_dem_changed(self):
        layer_id = self.demCombo.currentData()
        self._terrain.clear()
        self._terrain_warned = False
        if layer_id is None:
            self._terrain = _TerrainSampler()
        else:
            self._terrain = _TerrainLayerSampler(QgsProject.instance().mapLayer(layer_id))
        self._apply_mission_type_capabilities()
        self._on_param_changed()

    # ── Takeoff zone ──────────────────────────────────────────────────────

    # Fixed radius, around the first waypoint, that the takeoff zone can reach.
    # Consumer DJI drones keep a dependable control link well within this in a
    # real (obstructed, noisy) environment, so it is fixed rather than asked of
    # the user. The zone is a full circle of this radius on flat ground, and the
    # matching-elevation part of it where the terrain changes.
    _TAKEOFF_RADIUS_M = 500.0
    _CONTOUR_STEPS = 160          # max DEM samples across the contour extent
    _CONTOUR_MAX_LEVELS = 80      # coarsen the interval past this many lines

    def _mission_parts(self):
        """The plan split into sub-missions as [[(lon, lat), ...], ...].

        Uses the last preview when there is one, so the split the user sees on the
        map is exactly what the takeoff zones are computed from; otherwise it
        generates and splits the mission the same way the preview does. Returns
        None when there is no mission to plan."""
        if self._missions:
            return [list(m) for m in self._missions]
        result = self._generate_waypoints()
        if result is None:
            return None
        if self._planning.result:
            return [list(mission) for mission in self._missions]
        waypoints, _ = result
        if self._mission_kind() == 'corridor' and not self._uses_shared_planning():
            missions_h = self._corridor_missions_with_heights()
        else:
            missions_h = self._missions_with_heights(waypoints, self._gen_elevations)
        return [wps for wps, _, _ in missions_h]

    def _update_takeoff_gsd_var(self):
        """Show the GSD change the current tolerance allows at the current
        altitude, so the trade-off is visible before sampling the DEM."""
        var = gsd_variance_pct(self.takeoffToleranceSpin.value(),
                               self.altitudeSpin.value())
        self.takeoffGsdVarLabel.setText('± %.2f %%' % var)

    def _on_toggle_takeoff_zone(self, checked):
        """Toggle the takeoff-zone overlay from the single on/off button."""
        if checked:
            if self._show_takeoff_zone():
                self.showTakeoffZoneBtn.setText('Hide Takeoff Zone')
            else:
                self._sync_toggle(self.showTakeoffZoneBtn, False,
                                  'Show Takeoff Zone')
        else:
            self._on_clear_takeoff_zone()
            self.showTakeoffZoneBtn.setText('Show Takeoff Zone')

    def _show_takeoff_zone(self):
        """Sample the DEM around the mission and draw the takeoff zone(s): one
        purple region per split sub-mission. Returns True when a zone is drawn,
        False (with a message) otherwise."""
        if (not self._missions and not self._waypoints
                and not self._has_survey_area(silent=True)):
            QMessageBox.information(self, 'Takeoff Zone',
                'Define a survey area and preview a mission first, then show its '
                'takeoff zone.')
            return False
        tolerance_m = self.takeoffToleranceSpin.value()
        saved_visibility = preview_layers.visibility()
        self._remove_takeoff_layer()
        try:
            QApplication.setOverrideCursor(_WaitCursor)
            try:
                result = takeoff_adapter.compute_zones(
                    self._mission_parts(), self._terrain.sample, _TerrainError,
                    tolerance_m=tolerance_m,
                    altitude_m=self.altitudeSpin.value(),
                    same_takeoff=self.sameTakeoffCheck.isChecked(),
                    radius_m=self._TAKEOFF_RADIUS_M)
            finally:
                QApplication.restoreOverrideCursor()
        except _TerrainError as exc:
            QMessageBox.warning(self, 'Takeoff Zone',
                'Could not read the ground elevation.\n\n%s\n\nSelect a DEM that '
                'covers the area, or check your internet connection for the '
                'online elevation source.' % exc)
            return False
        if result is None:
            QMessageBox.information(self, 'Takeoff Zone',
                'Preview a mission first, then show its takeoff zone.')
            return False
        if result['n_sampled'] == 0:
            QMessageBox.warning(self, 'Takeoff Zone',
                'The DEM does not cover the area around this mission, so no '
                'ground elevations could be read.\n\nSelect a DEM that covers '
                'the takeoff area, or switch to the online elevation source.')
            return False
        layer = map_overlays.create_takeoff(result, self._preview_layer_ids)
        if layer is None:
            QMessageBox.information(self, 'Takeoff Zone',
                'No takeoff ground was found within %.0f m of the first waypoint '
                'at its elevation (within %.1f m).\n\nTry a larger tolerance.'
                % (result['radius_m'], tolerance_m))
            return False
        self._takeoff_layer_id = layer.id()
        preview_layers.restore_visibility(saved_visibility)
        self.iface.mapCanvas().refresh()

        n_zones = layer.featureCount()
        area_word = 'area' if n_zones == 1 else 'areas'
        self._set_info(
            'Takeoff zone: %d %s shown in purple within %.0f m of the first '
            'waypoint, ± %.2f%% GSD variance (tolerance %.1f m).'
            % (n_zones, area_word, result['radius_m'], result['gsd_var'],
               tolerance_m))
        return True

    def _remove_takeoff_layer(self):
        """Remove the takeoff-zone map layer only, without touching the button."""
        if self._takeoff_layer_id:
            map_overlays.remove(self._takeoff_layer_id)
            self._takeoff_layer_id = None
            self.iface.mapCanvas().refresh()

    def _on_clear_takeoff_zone(self):
        """Remove the takeoff-zone overlay and put the toggle button back to off."""
        self._remove_takeoff_layer()
        self._sync_toggle(self.showTakeoffZoneBtn, False, 'Show Takeoff Zone')

    def _refresh_takeoff_zone_if_shown(self):
        """Redraw the takeoff zone when it is currently shown, so toggling "same
        takeoff for all splits" immediately switches between one shared zone and
        one zone per split."""
        if self._takeoff_layer_id and not self._show_takeoff_zone():
            self._on_clear_takeoff_zone()

    @staticmethod
    def _sync_toggle(button, checked, text):
        """Set a toggle button's checked state and label without emitting toggled
        (so it can be synced from code without re-entering its handler)."""
        button.blockSignals(True)
        button.setChecked(checked)
        button.setText(text)
        button.blockSignals(False)

    # ── DEM contours ──────────────────────────────────────────────────────

    def _contour_extent_utm(self, extent, parts, to_utm):
        """Return (bounds, centres_utm) for the contour sample area.

        bounds is (min_x, min_y, max_x, max_y) in the metric CRS. centres_utm is
        the list of first-waypoint centres when the extent is the takeoff circles
        (used to mask samples to those circles), else None."""
        if extent == 'circles':
            centres = []
            for mission in parts:
                p = to_utm.transform(QgsPointXY(*mission[0]))
                centres.append((p.x(), p.y()))
            r = self._TAKEOFF_RADIUS_M
            xs = [c[0] for c in centres]
            ys = [c[1] for c in centres]
            return (min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r), centres
        # Whole survey area: the survey polygon's box when there is one, else the
        # bounding box of every waypoint, with a small margin.
        if self._survey_polygon is not None and self._survey_polygon_crs:
            g = QgsGeometry(self._survey_polygon)
            g.transform(QgsCoordinateTransform(self._survey_polygon_crs,
                                               to_utm.destinationCrs(),
                                               QgsProject.instance()))
            bb = g.boundingBox()
            return (bb.xMinimum() - 100.0, bb.yMinimum() - 100.0,
                    bb.xMaximum() + 100.0, bb.yMaximum() + 100.0), None
        pts = [to_utm.transform(QgsPointXY(lon, lat))
               for mission in parts for lon, lat in mission]
        xs = [p.x() for p in pts]
        ys = [p.y() for p in pts]
        return (min(xs) - 100.0, min(ys) - 100.0,
                max(xs) + 100.0, max(ys) + 100.0), None

    def _compute_contours(self, extent):
        """Sample the DEM over the chosen extent and return contour segments.

        Returns a dict {'segments', 'to_wgs', 'interval', 'n_valid', 'n_levels'}
        where segments is [(level, ((lon1, lat1), (lon2, lat2))), ...] already in
        WGS84. The interval matches the elevation tolerance (coarsened if that
        would draw too many lines). Raises _TerrainError if the DEM cannot be read
        at all; returns None when there is no mission."""
        parts = self._mission_parts()
        if parts is None:
            return None
        parts = [p for p in parts if p]
        if not parts:
            return None

        origin_lon, origin_lat = parts[0][0]
        wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
        utm = _utm_crs_for(origin_lon, origin_lat)
        to_utm = QgsCoordinateTransform(wgs84, utm, QgsProject.instance())
        to_wgs = QgsCoordinateTransform(utm, wgs84, QgsProject.instance())

        (min_x, min_y, max_x, max_y), centres = self._contour_extent_utm(
            extent, parts, to_utm)
        span = max(max_x - min_x, max_y - min_y)
        spacing = max(8.0, span / self._CONTOUR_STEPS)
        r2 = self._TAKEOFF_RADIUS_M ** 2

        nx = int(math.ceil((max_x - min_x) / spacing))
        ny = int(math.ceil((max_y - min_y) / spacing))
        xs = [min_x + i * spacing for i in range(nx + 1)]
        ys = [min_y + j * spacing for j in range(ny + 1)]

        values = []
        n_valid = 0
        min_v = None
        max_v = None
        for y in ys:
            row = []
            for x in xs:
                if centres is not None and not any(
                        (x - cx) ** 2 + (y - cy) ** 2 <= r2 for cx, cy in centres):
                    row.append(None)
                    continue
                wp = to_wgs.transform(QgsPointXY(x, y))
                try:
                    elev = self._terrain.sample(wp.x(), wp.y())
                except _TerrainError:
                    row.append(None)
                    continue
                row.append(elev)
                n_valid += 1
                min_v = elev if min_v is None else min(min_v, elev)
                max_v = elev if max_v is None else max(max_v, elev)
            values.append(row)

        if n_valid == 0 or min_v is None:
            return {'segments': [], 'to_wgs': to_wgs, 'interval': 0.0,
                    'n_valid': 0, 'n_levels': 0}

        interval = self.takeoffToleranceSpin.value()
        while interval > 0 and (max_v - min_v) / interval > self._CONTOUR_MAX_LEVELS:
            interval *= 2.0
        levels = nice_levels(min_v, max_v, interval)
        seg_utm = contour_segments(xs, ys, values, levels)

        segments = []
        for level, (p1, p2) in seg_utm:
            w1 = to_wgs.transform(QgsPointXY(*p1))
            w2 = to_wgs.transform(QgsPointXY(*p2))
            segments.append((level, ((w1.x(), w1.y()), (w2.x(), w2.y()))))
        return {'segments': segments, 'to_wgs': to_wgs, 'interval': interval,
                'n_valid': n_valid, 'n_levels': len(levels)}

    def _on_toggle_contours(self, checked):
        """Toggle the DEM contour overlay from the single on/off button."""
        if checked:
            if self._show_contours():
                self.showContoursBtn.setText('Hide Contours')
            else:
                self._sync_toggle(self.showContoursBtn, False, 'Show Contours')
        else:
            self._on_clear_contours()
            self.showContoursBtn.setText('Show Contours')

    def _show_contours(self):
        """Sample the DEM over the chosen extent and draw elevation contours, one
        line per elevation-tolerance step. Returns True when contours are drawn,
        False (with a message) otherwise."""
        if (not self._missions and not self._waypoints
                and not self._has_survey_area(silent=True)):
            QMessageBox.information(self, 'DEM Contours',
                'Define a survey area and preview a mission first, then show the '
                'contours.')
            return False
        extent = self.contourExtentCombo.currentData()
        saved_visibility = preview_layers.visibility()
        self._remove_contour_layer()
        try:
            QApplication.setOverrideCursor(_WaitCursor)
            try:
                result = self._compute_contours(extent)
            finally:
                QApplication.restoreOverrideCursor()
        except _TerrainError as exc:
            QMessageBox.warning(self, 'DEM Contours',
                'Could not read the ground elevation.\n\n%s\n\nSelect a DEM that '
                'covers the area, or check your internet connection for the '
                'online elevation source.' % exc)
            return False
        if result is None:
            QMessageBox.information(self, 'DEM Contours',
                'Preview a mission first, then show the contours.')
            return False
        if result['n_valid'] == 0:
            QMessageBox.warning(self, 'DEM Contours',
                'The DEM does not cover this area, so no ground elevations could '
                'be read.\n\nSelect a DEM that covers it, or switch to the online '
                'elevation source.')
            return False
        layer = map_overlays.create_contours(result, self._preview_layer_ids)
        if layer is None:
            QMessageBox.information(self, 'DEM Contours',
                'The terrain here is flat within the %.1f m contour interval, so '
                'there are no lines to draw.\n\nLower the elevation tolerance for '
                'a finer interval.' % result['interval'])
            return False
        self._contour_layer_id = layer.id()
        preview_layers.restore_visibility(saved_visibility)
        self.iface.mapCanvas().refresh()
        where = ('the survey area' if extent == 'survey'
                 else 'the takeoff circles')
        self._set_info(
            'DEM contours: %d levels every %.1f m over %s.'
            % (result['n_levels'], result['interval'], where))
        return True

    def _remove_contour_layer(self):
        """Remove the contour map layer only, without touching the button."""
        if self._contour_layer_id:
            map_overlays.remove(self._contour_layer_id)
            self._contour_layer_id = None
            self.iface.mapCanvas().refresh()

    def _on_clear_contours(self):
        """Remove the DEM contour overlay and put the toggle button back to off."""
        self._remove_contour_layer()
        self._sync_toggle(self.showContoursBtn, False, 'Show Contours')























    # ── Corridor centre-line drawing ──────────────────────────────────────














    def _area_ha(self):
        """Return WGS84 ellipsoidal survey area in hectares."""
        if self._survey_polygon is None:
            return 0.0
        return measure_survey_area(
            self._survey_polygon, self._survey_polygon_crs
        ) / 10_000

    # ── Auto direction ────────────────────────────────────────────────────

    def _on_auto_direction(self):
        if not self._has_survey_area(silent=True):
            return
        fw, _ = self._footprint()
        if fw is None:
            return
        line_spacing = fw * (1.0 - self.sideOverlapSpin.value() / 100.0)
        best = find_optimal_direction(
            self._survey_polygon, self._survey_polygon_crs, line_spacing
        )
        blocked = self.directionSpin.blockSignals(True)
        self.directionSpin.setValue(best)
        self.directionSpin.blockSignals(blocked)

    # ── Statistics ────────────────────────────────────────────────────────

    def _uses_shared_planning(self):
        kind = self._mission_kind()
        return kind in ('corridor', 'orbit', 'oblique', 'panorama') or (
            kind == '2d' and (self._is_enterprise() or not self.terrainFollowCheck.isChecked()))

    def _planning_request_from_ui(self):
        if self._mission_kind() == 'orbit':
            return self._orbit_request_from_ui()
        if self._mission_kind() == 'panorama':
            return self._panorama_request_from_ui()
        if self._mission_kind() == 'corridor':
            if self._enterprise_system():
                return self._enterprise_strip_request()
            return self._corridor_request_from_ui()
        drone = self._selected_drone()
        if not drone.profile_code():
            raise ValueError('%s has no shared engine profile.' % drone.name)
        if self._mission_kind() == '2d' and self._enterprise_system():
            return self._enterprise_area_request(drone)
        if self._mission_kind() == 'oblique' and self._enterprise_system():
            return self._enterprise_oblique_request(drone)
        if self._mission_kind() == 'oblique':
            return planning_adapter.build_oblique_request(
                gimbal_pitch_deg=self.obliquePitchSpin.value(),
                include_nadir=self.obliqueNadirCheck.isChecked(),
                pattern='fast' if self.obliqueFastRadio.isChecked() else 'full',
                combine_passes=self.obliqueCombineCheck.isChecked(),
                **self._grid_controls(drone))
        return planning_adapter.build_request(**self._grid_controls(drone))

    def _enterprise_area_request(self, drone):
        """An enterprise System 2D route, planned by the engine's DJI Pilot 2
        rules so the stats match what Pilot 2 shows. It carries the polygon's
        outer ring, the same one written to the KMZ; an area with holes or
        several parts is refused, as Pilot 2 cannot leave anything out."""
        exterior = survey_geometry.single_polygon_vertices(
            self._survey_polygon, self._survey_polygon_crs)
        if not exterior:
            raise ValueError('Define a survey area first.')
        return planning_adapter.build_enterprise_area_request(
            exterior=exterior,
            drone_profile_id=drone.profile_code(),
            altitude_m=self.altitudeSpin.value(),
            speed_m_s=self.speedSpin.value(),
            side_overlap_ratio=self.sideOverlapSpin.value() / 100.0,
            front_overlap_ratio=self.frontOverlapSpin.value() / 100.0,
            margin_m=self.marginSpin.value(),
            automatic_direction=self.autoDirectionBtn.isChecked(),
            direction_deg=self.directionSpin.value(),
            shoot_type=self._photo_mode(),
            finish_action=self.finishActionCombo.currentText(),
            reverse_route=self.reverseRouteCheck.isChecked(),
        )

    def _enterprise_oblique_request(self, drone):
        """An enterprise System Smart Oblique route, planned by the engine's DJI
        Pilot 2 rules: the System area route with the oblique gimbal pitch."""
        area = self._enterprise_area_request(drone)
        exterior = [(p['longitude_deg'], p['latitude_deg']) for p in area['survey_area']['exterior']]
        return planning_adapter.build_enterprise_oblique_request(
            gimbal_pitch_deg=self.obliquePitchSpin.value(),
            exterior=exterior,
            drone_profile_id=drone.profile_code(),
            altitude_m=self.altitudeSpin.value(),
            speed_m_s=self.speedSpin.value(),
            side_overlap_ratio=self.sideOverlapSpin.value() / 100.0,
            front_overlap_ratio=self.frontOverlapSpin.value() / 100.0,
            margin_m=self.marginSpin.value(),
            automatic_direction=self.autoDirectionBtn.isChecked(),
            direction_deg=self.directionSpin.value(),
            shoot_type=self._photo_mode(),
            finish_action=self.finishActionCombo.currentText(),
            reverse_route=self.reverseRouteCheck.isChecked(),
        )

    def _enterprise_strip_request(self):
        """An enterprise System corridor, planned by the engine's DJI Pilot 2
        linear-route rules: the centre line, and the Buffer covered each side."""
        drone = self._selected_drone()
        if not drone.profile_code():
            raise ValueError('%s has no shared engine profile.' % drone.name)
        try:
            line = survey_geometry.line_vertices(self._survey_line, self._survey_line_crs)
        except survey_geometry.MultipartLineError as exc:
            raise ValueError('A DJI Pilot 2 linear route needs one centre line; this survey has '
                             '%d separate lines. Plan them as separate missions.' % exc.args[0]) from None
        return planning_adapter.build_enterprise_strip_request(
            centre_line=line,
            drone_profile_id=drone.profile_code(),
            altitude_m=self.altitudeSpin.value(),
            speed_m_s=self.speedSpin.value(),
            side_overlap_ratio=self.sideOverlapSpin.value() / 100.0,
            front_overlap_ratio=self.frontOverlapSpin.value() / 100.0,
            extend_m=self.bufferSpin.value(),
            shoot_type=self._photo_mode(),
            finish_action=self.finishActionCombo.currentText(),
        )

    def _dji_route(self):
        """The engine's DJI Pilot 2 values for the current enterprise route."""
        return system_route(self._planning.result)

    def _corridor_request_from_ui(self):
        drone = self._selected_drone()
        if not drone.profile_code():
            raise ValueError('%s has no shared engine profile.' % drone.name)
        try:
            line = survey_geometry.line_vertices(self._survey_line, self._survey_line_crs)
        except survey_geometry.MultipartLineError as exc:
            raise ValueError('A shared corridor plan needs one centre line; this survey has '
                             '%d separate lines. Plan them as separate missions.' % exc.args[0]) from None
        return planning_adapter.build_corridor_request(
            centre_line=[{'latitude_deg': lat, 'longitude_deg': lon} for lon, lat in line],
            width_m=round(self.bufferSpin.value() * 2.0, 1),
            break_indices=sorted(vertex for part, vertex in self._corridor_breaks if part == 0),
            drone_profile_id=drone.profile_code(),
            altitude_m=self.altitudeSpin.value(),
            speed_m_s=self.speedSpin.value(),
            side_overlap_ratio=self.sideOverlapSpin.value() / 100.0,
            capture_mode=self._mission_type(),
            front_overlap_ratio=self.frontOverlapSpin.value() / 100.0,
            turn_style='curved' if self._path_curved() else 'straight',
            finish_action=self.finishActionCombo.currentText(),
            split_enabled=self.splitCheck.isChecked(),
            requested_flights=self.splitSpin.value() if self.splitCheck.isChecked() else 1,
            max_waypoints_per_flight=self.maxWaypointsSpin.value(),
            reverse_route=self.reverseRouteCheck.isChecked(),
            locations=self._planning.locations,
        )

    def _grid_controls(self, drone):
        """The survey grid controls shared by 2D and oblique requests.

        An enterprise System route is one DJI area route that Pilot 2 lays out
        itself, so it is planned as a single flight with no waypoint cap; the
        planned lines only preview it."""
        ent_system = self._enterprise_system()
        return dict(
            survey_area=survey_geometry.planning_area(
                self._survey_polygon, self._survey_polygon_crs),
            drone_profile_id=drone.profile_code(),
            altitude_m=self.altitudeSpin.value(),
            speed_m_s=self.speedSpin.value(),
            side_overlap_ratio=self.sideOverlapSpin.value() / 100.0,
            margin_m=self.marginSpin.value(),
            automatic_direction=self.autoDirectionBtn.isChecked(),
            direction_deg=self.directionSpin.value(),
            capture_mode=self._mission_type(),
            front_overlap_ratio=self.frontOverlapSpin.value() / 100.0,
            turn_style='curved' if self._path_curved() else 'straight',
            finish_action=self.finishActionCombo.currentText(),
            split_enabled=ent_system or self.splitCheck.isChecked(),
            requested_flights=(self.splitSpin.value()
                               if self.splitCheck.isChecked() and not ent_system else 1),
            max_waypoints_per_flight=(self.maxWaypointsSpin.maximum() if ent_system
                                      else self.maxWaypointsSpin.value()),
            # System mode has no cross-hatch (DJI Pilot 2 has none for 2D).
            cross_hatch=self.crossHatchCheck.isChecked() and not ent_system,
            reverse_route=self.reverseRouteCheck.isChecked(),
            locations=self._planning.locations,
        )

    def _apply_planning_result(self, request, result, *, flights=None):
        if flights is None:
            flights = planning_adapter.consume_result(request, result)
        route = [(row['position']['longitude_deg'], row['position']['latitude_deg'])
                 for row in result['route']['waypoints']]
        self._planning.record(request, result)
        self._waypoints = route
        self._shot_spacing_m = result['capture']['shot_spacing_m']
        self._missions = [flight['waypoints'] for flight in flights]
        self._gen_elevations = None
        if request.get('operation') == 'plan_corridor':
            self._terrain_flights = self._saved_corridor_terrain_flights(request, result)
        stats = result['statistics']
        self.coverageLabel.setText(f"{stats['survey_area_m2'] / 10_000:.1f} ha")
        if request.get('operation') in ('plan_corridor', 'plan_enterprise_strip'):
            self.corridorLengthLabel.setText(self._corridor_length_text())
        incomplete = not stats.get('estimates_complete', False)
        self.flightTimeLabel.setText(_format_duration(stats['known_estimated_seconds']))
        self.distanceLabel.setText(_format_distance(stats['known_distance_m']))
        photo_suffix = ' estimated' if stats.get('photo_count_kind') == 'estimate' else ''
        self.photosLabel.setText(f"{stats['photo_count']:,}{photo_suffix}")
        self.waypointsLabel.setText(f"{stats['waypoint_count']:,}")
        orbit = request.get('operation') == 'plan_orbit'
        if orbit:
            rings = len(result['orbit'].get('rings') or (None,))
            self.linesLabel.setText('1 ring' if rings == 1 else f'{rings} rings')
        elif request.get('operation') == 'plan_panorama':
            area = stats['survey_area_m2']
            self.coverageLabel.setText(f'{area / 10_000:.1f} ha' if area else '—')
            self._show_planned_panorama_points(result)
            points = len(result['panorama']['points'])
            rows = len(result['panorama']['points'][0]['rows'])
            self.linesLabel.setText(f'{points} points' if points > 1 else
                                    '1 row' if rows == 1 else f'{rows} rows')
        else:
            self.linesLabel.setText(str(stats['strip_count']))
        if 'batteries_needed' in stats:              # a Pilot 2 System route
            # Out of one battery's reach from the planned takeoff point: the
            # count is a minimum, flown by taking off closer after each swap.
            far = _launch_too_far(result)
            self.batteriesLabel.setText(f"{stats['batteries_needed']}+ (move takeoff)" if far
                                        else str(stats['batteries_needed']))
        else:
            batteries = _batteries_for(result['flights'])
            self.batteriesLabel.setText(str(batteries) if batteries == len(result['flights'])
                                        else f"{batteries} ({len(result['flights'])} flights)")
        if orbit and self._mission_type() != 'full':
            self.frontOverlapLabel.setText(
                f"{result['capture']['side_overlap_ratio'] * 100:.0f} %")
        self._show_hud()
        if incomplete:
            self._set_info('Launch/home travel is not included in these totals.')
        if orbit:
            # Split Missions follows the flights the orbit needs until the
            # pilot sets a number.
            self._apply_split_default(max(1, len(route) - 1), stats['battery_count'])
        self._refresh_split_part_combo()
        if self.autoDirectionBtn.isChecked() and 'resolved_direction' in result:
            value = result['resolved_direction']['value_deg']
            if result.get('operation') in ('plan_enterprise_area', 'plan_enterprise_oblique'):
                value = planning_adapter.flypath_direction(value)
            blocked = self.directionSpin.blockSignals(True)
            self.directionSpin.setValue(value)
            self.directionSpin.blockSignals(blocked)
        self._note_waypoint_speed()
        return flights

    def _note_waypoint_speed(self):
        """Full auto stops at every photo. Between close photos
        the drone brakes before it reaches a high set speed, so say when the
        speed cannot shorten the flight."""
        if self._mission_type() != 'full':
            return
        spacing = self._shot_spacing_m
        if not spacing or spacing <= 0:
            return
        reach = math.sqrt(_motion(self._selected_drone())[0] * spacing)
        if self.speedSpin.value() > reach + 0.5:
            self._set_info(
                f'The drone stops at every photo, about {spacing:.0f} m apart, so it '
                f'reaches only about {reach:.0f} m/s between them. A higher speed '
                'will not shorten this flight.')

    def _saved_corridor_terrain_flights(self, request, result):
        """Use saved engine elevations to prepare takeoff-relative export heights."""
        return planning_adapter.corridor_flights_with_heights(
            request, result,
            takeoff_reference=('shared' if self.sameTakeoffCheck.isChecked()
                               else 'per_flight'))

    def _plan_shared(self, silent=True):
        try:
            request = self._planning_request_from_ui()
            if (request.get('operation') == 'plan_corridor'
                    and self.terrainFollowCheck.isChecked()):
                request['terrain_follow'] = {
                    'tolerance_m': self.terrainToleranceSpin.value(),
                }
                places = planning_adapter.corridor_sample_points(request)
                request['terrain_follow']['elevations_m'] = [
                    self._terrain.sample(place['longitude_deg'], place['latitude_deg'])
                    for place in places]
            result = planning_adapter.plan(request)
            self._apply_planning_result(request, result)
            kind = self._mission_kind()
            self._terrain_flights = (
                self._agl_terrain_flights()
                if (result.get('operation') in ('plan_enterprise_area', 'plan_enterprise_oblique',
                                                'plan_enterprise_strip')
                    and self._altitude_mode() == 'agl')
                else self._oblique_terrain_flights(result) if kind == 'oblique'
                else self._point_terrain_flights(result) if kind in ('orbit', 'panorama', '2d')
                else self._terrain_flights if kind == 'corridor'
                else None)
            if kind == 'corridor':
                self._terrain_failed = False
            if self._terrain_flights and kind == 'oblique':
                # Terrain follow may add waypoints along the legs: preview and
                # count the waypoints that will be flown.
                self._missions = [plan['waypoints'] for plan in self._terrain_flights]
                self.waypointsLabel.setText(
                    f"{sum(len(plan['waypoints']) for plan in self._terrain_flights):,}")
            if (self._mission_kind() in ('orbit', 'panorama')
                    and not result['validation']['export_allowed']):
                self._set_info(result['validation']['errors'][0]['message'])
            elif _launch_too_far(result):
                self._set_info(next(warning['message'] for warning in result['warnings']
                                    if warning['code'] == 'launch_too_far'))
            return result
        except (ValueError, planning_adapter.PlanningError, _TerrainError) as exc:
            self._planning.plan_failed()
            self._terrain_flights = None
            self._waypoints = []
            self._missions = []
            self._shot_spacing_m = 0.0
            if self._mission_kind() == 'corridor' and self.terrainFollowCheck.isChecked():
                self._terrain_failed = True
            if not silent:
                title = {'orbit': 'Cannot Plan Orbit', 'panorama': 'Cannot Plan Panorama'}.get(
                    self._mission_kind(), 'Cannot Plan Mission')
                QMessageBox.warning(self, title, str(exc))
            return None

    def _apply_split_default(self, max_split, default_target):
        """Set the split spin's range and, until the user overrides it, its
        default (the battery estimate). Split Missions is a minimum: the
        waypoint cap may produce more missions than this, but never fewer. Runs
        with signals blocked so the programmatic change isn't read as an edit."""
        max_split = max(1, max_split)
        target = self.splitSpin.value()
        if self._enterprise_system() or not self.splitCheck.isChecked():
            target = 1                       # a Pilot 2 System route is one mission
        elif not self._split_overridden:
            target = default_target
        target = max(1, min(target, max_split))
        self._setting_split = True
        self.splitSpin.blockSignals(True)
        self.splitSpin.setMinimum(1)
        self.splitSpin.setMaximum(max_split)
        self.splitSpin.setValue(target)
        self.splitSpin.blockSignals(False)
        self._setting_split = False

    def _refresh_split_part_combo(self):
        """Show and fill the RC 'Mission part' picker to match the split count.

        The RC replaces one mission slot at a time, so when the survey is split
        the user picks which part to send. Hidden when there is a single part.

        Uses the actual mission count, which in full-auto can exceed the Split
        Missions value when the waypoint cap forces extra missions."""
        current = self._missions if self._planning.result else self._live_missions
        n = len(current) if current else self.splitSpin.value()
        prev = self.splitPartCombo.currentData()
        self.splitPartCombo.blockSignals(True)
        self.splitPartCombo.clear()
        if n > 1:
            passes = self._oblique_flight_passes(n)
            for i in range(n):
                suffix = f' ({passes[i]})' if passes else ''
                self.splitPartCombo.addItem(f'Part {i + 1} of {n}{suffix}', i)
            idx = self.splitPartCombo.findData(prev)
            self.splitPartCombo.setCurrentIndex(idx if idx >= 0 else 0)
        self.splitPartCombo.blockSignals(False)
        self.splitPartRow.setVisible(n > 1)
        self._fit_dest_stack()
        self._update_export_button()

    def _oblique_flight_passes(self, count):
        """For an oblique plan, each flight's pass: 'Nadir', 'Grid' or 'Cross
        grid', or the compass way its camera faces, e.g. 'Facing NE'. For a
        panorama plan, the points each flight takes, e.g. 'points 1 to 3'.
        None for other missions."""
        result = self._planning.result
        if result and result.get('operation') == 'plan_panorama':
            # Panorama flights hold whole panoramas: name their points.
            rows = result['route']['waypoints']
            names = []
            for flight in result['flights']:
                first = rows[flight['route_start_waypoint_index']]['point_index'] + 1
                last = rows[flight['route_end_waypoint_index']]['point_index'] + 1
                names.append(f'point {first}' if first == last else f'points {first} to {last}')
            return names if len(names) == count else None
        if not result or result.get('operation') != 'plan_oblique':
            return None
        rows = result['route']['waypoints']
        passes = result['oblique']['passes']

        def name(survey_pass):
            heading = survey_pass['heading_deg']
            return _OBLIQUE_PASS_NAMES.get(survey_pass['kind']) or 'Facing %s' % _COMPASS[
                round((heading % 360) / 45) % 8]

        names = []
        for flight in result['flights']:
            start, end = flight['route_start_waypoint_index'], flight['route_end_waypoint_index']
            flown = [rows[index]['pass_index'] for index in range(start, end + 1)]
            # A flight that starts on a pass's last waypoint only shares its seam.
            kept = [index for index in dict.fromkeys(flown) if flown.count(index) > 1] or flown[:1]
            names.append(' + '.join(name(passes[index]) for index in kept))
        return names if len(names) == count else None

    def _update_stats(self):
        self._live_waypoints = None
        self._live_missions  = None
        self._live_statistics = None
        if self._loading_mission:
            return
        if not self._has_survey_area(silent=True):
            self._clear_stats()
            return
        if self._uses_shared_planning():
            if self._planning.locked:
                return
            if self._plan_shared() is None:
                self._clear_stats()
            return
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            self._clear_stats()
            return

        d     = self._selected_drone()
        speed = self.speedSpin.value()

        # Coverage area
        self.coverageLabel.setText(f'{self._area_ha():.1f} ha')

        # Flight-path stats are taken from the ACTUAL generated waypoints (the
        # same path the preview draws), so distance, lines, photos and time
        # always match the real plan and include every turnaround edge. This
        # runs silently on every parameter change; on any failure the
        # path-dependent stats are blanked.
        full = self._mission_type() == 'full'
        if full:
            densify = self._full_auto_spacing()
            actual_spacing = densify or 0.5
        else:
            densify = None
            actual_spacing = max(speed * self.photoIntervalSpin.value(), 0.5)
        try:
            turn_pts = []                    # endpoints only: for line count + distance
            waypoints = []                   # the plan the drone flies (dense if full)
            for direction in self._grid_directions():
                common = dict(
                    polygon_geom=self._survey_polygon,
                    polygon_crs=self._survey_polygon_crs,
                    altitude_m=self.altitudeSpin.value(),
                    shot_spacing_m=actual_spacing,
                    side_overlap=self.sideOverlapSpin.value() / 100.0,
                    direction_deg=direction,
                    margin_m=self.marginSpin.value(),
                    drone_specs=d.grid_specs(),
                )
                tp, _ = generate_flight_grid(**common)
                turn_pts.extend(tp)
                if full:
                    dp, _ = generate_flight_grid(densify_spacing=densify, **common)
                    waypoints.extend(dp)
            if not full:
                waypoints = turn_pts
        except Exception:
            turn_pts = waypoints = None

        if not waypoints or len(waypoints) < 2:
            for attr in ('flightTimeLabel', 'distanceLabel', 'photosLabel',
                         'waypointsLabel', 'linesLabel', 'batteriesLabel'):
                getattr(self, attr).setText('—')
            self._hide_hud()
            return

        # Terrain follow: densify the flight lines where the ground moves (semi)
        # or sample the dense route (full); waypoints/heights follow the terrain.
        # Reverse route turns the route round first; flight lines keep their
        # even leg positions, as each line has two end points.
        waypoints, self._live_elevations = self._apply_terrain(self._flown_order(waypoints))
        self._live_waypoints = waypoints

        dist_m     = measure_route(turn_pts)
        n_lines    = len(turn_pts) // 2
        stats = mission_statistics(
            route_distance_m=dist_m,
            speed_m_s=speed,
            capture_mode="full" if full else "semi",
            photo_interval_s=d.camera.min_shoot_interval_s,
            battery_minutes=d.battery_safe_min,
            waypoint_count=len(waypoints),
            motion=_motion(d),
        )
        if full:
            # Time the real legs, not the average one.
            seconds = _full_auto_seconds([waypoints], speed, d.camera.min_shoot_interval_s, _motion(d))
            stats = dict(stats, flight_seconds=seconds,
                         battery_count=math.ceil(seconds / (d.battery_safe_min * 60)))
        n_photos = stats["photo_count"]
        batteries = stats["battery_count"]
        self._live_statistics = stats

        self.flightTimeLabel.setText(_format_duration(stats['flight_seconds']))
        self.distanceLabel.setText(_format_distance(dist_m))
        self.photosLabel.setText(f'{n_photos:,}')
        self.waypointsLabel.setText(f'{len(waypoints):,}')
        self.linesLabel.setText(str(n_lines))
        self.batteriesLabel.setText(str(batteries))
        self._show_hud()

        # Split Missions is the MINIMUM number of missions, defaulting to (and
        # tracking) the battery estimate until the user sets their own value. In
        # full-auto the waypoint cap can raise the actual count above it, but the
        # spin itself stays the user's minimum. Then split for the preview.
        terrain = self.terrainFollowCheck.isChecked()
        max_split = max(1, len(waypoints) - 1) if (full or terrain) else n_lines
        self._apply_split_default(max_split, batteries)
        missions_h = self._missions_with_heights(waypoints, self._live_elevations)
        self._live_missions = [wps for wps, _, _ in missions_h]
        self._live_heights  = [h for _, h, _ in missions_h]
        self._live_ground   = [g for _, _, g in missions_h]
        self._refresh_split_part_combo()

    def _corridor_part_count(self):
        """Number of separate centre-line parts (LineString or MultiLineString)."""
        if self._survey_line is None:
            return 0
        if self._survey_line.isMultipart():
            return len(self._survey_line.asMultiPolyline())
        return 1

    def _update_stats_corridor(self):
        """Flight statistics + HUD for Corridor Mapping, taken from the actual
        generated corridor route (the same path the preview draws). Coverage is
        the centre-line length times the total mapped width; 'lines' is the
        number of parallel passes."""
        self.corridorLengthLabel.setText(self._corridor_length_text())
        drone = self.droneModelCombo.currentText()

        def blank_path_stats():
            for attr in ('flightTimeLabel', 'distanceLabel', 'photosLabel',
                         'waypointsLabel', 'linesLabel', 'batteriesLabel'):
                getattr(self, attr).setText('—')
            self._hide_hud()

        if not registry.has(drone):
            blank_path_stats()
            self.coverageLabel.setText('—')
            return
        d     = self._selected_drone()
        speed = self.speedSpin.value()

        # Coverage = centre-line length x total mapped width (2 x buffer)
        da = QgsDistanceArea()
        da.setSourceCrs(self._survey_line_crs,
                        QgsProject.instance().transformContext())
        da.setEllipsoid('WGS84')
        length_m = da.measureLength(self._survey_line)
        total_width = 2.0 * self.bufferSpin.value()
        self.coverageLabel.setText(f'{length_m * total_width / 10_000:.1f} ha')

        full = self._mission_type() == 'full'
        usable_min = d.battery_time_min * (1.0 - _BATTERY_RESERVE)

        # Number of parallel passes across every centre-line part
        footprint_across, _ = self._footprint()
        if footprint_across:
            line_spacing = max(
                footprint_across * (1.0 - self.sideOverlapSpin.value() / 100.0), 0.5)
            passes = len(compute_pass_offsets(
                self.bufferSpin.value(), line_spacing, footprint_across))
        else:
            passes = 1
        n_lines = passes * self._corridor_part_count()

        # Seed the Min Flights default (battery estimate) from a cheap estimate of
        # total flight, WITHOUT generating - so grouping uses the right minimum on
        # this pass and there is no per-tick double generation.
        est_dist = passes * length_m
        if full:
            spacing = self._full_auto_spacing() or 1e9
            per_leg = waypoint_point_seconds(spacing, speed, d.camera.min_shoot_interval_s,
                                             motion=_motion(d))
            est_min = (est_dist / spacing) * per_leg / 60.0 if speed > 0 else 0.0
        else:
            est_min = est_dist / (speed * 60.0) if speed > 0 else 0.0
        est_batteries = math.ceil(est_min / usable_min) if est_min > 0 else 1
        parts = self._corridor_line_parts()
        max_split = max(1, sum(max(1, len(v) - 1) for v in parts))
        self._apply_split_default(max_split, est_batteries)

        # Build the missions (grouped by line, honouring the updated Min Flights,
        # the manual breaks, and the Max Waypoints cap) and take ACTUAL stats from
        # them - each mission is a separate flight, so distance/photos are summed.
        missions_h = self._corridor_line_missions()
        if not missions_h or all(len(w) < 2 for w, _, _ in missions_h):
            blank_path_stats()
            return
        waypoints = [wp for wps, _, _ in missions_h for wp in wps]
        self._live_waypoints = waypoints
        dist_m = sum(measure_route(w) for w, _, _ in missions_h if len(w) >= 2)

        if full:
            n_photos   = len(waypoints)
            flight_min = (_full_auto_seconds([w for w, _, _ in missions_h], speed,
                                             d.camera.min_shoot_interval_s, _motion(d)) / 60.0
                          if speed > 0 else 0.0)
        else:
            # Semi: waypoints are just the vertices; the camera interval-captures
            # along the path, so photos are estimated from distance / spacing.
            n_photos   = max(0, int(dist_m / self._corridor_shot_spacing()))
            flight_min = dist_m / (speed * 60.0) if speed > 0 else 0.0
        batteries = math.ceil(flight_min / usable_min) if flight_min > 0 else 0

        self.flightTimeLabel.setText(_format_duration(flight_min * 60))
        self.distanceLabel.setText(_format_distance(dist_m))
        self.photosLabel.setText(f'{n_photos:,}')
        self.waypointsLabel.setText(f'{len(waypoints):,}')
        self.linesLabel.setText(str(n_lines))
        self.batteriesLabel.setText(str(batteries))
        self._show_hud()

        self._live_missions = [wps for wps, _, _ in missions_h]
        self._live_heights  = [h for _, h, _ in missions_h]
        self._live_ground   = [g for _, _, g in missions_h]
        self._refresh_split_part_combo()

    def _split_missions(self, waypoints):
        """Split waypoints for the current mission type, honouring the Max
        Waypoints cap so no exported mission exceeds it. Full-automatic splits by
        waypoint count; semi-automatic splits by whole flight lines."""
        n = self.splitSpin.value() if self.splitCheck.isChecked() else 1
        maxwp = self.maxWaypointsSpin.value()
        # Corridor routes are a dense uniform point sequence (not line-endpoint
        # pairs), so they always split by waypoint count.
        if self._mission_kind() == 'corridor':
            return split_by_waypoint_count(waypoints, n, maxwp)
        # Full-auto, or terrain follow (which densifies the lines), splits by
        # waypoint count; plain semi splits by whole flight lines.
        if self._mission_type() == 'full' or self.terrainFollowCheck.isChecked():
            return split_by_waypoint_count(waypoints, n, maxwp)
        # Semi: two waypoints per line, plus a shared seam on every mission after
        # the first, so a mission of L lines holds up to 2L + 1 waypoints. Raise
        # the split count so each mission stays within the cap.
        n_lines = len(waypoints) // 2
        if maxwp >= 3 and n_lines >= 1:
            max_lines = max(1, (maxwp - 1) // 2)
            n = max(n, -(-n_lines // max_lines))       # ceil(n_lines / max_lines)
        return split_waypoints(waypoints, n)

    def _clear_stats(self):
        for attr in ('flightTimeLabel', 'distanceLabel', 'photosLabel',
                     'waypointsLabel', 'linesLabel', 'batteriesLabel',
                     'coverageLabel', 'corridorLengthLabel',
                     'frontOverlapStatLabel'):
            getattr(self, attr).setText('—')
        self.areaLabel.setText('—')
        self._hide_hud()
        # GSD and Interval depend only on drone + altitude, not on a survey
        # polygon — always recompute them rather than blanking them out.
        self._update_gsd()
        self._update_interval()

    def showEvent(self, event):
        super().showEvent(event)
        # Bring the HUD back when the panel reopens, if there is a live plan.
        if self._hud is not None and (
                self._waypoints or self._live_waypoints or self._planning.result):
            self._show_hud()
        self._show_info_hud()   # the info card follows the panel's visibility

    def hideEvent(self, event):
        super().hideEvent(event)
        self._hide_hud()
        self._hide_info_hud()

    # ── Map preview ───────────────────────────────────────────────────────

    def _on_preview(self):
        if not self._has_survey_area():
            return
        action = self._planning.begin_preview(
            has_saved_route=bool(self._missions),
            split_choice_required=self._split_choice_required)
        if action == 'restore':
            self._redraw_preview_layers(
                self._missions, self._preview_heights, self._preview_ground)
            return
        if action == 'unsupported':
            QMessageBox.warning(
                self, 'Cannot Regenerate Mission',
                'This saved plan uses an unsupported planning version. Update '
                'FlyPath before regenerating or exporting it.')
            return
        if action == 'choose_splitting':
            QMessageBox.warning(
                self, 'Choose Splitting',
                'This older mission does not record whether splitting was '
                'enabled. Choose the Splitting checkbox before regenerating it.')
            return
        self.previewBtn.setText('Preview on Map')
        saved_visibility = preview_layers.visibility()
        self._on_clear_preview(reset_area=False)
        if self._mission_kind() == 'corridor' and not self._uses_shared_planning():
            missions_h = self._corridor_missions_with_heights()
            if not missions_h:
                return
            waypoints = [wp for wps, _, _ in missions_h for wp in wps]
            shot_spacing_m = self._corridor_shot_spacing()
        else:
            result = self._generate_waypoints()
            if result is None:
                return
            waypoints, shot_spacing_m = result
            if self._uses_shared_planning() and self._planning.result:
                heights = self._terrain_preview_heights()
                grounds = self._terrain_preview_ground()
                missions_h = [(part, heights[index] if heights else None,
                               grounds[index] if grounds else None)
                              for index, part in enumerate(self._missions)]
            else:
                missions_h = self._missions_with_heights(
                    waypoints, self._gen_elevations)
        missions = [wps for wps, _, _ in missions_h]
        heights  = [h for _, h, _ in missions_h]
        ground   = [g for _, _, g in missions_h]
        self._waypoints      = waypoints
        self._shot_spacing_m = shot_spacing_m
        self._missions       = missions
        self._preview_heights = heights
        self._preview_ground = ground
        self._show_corridor_band()   # under the path (no-op in 2D)
        self._preview_layer_ids = preview_layers.create(
            missions, heights, ground, start_only=self._enterprise_system())
        preview_layers.restore_visibility(saved_visibility)
        self._update_web_buttons()
        self.iface.mapCanvas().refresh()

    def _sync_preview(self):
        """Keep an already-shown preview in sync with the current parameters.

        Reuses the grid just computed for the statistics, so there is no extra
        generation. Does nothing unless a preview is currently on the map; if
        the new parameters can't produce a valid grid, the stale path is
        dropped quietly (no dialog) rather than left showing something wrong.
        """
        if not self._preview_layer_ids:
            return
        shared = bool(self._planning.result)
        missions = self._missions if shared else self._live_missions
        flat = self._waypoints if shared else self._live_waypoints
        if not flat or len(flat) < 2 or not missions:
            self._on_clear_preview(reset_area=False)
            return
        if not shared:
            self._waypoints = flat
            self._missions = missions
            self._shot_spacing_m = max(
                self.speedSpin.value() * self.photoIntervalSpin.value(), 0.5)
            self._gen_elevations = self._live_elevations
        heights = self._terrain_preview_heights() if shared else self._live_heights
        ground = self._terrain_preview_ground() if shared else self._live_ground
        self._redraw_preview_layers(missions, heights, ground)
        self._show_corridor_band()   # keep the overlay in sync with the buffer

    def _terrain_preview_ground(self):
        if self._mission_kind() == 'corridor' or (
                self._mission_kind() == '2d' and not self._enterprise_system()):
            if self._terrain_flights:
                return [flight['ground'] for flight in self._terrain_flights]
        return None

    def _terrain_preview_heights(self):
        """Each flight's terrain heights for the
        preview, or None."""
        terrain = self._terrain_flights if not self._enterprise_system() or self._mission_kind() != '2d' else None
        if not terrain or len(terrain) != len(self._missions):
            return None
        return [plan['heights'] for plan in terrain]

    def _redraw_preview_layers(self, missions, heights=None, ground=None):
        """Refresh the existing preview layers in place from new missions."""
        self._preview_layer_ids = preview_layers.redraw(
            self._preview_layer_ids, missions, heights, ground,
            start_only=self._enterprise_system())
        self.iface.mapCanvas().refresh()

    def _on_clear_preview(self, reset_area=True):
        # Always remove the flight-path preview layers. The corridor band
        # belongs to the centre line, so it stays until the area is reset.
        preview_layers.remove(self._preview_layer_ids)
        self._preview_layer_ids = []
        if reset_area:
            self._clear_corridor_band()
        self._waypoints = []
        self._missions = []
        self._preview_heights = []
        self._preview_ground = []
        self._planning.clear_preview()
        self._shot_spacing_m = 0.0
        self._gen_elevations = None
        self._terrain_flights = None
        # The takeoff zone and contours belong to the plan being cleared.
        self._on_clear_takeoff_zone()
        self._on_clear_contours()

        if reset_area:
            self.previewBtn.setText('Preview on Map')
            self._forget_website_mission()
            # Full reset — also stop any active draw (and release the Draw
            # button) and remove the boundary
            self._cancel_draw_tool()
            if getattr(self, 'setBreaksBtn', None) and self.setBreaksBtn.isChecked():
                self.setBreaksBtn.setChecked(False)   # turns the break tool off
            self._clear_breaks()
            self._remove_survey_area_layer()
            self._clear_orbit_centre()
            self._clear_panorama_points()
            self._clear_layer_selection()
            self._survey_polygon     = None
            self._survey_polygon_crs = None
            self._survey_line        = None
            self._survey_line_crs    = None
            self._split_choice_required = False
            self._planning.reset()
            self._live_missions      = None
            self._split_overridden   = False
            self.autoDirectionBtn.setChecked(False)
            self.areaLabel.setText('—')
            self.layerCombo.setCurrentIndex(0)
            self.featureCombo.clear()
            self.featureCombo.setVisible(False)
            self.selectionInfoLabel.setText('— none selected —')
            self._clear_stats()

        self._update_web_buttons()
        self.iface.mapCanvas().refresh()

    # ── FlyPath website sync ────────────────────────────────







    # ── Push ─────────────────────────────────────────────







    # ── Pull ─────────────────────────────────────────────





    # ── Export ────────────────────────────────────────────────────────────

    # ── Destination selector ──────────────────────────────────────────────

    def _on_destination_changed(self, _=None):
        self.destStack.setCurrentIndex(self.destCombo.currentIndex())
        self._show_rc_buttons()
        self._fit_dest_stack()
        QSettings('FlyPath', 'FlyPath').setValue(
            'dest_mode', self.destCombo.currentData()
        )
        self._refresh_split_part_combo()
        self._update_export_button()

    def _fit_dest_stack(self):
        """Size the destination stack to the current panel only.

        A QStackedWidget normally reserves the height of its tallest page, so the
        short 'Save to computer' panel left a large empty gap below it (the taller
        'Send to DJI RC' panel's height), pushing the scrollable sections, and the
        Takeoff Zone, up out of view. Giving the hidden pages an Ignored size
        policy drops them from the stack's size, so it collapses to the visible
        panel. The stack's height is also pinned to the shown page, since its
        minimum still counted the hidden one; it is refitted when the preview
        or the Mission part picker appears."""
        current = self.destStack.currentIndex()
        for i in range(self.destStack.count()):
            page = self.destStack.widget(i)
            if i == current:
                page.setSizePolicy(_SP_PREFERRED, _SP_PREFERRED)
            else:
                page.setSizePolicy(_SP_IGNORED, _SP_IGNORED)
        page = self.destStack.currentWidget()
        if page.layout() is not None:
            page.layout().activate()
        self.destStack.setFixedHeight(page.sizeHint().height())
        self.destStack.updateGeometry()

    def _on_local_folder_changed(self, text):
        QSettings('FlyPath', 'FlyPath').setValue('local_export_dir', text.strip())

    def _pick_local_export_folder(self):
        """Open a standard folder picker and store the chosen folder."""
        start = self.localFolderEdit.text().strip()
        if not (start and os.path.isdir(start)):
            start = os.path.expanduser('~')
        folder = QFileDialog.getExistingDirectory(
            self, 'Choose a folder to save FlyPath missions', start
        )
        if folder:
            self.localFolderEdit.setText(os.path.normpath(folder))

    def _update_export_button(self, _=None):
        """Make the Export button say exactly what it will do."""
        if self.destCombo.currentData() == 'rc':
            mission = self.rcMissionCombo.currentData()
            if mission:
                part = ''
                if self.splitSpin.value() > 1 and self.splitPartRow.isVisible():
                    part = f' with {self.splitPartCombo.currentText()}'
                self.exportBtn.setText(
                    f'Replace "{self._mission_display(mission)}"{part} on RC'
                )
            else:
                self.exportBtn.setText('Send to DJI RC')
        elif self.destCombo.currentData() == 'rc_ent':
            self.exportBtn.setText('Send to DJI RC Plus')
        else:
            self.exportBtn.setText('Export KMZ')

    # ── RC mission picker ──────────────────────────────────────────────────

    @staticmethod
    def _mission_display(mission):
        """Short label for the Export button: the mission date."""
        return mission.get('date_str') or mission['uuid']

    @staticmethod
    def _mission_label(mission):
        """Full label for the mission dropdown: date + waypoint count."""
        return f'{mission.get("date_str")}  ·  {mission["n_wp"]} wp'

    def _populate_mission_combo(self, missions):
        self.rcMissionCombo.blockSignals(True)
        self.rcMissionCombo.clear()
        for m in (missions or []):
            self.rcMissionCombo.addItem(self._mission_label(m), m)
        self.rcMissionCombo.blockSignals(False)
        # Signals were blocked, so drive the selection-dependent UI directly.
        self._update_export_button()
        self._load_selected_thumbnail()

    def _on_rc_mission_selected(self, _=None):
        self._update_export_button()
        self._load_selected_thumbnail()

    # ── Mission thumbnail preview ──────────────────────────────────────────

    def _thumb_cache_dir(self):
        if not self._thumb_dir:
            self._thumb_dir = tempfile.mkdtemp(prefix='flypath_thumbs_')
        return self._thumb_dir

    def _load_selected_thumbnail(self):
        """Draw a preview of the selected RC mission from its waypoints."""
        self._current_thumb_full = None
        mission = self.rcMissionCombo.currentData()
        self.rcThumbLabel.setVisible(bool(mission))
        self._fit_dest_stack()
        if not mission:
            self.rcThumbLabel.setPixmap(QPixmap())
            self.rcThumbLabel.setText('')
            return
        path = self._mission_preview_path(mission)
        self._current_thumb_full = path
        pix = QPixmap(path) if path else QPixmap()
        if not pix.isNull():
            self.rcThumbLabel.setText('')
            self.rcThumbLabel.setPixmap(
                pix.scaled(_RC_THUMB_SIZE, _KeepAspect, _SmoothTrans)
            )
        else:
            self.rcThumbLabel.setPixmap(QPixmap())
            self.rcThumbLabel.setText('No waypoints to preview')

    def _mission_preview_path(self, mission):
        """Rendered preview of the mission's waypoints, cached per mission UUID."""
        uuid = mission['uuid']
        cached = self._render_cache.get(uuid)
        if cached and os.path.isfile(cached):
            return cached
        path = self._render_mission_preview(mission.get('waypoints') or [], uuid)
        if path:
            self._render_cache[uuid] = path
        return path

    def _render_mission_preview(self, waypoints, uuid):
        """
        Draw the mission's flight path from its waypoints. Rendered from the KMZ
        (the source of truth), so it always matches what is on the RC — unlike
        DJI's static thumbnail, which is not regenerated after a replace.
        Returns a local image path, or None when there are no waypoints.
        """
        if not waypoints:
            return None
        W, H, pad = 1200, 675, 48
        pix = QPixmap(W, H)
        pix.fill(QColor('#EDEAE2'))
        painter = QPainter(pix)
        try:
            painter.setRenderHint(_Antialias, True)
            lons = [c[0] for c in waypoints]
            lats = [c[1] for c in waypoints]
            minx, maxx = min(lons), max(lons)
            miny, maxy = min(lats), max(lats)
            dx = (maxx - minx) or 1e-9
            dy = (maxy - miny) or 1e-9
            s  = min((W - 2 * pad) / dx, (H - 2 * pad) / dy)
            ox = (W - s * dx) / 2.0
            oy = (H - s * dy) / 2.0

            def to_px(lon, lat):
                return QPointF(ox + (lon - minx) * s,
                               H - (oy + (lat - miny) * s))   # flip Y

            pts = [to_px(lon, lat) for lon, lat in waypoints]
            pen = QPen(QColor('#2ECC71'))
            pen.setWidth(4)
            painter.setPen(pen)
            painter.drawPolyline(QPolygonF(pts))
            painter.setPen(QColor('#25A05A'))
            painter.setBrush(QColor('#2ECC71'))
            for pt in pts:
                painter.drawEllipse(pt, 5, 5)
            painter.setBrush(QColor(_COLOR_START_MARKER))
            painter.drawEllipse(pts[0], 8, 8)
            painter.setBrush(QColor(_COLOR_END_MARKER))
            painter.drawEllipse(pts[-1], 8, 8)
        finally:
            painter.end()

        path = os.path.join(self._thumb_cache_dir(), uuid + '_wp.jpg')
        pix.save(path, 'JPG', 90)
        return path

    def _open_thumbnail_viewer(self):
        """Open the full-size, zoomable/pannable view of the selected mission."""
        if not (self._current_thumb_full and os.path.isfile(self._current_thumb_full)):
            return
        mission = self.rcMissionCombo.currentData()
        title = 'Mission preview'
        if mission:
            title = 'Mission  ' + (mission.get('date_str') or mission['uuid'])
        _ThumbnailViewer(self._current_thumb_full, title, self).exec()

    def _set_rc_target(self, path):
        """Record the chosen waypoint folder and show it in the panel."""
        self._rc_waypoint_path = path
        self.rcTargetEdit.setText(path or '')
        hint = self.rcStatusLabel.findChild(_HoverFilter)
        if hint is not None:
            hint._text = _RC_FOLDER_HINT % (path or 'none selected yet')

    def _warn_no_missions(self):
        """Guidance shown when a waypoint folder is found but holds no missions."""
        QMessageBox.warning(
            self, 'No Mission to Replace',
            'The waypoint folder was found, but it has no waypoint mission for '
            'FlyPath to replace.\n\n'
            'FlyPath can only replace a mission that already exists. To create '
            'one:\n'
            '  1. On the RC, open DJI Fly.\n'
            '  2. Make a waypoint mission (even a 3-point dummy will do) and '
            'save it.\n'
            '  3. Back here, press Detect RC (or Locate…) again.'
        )

    def _on_refresh_rc_missions(self):
        """Auto-detect the RC (removable drive or USB/MTP) and list missions."""
        QApplication.setOverrideCursor(_WaitCursor)
        self.rcStatusLabel.setText('Scanning for the RC…')
        QApplication.processEvents()
        drive_path = None
        try:
            # 1) Fast: a lettered/removable drive holding the DJI waypoint path.
            drive_path = controller_storage.find_waypoint_on_drives()
            if drive_path:
                status, missions = controller_storage.list_missions_from_dir(drive_path)
                wp_path, detail = drive_path, ''
            else:
                # 2) The usual case: an MTP device connected over USB.
                status, wp_path, missions, detail = controller_storage.list_rc_missions()
        finally:
            QApplication.restoreOverrideCursor()

        if status == 'ok':
            self._set_rc_target(wp_path)
            self._populate_mission_combo(missions)
            where = 'drive' if drive_path else 'USB'
            self.rcStatusLabel.setText(
                f'DJI RC found ({where}) · {len(missions)} mission(s)'
            )
            return

        self._set_rc_target(wp_path if status == 'no_mission' else None)
        self._populate_mission_combo([])
        if status == 'no_mission':
            self.rcStatusLabel.setText('RC found · no missions to replace')
            self._warn_no_missions()
        elif status == 'not_connected':
            self.rcStatusLabel.setText(
                'No DJI RC detected · connect it via USB, or use Locate…'
            )
            QMessageBox.information(
                self, 'No DJI RC Detected',
                'No DJI Remote Controller was found.\n\n'
                'FlyPath checked both your drives and USB devices.\n\n'
                'Connect the RC via USB and enable file transfer on it, then '
                'press Detect RC. If it still is not found, use Locate… to '
                'point FlyPath at the waypoint folder yourself.'
            )
        else:
            self.rcStatusLabel.setText('Could not read the RC')
            if detail:
                QMessageBox.warning(self, 'Could Not Read RC', detail)

    def _on_locate_folder_manually(self):
        """
        Manual fallback: browse the Windows shell namespace (This PC, including
        the MTP RC and any drives) and pick the waypoint folder yourself.
        """
        dlg = _RcFolderBrowser(controller_storage.list_shell_children, self)
        if not dlg.exec():
            return
        parts = dlg.selected_parts()
        if not parts:
            return

        QApplication.setOverrideCursor(_WaitCursor)
        try:
            status, missions = controller_storage.list_missions_at_path(parts)
        finally:
            QApplication.restoreOverrideCursor()

        display = ('\\'.join(parts) if sys.platform == 'win32'
                   else os.path.join(*parts))
        if status == 'ok':
            self._set_rc_target(display)
            self._populate_mission_combo(missions)
            self.rcStatusLabel.setText(f'Folder · {len(missions)} mission(s)')
        elif status == 'no_mission':
            self._set_rc_target(display)
            self._populate_mission_combo([])
            self.rcStatusLabel.setText('Folder selected · no missions found')
            self._warn_no_missions()
        else:
            self._set_rc_target(None)
            self._populate_mission_combo([])
            self.rcStatusLabel.setText('That folder has no missions')
            QMessageBox.warning(
                self, 'No Missions Found',
                'No DJI waypoint missions were found in that folder.\n\n'
                'Pick the "waypoint" folder itself (the one that holds the '
                'mission UUID folders).'
            )

    def _open_in_explorer(self, filepath):
        """Open File Explorer with the exported file selected."""
        explorer = os.path.join(
            os.environ.get('SystemRoot', r'C:\Windows'), 'explorer.exe'
        )
        try:
            subprocess.Popen(  # nosec B603
                [explorer, '/select,', os.path.normpath(filepath)]
            )
        except OSError:
            pass

    def _export_settings(self, flight=None):
        """Snapshot export inputs from widgets before any destination work.

        For an orbit, oblique or panorama mission, `flight` is one consumed
        engine flight: its headings, heights and camera tilts go with it.
        Without it, the whole route's."""
        orbit = self._mission_kind() == 'orbit'
        point = orbit or self._mission_kind() == 'panorama'    # no survey polygon
        headings = heights = pitches = None
        if self._mission_kind() in ('corridor', 'orbit', 'oblique', 'panorama') and flight is not None:
            headings, heights, pitches = (
                flight['headings'], flight['heights'], flight['gimbal_pitches'])
            terrain = getattr(self, '_terrain_flights', None)
            if self._mission_kind() == 'oblique' and terrain:
                # Terrain follow may add waypoints along a leg; each takes the
                # heading and camera tilt of the waypoint the leg starts at.
                plan = terrain[flight['flight']['index']]
                sources = plan['sources']
                heights = plan['heights']
                headings = [headings[index] for index in sources] if headings else None
                pitches = [pitches[index] for index in sources] if pitches else None
            elif terrain:
                # Orbit and panorama terrain follow keeps the engine waypoints
                # and their headings and tilts; only the heights change.
                index = flight['flight']['index']
                plan = terrain[index] if index < len(terrain) else None
                if plan is None or len(plan['heights']) != len(flight['waypoints']):
                    self._terrain_failed = True     # never export it flat instead
                else:
                    heights = plan['heights']
        elif orbit and self._planning.result:
            rows = self._planning.result['route']['waypoints']
            headings = [row['heading_deg'] for row in rows]
            # Multi-ring orbits fly each ring at its own altitude and camera tilt.
            rings = (self._planning.result.get('orbit') or {}).get('rings')
            if rings:
                heights = [row['altitude_m'] for row in rows]
                pitches = [rings[row['ring_index']]['gimbal_pitch_deg'] for row in rows]
        enterprise = self._is_enterprise()
        corridor_route = (enterprise and self._mission_kind() == 'corridor'
                          and self._survey_line is not None)
        return mission_export.ExportSettings(
            drone=self._selected_drone(),
            enterprise_mode=self._enterprise_mode() if enterprise else 'system',
            sensor_name=self._sensor_name(),
            shoot_type=self._photo_mode(),
            # An enterprise System corridor is Pilot 2's linear route: the
            # centre line and the buffer each side.
            line=((tuple(survey_geometry.line_vertices(
                      self._survey_line, self._survey_line_crs) or ()) or None)
                  if corridor_route else None),
            buffer_m=self.bufferSpin.value() if corridor_route else 0.0,
            dji_route=self._dji_route() if enterprise else None,
            altitude_mode=self._altitude_mode() if enterprise else 'alt',
            dsm=self._agl_dsm() if enterprise and self._altitude_mode() == 'agl' else None,
            altitude_m=heights[0] if heights else self.altitudeSpin.value(),
            speed_ms=self.speedSpin.value(),
            finish_action=self.finishActionCombo.currentText(),
            rc_lost_action=self.rcLostActionCombo.currentText(),
            gimbal_pitch=(pitches[0] if pitches else
                          self.orbitTiltSpin.value() if orbit
                          else self.gimbalAngleSpin.value()),
            polygon=(None if point else survey_geometry.polygon_vertices(
                self._survey_polygon, self._survey_polygon_crs)),
            side_overlap=self.sideOverlapSpin.value() / 100.0,
            front_overlap=self._front_overlap_fraction(),
            direction_deg=self.directionSpin.value(),
            margin_m=self.marginSpin.value(),
            capture_mode=self._mission_type(),
            curved_path=self._path_curved(),
            # The launch offset lives in the Takeoff Zone group, which orbits
            # and panoramas show only with terrain follow on.
            launch_offset_m=(0.0 if point and not self.terrainFollowCheck.isChecked()
                             else self.launchOffsetSpin.value()),
            headings=tuple(headings) if headings else None,
            heights=tuple(heights) if heights else None,
            gimbal_pitches=tuple(pitches) if pitches else None,
        )

    def _missions_with_heights(self, waypoints, elevations):
        """Split into missions and return [(waypoints, flight_heights, ground_elevs)].
        `flight_heights` are executeHeights rebased to each mission's own launch
        point (the flight height H shown on the RC); `ground_elevs` are the DEM
        ground elevations. Both are None per mission when terrain follow is off."""
        if not elevations or len(elevations) != len(waypoints):
            return [(part, None, None) for part in self._split_missions(waypoints)]
        altitude = self.altitudeSpin.value()
        # With "one takeoff for all splits" on, every split is referenced to the
        # original (unsplit) mission's first waypoint, so all splits hold the same
        # height above ground when flown from a single takeoff point. Off, each
        # split rebases to its own first waypoint (launch each split from its own
        # start).
        shared_base = elevations[0] if self.sameTakeoffCheck.isChecked() else None
        triples = [(lon, lat, elev)
                   for (lon, lat), elev in zip(waypoints, elevations)]
        out = []
        for part in self._split_missions(triples):
            part_wps = [(lon, lat) for lon, lat, _ in part]
            part_elevs = [elev for _, _, elev in part]
            out.append((part_wps,
                        heights_above_takeoff(part_elevs, altitude, base=shared_base),
                        part_elevs))
        return out

    def _front_overlap_fraction(self):
        """Current along-track (front) overlap as a fraction 0..0.99.

        Full-automatic and enterprise: the user sets it directly. Semi-automatic:
        it is derived from speed x interval versus the along-track footprint."""
        if self._mission_type() == 'full' or self._is_enterprise():
            return max(0.0, min(0.99, self.frontOverlapSpin.value() / 100.0))
        _, footprint_along = self._footprint()
        spd = self.speedSpin.value()
        interval = self.photoIntervalSpin.value()
        if not footprint_along or spd <= 0 or interval <= 0:
            return 0.7
        frac = 1.0 - (spd * interval) / footprint_along
        return max(0.0, min(0.99, frac))

    @staticmethod
    def _default_kmz_name():
        """A dated default filename so saved missions don't overwrite each other."""
        return 'FlyPath_' + datetime.datetime.now().strftime('%Y%m%d_%H%M') + '.kmz'

    def _on_export(self):
        if not self._has_survey_area():
            return
        planning_issue = self._planning.export_issue()
        if planning_issue == 'unsupported':
            QMessageBox.warning(
                self, 'Export Blocked',
                'This saved plan uses an unsupported planning version. Update '
                'FlyPath before regenerating or exporting it.')
            return
        if planning_issue == 'regeneration_required':
            QMessageBox.warning(
                self, 'Regeneration Required',
                'Choose Preview to regenerate this mission before export.')
            return
        if self.terrainFollowCheck.isChecked() and self._terrain_failed:
            QMessageBox.warning(
                self, 'Terrain Export Blocked',
                'Terrain data could not be loaded. Toggle Terrain Follow to retry '
                'before exporting; FlyPath will not substitute a flat mission.')
            return
        if planning_issue == 'validation':
            errors = '\n'.join('• ' + error['message']
                               for error in self._planning.result['validation']['errors'])
            QMessageBox.warning(self, 'Export Blocked', errors)
            return
        if not self._confirm_low_altitude_export():
            return
        mission = self._mission_name()
        flight_actions = []
        flight_settings = None

        # ── Resolve waypoints first (needed for both destinations) ────────
        if self._waypoints and self._shot_spacing_m:
            waypoints      = self._waypoints
            shot_spacing_m = self._shot_spacing_m
        else:
            result = self._generate_waypoints()
            if result is None:
                return
            waypoints, shot_spacing_m = result
            if self.terrainFollowCheck.isChecked() and self._terrain_failed:
                QMessageBox.warning(
                    self, 'Terrain Export Blocked',
                    'Terrain data could not be loaded during mission generation. '
                    'FlyPath will not substitute a flat mission.')
                return

        # Enterprise System mode: one DJI mapping route (area, or linear for a
        # corridor) that Pilot 2 lays out itself; the planned lines only fill
        # its waylines. Waypoint mode goes on like a consumer mission below.
        if self._enterprise_system():
            route = [point for flight in (self._missions or []) for point in flight] or waypoints
            heights = None
            if self._altitude_mode() == 'agl':
                terrain = self._terrain_flights
                if self._terrain_failed or not terrain:
                    QMessageBox.warning(
                        self, 'Terrain Export Blocked',
                        'Terrain data could not be loaded for the AGL route. FlyPath '
                        'will not substitute a flat mission.')
                    return
                # Pilot 2 flies an AGL route at WGS84 ellipsoid heights: the
                # ground (the values in the packed DSM, sea level made
                # ellipsoid) plus the altitude, as its own.
                altitude = self.altitudeSpin.value()
                route = terrain[0]['waypoints']
                heights = geoid.agl_route_heights(route, terrain[0]['ground'], altitude)
            self._export_enterprise(mission, [(route, heights, None)])
            return

        if self._mission_kind() == 'corridor' and not self._planning.result:
            if (self._missions and len(self._preview_heights) == len(self._missions)
                    and len(self._preview_ground) == len(self._missions)):
                missions_h = list(zip(self._missions, self._preview_heights,
                                      self._preview_ground))
            else:
                missions_h = self._corridor_missions_with_heights()
            shot_spacing_m = self._corridor_shot_spacing()
            if not missions_h:
                return
        elif self._planning.result:
            consumed = planning_adapter.consume_result(
                self._planning.request, self._planning.result,
                legacy_waypoints=[[lat, lon] for lon, lat in self._waypoints])
            terrain = (self._terrain_flights
                       if self._mission_kind() in ('2d', 'corridor', 'oblique') else None)
            missions_h = [(terrain[index]['waypoints'] if terrain else flight['waypoints'],
                           terrain[index]['heights'] if terrain and self._mission_kind() in ('2d', 'corridor') else None,
                           terrain[index]['ground'] if terrain and self._mission_kind() in ('2d', 'corridor') else None)
                          for index, flight in enumerate(consumed)]
            flight_actions = [flight['actions'] for flight in consumed]
            if terrain and self._mission_kind() == 'oblique':
                # Actions move with their waypoint when terrain adds others.
                flight_actions = [
                    [{**action, 'waypoint_index': terrain[index]['sources'].index(action['waypoint_index'])}
                     for action in flight['actions']]
                    for index, flight in enumerate(consumed)]
            if self._mission_kind() in ('corridor', 'orbit', 'oblique', 'panorama'):
                # Each orbit, oblique or panorama flight has its own headings,
                # heights and tilts.
                flight_settings = [self._export_settings(flight) for flight in consumed]
        else:
            missions_h = self._missions_with_heights(waypoints, self._gen_elevations)

        if self.terrainFollowCheck.isChecked() and self._terrain_failed:
            QMessageBox.warning(
                self, 'Terrain Export Blocked',
                'Terrain data could not be loaded while preparing the mission. '
                'FlyPath will not substitute a flat mission.')
            return

        if self._is_enterprise():
            self._export_enterprise(mission, missions_h, flight_actions, flight_settings)
        elif self.destCombo.currentData() == 'rc':
            # The RC replaces one mission slot, so send just the chosen part.
            if len(missions_h) > 1:
                part = self.splitPartCombo.currentData()
                if part is None:
                    part = 0
                part_wps, part_heights, _ = missions_h[part]
                part_name = f'{mission} {part + 1} of {len(missions_h)}'
                self._export_rc(part_name, part_wps, shot_spacing_m, part_heights,
                                flight_actions[part] if flight_actions else None,
                                flight_settings[part] if flight_settings else None)
            else:
                part_wps, part_heights, _ = missions_h[0]
                self._export_rc(mission, part_wps, shot_spacing_m, part_heights,
                                flight_actions[0] if flight_actions else None,
                                flight_settings[0] if flight_settings else None)
        else:
            self._export_local(mission, missions_h, flight_actions, flight_settings)

    def _mission_name(self):
        """The Mission Name, or a plain default when it is empty."""
        return self.missionNameEdit.text().strip() or 'FlyPath Mission'

    def _mission_filename(self):
        """KMZ file name from the Mission Name (characters a file name cannot
        hold replaced), or a dated default when no name is set."""
        safe = re.sub(r'[^\w .\-]', '_', self.missionNameEdit.text().strip()).strip(' .')
        return safe + '.kmz' if safe else self._default_kmz_name()

    def _export_enterprise(self, mission, missions, actions=None, flight_settings=None):
        """Export a DJI Pilot 2 mission: save it, or copy it to the controller.
        A Waypoint mission may be split into parts, each its own mission."""
        if self.destCombo.currentData() == 'rc_ent':
            self._export_rc_enterprise(mission, missions, actions, flight_settings)
        else:
            self._export_local(mission, missions, actions, flight_settings)

    def _export_rc_enterprise(self, mission, missions, actions=None, flight_settings=None):
        """Copy the mission (or each part) to the Download folder of a DJI Pilot
        2 controller connected over USB, for import in Pilot 2. Nothing is
        copied if a mission of the same name is already there."""
        temp_dir = tempfile.mkdtemp(prefix='flypath_')
        try:
            try:
                targets = mission_export.write_local(
                    os.path.join(temp_dir, self._mission_filename()), mission, missions,
                    self._export_settings(), actions, flight_settings=flight_settings)
            except Exception as exc:
                QMessageBox.critical(self, 'Export Failed', str(exc))
                return
            files = [(os.path.basename(path), path) for path, *_rest in targets]
            QApplication.setOverrideCursor(_WaitCursor)
            self._set_info('Copying the mission to the controller, please wait…')
            QApplication.processEvents()
            try:
                code, stdout, stderr = controller_storage.send_to_pilot2_download(files, _IFILEOP_PS)
            except Exception as exc:
                code, stdout, stderr = -2, '', str(exc)
            finally:
                QApplication.restoreOverrideCursor()
                self._set_info(_INFO_IDLE)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        names = [name for name, _path in files]
        if code == controller_storage.PILOT2_OK:
            listed = '\n'.join('  ' + name for name in names)
            QMessageBox.information(
                self, 'Sent to DJI RC Plus',
                f'Copied to the controller\'s Download folder:\n{listed}\n\n'
                'On the controller, open DJI Pilot 2 and import it from Download.')
        elif code == controller_storage.PILOT2_NO_DEVICE:
            QMessageBox.warning(
                self, 'Controller Not Found',
                'No DJI Pilot 2 controller (RC Plus or RC Pro Enterprise) was '
                'found over USB.\n\nConnect it by USB, unlock it, and try again.')
        elif code == controller_storage.PILOT2_NO_DOWNLOAD:
            QMessageBox.warning(
                self, 'Download Folder Not Found',
                'Could not open the controller\'s Download folder. Make sure the '
                'controller is unlocked and file transfer is allowed.')
        elif code == controller_storage.PILOT2_NAME_TAKEN:
            taken = (stdout.strip().splitlines() or [''])[-1] or names[0]
            QMessageBox.warning(
                self, 'Mission Already on Controller',
                f'A mission named "{taken}" is already in the controller\'s '
                'Download folder, so nothing was copied. Rename the mission and '
                'try again.')
        elif code is None:
            QMessageBox.warning(self, 'Controller Export Unavailable', stderr)
        else:
            detail = (stderr or stdout or '').strip() or 'timed out'
            QMessageBox.critical(
                self, 'Controller Export Failed',
                f'Could not copy the mission to the controller (code {code}).\n{detail}')

    def _export_local(self, mission, missions, actions=None, flight_settings=None):
        """Save the mission (or each split mission) as a .kmz in the folder.
        `missions` is a list of (waypoints, heights, ground) from
        _missions_with_heights; only the flight heights are written.
        `flight_settings` gives each mission its own export settings."""
        folder = self.localFolderEdit.text().strip() or os.path.expanduser('~')
        if not os.path.isdir(folder):
            reply = QMessageBox.question(
                self, 'Create Folder?',
                f'The folder does not exist:\n{folder}\n\nCreate it?',
                _MB_YES | _MB_NO, _MB_YES,
            )
            if reply != _MB_YES:
                return
            try:
                os.makedirs(folder, exist_ok=True)
            except Exception as exc:
                QMessageBox.critical(self, 'Cannot Create Folder', str(exc))
                return

        filepath, _ = QFileDialog.getSaveFileName(
            self, 'Export Mission KMZ',
            os.path.join(folder, self._mission_filename()),
            'DJI Mission File (*.kmz)'
        )
        if not filepath:
            return

        n = len(missions)
        try:
            targets = mission_export.write_local(
                filepath, mission, missions, self._export_settings(), actions,
                flight_settings=flight_settings)
        except Exception as exc:
            QMessageBox.critical(self, 'Export Failed', str(exc))
            return
        written = [target[0] for target in targets]

        QSettings('FlyPath', 'FlyPath').setValue(
            'local_export_dir', os.path.dirname(filepath)
        )
        total_wp = sum(len(wps) for _, wps, _, _, _ in targets)
        if n <= 1:
            saved_text = f'Saved to:\n{written[0]}'
        else:
            names = '\n'.join('  ' + os.path.basename(p) for p in written)
            saved_text = f'Saved {n} missions to:\n{folder}\n\n{names}'
        if self._enterprise_system():
            capture_text = 'DJI Pilot 2 mapping route'
        elif self._mission_type() == 'full':
            capture_text = 'Capture: automatic (photo per waypoint)'
        else:
            capture_text = f'Interval: {self.photoIntervalSpin.value():.1f} s'
        pilot2 = ('\n\nImport it in DJI Pilot 2 on the controller.'
                  if self._is_enterprise() else '')
        reply = QMessageBox.information(
            self, 'Export Complete',
            f'Missions: {n}  ·  Waypoints: {total_wp:,}  ·  {capture_text}\n\n'
            f'{saved_text}{pilot2}\n\nOpen the folder?',
            _MB_YES | _MB_NO, _MB_YES,
        )
        if reply == _MB_YES:
            self._open_in_explorer(written[0])

    def _export_rc(self, mission, waypoints, shot_spacing_m, heights=None,
                   actions=None, settings=None):
        """Replace the selected mission on the connected RC."""
        target = self.rcMissionCombo.currentData()
        if not target or not self._rc_waypoint_path:
            QMessageBox.information(
                self, 'No Mission Selected',
                'Press Detect RC and choose a mission on the RC to '
                'replace.\n\n'
                'If the list is empty, create a waypoint mission in DJI Fly '
                'first, then Detect RC.'
            )
            return

        # No extra confirmation dialog: the mission was already chosen in the
        # picker and the Export button names it ("Replace ... on RC").
        label = self._mission_display(target)
        # Keep the mission's original createTime so its date still matches
        # DJI Fly (DJI keeps the name; only the waypoints change).
        create_ms = target.get('create_ms') or None
        is_mtp = not os.path.isdir(self._rc_waypoint_path)

        if is_mtp:
            # Auto-detected MTP device path: copy over USB via Windows Shell.
            QApplication.setOverrideCursor(_WaitCursor)
            self._set_info('Sending the mission to the RC, please wait…')
            QApplication.processEvents()
        try:
            try:
                ok, detail = mission_export.replace_controller(
                    self._rc_waypoint_path, target['uuid'],
                    settings or self._export_settings(),
                    waypoints, mission, create_time_ms=create_ms, heights=heights,
                    actions=actions, mtp_copy=self._copy_kmz_to_mtp)
            except Exception as exc:
                ok, detail = False, str(exc)
        finally:
            if is_mtp:
                QApplication.restoreOverrideCursor()
                self._set_info(_INFO_IDLE)

        if ok:
            # The mission now holds our new waypoints (same date). Update the
            # dropdown label and preview immediately, keyed by UUID, so nothing
            # depends on the combo's stored dict or a fresh Auto Detect.
            uuid = target['uuid']
            target['waypoints'] = waypoints
            target['n_wp'] = len(waypoints)
            idx = self.rcMissionCombo.currentIndex()
            if idx >= 0:
                self.rcMissionCombo.setItemText(idx, self._mission_label(target))
            rendered = self._render_mission_preview(waypoints, uuid)
            if rendered:
                self._render_cache[uuid] = rendered
            else:
                self._render_cache.pop(uuid, None)
            self._load_selected_thumbnail()
            self._update_export_button()
            QMessageBox.information(
                self, 'Exported to RC',
                f'Replaced "{label}" on the DJI RC.\n\n'
                f'Waypoints: {len(waypoints):,}\n'
                f'UUID: {detail}\n\n'
                'The preview now shows the mission you just uploaded. '
                'Reopen DJI Fly on the RC to fly it (DJI refreshes its own '
                'thumbnail when you open the mission).'
            )
        else:
            QMessageBox.critical(self, 'RC Export Failed', detail)

    def _copy_kmz_to_mtp(self, rc_dir, uuid_name, tmp_kmz, tmp_dir):
        """Copy an assembled KMZ to its selected MTP mission folder."""
        ps_exe = os.path.join(
            os.environ.get('SystemRoot', r'C:\Windows'),
            r'System32\WindowsPowerShell\v1.0\powershell.exe'
        )
        rc_norm  = rc_dir.replace('/', '\\')
        if rc_norm.lower().startswith('this pc\\'):
            rc_norm = rc_norm[len('this pc\\'):]
        parts    = [p for p in rc_norm.split('\\') if p]
        ps_parts = ', '.join("'" + p.replace("'", "''") + "'" for p in parts)
        nav      = self._mtp_nav_fragment(ps_parts)

        return self._mtp_copy_kmz(ps_exe, nav, tmp_dir, uuid_name, tmp_kmz)

    @staticmethod
    def _mtp_nav_fragment(ps_parts):
        """Return the PowerShell fragment that navigates from 'This PC' to the waypoint folder."""
        return (
            '$shell = New-Object -ComObject Shell.Application\n'
            "$folder = $shell.Namespace('::{20D04FE0-3AEA-1069-A2D8-08002B30309D}')\n"
            '$parts = @(' + ps_parts + ')\n'
            'foreach ($part in $parts) {\n'
            '    $found = $null\n'
            '    foreach ($item in $folder.Items()) {\n'
            '        if ($item.Name -eq $part) { $found = $item; break }\n'
            '    }\n'
            '    if (-not $found) {\n'
            '        foreach ($item in $folder.Items()) {\n'
            '            if ($item.Name -like ("*" + $part + "*")) { $found = $item; break }\n'
            '        }\n'
            '    }\n'
            f'    if (-not $found) {{ Write-Error ("Not found: " + $part); exit {_MTP_EXIT_NAV_FAIL} }}\n'
            '    $next = $found.GetFolder\n'
            f'    if (-not $next) {{ Write-Error ("Cannot open: " + $part); exit {_MTP_EXIT_NAV_FAIL} }}\n'
            '    $folder = $next\n'
            '}\n'
        )

    @staticmethod
    def _mtp_copy_kmz(ps_exe, nav, tmp_dir, uuid_name, tmp_kmz):
        """
        Copy the KMZ into the UUID folder on the RC using IFileOperation.

        IFileOperation overwrites silently on MTP devices — no progress window
        and no "replace this file?" prompt — and is synchronous, so it returns
        only once the transfer is complete (a second or two, no fixed sleep).

        Returns (True, uuid_name) on success, or (False, error_message).
        """
        tmp_kmz_ps = tmp_kmz.replace('/', '\\')
        copy_ps = os.path.join(tmp_dir, 'copy_kmz.ps1')
        with open(copy_ps, 'w', encoding='utf-8') as fh:
            fh.write(
                _IFILEOP_PS +
                nav +
                "$uuid = '" + uuid_name.replace("'", "''") + "'\n"
                '$uuidItem = $null\n'
                'foreach ($item in $folder.Items()) {\n'
                '    if ($item.Name -eq $uuid) { $uuidItem = $item; break }\n'
                '}\n'
                f'if (-not $uuidItem) {{ Write-Error "UUID folder not found on RC"; exit {_MTP_EXIT_UUID_MISSING} }}\n'
                "$res = [FlyPathIFO.Op]::CopyTo('" + tmp_kmz_ps.replace("'", "''") +
                "', $uuidItem, ($uuid + '.kmz'))\n"
                'if ($res -eq "OK") { Write-Output "OK" }\n'
                f'else {{ Write-Error $res; exit {_MTP_EXIT_UUID_NO_OPEN} }}\n'
            )

        try:
            r2 = subprocess.run(  # nosec B603
                [ps_exe, '-NoProfile', '-NonInteractive', '-STA',
                 '-ExecutionPolicy', 'Bypass', '-File', copy_ps],
                capture_output=True, text=True, timeout=60,
                creationflags=_NO_WINDOW, startupinfo=_STARTUPINFO
            )
        except subprocess.TimeoutExpired:
            return False, 'Copy to RC timed out. Check the RC is still connected.'
        except Exception as exc:
            return False, f'Copy error: {exc}'

        if r2.returncode == 0 and 'OK' in r2.stdout:
            return True, uuid_name
        return False, (
            f'Copy to RC failed (exit {r2.returncode}).\n'
            f'{r2.stderr.strip() or r2.stdout.strip()}'
        )

    # ── Helpers ───────────────────────────────────────────────────────────

    def cleanup(self):
        """Remove FlyPath-owned layers and signal registrations on plugin unload."""
        self._sync_closed = True
        try:
            QgsProject.instance().cleared.disconnect(self._forget_website_mission)
        except (TypeError, RuntimeError):
            pass
        self._disconnect_layer_signals()
        # A draw or break tool left on the canvas would keep drawing after the
        # panel is gone (closed, or the plugin reloaded).
        self._cancel_draw_tool()
        if getattr(self, 'setBreaksBtn', None) and self.setBreaksBtn.isChecked():
            self.setBreaksBtn.setChecked(False)   # turns the break tool off
        self._remove_survey_area_layer()
        self._clear_corridor_band()
        self._leave_orbit_tool()
        self._remove_orbit_centre_layer()
        self._leave_panorama_tool()
        self._remove_panorama_layer()
        self._on_clear_preview(reset_area=False)
        # Belt-and-suspenders cleanup if panel state got out of sync.
        preview_layers.remove_stale()
        project = QgsProject.instance()
        for signal, slot in (
                (project.layersAdded, self._refresh_layer_combo),
                (project.layersRemoved, self._refresh_layer_combo),
                (project.layersAdded, self._refresh_dem_combo),
                (project.layersRemoved, self._refresh_dem_combo)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        if self._thumb_dir:
            shutil.rmtree(self._thumb_dir, ignore_errors=True)
            self._thumb_dir = None
        # Remove the map-canvas HUDs and their resize hook.
        if self._hud is not None:
            try:
                self.iface.mapCanvas().removeEventFilter(self)
            except (TypeError, RuntimeError):
                pass
            self._hud.deleteLater()
            self._hud = None
        if self._info_hud is not None:
            self._info_hud.deleteLater()
            self._info_hud = None
        # Drop the in-memory DEM tiles.
        self._terrain.clear()

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)

    def _has_survey_area(self, silent=False):
        if self._mission_kind() == 'orbit':
            return self._has_orbit_centre(silent)
        if self._mission_kind() == 'panorama':
            return self._has_panorama_point(silent)
        if self._mission_kind() == 'corridor':
            if self._survey_line is None or self._survey_line_crs is None:
                if not silent:
                    QMessageBox.information(
                        self, 'No Corridor',
                        'Draw a line on the map or select a line layer first.'
                    )
                return False
            return True
        if self._survey_polygon is None or self._survey_polygon_crs is None:
            if not silent:
                QMessageBox.information(
                    self, 'No Survey Area',
                    'Draw a polygon on the map or select a polygon layer first.'
                )
            return False
        return True

    def _grid_directions(self):
        """The flight-line direction(s) to fly. Cross-hatch adds a second grid
        at 90° to the first."""
        base = self.directionSpin.value()
        if self.crossHatchCheck.isChecked():
            return [base, (base + 90.0) % 360.0]
        return [base]

    def _generate_waypoints(self):
        """
        Returns (waypoints, shot_spacing_m) or None on failure. waypoints is the
        (lon, lat) list the drone flies; with terrain follow on it is densified
        and self._gen_elevations holds the parallel ground elevations.
        """
        self._gen_elevations = None
        if self._uses_shared_planning():
            if self._plan_shared(silent=False) is None:
                return None
            return list(self._waypoints), self._shot_spacing_m
        if self.autoDirectionBtn.isChecked():
            self._on_auto_direction()
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return None
        full = self._mission_type() == 'full'
        if full:
            densify = self._full_auto_spacing()
            shot_spacing_m = densify or 0.5
        else:
            densify = None
            shot_spacing_m = max(
                self.speedSpin.value() * self.photoIntervalSpin.value(), 0.5
            )
        try:
            waypoints = []
            for direction in self._grid_directions():
                wps, shot_spacing_m = generate_flight_grid(
                    polygon_geom=self._survey_polygon,
                    polygon_crs=self._survey_polygon_crs,
                    altitude_m=self.altitudeSpin.value(),
                    shot_spacing_m=shot_spacing_m,
                    side_overlap=self.sideOverlapSpin.value() / 100.0,
                    direction_deg=direction,
                    margin_m=self.marginSpin.value(),
                    drone_specs=self._selected_drone().grid_specs(),
                    densify_spacing=densify,
                )
                waypoints.extend(wps)
        except ValueError as exc:
            QMessageBox.warning(self, 'Cannot Generate Grid', str(exc))
            return None
        waypoints, self._gen_elevations = self._apply_terrain(self._flown_order(waypoints))
        return waypoints, shot_spacing_m

    def _generate_corridor_waypoints(self):
        """Corridor equivalent of _generate_waypoints: offset the centre line into
        parallel passes and sample them uniformly. Returns (waypoints, spacing)
        or None. Full-automatic samples at the photo spacing; semi-automatic at
        the speed x interval spacing. Terrain follow is applied the same way."""
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return None
        full = self._mission_type() == 'full'
        if full:
            densify = self._full_auto_spacing()
            shot_spacing_m = densify or 0.5
        else:
            densify = None
            shot_spacing_m = max(
                self.speedSpin.value() * self.photoIntervalSpin.value(), 0.5
            )
        try:
            waypoints, shot_spacing_m = generate_corridor_route(
                line_geom=self._survey_line,
                line_crs=self._survey_line_crs,
                altitude_m=self.altitudeSpin.value(),
                shot_spacing_m=shot_spacing_m,
                side_overlap=self.sideOverlapSpin.value() / 100.0,
                buffer_m=self.bufferSpin.value(),
                drone_specs=self._selected_drone().grid_specs(),
                densify_spacing=densify,
            )
        except ValueError as exc:
            QMessageBox.warning(self, 'Cannot Generate Corridor', str(exc))
            return None
        waypoints, self._gen_elevations = self._apply_terrain(self._flown_order(waypoints))
        return waypoints, shot_spacing_m

    def _flown_order(self, waypoints):
        """A route planned outside the engine, in the order it is flown:
        backwards with Reverse route on, as flypath.io reverses it. Terrain
        follow comes after, so heights are measured from the new start."""
        return waypoints[::-1] if self.reverseRouteCheck.isChecked() else waypoints

    def _corridor_shot_spacing(self):
        """Along-track photo/interval spacing for the current corridor mode."""
        if self._mission_type() == 'full':
            return self._full_auto_spacing() or 0.5
        return max(self.speedSpin.value() * self.photoIntervalSpin.value(), 0.5)

    @staticmethod
    def _run_length(verts, a, b):
        """Planar length of the vertex run verts[a..b] (a proxy for 'longest')."""
        return sum(math.hypot(verts[i + 1].x() - verts[i].x(),
                              verts[i + 1].y() - verts[i].y())
                   for i in range(a, b))

    def _mid_vertex(self, verts, a, b):
        """Interior vertex index of run verts[a..b] nearest its half-length point."""
        seg = [math.hypot(verts[i + 1].x() - verts[i].x(),
                          verts[i + 1].y() - verts[i].y()) for i in range(a, b)]
        total = sum(seg)
        if total <= 0:
            return a + 1
        half, acc, best, best_d = total / 2.0, 0.0, None, None
        for i in range(a, b):
            acc += seg[i - a]
            cand = i + 1
            if a < cand < b and (best_d is None or abs(acc - half) < best_d):
                best_d, best = abs(acc - half), cand
        return best if best is not None else a + 1

    def _corridor_groups(self):
        """Contiguous line stretches (mission groups) as (part_idx, start, end)
        vertex runs, from the manual breaks and part boundaries, then auto-split
        by length at vertices to reach the Min Flights minimum."""
        parts = self._corridor_line_parts()
        groups = []
        for pi, verts in enumerate(parts):
            if len(verts) < 2:
                continue
            cuts = sorted(v for (p, v) in self._corridor_breaks
                          if p == pi and 0 < v < len(verts) - 1)
            bounds = [0] + cuts + [len(verts) - 1]
            for a, b in zip(bounds, bounds[1:]):
                groups.append((pi, a, b))
        # Auto-split the longest group at a vertex until we reach Min Flights.
        target = self.splitSpin.value()
        while len(groups) < target:
            splittable = [g for g in groups if g[2] - g[1] >= 2]
            if not splittable:
                break
            pi, a, b = max(splittable,
                           key=lambda g: self._run_length(parts[g[0]], g[1], g[2]))
            mid = self._mid_vertex(parts[pi], a, b)
            if not (a < mid < b):
                break
            groups.remove((pi, a, b))
            groups += [(pi, a, mid), (pi, mid, b)]
        groups.sort()
        return parts, groups

    def _corridor_line_missions(self):
        """Corridor missions grouped by line: manual breaks + an automatic split
        by length to reach Min Flights, and each stretch further split by the Max
        Waypoints cap. Returns [(waypoints, flight_heights, ground_elevs), ...]
        rebased per mission, or [] when nothing can be generated."""
        parts, groups = self._corridor_groups()
        if not groups:
            return []
        drone = self.droneModelCombo.currentText()
        if not registry.has(drone):
            return []
        full = self._mission_type() == 'full'
        densify = self._full_auto_spacing() if full else None
        shot = self._corridor_shot_spacing()
        altitude = self.altitudeSpin.value()
        specs = self._selected_drone().grid_specs()
        side = self.sideOverlapSpin.value() / 100.0
        buf = self.bufferSpin.value()
        maxwp = self.maxWaypointsSpin.value()
        # "One takeoff for all splits": reference every stretch to the corridor's
        # first waypoint elevation, so all flights hold the same height above
        # ground from a single takeoff. Off, each mission rebases to its own start.
        same_takeoff = self.sameTakeoffCheck.isChecked()
        shared_base = None
        out = []
        # Reverse route flies the whole corridor backwards: the last stretch
        # first, each one backwards.
        for (pi, a, b) in self._flown_order(groups):
            sub = QgsGeometry.fromPolylineXY(parts[pi][a:b + 1])
            try:
                wps, _ = generate_corridor_route(
                    line_geom=sub, line_crs=self._survey_line_crs,
                    altitude_m=altitude, shot_spacing_m=shot, side_overlap=side,
                    buffer_m=buf, drone_specs=specs, densify_spacing=densify)
            except ValueError:
                continue
            wps, elevs = self._apply_terrain(self._flown_order(wps))
            if same_takeoff and shared_base is None and elevs and len(elevs) == len(wps):
                shared_base = elevs[0]      # the corridor's first waypoint ground
            # Max Waypoints still applies: split this stretch's route by count so
            # no mission exceeds the DJI cap (this is the 'by waypoints' split
            # happening alongside the 'by line' split).
            out.extend(self._split_stretch(
                wps, elevs, maxwp, altitude,
                base=shared_base if same_takeoff else None))
        return out

    def _split_stretch(self, waypoints, elevations, maxwp, altitude, base=None):
        """Split one stretch's route into missions of at most `maxwp` waypoints,
        returning [(waypoints, flight_heights, ground_elevs), ...]. `base` is the
        shared takeoff ground elevation; None rebases each mission to its own
        first waypoint."""
        if elevations and len(elevations) == len(waypoints):
            triples = [(lon, lat, e)
                       for (lon, lat), e in zip(waypoints, elevations)]
            out = []
            for part in split_by_waypoint_count(triples, 1, maxwp):
                pw = [(lon, lat) for lon, lat, _ in part]
                pe = [e for _, _, e in part]
                out.append((pw, heights_above_takeoff(pe, altitude, base=base), pe))
            return out
        return [(p, None, None)
                for p in split_by_waypoint_count(waypoints, 1, maxwp)]

    def _corridor_missions_with_heights(self):
        """Mission tuples for the current corridor (always grouped by line)."""
        return self._corridor_line_missions()
