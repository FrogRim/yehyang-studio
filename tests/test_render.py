import array
import hashlib
import math
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from church import render as renderer
from church.project import empty_project


def media_cmd(*args):
    return subprocess.check_output([renderer._tool("ffmpeg"), "-hide_banner", "-loglevel",
                                    "error", "-nostdin", "-y", *map(str, args)])


def frame(file, time):
    return media_cmd("-ss", str(time), "-i", file, "-map", "0:v:0", "-frames:v", "1",
                     "-vf", "scale=160:90", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1")


def pixel(data, x=80, y=45):
    pos = 3 * (y * 160 + x)
    return tuple(data[pos:pos + 3])


def rms(file, time):
    raw = media_cmd("-ss", str(time), "-i", file, "-map", "0:a:0", "-t", "0.08",
                    "-ac", "1", "-ar", "8000", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1")
    values = array.array("f", raw)
    return math.sqrt(sum(v * v for v in values) / len(values))


def write_logo(path):
    def chunk(tag, data):
        payload = tag + data
        return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload))

    size = 32
    scanlines = ((b"\x00" + bytes([0, 255, 0, 255]) * size) * (size // 2)
                 + (b"\x00" + bytes([255, 0, 0, 0]) * size) * (size // 2))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b""))


def clip(key, path, length, start=0, kind="video", **kwargs):
    return dict(id=key, name=path.name, path=str(path), start=start, kind=kind,
                duration=length, **kwargs)


def song(key, path, length, at=0, **kwargs):
    return dict(id=key, name=path.name, path=str(path), start=0, at=at, duration=length,
                **kwargs)


class RenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory(prefix="성등 (100%) [한글]' ")
        cls.addClassCleanup(cls.scratch.cleanup)
        cls.path = Path(cls.scratch.name)
        cls.red = cls.path / "빨강 (영상) [1], 50%.mp4"
        cls.blue = cls.path / "파랑'원본.mp4"
        cls.music = cls.path / "찬양.wav"
        cls.logo = cls.path / "교회 로고.png"
        media_cmd("-f", "lavfi", "-i", "color=c=red:s=160x90:r=30:d=3", "-c:v", "libx264", cls.red)
        media_cmd("-f", "lavfi", "-i", "color=c=blue:s=160x90:r=30:d=3",
                  "-f", "lavfi", "-i", "sine=frequency=880:duration=3",
                  "-c:v", "libx264", "-c:a", "aac", cls.blue)
        media_cmd("-f", "lavfi", "-i", "sine=frequency=440:duration=3", cls.music)
        write_logo(cls.logo)

    def test_probe_distinguishes_still_silent_video_and_audio_with_album_art(self):
        self.assertEqual(renderer.probe(self.red)["kind"], "video")
        self.assertFalse(renderer.probe(self.red)["has_audio"])
        self.assertTrue(renderer.probe(self.blue)["has_audio"])
        self.assertEqual(renderer.probe(self.logo)["kind"], "image")
        cover = self.path / "표지가 있는 찬양.mp3"
        media_cmd("-i", self.music, "-i", self.logo, "-map", "0:a", "-map", "1:v",
                  "-c:a", "libmp3lame", "-c:v", "copy", "-disposition:v:0", "attached_pic", cover)
        self.assertEqual(renderer.probe(cover)["kind"], "audio")

    def test_jpeg_photo_after_a_dissolve_is_exported(self):
        photo = self.path / "단체사진.jpg"
        media_cmd("-f", "lavfi", "-i", "color=c=green:s=1280x720", "-frames:v", "1", "-pix_fmt", "yuvj420p", photo)
        self.assertEqual(renderer.probe(photo)["format"], "image2")
        project = empty_project()
        project.update(clips=[clip("r", self.red, 1.5), clip("p", photo, 1.5, kind="image")],
                       transitions=[dict(left="r", right="p", duration=0.5)])
        out = self.path / "사진 전환.mp4"
        renderer.render(project, out)
        self.assertAlmostEqual(renderer.probe(out)["duration"], 2.5, delta=0.06)
        r, g, b = pixel(frame(out, 2.2))
        self.assertTrue(g > 90 and r < 60 and b < 60, (r, g, b))

    def test_master_and_window_use_same_dissolve_fades_subtitles_and_music(self):
        project = empty_project()
        project.update(clips=[clip("r", self.red, 1.5), clip("b", self.blue, 1.5, volume=0)],
                       transitions=[dict(left="r", right="b", duration=0.5)],
                       fade_in=0.5, fade_out=0.5,
                       music=[song("m", self.music, 2.0, at=0.25, volume=0.5, fade_in=0.5, fade_out=0.5)],
                       captions=[dict(at=1.0, end=1.5, text="은혜 100%: [함께] {찬양}\\N\n기도해요")])
        whole = self.path / "전체.mp4"
        renderer.render(project, whole, preview=True)
        self.assertAlmostEqual(renderer.probe(whole)["duration"], 2.5, delta=0.06)
        self.assertLess(max(pixel(frame(whole, 0))), 15)
        self.assertGreater(pixel(frame(whole, 0.75))[0], 225)
        middle = frame(whole, 1.25)
        r, g, b = pixel(middle)
        self.assertTrue(65 < r < 180 and g < 20 and 65 < b < 185, (r, g, b))
        self.assertGreater(pixel(frame(whole, 1.75))[2], 225)
        self.assertLess(pixel(frame(whole, 2.44))[2], 65)
        self.assertGreater(sum(min(pixel(middle, x, y)) > 100 for x in range(10, 150)
                               for y in range(61, 86)), 20)
        self.assertLess(rms(whole, 0.08), 0.002)
        steady = rms(whole, 1.0)
        self.assertGreater(steady, 0.025)
        self.assertLess(rms(whole, 0.29), steady * 0.32)
        self.assertLess(rms(whole, 2.12), steady * 0.35)
        window = self.path / "전환 중간부터.mp4"
        renderer.render(project, window, start=1.25, end=1.60, preview=True)
        centre = pixel(frame(window, 0))
        self.assertLess(max(abs(a-b) for a,b in zip(centre, pixel(middle))), 25, centre)

    def test_export_1080p_letterbox_transparent_logo_and_sound_tail(self):
        project = empty_project()
        project.update(clips=[clip("logo", self.logo, 0.65, kind="image")],
                       music=[song("music", self.music, 1.05)])
        output = self.path / "주일 영상.mp4"
        renderer.render(project, output)
        media = renderer.probe(output)
        self.assertEqual((media["width"], media["height"]), (1920, 1080))
        self.assertTrue(media["has_audio"])
        self.assertAlmostEqual(media["duration"], 1.05, delta=0.04)
        image = frame(output, 0.2)
        self.assertLess(max(pixel(image, 10, 20)), 15)
        self.assertGreater(pixel(image, 80, 25)[1], 220)
        self.assertLess(max(pixel(image, 80, 65)), 15)
        self.assertLess(max(pixel(frame(output, 0.8))), 15)
        self.assertGreater(rms(output, 0.8), 0.04)

    def test_seek_and_fades_survive_slicing_inside_a_source(self):
        project = empty_project()
        project["clips"] = [clip("b", self.blue, 1.25, start=0.5, volume=0.5,
                                 envelope=dict(offset=0.5, duration=2, fade_in=2, fade_out=0))]
        project["music"] = [song("m", self.music, 1.25, volume=0.0)]
        outfile = self.path / "부분.mp4"
        with patch.object(renderer, "_run", wraps=renderer._run) as run:
            renderer.render(project, outfile, start=0.25, end=0.60, preview=True)
        invocation = next(c.args[0] for c in run.call_args_list if "-/filter_complex" in c.args[0])
        self.assertAlmostEqual(float(invocation[invocation.index("-ss") + 1]), 0.75)
        self.assertAlmostEqual(pixel(frame(outfile, 0.0))[2], 255 * 0.75 / 2, delta=15)
        self.assertGreater(rms(outfile, 0.1), 0.01)
        self.assertLess(rms(outfile, 0.1), rms(self.blue, 0.85) * 0.62)

    def test_music_only_peaks_preserve_relative_gain_after_a_cut(self):
        project = empty_project()
        project["music"] = [song("m", self.music, 1.0, volume=0.8,
                                 envelope=dict(offset=0.5, duration=2, fade_in=2, fade_out=0))]
        output = self.path / "음악.mp4"
        renderer.render(project, output, preview=True)
        self.assertLess(max(pixel(frame(output, 0.5))), 15)
        self.assertLess(rms(output, 0.05), rms(output, 0.8) * 0.52)

    def test_failure_preserves_source_and_existing_export(self):
        project = empty_project()
        project["clips"] = [clip("r", self.red, 0.3)]
        original_hash = hashlib.sha256(self.red.read_bytes()).hexdigest()
        with self.assertRaisesRegex(renderer.RenderError, "원본"):
            renderer.render(project, self.red)
        self.assertEqual(hashlib.sha256(self.red.read_bytes()).hexdigest(), original_hash)
        existing = self.path / "앞서 저장한 파일.mp4"
        existing.write_bytes(b"old export")
        project["clips"].append(clip("missing", self.path / "missing.mp4", 0.3))
        with self.assertRaisesRegex(renderer.RenderError, "원본"):
            renderer.render(project, existing, preview=True)
        self.assertEqual(existing.read_bytes(), b"old export")


if __name__ == "__main__":
    unittest.main()
