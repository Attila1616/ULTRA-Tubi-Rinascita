"""Native WinForms FileDrop source regression checks (no physical mouse needed)."""
import os
import sys
import types
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import zzx_winforms_drag as drag
import backend_logic as logic


class FakeDataObject:
    def __init__(self):
        self.items = {}

    def SetData(self, fmt, convert, value):
        self.items[fmt] = value

    def GetDataPresent(self, fmt):
        return fmt in self.items


class FakeControl:
    InvokeRequired = False

    def __init__(self, effect=1):
        self.effect = effect
        self.data = None
        self.allowed_effect = None
        self.calls = 0

    def DoDragDrop(self, data, allowed):
        self.calls += 1
        self.data = data
        self.allowed_effect = allowed
        return self.effect


class FakeFunction:
    def __init__(self, result=1):
        self.result = result

    def __call__(self, *_args):
        return self.result


class FakeUser:
    ReleaseCapture = FakeFunction(1)


class FileDropTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.rod_id = "locked-1796906636048-8f6459df7a998"
        self.path = self.root / (
            "Nested_120x120x5_UNKNOWN_2B_" + self.rod_id +
            "_20261210_135000.zzx"
        )
        self.path.write_bytes(b"test")

    def mock_dotnet(self):
        # Fake the pythonnet DataObject API so tests verify exactly which
        # clipboard file format is offered, without creating an OS drag loop.
        system = types.ModuleType("System")
        class Array:
            @classmethod
            def __class_getitem__(cls, _type):
                return lambda items: list(items)
        system.Array = Array
        system.String = str

        forms = types.ModuleType("System.Windows.Forms")
        forms.DataObject = FakeDataObject
        forms.DataFormats = types.SimpleNamespace(FileDrop="FileDrop")
        forms.DragDropEffects = types.SimpleNamespace(Copy=1)
        return {
            "System": system,
            "System.Windows": types.ModuleType("System.Windows"),
            "System.Windows.Forms": forms,
        }

    def test_actual_windows_forms_filedrop_contains_real_file_path(self):
        if os.name != "nt":
            self.skipTest("Windows Forms is only available on Windows")
        import clr
        clr.AddReference("System.Windows.Forms")
        from System import Array, String
        from System.Windows.Forms import DataObject, DataFormats
        real_data = DataObject()
        real_data.SetData(
            DataFormats.FileDrop, True, Array[String]([str(self.path)])
        )
        self.assertTrue(real_data.GetDataPresent(DataFormats.FileDrop))
        received = real_data.GetData(DataFormats.FileDrop)
        self.assertEqual(list(received), [str(self.path)])

    def test_native_filedrop_offers_actual_zzx_path_and_only_copy_effect(self):
        form = FakeControl(effect=1)
        with (
            patch.object(drag, "mouse_left_down", return_value=True),
            patch.object(drag.ctypes, "WinDLL", return_value=FakeUser(), create=True),
            patch.dict(sys.modules, self.mock_dotnet()),
        ):
            result = drag.drag_zzx_via_winforms(
                self.path, self.root, self.rod_id, form
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["backend"], "winforms_filedrop")
        self.assertTrue(result["dropped"])
        self.assertEqual(form.calls, 1)
        self.assertEqual(form.data.items["FileDrop"], [str(self.path.resolve())])
        self.assertEqual(form.allowed_effect, 1)

    def test_rejected_drop_returns_diagnostic_and_is_not_reported_successful(self):
        form = FakeControl(effect=0)
        with (
            patch.object(drag, "mouse_left_down", return_value=True),
            patch.object(drag.ctypes, "WinDLL", return_value=FakeUser(), create=True),
            patch.dict(sys.modules, self.mock_dotnet()),
        ):
            result = drag.drag_zzx_via_winforms(
                self.path, self.root, self.rod_id, form
            )
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["reason"], "drop_rejected_or_cancelled")
        self.assertEqual(result["effect"], 0)

    def test_released_mouse_prevents_attempted_native_drag(self):
        form = FakeControl()
        with patch.object(drag, "mouse_left_down", return_value=False):
            result = drag.drag_zzx_via_winforms(
                self.path, self.root, self.rod_id, form
            )
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["reason"], "mouse_released_before_start")
        self.assertEqual(form.calls, 0)

    def test_not_on_ui_sta_is_rejected(self):
        form = FakeControl()
        form.InvokeRequired = True
        with self.assertRaisesRegex(RuntimeError, "WinForms STA"):
            drag.drag_zzx_via_winforms(
                self.path, self.root, self.rod_id, form
            )
        self.assertEqual(form.calls, 0)

    def test_wrong_rod_cannot_drag_arbitrary_zzx(self):
        form = FakeControl()
        with self.assertRaises(ValueError):
            drag.drag_zzx_via_winforms(
                self.path, self.root, "locked-other", form,
            )
        self.assertEqual(form.calls, 0)

    def test_backend_routes_to_winforms_and_skips_old_shell(self):
        form = FakeControl()
        expected = {"status": "success", "backend": "winforms_filedrop"}
        with (
            patch.object(logic, "load_config", return_value={
                "nested_zzx_output_dir": str(self.root),
            }),
            patch.object(drag, "drag_zzx_via_winforms",
                         return_value=expected) as actual,
        ):
            result = logic.drag_locked_rod_export(
                {"rodId": self.rod_id, "path": str(self.path)},
                native_control=form,
            )
        self.assertEqual(result, expected)
        actual.assert_called_once_with(
            str(self.path), str(self.root), self.rod_id, form
        )


if __name__ == "__main__":
    import unittest
    unittest.main()
