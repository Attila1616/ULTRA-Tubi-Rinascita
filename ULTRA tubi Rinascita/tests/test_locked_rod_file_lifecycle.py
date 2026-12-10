"""Generated nested ZZX lifecycle: same-file safe replacement and Fatto archive."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from nested_zzx_files import (
    archive_generated_zzx,
    checked_export_path,
    drag_generated_zzx,
)
from tubenest_engine import flat_exporter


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

    def test_webview_binding_has_export_persistence_and_native_drop(self):
        app_root = Path(__file__).resolve().parents[1]
        js = (app_root / "web" / "script.js").read_text(encoding="utf-8")
        for marker in (
            "lockedRodExportSignature(rod)",
            "lockedRodExportStatus(rod)",
            "existingExportPath:",
            "archive_locked_rod_export({",
            "drag_locked_rod_export({",
            "handleLockedZzxNativeDragStart",
            "data-action=\"restore-locked-rod-export-layout\"",
            "zzxExport: rod.zzxExport",
        ):
            self.assertIn(marker, js)
        self.assertIn("zzx-export-ready", js)
        self.assertIn("zzx-export-${exportState}", js)
        self.assertIn("exportState === 'stale'", js)


if __name__ == "__main__":
    import unittest
    unittest.main()
