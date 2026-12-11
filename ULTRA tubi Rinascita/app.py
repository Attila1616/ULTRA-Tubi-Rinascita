import webview
import backend_logic as logic
import os
import math
import multiprocessing
import re
import subprocess
import traceback
import threading

def _pick_windows_explorer_folder(initial_directory=None):
    """Use the normal Windows Explorer-style file dialog as a folder picker.

    pywebview.FOLDER_DIALOG uses the compact tree-only shell browser on the
    Windows setup used in production. OpenFileDialog provides the familiar
    Explorer navigation pane (including Network/UNC locations). A dummy file
    name lets the current directory itself be accepted as the selected folder.
    """
    if os.name != "nt":
        return None

    powershell = r"""
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Title = 'Seleziona cartella'
$dialog.ValidateNames = $false
$dialog.CheckFileExists = $false
$dialog.CheckPathExists = $true
$dialog.Multiselect = $false
$dialog.FileName = 'Seleziona questa cartella'
$dialog.Filter = 'Cartella|*.folder'

$initial = $env:ULTRA_FOLDER_PICKER_INITIAL
if ($initial -and [System.IO.Directory]::Exists($initial)) {
    $dialog.InitialDirectory = $initial
}

$result = $dialog.ShowDialog()
if ($result -eq [System.Windows.Forms.DialogResult]::OK) {
    $folder = [System.IO.Path]::GetDirectoryName($dialog.FileName)
    if ($folder) {
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        Write-Output $folder
    }
}
"""

    environment = os.environ.copy()
    if initial_directory:
        environment["ULTRA_FOLDER_PICKER_INITIAL"] = str(
            initial_directory
        )

    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-STA",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                powershell,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            creationflags=getattr(
                subprocess,
                "CREATE_NO_WINDOW",
                0,
            ),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        traceback.print_exc()
        return None

    if completed.returncode != 0:
        print(
            "[FolderPicker] Windows Explorer picker failed: "
            + str(completed.stderr or "").strip()
        )
        return None

    lines = [
        line.strip()
        for line in str(completed.stdout or "").splitlines()
        if line.strip()
    ]
    if not lines:
        return ""

    selected = lines[-1]
    if os.path.isdir(selected):
        return selected

    # UNC paths may occasionally be returned before Python can immediately
    # query them (temporary network latency). Preserve the explicit user
    # selection rather than silently discarding it.
    if selected.startswith(r"\\"):
        return selected
    return selected


def _pick_folder(initial_directory=None):
    selected = _pick_windows_explorer_folder(
        initial_directory
    )
    if selected is not None:
        return selected

    result = window.create_file_dialog(
        webview.FOLDER_DIALOG,
    )
    if not result:
        return ""

    if isinstance(result, str):
        return result
    return str(result[0]) if result else ""


class Api:
    def __init__(self):
        print("--- API INITIALIZING ---")
        self.config = logic.load_config() or {}
        print(f"DEBUG: Loaded config file content: {self.config}")
        self.da_fare_path = self.config.get('da_fare_path', None)
        print(f"DEBUG: Extracted DA FARE path: {self.da_fare_path}")
        self.last_scan_data = []
        # A shared path index is reused by startup's ZZX / IGS / validation
        # screens. It is rebuilt on every explicit tube-data refresh.
        self._startup_work_index = None
        self._startup_work_root = None
        self.piece_id_to_path_map = {}
        self.history_id_to_path_map = {}
        self._inventory_request_stop = threading.Event()
        self._inventory_request_thread = threading.Thread(
            target=self._inventory_request_loop,
            name="inventory-request-watcher",
            daemon=True,
        )
        self._inventory_request_thread.start()

    def _inventory_request_loop(self):
        while not self._inventory_request_stop.is_set():
            try:
                config = logic.load_config(silent=True) or {}
                logic.process_inventory_export_request(
                    config,
                    config.get("da_fare_path") or self.da_fare_path,
                )
            except Exception:
                print("--- PYTHON ERROR in inventory request watcher ---")
                traceback.print_exc()
            self._inventory_request_stop.wait(2.0)

    def shutdown(self, *args):
        self._inventory_request_stop.set()

    def get_initial_data(self):
        self.config = logic.load_config() or {}
        self.da_fare_path = self.config.get('da_fare_path', None)
        return {'da_fare_path': self.da_fare_path}

    def get_config_settings(self):
        self.config = logic.load_config() or {}
        self.config.setdefault("nesting_gap_mm", 2.0)
        self.config.setdefault("nesting_rod_tolerance_mm", 1.0)
        self.config.setdefault("nesting_tail_reserve_max_length_mm", 5000.0)
        self.config["nesting_algorithm"] = "current"
        self.config.setdefault("nesting_rotation_visualization_enabled", False)
        self.config.setdefault("nesting_debug_enabled", True)
        self.config.setdefault("igs_hide_quantity_mismatch_warnings", False)
        self.config.setdefault("nested_text_marking_enabled", False)
        self.config.setdefault("nested_text_marking_height_mm", 5.0)
        self.config.setdefault("nested_text_marking_min_height_mm", 2.0)
        self.config.setdefault("nested_round_text_head_motion_enabled", True)
        round_tip_mode = str(
            self.config.get("nested_round_tip_marking_mode") or ""
        ).strip().lower()
        if round_tip_mode not in {"short", "long", "both", "none"}:
            round_tip_mode = (
                "short"
                if self.config.get("nested_round_tip_marking_enabled", True)
                else "none"
            )
        self.config["nested_round_tip_marking_mode"] = round_tip_mode
        self.config["nested_round_tip_marking_enabled"] = round_tip_mode != "none"
        self.config.setdefault("nested_round_tip_marking_length_mm", 20.0)
        return {"status": "success", "config": self.config}

    def save_config_settings(self, payload):
        payload = payload or {}
        updated = dict(logic.load_config() or {})
        # BMP conversion is now owned by ULTRA Lamiere.
        path_keys = (
            "da_fare_path",
            "inventory_xlsx_path",
            "database_tubi_dir",
            "codici_tubi_path",
            "docx_output_dir",
            "summary_txt_output_dir",
            "summary_docx_output_dir",
            "tt_docx_output_dir",
            "adhoc_docx_output_dir",
            "codes_docx_output_dir",
            "inventory_xlsx_output_dir",
            "order_txt_output_dir",
            "nested_zzx_output_dir",
            "inventory_request_folder",
        )
        for key in path_keys:
            updated[key] = str(payload.get(key) or "").strip()

        try:
            updated["nesting_gap_mm"] = max(0.0, float(payload.get("nesting_gap_mm", 2.0)))
        except (TypeError, ValueError):
            updated["nesting_gap_mm"] = 2.0

        try:
            tolerance = float(payload.get("nesting_rod_tolerance_mm", 1.0))
            updated["nesting_rod_tolerance_mm"] = (
                max(0.0, min(50.0, tolerance))
                if math.isfinite(tolerance) else 1.0
            )
        except (TypeError, ValueError):
            updated["nesting_rod_tolerance_mm"] = 1.0

        try:
            threshold = float(payload.get(
                "nesting_tail_reserve_max_length_mm", 5000.0
            ))
            updated["nesting_tail_reserve_max_length_mm"] = (
                max(0.0, min(6000.0, threshold))
                if math.isfinite(threshold) else 5000.0
            )
        except (TypeError, ValueError):
            updated["nesting_tail_reserve_max_length_mm"] = 5000.0

        updated["nesting_algorithm"] = "current"
        updated["nesting_rotation_visualization_enabled"] = bool(
            payload.get(
                "nesting_rotation_visualization_enabled",
                updated.get(
                    "nesting_rotation_visualization_enabled",
                    False,
                ),
            )
        )

        updated["inventory_request_enabled"] = bool(payload.get("inventory_request_enabled"))
        updated["nested_text_marking_enabled"] = bool(
            payload.get(
                "nested_text_marking_enabled",
                updated.get("nested_text_marking_enabled", False),
            )
        )
        try:
            height = float(payload.get("nested_text_marking_min_height_mm",
                                       updated.get("nested_text_marking_min_height_mm", 2.0)))
            updated["nested_text_marking_min_height_mm"] = (
                max(0.5, min(10.0, height)) if math.isfinite(height) else 2.0
            )
        except (ValueError, TypeError):
            updated["nested_text_marking_min_height_mm"] = 2.0
        updated["nested_round_text_head_motion_enabled"] = bool(
            payload.get(
                "nested_round_text_head_motion_enabled",
                updated.get("nested_round_text_head_motion_enabled", True),
            )
        )
        try:
            updated["nested_text_marking_height_mm"] = min(
                10.0,
                max(
                    1.0,
                    float(
                        payload.get(
                            "nested_text_marking_height_mm",
                            updated.get("nested_text_marking_height_mm", 5.0),
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            updated["nested_text_marking_height_mm"] = 5.0

        round_tip_mode = str(
            payload.get(
                "nested_round_tip_marking_mode",
                updated.get("nested_round_tip_marking_mode", ""),
            )
            or ""
        ).strip().lower()
        if round_tip_mode not in {"short", "long", "both", "none"}:
            round_tip_mode = (
                "short"
                if payload.get(
                    "nested_round_tip_marking_enabled",
                    updated.get("nested_round_tip_marking_enabled", True),
                )
                else "none"
            )
        updated["nested_round_tip_marking_mode"] = round_tip_mode
        updated["nested_round_tip_marking_enabled"] = round_tip_mode != "none"
        try:
            updated["nested_round_tip_marking_length_mm"] = min(
                100.0,
                max(
                    1.0,
                    float(
                        payload.get(
                            "nested_round_tip_marking_length_mm",
                            updated.get(
                                "nested_round_tip_marking_length_mm",
                                20.0,
                            ),
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            updated["nested_round_tip_marking_length_mm"] = 20.0

        updated["nesting_debug_enabled"] = bool(
            payload.get("nesting_debug_enabled", updated.get("nesting_debug_enabled", True))
        )
        updated["igs_hide_quantity_mismatch_warnings"] = bool(
            payload.get(
                "igs_hide_quantity_mismatch_warnings",
                updated.get("igs_hide_quantity_mismatch_warnings", False),
            )
        )
        updated["order_include_low_priority"] = bool(
            payload.get("order_include_low_priority", updated.get("order_include_low_priority", True))
        )
        updated.pop("inventory_request_include_missing_codes", None)
        for key, default in (
            ("order_priority_low_quantity", 1),
            ("order_priority_medium_quantity", 3),
            ("order_priority_high_quantity", 5),
        ):
            try:
                updated[key] = max(0, int(payload.get(key, default)))
            except (TypeError, ValueError):
                updated[key] = default
        for key, fallback in (
            ("lock_unlocked_color", "#dc3545"),
            ("lock_locked_color", "#198754"),
        ):
            value = str(payload.get(key) or fallback).strip()
            updated[key] = value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else fallback

        ignored = []
        ignored_seen = set()
        for value in payload.get("ignore_folders", []):
            name = str(value or "").strip()
            normalized = name.lower()
            if name and normalized not in ignored_seen:
                ignored.append(name)
                ignored_seen.add(normalized)
        updated["ignore_folders"] = ignored

        response = logic.save_config(updated)
        if response.get("status") == "success":
            self.config = updated
            self.da_fare_path = updated.get("da_fare_path") or None
            request_folder = updated.get("inventory_request_folder")
            if request_folder:
                logic.initialize_inventory_request_folder(request_folder)
            return {
                "status": "success",
                "config": updated,
            }
        return response

    def pick_settings_folder(self):
        current = (
            self.config.get("da_fare_path")
            if isinstance(self.config, dict)
            else None
        )
        path = _pick_folder(current)
        if path:
            return {"status": "success", "path": path}
        return {"status": "cancelled"}

    def initialize_inventory_request_folder(self, folder_path):
        try:
            return logic.initialize_inventory_request_folder(folder_path)
        except Exception:
            traceback.print_exc()
            return {"status": "error", "message": "Impossibile inizializzare la cartella condivisa."}

    def pick_inventory_excel_file(self):
        try:
            result = window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("File Excel (*.xlsx;*.xlsm)", "Tutti i file (*.*)"),
            )
        except TypeError:
            result = window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False)
        if result:
            return {"status": "success", "path": result[0]}
        return {"status": "cancelled"}

    def pick_code_catalog_file(self):
        try:
            result = window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("File JSON (*.json)", "Tutti i file (*.*)"),
            )
        except TypeError:
            result = window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False)
        if result:
            return {"status": "success", "path": result[0]}
        return {"status": "cancelled"}

    def pick_igs_files(self):
        try:
            result = window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=True,
                file_types=(
                    "File IGES (*.igs;*.iges)",
                    "Tutti i file (*.*)",
                ),
            )
        except TypeError:
            result = window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=True,
            )

        if not result:
            return {
                "status": "cancelled",
                "paths": [],
            }

        if isinstance(result, str):
            paths = [result]
        else:
            paths = [
                str(path)
                for path in result
                if path
            ]

        paths = [
            path
            for path in paths
            if os.path.splitext(path)[1].lower()
            in {".igs", ".iges"}
        ]

        if not paths:
            return {
                "status": "error",
                "paths": [],
                "message": "Nessun file IGS/IGES valido selezionato.",
            }

        return {
            "status": "success",
            "paths": paths,
            # Keep the old single-path field for compatibility.
            "path": paths[0],
        }

    def pick_igs_folder(self):
        path = _pick_folder(
            self.config.get("da_fare_path")
            if isinstance(self.config, dict)
            else None
        )
        if not path:
            return {
                "status": "cancelled",
                "path": "",
            }

        return {
            "status": "success",
            "path": str(path),
        }

    def find_igs_files_in_folder(self, folder_path):
        try:
            return logic.find_igs_files_in_folder(
                folder_path,
            )
        except Exception:
            print("--- PYTHON ERROR in find_igs_files_in_folder ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante la scansione della cartella IGS.",
                "folderPath": str(folder_path or ""),
                "paths": [],
                "count": 0,
            }

    def pick_igs_file(self):
        result = self.pick_igs_files()
        if result.get("status") != "success":
            return result
        return {
            "status": "success",
            "path": result["paths"][0],
        }

    def convert_igs_files_to_zzx(self, file_paths, overwrite=False):
        try:
            return logic.convert_igs_files_to_zzx(
                file_paths or [],
                overwrite=overwrite,
            )
        except Exception:
            print("--- PYTHON ERROR in convert_igs_files_to_zzx ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante la conversione batch IGS -> ZZX.",
                "results": [],
            }

    def convert_selected_igs_files_to_zzx(self, file_paths, overwrite=False):
        """Convert chosen IGS files, placing ZZX alongside their IGS folder."""
        try:
            return logic.convert_selected_igs_files_to_zzx(
                file_paths or [],
                overwrite=bool(overwrite),
            )
        except Exception:
            print("--- PYTHON ERROR in convert_selected_igs_files_to_zzx ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante la conversione organizzata IGS -> ZZX.",
                "results": [],
            }

    def convert_missing_igs_files_to_zzx(self, file_paths=None):
        """Convert only genuinely missing drawings in the active DA FARE tree."""
        try:
            return logic.convert_missing_igs_files_to_zzx(
                self.da_fare_path,
                file_paths=file_paths,
            )
        except Exception:
            print("--- PYTHON ERROR in convert_missing_igs_files_to_zzx ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore nella conversione dei file IGS mancanti.",
                "results": [],
            }

    def convert_igs_file_to_zzx(self, file_path, overwrite=False):
        try:
            return logic.convert_igs_file_to_zzx(
                file_path,
                overwrite=overwrite,
            )
        except Exception:
            print("--- PYTHON ERROR in convert_igs_file_to_zzx ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante la conversione IGS -> ZZX.",
            }

    def get_tubes_state(self):
        try:
            self.config = logic.load_config() or {}
            self.da_fare_path = self.config.get('da_fare_path', None)
            self._startup_work_index = None
            self._startup_work_root = None
            index = logic.scan_work_files(self.da_fare_path)
            self.last_scan_data = logic.get_current_state(
                self.da_fare_path, file_index=index,
            )
            if self.last_scan_data is None:
                return None
            self._startup_work_index = index
            self._startup_work_root = os.path.normcase(
                os.path.abspath(str(self.da_fare_path or ""))
            )
            self.piece_id_to_path_map.clear()
            for group in self.last_scan_data:
                for piece in group.get('pieces', []):
                    piece_id, file_path = piece.get('id'), piece.get('filePath')
                    if piece_id and file_path:
                        self.piece_id_to_path_map[piece_id] = file_path
            return self.last_scan_data
        except Exception:
            print("--- PYTHON ERROR in get_tubes_state ---")
            traceback.print_exc()
            return None

    def nest_piece_instances(self, piece_instances, rod_length=6000):
        try:
            return logic.nest_piece_instances(piece_instances or [], rod_length)
        except Exception:
            print("--- PYTHON ERROR in nest_piece_instances ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il nesting backend.", "rods": []}

    def clear_nesting_result_cache(self):
        try:
            return logic.clear_nesting_result_cache()
        except Exception as exc:
            print("[TubeNest CACHE] Failed to clear:", str(exc), flush=True)
            return {"status": "error", "message": str(exc)}

    def get_nesting_job_status(self, job_id):
        return logic.get_nesting_job_status(job_id)

    def optimize_calculated_nesting(self, payload):
        try:
            return logic.optimize_calculated_nesting(payload or {})
        except Exception as exc:
            print("[TubeNest DEEP] API failed", str(exc), flush=True)
            return {"status": "error", "message": str(exc)}

    def nest_piece_groups(self, groups, rod_length=6000, job_id=None):
        try:
            return logic.nest_piece_groups(groups or [], rod_length, job_id=job_id)
        except Exception:
            print("--- PYTHON ERROR in nest_piece_groups ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il nesting backend.", "groups": []}

    def debug_nesting_group(self, group, rods, rod_length=6000, focus_rod_number=None):
        try:
            return logic.debug_nesting_group(
                group or {},
                rods or [],
                rod_length,
                focus_rod_number,
            )
        except Exception:
            print("--- PYTHON ERROR in debug_nesting_group ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante il debug nesting.",
                "text": "Errore durante il debug nesting.",
            }

    def nest_locked_rod_sequence(self, payload):
        try:
            return logic.nest_locked_rod_sequence(payload or {})
        except Exception:
            print("--- PYTHON ERROR in nest_locked_rod_sequence ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore nel nesting della verga bloccata.",
            }

    def export_locked_rod_zzx(self, payload):
        try:
            return logic.export_locked_rod_zzx(payload or {})
        except Exception:
            print("--- PYTHON ERROR in export_locked_rod_zzx ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante l'esportazione ZZX della verga.",
            }

    def archive_locked_rod_export(self, payload):
        try:
            return logic.archive_locked_rod_export(payload or {})
        except Exception as exc:
            return {"status": "error", "message": str(exc)}

    def log_zzx_drag_event(self, payload):
        """Record JavaScript drag events even before the native API is called."""
        from zzx_drag_trace import trace_from_ui
        return trace_from_ui(payload)

    def _resolve_native_zzx_drag_control(self):
        """Resolve the actual WinForms BrowserForm, including old pywebview.

        Window.native is populated only in newer pywebview releases. The
        backend's BrowserView.instances[window.uid] works in older versions,
        too. Never pass a pywebview Window or a missing control to OLE.
        """
        from zzx_drag_trace import trace
        window = getattr(self, "_native_drag_window", None)
        control = getattr(window, "native", None)
        trace("API.resolve.native", windowUid=getattr(window, "uid", None),
              nativePresent=control is not None,
              nativeType=type(control).__name__)
        if control is not None and hasattr(control, "DoDragDrop"):
            trace("API.resolve.selected", source="window.native")
            return control

        try:
            from webview.platforms.winforms import BrowserView
            instances = getattr(BrowserView, "instances", {})
            uid = getattr(window, "uid", None)
            control = instances.get(uid)
            trace("API.resolve.registry", uid=uid,
                  keys=list(instances.keys()),
                  controlPresent=control is not None,
                  controlType=type(control).__name__)
            if control is not None and hasattr(control, "DoDragDrop"):
                trace("API.resolve.selected", source="BrowserView.instances")
                return control
        except Exception as exc:
            trace("API.resolve.registry_error", error=repr(exc))

        trace("API.resolve.failed", reason="winforms_control_unavailable")
        return None

    def drag_locked_rod_export(self, payload):
        """Run FileDrop on the actual WinForms UI STA (not Shell fallback)."""
        from zzx_drag_trace import trace, trace_path
        trace("API.enter", rodId=(payload or {}).get("rodId"),
              path=(payload or {}).get("path"))
        try:
            native_window = self._resolve_native_zzx_drag_control()
            if native_window is None:
                message = (
                    "WinForms nativo non trovato. Il trascinamento non è stato "
                    "avviato. Consulta zzx_drag_debug.log (API.resolve.*)."
                )
                trace("API.no_native_control", message=message)
                return {"status": "error", "message": message,
                        "logPath": trace_path()}
            trace("API.form", nativePresent=True,
                  nativeType=type(native_window).__name__,
                  invokeRequired=(getattr(native_window, "InvokeRequired", None)))
            if native_window.InvokeRequired:
                from System import Action

                outcome = {}

                def run_drag():
                    trace("API.UIThread.enter")
                    try:
                        outcome["result"] = logic.drag_locked_rod_export(
                            payload or {}, native_control=native_window,
                        )
                    except Exception as error:
                        outcome["error"] = error
                        trace("API.UIThread.error", error=repr(error))
                    finally:
                        trace("API.UIThread.exit")

                # Invoke synchronously while the physical LButton is held.
                # All IShellItem/IDataObject references live and die on UI STA.
                trace("API.Invoke.before")
                native_window.Invoke(Action(run_drag))
                trace("API.Invoke.after", result=outcome.get("result"),
                      error=repr(outcome.get("error")))
                if "error" in outcome:
                    raise outcome["error"]
                return outcome.get("result") or {
                    "status": "error",
                    "message": "Trascinamento Windows non completato.",
                }

            # Already on the real WinForms UI thread.
            trace("API.direct", nativePresent=True)
            result = logic.drag_locked_rod_export(
                payload or {}, native_control=native_window,
            )
            trace("API.direct.result", result=result)
            return result
        except Exception as exc:
            trace("API.exception", error=repr(exc))
            traceback.print_exc()
            return {"status": "error", "message": str(exc),
                    "logPath": trace_path()}

    def _shared_startup_index(self):
        root = os.path.normcase(
            os.path.abspath(str(self.da_fare_path or ""))
        )
        if root == self._startup_work_root:
            return self._startup_work_index
        return None

    def get_unmatched_igs_files(self):
        try:
            return logic.find_unmatched_igs_files(
                self.da_fare_path,
                file_index=self._shared_startup_index(),
            )
        except Exception:
            print("--- PYTHON ERROR in get_unmatched_igs_files ---")
            traceback.print_exc()
            return []

    def get_zzx_validation_issues(self):
        try:
            return logic.find_zzx_validation_issues(
                self.da_fare_path,
                file_index=self._shared_startup_index(),
            )
        except Exception:
            print("--- PYTHON ERROR in get_zzx_validation_issues ---")
            traceback.print_exc()
            return []

    def open_file_path(self, file_path):
        return logic.open_file_in_explorer(file_path)

    def get_debug_info(self):
        return {
            "project_folder_path": logic.PROJECT_ROOT,
            "variables_root": logic.VARIABLES_ROOT,
            "using_external_variables": logic.USING_EXTERNAL_VARIABLES,
            "app_data_path": logic.APP_DATA_PATH,
            "config_file_path": logic.CONFIG_FILE,
            "state_file_path": logic.UI_STATE_FILE,
            "history_file_path": logic.HISTORY_FILE,
            "loaded_config_content": self.config,
            "da_fare_path_in_use": self.da_fare_path,
            "inventory_debug": logic.get_inventory_debug(self.da_fare_path),
        }

    def get_tube_database(self, filters=None):
        try:
            return logic.get_tube_database_rows(filters or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in get_tube_database ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il caricamento Database Tubi.", "rows": []}

    def import_tube_database_from_excel(self):
        try:
            self.config = logic.load_config() or {}
            self.da_fare_path = self.config.get('da_fare_path', None)
            return logic.import_tube_database_from_excel(da_fare_path=self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in import_tube_database_from_excel ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'importazione del Database Tubi."}

    def validate_tube_database(self):
        try:
            return logic.validate_tube_database_against_excel(self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in validate_tube_database ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la validazione del Database Tubi."}

    def add_tube_database_item(self, payload):
        try:
            return logic.add_tube_database_item(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in add_tube_database_item ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'aggiunta del tubo."}

    def register_fast_tube_list(self, payload):
        """Receive or order several tubes in one validated operation."""
        try:
            return logic.register_fast_tube_list(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in register_fast_tube_list ---")
            traceback.print_exc()
            return {
                "status": "error",
                "message": "Errore durante arrivo/ordine rapido.",
            }

    def remove_tube_database_item(self, payload):
        try:
            return logic.remove_tube_database_item(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in remove_tube_database_item ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la rimozione del tubo."}

    def set_tube_database_item_quantity(self, payload):
        try:
            return logic.set_tube_database_item_quantity(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in set_tube_database_item_quantity ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la modifica della quantita."}

    def move_tube_database_item(self, payload):
        try:
            return logic.move_tube_database_item(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in move_tube_database_item ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante lo spostamento del tubo."}

    def import_tube_code_catalog(self):
        try:
            return logic.import_tube_code_catalog()
        except Exception:
            print("--- PYTHON ERROR in import_tube_code_catalog ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'importazione dei codici."}

    def set_tube_code_catalog_entry(self, payload):
        try:
            return logic.set_tube_code_catalog_entry(payload or {})
        except Exception:
            print("--- PYTHON ERROR in set_tube_code_catalog_entry ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il salvataggio del codice."}

    def get_tube_order_priorities(self):
        try:
            return logic.get_tube_order_priorities(self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in get_tube_order_priorities ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il caricamento delle priorita ordini."}

    def set_tube_order_priorities(self, payload):
        try:
            return logic.set_tube_order_priorities(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in set_tube_order_priorities ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il salvataggio delle priorita ordini."}

    def set_manual_tube_order(self, payload):
        try:
            return logic.set_manual_tube_order(payload or {}, self.da_fare_path)
        except Exception as exc:
            print("[TubeNest ORDER] Manual selection error:", exc, flush=True)
            return {"status": "error", "message": str(exc)}

    def generate_tube_order_txt(self):
        try:
            return logic.generate_tube_order_txt(self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in generate_tube_order_txt ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la generazione della lista ordine tubi."}

    def generate_adhoc_docx(self):
        try:
            return logic.generate_adhoc_docx(self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in generate_adhoc_docx ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la generazione Lista ADHOC."}

    def generate_tube_codes_docx(self):
        try:
            return logic.generate_tube_codes_docx(self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in generate_tube_codes_docx ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la generazione Lista Codici."}

    def generate_multi_location_tubes_docx(self):
        try:
            return logic.generate_multi_location_tubes_docx(
                self.da_fare_path
            )
        except Exception:
            print(
                "--- PYTHON ERROR in "
                "generate_multi_location_tubes_docx ---"
            )
            traceback.print_exc()
            return {
                "status": "error",
                "message": (
                    "Errore durante la generazione della lista "
                    "tubi multi-posizione."
                ),
            }

    def generate_tube_inventory_xlsx(self, include_missing_codes=True):
        try:
            return logic.generate_tube_inventory_xlsx(bool(include_missing_codes), self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in generate_tube_inventory_xlsx ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la generazione dell'inventario Excel."}

    def reset_adhoc_baseline(self):
        try:
            return logic.reset_adhoc_baseline(self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in reset_adhoc_baseline ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'azzeramento ADHOC."}

    def add_tube_database_scaffolding(self, payload):
        try:
            return logic.add_tube_database_scaffolding(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in add_tube_database_scaffolding ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'aggiunta della scaffalatura."}

    def remove_tube_database_scaffolding(self, payload):
        try:
            return logic.remove_tube_database_scaffolding(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in remove_tube_database_scaffolding ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la rimozione della scaffalatura."}

    def add_tube_database_ripiano(self, payload):
        try:
            return logic.add_tube_database_ripiano(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in add_tube_database_ripiano ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'aggiunta del ripiano."}

    def remove_tube_database_ripiano(self, payload):
        try:
            return logic.remove_tube_database_ripiano(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in remove_tube_database_ripiano ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la rimozione del ripiano."}

    def get_tube_database_positions_for_tube_type(self, tube_type):
        try:
            return logic.get_tube_database_positions_for_tube_type(tube_type, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in get_tube_database_positions_for_tube_type ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la lettura delle posizioni.", "positions": []}

    def decrement_tube_database_position(self, payload):
        try:
            return logic.decrement_tube_database_position(payload or {}, self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in decrement_tube_database_position ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il decremento del database."}

    def select_and_save_da_fare_folder(self):
        folder_path = _pick_folder(
            self.da_fare_path
        )
        if folder_path:
            self.config['da_fare_path'] = folder_path
            response = logic.save_config(self.config)
            if response.get('status') == 'success':
                self.da_fare_path = folder_path
                return {"status": "success", "path": folder_path}
            return response
        return {"status": "cancelled"}

    def open_folder_by_id(self, piece_id):
        file_path = self.piece_id_to_path_map.get(piece_id) or self.history_id_to_path_map.get(piece_id)
        if file_path:
            return logic.open_file_in_explorer(file_path)
        return {"status": "error", "message": f"Could not find file path for ID {piece_id}"}

    def process_quantity_update_by_id(self, piece_id, new_completed_count):
        file_path = self.piece_id_to_path_map.get(piece_id)
        if file_path:
            return logic.process_quantity_update(file_path, new_completed_count, self.da_fare_path)
        return {"status": "error", "message": f"Could not find file path for ID {piece_id}"}

    def mark_rod_fatto_by_ids(self, piece_ids):
        rod_pieces_data = []
        for pid in piece_ids:
            found = False
            for group in self.last_scan_data:
                for piece in group.get('pieces', []):
                    if piece.get('id') == pid:
                        rod_pieces_data.append(piece)
                        found = True
                        break
                if found:
                    break
        if not rod_pieces_data:
            return {"status": "error", "message": "Could not find piece data for given IDs."}
        return logic.process_rod_completion(rod_pieces_data, self.da_fare_path)

    def mark_locked_segments_fatto(self, segments):
        try:
            return logic.process_locked_segments_completion(segments or [], self.da_fare_path)
        except Exception:
            print("--- PYTHON ERROR in mark_locked_segments_fatto ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante l'aggiornamento dei pezzi bloccati."}

    def log_locked_rod_completion(self, rod_payload):
        try:
            return logic.log_locked_rod_completion(rod_payload or {})
        except Exception:
            print("--- PYTHON ERROR in log_locked_rod_completion ---")
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante il salvataggio in cronologia."}

    def load_ui_state(self):
        return logic.load_ui_state()

    def save_ui_state(self, state_data):
        return logic.save_ui_state(state_data)

    def get_history(self):
        history_data = logic.get_history_from_log()
        self.history_id_to_path_map.clear()
        for rod in history_data:
            for piece in rod.get('pieces', []):
                self.history_id_to_path_map[piece['id']] = piece['filePath']
        return history_data

    def remove_history_items(self, rod_ids):
        return logic.remove_history_items(rod_ids)

    def undo_rod_by_id(self, rod_id):
        return logic.undo_rod_completion(rod_id, self.da_fare_path)

    def get_summary_data(self, threshold):
        if not self.last_scan_data:
            return {"status": "success", "text": "Dati non ancora caricati. Clicca 'Aggiorna' prima."}
        return logic.generate_summary_text(self.last_scan_data, float(threshold), self.da_fare_path)

    def get_summary_data_for_plan(self, threshold, plan_data):
        if not plan_data:
            return self.get_summary_data(threshold)
        return logic.generate_summary_text(plan_data, float(threshold), self.da_fare_path)

    def save_and_open_summary(self, summary_text):
        return logic.save_summary_and_open(summary_text, self.da_fare_path)

    def save_and_open_summary_docx(self, summary_text):
        return logic.save_summary_and_open_docx(summary_text, self.da_fare_path)


    def generate_tt_docx_from_explorer_selection(self, combined_only=False):
        """Generate individual or cross-PROD packed TT printouts."""
        try:
            return logic.generate_tt_docx_from_explorer_selection(
                self.da_fare_path, combined_only=bool(combined_only),
            )
        except Exception:
            traceback.print_exc()
            return {"status": "error", "message": "Errore durante la generazione DOCX TT."}

    def search_tube_inventory(self, dimensione, spessore, materiale, finitura):
        return logic.search_tube_inventory(dimensione, spessore, materiale, finitura, self.da_fare_path)

    def search_tube_inventory_by_type(self, tube_type):
        return logic.search_tube_inventory_by_type(tube_type, self.da_fare_path)

if __name__ == '__main__':
    multiprocessing.freeze_support()
    api = Api()
    window = webview.create_window(
        'Tubi Nesting Manager',
        os.path.join(logic.RESOURCE_ROOT, 'web', 'index.html'),
        js_api=api,
        width=1200,
        height=800
    )
    api._native_drag_window = window
    from zzx_drag_trace import trace, trace_path
    trace("APP.started", logPath=trace_path(), guiBackend="pywebview")
    print("[ZZX DRAG TRACE] Diagnostic file: " + trace_path(), flush=True)
    window.events.closed += api.shutdown
    webview.start(debug=False)
