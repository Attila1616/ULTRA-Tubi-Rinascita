"""Ensure drag trace exists even if the native FileDrop operation never starts."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import zzx_drag_trace as tracer


class DragTracingTests(TestCase):
    def test_ui_events_are_written_to_persistent_log_file(self):
        with TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"APPDATA": folder}):
                try:
                    path = Path(tracer.trace_path())
                    result = tracer.trace_from_ui({
                        "event": "button_pointerdown",
                        "rodId": "locked-test",
                        "targetClass": "zzx-export-ready",
                        "ignored": "not-logged",
                    })
                    self.assertEqual(result["status"], "success")
                    self.assertEqual(result["logPath"], str(path))
                    text = path.read_text(encoding="utf-8")
                    self.assertIn("[ZZX DRAG TRACE]", text)
                    self.assertIn("JS.button_pointerdown", text)
                    self.assertIn("locked-test", text)
                    self.assertNotIn("not-logged", text)
                finally:
                    # Clear handlers so this temporary directory can be removed
                    # on Windows even when a RotatingFileHandler has it open.
                    if tracer._TRACE_LOGGER is not None:
                        for handler in list(tracer._TRACE_LOGGER.handlers):
                            tracer._TRACE_LOGGER.removeHandler(handler)
                            handler.close()
                        tracer._TRACE_LOGGER = None
                        tracer._TRACE_PATH = None

    def test_frontend_and_backend_tracing_hooks_exist(self):
        root = Path(__file__).resolve().parents[1]
        js = (root / "web" / "script.js").read_text(encoding="utf-8")
        app = (root / "app.py").read_text(encoding="utf-8")
        native = (root / "zzx_winforms_drag.py").read_text(encoding="utf-8")
        for stage in (
            "listeners_registered", "document_pointerdown",
            "button_pointerdown", "native_request_scheduled",
            "request_enter", "request_aborted", "bridge_call_before",
            "bridge_call_after", "bridge_exception",
        ):
            self.assertIn(stage, js)
        self.assertIn("def log_zzx_drag_event(self, payload)", app)
        self.assertIn('trace("APP.started"', app)
        self.assertIn('trace("API.Invoke.before")', app)
        self.assertIn('trace("NATIVE.DoDragDrop.start"', native)
        self.assertIn('trace("NATIVE.DoDragDrop.end"', native)


if __name__ == "__main__":
    import unittest
    unittest.main()
