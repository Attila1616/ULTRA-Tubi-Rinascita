"""Safe, rod-bound lifecycle operations for generated nested ZZX files.

Generated files are associated with one locked rod. Only files within the
configured output directory (or its immediate Fatto child) are accessible.
No arbitrary paths supplied by the UI are ever overwritten or moved.
"""
from __future__ import annotations

import ctypes
import os
import re
import threading
from pathlib import Path


def _safe_rod_id(rod_id):
    safe = re.sub(r"[^A-Za-z0-9._+-]+", "_", str(rod_id or "")).strip("._")
    if not safe or len(safe) > 160:
        raise ValueError("ID verga non valido.")
    return safe


def checked_export_path(path, output_dir, rod_id, *, allow_fatto=False):
    """Require a generated ZZX for the specific rod inside the configured dir."""
    if not output_dir or not path:
        raise ValueError("Percorso ZZX annidato o cartella export non impostato.")
    output = Path(output_dir).resolve()
    resolved = Path(path).resolve()
    allowed_parents = [output]
    if allow_fatto:
        allowed_parents.append((output / "Fatto").resolve())
    if os.path.normcase(str(resolved.parent)) not in {
        os.path.normcase(str(parent)) for parent in allowed_parents
    }:
        raise ValueError("Il file ZZX non appartiene alla cartella di export configurata.")
    if resolved.suffix.casefold() != ".zzx":
        raise ValueError("Il file non è ZZX.")
    safe_rod = _safe_rod_id(rod_id).casefold()
    name = resolved.stem.casefold()
    if not name.startswith("nested_") or f"_{safe_rod}_" not in name:
        raise ValueError("Questo ZZX non appartiene alla verga indicata.")
    return resolved


def archive_generated_zzx(path, output_dir, rod_id):
    """Move a generated ZZX into Fatto when its locked rod is complete.

    Never overwrite a distinct archived file. Return the final archived path;
    repeated calls after a crash/restart are idempotent.
    """
    source = checked_export_path(path, output_dir, rod_id, allow_fatto=True)
    done_dir = (Path(output_dir).resolve() / "Fatto")
    if not source.is_file():
        # A previous archive may have succeeded immediately before TubeNest
        # closed, before the updated path reached state.json. Recover that
        # precise generated filename rather than losing the association.
        recovered = done_dir / source.name
        if (
            source.parent == Path(output_dir).resolve()
            and recovered.is_file()
            and checked_export_path(
                recovered, output_dir, rod_id, allow_fatto=True
            )
        ):
            return str(recovered)
        raise FileNotFoundError(f"ZZX annidato non trovato: {source}")
    if os.path.normcase(str(source.parent)) == os.path.normcase(str(done_dir.resolve())):
        return str(source)
    done_dir.mkdir(parents=True, exist_ok=True)
    destination = done_dir / source.name
    if destination.exists():
        stem, suffix = source.stem, source.suffix
        counter = 2
        while (done_dir / f"{stem}_{counter}{suffix}").exists():
            counter += 1
        destination = done_dir / f"{stem}_{counter}{suffix}"
    # A same-volume move preserves the original generated ZZX bytes.
    source.rename(destination)
    return str(destination)


# Dragging an exported file must use *native* Shell/OLE data (CF_HDROP etc).
# HTML5 drag text / URI data is not recognized as a Windows file by TubePro.
class _OleApartmentModeError(OSError):
    """The pywebview callback thread is already in COM MTA mode."""


def drag_generated_zzx(path, output_dir, rod_id):
    """Start an Explorer-compatible ZZX file drag.

    The webview API may run on an MTA COM thread. Normally drag executes
    directly on the callback thread; if that thread cannot enter OLE STA,
    retry the whole Shell operation on a fresh STA thread. Never transfer
    COM pointers between threads.
    """
    file_path = checked_export_path(path, output_dir, rod_id)
    if not file_path.is_file():
        raise FileNotFoundError(f"File ZZX non trovato: {file_path}")
    if os.name != "nt":
        raise OSError("Il trascinamento file nativo è disponibile solo su Windows.")
    try:
        return _drag_generated_zzx_on_current_thread(file_path)
    except _OleApartmentModeError:
        outcome = {}

        def sta_worker():
            try:
                outcome["result"] = _drag_generated_zzx_on_current_thread(file_path)
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(
            target=sta_worker, name="tubenest-zzx-ole-sta", daemon=True,
        )
        worker.start()
        worker.join()
        if "error" in outcome:
            raise outcome["error"]
        return outcome["result"]


def _drag_generated_zzx_on_current_thread(file_path):
    # Use Shell's own IDataObject and default IDropSource: other applications
    # receive the same file transfer formats as from Windows Explorer.
    # OLE file drag requires OleInitialize on the *calling thread*.
    # pythoncom.CoInitialize alone is insufficient for OLE drag/drop.
    class GUID(ctypes.Structure):
        _fields_ = [
            ("data1", ctypes.c_uint32),
            ("data2", ctypes.c_uint16),
            ("data3", ctypes.c_uint16),
            ("data4", ctypes.c_ubyte * 8),
        ]

    iid = GUID(
        0x0000010E, 0, 0, (ctypes.c_ubyte * 8)(
            0xC0, 0, 0, 0, 0, 0, 0, 0x46
        ),
    )
    shell = ctypes.windll.shell32
    ole = ctypes.windll.ole32
    shell.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
    shell.ILCreateFromPathW.restype = ctypes.c_void_p
    shell.ILFindLastID.argtypes = [ctypes.c_void_p]
    shell.ILFindLastID.restype = ctypes.c_void_p
    shell.SHCreateDataObject.argtypes = [
        ctypes.c_void_p, ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    shell.SHCreateDataObject.restype = ctypes.c_long
    shell.SHDoDragDrop.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
    ]
    shell.SHDoDragDrop.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    ole.OleInitialize.argtypes = [ctypes.c_void_p]
    ole.OleInitialize.restype = ctypes.c_long
    ole.OleUninitialize.argtypes = []
    ole.OleUninitialize.restype = None

    # Must be STA + OLE initialized, not just CoInitialize. This corrects
    # 0x800401F0 (CO_E_NOTINITIALIZED) returned by SHDoDragDrop.
    init_status = ole.OleInitialize(None)
    if init_status < 0:
        code = init_status & 0xFFFFFFFF
        if code == 0x80010106:
            raise _OleApartmentModeError(
                "Trascinamento Windows: thread COM MTA non compatibile con OLE STA "
                "(RPC_E_CHANGED_MODE)."
            )
        raise OSError(
            f"Inizializzazione OLE fallita (HRESULT 0x{code:08X})."
        )
    parent_id = child_id = None
    data = ctypes.c_void_p()
    try:
        parent_id = shell.ILCreateFromPathW(str(file_path.parent))
        child_id = shell.ILCreateFromPathW(str(file_path))
        if not parent_id or not child_id:
            raise OSError("Windows Shell non riesce a identificare il file ZZX.")
        relative_id = shell.ILFindLastID(child_id)
        if not relative_id:
            raise OSError("Windows Shell non ha trovato l'elemento da trascinare.")
        items = (ctypes.c_void_p * 1)(relative_id)
        hr = shell.SHCreateDataObject(
            parent_id, 1, items, None, ctypes.byref(iid),
            ctypes.byref(data),
        )
        if hr < 0 or not data.value:
            raise OSError(
                f"Impossibile creare il file drag Windows (HRESULT 0x{hr & 0xFFFFFFFF:08X})."
            )
        effect = ctypes.c_ulong(0)
        # DROPEFFECT_COPY only: the drop must never move/delete our ZZX.
        status = shell.SHDoDragDrop(
            None, data, None, 1, ctypes.byref(effect),
        )
        if status < 0:
            raise OSError(
                f"Trascinamento Windows non riuscito (HRESULT 0x{status & 0xFFFFFFFF:08X})."
            )
        # DRAGDROP_S_CANCEL is a normal cancellation (Escape / mouse release
        # without a target), not an error and not a successful import.
        if (status & 0xFFFFFFFF) == 0x00040101:
            return {"status": "cancelled", "dropped": False, "path": str(file_path)}
        return {
            "status": "success",
            "dropped": bool(effect.value & 1),
            "path": str(file_path),
        }
    finally:
        if data.value:
            # Release the IDataObject COM reference directly via IUnknown vtable.
            ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))
            vtable = ctypes.cast(ptr[0], ctypes.POINTER(ctypes.c_void_p))
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
            release(data)
        if child_id:
            ole.CoTaskMemFree(child_id)
        if parent_id:
            ole.CoTaskMemFree(parent_id)
        ole.OleUninitialize()
