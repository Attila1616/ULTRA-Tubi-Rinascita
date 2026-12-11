"""Persistent, immediate diagnostic tracing for native ZZX drag/drop.

Log: %APPDATA%\\TubiNestingManager\\zzx_drag_debug.log
Also prints each event to the TubeNest console. Never let diagnostics
interfere with file generation or the drag itself.
"""
from __future__ import annotations

import logging
import os
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

_TRACE_LOGGER = None
_TRACE_PATH = None
_LOCK = threading.RLock()


def trace_path():
    root = os.environ.get("APPDATA") or str(Path.home())
    return os.path.join(root, "TubiNestingManager", "zzx_drag_debug.log")


def _logger():
    global _TRACE_LOGGER, _TRACE_PATH
    path = trace_path()
    with _LOCK:
        if _TRACE_LOGGER is not None and _TRACE_PATH == path:
            return _TRACE_LOGGER
        os.makedirs(os.path.dirname(path), exist_ok=True)
        logger = logging.getLogger("tubenest.zzx_drag")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        formatter = logging.Formatter(
            "%(asctime)s.%(msecs)03d [pid=%(process)d %(threadName)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        file_handler = RotatingFileHandler(
            path, maxBytes=2_000_000, backupCount=2, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        logger.addHandler(stream)
        _TRACE_LOGGER = logger
        _TRACE_PATH = path
        return logger


def trace(step, **details):
    """Emit every stage to disk and stderr (visible in CMD when attached)."""
    try:
        labels = ["[ZZX DRAG TRACE]", str(step)]
        for key, value in details.items():
            val = repr(value)
            labels.append(f"{key}={val[:480]}")
        _logger().info(" | ".join(labels))
    except Exception as exc:
        # Logging must never block or change production behavior.
        print(f"[ZZX DRAG TRACE] logger failed: {exc}", flush=True)


def trace_from_ui(payload):
    payload = payload if isinstance(payload, dict) else {}
    allowed = (
        "event", "rodId", "reason", "button", "pointerType", "shiftKey",
        "targetClass", "exportStatus", "apiAvailable", "path",
        "responseStatus", "backend", "effect", "error", "durationMs",
    )
    trace("JS." + str(payload.get("event") or "unknown")[:80], **{
        key: payload.get(key) for key in allowed if key in payload
    })
    return {"status": "success", "logPath": trace_path()}
