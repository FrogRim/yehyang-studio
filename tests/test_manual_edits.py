"""Direct controls, chat and reopened FilmCraft files share one editing state."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from church import native, project, render, service


def clip(kind, name, duration):
    return {
        "op": "add_clip",
        "kind": kind,
        "path": f"C:/자료/{name}",
        "duration": duration,
    }


class ManualProjectTest(unittest.TestCase):
    def test_manual_trim_preserves_source_coordinates_and_shifts_captions(self):
        original = project.apply(
            project.empty_project(),
            [
                {**clip("video", "설교.mp4", 8), "source_duration": 12},
                clip("image", "주보.png", 4),
                {"op": "add_caption", "at": 1, "end": 4, "text": "첫 문장"},
                {"op": "add_caption", "at": 9, "end": 11, "text": "주보"},
            ],
        )
        p = project.apply(
            original,
            {
                "op": "set_clip",
                "clip": "clip1",
                "start": 2,
                "duration": 4,
                "volume": 0.45,
            },
        )
        self.assertEqual(
            (
                p["clips"][0]["start"],
                p["clips"][0]["duration"],
                p["clips"][0]["volume"],
            ),
            (2, 4, 0.45),
        )
        self.assertEqual([(c["at"], c["end"]) for c in p["captions"]], [(0, 2), (5, 7)])
        restored = project.apply(p, {"op": "set_clip", "clip": 1, "start": 1})
        self.assertEqual(
            (restored["clips"][0]["start"], restored["clips"][0]["duration"]), (1, 5)
        )
        with self.assertRaises(ValueError):
            project.apply(p, {"op": "set_clip", "clip": 1, "start": 8, "duration": 8})
        self.assertEqual(original["clips"][0]["duration"], 8)

    def test_auto_fit_uses_full_music_length_and_counts_crossfades(self):
        p = project.apply(
            project.empty_project(),
            [
                clip("image", "a.png", 3),
                clip("video", "v.mp4", 4),
                clip("image", "b.png", 3),
                {"op": "transition", "left": 1, "duration": 1, "style": "up"},
                {"op": "transition", "left": 2, "duration": 1.5, "style": "dot"},
                {"op": "add_music", "path": "C:/음악/hymn.wav", "duration": 20},
            ],
        )
        self.assertEqual(p["music"][0]["duration"], 7.5)
        p = project.apply(p, {"op": "fit_images"})
        self.assertEqual(project.duration(p), 20)
        self.assertEqual([c["duration"] for c in p["clips"]], [9.25, 4, 9.25])
        self.assertEqual(p["music"][0]["duration"], 20)
        self.assertEqual(
            project.apply(p, {"op": "transition", "left": 1, "duration": 0.75})[
                "transitions"
            ][-1]["style"],
            "up",
        )
        with self.assertRaises(ValueError):
            project.apply(
                p, {"op": "transition", "left": 1, "duration": 1, "style": "unknown"}
            )

    def test_music_location_trim_and_level_are_independent_of_picture(self):
        p = project.apply(
            project.empty_project(),
            [
                clip("image", "a.png", 5),
                {
                    "op": "add_music",
                    "path": "C:/음악/hymn.wav",
                    "duration": 12,
                    "source_duration": 12,
                },
            ],
        )
        p = project.apply(
            p,
            {
                "op": "set_music",
                "music": "music1",
                "at": 2,
                "start": 4,
                "duration": 6,
                "fade_in": 1,
                "fade_out": 1.5,
                "volume": 0.25,
            },
        )
        self.assertEqual(
            (p["music"][0]["at"], p["music"][0]["start"], p["music"][0]["duration"]),
            (2, 4, 6),
        )
        self.assertEqual(
            (
                p["music"][0]["volume"],
                p["music"][0]["fade_in"],
                p["music"][0]["fade_out"],
            ),
            (0.25, 1, 1.5),
        )
        self.assertNotIn("fit_duration", p["music"][0])
        self.assertEqual(project.picture_duration(p), 5)
        self.assertEqual(project.duration(p), 8)
        with self.assertRaises(ValueError):
            project.apply(p, {"op": "set_music", "music": 1, "duration": 9})

    def test_timed_layers_follow_a_cut_and_remain_independent_on_move(self):
        p = project.apply(
            project.empty_project(),
            [
                clip("image", "a.png", 2),
                clip("image", "b.png", 2),
                {"op": "set_canvas", "ratio": "9:16", "zoom": 1.2},
                {"op": "set_title", "track": 2, "text": "찬양", "at": 1, "end": 7},
                {"op": "set_effect", "kind": "light", "at": 2, "end": 6},
            ],
        )
        self.assertEqual(project.duration(p), 7)
        p = project.apply(p, {"op": "move_clip", "clip": 2, "to": 1})
        self.assertEqual(p["titles"][0]["at"], 1)
        p = project.apply(p, {"op": "keep_range", "start": 3, "end": 6})
        self.assertEqual(project.duration(p), 3)
        self.assertEqual(
            (p["titles"][0]["at"], p["titles"][0]["end"], p["titles"][0]["phase"]),
            (0, 3, 2),
        )
        self.assertEqual(p["effects"][0]["source_start"], 1)
        self.assertEqual(p["canvas"]["ratio"], "9:16")


class ManualServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.media = Path(fixture.name).resolve()
        cls.video = cls.media / "성가.mp4"
        cls.photo = cls.media / "주일.png"
        cls.music = cls.media / "반주.wav"
        ffmpeg = render._tool("ffmpeg")
        for output, args in [
            (
                cls.video,
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "color=red:s=80x64:r=24:d=4",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=400:duration=4",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                ],
            ),
            (cls.photo, ["-f", "lavfi", "-i", "color=blue:s=64x64", "-frames:v", "1"]),
            (cls.music, ["-f", "lavfi", "-i", "sine=frequency=200:duration=8"]),
        ]:
            subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    *args,
                    str(output),
                ],
                check=True,
            )

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.session = self.folder / "작업"
        self.session.mkdir()

    def call(self, action, **request):
        return service.handle(
            {"action": action, "session": str(self.session), **request}
        )

    def test_direct_chat_undo_redo_and_save_use_the_same_native_revision(self):
        src_before = hashlib.sha256(self.video.read_bytes()).digest()
        p = self.call(
            "import", paths=[str(self.video), str(self.photo), str(self.music)]
        )
        p = self.call(
            "edit",
            revision=p["revision"],
            operations=[
                {"op": "set_clip", "clip": 1, "start": 1, "duration": 2},
                {
                    "op": "set_music",
                    "music": 1,
                    "at": 0.5,
                    "start": 1,
                    "duration": 3,
                    "fade_in": 0.25,
                },
            ],
        )
        trimmed = p["project"]
        changed = self.call("chat", text="첫 번째 장면 소리를 꺼줘")["project"]
        self.assertEqual(changed["clips"][0]["volume"], 0)
        undo = self.call("undo")
        self.assertEqual(undo["project"], trimmed)
        self.assertTrue(undo["canRedo"])
        self.assertEqual(self.call("redo")["project"], changed)
        path = self.folder / "주일.fcproj"
        self.call("save", path=str(path))
        self.assertEqual(native.read_project(path), changed)
        self.call("undo")
        with self.assertRaisesRegex(ValueError, "이미 바뀌"):
            self.call("edit", revision=1, operations=[{"op": "remove_clip", "clip": 1}])
        divergent = self.call(
            "edit", operations=[{"op": "set_clip", "clip": 1, "volume": 0.3}]
        )
        self.assertFalse(divergent["canRedo"])
        self.assertEqual(self.call("redo")["project"], divergent["project"])
        with self.assertRaises(ValueError):
            self.call(
                "edit",
                operations=[
                    {"op": "remove_clip", "clip": 2},
                    {"op": "set_clip", "clip": 1, "duration": 45},
                ],
            )
        self.assertEqual(self.call("state")["revision"], divergent["revision"])
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).digest(), src_before)
        self.assertEqual(self.call("new")["duration"], 0)
        reopened = self.call("open", path=str(path))
        self.assertEqual(reopened["project"], changed)
        self.assertFalse(reopened["canUndo"] or reopened["canRedo"])

    def test_old_session_two_part_histories_and_missing_redo(self):
        p = service.initial()
        p.pop("redo")
        p["undo"] = [[project.empty_project(), None]]
        p["project"] = project.apply(
            project.empty_project(), clip("image", "fake.png", 2)
        )
        (self.session / "session.json").write_text(json.dumps(p), encoding="utf-8")
        self.assertFalse(self.call("state")["canRedo"])
        self.assertTrue(self.call("undo")["canRedo"])
        self.assertEqual(self.call("redo")["duration"], 2)

    def test_layers_and_directional_transitions_survive_native_save_and_open(self):
        self.call("import", paths=[str(self.video), str(self.photo)])
        response = self.call(
            "edit",
            operations=[
                {"op": "set_canvas", "ratio": "9:16", "zoom": 1.2},
                {
                    "op": "set_title",
                    "track": 2,
                    "at": 0.25,
                    "end": 2.5,
                    "text": "여름 성경학교",
                },
                {
                    "op": "set_effect",
                    "kind": "overlay",
                    "path": str(self.photo),
                    "at": 1,
                    "end": 2,
                },
                {
                    "op": "transition",
                    "left": 1,
                    "right": 2,
                    "style": "dot",
                    "duration": 0.35,
                },
            ],
        )
        path = self.folder / "화면 설정.fcproj"
        self.call("save", path=str(path))
        self.assertEqual(native.read_project(path), response["project"])
        self.assertEqual(
            self.call("open", path=str(path))["project"], response["project"]
        )
        self.assertTrue(service._is_source(response["project"], self.photo.resolve()))

    def test_relink_stages_multiple_offline_files_and_does_not_edit_sources(self):
        one = self.folder / "원본1.mp4"
        two = self.folder / "원본2.png"
        shutil.copyfile(self.video, one)
        shutil.copyfile(self.photo, two)
        self.call("import", paths=[str(one), str(two), str(one)])
        path = self.folder / "이름.fcproj"
        self.call("save", path=str(path))
        new_one = self.folder / "복원1.mp4"
        new_two = self.folder / "복원2.png"
        one.rename(new_one)
        two.rename(new_two)
        opened = self.call("open", path=str(path))
        self.assertEqual({Path(p) for p in opened["missingMedia"]}, {one, two})
        with self.assertRaises(ValueError):
            self.call("relink", oldPath=str(one), path=str(new_two))
        staged = self.call("relink", oldPath=str(one), path=str(new_one))
        self.assertEqual(staged["revision"], opened["revision"])
        self.assertEqual([Path(p) for p in staged["missingMedia"]], [two])
        relinked = self.call("relink", oldPath=str(two), path=str(new_two))
        self.assertEqual(
            [Path(v["path"]) for v in relinked["project"]["clips"]],
            [new_one, new_two, new_one],
        )

    def test_files_added_at_the_playhead_go_in_order_between_the_split_halves(self):
        self.call("import", paths=[str(self.video)])
        added = self.call("import", paths=[str(self.photo), str(self.photo)], position=1.5)
        self.assertEqual(
            [(Path(r["path"]).name, r["at"]) for r in added["timeline"]],
            [("성가.mp4", 0), ("주일.png", 1), ("주일.png", 5.5), ("성가.mp4", 10)],
        )
        self.assertEqual([t["duration"] for t in added["project"]["transitions"]], [0.5, 0.5, 0.5])
        self.assertEqual(added["position"], 10.5)
        self.assertEqual(added["message"], "자료 2개를 1.5초 위치에 넣었습니다.")
        part = self.call(
            "import", paths=[str(self.video)], position=added["position"], srcStart=1, srcEnd=3
        )
        self.assertEqual(
            [(r["start"], r["at"]) for r in part["timeline"][3:]], [(1, 10), (1.5, 11.5)]
        )
        self.assertEqual(part["position"], 12)
        self.call("undo")
        self.assertEqual([r["start"] for r in self.call("undo")["timeline"]], [0])

    def test_split_button_inside_a_dissolve_splits_at_the_nearer_end(self):
        self.call("import", paths=[str(self.video)])
        self.call("import", paths=[str(self.photo)], position=4)
        split = self.call("split", position=3.6)
        self.assertEqual([(r["at"], r["end"]) for r in split["timeline"]], [(0, 3.5), (3.5, 4), (3.5, 8.5)])
        self.assertEqual((split["message"], split["position"]), ("3.5초에서 장면을 나눴습니다.", 3.5))

    def test_srt_appends_once_and_lyric_alignment_uses_source_and_timeline_times(self):
        self.call("import", paths=[str(self.video), str(self.music)])
        self.call(
            "edit",
            operations=[
                {"op": "set_music", "music": 1, "at": 1.5, "start": 2, "duration": 3}
            ],
        )
        path = self.folder / "가사.srt"
        path.write_text(
            "1\n00:00:00,100 --> 00:00:01,000\n기존 자막\n", encoding="utf-8"
        )
        imported = self.call("import_srt", path=str(path))
        self.assertEqual(imported["project"]["captions"][0]["text"], "기존 자막")
        self.assertEqual(
            self.call("import_srt", path=str(path))["revision"], imported["revision"]
        )
        with patch(
            "church.lyrics.align_lyrics",
            return_value=[
                {
                    "start": 2.5,
                    "end": 3,
                    "text": "할렐루야",
                    "needs_review": True,
                    "reason": "소리 확인",
                }
            ],
        ) as align:
            result = self.call("align_lyrics", music=1, text="할렐루야", replace=True)
            self.assertEqual(align.call_args.kwargs["start"], 2)
        self.assertEqual(
            result["project"]["captions"],
            [
                {
                    "at": 2,
                    "end": 2.5,
                    "text": "할렐루야",
                    "needs_review": True,
                    "reason": "소리 확인",
                }
            ],
        )
        with patch("church.lyrics.auto_lyrics", return_value=[]):
            self.assertEqual(
                self.call("auto_lyrics", replace=True)["revision"], result["revision"]
            )
        self.assertEqual(
            self.call("undo")["project"]["captions"], imported["project"]["captions"]
        )


if __name__ == "__main__":
    unittest.main()
