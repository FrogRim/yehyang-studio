"""Exercise the same UTF-8 entry point as the packaged Windows window."""

import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from church import render


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "vendor/filmcraft/filmcraft-cli.exe"


class DesktopWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.media_dir.cleanup)
        folder = Path(cls.media_dir.name).resolve()
        cls.picture = folder / "주일 영상.mp4"
        ffmpeg = render._tool("ffmpeg")
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                        "-f", "lavfi", "-i", "color=c=red:s=160x90:r=24",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                        "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(cls.picture)], check=True)
        cls.photo = folder / "단체 사진.png"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi",
                        "-i", "color=c=blue:s=80x80", "-frames:v", "1", str(cls.photo)], check=True)
        cls.music = folder / "반주.wav"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi",
                        "-i", "sine=frequency=220:sample_rate=48000", "-t", "9", str(cls.music)], check=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.session = self.folder / "작업"
        self.session.mkdir()

    def call(self, action, *, ok=True, **args):
        request = {"session": str(self.session), "action": action, **args}
        child = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "church/service.py")],
                               input=json.dumps(request, ensure_ascii=False).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                               env={**os.environ, "FILMCRAFT_OLLAMA_MODEL": "off"}, check=True)
        response = json.loads(child.stdout)
        self.assertEqual(ok, response["ok"], (response, child.stderr.decode(errors="replace")))
        return response

    def test_chat_button_save_reopen_and_mp4(self):
        before = hashlib.sha256(self.picture.read_bytes()).digest()
        self.call("import", paths=[str(self.picture), str(self.photo), str(self.music)])
        self.call("split", position=1)
        restored = self.call("undo")
        self.assertEqual(2, len(restored["timeline"]))
        changed = self.call("chat", text="앞 1초 빼고 음악을 25%로 줄여줘")
        self.assertEqual(changed["project"]["clips"][0]["start"], 1)
        self.assertEqual(changed["project"]["music"][0]["volume"], 0.25)
        self.call("chat", text="첫 번째 장면과 두 번째 장면 사이에 1초 디졸브")
        self.call("chat", text="0초부터 2초까지 ‘주일 예배’ 자막 넣어줘")
        self.call("chat", text="음악 끝 1초 페이드아웃")
        preview = self.call("preview", position=1, seconds=1)
        self.assertTrue(Path(preview["media"]).is_file())
        project = self.folder / "예배 편집.fcproj"
        self.call("save", path=str(project))
        native = subprocess.run([str(CLI), "inspect", "sequence", "--project", str(project), "--compact"],
                                capture_output=True, check=True)
        self.assertIn("주일 영상", native.stdout.decode())
        self.session = self.folder / "새 작업"
        self.session.mkdir()
        opened = self.call("open", path=str(project))
        self.assertEqual("주일 예배", opened["project"]["captions"][0]["text"])
        self.assertEqual(1, opened["project"]["music"][0]["fade_out"])
        out = self.folder / "예배.mp4"
        self.call("export", path=str(out))
        self.assertEqual((render.probe(out)["width"], render.probe(out)["height"]), (1920, 1080))
        self.assertTrue(render.probe(out)["has_audio"])
        self.assertAlmostEqual(render.probe(out)["duration"], opened["duration"], delta=0.055)
        self.assertEqual(hashlib.sha256(self.picture.read_bytes()).digest(), before)

    def test_reference_range_fails_atomically_and_export_protects_source(self):
        original = self.call("import", paths=[str(self.picture)], srcStart=1, srcEnd=3)
        self.assertEqual(original["timeline"][0]["start"], 1)
        self.assertEqual(2, original["duration"])
        self.call("import", paths=[str(self.picture)], srcStart=2, srcEnd=99, ok=False)
        self.call("export", path=str(self.picture), ok=False)
        self.assertEqual(self.call("state")["revision"], original["revision"])
        self.assertEqual(len(self.call("undo")["timeline"]), 0)

    def test_save_as_after_copying_project_and_original_together(self):
        source = self.folder / "행사 원본"
        source.mkdir()
        local = source / self.picture.name
        shutil.copyfile(self.picture, local)
        self.call("import", paths=[str(local)])
        self.call("save", path=str(source / "작업.fcproj"))
        moved = self.folder / "USB"
        source.rename(moved)
        project = moved / "작업.fcproj"
        opened = self.call("open", path=str(project))
        self.assertEqual(Path(opened["project"]["clips"][0]["path"]), moved / local.name)
        new = self.folder / "다른 이름.fcproj"
        self.call("save", path=str(new))
        self.call("open", path=str(new))
        self.assertTrue(Path(self.call("preview", position=0.5, seconds=0.5)["media"]).is_file())
        new.write_bytes(new.read_bytes() + b"\n")
        failed = self.call("save", path=str(new), ok=False)
        self.assertIn("다른", failed["error"])

    def test_parallel_edits_read_the_previous_completed_revision(self):
        self.call("import", paths=[str(self.picture)])
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.call, "split", position=at) for at in (1, 2)]
            for job in jobs:
                job.result()
        final = self.call("state")
        self.assertEqual(3, len(final["timeline"]))
        self.assertEqual(3, final["revision"])
