import math
from pathlib import Path
import subprocess
import tempfile
import unittest
import json
import shutil

from church import layers, native, render
from church.project import apply, empty_project


class LayerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name).resolve()

    def apply(self, p, **op):
        layers.apply(p, op, 0)
        layers.validate(p)

    def frame(
        self,
        p,
        t=0.5,
        audio="anullsrc=r=48000:cl=stereo",
        begin=0,
        end=1,
        background="black",
    ):
        width, height, fps = 192, 108, 12
        graph = []
        inputs = [
            ["-f", "lavfi", "-i", f"color={background}:s={width}x{height}:r={fps}"],
            ["-f", "lavfi", "-i", audio],
        ]
        fft = "1:a" if layers.needs_spectrum(p, begin, end) else None
        picture = layers.compose(
            p,
            graph=graph,
            inputs=inputs,
            picture="0:v",
            audio=fft,
            work=self.work,
            begin=begin,
            end=end,
            width=width,
            height=height,
            fps=fps,
        )
        graph.append(f"[{picture}]format=rgb24[result]")
        path = self.work / "layers.txt"
        path.write_text(";\n".join(graph), encoding="utf-8")
        args = [
            render._tool("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-filter_complex_threads",
            "2",
        ]
        for options in inputs:
            args += options
        run = subprocess.run(
            [
                *args,
                "-filter_complex_script",
                str(path),
                "-map",
                "[result]",
                "-ss",
                str(t),
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            cwd=self.work,
        )
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
        self.assertEqual(len(run.stdout), width * height * 3)
        return run.stdout

    def test_validation_ops_and_ripple(self):
        p = {}
        self.assertEqual(layers.canvas_size(p), (1920, 1080))
        self.apply(
            p, op="set_canvas", ratio="9:16", fit="cover", pan=-0.5, zoom=1.2, blur=8
        )
        self.assertEqual(layers.canvas_size(p, True), (360, 640))
        self.apply(
            p,
            op="set_caption_style",
            color="#FFCC90",
            size=48,
            outline=4,
            shadow=True,
            align="left",
            transition="fade",
            transition_duration=0.4,
        )
        self.apply(
            p, op="set_title", text="말씀", track=2, at=1, end=6, animation="slide"
        )
        self.apply(p, op="set_effect", kind="light", style="particles", at=0, end=6)
        layers.crop(p, [(0, 2), (4, 6)])
        self.assertEqual([(t["at"], t["end"]) for t in p["titles"]], [(1, 2), (2, 4)])
        self.assertEqual(p["titles"][1]["phase"], 3)
        self.assertEqual(p["effects"][1]["source_start"], 4)
        self.assertEqual(layers.duration(p), 4)
        old = p["titles"][0]["id"]
        self.apply(p, op="set_title", id=old, text="바뀜")
        self.apply(p, op="remove_title", id=old)
        self.assertNotIn(old, [t["id"] for t in p["titles"]])
        with self.assertRaises(ValueError):
            self.apply(p, op="set_canvas", zoom=math.inf)

    def test_title_tracks_real_text_and_typewriter(self):
        p = {}
        self.apply(
            p,
            op="set_title",
            text="주일 예배",
            size=180,
            track=1,
            at=0,
            end=1,
            color="#FF0000",
            appearance="plain",
            position="top",
            animation="typewriter",
            animation_duration=0.8,
        )
        self.apply(
            p,
            op="set_title",
            text="함께",
            size=180,
            track=2,
            at=0.4,
            end=1,
            color="#00FF00",
            appearance="box",
            position="bottom",
        )
        early = self.frame(p, 0.085)
        late = self.frame(p, 0.75)
        self.assertGreater(sum(late[0::3]), sum(early[0::3]) * 1.2)
        self.assertGreater(sum(late[1::3]), sum(early[1::3]) + 1000)

    def test_overlay_position_black_removal_and_current_frame(self):
        logo = self.work / "시작 로고.ppm"
        logo.write_bytes(b"P6\n32 16\n255\n" + (b"\0\0\0" * 16 + b"\xff\0\0" * 16) * 16)
        p = {}
        self.apply(
            p,
            op="set_effect",
            kind="overlay",
            at=0.3,
            end=0.8,
            path=str(logo),
            x=1,
            y=0,
            scale=0.45,
            remove_black=True,
        )
        frame = self.frame(p, 0.5)
        self.assertGreater(sum(frame[0::3]), 10000)
        self.assertEqual(max(self.frame(p, 0.05)), 0)
        for y in range(108):
            self.assertLess(max(frame[(y * 192) * 3 : (y * 192 + 90) * 3]), 12)
        keyed = self.frame(p, 0.5, background="blue")
        before = (10 * 192 + 118) * 3
        self.assertGreater(keyed[before + 2], 180)
        self.apply(p, op="set_effect", id=p["effects"][0]["id"], remove_black=False)
        opaque = self.frame(p, 0.5, background="blue")
        self.assertLess(max(opaque[before : before + 3]), 30)

    def test_overlay_path_must_be_a_plain_file_on_this_pc(self):
        logo = str(self.work / "시작 로고.png")
        for path in (logo + '" -o "' + str(self.work / "시작.bat"), r"\\127.0.0.1\예배\로고.png"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "PC"):
                self.apply({}, op="set_effect", kind="overlay", at=0, end=1, path=path, x=0, y=0, scale=0.3)

    def test_spectrum_depends_on_actual_audio(self):
        p = {}
        self.apply(
            p, op="set_effect", kind="spectrum", at=0, end=1, scale=1, color="#00FF40"
        )
        silence = self.frame(p, 0.5)
        tone = self.frame(p, 0.5, "sine=f=900:r=48000")
        self.assertGreater(sum(tone[1::3]), sum(silence[1::3]) + 400)
        self.apply(p, op="set_effect", id=p["effects"][0]["id"], color="#000000")
        black_on_white = self.frame(p, 0.5, "sine=f=900:r=48000", background="white")
        pixels = zip(black_on_white[::3], black_on_white[1::3], black_on_white[2::3])
        self.assertGreater(sum(max(px) < 40 for px in pixels), 8)

    def test_native_mosaic_and_cross_zoom_are_real_transitions(self):
        clips = []
        for index, pattern in enumerate(("testsrc2", "smptebars", "testsrc")):
            path = self.work / f"scene{index}.png"
            subprocess.run(
                [
                    render._tool("ffmpeg"),
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"{pattern}=s=160x90",
                    "-frames:v",
                    "1",
                    str(path),
                ],
                capture_output=True,
                check=True,
            )
            clips.append(
                {"op": "add_clip", "kind": "image", "path": str(path), "duration": 1}
            )
        p = apply(
            empty_project(),
            [
                *clips,
                {"op": "transition", "left": 1, "duration": 0.4, "style": "mosaic"},
                {"op": "transition", "left": 2, "duration": 0.4, "style": "zoom"},
            ],
        )
        file = native.write_project(p, self.work / "전환.fcproj")
        self.assertEqual(native.read_project(file), p)
        doc = json.loads(file.read_bytes())
        seq = next(
            i["kind"]["Sequence"]
            for i in doc["project"]["items"].values()
            if "Sequence" in i["kind"]
        )
        transitions = [t["effect"] for t in seq["video_tracks"][0]["transitions"]]
        self.assertEqual(
            [t["effect"] for t in transitions], ["mosaic_transition", "cross_zoom"]
        )
        self.assertFalse(transitions[0]["params"]["dissolve"]["value"]["Bool"])
        for name, timestamp in (("mosaic", 0.8), ("zoom", 1.4)):
            frame = self.work / f"{name}.png"
            subprocess.run(
                [
                    str(native._CLI),
                    "--data-dir",
                    str(self.work),
                    "--project",
                    str(file),
                    "render",
                    "--scale",
                    "0.15",
                    "--seconds",
                    str(timestamp),
                    "--out",
                    str(frame),
                ],
                check=True,
                capture_output=True,
            )
            self.assertGreater(frame.stat().st_size, 150)

    def test_light_styles_produce_moving_pixels(self):
        for style in ("glow", "particles"):
            with self.subTest(style=style):
                p = {}
                self.apply(
                    p,
                    op="set_effect",
                    kind="light",
                    style=style,
                    at=0,
                    end=2,
                    opacity=0.8,
                )
                a = self.frame(p, 0.1)
                b = self.frame(p, 0.8)
                self.assertGreater(max(a), 25)
                self.assertNotEqual(a, b)

    def test_official_title_layers_portrait_overlay_and_path_relocation(self):
        assets = self.work / "예배 프로젝트"
        assets.mkdir()
        logo = assets / "예배 로고.png"
        subprocess.run(
            [
                render._tool("ffmpeg"),
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=yellow:s=96x54",
                "-frames:v",
                "1",
                str(logo),
            ],
            capture_output=True,
            check=True,
        )
        project = apply(
            empty_project(),
            {"op": "add_clip", "kind": "image", "path": str(logo), "duration": 1.2},
        )
        self.apply(project, op="set_canvas", ratio="9:16", zoom=1.2, pan=0.3, blur=4)
        self.apply(
            project,
            op="set_title",
            text="말씀",
            track=1,
            at=0.1,
            end=1,
            size=90,
            color="#FF0000",
            animation="typewriter",
            animation_duration=0.5,
        )
        self.apply(
            project,
            op="set_title",
            text="다 함께",
            track=2,
            at=0.4,
            end=1.1,
            position="top",
            appearance="box",
            animation="slide",
            animation_duration=0.3,
        )
        self.apply(
            project,
            op="set_effect",
            kind="overlay",
            path=str(logo),
            at=0,
            end=0.8,
            x=0,
            y=0,
            opacity=0.75,
            scale=0.25,
            remove_black=True,
        )
        file = assets / "제목.fcproj"
        native.write_project(project, file)
        target = self.work / "옮긴 예배"
        shutil.move(str(assets), str(target))
        file = target / file.name
        self.assertEqual(
            Path(native.read_project(file)["effects"][0]["path"]), target / logo.name
        )
        args = [
            str(native._CLI),
            "--data-dir",
            str(self.work),
            "--project",
            str(file),
            "--compact",
        ]
        result = subprocess.run(
            [*args, "inspect", "sequence"], capture_output=True, check=True
        )
        seq = json.loads(result.stdout)
        self.assertEqual(
            (seq["settings"]["width"], seq["settings"]["height"]), (1080, 1920)
        )
        self.assertTrue(
            {"흐린 배경", "제목 1", "제목 2"}.issubset(
                {t["name"] for t in seq["video"]}
            )
        )
        self.assertTrue(
            any(t["name"].startswith("오버레이") and t["items"] for t in seq["video"])
        )
        frame = self.work / "실제 화면.png"
        rendered = subprocess.run(
            [*args, "render", "--scale", "0.2", "--seconds", ".7", "--out", str(frame)],
            capture_output=True,
        )
        self.assertEqual(
            rendered.returncode, 0, rendered.stderr.decode("utf8", "replace")
        )
        raw = subprocess.run(
            [
                render._tool("ffmpeg"),
                "-v",
                "error",
                "-i",
                str(frame),
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout
        self.assertTrue(
            any(
                r > 140 and g < 85 and b < 85
                for r, g, b in zip(raw[::3], raw[1::3], raw[2::3])
            )
        )

    def test_preview_and_mp4_include_all_graphic_types_with_sound(self):
        logo = self.work / "mark.ppm"
        logo.write_bytes(b"P6\n16 16\n255\n" + b"\xff\x00\x10" * 256)
        song = self.work / "hymn.wav"
        ffmpeg = render._tool("ffmpeg")
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=f=750:r=48000:d=1",
                str(song),
            ],
            capture_output=True,
            check=True,
        )
        p = apply(
            empty_project(),
            [
                {"op": "add_music", "path": str(song), "duration": 1},
                {"op": "set_canvas", "ratio": "1:1"},
                {
                    "op": "set_title",
                    "text": "예향",
                    "track": 1,
                    "position": "top",
                    "at": 0,
                    "end": 1,
                    "size": 135,
                    "color": "#FFFFFF",
                },
                {
                    "op": "set_effect",
                    "kind": "overlay",
                    "path": str(logo),
                    "at": 0,
                    "end": 1,
                    "x": 0,
                    "y": 0.45,
                    "scale": 0.3,
                },
                {
                    "op": "set_effect",
                    "kind": "light",
                    "style": "glow",
                    "color": "#0000FF",
                    "at": 0,
                    "end": 1,
                    "scale": 0.65,
                    "x": 1,
                    "y": 0.5,
                },
                {
                    "op": "set_effect",
                    "kind": "spectrum",
                    "at": 0,
                    "end": 1,
                    "scale": 1,
                    "color": "#00FF00",
                    "x": 0.5,
                    "y": 1,
                },
            ],
        )
        for preview in (True, False):
            with self.subTest(preview=preview):
                file = self.work / ("preview.mp4" if preview else "final.mp4")
                render.render(
                    p,
                    file,
                    start=0.2,
                    end=0.8,
                    preview=preview,
                    options={"resolution": 540},
                )
                info = render.probe(file)
                self.assertTrue(info["has_audio"])
                self.assertEqual(info["width"], info["height"])
                raw = subprocess.run(
                    [
                        ffmpeg,
                        "-v",
                        "error",
                        "-ss",
                        "0.2",
                        "-i",
                        str(file),
                        "-vf",
                        "scale=240:240",
                        "-frames:v",
                        "1",
                        "-pix_fmt",
                        "rgb24",
                        "-f",
                        "rawvideo",
                        "-",
                    ],
                    capture_output=True,
                    check=True,
                ).stdout
                pixels = list(zip(raw[::3], raw[1::3], raw[2::3]))
                self.assertGreater(
                    sum(r > 160 and g < 80 and b < 80 for r, g, b in pixels), 80
                )
                self.assertGreater(
                    sum(g > 90 and r < 90 and b < 90 for r, g, b in pixels), 5
                )
                self.assertGreater(
                    sum(b > 100 and r < 75 and g < 75 for r, g, b in pixels), 30
                )
                self.assertGreater(sum(min(px) > 175 for px in pixels), 20)


if __name__ == "__main__":
    unittest.main()
