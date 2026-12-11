"""Native WinForms file drag for a real generated TubeNest ZZX.

A pywebview JS API callback is not the native mouse event source. The main
WinForms form *is* an OLE STA control, so start Control.DoDragDrop there with
DataFormats.FileDrop instead of replaying an HTML5 drag through Chromium.

This module never generates, edits, renames, deletes or imports ZZX files.
"""
from __future__ import annotations

import ctypes
import os

from nested_zzx_files import checked_export_path
from zzx_drag_trace import trace


def mouse_left_down():
    """Read real Windows button state, independent of browser event state."""
    user = ctypes.WinDLL("user32")
    key = user.GetAsyncKeyState
    key.argtypes = [ctypes.c_int]
    key.restype = ctypes.c_int16
    raw_state = int(key(0x01))
    down = bool(raw_state & 0x8000)
    trace("NATIVE.mouse", rawState=raw_state, leftDown=down)
    return down


def drag_zzx_via_winforms(path, output_dir, rod_id, native_control):
    """Offer the ZZX as a genuine CF_HDROP file from native WinForms UI STA.

    Must be called through Control.Invoke on the control's owning UI thread,
    while the left mouse button is held. Returns an explicit cancelled reason
    so JavaScript can distinguish a rejected drop from a late bridge call.
    """
    trace("NATIVE.enter", path=str(path), rodId=rod_id,
          controlType=type(native_control).__name__)
    trace("NATIVE.validate_path.before")
    source = checked_export_path(path, output_dir, rod_id)
    trace("NATIVE.validate_path.after", source=str(source))
    if not source.is_file():
        raise FileNotFoundError(f"ZZX non disponibile: {source}")
    if os.name != "nt":
        raise RuntimeError("Il trascinamento nativo richiede Windows.")
    if native_control is None or not hasattr(native_control, "DoDragDrop"):
        raise RuntimeError("Il controllo WinForms non è disponibile.")
    trace("NATIVE.control", invokeRequired=bool(native_control.InvokeRequired),
          hasDoDragDrop=hasattr(native_control, "DoDragDrop"))
    if native_control.InvokeRequired:
        raise RuntimeError(
            "Trascinamento non avviato: necessario il thread grafico WinForms STA."
        )

    if not mouse_left_down():
        trace("NATIVE.abort", reason="mouse_released_before_start")
        return {
            "status": "cancelled",
            "reason": "mouse_released_before_start",
            "dropped": False,
            "path": str(source),
            "backend": "winforms_filedrop",
        }

    # pythonnet is already loaded by pywebview's WinForms backend.
    trace("NATIVE.dotnet_import.before")
    from System import Array, String
    from System.Windows.Forms import DataObject, DataFormats, DragDropEffects

    trace("NATIVE.dotnet_import.after")
    filenames = Array[String]([str(source)])
    data = DataObject()
    # FileDrop is equivalent to CF_HDROP. Set as a managed string[] so
    # receiving applications can request the actual filesystem path.
    data.SetData(DataFormats.FileDrop, True, filenames)
    present = bool(data.GetDataPresent(DataFormats.FileDrop))
    trace("NATIVE.filedrop", present=present, filename=str(source))
    if not present:
        raise RuntimeError("WinForms non ha creato un formato FileDrop valido.")

    # Release any mouse capture held by the WinForms host; DoDragDrop owns
    # pointer feedback and tracks mouse release for the duration of the drag.
    user = ctypes.WinDLL("user32")
    user.ReleaseCapture.argtypes = []
    user.ReleaseCapture.restype = ctypes.c_int
    release_result = user.ReleaseCapture()
    trace("NATIVE.capture_released", returned=release_result)
    trace("NATIVE.DoDragDrop.start", allowedEffect="Copy")
    result = native_control.DoDragDrop(data, DragDropEffects.Copy)
    trace("NATIVE.DoDragDrop.end", effect=int(result))
    dropped = bool(int(result) & int(DragDropEffects.Copy))
    trace("NATIVE.finished", dropped=dropped, effect=int(result))
    return {
        "status": "success" if dropped else "cancelled",
        "reason": None if dropped else "drop_rejected_or_cancelled",
        "dropped": dropped,
        "path": str(source),
        "backend": "winforms_filedrop",
        "effect": int(result),
    }
