import tempfile
import unittest
from pathlib import Path

from church import analysis, chat, project, reference


class ReferenceMediaTest(unittest.TestCase):
    def test_actual_cuts_ignore_audio_after_picture_and_close_file(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "참고 영상.mkv"
            # Four black seconds, three white seconds, and one black second. Sound
            # continues after the picture. The three real shot lengths have median 3.
            args = [analysis._tool("ffmpeg"), "-v", "error", "-nostdin"]
            for value, length in (("black", 4), ("white", 3), ("black", 1)):
                args.extend(["-f", "lavfi", "-i", f"color={value}:size=160x90:rate=24:duration={length}"])
            args.extend(["-f", "lavfi", "-i", "sine=frequency=200:duration=12",
                         "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                         "-map", "[v]", "-map", "3:a", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source)])
            analysis._run(args)
            result = reference.analyze(source)
            self.assertEqual(result["cuts"], 2)
            self.assertAlmostEqual(result["duration"], 12, delta=0.02)
            self.assertAlmostEqual(result["typical"], 3, delta=0.02)
            self.assertIn("2.67초", result["message"])
            source.rename(source.with_suffix(".checked.mkv"))

    def test_single_static_shot_is_not_a_pacing_estimate(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "한 장면.mkv"
            analysis._run([analysis._tool("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                           "color=black:size=160x90:duration=1", "-c:v", "ffv1", str(source)])
            measured = reference.analyze(source)
            self.assertEqual(measured["cuts"], 0)
            self.assertIsNone(measured["typical"])

    def test_reference_audio_file_requires_video(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "music.wav"
            analysis._run([analysis._tool("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                           "sine=duration=1", str(source)])
            with self.assertRaisesRegex(ValueError, "참고 영상"):
                reference.analyze(source)


def slideshow():
    return project.apply(project.empty_project(), [
        {"op": "add_clip", "kind": "image", "path": "C:/media/교회.jpg", "duration": 5},
        {"op": "add_clip", "kind": "video", "path": "C:/media/기도.mp4", "start": 7, "duration": 4},
        {"op": "add_clip", "kind": "image", "path": "C:/media/찬양.jpg", "duration": 5},
        {"op": "add_caption", "at": 5.75, "end": 7.4, "text": "함께 기도합시다"},
        {"op": "add_music", "path": "C:/media/찬양.mp3", "at": 6, "start": 2, "duration": 15},
    ])


class MatchPhotoTest(unittest.TestCase):
    def test_photo_change_keeps_source_and_moves_tracks_with_scene(self):
        first = slideshow()
        updated = reference.match_photos(first, {"typical": 3})
        self.assertEqual([scene["duration"] for scene in updated["clips"]], [3, 4, 3])
        self.assertEqual([scene["id"] for scene in updated["clips"]], [scene["id"] for scene in first["clips"]])
        self.assertEqual((first["clips"][0]["duration"], updated["clips"][1]["start"]), (5, 7))
        self.assertEqual((updated["captions"][0]["at"], updated["captions"][0]["end"]), (3.75, 5.4))
        self.assertEqual((updated["music"][0]["at"], updated["music"][0]["start"], updated["music"][0]["duration"]),
                         (4.0, 2, 6))
        self.assertEqual(project.duration(updated), 10)

    def test_extending_keeps_crossfade_duration_and_picture_music_fit(self):
        first = project.apply(slideshow(), [
            {"op": "transition", "left": 1, "right": 2, "duration": 1},
            {"op": "add_music", "path": "C:/media/인트로.mp3", "at": 0, "duration": 100},
        ])
        updated = reference.match_photos(first, {"typical": 7})
        self.assertEqual(project.picture_duration(updated), 17)
        self.assertEqual(updated["transitions"], first["transitions"])
        self.assertEqual(updated["music"][-1]["duration"], 17)
        self.assertEqual(updated["captions"][0]["at"], first["captions"][0]["at"] + 2)

    def test_unusable_reference_or_new_length_changes_nothing(self):
        first = project.apply(slideshow(), [{"op": "video_fade", "clip": 1, "fade_in": 3}])
        for stats in ({}, {"typical": None}, {"typical": float("nan")}, {"typical": 1.5}):
            with self.subTest(stats=stats):
                with self.assertRaises(ValueError):
                    reference.match_photos(first, stats)
        self.assertEqual([scene["duration"] for scene in first["clips"]], [5, 4, 5])
        with self.assertRaisesRegex(ValueError, "사진"):
            reference.match_photos(project.empty_project(), {"typical": 2})

    def test_only_explicit_photo_timing_applies_an_edit(self):
        source = slideshow()
        for text in ("참고 영상 스타일만 봐줘", "새 레퍼런스를 불러와 줘", "참고 영상처럼 만들고 싶어",
                     "참고용으로만 보고 영상은 넣지 마"):
            self.assertEqual(chat.interpret(text, source, 0)["action"], "reference")
        for text in ("참고 영상처럼 사진 길이를 맞춰줘", "레퍼런스와 똑같은 속도로 사진을 바꿔줘"):
            self.assertEqual(chat.interpret(text, source, 0)["action"], "match_reference")
        self.assertEqual(chat.interpret("참고 영상을 편집 재료로 붙여줘", source, 0)["action"], "import")
        part = chat.interpret("참고 영상의 2초부터 4초까지만 재료로 붙여줘", source, 0)
        self.assertEqual((part["action"], part["srcStart"], part["srcEnd"]), ("import", 2, 4))
        for text in ("참고 영상 4초부터 2초까지만 재료로 써", "참고 영상의 일부를 잘라서 재료로 붙여줘",
                     "참고 영상의 4초부터 재료로 써", "참고 영상의 -2초부터 4초까지 재료로 써"):
            self.assertEqual(chat.interpret(text, source, 0)["type"], "reply", text)
        prompt = chat.interpret("참고 영상의 일부를 잘라 재료로 사용", source, 0)
        later = chat.interpret("2초부터 4초까지요", source, 0, history=[{"role": "assistant", "text": prompt["message"]}])
        self.assertEqual((later["action"], later["srcStart"], later["srcEnd"]), ("import", 2, 4))
        self.assertEqual(chat.interpret("참고 영상처럼 사진 길이를 바꾸지 마", source, 0)["type"], "reply")
        self.assertEqual(chat.interpret("참고 영상처럼 첫 사진만 속도를 맞춰줘", source, 0)["type"], "reply")
        next_turn = [{"role": "user", "text": "참고 영상 분석해줘"}]
        self.assertEqual(chat.interpret("그 속도로 사진 길이 맞춰줘", source, 0, history=next_turn)["action"],
                         "match_reference")
        self.assertEqual(chat.interpret('“참고 영상” 자막 넣어줘', source, 0)["ops"][0]["op"], "add_caption")
        self.assertEqual(chat.interpret("참고로 음악 볼륨을 20%로 줄여줘", source, 0)["ops"][0]["op"], "music_volume")


if __name__ == "__main__":
    unittest.main()
