"""Generated nested ZZX lifecycle: same-file safe replacement and Fatto archive."""
import ctypes
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
from unittest import TestCase
from unittest.mock import patch
import nested_zzx_files as native

from nested_zzx_files import (
    archive_generated_zzx,
    checked_export_path,
    drag_generated_zzx,
)
from tubenest_engine import flat_exporter
from tubenest_engine.archive import Archive
import zipfile


class GeneratedFileLifecycleTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.rod_id = "locked-1796906636048-8f6459df7a998"
        self.path = self.root / (
            "Nested_120x120x5_UNKNOWN_2B_" + self.rod_id + "_20261210_135000.zzx"
        )
        self.path.write_bytes(b"old valid ZZX file bytes")

    def test_only_exported_file_of_same_locked_rod_is_authorized(self):
        self.assertEqual(
            checked_export_path(self.path, self.root, self.rod_id),
            self.path.resolve(),
        )
        with self.assertRaisesRegex(ValueError, "non appartiene alla verga"):
            checked_export_path(self.path, self.root, "locked-someone-else")
        with self.assertRaisesRegex(ValueError, "non appartiene alla cartella"):
            checked_export_path(
                self.path,
                self.root / "different",
                self.rod_id,
            )
        wrong = self.root / ("unrelated_" + self.rod_id + ".zzx")
        wrong.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            checked_export_path(wrong, self.root, self.rod_id)
        with self.assertRaises(ValueError):
            checked_export_path(
                self.path, self.root / "Fatto", self.rod_id,
            )

    def test_safe_atomic_replacement_keeps_exact_existing_name(self):
        def generate(_segments, temp, **kwargs):
            self.assertEqual(kwargs["title"], self.path.stem)
            Path(temp).write_bytes(b"new validated ZZX data")
            return {"path": str(temp), "pieceCount": 2}

        with patch.object(flat_exporter, "export_flat_nested_rod", side_effect=generate):
            result = flat_exporter.export_flat_nested_rod_to_directory(
                [], self.root, tube_type="120x120x5 UNKNOWN 2B",
                rod_id=self.rod_id,
                replace_existing_path=str(self.path),
            )
        self.assertTrue(
            Path(result["path"]).samefile(self.path),
            "Windows may canonicalize the parent directory to its 8.3 alias",
        )
        self.assertEqual(self.path.read_bytes(), b"new validated ZZX data")
        self.assertEqual(list(self.root.glob(".zzx-refresh-*")), [])

    def test_reexport_uses_uncreated_path_with_real_exclusive_zip_writer(self):
        # Regression for work-PC error: Archive.write rejects paths created
        # in advance by tempfile.mkstemp ("Refusing to overwrite ...").
        def generate(_segments, destination, **_kwargs):
            destination = Path(destination)
            self.assertFalse(
                destination.exists(),
                "The exclusive ZZX archive writer must receive a nonexistent path",
            )
            Archive({"sentinel.txt": b"real refreshed ZZX archive"}).write(
                destination
            )
            return {"path": str(destination), "pieceCount": 1}

        with patch.object(flat_exporter, "export_flat_nested_rod", side_effect=generate):
            result = flat_exporter.export_flat_nested_rod_to_directory(
                [], self.root, rod_id=self.rod_id,
                replace_existing_path=self.path,
            )

        self.assertTrue(Path(result["path"]).samefile(self.path))
        with zipfile.ZipFile(self.path) as archive:
            self.assertEqual(
                archive.read("sentinel.txt"), b"real refreshed ZZX archive"
            )
        self.assertEqual(list(self.root.glob(".zzx-refresh-*")), [])

    def test_success_without_written_file_keeps_existing_export(self):
        def generate(_segments, destination, **_kwargs):
            self.assertFalse(Path(destination).exists())
            return {"path": str(destination), "pieceCount": 1}

        with patch.object(flat_exporter, "export_flat_nested_rod", side_effect=generate):
            with self.assertRaisesRegex(RuntimeError, "non è stato scritto"):
                flat_exporter.export_flat_nested_rod_to_directory(
                    [], self.root, rod_id=self.rod_id,
                    replace_existing_path=self.path,
                )
        self.assertEqual(
            self.path.read_bytes(), b"old valid ZZX file bytes"
        )
        self.assertEqual(list(self.root.glob(".zzx-refresh-*")), [])

    def test_failed_regeneration_preserves_old_valid_file(self):
        def fail(_segments, temp, **kwargs):
            Path(temp).write_bytes(b"bad incomplete output")
            raise ValueError("Shared-cut verification failed")

        with patch.object(flat_exporter, "export_flat_nested_rod", side_effect=fail):
            with self.assertRaisesRegex(ValueError, "Shared-cut verification"):
                flat_exporter.export_flat_nested_rod_to_directory(
                    [], self.root,
                    rod_id=self.rod_id,
                    replace_existing_path=self.path,
                )
        self.assertEqual(self.path.read_bytes(), b"old valid ZZX file bytes")
        self.assertEqual(list(self.root.glob(".zzx-refresh-*")), [])

    def test_archive_to_fatto_exactly_once_and_never_lose_existing_file(self):
        done = Path(archive_generated_zzx(self.path, self.root, self.rod_id))
        self.assertEqual(done.parent, (self.root / "Fatto").resolve())
        self.assertTrue(done.is_file())
        self.assertFalse(self.path.exists())
        self.assertEqual(done.read_bytes(), b"old valid ZZX file bytes")
        self.assertEqual(
            archive_generated_zzx(done, self.root, self.rod_id),
            str(done),
            "Retry after a restart should not create another copy",
        )
        self.assertEqual(
            archive_generated_zzx(self.path, self.root, self.rod_id),
            str(done),
            "Recover if the file moved but state.json still has the old path",
        )

    def test_collision_in_fatto_does_not_overwrite_prior_file(self):
        fatto = self.root / "Fatto"
        fatto.mkdir()
        (fatto / self.path.name).write_bytes(b"older archived content")
        moved = Path(archive_generated_zzx(
            self.path, self.root, self.rod_id,
        ))
        self.assertNotEqual(moved.name, self.path.name)
        self.assertEqual(moved.read_bytes(), b"old valid ZZX file bytes")
        self.assertEqual((fatto / self.path.name).read_bytes(), b"older archived content")

    def test_unrelated_or_missing_drag_is_rejected(self):
        with self.assertRaises(ValueError):
            drag_generated_zzx(str(self.path), self.root, "locked-other")
        with self.assertRaises(FileNotFoundError):
            drag_generated_zzx(
                str(self.root / (
                    "Nested_120x120x5_" + self.rod_id + "_missing.zzx"
                )),
                self.root, self.rod_id,
            )

    def test_native_shell_object_exposes_cfhdrop_on_windows(self):
        # The same IShellItem/BindToHandler mechanism used by ULTRA-Lamiere.
        # This checks that the actual Shell IDataObject provides file drops.
        if os.name != "nt":
            self.skipTest("Native Windows Shell COM required")
        with native.shell_zzx_file_data(self.path) as (shell, data):
            self.assertTrue(data.value)
            self.assertIsNotNone(shell)

    def test_drag_does_not_start_if_left_button_was_released(self):
        if os.name != "nt":
            self.skipTest("Native Windows Shell COM required")
        # CI does not hold a mouse button; no drag should start or hang.
        with patch.object(native, "shell_zzx_file_data") as data_context:
            from contextlib import contextmanager
            @contextmanager
            def fake_shell_context(_path):
                yield object(), object()
            data_context.side_effect = fake_shell_context
            # This function uses WinDLL('user32') so mock the native user
            # functions without actually starting a mouse drag on CI.
            class DummyFunction:
                def __init__(self, value=0):
                    self.value = value
                def __call__(self, *_a):
                    return self.value
            class DummyUser:
                GetAsyncKeyState = DummyFunction(0)
                ReleaseCapture = DummyFunction(1)
            real_win_dll = native.ctypes.WinDLL
            with patch.object(
                native.ctypes, "WinDLL",
                side_effect=lambda name: DummyUser() if name == "user32" else real_win_dll(name),
            ):
                result = native._drag_zzx_on_current_thread(self.path)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["reason"], "left_mouse_released")

    def test_falls_back_to_sta_when_webview_bridge_is_mta(self):
        if os.name != "nt":
            self.skipTest("Native Windows OLE required")
        threads = []

        def fake_drag(_path):
            threads.append(threading.current_thread().name)
            if len(threads) == 1:
                raise native._OleApartmentModeError("RPC_E_CHANGED_MODE")
            return {"status": "success", "dropped": True, "path": str(_path)}

        with patch.object(native, "_drag_zzx_on_current_thread", side_effect=fake_drag):
            result = native.drag_generated_zzx(self.path, self.root, self.rod_id)
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(threads), 2)
        self.assertNotEqual(threads[0], threads[1])
        self.assertEqual(threads[1], "tubenest-zzx-shell-sta")

    def test_webview_drag_is_marshaled_to_native_winforms_thread(self):
        import app

        invoke_calls = []
        class FakeNativeForm:
            InvokeRequired = True
            def DoDragDrop(self, *_args):
                return 1
            def Invoke(self, callback):
                invoke_calls.append("UI")
                callback()

        api = app.Api.__new__(app.Api)
        api._native_drag_window = SimpleNamespace(native=FakeNativeForm())
        expected = {"status": "success", "dropped": True}
        payload = {"rodId": self.rod_id, "path": str(self.path)}
        with (
            patch.dict(sys.modules, {
                "System": SimpleNamespace(Action=lambda callback: callback),
            }),
            patch.object(app.logic, "drag_locked_rod_export", return_value=expected) as actual,
        ):
            result = api.drag_locked_rod_export(payload)
        self.assertEqual(invoke_calls, ["UI"])
        self.assertEqual(result, expected)
        actual.assert_called_once_with(payload, native_control=api._native_drag_window.native)

    def test_pywebview_registry_finds_native_control_when_window_native_none(self):
        # The photo from the work PC shows nativePresent=False. Older pywebview
        # versions have no Window.native, but do register BrowserForm by uid.
        import app
        fake_form = SimpleNamespace(DoDragDrop=lambda *_: None, InvokeRequired=True)
        pywebview_window = SimpleNamespace(uid="master", native=None)
        browser_class = SimpleNamespace(instances={"master": fake_form})

        api = app.Api.__new__(app.Api)
        api._native_drag_window = pywebview_window
        with patch.dict(sys.modules, {
            "webview.platforms.winforms": SimpleNamespace(BrowserView=browser_class),
        }):
            native = api._resolve_native_zzx_drag_control()
        self.assertIs(native, fake_form)

    def test_native_missing_does_not_invoke_hanging_shell_fallback(self):
        import app
        api = app.Api.__new__(app.Api)
        api._native_drag_window = SimpleNamespace(uid="master", native=None)
        with (
            patch.object(api, "_resolve_native_zzx_drag_control", return_value=None),
            patch.object(app.logic, "drag_locked_rod_export") as old_fallback,
        ):
            result = api.drag_locked_rod_export({
                "rodId": self.rod_id, "path": str(self.path)
            })
        self.assertEqual(result["status"], "error")
        self.assertIn("WinForms", result["message"])
        old_fallback.assert_not_called()

    def test_native_present_prefers_window_native(self):
        import app
        fake_form = SimpleNamespace(DoDragDrop=lambda *_: None, InvokeRequired=False)
        api = app.Api.__new__(app.Api)
        api._native_drag_window = SimpleNamespace(uid="master", native=fake_form)
        self.assertIs(api._resolve_native_zzx_drag_control(), fake_form)

    def test_webview_binding_has_export_persistence_and_native_drop(self):
        app_root = Path(__file__).resolve().parents[1]
        js = (app_root / "web" / "script.js").read_text(encoding="utf-8")
        for marker in (
            "lockedRodExportSignature(rod)",
            "lockedRodExportStatus(rod)",
            "existingExportPath:",
            "archive_locked_rod_export({",
            "drag_locked_rod_export({",
            "handleLockedZzxPointerDown",
             "requestLockedZzxNativeDrag",
            "data-action=\"restore-locked-rod-export-layout\"",
            "zzxExport: rod.zzxExport",
        ):
            self.assertIn(marker, js)
        self.assertIn("zzx-export-ready", js)
        self.assertIn("zzx-export-${exportState}", js)
        self.assertIn("exportState === 'stale'", js)
        self.assertIn('draggable="false"', js)
        self.assertNotIn("handleLockedZzxNativeDragStart", js)
        self.assertNotIn("handleLockedZzxPointerMove", js)
        self.assertIn("event.preventDefault();", js)
        self.assertIn("pointerdown', handleLockedZzxPointerDown", js)
        api_source = (app_root / "app.py").read_text(encoding="utf-8")
        self.assertIn("native_window.Invoke(Action(run_drag))", api_source)
        self.assertIn("api._native_drag_window = window", api_source)


if __name__ == "__main__":
    import unittest
    unittest.main()
