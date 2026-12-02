import json
import tempfile
import unittest
from pathlib import Path

from church import layers, project as edits, render, service
from tests.test_render import clip, frame, media_cmd, pixel, rms, song


class ExportOptionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory(prefix="내보내기 설정 ")
        cls.addClassCleanup(cls.scratch.cleanup)
        cls.root = Path(cls.scratch.name)
        cls.split = cls.root / "양쪽 색.mp4"
        cls.red = cls.root / "빨강.mp4"
        cls.blue = cls.root / "파랑.mp4"
        cls.audio = cls.root / "반주.wav"
        for path, image in [(cls.split, "color=red:s=320x180:r=30:d=2,drawbox=x=160:w=160:h=180:c=blue:t=fill"),
                            (cls.red, "color=red:s=320x180:r=30:d=2"),
                            (cls.blue, "color=blue:s=320x180:r=30:d=2")]:
            media_cmd("-f", "lavfi", "-i", image, "-c:v", "libx264", path)
        media_cmd("-f", "lavfi", "-i", "sine=f=700:d=2", cls.audio)

    def test_service_exports_selected_portrait_range_with_actual_file_details(self):
        session = self.root / "세션"
        session.mkdir()
        state = service.initial()
        state["project"].update(
            clips=[clip("r", self.red, 0.5), clip("b", self.blue, 0.6)],
            music=[song("m", self.audio, 0.6, at=0.5)],
        )
        service.persist(session, state)
        output = self.root / "세로 구간.mp4"
        opts = dict(ratio="9:16", resolution=540, quality="small", start=0.55, end=0.95)
        response = service.handle(dict(session=str(session), action="export", path=str(output), options=opts))
        self.assertTrue(Path(response["output_path"]).samefile(output))
        self.assertEqual(response["size_bytes"], output.stat().st_size)
        self.assertAlmostEqual(response["export_duration"], 0.4, delta=0.04)
        self.assertEqual(response["duration"], 1.1)
        self.assertEqual(response["export_quality"], "small")
        info = render.probe(output)
        self.assertEqual((info["width"], info["height"]), (540, 960))
        self.assertGreater(pixel(frame(output, 0.1))[2], 210)
        self.assertGreater(rms(output, 0.1), 0.04)
        self.assertEqual(service.snapshot(session)["project"], state["project"])
        status = json.loads((session / "export-progress.json").read_text())
        self.assertEqual((status["phase"], status["percent"]), ("done", 100))
        self.assertAlmostEqual(status["rendered_seconds"], 0.4, places=3)

    def test_portrait_crop_pan_zoom_and_blurred_background_match_preview(self):
        project = edits.empty_project()
        project["clips"] = [clip("split", self.split, 1)]
        project["canvas"] = dict(ratio="9:16", fit="cover", zoom=1.3, pan=1, blur=0)
        left = self.root / "오른쪽 이동.mp4"
        render.render(project, left, preview=True, start=0.2, end=0.45)
        self.assertEqual((render.probe(left)["width"], render.probe(left)["height"]), (360, 640))
        self.assertGreater(pixel(frame(left, 0))[0], 225)
        project["canvas"].update(pan=-1)
        right = self.root / "왼쪽 이동.mp4"
        render.render(project, right, options={"resolution": 720, "quality": "high", "start": 0.2, "end": 0.45})
        self.assertEqual((render.probe(right)["width"], render.probe(right)["height"]), (720, 1280))
        self.assertGreater(pixel(frame(right, 0))[2], 225)
        project["canvas"].update(fit="contain", pan=0, zoom=1, blur=0)
        plain = self.root / "여백.mp4"
        render.render(project, plain, preview=True, end=0.15)
        self.assertLess(max(pixel(frame(plain, 0), 30, 10)), 15)
        project["canvas"]["blur"] = 18
        blurred = self.root / "흐림.mp4"
        render.render(project, blurred, preview=True, end=0.15)
        self.assertGreater(pixel(frame(blurred, 0), 30, 10)[0], 180)

    def test_actual_wipe_directions_and_dots_inside_a_transition(self):
        p = edits.empty_project()
        p["clips"] = [clip("r", self.red, 1), clip("b", self.blue, 1)]
        output = self.root / "장면 전환.mp4"
        for style, incoming_point, outgoing_point in [
            ("left", (140, 45), (20, 45)), ("right", (20, 45), (140, 45)),
            ("up", (80, 75), (80, 15)), ("down", (80, 15), (80, 75)),
        ]:
            with self.subTest(style=style):
                p["transitions"] = [dict(left="r", right="b", duration=0.5, style=style)]
                render.render(p, output, preview=True, start=0.75, end=0.90)
                image = frame(output, 0)
                self.assertGreater(pixel(image, *incoming_point)[2], 220)
                self.assertGreater(pixel(image, *outgoing_point)[0], 220)
        p["transitions"][0]["style"] = "dot"
        render.render(p, output, preview=True, start=0.73, end=0.9)
        image = frame(output, 0)
        blues = [pixel(image, x, 38)[2] > 180 for x in range(5, 155)]
        self.assertGreater(sum(a != b for a, b in zip(blues, blues[1:])), 7)

    def test_timed_caption_title_and_overlay_visible_in_a_partial_export(self):
        p = edits.empty_project()
        p["music"] = [song("m", self.audio, 1.4)]
        p["captions"] = [dict(at=0.3, end=0.8, text="함께 기도"), dict(at=0.8, end=1.15, text="찬양")]
        layers.apply(p, dict(op="set_caption_style", color="#00FF00", align="left", size=90,
                             transition="dissolve", transition_duration=0.25, shadow=True, outline=2))
        layers.apply(p, dict(op="set_title", at=0.3, end=1.1, text="예배", size=100,
                             position="top", color="#FF0000"))
        layers.apply(p, dict(op="set_effect", kind="overlay", at=0.5, end=0.95,
                             path=str(self.blue), x=1, y=0.5, scale=0.25))
        whole = self.root / "제목 자막 미리보기.mp4"
        render.render(p, whole, preview=True)
        piece = self.root / "겹친 구간.mp4"
        render.render(p, piece, options=dict(resolution=540, start=0.75, end=0.90))
        for data in (frame(whole, 0.75), frame(piece, 0)):
            rgb = [pixel(data, x, y) for y in range(90) for x in range(160)]
            self.assertGreater(sum(r > 130 and g < 50 and b < 50 for r, g, b in rgb), 5)
            self.assertGreater(sum(g > 85 and r < 55 and b < 55 for r, g, b in rgb), 8)
            self.assertGreater(pixel(data, 147, 45)[2], 200)
        self.assertLess(max(pixel(frame(whole, 1.25), 147, 45)), 15)
        with self.assertRaisesRegex(render.RenderError, "원본"):
            render.render(p, self.blue)

    def test_invalid_options_and_progress(self):
        p = edits.empty_project()
        p["clips"] = [clip("r", self.red, 0.4), clip("b", self.blue, 0.4)]
        for options in ({"resolution": 900}, {"end": 2}, {"start": -1}, {"start": True},
                        {"quality": "custom"}, {"ratio": "2:1"}, {"begin": 0.2}):
            with self.subTest(options=options), self.assertRaises(render.RenderError):
                render.export_settings(p, options)
        seen = []
        render.render(p, self.root / "진행.mp4", options=dict(resolution=540),
                      progress=lambda phase, done, total: seen.append((phase, done, total)))
        self.assertEqual(seen[0], ("rendering", 0.0, 0.8))
        self.assertEqual(seen[-1], ("done", 0.8, 0.8))
        self.assertTrue(any(0 < done < 0.8 for _, done, _ in seen))
        self.assertIn(("finalizing", 0.8, 0.8), seen)

    def test_quality_presets_encode_different_file_sizes_at_the_same_resolution(self):
        detail = self.root / "움직임.mp4"
        media_cmd("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=0.65",
                  "-c:v", "libx264", "-crf", "14", detail)
        p = edits.empty_project()
        p["clips"] = [clip("detail", detail, 0.6)]
        sizes = []
        for quality in ("small", "standard", "high"):
            target = self.root / f"설정-{quality}.mp4"
            render.render(p, target, options=dict(resolution=540, quality=quality))
            self.assertEqual(render.probe(target)["height"], 540)
            sizes.append(target.stat().st_size)
        self.assertLess(sizes[0], sizes[1])
        self.assertLess(sizes[1], sizes[2])


if __name__ == "__main__":
    unittest.main()
