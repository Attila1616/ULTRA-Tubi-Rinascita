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


# Windows native file-drag logic adapted from the working
# ULTRA-Lamiere/dev lxd_drag.py (read-only reference).
# Both apps expose the real Shell IDataObject with CF_HDROP.
from contextlib import contextmanager
from uuid import UUID


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8),
    ]


IID_IShellItem = GUID.from_buffer_copy(
    UUID("43826d1e-e718-42ee-bc55-a1e261c37bfe").bytes_le
)
BHID_DataObject = GUID.from_buffer_copy(
    UUID("b8c0bd9f-ed24-455c-83e6-d5390c4fe8c4").bytes_le
)
IID_IDataObject = GUID.from_buffer_copy(
    UUID("0000010e-0000-0000-c000-000000000046").bytes_le
)


class FORMATETC(ctypes.Structure):
    _fields_ = [
        ("cfFormat", ctypes.c_uint16),
        ("ptd", ctypes.c_void_p),
        ("dwAspect", ctypes.c_uint32),
        ("lindex", ctypes.c_int32),
        ("tymed", ctypes.c_uint32),
    ]


CF_HDROP = 15
DVASPECT_CONTENT = 1
TYMED_HGLOBAL = 1
DROPEFFECT_COPY = 1
DRAGDROP_S_DROP = 0x00040100
DRAGDROP_S_CANCEL = 0x00040101


class _OleApartmentModeError(OSError):
    """The pywebview bridge thread was previously initialized as MTA."""


def _check_hresult(hr, operation):
    if hr < 0:
        code = hr & 0xFFFFFFFF
        if code == 0x80010106 and operation == "OleInitialize":
            raise _OleApartmentModeError(
                "Il thread pywebview è COM MTA (RPC_E_CHANGED_MODE)."
            )
        raise OSError(f"{operation}: HRESULT 0x{code:08X}")


def _com_method(pointer, slot, result_type, *argument_types):
    vtable = ctypes.cast(
        pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
    ).contents
    return ctypes.WINFUNCTYPE(
        result_type, ctypes.c_void_p, *argument_types
    )(vtable[slot])


def _com_release(pointer):
    if pointer.value:
        _com_method(pointer, 2, ctypes.c_uint32)(pointer)


@contextmanager
def shell_zzx_file_data(path):
    """Create the same Explorer-compatible data object used by ULTRA-Lamiere.

    IShellItem::BindToHandler(BHID_DataObject) is used instead of the former
    SHCreateDataObject + ILCreateFromPathW construction. QueryGetData(CF_HDROP)
    validates that TubePro/TubesT will be offered an actual filesystem file.
    """
    if os.name != "nt":
        raise RuntimeError("Il trascinamento ZZX nativo richiede Windows.")
    path = Path(path)
    if not path.is_file() or path.suffix.casefold() != ".zzx":
        raise FileNotFoundError(f"ZZX non disponibile: {path}")
    shell = ctypes.WinDLL("shell32")
    ole = ctypes.WinDLL("ole32")
    initialize = ole.OleInitialize
    initialize.argtypes = [ctypes.c_void_p]
    initialize.restype = ctypes.c_int32
    uninitialize = ole.OleUninitialize
    uninitialize.argtypes = []
    uninitialize.restype = None
    _check_hresult(initialize(None), "OleInitialize")
    item, data = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        create = shell.SHCreateItemFromParsingName
        create.argtypes = [
            ctypes.c_wchar_p, ctypes.c_void_p,
            ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p),
        ]
        create.restype = ctypes.c_int32
        _check_hresult(
            create(
                str(path.absolute()), None,
                ctypes.byref(IID_IShellItem), ctypes.byref(item),
            ), "SHCreateItemFromParsingName",
        )
        if not item.value:
            raise OSError("IShellItem non disponibile per lo ZZX.")
        bind = _com_method(
            item, 3, ctypes.c_int32, ctypes.c_void_p,
            ctypes.POINTER(GUID), ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        _check_hresult(
            bind(
                item, None, ctypes.byref(BHID_DataObject),
                ctypes.byref(IID_IDataObject), ctypes.byref(data),
            ), "IShellItem.BindToHandler",
        )
        if not data.value:
            raise OSError("IDataObject non disponibile per lo ZZX.")
        fmt = FORMATETC(
            CF_HDROP, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL,
        )
        query = _com_method(
            data, 5, ctypes.c_int32, ctypes.POINTER(FORMATETC),
        )
        _check_hresult(
            query(data, ctypes.byref(fmt)),
            "IDataObject.QueryGetData (CF_HDROP)",
        )
        yield shell, data
    finally:
        try:
            _com_release(data)
            _com_release(item)
        finally:
            uninitialize()


def _drag_zzx_on_current_thread(path):
    """Run the Shell drag synchronously while the left button is depressed."""
    with shell_zzx_file_data(path) as (shell, data):
        user = ctypes.WinDLL("user32")
        user.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user.GetAsyncKeyState.restype = ctypes.c_int16
        if not user.GetAsyncKeyState(1) & 0x8000:
            # Browser/API scheduling can outlive a short mouse gesture.
            # No popup: a released mouse just cancels the attempted drag.
            return {
                "status": "cancelled",
                "dropped": False,
                "reason": "left_mouse_released",
                "path": str(path),
            }
        user.ReleaseCapture.argtypes = []
        user.ReleaseCapture.restype = ctypes.c_int
        user.ReleaseCapture()

        drag = shell.SHDoDragDrop
        drag.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
        ]
        drag.restype = ctypes.c_int32
        effect = ctypes.c_uint32(0)
        # Standard Shell IDropSource + DROPEFFECT_COPY: never move the ZZX.
        hr = drag(None, data, None, DROPEFFECT_COPY, ctypes.byref(effect))
        _check_hresult(hr, "SHDoDragDrop")
        if hr == DRAGDROP_S_DROP and effect.value & DROPEFFECT_COPY:
            return {"status": "success", "dropped": True, "path": str(path)}
        return {
            "status": "cancelled",
            "dropped": False,
            "reason": "drop_rejected" if hr == DRAGDROP_S_DROP else "cancelled",
            "path": str(path),
        }


def drag_generated_zzx(path, output_dir, rod_id):
    """Drop the real exported file into the cutting program.

    The webview API's callback is not the Tk UI thread used by ULTRA-Lamiere.
    If already COM MTA, create a fresh STA worker, with *all* COM pointers
    created and consumed there (no cross-apartment pointer use).
    """
    file_path = checked_export_path(path, output_dir, rod_id)
    if not file_path.is_file():
        raise FileNotFoundError(f"File ZZX non trovato: {file_path}")
    if os.name != "nt":
        raise OSError("Il trascinamento file nativo è disponibile solo su Windows.")
    try:
        return _drag_zzx_on_current_thread(file_path)
    except _OleApartmentModeError:
        import threading
        result = {}

        def worker():
            try:
                result["value"] = _drag_zzx_on_current_thread(file_path)
            except Exception as exc:
                result["error"] = exc

        sta_thread = threading.Thread(
            target=worker, name="tubenest-zzx-shell-sta", daemon=True,
        )
        sta_thread.start()
        sta_thread.join()
        if "error" in result:
            raise result["error"]
        return result["value"]
