"""Decode the outgoing, middle and incoming frames of both reference effects."""

import subprocess
import tempfile
from pathlib import Path
import unittest

from church import project, render


WIDTH, HEIGHT = 320, 180


def artwork(path, incoming):
    rgb = bytearray()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            color = (0, 0, 220) if incoming else (220, 0, 0)
            # Separate marker stripes reveal the centre and direction of each zoom.
            if 278 <= x <= 282 if incoming else 40 <= x <= 44:
                color = (255, 255, 255)
            # An identical fine pattern on both sides isolates the mosaic's block size.
            if 82 <= x < 239 and 24 <= y < 70:
                v = 240 if x % 4 < 2 else 10
                color = (v, v, v)
            rgb.extend(color)
    path.write_bytes(f"P6\n{WIDTH} {HEIGHT}\n255\n".encode() + rgb)


def frame(path, at):
    return subprocess.run(
        [
            render._tool("ffmpeg"),
            "-hide_banner",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            str(at),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            f"scale={WIDTH}:{HEIGHT}:flags=area",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        check=True,
        stdout=subprocess.PIPE,
    ).stdout


def pixel(data, x, y=102):
    index = (y * WIDTH + x) * 3
    return tuple(data[index : index + 3])


class OriginalTransitions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.folder = Path(directory.name)
        cls.pictures = []
        for index, name in enumerate(("왼쪽", "오른쪽")):
            path = cls.folder / f"{name}.ppm"
            artwork(path, bool(index))
            cls.pictures.append(
                {"op": "add_clip", "kind": "image", "path": str(path), "duration": 1}
            )

    def outputs(self, style):
        state = project.apply(
            project.empty_project(),
            [
                *self.pictures,
                {
                    "op": "transition",
                    "left": 1,
                    "right": 2,
                    "duration": 0.5,
                    "style": style,
                },
            ],
        )
        whole = self.folder / f"{style}-전체.mp4"
        partial = self.folder / f"{style}-미리보기.mp4"
        exported = self.folder / f"{style}-구간내보내기.mp4"
        render.render(state, whole, preview=True)
        render.render(state, partial, preview=True, start=0.75, end=1.12)
        render.render(
            state, exported, options={"resolution": 540, "start": 0.75, "end": 1.12}
        )
        return whole, partial, exported

    def check_common(self, whole, partial, exported):
        first, last = frame(whole, 0.25), frame(whole, 1.25)
        self.assertGreater(pixel(first, 150)[0], 200)
        self.assertLess(pixel(first, 150)[2], 15)
        self.assertGreater(pixel(last, 150)[2], 200)
        self.assertLess(pixel(last, 150)[0], 15)
        self.assertGreater(min(pixel(last, 280)), 220)
        self.assertLess(pixel(last, 42)[1], 20)
        self.assertGreater(pixel(frame(whole, 0.625), 150)[0], 140)
        self.assertGreater(pixel(frame(whole, 0.875), 150)[2], 140)
        mid = frame(whole, 0.75)
        window = frame(partial, 0)
        real = frame(exported, 0)
        for data in (mid, window, real):
            self.assertEqual(len(data), WIDTH * HEIGHT * 3)
            r, g, b = pixel(data, 150)
            self.assertTrue(85 < r < 135 and 85 < b < 135 and g < 15, (r, g, b))
        self.assertLess(sum(abs(a - b) for a, b in zip(mid, window)) / len(mid), 3.0)
        return mid, real

    def test_mosaic_centre_averages_detail_and_returns_to_original_resolution(self):
        whole, partial, exported = self.outputs("mosaic")
        mid, ranged = self.check_common(whole, partial, exported)
        for data in (mid, ranged):
            stripe = [pixel(data, x, 48)[1] for x in range(95, 225)]
            self.assertLess(max(stripe) - min(stripe), 60, stripe)
            self.assertLess(sum(abs(a - b) > 8 for a, b in zip(stripe, stripe[1:])), 24)
        sharp = [pixel(frame(whole, 1.25), x, 48)[1] for x in (127, 129)]
        self.assertGreater(max(sharp) - min(sharp), 135)

    def test_cross_zoom_scales_both_scenes_from_their_centres(self):
        whole, partial, exported = self.outputs("zoom")
        mid, ranged = self.check_common(whole, partial, exported)
        for data in (mid, ranged):
            # At 50%, x=42 moves to 21 (1.175x), x=280 to 299 (1.16x).
            for expected in (21, 299):
                self.assertGreater(
                    max(pixel(data, x)[1] for x in range(expected - 3, expected + 4)),
                    100,
                )
            for original in (42, 280):
                self.assertLess(pixel(data, original)[1], 25)


if __name__ == "__main__":
    unittest.main()
