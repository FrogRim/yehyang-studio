"""Tests for the public release archive boundary and reproducibility."""

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import package_release as release


class ReleaseArchiveTest(unittest.TestCase):
    def test_same_inputs_produce_identical_zip_and_unicode_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.bin"
            source.write_bytes(bytes(range(256)) * 100)
            inputs = {"runtime/data.bin": source}
            generated = {"사용안내.txt": "편집을 시작합니다.\n".encode("utf-8")}
            first, second = root / "one.zip", root / "two.zip"
            expected = release.write_core(first, inputs, generated)
            release.write_core(second, inputs, generated)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(expected["runtime/data.bin"], release.digest(source))
            with zipfile.ZipFile(first) as archive:
                self.assertEqual(archive.read("사용안내.txt"), generated["사용안내.txt"])

    def test_zip_verification_rejects_changed_content_and_extra_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "core.zip"
            expected = {"file.txt": hashlib.sha256(b"expected").hexdigest()}
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("file.txt", b"changed")
            with self.assertRaisesRegex(release.ReleaseError, "checksum mismatch"):
                release.verify_zip(path, expected)
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("file.txt", b"expected")
                archive.writestr("extra.txt", b"unexpected")
            with self.assertRaisesRegex(release.ReleaseError, "file list differs"):
                release.verify_zip(path, expected)

    def test_windows_unsafe_paths_are_rejected_before_writing(self):
        for name in ("../outside", "/outside", "a/../b", "C:/outside", "a\\b", "x:stream",
                     "file.", "a /b", "AUX.txt", "a/COM1", "a//b"):
            with self.subTest(name=name), self.assertRaises(release.ReleaseError):
                release.safe_name(name)

    def test_case_collisions_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "core.zip"
            with self.assertRaisesRegex(release.ReleaseError, "conflicting"):
                release.write_core(path, {}, {"A.txt": b"a", "a.txt": b"b"})

    def test_model_copy_refuses_changed_model_without_replacing_target(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder) / "model.bin", Path(folder) / "published.bin"
            source.write_bytes(b"wrong model")
            target.write_bytes(b"previous model")
            with self.assertRaises(release.ReleaseError):
                release.copy_verified(source, target, "0" * 64, source.stat().st_size)
            self.assertEqual(target.read_bytes(), b"previous model")

    def test_core_omits_models_external_engine_and_private_stage_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage = root / "stage"
            stage.mkdir()
            names = ["runtime/python.exe", "runtime/python311.zip", "vendor/filmcraft/filmcraft-cli.exe",
                     "vendor/qwen/llama-completion.exe", "vendor/qwen/llama-mtmd-cli.exe",
                     "vendor/whisper/whisper-cli.exe", "licenses/Python-LICENSE.txt",
                     "vendor/qwen/Qwen3.5-4B-Q4_K_M.gguf", "vendor/qwen/mmproj-F16.gguf",
                     "vendor/whisper/ggml-model.bin", "vendor/whisper/ORIGIN.txt",
                     "vendor/ffmpeg/ffmpeg.exe", "personal-project.json", "bundle-manifest.json"]
            for name in names:
                source = stage / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"runtime fixture")
            for name in ("church/service.py", "LICENSE", "THIRD_PARTY.md", "release/사용안내.txt",
                         "release/OPEN-SOURCE.txt", "release/WHISPER-ORIGIN.txt", "app.exe", "setup.exe",
                         "licenses/WebView2-SDK-LICENSE.txt", "licenses/WebView2-SDK-NOTICE.txt",
                         *("vendor/webview2/" + n for n in release.WEBVIEW2_FILES)):
                source = root / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"public fixture")
            fixture = hashlib.sha256(b"public fixture").hexdigest()
            with patch.object(release, "ROOT", root), patch.object(release.portable, "verify_folder",
                                                                   return_value={"files": dict.fromkeys(names)}),                     patch.object(release, "WEBVIEW2_FILES", dict.fromkeys(release.WEBVIEW2_FILES, fixture)):
                result = release.core_inputs(stage, root / "app.exe", root / "setup.exe")
                (root / "vendor/webview2/WebView2Loader.dll").write_bytes(b"changed")
                with self.assertRaises(release.ReleaseError):
                    release.core_inputs(stage, root / "app.exe", root / "setup.exe")
            for name in release.WEBVIEW2_FILES:
                self.assertEqual(result[name], root / "vendor/webview2" / name)
            for name in ("licenses/WebView2-SDK-LICENSE.txt", "licenses/WebView2-SDK-NOTICE.txt"):
                self.assertEqual(result[name], root / name)
            self.assertNotIn("personal-project.json", result)
            self.assertNotIn("bundle-manifest.json", result)
            self.assertFalse(any(name.endswith(".gguf") or name.startswith("vendor/ffmpeg/") for name in result))
            self.assertNotIn("vendor/whisper/ggml-model.bin", result)
            self.assertEqual(result["vendor/whisper/ORIGIN.txt"], root / "release/WHISPER-ORIGIN.txt")


if __name__ == "__main__":
    unittest.main()
