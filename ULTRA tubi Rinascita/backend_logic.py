# backend_logic.py

import os
import shutil
import re
import json
import uuid
import subprocess
import sys
import traceback
import hashlib
import math
import time
import threading
from concurrent.futures import ProcessPoolExecutor, as_completed
import openpyxl
import importlib.util
import tube_database
import runtime_paths
import tubenest_engine
from startup_index import StartupZzxIndex
from tubenest_engine.validation import validate_tube_part_data, validate_zzx_file
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter
from collections import defaultdict, Counter
from datetime import datetime

# DOCX generation (python-docx)
try:
    from docx import Document
    from docx.shared import Pt, Mm
    from docx.enum.section import WD_ORIENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
except Exception:  # allow app to run even if python-docx isn't installed yet
    Document = None
    Pt = Mm = WD_ORIENT = OxmlElement = qn = None

# --- Robust Path Management ---
def get_app_data_path():
    """Returns a reliable, writable directory in the user's AppData folder."""
    app_data_dir = os.path.join(os.environ.get('APPDATA', os.getcwd()), 'TubiNestingManager')
    os.makedirs(app_data_dir, exist_ok=True)
    return app_data_dir

# --- Configuration & State Management ---
IS_FROZEN = runtime_paths.IS_FROZEN
PROJECT_ROOT = runtime_paths.PROJECT_ROOT
RESOURCE_ROOT = runtime_paths.RESOURCE_ROOT
VARIABLES_ROOT = runtime_paths.VARIABLES_ROOT
USING_EXTERNAL_VARIABLES = runtime_paths.USING_EXTERNAL_VARIABLES
APP_DATA_PATH = get_app_data_path()
CONFIG_FILE = runtime_paths.CONFIG_FILE
UI_STATE_FILE = runtime_paths.UI_STATE_FILE
HISTORY_FILE = runtime_paths.HISTORY_FILE
NESTING_CACHE_FILE = runtime_paths.NESTING_CACHE_FILE

_NESTING_GROUP_CACHE = {}
_NESTING_GROUP_CACHE_LIMIT = 128
_NESTING_CACHE_VERSION = 8
_NESTING_GROUP_CACHE_LOADED = False
_NESTING_CACHE_GENERATION = 0

# Short-lived progress snapshots, queried by the UI while a nesting request
# runs in the pywebview API worker. They contain no piece geometry.
_NESTING_JOB_LOCK = threading.RLock()
_NESTING_JOB_STATUS = {}
_NESTING_SECONDS_PER_PIECE = 0.20


def _report_nesting_job(job_id, stage, *, fraction=None, eta=None,
                        elapsed=None, done=False, error=None, **extra):
    if not job_id:
        return
    with _NESTING_JOB_LOCK:
        record = dict(_NESTING_JOB_STATUS.get(str(job_id), {}))
        if "startedAt" not in record:
            record["startedAt"] = time.perf_counter()
        spent = time.perf_counter() - record["startedAt"]
        record.update(
            stage=str(stage),
            elapsedSeconds=round(max(0.0, elapsed if elapsed is not None else spent), 1),
            done=bool(done),
        )
        if fraction is not None:
            record["percent"] = round(max(0, min(100, 100*float(fraction))), 1)
        if eta is not None:
            record["etaSeconds"] = max(0.0, round(float(eta), 1))
        if error is not None:
            record["error"] = str(error)
        record.update(extra)
        record["lastUpdatedAt"] = time.perf_counter()
        _NESTING_JOB_STATUS[str(job_id)] = record
        # Prevent status objects from accumulating across recalculations.
        if len(_NESTING_JOB_STATUS) > 64:
            for key in list(_NESTING_JOB_STATUS)[:-32]:
                if _NESTING_JOB_STATUS[key].get("done"):
                    _NESTING_JOB_STATUS.pop(key, None)


def get_nesting_job_status(job_id):
    with _NESTING_JOB_LOCK:
        record = dict(_NESTING_JOB_STATUS.get(
            str(job_id), {"stage": "Avvio", "done": False}
        ))
    if record.get("startedAt") is not None:
        now = time.perf_counter()
        record["elapsedSeconds"] = round(now-record["startedAt"], 1)
        if not record.get("done") and "etaSeconds" in record:
            remaining = float(record["etaSeconds"]) - max(
                0.0, now-record.get("lastUpdatedAt", now)
            )
            record["estimateExceeded"] = remaining <= 0
            record["etaSeconds"] = round(max(0.0, remaining), 1)
    record.pop("startedAt", None)
    record.pop("lastUpdatedAt", None)
    return record


def optimize_calculated_nesting(payload):
    """Explicit opt-in deep search; locked rods are never part of this call."""
    payload = payload or {}
    job_id = str(payload.get("jobId") or "")
    _report_nesting_job(job_id, "Preparazione ricerca approfondita", fraction=0)
    try:
        from tubenest_engine.deep_optimizer import optimize_existing_rods
        config = load_config(silent=True) or {}
        gap = max(0.0, float(config.get("nesting_gap_mm", 2.0)))
        try:
            reserve_limit = float(
                config.get("nesting_tail_reserve_max_length_mm", 5000.0)
            )
            reserve_limit = (
                max(0.0, min(6000.0, reserve_limit))
                if math.isfinite(reserve_limit) else 5000.0
            )
        except (ValueError, TypeError, OverflowError):
            reserve_limit = 5000.0
        base_length = float(payload.get("rodLength") or 6000.0)
        rod_length = configured_nesting_rod_length(config, base_length)
        group = payload.get("group") or {}
        pieces, _ = _hydrate_group_sources(group)
        old_rods = payload.get("rods") or []
        for piece in pieces:
            part = piece.get("tubePart")
            if not isinstance(part, dict):
                raise ValueError("Deep nesting requires validated ZZX geometry for every piece.")
            filename = str(piece.get("fileName") or piece.get("filePath") or "ZZX")
            problems = validate_tube_part_data(filename, part)
            if problems:
                raise ValueError(f"Invalid geometry: {filename}: {problems}")
        signature = _nesting_group_signature(
            str(group.get("tubeType") or ""), pieces,
            rod_length=rod_length, gap_mm=gap, dead_zone_mm=400.0,
            algorithm="current",
        )
        with _NESTING_CACHE_LOCK:
            generation = _NESTING_CACHE_GENERATION

        def callback(progress):
            fraction = float(progress.get("percent") or 0.0)/100.0
            _report_nesting_job(
                job_id, progress.get("stage") or "Ottimizzazione approfondita",
                fraction=fraction,
                eta=progress.get("etaSeconds"),
                trials=progress.get("trials", 0),
                rodCount=progress.get("rodCount"),
            )

        result = optimize_existing_rods(
            pieces, old_rods, rod_length=rod_length,
            dead_zone_mm=400.0, gap_mm=gap,
            progress=callback,
            reserve_tail_max_length_mm=reserve_limit,
        )
        # Removing a stock rod is the primary win. At equal rod count,
        # encourage concentrating parts onto nearly full rods: moving a
        # 215mm part from the short final rod to a fuller rod often adds one
        # small cutting gap without lowering the total used length. The old
        # 0.5mm veto silently discarded such useful arrangements.
        prior_used = sum(float(r.get("used") or 0.0) for r in old_rods)
        revised_used = sum(
            float(r.get("used") or 0.0) for r in result["rods"]
        )
        def concentration(rod_list):
            return sum(
                (float(r.get("used") or 0.0) / max(1.0, rod_length))**2
                for r in rod_list
            )
        prior_concentration = concentration(old_rods)
        revised_concentration = concentration(result["rods"])
        result["stats"]["initialFillConcentration"] = round(
            prior_concentration, 6
        )
        result["stats"]["finalFillConcentration"] = round(
            revised_concentration, 6
        )
        same_count = len(result["rods"]) == len(old_rods)
        material_allowance = max(12.0, min(20.0, 2.0*gap*len(old_rods)))
        worse = (
            len(result["rods"]) > len(old_rods)
            or (
                same_count and (
                    revised_used > prior_used + material_allowance
                    or (
                        revised_used >= prior_used-0.05
                        and revised_concentration <= prior_concentration+1e-8
                    )
                )
            )
        )
        if worse:
            result["rods"] = old_rods
            result["stats"]["keptOriginal"] = True
            result["stats"]["finalRods"] = len(old_rods)
            result["stats"]["finalUsedMm"] = round(prior_used, 2)
            result["stats"]["finalFillConcentration"] = round(
                prior_concentration, 6
            )
        with _NESTING_CACHE_LOCK:
            if generation != _NESTING_CACHE_GENERATION:
                raise ValueError("Cache cleared while optimizing. Discarded stale result.")
        _cache_nesting_group(signature, result["rods"], generation=generation)
        _report_nesting_job(job_id, "Completato", fraction=1, eta=0, done=True)
        return {
            "status": "success",
            "rods": result["rods"],
            "stats": result["stats"],
        }
    except Exception as exc:
        traceback.print_exc()
        _report_nesting_job(job_id, "Errore", done=True, error=str(exc))
        return {"status": "error", "message": str(exc)}

_NESTING_CACHE_LOCK = threading.RLock()
_NESTING_VALIDATION_CACHE = {}
_NESTING_VALIDATION_CACHE_LIMIT = 4096

def _convert_igs_worker(payload):
    """Process-pool worker for one independent IGS conversion."""
    file_path, overwrite, *optional_output = payload
    output_path = optional_output[0] if optional_output else None
    started = time.perf_counter()
    file_name = os.path.basename(str(file_path))
    pid = os.getpid()
    print(
        f"[IGS WORKER pid={pid}] START {file_name}",
        flush=True,
    )
    try:
        result = tubenest_engine.convert_igs_to_zzx(
            file_path,
            output_path=output_path,
            overwrite=bool(overwrite),
        )
        result = dict(result or {})
    except Exception as exc:
        trace = traceback.format_exc()
        print(
            f"[IGS WORKER pid={pid}] ERROR {file_name}: "
            f"{type(exc).__name__}: {exc}\n{trace}",
            flush=True,
        )
        result = {
            "status": "error",
            "message": str(exc),
            "errorType": type(exc).__name__,
            "traceback": trace,
            "sourcePath": str(file_path),
        }

    elapsed = time.perf_counter() - started
    result["elapsedSeconds"] = round(elapsed, 3)
    print(
        f"[IGS WORKER pid={pid}] END {file_name} "
        f"status={result.get('status')} elapsed={elapsed:.3f}s",
        flush=True,
    )
    return result


def _igs_batch_worker_count(file_count):
    file_count = max(0, int(file_count or 0))
    if file_count <= 1:
        return 1

    logical_cpus = max(1, int(os.cpu_count() or 1))

    # IGES/OpenCascade conversion is CPU-heavy and each worker also carries a
    # complete CAD model in memory. Use roughly physical-core scale, leaving
    # resources for ULTRA/Windows, and cap the batch so large selections do not
    # create excessive RAM pressure.
    cpu_budget = max(2, logical_cpus // 2)
    return max(
        1,
        min(
            file_count,
            8,
            cpu_budget,
        ),
    )


def find_igs_files_in_folder(folder_path):
    """Recursively collect IGS/IGES files below one selected folder."""
    root = os.path.abspath(
        os.path.expanduser(
            str(folder_path or "").strip()
        )
    )
    if not root or not os.path.isdir(root):
        return {
            "status": "error",
            "message": "La cartella selezionata non esiste o non è accessibile.",
            "folderPath": root,
            "paths": [],
            "count": 0,
        }

    paths = []
    for current_root, dir_names, file_names in os.walk(root):
        # Stable traversal makes the result/report deterministic.
        dir_names.sort(key=lambda value: str(value).casefold())
        for file_name in sorted(
            file_names,
            key=lambda value: str(value).casefold(),
        ):
            if os.path.splitext(file_name)[1].lower() not in {".igs", ".iges"}:
                continue
            paths.append(
                os.path.join(
                    current_root,
                    file_name,
                )
            )

    return {
        "status": "success",
        "folderPath": root,
        "paths": paths,
        "count": len(paths),
    }


def convert_igs_files_to_zzx(file_paths, overwrite=False, output_paths=None):
    """Convert independent IGS files in parallel processes.

    OpenCascade work dominates conversion time. Running separate files in
    separate processes bypasses the Python GIL and isolates OCP state between
    conversions. Results preserve the original selection order.
    """
    paths = [
        str(path)
        for path in (file_paths or [])
        if str(path).strip()
    ]
    if not paths:
        return {
            "status": "success",
            "results": [],
            "workersUsed": 0,
            "elapsedSeconds": 0.0,
        }

    started = time.perf_counter()
    workers = _igs_batch_worker_count(len(paths))
    print(
        f"[IGS BATCH] START files={len(paths)} "
        f"workers={workers} overwrite={bool(overwrite)}",
        flush=True,
    )
    if output_paths is not None and len(output_paths) != len(paths):
        return {
            "status": "error",
            "message": "Numero destinazioni ZZX diverso dal numero file IGS.",
            "results": [],
        }
    # Preserve the original two-item worker payload for existing callers.
    payloads = [
        ((path, bool(overwrite)) if output_paths is None
         else (path, bool(overwrite), output_paths[index]))
        for index, path in enumerate(paths)
    ]

    if workers <= 1:
        results = [
            _convert_igs_worker(payload)
            for payload in payloads
        ]
    else:
        indexed_results = [None] * len(payloads)
        try:
            with ProcessPoolExecutor(
                max_workers=workers,
            ) as executor:
                future_to_index = {
                    executor.submit(
                        _convert_igs_worker,
                        payload,
                    ): index
                    for index, payload in enumerate(payloads)
                }
                for future in as_completed(future_to_index):
                    index = future_to_index[future]
                    try:
                        indexed_results[index] = future.result()
                    except Exception as exc:
                        indexed_results[index] = {
                            "status": "error",
                            "message": str(exc),
                            "sourcePath": paths[index],
                        }
            results = indexed_results
        except Exception as exc:
            # Some packaged/frozen Windows environments can restrict process
            # spawning. Fall back to serial conversion instead of losing the
            # whole batch.
            print(
                "[IGS BATCH] Process pool unavailable; "
                f"falling back to serial conversion: {exc}"
            )
            workers = 1
            results = [
                _convert_igs_worker(payload)
                for payload in payloads
            ]

    elapsed = time.perf_counter() - started
    failures = [
        result
        for result in results
        if isinstance(result, dict)
        and result.get("status") == "error"
    ]
    successes = [
        result
        for result in results
        if isinstance(result, dict)
        and result.get("status") == "success"
    ]
    existing = [
        result
        for result in results
        if isinstance(result, dict)
        and result.get("status") == "exists"
    ]

    print(
        f"[IGS BATCH] END files={len(paths)} "
        f"success={len(successes)} "
        f"exists={len(existing)} "
        f"errors={len(failures)} "
        f"workers={workers} elapsed={elapsed:.3f}s",
        flush=True,
    )
    if failures:
        print(
            "[IGS BATCH] FAILED FILES:",
            flush=True,
        )
        for result in failures:
            print(
                "  - "
                + str(result.get("sourcePath") or "?")
                + " | "
                + str(result.get("errorType") or "Error")
                + ": "
                + str(result.get("message") or "unknown error"),
                flush=True,
            )

    return {
        "status": "success",
        "results": results,
        "workersUsed": workers,
        "elapsedSeconds": round(elapsed, 3),
    }


def convert_igs_file_to_zzx(file_path, overwrite=False):
    """Convert one IGS/IGES tube with the same safe IGS-folder output layout."""
    try:
        batch = convert_selected_igs_files_to_zzx(
            [file_path], overwrite=overwrite
        )
        results = batch.get("results") or []
        return results[0] if results else {
            "status": "error",
            "message": batch.get("message") or "Conversione IGS non riuscita.",
        }
    except Exception as exc:
        print("--- PYTHON ERROR in convert_igs_file_to_zzx ---")
        traceback.print_exc()
        return {
            "status": "error",
            "message": str(exc),
        }


def _cached_zzx_validation(file_path):
    """Cache disk-backed validation across repeated group expansions."""
    normalized = os.path.normcase(os.path.abspath(str(file_path)))
    try:
        stat = os.stat(normalized)
        signature = (int(stat.st_mtime_ns), int(stat.st_size))
    except OSError:
        return validate_zzx_file(normalized)

    cached = _NESTING_VALIDATION_CACHE.get(normalized)
    if cached and cached[0] == signature:
        return cached[1]

    issues = validate_zzx_file(normalized)
    if len(_NESTING_VALIDATION_CACHE) >= _NESTING_VALIDATION_CACHE_LIMIT:
        _NESTING_VALIDATION_CACHE.pop(next(iter(_NESTING_VALIDATION_CACHE)))
    _NESTING_VALIDATION_CACHE[normalized] = (signature, issues)
    return issues


def _hydrate_group_sources(group):
    """Restore per-source metadata after the browser sends it only once."""
    raw_sources = (group or {}).get("sources") or {}
    sources = {}
    if isinstance(raw_sources, dict):
        for source_id, value in raw_sources.items():
            if isinstance(value, dict):
                sources[str(source_id)] = dict(value)
    elif isinstance(raw_sources, list):
        for value in raw_sources:
            if not isinstance(value, dict):
                continue
            source_id = str(value.get("sourceId") or value.get("id") or "")
            if source_id:
                sources[source_id] = dict(value)

    pieces = []
    for raw_piece in (group or {}).get("pieces") or []:
        piece = dict(raw_piece)
        source_id = str(piece.get("sourceId") or "")
        source = sources.get(source_id) or {}
        for key in ("tubePart", "filePath", "fileName"):
            if piece.get(key) in (None, "") and source.get(key) not in (None, ""):
                piece[key] = source.get(key)
        pieces.append(piece)
    return pieces, sources


def _nesting_group_signature(
    tube_type,
    pieces,
    rod_length,
    gap_mm,
    dead_zone_mm=400.0,
    algorithm="current",
):
    compact = []
    for piece in pieces or []:
        part = piece.get("tubePart") if isinstance(piece, dict) else None
        compact.append({
            "instanceKey": piece.get("instanceKey"),
            "length": piece.get("length"),
            "filePath": piece.get("filePath"),
            "partFingerprint": part.get("part_fingerprint") if isinstance(part, dict) else None,
            "sourceSha256": part.get("source_sha256") if isinstance(part, dict) else None,
        })

    # Directory enumeration/UI ordering must not invalidate an otherwise
    # identical nesting problem after a restart.
    compact.sort(
        key=lambda item: (
            str(item.get("instanceKey") or ""),
            str(item.get("filePath") or ""),
            float(item.get("length") or 0.0),
        )
    )

    payload = {
        "cacheVersion": _NESTING_CACHE_VERSION,
        "tubeType": tube_type,
        "rodLength": float(rod_length),
        "gapMm": float(gap_mm),
        "deadZoneMm": float(dead_zone_mm),
        "algorithm": str(algorithm or "current"),
        "pieces": compact,
    }
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_persistent_nesting_cache():
    global _NESTING_GROUP_CACHE_LOADED
    with _NESTING_CACHE_LOCK:
        if _NESTING_GROUP_CACHE_LOADED:
            return
        _NESTING_GROUP_CACHE_LOADED = True

        if not os.path.exists(NESTING_CACHE_FILE):
            return

        try:
            with open(NESTING_CACHE_FILE, "r", encoding="utf-8") as handle:
                payload = json.load(handle)

            if int(payload.get("version", -1)) != _NESTING_CACHE_VERSION:
                print(
                    "[TubeNest CACHE] Persistent cache version changed; "
                    "old entries will be ignored."
                )
                return

            entries = payload.get("entries") or []
            if not isinstance(entries, list):
                return

            loaded = 0
            for entry in entries[-_NESTING_GROUP_CACHE_LIMIT:]:
                if not isinstance(entry, dict):
                    continue
                signature = str(entry.get("signature") or "")
                rods = entry.get("rods")
                if len(signature) != 64 or not isinstance(rods, list):
                    continue
                _NESTING_GROUP_CACHE[signature] = rods
                loaded += 1

            if loaded:
                print(
                    f"[TubeNest CACHE] Loaded {loaded} persistent nesting "
                    f"entr{'y' if loaded == 1 else 'ies'} from "
                    f"{NESTING_CACHE_FILE}"
                )
        except Exception as exc:
            # A corrupt cache must never prevent the application from opening.
            print(
                "[TubeNest CACHE] Could not load persistent nesting cache: "
                f"{exc}"
            )


def _save_persistent_nesting_cache():
    with _NESTING_CACHE_LOCK:
        directory = os.path.dirname(NESTING_CACHE_FILE)
        if directory:
            os.makedirs(directory, exist_ok=True)

        entries = [
            {"signature": signature, "rods": rods}
            for signature, rods in list(
                _NESTING_GROUP_CACHE.items()
            )[-_NESTING_GROUP_CACHE_LIMIT:]
        ]
        payload = {
            "version": _NESTING_CACHE_VERSION,
            "savedAt": datetime.now().isoformat(timespec="seconds"),
            "entries": entries,
        }

        temp_path = (
            f"{NESTING_CACHE_FILE}.tmp-"
            f"{os.getpid()}-{uuid.uuid4().hex}"
        )
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(
                    payload,
                    handle,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, NESTING_CACHE_FILE)
        except Exception as exc:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
            print(
                "[TubeNest CACHE] Could not save persistent nesting cache: "
                f"{exc}"
            )


def _cache_nesting_group(signature, rods, generation=None):
    _load_persistent_nesting_cache()
    with _NESTING_CACHE_LOCK:
        if generation is not None and generation != _NESTING_CACHE_GENERATION:
            # A manual cache reset happened during this calculation.
            # Never reintroduce its stale result after the user clears it.
            return
        # Refresh insertion order for recently calculated results.
        _NESTING_GROUP_CACHE.pop(signature, None)
        while len(_NESTING_GROUP_CACHE) >= _NESTING_GROUP_CACHE_LIMIT:
            _NESTING_GROUP_CACHE.pop(next(iter(_NESTING_GROUP_CACHE)))
        _NESTING_GROUP_CACHE[signature] = rods
        _save_persistent_nesting_cache()


def clear_nesting_result_cache():
    """Clear in-memory and persisted calculated rods, never locked UI rods."""
    global _NESTING_GROUP_CACHE_LOADED, _NESTING_CACHE_GENERATION
    with _NESTING_CACHE_LOCK:
        _load_persistent_nesting_cache()
        removed = len(_NESTING_GROUP_CACHE)
        # Check disk deletion first: a failure must be visible to the user.
        if os.path.isfile(NESTING_CACHE_FILE):
            os.remove(NESTING_CACHE_FILE)
        _NESTING_GROUP_CACHE.clear()
        _NESTING_CACHE_GENERATION += 1
        _NESTING_GROUP_CACHE_LOADED = True
    return {"status": "success", "removed": removed}


def configured_nesting_rod_length(config=None, rod_length=6000.0):
    """Nominal tube length plus configurable fitting allowance (mm)."""
    config = config if config is not None else (load_config(silent=True) or {})
    try:
        tolerance = float(config.get("nesting_rod_tolerance_mm", 1.0))
        if not math.isfinite(tolerance):
            tolerance = 1.0
    except (TypeError, ValueError):
        tolerance = 1.0
    return float(rod_length) + max(0.0, min(50.0, tolerance))


def load_config(silent=False):
    if not silent:
        print(f"DEBUG: Attempting to load config from runtime data folder: {CONFIG_FILE}")
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                config = json.load(f)
            configure_tube_storage(config)
            return config
        except (json.JSONDecodeError, IOError) as e:
            print(f"ERROR_CODE_01: Failed to read or parse config.json. Error: {e}")
            return {}
    if not silent:
        print("DEBUG: config.json not found in project folder. Returning empty config.")
    return {}


def configure_tube_storage(config=None):
    config = config if isinstance(config, dict) else {}
    database_path = str(config.get("database_tubi_dir") or "").strip()
    code_catalog_file = str(config.get("codici_tubi_path") or "").strip()
    result = tube_database.configure_storage(database_path, code_catalog_file)
    return {
        "database_dir": result["database_dir"] or os.path.join(VARIABLES_ROOT, tube_database.DATABASE_DIR_NAME),
        "code_catalog_path": result["code_catalog_path"] or os.path.join(VARIABLES_ROOT, tube_database.CODE_CATALOG_NAME),
    }

def save_config(data):
    try:
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4)
        configure_tube_storage(data)
        return {"status": "success"}
    except Exception as e:
        print(f"ERROR_CODE_02: Failed to save config.json. Error: {e}")
        return {"status": "error", "message": str(e)}

def load_ui_state():
    if os.path.exists(UI_STATE_FILE):
        try:
            with open(UI_STATE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return {}
    return {}

def save_ui_state(data):
    try:
        with open(UI_STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4)
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return []
    return []

def save_history(history_data):
    try:
        with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(history_data, f, indent=4)
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

# --- Helper & Info Extraction Functions ---
def get_product_folder_name(full_path, base_path):
    try:
        relative_path = os.path.relpath(os.path.dirname(full_path), base_path)
        return relative_path.split(os.path.sep)[0]
    except ValueError:
        return os.path.basename(os.path.dirname(full_path))

def extract_tube_info(filename):
    """
    Returns (size_token, material, finish) from filename.
    finish: BA if contains "BA" OR "LUCIDO", else 2B.
    """
    try:
        square_pattern = re.search(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", filename)
        circular_pattern = re.search(r"Ø(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", filename)

        # Material must be explicitly labelled AISI, not merely present in
        # a TD drawing code (e.g. TD9903A01316 aisi 304 = 304, NOT 316).
        # Both "aisi304" and "aisi 304" are valid. Preserve AISI 430 too.
        material_pattern = re.search(
            r"(?i)\bAISI\s*(304|316|430)\b", filename
        )
        finish_pattern = re.search(r"\b(BA|LUCIDO)\b", filename, re.IGNORECASE)

        material = material_pattern.group(1).upper() if material_pattern else "UNKNOWN"
        finish = "BA" if finish_pattern else "2B"

        if square_pattern:
            h, w, t = square_pattern.groups()
            return f"{h}x{w}x{t}", material, finish

        if circular_pattern:
            d, t = circular_pattern.groups()
            return f"Ø{d}x{t}", material, finish

        return "UNKNOWN_SIZE", material, finish
    except Exception:
        return "ERROR", "ERROR", "ERROR"

def extract_length_and_quantity_enhanced(file_path):
    filename = os.path.basename(file_path).lower()
    length_match = re.search(r'l(\d+)', filename)
    total_qty_match = re.search(r'(\d+)pz', filename)
    completed_qty_match = re.search(r'\(fatti (\d+)\)', filename)
    if not length_match or not total_qty_match:
        return None, None, 0
    length = int(length_match.group(1))
    total_quantity = int(total_qty_match.group(1))
    completed_quantity = int(completed_qty_match.group(1)) if completed_qty_match else 0
    return length, total_quantity, completed_quantity

def _stable_cut_stem(filename):
    name_part, _ = os.path.splitext(os.path.basename(filename))
    name_part = re.sub(r'\s*\(\s*fatti\s+\d+\s*\)', '', name_part, flags=re.IGNORECASE)
    return re.sub(r'\s+', ' ', name_part).strip().lower()

def make_logical_piece_key(file_path, da_fare_path=None):
    try:
        base_path = da_fare_path if da_fare_path and os.path.isdir(da_fare_path) else PROJECT_ROOT
        relative_dir = os.path.relpath(os.path.dirname(file_path), base_path)
    except Exception:
        relative_dir = os.path.dirname(file_path)
    relative_dir = str(relative_dir or ".").replace("\\", "/").lower()
    return f"{relative_dir}::{_stable_cut_stem(file_path)}"

# --- Inventory (Excel) Lookup ---
_INVENTORY_CACHE = {"path": None, "mtime": None, "map": None, "debug": None}

_HDR_ALIASES = {
    "misura": {"misura", "dimensione", "dim"},
    "spessore": {"spessore", "spess", "sp.", "spess(mm)", "spessore(mm)"},
    "materiale": {"materiale", "mat", "mat.", "acciaio"},
    "finitura": {"finitura", "fin", "fin.", "superficie"},
    "quantita": {"quantita", "quantità", "qta", "q.tà", "qtà", "pezzi", "verghe", "n", "num"},
}

def _norm_cell_to_str(val):
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        if float(val).is_integer():
            return str(int(val))
        return f"{val:.6f}".rstrip('0').rstrip('.')
    return str(val).strip()

def _norm_hdr(val) -> str:
    return _norm_cell_to_str(val).strip().lower().replace(" ", "")

def _is_hdr(val, keyname: str) -> bool:
    v = _norm_hdr(val)
    if not v:
        return False
    return any(v == a or v.startswith(a) for a in _HDR_ALIASES[keyname])

def _sheet_to_scaff_code(sheet_name: str) -> str:
    name = str(sheet_name).strip()
    m = re.match(r"(?i)scaffalatura\s+(.+)$", name)
    if m:
        return "S" + m.group(1).strip().replace(" ", "")
    return name.replace(" ", "")

def _ripiano_name_to_code(ripiano_name) -> str:
    s = _norm_cell_to_str(ripiano_name)
    if re.search(r"(?i)\bper\s*terra\b", s):
        return "Per Terra"
    m = re.search(r"(?i)ripiano\s*(\d+)", s)
    if m:
        return f"R{m.group(1)}"
    return s.replace(" ", "")

def _parse_size_tokens(tube_size: str):
    s = str(tube_size or "").strip()
    if s.startswith("Ø") or s.startswith("ø"):
        s2 = s[1:]
        parts = s2.split("x")
        if len(parts) >= 2:
            return (_norm_cell_to_str(parts[0]), _norm_cell_to_str(parts[1]))
        return (_norm_cell_to_str(s2), "")
    parts = s.split("x")
    if len(parts) >= 3:
        misura = f"{_norm_cell_to_str(parts[0])}x{_norm_cell_to_str(parts[1])}"
        sp = _norm_cell_to_str(parts[2])
        return (misura, sp)
    return (_norm_cell_to_str(s), "")

def _find_default_inventory_xlsx(da_fare_path):
    candidates = [
        os.path.join(VARIABLES_ROOT, "Conteggio tubi.xlsx"),
        os.path.join(VARIABLES_ROOT, "Conteggio Tubi.xlsx"),
        os.path.join(PROJECT_ROOT, "Conteggio tubi.xlsx"),
        os.path.join(PROJECT_ROOT, "Conteggio Tubi.xlsx"),
        os.path.join(APP_DATA_PATH, "Conteggio tubi.xlsx"),
        os.path.join(APP_DATA_PATH, "Conteggio Tubi.xlsx"),
    ]
    if da_fare_path:
        candidates.insert(1, os.path.join(da_fare_path, "Conteggio tubi.xlsx"))
        candidates.insert(2, os.path.join(da_fare_path, "Conteggio Tubi.xlsx"))
    for p in candidates:
        if p and os.path.exists(p) and p.lower().endswith((".xlsx", ".xlsm")):
            return p
    return None

def _configured_inventory_xlsx(da_fare_path=None):
    cfg = load_config() or {}
    return cfg.get("inventory_xlsx_path") or _find_default_inventory_xlsx(da_fare_path)

def ensure_tube_database(da_fare_path=None):
    excel_path = _configured_inventory_xlsx(da_fare_path)
    return tube_database.ensure_database(VARIABLES_ROOT, excel_path)

def import_tube_database_from_excel(excel_path=None, replace=True, da_fare_path=None):
    target_excel = excel_path or _configured_inventory_xlsx(da_fare_path)
    return tube_database.import_from_excel(VARIABLES_ROOT, target_excel, replace=replace)

def get_tube_database_debug(da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    debug = tube_database.database_debug(VARIABLES_ROOT)
    debug["ensure_result"] = ensure_result
    debug["configured_excel_path"] = _configured_inventory_xlsx(da_fare_path)
    return debug

def get_tube_database_rows(filters=None, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") not in {"success"}:
        return {
            "status": ensure_result.get("status", "error"),
            "message": ensure_result.get("message", "Database Tubi non disponibile."),
            "rows": [],
        }

    tube_database.ensure_order_priorities_for_inventory(VARIABLES_ROOT)
    rows = tube_database.summarize_inventory(VARIABLES_ROOT, filters or {})
    ordered_keys = tube_database.load_manual_order_keys(VARIABLES_ROOT)
    order_quantities = tube_database.load_manual_order_quantities(VARIABLES_ROOT)
    for row in rows:
        row["key"] = tube_database.identity_key_from_tube(row)
        row["manualOrder"] = row["key"] in ordered_keys
        row["orderedQuantity"] = order_quantities.get(row["key"])

    # Show manually ordered tube sizes even when no physical inventory entry
    # exists yet. This permits checking/removing a brand-new quick order.
    existing = {row["key"] for row in rows}
    catalog_by_key = tube_database.code_catalog_map(VARIABLES_ROOT)
    for key in sorted(ordered_keys - existing):
        identity = tube_database.identity_dict_from_key(key)
        if not tube_database.passes_filters(identity, filters or {}):
            continue
        code_info = catalog_by_key.get(
            key, {"code": "", "codes": [], "hasCode": False}
        )
        code_filter = str((filters or {}).get("codice") or "tutti").lower()
        if code_filter == "con" and not code_info.get("hasCode"):
            continue
        if code_filter == "senza" and code_info.get("hasCode"):
            continue
        rows.append({
            **identity,
            "quantitaTotale": 0,
            "posizioni": [],
            "codice": code_info.get("code", ""),
            "codici": code_info.get("codes", []),
            "hasCode": bool(code_info.get("hasCode")),
            "priorita": "",
            "manualOrder": True,
            "orderedQuantity": order_quantities.get(key),
        })
    locations = tube_database.load_locations(VARIABLES_ROOT, filters or {})
    for location in locations:
        for shelf in location.get("ripiani", []):
            for tube in shelf.get("tubi", []):
                tube["key"] = tube_database.identity_key_from_tube(tube)
                tube["manualOrder"] = tube["key"] in ordered_keys
                tube["orderedQuantity"] = order_quantities.get(tube["key"])
    return {
        "status": "success",
        "rows": rows,
        "locations": locations,
        "targets": tube_database.get_location_targets(VARIABLES_ROOT),
        "debug": tube_database.database_debug(VARIABLES_ROOT),
    }

def validate_tube_database_against_excel(da_fare_path=None):
    excel_path = _configured_inventory_xlsx(da_fare_path)
    return tube_database.validate_against_excel_summaries(VARIABLES_ROOT, excel_path)

def add_tube_database_item(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return tube_database.add_tube(VARIABLES_ROOT, payload or {})

def register_fast_tube_list(payload, da_fare_path=None):
    """Record a batch arrival or quick manual order using existing DB storage."""
    ready = ensure_tube_database(da_fare_path)
    if ready.get("status") != "success":
        return {
            "status": "error",
            "message": ready.get("message", "Database Tubi non disponibile."),
        }
    return tube_database.register_fast_tube_list(VARIABLES_ROOT, payload or {})


def remove_tube_database_item(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return tube_database.remove_tube(VARIABLES_ROOT, payload or {})

def set_tube_database_item_quantity(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return tube_database.set_tube_quantity(VARIABLES_ROOT, payload or {})

def move_tube_database_item(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return tube_database.move_tube(VARIABLES_ROOT, payload or {})

def import_tube_code_catalog():
    return tube_database.import_codes_from_excel(VARIABLES_ROOT)

def set_tube_code_catalog_entry(payload):
    return tube_database.set_code_catalog_entry(VARIABLES_ROOT, payload or {})


def _order_priority_thresholds(config=None):
    config = config or load_config(silent=True) or {}
    thresholds = {}
    for priority, key, default in (
        ("bassa", "order_priority_low_quantity", 1),
        ("media", "order_priority_medium_quantity", 3),
        ("alta", "order_priority_high_quantity", 5),
    ):
        try:
            thresholds[priority] = max(0, int(config.get(key, default)))
        except (TypeError, ValueError):
            thresholds[priority] = default
    return thresholds


def _order_include_low_priority(config=None):
    config = config or load_config(silent=True) or {}
    value = config.get("order_include_low_priority", True)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "si", "on"}
    return bool(value)


def get_tube_order_priorities(da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return {
        "status": "success",
        "rows": tube_database.get_order_priority_rows(VARIABLES_ROOT),
        "thresholds": _order_priority_thresholds(),
        "include_low_priority": _order_include_low_priority(),
    }


def set_tube_order_priorities(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return tube_database.set_order_priorities(VARIABLES_ROOT, payload or {})


def set_manual_tube_order(payload, da_fare_path=None):
    """Apply a manual purchase selection without changing any stock count."""
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {
            "status": "error",
            "message": ensure_result.get(
                "message", "Database Tubi non disponibile."
            ),
        }
    return tube_database.set_manual_order_tubes(VARIABLES_ROOT, payload or {})


def _order_decimal_text(value):
    return tube_database.normalize_decimal_text(value).replace(".", ",")


def _format_order_tube_line(row):
    misura = tube_database.normalize_misura(row.get("misura"))
    misura = "x".join(_order_decimal_text(part) for part in misura.split("x"))
    spessore = _order_decimal_text(row.get("spessore"))
    forma = str(row.get("forma") or tube_database.classify_tube(misura)[0]).lower()
    if forma == "tondo":
        shape_label = "TUBO TONDO"
        size_label = f"\u00d8{misura}x{spessore}"
    elif forma == "quadrato":
        shape_label = "TUBOLARE QUADRO"
        size_label = f"{misura}x{spessore}"
    else:
        shape_label = "TUBOLARE RETTANGOLARE"
        size_label = f"{misura}x{spessore}"
    return " ".join([
        str(row.get("codice") or "").strip().upper() or "CODICE MANCANTE",
        "AISI",
        str(row.get("materiale") or "304").strip().upper(),
        shape_label,
        size_label,
    ])


def generate_tube_order_txt(da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}

    try:
        config = load_config(silent=True) or {}
        thresholds = _order_priority_thresholds(config)
        include_low_priority = _order_include_low_priority(config)
        priority_rank = {"alta": 0, "media": 1, "bassa": 2}
        manual_keys = tube_database.load_manual_order_keys(VARIABLES_ROOT)
        # Automatic reorders plus explicitly requested tubes, deduplicated
        # by their canonical tube identity (not the text description).
        eligible_by_key = {}
        for row in tube_database.get_order_priority_rows(VARIABLES_ROOT):
            priority = tube_database.normalize_order_priority(row.get("priorita"))
            quantity = int(row.get("quantitaTotale") or 0)
            if priority == "bassa" and not include_low_priority:
                continue
            if priority and quantity <= thresholds[priority]:
                key = tube_database.identity_key_from_tube(row)
                eligible_by_key[key] = dict(row)
        # This snapshot is read at generation time, so even manually
        # selected tubes show their CURRENT inventory total.
        inventory = tube_database.summarize_inventory(VARIABLES_ROOT, {})
        for row in inventory:
            key = tube_database.identity_key_from_tube(row)
            if key in manual_keys:
                eligible_by_key[key] = dict(row)
        # Brand-new explicitly ordered sizes may have no stock record. They
        # still belong on the TXT order list with current stock shown as zero.
        missing_manual_keys = manual_keys - set(eligible_by_key)
        codes = (
            tube_database.code_catalog_map(VARIABLES_ROOT)
            if missing_manual_keys else {}
        )
        for key in missing_manual_keys:
            identity = tube_database.identity_dict_from_key(key)
            code_info = codes.get(key, {})
            eligible_by_key[key] = {
                **identity,
                "codice": code_info.get("code") or "",
                "quantitaTotale": 0,
                "priorita": "",
            }
        requested = tube_database.load_manual_order_quantities(VARIABLES_ROOT)
        eligible = list(eligible_by_key.values())
        eligible.sort(key=lambda row: (
            0 if tube_database.identity_key_from_tube(row) in manual_keys else 1,
            priority_rank.get(row.get("priorita"), 9),
            row.get("forma", ""),
            str(row.get("misura", "")),
            tube_database._sort_number(row.get("spessore")),
            row.get("materiale", ""),
            row.get("codice", ""),
        ))

        lines = []
        for row in eligible:
            line = _format_order_tube_line(row)
            if line:
                quantity = int(row.get("quantitaTotale") or 0)
                stock_unit = "verga" if quantity == 1 else "verghe"
                lines.extend([
                    line, f"Giacenza attuale: {quantity} {stock_unit}"
                ])
                key = tube_database.identity_key_from_tube(row)
                if key in manual_keys and key in requested:
                    asked = int(requested[key])
                    order_unit = "verga" if asked == 1 else "verghe"
                    lines.append(f"Quantità richiesta: {asked} {order_unit}")
                lines.append("")
        if lines:
            lines.pop()

        if not lines:
            return {
                "status": "empty",
                "message": "Nessun tubo nell'ordine: seleziona tubi dal database o attendi la soglia di riordino.",
                "rows_count": 0,
                "thresholds": thresholds,
                "include_low_priority": include_low_priority,
            }

        output_dir = _get_docx_output_dir_fallback(da_fare_path, "order_txt_output_dir")
        filename = f"Ordine Tubi {datetime.now().strftime('%Y-%m-%d %H%M%S')}.txt"
        file_path = os.path.join(output_dir, filename)
        with open(file_path, "w", encoding="utf-8-sig", newline="\n") as output_file:
            output_file.write("\n".join(lines))
            output_file.write("\n")
        os.startfile(file_path)
        return {
            "status": "success",
            "path": file_path,
            "rows_count": len(eligible),
            "thresholds": thresholds,
            "include_low_priority": include_low_priority,
        }
    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la generazione della lista ordine tubi."}

def reset_adhoc_baseline(da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    return tube_database.reset_adhoc_baseline(VARIABLES_ROOT)

def generate_adhoc_docx(da_fare_path=None):
    if Document is None:
        return {"status": "error", "message": "python-docx non e installato."}

    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}

    data = tube_database.get_adhoc_report_data(VARIABLES_ROOT)
    if data.get("status") != "success":
        return data

    try:
        output_dir = _get_docx_output_dir_fallback(da_fare_path, "adhoc_docx_output_dir")
        filename = f"Lista ADHOC {datetime.now().strftime('%Y-%m-%d %H%M')}.docx"
        file_path = os.path.join(output_dir, filename)

        doc = Document()
        section = doc.sections[0]
        section.left_margin = Mm(12)
        section.right_margin = Mm(12)
        section.top_margin = Mm(12)
        section.bottom_margin = Mm(12)

        title = doc.add_paragraph("Lista ADHOC")
        run = title.runs[0] if title.runs else title.add_run("Lista ADHOC")
        run.bold = True
        run.font.size = Pt(18)
        doc.add_paragraph(f"Baseline: {data.get('baseline_at') or '-'}")
        doc.add_paragraph(f"Generata: {data.get('generated_at') or datetime.now().isoformat(timespec='seconds')}")

        rows = data.get("rows", [])
        if not rows:
            doc.add_paragraph("Nessuna quantita modificata rispetto alla baseline ADHOC.")
        else:
            table = doc.add_table(rows=1, cols=4)
            table.style = "Table Grid"
            headers = ["Misura tubo", "Codice", "Quantita", "Differenza"]
            for index, header in enumerate(headers):
                cell = table.rows[0].cells[index]
                cell.text = header
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.bold = True

            for row in rows:
                cells = table.add_row().cells
                cells[0].text = str(row.get("misuraTubo") or "")
                cells[1].text = str(row.get("codice") or "CODICE MANCANTE")
                cells[2].text = str(row.get("quantitaLabel") or f"{row.get('quantita', 0)} Verghe")
                cells[3].text = str(row.get("deltaLabel") or "")

        doc.save(file_path)
        os.startfile(file_path)
        return {"status": "success", "path": file_path, "rows_count": len(data.get("rows", []))}
    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la generazione della Lista ADHOC."}

def generate_tube_codes_docx(da_fare_path=None):
    if Document is None:
        return {"status": "error", "message": "python-docx non e installato."}

    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}

    try:
        rows = tube_database.summarize_inventory(VARIABLES_ROOT, {})
        rows = sorted(rows, key=lambda row: bool(row.get("hasCode")))
        missing_codes_count = sum(1 for row in rows if not row.get("hasCode"))

        output_dir = _get_docx_output_dir_fallback(da_fare_path, "codes_docx_output_dir")
        filename = f"Lista Codici Tubi {datetime.now().strftime('%Y-%m-%d %H%M')}.docx"
        file_path = os.path.join(output_dir, filename)

        doc = Document()
        section = doc.sections[0]
        section.left_margin = Mm(12)
        section.right_margin = Mm(12)
        section.top_margin = Mm(12)
        section.bottom_margin = Mm(12)

        title = doc.add_paragraph("Lista Tubi e Codici")
        title_run = title.runs[0] if title.runs else title.add_run("Lista Tubi e Codici")
        title_run.bold = True
        title_run.font.size = Pt(18)
        doc.add_paragraph(f"Generata: {datetime.now().strftime('%d/%m/%Y %H:%M')}")
        doc.add_paragraph(f"Tipi tubo presenti: {len(rows)} - Codici mancanti: {missing_codes_count}")

        if not rows:
            doc.add_paragraph("Nessun tubo presente nel database.")
        else:
            table = doc.add_table(rows=1, cols=3)
            table.style = "Table Grid"
            table.autofit = True

            header_row = table.rows[0]
            headers = ["Misura tubo", "Codice", "Quantita"]
            for index, header in enumerate(headers):
                cell = header_row.cells[index]
                cell.text = header
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.bold = True

            tr_pr = header_row._tr.get_or_add_trPr()
            table_header = OxmlElement("w:tblHeader")
            table_header.set(qn("w:val"), "true")
            tr_pr.append(table_header)

            for row in rows:
                cells = table.add_row().cells
                cells[0].text = tube_database.display_tube_measure(
                    row.get("misura"),
                    row.get("spessore"),
                    row.get("materiale"),
                    row.get("finitura"),
                    include_defaults=True,
                )
                cells[1].text = str(row.get("codice") or "CODICE MANCANTE")
                cells[2].text = str(int(row.get("quantitaTotale") or 0))

                if not row.get("hasCode"):
                    for paragraph in cells[1].paragraphs:
                        for run in paragraph.runs:
                            run.bold = True
                    shading = OxmlElement("w:shd")
                    shading.set(qn("w:fill"), "FFF2CC")
                    cells[1]._tc.get_or_add_tcPr().append(shading)

        doc.save(file_path)
        os.startfile(file_path)
        return {
            "status": "success",
            "path": file_path,
            "rows_count": len(rows),
            "missing_codes_count": missing_codes_count,
        }
    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la generazione della Lista Codici."}

def generate_multi_location_tubes_docx(da_fare_path=None):
    """Create a print-ready list of tubes stocked in more than one position."""
    if Document is None:
        return {"status": "error", "message": "python-docx non e installato."}

    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {
            "status": "error",
            "message": ensure_result.get(
                "message",
                "Database Tubi non disponibile.",
            ),
        }

    try:
        rows = tube_database.get_multi_location_tubes(
            VARIABLES_ROOT
        )

        output_dir = _get_docx_output_dir_fallback(
            da_fare_path,
            "codes_docx_output_dir",
        )
        filename = (
            "Tubi Multi-Posizione "
            + datetime.now().strftime("%Y-%m-%d %H%M")
            + ".docx"
        )
        file_path = os.path.join(output_dir, filename)

        doc = Document()
        section = doc.sections[0]
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width = Mm(297)
        section.page_height = Mm(210)
        section.left_margin = Mm(10)
        section.right_margin = Mm(10)
        section.top_margin = Mm(10)
        section.bottom_margin = Mm(10)

        title = doc.add_paragraph("Tubi presenti in piu posizioni")
        title_run = (
            title.runs[0]
            if title.runs
            else title.add_run("Tubi presenti in piu posizioni")
        )
        title_run.bold = True
        title_run.font.size = Pt(18)
        title.paragraph_format.space_after = Pt(3)

        generated = doc.add_paragraph(
            "Generata: "
            + datetime.now().strftime("%d/%m/%Y %H:%M")
        )
        generated.paragraph_format.space_after = Pt(0)

        note = doc.add_paragraph(
            "Sono inclusi solo i tubi con quantita positiva presenti "
            "in almeno 2 posizioni distinte."
        )
        note.paragraph_format.space_after = Pt(5)

        summary = doc.add_paragraph(
            f"Tipi tubo multi-posizione: {len(rows)}"
        )
        summary.paragraph_format.space_after = Pt(7)

        if not rows:
            doc.add_paragraph(
                "Nessun tubo risulta presente in piu posizioni."
            )
        else:
            table = doc.add_table(rows=1, cols=5)
            table.style = "Table Grid"
            table.autofit = False

            tbl_pr = table._tbl.tblPr
            layout = OxmlElement("w:tblLayout")
            layout.set(qn("w:type"), "fixed")
            tbl_pr.append(layout)

            widths = [Mm(78), Mm(35), Mm(18), Mm(18), Mm(128)]
            headers = [
                "Misura tubo",
                "Codice",
                "Totale",
                "Pos.",
                "Ubicazioni",
            ]

            header_row = table.rows[0]
            for index, (header, width) in enumerate(
                zip(headers, widths)
            ):
                cell = header_row.cells[index]
                cell.width = width
                cell.text = header
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), "D9E2F3")
                cell._tc.get_or_add_tcPr().append(shading)
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.space_after = Pt(0)
                    for run in paragraph.runs:
                        run.bold = True
                        run.font.size = Pt(9)

            tr_pr = header_row._tr.get_or_add_trPr()
            table_header = OxmlElement("w:tblHeader")
            table_header.set(qn("w:val"), "true")
            tr_pr.append(table_header)

            for row in rows:
                cells = table.add_row().cells
                positions = row.get("posizioni") or []

                cells[0].text = tube_database.display_tube_measure(
                    row.get("misura"),
                    row.get("spessore"),
                    row.get("materiale"),
                    row.get("finitura"),
                    include_defaults=True,
                )
                cells[1].text = str(
                    row.get("codice")
                    or "CODICE MANCANTE"
                )
                cells[2].text = str(
                    int(row.get("quantitaTotale") or 0)
                )
                cells[3].text = str(
                    int(row.get("numeroPosizioni") or len(positions))
                )
                cells[4].text = "\n".join(
                    f"{position.get('label') or '?'} - "
                    f"{int(position.get('quantita') or 0)} pz"
                    for position in positions
                )

                for index, width in enumerate(widths):
                    cells[index].width = width
                    for paragraph in cells[index].paragraphs:
                        paragraph.paragraph_format.space_after = Pt(0)
                        paragraph.paragraph_format.space_before = Pt(0)
                        for run in paragraph.runs:
                            run.font.size = Pt(9)

                if not row.get("hasCode"):
                    for paragraph in cells[1].paragraphs:
                        for run in paragraph.runs:
                            run.bold = True
                    shading = OxmlElement("w:shd")
                    shading.set(qn("w:fill"), "FFF2CC")
                    cells[1]._tc.get_or_add_tcPr().append(shading)

                row_pr = table.rows[-1]._tr.get_or_add_trPr()
                cant_split = OxmlElement("w:cantSplit")
                row_pr.append(cant_split)

        doc.save(file_path)
        os.startfile(file_path)
        return {
            "status": "success",
            "path": file_path,
            "rows_count": len(rows),
            "positions_count": sum(
                int(row.get("numeroPosizioni") or 0)
                for row in rows
            ),
        }
    except Exception:
        traceback.print_exc()
        return {
            "status": "error",
            "message": (
                "Errore durante la generazione della lista "
                "tubi multi-posizione."
            ),
        }


def _excel_inventory_value(value):
    normalized = tube_database.decimal_number(value)
    return normalized if isinstance(normalized, (int, float)) else str(normalized or "")

def _format_inventory_worksheet(worksheet, table_name):
    worksheet.freeze_panes = "A2"
    worksheet.sheet_view.showGridLines = False
    max_row = worksheet.max_row
    max_column = worksheet.max_column
    if max_row >= 1:
        table_ref = f"A1:{get_column_letter(max_column)}{max_row}"
        table = Table(displayName=table_name, ref=table_ref)
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        worksheet.add_table(table)

    for column_index in range(1, max_column + 1):
        values = [str(worksheet.cell(row=row_index, column=column_index).value or "") for row_index in range(1, max_row + 1)]
        worksheet.column_dimensions[get_column_letter(column_index)].width = min(32, max(11, max((len(value) for value in values), default=0) + 2))

    for row in worksheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, (int, float)):
                cell.number_format = "General"

def generate_tube_inventory_xlsx(include_missing_codes=True, da_fare_path=None, output_dir_override=None, open_file=True):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}

    try:
        rows = tube_database.summarize_inventory(VARIABLES_ROOT, {})
        if not include_missing_codes:
            rows = [row for row in rows if row.get("hasCode")]

        round_rows = [row for row in rows if row.get("forma") == "tondo"]
        shaped_rows = [row for row in rows if row.get("forma") != "tondo"]

        workbook = openpyxl.Workbook()
        round_sheet = workbook.active
        round_sheet.title = "Tubi Tondi"
        shaped_sheet = workbook.create_sheet("Tubi Quadri Rettangolari")

        round_sheet.append(["Diametro \u00d8", "Spessore", "Materiale", "Finitura", "Codice", "Quantit\u00e0"])
        for row in round_rows:
            round_sheet.append([
                _excel_inventory_value(row.get("misura")),
                _excel_inventory_value(row.get("spessore")),
                row.get("materiale") or "",
                row.get("finitura") or "",
                row.get("codice") or "CODICE MANCANTE",
                int(row.get("quantitaTotale") or 0),
            ])

        shaped_sheet.append(["Altezza", "Larghezza", "Spessore", "Materiale", "Finitura", "Codice", "Quantit\u00e0"])
        for row in shaped_rows:
            dimensions = list(row.get("dimensioni") or [])
            shaped_sheet.append([
                _excel_inventory_value(dimensions[0] if len(dimensions) > 0 else ""),
                _excel_inventory_value(dimensions[1] if len(dimensions) > 1 else ""),
                _excel_inventory_value(row.get("spessore")),
                row.get("materiale") or "",
                row.get("finitura") or "",
                row.get("codice") or "CODICE MANCANTE",
                int(row.get("quantitaTotale") or 0),
            ])

        _format_inventory_worksheet(round_sheet, "InventarioTubiTondi")
        _format_inventory_worksheet(shaped_sheet, "InventarioTubiQuadriRettangolari")

        output_dir = _get_docx_output_dir_fallback(
            da_fare_path,
            "inventory_xlsx_output_dir",
            output_dir_override=output_dir_override,
        )
        filename = f"Inventario Tubi {datetime.now().strftime('%Y-%m-%d %H%M%S')}.xlsx"
        file_path = os.path.join(output_dir, filename)
        workbook.save(file_path)
        if open_file:
            os.startfile(file_path)
        return {
            "status": "success",
            "path": file_path,
            "round_count": len(round_rows),
            "shaped_count": len(shaped_rows),
            "included_missing_codes": bool(include_missing_codes),
        }
    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la generazione dell'inventario Excel."}

def _config_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "si", "on"}

def initialize_inventory_request_folder(request_folder):
    request_folder = str(request_folder or "").strip()
    if not request_folder or not os.path.isdir(request_folder):
        return {"status": "error", "message": "Cartella richieste inventario non disponibile."}

    ready_path = os.path.join(request_folder, "1")
    instruction_path = os.path.join(request_folder, "2 senza tubi strani - 3 completo")
    active_names = ("2", "3", ".inventario_in_elaborazione_2", ".inventario_in_elaborazione_3")
    try:
        for mode in ("2", "3"):
            legacy_path = os.path.join(request_folder, f"{mode}.txt")
            request_path = os.path.join(request_folder, mode)
            if os.path.exists(legacy_path):
                if not os.path.exists(request_path):
                    os.replace(legacy_path, request_path)
                else:
                    os.remove(legacy_path)

        legacy_ready_path = os.path.join(request_folder, "1.txt")
        if os.path.exists(legacy_ready_path):
            if not os.path.exists(ready_path) and not any(os.path.exists(os.path.join(request_folder, name)) for name in active_names):
                os.replace(legacy_ready_path, ready_path)
            else:
                os.remove(legacy_ready_path)

        if not os.path.exists(instruction_path):
            with open(instruction_path, "w", encoding="utf-8") as instruction:
                instruction.write("Rinomina 1 in 2 per l'inventario con soli tubi codificati.\n")
                instruction.write("Rinomina 1 in 3 per l'inventario completo.\n")
        if not os.path.exists(ready_path) and not any(os.path.exists(os.path.join(request_folder, name)) for name in active_names):
            with open(ready_path, "w", encoding="utf-8") as marker:
                marker.write("Rinomina in 2 oppure 3 per richiedere l'inventario Excel.\n")
    except OSError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "success", "ready_path": ready_path, "instruction_path": instruction_path}

def process_inventory_export_request(config=None, da_fare_path=None):
    config = config or load_config(silent=True) or {}
    if not _config_bool(config.get("inventory_request_enabled"), False):
        return {"status": "disabled"}

    request_folder = str(config.get("inventory_request_folder") or "").strip()
    setup_result = initialize_inventory_request_folder(request_folder)
    if setup_result.get("status") != "success":
        return setup_result

    ready_path = setup_result["ready_path"]
    error_path = os.path.join(request_folder, "ERRORE richiesta inventario")
    request_mode = None
    processing_path = None

    for mode in ("2", "3"):
        candidate = os.path.join(request_folder, f".inventario_in_elaborazione_{mode}")
        if os.path.exists(candidate):
            request_mode = mode
            processing_path = candidate
            break

    if request_mode is None:
        for mode in ("2", "3"):
            request_path = os.path.join(request_folder, mode)
            if not os.path.exists(request_path):
                continue
            processing_path = os.path.join(request_folder, f".inventario_in_elaborazione_{mode}")
            try:
                os.replace(request_path, processing_path)
                request_mode = mode
            except FileNotFoundError:
                return {"status": "idle", "ready_path": ready_path}
            break

    if request_mode is None:
        return {"status": "idle", "ready_path": ready_path}

    result = generate_tube_inventory_xlsx(
        include_missing_codes=request_mode == "3",
        da_fare_path=da_fare_path,
        output_dir_override=request_folder,
        open_file=False,
    )

    try:
        if result.get("status") == "success":
            if os.path.exists(error_path):
                os.remove(error_path)
        else:
            with open(error_path, "w", encoding="utf-8") as error_file:
                error_file.write(f"{datetime.now().isoformat(timespec='seconds')}\n")
                error_file.write(str(result.get("message") or "Errore sconosciuto."))
        if os.path.exists(processing_path):
            os.replace(processing_path, ready_path)
    except OSError:
        traceback.print_exc()

    return {
        **result,
        "ready_path": ready_path,
        "request_folder": request_folder,
        "request_mode": request_mode,
    }

def add_tube_database_scaffolding(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    name = (payload or {}).get("name")
    return tube_database.add_scaffolding(VARIABLES_ROOT, name)

def remove_tube_database_scaffolding(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    name = (payload or {}).get("name")
    return tube_database.remove_scaffolding(VARIABLES_ROOT, name)

def add_tube_database_ripiano(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    payload = payload or {}
    return tube_database.add_ripiano(VARIABLES_ROOT, payload.get("location"), payload.get("ripiano"))

def remove_tube_database_ripiano(payload, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile.")}
    payload = payload or {}
    return tube_database.remove_ripiano(VARIABLES_ROOT, payload.get("location"), payload.get("ripiano"))

def load_inventory_map(excel_path: str):
    debug = {
        "excel_path": excel_path,
        "excel_found": bool(excel_path and os.path.exists(excel_path)),
        "config_inventory_xlsx_path": (load_config() or {}).get("inventory_xlsx_path"),
        "openpyxl_version": getattr(openpyxl, "__version__", "unknown"),
        "sheetnames": [],
        "tables_found": 0,
        "tables_discarded": 0,
        "rows_loaded": 0,
        "unique_keys": 0,
        "discard_reasons": Counter(),
        "exceptions": [],
    }

    if not excel_path or not os.path.exists(excel_path):
        _INVENTORY_CACHE.update({"path": excel_path, "mtime": None, "map": None, "debug": debug})
        return None

    try:
        mtime = os.path.getmtime(excel_path)
    except Exception as e:
        debug["exceptions"].append(f"mtime error: {e}")
        _INVENTORY_CACHE.update({"path": excel_path, "mtime": None, "map": None, "debug": debug})
        return None

    if (
        _INVENTORY_CACHE["path"] == excel_path
        and _INVENTORY_CACHE["mtime"] == mtime
        and _INVENTORY_CACHE["map"] is not None
    ):
        return _INVENTORY_CACHE["map"]

    try:
        wb = openpyxl.load_workbook(excel_path, data_only=True)
        debug["sheetnames"] = list(wb.sheetnames or [])
    except Exception:
        debug["exceptions"].append("load_workbook failed:\n" + traceback.format_exc())
        _INVENTORY_CACHE.update({"path": excel_path, "mtime": mtime, "map": None, "debug": debug})
        return None

    inventory = defaultdict(list)
    sheetnames = debug["sheetnames"]
    location_sheets = sheetnames[2:] if len(sheetnames) >= 3 else sheetnames

    def _is_non_location_sheet(name: str) -> bool:
        n = str(name or "").strip().lower()
        if not n:
            return True
        if n.startswith("accoda"):
            return True
        if "conteggio" in n or "riepilogo" in n or "totale" in n:
            return True
        return False

    location_sheets = [s for s in location_sheets if not _is_non_location_sheet(s)]

    def _try_header_at(ws, row, col):
        v0 = ws.cell(row=row, column=col).value
        v1 = ws.cell(row=row, column=col + 1).value
        v2 = ws.cell(row=row, column=col + 2).value
        v3 = ws.cell(row=row, column=col + 3).value
        v4 = ws.cell(row=row, column=col + 4).value
        return (
            _is_hdr(v0, "misura")
            and _is_hdr(v1, "spessore")
            and _is_hdr(v2, "materiale")
            and _is_hdr(v3, "finitura")
            and _is_hdr(v4, "quantita")
        )

    for sname in location_sheets:
        try:
            ws = wb[sname]
        except Exception:
            debug["discard_reasons"]["sheet_open_error"] += 1
            continue

        scaff_code = _sheet_to_scaff_code(sname)
        max_r = ws.max_row or 0
        max_c = ws.max_column or 0

        found_any_table = False

        for row in range(1, max_r + 1):
            for col in range(1, max_c + 1):
                if not _is_hdr(ws.cell(row=row, column=col).value, "misura"):
                    continue
                if not _try_header_at(ws, row, col):
                    debug["tables_discarded"] += 1
                    debug["discard_reasons"]["header_mismatch_near_misura"] += 1
                    continue

                found_any_table = True
                debug["tables_found"] += 1

                ripiano_cell = ws.cell(row=row - 1, column=col).value if row > 1 else None
                ripiano_code = _ripiano_name_to_code(ripiano_cell) if ripiano_cell else ""

                if str(scaff_code).strip().lower() == "terra" and str(ripiano_code).strip().lower() == "per terra":
                    location_code = "Per Terra"
                else:
                    location_code = f"{scaff_code} {ripiano_code}".strip()

                r = row + 1
                while r <= max_r:
                    misura_v = ws.cell(row=r, column=col).value
                    spess_v = ws.cell(row=r, column=col + 1).value
                    mat_v = ws.cell(row=r, column=col + 2).value
                    fin_v = ws.cell(row=r, column=col + 3).value
                    qty_v = ws.cell(row=r, column=col + 4).value

                    misura_s = _norm_cell_to_str(misura_v).replace(" ", "")
                    spess_s = _norm_cell_to_str(spess_v)

                    if not misura_s and not spess_s:
                        break

                    misura_s = misura_s.replace(",", ".")
                    spess_s = spess_s.replace(",", ".")

                    mat_s = _norm_cell_to_str(mat_v).upper()
                    fin_s = _norm_cell_to_str(fin_v).upper()
                    qty_s = _norm_cell_to_str(qty_v).replace(",", ".")

                    try:
                        qty_n = int(float(qty_s)) if qty_s != "" else 0
                    except Exception:
                        qty_n = 0

                    key = (misura_s, spess_s, mat_s, fin_s)
                    inventory[key].append((location_code, qty_n))
                    debug["rows_loaded"] += 1
                    r += 1

        if not found_any_table:
            debug["discard_reasons"]["no_table_found_in_sheet"] += 1

    debug["unique_keys"] = len(inventory)
    _INVENTORY_CACHE.update({"path": excel_path, "mtime": mtime, "map": dict(inventory), "debug": debug})
    return _INVENTORY_CACHE["map"]

def get_inventory_debug(da_fare_path=None):
    return {
        "database": get_tube_database_debug(da_fare_path),
        "legacy_excel_cache": _INVENTORY_CACHE.get("debug"),
    }

def _spessore_candidates(sp: str):
    sp = str(sp or "").strip().replace(",", ".")
    sps = set([sp])
    try:
        sp_f = float(sp)
        if abs(sp_f - 1.5) < 0.01:
            sps.add("1.6")
        elif abs(sp_f - 1.6) < 0.01:
            sps.add("1.5")
    except Exception:
        pass
    return sps

def _merge_locations(entries):
    merged = defaultdict(int)
    for loc, qty in entries:
        try:
            q = int(qty)
        except Exception:
            q = 0
        merged[loc] += q
    return [(loc, merged[loc]) for loc in sorted(merged.keys())]

def get_locations_for_tube_type(tube_type: str, da_fare_path=None):
    tokens = str(tube_type).split()
    if len(tokens) < 3:
        return []

    size = tokens[0]
    material = tokens[1].upper()
    finish = tokens[2].upper()

    misura_norm, spess_norm = _parse_size_tokens(size)
    misura_norm = misura_norm.replace(" ", "").replace(",", ".")
    spess_norm = spess_norm.replace(",", ".")

    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return []

    return tube_database.get_locations_for_tube(VARIABLES_ROOT, misura_norm, spess_norm, material, finish)

def _tube_identity_from_tube_type(tube_type: str):
    tokens = str(tube_type or "").split()
    if len(tokens) < 3:
        return None

    size = tokens[0]
    material = tokens[1].upper()
    finish = tokens[2].upper()
    misura_norm, spess_norm = _parse_size_tokens(size)
    return {
        "misura": misura_norm.replace(" ", "").replace(",", "."),
        "spessore": spess_norm.replace(",", "."),
        "materiale": material,
        "finitura": finish,
    }

def get_tube_database_positions_for_tube_type(tube_type: str, da_fare_path=None):
    ensure_result = ensure_tube_database(da_fare_path)
    if ensure_result.get("status") != "success":
        return {"status": "error", "message": ensure_result.get("message", "Database Tubi non disponibile."), "positions": []}

    identity = _tube_identity_from_tube_type(tube_type)
    if not identity:
        return {"status": "error", "message": f"Tipo tubo non valido: {tube_type}", "positions": []}

    positions = tube_database.get_position_records_for_tube(
        PROJECT_ROOT,
        identity["misura"],
        identity["spessore"],
        identity["materiale"],
        identity["finitura"],
    )
    return {"status": "success", "positions": positions, "tube": identity}

def decrement_tube_database_position(payload, da_fare_path=None):
    payload = payload or {}
    identity = _tube_identity_from_tube_type(payload.get("tube_type"))
    if not identity:
        return {"status": "error", "message": "Tipo tubo non valido."}

    remove_payload = {
        **identity,
        "source_location": payload.get("source_location"),
        "source_ripiano": payload.get("source_ripiano"),
        "quantita": 1,
    }
    return remove_tube_database_item(remove_payload, da_fare_path)

# --- Nesting ---
def nest_pieces(pieces_to_nest, rod_length=6000):
    """Compatibility wrapper around the authoritative TubeNest backend engine."""
    if not pieces_to_nest:
        return []

    items = []
    for index, piece in enumerate(pieces_to_nest):
        source_id = str(piece.get("id") or piece.get("sourceId") or "")
        instance_key = str(piece.get("instanceKey") or f"{source_id}::{index + 1}")
        items.append({
            "instanceKey": instance_key,
            "sourceId": source_id,
            "length": float(piece["length"]),
            "tubePart": piece.get("tubePart"),
        })

    return tubenest_engine.nest_items_dict(
        items, rod_length=configured_nesting_rod_length(rod_length=rod_length)
    )

# --- Main State Aggregation ---
def nest_piece_instances(piece_instances, rod_length=6000):
    """Nest browser/UI piece instances through the authoritative Python engine."""
    try:
        rods = tubenest_engine.nest_items_dict(
            piece_instances or [],
            rod_length=configured_nesting_rod_length(rod_length=rod_length),
        )
        return {"status": "success", "rods": rods}
    except Exception as exc:
        return {"status": "error", "message": str(exc), "rods": []}


def nest_piece_groups(groups, rod_length=6000, job_id=None):
    """Nest multiple tube-type groups with the geometry-aware optimizer."""
    global _NESTING_SECONDS_PER_PIECE
    request_started = time.perf_counter()
    group_count = sum(len(g.get("pieces") or []) for g in (groups or []))
    _report_nesting_job(
        job_id, "Analisi pezzi", fraction=0.01,
        eta=max(2, group_count * _NESTING_SECONDS_PER_PIECE),
    )
    try:
        config = load_config(silent=True) or {}
        try:
            gap_mm = max(0.0, float(config.get("nesting_gap_mm", 2.0)))
        except (TypeError, ValueError):
            gap_mm = 2.0

        nesting_algorithm = "current"
        rod_length = configured_nesting_rod_length(config, rod_length)

        _load_persistent_nesting_cache()

        result_groups = []
        for group in groups or []:
            group_started = time.perf_counter()
            tube_type = str(group.get("tubeType") or "")
            pieces, sources = _hydrate_group_sources(group)

            validation_started = time.perf_counter()
            unique_sources = set()
            validation_disk_reads = 0
            validation_memory_checks = 0

            for piece in pieces:
                file_path = str(piece.get("filePath") or "").strip()
                file_name = str(
                    piece.get("fileName")
                    or os.path.basename(file_path)
                    or ""
                )
                source_id = str(piece.get("sourceId") or file_path or file_name)
                if source_id in unique_sources:
                    # The same source drawing may represent many quantity
                    # instances; its validation result is identical.
                    continue
                unique_sources.add(source_id)

                part = piece.get("tubePart")
                if isinstance(part, dict):
                    issues = validate_tube_part_data(file_name, part)
                    validation_memory_checks += 1
                elif file_path and os.path.isfile(file_path):
                    issues = _cached_zzx_validation(file_path)
                    validation_disk_reads += 1
                else:
                    issues = []

                if issues:
                    # Mark every instance from this source as opaque nominal
                    # geometry, preserving the existing safety behavior.
                    for candidate in pieces:
                        if str(candidate.get("sourceId") or "") == str(piece.get("sourceId") or ""):
                            candidate["tubePart"] = None

            validation_seconds = time.perf_counter() - validation_started

            signature = _nesting_group_signature(
                tube_type,
                pieces,
                rod_length=rod_length,
                gap_mm=gap_mm,
                dead_zone_mm=400.0,
                algorithm=nesting_algorithm,
            )
            cached = signature in _NESTING_GROUP_CACHE
            cache_generation = _NESTING_CACHE_GENERATION
            initial_estimate = max(
                2.0, len(pieces)*_NESTING_SECONDS_PER_PIECE
            )
            _report_nesting_job(
                job_id, "Calcolo nesting iniziale",
                fraction=0.06, eta=initial_estimate
            )
            optimizer_seconds = 0.0
            parallel_stats = None
            if cached:
                rods = _NESTING_GROUP_CACHE[signature]
            else:
                print(
                    f"[TubeNest START] {tube_type}: pieces={len(pieces)}, "
                    f"sources={len(unique_sources)}, "
                    f"algorithm={nesting_algorithm}",
                    flush=True,
                )
                optimizer_started = time.perf_counter()
                def fast_progress(phase, processed, total):
                    elapsed = time.perf_counter() - optimizer_started
                    frac = min(0.95, (0.08 + .85*float(processed)/max(1, total)))
                    estimate = (
                        max(0.0, elapsed*(1-frac)/max(frac, .01))
                        if processed else initial_estimate
                    )
                    _report_nesting_job(
                        job_id, phase, fraction=frac, eta=estimate,
                        processed=processed, total=total
                    )

                rods = tubenest_engine.optimize_items_dict(
                    pieces,
                    rod_length=rod_length,
                    gap_mm=gap_mm,
                    dead_zone_mm=400.0,
                    algorithm=nesting_algorithm,
                    progress_callback=fast_progress if job_id else None,
                )
                optimizer_seconds = time.perf_counter() - optimizer_started
                parallel_stats = tubenest_engine.get_parallel_stats()
                _cache_nesting_group(signature, rods, generation=cache_generation)

            total_seconds = time.perf_counter() - group_started
            perf = {
                "pieceCount": len(pieces),
                "uniqueSourceCount": len(unique_sources),
                "validationSeconds": round(validation_seconds, 6),
                "optimizerSeconds": round(optimizer_seconds, 6),
                "totalSeconds": round(total_seconds, 6),
                "validationMemoryChecks": validation_memory_checks,
                "validationDiskReads": validation_disk_reads,
                "parallel": parallel_stats,
            }
            if cached:
                perf["backendCacheHit"] = True

            print(
                f"[TubeNest PERF] {tube_type}: pieces={len(pieces)}, "
                f"sources={len(unique_sources)}, validation={validation_seconds:.3f}s "
                f"(memory={validation_memory_checks}, disk={validation_disk_reads}), "
                f"optimizer={optimizer_seconds:.3f}s, total={total_seconds:.3f}s, "
                f"cache={'HIT' if cached else 'MISS'}, "
                f"algorithm={nesting_algorithm}, parallel={parallel_stats}"
            )

            result_groups.append({
                "tubeType": tube_type,
                "rods": rods,
                "optimizer": "geometry-current",
                "nestingAlgorithm": nesting_algorithm,
                "gapMm": gap_mm,
                "cacheHit": cached,
                "signature": signature,
                "performance": perf,
            })

        request_seconds = time.perf_counter() - request_started
        # Feed the next fast ETA with actual duration; no fixed-speed promise.
        if group_count and not all(group.get("cacheHit") for group in result_groups):
            measured = max(.01, request_seconds / group_count)
            _NESTING_SECONDS_PER_PIECE = (
                .7*_NESTING_SECONDS_PER_PIECE + .3*measured
            )
        _report_nesting_job(job_id, "Completato", fraction=1, eta=0, done=True)
        print(
            f"[TubeNest PERF] request total={request_seconds:.3f}s "
            f"groups={len(result_groups)}"
        )
        return {
            "status": "success",
            "groups": result_groups,
            "performance": {"totalSeconds": round(request_seconds, 6)},
        }
    except Exception as exc:
        traceback.print_exc()
        _report_nesting_job(job_id, "Errore", done=True, error=str(exc))
        return {"status": "error", "message": str(exc), "groups": []}


def debug_nesting_group(group, rods, rod_length=6000, focus_rod_number=None):
    """Run an on-demand deep diagnostic for one already-calculated tube group."""
    try:
        config = load_config(silent=True) or {}
        try:
            gap_mm = max(0.0, float(config.get("nesting_gap_mm", 2.0)))
        except (TypeError, ValueError):
            gap_mm = 2.0

        rod_length = configured_nesting_rod_length(config, rod_length)
        pieces = []
        validation_cache = {}
        for raw_piece in (group or {}).get("pieces") or []:
            piece = dict(raw_piece)
            file_path = str(piece.get("filePath") or "").strip()
            if file_path and os.path.isfile(file_path):
                if file_path not in validation_cache:
                    validation_cache[file_path] = bool(validate_zzx_file(file_path))
                if validation_cache[file_path]:
                    piece["tubePart"] = None
            pieces.append(piece)

        report = tubenest_engine.diagnose_items_dict(
            pieces,
            rods or [],
            rod_length=rod_length,
            gap_mm=gap_mm,
            dead_zone_mm=400.0,
            deep_pair_checks=32,
            focus_rod_number=focus_rod_number,
        )
        return {"status": "success", **report}
    except Exception as exc:
        traceback.print_exc()
        return {
            "status": "error",
            "message": str(exc),
            "text": f"Errore durante il debug nesting: {exc}",
        }


# A TD drawing identifier is T + D + 4 digits + one revision letter
# + the final five digits. Only the final five are engraved.
_TEXT_TD_RE = re.compile(r"(?i)(?<![A-Z0-9])TD\d{4}[A-Z](\d{5})(?!\d)")
_TEXT_LENGTH_VARIANT_RE = re.compile(
    r"(?i)(?<![A-Z0-9])L\d+(?:[.,]\d+)?[ \t._-]*([A-Z])(?![A-Z0-9])"
)


def _clean_marking_prod_folder(value):
    name = re.sub(r"\s+", " ", str(value or "").strip())
    if not name:
        return ""
    # Leading 01..12 is only the shipping month in the user's PROD folders.
    name = re.sub(
        r"^(?:0[1-9]|1[0-2])(?=(?:\s|[-_.]|PROD\b))[\s._-]*",
        "",
        name,
        flags=re.IGNORECASE,
    ).strip()
    return name


def _marking_td_codes(value):
    """Find complete TD identifiers in source order (without revision suffixes).

    Keep full identifiers for reliable comparisons: two different drawing
    identifiers can share the same last five digits. Abbreviate only the
    filename-only identifiers immediately before building the marking lines.
    """
    return [match.group(0).upper() for match in _TEXT_TD_RE.finditer(str(value or ""))]


def _abbreviate_marking_td_code(code):
    return f"TD.{str(code)[-5:]}"


def _marking_td_folder_codes(file_path):
    """Return ONLY the first TD-bearing folder below TT, never its children.

    Examples:
      TT/TD0001A00001/TD0002B00002/tube/file.zzx -> TD0001A00001
      TT/profile/TD0002B00002/file.zzx -> TD0002B00002
    Once the first TD folder is found, no TD codes in deeper folders count.
    """
    parts = re.split(r"[\\/]+", str(file_path or "").strip())
    folders = parts[:-1]
    for index, name in enumerate(folders):
        if name.strip().upper() != "TT":
            continue
        for subfolder in folders[index + 1:]:
            codes = _marking_td_codes(subfolder)
            if codes:
                return codes[:1]
        return []
    return []


def _marking_length_variant(file_name, file_path=""):
    """Find an A/B/C... revision directly after L200 or a complete TD code.

    Explicit L200 A (or L200A) wins over a letter adjacent to TD because
    it is closest to the dimension being marked. Ignore the internal letter
    inside TD1234A56789 and words like AISI, DX, SX.
    """
    filename = os.path.splitext(os.path.basename(str(file_name or "")))[0]
    match = _TEXT_LENGTH_VARIANT_RE.search(filename)
    if match:
        return match.group(1).upper()

    for match in _TEXT_TD_RE.finditer(filename):
        remainder = filename[match.end():]
        variant = re.match(
            r"(?i)^[ \t._-]*([A-Z])(?![A-Z0-9])", remainder
        )
        if variant:
            return variant.group(1).upper()

    # The revision may be recorded on the TD folder instead of on the file.
    for part in reversed(os.path.normpath(str(file_path or "")).split(os.path.sep)[:-1]):
        if _TEXT_TD_RE.search(part):
            match = _TEXT_LENGTH_VARIANT_RE.search(part)
            if match:
                return match.group(1).upper()
            for td in _TEXT_TD_RE.finditer(part):
                suffix = re.match(r"(?i)^[ \t._-]*([A-Z])(?![A-Z0-9])", part[td.end():])
                if suffix:
                    return suffix.group(1).upper()
            break
    return ""


def _find_marking_td_code(file_path):
    """Legacy full-folder-code accessor for any external callers."""
    parts = os.path.normpath(str(file_path or "")).split(os.path.sep)
    codes = _marking_td_folder_codes(file_path)
    return codes[0] if codes else ""


def _format_marking_length(value, file_name=""):
    try:
        number = float(value)
    except (TypeError, ValueError):
        match = re.search(
            r"(?i)\bL(\d+(?:[.,]\d+)?)",
            str(file_name or ""),
        )
        if not match:
            return ""
        number = float(match.group(1).replace(",", "."))

    if not math.isfinite(number) or number <= 0:
        return ""
    if abs(number - round(number)) <= 1e-6:
        return str(int(round(number)))
    return f"{number:.3f}".rstrip("0").rstrip(".")


def _resolve_nested_marking_font_path():
    candidates = [
        os.path.join(RESOURCE_ROOT, "assets", "fonts", "romans.shx"),
        os.path.join(VARIABLES_ROOT, "romans.shx"),
        r"C:\Program Files (x86)\Friendess\CypCut\Fonts\romans.shx",
        r"C:\Program Files\Friendess\CypCut\Fonts\romans.shx",
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return ""


def _build_nested_marking_text(segment, config):
    """Build the laser marking in strict PROD / folder TD / file TD / L order.

    Folder TD identifiers are engraved fully. Filename identifiers are short
    (TD.<last five digits>), except when they match a folder TD exactly:
    the already engraved full code is enough. Compare full identifiers to
    avoid confusing distinct codes with the same five-digit suffix.

    Some jobs use a root folder beginning with TD... rather than PROD....
    That root code is the folder TD; there is no PROD engraving for such jobs.
    """
    file_path = str(segment.get("filePath") or "").strip()
    file_name = str(segment.get("fileName") or os.path.basename(file_path))

    main_folder = str(segment.get("mainFolder") or "").strip()
    if not main_folder:
        da_fare = str((config or {}).get("da_fare_path") or "").strip()
        if file_path and da_fare:
            main_folder = get_product_folder_name(file_path, da_fare)

    # A first-level TD job folder replaces PROD and takes priority over any
    # TD-bearing child folder when determining the folder identifier.
    root_td = _TEXT_TD_RE.match(main_folder.lstrip())
    if root_td:
        prod = ""
        folder_codes = [root_td.group(0).upper()]
    else:
        prod = _clean_marking_prod_folder(main_folder)
        folder_codes = _marking_td_folder_codes(file_path)

    # Keep the first occurrence of each full code, regardless of whether the
    # filename repeats itself or repeats the folder TD. Preserve original
    # ordering of different filename codes.
    folder_codes = list(dict.fromkeys(folder_codes))
    file_codes = []
    seen_codes = set(folder_codes)
    for code in _marking_td_codes(file_name):
        if code not in seen_codes:
            file_codes.append(code)
            seen_codes.add(code)

    length = _format_marking_length(segment.get("length"), file_name)
    variant = _marking_length_variant(file_name, file_path)

    missing = []
    if not prod and not folder_codes:
        missing.append("PROD o TD cartella")
    if not length:
        missing.append("lunghezza")
    if missing:
        raise ValueError(
            f"{file_name}: impossibile creare la marcatura testo; "
            f"manca {', '.join(missing)}."
        )

    lines = ([prod] if prod else [])
    lines.extend(folder_codes)
    lines.extend(_abbreviate_marking_td_code(code) for code in file_codes)
    lines.append(f"L{length}" + (f" {variant}" if variant else ""))
    return "\n".join(lines)


def nest_locked_rod_sequence(payload):
    """Fit the existing locked-rod order; do not move pieces across rods."""
    try:
        raw = (payload or {}).get("segments") or []
        if not raw:
            return {"status": "error", "message": "Verga bloccata vuota."}
        group = {
            "tubeType": str((payload or {}).get("tubeType") or ""),
            "sources": (payload or {}).get("sources") or {},
            "pieces": raw,
        }
        pieces, _ = _hydrate_group_sources(group)
        if any(not isinstance(piece.get("tubePart"), dict) for piece in pieces):
            return {
                "status": "error",
                "message": "Geometria ZZX mancante per uno o più pezzi. Impossibile validare il nesting.",
            }
        for piece in pieces:
            file_name = str(piece.get("fileName") or piece.get("filePath") or "ZZX")
            problems = validate_tube_part_data(file_name, piece["tubePart"])
            if problems:
                return {
                    "status": "error",
                    "message": f"Geometria non valida per {file_name}: {problems}",
                }
        config = load_config(silent=True) or {}
        gap = max(0.0, float(config.get("nesting_gap_mm", 2.0)))
        rod = tubenest_engine.optimize_locked_sequence_dict(
            pieces,
            rod_length=configured_nesting_rod_length(
                config, float((payload or {}).get("rodLength") or 6000.0)
            ),
            gap_mm=gap,
            dead_zone_mm=400.0,
        )
        return {"status": "success", "rod": rod}
    except Exception as exc:
        print("[TubeNest LOCKED] Failed:", str(exc), flush=True)
        traceback.print_exc()
        return {"status": "error", "message": str(exc)}


def export_locked_rod_zzx(payload):
    """Export one locked UI rod as a structurally validated multi-segment ZZX."""
    try:
        config = load_config(silent=True) or {}
        output_dir = str(config.get("nested_zzx_output_dir") or "").strip()
        if not output_dir:
            return {
                "status": "error",
                "message": "Imposta prima la cartella 'ZZX verghe annidate' nelle Impostazioni.",
            }

        segments = [
            dict(segment)
            for segment in ((payload or {}).get("segments") or [])
        ]
        if not segments:
            return {"status": "error", "message": "La verga bloccata non contiene pezzi."}

        text_marking_enabled = bool(
            config.get("nested_text_marking_enabled", False)
        )
        round_text_head_motion_enabled = bool(
            config.get("nested_round_text_head_motion_enabled", True)
        )
        try:
            text_marking_min_height_mm = float(
                config.get("nested_text_marking_min_height_mm", 2.0)
            )
        except (TypeError, ValueError):
            text_marking_min_height_mm = 2.0
        if not math.isfinite(text_marking_min_height_mm):
            text_marking_min_height_mm = 2.0
        try:
            text_marking_height_mm = float(
                config.get("nested_text_marking_height_mm", 5.0)
            )
        except (TypeError, ValueError):
            text_marking_height_mm = 5.0
        text_marking_height_mm = min(
            10.0,
            max(1.0, text_marking_height_mm),
        )
        text_marking_min_height_mm = min(
            text_marking_height_mm, max(0.5, text_marking_min_height_mm)
        )

        round_tip_marking_mode = str(
            config.get("nested_round_tip_marking_mode") or ""
        ).strip().lower()
        if round_tip_marking_mode not in {"short", "long", "both", "none"}:
            round_tip_marking_mode = (
                "short"
                if config.get("nested_round_tip_marking_enabled", True)
                else "none"
            )
        round_tip_marking_enabled = round_tip_marking_mode != "none"
        try:
            round_tip_marking_length_mm = float(
                config.get("nested_round_tip_marking_length_mm", 20.0)
            )
        except (TypeError, ValueError):
            round_tip_marking_length_mm = 20.0
        round_tip_marking_length_mm = min(
            100.0,
            max(1.0, round_tip_marking_length_mm),
        )

        text_marking_font_path = None
        if text_marking_enabled:
            text_marking_font_path = _resolve_nested_marking_font_path()
            if not text_marking_font_path:
                return {
                    "status": "error",
                    "message": (
                        "Font romans.shx per la marcatura TEXT non trovato. "
                        "Percorsi controllati: risorse ULTRA, Variables, "
                        "Friendess CypCut Fonts."
                    ),
                }
            for segment in segments:
                segment["markingText"] = _build_nested_marking_text(
                    segment,
                    config,
                )

        try:
            gap_mm = max(0.0, float(config.get("nesting_gap_mm", 2.0)))
        except (TypeError, ValueError):
            gap_mm = 2.0

        rod_length = configured_nesting_rod_length(
            config, float((payload or {}).get("rodLength") or 6000.0)
        )
        force_gap_only = bool((payload or {}).get("ignoreCommonLines", False))
        fallback_to_gap = False

        # Work only on a copy of exported placements. The locked UI rod and
        # its cached nesting must remain unchanged by either export mode.
        prepared_segments = segments
        if force_gap_only:
            prepared_segments = tubenest_engine.reflow_export_placements_with_gap(
                segments, gap_mm=gap_mm, rod_length=rod_length,
            )

        def export_prepared(current):
            return tubenest_engine.export_flat_nested_rod_to_directory(
                current,
                output_dir,
                tube_type=str((payload or {}).get("tubeType") or "Tube"),
                rod_id=str((payload or {}).get("rodId") or "rod"),
                rod_length=rod_length,
                gap_mm=gap_mm,
                text_marking_enabled=text_marking_enabled,
                text_marking_height_mm=text_marking_height_mm,
                text_marking_min_height_mm=text_marking_min_height_mm,
                text_marking_font_path=text_marking_font_path,
                round_text_head_motion_enabled=round_text_head_motion_enabled,
                round_tip_marking_enabled=round_tip_marking_enabled,
                round_tip_marking_mode=round_tip_marking_mode,
                round_tip_marking_length_mm=round_tip_marking_length_mm,
                replace_existing_path=(payload or {}).get("existingExportPath"),
            )

        try:
            result = export_prepared(prepared_segments)
        except ValueError as exc:
            if (
                force_gap_only
                or "Shared-cut verification failed after final positioning."
                not in str(exc)
            ):
                raise
            # The initial candidate was proven *not* to be a safe common
            # line by the final ZZX contour/process verifier. NEVER relax
            # that verifier or delete either boundary. Retry by repositioning
            # intact pieces with the configured clearance instead.
            print(
                "[TubeNest EXPORT] Shared boundary rejected; retrying "
                f"with a physical {gap_mm:g} mm gap: {exc}",
                flush=True,
            )
            prepared_segments = tubenest_engine.reflow_export_placements_with_gap(
                segments, gap_mm=gap_mm, rod_length=rod_length,
            )
            result = export_prepared(prepared_segments)
            fallback_to_gap = True

        if force_gap_only or fallback_to_gap:
            result["commonLineGapMode"] = True
            result["commonLineFallback"] = fallback_to_gap
            result["gapUsedMm"] = gap_mm
            result.setdefault("warnings", []).append(
                "Tagli comuni disattivati per questa esportazione; "
                f"contorni completi e margine impostato ({gap_mm:g} mm). "
                "Le posizioni esportate possono differire dal nesting "
                "bloccato visibile. Verificare in TubePro/TubesT."
            )

        return {
            "status": "success",
            **result,
            "safetyNote": (
                "ZZX generato con rappresentazione single-segment a contorni posizionati. "
                "Aprirlo e controllarlo in TubePro/TubesT prima di qualsiasi uso macchina."
            ),
        }
    except Exception as exc:
        traceback.print_exc()
        return {"status": "error", "message": str(exc)}


def archive_locked_rod_export(payload):
    """Move a finished rod's existing ZZX into the output/Fatto folder."""
    try:
        from nested_zzx_files import archive_generated_zzx
        config = load_config(silent=True) or {}
        archived = archive_generated_zzx(
            (payload or {}).get("path"),
            config.get("nested_zzx_output_dir"),
            (payload or {}).get("rodId"),
        )
        return {"status": "success", "path": archived}
    except Exception as exc:
        print("[TubeNest ARCHIVE] " + str(exc), flush=True)
        return {"status": "error", "message": str(exc)}


def drag_locked_rod_export(payload, native_control=None):
    """Offer the actual generated ZZX as a native Windows filesystem file.

    When the pywebview native WinForms control is available, prefer its
    Control.DoDragDrop(FileDrop), which owns the OLE gesture and feedback.
    The older Shell IShellItem path is only a fallback for other backends.
    Never silently turn a failed native drag into a successful import.
    """
    from zzx_drag_trace import trace
    trace("LOGIC.enter", nativeControl=native_control is not None,
          rodId=(payload or {}).get("rodId"))
    try:
        config = load_config(silent=True) or {}
        path = (payload or {}).get("path")
        output = config.get("nested_zzx_output_dir")
        rod_id = (payload or {}).get("rodId")
        trace("LOGIC.paths", path=path, outputDir=output, rodId=rod_id)
        if native_control is not None:
            trace("LOGIC.backend", name="winforms_filedrop")
            from zzx_winforms_drag import drag_zzx_via_winforms
            outcome = drag_zzx_via_winforms(
                path, output, rod_id, native_control,
            )
        else:
            trace("LOGIC.backend", name="shell_fallback")
            from nested_zzx_files import drag_generated_zzx
            outcome = drag_generated_zzx(path, output, rod_id)
        trace("LOGIC.result", result=outcome)
        print(
            "[TubeNest FILE DRAG] "
            f"status={outcome.get('status')}, "
            f"reason={outcome.get('reason')}, "
            f"backend={outcome.get('backend')}, "
            f"effect={outcome.get('effect')}",
            flush=True,
        )
        return outcome
    except Exception as exc:
        trace("LOGIC.error", error=repr(exc))
        print("[TubeNest FILE DRAG] " + str(exc), flush=True)
        return {"status": "error", "message": str(exc)}


# Derived ZZX metadata is stored under local AppData, never in a Git repo or
# user-selected Variables folder. Its parser revision is bound to source code.
# The cache automatically invalidates edited/moved ZZX files by mtime + size.
_STARTUP_METADATA_CACHE = None


def _startup_parser_revision():
    digest = hashlib.sha256()
    source_dir = os.path.join(PROJECT_ROOT, "tubenest_engine")
    for module in (
        "archive.py", "bcmp.py", "domain.py", "geometry.py",
        "models.py", "reader.py", "toolpath.py", "validation.py",
    ):
        file_path = os.path.join(source_dir, module)
        try:
            with open(file_path, "rb") as stream:
                digest.update(module.encode("ascii"))
                digest.update(stream.read())
        except OSError:
            pass
    if IS_FROZEN:
        try:
            stat = os.stat(sys.executable)
            digest.update(str((stat.st_size, stat.st_mtime_ns)).encode("ascii"))
        except OSError:
            pass
    return digest.hexdigest()


def _startup_metadata_cache():
    global _STARTUP_METADATA_CACHE
    if _STARTUP_METADATA_CACHE is None:
        _STARTUP_METADATA_CACHE = StartupZzxIndex(
            os.path.join(APP_DATA_PATH, "startup_zzx_index.json.gz"),
            parser_revision=_startup_parser_revision(),
        )
    return _STARTUP_METADATA_CACHE


def scan_work_files(da_fare_path):
    """Enumerate each work-tree path just once for all startup screens.

    Retain 'fatto' ZZX paths: unmatched-IGS detection intentionally uses
    completed drawings to avoid false 'missing' warnings. Filtering for
    the active tube list happens separately in get_current_state().
    """
    result = {"zzx": [], "igs": []}
    if not da_fare_path or not os.path.isdir(da_fare_path):
        return result
    for root, _dirs, filenames in os.walk(da_fare_path):
        for name in filenames:
            lowered = name.lower()
            if lowered.endswith(".zzx"):
                result["zzx"].append(os.path.join(root, name))
            elif lowered.endswith((".igs", ".iges")):
                result["igs"].append(os.path.join(root, name))
    return result


def _skip_ignored_zzx(file_path, root_path, ignore_list):
    relative_dir = os.path.relpath(os.path.dirname(file_path), root_path)
    if relative_dir == ".":
        return False
    return any(
        component.casefold() in ignore_list
        for component in relative_dir.split(os.path.sep)
    )


def get_current_state(da_fare_path, *, file_index=None):
    config = load_config(silent=True) or {}
    ignore_list = {
        str(folder).strip().casefold()
        for folder in config.get("ignore_folders", [])
        if str(folder).strip()
    }
    if not da_fare_path or not os.path.isdir(da_fare_path):
        return []

    started = time.perf_counter()
    file_index_created_here = file_index is None
    if file_index_created_here:
        file_index = scan_work_files(da_fare_path)
    cache = _startup_metadata_cache()
    hits_before, misses_before = cache.hits, cache.misses

    all_pieces = []
    for file_path in file_index["zzx"]:
        if _skip_ignored_zzx(file_path, da_fare_path, ignore_list):
            continue
        file = os.path.basename(file_path)
        product_folder = get_product_folder_name(file_path, da_fare_path)
        size, material, finish = extract_tube_info(file)
        length, total_qty, completed_qty = extract_length_and_quantity_enhanced(file_path)
        if length is None or total_qty is None:
            continue

        try:
            geometry_result = cache.get(
                file_path, "geometry",
                lambda path=file_path: tubenest_engine.describe_zzx(path),
            )
        except OSError as exc:
            geometry_result = {"status": "error", "error": str(exc)}
        piece_data = {
            "id": str(uuid.uuid4()),
            "logicalKey": make_logical_piece_key(file_path, da_fare_path),
            "filePath": file_path,
            "fileName": file,
            "mainFolder": product_folder,
            "tubeType": f"{size} {material} {finish}",
            "length": length,
            "totalQuantity": total_qty,
            "completedQuantity": completed_qty,
            "quantityNeeded": max(0, total_qty - completed_qty),
            "geometryStatus": geometry_result.get("status", "error"),
        }
        if geometry_result.get("status") == "ok":
            piece_data["geometry"] = geometry_result.get("document")
            try:
                part_result = cache.get(
                    file_path, "parts",
                    lambda path=file_path: tubenest_engine.describe_tube_parts(path),
                )
            except OSError as exc:
                part_result = {"status": "error", "error": str(exc)}
            piece_data["tubePartStatus"] = part_result.get("status", "error")
            if part_result.get("status") == "ok":
                parts = part_result.get("parts", [])
                piece_data["tubeParts"] = parts
                if len(parts) == 1:
                    piece_data["tubePart"] = parts[0]
            else:
                piece_data["tubePartError"] = part_result.get(
                    "error", "Unknown TubePart error"
                )
        else:
            piece_data["geometryError"] = geometry_result.get(
                "error", "Unknown ZZX parser error"
            )
        all_pieces.append(piece_data)

    # Even across renames / 'fatto' moves, old metadata must not be reused.
    # Keep completed-file validation entries too; the warning scanner needs
    # them even though active nesting never displays the archived files.
    cache.prune_to_paths(file_index["zzx"])
    # The app immediately performs its validation pass using this same
    # index, which saves geometry + validation together in one compressed
    # write. Direct callers without a shared index still persist here.
    if file_index_created_here:
        cache.save()

    grouped_tubes = defaultdict(list)
    for piece in all_pieces:
        grouped_tubes[piece["tubeType"]].append(piece)

    print(
        "[TubeNest STARTUP] "
        f"files={len(file_index['zzx'])} active={len(all_pieces)} "
        f"cache_hits={cache.hits - hits_before} "
        f"parsed={cache.misses - misses_before} "
        f"elapsed={time.perf_counter()-started:.2f}s",
        flush=True,
    )
    # Geometry-aware plans are still calculated lazily when the user opens
    # a group. No cached metadata is trusted without its file signature.
    return [
        {"tubeType": tube_type, "pieces": pieces, "rods": []}
        for tube_type, pieces in grouped_tubes.items()
    ]


def find_zzx_validation_issues(da_fare_path, *, file_index=None):
    """Return validation issues, rechecking only changed ZZX files."""
    if not da_fare_path or not os.path.isdir(da_fare_path):
        return []

    config = load_config(silent=True) or {}
    ignore_list = {
        str(folder).strip().casefold()
        for folder in config.get("ignore_folders", [])
        if str(folder).strip()
    }
    if file_index is None:
        file_index = scan_work_files(da_fare_path)
    cache = _startup_metadata_cache()
    issues = []

    for file_path in file_index["zzx"]:
        if _skip_ignored_zzx(file_path, da_fare_path, ignore_list):
            continue
        filename = os.path.basename(file_path)
        try:
            file_issues = cache.get(
                file_path, "validation",
                lambda path=file_path: validate_zzx_file(path),
            )
        except OSError as exc:
            file_issues = [{
                "type": "read_error",
                "message": f"Impossibile leggere ZZX: {exc}",
            }]
        for issue in file_issues or []:
            issues.append({
                "filePath": file_path,
                "fileName": filename,
                "relativePath": os.path.relpath(file_path, da_fare_path),
                "mainFolder": get_product_folder_name(file_path, da_fare_path),
                "type": issue.get("type", "unknown"),
                "message": issue.get("message", "Controllare il file ZZX."),
                **{k: v for k, v in issue.items()
                   if k not in {"type", "message"}},
            })
    cache.save()
    issues.sort(key=lambda item: (item["relativePath"].lower(), item["type"]))
    return issues


def _normalized_cut_stem(filename):
    return _stable_cut_stem(filename)


def _quantity_independent_stem(filename):
    """Preserve all drawing identifiers except explicit Npz quantity tokens."""
    stem = _normalized_cut_stem(filename)
    return re.sub(r"(?<![a-z0-9])\d+\s*pz\b", "{qty}pz", stem, flags=re.IGNORECASE)


def _quantity_tokens(filename):
    return tuple(re.findall(r"(?<![a-z0-9])(\d+)\s*pz\b", _normalized_cut_stem(filename), flags=re.IGNORECASE))


def _expected_zzx_name_for_igs(filename):
    name_part, _ = os.path.splitext(os.path.basename(filename))
    if name_part.lower().endswith(".zzx"):
        return name_part
    return f"{name_part}.zzx"


def _product_scope_for_path(file_path, base_path):
    try:
        relative_path = os.path.relpath(os.path.dirname(file_path), base_path)
    except ValueError:
        return os.path.dirname(file_path)

    first_part = relative_path.split(os.path.sep)[0]
    # When the scanner is run on an inner work folder (e.g. as part of
    # archiving), its first child may be IGS itself, while the matching ZZX
    # lives in that folder's sibling 'fatto'. IGS is not a product scope.
    if first_part.casefold() in ("", ".", "igs"):
        return os.path.normpath(base_path)
    return os.path.normpath(os.path.join(base_path, first_part))


def _is_fatto_folder_name(name):
    normalized = re.sub(r"\s+", " ", str(name or "").strip().lower())
    return normalized == "fatto" or normalized.endswith(" - fatto")


def _path_contains_fatto_folder(path):
    parts = os.path.normpath(str(path or "")).split(os.path.sep)
    return any(_is_fatto_folder_name(part) for part in parts)


def find_unmatched_igs_files(da_fare_path, *, file_index=None):
    """Return real missing ZZX and nonblocking quantity-only name differences.

    A quantity-only difference is detected only when *all other filename
    characters* are identical after whitespace normalization. Matches never
    escape the existing product scope. A quantity-different ZZX is NOT an
    invitation to overwrite or automatically regenerate it.
    """
    if not da_fare_path or not os.path.isdir(da_fare_path):
        return []
    if _path_contains_fatto_folder(da_fare_path):
        return []

    zzx_by_stem = defaultdict(list)
    zzx_by_quantity_independent_stem = defaultdict(list)
    igs_files = []
    if file_index is None:
        file_index = scan_work_files(da_fare_path)

    for file_path in file_index["zzx"]:
        filename = os.path.basename(file_path)
        path = os.path.normpath(file_path)
        zzx_by_stem[_normalized_cut_stem(filename)].append(path)
        zzx_by_quantity_independent_stem[
            _quantity_independent_stem(filename)
        ].append(path)

    for file_path in file_index["igs"]:
        if not _path_contains_fatto_folder(os.path.dirname(file_path)):
            igs_files.append(os.path.normpath(file_path))

    unmatched = []
    for igs_path in igs_files:
        stem = _normalized_cut_stem(igs_path)
        scope = _product_scope_for_path(igs_path, da_fare_path)
        in_product = lambda candidate: os.path.commonpath([scope, candidate]) == scope
        if any(in_product(candidate) for candidate in zzx_by_stem.get(stem, [])):
            continue

        quantity_matches = [
            candidate
            for candidate in zzx_by_quantity_independent_stem.get(
                _quantity_independent_stem(igs_path), []
            )
            if in_product(candidate)
            and _quantity_tokens(candidate)
            and _quantity_tokens(igs_path)
            and _quantity_tokens(candidate) != _quantity_tokens(igs_path)
        ]
        item = {
            "filePath": igs_path,
            "fileName": os.path.basename(igs_path),
            "relativePath": os.path.relpath(igs_path, da_fare_path),
            "mainFolder": get_product_folder_name(igs_path, da_fare_path),
            "expectedZzxName": _expected_zzx_name_for_igs(igs_path),
        }
        if quantity_matches:
            candidate = sorted(quantity_matches, key=str.casefold)[0]
            item.update({
                "type": "quantity_mismatch",
                "matchedZzxPath": candidate,
                "matchedZzxName": os.path.basename(candidate),
                "message": "Solo la quantità (NpZ) nel nome è diversa.",
            })
        else:
            item["type"] = "missing"
        unmatched.append(item)

    unmatched.sort(key=lambda item: (item["relativePath"].casefold(), item["type"]))
    return unmatched


def _igs_conversion_destination(igs_path):
    """Return (destination ZZX, required IGS source path).

    When not already directly inside a folder named IGS, create/use a sibling
    IGS folder and relocate only the explicitly selected source file.
    """
    from pathlib import Path

    source = Path(igs_path)
    folder = source.parent
    if folder.name.casefold() == "igs":
        return folder.parent / (source.stem + ".zzx"), source
    existing = next(
        (entry for entry in folder.iterdir() if entry.is_dir() and entry.name.casefold() == "igs"),
        None,
    )
    igs_dir = existing if existing is not None else folder / "IGS"
    return folder / (source.stem + ".zzx"), igs_dir / source.name


def convert_missing_igs_files_to_zzx(da_fare_path, file_paths=None):
    """Convert missing drawings in bulk, with safe folder layout and rollback.

    Only scanner-confirmed missing sources beneath the active work tree are
    eligible. Never overwrite any destination or overwrite an existing IGS.
    A failed conversion restores the original source if it was moved.
    """
    root = os.path.abspath(str(da_fare_path or ""))
    if not os.path.isdir(root):
        return {"status": "error", "message": "Cartella DA FARE non disponibile.", "results": []}

    missing = {
        os.path.normcase(os.path.abspath(item["filePath"])): item
        for item in find_unmatched_igs_files(root)
        if item.get("type") == "missing"
    }
    requested = list(file_paths) if file_paths is not None else [
        item["filePath"] for item in missing.values()
    ]
    # Explicit selection may come from the browser; never trust arbitrary paths.
    if file_paths is not None and any(
        os.path.normcase(os.path.abspath(str(path))) not in missing
        for path in requested
    ):
        return {"status": "error", "message": "Uno o più IGS non sono più tra i file mancanti.", "results": []}

    return _convert_igs_files_with_layout(requested, overwrite=False)


def convert_selected_igs_files_to_zzx(file_paths, overwrite=False):
    """Organize explicitly selected IGS (including outside DA FARE) before export."""
    return _convert_igs_files_with_layout(file_paths or [], overwrite=overwrite)


def _convert_igs_files_with_layout(file_paths, overwrite=False):
    """Safe, order-preserving conversion for both selection and missing repair."""
    paths = [os.path.abspath(str(value)) for value in file_paths if str(value).strip()]
    results = [None] * len(paths)
    pending = []
    seen_source = set()
    seen_output = set()
    for index, source in enumerate(paths):
        key = os.path.normcase(source)
        if key in seen_source:
            results[index] = {
                "status": "error", "sourcePath": source,
                "message": "File IGS selezionato più volte.",
            }
            continue
        seen_source.add(key)
        try:
            if not os.path.isfile(source):
                raise FileNotFoundError(source)
            if os.path.splitext(source)[1].lower() not in {".igs", ".iges"}:
                raise ValueError("Sono accettati soltanto file IGS / IGES.")
            destination, moved_source = _igs_conversion_destination(source)
            dest_key = os.path.normcase(os.path.abspath(str(destination)))
            if dest_key in seen_output:
                raise FileExistsError(f"Due IGS producono lo stesso ZZX: {destination}")
            seen_output.add(dest_key)

            if destination.exists() and not overwrite:
                results[index] = {
                    "status": "exists", "sourcePath": source,
                    "outputPath": str(destination),
                    "message": "ZZX già presente, nessun file spostato o sovrascritto.",
                }
                continue

            if os.path.normcase(os.path.abspath(str(moved_source))) != key:
                if moved_source.exists():
                    raise FileExistsError(
                        f"IGS già presente nella cartella di destinazione: {moved_source}"
                    )
                moved_source.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(source, str(moved_source))
            pending.append((index, source, str(moved_source), str(destination)))
        except Exception as exc:
            results[index] = {
                "status": "error", "sourcePath": source, "message": str(exc),
            }

    workers = 0
    elapsed = 0.0
    if pending:
        batch = convert_igs_files_to_zzx(
            [entry[2] for entry in pending],
            overwrite=overwrite,
            output_paths=[entry[3] for entry in pending],
        )
        workers = batch.get("workersUsed", 0)
        elapsed = batch.get("elapsedSeconds", 0.0)
        converted = batch.get("results") or []
        for position, (index, original, igs_path, destination) in enumerate(pending):
            result = dict(converted[position] or {}) if position < len(converted) else {
                "status": "error",
                "message": batch.get("message") or "Nessun risultato dal convertitore.",
            }
            result["originalSourcePath"] = original
            result["sourcePath"] = igs_path
            result["outputPath"] = destination
            if result.get("status") != "success" and os.path.normcase(original) != os.path.normcase(igs_path):
                try:
                    if os.path.exists(original):
                        raise FileExistsError(
                            "Percorso originale occupato: ripristino manuale necessario."
                        )
                    shutil.move(igs_path, original)
                    result["sourcePath"] = original
                    result["sourceRestored"] = True
                except Exception as exc:
                    result["message"] = (
                        f'{result.get("message", "Conversione fallita")} '
                        f'(Ripristino IGS fallito: {exc})'
                    )
            results[index] = result

    results = [item for item in results if item is not None]
    return {
        "status": "success", "results": results,
        "workersUsed": workers, "elapsedSeconds": elapsed,
        "converted": sum(1 for item in results if item.get("status") == "success"),
        "existing": sum(1 for item in results if item.get("status") == "exists"),
        "errors": sum(1 for item in results if item.get("status") == "error"),
    }


# --- File System Logic ---
def _rename_with_final_count(file_path, new_count):
    directory = os.path.dirname(file_path)
    filename = os.path.basename(file_path)
    base_name = re.sub(r'\s*\(\s*fatti\s+\d+\s*\)', '', filename, flags=re.IGNORECASE).strip()
    name_part, ext_part = os.path.splitext(base_name)
    if new_count > 0:
        new_filename = f"{name_part.strip()} (fatti {new_count}){ext_part}"
    else:
        new_filename = f"{name_part.strip()}{ext_part}"
    new_path = os.path.join(directory, new_filename)
    if file_path != new_path and os.path.exists(file_path):
        os.rename(file_path, new_path)
    return new_path, new_filename

def _is_folder_completed(directory, da_fare_path=None):
    for root, dirs, files in os.walk(directory):
        if _path_contains_fatto_folder(root):
            dirs[:] = []
            continue
        dirs[:] = [child for child in dirs if not _is_fatto_folder_name(child)]
        if any(f.lower().endswith('.zzx') for f in files):
            return False
    # Quantity-only filename differences are informational, not missing
    # drawings, and must not block the existing automatic archive workflow.
    if any(item.get("type") == "missing" for item in find_unmatched_igs_files(directory)):
        return False
    return True

def check_and_archive_recursively(start_dir, da_fare_path):
    current_dir, popup_message = start_dir, None
    while True:
        if os.path.normpath(current_dir) == os.path.normpath(da_fare_path):
            break
        if not _is_folder_completed(current_dir, da_fare_path):
            break

        dir_name, parent_dir = os.path.basename(current_dir), os.path.dirname(current_dir)

        if dir_name.lower() == 'tt':
            new_name = "TT - Fatto"
            destination = os.path.join(parent_dir, new_name)
            if not os.path.exists(destination):
                os.rename(current_dir, destination)
                prod_folder = get_product_folder_name(destination, da_fare_path)
                popup_message = f"Completato! La cartella 'TT' per '{prod_folder}' è stata rinominata."
            break

        fatto_dir = os.path.join(parent_dir, 'fatto')
        os.makedirs(fatto_dir, exist_ok=True)
        destination = os.path.join(fatto_dir, dir_name)
        if os.path.exists(destination):
            destination = f"{destination}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        shutil.move(current_dir, destination)
        current_dir = parent_dir
    return popup_message

def mark_piece_fatto(file_path, da_fare_path, final_count=None):
    try:
        if final_count is None:
            _, final_count, _ = extract_length_and_quantity_enhanced(file_path)
        updated_path, updated_filename = _rename_with_final_count(file_path, final_count)
        directory = os.path.dirname(updated_path)

        fatto_folder = os.path.join(directory, 'fatto')
        os.makedirs(fatto_folder, exist_ok=True)

        destination = os.path.join(fatto_folder, updated_filename)
        shutil.move(updated_path, destination)

        popup_message = check_and_archive_recursively(directory, da_fare_path)
        return {"status": "success", "finalPath": destination, "popup_message": popup_message}
    except FileNotFoundError:
        return {"status": "skipped", "message": "File not found"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

def update_piece_completion(file_path, new_completed_count):
    try:
        updated_path, _ = _rename_with_final_count(file_path, new_completed_count)
        return {"status": "success", "finalPath": updated_path}
    except Exception as e:
        return {"status": "error", "message": str(e)}

def process_quantity_update(file_path, new_completed_count, da_fare_path):
    try:
        _, total_quantity, _ = extract_length_and_quantity_enhanced(file_path)
        if total_quantity is None:
            return {"status": "error", "message": "Could not determine total quantity from filename."}

        if new_completed_count >= total_quantity:
            print(f"Quantity met for {os.path.basename(file_path)}. Marking as 'fatto'.")
            return mark_piece_fatto(file_path, da_fare_path, new_completed_count)
        else:
            print(f"Quantity not met for {os.path.basename(file_path)}. Updating count only.")
            return update_piece_completion(file_path, new_completed_count)
    except Exception as e:
        traceback.print_exc()
        return {"status": "error", "message": str(e)}

def process_rod_completion(rod_pieces_data, da_fare_path):
    id_to_final_path, popup_message = {}, None
    ids_on_rod = [p['id'] for p in rod_pieces_data]
    counts_on_rod = Counter(ids_on_rod)
    unique_pieces_to_process = {p['id']: p for p in rod_pieces_data}.values()

    for piece in unique_pieces_to_process:
        try:
            new_completed_total = piece['completedQuantity'] + counts_on_rod[piece['id']]
            response = process_quantity_update(piece['filePath'], new_completed_total, da_fare_path)
            if response and response.get("status") == "success":
                id_to_final_path[piece['id']] = response.get("finalPath")
                if response.get("popup_message"):
                    popup_message = response["popup_message"]
        except Exception as e:
            return {"status": "error", "message": f"Failed on {piece['fileName']}: {e}"}

    pieces_for_history_log = []
    for piece_data in rod_pieces_data:
        log_entry = piece_data.copy()
        if id_to_final_path.get(log_entry['id']):
            log_entry['filePath'] = id_to_final_path[log_entry['id']]
        pieces_for_history_log.append(log_entry)

    history_data = load_history()
    new_history_entry = {
        "rodId": str(uuid.uuid4()),
        "completionDate": datetime.now().isoformat(),
        "tubeType": pieces_for_history_log[0]['tubeType'],
        "pieces": pieces_for_history_log
    }
    history_data.append(new_history_entry)
    save_history(history_data)

    return {"status": "success", "message": "Processed rod", "popup_message": popup_message}

def _resolve_locked_segment_path(segment, da_fare_path):
    candidates = [
        segment.get("currentFilePath"),
        segment.get("filePath"),
    ]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate

    logical_key = segment.get("logicalKey")
    if not logical_key or not da_fare_path or not os.path.isdir(da_fare_path):
        return candidates[0] or candidates[1]

    for root, _, files in os.walk(da_fare_path):
        for file in files:
            if not file.lower().endswith(".zzx"):
                continue
            candidate = os.path.join(root, file)
            if make_logical_piece_key(candidate, da_fare_path) == logical_key:
                return candidate
    return candidates[0] or candidates[1]

def process_locked_segments_completion(segments, da_fare_path):
    segments = [seg for seg in (segments or []) if seg and not seg.get("done")]
    if not segments:
        return {"status": "success", "segments": {}, "message": "Nessun pezzo da aggiornare."}

    grouped = defaultdict(list)
    for segment in segments:
        path = _resolve_locked_segment_path(segment, da_fare_path)
        if not path:
            return {"status": "error", "message": "Percorso file mancante per un pezzo bloccato."}
        grouped[path].append(segment)

    updates = {}
    popup_message = None
    for file_path, path_segments in grouped.items():
        if not os.path.exists(file_path):
            return {"status": "error", "message": f"File non trovato: {file_path}"}

        _, total_quantity, completed_quantity = extract_length_and_quantity_enhanced(file_path)
        if total_quantity is None:
            return {"status": "error", "message": f"Quantita non leggibile dal nome file: {os.path.basename(file_path)}"}

        new_completed_total = completed_quantity + len(path_segments)
        response = process_quantity_update(file_path, new_completed_total, da_fare_path)
        if not response or response.get("status") not in {"success", "skipped"}:
            return {"status": "error", "message": response.get("message", "Errore durante aggiornamento pezzo.") if response else "Errore durante aggiornamento pezzo."}

        final_path = response.get("finalPath") or file_path
        if response.get("popup_message"):
            popup_message = response["popup_message"]
        for segment in path_segments:
            key = segment.get("instanceKey")
            if key:
                updates[key] = {
                    "finalPath": final_path,
                    "fileName": os.path.basename(final_path),
                }

    return {"status": "success", "segments": updates, "popup_message": popup_message}

def log_locked_rod_completion(rod_payload):
    rod_payload = rod_payload or {}
    locked_rod_id = rod_payload.get("rodId")
    segments = rod_payload.get("segments") or []
    if not locked_rod_id or not segments:
        return {"status": "error", "message": "Dati verga bloccata mancanti."}

    history_data = load_history()
    if any(rod.get("lockedRodId") == locked_rod_id for rod in history_data):
        return {"status": "success", "message": "Verga gia presente in cronologia."}

    pieces_for_history_log = []
    for segment in segments:
        file_path = segment.get("currentFilePath") or segment.get("filePath")
        pieces_for_history_log.append({
            "id": segment.get("instanceKey") or str(uuid.uuid4()),
            "logicalKey": segment.get("logicalKey"),
            "filePath": file_path,
            "fileName": os.path.basename(file_path) if file_path else segment.get("fileName", ""),
            "mainFolder": segment.get("mainFolder", ""),
            "tubeType": segment.get("tubeType") or rod_payload.get("tubeType"),
            "length": segment.get("length"),
            "totalQuantity": segment.get("totalQuantity"),
            "completedQuantity": segment.get("completedQuantity"),
            "quantityNeeded": 0,
        })

    new_history_entry = {
        "rodId": str(uuid.uuid4()),
        "lockedRodId": locked_rod_id,
        "completionDate": datetime.now().isoformat(),
        "tubeType": rod_payload.get("tubeType") or pieces_for_history_log[0].get("tubeType"),
        "pieces": pieces_for_history_log,
    }
    history_data.append(new_history_entry)
    save_history(history_data)
    return {"status": "success", "message": "Verga bloccata salvata in cronologia."}

def _unarchive_recursively(start_dir, da_fare_path):
    current_dir = start_dir
    while True:
        if os.path.normpath(current_dir) == os.path.normpath(da_fare_path):
            break

        dir_name, parent_dir = os.path.basename(current_dir), os.path.dirname(current_dir)

        if dir_name.lower() == 'tt - fatto':
            destination = os.path.join(parent_dir, 'TT')
            if not os.path.exists(destination):
                os.rename(current_dir, destination)
                current_dir = destination
            else:
                break

        elif os.path.basename(parent_dir).lower() == 'fatto':
            grandparent_dir = os.path.dirname(parent_dir)
            destination = os.path.join(grandparent_dir, dir_name)
            shutil.move(current_dir, destination)
            current_dir = destination
        else:
            break

def undo_rod_completion(rod_id_to_undo, da_fare_path):
    history_data = load_history()
    rod_to_undo = next((rod for rod in history_data if rod['rodId'] == rod_id_to_undo), None)
    if not rod_to_undo:
        return {"status": "error", "message": "Rod not found in history."}

    ids_on_rod = [p['id'] for p in rod_to_undo['pieces']]
    counts_on_rod = Counter(ids_on_rod)
    unique_pieces_on_rod = {p['id']: p for p in rod_to_undo['pieces']}.values()

    for piece_info in unique_pieces_on_rod:
        try:
            current_path_in_history = piece_info['filePath']
            if not os.path.exists(current_path_in_history):
                continue

            _, total_quantity, current_fatti = extract_length_and_quantity_enhanced(current_path_in_history)
            count_on_this_rod = counts_on_rod[piece_info['id']]
            reverted_count = max(0, current_fatti - count_on_this_rod)

            _, reverted_filename = _rename_with_final_count(current_path_in_history, reverted_count)

            original_directory_of_file = os.path.dirname(os.path.dirname(current_path_in_history))
            final_destination_path = os.path.join(original_directory_of_file, reverted_filename)

            _unarchive_recursively(original_directory_of_file, da_fare_path)

            os.makedirs(os.path.dirname(final_destination_path), exist_ok=True)
            shutil.move(current_path_in_history, final_destination_path)

            if os.path.basename(final_destination_path) != reverted_filename:
                os.rename(final_destination_path, os.path.join(os.path.dirname(final_destination_path), reverted_filename))

            _rename_with_final_count(final_destination_path, reverted_count)

        except Exception as e:
            traceback.print_exc()
            return {"status": "error", "message": f"Failed to undo {piece_info['fileName']}: {e}"}

    updated_history = [rod for rod in history_data if rod['rodId'] != rod_id_to_undo]
    save_history(updated_history)
    return {"status": "success", "message": "Rod successfully reverted."}

def open_file_in_explorer(file_path):
    try:
        normalized_path = os.path.normpath(file_path)
        if not os.path.exists(normalized_path):
            return {"status": "error", "message": f"File does not exist: {normalized_path}"}
        subprocess.run(['explorer', '/select,', normalized_path])
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

# --- History and Summary Functions ---
def get_history_from_log():
    return load_history()

def remove_history_items(rod_ids_to_remove):
    history_data = load_history()
    updated_history = [rod for rod in history_data if rod['rodId'] not in rod_ids_to_remove]
    save_history(updated_history)
    return {"status": "success", "removed_count": len(history_data) - len(updated_history)}

# --- Inventory Search ---
def search_tube_inventory(dimensione, spessore, materiale, finitura, da_fare_path=None):
    try:
        dim = str(dimensione).strip().replace(",", ".").replace(" ", "")
        sp = str(spessore).strip().replace(",", ".")
        mat = str(materiale).upper().strip()
        fin = str(finitura).upper().strip()

        if dim.startswith("Ø") or dim.startswith("ø"):
            dim = dim[1:]

        if not dim or not sp:
            return {"status": "error", "message": "Dimensione o Spessore mancanti."}

        if "x" in dim:
            tube_label = f"{dim}x{sp} {mat} {fin}"
        else:
            tube_label = f"Ø{dim}x{sp} {mat} {fin}"

        ensure_result = ensure_tube_database(da_fare_path)
        if ensure_result.get("status") != "success":
            return {
                "status": "error",
                "message": ensure_result.get("message", "Database Tubi non disponibile."),
            }

        matches = tube_database.get_locations_for_tube(VARIABLES_ROOT, dim, sp, mat, fin)
        total_qty = sum(int(qty or 0) for _, qty in matches)

        lines = [f"[{tube_label}]", "Necessarie: -"]
        if total_qty == 0:
            lines.append("Disponibili: 0 verghe")
        else:
            lines.append(f"Disponibili: {total_qty}V")
            for loc, q in matches:
                lines.append(f"{loc} {q}V")

        return {"status": "success", "text": "\n".join(lines)}

    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la ricerca."}

def search_tube_inventory_by_type(tube_type, da_fare_path=None):
    identity = _tube_identity_from_tube_type(tube_type)
    if not identity:
        return {"status": "error", "message": f"Tipo tubo non valido: {tube_type}"}

    return search_tube_inventory(
        identity["misura"],
        identity["spessore"],
        identity["materiale"],
        identity["finitura"],
        da_fare_path,
    )

# --- Summary generation ---
def generate_summary_text(all_tubes_data, threshold_percent, da_fare_path=None):
    rod_length = 6000.0

    required_map = {}
    for group in all_tubes_data:
        tube_type = group['tubeType']
        rods = group.get('rods', [])
        if not rods:
            continue

        full_rods = 0
        scraps = []

        for rod in rods:
            used_mm = rod_length - rod['remaining']
            if (used_mm / rod_length) * 100.0 >= threshold_percent:
                full_rods += 1
            else:
                scraps.append(int(used_mm))

        required_map[tube_type] = {"full_rods": full_rods, "scraps": scraps}

    sorted_tubes = sorted(required_map.items(), key=lambda item: item[1]['full_rods'], reverse=True)

    lines = [f"Riepilogo Materiale da Prelievo (soglia >{threshold_percent}%):", ""]

    for tube_type, data in sorted_tubes:
        lines.append(f"[{tube_type}]")

        need_parts = []
        if data["full_rods"] > 0:
            need_parts.append(f'{data["full_rods"]}V')
        for scrap_len in sorted(data["scraps"], reverse=True):
            need_parts.append(f"1 spezzone L{scrap_len}")

        lines.append("Necessarie: " + (" + ".join(need_parts) if need_parts else "0V"))

        locations = get_locations_for_tube_type(tube_type, da_fare_path) or []

        nonzero = []
        total_available = 0
        for loc, qty in locations:
            try:
                q = int(qty)
            except Exception:
                q = 0
            if q > 0:
                nonzero.append((loc, q))
                total_available += q

        if total_available == 0:
            lines.append("Disponibili: 0 verghe")
        else:
            lines.append(f"Disponibili: {total_available}V")
            for loc, q in nonzero:
                lines.append(f"{loc} {q}V")

        lines.append("")

    return {"status": "success", "text": "\n".join(lines)}

def save_summary_and_open(summary_text, da_fare_path):
    try:
        filename = f"Riepilogo {datetime.now().strftime('%Y-%m-%d')}.txt"
        output_dir = _get_docx_output_dir_fallback(da_fare_path, "summary_txt_output_dir")
        file_path = os.path.join(output_dir, filename)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(summary_text)
        os.startfile(file_path)
        return {"status": "success", "path": file_path}
    except Exception as e:
        return {"status": "error", "message": str(e)}

# --- DOCX printout generation ---
def _set_section_a4_two_columns(section, space_between_mm=8):
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.left_margin = Mm(10)
    section.right_margin = Mm(10)
    section.top_margin = Mm(10)
    section.bottom_margin = Mm(10)

    sectPr = section._sectPr
    cols = sectPr.xpath('./w:cols')
    if cols:
        cols = cols[0]
    else:
        cols = OxmlElement('w:cols')
        sectPr.append(cols)

    cols.set(qn('w:num'), '2')
    cols.set(qn('w:space'), str(int(space_between_mm * 56.7)))  # approx twips

def _set_keep_flags(paragraph, keep_next=False):
    p = paragraph._p
    pPr = p.get_or_add_pPr()

    keepLines = pPr.find(qn('w:keepLines'))
    if keepLines is None:
        keepLines = OxmlElement('w:keepLines')
        pPr.append(keepLines)

    keepNext = pPr.find(qn('w:keepNext'))
    if keep_next:
        if keepNext is None:
            keepNext = OxmlElement('w:keepNext')
            pPr.append(keepNext)
    else:
        if keepNext is not None:
            pPr.remove(keepNext)

def save_summary_and_open_docx(summary_text, da_fare_path):
    if Document is None:
        return {"status": "error", "message": "python-docx non è installato. Installa 'python-docx' e riprova."}

    try:
        filename = f"Riepilogo Stampa {datetime.now().strftime('%Y-%m-%d')}.docx"
        output_dir = _get_docx_output_dir_fallback(da_fare_path, "summary_docx_output_dir")
        file_path = os.path.join(output_dir, filename)

        doc = Document()
        section = doc.sections[0]
        _set_section_a4_two_columns(section)

        blocks = re.split(r'\n\s*\n', str(summary_text or '').strip())
        blocks = [b.strip() for b in blocks if b.strip()]

        for bi, block in enumerate(blocks):
            lines = [ln.rstrip() for ln in block.splitlines() if ln.strip()]

            # Title line (optional)
            if bi == 0 and lines and lines[0].lower().startswith("riepilogo materiale"):
                title = lines.pop(0)
                p = doc.add_paragraph(title)
                run = p.runs[0] if p.runs else p.add_run(title)
                run.font.size = Pt(16)
                run.bold = True
                _set_keep_flags(p, keep_next=False)
                doc.add_paragraph("")
                if not lines:
                    continue

            header = lines[0] if lines else ""
            is_316 = " 316 " in (" " + header.replace("[", " ").replace("]", " ") + " ")

            paras = []

            p = doc.add_paragraph()
            r = p.add_run(header)
            r.font.size = Pt(20)
            r.bold = True
            if is_316:
                r.italic = True
                r.underline = True
            p.paragraph_format.space_after = Pt(0)
            paras.append(p)

            for ln in lines[1:]:
                p2 = doc.add_paragraph(ln)
                for rr in p2.runs:
                    rr.font.size = Pt(15)
                p2.paragraph_format.space_after = Pt(0)
                paras.append(p2)

            for i, p in enumerate(paras):
                _set_keep_flags(p, keep_next=(i < len(paras) - 1))

            doc.add_paragraph("")

        doc.save(file_path)
        os.startfile(file_path)
        return {"status": "success", "path": file_path}
    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la generazione del DOCX."}

# --- TT DOCX Generator integration ---
_TT_DOCX_MODULE = None


def _load_tt_docx_module():
    """Loads tt_docx_generator.pyw from PROJECT_ROOT (cached)."""
    global _TT_DOCX_MODULE
    if _TT_DOCX_MODULE is not None:
        return _TT_DOCX_MODULE

    tt_path = os.path.join(RESOURCE_ROOT, "tt_docx_generator.pyw")
    if not os.path.exists(tt_path):
        return None

    spec = importlib.util.spec_from_file_location("tt_docx_generator", tt_path)
    if not spec or not spec.loader:
        return None

    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _TT_DOCX_MODULE = mod
    return mod


def _get_docx_output_dir_fallback(da_fare_path=None, config_key=None, output_dir_override=None):
    """Returns the configured writable output folder for an export."""
    cfg = load_config() or {}
    candidates = [output_dir_override]
    if config_key:
        candidates.append(cfg.get(config_key))
    candidates.extend([cfg.get("docx_output_dir"), da_fare_path, PROJECT_ROOT])

    for candidate in candidates:
        out_dir = str(candidate or "").strip()
        if not out_dir:
            continue
        try:
            os.makedirs(out_dir, exist_ok=True)
            return out_dir
        except Exception:
            continue

    return PROJECT_ROOT


def generate_tt_docx_from_dialog():
    import tkinter as tk
    from tkinter import filedialog
    import os
    import traceback

    print("\n--- TT DOCX DEBUG START (MULTI SELECT) ---")

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)

        # Custom multi-folder selection
        selected_folders = []

        while True:
            folder = filedialog.askdirectory(
                title="Select PROD folder (Cancel to finish selection)"
            )

            if not folder:
                break

            if folder not in selected_folders:
                selected_folders.append(folder)

        root.destroy()

        if not selected_folders:
            return {"status": "error", "message": "No folder selected."}

        print("DEBUG: Selected folders =", selected_folders)

        mod = _load_tt_docx_module()
        if mod is None or not hasattr(mod, "generate_docx_for_prod_auto"):
            return {"status": "error", "message": "Generatore DOCX TT non disponibile."}

        output_dir = _get_docx_output_dir_fallback(config_key="tt_docx_output_dir")

        results = []

        for folder in selected_folders:
            print("\n--- Processing folder ---")
            print("Folder:", folder)

            ok, msg = mod.generate_docx_for_prod_auto(
                folder,
                output_dir=output_dir
            )

            print("Result:", ok, msg)

            if not ok:
                return {"status": "error", "message": msg}

            results.append(msg)

        combined_path = None
        combined_error = None
        if len(selected_folders) > 1:
            merged = getattr(mod, "generate_combined_docx_for_prods", None)
            if merged is not None:
                combined_ok, combined_msg = merged(
                    selected_folders, output_dir=output_dir,
                )
                if combined_ok:
                    combined_path = combined_msg
                else:
                    combined_error = combined_msg

        print("--- TT DOCX DEBUG END ---\n")

        output_lines = ["Generated:", *results]
        if combined_path:
            output_lines.extend(["", "Lista combinata:", combined_path])
        if combined_error:
            output_lines.extend(["", "Errore lista combinata:", combined_error])
        return {
            "status": "success",
            "message": "\n".join(output_lines),
            "combined": combined_path,
            "combined_error": combined_error,
        }

    except Exception:
        print("\n!!! TT CRITICAL EXCEPTION !!!")
        traceback.print_exc()
        return {"status": "error", "message": "Unexpected TT DOCX error. See console."}


def generate_tt_docx_from_explorer_selection(da_fare_path=None, combined_only=False):
    """Generate individual and/or cross-PROD packed TT DOCX printouts."""
    try:
        mod = _load_tt_docx_module()
        if mod is None:
            return {"status": "error", "message": "tt_docx_generator.pyw non trovato."}

        get_selected = getattr(mod, "get_selected_folders", None)
        generate_auto = getattr(mod, "generate_docx_for_prod_auto", None)
        if get_selected is None or generate_auto is None:
            return {"status": "error", "message": "Generatore DOCX TT incompleto."}

        selected_folders = get_selected()
        if not selected_folders:
            return {
                "status": "error",
                "message": "Nessuna cartella selezionata in File Explorer. Seleziona una o piu cartelle PROD e riprova.",
            }

        output_dir = _get_docx_output_dir_fallback(da_fare_path, "tt_docx_output_dir")
        generated = []
        failed = []
        valid_folders = []

        if combined_only and len(selected_folders) < 2:
            return {
                "status": "error",
                "message": "Seleziona almeno due cartelle PROD in Esplora file.",
            }

        for folder in selected_folders:
            if combined_only:
                # Do not create unwanted individual DOCX just to obtain the
                # source groups for the merged printout.
                valid_folders.append(folder)
                continue

            ok, msg = generate_auto(folder, output_dir=output_dir)
            if ok:
                generated.append(msg)
                valid_folders.append(folder)
            else:
                failed.append({"folder": folder, "error": msg})

        combined = None
        combined_error = None
        if len(valid_folders) >= 2:
            combined_generator = getattr(
                mod, "generate_combined_docx_for_prods", None,
            )
            if combined_generator is None:
                combined_error = "Generatore lista TT combinata non disponibile."
            else:
                ok, result = combined_generator(
                    valid_folders, output_dir=output_dir,
                )
                if ok:
                    combined = result
                else:
                    combined_error = result

        if combined_only and not combined:
            return {
                "status": "error",
                "message": combined_error or "Lista TT combinata non generata.",
                "generated": generated,
                "failed": failed,
                "save_dir": output_dir,
            }

        if generated or combined:
            return {
                "status": "success",
                "generated": generated,
                "combined": combined,
                "combined_error": combined_error,
                "failed": failed,
                "save_dir": output_dir,
            }

        first_error = failed[0]["error"] if failed else "Nessun file DOCX generato."
        return {
            "status": "error",
            "message": first_error,
            "failed": failed,
            "save_dir": output_dir,
        }

    except Exception:
        traceback.print_exc()
        return {"status": "error", "message": "Errore durante la generazione DOCX TT."}
