"""Exercise the actual FilmCraft executable and inspect its generated media."""

from array import array
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from church import native
from church.project import apply, duration, empty_project


class NativeProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.file = self.root / "주일 예배.fcproj"
        self.ffmpeg = shutil.which("ffmpeg") or str(
            Path(__file__).resolve().parents[1] / "vendor/ffmpeg/ffmpeg.exe"
        )

    def ff(self, *args):
        return subprocess.run(
            [self.ffmpeg, "-v", "error", "-y", *map(str, args)],
            check=True,
            capture_output=True,
        ).stdout

    def make_project(self):
        red, blue = self.root / "주일 설교.mp4", self.root / "인사.png"
        song = self.root / "음악.wav"
        self.ff(
            "-f",
            "lavfi",
            "-i",
            "color=red:s=160x90:d=3:r=30",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            3,
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            red,
        )
        self.ff("-f", "lavfi", "-i", "color=blue:s=160x90", "-frames:v", 1, blue)
        self.ff("-f", "lavfi", "-i", "sine=f=400:d=3:r=48000", "-ac", 2, song)
        project = apply(
            empty_project(),
            [
                {
                    "op": "add_clip",
                    "kind": "video",
                    "start": 0.2,
                    "duration": 2,
                    "path": str(red),
                },
                {"op": "add_clip", "kind": "image", "duration": 2, "path": str(blue)},
                {"op": "transition", "left": 1, "duration": 1},
                {"op": "add_music", "path": str(song), "duration": 3, "volume": 0.4},
                {"op": "music_fade", "music": 1, "fade_in": 0.5, "fade_out": 0.5},
                {
                    "op": "add_caption",
                    "at": 0.4,
                    "end": 1.0,
                    "text": "하나님은 <사랑>입니다.",
                },
            ],
        )
        return project

    def official(self, *args):
        return subprocess.run(
            [
                str(native._CLI),
                "--data-dir",
                str(self.root),
                "--compact",
                "--project",
                str(self.file),
                *map(str, args),
            ],
            check=True,
            capture_output=True,
        )

    def rgb(self, seconds):
        frame = self.root / "preview.png"
        self.official("render", "--seconds", seconds, "--out", frame, "--scale", 0.125)
        return tuple(
            self.ff(
                "-i",
                frame,
                "-vf",
                "crop=2:2:50:20,scale=1:1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            )
        )

    def test_native_cut_ranges_crossfade_and_captions(self):
        project = self.make_project()
        self.assertEqual(native.write_project(project, self.file), self.file)
        self.assertEqual(native.read_project(self.file), project)
        actual = json.loads(self.official("inspect", "sequence").stdout)
        self.assertAlmostEqual(actual["duration"] / native.TICKS, duration(project))
        self.assertEqual(len(actual["video"][0]["transitions"]), 1)
        self.assertEqual(actual["video"][0]["items"][0]["sourceIn"], native._ticks(0.2))
        native_doc = json.loads(self.file.read_bytes())
        seq = next(
            it["kind"]["Sequence"]
            for it in native_doc["project"]["items"].values()
            if "Sequence" in it["kind"]
        )
        self.assertEqual(
            seq["caption_tracks"][0]["captions"][0]["text"],
            "하나님은 &lt;사랑&gt;입니다.",
        )
        self.assertAlmostEqual(
            seq["audio_tracks"][1]["items"][0]["gain_db"], 20 * math.log10(0.4)
        )
        self.assertGreater(self.rgb(0.2)[0], 210)
        red, _, blue = self.rgb(1.5)
        self.assertGreater(min(red, blue), 35)
        self.assertGreater(self.rgb(2.6)[2], 210)

    def test_master_fades_sound_and_caption_media_are_portable(self):
        project = apply(
            self.make_project(), {"op": "video_fade", "fade_in": 0.4, "fade_out": 0.4}
        )
        native.write_project(project, self.file)
        self.assertEqual(native.read_project(self.file), project)
        actual = json.loads(self.official("inspect", "sequence").stdout)
        self.assertEqual(actual["duration"], native._ticks(3))
        self.assertLess(max(self.rgb(0)), 8)
        self.assertGreater(self.rgb(0.6)[0], 200)
        frames = self.root / "mix.wav"
        self.official("export", frames, "--format", "wav")
        # Convert the export to a known PCM layout (FilmCraft can emit float WAV).
        pcm = array(
            "h", self.ff("-i", frames, "-ac", 1, "-ar", 48000, "-f", "s16le", "-")
        )

        def rms(at):
            sample = pcm[round(at * 48000) : round((at + 0.02) * 48000)]
            return math.sqrt(sum(v * v for v in sample) / len(sample))

        self.assertGreater(rms(1.0), 150)
        self.assertLess(rms(0.05), rms(1.0) * 0.22)
        self.assertLess(rms(2.92), rms(1.0) * 0.25)
        # Native references are saved relative to a colocated source. FilmCraft
        # must still render after moving the whole folder.
        relocated = self.root / "옮긴 폴더"
        relocated.mkdir()
        for path in list(self.root.iterdir()):
            if path.suffix in {".mp4", ".png", ".wav", ".fcproj"}:
                shutil.copyfile(path, relocated / path.name)
        self.file = relocated / self.file.name
        self.assertGreater(self.rgb(2.5)[2], 180)
        reopened = native.read_project(self.file)
        self.assertEqual(Path(reopened["clips"][0]["path"]).parent, relocated)

    def test_save_as_rebases_named_sources_and_survives_a_move(self):
        folder = self.root / "USB"
        cache = self.root / "cache"
        folder.mkdir()
        cache.mkdir()
        ops = []
        for color in ("red", "blue"):
            source = folder / color / "사진.png"
            source.parent.mkdir()
            self.ff(
                "-f", "lavfi", "-i", f"color={color}:s=100x60", "-frames:v", 1, source
            )
            ops.append(
                {"op": "add_clip", "kind": "image", "path": str(source), "duration": 1}
            )
        project = apply(empty_project(), ops)
        timeline_file = cache / "timeline-01991.fcproj"
        native.write_project(project, timeline_file)
        destination = folder / "예배 사진.fcproj"
        destination.write_bytes(native.relocate_bytes(timeline_file, destination))
        renamed = self.root / "다른 드라이브"
        folder.rename(renamed)
        self.file = renamed / destination.name
        reopened = native.read_project(self.file)
        self.assertEqual(
            [Path(c["path"]).parent for c in reopened["clips"]],
            [renamed / "red", renamed / "blue"],
        )
        actual = json.loads(self.official("inspect", "sequence").stdout)
        self.assertEqual(actual["name"], destination.stem)
        self.assertGreater(self.rgb(0.5)[0], 220)
        self.assertGreater(self.rgb(1.5)[2], 220)

    def test_cache_reuses_native_metadata_and_reimports_changed_sources(self):
        project = self.make_project()
        cache = self.root / "캐시"
        with patch.object(native, "_cli", wraps=native._cli) as run:

            def save_and_count():
                run.reset_mock()
                native.write_project(project, self.file, cache_dir=cache)
                commands = [
                    c
                    for args in run.call_args_list
                    for c in (args.kwargs.get("commands") or [])
                ]
                return sum(c["id"] == "file.import" for c in commands)

            self.assertEqual(save_and_count(), 3)
            self.assertEqual(save_and_count(), 0)
            media = Path(project["clips"][0]["path"])
            stat = media.stat()
            os.utime(media, ns=(stat.st_atime_ns, stat.st_mtime_ns + 500_000_000))
            self.assertEqual(save_and_count(), 1)

    def test_official_save_with_sibling_media_preserves_unchanged_edit(self):
        project = self.make_project()
        work = self.root / "편집"
        work.mkdir()
        self.file = work / "기도.fcproj"
        native.write_project(project, self.file)
        self.official("--save", "exec", "project.inspect")
        self.assertEqual(native.read_project(self.file), project)

    def test_rejects_foreign_edits_and_preserves_original(self):
        original = empty_project()
        native.write_project(original, self.file)
        doc = json.loads(self.file.read_bytes())
        doc["project"]["notes"] = "다른 편집기의 변경"
        self.file.write_text(json.dumps(doc), encoding="utf-8")
        edited = self.file.read_bytes()
        with self.assertRaises(native.NativeProjectError):
            native.read_project(self.file)
        with self.assertRaises(native.NativeProjectError):
            native.write_project(original, self.file)
        self.assertEqual(self.file.read_bytes(), edited)

    def test_network_media_in_an_opened_project_is_refused_before_it_is_looked_up(self):
        native.write_project(self.make_project(), self.file)
        doc = json.loads(self.file.read_bytes())
        media = [
            e["kind"]["Media"]["media"]["File"]
            for e in doc["project"]["items"].values()
            if e["kind"].get("Media", {}).get("media", {}).get("File")
        ]
        media[0]["path"] = r"\\127.0.0.1\yehyang-no-share\설교.mp4"
        meta = native._metadata(doc)
        meta.pop(native._DIGEST)
        meta[native._DIGEST] = native._digest(doc)
        self.file.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        looked_up = []
        resolve = Path.resolve

        def recording(path, strict=False):
            looked_up.append(str(path))
            return resolve(path, strict)

        with patch.object(Path, "resolve", recording):
            with self.assertRaisesRegex(native.NativeProjectError, "PC"):
                native.read_project(self.file)
        self.assertFalse([p for p in looked_up if "127.0.0.1" in p])

    def test_offline_import_error_preserves_existing_project(self):
        native.write_project(empty_project(), self.file)
        old = self.file.read_bytes()
        project = apply(
            empty_project(),
            {
                "op": "add_clip",
                "kind": "video",
                "duration": 1,
                "path": str(self.root / "없는 원본.mp4"),
            },
        )
        with self.assertRaises(native.NativeProjectError):
            native.write_project(project, self.file)
        self.assertEqual(self.file.read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
