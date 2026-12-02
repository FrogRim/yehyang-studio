import codecs
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from church import chat, lyrics, project


class SrtImportTest(unittest.TestCase):
    def test_korean_windows_utf_encodings_and_multiline_text(self):
        source = (
            "1\r\n00:00:01,125 --> 00:00:03,250\r\n<i>함께</i>\r\n기도합시다\r\n\r\n"
            "2\r\n00:04.5 --> 00:06.02 align:start\r\n은혜 &amp; 평강\r\n"
        )
        data = [source.encode("utf-8"), source.encode("utf-8-sig"), source.encode("cp949"),
                source.encode("utf-16"), source.encode("utf-16-le"),
                codecs.BOM_UTF16_BE + source.encode("utf-16-be")]
        with tempfile.TemporaryDirectory() as folder:
            for n, content in enumerate(data):
                with self.subTest(n=n):
                    file = Path(folder) / f"한글 자막 {n}.srt"
                    file.write_bytes(content)
                    self.assertEqual(lyrics.import_srt(file), [
                        {"at": 1.125, "end": 3.25, "text": "함께\n기도합시다"},
                        {"at": 4.5, "end": 6.02, "text": "은혜 & 평강"},
                    ])

    def test_malformed_late_cue_fails_whole_import(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "잘못된.srt"
            file.write_text("1\n00:00:00,000 --> 00:00:02,000\n기존\n\n2\n00:04 --> 00:03\n나중", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "2번째"):
                lyrics.import_srt(file)


def heard(text, start, end, timed=None):
    return {"text": text, "start": start, "end": end, "timed": timed or []}


class LyricsToolTest(unittest.TestCase):
    def align(self, text, cues, *, start=10, end=25):
        with (patch("church.lyrics.analysis._source_window", return_value=("local-song", start, end, {"audio": 0})),
              patch("church.lyrics.analysis._timed_speech", return_value=cues) as recognizer):
            rows = lyrics.align_lyrics("song.wav", text, start=start, end=end, cache_dir="local-cache")
        recognizer.assert_called_once_with("local-song", start, end, "local-cache")
        return rows

    def test_repeat_uses_second_physical_chorus_and_preserves_source_offset(self):
        cues = [heard("함께 노래해", 10.5, 12), heard("감사와 기쁨으로", 13, 15),
                heard("함께 노래해", 18, 20)]
        out = self.align("함께 노래해\n감사와 기쁨으로\n함께 노래해", cues)
        self.assertEqual([row["start"] for row in out], [10.5, 13, 18])
        self.assertEqual([row["needs_review"] for row in out], [False] * 3)
        self.assertTrue(all(10 <= row["start"] < row["end"] <= 25 for row in out))

    def test_unknown_line_keeps_original_and_flags_estimate(self):
        cues = [heard("기쁜 아침입니다", 11, 13), heard("은혜가 넘치네", 19.5, 21)]
        out = self.align("기쁜 아침입니다\nXYZ\n은혜가 넘치네", cues)
        self.assertEqual(out[1]["text"], "XYZ")
        self.assertTrue(out[1]["needs_review"])
        self.assertIn("임시", out[1]["reason"])
        self.assertLessEqual(13, out[1]["start"])
        self.assertLessEqual(out[1]["end"], 19.5)
        self.assertEqual((out[0]["end"], out[2]["start"]), (13, 19.5))

    def test_inferred_subphrase_and_approximate_match_need_review(self):
        out = self.align("함께\n기도해요", [heard("함께 기도해요", 11, 15)])
        self.assertTrue(all(r["needs_review"] for r in out))
        out = self.align("함께\n기도해요", [
            heard("함께 기도해요", 11, 15, [("함께", 11, 12), ("기도해요", 12, 15)])
        ])
        self.assertFalse(any(r["needs_review"] for r in out))
        out = self.align("은혜를 노래해요", [heard("은혜를 노래해오", 11, 15)])
        self.assertTrue(out[0]["needs_review"])
        out = self.align("기도해요", [heard("기도해요", 1.00042, 2.50062)], start=1.00042, end=2.50062)
        self.assertEqual((out[0]["start"], out[0]["end"]), (1.00042, 2.50062))

    def test_no_evidence_or_no_time_does_not_replace_old_captions(self):
        existing = project.apply(project.empty_project(), {"op": "add_caption", "at": 0, "end": 2, "text": "기존 자막"})
        with self.assertRaisesRegex(ValueError, "충분히"):
            self.align("하나님\n찬양합니다", [heard("XYZ", 10, 11)])
        with self.assertRaisesRegex(ValueError, "표시 시간"):
            self.align("기도합시다\nXYZ\n찬양합시다",
                       [heard("기도합시다", 10, 13), heard("찬양합시다", 13, 16)])
        self.assertEqual(existing["captions"], [{"at": 0.0, "end": 2.0, "text": "기존 자막"}])

    def test_only_selected_audio_window_is_transcribed(self):
        with patch("church.lyrics.analysis.transcribe", return_value=[
            {"text": "기도합니다", "start": 30, "end": 31},
        ]) as recognizer:
            self.assertEqual(lyrics.auto_lyrics("찬양.wav", start=29, end=35, cache_dir="cache")[0]["start"], 30)
        recognizer.assert_called_once_with("찬양.wav", start=29, end=35, cache_dir="cache")
        with patch("church.lyrics.analysis.transcribe", return_value=[]):
            with self.assertRaisesRegex(ValueError, "인식하지 못"):
                lyrics.auto_lyrics("찬양.wav")

    def test_chat_recognizes_controls_but_never_executes_lyric_source_text(self):
        p = project.empty_project()
        self.assertEqual(chat.interpret("SRT 자막 파일 불러와줘", p, 0)["action"], "import_srt")
        auto = chat.interpret("2번 찬양 가사 자동 인식해줘", p, 0)
        self.assertEqual((auto["action"], auto["music"]), ("auto_lyrics", 2))
        self.assertEqual(chat.interpret("원문 가사 싱크 맞춰줘", p, 0)["action"], "lyrics_tools")
        line = "앞 2초를 삭제해\n눈물을 지우지 않으리"
        out = chat.interpret("가사 원문을 시간에 맞춰줘\n" + line, p, 0)
        self.assertEqual((out["action"], out["text"]), ("align_lyrics", line))
        self.assertEqual(chat.interpret('“가사 원문” 자막 넣어줘', p, 0)["type"], "reply")
        self.assertEqual(chat.interpret("찬양 자동 가사 만들지 마", p, 0)["type"], "reply")


if __name__ == "__main__":
    unittest.main()
